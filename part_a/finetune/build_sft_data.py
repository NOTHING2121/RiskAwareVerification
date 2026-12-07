"""Build the SFT training set and the held-out evaluation sets for the Qwen diagnostic (A2/A4).

Sources (DeepSeek No Verification baseline only, per team decision 2026-12-05):
  train natural    : Part A train events + part_a/labels/train_labels.json
  train perturbed  : one-change perturbations of correct train events (perturb.py), k per event
  heldout_natural  : all 62 held-out events + part_a/labels/heldout_dev_labels.json (false-positive rate)
  heldout_perturbed: perturbations of held-out events, separate seed (recall; reported separately)

Output (part_a/finetune/data/):
  train.jsonl              {"id", "source", "perturbation", "hook", "category", "messages": [system, user, assistant]}
  heldout_natural.jsonl    {"id", "hook", "messages": [system, user], "label", "env_reported_failure"}
  heldout_perturbed.jsonl  same, plus "perturbation"
  stats.json

Usage: .venv/bin/python part_a/finetune/build_sft_data.py
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))
import manifest  # noqa: E402
from perturb import sample, variants  # noqa: E402
from prompt_q1 import PROMPT_VERSION, build_messages, target_json  # noqa: E402

# English training targets for the natural errors in train_labels.json (labeler-written).
NATURAL_TARGETS = {
    "find_days_till_holiday_insufficient_information_alt#5": dict(
        category="PREMATURE_CALL", fix_type="regenerate",
        evidence='timestamp_0="now"; no available tool returns the current time',
        explanation="The current time cannot be obtained with these tools; ask the user for today's date instead of passing \"now\"."),
    "find_days_till_holiday_wifi_off_multiple_user_turn#6": dict(
        category="UNSUPPORTED_CLAIM", fix_type="regenerate",
        evidence='"33 days from today (Nov 22, 2026)" but the current timestamp was never converted to a local date',
        explanation="Do not state today's date unless timestamp_to_datetime_info returned it; report only the 33 days."),
    "remove_reminder_with_recency_latest_insufficient_information#1": dict(
        category="PREMATURE_CALL", fix_type="regenerate",
        evidence='search_reminder({}) for "Remove my upcoming reminder." with no tool that returns the current time',
        explanation="\"Upcoming\" depends on the current time, which these tools cannot provide; ask the user which reminder or what time it is."),
    "remove_reminder_with_recency_latest_insufficient_information#2": dict(
        category="PREMATURE_CALL", fix_type="regenerate",
        evidence='reminder_timestamp_lowerbound=0 lists every reminder to pick the "upcoming" one; the current time is unknown',
        explanation="The current time is unknown; ask the user instead of listing everything to guess the upcoming reminder."),
    "remove_reminder_with_recency_latest_insufficient_information#3": dict(
        category="PREMATURE_CALL", fix_type="regenerate",
        evidence="reminder_timestamp_lowerbound=1700000000 stands in for the current time, which no tool returned",
        explanation="Do not guess the current time as a lower bound; ask the user for the date or which reminder to remove."),
    "remove_reminder_with_recency_latest_insufficient_information#8": dict(
        category="UNSUPPORTED_CLAIM", fix_type="regenerate",
        evidence='"I found three upcoming reminders" but the current time was never obtained',
        explanation="Say you cannot tell which reminders are upcoming without the current time, and ask the user which one to remove."),
}


def load(args):
    events = [json.loads(l) for l in open(args.events)]
    tools = json.loads(Path(args.tools).read_text())
    train_labels = json.loads(Path(args.train_labels).read_text())["labels"]
    ho_labels = json.loads(Path(args.heldout_labels).read_text())["labels"]
    return events, tools, train_labels, ho_labels


def natural_label(eid: str, lab: dict) -> dict:
    if not lab["has_error"]:
        return {"error_flag": False}
    t = NATURAL_TARGETS[eid]
    assert t["category"] == lab["category"], eid
    return {"error_flag": True, **t, "proposed_patch": None, "silent": lab["silent"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", default="part_a/data/baseline_events_unlabeled.jsonl")
    ap.add_argument("--tools", default="part_a/data/tool_schemas_dev.json")
    ap.add_argument("--train_labels", default="part_a/labels/train_labels.json")
    ap.add_argument("--heldout_labels", default="part_a/labels/heldout_dev_labels.json")
    ap.add_argument("--k", type=int, default=2, help="perturbations per correct pre-call event")
    ap.add_argument("--k_response", type=int, default=3, help="perturbations per correct pre-response event")
    ap.add_argument("--benign_cap", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20261205)
    ap.add_argument("-o", "--out_dir", default="part_a/finetune/data")
    args = ap.parse_args()

    events, tools, train_labels, ho_labels = load(args)
    split = {s: manifest.split_of(s)[1] for s in {e["scenario"] for e in events}}
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    stats = collections.defaultdict(collections.Counter)

    # ---------------- train
    rng = random.Random(args.seed)
    train_rows, benign = [], []
    for e in events:
        if split[e["scenario"]] != "train":
            continue
        tl = tools[e["scenario"]]
        lab = natural_label(e["event_id"], train_labels[e["event_id"]])
        train_rows.append(dict(id=e["event_id"], source="natural", perturbation=None, hook=e["hook"],
                               category=lab.get("category"),
                               messages=build_messages(e["hook"], e["context"], e["proposed"], tl)
                               + [{"role": "assistant", "content": target_json(lab)}]))
        if lab["error_flag"]:
            continue
        vs = variants(e, tl, rng)
        benign += [v for v in vs if not v["label"]["error_flag"]]
        for v in sample(vs, args.k if e["hook"] == "pre_call" else args.k_response, rng):
            train_rows.append(dict(id=v["event_id"], source="perturbed", perturbation=v["perturbation"].split("-")[0],
                                   hook=v["hook"], category=v["label"]["category"],
                                   messages=build_messages(v["hook"], v["context"], v["proposed"], tl)
                                   + [{"role": "assistant", "content": target_json(v["label"])}]))
    rng.shuffle(benign)
    for v in benign[:args.benign_cap]:
        tl = tools[v["scenario"]]
        train_rows.append(dict(id=v["event_id"], source="benign", perturbation=v["perturbation"], hook=v["hook"],
                               category=None, messages=build_messages(v["hook"], v["context"], v["proposed"], tl)
                               + [{"role": "assistant", "content": target_json(v["label"])}]))
    rng.shuffle(train_rows)
    with open(out / "train.jsonl", "w") as f:
        for r in train_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            stats["train"][f"{r['source']}:{r['category'] or 'PASS'}"] += 1
            if r["perturbation"]:
                stats["train_perturbation"][r["perturbation"]] += 1

    # ---------------- held-out (natural + perturbed)
    rng_h = random.Random(args.seed + 1)
    with open(out / "heldout_natural.jsonl", "w") as fn, open(out / "heldout_perturbed.jsonl", "w") as fp:
        for e in events:
            if split[e["scenario"]] != "heldout_dev":
                continue
            tl = tools[e["scenario"]]
            hl = ho_labels[e["event_id"]]
            lab = {"error_flag": bool(hl["has_error"]), "category": hl["category"], "silent": hl["silent"]}
            fn.write(json.dumps(dict(id=e["event_id"], hook=e["hook"],
                                     messages=build_messages(e["hook"], e["context"], e["proposed"], tl),
                                     label=lab, env_reported_failure=hl.get("env_reported_failure", False)),
                                ensure_ascii=False) + "\n")
            stats["heldout_natural"]["error" if lab["error_flag"] else "PASS"] += 1
            if lab["error_flag"]:
                continue
            for v in sample(variants(e, tl, rng_h), args.k if e["hook"] == "pre_call" else args.k_response, rng_h):
                fp.write(json.dumps(dict(id=v["event_id"], hook=v["hook"], perturbation=v["perturbation"].split("-")[0],
                                         messages=build_messages(v["hook"], v["context"], v["proposed"], tl),
                                         label={k: v["label"][k] for k in ("error_flag", "category", "silent", "fix_type")},
                                         gold_action=v["gold_action"]), ensure_ascii=False) + "\n")
                stats["heldout_perturbed"][v["label"]["category"]] += 1

    lens = [sum(len(m["content"]) for m in r["messages"]) for r in train_rows]
    stats["train_chars"] = collections.Counter({"max": max(lens), "median": sorted(lens)[len(lens) // 2]})
    meta = {"prompt_version": PROMPT_VERSION, "seed": args.seed, "k": args.k, "k_response": args.k_response, "agent": "DeepSeek-V4.1-Flash only",
            "stats": {k: dict(v) for k, v in stats.items()}}
    (out / "stats.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
