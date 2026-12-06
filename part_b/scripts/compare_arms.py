"""T9. Replay frozen policies on three dev slices, confirmed probes and independent perturbations."""

import json
from collections import defaultdict
from pathlib import Path

from _common import MODELS, load_events, tool_schemas
from fit_dev import B, REPO, provenance
from offline_verdicts import DATA, KIMI, QWEN, build_messages, fingerprint, jsonl
from replay import measure, prepare

RESULTS = B / "results"


def judged(stage):
    return {
        model: {
            r["prompt_hash"]: r["diagnosis"]
            for r in jsonl(RESULTS / tag / f"{stage}.jsonl")
        }
        for tag, model in (("qwen", QWEN), ("kimi", KIMI))
    }


def estimate_repairs():
    """Transfer T7 DeepSeek regeneration token means to dev actors, exposing the assumption."""
    from statistics import mean
    from repair_costs import RATES, prepare_request

    samples = defaultdict(list)
    for path in (B / "data/t7/always_1").glob("*/events.jsonl"):
        for r in jsonl(path):
            if (r.get("correction") or {}).get("applied") == "regenerate":
                samples[r["hook"]].append(r["cost"]["correction"])
    pooled = [c for subset in samples.values() for c in subset]
    if not pooled:
        return {}
    source = {(m, e["event_id"]): e for m in MODELS for e in load_events(m)[0]}
    schema = tool_schemas()
    estimates = {}
    for tag in ("qwen", "kimi"):
        for v in jsonl(RESULTS / tag / "dev.jsonl"):
            if not v["diagnosis"]["error_flag"]:
                continue
            m, eid = v["group"], v["id"]
            e = source[m, eid]
            regenerate = (
                prepare_request(
                    e["hook"],
                    e["context"],
                    e["proposed"],
                    schema[e["scenario"]],
                    v["diagnosis"],
                )
                is not None
            )
            ref = samples[e["hook"]] or pooled
            inp = mean(r["input_tokens"] for r in ref) if regenerate else 0.0
            out = mean(r["output_tokens"] for r in ref) if regenerate else 0.0
            full, cached, output = RATES[m]
            estimates[tag, m, eid] = {
                "estimated": regenerate,
                "lower_usd": (cached * inp + output * out) / 1e6,
                "upper_usd": (full * inp + output * out) / 1e6,
                "reference_regenerations": len(ref),
            }
    return estimates


