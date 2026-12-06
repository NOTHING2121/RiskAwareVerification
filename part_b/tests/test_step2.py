"""Step 2 unit tests: adapters, controller write-back, VerifiedAgent. No API calls.

  .venv/bin/python -m unittest discover part_b/tests
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SAIL_API_KEY", "unit-test-placeholder")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from openai.types.chat import ChatCompletion  # noqa: E402

import adapters  # noqa: E402
from agent import VerifiedAgent  # noqa: E402
from controller import Controller  # noqa: E402
from eventlog import EventLog  # noqa: E402

from risk import INITIAL_LEVELS

CONFIG = {"version": "test", "levels": INITIAL_LEVELS, "tool_prior": {"excess": {}}, "thresholds": {}}
TOOLS = [{"type": "function", "function": {"name": n, "description": "", "parameters": {
    "type": "object", "properties": {"x": {"type": "string"}}, "required": []}}}
    for n in ("search_contacts", "remove_contact")]
MESSAGES = [{"role": "system", "content": "sys"}, {"role": "user", "content": "Remove Bob"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "search_contacts", "arguments": '{"x": "Bob"}'}}]},
            {"role": "tool", "tool_call_id": "c1", "name": "search_contacts", "content": "[]"}]


def completion(content=None, calls=()):
    tool_calls = [{"id": f"call_{i}", "type": "function",
                   "function": {"name": name, "arguments": json.dumps(args)}} for i, (name, args) in enumerate(calls)]
    return ChatCompletion.model_validate({
        "id": "x", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content, "tool_calls": tool_calls or None}}]})


def flag(category="PREMATURE_CALL"):
    return lambda hook, ctx: {"error_flag": True, "category": category, "cost": {"calls": 1},
                              "prompt_version": "a2-v6", "model": "m", "tier0": ctx["tier0"]}


def passes(hook, ctx):
    return {"error_flag": False, "cost": {"calls": 1}, "prompt_version": "a2-v6", "model": "m"}


def corrects(applied, output):
    return lambda hook, ctx, diagnosis, **kw: {"applied": applied, "output": output, "changes": [],
                                               "cost": {"calls": applied == "regenerate"}, "feedback": None}


class Agent(VerifiedAgent):
    def __init__(self, response, controller):
        super().__init__("test-model", controller)
        self.response = response

    def _propose(self, openai_messages, openai_tools):
        return self.response


class Middleware(unittest.TestCase):
    def run_agent(self, response, policy="always", diagnose=passes, correct=None, messages=MESSAGES):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        log = EventLog(Path(self.tmp.name))
        controller = Controller("scn", policy, 0.25, CONFIG, log, diagnose=diagnose,
                                correct=correct or corrects("none", {}))
        out = Agent(response, controller).model_inference(messages, TOOLS).choices[0].message
        return out, log

    def call_of(self, message):
        self.assertEqual(len(message.tool_calls), 1)
        f = message.tool_calls[0].function
        return f.name, json.loads(f.arguments)

    # --- the five write-back cases of PLAN.md section 3 ---

    def test_pass_or_not_selected_keeps_the_action(self):
        for policy in ("always", "none"):
            out, log = self.run_agent(completion(calls=[("remove_contact", {"x": "1"})]), policy)
            self.assertEqual(self.call_of(out), ("remove_contact", {"x": "1"}))
            self.assertEqual(out.tool_calls[0].id, "call_0")
            r = log.records[0]
            self.assertEqual((r["selected"], r["correction"], r["final_action"]), (policy == "always", None, r["proposed"]))

    def test_deterministic_fix_replaces_the_call(self):
        fix = corrects("deterministic", {"tool_calls": [{"name": "remove_contact", "arguments": {"x": "fixed"}}]})
        out, log = self.run_agent(completion(calls=[("remove_contact", {"x": "1"})]), diagnose=flag("ARG_ERROR"), correct=fix)
        self.assertEqual(self.call_of(out), ("remove_contact", {"x": "fixed"}))
        self.assertTrue(out.tool_calls[0].id.isidentifier())
        self.assertEqual(log.records[0]["correction"]["applied"], "deterministic")

    def test_regenerated_calls_keep_only_the_first(self):
        regen = corrects("regenerate", {"tool_calls": [{"name": "search_contacts", "arguments": {"x": "a"}},
                                                        {"name": "remove_contact", "arguments": {"x": "b"}}]})
        out, log = self.run_agent(completion(calls=[("remove_contact", {"x": "1"})]), diagnose=flag(), correct=regen)
        self.assertEqual(self.call_of(out), ("search_contacts", {"x": "a"}))
        self.assertIn("kept the first", log.records[0]["correction"]["note"])

    def test_regenerated_message_replaces_a_call(self):
        regen = corrects("regenerate", {"message": "Which Bob do you mean?"})
        out, log = self.run_agent(completion(calls=[("remove_contact", {"x": "1"})]), diagnose=flag(), correct=regen)
        self.assertIsNone(out.tool_calls)
        self.assertEqual(out.content, "Which Bob do you mean?")
        self.assertEqual(log.records[0]["final_action"], {"message": "Which Bob do you mean?"})

    def test_flagged_response_can_become_a_call(self):
        regen = corrects("regenerate", {"tool_calls": [{"name": "search_contacts", "arguments": {"x": "Bob"}}]})
        out, log = self.run_agent(completion("Done, Bob is removed."), diagnose=flag("UNSUPPORTED_CLAIM"), correct=regen)
        self.assertEqual(self.call_of(out), ("search_contacts", {"x": "Bob"}))
        self.assertIsNone(out.content)
        self.assertEqual(log.records[0]["hook"], "pre_response")

    # --- the rest of the loop ---

    def test_parallel_calls_become_sequential_for_every_policy(self):
        calls = [("search_contacts", {"x": "a"}), ("remove_contact", {"x": "b"})]
        for policy in ("none", "always"):
            out, log = self.run_agent(completion(calls=calls), policy)
            self.assertEqual(self.call_of(out), calls[0])
            self.assertEqual(log.records[0]["dropped_parallel_calls"], [{"name": "remove_contact", "arguments": {"x": "b"}}])

    def test_clarification_before_any_tool_call_is_not_an_event(self):
        first_turn = MESSAGES[:2]
        out, log = self.run_agent(completion("Which Bob do you mean?"), messages=first_turn)
        self.assertEqual((out.content, log.records), ("Which Bob do you mean?", []))
        out, log = self.run_agent(completion("Done, I've removed Bob."), messages=first_turn)
        self.assertEqual(len(log.records), 1)       # completion claim: an event even without a tool call
        out, log = self.run_agent(completion("Which Bob do you mean?"))
        self.assertEqual(len(log.records), 1)       # after a tool call every message is an event

    def test_diagnostic_gets_part_a_inputs_and_history_updates_afterwards(self):
        seen = []

        def diagnose(hook, ctx):
            seen.append(ctx)
            return flag()(hook, ctx)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        log = EventLog(Path(self.tmp.name))
        controller = Controller("scn", "always", 1, CONFIG, log, diagnose=diagnose,
                                correct=corrects("regenerate", {"message": "ok?"}))
        context = adapters.to_context(MESSAGES)
        proposed = {"tool_call": {"name": "remove_contact", "arguments": {"x": "zzz"}}}
        controller.on_event("pre_call", context, proposed, TOOLS)
        controller.on_event("pre_call", context, proposed, TOOLS)
        self.assertEqual(set(seen[0]), {"context", "proposed", "tools", "tier0"})
        self.assertEqual(seen[0]["context"][2]["tool_calls"], [{"id": "c1", "name": "search_contacts", "arguments": {"x": "Bob"}}])
        self.assertTrue(all(f.startswith(("schema:", "provenance:")) for f in seen[0]["tier0"]))
        first, second = log.records
        self.assertEqual((first["features"]["diag_history"], second["features"]["diag_history"]), (0.0, 1.0))
        self.assertEqual(first["input_hash"], second["input_hash"])

    def test_log_and_summary(self):
        regen = corrects("regenerate", {"message": "Which Bob?"})
        out, log = self.run_agent(completion(calls=[("remove_contact", {"x": "1"})]), diagnose=flag(), correct=regen)
        log.flush({"similarity": 1.0})
        folder = Path(self.tmp.name)
        record = json.loads((folder / "events.jsonl").read_text().splitlines()[0])
        for field in ("event_id", "scenario", "hook", "step", "proposed", "tier0", "features", "risk", "policy",
                      "budget", "selected", "threshold", "tie_probability", "select_probability", "diagnosis",
                      "correction", "final_action", "cost", "dropped_parallel_calls", "config_version",
                      "diagnostic_version", "diagnostic_model"):
            self.assertIn(field, record)
        summary = json.loads((folder / "summary.json").read_text())
        self.assertEqual((summary["events"], summary["verified"], summary["flagged"], summary["corrected"]), (1, 1, 1, 1))


if __name__ == "__main__":
    unittest.main()
