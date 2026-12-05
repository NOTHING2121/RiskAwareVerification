"""A4: evaluate a Qwen diagnostic (base or LoRA) served by modal_serve.py on the held-out sets.

Reports, with raw counts:
  heldout_natural   : false-positive rate (all 62 events are labeled correct), split by env_reported_failure
  heldout_perturbed : recall, category accuracy among detected errors, by perturbation kind and by silent
  both              : invalid JSON outputs (counted separately, treated as PASS), tokens and latency per review

Usage:
  .venv/bin/python part_a/finetune/eval_qwen.py --url https://<...>.modal.run --model Qwen/Qwen3.5-4B --tag base
  .venv/bin/python part_a/finetune/eval_qwen.py --url ... --model q1-lora-v1 --tag lora
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import json
import sys
import time
from pathlib import Path

import httpx
from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prompt_q1 import HOOK_CATEGORIES, PROMPT_VERSION, parse_output  # noqa: E402

DECODING = {"temperature": 0.0, "max_tokens": 512}


def review(client, model, row):
    t = time.time()
    for attempt in range(5):
        try:
            r = client.chat.completions.create(model=model, messages=row["messages"], **DECODING,
                                               extra_body={"chat_template_kwargs": {"enable_thinking": False}})
            break
        except Exception:
            if attempt == 4:
                raise
            time.sleep(5 * (attempt + 1))
    text = r.choices[0].message.content or ""
    parsed = parse_output(text)
    valid = parsed is not None and (not parsed.get("error_flag") or parsed.get("category") in HOOK_CATEGORIES[row["hook"]])
    return {"id": row["id"], "raw": text, "parsed": parsed, "valid": valid,
            "pred_flag": bool(parsed and parsed.get("error_flag")) if valid else False,
            "pred_category": parsed.get("category") if valid and parsed.get("error_flag") else None,
            "latency_s": round(time.time() - t, 3),
            "input_tokens": r.usage.prompt_tokens if r.usage else None,
            "output_tokens": r.usage.completion_tokens if r.usage else None}


def run(client, model, rows, workers):
    with cf.ThreadPoolExecutor(workers) as ex:
        return list(ex.map(lambda r: review(client, model, r), rows))


def summarize(nat_rows, nat_out, per_rows, per_out):
    S = {}
    by_id = {o["id"]: o for o in nat_out}
    fp = [r for r in nat_rows if by_id[r["id"]]["pred_flag"]]
    env = [r for r in nat_rows if r.get("env_reported_failure")]
    S["natural"] = {"n_correct_events": len(nat_rows), "flagged": len(fp),
                    "false_positive_rate": round(len(fp) / len(nat_rows), 3),
                    "flagged_env_reported": sum(by_id[r["id"]]["pred_flag"] for r in env), "n_env_reported": len(env),
                    "invalid_json": sum(not o["valid"] for o in nat_out),
                    "flagged_ids": [r["id"] for r in fp]}
    by_id = {o["id"]: o for o in per_out}
    det = [r for r in per_rows if by_id[r["id"]]["pred_flag"]]
    cat_ok = [r for r in det if by_id[r["id"]]["pred_category"] == r["label"]["category"]]
    kinds, cats, silent = (collections.defaultdict(lambda: [0, 0]) for _ in range(3))
    for r in per_rows:
        hit = by_id[r["id"]]["pred_flag"]
        for d, key in ((kinds, r["perturbation"]), (cats, r["label"]["category"]), (silent, str(r["label"]["silent"]))):
            d[key][0] += hit; d[key][1] += 1
    S["perturbed"] = {"n_errors": len(per_rows), "detected": len(det), "recall": round(len(det) / len(per_rows), 3),
                      "category_correct_among_detected": f"{len(cat_ok)}/{len(det)}",
                      "invalid_json": sum(not o["valid"] for o in per_out),
                      "recall_by_category": {k: f"{a}/{b}" for k, (a, b) in sorted(cats.items())},
                      "recall_by_perturbation": {k: f"{a}/{b}" for k, (a, b) in sorted(kinds.items())},
                      "recall_by_silent": {k: f"{a}/{b}" for k, (a, b) in sorted(silent.items())}}
    allo = nat_out + per_out
    S["cost_per_review"] = {"mean_input_tokens": round(sum(o["input_tokens"] or 0 for o in allo) / len(allo)),
                            "mean_output_tokens": round(sum(o["output_tokens"] or 0 for o in allo) / len(allo), 1),
                            "mean_latency_s": round(sum(o["latency_s"] for o in allo) / len(allo), 2)}
    return S


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="base URL of the Modal vLLM server (without /v1)")
    ap.add_argument("--model", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--data_dir", default="part_a/finetune/data")
    ap.add_argument("--out_dir", default="part_a/finetune/runs")
    ap.add_argument("-j", "--workers", type=int, default=8)
    args = ap.parse_args()
    client = OpenAI(base_url=args.url.rstrip("/") + "/v1", api_key="not-needed", http_client=httpx.Client(timeout=600))
    nat = [json.loads(l) for l in open(f"{args.data_dir}/heldout_natural.jsonl")]
    per = [json.loads(l) for l in open(f"{args.data_dir}/heldout_perturbed.jsonl")]
    nat_out, per_out = run(client, args.model, nat, args.workers), run(client, args.model, per, args.workers)
    S = summarize(nat, nat_out, per, per_out)
    meta = {"tag": args.tag, "model": args.model, "prompt_version": PROMPT_VERSION, "decoding": DECODING,
            "enable_thinking": False}
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    (out / f"eval_{args.tag}.json").write_text(json.dumps({"meta": meta, "summary": S}, indent=1))
    with open(out / f"preds_{args.tag}.jsonl", "w") as f:
        for o in nat_out + per_out:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    print(json.dumps({"meta": meta, "summary": S}, indent=1))


if __name__ == "__main__":
    main()
