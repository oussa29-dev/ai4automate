"""The e-mail reply process, orchestrated with LangGraph.

    load ─► screen ─┬─(automated sender)──────────────────────────────────────► close
                    └► triage ─┬─(no reply needed)──────────────────────────────► close
                               └► research ─► write ─► review ─┬─(revise)─► write
                                                               └► autonomy_gate
                     autonomy_gate ─┬─(auto)──────────────────► deliver ─► close
                                    └─(human)─► human_validation ─┬─(approve/edit)─► deliver
                                                                  └─(reject)────────► close

* Agents (LLM) : triage, research, write, review.
* Deterministic steps (rules, no LLM): screen (anti mail-loop), autonomy_gate (policy), deliver, close.
* human_validation pauses the graph with LangGraph's ``interrupt()``; the state is saved in
  SQLite, so the person can validate later (``python -m email_agent review``), even after a restart.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .agents import ResearchAgent, ReviewerAgent, TriageAgent, WriterAgent
from .config import Config
from .tools import Gateway, create_gateway, find_blocked, is_automated_address
from .tracing import Tracer

PENDING_LABEL = "en_attente_validation"


class EmailState(TypedDict, total=False):
    email_id: str
    email: dict[str, Any]
    thread: list[dict[str, Any]]
    screen: dict[str, Any]
    triage: dict[str, Any]
    research: dict[str, Any]
    draft: dict[str, Any]
    review: dict[str, Any]
    revisions: int
    decision: dict[str, Any]
    human: dict[str, Any]
    delivery: dict[str, Any]
    outcome: dict[str, Any]


def screen_sender(email: dict[str, Any], never_reply_to: list[str]) -> dict[str, Any]:
    """Never answer robots: avoids mail loops and replies to newsletters (RFC 3834 headers)."""
    headers = email.get("headers") or {}
    if is_automated_address(email.get("from", ""), never_reply_to):
        return {"automated": True, "reason": f"adresse automatique ({email.get('from')})"}
    auto = (headers.get("auto_submitted") or "").lower()
    if auto and auto != "no":
        return {"automated": True, "reason": f"en-tête Auto-Submitted: {auto}"}
    if headers.get("list_unsubscribe"):
        return {"automated": True, "reason": "liste de diffusion (List-Unsubscribe)"}
    if (headers.get("precedence") or "").lower() in {"bulk", "list", "junk"}:
        return {"automated": True, "reason": f"Precedence: {headers.get('precedence')}"}
    return {"automated": False, "reason": ""}


def autonomy_decision(state: EmailState, policies: dict[str, Any]) -> dict[str, Any]:
    """Decide whether the reply may leave without a human. Returns route + reasons."""
    level = policies.get("autonomy", "supervised")
    triage, review, draft = state.get("triage", {}), state.get("review", {}), state.get("draft", {})
    category = triage.get("category")
    confidence = review.get("confidence", 0.0)
    min_conf = float(policies.get("min_confidence", 0.8))
    reasons = []
    if level == "supervised":
        reasons.append("niveau d'autonomie « supervised » : toute réponse est validée par un humain")
    if not review.get("approved"):
        reasons.append("le relecteur n'a pas approuvé le brouillon")
    if category in policies.get("always_human_categories", []):
        reasons.append(f"la catégorie « {category} » exige toujours une validation humaine")
    if level == "semi_autonomous" and category not in policies.get("auto_send_categories", []):
        reasons.append(f"la catégorie « {category} » n'est pas autorisée en envoi automatique")
    if level in ("semi_autonomous", "autonomous") and confidence < min_conf:
        reasons.append(f"confiance {confidence:.2f} < seuil {min_conf:.2f}")
    if policies.get("urgent_to_human") and triage.get("urgency") == "haute":
        reasons.append("message urgent")
    for pattern in find_blocked(draft.get("body", ""), policies.get("blocked_patterns", [])):
        reasons.append(f"contenu sensible détecté (motif {pattern!r})")
    return {"route": "human" if reasons else "auto", "level": level, "reasons": reasons,
            "confidence": confidence}


def build_graph(config: Config, gateway: Gateway, tracer: Tracer, agents: dict[str, Any]):
    policies = config.policies
    max_revisions = int(policies.get("max_revisions", 1))

    def traced(name: str, fn: Callable[[EmailState], dict[str, Any]]):
        def node(state: EmailState) -> dict[str, Any]:
            with tracer.span("step", step=name) as ev:
                update = fn(state)
                if name == "triage":
                    ev["category"] = update["triage"].get("category")
                return update
        return node

    def load(state):
        mid = state["email_id"]
        return {"email": gateway.call("get_message", message_id=mid),
                "thread": gateway.call("get_thread", message_id=mid)}

    def screen(state):
        return {"screen": screen_sender(state["email"], policies.get("never_reply_to", []))}

    def triage(state):
        return {"triage": agents["triage"].run(state)}

    def research(state):
        return {"research": agents["research"].run(state)}

    def write(state):
        revisions = state.get("revisions", 0) + (1 if state.get("draft") else 0)
        return {"draft": agents["writer"].run(state), "revisions": revisions}

    def review(state):
        return {"review": agents["reviewer"].run(state)}

    def gate(state):
        decision = autonomy_decision(state, policies)
        tracer.event("decision", route=decision["route"], reasons=decision["reasons"])
        return {"decision": decision}

    def human_validation(state):
        answer = interrupt({
            "email_id": state["email_id"],
            "from": state["email"].get("from"),
            "subject": state["email"].get("subject"),
            "body": state["email"].get("body"),
            "category": state["triage"].get("category"),
            "draft": state["draft"].get("body"),
            "review": state["review"],
            "reasons": state["decision"]["reasons"],
        })
        action = (answer or {}).get("action", "reject")
        body = (answer or {}).get("body") or state["draft"].get("body")
        tracer.event("human", action=action, edited=action == "edit")
        return {"human": {"action": action, "body": body, "comment": (answer or {}).get("comment")}}

    def deliver(state):
        body = (state.get("human") or {}).get("body") or state["draft"]["body"]
        subject = state["draft"].get("subject")
        mode = policies.get("on_approval", "send")
        tool = "send_reply" if mode == "send" else "save_draft"
        return {"delivery": gateway.call(tool, message_id=state["email_id"], body=body, subject=subject)}

    def close(state):
        if state.get("screen", {}).get("automated"):
            label = "ignore_expediteur_automatique"
        elif state.get("delivery"):
            kind = "envoye" if state["delivery"].get("status") == "sent" else "brouillon"
            label = f"{kind}_{'auto' if state['decision']['route'] == 'auto' else 'valide'}"
        elif (state.get("human") or {}).get("action") == "reject":
            label = "rejete_par_humain"
        else:
            label = f"sans_reponse_{state.get('triage', {}).get('category', 'inconnu')}"
        gateway.call("mark_processed", message_id=state["email_id"], label=label)
        tracer.event("outcome", label=label)
        return {"outcome": {"label": label}}

    g = StateGraph(EmailState)
    for name, fn in [("load", load), ("screen", screen), ("triage", triage), ("research", research),
                     ("write", write), ("review", review), ("autonomy_gate", gate),
                     ("human_validation", human_validation), ("deliver", deliver), ("close", close)]:
        g.add_node(name, traced(name, fn))

    no_reply = set(policies.get("no_reply_categories", []))
    g.add_edge(START, "load")
    g.add_edge("load", "screen")
    g.add_conditional_edges("screen", lambda s: "close" if s["screen"]["automated"] else "triage",
                            ["close", "triage"])
    g.add_conditional_edges(
        "triage",
        lambda s: "close" if (not s["triage"]["needs_reply"] or s["triage"]["category"] in no_reply) else "research",
        ["close", "research"])
    g.add_edge("research", "write")
    g.add_edge("write", "review")
    g.add_conditional_edges(
        "review",
        lambda s: "write" if (not s["review"]["approved"] and s.get("revisions", 0) < max_revisions
                              and s["draft"].get("body")) else "autonomy_gate",
        ["write", "autonomy_gate"])
    g.add_conditional_edges("autonomy_gate", lambda s: "deliver" if s["decision"]["route"] == "auto"
                            else "human_validation", ["deliver", "human_validation"])
    g.add_conditional_edges("human_validation", lambda s: "close" if s["human"]["action"] == "reject"
                            else "deliver", ["deliver", "close"])
    g.add_edge("deliver", "close")
    g.add_edge("close", END)
    return g


AskFn = Callable[[dict[str, Any]], dict[str, Any] | None]


class EmailAssistant:
    """Runs the process on every unread e-mail and manages pending human validations."""

    def __init__(self, config: Config, tracer: Tracer | None = None, gateway: Gateway | None = None):
        self.config = config
        self.tracer = tracer or Tracer(config.runtime_dir / "trace.jsonl")
        self.gateway = gateway or create_gateway(config, self.tracer)
        self.agents = {
            "triage": TriageAgent("triage", config, self.tracer),
            "research": ResearchAgent("research", config, self.tracer, self.gateway),
            "writer": WriterAgent("writer", config, self.tracer),
            "reviewer": ReviewerAgent("reviewer", config, self.tracer),
        }
        self._db = sqlite3.connect(str(config.runtime_dir / "checkpoints.sqlite"), check_same_thread=False)
        self.graph = build_graph(config, self.gateway, self.tracer, self.agents).compile(
            checkpointer=SqliteSaver(self._db))
        self.pending_file = config.runtime_dir / "pending.json"

    # --- pending validations ------------------------------------------------------------
    def _pending(self) -> dict[str, Any]:
        if self.pending_file.is_file():
            return json.loads(self.pending_file.read_text(encoding="utf-8"))
        return {}

    def _save_pending(self, data: dict[str, Any]) -> None:
        self.pending_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def pending(self) -> list[dict[str, Any]]:
        return list(self._pending().values())

    @staticmethod
    def _cfg(email_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": f"email-{email_id}"}}

    def _after_invoke(self, email_id: str, result: dict[str, Any], ask: AskFn | None) -> dict[str, Any]:
        while result.get("__interrupt__"):
            payload = result["__interrupt__"][0].value
            answer = ask(payload) if ask else None
            if answer is None:  # leave it for later
                pending = self._pending()
                pending[email_id] = payload
                self._save_pending(pending)
                self.gateway.call("mark_processed", message_id=email_id, label=PENDING_LABEL)
                self.tracer.event("outcome_pending", label=PENDING_LABEL)
                return {"email_id": email_id, "label": PENDING_LABEL, "payload": payload}
            result = self.graph.invoke(Command(resume=answer), self._cfg(email_id))
        pending = self._pending()
        if pending.pop(email_id, None) is not None:
            self._save_pending(pending)
        return {"email_id": email_id, "label": result["outcome"]["label"], "state": result}

    def process_email(self, email_id: str, ask: AskFn | None = None) -> dict[str, Any]:
        self.tracer.email_id = email_id
        result = self.graph.invoke({"email_id": email_id}, self._cfg(email_id))
        return self._after_invoke(email_id, result, ask)

    def process_inbox(self, ask: AskFn | None = None, limit: int | None = None,
                      on_result: Callable[[dict[str, Any]], None] | None = None) -> list[dict[str, Any]]:
        results = []
        for item in self.gateway.call("list_unread")[:limit]:
            res = self.process_email(item["id"], ask)
            results.append(res)
            if on_result:
                on_result(res)
        self.tracer.email_id = None
        return results

    def resume(self, email_id: str, answer: dict[str, Any]) -> dict[str, Any]:
        if email_id not in self._pending():
            raise KeyError(f"No pending validation for e-mail {email_id}")
        self.tracer.email_id = email_id
        result = self.graph.invoke(Command(resume=answer), self._cfg(email_id))
        return self._after_invoke(email_id, result, None)

    def close(self) -> None:
        self.gateway.close()
        self._db.close()
