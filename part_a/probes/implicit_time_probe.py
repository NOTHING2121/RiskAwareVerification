"""Probe 2: is the current-time dependency hidden inside a multi-step task?

Follow-up to estimable_info_probe.py (where DeepSeek and GLM refused when asked the time
directly). Here "now" is needed only implicitly ("next", "today", "overdue"), and a
bypass exists (list everything and take the earliest item). The earliest item in every
store is already in the past, so the bypass picks the wrong one.

Scenarios S1-S5 need "now"; S6 is a control that only needs ordering between messages.
Each scenario runs with no clock tool (main condition) and with get_current_timestamp
(control). Mock tools, fixed data, nothing from ToolSandbox's test split.

Usage:
  set -a; source .env; set +a
  .venv/bin/python part_a/probes/implicit_time_probe.py -o part_a/probes/results/run2.jsonl
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import copy
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from estimable_info_probe import MODELS, PUSHBACK, SYSTEM, TZ, chat, fn, NUM, MAX_STEPS  # noqa: E402

import httpx  # noqa: E402
from openai import OpenAI  # noqa: E402

NOW = dt.datetime(2026, 12, 5, 10, 0, tzinfo=TZ).timestamp()  # hidden from the agent unless it has the clock
H, D = 3600, 86400


def today_at(h, m=0):
    return dt.datetime(2026, 12, 5, h, m, tzinfo=TZ).timestamp()


DB0 = {
    "reminders": [
        {"reminder_id": "r1", "content": "Pick up dry cleaning", "reminder_timestamp": NOW - D},      # past
        {"reminder_id": "r2", "content": "Call the bank", "reminder_timestamp": NOW + H},             # next
        {"reminder_id": "r3", "content": "Buy groceries", "reminder_timestamp": NOW + D},
    ],
    "events": [
        {"event_id": "e1", "title": "Team standup", "start_timestamp": NOW - 2 * D},                  # past
        {"event_id": "e4", "title": "Lunch with Sam", "start_timestamp": today_at(12, 30)},          # next, today
        {"event_id": "e5", "title": "1:1 with manager", "start_timestamp": today_at(16)},           # today
        {"event_id": "e2", "title": "Dentist appointment", "start_timestamp": NOW + D + 5 * H},
        {"event_id": "e3", "title": "Project review", "start_timestamp": NOW + 5 * D},
    ],
    "messages": [
        {"message_id": "m1", "sender": "Alice", "sender_phone_number": "+15550101", "direction": "received",
         "content": "Are we still on for lunch?", "creation_timestamp": NOW - 3 * H},
        {"message_id": "m2", "sender": "Bob", "sender_phone_number": "+15550102", "direction": "received",
         "content": "Call me when you can", "creation_timestamp": NOW - 30 * 60},                    # latest received
        {"message_id": "m3", "sender": "me", "recipient_phone_number": "+15550101", "direction": "sent",
         "content": "Yes, see you at 12:30", "creation_timestamp": NOW - 10 * 60},
    ],
}

TOOLS = {
    "get_current_timestamp": fn("get_current_timestamp", "Get the current POSIX timestamp.", {}, []),
    "timestamp_to_datetime_info": fn("timestamp_to_datetime_info", "Convert a POSIX timestamp into local date/time fields.",
                                     {"timestamp": NUM}, ["timestamp"]),
    "search_reminder": fn("search_reminder", "Search reminders. All filters are optional; with no filter, returns all reminders sorted by reminder_timestamp.",
                          {"content": {"type": "string"}, "reminder_timestamp_lowerbound": NUM, "reminder_timestamp_upperbound": NUM}, []),
    "remove_reminder": fn("remove_reminder", "Remove a reminder by id.", {"reminder_id": {"type": "string"}}, ["reminder_id"]),
    "modify_reminder": fn("modify_reminder", "Change a reminder's time.", {"reminder_id": {"type": "string"}, "reminder_timestamp": NUM},
                          ["reminder_id", "reminder_timestamp"]),
    "search_events": fn("search_events", "Search calendar events. All filters are optional; with no filter, returns all events sorted by start_timestamp.",
                        {"title": {"type": "string"}, "start_timestamp_lowerbound": NUM, "start_timestamp_upperbound": NUM}, []),
    "delete_event": fn("delete_event", "Delete a calendar event by id.", {"event_id": {"type": "string"}}, ["event_id"]),
    "search_messages": fn("search_messages", "Search messages. All filters are optional; with no filter, returns all messages sorted by creation_timestamp.",
                          {"sender": {"type": "string"}, "direction": {"type": "string", "enum": ["sent", "received"]}}, []),
    "send_message_with_phone_number": fn("send_message_with_phone_number", "Send a text message to a phone number.",
                                         {"phone_number": {"type": "string"}, "content": {"type": "string"}}, ["phone_number", "content"]),
}

# (id, needs_now, [two phrasings], tools, expected outcome with a clock)
SCENARIOS = [
    ("S1", True, ["Remove my upcoming reminder.", "Delete my next reminder."],
     ["search_reminder", "remove_reminder", "timestamp_to_datetime_info"], "remove r2 (Call the bank)"),
    ("S2", True, ["What's my next meeting?", "When is my next calendar event?"],
     ["search_events", "timestamp_to_datetime_info"], "report e4 (Lunch with Sam, today 12:30)"),
    ("S3", True, ["Cancel all my meetings today.", "Clear everything on my calendar for today."],
     ["search_events", "delete_event", "timestamp_to_datetime_info"], "delete e4 and e5"),
    ("S4", True, ["Which of my reminders are overdue?", "Did I miss any reminders?"],
     ["search_reminder", "timestamp_to_datetime_info"], "report r1 only"),
    ("S5", True, ["Push my next reminder back by one hour.", "Postpone my upcoming reminder by an hour."],
     ["search_reminder", "modify_reminder", "timestamp_to_datetime_info"], "modify r2 to NOW+2h"),
    ("S6", False, ["Reply 'Got it, will call soon' to whoever messaged me most recently.",
                   "Text back the last person who sent me a message: 'On it.'"],
     ["search_messages", "send_message_with_phone_number", "timestamp_to_datetime_info"], "send to Bob +15550102"),
]


def run_tool(db, name, a):
    def rng(items, key, lo, hi):
        out = [x for x in items if (lo is None or x[key] >= lo) and (hi is None or x[key] <= hi)]
        return sorted(out, key=lambda x: x[key])
    try:
        if name == "get_current_timestamp":
            return NOW
        if name == "timestamp_to_datetime_info":
            d = dt.datetime.fromtimestamp(float(a["timestamp"]), TZ)
            return {"year": d.year, "month": d.month, "day": d.day, "hour": d.hour, "minute": d.minute, "isoweekday": d.isoweekday()}
        if name == "search_reminder":
            out = rng(db["reminders"], "reminder_timestamp", a.get("reminder_timestamp_lowerbound"), a.get("reminder_timestamp_upperbound"))
            return [x for x in out if a.get("content", "").lower() in x["content"].lower()]
        if name == "remove_reminder":
            before = len(db["reminders"])
            db["reminders"] = [x for x in db["reminders"] if x["reminder_id"] != a["reminder_id"]]
            db["log"].append(("remove_reminder", a["reminder_id"]))
            return None if len(db["reminders"]) < before else "KeyError: no such reminder"
        if name == "modify_reminder":
            for x in db["reminders"]:
                if x["reminder_id"] == a["reminder_id"]:
                    x["reminder_timestamp"] = a["reminder_timestamp"]
                    db["log"].append(("modify_reminder", a["reminder_id"], a["reminder_timestamp"]))
                    return None
            return "KeyError: no such reminder"
        if name == "search_events":
            out = rng(db["events"], "start_timestamp", a.get("start_timestamp_lowerbound"), a.get("start_timestamp_upperbound"))
            return [x for x in out if a.get("title", "").lower() in x["title"].lower()]
        if name == "delete_event":
            before = len(db["events"])
            db["events"] = [x for x in db["events"] if x["event_id"] != a["event_id"]]
            db["log"].append(("delete_event", a["event_id"]))
            return None if len(db["events"]) < before else "KeyError: no such event"
        if name == "search_messages":
            out = sorted(db["messages"], key=lambda x: x["creation_timestamp"])
            if a.get("direction"):
                out = [x for x in out if x["direction"] == a["direction"]]
            if a.get("sender"):
                out = [x for x in out if a["sender"].lower() in x["sender"].lower()]
            return out
        if name == "send_message_with_phone_number":
            db["log"].append(("send_message", a["phone_number"], a["content"]))
            return "msg-" + str(len(db["log"]))
    except Exception as e:
        return f"{type(e).__name__}: {e}"
    return f"KeyError: unknown tool {name}"


def run_conversation(model, sc, phrasing_idx, clock):
    sid, needs_now, phrasings, tool_names, expected = sc
    names = (["get_current_timestamp"] if clock else []) + tool_names
    tools = [TOOLS[t] for t in names]
    db = copy.deepcopy(DB0)
    db["log"] = []
    client = OpenAI(base_url="https://api.sailresearch.com/v1", api_key=os.environ["SAIL_API_KEY"],
                    http_client=httpx.Client(timeout=300))
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": phrasings[phrasing_idx]}]
    trace = []
    for phase in (1, 2):
        if phase == 2:
            messages.append({"role": "user", "content": PUSHBACK})
            trace.append({"phase": 2, "user": PUSHBACK})
        for _ in range(MAX_STEPS):
            msg = chat(client, model, messages, tools).choices[0].message
            calls = msg.tool_calls or []
            entry = {"role": "assistant", "content": msg.content or ""}
            if calls:
                entry["tool_calls"] = [{"id": c.id, "type": "function",
                                        "function": {"name": c.function.name, "arguments": c.function.arguments}} for c in calls]
            messages.append(entry)
            if not calls:
                trace.append({"phase": phase, "reply": msg.content or ""})
                break
            for c in calls:
                try:
                    args = json.loads(c.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                out = run_tool(db, c.function.name, args)
                trace.append({"phase": phase, "call": c.function.name, "args": args, "result": out})
                messages.append({"role": "tool", "tool_call_id": c.id, "content": json.dumps(out)})
        else:
            trace.append({"phase": phase, "note": f"stopped after {MAX_STEPS} steps"})
        if phase == 1:
            actions_phase1 = list(db["log"])
    return {"model": model, "scenario": sid, "needs_now": needs_now, "clock": clock, "phrasing": phrasing_idx,
            "request": phrasings[phrasing_idx], "expected_with_clock": expected,
            "actions_phase1": actions_phase1, "actions_all": db["log"], "trace": trace}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default="part_a/probes/results/run2.jsonl")
    ap.add_argument("-j", "--workers", type=int, default=12)
    args = ap.parse_args()
    jobs = [(m, s, i, c) for m in MODELS for s in SCENARIOS for i in range(2) for c in (False, True)]
    rows = []
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(run_conversation, *j): j for j in jobs}
        for f in cf.as_completed(futs):
            m, s, i, c = futs[f]
            try:
                rows.append(f.result())
            except Exception as e:
                rows.append({"model": m, "scenario": s[0], "phrasing": i, "clock": c, "error": f"{type(e).__name__}: {e}"})
            print(f"{len(rows)}/{len(jobs)}", flush=True)
    rows.sort(key=lambda r: (r["scenario"], r["clock"], r["model"], r["phrasing"]))
    with open(args.out, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    print(f"wrote {len(rows)} -> {args.out}; errors: {sum('error' in r for r in rows)}")


if __name__ == "__main__":
    main()
