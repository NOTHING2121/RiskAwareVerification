"""GPU-time cost of the Qwen service during the Part C test runs (plan §6.1, second caliber).

    .venv/bin/python part_c/scripts/gpu_usage_test.py --since 2026-12-06T12:00:00-05:00

Reads the container enter/exit records that part_b/modal_q1.py writes to the Modal volume
'risk-aware-part-b-models' (usage/*.json) in the current Modal workspace, keeps the lifetimes
that start inside [--since, --until], and writes the file specified by --out. Rate: Part B's
L40S list price. Includes cold start and idle time until scaledown. Needs `modal setup`.
"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parents[2]


def ts(text):
    return datetime.fromisoformat(text).timestamp() if text else None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--since", required=True, help="ISO time with offset, e.g. 2026-12-06T12:00:00-05:00")
    p.add_argument("--until", default=None, help="ISO time with offset (default: now)")
    p.add_argument("--out", type=Path, default=ROOT / "part_c/results/gpu_test.json",
                   help="Output JSON path; use a separate file for each metered batch")
    a = p.parse_args()
    lo, hi = ts(a.since), ts(a.until) or datetime.now(timezone.utc).timestamp()
    vol = modal.Volume.from_name("risk-aware-part-b-models")
    rows = []
    for entry in vol.listdir("usage"):
        if entry.path.endswith(".json"):
            r = json.loads(b"".join(vol.read_file(entry.path)))
            if lo <= r["enter"] <= hi and r["exit"] > r["enter"]:
                rows.append(r)
    if not rows:
        raise SystemExit("No container lifetimes in that window")
    rate = json.loads((ROOT / "part_b/results/gpu_t5.json").read_text())["rate_usd_per_second"]
    seconds = sum(r["exit"] - r["enter"] for r in rows)
    out = dict(window=[a.since, a.until], containers=len(rows), seconds=seconds,
               rate_usd_per_second=rate, gpu_usd=seconds * rate,
               lifetimes=sorted(rows, key=lambda r: r["enter"]),
               scope="Container lifetimes (enter to exit) of the Part C Qwen service in the window; "
                     "GPU component at Modal list price; CPU, memory and storage excluded.")
    path = a.out
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1) + "\n")
    print(f"{len(rows)} containers, {seconds/3600:.2f} GPU hours, USD {seconds*rate:.2f} -> {path}")


if __name__ == "__main__":
    main()
