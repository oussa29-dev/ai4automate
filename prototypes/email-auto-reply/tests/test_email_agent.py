"""End-to-end and unit tests. They use the offline "demo" LLM, so they need no key or network."""

from __future__ import annotations

import copy
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

import pytest

from email_agent.config import load_config, render
from email_agent.knowledge import KnowledgeBase
from email_agent.llm import LLM, LLMResponse, TracedLLM, parse_json
from email_agent.mailbox import build_reply
from email_agent.tools import ToolBox, create_gateway
from email_agent.workflow import PENDING_LABEL, EmailAssistant, autonomy_decision, screen_sender

ROOT = Path(__file__).resolve().parent.parent

EXPECTED = {
    "01-horaires-python": "envoye_auto",
    "02-tarif-data-science": "envoye_auto",
    "03-attestation": "envoye_auto",
    "04-reclamation-remboursement": PENDING_LABEL,  # complaints always go to a human
    "05-newsletter": "ignore_expediteur_automatique",  # robot sender, never answered
    "06-spam": "sans_reponse_spam",
    "07-partenariat": PENDING_LABEL,  # not covered by the knowledge base -> low confidence
    "08-english-online-course": PENDING_LABEL,  # foreign language in demo mode -> low confidence
    "09-suivi-inscription": "envoye_auto",
}


@pytest.fixture
def config(tmp_path):
    cfg = load_config(ROOT / "config.yaml", llm_profile="demo")
    cfg.raw = copy.deepcopy(cfg.raw)
    cfg.raw["runtime"] = {"path": str(tmp_path / "runtime")}
    cfg.raw["tools"] = {"transport": "local"}
    return cfg


def run_all(config):
    assistant = EmailAssistant(config)
    try:
        return assistant, {r["email_id"]: r["label"] for r in assistant.process_inbox()}
    except Exception:
        assistant.close()
        raise


def sent_body(config, email_id: str) -> str:
    path = config.runtime_dir / "mailbox" / "sent" / f"{email_id}.eml"
    msg = message_from_bytes(path.read_bytes(), policy=default_policy)
    return msg.get_content()


def test_demo_inbox_end_to_end(config):
    assistant, labels = run_all(config)
    assistant.close()
    assert labels == EXPECTED
    sent = sorted(p.stem for p in (config.runtime_dir / "mailbox" / "sent").glob("*.eml"))
    assert sent == sorted(k for k, v in EXPECTED.items() if v == "envoye_auto")
    body = sent_body(config, "01-horaires-python")
    assert "9 h 00" in body and "Bonjour Amel" in body
    # a second run finds nothing new
    assistant = EmailAssistant(config)
    assert assistant.process_inbox() == []
    assistant.close()


def test_human_validation_edit_reject_and_resume_after_restart(config):
    assistant, _ = run_all(config)
    assistant.close()  # simulate a restart: the pending state must survive in SQLite

    assistant = EmailAssistant(config)
    assert {p["email_id"] for p in assistant.pending()} == {k for k, v in EXPECTED.items() if v == PENDING_LABEL}
    edited = "Bonjour,\n\nTexte corrigé par la personne responsable.\n\nCordialement"
    assert assistant.resume("04-reclamation-remboursement", {"action": "edit", "body": edited})["label"] \
        == "envoye_valide"
    assert assistant.resume("07-partenariat", {"action": "reject"})["label"] == "rejete_par_humain"
    assert assistant.resume("08-english-online-course", {"action": "approve"})["label"] == "envoye_valide"
    assert assistant.pending() == []
    assistant.close()

    assert "Texte corrigé" in sent_body(config, "04-reclamation-remboursement")
    assert not (config.runtime_dir / "mailbox" / "sent" / "07-partenariat.eml").exists()
    sent = message_from_bytes(
        (config.runtime_dir / "mailbox" / "sent" / "04-reclamation-remboursement.eml").read_bytes(),
        policy=default_policy)
    assert sent["In-Reply-To"] == "<04-reclamation-remboursement@demo.local>"
    assert sent["Auto-Submitted"] == "auto-replied"


