from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape
import math
import re
import secrets
import time
from typing import Protocol

from flask import (
    Blueprint,
    Flask,
    copy_current_request_context,
    current_app,
    has_request_context,
    jsonify,
    request,
)

from mail_manager import db
from mail_manager.crypto import CredentialCipher
from mail_manager.gmail import GmailClient, is_gmail_account
from mail_manager.gmail_web import GmailWebClient
from mail_manager.imap_client import (
    NETEASE_HOSTS,
    ImapClient,
    ImapLoginFailed,
    is_netease_email,
    should_use_gmail_web_fallback,
)
from mail_manager.netease_web import NeteaseWebClient
from mail_manager.graph import (
    GraphClient,
    InvalidGrant,
    UpstreamProtocolError,
    UpstreamRateLimited,
    UpstreamUnavailable,
)
from mail_manager.models import (
    AccountSummary,
    MailManagerError,
    MailView,
    RefreshClaim,
)


MAX_ACCOUNT_ID = (1 << 63) - 1
MAX_BATCH_SIZE = 20
MAX_MAIL_RESULTS = 100
MAX_KEYWORD_LENGTH = 128
RANDOM_CANDIDATE_LIMIT = 5
BOUND_MESSAGE_LIMIT = 100
RANDOM_BOUND_MESSAGE_LIMIT = 20
RANDOM_DEADLINE_SECONDS = 30
REFRESH_LEASE_TTL = timedelta(seconds=30)
FINALIZE_ATTEMPTS = 3
FINALIZE_BACKOFF_SECONDS = 0.01
_FOLDERS = frozenset({"inbox", "junkemail"})
_CODE_CONTEXTS = (
    "verification code",
    "security code",
    "one-time code",
    "one time code",
    "verify code",
    "please use",
    "expires",
    "验证码",
    "otp",
    "code",
)
_CODE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]{4,8}(?![A-Za-z0-9]))"
    r"(?=[A-Za-z0-9]*[0-9])([A-Za-z0-9]{4,8})(?![A-Za-z0-9])"
)
_CODE_STOPWORDS = frozenset(
    {"code", "security", "verify", "your", "login", "openai"}
)


class MailError(MailManagerError):
    """Base class for expected mail access failures."""


class InvalidMailPayload(MailError, ValueError):
    pass


class MailAccountNotFound(MailError, LookupError):
    pass


class TokenInvalid(MailError):
    pass


class RefreshBusy(MailError):
    def __init__(self, retry_after: int):
        self.retry_after = max(1, min(30, retry_after))
        super().__init__("account refresh is already in progress")


class RefreshPersistenceError(MailError):
    pass


class VerificationCodeNotFound(MailError, LookupError):
    pass


class NoUnboundAccount(MailError, LookupError):
    pass


class MailRepository(Protocol):
    def claim_refresh(
        self, account_id: int, lease: str, now: datetime, ttl: timedelta
    ) -> RefreshClaim: ...

    def finalize_refresh(
        self, account_id: int, lease: str, ciphertext: str, now: datetime
    ) -> bool: ...

    def invalidate_refresh(
        self, account_id: int, lease: str, now: datetime
    ) -> bool: ...

    def release_refresh(self, account_id: int, lease: str) -> bool: ...

    def set_bound(self, account_id: int, bound: bool, now: datetime) -> bool: ...

    def record_mail_refresh(
        self,
        account_id: int,
        code_ciphertext: str | None,
        now: datetime,
        received_at: datetime | None = None,
    ) -> bool: ...

    def random_unbound_candidates(self, limit: int) -> list[AccountSummary]: ...


