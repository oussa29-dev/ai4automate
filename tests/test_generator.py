import json

import pytest
import yaml

from ai4automate.generator import DerivationError, derive, write_artifacts
from ai4automate.metamodel import AgenticSystem, HumanValidationStep
from ai4automate.variability import DomainConfiguration

from conftest import REAL_ESTATE

FULL = ["Stub", "Supervised", "ConfidentialData", "PIIRedaction", "Scheduling", "Tracing"]


def step_ids(system):
    return [s.id for s in system.process.steps]


def test_full_variant_keeps_every_element(make_config):
    system, report = derive(make_config(FULL))
    assert system.well_formedness_errors() == []
    assert step_ids(system) == [
        "redact_request", "extract_criteria", "search_catalog", "shortlist",
        "propose_visits", "draft_reply", "agent_review",
    ]
    assert all(not removed for removed in report.removed.values())
    assert system.llm.provider == "stub" and "extract_criteria" in system.llm.options["responses"]
    assert system.policies.confidential_data and system.policies.tracing
    assert system.derivation.features[0] == "AgenticSystem"


def test_minimal_variant_prunes_optional_elements(make_config):
    system, report = derive(make_config(["Stub", "Autonomous"]))
    assert step_ids(system) == [
        "extract_criteria", "search_catalog", "shortlist", "draft_reply",
    ]
    assert report.removed["steps"] == ["redact_request", "propose_visits", "agent_review"]
    assert report.removed["tools"] == ["redact_pii", "propose_visit_slots"]
    assert not any(isinstance(s, HumanValidationStep) for s in system.process.steps)
    assert system.well_formedness_errors() == []  # {visit_slots?} is optional
    assert not system.policies.tracing


def test_parameters_are_resolved(make_config):
    system, _ = derive(make_config(FULL, agency_name="Immo Test", shortlist_size=2))
    assert system.agent("writer").role.endswith("for Immo Test")
    shortlist = next(s for s in system.process.steps if s.id == "shortlist")
    assert "at most 2 properties" in shortlist.prompt
    assert system.derivation.parameters["shortlist_size"] == 2
    assert system.mcp_servers[0].args[0].endswith("real_estate/mcp/catalog_server.py")


def test_shipped_local_variant_binds_ollama():
    system, _ = derive(DomainConfiguration.load(REAL_ESTATE / "configuration.yaml"))
    assert system.llm.provider == "ollama"
    assert system.llm.model == "llama3.1:8b"
    assert system.llm.data_leaves_premises is False


def test_invalid_configuration_is_rejected_before_derivation(make_config):
    with pytest.raises(DerivationError) as error:
        derive(make_config(["Hosted", "Supervised", "ConfidentialData"]))
    assert "ConfidentialData => (!Hosted | DataProcessingAgreement)" in str(error.value)


def test_undeclared_parameter_is_rejected(make_config):
    with pytest.raises(DerivationError, match="commission_rate"):
        derive(make_config(FULL, commission_rate=0.05))


def _variant_of_domain_model(tmp_path, make_config, edit):
    data = yaml.safe_load((REAL_ESTATE / "process.yaml").read_text(encoding="utf-8"))
    edit(data)
    model = tmp_path / "process.yaml"
    model.write_text(yaml.safe_dump(data), encoding="utf-8")
    config = make_config(FULL)
    return config.model_copy(update={"domain_model": model})


def test_presence_condition_must_use_known_features(tmp_path, make_config):
    def edit(data):
        data["process"]["steps"][0]["presence"] = "PIIRedaction & GDPRMode"

    with pytest.raises(DerivationError, match="unknown feature 'GDPRMode'"):
        derive(_variant_of_domain_model(tmp_path, make_config, edit))


def test_derived_model_must_be_well_formed(tmp_path, make_config):
    def edit(data):  # the reply now depends on a step that only exists with Scheduling
        data["process"]["steps"][5]["prompt"] += "\nSlots: {visit_slots}"

    derive(_variant_of_domain_model(tmp_path, make_config, edit))  # fine with Scheduling
    config = _variant_of_domain_model(tmp_path, make_config, edit)
    config = config.model_copy(update={"features": ["Stub", "Supervised"]})
    with pytest.raises(DerivationError, match="reads 'visit_slots'"):
        derive(config)


def test_artifact_round_trips(tmp_path, make_config):
    system, _ = derive(make_config(FULL))
    path = write_artifacts(system, tmp_path)
    reloaded = AgenticSystem.model_validate(json.loads(path.read_text(encoding="utf-8")))
    assert reloaded == system
