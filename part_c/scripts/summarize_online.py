"""Summarize the frozen online test runs for the 87- and 58-scenario cohorts.

By default require rep1, rep2 and rep3 for every policy and include additional
non-none repeats found on disk. --reps rep1 selects just that non-none repeat.
None always uses its three original repeats. --out selects the output directory.

Comparisons average within scenario, then resample scenarios or whole template
groups (2,000 draws, fixed seed). Random/adaptive seeds depend on policy,
scenario and budget and repeat across runs. Repeat spread primarily reflects
the agent and user simulator. Rates and costs per event pool event counts.
GPU-time costs use verified calls only within each metered batch.
"""

import argparse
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


REPEATS = ("rep1", "rep2", "rep3")
SEED = 20261206
METRICS = ("mean_similarity", "actual_rate", "verified", "flagged", "corrected")
GPU_BATCHES = {"gpu_test.json": ("rep1",), "gpu_test_rep2_rep3.json": ("rep2", "rep3")}


def load(requested, names):
    paths = {p.name: p for p in (C / "data").glob("rep*") if p.is_dir() and p.name[3:].isdigit()}
    reps = requested or sorted(set(paths) | set(REPEATS), key=lambda r: int(r[3:]))
    if len(set(reps)) != len(reps):
        raise SystemExit("Duplicate --reps")
    if any(not r.startswith("rep") or not r[3:].isdigit() for r in reps):
        raise SystemExit("Repeat names must be rep followed by a number")
    runs, issues = {}, []
    for pol in ORDER:
        runs[pol] = {}
        for rep in REPEATS if pol == "none_0" else reps:
            folder = C / "data" / rep / pol
            if requested is None and rep not in REPEATS and not folder.exists():
                continue
            summary = folder / "summary.json"
            if not summary.is_file():
                partial = {p.parent.name for p in folder.glob("*/events.jsonl")}
                msg = f"{rep}/{pol}: missing summary"
                if partial:
                    msg += f"; missing scenarios: {sorted(names - partial)}"
                else:
                    msg += f"; all {len(names)} scenarios missing"
                issues.append(msg)
                continue
            data = json.loads(summary.read_text())
            rows = {r["name"]: r for r in data["runs"]}
            complete = {p.parent.name for p in folder.glob("*/events.jsonl")}
            if (set(rows) != names or complete != names or len(data["runs"]) != len(names)
                    or data["scenarios"] != len(names) or data["failed"] or any(r["error"] for r in rows.values())):
                issues.append(f"{rep}/{pol}: missing={sorted(names - (set(rows) & complete))}, "
                              f"unexpected={sorted((set(rows) | complete) - names)}, "
                              f"rows={len(data['runs'])}, scenarios={data['scenarios']}, failed={data['failed']}")
            runs[pol][rep] = rows
    if issues:
        raise SystemExit("Incomplete test runs:\n" + "\n".join(issues))
    return runs, reps


def gpu_rates(selected_repeats):
    """Use the full 87-scenario batch as denominator even for a subset report."""
    rates, batches = {}, {}
    for filename, reps in GPU_BATCHES.items():
        if not set(reps).intersection(selected_repeats):
            continue
        path = OUT / filename
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        summaries = [C / "data" / rep / pol / "summary.json" for rep in reps for pol in ORDER[1:]]
        if not all(p.exists() for p in summaries):
            continue
        items = [json.loads(p.read_text()) for p in summaries]
        if any(d["failed"] or d["scenarios"] != 87 for d in items):
            continue
        calls = sum(d["verified"] for d in items)
        if not calls:
            raise ValueError(f"No verified calls for {filename}")
        rates.update(dict.fromkeys(reps, data["gpu_usd"] / calls))
        batches[filename] = dict(reps=reps, verified=calls, seconds=data["seconds"], gpu_usd=data["gpu_usd"])
    return rates, batches


def gpu_cost(agg, usd):
    if usd is None:
        return None
    cost = agg["cost_usd_per_call_caliber"]
    return {bound: 100 * (usd + cost["regen_" + bound]) / agg["events"] for bound in ("lower", "upper")}


