"""Run ToolSandbox scenarios with a scripted (oracle) agent — no API keys needed.

The agent replays a fixed list of actions from a plan file; the user ends the
conversation as soon as the agent addresses it. Tool calls are emitted in the same
format as ToolSandbox's OpenAI agent, so the run produces a normal
`conversation.json` that downstream Part A scripts (event extraction, error
injection) can consume.

Plan file (JSON):
{
  "<scenario_name>": [
    {"tool": "set_cellular_service_status", "args": {"on": true}},
    {"say": "Your message has been sent."}
  ]
}

Usage:
  .venv/bin/python part_a/scripts/run_scripted.py part_a/legacy_v1/plans/oracle_plans.json \
      -o part_a/legacy_v1/data/oracle_runs
"""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path
from typing import Any, Optional

from openai.types.chat.chat_completion_message_tool_call import (
    ChatCompletionMessageToolCall,
    Function,
)

from tool_sandbox.common.execution_context import RoleType
from tool_sandbox.common.message_conversion import (
    Message,
    openai_tool_call_to_python_code,
)
from tool_sandbox.common.tool_discovery import ToolBackend
from tool_sandbox.roles.base_role import BaseRole
from tool_sandbox.roles.execution_environment import ExecutionEnvironment
from tool_sandbox.scenarios import named_scenarios


class ScriptedAgent(BaseRole):
    role_type: RoleType = RoleType.AGENT
    model_name: str = "scripted_oracle"

    def __init__(self, actions: list[dict[str, Any]]) -> None:
        self.actions = list(actions)

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender == RoleType.SYSTEM:
            return
        if not self.actions:
            raise RuntimeError("Scripted agent ran out of actions")
        action = self.actions.pop(0)
        if "say" in action:
            self.add_messages(
                [Message(sender=self.role_type, recipient=RoleType.USER, content=action["say"])]
            )
            return
        call_id = "call_" + uuid.uuid4().hex[:24]
        tool_call = ChatCompletionMessageToolCall(
            id=call_id,
            type="function",
            function=Function(name=action["tool"], arguments=json.dumps(action.get("args", {}))),
        )
        available = set(self.get_available_tools().keys())
        self.add_messages(
            [
                Message(
                    sender=self.role_type,
                    recipient=RoleType.EXECUTION_ENVIRONMENT,
                    content=openai_tool_call_to_python_code(
                        tool_call, available, execution_facing_tool_name=None
                    ),
                    openai_tool_call_id=call_id,
                    openai_function_name=action["tool"],
                )
            ]
        )


class EndingUser(BaseRole):
    """User that ends the conversation as soon as the agent talks to it."""

    role_type: RoleType = RoleType.USER
    model_name: str = "ending_user"

    def respond(self, ending_index: Optional[int] = None) -> None:
        messages = self.get_messages(ending_index=ending_index)
        self.messages_validation(messages=messages)
        messages = self.filter_messages(messages=messages)
        if messages[-1].sender != RoleType.AGENT:
            return
        self.add_messages(
            [
                Message(
                    sender=self.role_type,
                    recipient=RoleType.EXECUTION_ENVIRONMENT,
                    content="print(repr(end_conversation()))",
                )
            ]
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("plan")
    parser.add_argument("-o", "--output_dir", default="part_a/legacy_v1/data/oracle_runs")
    args = parser.parse_args()

    plans: dict[str, list[dict[str, Any]]] = json.loads(Path(args.plan).read_text())
    scenarios = named_scenarios(preferred_tool_backend=ToolBackend.DEFAULT)
    out_root = Path(args.output_dir)
    summary = []
    for name, actions in plans.items():
        scenario = scenarios[name]
        out_dir = out_root / name
        out_dir.mkdir(parents=True, exist_ok=True)
        roles = {
            RoleType.USER: EndingUser(),
            RoleType.EXECUTION_ENVIRONMENT: ExecutionEnvironment(),
            RoleType.AGENT: ScriptedAgent(actions),
        }
        try:
            result = scenario.play_and_evaluate(
                roles=roles, output_directory=out_dir, scenario_name=name
            )
            ev = result.evaluation_result
            row = {
                "name": name,
                "similarity": ev.similarity,
                "milestone_similarity": ev.milestone_similarity,
                "minefield_similarity": ev.minefield_similarity,
                "error": None,
            }
        except Exception as e:  # keep going on other scenarios
            row = {"name": name, "similarity": 0, "error": f"{type(e).__name__}: {e}"}
        finally:
            for role in roles.values():
                role.teardown()
        summary.append(row)
        print(json.dumps(row, ensure_ascii=False))
    (out_root / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
