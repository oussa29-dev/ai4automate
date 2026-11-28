"""The reply process, orchestrated with LangGraph.

    check_sender ─┬─(robot: noreply, newsletter)──────────────────────────────► finish
                  └► triage ─┬─(spam)─────────────────────────────────────────► finish
                             └► write ─► review ─► decide ─┬─(auto)───────────► send ─► finish
                                                           └─► human_validation ─┬─(approve / edit)─► send
                                                                                 └─(reject)──────────► finish

triage, write and review are agents (LLM). check_sender and decide are plain rules.
human_validation pauses the graph with LangGraph's interrupt() until a person answers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, TypedDict

import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .agents import create_agents, search_faq
from .llm import create_llm
from .mailbox import Mailbox, create_mailbox


class State(TypedDict, total=False):
    email: dict
    robot: bool
    triage: dict
    faq: list
    draft: str
    review: dict
    decision: dict
    human: dict
    result: str


def load_config(path: str | Path) -> dict:
    path = Path(path).resolve()
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["base"] = path.parent
    for key in ("inbox", "faq", "output"):  # paths are relative to the config file
        if config.get(key):
            config[key] = path.parent / config[key]
    return config


def build_graph(config: dict, llm, mailbox: Mailbox):
    agents = create_agents(config, llm)
    policy = config["policy"]

    def context(state: State) -> dict:  # what the demo LLM needs (a real LLM reads the prompt)
        return {**state, "categories": config["categories"], "signature": config["signature"]}

    def check_sender(state: State) -> dict:
        email = state["email"]
        headers = email.get("headers", {})
        robot = (any(p in email["from"].lower() for p in policy["ignored_senders"])
                 or any(headers.values()))  # List-Unsubscribe, Auto-Submitted, Precedence: bulk...
        return {"robot": robot}

    def triage(state: State) -> dict:
        email = state["email"]
        try:
            out = agents["triage"].ask({"from": email["from"], "subject": email["subject"],
                                        "body": email["body"]}, context(state))
        except Exception:  # unreadable answer or LLM down: let a human decide
            out = {}
        if out.get("category") not in config["categories"]:
            out["category"] = "autre"
        return {"triage": out}

    def write(state: State) -> dict:
        email = state["email"]
        faq = search_faq(config["faq"], email["subject"] + " " + email["body"],  # tool call
                         everything=config.get("faq_search") == "all")
        state = {**state, "faq": faq}
        try:
            body = agents["writer"].ask({"email": email["body"], "from": email.get("from_name"),
                                         "faq_extracts": faq}, context(state)).get("body", "")
        except Exception:
            body = ""
        return {"faq": faq, "draft": body}

    def review(state: State) -> dict:
        try:
            out = agents["reviewer"].ask({"email": state["email"]["body"], "faq_extracts": state["faq"],
                                          "draft": state["draft"]}, context(state))
        except Exception:
            out = {}
        return {"review": {"approved": bool(out.get("approved")) and bool(state["draft"]),
                           "confidence": float(out.get("confidence", 0)), "comment": out.get("comment", "")}}

    def decide(state: State) -> dict:
        category, review = state["triage"]["category"], state["review"]
        reasons = []
        if category not in policy["auto_send_categories"]:
            reasons.append(f"la catégorie « {category} » demande une validation humaine")
        if not review["approved"]:
            reasons.append("le relecteur n'approuve pas le brouillon")
        if review["confidence"] < policy["min_confidence"]:
            reasons.append(f"confiance {review['confidence']} inférieure au seuil {policy['min_confidence']}")
        return {"decision": {"auto": not reasons, "reasons": reasons}}

    def human_validation(state: State) -> dict:
        answer = interrupt({"email": state["email"], "category": state["triage"]["category"],
                            "draft": state["draft"], "reasons": state["decision"]["reasons"]})
        return {"human": answer}

    def send(state: State) -> dict:
        body = (state.get("human") or {}).get("body") or state["draft"]
        mailbox.send_reply(state["email"], body)
        done = "envoye" if mailbox.mode == "send" else "brouillon"  # mode draft: saved in Gmail drafts
        return {"result": done + ("_auto" if state["decision"]["auto"] else "_apres_validation")}

    def finish(state: State) -> dict:
        if state.get("robot"):
            result = "ignore_robot"
        elif state["triage"]["category"] in policy["no_reply_categories"]:
            result = "ignore_" + state["triage"]["category"]
        else:
            result = state.get("result") or "rejete"
        mailbox.mark_processed(state["email"], result)
        return {"result": result}

    graph = StateGraph(State)
    for node in (check_sender, triage, write, review, decide, human_validation, send, finish):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "check_sender")
    graph.add_conditional_edges("check_sender", lambda s: "finish" if s["robot"] else "triage")
    graph.add_conditional_edges(
        "triage", lambda s: "finish" if s["triage"]["category"] in policy["no_reply_categories"] else "write")
    graph.add_edge("write", "review")
    graph.add_edge("review", "decide")
    graph.add_conditional_edges("decide", lambda s: "send" if s["decision"]["auto"] else "human_validation")
    graph.add_conditional_edges(
        "human_validation", lambda s: "finish" if s["human"]["action"] == "reject" else "send")
    graph.add_edge("send", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=InMemorySaver())


def process_inbox(config: dict, ask_human: Callable[[dict], dict], llm=None) -> list[dict]:
    """Run the process on every unread e-mail. ask_human(payload) returns
    {"action": "approve"} | {"action": "edit", "body": "..."} | {"action": "reject"}."""
    mailbox = create_mailbox(config)
    graph = build_graph(config, llm or create_llm(config["llm"]), mailbox)
    results = []
    for email in mailbox.unread():
        run = {"configurable": {"thread_id": email["id"]}}
        state = graph.invoke({"email": email}, run)
        while "__interrupt__" in state:  # the graph is paused, waiting for a person
            answer = ask_human(state["__interrupt__"][0].value)
            state = graph.invoke(Command(resume=answer), run)
        results.append({"id": email["id"], "subject": email["subject"],
                        "category": (state.get("triage") or {}).get("category", "-"), "result": state["result"]})
    return results
