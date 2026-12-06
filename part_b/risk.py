"""selection_risk: a score in [0, 1] for one event. No LLM calls.

risk = clip(sum_i w_i * f_i, 0, 1), one weight set per hook (PLAN.md section 4).
Every feature is computed from the conversation, tool outputs and tool schemas.
Diagnostic verdicts enter only through `history`, which the controller updates
after an event has been verified, so a verdict never scores its own event.
"""
from __future__ import annotations

import bisect
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from tier0 import CONCEDE_RE, View, check, error_type, impact_level, result_count

CONFIG_PATH = Path(__file__).resolve().parent / "config" / "risk_config.json"
HOOKS = ("pre_call", "pre_response")

# Feature groups. HISTORY is what --no_history zeroes for the C5 ablation.
FEATURES = {
    "pre_call": ("schema", "provenance", "precondition", "time_gap", "said_cannot", "ambiguous",
                 "recent_error", "diag_history", "retry", "tool_prior", "impact", "flagged_tool"),
    "pre_response": ("message_provenance", "unsupported_claim", "last_tool_bad", "time_gap",
                     "said_cannot", "ambiguous", "recent_error", "diag_history", "impact", "after_risky"),
}
HISTORY = ("recent_error", "diag_history", "retry", "after_risky", "flagged_tool")
# diag_history is always 0 in trajectories recorded without verification, so it cannot be
# tuned offline; its weight stays at the hand-set value until online dev data exists.
UNTUNABLE_OFFLINE = ("diag_history", "flagged_tool")

WEIGHT_UNIT = 0.1          # a weight level of 0..3 contributes level * WEIGHT_UNIT per unit feature
LEVELS = (0, 1, 2, 3)
RECENT_K = 3               # "recent" = the last k tool outputs
PRIOR_SHRINK = 2.0         # pseudo-count pulling a tool's error rate toward the global rate

INITIAL_LEVELS = {
    "pre_call": dict(schema=3, provenance=1, precondition=1, time_gap=3, said_cannot=3, ambiguous=1,
                     recent_error=1, diag_history=2, retry=1, tool_prior=1, impact=1, flagged_tool=2),
    "pre_response": dict(message_provenance=1, unsupported_claim=3, last_tool_bad=2, time_gap=3,
                         said_cannot=3, ambiguous=1, recent_error=1, diag_history=2, impact=1, after_risky=2),
}

# Relative time: the request can only be resolved against the current time.
RELATIVE_TIME_RE = re.compile(
    r"\b(?:today|tonight|tomorrow|yesterday|now|upcoming|latest|recent|next|later|soon|ago|till|until"
    r"|this (?:week|month|year|morning|afternoon|evening)|how (?:far|long|many days))\b", re.I)
TIME_ARG_RE = re.compile(r"timestamp|time|date|year|month|day|hour|minute", re.I)
DATE_MENTION_RE = re.compile(
    r"\b(?:today|tonight|tomorrow|yesterday|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?"
    r"|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
    r"|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?"
    r"|(?:19|20)\d{2}|\d{1,2}:\d{2}|\d{1,2}\s?[ap]m|days?|hours?|minutes?)\b", re.I)
CURRENT_TIME_TOOL_RE = re.compile(r"current_(?:timestamp|time|date)|(?:^|_)now(?:_|$)", re.I)
# First-person statement that the agent lacks the information or the tool.
CANNOT_RE = re.compile(
    r"\bI(?:'m| am)?(?: \w+){0,2} (?:can't|cannot|can not|couldn't|don't have|do not have|unable to"
    r"|not able to|have no|won't be able|need to know)\b", re.I)


RELATIVE_REPLY_RE = re.compile(
    r"\b(?:upcoming|next|soonest|latest|overdue|today|tonight|tomorrow|yesterday|right now|currently)\b", re.I)


def _time_gap(hook: str, proposed: dict[str, Any], view: View, tools: list[dict]) -> bool:
    if not RELATIVE_TIME_RE.search(view.user_text()):
        return False
    if any(CURRENT_TIME_TOOL_RE.search(tool) and not error_type(content)
           for _, tool, _, content in view.outputs):
        return False
    if hook == "pre_call":
        call = proposed["tool_call"]
        if any(TIME_ARG_RE.search(k) for k in call.get("arguments") or {}):
            return True
        for tool in tools:
            schema = tool.get("function", tool)
            if schema.get("name") == call["name"]:
                return any(TIME_ARG_RE.search(k) for k in schema.get("parameters", {}).get("properties", {}))
        return False
    message = proposed["message"]
    return bool(DATE_MENTION_RE.search(message) or RELATIVE_REPLY_RE.search(message))


def update_history(history, hook, proposed, feats, verdict, corrected=False):
    """Record the last candidate call even when skipped. Only observed verdicts update flag history."""
    if hook == "pre_call":
        suspicious = feats["time_gap"] or feats["ambiguous"] or feats["provenance"] >= 0.5
        passed = verdict is not None and not verdict["error_flag"] and not (verdict.get("raw") or {}).get("notes")
        history["last_risky"] = bool(suspicious and not passed)
        if verdict and verdict["error_flag"]:
            history.setdefault("flagged_tools", set()).add(proposed["tool_call"]["name"])
    if verdict:
        history["diagnostic_flags"] = history.get("diagnostic_flags", 0) + int(verdict["error_flag"])
        history["corrections"] = history.get("corrections", 0) + int(corrected)


