"""Mailbox connectors.

Two interchangeable implementations behind the same interface:

* ``LocalMailbox``: a folder of JSON messages, used for the demo and the tests.
  Sent replies and drafts are written as ``.eml`` files you can open in any mail client.
* ``ImapSmtpMailbox``: a real mailbox (Gmail, Outlook, ...) over IMAP + SMTP.
  Credentials come from environment variables, never from the YAML file.
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import json
import os
import re
import smtplib
import ssl
import time
from abc import ABC, abstractmethod
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any

_PREFIX = re.compile(r"^\s*((re|tr|fw|fwd|aw)\s*:\s*)+", re.IGNORECASE)


def normalize_subject(subject: str) -> str:
    return _PREFIX.sub("", subject or "").strip().lower()


def reply_subject(subject: str) -> str:
    subject = subject or ""
    return subject if re.match(r"^\s*re\s*:", subject, re.IGNORECASE) else f"Re: {subject}".strip()


def build_reply(original: dict[str, Any], body: str, from_address: str, subject: str | None = None,
                cte: str = "quoted-printable") -> EmailMessage:
    """Build a correctly threaded reply (In-Reply-To / References headers)."""
    msg = EmailMessage()
    msg["From"] = from_address
    msg["To"] = original.get("reply_to") or original["from"]
    msg["Subject"] = subject or reply_subject(original.get("subject", ""))
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(from_address.split("@")[-1] or "localhost"))
    # Marks the message as machine-generated so that other assistants don't answer it (RFC 3834).
    msg["Auto-Submitted"] = "auto-replied"
    parent_id = original.get("message_id")
    if parent_id:
        msg["In-Reply-To"] = parent_id
        refs = (original.get("references") or "").split()
        msg["References"] = " ".join(refs + [parent_id])
    msg.set_content(body, cte=cte)
    return msg


def parse_message(raw: bytes, msg_id: str) -> dict[str, Any]:
    """Convert an RFC 822 message into the dict used everywhere in the agent."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, addr = parseaddr(str(msg.get("From", "")))
    body_part = msg.get_body(preferencelist=("plain", "html"))
    body = body_part.get_content() if body_part is not None else ""
    if body_part is not None and body_part.get_content_type() == "text/html":
        body = re.sub(r"<[^>]+>", " ", body)
    try:
        date = parsedate_to_datetime(str(msg.get("Date"))).isoformat()
    except (TypeError, ValueError):
        date = ""
    return {
        "id": msg_id,
        "from": addr,
        "from_name": name,
        "reply_to": parseaddr(str(msg.get("Reply-To", "")))[1] or None,
        "to": [a for _, a in getaddresses([str(msg.get("To", ""))])],
        "subject": str(msg.get("Subject", "")),
        "date": date,
        "body": body.strip(),
        "message_id": str(msg.get("Message-ID", "")) or None,
        "in_reply_to": str(msg.get("In-Reply-To", "")) or None,
        "references": str(msg.get("References", "")) or None,
        "headers": {
            "auto_submitted": str(msg.get("Auto-Submitted", "")) or None,
            "list_unsubscribe": str(msg.get("List-Unsubscribe", "")) or None,
            "precedence": str(msg.get("Precedence", "")) or None,
        },
    }


