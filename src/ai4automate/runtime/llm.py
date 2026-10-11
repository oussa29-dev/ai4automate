"""LLM provider adapters. The provider is a variation point: the generator
writes it into the derived model from the selected LLM feature, and the
runtime picks the adapter here. Credentials come from the environment only."""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Protocol

from ..metamodel import LLMSpec


class LLMClient(Protocol):
    def complete(self, system: str, prompt: str, *, step_id: str, json_mode: bool) -> str: ...


class StubLLM:
    """Deterministic test double: returns a canned answer per process step.
    Nothing leaves the process, which is why the feature model treats it as
    safe for confidential data."""

    def __init__(self, responses: dict[str, str]):
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def complete(self, system: str, prompt: str, *, step_id: str, json_mode: bool) -> str:
        self.calls.append({"step": step_id, "system": system, "prompt": prompt})
        if step_id not in self.responses:
            raise KeyError(f"stub LLM has no response for step '{step_id}'")
        return self.responses[step_id]


class OllamaLLM:
    """Self-hosted model served by Ollama (https://ollama.com), chat API."""

    def __init__(self, model: str, endpoint: str = "http://localhost:11434", timeout: float = 300):
        self.model = model
        self.endpoint = os.environ.get("AI4A_OLLAMA_ENDPOINT", endpoint).rstrip("/")
        self.timeout = timeout

    def complete(self, system: str, prompt: str, *, step_id: str, json_mode: bool) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        if json_mode:
            body["format"] = "json"
        request = urllib.request.Request(
            f"{self.endpoint}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read())["message"]["content"]


class AnthropicLLM:
    """Hosted model through the Anthropic API (optional dependency:
    ``pip install -e .[hosted]``; key from ANTHROPIC_API_KEY or an
    ``ant auth login`` profile)."""

    def __init__(self, model: str = "claude-opus-5-5", max_tokens: int = 4096):
        import anthropic  # imported lazily: optional dependency

        self.client = anthropic.Anthropic()
        self.model = model
        self.max_tokens = max_tokens

    def complete(self, system: str, prompt: str, *, step_id: str, json_mode: bool) -> str:
        if json_mode:
            prompt += "\n\nAnswer with the JSON object only."
        response = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError(f"model declined step '{step_id}'")
        return "".join(block.text for block in response.content if block.type == "text")


def make_llm(spec: LLMSpec) -> LLMClient:
    if spec.provider == "stub":
        return StubLLM(spec.options.get("responses", {}))
    if spec.provider == "ollama":
        if not spec.model:
            raise ValueError("the Local LLM feature needs parameters.llm.model")
        return OllamaLLM(spec.model, spec.endpoint or "http://localhost:11434")
    if spec.provider == "anthropic":
        return AnthropicLLM(spec.model or "claude-opus-5-5")
    raise ValueError(f"no adapter for LLM provider '{spec.provider}'")
