"""Evaluate the A2 diagnostic on the A1 development set (Research Plan A4 metrics).

Runs diagnose() on every event of a1_dev_set.jsonl, caches predictions, and reports:
  * primary   : precision, recall, false-positive rate, F1 (error vs. no error)
  * category  : accuracy of the predicted category on correctly detected errors
  * exploratory: recall per category, on the silent subset, on critical steps, by source
  * cost      : tokens and latency per call
  * every false positive and false negative with the model's explanation (for prompt iteration)

Usage:
  export SAIL_API_KEY=...
  .venv/bin/python part_a/scripts/eval_diagnostic.py            # default model / prompt
  .venv/bin/python part_a/scripts/eval_diagnostic.py --model zai-org/GLM-5.3-Flash
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import diagnostic  # noqa: E402


def safe_div(a: float, b: float) -> float | None:
    return round(a / b, 3) if b else None


def run_one(row: dict[str, Any], tools: dict[str, list], model: str) -> dict[str, Any]:
    ctx = {"context": row["context"], "proposed": row["proposed"],
           "tools": tools.get(row["scenario"], [])}
    try:
        res = diagnostic.diagnose(row["hook"], ctx, model=model)
    except Exception as e:  # keep evaluating; count as PASS but record the failure
        res = {**diagnostic.PASS, "cost": {"input_tokens": 0, "output_tokens": 0, "latency_ms": 0, "calls": 0},
               "raw": {"notes": [f"call failed: {type(e).__name__}: {e}"]}}
    return {"event_id": row["event_id"], "pred": res}


def metrics(rows: list[dict[str, Any]], preds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    tp = fp = fn = tn = 0
    cat_ok = 0
    groups: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])  # name -> [hit, total]
    fps, fns, wrong_cat = [], [], []
    for r in rows:
        p = preds[r["event_id"]]
        flagged = bool(p["error_flag"])
        if r["has_error"]:
            keys = [f"category:{r['category']}", f"source:{r['source']}", f"hook:{r['hook']}"]
            if r.get("silent"):
                # natural (baseline) silence was observed in the trajectory; injected silence is
                # set by construction rule, never executed -- report the two separately
                keys += ["silent", f"silent:{r['source']}"]
            if r.get("critical"):
                keys.append("critical")
            for k in keys:
                groups[k][1] += 1
                groups[k][0] += flagged
            if flagged:
                tp += 1
                if p["category"] == r["category"]:
                    cat_ok += 1
                else:
                    wrong_cat.append((r, p))
            else:
                fn += 1
                fns.append((r, p))
        else:
            if flagged:
                fp += 1
                fps.append((r, p))
            else:
                tn += 1
    costs = [preds[r["event_id"]]["cost"] for r in rows]
    n_calls = sum(c.get("calls", 0) for c in costs) or 1

    def brief(r, p):
        return {"event_id": r["event_id"], "gold": r["category"], "pred": p.get("category"),
                "explanation": p.get("explanation"),
                "analysis": (p.get("raw") or {}).get("analysis"),
                "notes": (p.get("raw") or {}).get("notes")}

    return {
        "n": len(rows), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": safe_div(tp, tp + fp), "recall": safe_div(tp, tp + fn),
        "false_positive_rate": safe_div(fp, fp + tn),
        "f1": safe_div(2 * tp, 2 * tp + fp + fn),
        "category_accuracy_on_detected": safe_div(cat_ok, tp),
        "exploratory_recall": {k: {"recall": safe_div(h, t), "hit": h, "n": t} for k, (h, t) in sorted(groups.items())},
        "cost_per_call": {
            "input_tokens": round(sum(c.get("input_tokens") or 0 for c in costs) / n_calls),
            "output_tokens": round(sum(c.get("output_tokens") or 0 for c in costs) / n_calls),
            "latency_ms": round(sum(c.get("latency_ms") or 0 for c in costs) / n_calls),
        },
        "false_positives": [brief(r, p) for r, p in fps],
        "false_negatives": [brief(r, p) for r, p in fns],
        "wrong_category": [brief(r, p) for r, p in wrong_cat],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="part_a/legacy_v1/data/a1_dev_set.jsonl")
    ap.add_argument("--tools", default="part_a/legacy_v1/data/tool_schemas_dev.json")
    ap.add_argument("--model", default=diagnostic.DEFAULT_MODEL)
    ap.add_argument("--out_dir", default="part_a/legacy_v1/results")
    ap.add_argument("-j", "--workers", type=int, default=8)
    ap.add_argument("--fresh", action="store_true", help="ignore cached predictions")
    args = ap.parse_args()

    rows = [json.loads(l) for l in Path(args.dataset).read_text().splitlines() if l.strip()]
    tools = json.loads(Path(args.tools).read_text())
    tag = f"{diagnostic.PROMPT_VERSION}__{args.model.split('/')[-1]}"
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pred_path = out_dir / f"preds_{tag}.jsonl"
    # snapshot of the exact prompt this run used (needed to freeze a version)
    (out_dir / f"prompt_{diagnostic.PROMPT_VERSION}.txt").write_text(
        "=== SYSTEM ===\n" + diagnostic.SYSTEM_PROMPT + "\n\n=== PRE_CALL_TEMPLATE ===\n"
        + diagnostic.PRE_CALL_TEMPLATE + "\n\n=== PRE_RESPONSE_TEMPLATE ===\n" + diagnostic.PRE_RESPONSE_TEMPLATE)

    preds: dict[str, dict[str, Any]] = {}
    if pred_path.exists() and not args.fresh:
        for line in pred_path.read_text().splitlines():
            d = json.loads(line)
            if not any("call failed" in n for n in (d["pred"].get("raw") or {}).get("notes", [])):
                preds[d["event_id"]] = d["pred"]
    todo = [r for r in rows if r["event_id"] not in preds]
    print(f"{len(rows)} events, {len(rows) - len(todo)} cached, running {len(todo)} with {args.model}")
    with ThreadPoolExecutor(args.workers) as pool:
        for i, res in enumerate(pool.map(lambda r: run_one(r, tools, args.model), todo), 1):
            preds[res["event_id"]] = res["pred"]
            if i % 10 == 0:
                print(f"  {i}/{len(todo)}", flush=True)
    with pred_path.open("w") as f:
        for r in rows:
            f.write(json.dumps({"event_id": r["event_id"], "pred": preds[r["event_id"]]}, ensure_ascii=False) + "\n")

    m = metrics(rows, preds)
    m.update(model=args.model, prompt_version=diagnostic.PROMPT_VERSION, dataset=args.dataset)
    (out_dir / f"metrics_{tag}.json").write_text(json.dumps(m, indent=1, ensure_ascii=False))

    print(f"\n== {tag}")
    print(f"precision {m['precision']}  recall {m['recall']}  FPR {m['false_positive_rate']}  F1 {m['f1']}"
          f"  (tp {m['tp']} fp {m['fp']} fn {m['fn']} tn {m['tn']})")
    print(f"category accuracy on detected errors: {m['category_accuracy_on_detected']}")
    print("exploratory recall:")
    for k, v in m["exploratory_recall"].items():
        print(f"  {k:32} {v['hit']}/{v['n']}")
    print(f"cost per call: {m['cost_per_call']}")
    for name in ("false_positives", "false_negatives", "wrong_category"):
        print(f"\n{name} ({len(m[name])}):")
        for b in m[name]:
            print(f"  {b['event_id']}  gold={b['gold']} pred={b['pred']}\n    {b['explanation'] or b['analysis']}")
    print(f"\npreds   -> {pred_path}\nmetrics -> {out_dir / f'metrics_{tag}.json'}")


if __name__ == "__main__":
    main()
