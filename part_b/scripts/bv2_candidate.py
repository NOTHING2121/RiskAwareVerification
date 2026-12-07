"""Direction check for the b-v2 edits M1 to M6 (plan section 5.3) on the new-split dev events.

For every variant, tau and q are re-calibrated per hook on the same pooled events, so variants are
compared at equal expected verification rate. In-sample: the edits were designed after looking at
these 24 errors. Use for design direction only, never as a reported result.
Pure selection analysis: no diagnostic, no API.

Usage (from the repository root):
    python3 part_b/scripts/bv2_candidate.py [--config part_b/legacy_v1/risk_config.json]

Expected POOLED rows (errors caught at 10% / 25% / 50%):
    b-v1 features and weights          10.0 / 16.3 / 19.6
    M1-M5                              11.0 / 19.7 / 21.8
    M1-M6, said_cannot level 1         14.6 / 20.0 / 21.8   <- b-v2 candidate
    M1-M6, said_cannot level 0         15.4 / 20.0 / 21.8
"""
from __future__ import annotations

import argparse
import copy
import re
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import MODELS, load_events, setup, tool_schemas

ap = argparse.ArgumentParser()
ap.add_argument("--config", type=Path, default=None, help="default: part_b/legacy_v1/risk_config.json (b-v1)")
args = ap.parse_args()
risk, tier0, policies, cfg = setup(args.config)
from tier0 import View, error_type  # noqa: E402  (importable only after setup)

SCH = tool_schemas()
REL_MSG = re.compile(r"\b(upcoming|next|soonest|latest|overdue|today|tonight|tomorrow|yesterday|right now|currently)\b", re.I)


def clock_known(view):
    return any(risk.CURRENT_TIME_TOOL_RE.search(t) and not error_type(c) for _, t, _, c in view.outputs)


def edited(e, tools, f, prev):
    """b-v1 features plus edits M1, M3, M4. prev = edited features of the previous pre_call in this trajectory."""
    view, g = View(e["context"]), dict(f)
    rel = bool(risk.RELATIVE_TIME_RE.search(view.user_text())) and not clock_known(view)
    if e["hook"] == "pre_call":
        call = e["proposed"]["tool_call"]
        args_ = call.get("arguments") or {}
        sch = next((t.get("function", t) for t in tools if t.get("function", t).get("name") == call["name"]), {})
        props = (sch.get("parameters") or {}).get("properties") or {}
        # M1: the tool takes time parameters, the request is relative, there is no clock value, none was passed
        if rel and any(risk.TIME_ARG_RE.search(k) for k in props) and not any(risk.TIME_ARG_RE.search(k) for k in args_):
            g["time_gap"] = 1.0
        g["after_risky"] = 0.0
    else:
        msg = e["proposed"]["message"]
        concedes = bool(tier0.CONCEDE_RE.search(msg))
        # M3: relative-time wording in the message itself
        if rel and REL_MSG.search(msg) and not concedes:
            g["time_gap"] = 1.0
        # M4: the message follows a pre_call that looked risky and was not verified (offline: nothing is verified)
        g["after_risky"] = float(bool(prev) and not concedes and bool(
            prev.get("time_gap") or prev.get("ambiguous") or prev.get("provenance", 0) >= 0.5))
    return g


rows = []
for model in MODELS:
    events, errors = load_events(model)
    prev = {}
    for e in events:
        tools = SCH.get(e["scenario"]) or []
        f = risk.features(e["hook"], e["proposed"], e["context"], tools, tool_prior=cfg["tool_prior"]["excess"])
        g = edited(e, tools, f, prev.get(e["scenario"]))
        if e["hook"] == "pre_call":
            prev[e["scenario"]] = g
        rows.append(dict(model=model, id=e["event_id"], hook=e["hook"], f=f, g=g, err=int(e["event_id"] in errors)))

V1 = cfg["levels"]
M15 = copy.deepcopy(V1)
M15["pre_call"].update(time_gap=3, tool_prior=1, after_risky=0)   # M2, M5
M15["pre_response"].update(time_gap=3, after_risky=2)             # M4


def with_levels(base, **pre_call):
    out = copy.deepcopy(base)
    out["pre_call"].update(pre_call)
    return out


V1_noprior = with_levels(V1, tool_prior=0)
M16_1 = with_levels(M15, said_cannot=1)   # M6, conservative
M16_0 = with_levels(M15, said_cannot=0)   # M6, feature off on pre_call
VARIANTS = {
    "b-v1 features and weights": ("f", V1),
    "b-v1 without tool prior": ("f", V1_noprior),
    "M1-M5": ("g", M15),
    "M1-M6, said_cannot 1 (candidate)": ("g", M16_1),
    "M1-M6, said_cannot 0": ("g", M16_0),
    "M1-M6, said_cannot 1, no tool prior": ("g", with_levels(M16_1, tool_prior=0)),
}
CANDIDATE = M16_1


def sc(hook, feats, levels):
    return round(min(1.0, sum(levels[hook].get(k, 0) * 0.1 * v for k, v in feats.items())), 6)


def evaluate(sub, key, levels, budgets=(0.10, 0.25, 0.50)):
    out = []
    for b in budgets:
        ver = got = 0.0
        for hook in ("pre_call", "pre_response"):
            cut = policies.calibrate(sorted(sc(hook, x[key], levels) for x in rows if x["hook"] == hook), b)
            for x in sub:
                if x["hook"] == hook:
                    p = policies.select_probability("adaptive", b, sc(hook, x[key], levels), cut)
                    ver += p
                    got += p * x["err"]
        out.append((ver / len(sub), got))
    return out


for name, sub in [("POOLED", rows)] + [(m, [x for x in rows if x["model"] == m]) for m in MODELS]:
    print(f"\n{name}: {len(sub)} events, {sum(x['err'] for x in sub)} errors   "
          f"(verification rate / errors caught at 10%, 25%, 50%)")
    for v, (key, lv) in VARIANTS.items():
        print(f"  {v:38s}" + "".join(f"  {r:.2f} / {g:4.1f}" for r, g in evaluate(sub, key, lv)))

print("\nFeature change (pooled): fired / errors")
for hook, k in (("pre_call", "time_gap"), ("pre_response", "time_gap"), ("pre_response", "after_risky")):
    hr = [x for x in rows if x["hook"] == hook]
    a = [x for x in hr if x["f"].get(k, 0) > 0]
    b = [x for x in hr if x["g"].get(k, 0) > 0]
    print(f"  {hook:12s} {k:12s} b-v1 {len(a):3d}/{sum(x['err'] for x in a):2d}   edited {len(b):3d}/{sum(x['err'] for x in b):2d}")

print("\nErrors with zero score under the b-v2 candidate (M1-M6, said_cannot 1):")
for x in rows:
    if x["err"] and sc(x["hook"], x["g"], CANDIDATE) == 0:
        print("  ", x["model"], x["id"])
