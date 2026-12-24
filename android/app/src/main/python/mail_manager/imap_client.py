"""IMAP mail client for password-only accounts.

Password accounts are imported as email----password/authorization-code
(optionally with a recovery email) and have no OAuth client/token. This
covers Gmail/Google Workspace accounts, NetEase mailboxes
(163/126/yeah/188/vip) and QQ mailboxes (qq.com/foxmail.com), which
require IMAP to be enabled in webmail and a client authorization code
instead of the web login password. NetEase and QQ also demand the IMAP
ID handshake, otherwise folder access is refused ("Unsafe Login").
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
QQ_DOMAINS = frozenset({"qq.com", "foxmail.com"})
QQ_HOSTS = frozenset(IMAP_HOSTS[domain] for domain in QQ_DOMAINS)
# Providers that refuse folder access unless the client sends IMAP ID.
ID_DOMAINS = NETEASE_DOMAINS | QQ_DOMAINS
_HOST_LABELS = {
    "imap.qq.com": "QQ邮箱",
    "imap.gmail.com": "谷歌邮箱",
    "outlook.office365.com": "Outlook邮箱",
}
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


def is_qq_email(email_address):
    return _domain_for(email_address) in QQ_DOMAINS


def provider_label(host):
    if host in NETEASE_HOSTS:
        return "网易邮箱"
    return _HOST_LABELS.get(host, "邮箱")


def _error_detail(error):
    """Server response text from an imaplib error (args may be bytes)."""
    if isinstance(error, BaseException) and error.args:
        detail = error.args[0]
    else:
        detail = error
    if isinstance(detail, bytes):
        detail = detail.decode("utf-8", "replace")
    return str(detail).strip()


def should_use_gmail_web_fallback(email_address):
    """Only Google password accounts fall back to Gmail web sign-in.

    Known non-Google providers (NetEase, QQ, Outlook, Yahoo, iCloud...)
    must surface their IMAP error instead of being sent to Google.
    Unknown custom domains keep the historical Google Workspace
    assumption.
    """
    domain = _domain_for(email_address)
    return domain in {"gmail.com", "googlemail.com"} or domain not in IMAP_HOSTS


def _send_imap_id(connection, host="", stage=""):
    """NetEase/QQ IMAP servers reject folder access ("Unsafe Login")
    unless the client identifies itself with the IMAP ID extension.

    imaplib does not know the ID command: without registering it in
    imaplib.Commands, _simple_command raises KeyError before anything
    is sent (which silently broke NetEase mail viewing). Register it
    for the pre-auth and post-auth states and send it in both, since
    these servers have expected it on either side of LOGIN. A failure
    is logged with host/stage/server response, never silently dropped;
    SELECT then surfaces the server's own refusal as a readable error.
    """
    imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))
    try:
        status, data = connection._simple_command(
            "ID",
            '("name" "X-Mailbox" "version" "1.0" "vendor" "X-Mailbox")',
        )
        connection._untagged_response(status, data, "ID")
        if status != "OK":
            print(
                f"IMAP ID 握手被拒 {host} stage={stage}: "
                f"{status} {_error_detail(data[-1] if data else '')}",
                flush=True,
            )
    except Exception as error:
        print(
            f"IMAP ID 握手失败 {host} stage={stage}: "
            f"{type(error).__name__}: {_error_detail(error)}",
            flush=True,
        )


class ImapClient:
    def list_messages(self, access_token, folder, limit):
        parts = access_token.split("\0")
        username = parts[0].strip()
        password = parts[1] if len(parts) > 1 else ""
        host = imap_host_for(username)
        label = provider_label(host)
        stage = "connect"
        try:
            connection = imaplib.IMAP4_SSL(
                host, 993, ssl_context=ssl.create_default_context(), timeout=20
            )
        except (OSError, imaplib.IMAP4.error) as error:
            print(
                f"IMAP 连接失败 {username} ({host}): {_error_detail(error)}",
                flush=True,
            )
            raise UpstreamUnavailable(
                f"连接{label}服务器失败，请稍后重试"
            ) from None
        try:
            needs_id = _domain_for(username) in ID_DOMAINS
            if needs_id:
                _send_imap_id(connection, host, "pre-login")
            stage = "login"
            try:
                # Google app passwords are shown grouped with spaces;
                # accept them pasted as-is. QQ/NetEase auth codes have
                # no spaces, so stripping cannot mangle them.
                connection.login(username, password.strip().replace(" ", ""))
            except (imaplib.IMAP4.error, UnicodeEncodeError) as error:
                detail = _error_detail(error)
                print(f"IMAP 登录失败 {username} ({host}): {detail}", flush=True)
                raise ImapLoginFailed(detail, host) from None
            if needs_id:
                _send_imap_id(connection, host, "post-login")
            stage = "select"
            selected = None
            select_detail = ""
            for candidate in _FOLDER_CANDIDATES.get(folder, ("INBOX",)):
                # EXAMINE (readonly) first; some servers refuse it, so
                # fall back to plain SELECT (fetch uses BODY.PEEK, so
                # nothing gets marked read). imaplib raises IMAP4.error
                # on a BAD response instead of returning a status.
                for readonly in (True, False):
                    try:
                        status, data = connection.select(
                            candidate, readonly=readonly
                        )
                    except imaplib.IMAP4.error as error:
                        select_detail = _error_detail(error)
                        continue
                    if status == "OK":
                        selected = candidate
                        break
                    if data:
                        select_detail = b" ".join(
                            part for part in data if isinstance(part, bytes)
                        ).decode("utf-8", "replace")
                if selected is not None:
                    break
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
            stage = "search"
            try:
                status, data = connection.search(None, "ALL")
            except (imaplib.IMAP4.error, OSError) as error:
                detail = _error_detail(error)
                print(
                    f"IMAP 搜索失败 {username} ({host}): {detail}", flush=True
                )
                raise UpstreamUnavailable(
                    f"{label}读取邮件列表失败，请稍后重试"
                ) from None
            if status != "OK":
                detail = b" ".join(
                    part for part in (data or []) if isinstance(part, bytes)
                ).decode("utf-8", "replace")
                print(
                    f"IMAP 搜索被拒 {username} ({host}): {status} {detail}",
                    flush=True,
                )
                raise UpstreamUnavailable(
                    f"{label}读取邮件列表失败，请稍后重试"
                )
            if not data or not data[0]:
                return []
            ids = data[0].split()[-limit:][::-1]
            stage = "fetch"
            messages = []
            fetch_failures = 0
            # One FETCH for the whole page instead of a round trip per
            # message: serial per-message fetches were the main reason
            # opening a mailbox felt delayed (up to 100 round trips).
            raw_by_id = self._fetch_batch(connection, ids, host, username)
            for message_id in ids:
                raw = raw_by_id.get(message_id)
                if raw is None:
                    raw = self._fetch_raw(
                        connection, message_id, host, username
                    )
                if raw is None:
                    fetch_failures += 1
                    continue
                try:
                    messages.append(
                        _normalize(message_id.decode("utf-8", "replace"), raw)
                    )
                except Exception as error:
                    # One malformed message must not kill the refresh.
                    fetch_failures += 1
                    print(
                        f"IMAP 邮件解析失败 {username} ({host}) "
                        f"id={message_id!r}: {type(error).__name__}: {error}",
                        flush=True,
                    )
            if not messages and fetch_failures:
                raise UpstreamUnavailable(
                    f"{label}读取邮件失败，请稍后重试"
                )
            return messages
        except (ImapLoginFailed, UpstreamUnavailable):
            raise
        except (OSError, imaplib.IMAP4.error) as error:
            detail = _error_detail(error)
            print(
                f"IMAP 失败 {username} ({host}) stage={stage}: {detail}",
                flush=True,
            )
            raise UpstreamUnavailable(
                f"连接{label}服务器失败，请稍后重试"
            ) from None
        except Exception as error:
            # Never surface a bare 500 for a mailbox refresh; log the
            # stage and type so a screenshot/log can pinpoint it.
            print(
                f"IMAP 未预期错误 {username} ({host}) stage={stage}: "
                f"{type(error).__name__}: {error}",
                flush=True,
            )
            raise UpstreamUnavailable(
                f"{label}读取邮件失败，请稍后重试"
            ) from None
        finally:
            try:
                connection.logout()
            except Exception:
                pass

    @staticmethod
    def _fetch_batch(connection, ids, host, username):
        """Fetch all ids in one FETCH command; {} to fall back per-id.

        Response tuples come back in mailbox order; map them onto the
        requested ids by the sequence number in each tuple header when
        present, else by position. Any failure returns {} and the
        caller retries message by message (previous behaviour).
        """
        if len(ids) < 2:
            return {}
        message_set = b",".join(ids).decode("ascii", "replace")
        for query in (
            f"(BODY.PEEK[]<0.{_MAX_MESSAGE_BYTES}>)",
            "(BODY.PEEK[])",
        ):
            try:
                status, fetched = connection.fetch(message_set, query)
            except (imaplib.IMAP4.error, OSError) as error:
                print(
                    f"IMAP 批量拉取失败 {username} ({host}) "
                    f"count={len(ids)} query={query}: "
                    f"{_error_detail(error)}",
                    flush=True,
                )
                continue
            if status != "OK" or not fetched:
                continue
            raws = [
                part for part in fetched
                if isinstance(part, tuple) and len(part) > 1
                and isinstance(part[1], (bytes, bytearray)) and part[1]
            ]
            if not raws:
                continue
            by_id = {}
            for position, part in enumerate(raws):
                header = part[0] if isinstance(part[0], bytes) else b""
                seq = header.split(b" ", 1)[0]
                message_id = seq if seq in ids else (
                    ids[position] if position < len(ids) else None
                )
                if message_id is not None:
                    by_id[message_id] = bytes(part[1])
            if by_id:
                return by_id
        return {}

    @staticmethod
    def _fetch_raw(connection, message_id, host, username):
        """Fetch one message; partial fetch first, full fetch fallback.

        Some servers answer BAD to BODY.PEEK[]<0.N> partial fetches,
        which imaplib raises as IMAP4.error (previously an unhandled
        500). Retry once with a plain full-body fetch.
        """
        for query in (
            f"(BODY.PEEK[]<0.{_MAX_MESSAGE_BYTES}>)",
            "(BODY.PEEK[])",
        ):
            try:
                status, fetched = connection.fetch(message_id, query)
            except (imaplib.IMAP4.error, OSError) as error:
                print(
                    f"IMAP 拉取邮件失败 {username} ({host}) "
                    f"id={message_id!r} query={query}: "
                    f"{_error_detail(error)}",
                    flush=True,
                )
                continue
            if status != "OK" or not fetched:
                continue
            raw = next(
                (part[1] for part in fetched
                 if isinstance(part, tuple) and len(part) > 1
                 and isinstance(part[1], (bytes, bytearray))),
                None,
            )
            if raw:
                return bytes(raw)
        return None


def _decode_bytes(data, charset=None):
    """Decode mail bytes without ever raising on a bogus charset.

    QQ/NetEase mail frequently declares unknown-8bit or other charsets
    Python has no codec for; bytes.decode then raises LookupError,
    which used to escape as a bare 500 and kill the whole refresh.
    Raw 8-bit Chinese headers/bodies are usually GBK, so fall back
    utf-8 -> gb18030.
    """
    if charset:
        try:
            return data.decode(charset, "replace")
        except (LookupError, ValueError):
            pass
    utf8 = data.decode("utf-8", "replace")
    if "\ufffd" not in utf8:
        return utf8
    gbk = data.decode("gb18030", "replace")
    return gbk if gbk.count("\ufffd") < utf8.count("\ufffd") else utf8


def _decode_header_value(value):
    if not value:
        return ""
    try:
        chunks = decode_header(value)
    except Exception:
        return str(value).strip()
    parts = []
    for chunk, charset in chunks:
        if isinstance(chunk, bytes):
            parts.append(_decode_bytes(chunk, charset))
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
        except (TypeError, ValueError, OverflowError):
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
        try:
            payload = part.get_payload(decode=True)
        except Exception:
            continue
        if payload is None:
            continue
        text = _decode_bytes(payload, part.get_content_charset())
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
