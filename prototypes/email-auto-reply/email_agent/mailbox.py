"""Mailboxes. Both have the same three methods: unread(), send_reply(), mark_processed().

* Mailbox:      demo. Received e-mails are JSON files; replies are written as .eml files.
* GmailApiMailbox: a real Gmail account through the Gmail API, with an OAuth login in the browser
                   (for accounts where app passwords are disabled, e.g. school Google Workspace accounts).
* ImapMailbox:  a real account over IMAP (read) and SMTP (send) with an app password. Works with Gmail
                and with any IMAP/SMTP server. The address and the password come from .env, never from YAML.
"""

from __future__ import annotations

import email
import email.policy
import html
import imaplib
import json
import os
import re
import smtplib
import base64
import ssl
import time
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path


def reply_subject(subject: str) -> str:
    return subject if re.match(r"^\s*re\s*:", subject or "", re.IGNORECASE) else f"Re: {subject}".strip()


def build_reply(original: dict, body: str, from_address: str, cte: str = "8bit") -> EmailMessage:
    """cte 8bit keeps the demo .eml files readable; real mail uses quoted-printable."""
    msg = EmailMessage()
    msg["From"] = from_address
    msg["To"] = original.get("reply_to") or original["from"]
    msg["Subject"] = reply_subject(original["subject"])
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=from_address.split("@")[-1] or "localhost")
    msg["Auto-Submitted"] = "auto-replied"  # tells other robots not to answer this reply (RFC 3834)
    if original.get("message_id"):  # keeps the reply in the same conversation
        msg["In-Reply-To"] = original["message_id"]
        msg["References"] = " ".join((original.get("references") or "").split() + [original["message_id"]])
    msg.set_content(body, cte=cte)
    return msg


class Mailbox:
    """Demo mailbox (folder of JSON files)."""

    mode = "send"

    def __init__(self, inbox: Path, output: Path, address: str = "contact@formapro.example"):
        self.inbox = inbox
        self.sent = output / "sent"
        self.sent.mkdir(parents=True, exist_ok=True)
        self.done_file = output / "processed.json"
        self.address = address

    def _done(self) -> dict:
        return json.loads(self.done_file.read_text(encoding="utf-8")) if self.done_file.exists() else {}

    def unread(self) -> list[dict]:
        done = self._done()
        emails = []
        for f in sorted(self.inbox.glob("*.json")):
            if f.stem not in done:
                emails.append({"id": f.stem, **json.loads(f.read_text(encoding="utf-8"))})
        return emails

    def send_reply(self, email: dict, body: str) -> Path:
        path = self.sent / f"{email['id']}.eml"
        path.write_bytes(bytes(build_reply(email, body, self.address)))
        return path

    def mark_processed(self, email: dict, result: str) -> None:
        done = self._done()
        done[email["id"]] = result
        self.done_file.write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")


# Invisible characters that newsletters use as "preheader" padding (zero-width spaces, soft hyphens...)
INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e"
                       "\u2060-\u206f\u3164\ufeff\uffa0]")


