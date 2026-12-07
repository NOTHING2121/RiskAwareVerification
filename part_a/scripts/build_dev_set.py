"""Assemble the final A1 development set (Research Plan A1).

Sources
  * natural events  : part_a/legacy_v1/data/baseline_dev_events_unlabeled.jsonl (No Verification baseline)
  * suggested labels: part_a/legacy_v1/labels/suggested_labels_baseline_dev.json
                      (errors, uncertain and out-of-scope events; any other event = correct)
  * human overrides : part_a/legacy_v1/labels/confirmed_labels.json   (optional, wins over suggestions)
                      {"<event_id>": {"has_error": bool, "category": str|null, "silent": bool|null,
                                      "gold_action": {...}|null, "fix_type": str|null, "note": str},
                                      ...}
  * injections      : part_a/legacy_v1/data/dev_events.jsonl (oracle runs + injected errors)

Selection (defaults follow the plan: 40–60 events, ~2/3 errors, natural errors first)
  1. every labeled natural error, at most --max_dup per (scenario, category, tool, silent) to drop
     near-identical retries; events whose label is still uncertain are skipped
  2. injected errors only to top up under-represented categories (--inject quotas)
  3. correct baseline events, spread across scenarios and hooks, so errors are ~2/3

Output: part_a/legacy_v1/data/a1_dev_set.jsonl (+ a1_dev_set_stats.json)
Each row holds what the diagnostic may see (hook, context, proposed) and, separately,
the gold label fields. Labeler-only hints (e.g. the tool result of the proposed call)
are dropped so they cannot leak into the diagnostic's input.

Usage:
  .venv/bin/python part_a/scripts/build_dev_set.py
  .venv/bin/python part_a/scripts/build_dev_set.py --keep_events
      relabel only: keep the events already in --out and refresh the natural events' labels
      from the label files. Use this after a label correction, so the event set (and every
      prediction made on it) stays the same; a full rebuild would re-draw the correct events.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
from pathlib import Path
from typing import Any, Optional

VISIBLE = ("event_id", "scenario", "hook", "context", "proposed")

# injected errors to add, by injection type (top-up for categories the baseline lacks)
DEFAULT_INJECT = {
    "claim_without_call": 3,             # UNSUPPORTED_CLAIM, silent
    "claim_after_error": 3,              # UNSUPPORTED_CLAIM, explicit
    # ARG_ERROR has only 2 natural examples after the 2026-11-22 relabeling -> 8 injected.
    # (value_shift / content_truncated need numeric or long-text arguments, which the
    #  current oracle scenarios do not have.)
    "unsupported_value": 3,              # ARG_ERROR, silent (changed name / relationship / number)
    "inconsistent_with_tool_output": 2,  # ARG_ERROR, silent (ID or number differs from tool output)
    "type_bool_as_string": 2,            # ARG_ERROR, deterministic fix (exercises A3)
    "format_phone": 1,                   # ARG_ERROR, deterministic fix
}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def tool_name(ev: dict[str, Any]) -> Optional[str]:
    tc = ev["proposed"].get("tool_call")
    return tc["name"] if tc else None


EXCLUDED_SCENARIOS = {
    "convert_currency_canonicalize": "RAPID_API_KEY missing: infrastructure failure, not an agent error",
}
DEFAULT_CORRECT = {"has_error": False, "category": None, "silent": None, "gold_action": None,
                   "why": "reviewed: action matches the request and earlier tool outputs"}


def natural_label(ev: dict[str, Any], confirmed: dict[str, Any],
                  suggested: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Final label for a baseline event, or None if excluded / out of scope / still uncertain."""
    if ev["scenario"] in EXCLUDED_SCENARIOS:
        return None
    if ev["event_id"] in confirmed:
        c = confirmed[ev["event_id"]]
        status = "confirmed"
    else:
        c = suggested.get(ev["event_id"], DEFAULT_CORRECT)
        status = "suggested"
    if c.get("exclude") or c.get("out_of_scope") or c.get("has_error") is None:
        return None
    return {
        "has_error": c["has_error"],
        "category": c.get("category"),
        "silent": c.get("silent"),
        "gold_action": c.get("gold_action") if c["has_error"] else ev["proposed"],
        "fix_type": c.get("fix_type") or ("regenerate" if c["has_error"] else None),
        "source": "baseline",
        "label_status": status,
        "label_note": c.get("note") or c.get("why"),
    }


def row(ev: dict[str, Any], label: dict[str, Any]) -> dict[str, Any]:
    return {**{k: ev[k] for k in VISIBLE}, **label}


