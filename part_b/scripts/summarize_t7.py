"""T7 report from finished sequential trajectories; no model calls."""

import json
from collections import Counter

from fit_dev import B, REPO, manifest, provenance
from offline_verdicts import jsonl


def main():
    out = {"provenance": provenance(), "arms": {}}
    dev = manifest.select("dev", REPO / "part_a/data/scenario_manifest.json")
    for tag in ("none_0", "always_1"):
        events = []
        repeat = Counter()
        repeat_scenarios = set()
        for sc in dev:
            folder = B / "data/t7" / tag / sc
            trace = jsonl(folder / "events.jsonl")
            if json.loads((folder / "summary.json").read_text())["error"]:
                raise ValueError(sc)
            seen = set()
            for r in trace:
                if (
                    r["hook"] == "pre_call"
                    and r["diagnosis"]
                    and r["diagnosis"]["error_flag"]
                ):
                    tool = r["proposed"]["tool_call"]["name"]
                    if tool in seen:
                        repeat[tool] += 1
                        repeat_scenarios.add(sc)
                    seen.add(tool)
            events.extend(trace)
        total = json.loads((B / "data/t7" / tag / "summary.json").read_text())
        out["arms"][tag] = {
            k: total[k]
            for k in (
                "scenarios",
                "events",
                "verified",
                "verification_rate",
                "flagged",
                "corrected",
                "mean_similarity",
                "failed",
            )
        }
        out["arms"][tag].update(
            repeat_flags=dict(repeat),
            repeat_scenarios=sorted(repeat_scenarios),
            m8_events=sum(r["m8_added"] for r in events),
            m8_scores=[r["risk"] for r in events if r["m8_added"]],
            risks={
                h: dict(Counter(r["risk"] for r in events if r["hook"] == h))
                for h in ("pre_call", "pre_response")
            },
            regeneration_tokens={
                unit: sum(r["cost"]["correction"].get(unit) or 0 for r in events)
                for unit in ("input_tokens", "output_tokens", "calls")
            },
        )
    (B / "results/T7.json").write_text(json.dumps(out, indent=2) + "\n")
    print(
        json.dumps(
            {
                k: {
                    n: x[n]
                    for n in (
                        "events",
                        "verified",
                        "flagged",
                        "corrected",
                        "repeat_flags",
                        "m8_events",
                    )
                }
                for k, x in out["arms"].items()
            }
        )
    )


if __name__ == "__main__":
    main()
