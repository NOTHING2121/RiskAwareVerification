"""A3 correction module (Research Plan A3).

Two kinds of correction, applied to a step the diagnostic (A2) flagged:

1. Deterministic fix: only for unambiguous cases where the right value follows from the tool
   schema or from a fixed format, with no model call:
     * type coercion to the schema type: "true"/"false" -> bool, "3" -> 3, "2.5" -> 2.5
     * phone-number format: "(987) 654-3210" -> "+19876543210", but only when exactly one
       phone number written in the conversation (user messages or tool outputs) has the same
       digits, so the canonical spelling is copied from the conversation, never guessed
   The patched call must pass schema validation again (Tier 0 schema checks), or it is discarded.
2. Regeneration: any other flagged error. The diagnostic's explanation is sent back to the main
   agent, which produces its next step again. Only once; the result is not verified again.
   Its tokens and latency count toward verification cost.

Deterministic fixes are tried only when the diagnostic's category is ARG_ERROR.
The diagnostic's own `proposed_patch` is not applied directly. A model-written patch could change
values that are not format-only, so only the rules above produce deterministic fixes. If the
diagnostic asks for "deterministic" and no rule applies, the step is regenerated instead.

Public API:
    deterministic_fix(call, tools, context) -> (patched_call | None, [changes])
    correct(hook, event_context, diagnosis, agent_model=...) -> dict
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import diagnostic  # noqa: E402

DEFAULT_AGENT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1017"  # same main agent as the baseline


# ----------------------------------------------------------------------------- deterministic fixes

def _schema_of(name: str, tools: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    for t in tools:
        f = t.get("function", t)
        if f.get("name") == name:
            return f
    return None


def _coerce(value: Any, typ: str) -> tuple[bool, Any]:
    """Return (changed, new_value) for an unambiguous type coercion to the schema type."""
    if not isinstance(value, str):
        if typ == "number" and isinstance(value, int) and not isinstance(value, bool):
            return False, value  # an int is a valid number
        return False, value
    s = value.strip()
    if typ == "boolean" and s.lower() in ("true", "false"):
        return True, s.lower() == "true"
    if typ == "integer" and re.fullmatch(r"[+-]?\d+", s):
        return True, int(s)
    if typ == "number" and re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", s):
        return True, float(s)
    return False, value


_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _phone_from_context(value: str, context: list[dict[str, Any]]) -> Optional[str]:
    """The canonical spelling of `value`, if exactly one phone number in the conversation
    has the same digits (allowing a missing country code) and is spelled differently."""
    d = _digits(value)
    if len(d) < 7:
        return None
    text = diagnostic._history_text(context)
    cands = {m.group(0).strip() for m in _PHONE_RE.finditer(text)}
    same = {c for c in cands
            if _digits(c) == d or (_digits(c).endswith(d) and len(_digits(c)) - len(d) <= 3)}
    same.discard(value)
    if len(same) == 1:
        return same.pop()
    return None


def _schema_flags(call: dict[str, Any], tools: list[dict[str, Any]]) -> list[str]:
    return [f for f in diagnostic.tier0_standin({"tool_call": call}, [], tools)
            if f.startswith("schema:")]


def deterministic_fix(call: dict[str, Any], tools: list[dict[str, Any]],
                      context: list[dict[str, Any]]) -> tuple[Optional[dict[str, Any]], list[str]]:
    """Apply the unambiguous rules. Returns (patched call, list of changes) or (None, [])."""
    schema = _schema_of(call["name"], tools)
    if schema is None:
        return None, []
    props = (schema.get("parameters") or {}).get("properties") or {}
    args = dict(call.get("arguments") or {})
    changes = []
    for k, v in list(args.items()):
        spec = props.get(k)
        if spec is None:
            continue
        changed, nv = _coerce(v, spec.get("type", ""))
        if changed:
            args[k] = nv
            changes.append(f"{k}: {json.dumps(v)} -> {json.dumps(nv)} (schema type {spec.get('type')})")
            continue
        if isinstance(v, str) and "phone" in k.lower() and spec.get("type") == "string":
            canon = _phone_from_context(v, context)
            if canon is not None:
                args[k] = canon
                changes.append(f"{k}: {json.dumps(v)} -> {json.dumps(canon)} (spelling used in the conversation)")
    if not changes:
        return None, []
    patched = {"name": call["name"], "arguments": args}
    if _schema_flags(patched, tools):  # must re-validate against the schema
        return None, []
    return patched, changes


# ----------------------------------------------------------------------------- regeneration

FEEDBACK_TEMPLATE = """A verifier checked your next step before it took effect and rejected it.