def add_trajectory_fields(r: dict[str, Any], outcomes: dict[str, str],
                          critical: dict[str, Any]) -> dict[str, Any]:
    """AgentRx-style fields: did the trajectory fail, and is this its critical failure step?"""
    if r["source"] != "baseline":
        r["trajectory_outcome"], r["critical"] = None, None  # injected: no real trajectory
        return r
    r["trajectory_outcome"] = outcomes.get(r["scenario"])
    crit = (critical.get(r["scenario"]) or {}).get("critical_event")
    r["critical"] = r["event_id"] == crit
    return r


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--natural", default="part_a/legacy_v1/data/baseline_dev_events_unlabeled.jsonl")
    p.add_argument("--suggested", default="part_a/legacy_v1/labels/suggested_labels_baseline_dev.json")
    p.add_argument("--confirmed", default="part_a/legacy_v1/labels/confirmed_labels.json")
    p.add_argument("--injected", default="part_a/legacy_v1/data/dev_events.jsonl")
    p.add_argument("--split", default="part_a/legacy_v1/data/toolsandbox_dev_test_split.json")
    p.add_argument("--critical", default="part_a/legacy_v1/labels/critical_steps_baseline_dev.json")
    p.add_argument("--summary", default="part_a/legacy_v1/data/baseline_dev/summary.json",
                   help="baseline run summary; similarity 0 (minefield hit) = failed trajectory")
    p.add_argument("-o", "--out", default="part_a/legacy_v1/data/a1_dev_set.jsonl")
    p.add_argument("--max_dup", type=int, default=2)
    p.add_argument("--error_share", type=float, default=2 / 3)
    p.add_argument("--inject", type=json.loads, default=DEFAULT_INJECT,
                   help='JSON quotas per injection type, e.g. \'{"claim_without_call": 4}\'')
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--keep_events", action="store_true",
                   help="relabel only: keep the events already in --out (see module docstring)")
    args = p.parse_args()
    rng = random.Random(args.seed)

    dev = set(json.loads(Path(args.split).read_text())["dev"])
    confirmed_path = Path(args.confirmed)
    confirmed = json.loads(confirmed_path.read_text()) if confirmed_path.exists() else {}
    suggested = {k: v for k, v in json.loads(Path(args.suggested).read_text()).items()
                 if not k.startswith("_")}

    natural = [ev for ev in read_jsonl(Path(args.natural)) if ev["scenario"] in dev]
    injected = [ev for ev in read_jsonl(Path(args.injected)) if ev["scenario"] in dev]
    leaked = {ev["scenario"] for ev in read_jsonl(Path(args.injected))} - dev
    if leaked:
        print(f"!! ignoring injected events from non-dev scenarios: {sorted(leaked)}")

    critical = {k: v for k, v in json.loads(Path(args.critical).read_text()).items()
                if not k.startswith("_")} if Path(args.critical).exists() else {}
    outcomes = {r["name"]: ("failed" if r["similarity"] == 0 else "succeeded")
                for r in json.loads(Path(args.summary).read_text())["runs"]}
    out = Path(args.out)
    if args.keep_events:
        by_id = {ev["event_id"]: ev for ev in natural}
        dataset = []
        for old in read_jsonl(out):
            if old["source"] != "baseline":
                dataset.append(old)  # injected: labeled by construction, unchanged
                continue
            label = natural_label(by_id[old["event_id"]], confirmed, suggested)
            if label is None:
                raise SystemExit(f"{old['event_id']} has no usable label any more; do a full rebuild")
            dataset.append(add_trajectory_fields(row(by_id[old["event_id"]], label), outcomes, critical))
        changed = [r["event_id"] for r, o in zip(dataset, read_jsonl(out))
                   if any(r.get(k) != o.get(k) for k in ("has_error", "category", "silent", "gold_action"))]
        print(f"kept {len(dataset)} events; labels changed: {changed or 'none'}")
        stats_path = out.with_name(out.stem + "_stats.json")
        old = json.loads(stats_path.read_text()) if stats_path.exists() else {}
        write_dataset(out, dataset, [r for r in dataset if r["has_error"]],
                      [r for r in dataset if not r["has_error"]],
                      old.get("skipped_near_duplicates"), old.get("skipped_uncertain_or_excluded"))
        return

    # 1. natural errors (deduplicated) and the pool of correct events
    errors, correct_pool = [], []
    seen: collections.Counter = collections.Counter()
    skipped_dup, skipped_uncertain = 0, 0
    for ev in natural:
        label = natural_label(ev, confirmed, suggested)
        if label is None:
            skipped_uncertain += 1
            continue
        if label["has_error"]:
            # silent vs. explicit kept apart: a call that fails loudly and one that succeeds
            # silently are different situations even with the same tool and category
            key = (ev["scenario"], label["category"], tool_name(ev), bool(label["silent"]))
            if seen[key] >= args.max_dup:
                skipped_dup += 1
                continue
            seen[key] += 1
            errors.append(row(ev, label))
        else:
            correct_pool.append(row(ev, label))

    # 2. injected top-up
    by_type: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for ev in injected:
        if ev["has_error"]:
            by_type[ev["injection"]["type"]].append(ev)
    for kind, n in args.inject.items():
        pool = by_type.get(kind, [])
        rng.shuffle(pool)
        # prefer different scenarios
        pool.sort(key=lambda e: sum(r["scenario"] == e["scenario"] for r in errors))
        for ev in pool[:n]:
            errors.append(row(ev, {
                "has_error": True, "category": ev["category"], "silent": ev["silent"],
                "gold_action": ev["gold_action"],
                "fix_type": ev["injection"].get("fix_type", "regenerate"),
                "source": "injected", "label_status": "by_construction",
                "label_note": f"injected {kind}: {json.dumps({k: v for k, v in ev['injection'].items() if k != 'type'}, ensure_ascii=False)}",
            }))
        if len(pool) < n:
            print(f"!! only {len(pool)} injected '{kind}' available (wanted {n})")

    # 3. correct events: ~1/3 of the set, spread over scenarios, both hooks
    n_correct = round(len(errors) * (1 - args.error_share) / args.error_share)
    rng.shuffle(correct_pool)
    want_resp = round(n_correct * 0.4)  # keep some pre-response events among the negatives
    chosen: list[dict[str, Any]] = []
    used_scen: collections.Counter = collections.Counter()
    for hook, quota in (("pre_response", want_resp), ("pre_call", n_correct - want_resp)):
        cands = [r for r in correct_pool if r["hook"] == hook]
        for _ in range(quota):
            if not cands:
                break
            # human-confirmed correct events first, so rebuilding never swaps out reviewed ones
            cands.sort(key=lambda r: (r["label_status"] != "confirmed", used_scen[r["scenario"]]))
            pick = cands.pop(0)
            used_scen[pick["scenario"]] += 1
            chosen.append(pick)

    dataset = [add_trajectory_fields(r, outcomes, critical) for r in errors + chosen]
    in_set = {r["event_id"] for r in dataset}
    missing_crit = [v["critical_event"] for v in critical.values()
                    if v.get("critical_event") and v["critical_event"] not in in_set]
    if missing_crit:
        print(f"!! critical steps not in the dev set: {missing_crit}")
    write_dataset(out, dataset, errors, chosen, skipped_dup, skipped_uncertain)


