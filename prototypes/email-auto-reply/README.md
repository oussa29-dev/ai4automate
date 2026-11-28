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
| `mailbox.py` | la boîte mail de démo (fichiers) et la vraie boîte Gmail (IMAP pour lire, SMTP pour envoyer) |
| `__main__.py` | la ligne de commande (lit aussi le fichier `.env`) |

Tout ce qui est propre à FormaPro est dans `config.yaml` (catégories, prompts des agents, politique) et dans
`data/` (e-mails, FAQ). Pour une autre boîte mail, on change ces fichiers, pas le code : c'est exactement ce que fait
`config-gmail.yaml` pour votre propre boîte (autre boîte, autre LLM, autres catégories, autre politique).

## Brancher votre boîte Gmail et Gemini

Même code, autre configuration : `config-gmail.yaml` lit **votre vraie boîte Gmail** (IMAP), fait travailler les
trois agents avec **Gemini** (`gemini-3.5-flash-lite`), et envoie la réponse par SMTP **seulement après votre
validation** dans le terminal. Elle arrive dans la même conversation Gmail que le message d'origine.

1. **Mot de passe d'application Gmail.** Activez la validation en deux étapes sur votre compte Google, puis créez un
   mot de passe d'application sur <https://myaccount.google.com/apppasswords> (16 lettres).
2. **Fichier `.env`.** Dans ce dossier, copiez `.env.example` en `.env` et remplissez les trois lignes :

   ```
   GEMINI_API_KEY=votre-clé-gemini
   GMAIL_ADDRESS=votre.adresse@domaine
   GMAIL_APP_PASSWORD=les 16 lettres
   ```

   `.env` est ignoré par Git : il ne part jamais sur GitHub.
3. **Tester les connexions** (ne lit ni n'envoie aucun e-mail) :

   ```bash
   python -m email_agent --config config-gmail.yaml --check
   ```

4. **Lancer** : envoyez-vous un e-mail depuis une autre adresse, puis

   ```bash
   python -m email_agent --config config-gmail.yaml
   ```

Ce qu'il faut savoir :

- **Rien ne part sans vous** : dans `config-gmail.yaml`, `auto_send_categories` est vide, donc chaque réponse passe
  par la validation humaine (approuver, modifier, rejeter).
- **Prudence sur la boîte** : seuls les e-mails non lus des 3 derniers jours sont lus, 5 au plus par lancement. Ils
  restent non lus dans Gmail (`mark_as_read: false`). Les e-mails déjà traités sont notés dans `runtime-gmail/`
  (`--reset` pour les oublier).
- **Mode brouillon** : avec `mode: draft`, la réponse validée est déposée dans vos brouillons Gmail au lieu d'être
  envoyée.
- **Ce que l'assistant peut dire** est dans `data/faq-perso.md`. Complétez-le (disponibilités, liens...) : le
  rédacteur n'invente rien en dehors de ce fichier.
- Les robots (newsletters, `noreply`) et les spams sont ignorés, comme dans la démo.

Si la page des mots de passe d'application est indisponible, l'administrateur du domaine l'a désactivée : il faudra
passer par l'API Gmail (OAuth), qui n'est pas encore implémentée ici.

## Utiliser un autre LLM

Le bloc `llm` accepte tout service compatible avec l'API d'OpenAI :

- **Gemini** : `base_url: https://generativelanguage.googleapis.com/v1beta/openai`, `model: gemini-3.5-flash-lite`,
  `api_key_env: GEMINI_API_KEY` (c'est ce qu'utilise `config-gmail.yaml`).
- **Ollama** (gratuit, en local) : installez Ollama, lancez `ollama pull llama3.1:8b`, et gardez
  `base_url: http://localhost:11434/v1` et `model: llama3.1:8b`.
- **Groq** (clé gratuite sur console.groq.com) : `base_url: https://api.groq.com/openai/v1`,
  `model: llama-3.3-70b-versatile`, `api_key_env: GROQ_API_KEY`, puis ajoutez `GROQ_API_KEY` dans `.env`.

Les noms de modèles évoluent : vérifiez-les chez le fournisseur.

## Limites

- Le LLM de démo montre le fonctionnement, pas la qualité des réponses : pour cela, il faut un vrai LLM.
- La connexion Gmail est testée avec de faux serveurs IMAP/SMTP (`tests/test_gmail.py`), pas encore sur un vrai
  compte : faites d'abord `--check`.
- La validation se fait dans le terminal, pendant l'exécution.
- La recherche dans la FAQ compte les mots en commun, sans analyse du sens.
