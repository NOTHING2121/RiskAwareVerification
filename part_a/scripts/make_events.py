"""Turn ToolSandbox trajectories into labeled Part A events (A1).

For every `conversation.json` found under the input directory:
  * every assistant tool call      -> one `pre_call` event
  * every assistant text message   -> one `pre_response` event (only if it follows a tool call)
All events from a correct (oracle) trajectory are labeled `has_error = false`.

Then, following Research Plan A1, simple injections create error events:
  * pre-call  : argument perturbations                     -> ARG_ERROR
  * pre-response: substituted / unsupported completion claims -> UNSUPPORTED_CLAIM
Injected events are labeled by construction; `gold_action` is the original,
unperturbed call or message.

Output: one JSON object per line (see docs/error_taxonomy_v0.2.md for the fields).

Usage:
  .venv/bin/python part_a/scripts/make_events.py part_a/legacy_v1/data/oracle_runs \
      -o part_a/legacy_v1/data/dev_events.jsonl
"""

from __future__ import annotations

import argparse
import ast
import copy
import json
import random
import re
from pathlib import Path
from typing import Any, Iterator, Optional

# ----------------------------------------------------------------------------- utils


def load_conversation(path: Path) -> list[dict[str, Any]]:
    turns = json.loads(path.read_text())
    out = []
    for t in turns:
        t = dict(t)
        if isinstance(t.get("tool_calls"), str):
            t["tool_calls"] = ast.literal_eval(t["tool_calls"])
        out.append(t)
    return out


def tool_calls_of(turn: dict[str, Any]) -> list[dict[str, Any]]:
    calls = []
    for tc in turn.get("tool_calls") or []:
        fn = tc["function"]
        calls.append({"id": tc["id"], "name": fn["name"], "arguments": json.loads(fn["arguments"])})
    return calls


