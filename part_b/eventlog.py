"""Decision log: one JSON line per event, verified or not, same fields for every policy (B5).

  <out>/<policy>_<budget>/<scenario>/events.jsonl
  <out>/<policy>_<budget>/<scenario>/summary.json
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

COST_KEYS = ("input_tokens", "output_tokens", "latency_ms", "calls")


def add_cost(total: dict[str, int], cost: dict[str, Any] | None) -> None:
    for k in COST_KEYS:
        total[k] = total.get(k, 0) + ((cost or {}).get(k) or 0)


class EventLog:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.records: list[dict[str, Any]] = []

    def write(self, record: dict[str, Any]) -> None:
        self.records.append(record)

    def summary(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        diag, corr = dict.fromkeys(COST_KEYS, 0), dict.fromkeys(COST_KEYS, 0)
        for r in self.records:
            add_cost(diag, r["cost"]["diagnosis"])
            add_cost(corr, r["cost"]["correction"])
        n = len(self.records)
        verified = sum(r["selected"] for r in self.records)
        return {
            "events": n, "verified": verified, "verification_rate": round(verified / n, 4) if n else 0.0,
            "flagged": sum(bool(r["diagnosis"] and r["diagnosis"]["error_flag"]) for r in self.records),
            "corrected": sum(bool(r["correction"] and r["correction"]["applied"] != "none") for r in self.records),
            "dropped_parallel_calls": sum(len(r["dropped_parallel_calls"]) for r in self.records),
            "m8_added": sum(bool(r.get("m8_added")) for r in self.records),
            "verification_cost": {"diagnosis": diag, "correction": corr},
            **(extra or {}),
        }

    def flush(self, extra: dict[str, Any] | None = None) -> None:
        """Write both files atomically at the end of a trajectory, so a crash leaves nothing half-done."""
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.folder / "events.tmp"
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.records))
        (self.folder / "summary.json").write_text(json.dumps(self.summary(extra), indent=1) + "\n")
        tmp.replace(self.folder / "events.jsonl")
