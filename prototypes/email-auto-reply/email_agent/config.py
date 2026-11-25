"""Configuration loading.

Everything that can change between deployments of the e-mail assistant (LLM, mailbox,
categories, prompts, autonomy policy) lives in a YAML file, not in the code.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def load_dotenv(path: Path) -> None:
    """Minimal .env loader (KEY=VALUE lines). Existing environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


@dataclass
class Config:
    """Parsed configuration plus the directory it was loaded from."""

    raw: dict[str, Any]
    path: Path
    llm_profile_override: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def base_dir(self) -> Path:
        return self.path.parent

    def resolve_path(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    def section(self, name: str) -> dict[str, Any]:
        return self.raw.get(name) or {}

    @property
    def assistant(self) -> dict[str, Any]:
        return self.section("assistant")

    @property
    def policies(self) -> dict[str, Any]:
        return self.section("policies")

    @property
    def categories(self) -> list[dict[str, Any]]:
        return self.raw.get("categories") or []

    @property
    def category_ids(self) -> list[str]:
        return [c["id"] for c in self.categories]

    def agent(self, name: str) -> dict[str, Any]:
        agents = self.section("agents")
        if name not in agents:
            raise KeyError(f"Agent '{name}' is not defined in {self.path}")
        return agents[name]

    def llm_profile_name(self, agent_name: str | None = None) -> str:
        if agent_name:
            per_agent = self.section("agents").get(agent_name, {}).get("llm")
            if per_agent and not self.llm_profile_override:
                return per_agent
        return (
            self.llm_profile_override
            or os.environ.get("EMAIL_AGENT_LLM")
            or self.section("llm").get("profile", "demo")
        )

    def llm_profile(self, agent_name: str | None = None) -> dict[str, Any]:
        name = self.llm_profile_name(agent_name)
        profiles = self.section("llm").get("profiles") or {}
        if name not in profiles:
            raise KeyError(f"LLM profile '{name}' not found. Available: {', '.join(profiles)}")
        return {"name": name, **profiles[name]}

    @property
    def runtime_dir(self) -> Path:
        d = self.resolve_path(self.section("runtime").get("path", "runtime"))
        d.mkdir(parents=True, exist_ok=True)
        return d


CONFIG_OVERRIDE_ENV = "EMAIL_AGENT_CONFIG_JSON"


def load_config(path: str | Path, llm_profile: str | None = None) -> Config:
    path = Path(path).resolve()
    load_dotenv(path.parent / ".env")
    override = os.environ.get(CONFIG_OVERRIDE_ENV)
    if override:  # set by the agent for the MCP server process it starts
        raw = json.loads(override)
    else:
        with path.open(encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    return Config(raw=raw, path=path, llm_profile_override=llm_profile)


_PLACEHOLDER = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


def lookup(data: Any, dotted: str) -> Any:
    cur = data
    for part in dotted.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            cur = cur[int(part)] if int(part) < len(cur) else None
        else:
            return None
    return cur


def render(template: str, context: dict[str, Any]) -> str:
    """Replace ``{{ a.b }}`` placeholders with values from ``context``."""

    def repl(match: re.Match[str]) -> str:
        value = lookup(context, match.group(1))
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            return yaml.safe_dump(value, allow_unicode=True, sort_keys=False).strip()
        return str(value)

    return _PLACEHOLDER.sub(repl, template)
