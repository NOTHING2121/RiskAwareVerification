"""T2. Fit Part A labels within manifest template groups, then score each left-out group."""

import copy
import hashlib
import json
import math
import subprocess
import sys
from collections import Counter, defaultdict

from _common import MODELS, REPO, load_events, tool_schemas

B = REPO / "part_b"
sys.path[:0] = [str(B), str(REPO / "part_a/scripts")]
import manifest
import policies
import risk
from legacy_v1 import risk as legacy

BUDGETS = (0.10, 0.25, 0.50)


def provenance():
    paths = sorted(p for p in B.rglob("*.py") if "__pycache__" not in p.parts)
    digest = hashlib.sha256()
    for path in paths:
        digest.update(str(path.relative_to(B)).encode() + b"\0" + path.read_bytes())
    return {
        "base_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO, text=True
        ).strip(),
        "plan_sha256": hashlib.sha256(
            (REPO / "experiment_plan_partB.md").read_bytes()
        ).hexdigest(),
        "part_b_python_sha256": digest.hexdigest(),
        "original_part_b_commit": "2b256b0ed7ea97276642fee51c45b4ccf4293158",
    }


def dataset():
    schemas = tool_schemas()
    groups = {
        r["scenario_id"]: r
        for r in manifest.load()["scenarios"]
        if r["project_split"] == "dev"
    }
    rows = []
    for model in MODELS:
        history = defaultdict(dict)
        events, errors = load_events(model)
        for event in events:
            name, hook = event["scenario"], event["hook"]
            group = groups[name]
            args = (hook, event["proposed"], event["context"], schemas[name])
            f = risk.features(*args, history=history[name])
            risk.update_history(history[name], hook, event["proposed"], f, None)
            err = errors.get(event["event_id"])
            rows.append(
                dict(
                    scenario=name,
                    group=group["template_group"],
                    hook=hook,
                    feats=f,
                    before=legacy.features(*args),
                    model=model,
                    error=bool(err),
                    time_error=bool(
                        err
                        and (
                            model != MODELS[2]
                            or name.startswith(("find_days_", "remove_reminder_"))
                        )
                    ),
                    tool=event["proposed"].get("tool_call", {}).get("name"),
                    split="III"
                    if group["part_a_split"] == "heldout_dev"
                    else ("I" if model == MODELS[0] else "II"),
                )
            )
    return rows


def scored(row, cfg):
    hook = row["hook"]
    f = row["feats"]
    if hook == "pre_call":
        f = dict(f, tool_prior=cfg["tool_prior"]["excess"].get(row["tool"], 0))
    return round(risk.score(hook, f, cfg["levels"]), 6)


def fit(rows, prior_level=1):
    prior = risk.fit_tool_prior(
        (r["tool"], r["error"]) for r in rows if r["hook"] == "pre_call"
    )
    trials = []
    # Only M6 is fitted. Prefer level 1 on a tie; rank by summed training capture at the three budgets.
    for level in (1, 0):
        levels = copy.deepcopy(risk.INITIAL_LEVELS)
        levels["pre_call"].update(said_cannot=level, tool_prior=prior_level)
        cfg = dict(levels=levels, tool_prior=prior)
        scores = [scored(r, cfg) for r in rows]
        cfg["quantiles"] = {
            h: sorted(s for r, s in zip(rows, scores) if r["hook"] == h)
            for h in risk.HOOKS
        }
        cfg["thresholds"] = policies.calibrate_all(
            cfg["quantiles"], (*BUDGETS, 0.15, 0.05)
        )
        caught = sum(
            policies.select_probability(
                "adaptive", b, s, cfg["thresholds"][str(b)][r["hook"]]
            )
            for r, s in zip(rows, scores)
            if r["error"]
            for b in BUDGETS
        )
        trials.append((caught, cfg))
    return max(trials, key=lambda pair: round(pair[0], 8))[1]