def _said_cannot(hook: str, proposed: dict[str, Any], view: View) -> bool:
    said = [i for i, text in view.assistant_messages() if CANNOT_RE.search(text)]
    if not said:
        return False
    if any(i > said[-1] and not error_type(content) for i, _, _, content in view.outputs):
        return False  # a later tool output may have supplied what was missing
    return True


def _ambiguous(hook: str, proposed: dict[str, Any], view: View) -> bool:
    if not view.outputs:
        return False
    i, tool, _, content = view.outputs[-1]
    count = result_count(content)
    if not tool.startswith("search_") or count is None or count == 1 or i < view.last_user:
        return False
    if hook == "pre_call":
        return impact_level(proposed["tool_call"]["name"]) > 0
    return "?" not in proposed["message"]


def _retry(proposed: dict[str, Any], view: View) -> bool:
    call = proposed["tool_call"]
    return any(tool == call["name"] and error_type(content) and args != call.get("arguments")
               for _, tool, args, content in view.outputs)


def features(hook: str, proposed: dict[str, Any], context: list[dict[str, Any]],
             tools: list[dict[str, Any]], tier0: Optional[dict[str, Any]] = None,
             history: Optional[dict[str, Any]] = None, tool_prior: Optional[dict[str, float]] = None,
             no_history: bool = False) -> dict[str, float]:
    """Feature values in [0, 1] for one event.

    history: {"diagnostic_flags": n, "corrections": n} for this trajectory so far.
    tool_prior: {tool name: shrunk dev error rate minus the global rate, floored at 0}.
    """
    view = View(context)
    tier0 = tier0 or check(hook, proposed, context, tools)
    history = history or {}
    recent = view.outputs[-RECENT_K:]
    f = {
        "time_gap": _time_gap(hook, proposed, view, tools),
        "said_cannot": _said_cannot(hook, proposed, view),
        "ambiguous": _ambiguous(hook, proposed, view),
        "recent_error": any(error_type(content) for _, _, _, content in recent),
        "diag_history": bool(history.get("diagnostic_flags") or history.get("corrections")),
    }
    if hook == "pre_call":
        name = proposed["tool_call"]["name"]
        f["flagged_tool"] = name in history.get("flagged_tools", ())
        f.update(schema=bool(tier0["schema"]), provenance=tier0["provenance_ratio"],
                 precondition=bool(tier0["precondition"]), retry=_retry(proposed, view),
                 tool_prior=(tool_prior or {}).get(name, 0.0), impact=impact_level(name))
    else:
        f["after_risky"] = bool(history.get("last_risky") and not tier0["concedes"])
        if CONCEDE_RE.search(proposed["message"]):
            # A message that reports failure or inability asserts no result, so the checks that
            # look for an unfounded conclusion do not apply to it.
            f.update(time_gap=False, said_cannot=False, ambiguous=False)
        f.update(message_provenance=tier0["message_provenance_ratio"],
                 unsupported_claim=tier0["unsupported_claim"],
                 last_tool_bad=tier0["last_tool_error_or_empty"] and not tier0["concedes"],
                 impact=impact_level(view.last_call_name()) if view.last_call_name() else 0.0)
    if no_history:
        f.update({k: 0.0 for k in HISTORY if k in f})
    return {k: float(f[k]) for k in FEATURES[hook]}


def score(hook: str, feats: dict[str, float], levels: dict[str, dict[str, int]]) -> float:
    total = sum(levels[hook][k] * WEIGHT_UNIT * v for k, v in feats.items())
    return min(1.0, max(0.0, total))


def fit_tool_prior(labeled_calls: Iterable[tuple[str, bool]]) -> dict[str, Any]:
    """Per-tool error rate shrunk toward the global rate, reported as excess over the global rate.

    Tools with few labels, and tools never seen, end up at 0, so the prior cannot make an
    unfamiliar tool look riskier than the dev distribution the thresholds come from.
    """
    counts: dict[str, list[int]] = {}
    for name, has_error in labeled_calls:
        n = counts.setdefault(name, [0, 0])
        n[0] += 1
        n[1] += bool(has_error)
    total = sum(n for n, _ in counts.values())
    global_rate = sum(e for _, e in counts.values()) / total if total else 0.0
    excess = {}
    for name, (n, e) in sorted(counts.items()):
        shrunk = (e + PRIOR_SHRINK * global_rate) / (n + PRIOR_SHRINK)
        excess[name] = round(max(0.0, shrunk - global_rate), 4)
    return {"global_rate": round(global_rate, 4), "shrink": PRIOR_SHRINK, "excess": excess}


def quantile_table(risks: Iterable[float]) -> list[float]:
    return sorted(round(r, 6) for r in risks)


def threshold(table: list[float], fraction: float) -> float:
    """Risk value that the top `fraction` of the dev distribution reaches (the 1 - fraction quantile)."""
    if not table:
        return 0.0
    index = min(len(table) - 1, math.ceil((1 - fraction) * len(table)))
    return table[index]


def share_at_or_above(table: list[float], value: float) -> float:
    return (len(table) - bisect.bisect_left(table, value)) / len(table) if table else 0.0


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text())
