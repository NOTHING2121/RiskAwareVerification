"""Scenario selection from the shared project manifest (Research Plan A1 / C2).

part_a/data/scenario_manifest.json is shared by Parts A, B and C: 129 base
ToolSandbox scenarios in 29 template groups, seed 11768.
  project_split: dev (42) | test (87)
  part_a_split : train (28) | heldout_dev (14) | "" (test scenarios)

Selections:
  train / heldout_dev  -> that Part A split
  dev                  -> the whole development pool (train + heldout_dev)
  test                 -> Part C's locked test set; refused unless allow_test=True
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT_MANIFEST = "part_a/data/scenario_manifest.json"
CHOICES = ["train", "heldout_dev", "dev", "test"]


def load(path: str | Path = DEFAULT_MANIFEST) -> dict:
    return json.loads(Path(path).read_text())


def select(which: str, path: str | Path = DEFAULT_MANIFEST, allow_test: bool = False) -> list[str]:
    if which not in CHOICES:
        raise ValueError(f"unknown selection {which!r}; choose from {CHOICES}")
    if which == "test" and not allow_test:
        raise SystemExit("test scenarios are locked for Part C's final runs; pass --allow_test only for those runs")
    rows = load(path)["scenarios"]
    if which in ("dev", "test"):
        return [r["scenario_id"] for r in rows if r["project_split"] == which]
    return [r["scenario_id"] for r in rows if r["part_a_split"] == which]


def split_of(scenario_id: str, path: str | Path = DEFAULT_MANIFEST) -> tuple[str, str]:
    """(project_split, part_a_split) for one scenario."""
    for r in load(path)["scenarios"]:
        if r["scenario_id"] == scenario_id:
            return r["project_split"], r["part_a_split"]
    raise KeyError(scenario_id)
