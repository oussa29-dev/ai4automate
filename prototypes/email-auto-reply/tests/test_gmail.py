"""Real-mailbox connectors with fake servers (IMAP/SMTP, Gmail API): no network, no account."""

from email.message import EmailMessage

import base64

import pytest

import email_agent.mailbox as mb
from email_agent.llm import DemoLLM
from email_agent.workflow import load_config, process_inbox
from test_email_agent import ROOT


def raw(uid, sender, subject, body, **headers):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "moi@exemple.dz", subject
    msg["Message-ID"] = f"<{uid}@exemple.dz>"
    for k, v in headers.items():
        msg[k.replace("_", "-")] = v
    msg.set_content(body)
    return bytes(msg)


class FakeIMAP:
    """Just enough of imaplib.IMAP4_SSL for ImapMailbox."""

    messages = {}
    appended = []
    stored = []

    def __init__(self, host, port, ssl_context=None):
        pass

    def login(self, user, password):
        assert password == "abcdabcdabcdabcd"  # spaces of the app password removed

    def select(self, folder, readonly=False):
        return "OK", [b"3"]

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [" ".join(self.messages).encode()]
        if command == "FETCH":
            return "OK", [(b"1 (BODY[] {100}", self.messages[args[0]])]
        FakeIMAP.stored.append(args)
        return "OK", [b""]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\Drafts \\HasNoChildren) "/" "[Gmail]/Brouillons"']

    def append(self, folder, flags, when, data):
        FakeIMAP.appended.append((folder, data))
        return "OK", [b""]

    def logout(self):
        pass


