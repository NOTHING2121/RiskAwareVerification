"""Validate the deferred Part C handoff on synthetic none logs."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

B = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(B), str(B / "scripts")]
from controller import input_hash
from test_selection import evaluate
import risk


class BlindLabels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run = Path(tmp.name)
        self.labels = []
        self.names = {"seen", "unseen"}
        self.cfg = {
            "version": "b-v2",
            "thresholds": {
                str(b): {h: {"threshold": 0, "tie_probability": b} for h in risk.HOOKS}
                for b in (0.1, 0.25, 0.5)
            },
            "levels": risk.INITIAL_LEVELS,
            "tool_prior": {"excess": {}},
        }
        for name in self.names:
            folder = self.run / name
            folder.mkdir()
            ctx = [{"role": "user", "content": "Which item?"}]
            proposed = {"message": "Which item do you mean?"}
            h = "pre_response"
            key = input_hash(name, h, ctx, proposed)
            row = dict(
                step=1,
                scenario=name,
                event_id=name + "#1",
                hook=h,
                context=ctx,
                proposed=proposed,
                input_hash=key,
                selected=False,
                diagnosis=None,
            )
            (folder / "summary.json").write_text(
                json.dumps(
                    dict(policy="none", events=1, error=None, config_version="b-v2")
                )
            )
            (folder / "events.jsonl").write_text(json.dumps(row) + "\n")
            (folder / "tools.json").write_text("[]")
            self.labels.append(
                dict(
                    run="1",
                    scenario=name,
                    event_id=row["event_id"],
                    input_hash=key,
                    has_error=name == "seen",
                    borderline=False,
                    reviewed=True,
                    random_audit=name == "unseen",
                    initial_has_error=name == "seen",
                )
            )

    def evaluate(self, labels):
        return evaluate({"1": self.run}, self.names, {"seen"}, labels, self.cfg)

    def test_complete_coverage_and_audit(self):
        out = self.evaluate(self.labels)
        self.assertEqual(out["label_coverage"], 1)
        self.assertEqual(out["audited_initial_correct"], 1)
        self.assertEqual(out["results"]["unseen_58"]["0.25"]["adaptive"]["errors"], 0)

    def test_partial_or_mismatched_labels(self):
        with self.assertRaises(ValueError):
            self.evaluate(self.labels[:1])
        with self.assertRaises(ValueError):
            self.evaluate([dict(r, input_hash="stale") for r in self.labels])

    def test_unreviewed_errors_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate([dict(r, reviewed=False) for r in self.labels])