def spread(values):
    return dict(mean=mean(values), min=min(values), max=max(values), range=max(values) - min(values))


def policy_stats(runs, names, rates):
    per_rep, pooled_rows, gpu = {}, [], []
    for rep, by_name in runs.items():
        rows = [by_name[n] for n in names]
        pooled_rows.extend(rows)
        stats = aggregate(rows)
        amount = None
        if not stats["verified"]:
            amount = 0
        elif rep in rates:
            amount = rates[rep] * stats["verified"]
        gpu.append(amount)
        stats["gpu_usd"] = amount
        stats["cost_cents_per_event_gpu_time"] = gpu_cost(stats, amount)
        per_rep[rep] = stats
    pooled = aggregate(pooled_rows)
    pooled.update(scenarios=len(names), scenario_runs=len(pooled_rows), repeats=per_rep,
                  spread={k: spread([s[k] for s in per_rep.values()]) for k in METRICS},
                  cost_cents_per_event_gpu_time=gpu_cost(pooled, None if None in gpu else sum(gpu)),
                  gpu_pending=[rep for rep, amount in zip(per_rep, gpu) if amount is None])
    return pooled


def bootstrap(groups):
    # Sample clusters with replacement, preserving scenario weights when group sizes differ.
    rng = random.Random(SEED)
    totals = [(sum(v), len(v)) for v in groups]
    draws = []
    for _ in range(2000):
        s = n = 0
        for _ in totals:
            subtotal, count = totals[rng.randrange(len(totals))]
            s += subtotal
            n += count
        draws.append(s / n)
    draws.sort()
    return [draws[49], draws[1949]]


def comparisons(runs, stats, names, templates):
    means = {pol: {n: mean(rows[n]["similarity"] for rows in reps.values()) for n in names}
             for pol, reps in runs.items()}
    pairs = [(p, "none_0") for p in ORDER[1:]]
    pairs += [(f"adaptive_{b}", "always_1") for b in ("0.1", "0.25", "0.5")]
    pairs += [(f"adaptive_{b}", f"random_{b}") for b in ("0.1", "0.25", "0.5")]
    pairs.append(("adaptive_0.1", "random_0.25"))
    results = []
    for left, right in pairs:
        delta = [means[left][n] - means[right][n] for n in names]
        groups = defaultdict(list)
        for n, diff in zip(names, delta):
            groups[templates[n]].append(diff)
        results.append(dict(left=left, right=right, n=len(names), template_groups=len(groups),
                            mean_delta=mean(delta), ci95=bootstrap([[x] for x in delta]),
                            template_ci95=bootstrap(list(groups.values())),
                            better=sum(x > 1e-9 for x in delta), worse=sum(x < -1e-9 for x in delta),
                            left_rate=stats[left]["actual_rate"], right_rate=stats[right]["actual_rate"],
                            post_hoc=(left, right) == pairs[-1]))
    return results


def cost_text(bounds):
    return "pending" if bounds is None else f"{bounds['lower']:.4f}–{bounds['upper']:.4f}"