def test_supervised_level_sends_nothing_alone(config):
    config.raw["policies"]["autonomy"] = "supervised"
    assistant, labels = run_all(config)
    assistant.close()
    assert "envoye_auto" not in labels.values()
    assert labels["05-newsletter"] == "ignore_expediteur_automatique"
    assert labels["01-horaires-python"] == PENDING_LABEL


def test_draft_mode_never_sends(config):
    config.raw["policies"]["on_approval"] = "draft"
    assistant, labels = run_all(config)
    assistant.close()
    assert labels["01-horaires-python"] == "brouillon_auto"
    assert not list((config.runtime_dir / "mailbox" / "sent").glob("*.eml"))
    assert (config.runtime_dir / "mailbox" / "drafts" / "01-horaires-python.eml").exists()


def test_autonomy_policy_rules(config):
    policies = config.policies
    base = {
        "triage": {"category": "demande_information", "urgency": "normale"},
        "review": {"approved": True, "confidence": 0.95},
        "draft": {"body": "Bonjour, voici les horaires."},
    }
    assert autonomy_decision(base, policies)["route"] == "auto"
    card = {**base, "draft": {"body": "Votre carte 4970 1012 3456 7890 a été débitée."}}
    assert autonomy_decision(card, policies)["route"] == "human"
    low = {**base, "review": {"approved": True, "confidence": 0.5}}
    assert autonomy_decision(low, policies)["route"] == "human"
    complaint = {**base, "triage": {"category": "reclamation"}}
    decision = autonomy_decision(complaint, {**policies, "autonomy": "autonomous"})
    assert decision["route"] == "human" and any("reclamation" in r for r in decision["reasons"])
    rejected = {**base, "review": {"approved": False, "confidence": 0.95}}
    assert autonomy_decision(rejected, policies)["route"] == "human"


def test_never_answer_robots(config):
    never = config.policies["never_reply_to"]
    assert screen_sender({"from": "no-reply@service.example"}, never)["automated"]
    assert screen_sender({"from": "a@b.example", "headers": {"auto_submitted": "auto-replied"}}, never)["automated"]
    assert screen_sender({"from": "a@b.example", "headers": {"precedence": "bulk"}}, never)["automated"]
    assert not screen_sender({"from": "amel@exemple.dz", "headers": {}}, never)["automated"]
    toolbox = ToolBox(config)
    with pytest.raises(PermissionError):
        toolbox.call("send_reply", message_id="05-newsletter", body="Merci")


class GarbageLLM(LLM):
    provider = "garbage"

    def complete(self, system, messages, *, role_type, ctx):
        return LLMResponse("je ne sais pas répondre en JSON")


def test_llm_failure_falls_back_to_human(config):
    assistant = EmailAssistant(config)
    broken = TracedLLM(GarbageLLM({"name": "garbage"}), assistant.tracer)
    for agent in assistant.agents.values():
        agent.llm = broken
    result = assistant.process_email("01-horaires-python")
    assistant.close()
    assert result["label"] == PENDING_LABEL
    assert result["payload"]["category"] == "autre"


def test_parse_json_tolerates_wrapping():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Voici : {"a": {"b": "x}"}} fin') == {"a": {"b": "x}"}}
    with pytest.raises(ValueError):
        parse_json("pas de json")


def test_knowledge_search_ranks_relevant_section_first():
    kb = KnowledgeBase(ROOT / "data" / "knowledge")
    top = kb.search("horaires formation Python débutants")[0]
    assert "Python pour débutants" in top["title"]
    assert kb.search("duplicata attestation")[0]["title"].endswith("Attestation de formation")


def test_thread_history_is_loaded(config):
    toolbox = ToolBox(config)
    thread = toolbox.call("get_thread", message_id="09-suivi-inscription")
    assert [m["id"] for m in thread] == ["h1-demande-inscription", "h2-reponse-inscription"]


def test_render_placeholders():
    assert render("Bonjour {{ a.b }} {{missing}}!", {"a": {"b": "Amel"}}) == "Bonjour Amel !"


