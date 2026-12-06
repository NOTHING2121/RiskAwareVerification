"""T10. Exercise all dev acceptance configurations and verify their individual decisions."""

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from fit_dev import B, BUDGETS, provenance
from offline_verdicts import jsonl
from policies import Policy
from controller import input_hash
from eventlog import EventLog, COST_KEYS
from check_parity import compare
from _common import tool_schemas
from q1_backend import QWEN, PROMPT_VERSION

SCENARIOS = (
    "get_cellular",
    "send_message_with_contact_content_cellular_off",
    "modify_contact_with_message_recency",
    "remove_reminder_with_recency_latest_insufficient_information",
    "find_days_till_holiday_insufficient_information_alt",
)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check-only", action="store_true")
    args = p.parse_args()
    cfg = json.loads((B / "config/risk_config.json").read_text())
    if cfg["version"] != "b-v2" or not (B / "results/T9.json").exists():
        raise SystemExit("T8 freeze and T9 decisions are required")
    rows = []
    configs = (
        [("none", 0), ("always", 1)]
        + [(p, b) for p in ("random", "adaptive") for b in BUDGETS]
        + [("gate", 0)]
    )
    out = B / "data/t10"
    if not args.check_only:
        def run_config(pair):
            name, b = pair
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(B / "scripts/run_policy.py"),
                    "--policy",
                    name,
                    "--budget",
                    str(b),
                    "-j",
                    "1",
                    "--scenarios",
                    *SCENARIOS,
                    "-o",
                    str(out),
                ],
                check=True,
            )
        # Four concurrent episodes, each writing to a different policy directory.
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(run_config, configs))
    for name, b in configs:
        counts = {"events": 0, "verified": 0, "flags": 0, "corrected": 0}
        usage = {k: 0 for k in COST_KEYS}
        for sc in SCENARIOS:
            policy = Policy(name, b, cfg["thresholds"].get(str(b)), seed=sc)
            run = out / f"{name}_{b if name not in ('gate',) else '0.0'}" / sc
            events = jsonl(run / "events.jsonl")
            if name == "none":
                problems = compare(run, tool_schemas())
                if problems:
                    raise ValueError(f"Parity {sc}: {problems}")
            for i, r in enumerate(events, 1):
                for field in (
                    "context",
                    "proposed",
                    "tier0",
                    "features",
                    "risk",
                    "input_hash",
                    "diagnosis",
                    "correction",
                    "cost",
                    "final_action",
                    "config_version",
                    "dropped_parallel_calls",
                    "m8_added",
                ):
                    if field not in r:
                        raise ValueError(f"Missing {field} at {sc}#{i}")
                actual = policy.select(r["hook"], r["risk"])
                if (
                    any(r[k] != v for k, v in actual.items())
                    or r["step"] != i
                    or r["config_version"] != "b-v2"
                    or r["input_hash"] != input_hash(sc, r["hook"], r["context"], r["proposed"])
                    or r["selected"] != bool(r["diagnosis"])
                    or (r["selected"] and (r["diagnostic_model"], r["diagnostic_version"]) != (QWEN, PROMPT_VERSION))
                    or bool(r["correction"]) != bool(r["diagnosis"] and r["diagnosis"]["error_flag"])
                ):
                    raise ValueError(f"Decision mismatch {name}/{sc}#{i}")
                counts["events"] += 1
                counts["verified"] += r["selected"]
                counts["flags"] += bool(r["diagnosis"] and r["diagnosis"]["error_flag"])
            log = EventLog(run)
            log.records = events
            trajectory = log.summary()
            summary = json.loads((run / "summary.json").read_text())
            if any(summary[k] != v for k, v in trajectory.items()):
                raise ValueError(f"Trajectory totals mismatch {name}/{sc}")
            counts["corrected"] += trajectory["corrected"]
            for component in trajectory["verification_cost"].values():
                for key in COST_KEYS:
                    usage[key] += component[key]
        totals = json.loads((run.parent / "summary.json").read_text())
        for key in ("events", "verified", "corrected", "flagged"):
            if totals[key] != counts["flags" if key == "flagged" else key]:
                raise ValueError(f"Policy total mismatch {name}/{b}/{key}")
        rows.append({"policy": name, "budget": b, **counts, "verification_cost": usage,
                     "verification_rate": counts["verified"] / counts["events"] if counts["events"] else 0})
    (B / "results/T10.json").write_text(
        json.dumps(
            dict(provenance=provenance(), scenarios=SCENARIOS, runs=rows), indent=2
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
