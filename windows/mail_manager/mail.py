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
import unicodedata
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
    QQ_HOSTS,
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
# Opening a mailbox / refreshing fetches the newest 50 (dialog pages
# 20 at a time): half the download of the old 100, one Graph page,
# still far more than the newest verification code needs.
MAIL_REFRESH_RESULTS = 50
MAX_KEYWORD_LENGTH = 128
RANDOM_CANDIDATE_LIMIT = 5
BOUND_MESSAGE_LIMIT = 100
RANDOM_BOUND_MESSAGE_LIMIT = 20
RANDOM_DEADLINE_SECONDS = 30
REFRESH_LEASE_TTL = timedelta(seconds=30)
FINALIZE_ATTEMPTS = 3
FINALIZE_BACKOFF_SECONDS = 0.01
_FOLDERS = frozenset({"inbox", "junkemail"})
# Verification-code keywords across languages, most specific first.
# Matching is accent-insensitive (see _normalize_code_text), so entries
# may be written with or without diacritics. Generic one-word entries
# ("code", "kod", ...) come last so a specific phrase wins when both
# appear in the same message.
_CODE_CONTEXTS = (
    # English
    "verification code", "security code", "one-time code",
    "one time code", "one-time passcode", "one time passcode",
    "confirmation code", "authentication code", "login code",
    "sign-in code", "sign in code", "access code", "verify code",
    "passcode", "verification", "otp",
    # Chinese (simplified / traditional)
    "验证码", "驗證碼", "校验码", "校驗碼", "动态码", "動態碼",
    "一次性密码", "一次性密碼", "安全码", "安全碼", "登入码", "登錄碼",
    "验证", "驗證",
    # Japanese
    "認証コード", "確認コード", "ワンタイムパスワード",
    "ワンタイムコード", "認証番号", "確認番号", "パスコード", "認証",
    # Korean
    "인증번호", "인증 코드", "인증코드", "확인 코드", "보안 코드",
    "일회용 비밀번호", "인증",
    # Spanish / Portuguese
    "código de verificación", "código de seguridad",
    "código de confirmación", "código de acceso",
    "código de verificação", "código de segurança",
    "código de confirmação", "verificación", "verificação",
    # French
    "code de vérification", "code de sécurité", "code de confirmation",
    "code d'accès", "vérification",
    # German
    "bestätigungscode", "sicherheitscode", "verifizierungscode",
    "zugangscode", "einmalcode", "bestätigungsnummer", "bestätigung",
    # Italian / Dutch
    "codice di verifica", "codice di sicurezza", "codice di conferma",
    "verificatiecode", "beveiligingscode", "bevestigingscode",
    # Russian / Ukrainian
    "код подтверждения", "код безопасности", "проверочный код",
    "код верификации", "одноразовый код", "подтверждения",
    "код підтвердження", "код безпеки", "підтвердження",
    # Arabic / Persian / Urdu / Hebrew
    "رمز التحقق", "رمز التأكيد", "رمز الأمان", "رمز الدخول", "التحقق",
    "کد تأیید", "کد تایید", "تصدیقی کوڈ", "کوڈ",
    "קוד אימות", "קוד אישור",
    # Hindi / Thai / Vietnamese / Indonesian / Malay
    "सत्यापन कोड", "सुरक्षा कोड", "सत्यापन",
    "รหัสยืนยัน", "รหัสความปลอดภัย", "ยืนยัน",
    "mã xác minh", "mã xác thực", "mã otp", "xác minh",
    "kode verifikasi", "kode keamanan", "kode konfirmasi", "verifikasi",
    # Turkish / Polish / Czech / Slovak / Hungarian / Romanian / Greek
    "doğrulama kodu", "güvenlik kodu", "onay kodu", "doğrulama",
    "kod weryfikacyjny", "kod bezpieczeństwa", "weryfikacyjny",
    "ověřovací kód", "bezpečnostní kód", "overovací kód",
    "ellenőrző kód", "biztonsági kód",
    "cod de verificare", "cod de securitate", "codul de verificare",
    "codul",
    "κωδικός επαλήθευσης", "κωδικός ασφαλείας", "επαλήθευσης",
    # Scandinavian / Finnish
    "verifieringskod", "säkerhetskod", "sikkerhedskode",
    "bekreftelseskode", "vahvistuskoodi", "turvakoodi",
    # Generic one-word fallbacks (word-boundary matched for ASCII)
    "code", "código", "codice", "код", "رمز", "الرمز", "κωδικός", "kód",
    "kodunuz", "kodunuzu", "kodu",
    "kod", "kode", "รหัส", "कोड", "קוד", "コード", "코드",
    "pin",
)
# Weaker cues, tried only when no keyword above matched. These catch
# phrasing like "enter 123456" / "请输入 123456" / "123456 を入力".
_CODE_WEAK_CONTEXTS = (
    "please use", "use the following", "enter", "input", "type in",
    "valid for", "expires", "expiry",
    "请输入", "请使用", "输入", "請輸入", "輸入",
    "入力してください", "入力", "유효기간", "입력하세요", "입력",
    "ingresa", "introduce", "introduzca", "insira", "digite",
    "saisissez", "entrez", "geben sie", "eingeben",
    "inserisci", "voer in", "введите", "ввести", "введіть",
    "أدخل", "ادخل", "nhập", "masukkan", "girin", "wpisz",
    "sign in", "log in", "login", "登录", "登入", "ログイン",
    "로그인", "iniciar sesión", "se connecter", "anmelden",
)
_CODE_STOPWORDS = frozenset(
    {"code", "security", "verify", "your", "login", "openai"}
)
_CODE_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+")


