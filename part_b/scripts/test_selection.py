"""T12, for Part C after freeze and independent labeling. Consume completed none logs only."""

import argparse
import hashlib
import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

from fit_dev import B, BUDGETS, metrics, provenance
from controller import input_hash
from offline_verdicts import jsonl
from policies import select_probability
import risk


def identity(run, scenario, row):
    return run, scenario, row["event_id"], row["input_hash"]


def evaluate(runs, manifest_ids, old_dev, labels, cfg, config_sha256=None):
    lookup = {}
    for label in labels:
        key = identity(label["run"], label["scenario"], label)
        if key in lookup:
            raise ValueError(f"Duplicate label {key}")
        if (
            type(label["has_error"]) is not bool
            or type(label["borderline"]) is not bool
        ):
            raise ValueError(f"Unresolved label {key}")
        if (label["has_error"] or label["borderline"]) and label.get(
            "reviewed"
        ) is not True:
            raise ValueError(f"Human confirmation missing for {key}")
        lookup[key] = label
    observed = set()
    records = []
    for run, folder in runs.items():
        complete = {f.parent.name for f in folder.glob("*/events.jsonl")}
        if complete != manifest_ids:
            raise ValueError(f"Incomplete or mixed scenario roster for {run}")
        for name in sorted(complete):
            path = folder / name
            summary = json.loads((path / "summary.json").read_text())
            if (
                summary["policy"] != "none"
                or summary.get("error")
                or summary["config_version"] != cfg["version"]
                or (config_sha256 is not None and summary.get("config_sha256") != config_sha256)
            ):
                raise ValueError(f"Unsuitable source {path}")
            tools = json.loads((path / "tools.json").read_text())
            history = {}
            evs = jsonl(path / "events.jsonl")
            if summary["events"] != len(evs):
                raise ValueError(f"Incomplete trajectory {path}")
            for step, e in enumerate(evs, 1):
                key = identity(run, name, e)
                h = e["hook"]
                digest = input_hash(name, h, e["context"], e["proposed"])
                if (
                    key in observed
                    or key not in lookup
                    or name != e["scenario"]
                    or step != e["step"]
                    or digest != e["input_hash"]
                    or e["selected"]
                    or e.get("diagnosis") is not None
                ):
                    raise ValueError(f"Missing label or invalid none event {key}")
                observed.add(key)
                f = risk.features(
                    h,
                    e["proposed"],
                    e["context"],
                    tools,
                    history=history,
                    tool_prior=cfg["tool_prior"]["excess"],
                )
                s = round(risk.score(h, f, cfg["levels"]), 6)
                risk.update_history(history, h, e["proposed"], f, None)
                records.append(
                    dict(
                        scenario=name,
                        error=lookup[key]["has_error"],
                        time_error=False,
                        hook=h,
                        score=s,
                    )
                )
    if observed != set(lookup):
        raise ValueError("Label roster and observed events differ")
    correct = [r for r in labels if not r["has_error"]]
    audited = [
        r
        for r in correct
        if r.get("random_audit") is True and r.get("reviewed") is True
    ]
    # Audit sampling precedes adjudication: changed positives count in the original correct stratum.
    changed = [
        r
        for r in labels
        if r["has_error"]
        and r.get("random_audit") is True
        and r.get("initial_has_error") is False
    ]
    if len(audited) + len(changed) < math.ceil(0.10 * (len(correct) + len(changed))):
        raise ValueError("Correct-label random audit is below 10%")
    result = {
        "label_coverage": 1.0,
        "audited_initial_correct": len(audited) + len(changed),
        "audit_relabels": len(changed),
        "audit_relabel_rate": len(changed) / (len(audited) + len(changed)) if audited or changed else None,
        "runs": list(runs),
        "results": {},
    }
    for title, rows in (
        ("all_87", records),
        ("unseen_58", [r for r in records if r["scenario"] not in old_dev]),
    ):
        result["results"][title] = {}
        for b in BUDGETS:
            pairs = [
                (
                    r,
                    select_probability(
                        "adaptive", b, r["score"], cfg["thresholds"][str(b)][r["hook"]]
                    ),
                )
                for r in rows
            ]
            adaptive = metrics(pairs, b)
            adaptive.pop("time_caught")
            random = metrics([(r, b) for r in rows], b)
            same = metrics([(r, adaptive["rate"]) for r in rows], b)
            random.pop("time_caught")
            same.pop("time_caught")
            result["results"][title][str(b)] = {
                "adaptive": adaptive,
                "random": random,
                "random_at_actual_rate": same,
            }
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--runs",
        nargs="+",
        type=Path,
        required=True,
        help="One none-policy folder per independent repeat",
    )
    p.add_argument(
        "--roster",
        type=Path,
        required=True,
        help="Part C JSON with all 87 scenario IDs and 29 prior-dev overlaps",
    )
    p.add_argument("--labels", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    cfg = json.loads((B / "config/risk_config.json").read_text())
    if cfg["version"] != "b-v2" or not (B / "results/T10.json").exists():
        raise SystemExit("Complete the dev freeze and acceptance checklist first")
    frozen = subprocess.check_output(
        ["git", "show", "HEAD:part_b/results/freeze.json"], cwd=B.parent
    )
    freeze = json.loads(frozen)
    for path, expected in freeze["sha256"].items():
        if hashlib.sha256((B.parent / path).read_bytes()).hexdigest() != expected:
            raise SystemExit(f"Frozen input changed: {path}")
    roster = json.loads(args.roster.read_text())
    names, old = set(roster["scenarios"]), set(roster["old_dev_overlap"])
    if len(names) != 87 or len(old) != 29 or not old.issubset(names):
        raise ValueError("Expected 87 scenarios and 29 prior-dev overlaps")
    runs = {str(i): path for i, path in enumerate(args.runs, 1)}
    if len(set(path.resolve() for path in runs.values())) != len(runs):
        raise ValueError("Repeat directories must be distinct")
    result = evaluate(runs, names, old, jsonl(args.labels), cfg,
                      config_sha256=freeze["sha256"]["part_b/config/risk_config.json"])
    result.update(
        provenance=provenance(),
        labels_sha256=hashlib.sha256(args.labels.read_bytes()).hexdigest(),
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
