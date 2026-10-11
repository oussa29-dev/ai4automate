"""Model-to-model transformation: domain model + configuration -> derived system.

    1. validate the feature selection against the feature model (SAT);
    2. check the domain model only refers to existing features;
    3. prune every element whose presence condition is false (negative
       variability, superimposed-variants template approach);
    4. resolve ``${param}`` placeholders from the configuration;
    5. bind the LLM from the selected LLM feature (configuration knowledge
       stored as feature attributes, so this code names no provider);
    6. record the derivation (traceability) and check the result is
       well-formed before writing it.

Implemented as plain Python over Pydantic models rather than ATL: the
metamodel already lives in Python and the runtime consumes the output
directly. Czarnecki & Helsen (2006) class this as a direct-manipulation
M2M approach; the rules below map one-to-one to ATL rules if the project
later moves to Ecore.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..metamodel import AgenticSystem, Derivation, LLMSpec, McpBinding, Policies
from ..variability import DomainConfiguration, FeatureModel, holds

PARAM = re.compile(r"\$\{([A-Za-z_]\w*)\}")
LLM_PARAMETERS = "llm"  # reserved configuration key for the LLM binding


class DerivationError(Exception):
    def __init__(self, message: str, errors: list[str]):
        super().__init__(message + "".join(f"\n  - {e}" for e in errors))
        self.errors = errors


@dataclass
class DerivationReport:
    """What the transformation kept and removed; the raw material for the
    reuse metrics of the evaluation (RQ6)."""

    features: list[str]
    kept: dict[str, list[str]] = field(default_factory=dict)
    removed: dict[str, list[str]] = field(default_factory=dict)


def load_domain_model(path: str | Path) -> AgenticSystem:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return AgenticSystem.model_validate(data)


def derive(config: DomainConfiguration) -> tuple[AgenticSystem, DerivationReport]:
    fm = FeatureModel.load(config.resolve(config.feature_model))
    template = load_domain_model(config.resolve(config.domain_model))

    # 1. the configuration must be a valid product of the feature model
    result = fm.validate(config.features)
    if not result.valid:
        raise DerivationError(f"configuration '{config.name}' is invalid", result.errors)
    chosen = set(result.features)

    # 2. presence conditions must only use features of the feature model
    errors = []
    for element in _variable_elements(template):
        if element.presence:
            try:
                unknown = fm.check_expression(element.presence)
            except ValueError as exc:
                errors.append(f"'{element.id}': {exc}")
                continue
            errors += [f"'{element.id}' presence uses unknown feature '{n}'" for n in unknown]
    if errors:
        raise DerivationError("domain model does not match the feature model", errors)

    # 3. prune
    report = DerivationReport(features=result.features)
    system = _prune(template, chosen, report)

    # 4. parameters
    values = _parameter_values(template, config)
    system = AgenticSystem.model_validate(_substitute(system.model_dump(), values))

    # 5. LLM binding and policies
    system.llm = _bind_llm(fm, chosen, config)
    system.policies = Policies(
        confidential_data="ConfidentialData" in chosen,
        data_processing_agreement="DataProcessingAgreement" in chosen,
        tracing="Tracing" in chosen,
    )

    # 6. traceability + static check
    system.derivation = Derivation(
        domain=template.name,
        feature_model=Path(fm.source).name,
        features=result.features,
        parameters={k: v for k, v in values.items() if k != "domain_dir"},
    )
    problems = system.well_formedness_errors()
    if problems:
        raise DerivationError(f"derived system '{config.name}' is not well-formed", problems)
    return system, report


def write_artifacts(system: AgenticSystem, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "system.json"
    target.write_text(system.model_dump_json(indent=2), encoding="utf-8")
    return target


# ---------------------------------------------------------------------------

def _variable_elements(model: AgenticSystem) -> list[Any]:
    return [*model.mcp_servers, *model.tools, *model.agents, *model.process.steps]


def _prune(template: AgenticSystem, chosen: set[str], report: DerivationReport) -> AgenticSystem:
    model = template.model_copy(deep=True)

    def keep(items: list[Any]) -> list[Any]:
        kept = [item for item in items if holds(item.presence, chosen)]
        for item in kept:
            item.presence = None
        return kept

    model.process.steps = keep(model.process.steps)

    # Elements that no remaining step needs are dropped too, so the derived
    # system contains nothing the variant does not use.
    used_agents = {s.agent for s in model.process.steps if s.performer == "agent"}
    used_tools = {s.tool for s in model.process.steps if s.performer == "tool"}
    model.agents = [a for a in keep(model.agents) if a.id in used_agents]
    model.tools = [t for t in keep(model.tools) if t.id in used_tools]
    tool_ids = {t.id for t in model.tools}
    for agent in model.agents:
        agent.tools = [t for t in agent.tools if t in tool_ids]
    used_servers = {t.binding.server for t in model.tools if isinstance(t.binding, McpBinding)}
    model.mcp_servers = [s for s in keep(model.mcp_servers) if s.id in used_servers]

    for label, before, after in [
        ("steps", template.process.steps, model.process.steps),
        ("agents", template.agents, model.agents),
        ("tools", template.tools, model.tools),
        ("mcp_servers", template.mcp_servers, model.mcp_servers),
    ]:
        report.kept[label] = [i.id for i in after]
        report.removed[label] = [i.id for i in before if i.id not in set(report.kept[label])]
    return model


def _parameter_values(template: AgenticSystem, config: DomainConfiguration) -> dict[str, Any]:
    declared = {p.name: p.default for p in template.parameters}
    given = {k: v for k, v in config.parameters.items() if k != LLM_PARAMETERS}
    unknown = sorted(set(given) - set(declared))
    if unknown:
        raise DerivationError(
            f"configuration '{config.name}' sets undeclared parameters",
            [f"'{n}' is not a parameter of {template.name}" for n in unknown],
        )
    values = {**declared, **given}
    values["domain_dir"] = str(config.resolve(config.domain_model).parent)
    missing = [name for name, value in values.items() if value is None]
    if missing:
        raise DerivationError("parameters without value", missing)
    return values


def _substitute(node: Any, values: dict[str, Any]) -> Any:
    if isinstance(node, str):
        whole = PARAM.fullmatch(node)
        if whole:  # keep the type of a parameter used alone (e.g. an int)
            return _lookup(whole.group(1), values)
        return PARAM.sub(lambda m: str(_lookup(m.group(1), values)), node)
    if isinstance(node, dict):
        return {k: _substitute(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [_substitute(v, values) for v in node]
    return node


def _lookup(name: str, values: dict[str, Any]) -> Any:
    if name not in values:
        raise DerivationError("unknown parameter in domain model", [f"${{{name}}}"])
    return values[name]


def _bind_llm(fm: FeatureModel, chosen: set[str], config: DomainConfiguration) -> LLMSpec:
    bound = [f for f in fm.feature_names if f in chosen and "provider" in fm.attributes(f)]
    if len(bound) != 1:
        raise DerivationError("exactly one LLM provider feature must be selected", bound)
    attrs = fm.attributes(bound[0])
    options = dict(config.parameters.get(LLM_PARAMETERS) or {})
    model = options.pop("model", None)
    endpoint = options.pop("endpoint", None)
    # File references are inlined so the derived model is self-contained.
    for key, value in list(options.items()):
        if isinstance(value, str) and Path(value).suffix in {".yaml", ".yml", ".json"}:
            path = config.resolve(value)
            if path.exists():
                text = path.read_text(encoding="utf-8")
                options[key] = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    return LLMSpec(
        provider=attrs["provider"],
        data_leaves_premises=bool(attrs.get("data_leaves_premises", False)),
        model=model,
        endpoint=endpoint,
        options=options,
    )
