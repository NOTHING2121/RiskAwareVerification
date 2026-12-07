"""Measure the cost of one Part A regeneration for distinct flagged natural dev inputs."""

import argparse
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from fit_dev import B, provenance
from _common import MODELS, load_events, tool_schemas
from offline_verdicts import jsonl
from controller import input_hash
import correction
import diagnostic
from sail_roles import _create, make_client

MODELS_API = dict(
    zip(
        MODELS,
        (
            "deepseek-ai/DeepSeek-V4.1-Flash-1017",
            "zai-org/GLM-5.3-Flash",
            "google/gemma-4-31B-it",
        ),
    )
)
RATES = dict(zip(MODELS, ((0.09, 0.006, 0.30), (0.11, 0.02, 0.50), (0.40, 0.20, 0.60))))


def prepare_request(hook, context, proposed, tools, d):
    if hook == "pre_call":
        call = proposed["tool_call"]
        if (
            d["category"] == "ARG_ERROR"
            and correction.deterministic_fix(call, tools, context)[0]
        ):
            return None
        rejected = f"tool call {diagnostic._fmt_call(call['name'], call['arguments'])}"
        not_done = "executed"
    else:
        rejected = "reply to the user:\n" + proposed["message"]
        not_done = "sent"
    feedback = correction.FEEDBACK_TEMPLATE.format(
        not_done=not_done,
        rejected=rejected,
        category=d.get("category") or "error",
        explanation=d.get("explanation") or d.get("evidence") or "(no explanation)",
    )
    return correction._to_openai_messages(context) + [
        {"role": "system", "content": feedback}
    ]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--approved-max", type=int, default=0)
    opts = p.parse_args()
    schemas = tool_schemas()
    raw = {(m, e["event_id"]): e for m in MODELS for e in load_events(m)[0]}
    targets = {}
    requests = {}
    for tag in ("qwen", "kimi"):
        for v in jsonl(B / f"results/{tag}/dev.jsonl"):
            d = v["diagnosis"]
            if not d["error_flag"]:
                continue
            model, eid = v["group"], v["id"]
            e = raw[model, eid]
            tools = schemas[e["scenario"]]
            if (
                input_hash(e["scenario"], e["hook"], e["context"], e["proposed"])
                != v["input_hash"]
            ):
                raise ValueError(eid)
            msgs = prepare_request(e["hook"], e["context"], e["proposed"], tools, d)
            key = None
            if msgs is not None:
                key = hashlib.sha256(
                    json.dumps([model, msgs, tools], sort_keys=True).encode()
                ).hexdigest()
                requests[key] = (model, msgs, tools)
            targets[(tag, model, eid)] = key
    db = sqlite3.connect(B / "results/repair_costs.sqlite")
    db.execute(
        "create table if not exists costs (key text primary key, payload text not null)"
    )
    db.execute("create table if not exists attempts (key text not null)")
    cached = {k: json.loads(v) for k, v in db.execute("select key,payload from costs")}
    attempted = {k for (k,) in db.execute("select key from attempts")}
    missing = [k for k in requests if k not in attempted and k not in cached]
    spent = db.execute("select count(*) from attempts").fetchone()[0]
    print(
        f"Corrections {len(targets)}; distinct regenerations {len(requests)}; missing {len(missing)}; attempts {spent}",
        flush=True,
    )
    if missing and spent + len(missing) > opts.approved_max:
        raise SystemExit("Additional correction calls exceed the approved cap")
    clients = (
        {
            m: make_client(api).with_options(max_retries=0)
            for m, api in MODELS_API.items()
        }
        if missing
        else {}
    )

    def check(k):
        m, msgs, tools = requests[k]
        response = _create(clients[m], MODELS_API[m], msgs, tools)
        u = response.usage
        details = getattr(u, "prompt_tokens_details", None)
        cached_in = (
            details.get("cached_tokens")
            if isinstance(details, dict)
            else getattr(details, "cached_tokens", None)
        )
        inp, discount, out = RATES[m]
        upper = (
            u.prompt_tokens * inp
            + u.completion_tokens * out
            - (cached_in or 0) * (inp - discount)
        ) / 1e6
        lower = (
            upper
            if cached_in is not None
            else (u.prompt_tokens * discount + u.completion_tokens * out) / 1e6
        )
        return dict(
            input_tokens=u.prompt_tokens,
            cached_input_tokens=cached_in,
            output_tokens=u.completion_tokens,
            upper_usd=upper,
            lower_usd=lower,
        )

    with ThreadPoolExecutor(6) as pool:
        for start in range(0, len(missing), 6):
            batch = missing[start : start + 6]
            with db:
                db.executemany("insert into attempts values (?)", [(k,) for k in batch])
            futures = {k: pool.submit(check, k) for k in batch}
            for k, f in futures.items():
                try:
                    result = f.result()
                except Exception as exc:
                    print(f"Missing usage for {k[:12]}: {type(exc).__name__} "
                          f"(HTTP {getattr(exc, 'status_code', None)})", flush=True)
                    continue
                with db:
                    db.execute(
                        "insert into costs values (?,?)", (k, json.dumps(result))
                    )
                cached[k] = result
    spent = db.execute("select count(*) from attempts").fetchone()[0]
    db.close()
    result = [
        dict(
            tag=t,
            model=m,
            id=eid,
            repair_hash=k,
            cost=cached.get(k)
            if k
            else dict(
                lower_usd=0,
                upper_usd=0,
                input_tokens=0,
                output_tokens=0,
                cached_input_tokens=0,
            ),
        )
        for (t, m, eid), k in targets.items()
    ]
    (B / "results/repair_costs.json").write_text(
        json.dumps(
            dict(
                provenance=provenance(),
                distinct_requests=len(requests),
                attempted=spent,
                measured=len(set(requests).intersection(cached)),
                paired_complete=all(k in cached for k in requests),
                events=result,
                pricing="https://docs.sailresearch.com/pricing",
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
