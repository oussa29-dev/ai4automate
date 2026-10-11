"""Tool gateway: one entry point for every tool call, whatever its binding.

* ``mcp`` tools are called on the MCP server named by the binding (stdio
  transport in v0: one short-lived server process per call, simple and
  stateless; a long-lived gateway service replaces this in the platform).
* ``builtin`` tools are generic tools shipped with the platform.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from typing import Any, Callable

from mcp import Client, StdioServerParameters

from ..metamodel import AgenticSystem, BuiltinBinding, McpBinding

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# v0 heuristic: French-style numbers (06 12 34 56 78, +33 6 12 34 56 78).
_PHONE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-]?|0)\d(?:[\s.-]?\d{2}){4}(?!\d)")


def redact_pii(text: str) -> str:
    """Replace e-mail addresses and phone numbers with placeholders."""
    return _PHONE.sub("[PHONE]", _EMAIL.sub("[EMAIL]", text))


BUILTINS: dict[str, Callable[..., Any]] = {"redact_pii": redact_pii}


class ToolError(RuntimeError):
    pass


class ToolGateway:
    def __init__(self, system: AgenticSystem):
        self.system = system

    def call(self, tool_id: str, arguments: dict[str, Any]) -> Any:
        tool = self.system.tool(tool_id)
        if isinstance(tool.binding, BuiltinBinding):
            if tool.binding.name not in BUILTINS:
                raise ToolError(f"unknown builtin tool '{tool.binding.name}'")
            return BUILTINS[tool.binding.name](**arguments)
        assert isinstance(tool.binding, McpBinding)
        return asyncio.run(self._call_mcp(tool.binding, tool.binding.tool or tool.id, arguments))

    async def _call_mcp(self, binding: McpBinding, name: str, arguments: dict[str, Any]) -> Any:
        server = self.system.mcp_server(binding.server)
        command = sys.executable if server.command == "python" else server.command
        params = StdioServerParameters(command=command, args=server.args)
        async with Client(params) as client:
            result = await client.call_tool(name, arguments)
        text = "".join(getattr(block, "text", "") for block in result.content)
        if result.is_error:
            raise ToolError(f"MCP tool '{name}' failed: {text}")
        if result.structured_content is not None:
            content = result.structured_content
            # Non-object return values are wrapped as {"result": ...} by MCP.
            if isinstance(content, dict) and set(content) == {"result"}:
                return content["result"]
            return content
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
