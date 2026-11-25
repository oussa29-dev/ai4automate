# Système agentique de réponse automatique aux e-mails

Travail demandé à la réunion d'encadrement du 21 novembre 2026 (PFE 3425, AI4Automate) :
*« Réaliser un système agentique de réponse automatique aux messages électroniques »*, pour le 28 novembre 2026.

Le système lit les e-mails non lus, les trie, cherche l'information utile, rédige une réponse, la fait relire,
puis décide selon une politique d'autonomie configurable : il envoie la réponse seul, ou il la soumet à un humain
qui peut l'approuver, la modifier ou la rejeter. Il ne répond jamais aux robots (newsletters, `noreply`, réponses automatiques).

Il tourne tout de suite en **mode démo** : boîte mail simulée (9 e-mails d'un centre de formation fictif, « FormaPro »)
et LLM hors-ligne, sans compte ni clé API. Il se branche ensuite sur un vrai LLM et une vraie boîte mail par configuration.

## Démarrage rapide

Python 3.10 ou plus récent. Depuis ce dossier (`prototypes/email-auto-reply`) :

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (Linux/macOS : source .venv/bin/activate)
pip install -r requirements.txt

python -m email_agent run         # traite les e-mails non lus
python -m email_agent review      # valide les réponses en attente (approuver / modifier / rejeter)
python -m email_agent report      # rapport de supervision
python -m email_agent reset       # remet la démo à zéro
```

Résultat du `run` sur la boîte de démo :

```
  e-mail                           catégorie                 résultat                       objet
  • 01-horaires-python             demande_information     → envoye_auto                    Horaires de la formation Python
  • 02-tarif-data-science          demande_information     → envoye_auto                    Prix de la formation Data Science
  • 03-attestation                 demande_administrative  → envoye_auto                    Demande d'attestation de formation
  • 04-reclamation-remboursement   reclamation             → en_attente_validation          Formation annulée : je demande un…
  • 05-newsletter                  -                       → ignore_expediteur_automatique  Votre newsletter de novembre
  • 06-spam                        spam                    → sans_reponse_spam              Félicitations ! Vous avez gagné un…
  • 07-partenariat                 autre                   → en_attente_validation          Proposition de partenariat
  • 08-english-online-course       demande_information     → en_attente_validation          Question about the online Python course
  • 09-suivi-inscription           inscription             → envoye_auto                    Re: Inscription formation Cybersécurité

3 réponse(s) attendent une validation : python -m email_agent review
```

Pourquoi ces résultats : la réclamation exige toujours un humain ; la demande de partenariat n'est pas couverte par
la base de connaissances (confiance 0,45) ; l'e-mail en anglais a une confiance de 0,6 en mode démo ; la newsletter
vient d'une adresse `noreply` avec un en-tête `List-Unsubscribe` ; le spam est classé sans réponse.

Les réponses envoyées sont écrites dans `runtime/mailbox/sent/*.eml` (ouvrables avec Outlook ou Thunderbird),
les brouillons dans `runtime/mailbox/drafts/`, la trace dans `runtime/trace.jsonl`.
Avec `run -i`, la validation se fait tout de suite dans le terminal.

## Architecture

```
  load ─► screen ─┬─(expéditeur automatique)────────────────────────────────────► close
                  └► triage ─┬─(pas de réponse : spam, notification)───────────────► close
                             └► research ─► write ─► review ─┬─(à réécrire)─► write
                                                             └► autonomy_gate
                  autonomy_gate ─┬─(auto)────────────────────► deliver ─► close
                                 └─(humain)─► human_validation ─┬─(approuver / modifier)─► deliver
                                                                └─(rejeter)───────────────► close
```

| Étape | Type | Rôle |
|---|---|---|
| `load` | outil | lit l'e-mail et l'historique de la conversation |
| `screen` | règle | écarte les expéditeurs automatiques (adresse `noreply`, en-têtes `Auto-Submitted`, `List-Unsubscribe`, `Precedence: bulk`) pour éviter les boucles de réponses |
| `triage` | **agent** (classifieur) | catégorie, urgence, langue, questions posées, faut-il répondre ? |
| `research` | **agent** (ReAct + outils) | choisit l'outil à appeler (recherche dans la base de connaissances, historique), observe le résultat, recommence au besoin, puis résume les faits trouvés |
| `write` | **agent** (rédacteur) | rédige la réponse uniquement à partir des faits trouvés, dans la langue de l'expéditeur |
| `review` | **agent** (relecteur) | vérifie le brouillon, donne une confiance et des consignes ; peut renvoyer à `write` (`max_revisions`) |
| `autonomy_gate` | règle | applique la politique d'autonomie (voir plus bas) et explique sa décision |
| `human_validation` | humain | met le processus en pause ; reprise possible plus tard, même après redémarrage |
| `deliver` | outil | envoie la réponse ou la dépose en brouillon (`on_approval`) |
| `close` | outil | étiquette l'e-mail (résultat final) |

Les agents échangent des objets JSON par l'état partagé du processus (jamais du texte libre), ce qui rend chaque
passage de relais vérifiable et traçable.

### Concepts et technologies qui les réalisent

Pour faire le lien avec la réunion du 21 novembre (métamodèle d'un côté, technologies de l'autre), voici comment
chaque concept utilisé est réalisé dans ce prototype :

| Concept | Dans ce système | Technologie |
|---|---|---|
| Processus | le graphe ci-dessus | `StateGraph` de **LangGraph** (`email_agent/workflow.py`) |
| Tâche | une étape du graphe | un nœud LangGraph |
| Agent (rôle) | tri, recherche, rédaction, relecture | prompt système (`config.yaml`) + profil LLM (`email_agent/agents.py`) |
| Raisonnement d'agent | recherche itérative | boucle **ReAct** (pensée → action → observation) |
| Outil | messagerie, base de connaissances | serveur **MCP** (`email_agent/mcp_server.py`) ou appel direct |
| Interaction entre agents | données transmises d'étape en étape | état partagé typé du graphe (JSON) |
| Validation humaine | approbation, modification, rejet | `interrupt()` de LangGraph + points de reprise **SQLite** |
| Politique d'autonomie et de sécurité | quand envoyer seul, motifs interdits | section `policies` de `config.yaml`, nœud `autonomy_gate` |
| LLM | modèle utilisé par chaque agent | profils `llm.profiles` : démo, Ollama, Groq, Gemini, OpenAI, Claude |
| Supervision | volumes, taux d'autonomie, latence, tokens | trace JSONL + commande `report` |

## Configuration (`config.yaml`)

Tout ce qui peut changer d'un déploiement à l'autre est dans `config.yaml` : catégories, prompts des agents,
profil LLM, boîte mail, base de connaissances, politique. Le code ne contient aucune règle propre à FormaPro :
pour une autre boîte mail, on change la configuration et le dossier `data/`.

### Politique d'autonomie

| `autonomy` | Comportement |
|---|---|
| `supervised` | toute réponse passe par une validation humaine |
| `semi_autonomous` (démo) | envoi automatique seulement pour `auto_send_categories`, si le relecteur approuve et si la confiance ≥ `min_confidence` |
| `autonomous` | envoi automatique dès que le relecteur approuve avec une confiance ≥ `min_confidence` |

Dans tous les cas : les catégories `always_human_categories` (ici les réclamations) passent par un humain, et une
réponse qui contient un motif de `blocked_patterns` (numéro de carte, mot de passe, IBAN) n'est jamais envoyée seule.
`on_approval: draft` remplace l'envoi par un brouillon dans la boîte mail.

### Choisir le LLM

```bash
python -m email_agent --llm ollama run    # gratuit, en local (installer Ollama puis : ollama pull llama3.1:8b)
python -m email_agent --llm groq run      # clé gratuite sur console.groq.com, à mettre dans .env
python -m email_agent --llm gemini run    # clé gratuite sur aistudio.google.com
python -m email_agent --llm claude run    # clé Anthropic
```

Copiez `.env.example` en `.env` pour les clés (ce fichier n'est jamais commité). Un agent peut utiliser un autre
modèle que les autres avec `agents.<nom>.llm`. Les noms de modèles évoluent vite : vérifiez-les chez le fournisseur.

### Brancher une vraie boîte mail (IMAP/SMTP)

1. Gmail : activez la validation en deux étapes, puis créez un *mot de passe d'application*.
2. Remplissez `EMAIL_USERNAME`, `EMAIL_PASSWORD` et `EMAIL_FROM` dans `.env`.
3. Pour un premier essai, mettez `on_approval: draft` dans `config.yaml` : rien ne sera envoyé, les réponses
   arriveront dans les brouillons de la boîte (dossier `[Gmail]/Drafts`, ou `[Gmail]/Brouillons` si le compte est en français).
4. Lancez `python -m email_agent --mailbox imap --llm groq run`.

Les e-mails traités sont marqués comme lus ; ceux qui attendent une validation sont aussi marqués d'une étoile.

### Outils via MCP

```bash
python -m email_agent --tools mcp run
```

Les outils (lire, chercher, envoyer, brouillon, étiqueter) tournent alors dans un serveur MCP séparé, lancé
automatiquement, et les agents les appellent par le protocole MCP. Le même serveur peut être branché sur n'importe
quel client MCP : `python -m email_agent --config config.yaml mcp-server`.

## Tests

```bash
python -m pytest
```

15 tests, sans réseau ni clé : traitement de bout en bout de la boîte de démo, validation humaine (modifier,
rejeter, reprise après redémarrage), niveaux d'autonomie, mode brouillon, règles de sécurité, refus de répondre
aux robots, repli vers l'humain quand le LLM renvoie n'importe quoi, outils via MCP, et le fournisseur
compatible OpenAI contre un faux serveur local.

## Limites connues

- Le LLM de démo applique des règles simples : il sert à montrer le fonctionnement, pas la qualité des réponses.
  Pour juger la qualité, utilisez un vrai modèle (`--llm`).
- Le connecteur IMAP/SMTP et les profils Claude, Groq, Gemini et OpenAI n'ont pas été testés contre les vrais
  services (pas de compte dans l'environnement de développement) ; le code suit leur documentation.
- La recherche dans la base de connaissances est lexicale (BM25), sans embeddings : un e-mail dans une autre
  langue que la base trouve moins bien l'information.
- Les pièces jointes ne sont pas traitées.

## Organisation du code

```
config.yaml              configuration (LLM, boîte mail, catégories, prompts, politique)
data/inbox/              e-mails de démo (un JSON par message)
data/history/            anciens échanges (contexte des conversations)
data/knowledge/          base de connaissances (Markdown)
email_agent/
  workflow.py            processus LangGraph, politique d'autonomie, validation humaine
  agents.py              agents de tri, recherche (ReAct), rédaction, relecture
  llm.py                 fournisseurs LLM (compatible OpenAI, Anthropic) ; mock_llm.py : LLM de démo
  tools.py               outils et accès direct ou MCP ; mcp_server.py : serveur MCP
  mailbox.py             boîte locale et IMAP/SMTP
  knowledge.py           recherche BM25
  tracing.py             trace et rapport
  cli.py                 ligne de commande
tests/                   tests automatiques
```
