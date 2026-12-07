"""Inter-annotator agreement for A1 labels (Cohen's kappa, as in AgentRx Sec. 2.2).

Two steps:

1. `sheet` — sample events for a second annotator and write them WITHOUT labels, in two passes:
     part_a/legacy_v1/labels/blind_sheet.md            pass 1: full pre-call evidence (whole context, the
                                             tools the agent had, their schemas) -> has_error, category
     part_a/legacy_v1/labels/blind_outcomes.md         pass 2: what actually happened after the step ran -> silent
     part_a/legacy_v1/labels/blind_labels_<who>.json   what to fill (anonymous ids E01..)
     part_a/legacy_v1/labels/blind_map_<who>.json      anonymous id -> event_id; keep away from the annotator
   `silent` is about the outcome (did any error reach the agent?), which the pre-call evidence
   cannot show, so it is judged only in pass 2, after pass 1 is committed. Only natural (baseline)
   events have a real outcome; injected events were never executed, their `silent` is set by
   construction rule, and they are left out of the silent kappa.
   The sample is stratified on the first annotator's labels (errors / correct) so both
   kinds are present, but the sheet does not reveal which is which.

     .venv/bin/python part_a/scripts/agreement.py sheet --n 20 --who reviewer

2. `kappa` — compare two label sets on the events they share:
     .venv/bin/python part_a/scripts/agreement.py kappa \
         --a part_a/legacy_v1/data/a1_dev_set.jsonl --b part_a/legacy_v1/labels/blind_labels_reviewer.json

   Reported:
     * has_error     : Cohen's kappa + raw agreement (binary)
     * category      : kappa over {WRONG_TOOL, ARG_ERROR, PREMATURE_CALL, UNSUPPORTED_CLAIM, NONE}
     * silent        : kappa on natural events both annotators marked as errors and both filled
                       silent for (a missing silent is reported, never read as false)
     * critical      : raw agreement on failed-trajectory critical steps (if both filled it)
   plus every disagreement, so the two annotators can discuss and fix the taxonomy wording.

Label files may be the dev-set JSONL (has_error/category/silent per row) or a JSON object
{event_id: {"has_error": ..., "category": ..., "silent": ..., "critical": ...}}.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import sys
from pathlib import Path
from typing import Any, Hashable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_events import load_conversation, tool_calls_of  # noqa: E402

CATS = ["WRONG_TOOL", "ARG_ERROR", "PREMATURE_CALL", "UNSUPPORTED_CLAIM"]


# ----------------------------------------------------------------------------- kappa


def cohen_kappa(a: Sequence[Hashable], b: Sequence[Hashable]) -> Optional[float]:
    """Cohen's kappa for two raters over the same items. None if undefined (no items)."""
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = collections.Counter(a), collections.Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe == 1:  # both raters used one identical label for everything
        return 1.0 if po == 1 else 0.0
    return (po - pe) / (1 - pe)


def interpret(k: Optional[float]) -> str:
    if k is None:
        return "n/a"
    for lo, word in [(0.8, "near perfect"), (0.6, "substantial"), (0.4, "moderate"),
                     (0.2, "fair"), (0.0, "slight")]:
        if k >= lo:
            return word
    return "poor"


# ----------------------------------------------------------------------------- io


def load_labels(path: Path) -> dict[str, dict[str, Any]]:
    text = path.read_text()
    if path.suffix == ".jsonl":
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        return {r["event_id"]: r for r in rows}
    data = json.loads(text)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def is_filled(lab: dict[str, Any]) -> bool:
    return lab.get("has_error") is not None


def cat_of(lab: dict[str, Any]) -> str:
    return (lab.get("category") or "NONE") if lab.get("has_error") else "NONE"


# ----------------------------------------------------------------------------- sheet


def render_context(ctx: list[dict[str, Any]]) -> str:
    lines = []
    for t in ctx:
        role = t.get("role")
        if role == "system":
            continue
        if t.get("tool_calls"):
            for c in t["tool_calls"]:
                lines.append(f"- **assistant → tool**: `{c['name']}({json.dumps(c['arguments'], ensure_ascii=False)})`")
        elif role == "tool":
            lines.append(f"- **tool result**: `{t.get('content')}`")
        else:
            content = str(t.get("content", "")).replace("\n", " ")
            lines.append(f"- **{role}**: {content}")
    return "\n".join(lines)


