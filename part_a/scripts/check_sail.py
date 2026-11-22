"""Connectivity check for the Sail Research API (OpenAI-compatible).

Reads the key from the SAIL_API_KEY environment variable — never hard-code it.

  1. lists the models available to this key
  2. one plain chat completion that must return JSON (what the diagnostic needs)
  3. one call with a standard function tool (needed only if the main agent runs on Sail)

Usage:
  export SAIL_API_KEY="sk_..."
  .venv/bin/python part_a/scripts/check_sail.py [--model google/gemma-4-12B-it]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import httpx
from openai import OpenAI

BASE_URL = "https://api.sailresearch.com/v1"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="google/gemma-4-12B-it")
    args = parser.parse_args()

    key = os.environ.get("SAIL_API_KEY")
    if not key:
        sys.exit("SAIL_API_KEY is not set. Run: export SAIL_API_KEY=\"sk_...\"")
    # ToolSandbox pins an old openai SDK that breaks with new httpx ("proxies");
    # passing our own httpx client avoids that without upgrading anything.
    client = OpenAI(base_url=BASE_URL, api_key=key, http_client=httpx.Client(timeout=600))

    print("== 1. models")
    try:
        ids = sorted(m.id for m in client.models.list())
        print("\n".join("  " + i for i in ids))
        if args.model not in ids:
            print(f"  !! {args.model} not in list; pass --model with one of the above")
    except Exception as e:
        print(f"  failed: {type(e).__name__}: {e}")

    print(f"\n== 2. JSON answer ({args.model})")
    t = time.time()
    try:
      r = client.chat.completions.create(
        model=args.model,
        temperature=0,
        messages=[
            {"role": "system", "content": "Reply with a JSON object only."},
            {"role": "user", "content": (
                'The user asked to text +12453344098. The agent is about to call '
                'send_message_with_phone_number(phone_number="+12453344099"). '
                'Return {"error_flag": bool, "category": str|null, "explanation": str}.'
            )},
        ],
      )
    except Exception as e:
        print(f"  failed after {time.time() - t:.1f}s: {type(e).__name__}: {e}")
        r = None
    text = r.choices[0].message.content if r else ""
    if r: print(f"  {time.time() - t:.1f}s, usage={r.usage}")
    print("  " + text.strip().replace("\n", "\n  "))
    try:
        json.loads(text.strip().removeprefix("```json").removesuffix("```").strip())
        print("  -> parses as JSON")
    except Exception:
        print("  -> NOT valid JSON (prompt/parsing will need care)")

    print(f"\n== 3. function tool call ({args.model})")
    t = time.time()
    try:
        r = client.chat.completions.create(
            model=args.model,
            temperature=0,
            messages=[{"role": "user", "content": "Turn on wifi."}],
            tools=[{
                "type": "function",
                "function": {
                    "name": "set_wifi_status",
                    "description": "Turn wifi on or off.",
                    "parameters": {
                        "type": "object",
                        "properties": {"on": {"type": "boolean"}},
                        "required": ["on"],
                    },
                },
            }],
        )
        msg = r.choices[0].message
        print(f"  {time.time() - t:.1f}s")
        print(f"  tool_calls={msg.tool_calls}")
        print(f"  content={msg.content!r}")
    except Exception as e:
        print(f"  failed after {time.time() - t:.1f}s: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