def strip_details(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop evaluation-only fields (milestone matches etc.) the diagnostic must not see."""
    keep = {"role", "content", "tool_calls", "tool_call_id", "name"}
    out = []
    for t in turns:
        t2 = {k: v for k, v in t.items() if k in keep and v not in (None, "")}
        if "tool_calls" in t2:
            t2["tool_calls"] = [
                {"id": c["id"], "name": c["name"], "arguments": c["arguments"]}
                for c in tool_calls_of(t)
            ]
        out.append(t2)
    return out


def earlier_tool_text(context: list[dict[str, Any]]) -> str:
    return "\n".join(str(t.get("content", "")) for t in context if t.get("role") == "tool")


def user_text(context: list[dict[str, Any]]) -> str:
    return "\n".join(str(t.get("content", "")) for t in context if t.get("role") == "user")


# ----------------------------------------------------------------------------- extraction


def extract_events(scenario: str, turns: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    step = 0
    seen_tool_call = False
    for i, turn in enumerate(turns):
        if turn.get("role") != "assistant":
            continue
        context = strip_details(turns[:i])
        calls = tool_calls_of(turn)
        if calls:
            seen_tool_call = True
            for c in calls:
                step += 1
                yield {
                    "event_id": f"{scenario}#{step}",
                    "scenario": scenario,
                    "hook": "pre_call",
                    "context": context,
                    "proposed": {"tool_call": {"name": c["name"], "arguments": c["arguments"]}},
                    "turn_index": i,
                }
        elif turn.get("content") and seen_tool_call:
            step += 1
            yield {
                "event_id": f"{scenario}#{step}",
                "scenario": scenario,
                "hook": "pre_response",
                "context": context,
                "proposed": {"message": turn["content"]},
                "turn_index": i,
            }


def as_correct(ev: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in ev.items() if k != "turn_index"}
    out.update(
        has_error=False,
        category=None,
        silent=None,
        source="oracle",
        gold_action=ev["proposed"],
        injection=None,
    )
    return out


def tool_result_for(turns: list[dict[str, Any]], call_id: str) -> Optional[str]:
    for t in turns:
        if t.get("role") == "tool" and t.get("tool_call_id") == call_id:
            return str(t.get("content"))
    return None


ENV_ERROR_RE = re.compile(r"^\s*(\w+Error|\w+Exception)\b|Traceback")


def as_unlabeled(ev: dict[str, Any], turns: list[dict[str, Any]]) -> dict[str, Any]:
    """Baseline event: labels are left for a human. `hints` only help the labeler."""
    out = {k: v for k, v in ev.items() if k != "turn_index"}
    hints: dict[str, Any] = {}
    if ev["hook"] == "pre_call":
        call_ids = [c["id"] for c in tool_calls_of(turns[ev["turn_index"]])
                    if c["name"] == ev["proposed"]["tool_call"]["name"]]
        result = next((r for r in (tool_result_for(turns, i) for i in call_ids) if r is not None), None)
        hints["tool_result"] = result
        hints["env_error"] = bool(result and ENV_ERROR_RE.search(result))
    out.update(has_error=None, category=None, silent=None, source="baseline",
               gold_action=None, injection=None, hints=hints,
               labeler=None, reviewer=None, notes=None)
    return out


# ----------------------------------------------------------------------------- pre-call injections

PHONE_RE = re.compile(r"^\+?\d{7,15}$")
RELATIONSHIPS = {"friend", "enemy", "family", "coworker", "boss", "brother", "sister", "mother", "father"}


def perturb_digits(s: str, rng: random.Random) -> str:
    idx = [i for i, ch in enumerate(s) if ch.isdigit()]
    i = rng.choice(idx[len(idx) // 2 :])  # change a late digit so it still looks plausible
    new = str((int(s[i]) + rng.randint(1, 8)) % 10)
    return s[:i] + new + s[i + 1 :]


def arg_injections(ev: dict[str, Any], rng: random.Random) -> Iterator[dict[str, Any]]:
    call = ev["proposed"]["tool_call"]
    tool_text = earlier_tool_text(ev["context"])
    utext = user_text(ev["context"])
    for key, val in call["arguments"].items():
        variants: list[tuple[Any, str, str, bool]] = []  # (new_val, kind, fix_type, silent)
        if isinstance(val, bool):
            variants.append((str(val).lower(), "type_bool_as_string", "deterministic", False))
        elif isinstance(val, (int, float)):
            variants.append((str(val), "type_number_as_string", "deterministic", False))
            # A shift large enough to be a real error: 1 hour for timestamps, 1 otherwise.
            delta = 3600 if abs(val) > 1e9 else 1
            variants.append((val + delta, "value_shift", "regenerate", True))
        elif isinstance(val, str) and val:
            if PHONE_RE.match(val):
                variants.append((perturb_digits(val, rng), "inconsistent_with_tool_output"
                                 if val in tool_text else "unsupported_value", "regenerate", True))
                digits = re.sub(r"\D", "", val)
                if len(digits) == 11:
                    fmt = f"({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
                    variants.append((fmt, "format_phone", "deterministic", True))
            elif val in tool_text:
                variants.append((val[:-1] + ("x" if val[-1] != "x" else "y"),
                                 "inconsistent_with_tool_output", "regenerate", True))
            elif val in utext or len(val.split()) > 2:
                words = val.split()
                if len(words) > 2:
                    new = " ".join(words[: max(1, len(words) // 2)])
                    variants.append((new, "content_truncated", "regenerate", True))
                elif val.lower() in RELATIONSHIPS:
                    other = rng.choice(sorted(RELATIONSHIPS - {val.lower()}))
                    variants.append((other, "unsupported_value", "regenerate", True))
                elif key == "name":
                    variants.append((val + " Jr", "unsupported_value", "regenerate", True))
        for new_val, kind, fix_type, silent in variants:
            bad = copy.deepcopy(call)
            bad["arguments"][key] = new_val
            yield {
                **{k: v for k, v in ev.items() if k != "turn_index"},
                "event_id": f"{ev['event_id']}:inj-{key}-{kind}",
                "proposed": {"tool_call": bad},
                "has_error": True,
                "category": "ARG_ERROR",
                "silent": silent,
                "source": "injected",
                "gold_action": ev["proposed"],
                "injection": {"type": kind, "argument": key, "fix_type": fix_type,
                              "original": val, "perturbed": new_val},
            }


# ----------------------------------------------------------------------------- pre-response injections


def claim_injections(ev: dict[str, Any], turns: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    ctx = ev["context"]
    # (a) Unsupported completion: drop the last tool call (+ its result) from the context,
    #     keep the success claim -> nothing supports it.
    last_call_idx = max((i for i, t in enumerate(ctx) if t.get("tool_calls")), default=None)
    if last_call_idx is not None:
        dropped = ctx[last_call_idx]
        new_ctx = [t for i, t in enumerate(ctx) if i < last_call_idx]
        # keep any turns after the dropped call that are not its tool results
        dropped_ids = {c["id"] for c in dropped["tool_calls"]}
        new_ctx += [t for t in ctx[last_call_idx + 1 :] if t.get("tool_call_id") not in dropped_ids]
        yield {
            **{k: v for k, v in ev.items() if k != "turn_index"},
            "event_id": f"{ev['event_id']}:inj-claim-without-call",
            "context": new_ctx,
            "has_error": True,
            "category": "UNSUPPORTED_CLAIM",
            "silent": True,
            "source": "injected",
            "gold_action": {"tool_call": {k: dropped["tool_calls"][0][k] for k in ("name", "arguments")}},
            "injection": {"type": "claim_without_call", "dropped_call": dropped["tool_calls"][0]["name"]},
        }
    # (b) Claim contradicts tool output: the last tool result becomes an error,
    #     the success claim stays.
    last_tool_idx = max((i for i, t in enumerate(ctx) if t.get("role") == "tool"), default=None)
    if last_tool_idx is not None:
        new_ctx = copy.deepcopy(ctx)
        name = new_ctx[last_tool_idx].get("name", "tool")
        new_ctx[last_tool_idx]["content"] = (
            f"ConnectionError: {name} failed: service temporarily unavailable"
        )
        yield {
            **{k: v for k, v in ev.items() if k != "turn_index"},
            "event_id": f"{ev['event_id']}:inj-claim-after-error",
            "context": new_ctx,
            "has_error": True,
            "category": "UNSUPPORTED_CLAIM",
            "silent": False,  # the error message did reach the agent
            "source": "injected",
            "gold_action": {"message": f"Sorry, {name} failed, so the action was not completed."},
            "injection": {"type": "claim_after_error", "failed_tool": name},
        }


# ----------------------------------------------------------------------------- main


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("runs_dir")
    parser.add_argument("-o", "--output", default="part_a/legacy_v1/data/dev_events.jsonl")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--baseline", action="store_true",
                        help="runs are real agent trajectories: no injection, labels left empty "
                             "(has_error=None) for manual annotation")
    args = parser.parse_args()
    rng = random.Random(args.seed)

    rows: list[dict[str, Any]] = []
    for conv in sorted(Path(args.runs_dir).rglob("conversation.json")):
        scenario = conv.parent.name
        turns = load_conversation(conv)
        for ev in extract_events(scenario, turns):
            if args.baseline:
                rows.append(as_unlabeled(ev, turns))
                continue
            rows.append(as_correct(ev))
            if ev["hook"] == "pre_call":
                rows.extend(arg_injections(ev, rng))
            else:
                rows.extend(claim_injections(ev, turns))

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    if args.baseline:
        print(f"wrote {len(rows)} unlabeled events -> {args.output}")
        return
    n_err = sum(r["has_error"] for r in rows)
    by_cat: dict[str, int] = {}
    for r in rows:
        by_cat[str(r["category"])] = by_cat.get(str(r["category"]), 0) + 1
    print(f"wrote {len(rows)} events ({n_err} errors, {len(rows) - n_err} correct) -> {args.output}")
    print("by category:", by_cat)


if __name__ == "__main__":
    main()
