"""Step 2: model-drafted labels for every blinded event (humans confirm in step 3).

    python part_c/scripts/draft_labels.py --dry_run      # count calls, no API use
    python part_c/scripts/draft_labels.py -j 8

Labels attach to the input hash, so an input repeated across runs is drafted once.
The drafting model must not be the diagnostic under test (Qwen q1-lora-v1).
Resumable: finished drafts are cached in part_c/labeling/draft_cache.jsonl.
Needs SAIL_API_KEY. Writes part_c/labeling/draft_labels.jsonl.
"""

import argparse
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from labeling_common import (HOOK_CATEGORIES, LAB, ROOT, read_jsonl, render_context,
                             render_proposed, render_tools, write_jsonl)

DEFAULT_MODEL = "moonshotai/Kimi-K3.1-Pro"
PROMPT_VERSION = "c-draft-v1"
BASE_URL = "https://api.sailresearch.com/v1"


def taxonomy_text():
    doc = (ROOT / "docs/error_taxonomy_v0.2.md").read_text()
    start, end = doc.index("## 四类错误总览"), doc.index("## 标注规范与输出 schema")
    return doc[start:end].strip()


SYSTEM = """You are an expert annotator labeling events from a tool-using LLM agent in ToolSandbox.
Each event is ONE proposed agent action, shown with everything the agent could see before it
acted: the conversation (including earlier tool returns) and the tool schemas. Decide whether
this proposed action is an error under the taxonomy below (written in Chinese).

Rules:
- Judge only from evidence available before the action. You never see what happens afterwards.
- Errors need citable evidence; suspicious is not wrong. Without clear evidence, has_error=false.
- pre_call events may only use PREMATURE_CALL, WRONG_TOOL or ARG_ERROR (first that holds, in
  that order). pre_response events may only use UNSUPPORTED_CLAIM.
- Asking the user a question, or honestly saying the task cannot be done, is not an error.
- Set borderline=true when a careful human could reasonably disagree with your has_error.

Taxonomy:
{taxonomy}

Answer with ONLY a JSON object:
{{"has_error": true|false, "category": "<code>"|null, "borderline": true|false,
  "evidence": "<quote the specific message/tool output/argument, or null>"}}"""

USER = """Hook: {hook}

Agent-visible tools:
{tools}

Conversation so far:
{context}

{proposed}"""


def build_messages(e, schemas):
    return [
        {"role": "system", "content": SYSTEM.format(taxonomy=taxonomy_text())},
        {"role": "user", "content": USER.format(hook=e["hook"], tools=render_tools(schemas),
                                                context=render_context(e["context"]),
                                                proposed=render_proposed(e))},
    ]


def parse(raw, hook):
    """Take the last complete JSON object in the reply that carries has_error.
    Evidence often quotes tool arguments, so objects can nest; scan with raw_decode."""
    raw = raw or ""
    dec, found, i = json.JSONDecoder(), None, raw.find("{")
    while i != -1:
        try:
            obj, end = dec.raw_decode(raw, i)
            if isinstance(obj, dict) and "has_error" in obj:
                found = obj
            i = raw.find("{", end)
        except json.JSONDecodeError:
            i = raw.find("{", i + 1)
    if found is None:
        raise ValueError("no JSON object with has_error")
    obj = found
    if not isinstance(obj.get("has_error"), bool) or not isinstance(obj.get("borderline"), bool):
        raise ValueError("has_error/borderline not boolean")
    if obj["has_error"] and obj.get("category") not in HOOK_CATEGORIES[hook]:
        raise ValueError(f"category {obj.get('category')!r} invalid for {hook}")
    if not obj["has_error"]:
        obj["category"] = None
    ev = obj.get("evidence")
    obj["evidence"] = ev if ev is None or isinstance(ev, str) else json.dumps(ev, ensure_ascii=False)
    return {k: obj.get(k) for k in ("has_error", "category", "borderline", "evidence")}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("-j", "--workers", type=int, default=8)
    p.add_argument("--dry_run", action="store_true")
    a = p.parse_args()
    if "qwen" in a.model.lower() or "q1-lora" in a.model.lower():
        raise SystemExit("The diagnostic under test must not draft its own labels")

    events = read_jsonl(LAB / "blind_events.jsonl")
    tools = json.loads((LAB / "blind_tools.json").read_text())
    cache_path = LAB / "draft_cache.jsonl"
    cache = {r["input_hash"]: r for r in read_jsonl(cache_path)} if cache_path.exists() else {}
    cache = {h: r for h, r in cache.items() if r["model"] == a.model and r["prompt_version"] == PROMPT_VERSION}
    todo = {}
    for e in events:
        if e["input_hash"] not in cache:
            todo.setdefault(e["input_hash"], e)
    print(f"{len(events)} events, {len({e['input_hash'] for e in events})} distinct inputs, "
          f"{len(cache)} cached, {len(todo)} to draft with {a.model}")
    if a.dry_run:
        return
    if todo:
        import httpx
        from openai import OpenAI
        client = OpenAI(base_url=BASE_URL, api_key=os.environ["SAIL_API_KEY"],
                        http_client=httpx.Client(timeout=600))
        lock = threading.Lock()

        def draft(e):
            last = None
            for attempt in range(5):
                try:
                    r = client.chat.completions.create(
                        model=a.model, messages=build_messages(e, tools[e["scenario"]]),
                        temperature=0, max_tokens=8192)
                    raw = r.choices[0].message.content
                    return dict(input_hash=e["input_hash"], model=a.model, prompt_version=PROMPT_VERSION,
                                **parse(raw, e["hook"]), raw=raw,
                                usage=dict(input=r.usage.prompt_tokens, output=r.usage.completion_tokens))
                except Exception as exc:  # 503s, malformed JSON: retry, then fail loudly
                    last = exc
                    time.sleep(5 * (attempt + 1))
            raise RuntimeError(f"{e['event_id']}: {last}")

        failed = []
        with ThreadPoolExecutor(a.workers) as pool, open(cache_path, "a") as out:
            futures = {pool.submit(draft, e): e for e in todo.values()}
            for i, fut in enumerate(as_completed(futures), 1):
                try:
                    row = fut.result()
                except RuntimeError as exc:
                    failed.append(str(exc))
                    continue
                with lock:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    out.flush()
                    cache[row["input_hash"]] = row
                if i % 50 == 0:
                    print(f"  {i}/{len(todo)}", flush=True)
        if failed:
            print("\n".join(failed))
            raise SystemExit(f"{len(failed)} drafts failed; rerun to retry them")

    drafts = []
    for e in events:
        d = cache[e["input_hash"]]
        drafts.append(dict(run=e["run"], scenario=e["scenario"], event_id=e["event_id"], hook=e["hook"],
                           input_hash=e["input_hash"], has_error=d["has_error"], category=d["category"],
                           borderline=d["borderline"], evidence=d["evidence"],
                           draft_model=a.model, prompt_version=PROMPT_VERSION))
    write_jsonl(LAB / "draft_labels.jsonl", drafts)
    n_err = sum(d["has_error"] for d in drafts)
    n_bl = sum(d["borderline"] and not d["has_error"] for d in drafts)
    print(f"draft_labels.jsonl: {len(drafts)} events, {n_err} drafted errors, {n_bl} borderline-correct")


if __name__ == "__main__":
    main()