class PostgresMailRepository:
    def __init__(self, connection: object | Callable[[], object] | None = None):
        self._connection_source = connection

    def _connection(self):
        source = self._connection_source
        if source is None:
            return db.connect_database(current_app.config["DATABASE_URL"]), True
        if callable(source):
            return source(), True
        return source, False

    @contextmanager
    def _transaction(self):
        connection, owned = self._connection()
        primary_error = None
        try:
            with db.transaction(connection):
                yield connection
        except BaseException as error:
            primary_error = error
            raise
        finally:
            if owned:
                db._run_cleanup(connection.close, "database close", primary_error)

    def claim_refresh(
        self,
        account_id: int,
        lease: str,
        now: datetime,
        ttl: timedelta = REFRESH_LEASE_TTL,
    ) -> RefreshClaim:
        _validate_account_id(account_id)
        if not isinstance(lease, str) or not lease:
            raise ValueError("lease must be a non-empty string")
        now = _as_utc(now)
        expires_at = now + ttl
        try:
            with self._transaction() as connection:
                row = connection.execute(
                    """
                    UPDATE accounts
                    SET refresh_lease_token = %s,
                        refresh_lease_expires_at = %s
                    WHERE id = %s
                      AND (token_valid = TRUE OR client_id = 'imap-password')
                      AND (
                          refresh_lease_token IS NULL
                          OR refresh_lease_expires_at <= %s
                      )
                    RETURNING client_id, refresh_token_ciphertext, email, client_secret_ciphertext, password_ciphertext, recovery_email
                    """,
                    (lease, expires_at, account_id, now),
                ).fetchone()
                if row is not None:
                    return RefreshClaim(
                        client_id=row[0],
                        refresh_token_ciphertext=row[1],
                        email=row[2] if len(row) > 2 else "",
                        client_secret_ciphertext=row[3] if len(row) > 3 else None,
                        password_ciphertext=row[4] if len(row) > 4 else None,
                        recovery_email=row[5] if len(row) > 5 else None,
                    )
                state = connection.execute(
                    """
                    SELECT token_valid, refresh_lease_expires_at
                    FROM accounts
                    WHERE id = %s
                    """,
                    (account_id,),
                ).fetchone()
        except db.DB_ERRORS:
            raise RefreshPersistenceError("refresh claim failed") from None

        if state is None:
            raise MailAccountNotFound
        token_valid, lease_expires_at = state
        if not token_valid:
            raise TokenInvalid
        retry_after = 1
        if isinstance(lease_expires_at, datetime):
            seconds = (_as_utc(lease_expires_at) - now).total_seconds()
            retry_after = max(1, min(30, math.ceil(seconds)))
        raise RefreshBusy(retry_after)

    def finalize_refresh(
        self,
        account_id: int,
        lease: str,
        ciphertext: str,
        now: datetime,
    ) -> bool:
        _validate_account_id(account_id)
        now = _as_utc(now)
        try:
            with self._transaction() as connection:
                row = connection.execute(
                    """
                    UPDATE accounts
                    SET refresh_token_ciphertext = %s,
                        token_valid = TRUE,
                        last_refresh_time = %s,
                        updated_at = %s,
                        refresh_lease_token = NULL,
                        refresh_lease_expires_at = NULL
                    WHERE id = %s AND refresh_lease_token = %s
                    RETURNING id
                    """,
                    (ciphertext, now, now, account_id, lease),
                ).fetchone()
        except db.DB_ERRORS:
            raise RefreshPersistenceError("refresh finalization failed") from None
        return row is not None

    def invalidate_refresh(
        self, account_id: int, lease: str, now: datetime
    ) -> bool:
        _validate_account_id(account_id)
        now = _as_utc(now)
        try:
            with self._transaction() as connection:
                row = connection.execute(
                    """
                    UPDATE accounts
                    SET token_valid = FALSE,
                        updated_at = %s,
                        refresh_lease_token = NULL,
                        refresh_lease_expires_at = NULL
                    WHERE id = %s AND refresh_lease_token = %s
                    RETURNING id
                    """,
                    (now, account_id, lease),
                ).fetchone()
        except db.DB_ERRORS:
            raise RefreshPersistenceError("refresh invalidation failed") from None
        return row is not None

    def release_refresh(self, account_id: int, lease: str) -> bool:
        _validate_account_id(account_id)
        try:
            with self._transaction() as connection:
                row = connection.execute(
                    """
                    UPDATE accounts
                    SET refresh_lease_token = NULL,
                        refresh_lease_expires_at = NULL
                    WHERE id = %s AND refresh_lease_token = %s
                    RETURNING id
                    """,
                    (account_id, lease),
                ).fetchone()
        except db.DB_ERRORS:
            raise RefreshPersistenceError("refresh lease release failed") from None
        return row is not None

    def set_token_valid(self, account_id: int, valid: bool) -> bool:
        _validate_account_id(account_id)
        with self._transaction() as connection:
            row = connection.execute(
                "UPDATE accounts SET token_valid = %s WHERE id = %s RETURNING id",
                (valid, account_id),
            ).fetchone()
        return row is not None

    def record_mail_refresh(
        self,
        account_id: int,
        code_ciphertext: str | None,
        now: datetime,
        received_at: datetime | None = None,
    ) -> bool:
        _validate_account_id(account_id)
        now = _as_utc(now)
        received_at = _as_utc(received_at) if received_at is not None else None
        with self._transaction() as connection:
            row = connection.execute(
                """
                UPDATE accounts
                SET verification_code_ciphertext = %s,
                    verification_code_received_at = %s,
                    last_refresh_time = %s,
                    token_valid = TRUE,
                    updated_at = %s
                WHERE id = %s
                RETURNING id
                """,
                (code_ciphertext, received_at, now, now, account_id),
            ).fetchone()
        return row is not None

    def set_bound(self, account_id: int, bound: bool, now: datetime) -> bool:
        _validate_account_id(account_id)
        now = _as_utc(now)
        with self._transaction() as connection:
            row = connection.execute(
                """
                UPDATE accounts
                SET bound = %s,
                    bound_at = %s,
                    updated_at = %s
                WHERE id = %s
                RETURNING id
                """,
                (bound, now if bound else None, now, account_id),
            ).fetchone()
        return row is not None

    def random_unbound_candidates(self, limit: int) -> list[AccountSummary]:
        if type(limit) is not int or not 1 <= limit <= RANDOM_CANDIDATE_LIMIT:
            raise ValueError("limit must be from 1 to 5")
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT id, email
                FROM accounts
                WHERE bound = FALSE AND token_valid = TRUE
                ORDER BY id
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [AccountSummary(id=row[0], email=row[1]) for row in rows]


