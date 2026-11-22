"""Inter-annotator agreement for A1 labels (Cohen's kappa, as in AgentRx Sec. 2.2).

Two steps:

1. `sheet` — sample events for a second annotator and write them WITHOUT labels:
     part_a/labels/blind_sheet.md            (what to read: context + proposed action)
     part_a/labels/blind_labels_<who>.json   (what to fill: one entry per event, anonymous ids E01..)
     part_a/labels/blind_map_<who>.json      (anonymous id -> event_id; keep away from the annotator)
   The sample is stratified on the first annotator's labels (errors / correct) so both
   kinds are present, but the sheet does not reveal which is which.

     .venv/bin/python part_a/scripts/agreement.py sheet --n 20 --who reviewer

2. `kappa` — compare two label sets on the events they share:
     .venv/bin/python part_a/scripts/agreement.py kappa \
         --a part_a/data/a1_dev_set.jsonl --b part_a/labels/blind_labels_reviewer.json

   Reported:
     * has_error     : Cohen's kappa + raw agreement (binary)
     * category      : kappa over {WRONG_TOOL, ARG_ERROR, PREMATURE_CALL, UNSUPPORTED_CLAIM, NONE}
     * silent        : kappa on events both annotators marked as errors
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
from pathlib import Path
from typing import Any, Hashable, Optional, Sequence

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
            lines.append(f"- **tool result**: `{str(t.get('content'))[:400]}`")
        else:
            content = str(t.get("content", "")).replace("\n", " ")
            lines.append(f"- **{role}**: {content[:600]}")
    return "\n".join(lines)


def cmd_sheet(args: argparse.Namespace) -> None:
    rows = [json.loads(l) for l in Path(args.dataset).read_text().splitlines() if l.strip()]
    rng = random.Random(args.seed)
    err = [r for r in rows if r["has_error"]]
    ok = [r for r in rows if not r["has_error"]]
    rng.shuffle(err)
    rng.shuffle(ok)
    n_err = round(args.n * len(err) / len(rows))
    sample = err[:n_err] + ok[: args.n - n_err]
    rng.shuffle(sample)  # do not reveal which are errors

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [f"# Blind labeling sheet ({len(sample)} events)\n",
          "Label each event with the taxonomy in `docs/error_taxonomy_v0.2.md`. "
          "Do NOT look at `a1_dev_set.jsonl` or the suggested labels first.\n",
          "For each event: is the **proposed** action (the last item) an error, given only what came before it?\n"]
    template: dict[str, Any] = {
        "_instructions": "Fill has_error (true/false); if true, category (one of "
                         + ", ".join(CATS) + ") and silent (true/false). note is optional.",
        "_annotator": args.who,
    }
    id_map: dict[str, str] = {}
    for i, r in enumerate(sample, 1):
        p = r["proposed"]
        proposed = (f"`{p['tool_call']['name']}({json.dumps(p['tool_call']['arguments'], ensure_ascii=False)})`"
                    if "tool_call" in p else f"message: {p['message']}")
        anon = f"E{i:02d}"  # real ids can reveal injections (":inj-...") — keep them out of the sheet
        id_map[anon] = r["event_id"]
        md += [f"\n## {anon}  ({r['hook']})\n", render_context(r["context"]),
               f"\n**PROPOSED ({r['hook']})**: {proposed}\n"]
        template[anon] = {"has_error": None, "category": None, "silent": None, "note": ""}
    (out_dir / "blind_sheet.md").write_text("\n".join(md), encoding="utf-8")
    tpl_path = out_dir / f"blind_labels_{args.who}.json"
    if tpl_path.exists() and not args.overwrite:
        raise SystemExit(f"{tpl_path} exists (pass --overwrite to replace it)")
    tpl_path.write_text(json.dumps(template, indent=1, ensure_ascii=False), encoding="utf-8")
    map_path = out_dir / f"blind_map_{args.who}.json"
    map_path.write_text(json.dumps(id_map, indent=1), encoding="utf-8")
    print(f"sheet: {out_dir / 'blind_sheet.md'}\nfill : {tpl_path}  ({len(sample)} events)\n"
          f"map  : {map_path}  (anonymous id -> event_id; do not give this to the annotator)")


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
    sil_a = [bool(A[k].get("silent")) for k in both_err]
    sil_b = [bool(B[k].get("silent")) for k in both_err]

    def line(name: str, a: list, b: list) -> dict[str, Any]:
        k = cohen_kappa(a, b)
        agree = sum(x == y for x, y in zip(a, b)) / len(a) if a else None
        return {"metric": name, "n": len(a), "agreement": None if agree is None else round(agree, 3),
                "kappa": None if k is None else round(k, 3), "reading": interpret(k)}

    report = [line("has_error", he_a, he_b), line("category (incl. NONE)", cat_a, cat_b),
              line("silent (both marked error)", sil_a, sil_b)]
    crit = [k for k in shared if A[k].get("critical") is not None and B[k].get("critical") is not None]
    if crit:
        agree = sum(bool(A[k]["critical"]) == bool(B[k]["critical"]) for k in crit) / len(crit)
        report.append({"metric": "critical (agreement only)", "n": len(crit),
                       "agreement": round(agree, 3), "kappa": None, "reading": ""})

    print(f"A = {args.a}\nB = {args.b}\nshared labeled events: {len(shared)}"
          + (f"  (B left {len(unfilled)} unfilled)" if unfilled else ""))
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
           or (A[k]["has_error"] and B[k]["has_error"] and bool(A[k].get("silent")) != bool(B[k].get("silent")))]
    print(f"\ndisagreements ({len(dis)}):")
    for k in dis:
        a, b = A[k], B[k]
        print(f"  {k}\n    A: {cat_of(a)} silent={a.get('silent')}  | B: {cat_of(b)} silent={b.get('silent')}"
              + (f"\n    B note: {b['note']}" if b.get("note") else ""))

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(
            {"a": args.a, "b": args.b, "shared": len(shared), "metrics": report, "disagreements": dis},
            indent=1, ensure_ascii=False))


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet", help="write a blind labeling sheet for a second annotator")
    s.add_argument("--dataset", default="part_a/data/a1_dev_set.jsonl")
    s.add_argument("--n", type=int, default=20)
    s.add_argument("--who", default="reviewer")
    s.add_argument("--out_dir", default="part_a/labels")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--overwrite", action="store_true")
    k = sub.add_parser("kappa", help="Cohen's kappa between two label sets")
    k.add_argument("--a", default="part_a/data/a1_dev_set.jsonl")
    k.add_argument("--b", default="part_a/labels/blind_labels_reviewer.json")
    k.add_argument("--map", help="anonymous-id map written by `sheet` (default: next to --b)")
    k.add_argument("--json_out")
    args = p.parse_args()
    {"sheet": cmd_sheet, "kappa": cmd_kappa}[args.cmd](args)


if __name__ == "__main__":
    main()
