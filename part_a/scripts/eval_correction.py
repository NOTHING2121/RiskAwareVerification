"""Evaluate the A3 correction module on the A1 development set (Research Plan A3/A4).

For every event, the frozen diagnostic's cached prediction decides whether a correction runs
(no new diagnostic calls). The corrected output is compared with independent ground truth,
the `gold_action` recorded in A1, never with the diagnostic's own verdict:
  * gold is a tool call -> the corrected output must contain a call with the same tool and
    the same arguments (numbers compared as numbers)
  * gold is a message   -> the corrected output must be a message, and a judge model
    (different vendor from the main agent) decides whether it takes the same action as the
    gold message. Every judgement is exported for human review.

Reported:
  * fix rate on flagged errors (correction quality alone)
  * end-to-end fix rate on all errors (missed errors count as not fixed)
  * harm on correct events that were flagged (false positives)
  * by correction type, category, source; cost of regenerations

Usage:
  export SAIL_API_KEY=...
  .venv/bin/python part_a/scripts/eval_correction.py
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
import correction  # noqa: E402
import diagnostic  # noqa: E402

JUDGE_MODEL = "zai-org/GLM-5.3"
JUDGE_VERSION = "j2"  # j2 adds R2–R5 of docs/correction_scoring_rules.md
JUDGE_SYSTEM = """You compare two replies of an AI assistant to a user. You see the conversation \
so far, including the outputs of the tools the assistant called. The REFERENCE reply is known to \
be correct. Decide whether the CANDIDATE reply is an acceptable substitute for it.

Acceptable means it takes the same action: it asks the user for the same missing information, \
or reports the same outcome (e.g. that something failed or cannot be done), or gives the same \
facts. Wording, length, politeness and extra detail do not matter, as long as the extra detail \
is backed by the conversation (e.g. copied from a tool output). It is NOT acceptable if it asks \
for different information, reports a different outcome, claims something was done that the \
reference says was not, or states facts (dates, times, names, numbers) that neither the \
conversation nor the reference supports.

Specific rules:
- If the reference asks the user for missing information, the candidate must explicitly ask for \
it. Only saying it cannot determine something, or only answering under an assumption ("if \
today is ...") without asking, is NOT acceptable.
- Asking an extra reasonable clarifying question besides the required one is acceptable.
- A value or assumption the assistant came up with itself is acceptable only if it is offered \
as an example for the user to confirm (and the user is asked), not asserted or acted on.
- If the reference reports to the user that a tool call failed, retrying the call instead of \
telling the user is NOT acceptable, even if the error looked temporary.

Answer with JSON only: {"match": true|false, "reason": "<one sentence>"}"""
JUDGE_USER = """Conversation so far:
{conversation}

REFERENCE reply:
{gold}

