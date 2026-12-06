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


def paths(cfg):
    verdicts = judged("dev")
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


def main():
    cfg = json.loads((B / "config/risk_config.json").read_text())
    if cfg["version"] != "b-v2":
        raise ValueError("T9 requires the T8 freeze")
    rows = paths(cfg)
    arms = {}
    for arm in "ABCDEFG":
        arms[arm] = measure(rows, cfg, arm)
        for split, stats in arms[arm].items():
            m = lambda key: stats[key]["mean"]
            # Provider's published default tariff per million tokens. Unknown cached input is shown as bounds.
            cached = m("kimi_cached_tokens")
            unknown = m("kimi_cache_unknown_tokens")
            upper = (
                (m("kimi_input_tokens") - cached) * 1.5
                + cached * 0.2
                + m("kimi_output_tokens") * 10
            ) / 1e6
            q_per_call = m("qwen_calls") * 0.00098
            stats["diagnosis_usd_per_event"] = {
                "continuous_qwen_assumption": 0.00098,
                "lower": (q_per_call + upper - unknown * 1.3 / 1e6) / m("events"),
                "upper": (q_per_call + upper) / m("events"),
            }
    output = dict(
        provenance=provenance(),
        seeds=[0, 199],
        arms=arms,
        gates=checks(arms),
        pricing="https://docs.sailresearch.com/pricing",
        price_scope="Diagnostic only; counterfactual corrections and per-arm GPU duration are unobserved.",
    )
    (RESULTS / "T9.json").write_text(json.dumps(output, indent=2) + "\n")
    print({k: r["status"] for k, r in output["gates"].items()})


if __name__ == "__main__":
    main()
