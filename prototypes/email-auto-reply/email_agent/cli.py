"""Command-line interface.

    python -m email_agent run            process unread e-mails (pending validations are kept)
    python -m email_agent run -i         same, and ask for validation in the terminal right away
    python -m email_agent review         validate / edit / reject pending replies
    python -m email_agent report         figures from the trace (volumes, autonomy rate, latency)
    python -m email_agent inbox          list unread e-mails
    python -m email_agent reset          clear runtime data (demo state, sent mail, traces)
    python -m email_agent mcp-server     expose the tools as an MCP server (stdio)

Global options: --config FILE (default: config.yaml), --llm PROFILE, --tools local|mcp,
                --mailbox local|imap
"""

from __future__ import annotations

import argparse
import shutil
import sys
import textwrap
from pathlib import Path
from typing import Any

from .config import load_config
from .tracing import summarize

LINE = "─" * 72


def _short(text: str, width: int = 68) -> str:
    return textwrap.shorten((text or "").replace("\n", " "), width=width, placeholder="…")


def _indent(text: str) -> str:
    return textwrap.indent(text or "", "    │ ")


def show_validation(payload: dict[str, Any]) -> None:
    print(LINE)
    print(f"  VALIDATION HUMAINE · e-mail {payload['email_id']} · catégorie {payload.get('category')}")
    print(f"  De : {payload.get('from')}\n  Objet : {payload.get('subject')}")
    print("  Message reçu :")
    print(_indent(payload.get("body", "")))
    print("  Brouillon proposé :")
    print(_indent(payload.get("draft", "")))
    review = payload.get("review") or {}
    print(f"  Relecteur : approuvé={review.get('approved')} · confiance={review.get('confidence')}")
    for issue in review.get("issues") or []:
        print(f"    - {issue}")
    print("  Pourquoi une validation est demandée :")
    for r in payload.get("reasons") or []:
        print(f"    - {r}")
    print(LINE)


def read_multiline() -> str:
    print("  Saisissez la nouvelle réponse. Terminez par une ligne contenant seulement « . »")
    lines = []
    while True:
        line = input()
        if line.strip() == ".":
            break
        lines.append(line)
    return "\n".join(lines).strip()


def ask_terminal(payload: dict[str, Any]) -> dict[str, Any] | None:
    show_validation(payload)
    while True:
        choice = input("  [a]pprouver · [m]odifier · [r]ejeter · [p]lus tard > ").strip().lower()
        if choice in ("a", "approuver"):
            return {"action": "approve"}
        if choice in ("m", "modifier"):
            body = read_multiline()
            if body:
                return {"action": "edit", "body": body}
        if choice in ("r", "rejeter"):
            return {"action": "reject"}
        if choice in ("p", "plus tard", ""):
            return None


def print_result(res: dict[str, Any]) -> None:
    state = res.get("state") or {}
    email = state.get("email") or {}
    triage = state.get("triage") or {}
    subject = email.get("subject") or (res.get("payload") or {}).get("subject", "")
    cat = triage.get("category") or (res.get("payload") or {}).get("category") or "-"
    print(f"  • {res['email_id']:<30} {cat:<23} → {res['label']:<30} {_short(subject, 40)}")


def cmd_run(assistant, args) -> None:
    from .workflow import PENDING_LABEL

    print(f"Traitement des e-mails non lus (LLM : {assistant.config.llm_profile_name()}, "
          f"outils : {assistant.gateway.transport}, autonomie : {assistant.config.policies.get('autonomy')})")
    print(f"  {'e-mail':<32} {'catégorie':<23}   {'résultat':<30} objet")
    results = assistant.process_inbox(ask=ask_terminal if args.interactive else None, limit=args.limit,
                                      on_result=print_result)
    if not results:
        print("  (aucun e-mail non lu)")
    pending = [r for r in results if r["label"] == PENDING_LABEL]
    if pending:
        print(f"\n{len(pending)} réponse(s) attendent une validation : python -m email_agent review")


def cmd_review(assistant, args) -> None:
    pending = assistant.pending()
    if args.id:
        if args.action == "edit" and not args.body_file:
            sys.exit("--action edit requires --body-file")
        answer: dict[str, Any] = {"action": args.action or "approve"}
        if args.body_file:
            answer["body"] = Path(args.body_file).read_text(encoding="utf-8")
        print_result(assistant.resume(args.id, answer))
        return
    if not pending:
        print("Aucune réponse en attente de validation.")
        return
    for payload in pending:
        answer = ask_terminal(payload)
        if answer is not None:
            print_result(assistant.resume(payload["email_id"], answer))


