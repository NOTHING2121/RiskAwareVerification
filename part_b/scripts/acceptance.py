"""T10. Exercise all dev acceptance configurations and verify their individual decisions."""

import argparse
import json
import subprocess
import sys

from fit_dev import B, BUDGETS, provenance
from offline_verdicts import jsonl
from policies import Policy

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
    for name, b in (
        [("none", 0), ("always", 1)]
        + [(p, b) for p in ("random", "adaptive") for b in BUDGETS]
        + [("gate", 0)]
    ):
        out = B / "data/t10"
        if not args.check_only:
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(B / "scripts/run_policy.py"),
                    "--policy",
                    name,
                    "--budget",
                    str(b),
                    "--scenarios",
                    *SCENARIOS,
                    "-o",
                    str(out),
                ],
                check=True,
            )
        counts = {"events": 0, "verified": 0, "flags": 0}
        for sc in SCENARIOS:
            policy = Policy(name, b, cfg["thresholds"].get(str(b)), seed=sc)
            run = out / f"{name}_{b if name not in ('gate',) else '0.0'}" / sc
            events = jsonl(run / "events.jsonl")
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
                    actual["selected"] != r["selected"]
                    or r["step"] != i
                    or r["config_version"] != "b-v2"
                ):
                    raise ValueError(f"Decision mismatch {name}/{sc}#{i}")
                counts["events"] += 1
                counts["verified"] += r["selected"]
                counts["flags"] += bool(r["diagnosis"] and r["diagnosis"]["error_flag"])
        rows.append({"policy": name, "budget": b, **counts})
    (B / "results/T10.json").write_text(
        json.dumps(
            dict(provenance=provenance(), scenarios=SCENARIOS, runs=rows), indent=2
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
