"""Step 3.5: every tool in tooldefs.TOOLS as a Claude Agent SDK tool on the in-process MCP server "desktop"."""
from __future__ import annotations

from typing import Any

from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool

from copilot.agent.runtime import Runtime
from copilot.tooldefs import TOOLS, ToolDef

SERVER_NAME = "desktop"
ALLOWED = [f"mcp__{SERVER_NAME}__{t.name}" for t in TOOLS]


def _make(td: ToolDef, rt: Runtime) -> Any:
    @tool(td.name, td.description, td.schema,
          annotations=ToolAnnotations(readOnlyHint=td.read_only, destructiveHint=not td.read_only))
    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        out = await rt.run_tool(td.name, args or {})
        result: dict[str, Any] = {"content": out.content}
        if out.is_error:
            result["is_error"] = True
        return result

    return handler


def build_server(rt: Runtime) -> Any:
    return create_sdk_mcp_server(name=SERVER_NAME, version="1.0.0", tools=[_make(td, rt) for td in TOOLS])
