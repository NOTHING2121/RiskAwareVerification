"""VerifiedAgent: ToolSandbox agent role with the verification controller on both hooks (B1, B4).

Only model_inference() is overridden. The model's output passes through the controller,
which may replace it, and is then handed back to the stock respond() unchanged in shape.
ToolSandbox source is not modified, and all four policies use this same class.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "part_a/scripts"))
sys.path.insert(0, str(ROOT / "part_a"))
from sail_roles import APIAgent  # noqa: E402

import adapters  # noqa: E402
from controller import Controller  # noqa: E402


class VerifiedAgent(APIAgent):
    def __init__(self, model: str, controller: Controller):
        super().__init__(model)
        self.controller = controller
        self.agent_calls = 0  # main-agent calls; logged, not counted as verification cost

    def _propose(self, openai_messages: Any, openai_tools: Any) -> Any:
        return super().model_inference(openai_messages, openai_tools)

    def model_inference(self, openai_messages: Any, openai_tools: Any) -> Any:
        response = self._propose(openai_messages, openai_tools)
        self.agent_calls += 1
        message = response.choices[0].message
        hook, proposed, dropped = adapters.to_proposed(message)
        # Sequential execution for every policy, including none: keep only the first call.
        if hook == "pre_call":
            message.tool_calls = message.tool_calls[:1]
        context = adapters.to_context(openai_messages)
        tools = list(openai_tools) if isinstance(openai_tools, (list, tuple)) else []
        self.controller.tools = tools or self.controller.tools  # kept even when no event is raised
        if hook == "pre_response" and not adapters.is_response_event(context, proposed["message"]):
            return response
        final = self.controller.on_event(hook, context, proposed, tools, dropped)
        if final is not proposed:
            adapters.write_back(message, final)
        return response