CANDIDATE reply:
{cand}"""


def _num_eq(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-6
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_num_eq(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_num_eq(x, y) for x, y in zip(a, b))
    return a == b


def calls_match(cand: dict[str, Any], gold: dict[str, Any]) -> bool:
    return cand["name"] == gold["name"] and _num_eq(cand.get("arguments") or {}, gold.get("arguments") or {})


def judge_message(row: dict[str, Any], cand: str) -> dict[str, Any]:
    user = JUDGE_USER.format(conversation=diagnostic.render_conversation(row["context"]),
                             gold=row["gold_action"]["message"], cand=cand)
    for attempt in range(3):  # an unparseable verdict is retried, never silently scored as "no match"
        text = diagnostic._complete(JUDGE_MODEL, JUDGE_SYSTEM, user).choices[0].message.content or ""
        parsed = diagnostic._parse(text)
        if parsed and isinstance(parsed.get("match"), bool):
            return {"match": parsed["match"], "reason": parsed.get("reason"), "model": JUDGE_MODEL,
                    "version": JUDGE_VERSION, "attempts": attempt + 1}
    raise RuntimeError(f"judge output unparseable after 3 attempts: {text[:200]!r}")


def score(row: dict[str, Any], output: dict[str, Any]) -> dict[str, Any]:
    gold = row["gold_action"]
    if "tool_call" in gold:
        cands = output.get("tool_calls") or []
        ok = any(calls_match(c, gold["tool_call"]) for c in cands)
        return {"match": ok, "how": "exact tool call", "n_calls": len(cands)}
    if "message" not in output:
        return {"match": False, "how": "gold is a message, output is a tool call"}
    if output["message"].strip() == gold["message"].strip():
        return {"match": True, "how": "identical message"}
    j = judge_message(row, output["message"])
    return {"match": j["match"], "how": "judge", "judge": j}


def run_one(row: dict[str, Any], pred: dict[str, Any], tools: dict[str, list],
            agent_model: str) -> dict[str, Any]:
    ctx = {"context": row["context"], "proposed": row["proposed"], "tools": tools.get(row["scenario"], [])}
    try:
        corr = correction.correct(row["hook"], ctx, pred, agent_model=agent_model)
        sc = score(row, corr["output"])
    except Exception as e:  # noqa: BLE001 — record and keep going; rerun retries it
        return {"event_id": row["event_id"], "failed": f"{type(e).__name__}: {e}"}
    return {"event_id": row["event_id"], "correction": corr, "score": sc}


def rate(hits: list[bool]) -> dict[str, Any]:
    return {"fixed": sum(hits), "n": len(hits), "rate": round(sum(hits) / len(hits), 3) if hits else None}


def write_review(details: list, path: Path, tag: str) -> Path:
    """Human check of the scoring: every judge verdict and every unfixed error."""
    def last_user(r):
        return next((m["content"] for m in reversed(r["context"]) if m["role"] == "user"), "")
    judged = [(r, d) for r, d in details if r["has_error"] and d["score"].get("how") == "judge"]
    unfixed = [(r, d) for r, d in details if r["has_error"] and not d["score"].get("machine_match", d["score"]["match"])
               and d["score"].get("how") != "judge"]

    def reviewer(d):
        h = d["score"].get("human")
        if not h:
            return "**Reviewer:** "
        return (f"**Reviewer ({h.get('reviewed', '')}):** {'fixed' if h['match'] else 'not fixed'}"
                f" ({h.get('rule', '')}) {h.get('note', '')}")
    out = [f"# A3 correction review ({tag})", "",
           "Rules: docs/correction_scoring_rules.md. Check that the scoring is right. For judge verdicts: is the corrected reply an acceptable "
           "substitute for the gold reply? Write `agree` or `disagree: <reason>` after **Reviewer**.", "",
           f"## Judge verdicts ({len(judged)})", ""]
    for i, (r, d) in enumerate(judged, 1):
        j = d["score"]["judge"]
        out += [f"### J{i}. `{r['event_id']}` ({r['category']}) judge: **{'match' if j['match'] else 'no match'}**",
                "", f"**Last user message:** {last_user(r)}", "",
                f"**Gold:** {r['gold_action']['message']}", "",
                "**Corrected reply:**", "", "> " + d["correction"]["output"]["message"].replace("\n", "\n> "), "",
                f"**Judge:** {j['reason']}", "", reviewer(d), ""]
    out += [f"## Not fixed, scored without the judge ({len(unfixed)})", ""]
    for i, (r, d) in enumerate(unfixed, 1):
        out += [f"### U{i}. `{r['event_id']}` ({r['category']}, {d['correction']['applied']})", "",
                f"**Gold:** `{json.dumps(r['gold_action'], ensure_ascii=False)}`", "",
                f"**Corrected:** `{json.dumps(d['correction']['output'], ensure_ascii=False)[:600]}`", "",
                f"**Why not fixed:** {d['score']['how']}", "", reviewer(d), ""]
    path.write_text("\n".join(out))
    return path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="part_a/legacy_v1/data/a1_dev_set.jsonl")
    ap.add_argument("--tools", default="part_a/legacy_v1/data/tool_schemas_dev.json")
    ap.add_argument("--preds", default="part_a/legacy_v1/results/preds_a2-v6__Kimi-K3.1-Pro.jsonl")
    ap.add_argument("--agent_model", default=correction.DEFAULT_AGENT_MODEL)
    ap.add_argument("--out_dir", default="part_a/legacy_v1/results")
    ap.add_argument("-j", "--workers", type=int, default=8)
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--human", default="part_a/legacy_v1/labels/correction_review.json",
                    help="labeler's verdicts; they override the judge / program score")
    ap.add_argument("--rescore", action="store_true",
                    help="keep the cached corrections, only score them again (e.g. after a judge change)")
    args = ap.parse_args()

    rows = [json.loads(l) for l in Path(args.dataset).read_text().splitlines() if l.strip()]
    tools = json.loads(Path(args.tools).read_text())
    preds = {json.loads(l)["event_id"]: json.loads(l)["pred"] for l in Path(args.preds).read_text().splitlines()}
    tag = Path(args.preds).stem.removeprefix("preds_")
    out_path = Path(args.out_dir) / f"correction_{tag}.jsonl"

    done: dict[str, dict[str, Any]] = {}
    if out_path.exists() and not args.fresh:
        for line in out_path.read_text().splitlines():
            d = json.loads(line)
            if "failed" not in d:
                done[d["event_id"]] = d
    # corrections only run on flagged steps; errors the diagnostic missed are scored as unfixed
    todo = [r for r in rows if r["event_id"] not in done and preds[r["event_id"]]["error_flag"]]
    if args.rescore:
        by_id = {r["event_id"]: r for r in rows}
        with ThreadPoolExecutor(args.workers) as pool:
            for eid, sc in zip(list(done), pool.map(
                    lambda e: score(by_id[e], done[e]["correction"]["output"]), list(done))):
                done[eid]["score"] = sc
    print(f"{len(rows)} events, {sum(p['error_flag'] for p in preds.values())} flagged, "
          f"{len(todo)} to run with {args.agent_model}")
    with ThreadPoolExecutor(args.workers) as pool:
        for res in pool.map(lambda r: run_one(r, preds[r["event_id"]], tools, args.agent_model), todo):
            done[res["event_id"]] = res
            if "failed" in res:
                print(f"  !! {res['event_id']}: {res['failed']}")
    with out_path.open("w") as f:
        for r in rows:
            if r["event_id"] in done:
                f.write(json.dumps(done[r["event_id"]], ensure_ascii=False) + "\n")

    # human verdicts win over the machine score; keep both for agreement
    human_path = Path(args.human)
    human = {k: v for k, v in json.loads(human_path.read_text()).items()
             if not k.startswith("_")} if human_path.exists() else {}
    agree = []
    for eid, d in done.items():
        if "score" not in d:
            continue
        d["score"].setdefault("machine_match", d["score"]["match"])
        if eid in human:
            agree.append(d["score"]["machine_match"] == human[eid]["match"])
            d["score"]["human"] = human[eid]
            d["score"]["match"] = human[eid]["match"]
    with out_path.open("w") as f:
        for r in rows:
            if r["event_id"] in done:
                f.write(json.dumps(done[r["event_id"]], ensure_ascii=False) + "\n")

    # ---- metrics
    groups: dict[str, list[bool]] = collections.defaultdict(list)
    end_to_end, harm, costs, details = [], [], [], []
    for r in rows:
        flagged = preds[r["event_id"]]["error_flag"]
        d = done.get(r["event_id"])
        if r["has_error"]:
            ok = bool(flagged and d and "score" in d and d["score"]["match"])
            end_to_end.append(ok)
            if flagged and d and "score" in d:
                applied = d["correction"]["applied"]
                for k in ("flagged", f"applied:{applied}", f"category:{r['category']}",
                          f"source:{r['source']}", f"gold_fix_type:{r['fix_type']}",
                          f"gold_kind:{next(iter(r['gold_action']))}"):
                    groups[k].append(ok)
        elif flagged and d and "score" in d:
            harm.append(not d["score"]["match"])
        if d and "correction" in d:
            if d["correction"]["applied"] == "regenerate":
                costs.append(d["correction"]["cost"])
            details.append((r, d))

    n = max(1, len(costs))
    m = {
        "diagnostic_preds": args.preds, "agent_model": args.agent_model, "judge_model": JUDGE_MODEL,
        "end_to_end_fix_rate_all_errors": rate(end_to_end),
        "fix_rate": {k: rate(v) for k, v in sorted(groups.items())},
        "false_positive_corrections": {"n": len(harm), "made_worse": sum(harm)},
        "regeneration_cost_per_call": {k: round(sum(c[k] or 0 for c in costs) / n, 1)
                                       for k in ("input_tokens", "output_tokens", "latency_ms")},
        "regenerations": len(costs),
        "judge_version": JUDGE_VERSION,
        "human_reviewed": len(agree),
        "machine_human_agreement": rate(agree),
    }
    (Path(args.out_dir) / f"correction_metrics_{tag}.json").write_text(json.dumps(m, indent=1, ensure_ascii=False))

    print(f"\n== correction on {tag}")
    e = m["end_to_end_fix_rate_all_errors"]
    print(f"end-to-end: {e['fixed']}/{e['n']} errors fixed ({e['rate']})")
    for k, v in m["fix_rate"].items():
        print(f"  {k:34} {v['fixed']}/{v['n']}")
    print(f"false-positive corrections: {m['false_positive_corrections']}")
    print(f"human-reviewed: {len(agree)}, machine score agrees with human on {sum(agree)}")
    print(f"regeneration cost per call: {m['regeneration_cost_per_call']}  ({len(costs)} calls)")
    print("\nnot fixed:")
    for r, d in details:
        if r["has_error"] and not d["score"]["match"]:
            print(f"  {r['event_id']}  [{d['correction']['applied']}] {d['score']['how']}\n"
                  f"    gold: {json.dumps(r['gold_action'], ensure_ascii=False)[:200]}\n"
                  f"    got : {json.dumps(d['correction']['output'], ensure_ascii=False)[:200]}"
                  + (f"\n    judge: {d['score']['judge']['reason']}" if "judge" in d["score"] else ""))
    review = write_review(details, Path(args.out_dir) / f"review_correction_{tag}.md", tag)
    print(f"\nresults -> {out_path}\nreview  -> {review}")


if __name__ == "__main__":
    main()