def clean_text(text: str) -> str:
    """Remove invisible characters, trailing spaces and runs of empty lines."""
    text = INVISIBLE.sub("", text).replace("\u00a0", " ").replace("\r", "")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_message(raw: bytes, uid: str) -> dict:
    """RFC 822 bytes -> the dict used by the agents (same fields as the demo JSON files)."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, address = parseaddr(str(msg.get("From", "")))
    part = msg.get_body(preferencelist=("plain", "html"))
    body = part.get_content() if part is not None else ""
    if part is not None and part.get_content_type() == "text/html":
        body = re.sub(r"<(style|script|head).*?</\1>|<[^>]+>", " ", body, flags=re.DOTALL | re.IGNORECASE)
        body = html.unescape(body)

    def header(key: str) -> str | None:
        value = str(msg.get(key, "")).strip()
        return value or None

    precedence = (header("Precedence") or "").lower()
    auto_submitted = (header("Auto-Submitted") or "").lower()
    return {
        "id": uid,
        "from": address,
        "from_name": name,
        "reply_to": parseaddr(str(msg.get("Reply-To", "")))[1] or None,
        "subject": clean_text(str(msg.get("Subject", ""))),
        "date": str(msg.get("Date", "")),
        "body": clean_text(body)[:6000],  # long newsletters: keep the start
        "message_id": header("Message-ID"),
        "references": header("References"),
        "headers": {  # any of these means "sent by a robot": never answer
            "list_unsubscribe": header("List-Unsubscribe"),
            "list_id": header("List-Id"),
            "auto_submitted": None if auto_submitted in ("", "no") else auto_submitted,
            "precedence": precedence if precedence in ("bulk", "list", "junk", "auto_reply") else None,
            "auto_response_suppress": header("X-Auto-Response-Suppress"),
        },
    }


class ImapMailbox(Mailbox):
    """Real mailbox over IMAP/SMTP. For Gmail: 2-step verification + an app password (myaccount.google.com/apppasswords).

    Reading uses BODY.PEEK, so e-mails stay unread in Gmail unless mark_as_read is true.
    Which e-mails were already handled is remembered in runtime/processed.json.
    mode "send" sends the reply over SMTP (Gmail files it in "Sent");
    mode "draft" only puts it in the Gmail drafts, where you can send it yourself.
    """

    def __init__(self, cfg: dict, output: Path):
        self.address = os.environ.get(cfg.get("address_env", "GMAIL_ADDRESS"), "").strip()
        self.password = os.environ.get(cfg.get("password_env", "GMAIL_APP_PASSWORD"), "").replace(" ", "")
        if not self.address or not self.password:
            raise RuntimeError(f"Mettez {cfg.get('address_env', 'GMAIL_ADDRESS')} et "
                               f"{cfg.get('password_env', 'GMAIL_APP_PASSWORD')} dans le fichier .env")
        self.imap_host = cfg.get("imap_host", "imap.gmail.com")
        self.smtp_host = cfg.get("smtp_host", "smtp.gmail.com")
        self.since_days = int(cfg.get("since_days", 3))
        self.max_emails = int(cfg.get("max_emails", 5))
        self.mark_as_read = bool(cfg.get("mark_as_read", False))
        self.mode = cfg.get("mode", "send")
        if self.mode not in ("send", "draft"):
            raise ValueError("mailbox.mode doit valoir send ou draft")
        output.mkdir(parents=True, exist_ok=True)
        self.sent = output / "sent"  # a local copy of every reply, for the demo
        self.sent.mkdir(exist_ok=True)
        self.done_file = output / "processed.json"

    def _imap(self) -> imaplib.IMAP4_SSL:
        conn = imaplib.IMAP4_SSL(self.imap_host, 993, ssl_context=ssl.create_default_context())
        conn.login(self.address, self.password)
        return conn

    def unread(self) -> list[dict]:
        done = self._done()
        since = (date.today() - timedelta(days=self.since_days)).strftime("%d-%b-%Y")
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            typ, data = conn.uid("SEARCH", None, "UNSEEN", "SINCE", since)
            uids = [u.decode() for u in data[0].split()] if typ == "OK" and data and data[0] else []
            uids = [u for u in uids if u not in done][-self.max_emails:]  # the most recent ones
            emails = []
            for uid in uids:
                typ, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                if typ == "OK" and data and isinstance(data[0], tuple):
                    emails.append(parse_message(data[0][1], uid))
            return emails
        finally:
            conn.logout()

    def _drafts_folder(self, conn: imaplib.IMAP4_SSL) -> str:
        """The folder flagged \\Drafts ("[Gmail]/Drafts", or "[Gmail]/Brouillons" in French)."""
        _, folders = conn.list()
        for line in folders or []:
            line = line.decode(errors="replace")
            if "\\Drafts" in line:
                return line.rsplit(' "/" ', 1)[-1].strip()
        return '"[Gmail]/Drafts"'

    def send_reply(self, email: dict, body: str) -> Path:
        msg = build_reply(email, body, self.address, cte="quoted-printable")
        if self.mode == "send":
            with smtplib.SMTP_SSL(self.smtp_host, 465, context=ssl.create_default_context()) as smtp:
                smtp.login(self.address, self.password)
                smtp.send_message(msg)
        else:
            conn = self._imap()
            try:
                conn.append(self._drafts_folder(conn), r"(\Draft)", imaplib.Time2Internaldate(time.time()),
                            msg.as_bytes())
            finally:
                conn.logout()
        path = self.sent / f"{email['id']}.eml"
        path.write_bytes(bytes(msg))
        return path

    def mark_processed(self, email: dict, result: str) -> None:
        super().mark_processed(email, result)
        if self.mark_as_read:
            conn = self._imap()
            try:
                conn.select("INBOX")
                conn.uid("STORE", email["id"], "+FLAGS", r"(\Seen)")
            finally:
                conn.logout()

    def check(self) -> str:
        """Log in and count the unread e-mails (python -m email_agent --check)."""
        conn = self._imap()
        try:
            conn.select("INBOX", readonly=True)
            _, data = conn.uid("SEARCH", None, "UNSEEN")
            return f"connexion à {self.imap_host} réussie, {len(data[0].split()) if data and data[0] else 0} e-mails non lus"
        finally:
            conn.logout()


class GmailApiMailbox(Mailbox):
    """Real Gmail account through the Gmail API (OAuth, no password stored).

    The first run opens the browser: you choose your account and allow access. The permission is then
    saved in token_file and reused. Same behaviour as ImapMailbox: e-mails stay unread unless
    mark_as_read is true; mode "send" sends the reply, mode "draft" puts it in your Gmail drafts.
    """

    SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]  # read, label, draft and send (no delete)

    def __init__(self, cfg: dict, output: Path, base: Path, service=None):
        self.credentials_file = base / cfg.get("credentials_file", "secrets/credentials.json")
        self.token_file = base / cfg.get("token_file", "secrets/token.json")
        self.since_days = int(cfg.get("since_days", 3))
        self.max_emails = int(cfg.get("max_emails", 5))
        self.mark_as_read = bool(cfg.get("mark_as_read", False))
        self.extra_query = cfg.get("gmail_query", "")  # Gmail search terms, e.g. category:primary
        self.mode = cfg.get("mode", "send")
        if self.mode not in ("send", "draft"):
            raise ValueError("mailbox.mode doit valoir send ou draft")
        self.api = service or self._login()
        self.address = self.api.users().getProfile(userId="me").execute()["emailAddress"]
        output.mkdir(parents=True, exist_ok=True)
        self.sent = output / "sent"
        self.sent.mkdir(exist_ok=True)
        self.done_file = output / "processed.json"

    def _login(self):
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError:
            raise RuntimeError("installez les bibliothèques Google : pip install -r requirements.txt") from None
        creds = None
        if self.token_file.exists():
            creds = Credentials.from_authorized_user_file(str(self.token_file), self.SCOPES)
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:  # permission revoked or expired: log in again
                creds = None
        if not creds or not creds.valid:
            if not self.credentials_file.exists():
                raise RuntimeError(f"fichier OAuth introuvable : {self.credentials_file} "
                                   "(voir « Brancher votre boîte Gmail » dans le README)")
            flow = InstalledAppFlow.from_client_secrets_file(str(self.credentials_file), self.SCOPES)
            print("Connexion à Gmail : une page va s'ouvrir dans votre navigateur...")
            creds = flow.run_local_server(port=0)
            self.token_file.parent.mkdir(parents=True, exist_ok=True)
            self.token_file.write_text(creds.to_json(), encoding="utf-8")
        return build("gmail", "v1", credentials=creds, cache_discovery=False)

    def unread(self) -> list[dict]:
        done = self._done()
        query = f"is:unread in:inbox newer_than:{self.since_days}d {self.extra_query}".strip()
        found = self.api.users().messages().list(userId="me", q=query, maxResults=50).execute()
        ids = [m["id"] for m in found.get("messages", []) if m["id"] not in done][: self.max_emails]
        emails = []
        for msg_id in reversed(ids):  # Gmail lists the newest first: process the oldest first
            msg = self.api.users().messages().get(userId="me", id=msg_id, format="raw").execute()
            email = parse_message(base64.urlsafe_b64decode(msg["raw"]), msg_id)
            email["thread_id"] = msg.get("threadId")
            emails.append(email)
        return emails

    def send_reply(self, email: dict, body: str) -> Path:
        msg = build_reply(email, body, self.address, cte="quoted-printable")
        payload = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
        if email.get("thread_id"):
            payload["threadId"] = email["thread_id"]  # same Gmail conversation
        if self.mode == "send":
            self.api.users().messages().send(userId="me", body=payload).execute()
        else:
            self.api.users().drafts().create(userId="me", body={"message": payload}).execute()
        path = self.sent / f"{email['id']}.eml"
        path.write_bytes(bytes(msg))
        return path

    def mark_processed(self, email: dict, result: str) -> None:
        Mailbox.mark_processed(self, email, result)
        if self.mark_as_read:
            self.api.users().messages().modify(userId="me", id=email["id"],
                                               body={"removeLabelIds": ["UNREAD"]}).execute()

    def check(self) -> str:
        inbox = self.api.users().labels().get(userId="me", id="INBOX").execute()
        return f"connecté à {self.address} (API Gmail), {inbox.get('messagesUnread', 0)} e-mails non lus"


def create_mailbox(config: dict) -> Mailbox:
    cfg = config.get("mailbox") or {"type": "demo"}
    kind = cfg.get("type", "demo")
    if kind == "demo":
        return Mailbox(config["inbox"], config["output"])
    if kind == "gmail_api":
        return GmailApiMailbox(cfg, config["output"], config["base"])
    if kind == "imap":
        return ImapMailbox(cfg, config["output"])
    raise ValueError(f"mailbox.type inconnu : {kind} (demo, gmail_api ou imap)")
