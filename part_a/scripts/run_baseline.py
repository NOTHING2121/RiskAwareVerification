"""Run the No Verification baseline (Research Plan A1 / C1) on ToolSandbox scenarios.

Main agent and user simulator are API models (see sail_roles.py). No verification
of any kind is applied — this is the plain agent whose natural errors A1 labels.

Output layout (same as run_scripted.py, so make_events.py works unchanged):
  <out>/<scenario>/trajectories/<scenario>/conversation.json
  <out>/summary.json
Scenarios that already have a conversation.json are skipped (resume after crashes).

Usage:
  export SAIL_API_KEY=...   (and OPENAI_API_KEY if the user model is gpt-*)
  .venv/bin/python part_a/scripts/run_baseline.py \
      --which dev -o part_a/data/baseline -j 4

Scenarios come from the shared manifest (part_a/data/scenario_manifest.json, see
manifest.py). --which: train | heldout_dev | dev (= both); test is refused unless
--allow_test is given (Part C's final runs only).
Default models are the project configuration: DeepSeek agent, GLM-5.3 user simulator.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import sys
import traceback
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

import manifest  # noqa: E402


def run_one(job: dict[str, Any]) -> dict[str, Any]:
    from sail_roles import make_agent, make_user
    from tool_sandbox.common.execution_context import RoleType
    from tool_sandbox.common.tool_discovery import ToolBackend
    from tool_sandbox.roles.execution_environment import ExecutionEnvironment
    from tool_sandbox.scenarios import named_scenarios

    name = job["name"]
    out_dir = Path(job["out"]) / name
    out_dir.mkdir(parents=True, exist_ok=True)
    scenario = named_scenarios(preferred_tool_backend=ToolBackend.DEFAULT)[name]
    roles = {
        RoleType.USER: make_user(job["user_model"]),
        RoleType.EXECUTION_ENVIRONMENT: ExecutionEnvironment(),
        RoleType.AGENT: make_agent(job["agent_model"]),
    }
    try:
        result = scenario.play_and_evaluate(roles=roles, output_directory=out_dir, scenario_name=name)
        ev = result.evaluation_result
        row = {
            "name": name,
            "similarity": ev.similarity,
            "milestone_similarity": ev.milestone_similarity,
            "minefield_similarity": ev.minefield_similarity,
            "turn_count": ev.turn_count,
            "error": None,
        }
    except Exception as e:
        row = {"name": name, "similarity": 0, "error": f"{type(e).__name__}: {e}",
               "traceback": traceback.format_exc()}
    finally:
        for role in roles.values():
            role.teardown()
    print(json.dumps({k: v for k, v in row.items() if k != "traceback"}), flush=True)
    return row


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", default=manifest.DEFAULT_MANIFEST)
    p.add_argument("--which", default="dev", choices=manifest.CHOICES)
    p.add_argument("--allow_test", action="store_true", help="only for Part C's final test runs")
    p.add_argument("--scenarios", nargs="*", help="run only these (must be in the chosen split)")
    p.add_argument("--agent_model", default="deepseek-ai/DeepSeek-V4.1-Flash-1017")
    p.add_argument("--user_model", default="zai-org/GLM-5.3")
    p.add_argument("-o", "--out", default="part_a/data/baseline")
    p.add_argument("-j", "--processes", type=int, default=4)
    args = p.parse_args()

    names = manifest.select(args.which, args.manifest, allow_test=args.allow_test)
    if args.scenarios:
        bad = set(args.scenarios) - set(names)
        if bad:
            sys.exit(f"not in {args.which} split: {sorted(bad)}")
        names = args.scenarios
    out = Path(args.out)
    summary_path = out / "summary.json"
    old_meta = json.loads(summary_path.read_text())["meta"] if summary_path.exists() else {}
    if old_meta and (old_meta.get("agent_model"), old_meta.get("user_model")) != (args.agent_model, args.user_model):
        sys.exit(f"{summary_path} was produced with {old_meta}; use another --out for a different model config")
    todo = [n for n in names if not list((out / n).rglob("conversation.json"))]
    print(f"{len(names)} scenarios in {args.which}, {len(names) - len(todo)} already done, running {len(todo)}")

    jobs = [{"name": n, "out": str(out), "agent_model": args.agent_model,
             "user_model": args.user_model} for n in todo]
    if args.processes > 1 and len(jobs) > 1:
        with multiprocessing.get_context("spawn").Pool(min(args.processes, len(jobs))) as pool:
            rows = pool.map(run_one, jobs)
    else:
        rows = [run_one(j) for j in jobs]

    old = json.loads(summary_path.read_text())["runs"] if summary_path.exists() else []
    runs = list(({r["name"]: r for r in old} | {r["name"]: r for r in rows}).values())
    meta = {"agent_model": args.agent_model, "user_model": args.user_model,
            "manifest": args.manifest, "seed": manifest.load(args.manifest)["seed"]}
    summary_path.write_text(json.dumps({"meta": meta, "runs": runs}, indent=1))
    ok = [r for r in runs if not r.get("error")]
    print(f"done: {len(ok)}/{len(runs)} without exceptions, "
          f"mean similarity {sum(r['similarity'] for r in runs) / max(1, len(runs)):.3f}")


if __name__ == "__main__":
    main()
