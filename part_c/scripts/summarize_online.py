"""Summarize the online test runs: similarity, actual verification rate, flags, repairs and cost.

    python part_c/scripts/summarize_online.py

Reads part_c/data/rep*/<policy>/summary.json and part_c/roster.json. Two cohorts are reported:
all 87 test scenarios, and the 58 that were never in the old dev split (plan §11).
Writes part_c/results/online_summary.json and online_summary.md.

Cost, two calibers (plan §6.1):
  per-call   Qwen review at the measured per-review GPU cost from Part B's T5 batch
             (continuous-running assumption) + DeepSeek regenerations at Sail token rates
             (lower bound: cached input price; upper bound: full input price).
  GPU-time   needs the Modal container lifetimes of the test runs; see gpu_usage_test.py.
             When part_c/results/gpu_test.json exists its total is spread over verified calls.

Similarity comparisons are paired by scenario against the mean of the three none repeats,
with a scenario-level bootstrap 95% interval (2000 resamples, fixed seed). Non-none policies
were run once, so the interval reflects scenario variation only, not run-to-run noise; the
spread between the three none repeats is reported as the noise reference.
"""

import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
C = ROOT / "part_c"
OUT = C / "results"

QWEN_PER_REVIEW_USD = json.loads((ROOT / "part_b/results/gpu_t5.json").read_text())["per_unique_review_usd"]
# DeepSeek-V4.1-Flash on Sail, USD per million tokens: (full input, cached input, output); part_b/scripts/repair_costs.py
DEEPSEEK = (0.09, 0.006, 0.30)
ORDER = ["none_0", "random_0.1", "adaptive_0.1", "random_0.25", "adaptive_0.25",
         "random_0.5", "adaptive_0.5", "always_1"]


def load():
    runs = {}
    for summary in sorted(C.glob("data/rep*/*/summary.json")):
        rep, policy = summary.parent.parent.name, summary.parent.name
        data = json.loads(summary.read_text())
        rows = {r["name"]: r for r in data["runs"]}
        runs[(rep, policy)] = rows
    return runs


def aggregate(rows):
    n = len(rows)
    ev = sum(r["events"] for r in rows)
    ver = sum(r["verified"] for r in rows)
    d = lambda k: sum(r["verification_cost"]["diagnosis"][k] for r in rows)
    c = lambda k: sum(r["verification_cost"]["correction"][k] for r in rows)
    corr_lo = (DEEPSEEK[1] * c("input_tokens") + DEEPSEEK[2] * c("output_tokens")) / 1e6
    corr_hi = (DEEPSEEK[0] * c("input_tokens") + DEEPSEEK[2] * c("output_tokens")) / 1e6
    qwen = d("calls") * QWEN_PER_REVIEW_USD
    return dict(
        scenarios=n,
        mean_similarity=mean(r["similarity"] for r in rows),
        perfect=sum(r["similarity"] >= 0.999 for r in rows),
        events=ev,
        verified=ver,
        actual_rate=ver / ev if ev else 0.0,
        flagged=sum(r["flagged"] for r in rows),
        corrected=sum(r["corrected"] for r in rows),
        scenarios_flagged=sum(r["flagged"] > 0 for r in rows),
        diag_calls=d("calls"),
        diag_tokens_in=d("input_tokens"),
        diag_tokens_out=d("output_tokens"),
        diag_latency_s_mean=(d("latency_ms") / d("calls") / 1000) if d("calls") else None,
        corr_calls=c("calls"),
        corr_tokens_in=c("input_tokens"),
        corr_tokens_out=c("output_tokens"),
        cost_usd_per_call_caliber=dict(qwen=qwen, regen_lower=corr_lo, regen_upper=corr_hi,
                                       total_lower=qwen + corr_lo, total_upper=qwen + corr_hi),
        cost_cents_per_event=dict(lower=100 * (qwen + corr_lo) / ev if ev else 0.0,
                                  upper=100 * (qwen + corr_hi) / ev if ev else 0.0),
    )


def paired(policy_rows, none_mean, rng):
    names = sorted(set(policy_rows) & set(none_mean))
    deltas = [policy_rows[n]["similarity"] - none_mean[n] for n in names]
    boots = []
    for _ in range(2000):
        sample = [deltas[rng.randrange(len(deltas))] for _ in deltas]
        boots.append(mean(sample))
    boots.sort()
    return dict(n=len(deltas), mean_delta=mean(deltas), ci95=(boots[49], boots[1949]),
                better=sum(x > 1e-9 for x in deltas), worse=sum(x < -1e-9 for x in deltas))