class Mailbox(ABC):
    from_address: str

    @abstractmethod
    def list_unread(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def get_message(self, message_id: str) -> dict[str, Any]: ...

    @abstractmethod
    def get_thread(self, message_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def send_reply(self, message_id: str, body: str, subject: str | None = None) -> dict[str, Any]: ...

    @abstractmethod
    def save_draft(self, message_id: str, body: str, subject: str | None = None) -> dict[str, Any]: ...

    @abstractmethod
    def mark_processed(self, message_id: str, label: str) -> dict[str, Any]: ...


class LocalMailbox(Mailbox):
    """Inbox = folder of JSON files (read-only). State, sent mail and drafts go to ``runtime``."""

    def __init__(self, inbox: Path, runtime: Path, from_address: str, history: Path | None = None):
        self.inbox = inbox
        self.history = history  # earlier, already-handled messages (only used as conversation context)
        self.root = runtime / "mailbox"
        self.sent_dir = self.root / "sent"
        self.drafts_dir = self.root / "drafts"
        for d in (self.sent_dir, self.drafts_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.state_file = self.root / "state.json"
        self.from_address = from_address

    def _state(self) -> dict[str, Any]:
        if self.state_file.is_file():
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        return {}

    def _save_state(self, state: dict[str, Any]) -> None:
        self.state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _all(self, folder: Path | None = None) -> list[dict[str, Any]]:
        messages = []
        folder = folder or self.inbox
        if not folder.is_dir():
            return []
        for f in sorted(folder.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            data.setdefault("id", f.stem)
            data.setdefault("headers", {})
            data.setdefault("message_id", f"<{f.stem}@demo.local>")
            messages.append(data)
        return sorted(messages, key=lambda m: m.get("date", ""))

    def list_unread(self) -> list[dict[str, Any]]:
        state = self._state()
        return [
            {"id": m["id"], "from": m["from"], "subject": m.get("subject", ""), "date": m.get("date", "")}
            for m in self._all()
            if m["id"] not in state
        ]

    def get_message(self, message_id: str) -> dict[str, Any]:
        for m in self._all():
            if m["id"] == message_id:
                return m
        raise KeyError(f"Unknown message {message_id}")

    def get_thread(self, message_id: str) -> list[dict[str, Any]]:
        current = self.get_message(message_id)
        key = normalize_subject(current.get("subject", ""))
        candidates = self._all() + (self._all(self.history) if self.history else [])
        history = [
            {k: m.get(k) for k in ("id", "from", "subject", "date", "body")}
            for m in sorted(candidates, key=lambda m: m.get("date", ""))
            if m["id"] != message_id and normalize_subject(m.get("subject", "")) == key
            and m.get("date", "") <= current.get("date", "")
        ]
        return history[-5:]

    def _write(self, folder: Path, message_id: str, body: str, subject: str | None) -> Path:
        # 8bit keeps the .eml files readable in a text editor (they are never sent over SMTP)
        msg = build_reply(self.get_message(message_id), body, self.from_address, subject, cte="8bit")
        path = folder / f"{message_id}.eml"
        path.write_bytes(bytes(msg))
        return path

    def send_reply(self, message_id: str, body: str, subject: str | None = None) -> dict[str, Any]:
        path = self._write(self.sent_dir, message_id, body, subject)
        return {"status": "sent", "to": self.get_message(message_id)["from"], "file": str(path)}

    def save_draft(self, message_id: str, body: str, subject: str | None = None) -> dict[str, Any]:
        path = self._write(self.drafts_dir, message_id, body, subject)
        return {"status": "draft_saved", "file": str(path)}

    def mark_processed(self, message_id: str, label: str) -> dict[str, Any]:
        state = self._state()
        state[message_id] = {"label": label, "at": datetime.now().isoformat(timespec="seconds")}
        self._save_state(state)
        return {"status": "ok", "label": label}


class ImapSmtpMailbox(Mailbox):
    """Real mailbox over IMAP (read, drafts, flags) and SMTP (send).

    For Gmail: enable 2-step verification and create an *app password*; IMAP host
    imap.gmail.com:993, SMTP host smtp.gmail.com:465, drafts folder "[Gmail]/Drafts"
    (or "[Gmail]/Brouillons" when the account is in French).
    """

    def __init__(self, cfg: dict[str, Any]):
        def env(key: str, default: str | None = None) -> str | None:
            name = cfg.get(key)
            return os.environ.get(name, default) if name else default

        self.imap_host = env("imap_host_env") or cfg.get("imap_host")
        self.imap_port = int(cfg.get("imap_port", 993))
        self.smtp_host = env("smtp_host_env") or cfg.get("smtp_host")
        self.smtp_port = int(cfg.get("smtp_port", 465))
        self.username = env("username_env")
        self.password = env("password_env")
        self.folder = cfg.get("folder", "INBOX")
        self.drafts_folder = cfg.get("drafts_folder", "Drafts")
        self.max_messages = int(cfg.get("max_messages", 20))
        self.from_address = env("from_address_env") or self.username or ""
        missing = [n for n, v in (("IMAP host", self.imap_host), ("SMTP host", self.smtp_host),
                                  ("username", self.username), ("password", self.password)) if not v]
        if missing:
            raise RuntimeError("IMAP/SMTP mailbox is missing: " + ", ".join(missing)
                               + ". Set them in .env (see .env.example).")
        self._cache: dict[str, dict[str, Any]] = {}

    def _imap(self) -> imaplib.IMAP4_SSL:
        conn = imaplib.IMAP4_SSL(self.imap_host, self.imap_port, ssl_context=ssl.create_default_context())
        conn.login(self.username, self.password)
        conn.select(self._quote(self.folder))
        return conn

    @staticmethod
    def _quote(name: str) -> str:
        return name if name.startswith('"') else f'"{name}"'

    def _fetch(self, conn: imaplib.IMAP4_SSL, uid: str) -> dict[str, Any]:
        typ, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
        if typ != "OK" or not data or not isinstance(data[0], tuple):
            raise KeyError(f"Cannot fetch message UID {uid}")
        msg = parse_message(data[0][1], uid)
        self._cache[uid] = msg
        return msg

    def list_unread(self) -> list[dict[str, Any]]:
        conn = self._imap()
        try:
            typ, data = conn.uid("SEARCH", None, "UNSEEN")
            uids = data[0].split()[-self.max_messages:] if typ == "OK" and data and data[0] else []
            out = []
            for uid in uids:
                m = self._fetch(conn, uid.decode())
                out.append({"id": m["id"], "from": m["from"], "subject": m["subject"], "date": m["date"]})
            return out
        finally:
            conn.logout()

    def get_message(self, message_id: str) -> dict[str, Any]:
        if message_id in self._cache:
            return self._cache[message_id]
        conn = self._imap()
        try:
            return self._fetch(conn, message_id)
        finally:
            conn.logout()

    def get_thread(self, message_id: str) -> list[dict[str, Any]]:
        current = self.get_message(message_id)
        subject = normalize_subject(current["subject"]).replace('"', "")[:60]
        if not subject:
            return []
        conn = self._imap()
        try:
            typ, data = conn.uid("SEARCH", "CHARSET", "UTF-8", "SUBJECT", f'"{subject}"')
            if typ != "OK" or not data or not data[0]:
                return []
            history = []
            for uid in data[0].split()[-6:]:
                uid_s = uid.decode()
                if uid_s == message_id:
                    continue
                m = self._fetch(conn, uid_s)
                history.append({k: m.get(k) for k in ("id", "from", "subject", "date", "body")})
            return history[-5:]
        except imaplib.IMAP4.error:
            return []
        finally:
            conn.logout()

    def send_reply(self, message_id: str, body: str, subject: str | None = None) -> dict[str, Any]:
        msg = build_reply(self.get_message(message_id), body, self.from_address, subject)
        if self.smtp_port == 465:
            with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, context=ssl.create_default_context()) as s:
                s.login(self.username, self.password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(self.smtp_host, self.smtp_port) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(self.username, self.password)
                s.send_message(msg)
        return {"status": "sent", "to": msg["To"]}

    def save_draft(self, message_id: str, body: str, subject: str | None = None) -> dict[str, Any]:
        msg = build_reply(self.get_message(message_id), body, self.from_address, subject)
        conn = self._imap()
        try:
            typ, _ = conn.append(self._quote(self.drafts_folder), r"(\Draft)",
                                 imaplib.Time2Internaldate(time.time()), bytes(msg))
            if typ != "OK":
                raise RuntimeError(f"IMAP APPEND to {self.drafts_folder} failed")
        finally:
            conn.logout()
        return {"status": "draft_saved", "folder": self.drafts_folder}

    def mark_processed(self, message_id: str, label: str) -> dict[str, Any]:
        conn = self._imap()
        try:
            conn.uid("STORE", message_id, "+FLAGS", r"(\Seen)")
            if label == "en_attente_validation":
                conn.uid("STORE", message_id, "+FLAGS", r"(\Flagged)")
            elif label.startswith(("envoye", "brouillon", "rejete")):
                conn.uid("STORE", message_id, "-FLAGS", r"(\Flagged)")
        finally:
            conn.logout()
        return {"status": "ok", "label": label}


def create_mailbox(config) -> Mailbox:  # config: Config (avoid import cycle in type hints)
    mb = config.section("mailbox")
    kind = mb.get("type", "local")
    if kind == "local":
        local = mb.get("local") or {}
        return LocalMailbox(
            inbox=config.resolve_path(local.get("inbox", "data/inbox")),
            runtime=config.runtime_dir,
            from_address=local.get("from_address", "assistant@demo.local"),
            history=config.resolve_path(local["history"]) if local.get("history") else None,
        )
    if kind == "imap":
        return ImapSmtpMailbox(mb.get("imap") or {})
    raise ValueError(f"Unknown mailbox type '{kind}' (expected 'local' or 'imap')")
