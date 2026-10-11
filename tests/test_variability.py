import pytest

from ai4automate.variability import DomainConfiguration, FeatureModel, holds, parse_expression
from ai4automate.variability.feature_model import to_text

from conftest import FEATURE_MODEL, REAL_ESTATE


@pytest.fixture(scope="module")
def fm() -> FeatureModel:
    return FeatureModel.load(FEATURE_MODEL)


def test_feature_model_is_consistent(fm):
    assert not fm.is_void()
    assert fm.dead_features() == []
    assert fm.count_configurations() == 64


@pytest.mark.parametrize("name", ["configuration.yaml", "configuration.stub.yaml"])
def test_shipped_real_estate_configurations_are_valid(fm, name):
    config = DomainConfiguration.load(REAL_ESTATE / name)
    result = fm.validate(config.features)
    assert result.valid, result.errors
    assert {"AgenticSystem", "LLM", "Autonomy"} <= set(result.features)  # ancestors added


def test_confidential_data_cannot_go_to_hosted_llm_without_agreement(fm):
    result = fm.validate(["Hosted", "Supervised", "ConfidentialData"])
    assert not result.valid
    assert result.errors == [
        "constraint violated: ConfidentialData => (!Hosted | DataProcessingAgreement)"
    ]
    assert fm.validate(["Hosted", "Supervised", "ConfidentialData", "DataProcessingAgreement"])


def test_confidential_data_requires_supervision(fm):
    result = fm.validate(["Local", "Autonomous", "ConfidentialData"])
    assert result.errors == ["constraint violated: ConfidentialData => Supervised"]


def test_tree_rules_are_reported(fm):
    assert "select exactly one of [Stub, Local, Hosted]" in fm.validate(
        ["Stub", "Local", "Supervised"]).errors[0]
    assert fm.validate(["Supervised"]).errors == ["'LLM' is mandatory under 'AgenticSystem'"]
    assert fm.validate(["Stub", "Supervised", "Blockchain"]).errors == [
        "unknown feature 'Blockchain'"
    ]


def test_llm_features_carry_provider_attributes(fm):
    assert fm.attributes("Local") == {"provider": "ollama", "data_leaves_premises": False}
    assert fm.attributes("Hosted")["data_leaves_premises"] is True


@pytest.mark.parametrize(
    "expression, chosen, expected",
    [
        ("Scheduling", {"Scheduling"}, True),
        ("!Scheduling", {"Scheduling"}, False),
        ("A | B & C", {"A"}, True),  # & binds tighter than |
        ("(A | B) & C", {"A"}, False),
        ("A => B", set(), True),
        ("A => B", {"A"}, False),
        ("A <=> B", {"A", "B"}, True),
    ],
)
def test_presence_conditions(expression, chosen, expected):
    assert holds(expression, chosen) is expected


def test_presence_condition_parsing(fm):
    assert to_text(parse_expression("A | B & !C")) == "A | (B & !C)"
    assert fm.check_expression("Scheduling & !Teleport") == ["Teleport"]
    with pytest.raises(ValueError):
        parse_expression("A & | B")
    assert holds(None, set())
