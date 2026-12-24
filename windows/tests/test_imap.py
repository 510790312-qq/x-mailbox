import imaplib

import pytest

from mail_manager import imap_client
from mail_manager.graph import UpstreamUnavailable
from mail_manager.imap_client import (
    ImapClient,
    ImapLoginFailed,
    _normalize,
    imap_host_for,
    is_netease_email,
    is_qq_email,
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
    connect_error = None
    select_error = None        # raise IMAP4.error on every select
    examine_error = None       # raise only for readonly (EXAMINE)
    search_error = None
    partial_fetch_error = None  # raise only for BODY.PEEK[]<0.N>
    fetch_error = None
    raw_message = None
    search_ids = None

    def __init__(self, host, port, ssl_context=None, timeout=None):
        if FakeImapConnection.connect_error:
            raise FakeImapConnection.connect_error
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
        self.commands.append(("select", folder, readonly))
        if FakeImapConnection.select_error:
            # Real imaplib raises IMAP4.error on a BAD response instead
            # of returning a status; the client must not 500 on it.
            raise imaplib.IMAP4.error(FakeImapConnection.select_error)
        if readonly and FakeImapConnection.examine_error:
            raise imaplib.IMAP4.error(FakeImapConnection.examine_error)
        if folder in {"INBOX", "&V4NXPpCuTvY-"}:
            self.state = "SELECTED"
            return "OK", [b"1"]
        return "NO", [b"no such folder"]

    def search(self, charset, criterion):
        if self.state != "SELECTED":
            raise imaplib.IMAP4.error("SEARCH illegal in state " + self.state)
        if FakeImapConnection.search_error:
            raise imaplib.IMAP4.error(FakeImapConnection.search_error)
        return "OK", [FakeImapConnection.search_ids or b"1"]

    def fetch(self, message_id, query):
        self.commands.append(("fetch", message_id, query))
        if FakeImapConnection.fetch_error:
            raise imaplib.IMAP4.error(FakeImapConnection.fetch_error)
        if "<0." in query and FakeImapConnection.partial_fetch_error:
            raise imaplib.IMAP4.error(FakeImapConnection.partial_fetch_error)
        raw = FakeImapConnection.raw_message or RAW_MESSAGE
        if isinstance(message_id, str) and "," in message_id:
            tuples = []
            for seq in message_id.split(","):
                body = RAW_MESSAGE.replace(
                    b"123456", f"10000{seq}".encode()[-6:]
                )
                tuples.append((f"{seq} (BODY[] {{123}}".encode(), body))
            return "OK", [*tuples, b")"]
        return "OK", [(b"1 (BODY[] {123}", raw), b")"]

    def logout(self):
        return "BYE", [b"bye"]


@pytest.fixture
def fake_imap(monkeypatch):
    FakeImapConnection.instances = []
    for attr in ("login_error", "connect_error", "select_error",
                 "examine_error", "search_error", "partial_fetch_error",
                 "fetch_error", "raw_message", "search_ids"):
        setattr(FakeImapConnection, attr, None)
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


def test_qq_inbox_sends_imap_id_and_reads_mail(fake_imap):
    # QQ (like NetEase) refuses folder access without the ID handshake.
    messages = ImapClient().list_messages(
        "510790312@qq.com\0abcdefghijklmnop\0", "inbox", 20
    )
    connection = fake_imap.instances[0]
    assert connection.host == "imap.qq.com"
    assert ("login", "510790312@qq.com", "abcdefghijklmnop") in connection.commands
    id_states = [c[2] for c in connection.commands if c[0] == "ID"]
    assert id_states == ["NONAUTH", "AUTH"]
    assert len(messages) == 1
    assert "123456" in messages[0]["bodyPreview"]
    assert is_qq_email("a@foxmail.com")


def test_qq_login_rejected_carries_host_not_500(fake_imap):
    fake_imap.login_error = b"LOGIN Login failed"
    with pytest.raises(ImapLoginFailed) as raised:
        ImapClient().list_messages("a@qq.com\0wrong\0", "inbox", 20)
    assert raised.value.host == "imap.qq.com"
    assert "Login failed" in raised.value.detail


def test_qq_select_bad_response_is_readable_error_not_500(fake_imap):
    # imaplib raises IMAP4.error on BAD; previously unhandled -> 500.
    fake_imap.select_error = "Unsafe Login"
    with pytest.raises(ImapLoginFailed) as raised:
        ImapClient().list_messages("a@qq.com\0abcdefghijklmnop\0", "inbox", 20)
    assert raised.value.host == "imap.qq.com"
    assert "Unsafe Login" in raised.value.detail


def test_examine_refused_falls_back_to_select(fake_imap):
    fake_imap.examine_error = "EXAMINE not supported"
    messages = ImapClient().list_messages(
        "a@qq.com\0abcdefghijklmnop\0", "inbox", 20
    )
    assert len(messages) == 1
    selects = [c for c in fake_imap.instances[0].commands if c[0] == "select"]
    assert selects == [("select", "INBOX", True), ("select", "INBOX", False)]


def test_partial_fetch_bad_falls_back_to_full_fetch(fake_imap):
    fake_imap.partial_fetch_error = "BAD partial fetch not supported"
    messages = ImapClient().list_messages(
        "a@qq.com\0abcdefghijklmnop\0", "inbox", 20
    )
    assert len(messages) == 1
    fetches = [c[2] for c in fake_imap.instances[0].commands if c[0] == "fetch"]
    assert fetches[0].startswith("(BODY.PEEK[]<0.")
    assert fetches[1] == "(BODY.PEEK[])"


def test_search_bad_is_chinese_upstream_error_not_500(fake_imap):
    fake_imap.search_error = "BAD command"
    with pytest.raises(UpstreamUnavailable) as raised:
        ImapClient().list_messages("a@163.com\0auth-code\0", "inbox", 20)
    assert "网易邮箱" in str(raised.value)
    assert "稍后重试" in str(raised.value)


def test_connect_failure_is_chinese_upstream_error(fake_imap):
    fake_imap.connect_error = OSError("timed out")
    with pytest.raises(UpstreamUnavailable) as raised:
        ImapClient().list_messages("a@qq.com\0abcdefghijklmnop\0", "inbox", 20)
    assert str(raised.value) == "连接QQ邮箱服务器失败，请稍后重试"


def test_unknown_charset_message_does_not_crash_refresh(fake_imap):
    fake_imap.raw_message = (
        "From: 腾讯 <noreply@qq.com>\r\nSubject: 验证码\r\n"
        "Content-Type: text/plain; charset=unknown-8bit\r\n\r\n"
        "您的验证码是 654321\r\n"
    ).encode("gbk")
    messages = ImapClient().list_messages(
        "a@qq.com\0abcdefghijklmnop\0", "inbox", 20
    )
    assert messages[0]["subject"] == "验证码"
    assert "654321" in messages[0]["bodyPreview"]


def test_normalize_unknown_charset_header():
    message = _normalize(
        "1",
        b"From: a@b.com\r\nSubject: =?x-unknown?B?aGVsbG8=?=\r\n"
        b"Content-Type: text/plain; charset=x-unknown\r\n\r\ncode 123456\r\n",
    )
    assert message["subject"] == "hello"
    assert "123456" in message["bodyPreview"]


def test_batch_fetch_is_one_round_trip_for_many_messages(fake_imap):
    # Opening a mailbox used to FETCH serially, one round trip per
    # message; now the whole page is one FETCH command.
    fake_imap.search_ids = b"1 2 3 4 5"
    messages = ImapClient().list_messages(
        "a@qq.com\0abcdefghijklmnop\0", "inbox", 20
    )
    fetches = [c for c in fake_imap.instances[0].commands if c[0] == "fetch"]
    assert len(fetches) == 1
    assert fetches[0][1] == "5,4,3,2,1"
    assert len(messages) == 5
    # Newest (highest sequence) first, each mapped to its own body.
    assert "100005" in messages[0]["bodyPreview"]
    assert "100001" in messages[-1]["bodyPreview"]
