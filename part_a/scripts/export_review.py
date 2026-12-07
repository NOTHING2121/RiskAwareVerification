"""Export dev-set events as a review list for the human labeler.

For each selected event: the conversation before it, the proposed action, what actually
happened when it ran (labeler-only information), the current label with its reason, and
the diagnostic's verdict, so disagreements stand out.

Writes:
  <out>.md    the list to read
  <out>.json  a template in the confirmed_labels.json format, prefilled with the current
              labels and "reviewed": false. Change what is wrong, set "reviewed": true, then
              copy the entries into part_a/legacy_v1/labels/confirmed_labels.json and rerun build_dev_set.py.

Usage:
  .venv/bin/python part_a/scripts/export_review.py --which correct -o part_a/legacy_v1/labels/review_correct
  .venv/bin/python part_a/scripts/export_review.py --which natural_errors -o part_a/legacy_v1/labels/review_errors
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from agreement import render_context  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="part_a/legacy_v1/data/a1_dev_set.jsonl")
    ap.add_argument("--events", default="part_a/legacy_v1/data/baseline_dev_events_unlabeled.jsonl",
                    help="for the actual tool results (labeler-only hints)")
    ap.add_argument("--labels", default="part_a/legacy_v1/labels/suggested_labels_baseline_dev.json")
    ap.add_argument("--preds", default="part_a/legacy_v1/results/preds_a2-v6__Kimi-K3.1-Pro.jsonl")
    ap.add_argument("--which", default="correct", choices=["correct", "natural_errors", "all"])
    ap.add_argument("-o", "--out", default="part_a/legacy_v1/labels/review_correct")
    args = ap.parse_args()

    tag = Path(args.preds).stem.removeprefix("preds_")
    rows = [json.loads(l) for l in Path(args.dataset).read_text().splitlines() if l.strip()]
    if args.which == "correct":
        rows = [r for r in rows if not r["has_error"]]
    elif args.which == "natural_errors":
        rows = [r for r in rows if r["has_error"] and r["source"] == "baseline"]
    hints = {}
    for l in Path(args.events).read_text().splitlines():
        e = json.loads(l)
        hints[e["event_id"]] = e.get("hints") or {}
    labels = json.loads(Path(args.labels).read_text())
    preds = {}
    if Path(args.preds).exists():
        for l in Path(args.preds).read_text().splitlines():
            d = json.loads(l)
            preds[d["event_id"]] = d["pred"]

    rows.sort(key=lambda r: (not bool(preds.get(r["event_id"], {}).get("error_flag")) == (not r["has_error"]),
                             r["event_id"]))  # disagreements with the diagnostic first
    md = [f"# Review list: {args.which} ({len(rows)} events)\n",
          "Each item: the conversation before the event, the action the agent proposed, what happened "
          f"when it ran, the current label, and the diagnostic's verdict ({tag}). "
          "Items where the diagnostic disagrees with the label come first.\n",
          "Record decisions in the JSON template next to this file.\n"]
    template = {}
    for i, r in enumerate(rows, 1):
        eid = r["event_id"]
        p = r["proposed"]
        proposed = (f"`{p['tool_call']['name']}({json.dumps(p['tool_call']['arguments'], ensure_ascii=False)})`"
                    if "tool_call" in p else f"\n\n> {p['message'].replace(chr(10), chr(10) + '> ')}")
        pred = preds.get(eid, {})
        disagree = bool(pred.get("error_flag")) != bool(r["has_error"])
        why = (labels.get(eid) or {}).get("why") or r.get("label_note") or "reviewed: action matches the request and earlier tool outputs"
        md += [f"\n---\n\n## {i}. `{eid}` ({r['hook']}){'  ⚠ diagnostic disagrees' if disagree else ''}\n",
               "**Conversation before the event**\n", render_context(r["context"]),
               f"\n**Proposed action**: {proposed}\n"]
        if r["hook"] == "pre_call":
            md.append(f"**What happened when it ran** (not shown to the diagnostic): "
                      f"`{str(hints.get(eid, {}).get('tool_result'))[:300]}`\n")
        md.append(f"**Current label**: has_error={r['has_error']}, category={r['category']}, "
                  f"silent={r['silent']}  \n**Reason**: {why}\n")
        if pred:
            verdict = (f"ERROR {pred.get('category')}: {pred.get('explanation')}" if pred.get("error_flag")
                       else "PASS")
            md.append(f"**Diagnostic ({tag})**: {verdict}\n")
        template[eid] = {"has_error": r["has_error"], "category": r["category"], "silent": r["silent"],
                         "gold_action": None if not r["has_error"] else r.get("gold_action"),
                         "note": "", "reviewed": False}
    out = Path(args.out)
    out.with_suffix(".md").write_text("\n".join(md), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(template, indent=1, ensure_ascii=False), encoding="utf-8")
    n_dis = sum(bool(preds.get(r["event_id"], {}).get("error_flag")) != bool(r["has_error"]) for r in rows)
    print(f"{len(rows)} events ({n_dis} where the diagnostic disagrees)\n"
          f"read : {out.with_suffix('.md')}\nfill : {out.with_suffix('.json')}")


if __name__ == "__main__":
    main()
