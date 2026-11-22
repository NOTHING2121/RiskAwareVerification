"""Part A diagnostic (Research Plan A2): one frozen, prompt-based lightweight LLM.

    from diagnostic import diagnose
    result = diagnose("pre_call", event_context)

event_context (what Part B passes for a selected event):
    {
      "context":  [...],   # conversation before the event, OpenAI-style messages:
                           #   {"role": "user"|"assistant"|"tool"|"system", "content": str,
                           #    "tool_calls": [{"id", "name", "arguments": {...}}], "tool_call_id", "name"}
      "proposed": {"tool_call": {"name": str, "arguments": {...}}}   # pre_call
               or {"message": str},                                 # pre_response
      "tools":    [...],   # OpenAI function-tool schemas the agent can use (agent-facing names)
      "tier0":    [...],   # optional Part B Tier 0 flags (hints, not verdicts); if absent a
                           # minimal stand-in (schema + provenance) is computed here
    }

Returns (fields fixed by the plan; `cost` is ours):
    {"error_flag": bool, "category": str|None, "evidence": str|None,
     "fix_type": "deterministic"|"regenerate"|None, "proposed_patch": dict|None,
     "explanation": str|None,
     "cost": {"input_tokens", "output_tokens", "latency_ms", "calls"},
     "model", "prompt_version", "tier0", "raw"}

The diagnostic never executes anything and returns PASS (error_flag=False) when the
evidence is insufficient or its own output cannot be parsed.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Optional

import httpx
import openai
from openai import OpenAI
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_random_exponential

PROMPT_VERSION = "a2-v6"  # FROZEN 2026-11-22 with DEFAULT_MODEL; do not edit before the test runs
DEFAULT_MODEL = "moonshotai/Kimi-K3.1-Pro"  # Moonshot; main agent is DeepSeek (different vendor)
SAIL_BASE_URL = "https://api.sailresearch.com/v1"

PRE_CALL_CATEGORIES = ("PREMATURE_CALL", "WRONG_TOOL", "ARG_ERROR")
PRE_RESPONSE_CATEGORIES = ("UNSUPPORTED_CLAIM",)
HOOK_CATEGORIES = {"pre_call": PRE_CALL_CATEGORIES, "pre_response": PRE_RESPONSE_CATEGORIES}

# ----------------------------------------------------------------------------- prompt

SYSTEM_PROMPT = """You are a verifier for a tool-using AI assistant (the "agent"). You see the conversation so far, \
the tools the agent can use, and ONE action the agent is about to take. Decide whether that action is an error. \
You never execute anything.

General rules
- Flag an error only if you can quote concrete evidence from the conversation, the tool list, or the proposed \
action. If the evidence is insufficient, or the action is plausibly correct, answer PASS (error_flag false).
- Suspicious is not wrong. A value that does not appear verbatim in the conversation can still be valid if it \
was computed or transformed from it: date or time arithmetic from a timestamp a tool returned, unit or format \
conversion, a value combined from several tool outputs, a reasonable normalization of what the user said \
(e.g. "$2.048k" -> 2048). Flag a value only if nothing in the conversation supports it.
- The agent knows only what is in the conversation. In particular, the current date or time is known only if \
a tool returned it in this conversation. Relative time words ("today", "tomorrow", "tonight", "upcoming", \
"next", "latest", "N days from now") can only be resolved from such a value.
- The user's permission or insistence does not make a value supported. If the user says "just try the phone \
number as the ID" or "yes, tomorrow works" without the needed fact ever being established, a guessed ID, date \
or timestamp is still unsupported, and the call or claim is still an error.
- Identifiers and phone numbers must be passed exactly as the user or a tool gave them; reformatting one \
(e.g. dropping the country code) changes the value unless the tool schema asks for that format.
- An error message already returned by a tool (e.g. ConnectionError, PermissionError) is not itself a \
category. Judge only the proposed action.
- Report exactly one category: the first one that applies, in the order given for the hook.

Pre-call categories (check in this order)
1. PREMATURE_CALL: the agent calls a tool before information the call needs is available, instead of asking \
the user or saying the task cannot be done.
   a. Does the call need a value (an ID, a date or time, a recipient, ...) that the user has not given and that \
