"""List ToolSandbox base scenarios (no tool augmentations) with categories and tools.

Output: part_a/data/scenarios_index.json
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

from tool_sandbox.common.tool_discovery import ToolBackend
from tool_sandbox.scenarios import named_scenarios

AUG_SUFFIX = re.compile(
    r"_(3|10)_distraction_tools$|_all_tools$|_(tool_name|tool_description|arg_description|arg_type)_scrambled$"
)
RAPID_TOOLS_HINT = ("search_", "convert_currency", "get_current_location")


def main(out_path: str) -> None:
    scenarios = named_scenarios(preferred_tool_backend=ToolBackend.DEFAULT)
    rows = []
    for name, sc in scenarios.items():
        if AUG_SUFFIX.search(name):
            continue
        tools = list(sc.starting_context.tool_allow_list or [])
        rows.append(
            {
                "name": name,
                "categories": sorted(str(c) for c in sc.categories),
                "tools": sorted(tools),
                "n_milestones": len(sc.evaluation.milestone_matcher.milestones),
                "n_minefields": len(sc.evaluation.minefield_matcher.milestones)
                if sc.evaluation.minefield_matcher
                else 0,
            }
        )
    Path(out_path).write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    cat = Counter(c for r in rows for c in r["categories"])
    print(f"total scenarios (all): {len(scenarios)}  base: {len(rows)}")
    for c, n in cat.most_common():
        print(f"  {c}: {n}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "part_a/data/scenarios_index.json")