def paths(cfg):
    verdicts = judged("dev")
    cost_file = RESULTS / "repair_costs.json"
    repair_data = json.loads(cost_file.read_text()) if cost_file.exists() else {}
    repairs = {} if repair_data.get("paired_complete") else estimate_repairs()
    repairs.update({
            (r["tag"], r["model"], r["id"]): r["cost"]
            for r in repair_data.get("events", []) if r["cost"] is not None
        })
    held = {r["id"].split("#")[0] for r in jsonl(DATA / "heldout_natural.jsonl")}
    schemas = tool_schemas()
    natural = defaultdict(list)
    for model in MODELS:
        events, errors = load_events(model)
        for e in events:
            name, h = e["scenario"], e["hook"]
            group = f"{model}|{name}"
            messages = build_messages(h, e["context"], e["proposed"], schemas[name])
            natural[group].append(
                prepare(
                    dict(
                        e,
                        trajectory=group,
                        repairs={
                            tag: repairs.get((tag, model, e["event_id"]))
                            for tag in ("qwen", "kimi")
                        },
                        error=e["event_id"] in errors,
                        split="III"
                        if name in held
                        else ("I" if model == MODELS[0] else "II"),
                        qwen=verdicts[QWEN][fingerprint(messages, h, QWEN)],
                        kimi=verdicts[KIMI][fingerprint(messages, h, KIMI)],
                    ),
                    schemas[name],
                    cfg,
                )
            )
    out = list(natural.values())
    probe_verdicts = judged("probe")
    confirmed = {
        r["input_hash"]
        for r in jsonl(RESULTS / "probe_review.jsonl")
        if r["human_confirmed"] is True
    }
    probes = defaultdict(list)
    for e in jsonl(RESULTS / "probe_events.jsonl"):
        h = e["hook"]
        messages = build_messages(h, e["context"], e["proposed"], e["tools"])
        probes[e["trajectory"]].append(
            prepare(
                dict(
                    e,
                    error=True if e["input_hash"] in confirmed else None,
                    split="probe",
                    qwen=probe_verdicts[QWEN][fingerprint(messages, h, QWEN)],
                    kimi=probe_verdicts[KIMI][fingerprint(messages, h, KIMI)],
                ),
                e["tools"],
                cfg,
            )
        )
    out.extend(probes.values())
    # Each perturbation branches from its own unmodified natural prefix; sibling perturbations never share history.
    qpred = {
        r["id"]: r for r in jsonl(REPO / "part_a/finetune/runs/preds_lora_q1v1.jsonl")
    }
    kpred = {
        r["prompt_hash"]: r["diagnosis"] for r in jsonl(RESULTS / "kimi/heldout.jsonl")
    }
    for e in jsonl(DATA / "heldout_perturbed.jsonl"):
        origin = e["id"].split(":p-")[0]
        name = origin.split("#")[0]
        trajectory = natural[f"DeepSeek|{name}"]
        i = next(i for i, r in enumerate(trajectory) if r["event_id"] == origin)
        old = trajectory[i]
        h = e["hook"]
        text = (
            e["messages"][1]["content"].rsplit("\n# Proposed ", 1)[1].split("\n", 1)[1]
        )
        if h == "pre_call":
            tool, args = text.split("(", 1)
            proposed = {"tool_call": {"name": tool, "arguments": json.loads(args[:-1])}}
        else:
            proposed = {"message": text}
        if build_messages(h, old["context"], proposed, schemas[name]) != e["messages"]:
            raise ValueError(f"Perturbation input mismatch {e['id']}")
        pred = qpred[e["id"]]
        q = dict(
            error_flag=pred["pred_flag"],
            raw={"notes": [] if pred["valid"] else ["invalid"]},
            cost=dict(
                input_tokens=pred["input_tokens"],
                output_tokens=pred["output_tokens"],
                latency_ms=1000 * pred["latency_s"],
            ),
        )
        group = f"perturb|{e['id']}"
        corrupted = prepare(
            dict(
                trajectory=group,
                context=old["context"],
                hook=h,
                proposed=proposed,
                scenario=name,
                split="perturbed",
                error=True,
                qwen=q,
                kimi=kpred[fingerprint(e["messages"], h, KIMI)],
            ),
            schemas[name],
            cfg,
        )
        out.append(
            [dict(r, trajectory=group, prefix_only=True) for r in trajectory[:i]]
            + [corrupted]
        )
    return out


def condition(n, d, metric_n, metric_d, op, factor):
    a, b = n[metric_n]["mean"], d[metric_d]["mean"]
    # Conservative source count: minimum support across the reported central simulation interval.
    sources = n[metric_n + "_scenarios"]["p05"]
    status = (
        "insufficient evidence"
        if b < 20 or sources < 3
        else ("pass" if op(a, b * factor) else "fail")
    )
    return dict(
        numerator=a, denominator=b, numerator_scenarios_p05=sources, status=status
    )


def checks(arms):
    import operator as op

    out = {}
    for key, left, right, fp_factor, tp_factor in (
        ("C1", "A", "A", 0.5, 0.1),
        ("C2", "E", "B", 0.5, 0.9),
        ("C3", "F", "A", 1.5, 1.3),
        ("C4", "C", "A", 0.5, 0.8),
    ):
        own, ref = arms[left], arms[right]
        c1 = key == "C1"
        result = {
            "false_positive": condition(
                own["III"],
                ref["III"],
                "zero_fp" if c1 else "false_positive",
                "false_positive",
                op.ge if c1 else op.le,
                fp_factor,
            )
        }
        for split in ("probe", "perturbed"):
            result[split] = condition(
                own[split],
                ref[split],
                "zero_tp" if c1 else "detected",
                "detected",
                op.le if c1 else op.ge,
                tp_factor,
            )
        if not c1:
            result["cost"] = {
                "status": "unmeasured",
                "reason": "Offline baseline has no paired regeneration or arm-specific billed GPU runtime.",
            }
        states = [r["status"] for r in result.values()]
        result["status"] = (
            "insufficient evidence"
            if "insufficient evidence" in states
            else "fail"
            if "fail" in states
            else "insufficient evidence"
            if "unmeasured" in states
            else "pass"
        )
        out[key] = result
    return out


