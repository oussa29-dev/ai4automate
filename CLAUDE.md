# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this project is

ESI (École nationale Supérieure d'Informatique, Algiers) final-year project (PFE), academic year 2026–2027, **PFE ID 3425**, part of the **AI4Automate** research project.

- **Title (FR):** *Vers une architecture de référence générique et configurable à base d'agents d'intelligence artificielle pour l'automatisation des processus métiers*
- **Title (EN):** *Towards a Generic and Configurable Agentic AI Reference Architecture for Business Process Automation*
- **Host lab:** LIRMM (Laboratoire d'Informatique, de Robotique et de Microélectronique de Montpellier), CNRS / Université de Montpellier, SLICE team
- **Supervisors:** Abdelhak-Djamel SERIAI (abdelhak.seriai@lirmm.fr), Mohammed Walid ATTAOUI
- **Co-supervisor:** Soumia ZELLAGUI

The original subject documents are in `docs/subject/` (`.pdf` originals and `.txt` UTF-8 extractions; read the `.txt` files, since PDF page rendering isn't available on this machine). They are in French.

## The problem in one paragraph

Agentic AI systems (LLM-based agents that plan, call tools, and collaborate) are usually built for a single business domain. Their agents, orchestration and tool integrations are hard-wired, so every new domain re-implements the same patterns. This project builds **one generic, configurable reference architecture** from which domain-specific agentic systems are **derived** instead of rewritten. It combines two ideas:

1. **Model-Driven Engineering (MDE):** a metamodel plus generic models of agents, tasks, processes, tools and interactions. These are specialized to a domain through **model transformations**.
2. **Variability management (Software Product Line engineering):** a **feature model** that captures the variation points (agent roles, LLMs, tools, processes, collaboration rules, autonomy level, security constraints) and the constraints between them. A domain system is a valid **configuration** of that feature model.

The derived systems run as **microservices**, integrate external tools through **MCP** (Model Context Protocol) or APIs, are deployed on **Kubernetes**, and must support **reconfiguration after deployment**.

## Research questions (from the subject)

1. Identify and model the concepts shared by agentic automation systems, independent of the domain.
2. Define generic models of agents, processes, tasks, tools and interactions that can be specialized per domain.
3. Represent and manage functional and architectural variability: agents, LLMs, tools, processes, execution policies.
4. Automate, at least partly, the transformation from generic models to domain-specific agentic architectures and configurations.
5. Design a microservice architecture for encapsulating, orchestrating, connecting and deploying agents, with post-deployment evolution and reconfiguration.
6. Evaluate **genericity, reusability, configurability, execution quality and performance** across several representative domains.

## Validation domains

The core must be domain-agnostic. These four domains are used only to validate it, and each one is a *derived variant*:

| # | Domain | Example process to automate | Special constraints |
|---|--------|-----------------------------|---------------------|
| 1 | **Teachers** | Course unit syllabus + learning objectives → draft session plan → find resources → generate exercises → submit to the teacher for validation | Human validation before use |
| 2 | **YouTube / social-media creators** | Published video → collect comments + stats → classify reactions → find recurring questions → draft personalized replies → performance report | Respect granted permissions, platform policies, creator-defined validation rules for publish/moderate/reply |
| 3 | **E-commerce on social networks** | Product catalog + commercial calendar → select products by configured criteria → generate per-network posts → schedule → collect KPIs → feed the next campaign | Feedback loop between campaigns |
| 4 | **Real-estate agents** | Prospect request → extract search criteria → query property catalog → shortlist → draft reply → help schedule visits | Client, property and transaction data are confidential and subject to legal obligations |

Common shape across domains: *acquire information → analyze context → plan → execute actions → interact with external apps → human validation → monitor results*. The metamodel should capture this shape.

## Methodology and timeline

The work is organized in six steps (subject §4), mapped to the 9-month schedule from the project form:

| Months | Step | Deliverable |
|--------|------|-------------|
| 1 | State of the art and requirements analysis (agentic architectures, multi-agent frameworks, orchestration, MCP, MDE, variability) | State-of-the-art report |
| 2–4 | Metamodel, generic models, variability model (variation points + constraints) | Variability / feature model |
| 5–7 | Reference architecture, specialization and configuration tooling, microservice prototype, K8s deployment, reconfiguration | Reference architecture + prototype |
| 8 | MCP / API integration of business tools, experimental validation on the domain variants | Integration + evaluation |
| 9 | Thesis writing and defense | Mémoire + soutenance |

Expected outputs: (1) state of the art, (2) variability model, (3) generic reference architecture, (4) MCP/API tool integration, (5) a microservice-based agentic platform prototype that generates and deploys different configurations from a common base.

## Current status

**The project is at the very start (October 2026, month 1).** A first vertical slice exists for the real-estate domain (see `docs/design/first-slice.md`): metamodel v0, a small UVL feature model, a generator and a LangGraph runtime with MCP tools, in one process (no microservices or Kubernetes yet). Its technology choices are provisional until the supervisors confirm them. Don't present the structure below as settled. It is a working proposal, and it should be revised as decisions are made. When a decision is taken, record it in the "Decisions log" section at the bottom.

## Proposed architecture (working hypothesis)

The pipeline goes from abstract models to running agents:

```
 Metamodel (domain-agnostic concepts)
      │ conforms-to
 Generic models (agents, tasks, processes, tools, interactions)
      │ + Feature model (variation points + constraints)
      │ + Domain configuration (selected features + parameters)  ← validated against constraints
      ▼
 Model transformation / generator
      ▼
 Executable artifacts (agent configs, workflow/graph definitions, MCP tool bindings,
                       container images refs, Kubernetes manifests / Helm values)
      ▼
 Runtime platform (microservices on Kubernetes)
   ├─ Orchestrator        – executes the process (e.g. LangGraph graph), handles HITL steps
   ├─ Agent services      – one service per agent role, LLM provider is a variation point
   ├─ Tool gateway        – MCP servers / API adapters per domain
   ├─ Config service      – stores active configuration, pushes runtime reconfiguration
   └─ Supervision         – logs, traces, metrics used for the evaluation
```

Candidate technologies named in the subject: **LangGraph** and **AutoGen** (multi-agent orchestration), **ReAct** (agent reasoning pattern), **MCP** (tool integration), **Kubernetes** (deployment), **BPMN** (process modeling), **FODA feature models** (variability), **ATL** (model transformation). Python is the likely main language because of LangGraph and the MCP Python SDK. This is not confirmed yet.

Repository layout (the first three code folders are subpackages of one Python package, `src/ai4automate/`, so that `platform` does not shadow Python's standard-library module of the same name):

```
docs/                       subject, state of the art, design notes, thesis material
src/ai4automate/metamodel/  metamodel (Pydantic; JSON Schema via `ai4a schema`)
src/ai4automate/variability/ feature-model loading, configuration validation, presence conditions
src/ai4automate/generator/  transformation: domain model + configuration → derived system model
src/ai4automate/runtime/    runtime (LangGraph orchestration, tool gateway, LLM adapters); becomes microservices later
variability/                feature model (UVL)
domains/                    domain variants: domain model, configurations, tool bindings (MCP servers), examples
tests/                      pytest suite
deploy/                     (later) Kubernetes manifests / Helm charts
evaluation/                 (later) scenarios, metrics, scripts for the evaluation chapter
```

## Principles to uphold in all work

- **Genericity first.** Domain-specific logic belongs in models, configurations, prompts and tool bindings, never in the core platform or generator. If a change needs `if domain == "real_estate"` in core code, the metamodel or feature model is missing a concept. Fix the model instead.
- **Every variation point is explicit.** Anything that differs between domains (LLM provider or model, agent roles, tools, autonomy level, validation policy, security rules) has to show up in the feature model with its constraints, and must not be a hidden constant.
- **Derive, don't copy.** Domain variants are produced by configuration and transformation from the shared base. Reuse is the property under evaluation, so keep it measurable (shared vs. domain-specific artifacts).
- **Human-in-the-loop is a first-class concept.** Validation steps (teacher approval, creator approval before publishing, etc.) are modeled elements with configurable policies.
- **Security and privacy are variation points.** Permissions, platform policies (domain 2) and data confidentiality (domain 4) must be modeled and enforced. Never hard-code real credentials. Use environment variables or K8s secrets.
- **Reconfiguration after deployment** is a requirement, not a nice-to-have. Designs should allow changing agent or tool configuration without a full redeploy where possible.
- **Evaluation-ready.** Keep enough tracing and metrics to measure genericity, reusability, configurability, execution quality and performance later.

## Working conventions for Claude

- Subject documents and supervisors are French-speaking. Ask the user which language a deliverable should use (thesis chapters are probably French, code and code comments English) if it is not clear.
- Ground state-of-the-art and design claims in the reference list (`docs/subject/sujet-pfe.txt` §5) or in verifiable sources. Don't invent citations.
- When proposing a design, explain how it serves one of the research questions or one of the evaluation criteria.
- Prefer small, working, end-to-end slices (e.g. one domain process running through metamodel → config → generated artifacts → deployed agents) over building any single layer exhaustively.

## Commands

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
pytest                                                    # all tests (stub LLM, real MCP subprocesses)
ai4a analyze variability/agentic_bpa.uvl                  # void? dead features? number of configurations
ai4a validate domains/real_estate/configuration.yaml      # SAT check of a configuration
ai4a derive domains/real_estate/configuration.stub.yaml   # writes build/<name>/system.json
ai4a run build/real-estate-stub/system.json --input request=@domains/real_estate/examples/request.txt --show reply
ai4a schema                                               # metamodel as JSON Schema
```

## Decisions log

Record dated architecture and technology decisions here (date, decision, rationale).

- 2026-10-11, provisional (first slice, to confirm with supervisors): Python; metamodel in Pydantic (portable to Ecore later); feature model in UVL checked with flamapy (SAT); generator as a Python M2M transformation using presence conditions (template approach, Czarnecki & Antkiewicz 2005) instead of ATL; runtime interprets the derived model with LangGraph; business tools behind MCP servers; real estate as the first domain. Rationale in `docs/design/first-slice.md`.
