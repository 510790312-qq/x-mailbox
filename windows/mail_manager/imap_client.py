"""IMAP mail client for password-only accounts.

Password accounts are imported as email----password/authorization-code
(optionally with a recovery email) and have no OAuth client/token. This
covers Gmail/Google Workspace accounts and NetEase mailboxes
(163/126/yeah/188/vip), which require IMAP to be enabled in webmail and
usually a client authorization code instead of the web login password.
Interface matches GraphClient: list_messages(access_token, folder, limit)
where access_token packs email, password and recovery email separated by
NUL bytes (packed by the token coordinator).
"""
import email
import html
import imaplib
import ssl
from datetime import UTC
from email.header import decode_header
from email.utils import parsedate_to_datetime

from mail_manager.graph import InvalidGrant, UpstreamUnavailable

IMAP_HOSTS = {
    "gmail.com": "imap.gmail.com",
    "googlemail.com": "imap.gmail.com",
    "outlook.com": "outlook.office365.com",
    "hotmail.com": "outlook.office365.com",
    "live.com": "outlook.office365.com",
    "yahoo.com": "imap.mail.yahoo.com",
    "yahoo.co.jp": "imap.mail.yahoo.co.jp",
    "icloud.com": "imap.mail.me.com",
    "me.com": "imap.mail.me.com",
    "qq.com": "imap.qq.com",
    "foxmail.com": "imap.qq.com",
    "163.com": "imap.163.com",
    "126.com": "imap.126.com",
    "yeah.net": "imap.yeah.net",
    "188.com": "imap.188.com",
    "vip.163.com": "imap.vip.163.com",
    "vip.126.com": "imap.vip.126.com",
    "163.net": "imap.163.com",
    "qiye.163.com": "imap.qiye.163.com",
    "sohu.com": "imap.sohu.com",
    "protonmail.com": "127.0.0.1",
}
# Custom domains in this import format are Google Workspace domains.
DEFAULT_HOST = "imap.gmail.com"
NETEASE_DOMAINS = frozenset({
    "163.com",
    "126.com",
    "yeah.net",
    "188.com",
    "vip.163.com",
    "vip.126.com",
    "163.net",
    "qiye.163.com",
})
NETEASE_HOSTS = frozenset(IMAP_HOSTS[domain] for domain in NETEASE_DOMAINS)
_FOLDER_CANDIDATES = {
    "inbox": ("INBOX",),
    "junkemail": (
        "[Gmail]/Spam",
        "Junk",
        "Spam",
        "Junk Email",
        "[Gmail]/垃圾邮件",
        "&V4NXPpCuTvY-",  # NetEase 垃圾邮件 (modified UTF-7)
        "垃圾邮件",
    ),
}
_MAX_MESSAGE_BYTES = 1024 * 1024


class ImapLoginFailed(InvalidGrant):
    def __init__(self, detail="", host=""):
        self.detail = detail
        self.host = host
        super().__init__(detail or "IMAP login failed")


def _domain_for(email_address):
    return (email_address or "").rsplit("@", 1)[-1].casefold()


def imap_host_for(email_address):
    return IMAP_HOSTS.get(_domain_for(email_address), DEFAULT_HOST)


def is_netease_email(email_address):
    return _domain_for(email_address) in NETEASE_DOMAINS


def should_use_gmail_web_fallback(email_address):
    """Only Google password accounts fall back to Gmail web sign-in.

    Known non-Google providers (NetEase, QQ, Outlook, Yahoo, iCloud...)
    must surface their IMAP error instead of being sent to Google.
    Unknown custom domains keep the historical Google Workspace
    assumption.
    """
    domain = _domain_for(email_address)
    return domain in {"gmail.com", "googlemail.com"} or domain not in IMAP_HOSTS


def _send_imap_id(connection):
    """NetEase IMAP servers reject folder access ("Unsafe Login")
    unless the client identifies itself with the IMAP ID extension.

    imaplib does not know the ID command: without registering it in
    imaplib.Commands, _simple_command raises KeyError before anything
    is sent (which silently broke NetEase mail viewing). Register it
    for the pre-auth and post-auth states and send it in both, since
    NetEase servers have expected it on either side of LOGIN.
    """
    imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))
    try:
        status, data = connection._simple_command(
            "ID",
            '("name" "X-Mailbox" "version" "1.0" "vendor" "X-Mailbox")',
        )
        connection._untagged_response(status, data, "ID")
    except Exception as error:
        print(f"IMAP ID 握手失败: {error}", flush=True)


