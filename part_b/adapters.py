"""Conversions between ToolSandbox's OpenAI-format objects and Part A's event format.

The frozen diagnostic was evaluated on contexts produced by part_a/scripts/make_events.py
from saved conversations. The context built here from the live `openai_messages` goes
through the same `strip_details`, and scripts/check_parity.py verifies the two agree.
"""
from __future__ import annotations

import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "part_a"))
sys.path.insert(0, str(ROOT / "part_a/scripts"))
from make_events import strip_details  # noqa: E402

from tier0 import CLAIM_RE  # noqa: E402

FACT_RE = re.compile(
    r"\d{2}|\b\d{1,2}\s*(?:am|pm)\b|\b(?:noon|midnight)\b|\b\d{1,2}[/-]\d{1,2}\b|"
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+\d{1,2}\b", re.I)


def to_context(openai_messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Conversation so far, in the shape diagnose() and correct() expect."""
    return strip_details(openai_messages)


def parse_arguments(raw: Any) -> Any:
    """Tool-call arguments as a dict. Unparseable JSON is kept as the raw string so Tier 0 can flag it."""
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {"_unparsed": raw}
    return value if isinstance(value, dict) else {"_unparsed": raw}


def to_proposed(message: Any) -> tuple[Optional[str], dict[str, Any], list[dict[str, Any]]]:
    """(hook, proposed action, parallel calls dropped) for a model output.

    Only the first tool call is kept (B4): the agent sees its result before choosing the next step.
    """
    calls = message.tool_calls or []
    if calls:
        first, rest = calls[0], calls[1:]
        dropped = [{"name": c.function.name, "arguments": parse_arguments(c.function.arguments)} for c in rest]
        return "pre_call", {"tool_call": {"name": first.function.name,
                                          "arguments": parse_arguments(first.function.arguments)}}, dropped
    return "pre_response", {"message": message.content or ""}, []


def is_response_event(context: list[dict[str, Any]], text: str) -> bool:
    """A text message is a pre-response event if a tool call has already been made in this
    trajectory (same rule as make_events.py) or it uses completion-claim wording.
    Plain clarification questions before any tool use are not events."""
    made_call = any(t.get("role") == "assistant" and t.get("tool_calls") for t in context)
    return bool(text) and (made_call or bool(CLAIM_RE.search(text) or FACT_RE.search(text)))


def write_back(message: Any, action: dict[str, Any], keep_id: Optional[str] = None) -> None:
    """Make the model output carry `action`: {"tool_call": {name, arguments}} or {"message": str}.

    `message` is the ChatCompletionMessage that respond() will read. A replaced call gets a
    fresh id that is a valid Python identifier (ToolSandbox turns the id into a variable name).
    """
    from openai.types.chat.chat_completion_message_tool_call import ChatCompletionMessageToolCall

    if "tool_call" in action:
        call = action["tool_call"]
        message.content = None
        message.tool_calls = [ChatCompletionMessageToolCall(
            id=keep_id or "call_" + uuid.uuid4().hex, type="function",
            function={"name": call["name"], "arguments": json.dumps(call["arguments"])})]
    else:
        message.content = action["message"]
        message.tool_calls = None