def cost_of(stats, gpu_unit):
    def value(key):
        return stats[key]["mean"]

    cached = value("kimi_cached_tokens")
    unknown = value("kimi_cache_unknown_tokens")
    upper = (
        (value("kimi_input_tokens") - cached) * 1.5
        + cached * 0.2
        + value("kimi_output_tokens") * 10
    ) / 1e6
    q = value("qwen_calls") * gpu_unit
    n = value("events")
    measured = value("unmeasured_repairs") == 0
    return {
        "diagnosis_lower": (q + upper - unknown * 1.3 / 1e6) / n,
        "diagnosis_upper": (q + upper) / n,
        "estimated_regenerations": value("estimated_repairs"),
        "unmeasured_regenerations": value("unmeasured_repairs"),
        "regeneration_lower": value("regeneration_lower_usd") / n if measured else None,
        "regeneration_upper": value("regeneration_upper_usd") / n if measured else None,
        "total_lower": (
            q + upper - unknown * 1.3 / 1e6 + value("regeneration_lower_usd")
        )
        / n
        if measured
        else None,
        "total_upper": (q + upper + value("regeneration_upper_usd")) / n
        if measured
        else None,
    }


def natural_cost(arm, unit):
    slices = [
        (cost_of(arm[s], unit), arm[s]["events"]["mean"]) for s in ("I", "II", "III")
    ]
    if any(cost["total_lower"] is None for cost, n in slices):
        return None
    return [
        sum(cost[key] * n for cost, n in slices) / sum(n for cost, n in slices)
        for key in ("total_lower", "total_upper")
    ]


def relative_cost(cost, reference):
    if not cost or not reference or reference[0] <= 0:
        return None
    return [cost[0] / reference[1], cost[1] / reference[0]]


def matched_kimi(rows, cfg, target, unit):
    from calibrate_history import exact_cuts, load_none

    baseline, missing = load_none(cfg)
    if missing:
        raise ValueError("Incomplete T8 calibration inputs")
    natural = [
        t
        for t in rows
        if t[0]["split"] in ("I", "II", "III")
        and not t[0].get("prefix_only")
        and t[-1]["split"] != "perturbed"
    ]
    low, high = 0.0, 1.0
    best = None
    for _ in range(12):
        b = (low + high) / 2
        cuts, _ = exact_cuts(baseline, cfg, b)
        trial = dict(cfg, thresholds={**cfg["thresholds"], str(b): cuts})
        observed = natural_cost(measure(natural, trial, "C", b), unit)
        mid = sum(observed) / 2
        err = abs(mid - target)
        if best is None or err < best[0]:
            best = (err, b, cuts, observed)
        if err <= target * 0.01:
            break
        if mid < target:
            low = b
        else:
            high = b
    _, b, cuts, observed = best
    trial = dict(cfg, thresholds={**cfg["thresholds"], str(b): cuts})
    return dict(
        budget=b,
        cuts=cuts,
        target_usd=target,
        actual_usd=observed,
        arms=measure(rows, trial, "C", b),
    )


