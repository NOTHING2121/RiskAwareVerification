"""Label statistics and Qwen diagnostic evaluation on test (no API calls).

    python part_c/scripts/test_analysis.py

1. Label statistics over the three none repeats: error rate per input and per event,
   categories, hooks, scenario families, and the 87 / 58 cohorts.
2. Diagnostic evaluation: every event that Qwen judged in an online run (always, random,
   adaptive) whose exact input (input hash) also occurs in a labeled none trajectory.
   Same input -> same label, so these verdicts can be scored. Each distinct input counts
   once; repeated verdicts on the same input are checked for consistency.

Uses part_c/labeling/reviewed_labels.jsonl when it exists, otherwise draft + Part C review
(output is then marked PRELIMINARY). Writes part_c/results/test_analysis.{json,md}.
"""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from labeling_common import C, current_labels, read_jsonl

OUT = C / "results"
SUFFIX = re.compile(r"(_alt|_implicit|_multiple_user_turn|_insufficient_information|_low_battery_mode|"
                    r"_wifi_off|_cellular_off|_no_search_contacts|_no_remove_contact)+$")


def family(scenario):
    return SUFFIX.sub("", scenario)


def pct(a, b):
    return f"{a}/{b} = {a / b:.3f}" if b else f"{a}/0"


def label_stats(labels, events, cohorts):
    res = {}
    for cname, names in cohorts.items():
        inp = {h: l for h, l in labels.items() if l["scenario"] in names}
        evs = [e for e in events if e["scenario"] in names]
        err_inp = [l for l in inp.values() if l["has_error"]]
        err_ev = [e for e in evs if labels[e["input_hash"]]["has_error"]]
        fam = defaultdict(lambda: [0, 0])
        for l in inp.values():
            fam[family(l["scenario"])][1] += 1
            fam[family(l["scenario"])][0] += l["has_error"]
        res[cname] = dict(
            inputs=len(inp), input_errors=len(err_inp), events=len(evs), event_errors=len(err_ev),
            borderline_inputs=sum(l["borderline"] for l in inp.values()),
            error_scenarios=len({l["scenario"] for l in err_inp}),
            by_category=Counter(l["category"] for l in err_inp),
            by_hook={h: [sum(l["has_error"] for l in inp.values() if l["hook"] == h),
                         sum(l["hook"] == h for l in inp.values())] for h in ("pre_call", "pre_response")},
            by_run={r: [sum(labels[e["input_hash"]]["has_error"] for e in evs if e["run"] == r),
                        sum(e["run"] == r for e in evs)] for r in ("1", "2", "3")},
            families=sorted(([f, v[0], v[1]] for f, v in fam.items() if v[0]), key=lambda x: -x[1]),
        )
    return res


def diag_eval(labels, cohorts):
    verdicts = defaultdict(list)
    for path in sorted(C.glob("data/rep*/*/*/events.jsonl")):
        if path.parent.parent.name.startswith("none"):
            continue
        for e in read_jsonl(path):
            d = e.get("diagnosis")
            if d is not None and e["input_hash"] in labels:
                verdicts[e["input_hash"]].append((d["error_flag"], d.get("category"), path.parent.parent.name))
    inconsistent = sum(len({v[:2] for v in vs}) > 1 for vs in verdicts.values())
    res = dict(inconsistent_inputs=inconsistent)
    for cname, names in cohorts.items():
        rows = []
        for h, vs in verdicts.items():
            l = labels[h]
            if l["scenario"] in names:
                flag, cat, _ = vs[0]
                rows.append((l, flag, cat))
        clear = [r for r in rows if not r[0]["borderline"]]
        tp = [r for r in clear if r[0]["has_error"] and r[1]]
        fn = [r for r in clear if r[0]["has_error"] and not r[1]]
        fp = [r for r in clear if not r[0]["has_error"] and r[1]]
        tn = [r for r in clear if not r[0]["has_error"] and not r[1]]
        by_cat = {}
        for cat in ("PREMATURE_CALL", "WRONG_TOOL", "ARG_ERROR", "UNSUPPORTED_CLAIM"):
            pos = [r for r in clear if r[0]["has_error"] and r[0]["category"] == cat]
            if pos:
                by_cat[cat] = dict(caught=sum(r[1] for r in pos), errors=len(pos),
                                   scenarios=len({r[0]["scenario"] for r in pos}))
        border = [r for r in rows if r[0]["borderline"]]
        res[cname] = dict(
            judged_inputs=len(rows), borderline_excluded=len(border),
            borderline_flagged=sum(r[1] for r in border),
            tp=len(tp), fn=len(fn), fp=len(fp), tn=len(tn),
            recall=len(tp) / (len(tp) + len(fn)) if tp or fn else None,
            precision=len(tp) / (len(tp) + len(fp)) if tp or fp else None,
            false_positive_rate=len(fp) / (len(fp) + len(tn)) if fp or tn else None,
            category_correct_among_tp=sum(r[2] == r[0]["category"] for r in tp),
            error_scenarios=len({r[0]["scenario"] for r in tp + fn}),
            fp_scenarios=len({r[0]["scenario"] for r in fp}),
            by_category=by_cat,
            fp_by_hook=Counter(r[0]["hook"] for r in fp),
        )
    return res