def render(res):
    lines = ["# Part C online test results", "",
             "Similarity is averaged within scenario over repeats. Counts are pooled across repeats. "
             "Verification rates and cents/event divide pooled totals by pooled events. "
             "Random/adaptive use the same policy/scenario/budget seed in every repeat. "
             "Repeat variation primarily reflects the agent and user simulator.", ""]
    for cohort, block in res["results"].items():
        lines += [f"## {cohort}", "",
                  "| policy | repeats | similarity | events | verified | flagged | corrected | actual rate | ¢/event per-call | ¢/event GPU-time |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for pol, s in block["policies"].items():
            lines.append(f"| {pol} | {len(s['repeats'])} | {s['mean_similarity']:.3f} | {s['events']} | "
                         f"{s['verified']} | {s['flagged']} | {s['corrected']} | {s['actual_rate']:.3%} | "
                         f"{cost_text(s['cost_cents_per_event'])} | {cost_text(s['cost_cents_per_event_gpu_time'])} |")
        lines += ["", "### Repeat results", "",
                  "| policy | repeat | similarity | actual rate | verified | flagged | corrected | ¢/event GPU-time |",
                  "|---|---|---:|---:|---:|---:|---:|---:|"]
        for pol, s in block["policies"].items():
            for rep, v in s["repeats"].items():
                lines.append(f"| {pol} | {rep} | {v['mean_similarity']:.3f} | {v['actual_rate']:.3%} | "
                             f"{v['verified']} | {v['flagged']} | {v['corrected']} | {cost_text(v['cost_cents_per_event_gpu_time'])} |")
        lines += ["", "### Distribution across repeats", "", "| policy | metric | mean | min | max | range |", "|---|---|---:|---:|---:|---:|"]
        for pol, s in block["policies"].items():
            for metric, r in s["spread"].items():
                lines.append(f"| {pol} | {metric} | " + " | ".join(f"{r[k]:.4f}" for k in ("mean","min","max","range")) + " |")
        lines += ["", "### Paired similarity differences", "",
                  "95% bootstrap intervals use 2,000 resamples with seed 20261206. "
                  "The first resamples paired scenarios and the second resamples whole template groups.", "",
                  "| left − right | Δ | scenario 95% CI | template 95% CI | left / right verification rates |",
                  "|---|---:|---:|---:|---:|"]
        for c in block["comparisons"]:
            tag = "（事后选的、实际送检率接近的比较）" if c["post_hoc"] else ""
            ci = lambda v: f"[{v[0]:+.3f}, {v[1]:+.3f}]"
            lines.append(f"| {c['left']} − {c['right']}{tag} | {c['mean_delta']:+.3f} | {ci(c['ci95'])} | "
                         f"{ci(c['template_ci95'])} | {c['left_rate']:.2%} / {c['right_rate']:.2%} |")
        lines.append("")
    lines += ["Per-call pricing uses Part B's T5 Qwen unit cost plus DeepSeek regeneration token costs. "
              "GPU-time pricing allocates each recorded batch only to verified calls in the corresponding repeats. "
              "An unmetered repeat with verified calls is pending.", ""]
    for filename, batch in res["pricing"]["gpu_batches"].items():
        lines.append(f"- {filename} ({', '.join(batch['reps'])}): {batch['seconds']:.1f} GPU seconds, USD {batch['gpu_usd']:.4f}.")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reps", nargs="+", help="Non-none repeats, e.g. --reps rep1")
    parser.add_argument("--out", type=Path, default=OUT, help="Directory for both online_summary files")
    args = parser.parse_args()
    roster = json.loads((C / "roster.json").read_text())
    all_names, old = set(roster["scenarios"]), set(roster["old_dev_overlap"])
    if len(all_names) != 87 or len(old) != 29 or not old <= all_names:
        raise ValueError("Invalid 87/58 roster")
    manifest = json.loads((ROOT / "part_a/data/scenario_manifest.json").read_text())
    templates = {r["scenario_id"]: r["template_group"] for r in manifest["scenarios"]}
    runs, reps = load(args.reps, all_names)
    rates, batches = gpu_rates(reps)
    res = dict(non_none_repeats=reps, pricing=dict(qwen_per_review_usd=QWEN_PER_REVIEW_USD,
               deepseek_usd_per_mtok=DEEPSEEK, gpu_batches=batches), results={})
    for cohort, subset in (("all_87", all_names), ("unseen_58", all_names - old)):
        names = sorted(subset)
        stats = {pol: policy_stats(per_rep, names, rates) for pol, per_rep in runs.items()}
        res["results"][cohort] = dict(policies=stats, comparisons=comparisons(runs, stats, names, templates))
    args.out.mkdir(parents=True, exist_ok=True)
    for ext, content in (("md", render(res)), ("json", json.dumps(res, indent=1) + "\n")):
        path = args.out / f"online_summary.{ext}"
        path.write_text(content)
    print(f"Wrote online_summary.md and online_summary.json to {args.out}")


if __name__ == "__main__":
    main()