def cmd_report(config) -> None:
    s = summarize(config.runtime_dir / "trace.jsonl")
    if not s:
        print("Pas encore de trace. Lancez d'abord : python -m email_agent run")
        return
    total = s["emails"] or 1
    auto = s["routes"].get("auto", 0)
    replied = sum(v for k, v in s["outcomes"].items() if k.startswith(("envoye", "brouillon")))
    print("Rapport de supervision")
    print(LINE)
    print(f"  E-mails traités jusqu'au bout : {s['emails']}  (exécutions : {s['runs']})")
    print("  Résultats :")
    for k, v in sorted(s["outcomes"].items(), key=lambda x: -x[1]):
        print(f"    {k:<34} {v}")
    print("  Catégories :", ", ".join(f"{k}={v}" for k, v in s["categories"].items()))
    routes = s["routes"]
    if routes:
        print(f"  Décision d'autonomie : auto={auto}, humain={routes.get('human', 0)} "
              f"→ taux d'automatisation {auto / max(1, sum(routes.values())):.0%} des réponses rédigées")
    print(f"  Réponses envoyées ou mises en brouillon : {replied}/{total}")
    if s["human_actions"]:
        print("  Actions humaines :", ", ".join(f"{k}={v}" for k, v in s["human_actions"].items()))
    print(f"  Appels LLM : {s['llm_calls']} · tokens entrée/sortie : {s['tokens_in']}/{s['tokens_out']}")
    print("  Appels d'outils :", ", ".join(f"{k}={v}" for k, v in s["tool_calls"].items()))
    print("  Durée moyenne par étape (ms) :",
          ", ".join(f"{k}={v}" for k, v in s["avg_step_ms"].items()))
    print(f"  Erreurs : {s['errors']}")


def cmd_inbox(gateway) -> None:
    items = gateway.call("list_unread")
    for m in items:
        print(f"  • {m['id']:<22} {m['from']:<34} {_short(m['subject'], 50)}")
    print(f"{len(items)} e-mail(s) non lu(s)")


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # Windows consoles
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(prog="python -m email_agent", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="config.yaml", help="fichier de configuration YAML")
    parser.add_argument("--llm", help="profil LLM à utiliser (voir llm.profiles dans la configuration)")
    parser.add_argument("--tools", choices=["local", "mcp"], help="accès aux outils : direct ou via MCP")
    parser.add_argument("--mailbox", choices=["local", "imap"], help="boîte de démo ou vraie boîte IMAP/SMTP")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="traiter les e-mails non lus")
    p_run.add_argument("-i", "--interactive", action="store_true", help="valider dans le terminal")
    p_run.add_argument("--limit", type=int)
    p_rev = sub.add_parser("review", help="valider les réponses en attente")
    p_rev.add_argument("--id", help="e-mail à valider sans interaction")
    p_rev.add_argument("--action", choices=["approve", "edit", "reject"])
    p_rev.add_argument("--body-file", help="texte de la réponse modifiée (avec --action edit)")
    sub.add_parser("report", help="rapport de supervision")
    sub.add_parser("inbox", help="lister les e-mails non lus")
    sub.add_parser("reset", help="effacer les données d'exécution")
    sub.add_parser("mcp-server", help="serveur MCP (stdio) des outils")
    args = parser.parse_args(argv)

    config = load_config(args.config, llm_profile=args.llm)
    if args.tools:
        config.raw.setdefault("tools", {})["transport"] = args.tools
    if args.mailbox:
        config.raw.setdefault("mailbox", {})["type"] = args.mailbox

    if args.command == "mcp-server":
        from .mcp_server import serve

        serve(config)
        return
    if args.command == "report":
        cmd_report(config)
        return
    if args.command == "reset":
        shutil.rmtree(config.runtime_dir, ignore_errors=True)
        print(f"Données d'exécution effacées ({config.runtime_dir}).")
        return
    if args.command == "inbox":
        from .tools import create_gateway

        gw = create_gateway(config)
        try:
            cmd_inbox(gw)
        finally:
            gw.close()
        return

    from .workflow import EmailAssistant

    assistant = EmailAssistant(config)
    try:
        if args.command == "run":
            cmd_run(assistant, args)
        elif args.command == "review":
            cmd_review(assistant, args)
    finally:
        assistant.close()