def main():
    roster = json.loads((C / "roster.json").read_text())
    cohorts = {"all_87": set(roster["scenarios"]),
               "unseen_58": set(roster["scenarios"]) - set(roster["old_dev_overlap"])}
    assert len(cohorts["all_87"]) == 87 and len(cohorts["unseen_58"]) == 58
    runs = load()
    for (rep, policy), rows in runs.items():
        if set(rows) != cohorts["all_87"]:
            raise SystemExit(f"{rep}/{policy} has {len(rows)} scenarios, expected the 87-scenario roster")
    gpu_path = OUT / "gpu_test.json"
    gpu = json.loads(gpu_path.read_text()) if gpu_path.exists() else None

    result = dict(cohorts={k: len(v) for k, v in cohorts.items()}, pricing=dict(
        qwen_per_review_usd=QWEN_PER_REVIEW_USD, deepseek_usd_per_mtok=DEEPSEEK,
        gpu_time=gpu and {k: gpu[k] for k in ("seconds", "gpu_usd")}), results={})
    for cname, names in cohorts.items():
        rng = random.Random(20261206)
        none_reps = {rep: {n: r for n, r in rows.items() if n in names}
                     for (rep, pol), rows in runs.items() if pol == "none_0"}
        none_mean = {n: mean(none_reps[rep][n]["similarity"] for rep in none_reps) for n in names}
        block = {"none_repeats": {rep: aggregate(list(rows.values())) for rep, rows in sorted(none_reps.items())}}
        sims = [v["mean_similarity"] for v in block["none_repeats"].values()]
        block["none_noise"] = dict(mean=mean(sims), min=min(sims), max=max(sims), range=max(sims) - min(sims))
        block["policies"] = {}
        total_verified = sum(r["verified"] for (rep, pol), rows in runs.items() if pol != "none_0"
                             for n, r in rows.items() if n in cohorts["all_87"])
        for pol in ORDER[1:]:
            rows = {n: r for n, r in runs[("rep1", pol)].items() if n in names}
            agg = aggregate(list(rows.values()))
            agg["vs_none_mean"] = paired(rows, none_mean, rng)
            if gpu and total_verified:
                share = gpu["gpu_usd"] * agg["verified"] / total_verified
                agg["cost_cents_per_event_gpu_time"] = dict(
                    lower=100 * (share + agg["cost_usd_per_call_caliber"]["regen_lower"]) / agg["events"],
                    upper=100 * (share + agg["cost_usd_per_call_caliber"]["regen_upper"]) / agg["events"])
            block["policies"][pol] = agg
        result["results"][cname] = block
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "online_summary.json").write_text(json.dumps(result, indent=1) + "\n")
    (OUT / "online_summary.md").write_text(render(result))
    print(render(result))


def render(res):
    lines = ["# Part C online test results", "",
             "Generated by part_c/scripts/summarize_online.py. Non-none policies: one run each (rep1). "
             "Δ similarity is paired by scenario against the mean of the three none repeats; "
             "the 95% interval is a scenario bootstrap and does not include run-to-run noise.", ""]
    for cname, block in res["results"].items():
        nn = block["none_noise"]
        lines += [f"## {cname.replace('_', ' ')} scenarios", "",
                  f"none repeats: " + ", ".join(f"{rep} {v['mean_similarity']:.3f}" for rep, v in block["none_repeats"].items())
                  + f" (range {nn['range']:.3f}, mean {nn['mean']:.3f})", "",
                  "| policy | actual rate | verified | flagged | corrected | mean sim | Δ vs none (95% CI) | better/worse | perfect | ¢/event (per-call) |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for rep, v in block["none_repeats"].items():
            lines.append(f"| none ({rep}) | 0 | 0 | 0 | 0 | {v['mean_similarity']:.3f} | — | — | {v['perfect']} | 0 |")
        for pol, v in block["policies"].items():
            p = v["vs_none_mean"]
            cost = v["cost_cents_per_event"]
            lines.append(
                f"| {pol} | {v['actual_rate']:.3f} | {v['verified']} | {v['flagged']} | {v['corrected']} | "
                f"{v['mean_similarity']:.3f} | {p['mean_delta']:+.3f} ({p['ci95'][0]:+.3f}, {p['ci95'][1]:+.3f}) | "
                f"{p['better']}/{p['worse']} | {v['perfect']} | {cost['lower']:.4f}–{cost['upper']:.4f} |")
        lines.append("")
    pr = res["pricing"]
    lines += ["Pricing: Qwen review USD %.6f per call (Part B T5, continuous-running caliber); "
              "DeepSeek regeneration USD %s per M tokens (full in, cached in, out). " % (pr["qwen_per_review_usd"], pr["deepseek_usd_per_mtok"])
              + ("GPU-time caliber: USD %.4f over %.0f s." % (pr["gpu_time"]["gpu_usd"], pr["gpu_time"]["seconds"])
                 if pr["gpu_time"] else "GPU-time caliber pending (run gpu_usage_test.py)."), ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