Rejected step (it was NOT {not_done}):
{rejected}

Verifier's finding ({category}):
{explanation}

Decide your next step again, taking this finding into account. You may call a tool or reply to \
the user. Do not mention the verifier to the user."""


def _to_openai_messages(context: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Event context (ToolSandbox-style tool calls) -> OpenAI chat messages."""
    out = []
    for m in context:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content"),
                        "tool_calls": [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"],
                                                     "arguments": json.dumps(c["arguments"], ensure_ascii=False)}}
                                       for c in m["tool_calls"]]})
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": str(m.get("content", ""))})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


def _parse_args(s: Any) -> Any:
    if isinstance(s, dict):
        return s
    try:
        return json.loads(s or "{}")
    except json.JSONDecodeError:
        return {"_unparsed": s}


_agent_client = None


def _agent(model: str):
    global _agent_client
    if _agent_client is None:
        from scripts.sail_roles import make_client  # noqa: WPS433 (needs ToolSandbox installed)
        _agent_client = make_client(model)
    return _agent_client


def regenerate(hook: str, event_context: dict[str, Any], diagnosis: dict[str, Any],
               model: str = DEFAULT_AGENT_MODEL) -> dict[str, Any]:
    from scripts.sail_roles import _create, _retry  # noqa: WPS433

    proposed = event_context["proposed"]
    if hook == "pre_call":
        c = proposed["tool_call"]
        rejected, not_done = f"tool call {diagnostic._fmt_call(c['name'], c['arguments'])}", "executed"
    else:
        rejected, not_done = f"reply to the user:\n{proposed['message']}", "sent"
    feedback = FEEDBACK_TEMPLATE.format(
        not_done=not_done, rejected=rejected, category=diagnosis.get("category") or "error",
        explanation=diagnosis.get("explanation") or diagnosis.get("evidence") or "(no explanation)")
    messages = _to_openai_messages(event_context.get("context") or [])
    messages.append({"role": "system", "content": feedback})

    t0 = time.time()
    resp = _retry(_create)(_agent(model), model, messages, event_context.get("tools") or None)
    latency_ms = int((time.time() - t0) * 1000)
    msg = resp.choices[0].message
    calls = [{"name": tc.function.name, "arguments": _parse_args(tc.function.arguments)}
             for tc in msg.tool_calls or []]
    output: dict[str, Any] = {"tool_calls": calls} if calls else {"message": msg.content or ""}
    usage = resp.usage
    return {"output": output, "feedback": feedback,
            "cost": {"input_tokens": getattr(usage, "prompt_tokens", None),
                     "output_tokens": getattr(usage, "completion_tokens", None),
                     "latency_ms": latency_ms, "calls": 1}}


# ----------------------------------------------------------------------------- entry point

NO_COST = {"input_tokens": 0, "output_tokens": 0, "latency_ms": 0, "calls": 0}


def correct(hook: str, event_context: dict[str, Any], diagnosis: dict[str, Any],
            agent_model: str = DEFAULT_AGENT_MODEL) -> dict[str, Any]:
    """Correct a step the diagnostic flagged.

    Returns {"applied": "none" | "deterministic" | "regenerate",
             "output": {"tool_calls": [...]} | {"message": str},   # what replaces the step
             "changes": [...], "cost": {...}, "feedback": str | None}
    """
    proposed = event_context["proposed"]
    if not diagnosis.get("error_flag"):
        out = ({"tool_calls": [proposed["tool_call"]]} if hook == "pre_call"
               else {"message": proposed["message"]})
        return {"applied": "none", "output": out, "changes": [], "cost": dict(NO_COST), "feedback": None}
    # deterministic fixes only for argument errors: if the diagnostic found another problem
    # (e.g. the call is premature), fixing the argument format would leave that problem in place
    if hook == "pre_call" and diagnosis.get("category") == "ARG_ERROR":
        patched, changes = deterministic_fix(proposed["tool_call"], event_context.get("tools") or [],
                                             event_context.get("context") or [])
        if patched is not None:
            return {"applied": "deterministic", "output": {"tool_calls": [patched]},
                    "changes": changes, "cost": dict(NO_COST), "feedback": None}
    r = regenerate(hook, event_context, diagnosis, model=agent_model)
    return {"applied": "regenerate", "output": r["output"], "changes": [], "cost": r["cost"],
            "feedback": r["feedback"]}
