"""Tools the agents can use, and the two ways to reach them.

The same ``ToolBox`` is exposed either:

* in-process (``LocalGateway``): direct Python calls, the default and the fastest;
* through MCP (``MCPGateway``): the tools run in a separate MCP server process
  (``python -m email_agent mcp-server``) and the agents call them over the
  Model Context Protocol, as they would call any third-party MCP server.

Agents only see the gateway interface, so switching is a configuration change
(``tools.transport: local | mcp``).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import CONFIG_OVERRIDE_ENV, Config
from .knowledge import KnowledgeBase
from .mailbox import Mailbox, create_mailbox
from .tracing import NullTracer, Tracer


@dataclass
class ToolSpec:
    name: str
    description: str
    params: dict[str, str]  # name -> short description (all strings except where noted)
    fn: Callable[..., Any]
    read_only: bool = True


def is_automated_address(address: str, patterns: list[str]) -> bool:
    local = (address or "").lower()
    return any(p.lower() in local for p in patterns)


class ToolBox:
    def __init__(self, config: Config, mailbox: Mailbox | None = None, kb: KnowledgeBase | None = None):
        self.config = config
        self.mailbox = mailbox or create_mailbox(config)
        kcfg = config.section("knowledge")
        self.kb = kb or KnowledgeBase(config.resolve_path(kcfg.get("path", "data/knowledge")))
        self.top_k = int(kcfg.get("top_k", 3))
        self.never_reply_to = config.policies.get("never_reply_to", [])
        self.specs: dict[str, ToolSpec] = {
            s.name: s
            for s in [
                ToolSpec("list_unread", "Liste les e-mails non traités de la boîte de réception.", {},
                         self.mailbox.list_unread),
                ToolSpec("get_message", "Lit un e-mail complet.", {"message_id": "identifiant de l'e-mail"},
                         self.mailbox.get_message),
                ToolSpec("get_thread", "Renvoie les messages précédents de la même conversation.",
                         {"message_id": "identifiant de l'e-mail"}, self.mailbox.get_thread),
                ToolSpec("search_knowledge",
                         "Cherche dans la base de connaissances (FAQ, procédures, tarifs). "
                         "Renvoie des extraits avec leur score de pertinence.",
                         {"query": "mots-clés de la recherche"}, self.search_knowledge),
                ToolSpec("send_reply", "Envoie une réponse à l'expéditeur de l'e-mail.",
                         {"message_id": "identifiant", "body": "texte de la réponse", "subject": "objet (optionnel)"},
                         self.send_reply, read_only=False),
                ToolSpec("save_draft", "Enregistre la réponse comme brouillon sans l'envoyer.",
                         {"message_id": "identifiant", "body": "texte de la réponse", "subject": "objet (optionnel)"},
                         self.mailbox.save_draft, read_only=False),
                ToolSpec("mark_processed", "Marque l'e-mail comme traité avec une étiquette.",
                         {"message_id": "identifiant", "label": "étiquette"}, self.mailbox.mark_processed,
                         read_only=False),
            ]
        }

    def search_knowledge(self, query: str, top_k: int | None = None) -> list[dict]:
        return self.kb.search(query, int(top_k or self.top_k))

    def send_reply(self, message_id: str, body: str, subject: str | None = None) -> dict:
        # Defense in depth: even if the graph routed wrongly, never answer robots (mail loops).
        recipient = self.mailbox.get_message(message_id).get("from", "")
        if is_automated_address(recipient, self.never_reply_to):
            raise PermissionError(f"Refused: {recipient} is an automated address (policy never_reply_to)")
        return self.mailbox.send_reply(message_id, body, subject)

    def call(self, name: str, **kwargs: Any) -> Any:
        if name not in self.specs:
            raise KeyError(f"Unknown tool '{name}'")
        kwargs = {k: v for k, v in kwargs.items() if v is not None}
        return self.specs[name].fn(**kwargs)


class Gateway:
    transport = "?"

    def __init__(self, tracer: Tracer | None = None):
        self.tracer = tracer or NullTracer()

    def _call(self, name: str, args: dict[str, Any]) -> Any:
        raise NotImplementedError

    def call(self, name: str, **args: Any) -> Any:
        with self.tracer.span("tool", tool=name, transport=self.transport):
            return self._call(name, args)

    def describe(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        raise NotImplementedError

    def close(self) -> None:
        pass


class LocalGateway(Gateway):
    transport = "local"

    def __init__(self, toolbox: ToolBox, tracer: Tracer | None = None):
        super().__init__(tracer)
        self.toolbox = toolbox

    def _call(self, name: str, args: dict[str, Any]) -> Any:
        return self.toolbox.call(name, **args)

    def describe(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        return [
            {"name": s.name, "description": s.description, "params": s.params}
            for s in self.toolbox.specs.values()
            if names is None or s.name in names
        ]


class MCPGateway(Gateway):
    """Talks to ``python -m email_agent mcp-server`` over stdio.

    The MCP client is asynchronous; it lives in a background event loop so the
    rest of the agent (and LangGraph) can stay synchronous.
    """

    transport = "mcp"

    def __init__(self, config: Config, tracer: Tracer | None = None):
        super().__init__(tracer)
        from mcp import Client, StdioServerParameters  # imported lazily: optional at runtime

        self._params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "email_agent", "--config", str(config.path), "mcp-server"],
            # run from the project folder so that the `email_agent` package is importable
            cwd=str(Path(__file__).resolve().parent.parent),
            # the server must see the same effective configuration (CLI overrides included)
            # and the same environment (mailbox credentials set in the shell)
            env={**os.environ, CONFIG_OVERRIDE_ENV: json.dumps(config.raw)},
        )
        self._Client = Client
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._client = None
        self._error: BaseException | None = None
        self._tools: list[dict[str, Any]] = []
        asyncio.run_coroutine_threadsafe(self._session(), self._loop)
        if not self._ready.wait(timeout=60):
            raise TimeoutError("MCP server did not start within 60 s")
        if self._error:
            raise RuntimeError(f"Cannot start MCP server: {self._error}") from self._error

    async def _session(self) -> None:
        self._stop = asyncio.Event()
        try:
            async with self._Client(self._params) as client:
                self._client = client
                listing = await client.list_tools()
                self._tools = [
                    {
                        "name": t.name,
                        "description": t.description or "",
                        "params": {k: (v.get("description") or v.get("type", ""))
                                   for k, v in (t.input_schema or {}).get("properties", {}).items()},
                    }
                    for t in listing.tools
                ]
                self._ready.set()
                await self._stop.wait()
        except BaseException as exc:  # noqa: BLE001 - surfaced to the caller
            self._error = exc
            self._ready.set()

    async def _acall(self, name: str, args: dict[str, Any]) -> Any:
        result = await self._client.call_tool(name, {k: v for k, v in args.items() if v is not None})
        text = "".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            raise RuntimeError(f"MCP tool {name} failed: {text}")
        return json.loads(text) if text else None

    def _call(self, name: str, args: dict[str, Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(self._acall(name, args), self._loop).result(timeout=120)

    def describe(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        return [t for t in self._tools if names is None or t["name"] in names]

    def close(self) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        self._loop.call_later(1.0, self._loop.stop)


def create_gateway(config: Config, tracer: Tracer | None = None, toolbox: ToolBox | None = None) -> Gateway:
    transport = config.section("tools").get("transport", "local")
    if transport == "mcp":
        return MCPGateway(config, tracer)
    if transport == "local":
        return LocalGateway(toolbox or ToolBox(config), tracer)
    raise ValueError(f"Unknown tools.transport '{transport}' (expected 'local' or 'mcp')")


def find_blocked(text: str, patterns: list[str]) -> list[str]:
    """Return the blocked patterns found in ``text`` (used by the autonomy policy)."""
    return [p for p in patterns if re.search(p, text or "")]
