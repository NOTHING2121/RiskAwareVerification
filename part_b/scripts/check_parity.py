"""Parity check: does the middleware give the diagnostic the same input as the dev evaluation did?

The frozen diagnostic was evaluated on events that make_events.py extracts from a saved
conversation.json. For a finished policy=none run (nothing is replaced, so the saved
conversation is exactly what the agent proposed), this script re-extracts the events the
Part A way and compares them with what the middleware logged live:

  * same events in the same order (hook + proposed action)
  * identical context for each event
  * tool schemas passed live equal part_a/data/tool_schemas_dev.json for the scenario

Live-only events are allowed in one case: a completion-claim message before any tool call,
which Part B's hook rule adds and make_events.py does not emit.

  .venv/bin/python part_b/scripts/check_parity.py part_b/data/runs_dev/none_0
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
ROOT = B.parent
sys.path.insert(0, str(B))
sys.path.insert(0, str(ROOT / "part_a/scripts"))
from adapters import is_response_event
from make_events import extract_events, load_conversation, strip_details  # noqa: E402


def compare(folder: Path, schemas: dict) -> list[str]:
    scenario = folder.name
    problems = []
    live = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines() if line.strip()]
    conversation = next(folder.rglob("conversation.json"))
    turns = load_conversation(conversation)
    offline = list(extract_events(scenario, turns))
    positions = {e["turn_index"] for e in offline}
    for ix, turn in enumerate(turns):
        if ix in positions or turn.get("role") != "assistant" or not turn.get("content"):
            continue
        ctx = strip_details(turns[:ix])
        if is_response_event(ctx, turn["content"]):
            offline.append(dict(turn_index=ix, context=ctx, proposed={"message":turn["content"]},
                                hook="pre_response", event_id=f"{scenario}@{ix}"))
    offline.sort(key=lambda e:e["turn_index"])
    i = 0
    for ev in live:
        if i >= len(offline):
            problems.append(f"{ev['event_id']}: logged live but not found in the saved conversation")
            continue
        ref = offline[i]
        i += 1
        if (ev["hook"], ev["proposed"]) != (ref["hook"], ref["proposed"]):
            problems.append(f"{ev['event_id']}: action differs from {ref['event_id']}")
        elif ev["context"] != ref["context"]:
            problems.append(f"{ev['event_id']}: context differs from {ref['event_id']}")
    if i < len(offline):
        problems.append(f"{len(offline) - i} events in the saved conversation were never logged live")
    if scenario in schemas:
        tools = json.loads((folder / "tools.json").read_text()) if (folder / "tools.json").exists() else None
        if tools is not None and tools != schemas[scenario]:
            problems.append("tool schemas passed live differ from tool_schemas_dev.json")
        if tools is None:
            problems.append("tools.json missing")
    else:
        problems.append("scenario has no reference dev schema")
    return problems


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run", type=Path, help="a policy=none run directory")
    a = p.parse_args()
    schemas = json.loads((ROOT / "part_a/data/tool_schemas_dev.json").read_text())
    folders = sorted(f.parent for f in a.run.glob("*/events.jsonl"))
    if not folders:
        sys.exit(f"no finished scenarios under {a.run}")
    failed = 0
    for folder in folders:
        problems = compare(folder, schemas)
        n = sum(1 for _ in (folder / "events.jsonl").open())
        print(f"{'FAIL' if problems else 'ok  '} {folder.name}: {n} events")
        for line in problems:
            print("     ", line)
        failed += bool(problems)
    print(f"{len(folders) - failed} / {len(folders)} scenarios match")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
