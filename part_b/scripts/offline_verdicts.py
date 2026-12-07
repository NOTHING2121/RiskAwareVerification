"""T5/T6. Cache full diagnostic-input hashes with model, prompt version and decoding identity."""

import argparse
import hashlib
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fit_dev import B, REPO, provenance
from _common import MODELS, load_events, tool_schemas
from controller import input_hash
from q1_backend import KIMI, QWEN, MAX_TOKENS, build_messages, review_messages

DATA = REPO / "part_a/finetune/data"


def fingerprint(messages, hook, model):
    value = [model, "q1", hook, MAX_TOKENS[model], 0, messages]
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def inputs(stage):
    schemas = tool_schemas()
    if stage == "heldout":
        for split in ("natural", "perturbed"):
            for e in jsonl(DATA / f"heldout_{split}.jsonl"):
                yield "heldout_" + split, e["id"], e["hook"], e["messages"], None
    elif stage == "dev":
        for model in MODELS:
            for e in load_events(model)[0]:
                hook = e["hook"]
                msgs = build_messages(
                    hook, e["context"], e["proposed"], schemas[e["scenario"]]
                )
                yield (
                    model,
                    e["event_id"],
                    hook,
                    msgs,
                    input_hash(e["scenario"], hook, e["context"], e["proposed"]),
                )
    elif stage == "probe":
        for e in jsonl(B / "results/probe_events.jsonl"):
            msgs = build_messages(e["hook"], e["context"], e["proposed"], e["tools"])
            yield "probe", e["id"], e["hook"], msgs, e["input_hash"]


def summarize(stage, outputs):
    from collections import defaultdict

    heldout = {r["id"].split("#")[0] for r in jsonl(DATA / "heldout_natural.jsonl")}
    labels = {}
    if stage == "heldout":
        for split in ("natural", "perturbed"):
            for r in jsonl(DATA / f"heldout_{split}.jsonl"):
                labels[("heldout_" + split, r["id"])] = r["label"]["error_flag"]
    elif stage == "dev":
        for model in MODELS:
            events, errors = load_events(model)
            labels.update(
                {(model, r["event_id"]): r["event_id"] in errors for r in events}
            )
    else:
        labels.update(
            {
                ("probe", r["id"]): True
                for r in jsonl(B / "results/probe_review.jsonl")
                if r.get("human_confirmed") is True
            }
        )
    stats = defaultdict(lambda: defaultdict(list))
    for r in outputs:
        group, eid = r["group"], r["id"]
        scenario = eid.split("#")[0]
        part = (
            ("III" if scenario in heldout else "I" if group == MODELS[0] else "II")
            if stage == "dev"
            else group
        )
        err = labels.get((group, eid))
        flagged = r["diagnosis"]["error_flag"]
        metrics = {
            "events": True,
            "flagged": flagged,
            "known_error": err is True,
            "known_correct": err is False,
            "detected": err is True and flagged,
            "false_positive": err is False and flagged,
            "unadjudicated": err is None,
        }
        for key, keep in metrics.items():
            if keep:
                stats[part][key].append(scenario)
            else:
                stats[part][key]
    return {
        part: {
            key: dict(n=len(ids), scenarios=len(set(ids)))
            for key, ids in counts.items()
        }
        for part, counts in stats.items()
    }


def run(model, stage, workers):
    tag = "qwen" if model == QWEN else "kimi"
    out = B / "results" / tag
    out.mkdir(exist_ok=True)
    source = provenance()
    db = sqlite3.connect(out / "cache.sqlite")
    db.execute(
        "create table if not exists verdicts (key text primary key, value text not null)"
    )
    rows = list(inputs(stage))
    cached = {k: json.loads(v) for k, v in db.execute("select key,value from verdicts")}
    keys = [fingerprint(msgs, h, model) for _, _, h, msgs, _ in rows]
    missing = {
        k: (h, msgs) for k, (_, _, h, msgs, _) in zip(keys, rows) if k not in cached
    }

    def review(item):
        k, (h, msgs) = item
        return k, review_messages(h, msgs, model)

    # Bound in-flight requests and stop dispatching when a backend fails.
    with ThreadPoolExecutor(workers) as pool:
        items = list(missing.items())
        for start in range(0, len(items), workers):
            futures = [pool.submit(review, i) for i in items[start : start + workers]]
            failed = []
            for f in futures:
                try:
                    k, result = f.result()
                except Exception as exc:
                    failed.append(exc)
                    continue
                db.execute(
                    "insert or replace into verdicts values (?,?)",
                    (k, json.dumps(result)),
                )
                db.commit()
                cached[k] = result
            if failed:
                raise failed[0]
            if start % (workers * 5) == 0:
                print(
                    f"{tag}/{stage}: cached {min(start + workers, len(items))}/{len(items)} new inputs",
                    flush=True,
                )
    db.close()
    path = out / f"{stage}.jsonl"
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as stream:
        for key, (group, eid, hook, _, digest) in zip(keys, rows):
            stream.write(
                json.dumps(
                    dict(
                        group=group,
                        id=eid,
                        hook=hook,
                        input_hash=digest,
                        prompt_hash=key,
                        diagnosis=cached[key],
                    )
                )
                + "\n"
            )
    tmp.replace(path)
    (out / f"{stage}_meta.json").write_text(
        json.dumps(
            dict(
                provenance=source,
                model=model,
                rows=len(rows),
                unique_inputs=len(set(keys)),
                invalid=sum(bool(cached[k]["raw"]["notes"]) for k in keys),
                summary=summarize(stage, jsonl(path)),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=("qwen", "kimi"))
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    model = QWEN if args.model == "qwen" else KIMI
    for stage in ("dev", "probe") if model == QWEN else ("heldout", "dev", "probe"):
        run(model, stage, args.workers)