def compare_costs(arms, rows, cfg, unit):
    import operator as op

    decisions = checks(arms)
    matched = {}
    reference = natural_cost(arms["A"], unit)
    for name, arm, fp_factor, tp_factor in (
        ("C2", "E", 0.5, 0.9),
        ("C3", "F", 1.5, 1.3),
        ("C4", "C", 0.5, 0.8),
    ):
        cost = natural_cost(arms[arm], unit)
        ratio = relative_cost(cost, reference)
        if ratio is None:
            continue
        lo, hi = ratio
        verdict = "pass"
        needs_match = (lo > 1.2 or hi < 0.8) if name == "C4" else lo > 1.2
        if name != "C4" and lo > 1.8:
            verdict = "fail"
        if needs_match:
            target = sum(reference if name == "C4" else cost) / 2
            if target not in matched:
                matched[target] = matched_kimi(rows, cfg, target, unit)
            alt = matched[target]
            alt_ratio = relative_cost(
                alt["actual_usd"], reference if name == "C4" else cost
            )
            if alt_ratio[0] < 0.8 or alt_ratio[1] > 1.2:
                verdict = "insufficient evidence"
            left, right = (
                (alt["arms"], arms["A"]) if name == "C4" else (arms[arm], alt["arms"])
            )
            for split in ("III", "probe", "perturbed"):
                fp = split == "III"
                metric = "false_positive" if fp else "detected"
                decisions[name]["matched_" + split] = condition(
                    left[split],
                    right[split],
                    metric,
                    metric,
                    op.le if fp else op.ge,
                    fp_factor if fp else tp_factor,
                )
            decisions[name]["matched_budget"] = alt["budget"]
            decisions[name]["matched_cost_ratio"] = alt_ratio
        elif name == "C4" and (lo < 0.8 or hi > 1.2):
            verdict = "insufficient evidence"
        elif name != "C4" and (lo <= 1.2 < hi or lo <= 1.8 < hi):
            verdict = "insufficient evidence"
        decisions[name]["cost"] = {"status": verdict, "relative_to_A": ratio}
        conditions = [
            v["status"]
            for k, v in decisions[name].items()
            if isinstance(v, dict)
            and "status" in v
            and not (
                name == "C4"
                and needs_match
                and k in ("false_positive", "probe", "perturbed")
            )
        ]
        decisions[name]["status"] = (
            "insufficient evidence"
            if "insufficient evidence" in conditions
            else "fail"
            if "fail" in conditions
            else "pass"
        )
    return decisions, [dict(target=k, **v) for k, v in matched.items()]


def main():
    cfg = json.loads((B / "config/risk_config.json").read_text())
    if cfg["version"] != "b-v2":
        raise ValueError("T9 requires the T8 freeze")
    rows = paths(cfg)
    gpu = json.loads((RESULTS / "gpu_t5.json").read_text())
    list_unit = 0.00098
    measured_unit = gpu["per_unique_review_usd"]
    arms = {arm: measure(rows, cfg, arm) for arm in "ABCDEFG"}
    for arm in arms.values():
        for stats in arm.values():
            stats["cost_usd_per_event"] = {
                "continuous_per_call": cost_of(stats, list_unit),
                "t5_batch_amortized": cost_of(stats, measured_unit),
            }
    decisions, matched = compare_costs(arms, rows, cfg, list_unit)
    batch_decisions, batch_matched = compare_costs(arms, rows, cfg, measured_unit)
    cost_file = RESULTS / "repair_costs.json"
    paired = json.loads(cost_file.read_text()) if cost_file.exists() else {}
    measured_repairs = paired.get("paired_complete", False)
    if not measured_repairs:
        for decisions_for_price in (decisions, batch_decisions):
            for name in ("C2", "C3", "C4"):
                gate = decisions_for_price[name]
                gate["cost"]["measurement"] = (
                    "Measured paired usages where available; missing usages estimated from T7 by hook and actor tariff."
                )
                gate["cost"]["estimated_status"] = gate["cost"]["status"]
                gate["cost"]["status"] = "unmeasured"
                if gate["status"] == "pass":
                    gate["status"] = "insufficient evidence"
    output = dict(
        provenance=provenance(),
        seeds=[0, 199],
        arms=arms,
        gates=decisions,
        cost_matched=matched,
        regeneration_cost_source="paired executions"
        if measured_repairs
        else "available paired executions plus T7 estimates for missing usages",
        paired_counts={k: paired.get(k) for k in ("distinct_requests", "attempted", "measured")},
        t5_batch_sensitivity={"gates": batch_decisions, "cost_matched": batch_matched},
        pricing="https://docs.sailresearch.com/pricing",
        gpu_measurement=gpu,
        price_scope="Natural-dev counterfactual cost applies recorded tokens and observed repairs when available. T5 GPU dollars are a measured whole-batch amount. Amortization is an estimate for a different arm, not that arm's bill.",
    )
    (RESULTS / "T9.json").write_text(json.dumps(output, indent=2) + "\n")
    print({k: r["status"] for k, r in decisions.items()})


if __name__ == "__main__":
    main()
