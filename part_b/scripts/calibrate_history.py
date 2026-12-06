"""T8. Calibrate cutoffs with the adaptive policy's own diagnostic history on T7 none."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict

from fit_dev import B, REPO, provenance
import manifest
import risk
from policies import select_probability
from replay import prepare, replay, SEEDS
from offline_verdicts import QWEN, build_messages, fingerprint, jsonl

BUDGETS = (0.05, 0.10, 0.15, 0.25, 0.50)
EMPTY = (False, False, frozenset())


def weighted_cut(mass, budget):
    total = sum(mass.values())
    target = budget * total
    higher = 0.0
    for score, count in sorted(mass.items(), reverse=True):
        if higher + count >= target - 1e-12:
            return dict(
                threshold=score,
                tie_probability=min(1.0, max(0.0, (target - higher) / count)),
            )
        higher += count
    raise ValueError("empty or invalid calibration distribution")


def propagate(paths, cfg, cuts, budget):
    """Coalesce equivalent histories, preserving exact probabilities for discrete ties."""
    distributions = {h: Counter() for h in risk.HOOKS}
    for path in paths:
        states = {EMPTY: 1.0}
        for e in path:
            nxt = defaultdict(float)
            h = e["hook"]
            call = e["proposed"].get("tool_call", {}).get("name")
            f = e["base_features"]
            suspicious = bool(
                call and (f["ambiguous"] or f["time_gap"] or f["provenance"] >= 0.5)
            )
            d = e["qwen"]
            flag, invalid = d["error_flag"], bool(d["raw"]["notes"])
            for (previous_flag, last_risky, tools), mass in states.items():
                fs = dict(f, diag_history=float(previous_flag))
                if call:
                    fs["flagged_tool"] = float(call in tools)
                else:
                    fs["after_risky"] = float(last_risky and not e["concedes"])
                s = round(risk.score(h, fs, cfg["levels"]), 6)
                distributions[h][s] += mass
                p = select_probability("adaptive", budget, s, cuts[h])
                if p < 1:
                    nxt[previous_flag, suspicious if call else last_risky, tools] += (
                        mass * (1 - p)
                    )
                if p > 0:
                    nxt[
                        previous_flag or flag,
                        suspicious and (flag or invalid) if call else last_risky,
                        tools | {call} if call and flag else tools,
                    ] += mass * p
            states = nxt
    return distributions


def calibrate(paths, cfg, b):
    cuts = cfg["thresholds"][str(b)]
    for _ in range(100):
        distributions = propagate(paths, cfg, cuts, b)
        rates = {
            h: sum(
                n * select_probability("adaptive", b, s, cuts[h])
                for s, n in mass.items()
            )
            / sum(mass.values())
            for h, mass in distributions.items()
        }
        if max(abs(r - b) for r in rates.values()) < 1e-8:
            break
        cuts = {h: weighted_cut(mass, b) for h, mass in distributions.items()}
    else:
        raise RuntimeError(f"Budget {b}: cutoffs did not converge")
    checks, events = Counter(), Counter()

    def observe(e, score, q, k, final):
        checks[e["hook"]] += q is not None
        events[e["hook"]] += 1

    for seed in SEEDS:
        for path in paths:
            replay(path, cfg, "adaptive_qwen", seed, b, cuts, on_step=observe)
    return cuts, {
        "exact_expected_rates": rates,
        "mean_rates_200_seeds": {h: checks[h] / n for h, n in events.items()},
    }


def load_none(cfg):
    source = B / "data/t7/none_0"
    dev = manifest.select("dev", REPO / "part_a/data/scenario_manifest.json")
    db = sqlite3.connect(f"file:{B / 'results/qwen/cache.sqlite'}?mode=ro", uri=True)
    cached = {k: json.loads(v) for k, v in db.execute("select key,value from verdicts")}
    db.close()
    paths, missing = [], {}
    for name in dev:
        folder = source / name
        tools = json.loads((folder / "tools.json").read_text())
        path = []
        for e in jsonl(folder / "events.jsonl"):
            h = e["hook"]
            msgs = build_messages(
                h, e["context"], e["proposed"], tools, e["tier0"]["diagnostic_flags"]
            )
            key = fingerprint(msgs, h, QWEN)
            if key not in cached:
                missing[key] = (h, msgs)
            path.append(
                prepare(dict(e, trajectory=name, qwen=cached.get(key)), tools, cfg)
            )
        if path:
            paths.append(path)
    return paths, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--approved-missing",
        type=int,
        default=0,
        help="Maximum additional unique Qwen judgments explicitly authorized for T8",
    )
    args = parser.parse_args()
    cfg = json.loads((B / "config/risk_candidate.json").read_text())
    paths, missing = load_none(cfg)
    count = sum(map(len, paths))
    print(
        f"T7 none: {count} events, {len(missing)} distinct prompt hashes missing",
        flush=True,
    )
    if missing and len(missing) > args.approved_missing:
        raise SystemExit(
            "T8 needs additional Qwen judgments; thresholds have not been frozen"
        )
    if missing:
        from q1_backend import review_messages
        from concurrent.futures import ThreadPoolExecutor

        db = sqlite3.connect(B / "results/qwen/cache.sqlite")
        with ThreadPoolExecutor(8) as pool:

            def check(item):
                key, (h, msgs) = item
                return key, json.dumps(review_messages(h, msgs, QWEN))

            for pair in pool.map(check, missing.items()):
                db.execute("insert or replace into verdicts values (?,?)", pair)
                db.commit()
        db.close()
        paths, remaining = load_none(cfg)
        if remaining:
            raise RuntimeError("Missing T8 verdicts after supplemental run")
    report = {
        "provenance": provenance(),
        "events": count,
        "extra_input_count": len(missing),
        "budgets": {},
    }
    for b in BUDGETS:
        cuts, stats = calibrate(paths, cfg, b)
        cfg["thresholds"][str(b)] = cuts
        report["budgets"][str(b)] = stats
    cfg.update(version="b-v2", status="T8 frozen", provenance=report["provenance"])
    for path, data in (
        (B / "results/T8.json", report),
        (B / "results/risk_config_b-v2.json", cfg),
        (B / "config/risk_config.json", cfg),
    ):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(path)


if __name__ == "__main__":
    main()