def _normalize_code_text(text: str) -> str:
    """Fold a message into a form code extraction can scan uniformly.

    NFKC turns fullwidth digits/letters (１２３４５６) into ASCII and
    non-breaking spaces into spaces; non-ASCII decimal digits
    (Arabic-Indic ١٢٣, Devanagari १२३, ...) become ASCII digits;
    zero-width characters (often sprinkled into HTML mail) are dropped;
    Latin/Greek/Cyrillic combining accents are stripped so keyword
    matching is accent-insensitive ("codigo" matches "código").
    """
    folded = unicodedata.normalize("NFKC", text)
    chars = []
    for char in folded:
        if char in "\u200b\u200c\u200d\ufeff\u00ad":
            continue
        if char.isdigit() and not char.isascii():
            try:
                chars.append(str(unicodedata.digit(char)))
                continue
            except (TypeError, ValueError):
                pass
        chars.append(char)
    decomposed = unicodedata.normalize("NFD", "".join(chars))
    stripped = "".join(
        char
        for char in decomposed
        if not (
            0x0300 <= ord(char) <= 0x036F  # combining diacriticals
            or 0x064B <= ord(char) <= 0x0652  # Arabic harakat
            or 0x05B0 <= ord(char) <= 0x05BD  # Hebrew points
        )
    )
    return unicodedata.normalize("NFC", stripped)


def _context_pattern(context: str) -> re.Pattern:
    normalized = _normalize_code_text(context)
    escaped = re.escape(normalized)
    if normalized.isascii() and normalized.isalpha():
        # A bare ASCII word must not match inside a longer word
        # ("barcode", "encoded", "shipping" for "pin"), but short
        # inflected suffixes are fine ("codes", Finnish
        # "vahvistuskoodisi", Swedish "verifieringskoden").
        if len(normalized) <= 3:
            suffix = r"(?![A-Za-z])"
        elif len(normalized) == 4:
            suffix = r"(?![A-Za-z]{3,})"
        else:
            suffix = r"(?![A-Za-z]{4,})"
        escaped = rf"(?<![A-Za-z]){escaped}{suffix}"
    return re.compile(escaped, re.IGNORECASE)


