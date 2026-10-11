# AI4Automate — Generic & Configurable Agentic AI Reference Architecture

ESI PFE 2026–2027 (ID 3425), hosted by LIRMM (CNRS / Université de Montpellier).

*Towards a Generic and Configurable Agentic AI Reference Architecture for Business Process Automation.*

A model-driven, variability-aware reference architecture from which domain-specific agentic AI systems
(teaching, content creation, e-commerce, real estate) are derived, deployed as microservices on Kubernetes,
and connected to business tools through MCP / APIs.

- Subject documents: [`docs/subject/`](docs/subject/)
- Project context and conventions: [`CLAUDE.md`](CLAUDE.md)

## Prototype (first vertical slice)

One domain (real estate) runs end to end: feature model → validated configuration → derived system model → LangGraph run with MCP tools and a human validation step. Design and rationale: [`docs/design/first-slice.md`](docs/design/first-slice.md).

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest

ai4a validate domains/real_estate/configuration.yaml
ai4a derive domains/real_estate/configuration.stub.yaml
ai4a run build/real-estate-stub/system.json --input request=@domains/real_estate/examples/request.txt --show reply
```

`configuration.stub.yaml` uses a deterministic stub LLM. `configuration.yaml` uses a local model through [Ollama](https://ollama.com) (`ollama pull llama3.1:8b`).
