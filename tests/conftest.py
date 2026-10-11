from pathlib import Path

import pytest

from ai4automate.variability import DomainConfiguration

ROOT = Path(__file__).resolve().parents[1]
FEATURE_MODEL = ROOT / "variability" / "agentic_bpa.uvl"
REAL_ESTATE = ROOT / "domains" / "real_estate"


@pytest.fixture
def request_text() -> str:
    return (REAL_ESTATE / "examples" / "request.txt").read_text(encoding="utf-8")


@pytest.fixture
def make_config():
    """Builds a real-estate configuration with the given features (stub LLM
    answers included), so tests can derive other variants of the domain."""

    def make(features, **parameters):
        return DomainConfiguration(
            name="test-variant",
            feature_model=FEATURE_MODEL,
            domain_model=REAL_ESTATE / "process.yaml",
            features=list(features),
            parameters={"llm": {"responses": "stub_responses.yaml"}, **parameters},
            base_dir=REAL_ESTATE,
        )

    return make
