"""LLM providers.

The provider is chosen per configuration profile (and can differ per agent):

* ``mock``: deterministic offline stand-in, so the whole pipeline runs without any key;
* ``openai_compatible``: any server speaking the OpenAI chat-completions API
  (OpenAI, Groq, Gemini's OpenAI endpoint, Mistral, a local Ollama, LM Studio, ...);
* ``anthropic``: Claude, through the official ``anthropic`` Python SDK.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .tracing import NullTracer, Tracer


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0


class LLM:
    provider = "?"

    def __init__(self, profile: dict[str, Any]):
        self.profile = profile
        self.model = profile.get("model", "")

    def complete(self, system: str, messages: list[dict[str, str]], *, role_type: str,
                 ctx: dict[str, Any]) -> LLMResponse:
        raise NotImplementedError


class OpenAICompatibleLLM(LLM):
    provider = "openai_compatible"

    def __init__(self, profile: dict[str, Any]):
        super().__init__(profile)
        self.base_url = profile.get("base_url", "https://api.openai.com/v1").rstrip("/")
        key_env = profile.get("api_key_env")
        self.api_key = os.environ.get(key_env) if key_env else None
        if key_env and not self.api_key:
            raise LLMError(f"Environment variable {key_env} is not set (LLM profile '{profile['name']}').")
        self.timeout = float(profile.get("timeout", 120))

    def complete(self, system, messages, *, role_type, ctx) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "temperature": float(self.profile.get("temperature", 0.2)),
        }
        if self.profile.get("json_mode"):
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        last: Exception | None = None
        for attempt in range(3):
            try:
                r = httpx.post(f"{self.base_url}/chat/completions", json=payload, headers=headers,
                               timeout=self.timeout)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:200]}")
                r.raise_for_status()
                data = r.json()
                usage = data.get("usage") or {}
                return LLMResponse(
                    text=data["choices"][0]["message"]["content"] or "",
                    input_tokens=usage.get("prompt_tokens", 0),
                    output_tokens=usage.get("completion_tokens", 0),
                )
            except (httpx.TransportError, LLMError) as exc:
                last = exc
                time.sleep(2 ** attempt)
            except httpx.HTTPStatusError as exc:
                raise LLMError(f"HTTP {exc.response.status_code}: {exc.response.text[:300]}") from exc
        raise LLMError(f"LLM call failed after retries: {last}")


class AnthropicLLM(LLM):
    provider = "anthropic"

    def __init__(self, profile: dict[str, Any]):
        super().__init__(profile)
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise LLMError("The 'anthropic' package is required: pip install anthropic") from exc
        key_env = profile.get("api_key_env")
        # api_key=None lets the SDK use its normal credential resolution (ANTHROPIC_API_KEY, ...).
        self.client = anthropic.Anthropic(api_key=os.environ.get(key_env) if key_env else None)

    def complete(self, system, messages, *, role_type, ctx) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(self.profile.get("max_tokens", 4096)),
            "system": system,
            "messages": messages,
        }
        if self.profile.get("effort"):
            kwargs["output_config"] = {"effort": self.profile["effort"]}
        if self.profile.get("fallbacks"):
            # Server-side fallback if the model declines a request (beta).
            resp = self.client.beta.messages.create(
                **kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks=self.profile["fallbacks"]
            )
        else:
            resp = self.client.messages.create(**kwargs)
        if resp.stop_reason == "refusal":
            raise LLMError("The model declined this request (stop_reason=refusal).")
        text = "".join(b.text for b in resp.content if b.type == "text")
        return LLMResponse(text, resp.usage.input_tokens, resp.usage.output_tokens)


class TracedLLM:
    """Wraps a provider to record every call in the trace."""

    def __init__(self, llm: LLM, tracer: Tracer | None = None):
        self.llm = llm
        self.tracer = tracer or NullTracer()

    def complete(self, system: str, messages: list[dict[str, str]], *, agent: str, role_type: str,
                 ctx: dict[str, Any]) -> LLMResponse:
        with self.tracer.span("llm", agent=agent, provider=self.llm.provider, model=self.llm.model) as ev:
            resp = self.llm.complete(system, messages, role_type=role_type, ctx=ctx)
            ev.update(input_tokens=resp.input_tokens, output_tokens=resp.output_tokens)
            return resp


def create_llm(profile: dict[str, Any], tracer: Tracer | None = None) -> TracedLLM:
    provider = profile.get("provider", "mock")
    if provider == "mock":
        from .mock_llm import MockLLM

        llm: LLM = MockLLM(profile)
    elif provider == "openai_compatible":
        llm = OpenAICompatibleLLM(profile)
    elif provider == "anthropic":
        llm = AnthropicLLM(profile)
    else:
        raise LLMError(f"Unknown LLM provider '{provider}'")
    return TracedLLM(llm, tracer)


def parse_json(text: str) -> dict[str, Any]:
    """Extract the first JSON object from a model answer (tolerates ```json fences and prose)."""
    text = re.sub(r"```(?:json)?", "", text or "")
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(text[start: i + 1])
                        if isinstance(value, dict):
                            return value
                    except json.JSONDecodeError:
                        pass
                    break
        start = text.find("{", start + 1)
    raise ValueError("No JSON object found in model output")
