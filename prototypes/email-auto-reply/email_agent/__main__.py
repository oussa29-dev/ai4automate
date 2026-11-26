"""Command line.

    python -m email_agent           process the unread e-mails (asks you to validate when needed)
    python -m email_agent --reset   start the demo again from scratch
"""

from __future__ import annotations

import argparse
import shutil
import sys

from .workflow import load_config, process_inbox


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


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # accents in Windows consoles
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m email_agent")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--reset", action="store_true", help="effacer les réponses et recommencer")
    args = parser.parse_args()
    config = load_config(args.config)

    if args.reset:
        shutil.rmtree(config["output"], ignore_errors=True)
        print("Démo remise à zéro.")
        return

    results = process_inbox(config, ask_in_terminal)
    print("\n" + "─" * 70)
    for r in results:
        print(f"{r['id']:<30} {r['category']:<12} → {r['result']:<24} {r['subject'][:40]}")
    if not results:
        print("Aucun e-mail non lu. (python -m email_agent --reset pour recommencer)")
    else:
        print(f"\nRéponses envoyées : {config['output'] / 'sent'}")


main()
