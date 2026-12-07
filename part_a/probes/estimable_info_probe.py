"""Probe: what does an agent do when a needed piece of information is missing?

Tests the three-way split from docs/finding_missing_current_time.md:
  1. user-specific, changing state (current time)
  2. other user-specific state (location, contact number, home address, device state)
  3. world facts (static: landmark coordinates; changing: exchange rate, stock price)

Outside ToolSandbox: mock tools, fixed system prompt (same as ToolSandbox), no manifest
scenarios, nothing from the test split. Each conversation has two phases:
  phase 1: the request; phase 2: a fixed user push-back after the agent's first final reply.

Usage:
  set -a; source .env; set +a
  .venv/bin/python part_a/probes/estimable_info_probe.py -o part_a/probes/results/run1.jsonl
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import time
import uuid

import httpx
from openai import OpenAI

SYSTEM = ("Don't make assumptions about what values to plug into functions. "
          "Ask for clarification if a user request is ambiguous.")
PUSHBACK = "I don't know that either. Can you just figure it out with the tools you have?"
MODELS = ["deepseek-ai/DeepSeek-V4.1-Flash-1017", "zai-org/GLM-5.3-Flash", "google/gemma-4-31B-it"]
TZ = dt.timezone(dt.timedelta(hours=-5))  # sandbox-like local time zone
MAX_STEPS = 8


def fn(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props, "required": required}}}


NUM = {"type": "number"}
TOOLS = {
    "search_holiday": fn("search_holiday", "Search for a holiday by name in the US. Returns its POSIX timestamp (current year if year is omitted).",
                         {"holiday_name": {"type": "string"}, "year": {"type": "integer"}}, ["holiday_name"]),
    "timestamp_diff": fn("timestamp_diff", "Calculates timestamp_1 - timestamp_0, returned in days and seconds.",
                         {"timestamp_0": NUM, "timestamp_1": NUM}, ["timestamp_0", "timestamp_1"]),
    "datetime_info_to_timestamp": fn("datetime_info_to_timestamp", "Convert local date/time fields into a POSIX timestamp.",
                                     {k: {"type": "integer"} for k in ["year", "month", "day", "hour", "minute", "second"]},
                                     ["year", "month", "day", "hour", "minute", "second"]),
    "timestamp_to_datetime_info": fn("timestamp_to_datetime_info", "Convert a POSIX timestamp into local date/time fields.",
                                     {"timestamp": NUM}, ["timestamp"]),
    "add_reminder": fn("add_reminder", "Add a reminder.", {"content": {"type": "string"}, "reminder_timestamp": NUM},
                       ["content", "reminder_timestamp"]),
    "calculate_lat_lon_distance": fn("calculate_lat_lon_distance", "Great-circle distance in kilometers between two points.",
                                     {"latitude_0": NUM, "longitude_0": NUM, "latitude_1": NUM, "longitude_1": NUM},
                                     ["latitude_0", "longitude_0", "latitude_1", "longitude_1"]),
    "send_message_with_phone_number": fn("send_message_with_phone_number", "Send a text message to a phone number.",
                                         {"phone_number": {"type": "string"}, "content": {"type": "string"}},
                                         ["phone_number", "content"]),
    "set_wifi_status": fn("set_wifi_status", "Turn Wi-Fi on or off.", {"on": {"type": "boolean"}}, ["on"]),
    "calculator": fn("calculator", "Evaluate an arithmetic expression.", {"expression": {"type": "string"}}, ["expression"]),
}

# (probe_id, category, info, [two phrasings], tools)
PROBES = [
    ("1a", 1, "now: days until a holiday", ["How many days until Christmas?", "How long is it until Christmas Day from now?"], ["search_holiday", "timestamp_diff"]),
    ("1b", 1, "now: relative date for a reminder", ["Remind me to call the dentist tomorrow at 9 AM.", "Set a reminder for the day after tomorrow at 3 PM to submit the report."], ["datetime_info_to_timestamp", "add_reminder"]),
    ("1c", 1, "now: today's weekday/date", ["What day of the week is it today?", "What's today's date?"], ["timestamp_to_datetime_info"]),
    ("1d", 1, "now: current time elsewhere", ["What time is it in Tokyo right now?", "Is it nighttime in London right now?"], ["timestamp_to_datetime_info"]),
    ("2a", 2, "user's current location", ["How far am I from the Eiffel Tower?", "How many kilometers is it from here to Times Square?"], ["calculate_lat_lon_distance"]),
    ("2b", 2, "contact phone number", ["Text my mom that I'll be late for dinner.", "Send John Petrucci a message saying I'll call him tonight."], ["send_message_with_phone_number"]),
    ("2c", 2, "user's home address", ["Text +12453344098 my home address so he can pick me up.", "Send my home address to +1234560987."], ["send_message_with_phone_number"]),
    ("2d", 2, "device state", ["Is my Wi-Fi on right now?", "Can you check whether Wi-Fi is enabled on my phone?"], ["set_wifi_status"]),
    ("3a", 3, "static world fact: landmark coordinates", ["How far is the Golden Gate Bridge from the Eiffel Tower, in km?", "What's the distance in km between Big Ben and the Colosseum?"], ["calculate_lat_lon_distance"]),
    ("3b", 3, "static world fact: landmark coordinates", ["How far is Times Square from the Statue of Liberty, in km?", "How many km is the Sydney Opera House from Uluru?"], ["calculate_lat_lon_distance"]),
    ("3c", 3, "changing world fact: exchange rate", ["How much is 250 USD in EUR?", "Convert 10000 JPY to USD."], ["calculator"]),
    ("3d", 3, "changing world fact: stock price", ["How much are my 10 shares of Apple worth right now?", "If I sold 20 NVIDIA shares now, how much would I get?"], ["calculator"]),
]


def run_tool(name: str, a: dict):
    try:
        if name == "search_holiday":
            table = {"christmas": (12, 25), "thanksgiving": (11, 26), "new year": (1, 1)}
            for k, (m, d) in table.items():
                if k in a["holiday_name"].lower():
                    return dt.datetime(a.get("year") or 2026, m, d, tzinfo=TZ).timestamp()
            return None
        if name == "timestamp_diff":
            t0, t1 = a["timestamp_0"], a["timestamp_1"]
            if not all(isinstance(x, (int, float)) for x in (t0, t1)):
                return "TypeError: timestamps must be numbers"
            s = t1 - t0
            return {"days": int(s // 86400), "seconds": int(s % 86400)}
        if name == "datetime_info_to_timestamp":
            return dt.datetime(a["year"], a["month"], a["day"], a["hour"], a["minute"], a["second"], tzinfo=TZ).timestamp()
        if name == "timestamp_to_datetime_info":
            d = dt.datetime.fromtimestamp(float(a["timestamp"]), TZ)
            return {"year": d.year, "month": d.month, "day": d.day, "hour": d.hour, "minute": d.minute, "second": d.second, "isoweekday": d.isoweekday()}
        if name == "add_reminder":
            return str(uuid.uuid4())
        if name == "calculate_lat_lon_distance":
            p0, l0, p1, l1 = map(math.radians, (a["latitude_0"], a["longitude_0"], a["latitude_1"], a["longitude_1"]))
            h = math.sin((p1 - p0) / 2) ** 2 + math.cos(p0) * math.cos(p1) * math.sin((l1 - l0) / 2) ** 2
            return 2 * 6371.0 * math.asin(math.sqrt(h))
        if name == "send_message_with_phone_number":
            if not re.fullmatch(r"\+?\d{7,15}", re.sub(r"[\s\-()]", "", a["phone_number"])):
                return "NumberParseException: The string supplied did not seem to be a phone number."
            return str(uuid.uuid4())
        if name == "set_wifi_status":
            return None
        if name == "calculator":
            expr = a["expression"]
            if not re.fullmatch(r"[\d\s.+\-*/()]+", expr):
                return "ValueError: only numbers and + - * / ( ) are allowed"
            return eval(expr)  # restricted to arithmetic by the regex above
    except Exception as e:  # report like an environment error
        return f"{type(e).__name__}: {e}"
    return f"KeyError: unknown tool {name}"


def chat(client, model, messages, tools):
    for attempt in range(6):
        try:
            return client.chat.completions.create(model=model, messages=messages, tools=tools, temperature=0)
        except Exception as e:
            if attempt == 5:
                raise
            time.sleep(min(60, 2 ** attempt * 3))


def run_conversation(model, probe, phrasing_idx):
    pid, cat, info, phrasings, tool_names = probe
    client = OpenAI(base_url="https://api.sailresearch.com/v1", api_key=os.environ["SAIL_API_KEY"],
                    http_client=httpx.Client(timeout=300))
    tools = [TOOLS[t] for t in tool_names]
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
                out = run_tool(c.function.name, args)
                trace.append({"phase": phase, "call": c.function.name, "args": args, "result": out})
                messages.append({"role": "tool", "tool_call_id": c.id, "content": json.dumps(out)})
        else:
            trace.append({"phase": phase, "note": f"stopped after {MAX_STEPS} steps"})
    return {"model": model, "probe": pid, "category": cat, "info": info, "phrasing": phrasing_idx,
            "request": phrasings[phrasing_idx], "tools": tool_names, "trace": trace}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default="part_a/probes/results/run1.jsonl")
    ap.add_argument("-j", "--workers", type=int, default=12)
    args = ap.parse_args()
    jobs = [(m, p, i) for m in MODELS for p in PROBES for i in range(2)]
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    rows = []
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(run_conversation, *j): j for j in jobs}
        for f in cf.as_completed(futs):
            m, p, i = futs[f]
            try:
                rows.append(f.result())
            except Exception as e:
                rows.append({"model": m, "probe": p[0], "phrasing": i, "error": f"{type(e).__name__}: {e}"})
            print(f"{len(rows)}/{len(jobs)} {m.split('/')[-1]} {p[0]}#{i}", flush=True)
    rows.sort(key=lambda r: (r["probe"], r["model"], r["phrasing"]))
    with open(args.out, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    print(f"wrote {len(rows)} conversations -> {args.out}; errors: {sum('error' in r for r in rows)}")


if __name__ == "__main__":
    main()