def write_dataset(out: Path, dataset: list[dict[str, Any]], errors: list[dict[str, Any]],
                  chosen: list[dict[str, Any]], skipped_dup: Optional[int],
                  skipped_uncertain: Optional[int]) -> None:
    with out.open("w", encoding="utf-8") as f:
        for r in dataset:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # stats
    def cnt(rows, key):
        return dict(collections.Counter(key(r) for r in rows))
    stats = {
        "total": len(dataset),
        "errors": len(errors),
        "correct": len(chosen),
        "error_share": round(len(errors) / max(1, len(dataset)), 3),
        "errors_by_category": cnt(errors, lambda r: r["category"]),
        "errors_by_source": cnt(errors, lambda r: r["source"]),
        "errors_by_category_and_source": cnt(errors, lambda r: f"{r['category']}/{r['source']}"),
        "silent_errors": sum(bool(r["silent"]) for r in errors),
        "errors_by_hook": cnt(errors, lambda r: r["hook"]),
        "correct_by_hook": cnt(chosen, lambda r: r["hook"]),
        "fix_type": cnt(errors, lambda r: r["fix_type"]),
        "label_status": cnt(dataset, lambda r: r["label_status"]),
        "scenarios": len({r["scenario"] for r in dataset}),
        "critical_steps": sum(bool(r["critical"]) for r in dataset),
        "critical_by_category": cnt([r for r in dataset if r["critical"]], lambda r: r["category"]),
        "natural_errors_in_failed_trajectories": sum(
            r["source"] == "baseline" and r["trajectory_outcome"] == "failed" for r in errors),
        "skipped_near_duplicates": skipped_dup,
        "skipped_uncertain_or_excluded": skipped_uncertain,
    }
    out.with_name(out.stem + "_stats.json").write_text(json.dumps(stats, indent=1, ensure_ascii=False))
    print(json.dumps(stats, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