class TokenCoordinator:
    def __init__(
        self,
        repository,
        graph_client_factory,
        cipher,
        clock=lambda: datetime.now(UTC),
        *,
        sleep=time.sleep,
        lease_factory=lambda: secrets.token_urlsafe(24),
        gmail_client_factory=GmailClient,
    ):
        self._repository = repository
        self._graph_client_factory = graph_client_factory
        self._gmail_client_factory = gmail_client_factory
        self._cipher = cipher
        self._clock = clock
        self._sleep = sleep
        self._lease_factory = lease_factory

    def access_token(self, account_id: int) -> str:
        return self.access_token_with_provider(account_id)[0]

    def access_token_with_provider(self, account_id: int) -> tuple[str, str]:
        _validate_account_id(account_id)
        lease = self._lease_factory()
        try:
            claim = self._repository.claim_refresh(
                account_id, lease, _as_utc(self._clock()), REFRESH_LEASE_TTL
            )
        except RefreshPersistenceError:
            raise UpstreamUnavailable("refresh storage is unavailable") from None

        if claim.client_id == "imap-password":
            # Password-only account: no OAuth refresh; the IMAP client
            # logs in with email + password packed as the access token.
            try:
                password = self._cipher.decrypt(claim.password_ciphertext)
            except Exception:
                self._release_best_effort(account_id, lease)
                raise UpstreamUnavailable(
                    "account password is unavailable"
                ) from None
            self._release_best_effort(account_id, lease)
            recovery = getattr(claim, "recovery_email", None) or ""
            return f"{claim.email}\0{password}\0{recovery}", "imap"

        try:
            refresh_token = self._cipher.decrypt(claim.refresh_token_ciphertext)
            provider = (
                "gmail"
                if is_gmail_account(
                    getattr(claim, "email", ""), claim.client_id
                )
                else "outlook"
            )
            if provider == "gmail":
                secret_ciphertext = getattr(
                    claim, "client_secret_ciphertext", None
                )
                client_secret = (
                    self._cipher.decrypt(secret_ciphertext)
                    if secret_ciphertext
                    else None
                )
                client = self._gmail_client_factory()
                access_token, new_refresh_token = client.refresh(
                    claim.client_id, refresh_token, client_secret
                )
            else:
                client = self._graph_client_factory()
                access_token, new_refresh_token = client.refresh(
                    claim.client_id, refresh_token
                )
            new_ciphertext = self._cipher.encrypt(new_refresh_token)
        except InvalidGrant:
            try:
                self._repository.invalidate_refresh(
                    account_id, lease, _as_utc(self._clock())
                )
            except RefreshPersistenceError:
                pass
            raise
        except BaseException:
            self._release_best_effort(account_id, lease)
            raise

        for attempt in range(FINALIZE_ATTEMPTS):
            try:
                finalized = self._repository.finalize_refresh(
                    account_id,
                    lease,
                    new_ciphertext,
                    _as_utc(self._clock()),
                )
            except RefreshPersistenceError:
                if attempt == FINALIZE_ATTEMPTS - 1:
                    raise UpstreamUnavailable(
                        "refresh storage is unavailable"
                    ) from None
                self._sleep(FINALIZE_BACKOFF_SECONDS * (2**attempt))
                continue
            if not finalized:
                raise RefreshBusy(1)
            return access_token, provider
        raise RuntimeError("unreachable refresh finalization state")

    def _release_best_effort(self, account_id: int, lease: str) -> None:
        try:
            self._repository.release_refresh(account_id, lease)
        except BaseException:
            pass


