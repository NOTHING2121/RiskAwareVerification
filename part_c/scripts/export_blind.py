"""Step 1: export the blinded test events (no risk, Tier 0, selection or post-action fields).

    python part_c/scripts/export_blind.py part_c/data/rep1/none_0 part_c/data/rep2/none_0 part_c/data/rep3/none_0

Writes part_c/labeling/blind_events.jsonl and blind_tools.json.
"""

import argparse
import json
from collections import Counter

from labeling_common import LAB, load_none_runs, write_jsonl


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", nargs="+", help="none_0 folders, one per repeat, in repeat order")
    a = p.parse_args()
    events, tools = load_none_runs(a.runs)
    write_jsonl(LAB / "blind_events.jsonl", events)
    (LAB / "blind_tools.json").write_text(json.dumps(tools, ensure_ascii=False, indent=1))
    per_run = Counter(e["run"] for e in events)
    unique = len({(e["scenario"], e["input_hash"]) for e in events})
    print(f"{len(events)} events ({dict(per_run)}), {unique} distinct inputs, "
          f"{len(tools)} scenarios -> {LAB.relative_to(LAB.parents[1])}/blind_events.jsonl")


if __name__ == "__main__":
    main()
