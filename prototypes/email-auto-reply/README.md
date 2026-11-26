# Système agentique de réponse automatique aux e-mails

Travail demandé à la réunion d'encadrement du 21 novembre 2026 (PFE 3425, AI4Automate) :
*« Réaliser un système agentique de réponse automatique aux messages électroniques »*.

Pour chaque e-mail non lu, trois agents travaillent à la suite : **le tri** classe le message, **la rédaction**
cherche dans la FAQ puis écrit la réponse, **la relecture** vérifie le brouillon et donne une note de confiance.
Une règle décide ensuite : soit la réponse part seule, soit elle est montrée à un humain, qui peut l'approuver,
la modifier ou la rejeter. Le système ne répond jamais aux robots (adresses `noreply`, newsletters) ni aux spams.

La démo tourne **sans clé API** : 6 e-mails reçus par un centre de formation fictif, « FormaPro », et un LLM de démo
qui suit des règles simples.

## Lancer la démo

Python 3.10 ou plus récent, depuis ce dossier :

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows   (Linux/macOS : source .venv/bin/activate)
pip install -r requirements.txt

python -m email_agent           # traite les e-mails ; demande votre validation quand il le faut
python -m email_agent --reset   # pour recommencer la démo
python -m pytest                # tests
```

Résultat (en approuvant les deux validations demandées) :

```
01-horaires-python             question     → envoye_auto              Horaires de la formation Python
02-tarif-data-science          question     → envoye_auto              Prix de la formation Data Science
03-reclamation-remboursement   reclamation  → envoye_apres_validation  Formation annulée : je demande un rembou
04-newsletter                  -            → ignore_robot             Votre newsletter de novembre
05-spam                        spam         → ignore_spam              Félicitations ! Vous avez gagné un smart
06-partenariat                 autre        → envoye_apres_validation  Proposition de partenariat
```

- Les deux questions trouvent leur réponse dans la FAQ : elles partent seules.
- La réclamation passe toujours par un humain (seule la catégorie `question` peut partir seule).
- La demande de partenariat n'est pas dans la FAQ : confiance faible, donc validation humaine.
- La newsletter vient d'une adresse `noreply` ; le spam est classé sans réponse.

Les réponses envoyées sont écrites dans `runtime/sent/*.eml` (ouvrables avec Outlook ou Thunderbird).

## Comment c'est construit

```
check_sender ─┬─(robot)──────────────────────────────────────────────────► finish
              └► triage ─┬─(spam)────────────────────────────────────────► finish
                         └► write ─► review ─► decide ─┬─(auto)──────────► send ─► finish
                                                       └► human_validation ─┬─(approuver / modifier)─► send
                                                                            └─(rejeter)──────────────► finish
```

| Concept | Dans ce système | Technologie |
|---|---|---|
| Processus | le graphe ci-dessus | `StateGraph` de **LangGraph** |
| Tâche | une étape du graphe | un nœud LangGraph |
| Agent | tri, rédaction, relecture | un rôle (prompt dans `config.yaml`) + un LLM |
| Outil | recherche dans la FAQ, envoi de la réponse | fonctions Python appelées par les étapes |
| Interaction entre agents | le tri, les extraits de FAQ et le brouillon passent d'une étape à l'autre | état partagé du graphe (JSON) |
| Validation humaine | approuver, modifier, rejeter | `interrupt()` de LangGraph |
| Politique d'autonomie | quand la réponse peut partir seule | section `policy` de `config.yaml` |

Cinq fichiers de code dans `email_agent/` :

| Fichier | Contenu |
|---|---|
| `workflow.py` | le processus LangGraph, la règle de décision, la validation humaine |
| `agents.py` | les trois agents et l'outil de recherche dans la FAQ |
| `llm.py` | le LLM de démo et le client pour un vrai LLM |
| `mailbox.py` | la boîte mail de démo (lecture des e-mails, écriture des réponses) |
| `__main__.py` | la ligne de commande |

Tout ce qui est propre à FormaPro est dans `config.yaml` (catégories, prompts des agents, politique) et dans
`data/` (e-mails, FAQ). Pour une autre boîte mail, on change ces fichiers, pas le code.

## Utiliser un vrai LLM

Dans `config.yaml`, remplacez `provider: demo` par `provider: openai_compatible`. Cela fonctionne avec tout service
compatible avec l'API d'OpenAI, par exemple :

- **Ollama** (gratuit, en local) : installez Ollama, lancez `ollama pull llama3.1:8b`, et gardez
  `base_url: http://localhost:11434/v1` et `model: llama3.1:8b`.
- **Groq** (clé gratuite sur console.groq.com) : `base_url: https://api.groq.com/openai/v1`,
  `model: llama-3.3-70b-versatile`, `api_key_env: GROQ_API_KEY`, puis définissez la variable d'environnement `GROQ_API_KEY`.

Les noms de modèles évoluent : vérifiez-les chez le fournisseur.

## Limites

- Le LLM de démo montre le fonctionnement, pas la qualité des réponses : pour cela, il faut un vrai LLM.
- La boîte mail est simulée (fichiers). Brancher une vraie boîte (IMAP/SMTP) est une étape suivante possible.
- La recherche dans la FAQ compte les mots en commun, sans analyse du sens.
