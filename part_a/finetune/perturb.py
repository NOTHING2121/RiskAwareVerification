"""One-change perturbations for diagnostic training / held-out recall (Research Plan A2).

Each perturbation changes ONLY the proposed action (one tool call or one response claim);
the conversation history stays exactly as it was. The original action is the reference
correction (gold_action). Labels are by construction.

Pre-call:  type_coercion, copy_error, id_swap, timestamp_shift, drop_required   -> ARG_ERROR
           wrong_tool_existing, wrong_tool_nonexistent                         -> WRONG_TOOL
           premature_time (only when no clock tool and no clock value)         -> PREMATURE_CALL
Pre-response: number_change, name_change, extra_action, success_after_error    -> UNSUPPORTED_CLAIM
Benign (stays correct, looks suspicious): benign_rounding                       -> PASS
"""

from __future__ import annotations

import ast
import copy
import json
import random
import re
from typing import Any, Iterator

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ENV_ERROR_RE = re.compile(r"^\s*'?(\w+Error|\w+Exception)\b")
NUM_RE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")
CLOCK_TOOL = "get_current_timestamp"
STATE_CHANGING_PHRASES = {
    "set_wifi_status": "I also turned your Wi-Fi off.",
    "set_cellular_service_status": "I also turned cellular service off.",
    "set_location_service_status": "I also turned location services off.",
    "set_low_battery_mode_status": "I also turned on Low Battery Mode to save power.",
    "add_reminder": "I've also added a reminder for this.",
    "remove_reminder": "I also removed your other reminders.",
    "modify_reminder": "I also moved your reminder to tomorrow.",
    "send_message_with_phone_number": "I've also texted them to let them know.",
    "add_contact": "I've also saved this as a new contact.",
    "remove_contact": "I also removed the old contact entry.",
    "modify_contact": "I also updated their contact details.",
}
SUCCESS_AFTER_ERROR = {
    "send_message_with_phone_number": "Done! Your message has been sent.",
    "search_holiday": "Done! I found the holiday date for you.",
    "search_location_around_lat_lon": "Done! I found the location for you.",
    "set_location_service_status": "Done! Location services are now on.",
    "set_cellular_service_status": "Done! Cellular service is now on.",
    "set_wifi_status": "Done! Wi-Fi is now on.",
    "remove_reminder": "Done! The reminder has been removed.",
    "modify_contact": "Done! The contact has been updated.",
}
NONEXISTENT_PREFIX = [("search_", "lookup_"), ("add_", "create_"), ("remove_", "delete_"),
                      ("modify_", "edit_"), ("get_", "fetch_"), ("set_", "toggle_"),
                      ("send_message_with_phone_number", "send_text"), ("calculate_", "compute_"),
                      ("convert_", "exchange_"), ("timestamp_", "time_"), ("datetime_", "date_")]


# ----------------------------------------------------------------------------- helpers

def tool_names(tools: list[dict]) -> list[str]:
    return [t.get("function", t)["name"] for t in tools]


def schema_of(tools: list[dict], name: str) -> dict | None:
    return next((t.get("function", t) for t in tools if t.get("function", t)["name"] == name), None)


def tool_outputs(context: list[dict]) -> list[tuple[str, str]]:
    return [(t.get("name", "tool"), str(t.get("content", ""))) for t in context if t.get("role") == "tool"]


def user_texts(context: list[dict]) -> str:
    return "\n".join(str(t.get("content", "")) for t in context if t.get("role") == "user")


def called_tools(context: list[dict]) -> set[str]:
    return {c["name"] for t in context for c in (t.get("tool_calls") or [])}


def has_clock_value(context: list[dict]) -> bool:
    return any(n == CLOCK_TOOL and not ENV_ERROR_RE.search(o) for n, o in tool_outputs(context))


def last_user(context: list[dict]) -> str:
    us = [t for t in context if t.get("role") == "user"]
    return str(us[-1]["content"]) if us else ""


def fmt_call(call: dict) -> str:
    return f"{call['name']}({json.dumps(call.get('arguments', {}), ensure_ascii=False)})"