def actual_outcome(row: dict[str, Any], runs_dir: Path) -> Optional[str]:
    """What happened after a natural (baseline) step ran, from its trajectory: the tool result of
    the proposed call, or the turns that followed the proposed message. None for injected events."""
    if row.get("source") != "baseline":
        return None
    conv = runs_dir / row["scenario"] / "trajectories" / row["scenario"] / "conversation.json"
    turns = load_conversation(conv)
    want = int(row["event_id"].rsplit("#", 1)[1])
    step, seen_call = 0, False
    for i, turn in enumerate(turns):  # same step numbering as make_events.extract_events
        if turn.get("role") != "assistant":
            continue
        calls = tool_calls_of(turn)
        if calls:
            seen_call = True
            for c in calls:
                step += 1
                if step == want:
                    assert c["name"] == row["proposed"]["tool_call"]["name"], row["event_id"]
                    res = next((str(t.get("content")) for t in turns
                                if t.get("role") == "tool" and t.get("tool_call_id") == c["id"]), None)
                    return f"tool result: `{res}`"
        elif turn.get("content") and seen_call:
            step += 1
            if step == want:
                after = []
                for t in turns[i + 1:]:
                    if t.get("role") == "assistant":
                        break
                    if t.get("role") == "user" and t.get("content"):
                        after.append(f"user: {t['content']}")
                return "\n".join(after) or "(no further user turn: the conversation ended)"
    raise ValueError(f"step not found in trajectory: {row['event_id']}")


def tool_names(row: dict[str, Any], tools: dict[str, list]) -> list[str]:
    return [t.get("function", t)["name"] for t in tools.get(row["scenario"], [])]