class MailService:
    def __init__(
        self,
        repository,
        coordinator,
        graph_client_factory,
        clock=lambda: datetime.now(UTC),
        *,
        monotonic=time.monotonic,
        randomizer=None,
        gmail_client_factory=GmailClient,
        imap_client_factory=ImapClient,
        gmail_web_client_factory=GmailWebClient,
        netease_web_client_factory=NeteaseWebClient,
        cipher=None,
    ):
        self._repository = repository
        self._coordinator = coordinator
        self._graph_client_factory = graph_client_factory
        self._gmail_client_factory = gmail_client_factory
        self._imap_client_factory = imap_client_factory
        self._gmail_web_client_factory = gmail_web_client_factory
        self._netease_web_client_factory = netease_web_client_factory
        self._cipher = cipher
        self._clock = clock
        self._monotonic = monotonic
        self._randomizer = randomizer or secrets.SystemRandom()

    def list_mail(self, account_id: int, folder: str, limit: int):
        _validate_account_id(account_id)
        if folder not in _FOLDERS:
            raise InvalidMailPayload
        _validate_result_limit(limit)
        access_token, provider = self._coordinator.access_token_with_provider(
            account_id
        )
        if provider == "gmail":
            client = self._gmail_client_factory()
        elif provider == "imap":
            client = self._imap_client_factory()
        else:
            client = self._graph_client_factory()
        try:
            raw_messages = client.list_messages(access_token, folder, limit)
        except InvalidGrant:
            if provider != "imap":
                raise
            account_email = access_token.partition("\0")[0]
            if is_netease_email(account_email):
                # NetEase IMAP only accepts authorization codes; a
                # password-imported account falls back to background
                # webmail sign-in with the same password.
                web_factory = self._netease_web_client_factory
            elif should_use_gmail_web_fallback(account_email):
                # Google rejects password IMAP for personal Gmail; fall
                # back to background web sign-in with the same password.
                web_factory = self._gmail_web_client_factory
            else:
                # QQ/Outlook/etc.: surface the IMAP failure and mark
                # the credential invalid instead of trying web login.
                set_valid = getattr(self._repository, "set_token_valid", None)
                if set_valid is not None:
                    try:
                        set_valid(account_id, False)
                    except Exception:
                        pass
                raise
            # IMAP accounts stay retryable even when token_valid is
            # false, so a later password/code fix can succeed.
            print("IMAP 被拒，改用后台网页登录查邮件", flush=True)
            try:
                raw_messages = web_factory().list_messages(
                    access_token, folder, limit
                )
            except InvalidGrant:
                set_valid = getattr(self._repository, "set_token_valid", None)
                if set_valid is not None:
                    try:
                        set_valid(account_id, False)
                    except Exception:
                        pass
                raise
        if provider == "imap":
            set_valid = getattr(self._repository, "set_token_valid", None)
            if set_valid is not None:
                try:
                    set_valid(account_id, True)
                except Exception:
                    pass
        return [_serialize_message(_normalize_message(item)) for item in raw_messages]

    def refresh_mail(
        self, account_id: int, *, include_messages: bool = False
    ) -> dict[str, object]:
        """Fetch the inbox, extract the newest verification code, persist it.

        This backs both the per-account “刷新邮件” button and the
        “一键刷新邮件” batch action. The code is stored encrypted so the
        account list can show it again after a page reload.
        """
        if type(include_messages) is not bool:
            raise InvalidMailPayload
        messages = self.list_mail(account_id, "inbox", MAX_MAIL_RESULTS)
        code, received_at = _latest_verification_code(messages)
        refreshed_at = self._record_mail_refresh(account_id, code, received_at)
        result: dict[str, object] = {
            "id": account_id,
            "verificationCode": code,
            "verificationCodeReceivedAt": (
                _serialize_timestamp(received_at) if received_at else None
            ),
            "lastRefreshTime": _serialize_timestamp(refreshed_at),
            "messageCount": len(messages),
            "tokenValid": True,
        }
        if include_messages:
            result["messages"] = messages
        return result

    def _record_mail_refresh(
        self,
        account_id: int,
        code: str | None,
        received_at: datetime | None = None,
    ) -> datetime:
        now = _as_utc(self._clock())
        record = getattr(self._repository, "record_mail_refresh", None)
        if record is None:
            return now
        cipher = self._cipher or getattr(self._coordinator, "_cipher", None)
        try:
            ciphertext = cipher.encrypt(code) if code and cipher else None
            record(
                account_id,
                ciphertext,
                now,
                received_at if code else None,
            )
        except Exception:
            # Mail was read successfully; a persistence hiccup should not
            # hide the freshly fetched code from the user.
            print("验证码保存失败（邮件已刷新）", flush=True)
        return now

    def verify_code(
        self, account_id: int, keyword: str | None, max_results: int
    ) -> str:
        return self.verify_code_with_time(account_id, keyword, max_results)[0]

    def verify_code_with_time(
        self, account_id: int, keyword: str | None, max_results: int
    ) -> tuple[str, datetime | None, datetime]:
        _validate_account_id(account_id)
        if keyword is not None and (
            not isinstance(keyword, str) or len(keyword) > MAX_KEYWORD_LENGTH
        ):
            raise InvalidMailPayload
        _validate_result_limit(max_results)
        messages = self.list_mail(account_id, "inbox", max_results)
        keyword_folded = keyword.casefold() if keyword else None
        for message in messages:
            searchable = "\n".join(
                (
                    message["sender"],
                    message["subject"],
                    message["bodyPreview"],
                    _message_body_text(message),
                )
            )
            if keyword_folded is not None and keyword_folded not in searchable.casefold():
                continue
            code = _message_verification_code(message)
            if code is not None:
                received_at = _parse_message_datetime(message.get("date"))
                refreshed_at = self._record_mail_refresh(
                    account_id, code, received_at
                )
                return code, received_at, refreshed_at
        raise VerificationCodeNotFound

    def check_bound(
        self, account_id: int, message_limit: int = BOUND_MESSAGE_LIMIT
    ) -> bool:
        _validate_account_id(account_id)
        _validate_result_limit(message_limit)
        messages = self.list_mail(account_id, "inbox", message_limit)
        bound = any(_is_openai_sender(message["sender"]) for message in messages)
        if not self._repository.set_bound(account_id, bound, _as_utc(self._clock())):
            raise MailAccountNotFound
        code, received_at = _latest_verification_code(messages)
        self._record_mail_refresh(account_id, code, received_at)
        return bound

    def check_bound_batch(self, account_ids: Sequence[int]):
        ids = _validate_ids(account_ids)
        workers = min(4, len(ids))

        def check(account_id):
            return {"id": account_id, "bound": self.check_bound(account_id)}

        operations = []
        for account_id in ids:
            def operation(account_id=account_id):
                return check(account_id)

            if has_request_context():
                operation = copy_current_request_context(operation)
            operations.append(operation)

        with ThreadPoolExecutor(max_workers=workers) as executor:
            return list(executor.map(lambda operation: operation(), operations))

    def random_unbound(self):
        deadline = self._monotonic() + RANDOM_DEADLINE_SECONDS
        candidates = self._repository.random_unbound_candidates(
            RANDOM_CANDIDATE_LIMIT
        )
        self._randomizer.shuffle(candidates)
        for candidate in candidates:
            if self._monotonic() >= deadline:
                raise UpstreamUnavailable("random account check timed out")
            try:
                if self.check_bound(candidate.id, RANDOM_BOUND_MESSAGE_LIMIT):
                    return {"id": candidate.id, "email": candidate.email}
            except (InvalidGrant, TokenInvalid, RefreshBusy, MailAccountNotFound):
                continue
        raise NoUnboundAccount


