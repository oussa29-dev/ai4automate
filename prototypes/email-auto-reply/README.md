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
| `mailbox.py` | la boîte de démo (fichiers), Gmail par l'API Gmail (OAuth), ou toute boîte IMAP/SMTP |
| `__main__.py` | la ligne de commande (lit aussi le fichier `.env`) |

Tout ce qui est propre à FormaPro est dans `config.yaml` (catégories, prompts des agents, politique) et dans
`data/` (e-mails, FAQ). Pour une autre boîte mail, on change ces fichiers, pas le code : c'est exactement ce que fait
`config-gmail.yaml` pour votre propre boîte (autre boîte, autre LLM, autres catégories, autre politique).

## Brancher votre boîte Gmail et Gemini

Même code, autre configuration : `config-gmail.yaml` lit **votre vraie boîte Gmail** par l'**API Gmail**, fait
travailler les trois agents avec **Gemini** (`gemini-3.5-flash-lite`), et envoie la réponse **seulement après votre
validation** dans le terminal. La réponse arrive dans la même conversation Gmail que le message d'origine.

La connexion à Gmail se fait par **OAuth** : vous vous connectez une fois dans le navigateur, et aucun mot de passe
n'est enregistré. C'est la méthode qui marche avec les comptes d'école (Google Workspace), où les mots de passe
d'application sont souvent bloqués.

### 1. Installer et mettre la clé Gemini

```bash
pip install -r requirements.txt
```

Copiez `.env.example` en `.env` (dans ce dossier) et mettez votre clé : `GEMINI_API_KEY=votre-clé`.

### 2. Créer le client OAuth dans Google Cloud (une seule fois, environ 10 minutes)

Connectez-vous à Google Cloud **avec votre compte d'école** (celui dont vous voulez lire les e-mails).

1. **Projet.** Ouvrez <https://console.cloud.google.com/projectcreate>, nommez le projet `ai4automate`, puis cliquez
   sur **Créer**. Vérifiez en haut de la page que ce projet est bien sélectionné.
2. **API Gmail.** Ouvrez <https://console.cloud.google.com/apis/library/gmail.googleapis.com> et cliquez sur
   **Activer**.
3. **Écran de consentement.** Ouvrez <https://console.cloud.google.com/auth/overview> et cliquez sur **Commencer** :
   - *Nom de l'application* : `ai4automate` ; *Adresse e-mail d'assistance* : votre adresse ;
   - *Cible* (Audience) : choisissez **Interne** si c'est proposé (compte d'école). Sinon, choisissez **Externe**,
     puis, dans **Cible** > **Utilisateurs test**, ajoutez votre propre adresse ;
   - *Coordonnées* : votre adresse ; acceptez les conditions, puis **Créer**.
4. **Client OAuth.** Ouvrez <https://console.cloud.google.com/auth/clients>, cliquez sur **Créer un client** :
   - *Type d'application* : **Application de bureau** ; *Nom* : `ai4automate` ; **Créer** ;
   - dans la fenêtre qui s'ouvre, cliquez sur **Télécharger le fichier JSON**.
5. **Fichier.** Renommez le fichier téléchargé en `credentials.json` et placez-le ici :
   `prototypes/email-auto-reply/secrets/credentials.json` (créez le dossier `secrets`). Ce dossier est ignoré par Git.

### 3. Première connexion

```bash
python -m email_agent --config config-gmail.yaml --check
```

Une page s'ouvre dans le navigateur :

1. Choisissez votre compte d'école.
2. Si Google affiche « Google n'a pas validé cette application », cliquez sur **Paramètres avancés**, puis sur
   **Accéder à ai4automate (non sécurisé)**. C'est normal : l'application est la vôtre et n'a pas été soumise à
   Google.
3. Autorisez l'accès à Gmail, puis revenez au terminal. Il doit afficher `connecté à ... (API Gmail)` et la réponse
   de Gemini.

L'autorisation est enregistrée dans `secrets/token.json` : les lancements suivants ne la redemandent pas. Pour la
retirer, supprimez ce fichier, ou révoquez l'accès sur <https://myaccount.google.com/permissions>.
Avec une cible **Externe** en mode test, Google fait expirer l'autorisation au bout de 7 jours : le programme
rouvre alors simplement le navigateur pour vous reconnecter.

### 4. Lancer

Envoyez-vous un e-mail depuis une autre adresse, puis :

```bash
python -m email_agent --config config-gmail.yaml
```

### Ce qu'il faut savoir

- **Rien ne part sans vous** : dans `config-gmail.yaml`, `auto_send_categories` est vide, donc chaque réponse passe
  par la validation humaine (approuver, modifier, rejeter).
- **Prudence sur la boîte** : seuls les e-mails non lus des 3 derniers jours sont lus, 5 au plus par lancement. Ils
  restent non lus dans Gmail (`mark_as_read: false`). Les e-mails déjà traités sont notés dans `runtime-gmail/`
  (`--reset` pour les oublier).
- **Mode brouillon** : avec `mode: draft`, la réponse validée est déposée dans vos brouillons Gmail au lieu d'être
  envoyée.
- **Ce que l'assistant peut dire** est dans `data/faq-perso.md`. Complétez-le (disponibilités, liens...) : le
  rédacteur n'invente rien en dehors de ce fichier.
- **Les robots sont ignorés** sans appeler Gemini : expéditeurs automatiques (`noreply`, `notify`, `newsletter`...,
  liste `ignored_senders`), e-mails marqués comme envoyés en masse (en-têtes `List-Unsubscribe`, `Auto-Submitted`,
  `Precedence: bulk`), et les onglets Promotions, Réseaux sociaux, Notifications et Forums de Gmail (`gmail_query`).
  Les spams sont classés et ignorés.
- Les caractères invisibles que les newsletters ajoutent pour la mise en page sont retirés du texte.

### Si Google bloque l'accès

- **« Accès bloqué : … n'a pas été autorisée par votre administrateur »**, ou impossible de créer le projet :
  l'administrateur du domaine limite les applications. Pour la démo, utilisez un compte Gmail personnel
  (`@gmail.com`) : refaites les étapes 2 et 3 avec ce compte.
- **Autre option, avec un compte où les mots de passe d'application existent** (compte Gmail personnel avec la
  validation en deux étapes) : mettez `type: imap` dans `config-gmail.yaml`, créez un mot de passe sur
  <https://myaccount.google.com/apppasswords>, et remplissez `GMAIL_ADDRESS` et `GMAIL_APP_PASSWORD` dans `.env`.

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
- Les connexions Gmail (API et IMAP/SMTP) sont testées avec de faux serveurs (`tests/test_gmail.py`), pas encore
  sur un vrai compte : faites d'abord `--check`.
- La validation se fait dans le terminal, pendant l'exécution.
- La recherche dans la FAQ compte les mots en commun, sans analyse du sens.
