"""Offline, deterministic stand-in for an LLM ("demo" profile).

It lets the whole system (agents, tools, MCP, policy, human validation, traces)
run without any API key, and makes the tests reproducible. It answers with the
same JSON shapes a real model is asked for, using simple rules: keyword matching
for triage, one knowledge-base search for research, templates for writing.
It is not meant to write good e-mails: plug a real model for that.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from .llm import LLM, LLMResponse

_EN = {"the", "and", "you", "your", "please", "would", "could", "with", "what", "how", "is", "are", "for", "hello"}
_FR = {"le", "la", "les", "et", "vous", "votre", "pour", "avec", "est", "une", "des", "bonjour", "merci", "je"}


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _language(text: str) -> str:
    words = re.findall(r"[a-z]+", _plain(text))
    en = sum(w in _EN for w in words)
    fr = sum(w in _FR for w in words)
    return "en" if en > fr else "fr"


def _facts(notes: str) -> list[str]:
    """Turn the researcher's "- title : excerpt" notes back into readable paragraphs."""
    items: list[str] = []
    for line in notes.splitlines():
        if line.startswith("- "):
            items.append(line[2:].split(" : ", 1)[-1].strip())
        elif line.strip() and items:
            items[-1] += " " + line.strip()
    return items


class MockLLM(LLM):
    provider = "mock"

    def __init__(self, profile: dict[str, Any]):
        super().__init__(profile)
        self.model = "regles-demo"

    def complete(self, system, messages, *, role_type, ctx) -> LLMResponse:
        handler = getattr(self, f"_{role_type}", None)
        out = handler(ctx) if handler else {}
        text = json.dumps(out, ensure_ascii=False)
        prompt_chars = len(system) + sum(len(m["content"]) for m in messages)
        # Rough token estimate (~4 characters per token) so that the report has figures.
        return LLMResponse(text, prompt_chars // 4, len(text) // 4)

    # --- triage -----------------------------------------------------------------------
    def _classifier(self, ctx: dict[str, Any]) -> dict[str, Any]:
        email = ctx["email"]
        text = _plain(f"{email.get('subject', '')} {email.get('body', '')}")
        best, best_hits = "autre", 0
        for cat in ctx["categories"]:
            hits = sum(1 for kw in cat.get("mock_keywords", []) if _plain(kw) in text)
            if hits > best_hits:
                best, best_hits = cat["id"], hits
        no_reply = set(ctx["policies"].get("no_reply_categories", []))
        body = (email.get("body") or "").strip()
        sentences = re.split(r"(?<=[.!?])\s+", body.replace("\n", " "))
        questions = [s.strip() for s in sentences if s.strip().endswith("?")][:3]
        urgent = any(w in text for w in ("urgent", "au plus vite", "asap", "immediatement", "inadmissible"))
        return {
            "category": best,
            "needs_reply": best not in no_reply,
            "urgency": "haute" if urgent else "normale",
            "language": _language(body),
            "summary": (sentences[0] if sentences else "")[:160],
            "questions": questions,
            "confidence": 0.9 if best_hits >= 2 else 0.7 if best_hits == 1 else 0.4,
        }

    # --- research (ReAct) -------------------------------------------------------------
    def _researcher(self, ctx: dict[str, Any]) -> dict[str, Any]:
        email, triage = ctx["email"], ctx.get("triage") or {}
        pad = ctx.get("scratchpad") or []
        if not pad:
            query = " ".join([email.get("subject", "")] + (triage.get("questions") or [])) or email.get("body", "")
            return {"thought": "Je cherche dans la base de connaissances les informations demandées.",
                    "action": "search_knowledge", "args": {"query": query[:300]}}
        min_score = float((ctx.get("knowledge") or {}).get("min_score", 1.0))
        results = [r for s in pad if isinstance(s.get("observation"), list) for r in s["observation"]]
        results.sort(key=lambda r: -r.get("score", 0))
        top = results[0].get("score", 0) if results else 0
        # keep the best extract, and a second one only if it is nearly as relevant
        good = [r for r in results if r.get("score", 0) >= max(min_score, 0.75 * top)][:2]
        return {
            "thought": "J'ai assez d'éléments." if good else "La base ne contient pas la réponse.",
            "action": "finish",
            "notes": "\n".join(f"- {r['title']} : {r['excerpt']}" for r in good),
            "sources": [r["title"] for r in good],
            "answer_found": bool(good),
        }

    # --- writer -----------------------------------------------------------------------
    def _writer(self, ctx: dict[str, Any]) -> dict[str, Any]:
        email, triage = ctx["email"], ctx.get("triage") or {}
        research = ctx.get("research") or {}
        lang = triage.get("language", "fr")
        first = (email.get("from_name") or "").split(" ")[0]
        signature = (ctx["assistant"].get("signature") or "").strip()
        subject = email.get("subject", "")
        facts = "\n\n".join(_facts(research.get("notes") or ""))
        if lang == "en":
            parts = [f"Hello {first}," if first else "Hello,", f"Thank you for your message about \"{subject}\"."]
            if research.get("answer_found"):
                parts.append("Here is the relevant information (in French):\n\n" + facts)
            else:
                parts.append("I am forwarding your request to the right person, who will get back to you shortly.")
            parts.append("Best regards,\n" + signature)
        else:
            parts = [f"Bonjour {first}," if first else "Bonjour,",
                     f"Merci pour votre message concernant « {subject} »."]
            if triage.get("category") == "reclamation":
                parts.append("Nous sommes désolés pour la gêne occasionnée et prenons votre demande très au sérieux.")
            if research.get("answer_found"):
                parts.append("Voici les informations utiles :\n\n" + facts)
            else:
                parts.append("Je transmets votre demande à la personne compétente, "
                             "qui reviendra vers vous dans les plus brefs délais.")
            parts.append("N'hésitez pas à revenir vers nous pour toute autre question.\n\n" + signature)
        return {"subject": None, "body": "\n\n".join(parts)}

    # --- reviewer ---------------------------------------------------------------------
    def _reviewer(self, ctx: dict[str, Any]) -> dict[str, Any]:
        triage, research = ctx.get("triage") or {}, ctx.get("research") or {}
        body = (ctx.get("draft") or {}).get("body", "")
        issues, confidence = [], 0.92
        if not research.get("answer_found"):
            issues.append("La base de connaissances ne couvre pas la demande : la réponse reste générique.")
            confidence = 0.45
        if triage.get("language", "fr") != ctx["assistant"].get("default_language", "fr"):
            issues.append("Message dans une autre langue : le mode démo ne traduit pas, à vérifier.")
            confidence = min(confidence, 0.6)
        if triage.get("confidence", 1) < 0.6:
            issues.append("Catégorie incertaine.")
            confidence = min(confidence, 0.6)
        approved = len(body) > 40
        return {"approved": approved, "confidence": confidence, "issues": issues,
                "feedback": " ".join(issues) or "Réponse correcte et fondée sur la base de connaissances."}
