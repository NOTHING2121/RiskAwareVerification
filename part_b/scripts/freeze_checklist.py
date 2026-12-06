"""Write the Part C handoff after the dev-only verification and acceptance runs."""

import hashlib
import json
import subprocess
from pathlib import Path

from fit_dev import B, REPO, provenance
import risk


def committed_freeze():
    frozen = subprocess.check_output(["git", "show", "HEAD:part_b/results/freeze.json"], cwd=REPO)
    freeze = json.loads(frozen)
    for path, expected in freeze["sha256"].items():
        if hashlib.sha256((REPO / path).read_bytes()).hexdigest() != expected:
            raise SystemExit(f"Frozen input changed: {path}")
    return freeze


def main():
    def read(name):
        return json.loads((B / name).read_text())

    t8 = read("results/T8.json")
    t9 = read("results/T9.json")
    t10 = read("results/T10.json")
    cfg = read("config/risk_config.json")
    if cfg["version"] != "b-v2" or cfg != read("results/risk_config_b-v2.json"):
        raise ValueError("Frozen configuration differs from its snapshot")
    if len(t10["runs"]) != 9 or len(t10["scenarios"]) != 5:
        raise ValueError("Incomplete online acceptance")
    if any(r["differences"] for r in read("results/T4.json")["runs"].values()):
        raise ValueError("Parity check failed")
    if read("results/T2.json")["C5"] != "pass":
        raise ValueError("C5 checkpoint failed")
    tracked = (
        [p for p in B.glob("*.py")]
        + list((B / "scripts").glob("*.py"))
        + list((B / "tests").glob("*.py"))
    )
    tracked += [
        B / "config/risk_config.json",
        B / "config/impact_table.json",
        REPO / "experiment_plan_partB.md",
        B / "results/T2.json",
        B / "results/probe_review.jsonl",
        B / "results/T4.json",
        B / "results/T7.json",
        B / "results/T8.json",
        B / "results/repair_costs.json",
        B / "results/gpu_t5.json",
        B / "results/T9.json",
        B / "results/T10.json",
        REPO / "part_a/finetune/prompt_q1.py",
        REPO / "part_a/correction.py",
    ]
    freeze = {
        "provenance": provenance(),
        "sha256": {
            str(p.relative_to(REPO)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(tracked)
        },
        "version": cfg["version"],
        "diagnostic": "q1-lora-v1 / q1",
        "history_features": risk.HISTORY,
        "arm_gates": {k: v["status"] for k, v in t9["gates"].items()},
        "eligible_comparison_arms": ["A"] + [
            arm for gate, arms in {"C1": "B", "C2": "E", "C3": "F", "C4": "CD"}.items()
            if t9["gates"][gate]["status"] == "pass" for arm in arms
        ],
        "core_online_policies": ["none", "always", "random", "adaptive"],
        "selector_gate": "pass",
        "budgets": [0.10, 0.25, 0.50],
        "cost_tolerance": 0.20,
        "evidence_min_scenarios": 3,
        "evidence_min_denominator": 20,
        "test_label_policy": "All No Verification events across repeats. Part C labels blind to selection, Part A reviews errors. Confirm errors/borderline; random audit of at least 10% of initially correct events.",
        "defaults": {
            "Q1": "Kimi with q1 offline",
            "Q2": "no old dev test overlap used",
            "Q3": "10%,25%,50% plus functional gate check",
            "Q4": "prior at level 1, ablation at zero",
            "Q5": "per-review and measured GPU allocation; Sail default token tariffs",
            "Q6": "thresholds as written",
            "Q7": "Part C labels; Part A reviews",
        },
        "calibration_inputs": t8["events"],
        "t12_status": "pending independent Part C inputs",
    }
    (B / "results/freeze.json").write_text(json.dumps(freeze, indent=2) + "\n")


if __name__ == "__main__":
    main()
