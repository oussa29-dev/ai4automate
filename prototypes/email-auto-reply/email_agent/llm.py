"""LLM used by the agents: a demo stand-in (no key) or any OpenAI-compatible server."""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata

import httpx


def plain(text: str) -> str:
    """Lowercase, without accents (used for keyword matching)."""
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def parse_json(text: str) -> dict:
    """Read the JSON object in a model answer, even if surrounded by text or ```json fences."""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        raise ValueError("no JSON object in the answer")
    return json.loads(match.group(0))


class OpenAICompatibleLLM:
    """Ollama, Groq, Gemini, OpenAI, Mistral... all speak the OpenAI chat API.
    Gemini: base_url https://generativelanguage.googleapis.com/v1beta/openai."""

    def __init__(self, cfg: dict):
        self.url = cfg["base_url"].rstrip("/") + "/chat/completions"
        self.model = cfg["model"]
        key = os.environ.get(cfg["api_key_env"]) if cfg.get("api_key_env") else None
        if cfg.get("api_key_env") and not key:
            raise RuntimeError(f"Mettez {cfg['api_key_env']} dans le fichier .env")
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    def complete(self, role: str, system: str, user: str, context: dict) -> str:
        for attempt in range(4):
            r = httpx.post(self.url, headers=self.headers, timeout=120, json={
                "model": self.model,
                "temperature": 0.2,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            })
            # free tiers (Gemini, Groq) limit requests per minute: wait and try again
            if r.status_code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(float(r.headers.get("retry-after") or 5 * 2 ** attempt))
                continue
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]


class DemoLLM:
    """Offline stand-in that follows simple rules, so the demo runs without any API key.

    It answers in the same JSON format as a real model. It shows how the system works,
    not the quality of a real model's replies.
    """

    def complete(self, role: str, system: str, user: str, context: dict) -> str:
        return json.dumps(getattr(self, role)(context), ensure_ascii=False)

    def triage(self, ctx: dict) -> dict:
        text = plain(ctx["email"]["subject"] + " " + ctx["email"]["body"])
        scores = {cat: sum(plain(k) in text for k in spec.get("keywords", []))
                  for cat, spec in ctx["categories"].items()}
        best = max(scores, key=scores.get)
        return {"category": best if scores[best] else "autre", "summary": ctx["email"]["subject"]}

    def writer(self, ctx: dict) -> dict:
        email, faq = ctx["email"], ctx["faq"]
        first_name = email.get("from_name", "").split(" ")[0]
        parts = [f"Bonjour {first_name},", f"Merci pour votre message « {email['subject']} »."]
        if ctx["triage"]["category"] == "reclamation":
            parts.append("Nous sommes désolés pour la gêne occasionnée.")
        if faq:
            parts.append("Voici les informations utiles :\n\n" + faq[0]["text"])  # best extract only
        else:
            parts.append("Je transmets votre demande à la bonne personne, qui vous répondra rapidement.")
        parts.append(ctx["signature"].strip())
        return {"body": "\n\n".join(parts)}

    def reviewer(self, ctx: dict) -> dict:
        if not ctx["faq"]:
            return {"approved": True, "confidence": 0.4, "comment": "La FAQ ne couvre pas la demande."}
        return {"approved": True, "confidence": 0.9, "comment": "Réponse fondée sur la FAQ."}


def create_llm(cfg: dict):
    return DemoLLM() if cfg.get("provider", "demo") == "demo" else OpenAICompatibleLLM(cfg)
