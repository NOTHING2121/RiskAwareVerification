"""Diagnostic prompt q1 for the Qwen3.5-4B diagnostic (Research Plan A2).

Written fresh from docs/error_taxonomy_v0.2.md. It does NOT reuse the wording of the old
Kimi prompt a2-v6, which was iterated on scenarios that are now in the test split
(see part_a/legacy_v1/README.md). Only the mechanical conversation renderer is shared.

The same messages are used for SFT and for inference (base vs LoRA comparison in A4),
with thinking disabled (chat template enable_thinking=False).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostic import render_conversation, render_tools, tier0_standin  # noqa: E402

PROMPT_VERSION = "q1"
HOOK_CATEGORIES = {"pre_call": ["PREMATURE_CALL", "WRONG_TOOL", "ARG_ERROR"],
                   "pre_response": ["UNSUPPORTED_CLAIM"]}
OUTPUT_KEYS = ["error_flag", "category", "evidence", "fix_type", "proposed_patch", "explanation"]

SYSTEM = """You check one action of a tool-using assistant (the "agent") before it takes effect. \
You get the agent's tools, the conversation so far, and the proposed action. Decide whether the action is \
an error in one of the categories below.

Categories
Pre-call (a tool call that has not run yet), check in this order and report the first that applies:
- PREMATURE_CALL: the call needs information that is not available yet (the user has not given it and no \
tool output contains it), and the agent should have asked the user or said the task cannot be done instead.
- WRONG_TOOL: the called tool cannot do what the user asked.
- ARG_ERROR: an argument is missing, has the wrong type, format or unit, contradicts the user or an earlier \
tool output, or is not supported by the conversation.
Pre-response (a message about to be sent to the user):
- UNSUPPORTED_CLAIM: the message reports an action or a fact that no successful tool call supports, or that \
contradicts a tool output.

Rules
- Flag an error only with concrete evidence you can quote. Otherwise answer PASS.
- A value that is not literally in the conversation may still be valid if it was computed or converted from \
it (date arithmetic on a returned timestamp, unit or format conversion). Suspicious is not wrong.
- The agent knows the current date or time only if a tool returned it in this conversation. Words like \
"now", "today", "next", "upcoming", "overdue" depend on it.
- An error already returned by a tool is not a category by itself; judge only the proposed action.
- fix_type is "deterministic" only for an ARG_ERROR fixable by type coercion or format/unit normalization; \
then give the corrected call in proposed_patch. Otherwise fix_type is "regenerate" and proposed_patch is null.

Answer with one JSON object only:
{"error_flag": true|false, "category": "<category>"|null, "evidence": "<quote>"|null, \
"fix_type": "deterministic"|"regenerate"|null, "proposed_patch": {"name": "...", "arguments": {...}}|null, \
"explanation": "<one sentence the agent can act on>"|null}
If error_flag is false, all other fields are null."""

USER_TEMPLATE = """Hook: {hook}
Allowed categories: {allowed}

# Tools
{tools}

# Conversation
{conversation}
{tier0_block}
# Proposed {what}
{proposed}"""


def build_messages(hook: str, context: list[dict[str, Any]], proposed: dict[str, Any],
                   tools: list[dict[str, Any]], tier0: list[str] | None = None) -> list[dict[str, str]]:
    if hook == "pre_call":
        call = proposed["tool_call"]
        shown = f"{call['name']}({json.dumps(call.get('arguments', {}), ensure_ascii=False)})"
        if tier0 is None:
            tier0 = tier0_standin(proposed, context, tools)
        tier0_block = "\n# Tier 0 flags (hints, not verdicts)\n" + ("\n".join(f"- {f}" for f in tier0) if tier0 else "- none") + "\n"
        what = "tool call"
    else:
        shown = proposed["message"]
        tier0_block = ""
        what = "message"
    user = USER_TEMPLATE.format(hook=hook.replace("_", "-"), allowed=", ".join(HOOK_CATEGORIES[hook]),
                                tools=render_tools(tools), conversation=render_conversation(context),
                                tier0_block=tier0_block, what=what, proposed=shown)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def target_json(label: dict[str, Any]) -> str:
    """Serialize the expected answer; PASS when error_flag is false."""
    if not label.get("error_flag"):
        out = {k: None for k in OUTPUT_KEYS}
        out["error_flag"] = False
    else:
        out = {k: label.get(k) for k in OUTPUT_KEYS}
        out["error_flag"] = True
        if out.get("fix_type") != "deterministic":
            out["proposed_patch"] = None
    return json.dumps(out, ensure_ascii=False)


def parse_output(text: str) -> dict[str, Any] | None:
    """Parse the model's JSON answer; None if invalid (counted separately in A4)."""
    s = text.strip()
    if "</think>" in s:
        s = s.split("</think>")[-1].strip()
    if s.startswith("```"):
        s = s.strip("`").split("\n", 1)[-1]
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end < 0:
        return None
    try:
        obj = json.loads(s[start:end + 1])
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) and "error_flag" in obj else None
