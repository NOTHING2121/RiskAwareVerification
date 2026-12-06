import sys
import unittest
from pathlib import Path

from test_step1 import call, turns
import adapters
import policies
import risk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from fit_dev import dataset, fit

SCHEMA = [
    {
        "function": {
            "name": "search_reminder",
            "parameters": {"properties": {"min_timestamp": {}}},
        }
    }
]
CTX = turns(("u", "Remove the upcoming reminder."))


class Changes(unittest.TestCase):
    def test_m1_missing_temporal_argument(self):
        f = risk.features("pre_call", call("search_reminder"), CTX, SCHEMA)
        self.assertEqual(f["time_gap"], 1)

    def test_m2_time_weight(self):
        self.assertEqual(risk.INITIAL_LEVELS["pre_call"]["time_gap"], 3)

    def test_m3_relative_reply(self):
        for msg, expected in [
            ("Found the next reminder.", 1),
            ("I cannot tell which is next.", 0),
        ]:
            self.assertEqual(
                risk.features("pre_response", {"message": msg}, CTX, SCHEMA)[
                    "time_gap"
                ],
                expected,
            )

    def test_m4_unverified_call_history(self):
        for verdict, expected in [
            (None, 1),
            ({"error_flag": False}, 0),
            ({"error_flag": True}, 1),
        ]:
            history = {}
            risk.update_history(
                history,
                "pre_call",
                call("search_reminder"),
                {"time_gap": 1, "ambiguous": 0, "provenance": 0},
                verdict,
            )
            for disabled in (False, True):
                f = risk.features(
                    "pre_response",
                    {"message": "Found one."},
                    CTX,
                    SCHEMA,
                    history=history,
                    no_history=disabled,
                )
                self.assertEqual(f["after_risky"], 0 if disabled else expected)

    def test_m5_prior_and_ablation(self):
        rows = dataset()
        config = fit(rows)
        self.assertEqual(config["levels"]["pre_call"]["tool_prior"], 1)
        self.assertEqual(fit(rows, 0)["levels"]["pre_call"]["tool_prior"], 0)
        prior = risk.fit_tool_prior(
            (r["tool"], r["error"]) for r in rows if r["hook"] == "pre_call"
        )
        self.assertEqual(config["tool_prior"], prior)

    def test_m6_fitted_level(self):
        self.assertIn(fit(dataset())["levels"]["pre_call"]["said_cannot"], (0, 1))

    def test_m7_repeated_flagged_tool(self):
        h = {}
        risk.update_history(
            h,
            "pre_call",
            call("search_reminder"),
            {"time_gap": 0, "ambiguous": 0, "provenance": 0},
            {"error_flag": True},
        )
        for name, disabled, expected in [
            ("search_reminder", False, 1),
            ("another", False, 0),
            ("search_reminder", True, 0),
        ]:
            self.assertEqual(
                risk.features(
                    "pre_call", call(name), CTX, SCHEMA, history=h, no_history=disabled
                )["flagged_tool"],
                expected,
            )

    def test_m8_direct_facts(self):
        for msg in ("It costs 19 dollars.", "It's March 7.", "At 8 pm.", "On 4/8."):
            self.assertTrue(adapters.is_response_event([], msg))
        self.assertFalse(adapters.is_response_event([], "Which one?"))

    def test_m9_budget(self):
        self.assertIn(0.1, policies.BUDGETS)