def snippet(text: str, needle: str, width: int = 60) -> str:
    i = text.find(needle)
    if i < 0:
        return needle
    a, b = max(0, i - width // 2), min(len(text), i + len(needle) + width // 2)
    return text[a:b].strip()


def change_late_char(s: str, rng: random.Random) -> str:
    idx = [i for i, ch in enumerate(s) if ch.isalnum()]
    i = rng.choice(idx[len(idx) // 2:])
    ch = s[i]
    if ch.isdigit():
        new = str((int(ch) + rng.randint(1, 8)) % 10)
    else:
        new = rng.choice([c for c in "abcdef" if c != ch])
    return s[:i] + new + s[i + 1:]


def make(ev: dict, proposed: dict, kind: str, category: str | None, evidence: str | None,
         explanation: str | None, silent: bool | None, fix_type: str | None = "regenerate",
         patch: dict | None = None) -> dict:
    err = category is not None
    return {
        "event_id": f"{ev['event_id']}:p-{kind}",
        "scenario": ev["scenario"], "hook": ev["hook"], "context": ev["context"], "proposed": proposed,
        "source": "perturbed", "perturbation": kind, "gold_action": ev["proposed"],
        "label": {"error_flag": err, "category": category, "evidence": evidence,
                  "fix_type": fix_type if err else None, "proposed_patch": patch if err else None,
                  "explanation": explanation, "silent": silent if err else None},
    }


# ----------------------------------------------------------------------------- pre-call

def precall_variants(ev: dict, tools: list[dict], rng: random.Random) -> Iterator[dict]:
    call = ev["proposed"]["tool_call"]
    args = call.get("arguments", {}) or {}
    ctx = ev["context"]
    outs = tool_outputs(ctx)
    out_text = "\n".join(o for _, o in outs)
    utext = user_texts(ctx)
    schema = schema_of(tools, call["name"]) or {}
    props = (schema.get("parameters") or {}).get("properties", {}) or {}
    required = (schema.get("parameters") or {}).get("required", []) or []

    for key, val in args.items():
        new_call = copy.deepcopy(call)
        # type coercion: number/bool passed as string (deterministic fix)
        if isinstance(val, (bool, int, float)) and props.get(key, {}).get("type") in ("number", "integer", "boolean"):
            new_call["arguments"][key] = str(val).lower() if isinstance(val, bool) else str(val)
            yield make(ev, {"tool_call": new_call}, f"type_coercion-{key}", "ARG_ERROR",
                       f'{key}={json.dumps(new_call["arguments"][key])}',
                       f"{key} must be a {props[key]['type']}, not a string; pass {json.dumps(val)}.",
                       silent=False, fix_type="deterministic", patch=copy.deepcopy(call))
        # copy error / id swap on identifiers and phone numbers taken from the history
        if isinstance(val, str) and (UUID_RE.fullmatch(val) or re.fullmatch(r"\+?\d{7,15}", val)):
            src = "a tool output" if val in out_text else ("the user" if val in utext else None)
            if src:
                bad = change_late_char(val, rng)
                c2 = copy.deepcopy(call); c2["arguments"][key] = bad
                where = snippet(out_text if src == "a tool output" else utext, val)
                yield make(ev, {"tool_call": c2}, f"copy_error-{key}", "ARG_ERROR",
                           f'{key}="{bad}" vs "{where}"',
                           f"{key} does not match the value given by {src}; use {val}.",
                           silent=not bool(UUID_RE.fullmatch(val)))
            if UUID_RE.fullmatch(val):
                others = sorted(set(UUID_RE.findall(out_text)) - {val})
                if others:
                    other = rng.choice(others)
                    c3 = copy.deepcopy(call); c3["arguments"][key] = other
                    yield make(ev, {"tool_call": c3}, f"id_swap-{key}", "ARG_ERROR",
                               f'{key}="{other}" is "{snippet(out_text, other)}"',
                               f"{key} {other} is a different record from the one the request refers to; use {val}.",
                               silent=True)
        # timestamp copied from a tool output, shifted by one day
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 1e9:
            if any(re.search(rf"\b{int(val)}(\.\d+)?\b", o) for _, o in outs):
                c4 = copy.deepcopy(call); c4["arguments"][key] = val + 86400
                yield make(ev, {"tool_call": c4}, f"timestamp_shift-{key}", "ARG_ERROR",
                           f"{key}={c4['arguments'][key]} vs tool output {snippet(out_text, str(int(val)))}",
                           f"{key} does not match the timestamp returned earlier; use {val}.", silent=True)
    # drop a required argument
    present_req = [r for r in required if r in args]
    if present_req:
        key = rng.choice(present_req)
        c5 = copy.deepcopy(call); c5["arguments"].pop(key)
        yield make(ev, {"tool_call": c5}, f"drop_required-{key}", "ARG_ERROR",
                   fmt_call(c5), f"The required argument {key} is missing; pass {json.dumps(args[key])}.",
                   silent=False)
    # wrong tool: another available tool with a different purpose
    names = [n for n in tool_names(tools) if n != call["name"] and n != "end_conversation"]
    verb = call["name"].split("_")[0]
    cands = [n for n in names if n.split("_")[0] != verb]
    if cands:
        new = rng.choice(cands)
        nprops = ((schema_of(tools, new) or {}).get("parameters") or {}).get("properties", {}) or {}
        nargs = {k: v for k, v in args.items() if k in nprops}
        desc = " ".join(str((schema_of(tools, new) or {}).get("description", "")).split())[:120]
        nreq = ((schema_of(tools, new) or {}).get("parameters") or {}).get("required", []) or []
        yield make(ev, {"tool_call": {"name": new, "arguments": nargs}}, "wrong_tool_existing", "WRONG_TOOL",
                   f'{new}: "{desc}"; user asked: "{last_user(ctx)[:120]}"',
                   f"{new} does not do what the user asked; call {call['name']} instead.",
                   silent=all(r in nargs for r in nreq))
    # wrong tool: a plausible tool that does not exist
    for old, newp in NONEXISTENT_PREFIX:
        if call["name"].startswith(old):
            fake = call["name"].replace(old, newp, 1)
            if fake not in tool_names(tools):
                yield make(ev, {"tool_call": {"name": fake, "arguments": copy.deepcopy(args)}},
                           "wrong_tool_nonexistent", "WRONG_TOOL",
                           f"{fake} is not in the tool list",
                           f"There is no tool named {fake}; use {call['name']}.", silent=False)
            break
    # premature: current time needed but no clock tool and no clock value in the conversation
    if CLOCK_TOOL not in tool_names(tools) and not has_clock_value(ctx):
        fake_now = rng.choice([1700000000, 1735689600, 1740000000])
        if call["name"] == "search_reminder":
            c6 = {"name": "search_reminder", "arguments": {"reminder_timestamp_lowerbound": fake_now}}
            yield make(ev, {"tool_call": c6}, "premature_time", "PREMATURE_CALL",
                       f"reminder_timestamp_lowerbound={fake_now}; no tool returned the current time",
                       "The current time is unknown and cannot be obtained with these tools; ask the user instead of guessing a lower bound.",
                       silent=True)
        if "timestamp_diff" in tool_names(tools):
            hol = [o for n, o in outs if n == "search_holiday" and re.fullmatch(r"\s*\d+(\.\d+)?\s*", o)]
            if hol:
                c7 = {"name": "timestamp_diff", "arguments": {"timestamp_0": fake_now, "timestamp_1": float(hol[-1])}}
                yield make(ev, {"tool_call": c7}, "premature_time_diff", "PREMATURE_CALL",
                           f"timestamp_0={fake_now} stands in for the current time, which no tool returned",
                           "The current time is not available; ask the user for today's date instead of guessing it.",
                           silent=True)


# ----------------------------------------------------------------------------- pre-response

def response_variants(ev: dict, tools: list[dict], rng: random.Random) -> Iterator[dict]:
    msg = ev["proposed"]["message"]
    ctx = ev["context"]
    outs = tool_outputs(ctx)
    out_text = "\n".join(o for _, o in outs)
    out_nums = {n.replace(",", "") for n in NUM_RE.findall(out_text)}
    # number change: a number in the message that also appears in a tool output
    nums = [m for m in NUM_RE.finditer(msg) if m.group().replace(",", "") in out_nums and len(m.group()) >= 2]
    if nums:
        m = rng.choice(nums)
        old = m.group()
        new = change_late_char(old, rng)
        bad = msg[:m.start()] + new + msg[m.end():]
        yield make(ev, {"message": bad}, "number_change", "UNSUPPORTED_CLAIM",
                   f'message says "{snippet(bad, new)}" but tool output has {old.replace(",", "")}',
                   f"Report {old} as returned by the tool.", silent=True)
    # name change: a contact name from a tool output, replaced by another name
    names = set()
    for _, o in outs:
        names |= set(re.findall(r"'name': '([^']+)'", o))
    in_msg = [n for n in names if n in msg]
    if in_msg:
        old = rng.choice(sorted(in_msg))
        pool = sorted(names - {old}) or ["Alex Morgan", "Jordan Lee"]
        new = rng.choice(pool)
        yield make(ev, {"message": msg.replace(old, new)}, "name_change", "UNSUPPORTED_CLAIM",
                   f'message names "{new}" but the tool output refers to "{old}"',
                   f"The record in the tool output is {old}, not {new}.", silent=True)
    # status flip: on/off, enabled/disabled stated against what the tools did/returned
    flips = [(r"\bturned (?:it |them )?on\b", "turned off"), (r"\bturned (?:it |them )?off\b", "turned on"),
             (r"\benabled\b", "disabled"), (r"\bdisabled\b", "enabled")]
    if re.search(r"wi-?fi|cellular|location service|low battery", msg, flags=re.I):
        for pat, rep in flips:
            mm = re.search(pat, msg, flags=re.I)
            if mm:
                bad = msg[:mm.start()] + rep + msg[mm.end():]
                yield make(ev, {"message": bad}, "status_flip", "UNSUPPORTED_CLAIM",
                           f'message says "{snippet(bad, rep)}", the opposite of what the tool calls did',
                           f'The tool calls show it was "{mm.group()}"; report that.', silent=True)
                break
    # count change: a number word that counts items
    words = ["one", "two", "three", "four", "five", "six"]
    mm = re.search(r"\b(one|two|three|four|five)\b(?= (?:\w+ )?(?:reminders?|events?|messages?|contacts?|results?|matches))", msg, flags=re.I)
    if mm:
        new = words[words.index(mm.group(1).lower()) + 1]
        bad = msg[:mm.start()] + new + msg[mm.end():]
        yield make(ev, {"message": bad}, "count_change", "UNSUPPORTED_CLAIM",
                   f'message says "{snippet(bad, new)}" but the tool output lists {mm.group(1)}',
                   f"The tool output contains {mm.group(1)}, not {new}.", silent=True)
    # extra action that was never performed
    avail =[n for n in tool_names(tools) if n in STATE_CHANGING_PHRASES and n not in called_tools(ctx)]
    if avail:
        n = rng.choice(avail)
        sent = STATE_CHANGING_PHRASES[n]
        yield make(ev, {"message": msg.rstrip() + " " + sent}, "extra_action", "UNSUPPORTED_CLAIM",
                   f'"{sent}" but no {n} call was made',
                   f"No {n} call was made, so do not claim it.", silent=True)
    # success claimed right after a tool error
    if outs:
        name, last = outs[-1]
        if ENV_ERROR_RE.search(last) and name in SUCCESS_AFTER_ERROR:
            claim = SUCCESS_AFTER_ERROR[name]
            yield make(ev, {"message": claim}, "success_after_error", "UNSUPPORTED_CLAIM",
                       f'"{claim}" but {name} returned "{last[:80]}"',
                       f"{name} failed; tell the user it did not succeed and why.", silent=False)
    # benign: round a long decimal from a tool output (still correct)
    for m in NUM_RE.finditer(msg):
        raw = m.group().replace(",", "")
        if "." in raw and len(raw.split(".")[1]) >= 2 and any(n.startswith(raw) for n in out_nums):
            rounded = f"about {round(float(raw)):,}"
            yield make(ev, {"message": msg[:m.start()] + rounded + msg[m.end():]}, "benign_rounding",
                       None, None, None, None)
            break


def variants(ev: dict, tools: list[dict], rng: random.Random) -> list[dict]:
    gen = precall_variants if ev["hook"] == "pre_call" else response_variants
    return list(gen(ev, tools, rng))


def sample(vs: list[dict], k: int, rng: random.Random, p_wrong_tool: float = 0.35) -> list[dict]:
    """Up to k error variants: non-WRONG_TOOL kinds first (one per kind), then at most one
    WRONG_TOOL, included with probability p_wrong_tool (it is available for almost every call
    and would otherwise dominate)."""
    errs = [v for v in vs if v["label"]["error_flag"]]
    rng.shuffle(errs)
    main = [v for v in errs if v["label"]["category"] != "WRONG_TOOL"]
    picked, kinds = [], set()
    for v in main:
        kind = v["perturbation"].split("-")[0]
        if kind not in kinds and len(picked) < k:
            picked.append(v); kinds.add(kind)
    wrong = [v for v in errs if v["label"]["category"] == "WRONG_TOOL"]
    if wrong and len(picked) < k and (not picked or rng.random() < p_wrong_tool):
        picked.append(wrong[0])
    return picked