blueprint = Blueprint("mail", __name__)


def _service() -> MailService:
    return current_app.extensions["mail_service"]


def _validate_account_id(account_id: int) -> None:
    if type(account_id) is not int or not 1 <= account_id <= MAX_ACCOUNT_ID:
        raise InvalidMailPayload


def _validate_result_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= MAX_MAIL_RESULTS:
        raise InvalidMailPayload


def _validate_ids(value: object) -> list[int]:
    if not isinstance(value, list) or not value or len(value) > MAX_BATCH_SIZE:
        raise InvalidMailPayload
    if any(type(account_id) is not int for account_id in value):
        raise InvalidMailPayload
    for account_id in value:
        _validate_account_id(account_id)
    if len(value) != len(set(value)):
        raise InvalidMailPayload
    return value


def _as_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError("clock must return datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _string_field(mapping: Mapping, name: str, default="") -> str:
    value = mapping.get(name, default)
    if not isinstance(value, str):
        raise UpstreamProtocolError("Microsoft Graph returned an invalid message")
    return value


def _sender_address(raw_message: Mapping) -> str:
    sender = raw_message.get("from")
    if sender is None:
        return ""
    if not isinstance(sender, Mapping):
        raise UpstreamProtocolError("Microsoft Graph returned an invalid sender")
    email_address = sender.get("emailAddress")
    if not isinstance(email_address, Mapping):
        raise UpstreamProtocolError("Microsoft Graph returned an invalid sender")
    raw_address = email_address.get("address", "")
    if not isinstance(raw_address, str):
        raise UpstreamProtocolError("Microsoft Graph returned an invalid sender")
    _, address = parseaddr(raw_address)
    return address


def _normalize_message(raw_message: object) -> MailView:
    if not isinstance(raw_message, Mapping):
        raise UpstreamProtocolError("Microsoft Graph returned an invalid message")
    body = raw_message.get("body")
    if not isinstance(body, Mapping):
        raise UpstreamProtocolError("Microsoft Graph returned an invalid message body")
    content_type = body.get("contentType")
    content = body.get("content")
    if (
        not isinstance(content_type, str)
        or content_type.casefold() not in {"html", "text"}
        or not isinstance(content, str)
    ):
        raise UpstreamProtocolError("Microsoft Graph returned an invalid message body")
    return MailView(
        id=_string_field(raw_message, "id"),
        subject=_string_field(raw_message, "subject"),
        sender=_sender_address(raw_message),
        date=_string_field(raw_message, "receivedDateTime"),
        body_preview=_string_field(raw_message, "bodyPreview"),
        html=content,
    )


def _serialize_message(message: MailView) -> dict[str, str]:
    return {
        "id": message.id,
        "subject": message.subject,
        "sender": message.sender,
        "date": message.date,
        "bodyPreview": message.body_preview,
        "html": message.html,
    }


def _serialize_timestamp(value: datetime) -> str:
    return _as_utc(value).isoformat().replace("+00:00", "Z")


def _message_body_text(message: Mapping) -> str:
    html = message.get("html")
    if not isinstance(html, str) or not html:
        return ""
    text = re.sub(
        r"<(script|style)\b[^>]*>.*?</\1\s*>",
        " ",
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _message_verification_code(message: Mapping) -> str | None:
    subject = str(message.get("subject") or "")
    preview = str(message.get("bodyPreview") or "")
    code = _extract_contextual_code(f"{subject}\n{preview}")
    if code is not None:
        return code
    body_text = _message_body_text(message)
    if body_text and body_text != preview:
        return _extract_contextual_code(f"{subject}\n{body_text}")
    return None


def _parse_message_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return _as_utc(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return _as_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    return _as_utc(parsed) if parsed is not None else None


def _latest_verification_code(
    messages: Sequence[Mapping],
) -> tuple[str | None, datetime | None]:
    for message in messages:
        code = _message_verification_code(message)
        if code is not None:
            return code, _parse_message_datetime(message.get("date"))
    return None, None


def _extract_contextual_code(text: str) -> str | None:
    folded = text.casefold()
    for context in _CODE_CONTEXTS:
        start = 0
        while (context_index := folded.find(context, start)) >= 0:
            after = text[context_index + len(context) : context_index + len(context) + 40]
            after = re.sub(r"^[\s:;,#-]*(?:is\s+)?", "", after, flags=re.I)
            for match in _CODE_PATTERN.finditer(after):
                if match.group(1).casefold() not in _CODE_STOPWORDS:
                    return match.group(1)
            before = text[max(0, context_index - 24) : context_index]
            matches = [
                match
                for match in _CODE_PATTERN.finditer(before)
                if match.group(1).casefold() not in _CODE_STOPWORDS
            ]
            if matches:
                return matches[-1].group(1)
            start = context_index + len(context)
    return None


def _is_openai_sender(sender: str) -> bool:
    _, address = parseaddr(sender)
    if not address or "@" not in address:
        return False
    domain = address.rsplit("@", 1)[1].casefold()
    return domain == "openai.com" or domain.endswith(".openai.com")


def _invalid_response():
    return jsonify(error="invalid request"), 400


def _error_response(error):
    if isinstance(error, (MailAccountNotFound, VerificationCodeNotFound, NoUnboundAccount)):
        return jsonify(error="not found"), 404
    if isinstance(error, ImapLoginFailed):
        detail = error.detail.casefold()
        if getattr(error, "host", "") == "netease-web":
            message = f"网易邮箱收件失败：{error.detail[:160]}"
        elif getattr(error, "host", "") in NETEASE_HOSTS or "unsafe login" in detail:
            message = (
                "网易邮箱收件失败：授权码错误或 IMAP 未开启，"
                "后台网页登录也未成功；请在网易网页邮箱开启 IMAP 服务"
                "后重新生成客户端授权码导入，或确认导入的网页登录密码正确"
            )
        elif "application-specific" in detail or "app password" in detail:
            message = "谷歌拒绝普通密码登录：需要应用专用密码或 OAuth 令牌"
        elif "invalid credentials" in detail or "authenticationfailed" in detail:
            message = "IMAP 登录失败：密码错误，或谷歌拒绝普通密码登录（需应用专用密码）"
        else:
            message = f"IMAP 登录失败：{error.detail[:120]}"
        return jsonify(error=message), 409
    if isinstance(error, (InvalidGrant, TokenInvalid)):
        return jsonify(error="account token invalid"), 409
    if isinstance(error, RefreshBusy):
        response = jsonify(error="account refresh busy")
        response.status_code = 409
        response.headers["Retry-After"] = str(error.retry_after)
        return response
    if isinstance(error, UpstreamRateLimited):
        response = jsonify(error="upstream rate limited")
        response.status_code = 429
        if error.retry_after is not None:
            response.headers["Retry-After"] = str(error.retry_after)
        return response
    if isinstance(error, UpstreamUnavailable):
        return jsonify(error="upstream unavailable"), 503
    if isinstance(error, UpstreamProtocolError):
        return jsonify(error="invalid upstream response"), 502
    raise error


_EXPECTED_ERRORS = (
    MailAccountNotFound,
    TokenInvalid,
    RefreshBusy,
    VerificationCodeNotFound,
    NoUnboundAccount,
    InvalidGrant,
    UpstreamRateLimited,
    UpstreamUnavailable,
    UpstreamProtocolError,
)


@blueprint.post("/api/accounts/<int:account_id>/mail")
def list_mail(account_id: int):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) != {"folder", "limit"}:
        return _invalid_response()
    try:
        messages = _service().list_mail(
            account_id, payload["folder"], payload["limit"]
        )
    except InvalidMailPayload:
        return _invalid_response()
    except _EXPECTED_ERRORS as error:
        return _error_response(error)
    return jsonify(messages)


@blueprint.post("/api/accounts/<int:account_id>/refresh-mail")
def refresh_mail(account_id: int):
    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict) or not set(payload) <= {"includeMessages"}:
        return _invalid_response()
    try:
        result = _service().refresh_mail(
            account_id,
            include_messages=payload.get("includeMessages", False),
        )
    except InvalidMailPayload:
        return _invalid_response()
    except _EXPECTED_ERRORS as error:
        return _error_response(error)
    return jsonify(result)


@blueprint.post("/api/accounts/<int:account_id>/verify-code")
def verify_code(account_id: int):
    payload = request.get_json(silent=True)
    if (
        not isinstance(payload, dict)
        or "maxResults" not in payload
        or not set(payload) <= {"keyword", "maxResults"}
    ):
        return _invalid_response()
    try:
        code, received_at, refreshed_at = _service().verify_code_with_time(
            account_id, payload.get("keyword"), payload["maxResults"]
        )
    except InvalidMailPayload:
        return _invalid_response()
    except _EXPECTED_ERRORS as error:
        return _error_response(error)
    return jsonify(
        code=code,
        verificationCodeReceivedAt=(
            _serialize_timestamp(received_at) if received_at else None
        ),
        lastRefreshTime=_serialize_timestamp(refreshed_at),
    )


@blueprint.post("/api/accounts/check-bound")
def check_bound():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) != {"ids"}:
        return _invalid_response()
    try:
        results = _service().check_bound_batch(payload["ids"])
    except InvalidMailPayload:
        return _invalid_response()
    except _EXPECTED_ERRORS as error:
        return _error_response(error)
    return jsonify(results)


