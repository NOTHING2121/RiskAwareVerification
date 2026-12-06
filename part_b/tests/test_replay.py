import sys
import unittest
from pathlib import Path

B = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(B), str(B / "scripts")]
import risk
from calibrate_history import calibrate, propagate
from policies import Policy
from replay import prepare, replay


class Replay(unittest.TestCase):
    def setUp(self):
        levels = {
            hook: {name: 0 for name in names} for hook, names in risk.FEATURES.items()
        }
        levels["pre_call"].update(time_gap=3, flagged_tool=2)
        levels["pre_response"]["after_risky"] = 2
        self.cfg = {
            "levels": levels,
            "tool_prior": {"excess": {}},
            "thresholds": {
                "0.25": {
                    hook: {"threshold": 0.0, "tie_probability": 0.25} for hook in levels
                }
            },
        }
        context = [{"role": "user", "content": "Which is my next reminder?"}]
        inputs = [
            (
                "pre_call",
                {
                    "tool_call": {
                        "name": "search_reminder",
                        "arguments": {"timestamp": 123},
                    }
                },
            ),
            ("pre_response", {"message": "I found one."}),
            ("pre_call", {"tool_call": {"name": "search_reminder", "arguments": {}}}),
        ]
        self.path = []
        for h, p in inputs:
            self.path.append(
                prepare(
                    dict(
                        hook=h,
                        proposed=p,
                        context=context,
                        trajectory="t",
                        scenario="s",
                        qwen={"error_flag": False, "raw": {"notes": []}},
                        kimi={"error_flag": True, "raw": {"notes": []}},
                    ),
                    [],
                    self.cfg,
                )
            )

    def test_verified_pass_clears_previous_call(self):
        def scores(arm):
            out = []
            replay(
                self.path,
                self.cfg,
                arm,
                0,
                0.25,
                on_step=lambda e, s, q, k, final: out.append(s),
            )
            return out

        self.assertEqual(scores("A"), [0.3, 0, 0])
        self.assertEqual(scores("C"), [0.3, 0.2, 0.2])
        self.assertEqual(scores("F"), [0.3, 0.2, 0.2])

    def test_unobserved_verdict_cannot_change_history(self):
        cuts = {h: {"threshold": 1.0, "tie_probability": 0} for h in risk.HOOKS}
        observed = []
        replay(
            self.path,
            self.cfg,
            "C",
            0,
            0.25,
            cuts,
            lambda e, s, q, k, final: observed.append((s, final)),
        )
        self.assertEqual(observed, [(0.3, None), (0.2, None), (0.0, None)])

    def test_exact_and_seeded_calibration(self):
        cuts, stats = calibrate([self.path], self.cfg, 0.25)
        for hook in risk.HOOKS:
            self.assertAlmostEqual(stats["exact_expected_rates"][hook], 0.25, places=7)
            self.assertLess(abs(stats["mean_rates_200_seeds"][hook] - 0.25), 0.09)

    def test_gate(self):
        gate = Policy("gate", 0)
        self.assertFalse(gate.select("pre_response", 0)["selected"])
        self.assertTrue(gate.select("pre_call", 1e-6)["selected"])
