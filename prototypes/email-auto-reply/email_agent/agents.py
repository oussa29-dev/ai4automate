"""The four agents of the assistant.

Each agent = a role (system prompt from the configuration) + an LLM profile
(+ tools for the researcher). They exchange structured JSON through the shared
process state, never free text, so every hand-off can be checked and traced.

* triage     (classifier) : category, urgency, language, does it need a reply?
* research   (ReAct)      : decides which tool to call, observes, repeats, then summarizes
* writer                  : drafts the reply from the e-mail and the research notes
* reviewer   (critic)     : checks the draft, gives a confidence score and feedback
"""

from __future__ import annotations

import json
from typing import Any

from .config import Config, render
from .llm import LLMError, TracedLLM, create_llm, parse_json
from .tools import Gateway
from .tracing import Tracer


def _j(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _email_view(email: dict[str, Any]) -> dict[str, Any]:
    return {k: email.get(k) for k in ("from", "from_name", "subject", "date", "body")}


class Agent:
    role_type = "?"

    def __init__(self, name: str, config: Config, tracer: Tracer, llm: TracedLLM | None = None):
        self.name = name
        self.config = config
        self.spec = config.agent(name)
        self.llm = llm or create_llm(config.llm_profile(name), tracer)
        self.tracer = tracer

    def system_prompt(self) -> str:
        cats = "\n".join(f"- {c['id']} : {c.get('description', '')}" for c in self.config.categories)
        ctx = {
            "assistant": self.config.assistant,
            "categories": cats,
            "policies": self.config.policies,
        }
        return render(self.spec.get("prompt", ""), ctx).strip()

    def mock_ctx(self, state: dict[str, Any], **extra: Any) -> dict[str, Any]:
        """Context handed to the provider. Real LLMs ignore it; the offline mock uses it."""
        return {
            **state,
            **extra,
            "categories": self.config.categories,
            "assistant": self.config.assistant,
            "policies": self.config.policies,
            "knowledge": self.config.section("knowledge"),
        }

    def ask_json(self, user: str, ctx: dict[str, Any]) -> dict[str, Any]:
        """One LLM call expecting JSON; one corrective retry if the output is not valid JSON."""
        messages = [{"role": "user", "content": user}]
        resp = self.llm.complete(self.system_prompt(), messages, agent=self.name, role_type=self.role_type, ctx=ctx)
        try:
            return parse_json(resp.text)
        except ValueError:
            messages += [
                {"role": "assistant", "content": resp.text},
                {"role": "user", "content": "Ta réponse n'est pas un objet JSON valide. "
                                            "Renvoie uniquement l'objet JSON demandé, sans texte autour."},
            ]
            resp = self.llm.complete(self.system_prompt(), messages, agent=self.name, role_type=self.role_type,
                                     ctx=ctx)
            return parse_json(resp.text)


def _clamp(x: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return default


class TriageAgent(Agent):
    role_type = "classifier"

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        user = (
            "E-mail reçu :\n" + _j(_email_view(state["email"]))
            + "\n\nMessages précédents de la conversation :\n" + _j(state.get("thread") or [])
        )
        try:
            out = self.ask_json(user, self.mock_ctx(state))
        except (ValueError, LLMError) as exc:
            # Fail safe: an e-mail we cannot classify goes to a human.
            return {"category": "autre", "needs_reply": True, "urgency": "normale", "language": "fr",
                    "summary": "", "questions": [], "confidence": 0.0, "error": str(exc)}
        category = out.get("category")
        if category not in self.config.category_ids:
            category = "autre"
        return {
            "category": category,
            "needs_reply": bool(out.get("needs_reply", True)),
            "urgency": out.get("urgency", "normale"),
            "language": (out.get("language") or "fr")[:2].lower(),
            "summary": out.get("summary", ""),
            "questions": list(out.get("questions") or [])[:5],
            "confidence": _clamp(out.get("confidence"), 0.5),
        }


class ResearchAgent(Agent):
    """ReAct loop: Thought -> Action (tool call) -> Observation, until 'finish'."""

    role_type = "researcher"

    def __init__(self, name: str, config: Config, tracer: Tracer, gateway: Gateway, llm: TracedLLM | None = None):
        super().__init__(name, config, tracer, llm)
        self.gateway = gateway
        self.allowed = self.spec.get("tools", ["search_knowledge"])
        self.max_steps = int(self.spec.get("max_steps", 3))

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        tools = self.gateway.describe(self.allowed)
        scratchpad: list[dict[str, Any]] = []
        for step in range(self.max_steps):
            last = step == self.max_steps - 1
            user = (
                "E-mail à traiter :\n" + _j(_email_view(state["email"]))
                + "\n\nRésultat du tri :\n" + _j(state.get("triage"))
                + "\n\nOutils disponibles :\n" + _j(tools)
                + "\n\nÉtapes déjà réalisées (pensée, action, observation) :\n" + _j(scratchpad)
                + ("\n\nC'est ta dernière étape : termine avec l'action \"finish\"." if last else "")
            )
            try:
                out = self.ask_json(user, self.mock_ctx(state, scratchpad=scratchpad))
            except (ValueError, LLMError) as exc:
                scratchpad.append({"error": str(exc)})
                break
            action = out.get("action")
            if action == "finish":
                return {
                    "notes": out.get("notes", ""),
                    "sources": list(out.get("sources") or []),
                    "answer_found": bool(out.get("answer_found")),
                    "steps": scratchpad,
                }
            args = out.get("args") or {}
            if action not in self.allowed:
                observation: Any = {"error": f"Outil '{action}' non autorisé. Outils permis : {self.allowed}"}
            else:
                if action == "get_thread":
                    args = {"message_id": state["email"]["id"]}
                try:
                    observation = self.gateway.call(action, **args)
                except Exception as exc:  # noqa: BLE001 - reported to the agent as an observation
                    observation = {"error": f"{type(exc).__name__}: {exc}"}
            scratchpad.append({"thought": out.get("thought", ""), "action": action, "args": args,
                               "observation": observation})
        # No explicit finish: keep what was observed, but do not claim an answer was found.
        notes = "\n".join(
            f"- {r.get('title')}: {r.get('excerpt')}"
            for s in scratchpad if isinstance(s.get("observation"), list)
            for r in s["observation"] if isinstance(r, dict) and "excerpt" in r
        )
        return {"notes": notes, "sources": [], "answer_found": False, "steps": scratchpad}


class WriterAgent(Agent):
    role_type = "writer"

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        user = (
            "E-mail auquel répondre :\n" + _j(_email_view(state["email"]))
            + "\n\nConversation précédente :\n" + _j(state.get("thread") or [])
            + "\n\nRésultat du tri :\n" + _j(state.get("triage"))
            + "\n\nInformations trouvées par l'agent de recherche :\n" + _j(
                {k: (state.get("research") or {}).get(k) for k in ("notes", "sources", "answer_found")})
        )
        if state.get("review") and state.get("draft"):
            user += ("\n\nTon brouillon précédent :\n" + state["draft"].get("body", "")
                     + "\n\nRemarques du relecteur à prendre en compte :\n" + _j(state["review"]))
        try:
            out = self.ask_json(user, self.mock_ctx(state))
        except (ValueError, LLMError) as exc:
            return {"subject": None, "body": "", "error": str(exc)}
        return {"subject": out.get("subject") or None, "body": (out.get("body") or "").strip()}


class ReviewerAgent(Agent):
    role_type = "reviewer"

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        user = (
            "E-mail reçu :\n" + _j(_email_view(state["email"]))
            + "\n\nRésultat du tri :\n" + _j(state.get("triage"))
            + "\n\nInformations disponibles (seule source autorisée pour les faits) :\n" + _j(
                {k: (state.get("research") or {}).get(k) for k in ("notes", "sources", "answer_found")})
            + "\n\nBrouillon de réponse à relire :\n" + (state.get("draft") or {}).get("body", "")
        )
        if not (state.get("draft") or {}).get("body"):
            return {"approved": False, "confidence": 0.0, "issues": ["Brouillon vide"], "feedback": ""}
        try:
            out = self.ask_json(user, self.mock_ctx(state))
        except (ValueError, LLMError) as exc:
            return {"approved": False, "confidence": 0.0, "issues": [f"Relecture impossible : {exc}"],
                    "feedback": ""}
        return {
            "approved": bool(out.get("approved")),
            "confidence": _clamp(out.get("confidence")),
            "issues": list(out.get("issues") or []),
            "feedback": out.get("feedback", ""),
        }