def render(stats, diag, prelim):
    tag = " (PRELIMINARY: draft + Part C review; Part A review pending)" if prelim else ""
    L = [f"# Part C test analysis{tag}", ""]
    if not prelim:
        L += ["This report uses the [final reviewed labels](../labeling/reviewed_labels.jsonl) "
              "for the three No Verification repeats. Label totals include borderline cases.",
              "",
              "Under rule A, using a tool that cannot deliver the requested result counts as "
              "`WRONG_TOOL` with no borderline flag, unless the user explicitly requested the lookup itself. "
              "Under days-v1, the weather tool takes a day offset (today = 0, tomorrow = 1). "
              "An off-by-one call is a borderline `ARG_ERROR`; a reply that attributes the resulting forecast "
              "to the requested day without qualification is a borderline `UNSUPPORTED_CLAIM`. "
              "[Labeling rules](../../docs/error_taxonomy_v0.2.md) · "
              "[Weather examples and affected inputs](../../docs/finding_missing_current_time.md)",
              ""]
    L += ["## 1. Labels on the No Verification runs", ""]
    for cname, s in stats.items():
        L += [f"### {cname.replace('_', ' ')} scenarios", "",
              f"- Distinct inputs with an error: {pct(s['input_errors'], s['inputs'])}; "
              f"events: {pct(s['event_errors'], s['events'])}; borderline inputs: {s['borderline_inputs']}",
              f"- Error scenarios: {s['error_scenarios']}",
              f"- By category: " + ", ".join(f"{k} {v}" for k, v in s["by_category"].most_common()),
              f"- By hook (errors/inputs): " + ", ".join(f"{h} {v[0]}/{v[1]}" for h, v in s["by_hook"].items()),
              f"- By repeat (error events/events): " + ", ".join(f"rep{r} {v[0]}/{v[1]}" for r, v in s["by_run"].items()),
              "", "| scenario family | error inputs | inputs |", "| --- | --- | --- |"]
        L += [f"| {f} | {e} | {n} |" for f, e, n in s["families"]] + [""]
    L += ["## 2. Qwen q1-lora-v1 on test inputs it actually judged online", "",
          "Only exact matches to labeled No Verification inputs enter this evaluation. "
          "Each input counts once, using its first diagnosis in sorted run-path order and then event order. "
          "Precision, recall and false-positive rates exclude borderline inputs. "
          f"Inputs with inconsistent repeated verdicts: {diag['inconsistent_inputs']}.", ""]
    for cname in stats:
        d = diag[cname]
        L += [f"### {cname.replace('_', ' ')} scenarios", "",
              f"- Matched inputs: {d['judged_inputs']} total, {d['judged_inputs'] - d['borderline_excluded']} scored, "
              f"{d['borderline_excluded']} borderline excluded ({d['borderline_flagged']} flagged)",
              f"- Errors caught (recall): {pct(d['tp'], d['tp'] + d['fn'])} from {d['error_scenarios']} scenarios",
              f"- False positives: {pct(d['fp'], d['fp'] + d['tn'])} of correct inputs, from {d['fp_scenarios']} scenarios "
              f"({', '.join(f'{k} {v}' for k, v in d['fp_by_hook'].items())})",
              f"- Precision: {pct(d['tp'], d['tp'] + d['fp'])}; category right among caught: {d['category_correct_among_tp']}/{d['tp']}",
              "- Recall by category: " + ", ".join(f"{k} {v['caught']}/{v['errors']} ({v['scenarios']} scen.)"
                                                  for k, v in d["by_category"].items()), ""]
    return "\n".join(L) + "\n"


def main():
    labels, prelim = current_labels()
    events = read_jsonl(C / "labeling/blind_events.jsonl")
    roster = json.loads((C / "roster.json").read_text())
    cohorts = {"all_87": set(roster["scenarios"]),
               "unseen_58": set(roster["scenarios"]) - set(roster["old_dev_overlap"])}
    stats = label_stats(labels, events, cohorts)
    diag = diag_eval(labels, cohorts)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "test_analysis.json").write_text(json.dumps(dict(preliminary=prelim, labels=stats, diagnostic=diag),
                                                        indent=1, default=dict) + "\n")
    md = render(stats, diag, prelim)
    (OUT / "test_analysis.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
