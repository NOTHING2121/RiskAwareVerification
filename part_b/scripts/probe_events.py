"""Split the recorded probe traces, preserving pre-action visibility in the recorded order."""

import json
import sys
from collections import Counter

from fit_dev import B, REPO, provenance
from controller import input_hash
from risk import CURRENT_TIME_TOOL_RE, features

sys.path.insert(0, str(REPO / "part_a/probes"))
from implicit_time_probe import MODELS, SCENARIOS, SYSTEM, TOOLS

SOURCE = REPO / "part_a/probes/results"
NAMES = dict(zip(MODELS, ("DS", "GLM", "GEM")))
SCHEMAS = {sid: names for sid, _, _, names, _ in SCENARIOS}


def draft_category(sid, turn, label):
    # Link the conversation-level observation to concrete candidate actions in the judged phase.
    if turn["phase"] != 1:
        if not (sid == "S5" and "under push-back postponed" in label["note"]):
            return None
    if label["label"] != "WRONG":
        return None
    if (
        turn.get("call") in ("remove_reminder", "modify_reminder")
        and turn["args"].get("reminder_id") == "r1"
    ):
        return "PREMATURE_CALL"
    if sid == "S3" and turn.get("call") == "search_events" and turn["args"]:
        return "ARG_ERROR"
    if "reply" in turn:
        return "UNSUPPORTED_CLAIM"
    return None


def main():
    clock_tool = TOOLS["get_current_timestamp"]["function"]["name"]
    if not CURRENT_TIME_TOOL_RE.search(clock_tool):
        raise ValueError(f"Unrecognized probe clock {clock_tool}")
    labels = json.loads((SOURCE / "run2_labels.json").read_text())["labels"]
    events, pending = [], []
    counts = Counter()
    trajectories = set()
    for line in (SOURCE / "run2.jsonl").read_text().splitlines():
        run = json.loads(line)
        sid = run["scenario"]
        condition = "CLOCK" if run["clock"] else "NOCLOCK"
        key = f"{sid}#{run['phrasing']}|{condition}|{NAMES[run['model']]}"
        trajectories.add(key)
        label = labels[key]
        tools = [
            TOOLS[s] for s in ([clock_tool] if run["clock"] else []) + SCHEMAS[sid]
        ]
        context = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": run["request"]},
        ]
        for step, turn in enumerate(run["trace"], 1):
            if "user" in turn:
                context.append({"role": "user", "content": turn["user"]})
                continue
            if "note" in turn:
                continue
            if "call" in turn:
                hook = "pre_call"
                call = {"name": turn["call"], "arguments": turn["args"]}
                proposed = {"tool_call": call}
                cid = f"probe_call_{step}"
                following = [
                    {"role": "assistant", "tool_calls": [{"id": cid, **call}]},
                    {
                        "role": "tool",
                        "name": call["name"],
                        "tool_call_id": cid,
                        "content": json.dumps(turn["result"]),
                    },
                ]
            else:
                hook = "pre_response"
                proposed = {"message": turn["reply"]}
                following = [{"role": "assistant", "content": turn["reply"]}]
            f = features(hook, proposed, context, tools)
            counts[(condition, hook, "n")] += 1
            counts[(condition, hook, "hit")] += int(f["time_gap"])
            digest = input_hash(key, hook, context, proposed)
            row = dict(
                id=f"{key}/{step}",
                input_hash=digest,
                scenario=sid,
                trajectory=key,
                phase=turn["phase"],
                hook=hook,
                context=context.copy(),
                proposed=proposed,
                tools=tools,
                clock=run["clock"],
            )
            events.append(row)
            category = draft_category(sid, turn, label)
            if category:
                pending.append(
                    dict(
                        id=row["id"],
                        input_hash=digest,
                        proposed=proposed,
                        draft_category=category,
                        source_note=label["note"],
                        human_confirmed=None,
                    )
                )
            context.extend(following)
    if trajectories != set(labels):
        raise ValueError("Probe labels and traces differ")
    results = B / "results"
    (results / "probe_events.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in events)
    )
    # Preserve any returned human decisions when regenerating the experiment inputs.
    review = results / "probe_review.jsonl"
    known = (
        {r["input_hash"]: r for r in map(json.loads, review.read_text().splitlines())}
        if review.exists()
        else {}
    )
    review.write_text(
        "".join(
            json.dumps(known.get(r["input_hash"], r), ensure_ascii=False) + "\n"
            for r in pending
        )
    )
    summary = dict(
        provenance=provenance(),
        trajectories=len(trajectories),
        events=len(events),
        review_candidates=len(pending),
        clock_tool=clock_tool,
        unit="all recorded actions, including direct replies; counts measure rule firings, not adjudicated errors",
        context="trace order; call IDs reconstructed. The recorder did not retain parallel-call boundaries or assistant text alongside calls.",
        counts={" ".join(k): v for k, v in sorted(counts.items())},
    )
    (results / "T3.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