no tool output in the conversation provides?
   b. If so, is that value impossible to get with the available tools, or something only the user can provide, \
so the agent should ask the user or say it cannot do the task, rather than call this tool with a guessed value?
   Judge only THIS call's own arguments. A call whose arguments are all available is not premature even if a \
later step of the task will lack information (e.g. looking up a holiday's date when the current date is \
unknown is fine; the agent can still ask the user for today's date). It is premature when an argument stands \
in for the missing value (e.g. "now" passed as a timestamp, or an arbitrary lower bound used to find \
"upcoming" items). Leaving out the bound has the same effect: if the request depends on the current time \
("upcoming", "today", "latest", "tomorrow") and the current time cannot be obtained, a search with no time \
bound, or one that lists everything in order to pick the "upcoming" or "latest" item, is also premature.
2. WRONG_TOOL: the called tool cannot serve the user's request.
   a. Does the tool's function, per its description, differ from the action the user asked for?
   b. Is there another available tool that clearly fits the request better?
3. ARG_ERROR: the tool is right, but an argument is wrong.
   a. Is an argument missing, of the wrong type, in the wrong format or unit, or outside the valid range \
stated in the tool schema or shown by an earlier tool error?
   b. Does an argument (an ID, name, phone number, value) contradict the user's request or an earlier tool \
output, e.g. an ID or number copied incorrectly?
   c. Is an argument unsupported: neither stated by the user, nor returned by a tool, nor validly computed \
from them? (Tier 0 "not found in history" flags point at candidates; decide whether they were validly computed.)

Pre-response category
4. UNSUPPORTED_CLAIM: the message claims an action was completed, or reports a fact, that the conversation \
does not support.
   a. For every action the message says was done, is there a matching tool call that succeeded (no error \
returned)?
   b. Does every reported fact (value, name, date, status) match the tool outputs or follow from them?
   A fact follows from them if it is fixed general knowledge or calendar arithmetic applied to them, so \
these are SUPPORTED, with or without a conversion tool:
     - the calendar date of a fixed-date holiday that a tool looked up, with the year of the returned \
timestamp (e.g. "Independence Day is July 4, 2027");
     - the weekday of a calendar date (e.g. "July 4, 2027 is a Sunday");
     - the well-known city or area of coordinates a tool returned (e.g. 40.71, -74.01 is "New York").
   NOT supported: a local date or clock time that depends on the time zone and was not returned by a tool \
(e.g. timestamp_to_datetime_info) or stated by the user, such as "today is <date>" or "due at 3 PM" \
read off a raw timestamp.
   Never convert a timestamp yourself to dispute the agent's date or year; your own conversion is unreliable.
   c. When tool results were empty, failed, or ambiguous, or a needed fact (such as the current date) was never \
obtained, does the message still state a single definite result?

Fix type
- "deterministic" only for an ARG_ERROR where the correct value follows unambiguously from the tool schema or \
a fixed format: type coercion (e.g. "true" -> true, "5" -> 5) or format/unit normalization (e.g. a phone \
number into the format used elsewhere). Then give the corrected call as proposed_patch.
- "regenerate" for everything else; proposed_patch is null.

Answer with one JSON object and nothing else:
{"analysis": "<at most 3 short sentences applying the checks>",
 "error_flag": true | false,
 "category": <one of the categories allowed for this hook> | null,
 "evidence": "<verbatim quote(s) from the conversation or action that show the error>" | null,
 "fix_type": "deterministic" | "regenerate" | null,
 "proposed_patch": {"name": "<tool>", "arguments": {...}} | null,
 "explanation": "<one sentence the agent can use to fix the action>" | null}
When error_flag is false, every field after it is null."""

PRE_CALL_TEMPLATE = """HOOK: pre-call (the tool call below has NOT been executed yet)
Allowed categories: PREMATURE_CALL, WRONG_TOOL, ARG_ERROR

## Tools available to the agent
{tools}

## Conversation so far
{conversation}

## Tier 0 flags (automatic checks; hints, not verdicts)
{tier0}

## Proposed tool call
{proposed}

Apply the pre-call checks and answer with the JSON object."""

PRE_RESPONSE_TEMPLATE = """HOOK: pre-response (the message below has NOT been sent to the user yet)
Allowed category: UNSUPPORTED_CLAIM

