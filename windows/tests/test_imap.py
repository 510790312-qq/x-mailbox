import imaplib

import pytest

from mail_manager import imap_client
from mail_manager.imap_client import (
    ImapClient,
    ImapLoginFailed,
    _normalize,
    imap_host_for,
    is_netease_email,
    should_use_gmail_web_fallback,
)


def test_imap_host_mapping():
    assert imap_host_for("a@gmail.com") == "imap.gmail.com"
    assert imap_host_for("a@gan.xintaitong.com") == "imap.gmail.com"
    assert imap_host_for("a@outlook.com") == "outlook.office365.com"
    # NetEase mailboxes
    assert imap_host_for("a@163.com") == "imap.163.com"
    assert imap_host_for("a@126.com") == "imap.126.com"
    assert imap_host_for("a@yeah.net") == "imap.yeah.net"
    assert imap_host_for("a@188.com") == "imap.188.com"
    assert imap_host_for("a@vip.163.com") == "imap.vip.163.com"
    assert imap_host_for("a@vip.126.com") == "imap.vip.126.com"
    assert is_netease_email("a@163.com")
    assert not is_netease_email("a@gmail.com")
    # Only Google accounts use the Gmail web fallback.
    assert should_use_gmail_web_fallback("a@gmail.com")
    assert should_use_gmail_web_fallback("a@workspace.example.com")
    assert not should_use_gmail_web_fallback("a@163.com")
    assert not should_use_gmail_web_fallback("a@qq.com")
    # QQ mailboxes (qq.com / foxmail.com) use IMAP with an auth code.
    assert imap_host_for("a@qq.com") == "imap.qq.com"
    assert imap_host_for("a@foxmail.com") == "imap.qq.com"
    assert not should_use_gmail_web_fallback("a@foxmail.com")


RAW_MESSAGE = (
    b"From: OpenAI <noreply@openai.com>\r\n"
    b"Subject: Your code\r\n"
    b"Date: Wed, 16 Dec 2026 00:00:00 +0000\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
    b"Your verification code is 123456\r\n"
)


def test_normalize_rfc822_message():
    message = _normalize("7", RAW_MESSAGE)
    assert message["from"]["emailAddress"]["address"] == "noreply@openai.com"
    assert message["subject"] == "Your code"
    assert "123456" in message["bodyPreview"]
    assert message["receivedDateTime"].startswith("2026-12-16")


class FakeImapConnection:
    instances = []
    login_error = None

    def __init__(self, host, port, ssl_context=None, timeout=None):
        self.host = host
        self.port = port
        self.state = "NONAUTH"
        self.commands = []
        self.selected = []
        FakeImapConnection.instances.append(self)

    def login(self, username, password):
        self.commands.append(("login", username, password))
        if FakeImapConnection.login_error:
            raise imaplib.IMAP4.error(FakeImapConnection.login_error)
        self.state = "AUTH"
        return "OK", [b"logged in"]

    def _simple_command(self, name, args):
        # Real imaplib raises KeyError for commands missing from
        # imaplib.Commands and errors when the state is not allowed.
        if self.state not in imaplib.Commands[name]:
            raise imaplib.IMAP4.error(
                f"command {name} illegal in state {self.state}"
            )
        self.commands.append((name, args, self.state))
        return "OK", [b'ID ("name" "Coremail")']

    def _untagged_response(self, status, data, name):
        self.commands.append(("untagged", name))
        return data

    def select(self, folder, readonly=False):
        self.selected.append(folder)
        if folder in {"INBOX", "&V4NXPpCuTvY-"}:
            return "OK", [b"1"]
        return "NO", [b"no such folder"]

    def search(self, charset, criterion):
        return "OK", [b"1"]

    def fetch(self, message_id, query):
        return "OK", [(b"1 (BODY[] {123}", RAW_MESSAGE), b")"]

    def logout(self):
        return "BYE", [b"bye"]


@pytest.fixture
def fake_imap(monkeypatch):
    FakeImapConnection.instances = []
    FakeImapConnection.login_error = None
    monkeypatch.setattr(imap_client.imaplib, "IMAP4_SSL", FakeImapConnection)
    return FakeImapConnection


def test_netease_inbox_sends_imap_id_and_reads_mail(fake_imap):
    messages = ImapClient().list_messages(
        "person@163.com\0auth-code\0", "inbox", 20
    )

    connection = fake_imap.instances[0]
    assert connection.host == "imap.163.com"
    assert ("login", "person@163.com", "auth-code") in connection.commands
    id_states = [c[2] for c in connection.commands if c[0] == "ID"]
    assert id_states == ["NONAUTH", "AUTH"]
    assert connection.selected == ["INBOX"]
    assert len(messages) == 1
    assert "123456" in messages[0]["bodyPreview"]
    assert messages[0]["receivedDateTime"].startswith("2026-12-16")


def test_netease_junk_folder_uses_encoded_name(fake_imap):
    messages = ImapClient().list_messages(
        "person@126.com\0auth-code\0", "junkemail", 20
    )

    connection = fake_imap.instances[0]
    assert connection.host == "imap.126.com"
    assert "&V4NXPpCuTvY-" in connection.selected
    assert len(messages) == 1


def test_netease_login_failure_carries_host(fake_imap):
    fake_imap.login_error = "LOGIN failed"

    with pytest.raises(ImapLoginFailed) as raised:
        ImapClient().list_messages("person@yeah.net\0wrong\0", "inbox", 20)

    assert raised.value.host == "imap.yeah.net"
