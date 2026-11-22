"""Print a scenario's user-facing messages and milestones (to help write oracle plans)."""
import sys

from tool_sandbox.common.execution_context import RoleType
from tool_sandbox.common.tool_discovery import ToolBackend
from tool_sandbox.scenarios import named_scenarios

scs = named_scenarios(preferred_tool_backend=ToolBackend.DEFAULT)
for name in sys.argv[1:]:
    sc = scs[name]
    print("=" * 30, name)
    sb = sc.starting_context.get_database(namespace=__import__("tool_sandbox.common.execution_context", fromlist=["DatabaseNamespace"]).DatabaseNamespace.SANDBOX)
    for row in sb.to_dicts():
        if row["sender"] == RoleType.USER and row["recipient"] == RoleType.AGENT:
            print("USER:", row["content"])
    for i, m in enumerate(sc.evaluation.milestone_matcher.milestones):
        for c in m.snapshot_constraints:
            df = c.target_dataframe
            print(f"  M{i} [{c.database_namespace}] {df.to_dicts() if df is not None else None}")
