"""Run ToolSandbox scenarios through the verification middleware with one policy and budget.

Every policy, including none, goes through VerifiedAgent, so they differ only in which
events are verified (sequential tool execution is the same for all).

Output (resumable: a scenario with events.jsonl is skipped):
  <out>/<policy>_<budget>[_nohist]/<scenario>/events.jsonl      one line per event
  <out>/<policy>_<budget>[_nohist]/<scenario>/summary.json      per-trajectory totals and task score
  <out>/<policy>_<budget>[_nohist]/<scenario>/trajectories/...  ToolSandbox's own output
  <out>/<policy>_<budget>[_nohist]/summary.json

Usage:
  export SAIL_API_KEY=...
  .venv/bin/python part_b/scripts/run_policy.py --policy adaptive --budget 0.25 --which dev -j 4
  .venv/bin/python part_b/scripts/run_policy.py --policy none --scenarios get_wifi
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys
import traceback
from pathlib import Path
from typing import Any

B = Path(__file__).resolve().parents[1]
ROOT = B.parent
sys.path.insert(0, str(B))

AGENT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1017"
USER_MODEL = "zai-org/GLM-5.3"  # same pair as part_a/data/baseline_dev


def run_dir(out: Path, policy: str, budget: float, no_history: bool) -> Path:
    shown = {"none": 0, "always": 1}.get(policy, budget)
    return out / f"{policy}_{shown}{'_nohist' if no_history else ''}"


def run_one(job: dict[str, Any]) -> dict[str, Any]:
    from agent import VerifiedAgent
    from controller import Controller
    from eventlog import EventLog
    from sail_roles import make_user
    from tool_sandbox.common.execution_context import RoleType
    from tool_sandbox.common.tool_discovery import ToolBackend
    from tool_sandbox.roles.execution_environment import ExecutionEnvironment
    from tool_sandbox.scenarios import named_scenarios

    name, folder = job["name"], Path(job["folder"]) / job["name"]
    folder.mkdir(parents=True, exist_ok=True)
    config = json.loads(Path(job["config"]).read_text())
    if config["version"] not in {"b-v2-candidate", "b-v2"}:
        raise ValueError("The online runner requires a v2 selector configuration")
    log = EventLog(folder)
    controller = Controller(name, job["policy"], job["budget"], config, log,
                            no_history=job["no_history"], agent_model=job["agent_model"])
    agent = VerifiedAgent(job["agent_model"], controller)
    roles = {RoleType.USER: make_user(job["user_model"]),
             RoleType.EXECUTION_ENVIRONMENT: ExecutionEnvironment(), RoleType.AGENT: agent}
    row: dict[str, Any] = {"name": name}
    try:
        scenario = named_scenarios(preferred_tool_backend=ToolBackend.DEFAULT)[name]
        result = scenario.play_and_evaluate(roles=roles, output_directory=folder, scenario_name=name)
        ev = result.evaluation_result
        row.update(similarity=ev.similarity, milestone_similarity=ev.milestone_similarity,
                   minefield_similarity=ev.minefield_similarity, turn_count=ev.turn_count, error=None)
        (folder / "tools.json").write_text(json.dumps(controller.tools, indent=1) + "\n")
        log.flush({**row, "policy": job["policy"], "budget": controller.budget, "no_history": job["no_history"],
                   "agent_calls": agent.agent_calls, "agent_model": job["agent_model"],
                   "user_model": job["user_model"], "config_version": config["version"],
                   "provenance": config.get("provenance"), "config_sha256": job["config_sha256"]})
        row.update({k: v for k, v in log.summary().items() if k in ("events", "verified", "flagged", "corrected")})
    except Exception as e:  # nothing is flushed, so the scenario is retried on the next run
        row.update(similarity=0, error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc())
    finally:
        for role in roles.values():
            role.teardown()
    print(json.dumps({k: v for k, v in row.items() if k != "traceback"}), flush=True)
    return row


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--policy", required=True, choices=["none", "always", "random", "adaptive", "gate"])
    p.add_argument("--budget", type=float, default=0.25, help="target verification rate (random, adaptive)")
    p.add_argument("--no_history", action="store_true", help="C5 ablation: zero the history features")
    sys.path.insert(0, str(ROOT / "part_a/scripts"))
    import manifest
    p.add_argument("--which", default="dev", choices=manifest.CHOICES)
    p.add_argument("--allow_test", action="store_true", help="Part C final runs after the committed freeze")
    p.add_argument("--scenarios", nargs="*", help="run only these (must be in the chosen split)")
    p.add_argument("--config", default=str(B / "config/risk_config.json"))
    p.add_argument("--agent_model", default=AGENT_MODEL)
    p.add_argument("--user_model", default=USER_MODEL)
    p.add_argument("-o", "--out", type=Path, default=B / "data/runs_dev")
    p.add_argument("-j", "--processes", type=int, default=4)
    a = p.parse_args()

    if a.which == "test" and a.allow_test:
        from freeze_checklist import committed_freeze
        committed_freeze()
        if Path(a.config).resolve() != (B / "config/risk_config.json").resolve() or a.out == B / "data/runs_dev":
            sys.exit("Part C final runs require the frozen default config and a separate output directory.")
    names = manifest.select(a.which, ROOT / "part_a/data/scenario_manifest.json", allow_test=a.allow_test)
    if a.scenarios:
        bad = set(a.scenarios) - set(names)
        if bad:
            sys.exit(f"not in {a.which} split: {sorted(bad)}")
        names = a.scenarios
    if not os.environ.get("SAIL_API_KEY"):
        sys.exit("SAIL_API_KEY is not set")
    folder = run_dir(a.out, a.policy, a.budget, a.no_history)
    import hashlib
    config_sha = hashlib.sha256(Path(a.config).read_bytes()).hexdigest()
    todo = []
    for name in names:
        if not (folder/name/"events.jsonl").exists():
            todo.append(name)
            continue
        recorded = json.loads((folder/name/"summary.json").read_text())
        if (recorded.get("config_sha256"), recorded["agent_model"], recorded["user_model"]) != (
                config_sha, a.agent_model, a.user_model):
            sys.exit(f"Existing run for {name} uses different inputs; choose a fresh output directory.")
    print(f"{folder.relative_to(ROOT) if folder.is_relative_to(ROOT) else folder}: "
          f"{len(names)} scenarios, {len(names) - len(todo)} already done, running {len(todo)}")
    jobs = [{"name": n, "folder": str(folder), "policy": a.policy, "budget": a.budget, "config": a.config,
             "no_history": a.no_history, "agent_model": a.agent_model, "user_model": a.user_model,
             "config_sha256": config_sha} for n in todo]
    if a.processes > 1 and len(jobs) > 1:
        with multiprocessing.get_context("spawn").Pool(min(a.processes, len(jobs))) as pool:
            rows = pool.map(run_one, jobs)
    else:
        rows = [run_one(j) for j in jobs]

    done = [json.loads((folder / n / "summary.json").read_text()) for n in names
            if (folder / n / "events.jsonl").exists()]
    events = sum(r["events"] for r in done)
    verified = sum(r["verified"] for r in done)
    total = {"policy": a.policy, "target_rate": {"none": 0, "always": 1}.get(a.policy, a.budget),
             "scenarios": len(done), "events": events, "verified": verified,
             "verification_rate": round(verified / events, 4) if events else 0.0,
             "flagged": sum(r["flagged"] for r in done), "corrected": sum(r["corrected"] for r in done),
             "mean_similarity": round(sum(r["similarity"] for r in done) / max(1, len(done)), 4),
             "failed": [{k: r[k] for k in ("name", "error")} for r in rows if r.get("error")], "runs": done}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_text(json.dumps(total, indent=1) + "\n")
    print(json.dumps({k: v for k, v in total.items() if k != "runs"}))
    if total["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