def test_build_reply_threading():
    original = {"from": "x@y.example", "subject": "Re: Question", "message_id": "<m2@y>", "references": "<m1@y>"}
    msg = build_reply(original, "Merci", "me@z.example")
    assert msg["Subject"] == "Re: Question"
    assert msg["References"] == "<m1@y> <m2@y>"
    assert msg["To"] == "x@y.example"


def test_tools_over_mcp(config):
    config.raw["tools"] = {"transport": "mcp"}
    gateway = create_gateway(config)
    try:
        names = {t["name"] for t in gateway.describe()}
        assert {"search_knowledge", "send_reply", "get_thread"} <= names
        unread = gateway.call("list_unread")
        assert len(unread) == len(EXPECTED)
        results = gateway.call("search_knowledge", query="attestation duplicata")
        assert results and "Attestation" in results[0]["title"]
    finally:
        gateway.close()


def test_openai_compatible_provider_against_fake_server(config):
    """Exercises the real HTTP provider code with a local fake OpenAI-compatible server."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    answers = {
        "agent de tri": {"category": "demande_information", "needs_reply": True, "urgency": "normale",
                         "language": "fr", "summary": "Horaires", "questions": ["Horaires ?"], "confidence": 0.9},
        "agent de recherche": None,  # depends on the step, see below
        "agent de rédaction": {"subject": None, "body": "Bonjour Amel,\n\nLa formation a lieu de 9 h à 17 h."},
        "agent relecteur": {"approved": True, "confidence": 0.9, "issues": [], "feedback": ""},
    }
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - http.server API
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(payload)
            system, user = payload["messages"][0]["content"], payload["messages"][-1]["content"]
            role = next(k for k in answers if k in system.splitlines()[0])  # "Tu es l'agent ..."
            out = answers[role]
            if role == "agent de recherche":
                out = ({"thought": "je cherche", "action": "search_knowledge", "args": {"query": "horaires python"}}
                       if '"observation"' not in user else
                       {"thought": "ok", "action": "finish", "notes": "9 h - 17 h", "sources": ["x"],
                        "answer_found": True})
            body = json.dumps({"choices": [{"message": {"content": "```json\n" + json.dumps(out) + "\n```"}}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        config.raw["llm"]["profiles"]["fake"] = {"provider": "openai_compatible", "model": "fake",
                                                 "base_url": f"http://127.0.0.1:{server.server_port}/v1"}
        config.llm_profile_override = "fake"
        assistant = EmailAssistant(config)
        result = assistant.process_email("01-horaires-python")
        assistant.close()
    finally:
        server.shutdown()
    assert result["label"] == "envoye_auto"
    assert "9 h à 17 h" in sent_body(config, "01-horaires-python")
    assert len(seen) == 5  # triage, 2 research steps, writer, reviewer
    assert "FormaPro" in seen[0]["messages"][0]["content"]  # prompt rendered from the configuration


def test_parse_real_message_and_imap_config_errors(monkeypatch):
    from email_agent.mailbox import ImapSmtpMailbox, parse_message

    raw = (
        "From: =?utf-8?q?Amel_Benali?= <amel@exemple.dz>\r\n"
        "To: contact@formapro.example\r\n"
        "Subject: =?utf-8?q?Question_sur_les_horaires?=\r\n"
        "Date: Tue, 24 Nov 2026 08:12:00 +0100\r\n"
        "Message-ID: <abc@exemple.dz>\r\n"
        "List-Unsubscribe: <https://x.example/u>\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n\r\n"
        "Bonjour, quels sont les horaires ?\r\n"
    ).encode()
    msg = parse_message(raw, "42")
    assert msg["from"] == "amel@exemple.dz" and msg["from_name"] == "Amel Benali"
    assert msg["subject"] == "Question sur les horaires"
    assert msg["headers"]["list_unsubscribe"]
    assert msg["body"].startswith("Bonjour")

    monkeypatch.delenv("EMAIL_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="password"):
        ImapSmtpMailbox({"imap_host": "imap.example", "smtp_host": "smtp.example", "username_env": "U",
                         "password_env": "EMAIL_PASSWORD"})