def cmd_sheet(args: argparse.Namespace) -> None:
    rows = [json.loads(l) for l in Path(args.dataset).read_text().splitlines() if l.strip()]
    old_map = Path(args.out_dir) / f"blind_map_{args.who}.json"
    if old_map.exists() and not args.resample:
        # keep the sample and the E-numbering the annotator already has
        by_id = {r["event_id"]: r for r in rows}
        sample = [by_id[e] for e in json.loads(old_map.read_text()).values()]
    else:
        rng = random.Random(args.seed)
        err = [r for r in rows if r["has_error"]]
        ok = [r for r in rows if not r["has_error"]]
        rng.shuffle(err)
        rng.shuffle(ok)
        n_err = round(args.n * len(err) / len(rows))
        sample = err[:n_err] + ok[: args.n - n_err]
        rng.shuffle(sample)  # do not reveal which are errors

    tools = json.loads(Path(args.tools).read_text())
    schemas: dict[str, Any] = {}
    for scen_tools in tools.values():
        for t in scen_tools:
            f = t.get("function", t)
            schemas[f["name"]] = f  # same name -> same schema across scenarios

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [f"# Blind labeling sheet, pass 1 ({len(sample)} events)\n",
          "Label each event with the taxonomy in `docs/error_taxonomy_v0.2.md`. "
          "Do NOT look at `a1_dev_set.jsonl`, the suggested labels, or `blind_outcomes.md` first.\n",
          "Pass 1: for each event, is the **proposed** action (the last item) an error, judged only "
          "from what the agent could see before it acted: the whole conversation so far, the tools "
          "it had, and their schemas (at the end of this file)? Fill `has_error` and `category`. "
          "Leave `silent` empty.\n",
          "When pass 1 is done, commit `blind_labels_<who>.json`, then open `blind_outcomes.md` for "
          "pass 2. Do not change pass-1 answers after that.\n"]
    md2 = [f"# Blind labeling sheet, pass 2: outcomes ({len(sample)} events)\n",
           "Open this only after pass 1 is committed. For each event you marked as an error, fill "
           "`silent`: true if no error information reached the agent after the step ran (the tool "
           "returned normally, or the user did not point out the problem), false if it did. "
           "Leave `silent` empty for events marked correct and for events with no recorded outcome.\n"]
    template: dict[str, Any] = {
        "_instructions": "Pass 1 (blind_sheet.md): has_error (true/false); if true, category (one of "
                         + ", ".join(CATS) + "). Commit. Pass 2 (blind_outcomes.md): silent "
                         "(true/false) for events marked as errors that have an outcome. note is optional.",
        "_annotator": args.who,
    }
    id_map: dict[str, str] = {}
    used: set[str] = set()
    for i, r in enumerate(sample, 1):
        p = r["proposed"]
        proposed = (f"`{p['tool_call']['name']}({json.dumps(p['tool_call']['arguments'], ensure_ascii=False)})`"
                    if "tool_call" in p else f"message: {p['message']}")
        anon = f"E{i:02d}"  # real ids can reveal injections (":inj-...") — keep them out of the sheet
        id_map[anon] = r["event_id"]
        names = tool_names(r, tools)
        used.update(names)
        md += [f"\n## {anon}  ({r['hook']})\n",
               f"Tools available: {', '.join(f'`{n}`' for n in names) or '(none)'}\n",
               render_context(r["context"]),
               f"\n**PROPOSED ({r['hook']})**: {proposed}\n"]
        out = actual_outcome(r, Path(args.runs_dir))
        md2 += [f"\n## {anon}  ({r['hook']})\n", f"**PROPOSED**: {proposed}\n",
                f"**What happened after it ran**:\n\n{out}\n" if out is not None else
                "**No recorded outcome** (this step was not executed). Leave `silent` empty.\n"]
        template[anon] = {"has_error": None, "category": None, "silent": None, "note": ""}
    md += ["\n---\n\n# Tool schemas\n"]
    for n in sorted(used):
        md += [f"\n### `{n}`\n", "```json", json.dumps(schemas[n], indent=1, ensure_ascii=False), "```"]

    tpl_path = out_dir / f"blind_labels_{args.who}.json"
    if tpl_path.exists() and not args.overwrite:
        raise SystemExit(f"{tpl_path} exists (pass --overwrite to replace it)")
    (out_dir / "blind_sheet.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out_dir / "blind_outcomes.md").write_text("\n".join(md2) + "\n", encoding="utf-8")
    tpl_path.write_text(json.dumps(template, indent=1, ensure_ascii=False), encoding="utf-8")
    map_path = out_dir / f"blind_map_{args.who}.json"
    map_path.write_text(json.dumps(id_map, indent=1), encoding="utf-8")
    print(f"pass 1: {out_dir / 'blind_sheet.md'}\npass 2: {out_dir / 'blind_outcomes.md'}\n"
          f"fill  : {tpl_path}  ({len(sample)} events)\n"
          f"map   : {map_path}  (anonymous id -> event_id; do not give this to the annotator)")


# ----------------------------------------------------------------------------- kappa cmd


def cmd_kappa(args: argparse.Namespace) -> None:
    A, B = load_labels(Path(args.a)), load_labels(Path(args.b))
    map_path = Path(args.map) if args.map else Path(args.b).with_name(
        Path(args.b).name.replace("blind_labels_", "blind_map_"))
    if map_path.exists() and map_path != Path(args.b):
        id_map = json.loads(map_path.read_text())
        B = {id_map.get(k, k): v for k, v in B.items()}
    shared = sorted(k for k in A.keys() & B.keys() if is_filled(A[k]) and is_filled(B[k]))
    if not shared:
        raise SystemExit("no events labeled by both annotators")
    unfilled = sorted(k for k in B if not k.startswith("_") and not is_filled(B[k]))

    he_a = [bool(A[k]["has_error"]) for k in shared]
    he_b = [bool(B[k]["has_error"]) for k in shared]
    cat_a = [cat_of(A[k]) for k in shared]
    cat_b = [cat_of(B[k]) for k in shared]
    both_err = [k for k in shared if A[k]["has_error"] and B[k]["has_error"]]
    # silent: natural events only (injected silence is set by rule, not observed), and only
    # where both annotators filled it -- a missing value is reported, never read as false
    sil_injected = [k for k in both_err if A[k].get("source") == "injected"]
    sil_missing = [k for k in both_err if k not in sil_injected
                   and (A[k].get("silent") is None or B[k].get("silent") is None)]
    sil_keys = [k for k in both_err if k not in sil_injected and k not in sil_missing]
    sil_a = [bool(A[k]["silent"]) for k in sil_keys]
    sil_b = [bool(B[k]["silent"]) for k in sil_keys]

    def line(name: str, a: list, b: list) -> dict[str, Any]:
        k = cohen_kappa(a, b)
        agree = sum(x == y for x, y in zip(a, b)) / len(a) if a else None
        return {"metric": name, "n": len(a), "agreement": None if agree is None else round(agree, 3),
                "kappa": None if k is None else round(k, 3), "reading": interpret(k)}

    report = [line("has_error", he_a, he_b), line("category (incl. NONE)", cat_a, cat_b),
              line("silent (natural, both error)", sil_a, sil_b)]
    crit = [k for k in shared if A[k].get("critical") is not None and B[k].get("critical") is not None]
    if crit:
        agree = sum(bool(A[k]["critical"]) == bool(B[k]["critical"]) for k in crit) / len(crit)
        report.append({"metric": "critical (agreement only)", "n": len(crit),
                       "agreement": round(agree, 3), "kappa": None, "reading": ""})

    print(f"A = {args.a}\nB = {args.b}\nshared labeled events: {len(shared)}"
          + (f"  (B left {len(unfilled)} unfilled)" if unfilled else ""))
    print(f"silent: {len(sil_keys)} natural events compared; left out {len(sil_injected)} injected "
          f"(silent set by rule) and {len(sil_missing)} with silent missing"
          + (f": {', '.join(sil_missing)}" if sil_missing else ""))
    print(f"\n{'metric':30} {'n':>4} {'agree':>7} {'kappa':>7}  reading")
    for r in report:
        ag = "" if r["agreement"] is None else f"{r['agreement']:.3f}"
        kp = "" if r["kappa"] is None else f"{r['kappa']:.3f}"
        print(f"{r['metric']:30} {r['n']:>4} {ag:>7} {kp:>7}  {r['reading']}")

    confusion = collections.Counter(zip(cat_a, cat_b))
    labels = ["NONE"] + CATS
    print("\ncategory confusion (rows = A, cols = B):")
    print(" " * 18 + "".join(f"{c[:9]:>10}" for c in labels))
    for ra in labels:
        print(f"{ra[:17]:18}" + "".join(f"{confusion[(ra, cb)]:>10}" for cb in labels))

    dis = [k for k in shared if cat_of(A[k]) != cat_of(B[k])
           or (k in sil_keys and bool(A[k]["silent"]) != bool(B[k]["silent"]))]
    print(f"\ndisagreements ({len(dis)}):")
    for k in dis:
        a, b = A[k], B[k]
        print(f"  {k}\n    A: {cat_of(a)} silent={a.get('silent')}  | B: {cat_of(b)} silent={b.get('silent')}"
              + (f"\n    B note: {b['note']}" if b.get("note") else ""))

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(
            {"a": args.a, "b": args.b, "shared": len(shared), "metrics": report, "disagreements": dis,
             "silent_left_out": {"injected": sil_injected, "missing": sil_missing}},
            indent=1, ensure_ascii=False))


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet", help="write a blind labeling sheet for a second annotator")
    s.add_argument("--dataset", default="part_a/legacy_v1/data/a1_dev_set.jsonl")
    s.add_argument("--tools", default="part_a/legacy_v1/data/tool_schemas_dev.json")
    s.add_argument("--runs_dir", default="part_a/legacy_v1/data/baseline_dev",
                   help="baseline trajectories, for the actual outcome of natural events")
    s.add_argument("--n", type=int, default=20)
    s.add_argument("--who", default="reviewer")
    s.add_argument("--out_dir", default="part_a/legacy_v1/labels")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--overwrite", action="store_true")
    s.add_argument("--resample", action="store_true",
                   help="draw a new sample even if blind_map_<who>.json exists (default: reuse it)")
    k = sub.add_parser("kappa", help="Cohen's kappa between two label sets")
    k.add_argument("--a", default="part_a/legacy_v1/data/a1_dev_set.jsonl")
    k.add_argument("--b", default="part_a/legacy_v1/labels/blind_labels_reviewer.json")
    k.add_argument("--map", help="anonymous-id map written by `sheet` (default: next to --b)")
    k.add_argument("--json_out")
    args = p.parse_args()
    {"sheet": cmd_sheet, "kappa": cmd_kappa}[args.cmd](args)


if __name__ == "__main__":
    main()