_CODE_CONTEXT_PATTERNS = tuple(
    dict.fromkeys(_context_pattern(context) for context in _CODE_CONTEXTS)
)
_CODE_WEAK_CONTEXT_PATTERNS = tuple(
    dict.fromkeys(
        _context_pattern(context) for context in _CODE_WEAK_CONTEXTS
    )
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
        sender: str | None = None,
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
        sender: str | None = None,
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
                    verification_code_sender = %s,
                    last_refresh_time = %s,
                    token_valid = TRUE,
                    updated_at = %s
                WHERE id = %s
                RETURNING id
                """,
                (code_ciphertext, received_at, sender, now, now, account_id),
            ).fetchone()
        return row is not None

    def set_bound(self, account_id: int, bound: bool, now: datetime) -> bool:
        # Detection result only: found bound adds a red flag to an
        # unmarked account. Not found never clears a manual red/green
        # flag -- those marks belong to the user (freddy, 2026-12-23).
        _validate_account_id(account_id)
        now = _as_utc(now)
        with self._transaction() as connection:
            row = connection.execute(
                """
                UPDATE accounts
                SET bound = CASE WHEN %s THEN TRUE ELSE bound END,
                    bound_flag = CASE
                        WHEN %s AND (bound_flag IS NULL OR bound_flag = '')
                        THEN 'red' ELSE bound_flag END,
                    bound_at = CASE
                        WHEN %s AND bound_at IS NULL THEN %s
                        ELSE bound_at END,
                    updated_at = %s
                WHERE id = %s
                RETURNING id
                """,
                (bound, bound, bound, now, now, account_id),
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
                WHERE bound = FALSE AND (bound_flag IS NULL OR bound_flag = '')
                      AND token_valid = TRUE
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
        messages = [
            _serialize_message(_normalize_message(item))
            for item in raw_messages
        ]
        # Newest first regardless of provider ordering (IMAP sequence,
        # Gmail stub order, Graph orderby), so the dialog top matches
        # the real mailbox's latest mail. Unparseable dates sink last.
        epoch = datetime.min.replace(tzinfo=UTC)
        messages.sort(
            key=lambda item: _parse_message_datetime(item.get("date")) or epoch,
            reverse=True,
        )
        return messages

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
        messages = self.list_mail(account_id, "inbox", MAIL_REFRESH_RESULTS)
        code, received_at, sender = _latest_verification_code(messages)
        refreshed_at = self._record_mail_refresh(
            account_id, code, received_at, sender)
        result: dict[str, object] = {
            "id": account_id,
            "verificationCode": code,
            "verificationCodeReceivedAt": (
                _serialize_timestamp(received_at) if received_at else None
            ),
            "verificationCodeSender": sender if code else None,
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
        sender: str | None = None,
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
                sender if code else None,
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
    ) -> tuple[str, datetime | None, datetime, str | None]:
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
                sender = _project_name(message.get("sender"))
                refreshed_at = self._record_mail_refresh(
                    account_id, code, received_at, sender
                )
                return code, received_at, refreshed_at, sender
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
        code, received_at, sender = _latest_verification_code(messages)
        self._record_mail_refresh(account_id, code, received_at, sender)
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
    name, address = parseaddr(raw_address)
    display = email_address.get("name")
    if isinstance(display, str) and display.strip():
        name = display.strip()
    return f"{name} <{address}>" if name and address else address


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
    # Emphasised / heading content (where codes are usually presented)
    # and block elements become their own lines so a code standing
    # alone can be recognised even without a known keyword.
    text = re.sub(
        r"</?(?:strong|b|h[1-6])\b[^>]*>", "\n", text, flags=re.IGNORECASE
    )
    text = re.sub(
        r"<br\b[^>]*>|</(?:p|div|tr|li|table|section|article|header|footer)\s*>",
        "\n",
        text,
        flags=re.IGNORECASE,
    )
    # Inline tags vanish without a space so a code split across spans
    # (<span>123</span><span>456</span>) rejoins into one token.
    text = re.sub(r"<[^>]+>", "", text)
    text = unescape(text)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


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


_KNOWN_PROJECTS = {
    "openai.com": "OpenAI", "chatgpt.com": "ChatGPT",
    "google.com": "Google", "gmail.com": "Google",
    "microsoft.com": "Microsoft", "apple.com": "Apple",
    "amazon.com": "Amazon", "github.com": "GitHub",
    "facebook.com": "Facebook", "instagram.com": "Instagram",
    "twitter.com": "Twitter", "x.com": "X",
    "discord.com": "Discord", "telegram.org": "Telegram",
    "netflix.com": "Netflix", "paypal.com": "PayPal",
    "steamcommunity.com": "Steam", "steampowered.com": "Steam",
    "tiktok.com": "TikTok", "linkedin.com": "LinkedIn",
    "yahoo.com": "Yahoo", "163.com": "网易", "126.com": "网易",
    "qq.com": "QQ", "alipay.com": "支付宝", "taobao.com": "淘宝",
}


def _project_name(sender: object) -> str | None:
    """Project/sender name for the code label: display name first,
    else derived from the sender domain. None -> UI shows 收到."""
    if not isinstance(sender, str) or not sender.strip():
        return None
    name, address = parseaddr(sender)
    name = name.strip().strip('"').strip()
    if name and "@" not in name and len(name) <= 40:
        return name
    domain = address.rsplit("@", 1)[-1].casefold().strip(".") if "@" in address else ""
    if not domain:
        return None
    parts = domain.split(".")
    for i in range(len(parts) - 1):
        known = _KNOWN_PROJECTS.get(".".join(parts[i:]))
        if known:
            return known
    label = parts[-2] if len(parts) >= 2 else parts[0]
    if not label or label in {"mail", "noreply", "no-reply", "notify"}:
        return None
    return label[:1].upper() + label[1:]


def _latest_verification_code(
    messages: Sequence[Mapping],
) -> tuple[str | None, datetime | None, str | None]:
    for message in messages:
        code = _message_verification_code(message)
        if code is not None:
            return (
                code,
                _parse_message_datetime(message.get("date")),
                _project_name(message.get("sender")),
            )
    return None, None, None


class _CodeCandidate:
    __slots__ = ("start", "end", "value", "grouped")

    def __init__(self, start: int, end: int, value: str, grouped: bool):
        self.start = start
        self.end = end
        self.value = value
        self.grouped = grouped


def _is_year(value: str) -> bool:
    return value.isdigit() and len(value) == 4 and 1900 <= int(value) <= 2099


_CURRENCY_BEFORE = re.compile(
    r"(?:[$€£¥₹₽₩¢]|USD|EUR|GBP|JPY|CNY|RMB|HKD|TWD|KRW|INR|руб\.?|元|円|원|₺|R\$)\s*$",
    re.IGNORECASE,
)
_CURRENCY_AFTER = re.compile(
    r"^\s*(?:[$€£¥₹₽₩¢%]|USD\b|EUR\b|GBP\b|JPY\b|CNY\b|RMB\b|HKD\b|"
    r"TWD\b|KRW\b|INR\b|руб\b|元|円|원|dollars?\b|euros?\b|yen\b|won\b)",
    re.IGNORECASE,
)


def _candidate_plausible(
    text: str, candidate: _CodeCandidate, *, allow_year: bool
) -> bool:
    """Reject candidates that are really dates, times, amounts, phones."""
    value = candidate.value
    if not 4 <= len(value) <= 8 or not any(c.isdigit() for c in value):
        return False
    if value.casefold() in _CODE_STOPWORDS:
        return False
    if not allow_year and _is_year(value):
        return False
    before = text[max(0, candidate.start - 16) : candidate.start]
    after = text[candidate.end : candidate.end + 16]
    # Part of a larger separated number: 2026-12-23, 12/23/2026,
    # 12:34:56, 1234.56, 1,234,567, phone 138-0013-8000, version 1.2.3.
    if re.search(r"\d\s*[-/.:,]\s*$", before):
        return False
    # Continuation of a space/hyphen grouped number (phone
    # "138 0013 8000"): a genuine code is not directly preceded by
    # another digit group.
    if re.search(r"\d[ -]$", before):
        return False
    if re.match(r"\s*[-/.:,]\s*\d", after):
        return False
    # International phone prefix glued to the number: +1234567.
    if before.endswith("+"):
        return False
    # Money amounts: $123456, 123456 USD, 1234%.
    if _CURRENCY_BEFORE.search(before) or _CURRENCY_AFTER.match(after):
        return False
    return True


def _code_candidates(
    text: str, start: int, end: int, *, allow_year: bool
) -> list[_CodeCandidate]:
    """All plausible codes whose tokens lie inside text[start:end].

    Besides a single 4-8 character token this recognises grouped
    codes separated by one space or hyphen (123 456, 12-34-56,
    1 2 3 4 5 6, AB12-CD34) and a single-letter prefix (G-123456,
    normalised to the digits). Grouped values are returned without
    separators.
    """
    tokens = [
        (match.start(), match.end(), match.group())
        for match in _CODE_TOKEN_PATTERN.finditer(text, start, end)
    ]
    candidates: list[_CodeCandidate] = []

    def separator(index: int) -> str:
        return text[tokens[index][1] : tokens[index + 1][0]]

    for index, (tok_start, tok_end, token) in enumerate(tokens):
        if 4 <= len(token) <= 8 and any(c.isdigit() for c in token):
            candidate = _CodeCandidate(tok_start, tok_end, token, False)
            if _candidate_plausible(text, candidate, allow_year=allow_year):
                candidates.append(candidate)
        # Grouped sequences starting at this token. The first group
        # must contain a digit, or be a single-letter prefix
        # (G-123456); otherwise "in 10" would become the code "in10".
        if not any(c.isdigit() for c in token) and not (
            len(token) == 1 and token.isalpha()
        ):
            continue
        groups = [token]
        total = len(token)
        cursor = index
        while cursor + 1 < len(tokens):
            sep = separator(cursor)
            if sep not in (" ", "-", " - "):
                break
            nxt = tokens[cursor + 1][2]
            # Every group after the first must contain a digit, so a
            # following word ("123456 expires") is never swallowed.
            if len(nxt) > 4 or not any(c.isdigit() for c in nxt):
                break
            if total + len(nxt) > 8 and not (
                len(groups) == 1 and len(groups[0]) == 1
                and groups[0].isalpha()
            ):
                # A longer grouped number (phone, tracking id): the
                # prefix sequence is not a code either.
                groups = []
                break
            groups.append(nxt)
            total += len(nxt)
            cursor += 1
            if len(groups) < 2:
                continue
            prefix_letter = (
                len(groups[0]) == 1 and groups[0].isalpha()
                and all(group.isdigit() for group in groups[1:])
            )
            value = "".join(groups[1:] if prefix_letter else groups)
            if not 4 <= len(value) <= 8:
                continue
            if not prefix_letter and any(
                len(group) > 4 for group in groups
            ):
                continue
            if sep == " " and not prefix_letter and len(groups[0]) > 4:
                # "123456 10" is a code plus something else, not a
                # spaced code; spaced groups are short (123 456).
                continue
            if _is_year(groups[0]) or _is_year(groups[-1]):
                continue  # date fragment such as 2026-12 or 12-2026
            # Still extendable by another digit group: this is the
            # head of a longer grouped number, not a complete code.
            if cursor + 1 < len(tokens) and separator(cursor) in (
                " ", "-", " - ",
            ) and any(c.isdigit() for c in tokens[cursor + 1][2]) \
                    and len(tokens[cursor + 1][2]) <= 4 \
                    and total + len(tokens[cursor + 1][2]) > 8:
                continue
            candidate = _CodeCandidate(
                tok_start, tokens[cursor][1], value, True
            )
            if _candidate_plausible(text, candidate, allow_year=allow_year):
                candidates.append(candidate)
    return candidates


def _candidate_score(
    text: str,
    candidate: _CodeCandidate,
    *,
    distance: int,
    between: str,
) -> float:
    score = float(distance)
    if len(candidate.value) == 6:
        score -= 15
    elif len(candidate.value) in (5, 7, 8):
        score -= 5
    if candidate.grouped:
        score -= 5
    if _is_year(candidate.value):
        score += 80
    # A sentence boundary between keyword and number usually means
    # the number belongs to the next statement (order number, date).
    if re.search(r"[.!?。！？]\s", between):
        score += 40
    # "code: 123456" / "code is 123456" / "验证码为123456" shapes.
    lead = text[max(0, candidate.start - 14) : candidate.start]
    if re.search(r"(?:[:：=]|is|为|為|は|는|은|es|est|ist|é)\s*$", lead, re.I):
        score -= 20
    return score


def _contextual_code(
    text: str, patterns, *, allow_year: bool
) -> str | None:
    for pattern in patterns:
        for match in pattern.finditer(text):
            after_end = min(len(text), match.end() + 100)
            blank = text.find("\n\n", match.end(), after_end)
            if blank >= 0:
                after_end = blank
            best: tuple[float, _CodeCandidate] | None = None
            for candidate in _code_candidates(
                text, match.end(), after_end, allow_year=allow_year
            ):
                score = _candidate_score(
                    text,
                    candidate,
                    distance=candidate.start - match.end(),
                    between=text[match.end() : candidate.start],
                )
                if best is None or score < best[0]:
                    best = (score, candidate)
            before_start = max(0, match.start() - 48)
            for candidate in _code_candidates(
                text, before_start, match.start(), allow_year=allow_year
            ):
                if candidate.end > match.start():
                    continue
                score = _candidate_score(
                    text,
                    candidate,
                    distance=match.start() - candidate.end,
                    between=text[candidate.end : match.start()],
                )
                if best is None or score < best[0]:
                    best = (score, candidate)
            if best is not None:
                return best[1].value
    return None


def _standalone_code(text: str) -> str | None:
    """A prominent code with no recognisable keyword around it.

    Accepts a bracketed code ([123456], 【123456】), a code alone on
    its own line (the usual HTML presentation, preserved by
    _message_body_text), or a code opening the subject followed by a
    separator ("123456 - sign in"). A bare number buried in a
    sentence ("Receipt 654321") is not accepted.
    """
    for match in re.finditer(
        r"[\[【(（「『]\s*([A-Za-z0-9]{4,8}|[A-Za-z0-9]{1,4}"
        r"(?:[ -][A-Za-z0-9]{1,4}){1,7})\s*[\]】)）」』]",
        text,
    ):
        parts = re.split(r"[ -]", match.group(1))
        if len(parts) > 1 and (_is_year(parts[0]) or _is_year(parts[-1])):
            continue  # bracketed date, e.g. [2026-12-23]
        value = "".join(parts)
        candidate = _CodeCandidate(match.start(1), match.end(1), value, True)
        if _candidate_plausible(text, candidate, allow_year=False):
            return value
    lines = [line.strip() for line in text.splitlines()]
    for line in lines:
        stripped = line.strip(" \t.:：。!！|·-–—")
        for candidate in _code_candidates(
            stripped, 0, len(stripped), allow_year=False
        ):
            if candidate.start == 0 and candidate.end == len(stripped):
                return candidate.value
    if lines:
        subject = lines[0]
        for candidate in _code_candidates(
            subject, 0, len(subject), allow_year=False
        ):
            if candidate.start != 0:
                continue
            rest = subject[candidate.end :]
            if re.match(r"\s*[-–—:|·]\s*\S", rest):
                return candidate.value
    return None


def _extract_contextual_code(text: str) -> str | None:
    normalized = _normalize_code_text(text)
    code = _contextual_code(
        normalized, _CODE_CONTEXT_PATTERNS, allow_year=True
    )
    if code is not None:
        return code
    code = _contextual_code(
        normalized, _CODE_WEAK_CONTEXT_PATTERNS, allow_year=False
    )
    if code is not None:
        return code
    return _standalone_code(normalized)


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
        elif getattr(error, "host", "") in QQ_HOSTS:
            message = (
                "QQ邮箱收件失败：请确认已在QQ邮箱网页版开启IMAP服务，"
                "并使用生成的16位授权码导入（不是QQ密码）"
            )
            if error.detail:
                message += f"；服务器返回：{error.detail[:120]}"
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
        # IMAP client raises ready-to-show Chinese messages; anything
        # else stays sanitized behind a generic Chinese message so a
        # refresh failure never reads "internal server error" or leaks
        # internal English detail.
        detail = str(error)
        if detail.startswith(("连接", "QQ邮箱", "网易邮箱", "谷歌邮箱",
                              "Outlook邮箱", "邮箱")) and "失败" in detail:
            return jsonify(error=detail[:160]), 503
        return jsonify(error="连接邮箱服务器失败，请稍后重试"), 503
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
        code, received_at, refreshed_at, sender = (
            _service().verify_code_with_time(
                account_id, payload.get("keyword"), payload["maxResults"]
            )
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
        verificationCodeSender=sender,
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
