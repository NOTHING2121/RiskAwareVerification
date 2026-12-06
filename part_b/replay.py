"""Replay each policy on an uncorrected trajectory with only its own observed verdicts."""

import random
from collections import defaultdict
from statistics import mean

from policies import select_probability
import risk

SEEDS = range(200)


def prepare(event, tools, config):
    """Cache only quantities independent of a policy's decisions."""
    hook = event["hook"]
    f = risk.features(
        hook,
        event["proposed"],
        event["context"],
        tools,
        tool_prior=config["tool_prior"]["excess"],
    )
    return dict(
        event,
        base_features=f,
        concedes=bool(
            hook == "pre_response"
            and risk.CONCEDE_RE.search(event["proposed"]["message"])
        ),
    )


def replay(trajectory, config, arm, seed, budget=None, cuts=None, on_step=None):
    """A callback sees the pre-action state and final verdict for accounting or calibration."""
    group = trajectory[0]["trajectory"]
    budget = (
        budget
        if budget is not None
        else {"C": 0.10, "D": 0.10, "F": 0.05, "G": 0.15}.get(arm, 0)
    )
    cuts = cuts if cuts is not None else config["thresholds"].get(str(budget), {})
    rng = random.Random(f"{seed}|{group}|{arm}|{budget}")
    history = {}
    for event in trajectory:
        hook, proposed = event["hook"], event["proposed"]
        feats = event["base_features"].copy()
        feats["diag_history"] = float(bool(history.get("diagnostic_flags")))
        if hook == "pre_response":
            feats["after_risky"] = float(
                bool(history.get("last_risky") and not event["concedes"])
            )
        else:
            feats["flagged_tool"] = float(
                proposed["tool_call"]["name"] in history.get("flagged_tools", ())
            )
        score = round(risk.score(hook, feats, config["levels"]), 6)
        draw = rng.random()
        if arm in ("C", "G", "F", "adaptive_qwen"):
            selected = draw < select_probability("adaptive", budget, score, cuts[hook])
        elif arm == "D":
            selected = draw < budget
        elif arm == "B":
            selected = score > 0
        elif arm in ("A", "E"):
            selected = True
        else:
            raise ValueError(arm)
        q = k = None
        if arm in ("A", "E", "F") or (arm in ("B", "adaptive_qwen") and selected):
            q = event["qwen"]
        if (
            (arm in ("C", "D", "G") and selected)
            or (arm == "E" and q["error_flag"])
            or (arm == "F" and selected and not q["error_flag"])
        ):
            k = event["kimi"]
        final = k if k is not None else q
        if on_step is not None:
            on_step(event, score, q, k, final)
        risk.update_history(history, hook, proposed, feats, final)


def distribution(values):
    ordered = sorted(values)

    def quantile(p):
        pos = (len(ordered) - 1) * p
        lo = int(pos)
        return ordered[lo] + (ordered[min(len(ordered) - 1, lo + 1)] - ordered[lo]) * (
            pos - lo
        )

    return dict(mean=mean(values), p05=quantile(0.05), p95=quantile(0.95))


def measure(trajectories, config, arm, budget=None):
    out = defaultdict(lambda: defaultdict(list))
    for seed in SEEDS:
        totals = defaultdict(lambda: defaultdict(float))
        sources = defaultdict(lambda: defaultdict(set))

        def observe(event, score, q, k, final):
            if event.get("prefix_only"):
                return
            split = event["split"]
            error = event.get("error")
            flags = bool(final and final["error_flag"])
            repair = (
                event.get("repairs", {}).get("kimi" if k is not None else "qwen")
                if flags
                else None
            )
            totals[split]["unmeasured_repairs"] += int(flags and repair is None)
            totals[split]["estimated_repairs"] += int(bool(repair and repair.get("estimated")))
            for bound in ("lower_usd", "upper_usd"):
                amount = repair[bound] if repair else 0
                totals[split]["regeneration_" + bound] += amount
                totals[split]["false_positive_regeneration_" + bound] += (
                    amount if error is False else 0
                )
            indicators = {
                "events": True,
                "positive": error is True,
                "negative": error is False,
                "sent": final is not None,
                "selected_errors": final is not None and error is True,
                "flagged": flags,
                "detected": flags and error is True,
                "false_positive": flags and error is False,
                "zero_score": score == 0,
                "zero_fp": score == 0 and flags and error is False,
                "zero_tp": score == 0 and flags and error is True,
            }
            for name, hit in indicators.items():
                totals[split][name] += int(hit)
                if hit:
                    sources[split][name].add(event["scenario"])
            for name, d in (("qwen", q), ("kimi", k)):
                totals[split][name + "_calls"] += d is not None
                for unit in ("input_tokens", "output_tokens", "latency_ms"):
                    totals[split][name + "_" + unit] += d["cost"][unit] if d else 0
                if name == "kimi":
                    usage = d["cost"] if d else {"input_tokens": 0}
                    cached = usage.get("cached_input_tokens")
                    totals[split]["kimi_cache_unknown_tokens"] += (
                        usage["input_tokens"] if cached is None else 0
                    )
                    totals[split]["kimi_cached_tokens"] += cached or 0

        for trajectory in trajectories:
            replay(trajectory, config, arm, seed, budget, on_step=observe)
        for split, counts in totals.items():
            for name, count in counts.items():
                out[split][name].append(count)
                if name in (
                    "positive",
                    "negative",
                    "sent",
                    "selected_errors",
                    "flagged",
                    "detected",
                    "false_positive",
                    "zero_score",
                    "zero_tp",
                    "zero_fp",
                ):
                    out[split][name + "_scenarios"].append(len(sources[split][name]))
    return {
        s: {k: distribution(v) for k, v in counts.items()} for s, counts in out.items()
    }
