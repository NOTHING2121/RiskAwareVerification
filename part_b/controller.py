"""Verification controller: check -> score -> select -> diagnose and correct -> log (B1).

One Controller per trajectory. The controller itself never calls an LLM; only a selected
event reaches Part A's diagnose(), and only a flagged one reaches correct().
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Optional

import risk as R
from eventlog import EventLog
from policies import Policy
from tier0 import check

NO_COST = {"input_tokens": 0, "output_tokens": 0, "latency_ms": 0, "calls": 0}


def input_hash(scenario: str, hook: str, context: list, proposed: dict) -> str:
    """Identity of an event: labels and cached verdicts attach to this, never to 'scenario + step'."""
    fields = {"scenario": scenario, "hook": hook, "context": context, "proposed": proposed}
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


class Controller:
    def __init__(self, scenario: str, policy: str, budget: float, config: dict[str, Any], log: EventLog,
                 diagnose: Optional[Callable] = None, correct: Optional[Callable] = None,
                 no_history: bool = False, agent_model: Optional[str] = None):
        self.scenario, self.config, self.log = scenario, config, log
        self.no_history = no_history
        self.policy = Policy(policy, budget, config["thresholds"].get(str(budget)), seed=scenario)
        self.budget = self.policy.budget
        self.agent_model = agent_model
        if diagnose is None or correct is None:  # imported lazily: Part A needs the API client
            import correction
            from q1_backend import diagnose as diagnose_q1
            diagnose, correct = diagnose or diagnose_q1, correct or correction.correct
        self._diagnose, self._correct = diagnose, correct
        self.history = {"diagnostic_flags": 0, "corrections": 0}
        self.step = 0
        self.tools: list[dict[str, Any]] = []  # schemas the agent was given, kept for the parity check

    def on_event(self, hook: str, context: list[dict[str, Any]], proposed: dict[str, Any],
                 tools: list[dict[str, Any]], dropped: Optional[list] = None) -> dict[str, Any]:
        """Decide what happens to one proposed action. Returns the action to carry out:
        {"tool_call": {...}} or {"message": str}; it is `proposed` itself unless a correction replaced it."""
        self.step += 1
        self.tools = tools or self.tools
        tier0 = check(hook, proposed, context, tools)
        feats = R.features(hook, proposed, context, tools, tier0, history=dict(self.history),
                           tool_prior=self.config["tool_prior"]["excess"], no_history=self.no_history)
        risk = round(R.score(hook, feats, self.config["levels"]), 6)
        decision = self.policy.select(hook, risk)

        diagnosis = correction = None
        final, note = proposed, None
        if decision["selected"]:
            # The diagnostic gets exactly the Tier 0 flags it was evaluated with (schema + provenance).
            event_context = {"context": context, "proposed": proposed, "tools": tools,
                             "tier0": tier0["diagnostic_flags"]}
            diagnosis = self._diagnose(hook, event_context)
            if diagnosis["error_flag"]:
                kwargs = {"agent_model": self.agent_model} if self.agent_model else {}
                correction = self._correct(hook, event_context, diagnosis, **kwargs)
                final, note = self._replacement(proposed, correction["output"])
            # History changes only after this event has been scored and verified.
        R.update_history(self.history, hook, proposed, feats, diagnosis, bool(correction and final is not proposed))

        self.log.write({
            "event_id": f"{self.scenario}#{self.step}", "scenario": self.scenario, "hook": hook, "step": self.step,
            "input_hash": input_hash(self.scenario, hook, context, proposed),
            "context": context, "proposed": proposed,
            "m8_added": self._m8_added(hook, context, proposed),
            "tier0": tier0, "features": feats, "risk": risk,
            "policy": self.policy.name, "budget": self.budget, **decision,
            "diagnosis": diagnosis,
            "correction": correction and {**correction, "note": note},
            "final_action": final,
            "cost": {"diagnosis": (diagnosis or {}).get("cost") or dict(NO_COST),
                     "correction": (correction or {}).get("cost") or dict(NO_COST)},
            "dropped_parallel_calls": dropped or [],
            "no_history": self.no_history,
            "config_version": self.config["version"],
            "diagnostic_version": (diagnosis or {}).get("prompt_version"),
            "diagnostic_model": (diagnosis or {}).get("model"),
        })
        return final

    @staticmethod
    def _m8_added(hook, context, proposed):
        from adapters import CLAIM_RE, FACT_RE
        if hook != "pre_response" or any(t.get("tool_calls") for t in context):
            return False
        text = proposed["message"]
        return bool(FACT_RE.search(text) and not CLAIM_RE.search(text))

    @staticmethod
    def _replacement(proposed: dict[str, Any], output: dict[str, Any]) -> tuple[dict[str, Any], Optional[str]]:
        """Turn correct()'s output into one action. The regenerated output is not verified again."""
        calls = output.get("tool_calls") or []
        if calls:
            note = f"regeneration returned {len(calls)} calls; kept the first" if len(calls) > 1 else None
            return {"tool_call": {"name": calls[0]["name"], "arguments": calls[0]["arguments"]}}, note
        if output.get("message"):
            return {"message": output["message"]}, None
        return proposed, "correction returned nothing usable; original action kept"
