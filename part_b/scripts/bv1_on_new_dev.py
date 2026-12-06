"""Starting-point check (plan section 4): existing features with the deprecated b-v1 weights and
thresholds, applied unchanged to the new-split dev events of three main agents.

Pure selection analysis: no diagnostic, no API. Expected values, no sampling.
b-v1 is deprecated; it is used here only as the "before" reference for the b-v2 edits.

Usage (from the repository root):
    python3 part_b/scripts/bv1_on_new_dev.py [--config part_b/legacy_v1/risk_config.json]

Expected pooled line at b = 0.25: adaptive rate 0.219, catches 15.4/24, random at same rate 5.3.
"""
from __future__ import annotations

import argparse
import collections
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import MODELS, load_events, setup, tool_schemas

ap = argparse.ArgumentParser()
ap.add_argument("--config", type=Path, default=None, help="default: part_b/legacy_v1/risk_config.json (b-v1)")
args = ap.parse_args()
risk, tier0, policies, cfg = setup(args.config)
SCH = tool_schemas()

rows = []
for model in MODELS:
    events, errors = load_events(model)
    for e in events:
        tools = SCH.get(e["scenario"]) or []
        f = risk.features(e["hook"], e["proposed"], e["context"], tools, tool_prior=cfg["tool_prior"]["excess"])
        r = risk.score(e["hook"], f, cfg["levels"])
        rows.append(dict(model=model, id=e["event_id"], hook=e["hook"], f=f, risk=round(r, 6),
                         err=int(e["event_id"] in errors), cat=errors.get(e["event_id"], {}).get("category"),
                         tool=e["proposed"].get("tool_call", {}).get("name")))


def table(sub, name):
    n, ne = len(sub), sum(x["err"] for x in sub)
    print(f"\n{name}: {n} events, {ne} errors; share with risk>0: {sum(1 for x in sub if x['risk'] > 0) / n:.2f}")
    for b in ("0.25", "0.5", "0.75"):
        p = [policies.select_probability("adaptive", float(b), x["risk"], cfg["thresholds"][b][x["hook"]]) for x in sub]
        ver = sum(p)
        got = sum(pi for pi, x in zip(p, sub) if x["err"])
        print(f"  b={b}: adaptive rate {ver / n:.3f}, catches {got:.1f}/{ne}; "
              f"random at same rate catches {ver / n * ne:.1f}; random at b catches {float(b) * ne:.1f}")


for m in MODELS:
    table([x for x in rows if x["model"] == m], m)
table(rows, "POOLED")

print(f"\nPer-feature (pooled): fired / errors / precision  (base {sum(x['err'] for x in rows) / len(rows):.3f})")
for hook in ("pre_call", "pre_response"):
    hr = [x for x in rows if x["hook"] == hook]
    print(f" {hook}: {len(hr)} events, {sum(x['err'] for x in hr)} errors, base {sum(x['err'] for x in hr) / len(hr):.3f}")
    for k in risk.FEATURES[hook]:
        fired = [x for x in hr if x["f"][k] > 0]
        ne = sum(x["err"] for x in fired)
        print(f"   {k:20s} w={cfg['levels'][hook][k]}  {len(fired):4d} {ne:3d}  {ne / max(len(fired), 1):.3f}")

print("\nErrors and their risk / selection probability at b = 0.25:")
for x in rows:
    if x["err"]:
        p = policies.select_probability("adaptive", 0.25, x["risk"], cfg["thresholds"]["0.25"][x["hook"]])
        fired = {k: v for k, v in x["f"].items() if v}
        print(f"  {x['model'][:5]:5s} {x['cat']:17s} risk={x['risk']:.2f} p25={p:.2f} {x['id']} {x['tool'] or ''} {fired}")

print("\nTools called in new-dev events and their b-v1 tool prior:")
for t, n in collections.Counter(x["tool"] for x in rows if x["tool"]).most_common():
    print(f"  {t:35s} {n:4d} prior={cfg['tool_prior']['excess'].get(t, 'unseen')}")
