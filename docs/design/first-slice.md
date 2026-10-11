# First vertical slice: real estate, from feature model to running agents

Status: working prototype, October 2026 (month 1). Everything here is a proposal to discuss with the supervisors, not a settled design.

## What the slice does

One domain (real estate, domain 4 of the subject) goes through the whole chain:

```
variability/agentic_bpa.uvl            feature model (domain-agnostic variation points + constraints)
domains/real_estate/process.yaml       domain model (conforms to the metamodel, with presence conditions)
domains/real_estate/configuration*.yaml feature selection + parameters
        │  ai4a validate   → SAT check of the selection (flamapy)
        │  ai4a derive     → M2M transformation (prune, resolve, bind LLM, check)
        ▼
build/<variant>/system.json            derived system model (no variability left)
        │  ai4a run
        ▼
LangGraph graph: agent nodes (LLM) · tool nodes (MCP server / builtin) · human validation (interrupt)
```

The real-estate process follows the subject: prospect request → (PII redaction) → extract criteria → search the property catalog (MCP) → shortlist → (propose visit slots, MCP) → draft reply → (agent validates). Steps in parentheses depend on features.

Try it:

```bash
ai4a analyze variability/agentic_bpa.uvl
ai4a validate domains/real_estate/configuration.yaml
ai4a derive domains/real_estate/configuration.stub.yaml
ai4a run build/real-estate-stub/system.json --input request=@domains/real_estate/examples/request.txt --show reply
```

## The pieces and why they were chosen

### Metamodel v0 (`src/ai4automate/metamodel/model.py`), RQ1 and RQ2

Concepts: `AgenticSystem`, `Agent`, `Tool` (with an `mcp` or `builtin` binding), `McpServer`, `Process`, three kinds of `Step` (agent, tool, human validation), `StepKind`, `LLMSpec`, `Policies`, `Parameter`, `Derivation`.

- **`StepKind` encodes the common shape the subject names** (§1: acquire, analyze, plan, execute, interact, validate, monitor). Every step is classified, which gives a domain-independent vocabulary to compare the four domains later.
- **Human validation is a first-class step**, not a callback: it has a validator role, a subject and a policy (approve, revise or reject). This is what the subject requires for teachers and creators, and what the confidentiality rules require for real estate.
- **Tool calls are explicit steps in v0.** Agents declare which tools they may use, but do not choose them yet (no ReAct loop). That keeps runs deterministic and testable; ReAct-style agents are the next increment.
- **Why Pydantic and not Ecore:** the generator and runtime are Python (LangGraph and the MCP SDK are Python-first), Pydantic gives validation and a JSON Schema export (`ai4a schema`) for free, and the classes map one-to-one to an Ecore metamodel if the supervisors prefer EMF/ATL later. Pontes Miranda et al. (MODELSWARD 2026) publish an Ecore metamodel of LLM-agent frameworks; aligning with it is a month-2 task.

The same classes describe the domain model (with presence conditions and `${param}` placeholders) and the derived model (with neither). `well_formedness_errors()` is the static semantics: every reference resolves and every state value a step reads is produced by an earlier step.

### Feature model (`variability/agentic_bpa.uvl`), RQ3

```
AgenticSystem
  mandatory  LLM: Stub | Local | Hosted      (attributes: provider, data_leaves_premises)
             Autonomy: Supervised | Autonomous
  optional   ConfidentialData [PIIRedaction] [DataProcessingAgreement]
             Scheduling
             Tracing
constraints  ConfidentialData => !Hosted | DataProcessingAgreement
             ConfidentialData => Supervised
```

64 valid configurations, no dead features. It is deliberately small: just enough to show variation points of each kind (provider, autonomy, security/privacy, capability, observability) and **cross-tree constraints that no agent framework can express or check**, the argument of `feasibility-and-positioning.md` §4. The model names no business domain; the four domains will be configurations of it.

