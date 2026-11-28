"""Tests with the demo LLM: no network, no API key."""

from pathlib import Path

import pytest

from email_agent.agents import search_faq
from email_agent.llm import parse_json
from email_agent.workflow import load_config, process_inbox

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def config(tmp_path):
    cfg = load_config(ROOT / "config.yaml")
    cfg["output"] = tmp_path
    return cfg


def results(rows):
    return {r["id"]: r["result"] for r in rows}


def test_demo_inbox(config):
    asked = []

    def human(payload):
        asked.append(payload["email"]["subject"])
        return {"action": "approve"}

    assert results(process_inbox(config, human)) == {
        "01-horaires-python": "envoye_auto",
        "02-tarif-data-science": "envoye_auto",
        "03-reclamation-remboursement": "envoye_apres_validation",  # complaints: always a human
        "04-newsletter": "ignore_robot",  # never answer robots
        "05-spam": "ignore_spam",
        "06-partenariat": "envoye_apres_validation",  # not in the FAQ: low confidence
    }
    assert len(asked) == 2
    reply = (config["output"] / "sent" / "01-horaires-python.eml").read_text(encoding="utf-8")
    assert "9 h 00" in reply and "Bonjour Amel" in reply
    assert process_inbox(config, human) == []  # already processed


def test_human_can_edit_or_reject(config):
    answers = {"Formation annulée : je demande un remboursement": {"action": "edit", "body": "Texte corrigé."},
               "Proposition de partenariat": {"action": "reject"}}
    rows = results(process_inbox(config, lambda p: answers[p["email"]["subject"]]))
    assert rows["06-partenariat"] == "rejete"
    assert not (config["output"] / "sent" / "06-partenariat.eml").exists()
    assert "Texte corrigé." in (config["output"] / "sent" / "03-reclamation-remboursement.eml").read_text("utf-8")


def test_broken_llm_goes_to_human(config):
    class BrokenLLM:
        def complete(self, *args):
            return "pas de JSON ici"

    rows = process_inbox(config, lambda p: {"action": "reject"}, llm=BrokenLLM())
    # nothing is sent on its own; robots are still ignored by the rule
    assert {r["result"] for r in rows} == {"rejete", "ignore_robot"}


def test_faq_search():
    faq = ROOT / "data" / "faq.md"
    assert search_faq(faq, "horaires de la formation Python pour débutants")[0]["title"] == "Python pour débutants"
    assert search_faq(faq, "partenariat plateforme rendez-vous") == []


def test_parse_json():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json("rien")
