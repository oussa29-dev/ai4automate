import pytest

from ai4automate.generator import derive
from ai4automate.metamodel import LLMSpec
from ai4automate.runtime import PolicyViolation, SystemRunner, redact_pii

FULL = ["Stub", "Supervised", "ConfidentialData", "PIIRedaction", "Scheduling", "Tracing"]


@pytest.fixture
def runner(make_config):
    system, _ = derive(make_config(FULL))
    return SystemRunner(system)


def test_real_estate_process_runs_end_to_end(runner, request_text):
    result = runner.start({"request": request_text})

    # The run pauses for the agent's validation of the drafted reply.
    assert result.status == "waiting_for_validation"
    assert result.pending["validator"] == "real-estate agent"
    assert "P-105" in result.pending["content"]

    # Catalog (MCP) and scheduling (MCP) tools were really called.
    assert [p["id"] for p in result.data["candidates"]] == ["P-105", "P-101", "P-102"]
    assert set(result.data["visit_slots"]) == {"P-105", "P-101", "P-102"}

    # PII was redacted before any prompt reached the LLM.
    prompts = " ".join(call["prompt"] for call in runner.llm.calls)
    assert "claire.martin@example.org" not in prompts and "06 12 34 56 78" not in prompts
    assert "[EMAIL]" in prompts

    result = runner.resume({"approved": True, "comment": "ok"})
    assert result.status == "completed"
    assert result.data["reply"].startswith("Bonjour Madame Martin")
    assert [t["step"] for t in result.trace][-1] == "agent_review"
    assert len(result.trace) == 7


def test_rejected_reply_ends_the_process(runner, request_text):
    runner.start({"request": request_text})
    result = runner.resume({"approved": False, "comment": "too long"})
    assert result.status == "rejected"
    assert result.data["agent_review_decision"]["comment"] == "too long"


def test_validator_can_revise_the_reply(runner, request_text):
    runner.start({"request": request_text})
    result = runner.resume({"approved": True, "revised": "Bonjour, ..."})
    assert result.status == "completed"
    assert result.data["reply"] == "Bonjour, ..."


def test_autonomous_variant_runs_without_pause(make_config, request_text):
    system, _ = derive(make_config(["Stub", "Autonomous"]))
    runner = SystemRunner(system)
    result = runner.start({"request": request_text})
    assert result.status == "completed"
    assert result.trace == []  # Tracing not selected
    assert "claire.martin@example.org" in runner.llm.calls[0]["prompt"]  # no redaction


def test_runtime_guard_blocks_hand_edited_hosted_model(make_config):
    system, _ = derive(make_config(FULL))
    system.llm = LLMSpec(provider="anthropic", data_leaves_premises=True)
    with pytest.raises(PolicyViolation):
        SystemRunner(system)


def test_redact_pii():
    text = "Mail: a.b+c@example.fr, tel 06 12 34 56 78 or +33 6 12 34 56 78; budget 280 000 €"
    assert redact_pii(text) == "Mail: [EMAIL], tel [PHONE] or [PHONE]; budget 280 000 €"