- **UVL + flamapy** (Sundermann et al., SPLC 2021; reading list §4.6): a textual, community-standard format with a maintained Python library, instead of inventing a format.
- **Validation is a SAT check** (Batory 2005; Benavides et al. 2010), with diagnostics on top (which tree rule or constraint is broken) because "unsatisfiable" alone does not help whoever configures a domain.
- **Every feature has an effect** on the derived system: LLM → provider adapter, Supervised → validation steps, PIIRedaction → redaction step, Scheduling → visit step and its MCP tool, ConfidentialData/DataProcessingAgreement → runtime guard, Tracing → per-step trace.
- **Configuration knowledge sits in the feature model** (attributes on the LLM features), so the generator does not name providers (Czarnecki & Eisenecker 2000).

### Generator (`src/ai4automate/generator/derive.py`), RQ4

A model-to-model transformation in six rules: validate the selection; check the domain model uses only existing features; prune elements whose presence condition is false; resolve parameters; bind the LLM from feature attributes; record the derivation and check well-formedness. The pruning follows the **template / superimposed-variants approach** (Czarnecki & Antkiewicz, GPCE 2005): the domain model is a "150% model", and each variant removes what its configuration excludes.

Written as Python over Pydantic objects rather than ATL: in the classification of Czarnecki & Helsen (2006) this is direct manipulation. ATL [S7] would require EMF; the rules are simple enough to port if the supervisors want ATL in the thesis.

The `DerivationReport` lists what was kept and removed per variant: the raw data for the reuse metrics of RQ6.

### Runtime (`src/ai4automate/runtime/`), RQ5 (first step only)

- **LangGraph** [S12] runs the derived process. The runtime *interprets* `system.json` (each step becomes a node) instead of generating Python code. Consequence: a new variant or a changed configuration needs a new JSON file, not new code, which is the hook for reconfiguration after deployment (Dynamic SPL, Hallsteinsen et al. 2008; models@run.time, Blair et al. 2009).
- **Human validation uses LangGraph interrupts with a checkpointer**: the run pauses, is persisted, and resumes with the validator's decision.
- **MCP** [S9] for business tools: the property catalog is an MCP server (`domains/real_estate/mcp/catalog_server.py`) launched over stdio by a tool gateway. It stands in for the agency's real CRM. Generic tools that every domain may need (PII redaction) are builtins of the platform.
- **LLM adapters**: Stub (deterministic, for tests), Local (Ollama), Hosted (Anthropic API, optional dependency, key from the environment). The shipped real-estate configuration uses Local, since client data must stay on premises.
- **Defence in depth**: besides the feature-model constraint, the runtime refuses to start a model that sends confidential data off premises without an agreement, in case someone edits `system.json` by hand.

## What is deliberately not in this slice

- No microservices or Kubernetes yet. Everything runs in one process. The split into orchestrator, tool gateway and config service, and the K8s manifests, are the next slices; the derived model is already the artifact they will consume.
- No reconfiguration of a *running* system yet, only re-derivation.
- Sequential processes only (no branches, loops or parallel steps). The e-commerce feedback loop (domain 3) will need loops.
- One domain. Deriving a second domain is the real test of genericity: anything that has to change in `src/` to support it points to a missing concept in the metamodel or feature model.
- Agents do not choose tools themselves (no ReAct loop yet).
- The feature model is a seed. Its features should come out of the variation-points table of the state of the art (CSIRO taxonomy and pattern catalogue, the four domains).

## Suggested next increments

1. Derive a second domain (teachers is the closest in shape: generate → validate) and measure what is shared vs domain-specific.
2. Split the runtime into services (orchestrator, tool gateway, config service) and deploy to a local Kubernetes cluster (kind or k3d).
3. Post-deployment reconfiguration: the config service validates a new feature selection against the feature model, then pushes the new derived model to the running orchestrator.
4. Agents with tool choice (ReAct) and a richer process model (branches, loops), possibly aligned with BPMN user tasks for validation steps.