class FakeSMTP:
    sent = []

    def __init__(self, host, port, context=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


@pytest.fixture
def gmail(tmp_path, monkeypatch):
    FakeIMAP.messages = {
        "11": raw("11", "Prof <prof@univ.dz>", "Question sur votre PFE", "Bonjour, quel est le laboratoire d'accueil de votre PFE ?"),
        "12": raw("12", "news@noreply.site.com", "Newsletter", "Promo", List_Unsubscribe="<https://x>"),
    }
    FakeIMAP.appended, FakeIMAP.stored, FakeSMTP.sent = [], [], []
    monkeypatch.setattr(mb.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(mb.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("GMAIL_ADDRESS", "moi@exemple.dz")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd abcd abcd abcd")
    cfg = load_config(ROOT / "config-gmail.yaml")
    cfg["mailbox"]["type"] = "imap"
    cfg["output"] = tmp_path
    return cfg


def test_gmail_reply_after_validation(gmail):
    asked = []
    rows = process_inbox(gmail, lambda p: asked.append(p) or {"action": "approve"}, llm=DemoLLM())
    assert {r["id"]: r["result"] for r in rows} == {"11": "envoye_apres_validation", "12": "ignore_robot"}
    assert len(asked) == 1  # the real-mailbox policy: nothing leaves without a human
    reply = FakeSMTP.sent[0]
    assert reply["To"] == "prof@univ.dz" and reply["Subject"] == "Re: Question sur votre PFE"
    assert reply["In-Reply-To"] == "<11@exemple.dz>"  # stays in the same Gmail conversation
    assert reply["Auto-Submitted"] == "auto-replied"
    assert FakeIMAP.stored == []  # mark_as_read: false, Gmail is untouched
    assert process_inbox(gmail, lambda p: {"action": "approve"}, llm=DemoLLM()) == []  # remembered


def test_gmail_draft_mode(gmail):
    gmail["mailbox"]["mode"] = "draft"
    rows = process_inbox(gmail, lambda p: {"action": "approve"}, llm=DemoLLM())
    assert rows[0]["result"] == "brouillon_apres_validation"
    assert FakeSMTP.sent == []
    assert FakeIMAP.appended[0][0] == '"[Gmail]/Brouillons"'


def test_gmail_needs_credentials(gmail, monkeypatch):
    monkeypatch.delenv("GMAIL_APP_PASSWORD")
    with pytest.raises(RuntimeError, match="GMAIL_APP_PASSWORD"):
        mb.create_mailbox(gmail)


def test_parse_html_message():
    msg = EmailMessage()
    msg["From"], msg["Subject"] = "A <a@b.dz>", "Salut"
    msg.set_content("<html><style>p{}</style><p>Bonjour <b>toi</b></p></html>", subtype="html")
    email = mb.parse_message(bytes(msg), "7")
    assert email["body"] == "Bonjour toi" and email["from_name"] == "A"


class FakeGmailAPI:
    """Mimics googleapiclient's chained calls: api.users().messages().list(...).execute()."""

    def __init__(self, messages):
        self.raw_messages = messages  # id -> raw bytes
        self.calls = []

    def __getattr__(self, name):  # users(), messages(), drafts(), labels(), getProfile(), list()...
        def call(**kwargs):
            self.calls.append((name, kwargs))
            return self
        return call

    def execute(self):
        name, kwargs = self.calls[-1]
        if name == "getProfile":
            return {"emailAddress": "moi@exemple.dz"}
        if name == "list":
            return {"messages": [{"id": i} for i in reversed(self.raw_messages)]}  # newest first
        if name == "get" and "format" in kwargs:
            return {"id": kwargs["id"], "threadId": "t" + kwargs["id"],
                    "raw": base64.urlsafe_b64encode(self.raw_messages[kwargs["id"]]).decode()}
        if name == "get":
            return {"messagesUnread": 2}
        return {}

    def sent(self, name):
        return [kwargs["body"] for n, kwargs in self.calls if n == name]


@pytest.fixture
def gmail_api(tmp_path, monkeypatch):
    api = FakeGmailAPI({
        "11": raw("11", "Prof <prof@univ.dz>", "Question sur votre PFE", "Bonjour, quel est votre laboratoire ?"),
        "12": raw("12", "news@noreply.site.com", "Newsletter", "Promo", List_Unsubscribe="<https://x>"),
    })
    monkeypatch.setattr(mb.GmailApiMailbox, "_login", lambda self: api)
    cfg = load_config(ROOT / "config-gmail.yaml")
    cfg["output"] = tmp_path
    return cfg, api


def test_gmail_api_reply_after_validation(gmail_api):
    cfg, api = gmail_api
    rows = process_inbox(cfg, lambda p: {"action": "approve"}, llm=DemoLLM())
    assert [(r["id"], r["result"]) for r in rows] == [("11", "envoye_apres_validation"), ("12", "ignore_robot")]
    (sent,) = api.sent("send")
    assert sent["threadId"] == "t11"  # same Gmail conversation
    reply = mb.email.message_from_bytes(base64.urlsafe_b64decode(sent["raw"]), policy=mb.email.policy.default)
    assert reply["To"] == "prof@univ.dz" and reply["From"] == "moi@exemple.dz"
    assert reply["In-Reply-To"] == "<11@exemple.dz>"
    assert api.sent("modify") == []  # mark_as_read: false
    assert "is:unread" in [k for n, k in api.calls if n == "list"][0]["q"]


def test_gmail_api_draft_mode_and_check(gmail_api):
    cfg, api = gmail_api
    cfg["mailbox"]["mode"] = "draft"
    rows = process_inbox(cfg, lambda p: {"action": "approve"}, llm=DemoLLM())
    assert rows[0]["result"] == "brouillon_apres_validation"
    assert api.sent("send") == [] and len(api.sent("create")) == 1
    assert "2 e-mails non lus" in mb.create_mailbox(cfg).check()


def test_gmail_api_without_oauth_file(tmp_path):
    cfg = load_config(ROOT / "config-gmail.yaml")
    cfg["mailbox"]["credentials_file"] = str(tmp_path / "absent.json")
    cfg["mailbox"]["token_file"] = str(tmp_path / "absent-token.json")
    with pytest.raises(RuntimeError, match="fichier OAuth introuvable"):
        mb.create_mailbox(cfg)


def test_robots_and_invisible_characters_are_handled(gmail_api):
    cfg, api = gmail_api
    preheader = "96 " + "\u034f\u200c\u00a0" * 40 + "\n \n \n"
    api.raw_messages = {
        "31": raw("31", "Notion <notify@updates.notion.com>", "Your Notion account has been deleted", preheader + "Hi"),
        "32": raw("32", "Lettre <lettre@site.dz>", "Infos", "Bonjour", Precedence="bulk"),
        "33": raw("33", "Ami <ami@exemple.dz>", "Question", preheader + "Bonjour,\n\n\n\nquelle est la date ?"),
    }
    seen = []
    rows = process_inbox(cfg, lambda p: seen.append(p["email"]["body"]) or {"action": "reject"}, llm=DemoLLM())
    assert {r["id"]: r["result"] for r in rows} == {"31": "ignore_robot", "32": "ignore_robot", "33": "rejete"}
    assert seen == ["96\n\nBonjour,\n\nquelle est la date ?"]  # invisible padding and blank lines removed
    query = [k for n, k in api.calls if n == "list"][0]["q"]
    assert "-category:promotions" in query and "-category:updates" in query
