"""Demo mailbox: received e-mails are JSON files; replies are written as .eml files."""

from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path


class Mailbox:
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
        msg = EmailMessage()
        msg["From"] = self.address
        msg["To"] = email["from"]
        msg["Subject"] = "Re: " + email["subject"]
        msg["Auto-Submitted"] = "auto-replied"  # tells other robots not to answer this reply
        msg.set_content(body, cte="8bit")
        path = self.sent / f"{email['id']}.eml"
        path.write_bytes(bytes(msg))
        return path

    def mark_processed(self, email: dict, result: str) -> None:
        done = self._done()
        done[email["id"]] = result
        self.done_file.write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
