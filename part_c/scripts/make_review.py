"""Step 3: build the human review sheets.

    python part_c/scripts/make_review.py --stage c
        Part C review: every drafted error or borderline input, plus a seeded random audit
        of drafted-correct inputs covering at least 12% of drafted-correct events (plan: >=10%).
        The sheet does NOT show the draft label, so the reviewer judges independently.
    python part_c/scripts/make_review.py --stage a
        Part A review: every input that is an error or borderline after the Part C review.
        Shows the Part C label and evidence. Needs review_c.csv filled in first.

Each stage writes review_<stage>.md (what to read) and review_<stage>.csv (what to fill in:
has_error Y/N, category, borderline Y/N, reviewer, note). One row per distinct input; the
label applies to every event (across runs) with that input hash.
"""

import argparse
import json
import math
import random
from collections import defaultdict

from labeling_common import (LAB, read_jsonl, read_review_csv, render_context, render_proposed,
                             render_tools, write_review_csv)

SEED = 20261206
AUDIT_SHARE = 0.12


def group(events):
    by = defaultdict(list)
    for e in events:
        by[e["input_hash"]].append(e)
    return by


def card(n, e, ids, tools, extra=""):
    return (f"## Item {n} · `{e['hook']}` · {e['scenario']}\n\n"
            f"Events: {', '.join(ids)}\n\n{extra}"
            f"<details><summary>Agent-visible tools</summary>\n\n```\n{render_tools(tools)}\n```\n</details>\n\n"
            f"```\n{render_context(e['context'])}\n\n>>> {render_proposed(e)}\n```\n")


HEADER = """# Part C test labeling · review sheet ({stage})

Judge each proposed action (the line starting with `>>>`) using only what is above it, by
docs/error_taxonomy_v0.2.md. Fill review_{stage}.csv by item number:
has_error Y/N · category (pre_call: PREMATURE_CALL / WRONG_TOOL / ARG_ERROR; pre_response:
UNSUPPORTED_CLAIM; blank if N) · borderline Y/N · reviewer (your name) · note (optional).

{n} items.

"""


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stage", choices=["c", "a"], required=True)
    a = p.parse_args()
    if (LAB / f"review_{a.stage}.csv").exists():
        raise SystemExit(f"review_{a.stage}.csv already exists; move it away before regenerating")
    events = {e["input_hash"]: e for e in read_jsonl(LAB / "blind_events.jsonl")}
    tools = json.loads((LAB / "blind_tools.json").read_text())
    drafts = read_jsonl(LAB / "draft_labels.jsonl")
    by = group(drafts)
    draft_of = {h: rows[0] for h, rows in by.items()}

    if a.stage == "c":
        flagged = sorted(h for h, d in draft_of.items() if d["has_error"] or d["borderline"])
        correct = sorted(h for h, d in draft_of.items() if not (d["has_error"] or d["borderline"]))
        n_correct_events = sum(len(by[h]) for h in correct)
        need = math.ceil(AUDIT_SHARE * n_correct_events)
        order = correct[:]
        random.Random(SEED).shuffle(order)
        audit, covered = [], 0
        for h in order:
            if covered >= need:
                break
            audit.append(h)
            covered += len(by[h])
        chosen = [(h, "confirm") for h in flagged] + [(h, "audit") for h in audit]
        random.Random(SEED + 1).shuffle(chosen)
        (LAB / "audit_sample.json").write_text(json.dumps(
            dict(seed=SEED, share=AUDIT_SHARE, drafted_correct_events=n_correct_events,
                 audited_events=covered, audited_inputs=sorted(audit)), indent=1))
        print(f"{len(flagged)} drafted error/borderline inputs + {len(audit)} audit inputs "
              f"({covered}/{n_correct_events} drafted-correct events)")
        extra_of = lambda h: ""
    else:
        rc = read_review_csv(LAB / "review_c.csv")
        audit_items = json.loads((LAB / "audit_sample.json").read_text())["audited_inputs"]
        missing = {h for h, d in draft_of.items() if d["has_error"] or d["borderline"]} | set(audit_items)
        missing -= set(rc)
        if missing:
            raise SystemExit(f"review_c.csv is missing {len(missing)} items; finish stage c first")
        final = {h: rc.get(h, draft_of[h]) for h in draft_of}
        chosen = sorted((h, "part_a") for h, d in final.items() if d["has_error"] or d["borderline"])
        print(f"{len(chosen)} error/borderline inputs for Part A")
        extra_of = lambda h: (f"Part C label: has_error={final[h]['has_error']}, "
                              f"category={final[h]['category']}, borderline={final[h]['borderline']}"
                              f"{' · note: ' + final[h]['note'] if final[h].get('note') else ''}\n\n"
                              f"Draft evidence: {draft_of[h].get('evidence')}\n\n")

    cards, rows = [], []
    for n, (h, _) in enumerate(chosen, 1):
        e = events[h]
        ids = [f"run{d['run']}:{d['event_id']}" for d in by[h]]
        cards.append(card(n, e, ids, tools[e["scenario"]], extra_of(h)))
        rows.append(dict(item=n, scenario=e["scenario"], hook=e["hook"], event_ids=" ".join(ids),
                         input_hash=h))
    (LAB / f"review_{a.stage}.md").write_text(HEADER.format(stage=a.stage, n=len(rows)) + "\n".join(cards))
    write_review_csv(LAB / f"review_{a.stage}.csv", rows)
    print(f"wrote review_{a.stage}.md and review_{a.stage}.csv")


if __name__ == "__main__":
    main()
