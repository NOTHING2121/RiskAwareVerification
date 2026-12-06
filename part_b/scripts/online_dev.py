"""Run T6 then T7 after T5 finishes. Existing verdicts and completed episodes resume in place."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

B = Path(__file__).resolve().parents[1]
ROOT = B.parent


def main():
    if not os.environ.get("RAPID_API_KEY"):
        raise SystemExit("RAPID_API_KEY is required for the full dev run")
    if json.loads((B / "results/T2.json").read_text())["C5"] != "pass":
        raise SystemExit("The C5 gate did not pass")
    for stage, expected in (("dev", 610), ("probe", 461)):
        data = B / f"results/qwen/{stage}.jsonl"
        while not data.exists():
            time.sleep(5)
        if len(data.read_text().splitlines()) != expected:
            raise ValueError(f"Incomplete T5 {stage}")
    py = [sys.executable, "-B"]
    subprocess.run(
        py + [str(B / "scripts/offline_verdicts.py"), "kimi"], cwd=ROOT, check=True
    )
    for policy in ("none", "always"):
        subprocess.run(
            py
            + [
                str(B / "scripts/run_policy.py"),
                "--policy",
                policy,
                "--config",
                str(B / "config/risk_candidate.json"),
                "-o",
                str(B / "data/t7"),
                "-j",
                "4",
            ],
            cwd=ROOT,
            check=True,
        )


if __name__ == "__main__":
    main()