@blueprint.post("/api/accounts/random-unbound")
def random_unbound():
    payload = request.get_json(silent=True)
    if payload not in (None, {}) or (
        payload is None and request.content_length not in (None, 0)
    ):
        return _invalid_response()
    try:
        account = _service().random_unbound()
    except _EXPECTED_ERRORS as error:
        return _error_response(error)
    return jsonify(account)


def init_app(app: Flask) -> None:
    repository = app.config.get("MAIL_REPOSITORY")
    if repository is None:
        repository = PostgresMailRepository()
    graph_client_factory = app.config.get("GRAPH_CLIENT_FACTORY", GraphClient)
    gmail_client_factory = app.config.get("GMAIL_CLIENT_FACTORY", GmailClient)
    imap_client_factory = app.config.get("IMAP_CLIENT_FACTORY", ImapClient)
    gmail_web_client_factory = app.config.get(
        "GMAIL_WEB_CLIENT_FACTORY", GmailWebClient
    )
    netease_web_client_factory = app.config.get(
        "NETEASE_WEB_CLIENT_FACTORY", NeteaseWebClient
    )
    cipher = app.config.get("CREDENTIAL_CIPHER")
    if cipher is None:
        cipher = CredentialCipher(app.config["CREDENTIALS_ENCRYPTION_KEY"])
    clock = app.config.get("MAIL_CLOCK", lambda: datetime.now(UTC))
    coordinator = TokenCoordinator(
        repository,
        graph_client_factory,
        cipher,
        clock,
        gmail_client_factory=gmail_client_factory,
    )
    app.extensions["mail_service"] = MailService(
        repository,
        coordinator,
        graph_client_factory,
        clock,
        gmail_client_factory=gmail_client_factory,
        imap_client_factory=imap_client_factory,
        gmail_web_client_factory=gmail_web_client_factory,
        netease_web_client_factory=netease_web_client_factory,
        cipher=cipher,
    )
    app.register_blueprint(blueprint)
