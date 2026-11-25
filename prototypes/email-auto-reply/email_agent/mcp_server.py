"""MCP server exposing the mailbox and knowledge-base tools.

Started automatically by the agent when ``tools.transport: mcp``; it can also be
plugged into any MCP client (Claude Desktop, an IDE, ...) with:

    python -m email_agent --config config.yaml mcp-server

Results are returned as JSON text so that any client can read them.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer

from .config import Config
from .tools import ToolBox


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def build_server(config: Config, toolbox: ToolBox | None = None) -> MCPServer:
    tb = toolbox or ToolBox(config)
    d = {name: spec.description for name, spec in tb.specs.items()}
    server = MCPServer(
        "email-agent-tools",
        instructions="Outils de messagerie et base de connaissances de l'assistant de réponse aux e-mails.",
    )

    @server.tool(description=d["list_unread"])
    def list_unread() -> str:
        return _dump(tb.call("list_unread"))

    @server.tool(description=d["get_message"])
    def get_message(message_id: str) -> str:
        return _dump(tb.call("get_message", message_id=message_id))

    @server.tool(description=d["get_thread"])
    def get_thread(message_id: str) -> str:
        return _dump(tb.call("get_thread", message_id=message_id))

    @server.tool(description=d["search_knowledge"])
    def search_knowledge(query: str) -> str:
        return _dump(tb.call("search_knowledge", query=query))

    @server.tool(description=d["send_reply"])
    def send_reply(message_id: str, body: str, subject: str | None = None) -> str:
        return _dump(tb.call("send_reply", message_id=message_id, body=body, subject=subject))

    @server.tool(description=d["save_draft"])
    def save_draft(message_id: str, body: str, subject: str | None = None) -> str:
        return _dump(tb.call("save_draft", message_id=message_id, body=body, subject=subject))

    @server.tool(description=d["mark_processed"])
    def mark_processed(message_id: str, label: str) -> str:
        return _dump(tb.call("mark_processed", message_id=message_id, label=label))

    return server


def serve(config: Config) -> None:
    build_server(config).run("stdio")
