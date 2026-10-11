"""Builds an executable LangGraph graph from a derived system model.

The runtime *interprets* the derived model instead of compiling it to code:
each process step becomes a graph node, chosen by the step's performer
(agent, tool or human). Because the model is read at start-up, a new
configuration only needs a new ``system.json``, not new code; this is the
hook for reconfiguration after deployment (models@run.time, Blair et al.
2009), which later slices will drive from the config service.

Human validation uses LangGraph interrupts: the run pauses, its state is
checkpointed, and it resumes with the validator's decision.
"""

from __future__ import annotations

import json
import operator
import re
import time
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from ..metamodel import AgentStep, AgenticSystem, HumanValidationStep, ToolStep
from ..metamodel.model import STATE_REF
from .llm import LLMClient, make_llm
from .tools import ToolGateway


class PolicyViolation(RuntimeError):
    pass


def _merge(left: dict | None, right: dict | None) -> dict:
    return {**(left or {}), **(right or {})}


class RunState(TypedDict, total=False):
    data: Annotated[dict[str, Any], _merge]
    trace: Annotated[list[dict[str, Any]], operator.add]
    status: str


@dataclass
class RunResult:
    status: str  # "completed", "rejected" or "waiting_for_validation"
    data: dict[str, Any]
    trace: list[dict[str, Any]] = field(default_factory=list)
    pending: dict[str, Any] | None = None  # what the validator must review


def check_policies(system: AgenticSystem) -> None:
    """Runtime guard, independent of the feature-model check: a derived model
    edited by hand must not send confidential data to a remote model."""
    if (system.policies.confidential_data and system.llm and system.llm.data_leaves_premises
            and not system.policies.data_processing_agreement):
        raise PolicyViolation(
            f"LLM provider '{system.llm.provider}' sends data off premises, but the system "
            "handles confidential data without a data processing agreement"
        )


class SystemRunner:
    def __init__(self, system: AgenticSystem, llm: LLMClient | None = None,
                 tools: ToolGateway | None = None):
        problems = system.well_formedness_errors()
        if problems:
            raise ValueError("system model is not executable:\n  - " + "\n  - ".join(problems))
        check_policies(system)
        self.system = system
        self.llm = llm or (make_llm(system.llm) if system.llm else None)
        self.tools = tools or ToolGateway(system)
        self.graph = self._build()

    # ---- public API --------------------------------------------------------
    def start(self, inputs: dict[str, Any], run_id: str = "run-1") -> RunResult:
        missing = [k for k in self.system.process.inputs if k not in inputs]
        if missing:
            raise ValueError(f"missing process inputs: {missing}")
        return self._invoke({"data": dict(inputs), "trace": []}, run_id)

    def resume(self, decision: dict[str, Any], run_id: str = "run-1") -> RunResult:
        """Continue a paused run with {"approved": bool, "comment": str,
        "revised": optional replacement of the reviewed artefact}."""
        return self._invoke(Command(resume=decision), run_id)

    # ---- graph construction ------------------------------------------------
    def _build(self):
        builder = StateGraph(RunState)
        steps = self.system.process.steps
        for step in steps:
            builder.add_node(step.id, self._node(step))
        builder.add_edge(START, steps[0].id)
        for step, nxt in zip(steps, [*[s.id for s in steps[1:]], END]):
            if isinstance(step, HumanValidationStep):
                builder.add_conditional_edges(
                    step.id,
                    lambda state, nxt=nxt: END if state.get("status") == "rejected" else nxt,
                    [nxt] if nxt == END else [nxt, END],
                )
            else:
                builder.add_edge(step.id, nxt)
        return builder.compile(checkpointer=InMemorySaver())

    def _node(self, step) -> Callable[[RunState], dict]:
        if isinstance(step, AgentStep):
            run = self._agent_step
        elif isinstance(step, ToolStep):
            run = self._tool_step
        else:
            run = self._validation_step

        def node(state: RunState) -> dict:
            started = time.perf_counter()
            update = run(step, state.get("data", {}))
            if self.system.policies.tracing:
                update["trace"] = [{
                    "step": step.id,
                    "kind": step.kind.value,
                    "performer": step.performer,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                }]
            return update

        return node

    def _agent_step(self, step: AgentStep, data: dict[str, Any]) -> dict:
        agent = self.system.agent(step.agent)
        system_prompt = f"You are the {agent.role}.\n{agent.instructions}"
        answer = self.llm.complete(system_prompt, render(step.prompt, data),
                                   step_id=step.id, json_mode=step.output_format == "json")
        value: Any = parse_json(answer, step.id) if step.output_format == "json" else answer.strip()
        return {"data": {step.output: value}} if step.output else {}

    def _tool_step(self, step: ToolStep, data: dict[str, Any]) -> dict:
        arguments = {name: resolve(path, data) for name, path in step.arguments.items()}
        arguments.update(step.constants)
        value = self.tools.call(step.tool, arguments)
        return {"data": {step.output: value}} if step.output else {}

    def _validation_step(self, step: HumanValidationStep, data: dict[str, Any]) -> dict:
        decision = interrupt({
            "step": step.id,
            "validator": step.validator,
            "instructions": step.instructions,
            "subject": step.subject,
            "content": resolve(step.subject, data),
        })
        update: dict[str, Any] = {"data": {f"{step.id}_decision": decision}}
        if decision.get("approved"):
            if decision.get("revised") is not None:
                update["data"][step.subject.split(".")[0]] = decision["revised"]
        else:
            update["status"] = "rejected"
        return update

    def _invoke(self, payload: Any, run_id: str) -> RunResult:
        config = {"configurable": {"thread_id": run_id}}
        state = self.graph.invoke(payload, config)
        interrupts = state.get("__interrupt__") or []
        if interrupts:
            return RunResult("waiting_for_validation", state.get("data", {}),
                             state.get("trace", []), interrupts[0].value)
        return RunResult(state.get("status") or "completed", state.get("data", {}),
                         state.get("trace", []))


# ---- helpers ----------------------------------------------------------------

_MISSING = object()


def resolve(path: str, data: dict[str, Any], default: Any = _MISSING) -> Any:
    value: Any = data
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif default is not _MISSING:
            return default
        else:
            raise KeyError(f"state has no value at '{path}'")
    return value


def render(template: str, data: dict[str, Any]) -> str:
    def replace(match: re.Match) -> str:
        raw = match.group(1)
        value = resolve(raw.rstrip("?"), data, default="(none)" if raw.endswith("?") else _MISSING)
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

    return STATE_REF.sub(replace, template)


def parse_json(text: str, step_id: str) -> Any:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"step '{step_id}' expected JSON from the LLM, got: {text[:200]}") from exc