class ImapClient:
    def list_messages(self, access_token, folder, limit):
        parts = access_token.split("\0")
        username = parts[0]
        password = parts[1] if len(parts) > 1 else ""
        host = imap_host_for(username)
        try:
            connection = imaplib.IMAP4_SSL(
                host, 993, ssl_context=ssl.create_default_context(), timeout=20
            )
        except (OSError, imaplib.IMAP4.error):
            raise UpstreamUnavailable(f"IMAP server {host} unreachable") from None
        try:
            if is_netease_email(username):
                _send_imap_id(connection)
            try:
                # Google app passwords are shown grouped with spaces;
                # accept them pasted as-is.
                connection.login(username, password.replace(" ", ""))
            except imaplib.IMAP4.error as error:
                detail = str(error)
                print(f"IMAP 登录失败 {username} ({host}): {detail}", flush=True)
                raise ImapLoginFailed(detail, host) from None
            if is_netease_email(username):
                _send_imap_id(connection)
            selected = None
            select_detail = ""
            for candidate in _FOLDER_CANDIDATES.get(folder, ("INBOX",)):
                status, data = connection.select(candidate, readonly=True)
                if status == "OK":
                    selected = candidate
                    break
                if data:
                    select_detail = b" ".join(
                        part for part in data if isinstance(part, bytes)
                    ).decode("utf-8", "replace")
            if selected is None:
                if folder == "inbox":
                    detail = select_detail or (
                        "IMAP folder select failed (Unsafe Login)"
                    )
                    print(
                        f"IMAP 打开收件箱失败 {username} ({host}): {detail}",
                        flush=True,
                    )
                    raise ImapLoginFailed(detail, host)
                return []
            status, data = connection.search(None, "ALL")
            if status != "OK" or not data or not data[0]:
                return []
            ids = data[0].split()[-limit:][::-1]
            messages = []
            for message_id in ids:
                status, fetched = connection.fetch(
                    message_id, f"(BODY.PEEK[]<0.{_MAX_MESSAGE_BYTES}>)"
                )
                if status != "OK" or not fetched:
                    continue
                raw = next(
                    (part[1] for part in fetched
                     if isinstance(part, tuple) and len(part) > 1),
                    None,
                )
                if raw:
                    messages.append(_normalize(message_id.decode(), raw))
            return messages
        except (OSError, imaplib.IMAP4.abort):
            raise UpstreamUnavailable("IMAP connection failed") from None
        finally:
            try:
                connection.logout()
            except Exception:
                pass


def _decode_header_value(value):
    if not value:
        return ""
    parts = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", "replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _normalize(message_id, raw):
    parsed = email.message_from_bytes(raw)
    sender = _decode_header_value(parsed.get("From", ""))
    from email.utils import parseaddr

    sender_address = parseaddr(sender)[1] or sender
    date = ""
    if parsed.get("Date"):
        try:
            date = parsedate_to_datetime(parsed["Date"]).astimezone(UTC).isoformat()
            date = date.replace("+00:00", "Z")
        except (TypeError, ValueError):
            date = parsed["Date"]
    body_html, preview = _extract_body(parsed)
    return {
        "id": message_id,
        "subject": _decode_header_value(parsed.get("Subject", "")),
        "from": {"emailAddress": {"address": sender_address}},
        "receivedDateTime": date,
        "bodyPreview": preview,
        "body": {"contentType": "html", "content": body_html},
    }


def _extract_body(parsed):
    html_body = None
    text_body = None
    parts = parsed.walk() if parsed.is_multipart() else [parsed]
    for part in parts:
        content_type = part.get_content_type()
        if content_type not in {"text/html", "text/plain"}:
            continue
        if part.get_content_disposition() == "attachment":
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        text = payload.decode(part.get_content_charset() or "utf-8", "replace")
        if content_type == "text/html" and html_body is None:
            html_body = text
        elif content_type == "text/plain" and text_body is None:
            text_body = text
    preview_source = text_body or _strip_tags(html_body or "")
    preview = " ".join(preview_source.split())[:300]
    if html_body is not None:
        return html_body, preview
    if text_body is not None:
        return "<pre>" + html.escape(text_body) + "</pre>", preview
    return "", preview


def _strip_tags(value):
    import re

    return re.sub(r"<[^>]+>", " ", value)
