"""Step 4: merge draft + Part C review + Part A review into the T12 label file.

    python part_c/scripts/finalize_labels.py
    python part_c/scripts/finalize_labels.py --preliminary   # before Part A has reviewed

Precedence: Part A review > Part C review > draft. Writes part_c/labeling/reviewed_labels.jsonl
in the format part_b/scripts/test_selection.py expects (one row per event), plus
label_summary.json with counts, the audit relabel rate and draft/review disagreements.
"""

import argparse
import json
from collections import Counter

from labeling_common import LAB, read_jsonl, read_review_csv, write_jsonl


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--preliminary", action="store_true",
                   help="allow a missing Part A review; output is not valid for the final report")
    a = p.parse_args()
    drafts = read_jsonl(LAB / "draft_labels.jsonl")
    events = read_jsonl(LAB / "blind_events.jsonl")
    if len(drafts) != len(events):
        raise SystemExit("Draft labels do not cover every exported event")
    audit = set(json.loads((LAB / "audit_sample.json").read_text())["audited_inputs"])
    rc = read_review_csv(LAB / "review_c.csv")
    ra_path = LAB / "review_a.csv"
    ra = read_review_csv(ra_path) if ra_path.exists() else {}

    need_c = {d["input_hash"] for d in drafts if d["has_error"] or d["borderline"]} | audit
    if need_c - set(rc):
        raise SystemExit(f"Part C review missing {len(need_c - set(rc))} inputs")
    after_c = {d["input_hash"]: rc.get(d["input_hash"], d) for d in drafts}
    need_a = {h for h, d in after_c.items() if d["has_error"] or d["borderline"]}
    if need_a - set(ra):
        msg = f"Part A review missing {len(need_a - set(ra))} error/borderline inputs"
        if not a.preliminary:
            raise SystemExit(msg)
        print("WARNING (preliminary):", msg)

    out, changes = [], Counter()
    for d in drafts:
        h = d["input_hash"]
        final = ra.get(h) or rc.get(h) or d
        reviewed = h in rc or h in ra
        if (final["has_error"] or final["borderline"]) and not reviewed:
            raise SystemExit(f"Unreviewed error/borderline {d['event_id']}")
        if h in rc and rc[h]["has_error"] != d["has_error"]:
            changes["c_vs_draft"] += 1
        if h in ra and h in rc and ra[h]["has_error"] != rc[h]["has_error"]:
            changes["a_vs_c"] += 1
        out.append(dict(
            run=d["run"], scenario=d["scenario"], event_id=d["event_id"], input_hash=h, hook=d["hook"],
            has_error=final["has_error"], category=final["category"], borderline=final["borderline"],
            reviewed=reviewed, random_audit=h in audit, initial_has_error=d["has_error"],
            labeler=f"draft:{d['draft_model']}", reviewer_c=rc.get(h, {}).get("reviewer"),
            reviewer_a=ra.get(h, {}).get("reviewer"),
            note="; ".join(x for x in (rc.get(h, {}).get("note"), ra.get(h, {}).get("note")) if x)))
    write_jsonl(LAB / "reviewed_labels.jsonl", out)

    audited = [r for r in out if r["random_audit"]]
    summary = dict(
        preliminary=bool(need_a - set(ra)),
        events=len(out),
        errors=sum(r["has_error"] for r in out),
        borderline=sum(r["borderline"] for r in out),
        errors_by_category=Counter(r["category"] for r in out if r["has_error"]),
        error_scenarios=len({r["scenario"] for r in out if r["has_error"]}),
        errors_by_run=Counter(r["run"] for r in out if r["has_error"]),
        audited_events=len(audited),
        audit_relabels=sum(r["has_error"] for r in audited),
        audit_relabel_rate=(sum(r["has_error"] for r in audited) / len(audited)) if audited else None,
        draft_vs_part_c_flips=changes["c_vs_draft"],
        part_c_vs_part_a_flips=changes["a_vs_c"],
    )
    (LAB / "label_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
