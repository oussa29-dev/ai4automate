"""The three agents (triage, writer, reviewer) and the FAQ search tool used by the writer.

Each agent = a role (prompt written in config.yaml) + the LLM. Agents answer in JSON,
so the next step can read their output reliably.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .llm import parse_json, plain

STOPWORDS = set("pour dans avec vous votre nous sont quel quelle quels quelles comment combien bonjour "
                "merci cordialement est-ce formation formations".split())


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", plain(text)) if w not in STOPWORDS}


def search_faq(faq_file: Path, query: str, min_score: int = 2, top_k: int = 2, everything: bool = False) -> list[dict]:
    """Tool: return the FAQ sections that share the most words with the query.
    everything=True returns every section (small FAQ: the LLM picks what is relevant)."""
    sections = re.split(r"^## ", faq_file.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]
    query_words = words(query)
    results = []
    for section in sections:
        title, _, text = section.partition("\n")
        score = len(query_words & words(title + " " + text))
        if everything or score >= min_score:
            results.append({"title": title.strip(), "text": " ".join(text.split()), "score": score})
    return sorted(results, key=lambda r: -r["score"])[:None if everything else top_k]


class Agent:
    def __init__(self, role: str, config: dict, llm):
        self.role = role
        self.llm = llm
        categories = "\n".join(f"- {name} : {c['description']}" for name, c in config["categories"].items())
        self.prompt = config["prompts"][role].format(
            owner=config["owner"], signature=config["signature"], categories=categories)

    def ask(self, data: dict, context: dict) -> dict:
        """Send the data to the LLM and read its JSON answer (one retry if it is not valid JSON)."""
        user = json.dumps(data, ensure_ascii=False, indent=2)
        for _ in range(2):
            answer = self.llm.complete(self.role, self.prompt, user, context)
            try:
                return parse_json(answer)
            except ValueError:
                user += "\n\nRéponds uniquement avec l'objet JSON demandé."
        raise ValueError(f"agent {self.role}: no valid JSON answer")


def create_agents(config: dict, llm) -> dict[str, Agent]:
    return {role: Agent(role, config, llm) for role in ("triage", "writer", "reviewer")}
