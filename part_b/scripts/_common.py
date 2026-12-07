"""Shared loading code for the two Part B check scripts (bv1_on_new_dev.py, bv2_candidate.py).

Only rule code from part_b is used; no model or API is called. part_b/tier0.py imports
part_a/diagnostic.py for two helper functions, and diagnostic.py imports openai, httpx and
tenacity at module level. When those packages are missing, empty stand-ins are installed
so the import succeeds; nothing in them is ever called by these scripts.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LEGACY_CONFIG = REPO / "part_b" / "legacy_v1" / "risk_config.json"
MODELS = ("DeepSeek", "GLM-5.3-Flash", "gemma-4-31B-it")


class _StubModule(types.ModuleType):
    def __getattr__(self, name):
        if name[:1].isupper():
            return type(name, (Exception,), {})
        return lambda *a, **k: (lambda f: f)


def _ensure_imports() -> None:
    for name in ("httpx", "openai", "tenacity"):
        try:
            __import__(name)
        except ImportError:
            sys.modules[name] = _StubModule(name)
            print(f"[note] package '{name}' not installed; using an empty stand-in (no API is called)")
    sys.path.insert(0, str(REPO / "part_b"))
    sys.path.insert(0, str(REPO / "part_a"))


def setup(config_path: Path | None = None):
    """Import part_b's risk, tier0, policies and load the b-v1 config used as the reference."""
    _ensure_imports()
    import policies
    from legacy_v1 import risk
    import tier0
    cfg = json.loads(Path(config_path or LEGACY_CONFIG).read_text())
    return risk, tier0, policies, cfg


def load_json(rel: str):
    return json.loads((REPO / rel).read_text())


def load_events(model: str):
    """New-split dev events and the set of labeled error event ids for one main agent."""
    if model == "DeepSeek":
        lines = (REPO / "part_a/data/baseline_events_unlabeled.jsonl").read_text().splitlines()
        labels = {}
        for f in ("train_labels", "heldout_dev_labels"):
            labels.update(load_json(f"part_a/labels/{f}.json")["labels"])
        errors = {k: v for k, v in labels.items() if v["has_error"]}
    else:
        lines = (REPO / f"part_a/data/baseline_xmodel/{model}/events_unlabeled.jsonl").read_text().splitlines()
        errors = load_json(f"part_a/data/baseline_xmodel/{model}/error_labels.json")["errors"]
    return [json.loads(x) for x in lines if x.strip()], errors


def tool_schemas():
    return load_json("part_a/data/tool_schemas_dev.json")