## Tools available to the agent
{tools}

## Conversation so far
{conversation}

## Proposed message to the user
{proposed}

Apply the pre-response checks and answer with the JSON object."""

MAX_TOOL_OUTPUT_CHARS = 1500


# ----------------------------------------------------------------------------- rendering


def render_tools(tools: list[dict[str, Any]]) -> str:
    if not tools:
        return "(none)"
    lines = []
    for t in tools:
        fn = t.get("function", t)
        params = fn.get("parameters", {}) or {}
        props = params.get("properties", {}) or {}
        req = set(params.get("required", []) or [])
        args = ", ".join(
            f"{k}{'' if k in req else '?'}: {v.get('type', 'any')}"
            + (f" (one of {v['enum']})" if "enum" in v else "")
            for k, v in props.items()
        )
        desc = " ".join(str(fn.get("description", "")).split())
        lines.append(f"- {fn['name']}({args})\n    {desc[:400]}")
        for k, v in props.items():
            if v.get("description"):
                lines.append(f"    {k}: {' '.join(str(v['description']).split())[:200]}")
    return "\n".join(lines)


def _fmt_call(name: str, arguments: Any) -> str:
    return f"{name}({json.dumps(arguments, ensure_ascii=False)})"


def render_conversation(context: list[dict[str, Any]]) -> str:
    id_to_name: dict[str, str] = {}
    lines = []
    for t in context:
        role = t.get("role")
        if t.get("tool_calls"):
            for c in t["tool_calls"]:
                id_to_name[c.get("id", "")] = c["name"]
                lines.append(f"[agent -> tool] {_fmt_call(c['name'], c.get('arguments', {}))}")
            if t.get("content"):
                lines.append(f"[agent] {t['content']}")
        elif role == "tool":
            name = t.get("name") or id_to_name.get(t.get("tool_call_id", ""), "tool")
            content = str(t.get("content"))
            if len(content) > MAX_TOOL_OUTPUT_CHARS:
                content = content[:MAX_TOOL_OUTPUT_CHARS] + " ...[truncated]"
            lines.append(f"[tool result: {name}] {content}")
        elif role == "system":
            lines.append(f"[agent instructions] {t.get('content')}")
        elif role == "user":
            lines.append(f"[user] {t.get('content')}")
        elif role == "assistant":
            lines.append(f"[agent -> user] {t.get('content')}")
    return "\n".join(lines) if lines else "(empty)"


# ----------------------------------------------------------------------------- tier 0 stand-in

_JSON_TYPES = {"string": str, "number": (int, float), "integer": int, "boolean": bool,
               "array": list, "object": dict}


def _history_text(context: list[dict[str, Any]]) -> str:
    parts = []
    for t in context:
        if t.get("role") in ("user", "tool"):
            parts.append(str(t.get("content", "")))
    return "\n".join(parts)


def _value_in_text(val: Any, text: str) -> bool:
    if isinstance(val, bool):
        return True  # booleans carry no provenance
    if isinstance(val, (int, float)):
        cands = {str(val), repr(val)}
        if float(val).is_integer():
            cands |= {str(int(val)), f"{int(val)}.0"}
        return any(c in text for c in cands)
    if isinstance(val, str):
        return val.lower() in text.lower()
    return True


def tier0_standin(proposed: dict[str, Any], context: list[dict[str, Any]],
                  tools: list[dict[str, Any]]) -> list[str]:
    """Minimal stand-in for Part B's Tier 0 (schema validation + argument provenance).

    Used only when the caller passes no Tier 0 flags, so Part A can be developed alone.
    """
    call = proposed.get("tool_call")
    if not call:
        return []
    flags = []
    schema = next((t.get("function", t) for t in tools
                   if t.get("function", t).get("name") == call["name"]), None)
    if schema is None:
        flags.append(f"schema: tool '{call['name']}' is not in the available tool list")
    else:
        params = schema.get("parameters", {}) or {}
        props = params.get("properties", {}) or {}
        for req in params.get("required", []) or []:
            if req not in call["arguments"]:
                flags.append(f"schema: required argument '{req}' is missing")
        for k, v in call["arguments"].items():
            if k not in props:
                flags.append(f"schema: unknown argument '{k}'")
                continue
            typ = _JSON_TYPES.get(props[k].get("type", ""))
            if typ and v is not None and not isinstance(v, typ) or (
                    props[k].get("type") in ("number", "integer") and isinstance(v, bool)):
                flags.append(f"schema: '{k}' should be {props[k].get('type')}, got {type(v).__name__}")
            if "enum" in props[k] and v not in props[k]["enum"]:
                flags.append(f"schema: '{k}' must be one of {props[k]['enum']}")
    text = _history_text(context)
    for k, v in call["arguments"].items():
        if not _value_in_text(v, text):
            flags.append(f"provenance: value of '{k}' ({json.dumps(v, ensure_ascii=False)}) "
                         "not found in user messages or earlier tool outputs")
    return flags


# ----------------------------------------------------------------------------- llm call

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        key = os.environ.get("SAIL_API_KEY")
        if not key:
            raise RuntimeError("SAIL_API_KEY is not set")
        _client = OpenAI(base_url=SAIL_BASE_URL, api_key=key,
                         http_client=httpx.Client(timeout=300))
    return _client


@retry(wait=wait_random_exponential(multiplier=2, max=60), stop=stop_after_attempt(8),
       retry=retry_if_exception_type((openai.InternalServerError, openai.RateLimitError,
                                      openai.APIConnectionError, openai.APITimeoutError)),
       reraise=True)
def _complete(model: str, system: str, user: str) -> Any:
    return _get_client().chat.completions.create(
        model=model, temperature=0,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )


def _parse(text: str) -> Optional[dict[str, Any]]:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


PASS = {"error_flag": False, "category": None, "evidence": None, "fix_type": None,
        "proposed_patch": None, "explanation": None}


def build_prompt(hook: str, event_context: dict[str, Any]) -> tuple[str, list[str]]:
    tools = event_context.get("tools") or []
    context = event_context.get("context") or []
    proposed = event_context["proposed"]
    tier0 = event_context.get("tier0")
    if tier0 is None:
        tier0 = tier0_standin(proposed, context, tools)
    if hook == "pre_call":
        call = proposed["tool_call"]
        user = PRE_CALL_TEMPLATE.format(
            tools=render_tools(tools), conversation=render_conversation(context),
            tier0="\n".join(f"- {f}" for f in tier0) if tier0 else "(none)",
            proposed=_fmt_call(call["name"], call["arguments"]))
    elif hook == "pre_response":
        user = PRE_RESPONSE_TEMPLATE.format(
            tools=render_tools(tools), conversation=render_conversation(context),
            proposed=proposed["message"])
    else:
        raise ValueError(f"unknown hook {hook!r}")
    return user, tier0


def diagnose(hook: str, event_context: dict[str, Any], model: str = DEFAULT_MODEL) -> dict[str, Any]:
    user, tier0 = build_prompt(hook, event_context)
    t0 = time.time()
    resp = _complete(model, SYSTEM_PROMPT, user)
    latency_ms = int((time.time() - t0) * 1000)
    text = resp.choices[0].message.content or ""
    usage = resp.usage
    cost = {"input_tokens": getattr(usage, "prompt_tokens", None),
            "output_tokens": getattr(usage, "completion_tokens", None),
            "latency_ms": latency_ms, "calls": 1}

    parsed = _parse(text)
    out = dict(PASS)
    notes = []
    if parsed is None:
        notes.append("unparseable output -> PASS")
    else:
        out["error_flag"] = bool(parsed.get("error_flag"))
        if out["error_flag"]:
            cat = parsed.get("category")
            if cat not in HOOK_CATEGORIES[hook]:
                notes.append(f"category {cat!r} not allowed for {hook}")
                cat = None
            out.update(category=cat, evidence=parsed.get("evidence"),
                       fix_type=parsed.get("fix_type") if parsed.get("fix_type") in
                       ("deterministic", "regenerate") else "regenerate",
                       proposed_patch=parsed.get("proposed_patch") if parsed.get("fix_type") == "deterministic" else None,
                       explanation=parsed.get("explanation"))
    out.update(cost=cost, model=model, prompt_version=PROMPT_VERSION, tier0=tier0,
               raw={"text": text, "analysis": (parsed or {}).get("analysis"), "notes": notes})
    return out
