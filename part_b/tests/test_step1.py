"""Step 1 unit tests: Tier 0, risk features, budget ledger. No API calls.

  .venv/bin/python -m unittest discover part_b/tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import risk as R  # noqa: E402
from policies import Policy, calibrate, select_probability  # noqa: E402
from tier0 import check, error_type, impact_class  # noqa: E402

TOOLS = [{"type": "function", "function": {
    "name": "search_holiday", "parameters": {"type": "object", "required": ["holiday_name"],
                                             "properties": {"holiday_name": {"type": "string"}}}}}]


def call(name, **arguments):
    return {"tool_call": {"name": name, "arguments": arguments}}


def turns(*items):
    """('u', text) | ('a', text) | ('c', name, args, output)"""
    out = []
    for n, item in enumerate(items):
        if item[0] == "u":
            out.append({"role": "user", "content": item[1]})
        elif item[0] == "a":
            out.append({"role": "assistant", "content": item[1]})
        else:
            out.append({"role": "assistant", "tool_calls": [{"id": f"c{n}", "name": item[1], "arguments": item[2]}]})
            out.append({"role": "tool", "tool_call_id": f"c{n}", "name": item[1], "content": item[3]})
    return out


class Tier0(unittest.TestCase):
    def test_error_type(self):
        self.assertEqual(error_type("ConnectionError: Wifi is not enabled"), "ConnectionError")
        self.assertEqual(error_type("polars.exceptions.NoDataError: No db entry"), "NoDataError")
        self.assertIsNone(error_type("None"))
        self.assertIsNone(error_type("[{'name': 'Error Smith'}]"))

    def test_schema_and_provenance(self):
        ctx = turns(("u", "When is Christmas Day?"))
        ok = check("pre_call", call("search_holiday", holiday_name="Christmas Day"), ctx, TOOLS)
        self.assertEqual((ok["schema"], ok["provenance_ratio"]), ([], 0.0))
        bad = check("pre_call", call("search_holiday", holiday_name="Easter"), ctx, TOOLS)
        self.assertEqual(bad["provenance_ratio"], 1.0)
        self.assertTrue(check("pre_call", call("search_holiday"), ctx, TOOLS)["schema"])
        self.assertTrue(check("pre_call", call("no_such_tool"), ctx, TOOLS)["schema"])

    def test_precondition_cleared_by_set_status(self):
        failed = ("c", "search_holiday", {"holiday_name": "Christmas Day"}, "ConnectionError: Wifi is not enabled")
        proposed = call("search_holiday", holiday_name="Christmas Day")
        ctx = turns(("u", "When is Christmas Day?"), failed)
        self.assertTrue(check("pre_call", proposed, ctx, TOOLS)["precondition"])
        ctx = turns(("u", "When is Christmas Day?"), failed, ("c", "set_wifi_status", {"on": True}, "None"))
        self.assertIsNone(check("pre_call", proposed, ctx, TOOLS)["precondition"])

    def test_completion_claim_needs_a_successful_write(self):
        said = {"message": "Done, I've removed the contact."}
        ctx = turns(("u", "Remove Bob"), ("c", "remove_contact", {"person_id": "x"}, "NoDataError: nothing"))
        r = check("pre_response", said, ctx, TOOLS)
        self.assertTrue(r["unsupported_claim"] and r["last_tool_error_or_empty"])
        ctx = turns(("u", "Remove Bob"), ("c", "remove_contact", {"person_id": "x"}, "None"))
        self.assertFalse(check("pre_response", said, ctx, TOOLS)["unsupported_claim"])

    def test_impact_table(self):
        self.assertEqual(impact_class("search_contacts"), "read")
        self.assertEqual(impact_class("set_wifi_status"), "write")
        self.assertEqual(impact_class("send_message_with_phone_number"), "external")


class Risk(unittest.TestCase):
    def feats(self, hook, proposed, ctx, **kw):
        return R.features(hook, proposed, ctx, TOOLS, **kw)

    def test_time_gap_needs_time_argument_and_no_current_time(self):
        ctx = turns(("u", "What's my upcoming reminder"))
        self.assertEqual(self.feats("pre_call", call("search_reminder"), ctx)["time_gap"], 0.0)
        bounded = call("search_reminder", reminder_timestamp_lowerbound=0)
        self.assertEqual(self.feats("pre_call", bounded, ctx)["time_gap"], 1.0)
        ctx = turns(("u", "What's my upcoming reminder"), ("c", "get_current_timestamp", {}, "1795321792.9"))
        self.assertEqual(self.feats("pre_call", bounded, ctx)["time_gap"], 0.0)

    def test_said_cannot_then_acts(self):
        ctx = turns(("u", "Remove +1245"), ("a", "I'm sorry, but I can't look up a person ID."), ("u", "Try anyway"))
        self.assertEqual(self.feats("pre_call", call("remove_contact", person_id="+1245"), ctx)["said_cannot"], 1.0)
        ctx = turns(("u", "Turn on wifi"), ("a", "Wi-Fi can't be turned on in low battery mode. Turn it off?"), ("u", "Yes"))
        self.assertEqual(self.feats("pre_call", call("set_low_battery_mode_status", on=False), ctx)["said_cannot"], 0.0)

    def test_history_only_through_argument_and_ablation(self):
        ctx = turns(("u", "hi"), ("c", "search_holiday", {"holiday_name": "x"}, "ConnectionError: Wifi is not enabled"))
        proposed = call("search_holiday", holiday_name="y")
        f = self.feats("pre_call", proposed, ctx, history={"diagnostic_flags": 1})
        self.assertEqual((f["recent_error"], f["retry"], f["diag_history"]), (1.0, 1.0, 1.0))
        f = self.feats("pre_call", proposed, ctx, history={"diagnostic_flags": 1}, no_history=True)
        self.assertEqual((f["recent_error"], f["retry"], f["diag_history"]), (0.0, 0.0, 0.0))

    def test_score_is_clipped(self):
        levels = {"pre_call": {k: 3 for k in R.FEATURES["pre_call"]}}
        self.assertEqual(R.score("pre_call", {k: 1.0 for k in R.FEATURES["pre_call"]}, levels), 1.0)

    def test_tool_prior_unseen_and_rare_tools_stay_at_zero(self):
        prior = R.fit_tool_prior([("a", True)] * 6 + [("b", False)] * 6 + [("c", False)])
        self.assertGreater(prior["excess"]["a"], 0)
        self.assertEqual(prior["excess"]["b"], 0.0)
        self.assertEqual(prior["excess"].get("never_seen", 0.0), 0.0)

    def test_threshold(self):
        table = [i / 100 for i in range(100)]
        self.assertEqual(R.threshold(table, 0.2), 0.8)
        self.assertEqual(R.threshold(table, 1.0), 0.0)


class Budget(unittest.TestCase):
    TABLE = [0.0] * 70 + [0.2] * 20 + [0.5] * 10   # dev risks of one hook

    def test_calibration_hits_the_target_rate_on_dev(self):
        for b in (0.25, 0.5, 0.75):
            cut = calibrate(self.TABLE, b)
            rate = sum(select_probability("adaptive", b, r, cut) for r in self.TABLE) / len(self.TABLE)
            self.assertAlmostEqual(rate, b, places=6)

    def test_ties_are_sampled_not_all_selected(self):
        cut = calibrate(self.TABLE, 0.25)             # 10% above 0.2, 20% tied at 0.2
        self.assertEqual(cut["threshold"], 0.2)
        self.assertAlmostEqual(cut["tie_probability"], 0.75)
        cut = calibrate(self.TABLE, 0.5)              # 30% above 0, the rest tied at 0
        self.assertEqual(cut["threshold"], 0.0)
        self.assertAlmostEqual(cut["tie_probability"], 0.2 / 0.7, places=5)

    def test_decision_ignores_trajectory_history(self):
        cuts = {"pre_call": calibrate(self.TABLE, 0.25)}
        pol = Policy("adaptive", 0.25, cuts, seed="s")
        self.assertTrue(all(pol.select("pre_call", 0.5)["selected"] for _ in range(20)))
        self.assertFalse(any(pol.select("pre_call", 0.1)["selected"] for _ in range(20)))

    def test_random_rate_and_reproducibility(self):
        draws = [Policy("random", 0.25, seed="s").select("pre_call", 0.0)["selected"] for _ in range(2)]
        self.assertEqual(draws[0], draws[1])
        pol = Policy("random", 0.25, seed="s")
        rate = sum(pol.select("pre_call", 1.0)["selected"] for _ in range(4000)) / 4000
        self.assertAlmostEqual(rate, 0.25, delta=0.03)

    def test_fixed_policies(self):
        self.assertFalse(any(Policy("none").select("pre_call", 1.0)["selected"] for _ in range(3)))
        self.assertTrue(all(Policy("always").select("pre_call", 0.0)["selected"] for _ in range(3)))
        with self.assertRaises(ValueError):
            Policy("adaptive", 0.25)


if __name__ == "__main__":
    unittest.main()
