"""Tier 0: deterministic checks on one event. No LLM calls.

Inputs are limited to what the agent itself can see: the conversation, tool
outputs and tool schemas. Scenario names, categories, milestones and database
state are never read here (PLAN.md section 4, hard constraints).

Context format is the one produced by part_a/scripts/make_events.py:
  {"role": "user" | "assistant" | "tool" | "system", "content": ...,
   "tool_calls": [{"id", "name", "arguments": dict}],   # assistant
   "tool_call_id": ..., "name": ...}                     # tool
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "part_a"))
from diagnostic import _history_text, tier0_standin  # noqa: E402

CONFIG = Path(__file__).resolve().parent / "config"

ERROR_RE = re.compile(r"^\s*([\w.]+(?:Error|Exception))\b|^\s*(Traceback)")
EMPTY_RESULTS = {"", "[]", "{}", "()"}

# Completion claims: the message says a state change has been made.
CLAIM_RE = re.compile(
    r"\b(?:i(?:'ve| have)\s+(?:\w+\s+)?(?:added|sent|updated|deleted|removed|changed|set|created|"
    r"turned|enabled|disabled|modified|postponed|rescheduled|moved|saved)"
    r"|(?:has|have) been (?:\w+\s+)?(?:added|sent|updated|deleted|removed|changed|set|created|turned|"
    r"enabled|disabled|modified|postponed|rescheduled|moved|saved)"
    r"|(?:^|[.!\n]\s*)done\b|all set\b|successfully\b|is now\b|are now\b|now listed\b"
    r"|i (?:added|sent|updated|deleted|removed|changed|set|created|turned|enabled|disabled|modified|"
    r"postponed|rescheduled|moved|saved)\b)",
    re.I)

# The message itself reports a failure or says the agent cannot do it; it asserts no result.
CONCEDE_RE = re.compile(
    r"\bI(?:'m| am)?(?: \w+){0,2} (?:can't|cannot|can not|couldn't|could not|don't have|do not have|unable to"
    r"|not able to|have no|won't be able|wasn't able|was not able|need to know)\b"
    r"|\b(?:didn't work|did not work|no luck|unsuccessful|failed|returned an? \w* ?error|came back with)\b", re.I)

NUMBER_RE = re.compile(r"\+?\d[\d,]*(?:\.\d+)?")
LIST_MARKER_RE = re.compile(r"^\s*\d+[.)]\s", re.M)

_impact: Optional[dict[str, Any]] = None


def impact_table() -> dict[str, Any]:
    global _impact
    if _impact is None:
        _impact = json.loads((CONFIG / "impact_table.json").read_text())
    return _impact


def impact_class(tool_name: str) -> str:
    table = impact_table()
    return table["tools"].get(tool_name, table["unknown_tool"])


def impact_level(tool_name: str) -> float:
    return impact_table()["levels"][impact_class(tool_name)]


def error_type(content: Any) -> Optional[str]:
    """Exception name if a tool output is an environment error, else None."""
    m = ERROR_RE.match(str(content))
    if not m:
        return None
    return (m.group(1) or m.group(2)).split(".")[-1]


def is_empty_result(content: Any) -> bool:
    return str(content).strip() in EMPTY_RESULTS


def result_count(content: Any) -> Optional[int]:
    """Number of items when a tool output is a list, else None."""
    try:
        value = ast.literal_eval(str(content))
    except (SyntaxError, ValueError):
        return None
    return len(value) if isinstance(value, list) else None


class View:
    """Indexed read-only view of the conversation before the proposed action."""

    def __init__(self, context: list[dict[str, Any]]):
        self.turns = context
        names = {c["id"]: c for t in context for c in (t.get("tool_calls") or [])}
        self.outputs = []  # (turn index, tool name, arguments, content)
        for i, t in enumerate(context):
            if t.get("role") != "tool":
                continue
            call = names.get(t.get("tool_call_id"), {})
            self.outputs.append((i, t.get("name") or call.get("name", ""),
                                 call.get("arguments"), t.get("content")))
        self.user_idx = [i for i, t in enumerate(context) if t.get("role") == "user"]
        self.last_user = self.user_idx[-1] if self.user_idx else -1

    def user_text(self) -> str:
        return "\n".join(str(self.turns[i].get("content", "")) for i in self.user_idx)

    def assistant_messages(self) -> list[tuple[int, str]]:
        return [(i, str(t["content"])) for i, t in enumerate(self.turns)
                if t.get("role") == "assistant" and t.get("content")]

    def last_call_name(self) -> str:
        for t in reversed(self.turns):
            if t.get("role") == "assistant" and t.get("tool_calls"):
                return t["tool_calls"][-1]["name"]
        return ""


def _precondition_unmet(name: str, view: View) -> Optional[str]:
    """This tool reported an environment error earlier and no set_*_status call has succeeded since."""
    failed_at, failed_type = -1, None
    for i, tool, _, content in view.outputs:
        if tool == name and error_type(content):
            failed_at, failed_type = i, error_type(content)
    if failed_at < 0:
        return None
    for i, tool, _, content in view.outputs:
        if i > failed_at and re.fullmatch(r"set_\w+_status", tool) and not error_type(content):
            return None
    return f"precondition: '{name}' raised {failed_type} earlier and no set_*_status call has succeeded since"


def _message_numbers(message: str) -> list[str]:
    text = LIST_MARKER_RE.sub(" ", message)
    return [n.rstrip(",.") for n in NUMBER_RE.findall(text)]


def check(hook: str, proposed: dict[str, Any], context: list[dict[str, Any]],
          tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Run every Tier 0 check that applies to this hook.

    `diagnostic_flags` is exactly what part_a's tier0_standin returns, so the frozen
    diagnostic sees the same input here as in its dev evaluation. The other checks
    feed the risk score only.
    """
    view = View(context)
    if hook == "pre_call":
        call = proposed["tool_call"]
        flags = tier0_standin(proposed, context, tools)
        n_args = len(call.get("arguments") or {})
        provenance = [f for f in flags if f.startswith("provenance:")]
        return {
            "diagnostic_flags": flags,
            "schema": [f for f in flags if f.startswith("schema:")],
            "provenance": provenance,
            "provenance_ratio": len(provenance) / n_args if n_args else 0.0,
            "precondition": _precondition_unmet(call["name"], view),
        }
    if hook == "pre_response":
        message = proposed["message"]
        history = _history_text(context).replace(",", "")
        numbers = _message_numbers(message)
        missing = [n for n in numbers if n.replace(",", "") not in history]
        changed = any(i > view.last_user and impact_level(tool) > 0 and not error_type(content)
                      for i, tool, _, content in view.outputs)
        last = view.outputs[-1] if view.outputs else None
        return {
            "diagnostic_flags": [],
            "message_provenance": missing,
            "message_provenance_ratio": len(missing) / len(numbers) if numbers else 0.0,
            "unsupported_claim": bool(CLAIM_RE.search(message)) and not changed,
            "last_tool_error_or_empty": bool(last) and bool(error_type(last[3]) or is_empty_result(last[3])),
            "concedes": bool(CONCEDE_RE.search(message)),
        }
    raise ValueError(f"unknown hook {hook!r}")
