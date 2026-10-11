"""Metamodel v0 of an agentic business-process automation system.

The same classes describe two kinds of models:

* a *domain model* (the "150% model" of the product line): it may carry
  presence conditions (feature expressions) on agents, tools and steps, and
  ``${param}`` placeholders that are resolved at derivation time;
* a *derived system model*: the output of the generator, with every presence
  condition removed and every parameter resolved. Only derived models are
  executed by the runtime.

Presence conditions follow the template approach of Czarnecki & Antkiewicz
(GPCE 2005, "Mapping features to models: a template approach based on
superimposed variants").
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

# A reference to a value in the process state, e.g. "shortlist.property_ids".
# A trailing "?" in a prompt placeholder marks the reference as optional.
STATE_REF = re.compile(r"\{([A-Za-z_][\w.]*\??)\}")


class _Element(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StepKind(str, Enum):
    """The common shape of business processes listed in the subject (§1):
    acquire information, analyze context, plan, execute actions, interact
    with external applications, human validation, monitor results."""

    ACQUIRE = "acquire"
    ANALYZE = "analyze"
    PLAN = "plan"
    EXECUTE = "execute"
    INTERACT = "interact"
    VALIDATE = "validate"
    MONITOR = "monitor"


class LLMSpec(_Element):
    """The language model used by agents. Filled in by the generator from the
    selected LLM feature and the configuration parameters."""

    provider: str
    model: str | None = None
    endpoint: str | None = None
    data_leaves_premises: bool = False
    options: dict[str, Any] = Field(default_factory=dict)


class McpServer(_Element):
    """An MCP server the tool gateway launches (stdio transport in v0)."""

    id: str
    command: str
    args: list[str] = Field(default_factory=list)
    presence: str | None = None


class McpBinding(_Element):
    kind: Literal["mcp"] = "mcp"
    server: str
    tool: str | None = None  # name on the server, defaults to the Tool id


class BuiltinBinding(_Element):
    """A generic tool shipped with the platform (e.g. PII redaction)."""

    kind: Literal["builtin"] = "builtin"
    name: str


ToolBinding = Annotated[Union[McpBinding, BuiltinBinding], Field(discriminator="kind")]


class Tool(_Element):
    id: str
    description: str
    binding: ToolBinding
    presence: str | None = None


class Agent(_Element):
    """An LLM-backed agent role. ``tools`` lists the tools the agent is allowed
    to use; v0 agents do not call tools themselves (tool calls are explicit
    process steps), the field is kept for ReAct-style agents later."""

    id: str
    role: str
    instructions: str
    tools: list[str] = Field(default_factory=list)
    presence: str | None = None


class _StepBase(_Element):
    id: str
    kind: StepKind
    output: str | None = None
    presence: str | None = None


class AgentStep(_StepBase):
    performer: Literal["agent"] = "agent"
    agent: str
    prompt: str
    output_format: Literal["text", "json"] = "text"

    def references(self) -> list[tuple[str, bool]]:
        """State paths used by the prompt, with an "optional" flag."""
        refs = []
        for raw in STATE_REF.findall(self.prompt):
            refs.append((raw.rstrip("?"), raw.endswith("?")))
        return refs


class ToolStep(_StepBase):
    performer: Literal["tool"] = "tool"
    tool: str
    arguments: dict[str, str] = Field(default_factory=dict)  # arg name -> state path
    constants: dict[str, Any] = Field(default_factory=dict)  # arg name -> literal

    def references(self) -> list[tuple[str, bool]]:
        return [(path, False) for path in self.arguments.values()]


class HumanValidationStep(_StepBase):
    """A human-in-the-loop step: the run pauses until the validator approves,
    edits or rejects the subject. Rejection ends the process."""

    performer: Literal["human"] = "human"
    kind: StepKind = StepKind.VALIDATE
    validator: str
    subject: str  # state path of the artefact to validate
    instructions: str = ""

    def references(self) -> list[tuple[str, bool]]:
        return [(self.subject, False)]


Step = Annotated[Union[AgentStep, ToolStep, HumanValidationStep], Field(discriminator="performer")]


class Process(_Element):
    """A sequential process (v0). Branching and loops come later."""

    id: str
    description: str = ""
    inputs: list[str]
    steps: list[Step]


class Parameter(_Element):
    name: str
    description: str = ""
    default: Any = None


class Derivation(_Element):
    """Traceability from a derived system back to its product line."""

    domain: str
    feature_model: str
    features: list[str]
    parameters: dict[str, Any]


class Policies(_Element):
    confidential_data: bool = False
    data_processing_agreement: bool = False
    tracing: bool = False


class AgenticSystem(_Element):
    name: str
    description: str = ""
    parameters: list[Parameter] = Field(default_factory=list)
    llm: LLMSpec | None = None
    policies: Policies = Field(default_factory=Policies)
    mcp_servers: list[McpServer] = Field(default_factory=list)
    tools: list[Tool] = Field(default_factory=list)
    agents: list[Agent] = Field(default_factory=list)
    process: Process
    derivation: Derivation | None = None

    # ---- lookups -----------------------------------------------------------
    def agent(self, agent_id: str) -> Agent:
        return _find(self.agents, agent_id, "agent")

    def tool(self, tool_id: str) -> Tool:
        return _find(self.tools, tool_id, "tool")

    def mcp_server(self, server_id: str) -> McpServer:
        return _find(self.mcp_servers, server_id, "MCP server")

    @property
    def is_derived(self) -> bool:
        return self.derivation is not None

    # ---- static semantics ----------------------------------------------------
    @model_validator(mode="after")
    def _unique_ids(self) -> "AgenticSystem":
        for label, items in [
            ("agent", self.agents),
            ("tool", self.tools),
            ("MCP server", self.mcp_servers),
            ("step", self.process.steps),
        ]:
            seen: set[str] = set()
            for item in items:
                if item.id in seen:
                    raise ValueError(f"duplicate {label} id '{item.id}'")
                seen.add(item.id)
        return self

    def well_formedness_errors(self) -> list[str]:
        """Checks a *derived* model can be executed: references resolve and
        every required state path is produced by an earlier step."""
        errors: list[str] = []
        if self.derivation is None:
            errors.append("model is not derived (no derivation record)")
        if self.llm is None and any(isinstance(s, AgentStep) for s in self.process.steps):
            errors.append("agent steps present but no LLM selected")
        for element in [*self.agents, *self.tools, *self.mcp_servers, *self.process.steps]:
            if element.presence is not None:
                errors.append(f"'{element.id}' still has a presence condition")

        agent_ids = {a.id for a in self.agents}
        tool_ids = {t.id for t in self.tools}
        server_ids = {s.id for s in self.mcp_servers}
        for tool in self.tools:
            if isinstance(tool.binding, McpBinding) and tool.binding.server not in server_ids:
                errors.append(f"tool '{tool.id}' uses unknown MCP server '{tool.binding.server}'")
        for agent in self.agents:
            for tool_id in agent.tools:
                if tool_id not in tool_ids:
                    errors.append(f"agent '{agent.id}' refers to unknown tool '{tool_id}'")

        available = set(self.process.inputs)
        for step in self.process.steps:
            if isinstance(step, AgentStep) and step.agent not in agent_ids:
                errors.append(f"step '{step.id}' uses unknown agent '{step.agent}'")
            if isinstance(step, ToolStep) and step.tool not in tool_ids:
                errors.append(f"step '{step.id}' uses unknown tool '{step.tool}'")
            for path, optional in step.references():
                if not optional and path.split(".")[0] not in available:
                    errors.append(
                        f"step '{step.id}' reads '{path}' but no earlier step produces it"
                    )
            if "${" in getattr(step, "prompt", ""):
                errors.append(f"step '{step.id}' has an unresolved parameter")
            if step.output:
                available.add(step.output)
        return errors


def _find(items: list[Any], item_id: str, label: str) -> Any:
    for item in items:
        if item.id == item_id:
            return item
    raise KeyError(f"unknown {label} '{item_id}'")