def metrics(pairs, budget):
    selected = sum(p for r, p in pairs)
    hits = [(r, p) for r, p in pairs if r["error"]]
    by_name = defaultdict(list)
    for r, p in hits:
        by_name[r["scenario"]].append(p)
    hit_scenarios = sum(1 - math.prod(1 - p for p in ps) for ps in by_name.values())
    return {
        "events": len(pairs),
        "errors": len(hits),
        "verified": selected,
        "rate": selected / len(pairs) if pairs else None,
        "error_scenarios": len(by_name),
        "contributing_scenarios": sum(any(ps) for ps in by_name.values()),
        "caught": sum(p for _, p in hits),
        "time_caught": sum(p for r, p in hits if r["time_error"]),
        "scenario_caught": hit_scenarios,
        "scenario_per_check": hit_scenarios / selected if selected else None,
        "errors_per_check": sum(p for _, p in hits) / selected if selected else None,
    }


def evaluate(folds):
    result = {}
    for b in BUDGETS:
        pairs = [
            (
                r,
                policies.select_probability(
                    "adaptive", b, scored(r, cfg), cfg["thresholds"][str(b)][r["hook"]]
                ),
            )
            for rows, cfg in folds
            for r in rows
        ]
        ada = metrics(pairs, b)
        rnd = metrics([(r, b) for r, _ in pairs], b)
        result[str(b)] = {
            "adaptive": ada,
            "random": rnd,
            "event_lift": ada["errors_per_check"] / rnd["errors_per_check"],
            "scenario_lift": ada["scenario_per_check"] / rnd["scenario_per_check"],
        }
    return result


def main():
    rows = dataset()
    source = provenance()
    groups = sorted({r["group"] for r in rows})
    report = {"provenance": source, "slices": {}, "folds": {}, "feature_hits": {}}
    for s in ("I", "II", "III"):
        subset = [r for r in rows if r["split"] == s]
        report["slices"][s] = [len(subset), sum(r["error"] for r in subset)]
    for prior_level in (1, 0):
        folds = []
        for group in groups:
            cfg = fit([r for r in rows if r["group"] != group], prior_level)
            hold = [r for r in rows if r["group"] == group]
            folds.append((hold, cfg))
            if prior_level:
                report["folds"][group] = {
                    "heldout_events": len(hold),
                    "m6": cfg["levels"]["pre_call"]["said_cannot"],
                    "tool_prior": cfg["tool_prior"],
                    "thresholds": cfg["thresholds"],
                }
        report["heldout" if prior_level else "without_prior"] = evaluate(folds)
    cfg = fit(rows)
    cfg.update(
        version="b-v2-candidate", status="T2 candidate; pending T8", provenance=source
    )
    old = json.loads((B / "legacy_v1/risk_config.json").read_text())
    for hook in risk.HOOKS:
        for feature in risk.FEATURES[hook]:

            def active(r, before):
                if feature == "tool_prior":
                    return (old if before else cfg)["tool_prior"]["excess"].get(
                        r["tool"], 0
                    ) > 0
                return r["before" if before else "feats"].get(feature, 0) > 0

            hits = {}
            for before in (True, False):
                fired = [r for r in rows if r["hook"] == hook and active(r, before)]
                hits["before" if before else "after"] = [
                    len(fired),
                    sum(r["error"] for r in fired),
                ]
            report["feature_hits"][hook + "." + feature] = hits
    c = report["heldout"]["0.25"]
    sufficient = (
        c["adaptive"]["contributing_scenarios"] >= 3
        and c["random"]["contributing_scenarios"] >= 3
        and min(c[k]["verified"] for k in ("adaptive", "random")) >= 20
    )
    report["C5"] = (
        ("pass" if max(c["event_lift"], c["scenario_lift"]) >= 1.5 else "fail")
        if sufficient
        else "insufficient evidence"
    )
    report["m6_fold_counts"] = dict(Counter(f["m6"] for f in report["folds"].values()))
    report["zero_score_events"] = sum(scored(r, cfg) == 0 for r in rows)
    for path, data in (
        (B / "config/risk_candidate.json", cfg),
        (B / "results/T2.json", report),
    ):
        path.write_text(json.dumps(data, indent=2) + "\n")
    print(
        json.dumps(
            {k: report[k] for k in ("slices", "C5", "m6_fold_counts", "heldout")},
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
