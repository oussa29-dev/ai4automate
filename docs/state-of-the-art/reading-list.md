# État de l'art: reading list for month 1 (PFE 3425)

Prepared 2026-10-04. Items marked **[S#]** are from the supervisor's reference list (sujet-pfe §5, numbered as there). Everything else was added to cover the research questions (RQ1 to RQ6) and was checked to exist; links point to an official or open copy.

Priority: **★★★ read fully**, **★★ read the key sections**, **★ skim / keep as reference**.

## How to spend the month

| Week | Theme | Why now |
|------|-------|---------|
| 1 | LLM agents and multi-agent systems (§1, §2) | You need the vocabulary (agent, tool, plan, memory, role) before you can build a metamodel (RQ1, RQ2). |
| 2 | MDE and variability (§3, §4) | The core of the contribution. The supervisor's lab (SLICE) works here, so expect the most questions on this part (RQ2, RQ3, RQ4). |
| 3 | Architecture, MCP, microservices, Kubernetes, reconfiguration (§5, §6) | Grounds RQ5 and the prototype technology choice. |
| 4 | Business processes, closest related work, evaluation, then write (§7, §8, §9) | Positions the PFE (what nobody has done yet) and prepares RQ6. |

While reading, fill one comparison table per theme (see §9). Those tables become the chapter.

---

## 1. LLM agents: foundations (RQ1)

1. ★★★ **[S2]** Yao et al. (2023). *ReAct: Synergizing Reasoning and Acting in Language Models.* ICLR 2023. [arXiv:2210.03629](https://arxiv.org/abs/2210.03629). The basic reason/act/observe loop that almost every agent framework implements. Read first.
2. ★★★ Sumers, Yao, Narasimhan, Griffiths (2024). *Cognitive Architectures for Language Agents (CoALA).* TMLR. [arXiv:2309.02427](https://arxiv.org/abs/2309.02427). Decomposes any language agent into memory, action space and decision procedure. This is the closest thing to a ready-made conceptual model, so it feeds your metamodel directly.
3. ★★★ Wang et al. (2024). *A Survey on Large Language Model based Autonomous Agents.* Frontiers of Computer Science 18(6). [arXiv:2308.11432](https://arxiv.org/abs/2308.11432). Its profile/memory/planning/action framework is a good checklist of agent concepts.
4. ★★ Anthropic (2024). *Building Effective Agents.* [anthropic.com/engineering/building-effective-agents](https://www.anthropic.com/engineering/building-effective-agents). Short practitioner text distinguishing fixed *workflows* (prompt chaining, routing, parallelization, orchestrator-workers, evaluator-optimizer) from autonomous *agents*. These patterns are natural variation points.
5. ★ Schick et al. (2023). *Toolformer.* NeurIPS 2023. [arXiv:2302.04761](https://arxiv.org/abs/2302.04761). Tool use by LLMs.
6. ★ Shinn et al. (2023). *Reflexion.* NeurIPS 2023. [arXiv:2303.11366](https://arxiv.org/abs/2303.11366). Self-critique loops (relevant to the "evaluator" pattern).

## 2. Multi-agent systems and frameworks (RQ1, RQ2)

1. ★★ **[S1]** Wooldridge (2009). *An Introduction to MultiAgent Systems*, 2nd ed. Wiley. Read chapters on agent architectures, communication and cooperation. Gives the pre-LLM MAS vocabulary (BDI, roles, protocols) that reviewers from the MAS community expect.
2. ★★★ **[S3]** Wu et al. (2024). *AutoGen: Enabling Next-Gen LLM Applications via Multi-Agent Conversation.* COLM 2024. [arXiv:2308.08155](https://arxiv.org/abs/2308.08155). Conversation-based multi-agent orchestration. Note that Microsoft has since folded AutoGen into the [Microsoft Agent Framework](https://learn.microsoft.com/agent-framework/), worth one sentence in the chapter.
3. ★★★ **[S12]** LangGraph documentation. [langchain-ai.github.io/langgraph](https://langchain-ai.github.io/langgraph/). Read the concepts pages (state graph, nodes/edges, persistence, human-in-the-loop interrupts, multi-agent architectures). Graph-based orchestration maps well onto generated process models.
4. ★★ Guo et al. (2024). *Large Language Model based Multi-Agents: A Survey of Progress and Challenges.* IJCAI 2024. [arXiv:2402.01680](https://arxiv.org/abs/2402.01680). Taxonomy of agent profiling, communication and coordination structures.
5. ★★ Hong et al. (2024). *MetaGPT: Meta Programming for a Multi-Agent Collaborative Framework.* ICLR 2024. [arXiv:2308.00352](https://arxiv.org/abs/2308.00352). Roles plus standard operating procedures: an example of encoding a business process into agents.
6. ★ Li et al. (2023). *CAMEL: Communicative Agents for "Mind" Exploration.* NeurIPS 2023. [arXiv:2303.17760](https://arxiv.org/abs/2303.17760). Role-playing agents.
7. ★★ Cemri et al. (2025). *Why Do Multi-Agent LLM Systems Fail?* NeurIPS 2025. [arXiv:2503.13657](https://arxiv.org/abs/2503.13657). Failure taxonomy; useful for the "execution quality" criterion in RQ6.

## 3. Model-Driven Engineering (RQ2, RQ4)

1. ★★★ Brambilla, Cabot, Wimmer (2017). *Model-Driven Software Engineering in Practice*, 2nd ed. Morgan & Claypool. The most accessible introduction: metamodels, DSLs, M2M and M2T transformations. Read chapters 1 to 4, 6, 8, 9.
2. ★★ **[S7]** Jouault, Allilaire, Bézivin, Kurtev (2008). *ATL: A Model Transformation Tool.* Science of Computer Programming 72(1–2). The reference M2M language named by the supervisor.
3. ★★ Czarnecki & Helsen (2006). *Feature-based survey of model transformation approaches.* IBM Systems Journal 45(3). Classifies transformation approaches, so you can justify whichever one you pick (ATL vs. code-based generation in Python, etc.).
4. ★★ **[S4]** Czarnecki & Eisenecker (2000). *Generative Programming.* Addison-Wesley. Origin of the "configuration knowledge maps a feature selection to components" idea, i.e. your generator.
5. ★★ Beydoun et al. (2009). *FAML: A Generic Metamodel for MAS Development.* IEEE Transactions on Software Engineering 35(6). A domain-independent metamodel for (pre-LLM) multi-agent systems. Strong precedent for RQ1.
6. ★ Hahn, Madrigal-Mora, Fischer (2009). *A platform-independent metamodel for multiagent systems.* Autonomous Agents and Multi-Agent Systems 18(2). Another MAS metamodel with transformations to platforms.
7. ★★ BESSER low-code platform (Luxembourg Institute of Science and Technology). Alfonso et al. (2024), *Building BESSER: an open-source low-code platform* [arXiv:2405.13620](https://arxiv.org/abs/2405.13620), and its [agent model docs](https://besser.readthedocs.io/en/latest/buml_language/model_types/agent.html) (states, intents, LLMs, RAG, tools). The closest existing tool to "model an LLM agent, then generate it". Compare against it.

## 4. Variability and Software Product Lines (RQ3, RQ4)

1. ★★★ **[S6]** Kang et al. (1990). *Feature-Oriented Domain Analysis (FODA) Feasibility Study.* CMU/SEI-90-TR-21. Origin of feature models. Read the feature-model sections, not all of it.
2. ★★★ **[S5]** Pohl, Böckle, van der Linden (2005). *Software Product Line Engineering.* Springer. Domain vs. application engineering, variation points. Read chapters 1 to 4. Your "derive, don't copy" principle is exactly this split.
3. ★★ Apel, Batory, Kästner, Saake (2013). *Feature-Oriented Software Product Lines.* Springer. More modern and implementation-oriented than Pohl.
4. ★★★ Benavides, Segura, Ruiz-Cortés (2010). *Automated analysis of feature models 20 years later: A literature review.* Information Systems 35(6). How to check a configuration is valid (SAT/CSP). Needed for "validated against constraints".
5. ★★ Batory (2005). *Feature Models, Grammars, and Propositional Formulas.* SPLC 2005. The feature-model to propositional-logic mapping.
6. ★★ Sundermann et al. (2021). *Yet another textual variability language? A community effort towards a unified language* (UVL). SPLC 2021. A textual feature-model format with Python tooling (flamapy), a practical candidate for the `variability/` folder.
7. ★★ Supervisor's own work on variability. Al-Msie'deen, Seriai, Huchard et al. (2013). *Feature location in a collection of software product variants using formal concept analysis* ([HAL lirmm-00824190](https://hal-lirmm.ccsd.cnrs.fr/lirmm-00824190)). Worth knowing what the SLICE team has published; browse Seriai's list on [HAL-LIRMM](https://hal-lirmm.ccsd.cnrs.fr/) for variability and microservice papers and ask him which ones he wants cited.

## 5. Reconfiguration after deployment (RQ5)

1. ★★★ Hallsteinsen, Hinchey, Park, Schmid (2008). *Dynamic Software Product Lines.* IEEE Computer 41(4). Product lines where the configuration changes at runtime. This is the name for your post-deployment reconfiguration requirement.
2. ★★ Blair, Bencomo, France (2009). *Models@run.time.* IEEE Computer 42(10). Keeping the model alive at runtime to drive adaptation; maps to the config service.
3. ★ Kephart & Chess (2003). *The Vision of Autonomic Computing.* IEEE Computer 36(1). The MAPE-K loop (monitor, analyze, plan, execute) for the supervision component.

## 6. Architecture, tools integration and deployment (RQ5)

1. ★★★ **[S9]** Model Context Protocol specification. [modelcontextprotocol.io/specification](https://modelcontextprotocol.io/specification). Read architecture, tools, resources, prompts, transports and authorization.
2. ★★ Hou et al. (2025). *Model Context Protocol (MCP): Landscape, Security Threats, and Future Research Directions.* [arXiv:2503.23278](https://arxiv.org/abs/2503.23278) (FSE 2026 journal-first). Security threats in MCP; feeds the security variation points (domains 2 and 4).
3. ★★ Ehtesham et al. (2025). *A Survey of Agent Interoperability Protocols: MCP, ACP, A2A, ANP.* [arXiv:2505.02279](https://arxiv.org/abs/2505.02279). Positions MCP (agent to tool) against A2A (agent to agent). Useful for justifying inter-service communication.
4. ★★★ Liu, Lo, Lu, Zhu et al. (CSIRO Data61). *Agent Design Pattern Catalogue: A Collection of Architectural Patterns for Foundation Model based Agents.* [arXiv:2405.10467](https://arxiv.org/abs/2405.10467). 18 architectural patterns from a systematic review. Directly reusable as candidate features and architecture building blocks.
5. ★★ Lu, Zhu, Xu et al. (2024). *Towards Responsible Generative AI: A Reference Architecture for Designing Foundation Model based Agents.* ICSA 2024. [arXiv:2311.13148](https://arxiv.org/abs/2311.13148). An existing reference architecture for agents. Your main point of comparison for "reference architecture".
6. ★★ Angelov, Grefen, Greefhorst (2012). *A framework for analysis and design of software reference architectures.* Information and Software Technology 54(4). How to define and justify a reference architecture properly.
7. ★★ **[S8]** Newman (2021). *Building Microservices*, 2nd ed. O'Reilly. Read service boundaries, communication, deployment, observability.
8. ★★ **[S10]** Kubernetes documentation, [kubernetes.io/docs/concepts](https://kubernetes.io/docs/concepts/). Focus on Deployments, ConfigMaps/Secrets, and the [Operator pattern](https://kubernetes.io/docs/concepts/extend-kubernetes/operator/) (custom resources are one way to make an agent configuration a deployable object).
9. ★ Burns, Grant, Oppenheimer, Brewer, Wilkes (2016). *Borg, Omega, and Kubernetes.* ACM Queue 14(1). Background on why Kubernetes is declarative.

## 7. Business processes and agentic process automation (RQ1, RQ2)

1. ★★ **[S11]** OMG. *BPMN 2.0.2 specification.* [omg.org/spec/BPMN](https://www.omg.org/spec/BPMN/). Skim the process elements (tasks, gateways, events, user tasks). User tasks are a natural way to model human validation.
2. ★★ Dumas, La Rosa, Mendling, Reijers (2018). *Fundamentals of Business Process Management*, 2nd ed. Springer. Chapters on process modeling and automation, if BPMN is new to you.
3. ★★★ Dumas et al. (2023). *AI-augmented Business Process Management Systems: A Research Manifesto.* ACM TMIS 14(1). [arXiv:2201.12855](https://arxiv.org/abs/2201.12855). Defines autonomy, conversational actionability, adaptation and explainability for AI-driven processes. Good framing for the autonomy-level variation point.
4. ★★ Ye et al. (2023). *ProAgent: From Robotic Process Automation to Agentic Process Automation.* [arXiv:2311.10751](https://arxiv.org/abs/2311.10751). Coins "agentic process automation"; workflows generated and run by LLM agents.
5. ★ Vu, Klievtsova, Leopold, Rinderle-Ma, Kampik (2025). *Agentic Business Process Management: Practitioner Perspectives on Agent Governance in Business Processes.* [arXiv:2504.03693](https://arxiv.org/abs/2504.03693). Governance and human oversight from practitioners.

## 8. Methodology for the chapter itself

1. ★★ Petersen, Vakkalanka, Kuzniarz (2015). *Guidelines for conducting systematic mapping studies in software engineering: An update.* Information and Software Technology 64. A light, defensible way to structure the search: research questions, search string, inclusion criteria, classification.
2. ★ Kitchenham & Charters (2007). *Guidelines for performing Systematic Literature Reviews in Software Engineering.* EBSE Technical Report. The heavier version, for reference only.

---

## 9. What to produce while reading

The gap you are expected to show is that **MDE and SPL techniques are mature, and LLM-agent frameworks are mature, but very little combines them** (a few MAS metamodels predate LLMs, BESSER models single agents, and the CSIRO patterns are not a configurable product line). Build these tables as you go:

1. **Agent concepts table** (sources §1, §2, §3.5): concept × source (CoALA, Wang survey, FAML, AutoGen, LangGraph, MetaGPT). This becomes the first draft of the metamodel (RQ1).
2. **Framework comparison** (§2): LangGraph, AutoGen / Agent Framework, MetaGPT, CrewAI, BESSER × criteria (orchestration model, HITL support, tool protocol, configurability, deployability). Supports the technology choice.
3. **Variation points table** (§1.4, §6.4, §7.3, the four domains in CLAUDE.md): candidate feature × where it varies × constraints. This is the seed of the month 2 to 4 feature model.
4. **Related-work positioning** (§3.7, §6.4, §6.5, §7.4): approach × {metamodel, variability, generation, deployment, reconfiguration, multi-domain validation}. Your PFE should be the only row with all columns checked.

Two caveats: the CSIRO pattern catalogue is cited here as an arXiv preprint because its journal version could not be confirmed; and before citing any recent arXiv item in the thesis, check whether a peer-reviewed version now exists.
