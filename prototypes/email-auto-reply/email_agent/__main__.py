"""Command line.

    python -m email_agent                              demo: fake mailbox, demo LLM
    python -m email_agent --config config-gmail.yaml   your Gmail account + Gemini (secrets in .env)
    python -m email_agent --config config-gmail.yaml --check   test the Gmail and Gemini connections only
    python -m email_agent --reset                      forget the e-mails already processed
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from .llm import create_llm
from .mailbox import create_mailbox
from .workflow import load_config, process_inbox


def load_env(path: Path) -> None:
    """Read KEY=value lines from .env into the environment (variables already set win)."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def ask_in_terminal(payload: dict) -> dict:
    email = payload["email"]
    print("\n" + "─" * 70)
    print(f"VALIDATION HUMAINE · {email['from']} · « {email['subject']} »")
    print("\nMessage reçu :\n" + email["body"])
    print("\nBrouillon proposé :\n" + payload["draft"])
    print("\nPourquoi on vous demande : " + " ; ".join(payload["reasons"]))
    while True:
        choice = input("\n[a]pprouver · [m]odifier · [r]ejeter > ").strip().lower()
        if choice == "a":
            return {"action": "approve"}
        if choice == "r":
            return {"action": "reject"}
        if choice == "m":
            print("Nouvelle réponse (terminez par une ligne contenant seulement « . ») :")
            lines = iter(input, ".")
            return {"action": "edit", "body": "\n".join(lines)}


def check(config: dict) -> None:
    mailbox = create_mailbox(config)
    print("Boîte mail :", mailbox.check() if hasattr(mailbox, "check") else "démo (fichiers)")
    if config["llm"].get("provider", "demo") == "demo":
        print("LLM : démo (règles simples, sans clé)")
        return
    answer = create_llm(config["llm"]).complete("check", "Réponds en un mot.", "Dis bonjour.", {})
    print(f"LLM {config['llm']['model']} :", answer.strip()[:80])


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # accents in Windows consoles
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m email_agent")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--reset", action="store_true", help="oublier les e-mails déjà traités")
    parser.add_argument("--check", action="store_true", help="tester la connexion à la boîte mail et au LLM")
    args = parser.parse_args()
    load_env(Path(args.config).resolve().parent / ".env")
    config = load_config(args.config)

    if args.reset:
        shutil.rmtree(config["output"], ignore_errors=True)
        print("Remis à zéro : les e-mails seront traités à nouveau.")
        return
    if args.check:
        check(config)
        return

    results = process_inbox(config, ask_in_terminal)
    print("\n" + "─" * 70)
    for r in results:
        print(f"{r['id']:<30} {r['category']:<12} → {r['result']:<26} {r['subject'][:40]}")
    if not results:
        print("Aucun e-mail non lu à traiter. (--reset pour recommencer)")
    else:
        print(f"\nCopie des réponses : {config['output'] / 'sent'}")


try:
    main()
except RuntimeError as error:  # missing secret in .env, etc.: a clear message instead of a traceback
    sys.exit(f"Erreur : {error}")
