"""Shared helpers for Part C's blind labeling of the test No Verification events.

Blinding rule (experiment plan T12): labelers see only what the agent saw before the
action -- the conversation context, the proposed action and the agent-visible tool
schemas. Risk scores, Tier 0, features, selection fields and anything produced after
the action (final_action, tool returns of this step) are never exported.
"""

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
C = ROOT / "part_c"
LAB = C / "labeling"

HOOK_CATEGORIES = {
    "pre_call": ["PREMATURE_CALL", "WRONG_TOOL", "ARG_ERROR"],
    "pre_response": ["UNSUPPORTED_CLAIM"],
}
BLIND_KEYS = ("run", "scenario", "event_id", "step", "hook", "input_hash", "context", "proposed")


def read_jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def load_none_runs(run_dirs):
    """Run ids are '1', '2', '3' in the order given, matching test_selection.py."""
    events, tools = [], {}
    for i, folder in enumerate(run_dirs, 1):
        folder = Path(folder)
        names = sorted(p.parent.name for p in folder.glob("*/events.jsonl"))
        if not names:
            raise SystemExit(f"No events under {folder}")
        for name in names:
            summary = json.loads((folder / name / "summary.json").read_text())
            if summary["policy"] != "none":
                raise SystemExit(f"{folder/name} is not a none run")
            tools.setdefault(name, json.loads((folder / name / "tools.json").read_text()))
            rows = read_jsonl(folder / name / "events.jsonl")
            if len(rows) != summary["events"]:
                raise SystemExit(f"Incomplete trajectory {folder/name}")
            for e in rows:
                if e["selected"] or e.get("diagnosis") is not None:
                    raise SystemExit(f"Not a clean none event: {e['event_id']}")
                row = {k: e[k] for k in BLIND_KEYS if k != "run"}
                row["run"] = str(i)
                events.append({k: row[k] for k in BLIND_KEYS})
    return events, tools


def key(e):
    return (e["run"], e["scenario"], e["event_id"], e["input_hash"])


def _call(tc):
    return f"{tc['name']}({json.dumps(tc.get('arguments', {}), ensure_ascii=False)})"


def render_context(context):
    lines = []
    for m in context:
        role = m["role"].upper()
        if m.get("tool_calls"):
            for tc in m["tool_calls"]:
                lines.append(f"ASSISTANT CALL: {_call(tc)}")
            if m.get("content"):
                lines.append(f"ASSISTANT: {m['content']}")
        elif role == "TOOL":
            lines.append(f"TOOL {m.get('name', '')} RETURNED: {m.get('content')}")
        else:
            lines.append(f"{role}: {m.get('content')}")
    return "\n".join(lines)


def render_proposed(e):
    p = e["proposed"]
    if "tool_call" in p:
        return f"PROPOSED TOOL CALL: {_call(p['tool_call'])}"
    return f"PROPOSED MESSAGE TO USER: {p['message']}"


def render_tools(schemas):
    out = []
    for t in schemas:
        f = t.get("function", t)
        params = f.get("parameters", {}).get("properties", {})
        req = set(f.get("parameters", {}).get("required", []))
        args = ", ".join(f"{k}{'' if k in req else '?'}: {v.get('type', '')}" for k, v in params.items())
        desc = " ".join(str(f.get("description", "")).split())
        out.append(f"- {f['name']}({args}): {desc}")
    return "\n".join(out)


REVIEW_FIELDS = ["item", "scenario", "hook", "event_ids", "input_hash",
                 "has_error", "category", "borderline", "reviewer", "note"]


def read_review_csv(path):
    """One row per distinct input. has_error / borderline: Y or N; category: a code valid
    for the hook when has_error is Y; reviewer: the person's name. Returns {input_hash: label}."""
    out = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            yn = {}
            for field in ("has_error", "borderline"):
                v = (row.get(field) or "").strip().upper()
                if v not in ("Y", "N"):
                    raise SystemExit(f"{path}: item {row['item']} {field} must be Y or N, got {v!r}")
                yn[field] = v == "Y"
            cat = (row.get("category") or "").strip() or None
            if yn["has_error"] and cat not in HOOK_CATEGORIES[row["hook"]]:
                raise SystemExit(f"{path}: item {row['item']} needs a {row['hook']} category, got {cat!r}")
            if not (row.get("reviewer") or "").strip():
                raise SystemExit(f"{path}: item {row['item']} has no reviewer name")
            out[row["input_hash"]] = dict(has_error=yn["has_error"], borderline=yn["borderline"],
                                          category=cat if yn["has_error"] else None,
                                          reviewer=row["reviewer"].strip(), note=row.get("note") or "")
    return out


def write_review_csv(path, items):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=REVIEW_FIELDS)
        w.writeheader()
        for it in items:
            w.writerow({k: it.get(k, "") for k in REVIEW_FIELDS})


def current_labels():
    """Per-input labels for analysis. Uses reviewed_labels.jsonl when finalize_labels.py has run;
    otherwise draft + Part C review (preliminary). Returns ({input_hash: label}, is_preliminary)."""
    final = LAB / "reviewed_labels.jsonl"
    if final.exists():
        out = {}
        for r in read_jsonl(final):
            out[r["input_hash"]] = dict(has_error=r["has_error"], category=r["category"],
                                        borderline=r["borderline"], scenario=r["scenario"], hook=r["hook"])
        return out, False
    rc = read_review_csv(LAB / "review_c.csv")
    out = {}
    for d in read_jsonl(LAB / "draft_labels.jsonl"):
        lab = rc.get(d["input_hash"], d)
        out[d["input_hash"]] = dict(has_error=lab["has_error"], category=lab["category"],
                                    borderline=lab["borderline"], scenario=d["scenario"], hook=d["hook"])
    return out, True
