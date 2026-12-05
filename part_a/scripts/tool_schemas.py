"""Dump the agent-facing tool schemas of each scenario (what the main agent saw).

The diagnostic needs them: WRONG_TOOL and ARG_ERROR are judged against the tools
that were actually available (insufficient_information scenarios remove some).

Output: {scenario_name: [OpenAI function-tool schema, ...]}

Usage:
  .venv/bin/python part_a/scripts/tool_schemas.py --which dev -o part_a/data/tool_schemas_dev.json

Scenarios come from the shared manifest (see manifest.py); test needs --allow_test.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).parent))
import manifest  # noqa: E402
from tool_sandbox.common.execution_context import RoleType, set_current_context
from tool_sandbox.common.tool_conversion import convert_to_openai_tools
from tool_sandbox.common.tool_discovery import ToolBackend
from tool_sandbox.scenarios import named_scenarios


def scenario_tools(scenario) -> list[dict]:
    ctx = scenario.starting_context
    set_current_context(ctx)  # some tool converters read the current context
    tools = {
        name: fn
        for name, fn in ctx.get_available_tools(scrambling_allowed=True).items()
        if RoleType.AGENT in getattr(fn, "visible_to", (RoleType.AGENT,))
    }
    return convert_to_openai_tools(tools)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", default=manifest.DEFAULT_MANIFEST)
    p.add_argument("--which", default="dev", choices=manifest.CHOICES)
    p.add_argument("--allow_test", action="store_true")
    p.add_argument("-o", "--out", default="part_a/data/tool_schemas_dev.json")
    args = p.parse_args()

    names = manifest.select(args.which, args.manifest, allow_test=args.allow_test)
    scenarios = named_scenarios(preferred_tool_backend=ToolBackend.DEFAULT)
    out = {n: scenario_tools(scenarios[n]) for n in names}
    Path(args.out).write_text(json.dumps(out, indent=1, ensure_ascii=False))
    sizes = sorted(len(v) for v in out.values())
    print(f"{len(out)} scenarios -> {args.out}; tools per scenario: min {sizes[0]}, max {sizes[-1]}")


if __name__ == "__main__":
    main()
