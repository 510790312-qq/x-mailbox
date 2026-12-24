from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from contextlib import ExitStack
from datetime import UTC, datetime
import json
import sys
from typing import Protocol

from flask import (
    Blueprint,
    Flask,
    Response,
    current_app,
    jsonify,
    request,
    stream_with_context,
)

from mail_manager import db
from mail_manager.crypto import CredentialCipher
from mail_manager.models import (
    AccountMetadata,
    EncryptedAccount,
    EncryptedCredentials,
    RevealedCredentials,
)


BATCH_DELETE_LIMIT = 1000
EXPORT_BATCH_SIZE = 100
_IMPORT_FIELDS = frozenset({"email", "password", "clientId", "refreshToken"})
_OPTIONAL_IMPORT_FIELDS = frozenset({"clientSecret", "recoveryEmail", "flag", "bound", "pinned", "pinnedAt"})
FLAG_VALUES = frozenset({"", "red", "green"})
IMAP_CLIENT_ID = "imap-password"
_UPDATE_FIELDS = frozenset({"bound", "token_valid", "flag", "pinned"})


class InvalidAccountPayload(ValueError):
    def __init__(self, *, too_large: bool = False):
        super().__init__("invalid account payload")
        self.too_large = too_large


class AccountNotFound(LookupError):
    pass


class ExportLimitError(ValueError):
    pass


class AccountRepository(Protocol):
    def list_accounts(self) -> list[AccountMetadata]: ...

    def upsert_accounts(self, accounts: Sequence[EncryptedAccount]) -> int: ...

    def get_credentials(self, account_id: int) -> EncryptedCredentials | None: ...

    def iter_encrypted_credentials(
        self, limit: int, batch_size: int = EXPORT_BATCH_SIZE
    ) -> Iterator[EncryptedCredentials]: ...

    def update_flags(
        self, account_id: int, changes: Mapping[str, bool], now: datetime
    ) -> AccountMetadata | None: ...

    def delete_account(self, account_id: int) -> bool: ...

    def delete_accounts(self, account_ids: Sequence[int]) -> bool: ...


class _DecryptingCredentialIterator:
    def __init__(
        self,
        encrypted: Iterator[EncryptedCredentials],
        decrypt: Callable[[EncryptedCredentials], RevealedCredentials],
    ):
        self._encrypted = encrypted
        self._decrypt = decrypt

    def __iter__(self):
        return self

    def __next__(self) -> RevealedCredentials:
        return self._decrypt(next(self._encrypted))

    def close(self) -> None:
        close = getattr(self._encrypted, "close", None)
        if close is not None:
            close()


class PostgresAccountRepository:
    def __init__(
        self,
        connection: object | Callable[[], object] | None = None,
        export_connection_source: object | Callable[[], object] | None = None,
    ):
        self._connection_source = connection
        self._export_connection_source = export_connection_source

    def _connection(self):
        source = self._connection_source
        if source is None:
            return db.get_db()
        return source() if callable(source) else source

    def _export_connection(self):
        source = self._export_connection_source
        if source is None:
            return db.connect_database(current_app.config["DATABASE_URL"])
        return source() if callable(source) else source

    def list_accounts(self) -> list[AccountMetadata]:
        with db.transaction(self._connection()) as connection:
            rows = connection.execute(
                """
                SELECT id, email, last_refresh_time, bound, bound_at, token_valid,
                       verification_code_ciphertext,
                       verification_code_received_at,
                       verification_code_sender, bound_flag, pinned_at
                FROM accounts
                ORDER BY pinned_at DESC NULLS LAST, id
                """
            ).fetchall()
        return [_metadata_from_row(row) for row in rows]

    def upsert_accounts(self, accounts: Sequence[EncryptedAccount]) -> int:
        pending = list(accounts)
        with db.transaction(self._connection()) as connection:
            for account in pending:
                connection.execute(
                    """
                    INSERT INTO accounts (
                        email,
                        email_normalized,
                        password_ciphertext,
                        client_id,
                        refresh_token_ciphertext,
                        client_secret_ciphertext,
                        recovery_email
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (email_normalized) DO UPDATE SET
                        email = EXCLUDED.email,
                        password_ciphertext = EXCLUDED.password_ciphertext,
                        client_id = EXCLUDED.client_id,
                        refresh_token_ciphertext =
                            EXCLUDED.refresh_token_ciphertext,
                        client_secret_ciphertext = COALESCE(
                            EXCLUDED.client_secret_ciphertext,
                            accounts.client_secret_ciphertext
                        ),
                        recovery_email = COALESCE(
                            EXCLUDED.recovery_email, accounts.recovery_email
                        ),
                        token_valid = TRUE,
                        refresh_lease_token = NULL,
                        refresh_lease_expires_at = NULL,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        account.email,
                        account.email_normalized,
                        account.password_ciphertext,
                        account.client_id,
                        account.refresh_token_ciphertext,
                        getattr(account, "client_secret_ciphertext", None),
                        getattr(account, "recovery_email", None),
                    ),
                )
                flag = getattr(account, "bound_flag", None)
                if flag is not None:
                    # Import specified a flag: set it ('' clears).
                    # Unspecified imports keep any existing mark.
                    connection.execute(
                        """
                        UPDATE accounts
                        SET bound_flag = %s, bound = %s,
                            bound_at = CASE WHEN %s
                                THEN COALESCE(bound_at, CURRENT_TIMESTAMP)
                                ELSE NULL END
                        WHERE email_normalized = %s
                        """,
                        (flag, bool(flag), bool(flag),
                         account.email_normalized),
                    )
                pinned = getattr(account, "pinned", None)
                if pinned is not None:
                    # Import specified pin state; unspecified keeps existing.
                    connection.execute(
                        """
                        UPDATE accounts
                        SET pinned_at = %s
                        WHERE email_normalized = %s
                        """,
                        (
                            (getattr(account, "pinned_at", None)
                             or datetime.now(UTC)) if pinned else None,
                            account.email_normalized,
                        ),
                    )
        return len(pending)

    def get_credentials(self, account_id: int) -> EncryptedCredentials | None:
        with db.transaction(self._connection()) as connection:
            row = connection.execute(
                """
                SELECT email, password_ciphertext, client_id,
                       refresh_token_ciphertext, client_secret_ciphertext, recovery_email
                FROM accounts
                WHERE id = %s
                """,
                (account_id,),
            ).fetchone()
        return None if row is None else EncryptedCredentials(*row)

    def iter_encrypted_credentials(
        self, limit: int, batch_size: int = EXPORT_BATCH_SIZE
    ) -> Iterator[EncryptedCredentials]:
        stack = ExitStack()
        try:
            connection = self._export_connection()
            stack.callback(connection.close)
            connection = stack.enter_context(db.transaction(connection))
            cursor = stack.enter_context(connection.cursor(name="account_export"))
            cursor.execute(
                """
                SELECT email, password_ciphertext, client_id,
                       refresh_token_ciphertext,
                       COUNT(*) OVER() AS total_count,
                       client_secret_ciphertext,
                       recovery_email,
                       bound_flag,
                       pinned_at
                FROM accounts
                ORDER BY id
                LIMIT %s
                """,
                (limit + 1,),
            )
            first = cursor.fetchone()
            if first is not None and first[4] > limit:
                raise ExportLimitError
        except BaseException:
            stack.__exit__(*sys.exc_info())
            raise

        if first is None:
            stack.close()
            return iter(())

        def generate() -> Iterator[EncryptedCredentials]:
            error_info = (None, None, None)
            try:
                # Prime cleanup before returning without exposing a data item.
                yield
                yield EncryptedCredentials(*first[:4], first[5] if len(first) > 5 else None, first[6] if len(first) > 6 else None, first[7] if len(first) > 7 and first[7] else "", first[8] if len(first) > 8 else None)
                while rows := cursor.fetchmany(batch_size):
                    for row in rows:
                        yield EncryptedCredentials(*row[:4], row[5] if len(row) > 5 else None, row[6] if len(row) > 6 else None, row[7] if len(row) > 7 and row[7] else "", row[8] if len(row) > 8 else None)
            except BaseException:
                error_info = sys.exc_info()
                raise
            finally:
                stack.__exit__(*error_info)

        records = generate()
        next(records)
        return records

    def update_flags(
        self, account_id: int, changes: Mapping[str, bool], now: datetime
    ) -> AccountMetadata | None:
        unknown = set(changes) - _UPDATE_FIELDS
        if unknown:
            raise ValueError("unsupported account field")
        if not changes:
            raise ValueError("at least one account field is required")

        assignments = []
        parameters: list[object] = []
        if "flag" in changes:
            flag = changes["flag"]
            if flag not in FLAG_VALUES:
                raise ValueError("unsupported flag value")
            assignments.extend(
                ("bound_flag = %s", "bound = %s", "bound_at = %s")
            )
            parameters.extend((flag, bool(flag), now if flag else None))
        elif "bound" in changes:
            bound = changes["bound"]
            assignments.extend(
                ("bound = %s", "bound_at = %s", "bound_flag = %s")
            )
            parameters.extend(
                (bound, now if bound else None, "red" if bound else "")
            )
        if "pinned" in changes:
            assignments.append("pinned_at = %s")
            parameters.append(now if changes["pinned"] else None)
        if "token_valid" in changes:
            assignments.append("token_valid = %s")
            parameters.append(changes["token_valid"])
        assignments.append("updated_at = CURRENT_TIMESTAMP")
        parameters.append(account_id)

        statement = f"""
            UPDATE accounts
            SET {", ".join(assignments)}
            WHERE id = %s
            RETURNING id, email, last_refresh_time, bound, bound_at, token_valid,
                      verification_code_ciphertext,
                      verification_code_received_at,
                      verification_code_sender, bound_flag, pinned_at
        """
        with db.transaction(self._connection()) as connection:
            row = connection.execute(statement, tuple(parameters)).fetchone()
        return None if row is None else _metadata_from_row(row)

    def delete_account(self, account_id: int) -> bool:
        with db.transaction(self._connection()) as connection:
            row = connection.execute(
                "DELETE FROM accounts WHERE id = %s RETURNING id",
                (account_id,),
            ).fetchone()
        return row is not None

    def delete_accounts(self, account_ids: Sequence[int]) -> bool:
        pending = list(account_ids)
        with db.transaction(self._connection()) as connection:
            rows = connection.execute(
                "DELETE FROM accounts WHERE id = ANY(%s) RETURNING id",
                (pending,),
            ).fetchall()
            if {row[0] for row in rows} != set(pending):
                raise AccountNotFound
        return True


class AccountsService:
    def __init__(
        self,
        repository: AccountRepository,
        cipher: CredentialCipher,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._repository = repository
        self._cipher = cipher
        self._clock = clock

    def list_accounts(self) -> list[AccountMetadata]:
        return [self._with_verification_code(account)
                for account in self._repository.list_accounts()]

    def _with_verification_code(
        self, account: AccountMetadata
    ) -> AccountMetadata:
        ciphertext = getattr(account, "verification_code_ciphertext", None)
        if not ciphertext:
            return account
        try:
            code = self._cipher.decrypt(ciphertext)
        except Exception:
            code = None
        return replace(
            account,
            verification_code=code,
            verification_code_ciphertext=None,
        )

    def import_accounts(self, payload: object, limit: int) -> int:
        accounts = _validate_import_payload(payload, limit)
        encrypted = [
            EncryptedAccount(
                email=account["email"].strip(),
                email_normalized=account["email"].strip().casefold(),
                password_ciphertext=self._cipher.encrypt(account["password"]),
                client_id=account["clientId"] or IMAP_CLIENT_ID,
                refresh_token_ciphertext=self._cipher.encrypt(account["refreshToken"]),
                client_secret_ciphertext=(
                    self._cipher.encrypt(account["clientSecret"])
                    if account.get("clientSecret")
                    else None
                ),
                recovery_email=account.get("recoveryEmail") or None,
                bound_flag=account.get("flag"),
                pinned=account.get("pinned"),
                pinned_at=_parse_pinned_at(account.get("pinnedAt")),
            )
            for account in accounts
        ]
        return self._repository.upsert_accounts(encrypted)

    def reveal(self, account_id: int) -> RevealedCredentials:
        credentials = self._repository.get_credentials(account_id)
        if credentials is None:
            raise AccountNotFound
        return self._decrypt(credentials)

    def export(
        self, limit: int, batch_size: int = EXPORT_BATCH_SIZE
    ) -> Iterator[RevealedCredentials]:
        encrypted = self._repository.iter_encrypted_credentials(limit, batch_size)
        return _DecryptingCredentialIterator(encrypted, self._decrypt)

    def update_bound(self, account_id: int, payload: object) -> AccountMetadata:
        if isinstance(payload, dict) and set(payload) == {"flag"}:
            flag = payload["flag"]
            if flag is None:
                flag = ""
            if flag not in FLAG_VALUES:
                raise InvalidAccountPayload
            changes: dict[str, object] = {"flag": flag}
        elif (
            isinstance(payload, dict)
            and set(payload) == {"pinned"}
            and type(payload["pinned"]) is bool
        ):
            changes = {"pinned": payload["pinned"]}
        elif (
            isinstance(payload, dict)
            and set(payload) == {"bound"}
            and type(payload["bound"]) is bool
        ):
            changes = {"bound": payload["bound"]}
        else:
            raise InvalidAccountPayload
        updated = self._repository.update_flags(
            account_id, changes, _as_utc(self._clock())
        )
        if updated is None:
            raise AccountNotFound
        return self._with_verification_code(updated)

    def delete(self, account_id: int) -> None:
        if not self._repository.delete_account(account_id):
            raise AccountNotFound

    def delete_batch(self, payload: object) -> int:
        ids = _validate_delete_payload(payload)
        try:
            deleted = self._repository.delete_accounts(ids)
        except AccountNotFound:
            raise
        if not deleted:
            raise AccountNotFound
        return len(ids)

    def _decrypt(self, credentials: EncryptedCredentials) -> RevealedCredentials:
        return RevealedCredentials(
            email=credentials.email,
            password=self._cipher.decrypt(credentials.password_ciphertext),
            client_id=credentials.client_id,
            refresh_token=self._cipher.decrypt(credentials.refresh_token_ciphertext),
            client_secret=(
                self._cipher.decrypt(secret_ciphertext)
                if (secret_ciphertext := getattr(
                    credentials, "client_secret_ciphertext", None
                ))
                else None
            ),
            recovery_email=getattr(credentials, "recovery_email", None),
            bound_flag=getattr(credentials, "bound_flag", "") or "",
            pinned_at=getattr(credentials, "pinned_at", None),
        )


blueprint = Blueprint("accounts", __name__)


def _service() -> AccountsService:
    return current_app.extensions["accounts_service"]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _metadata_from_row(row: Sequence[object]) -> AccountMetadata:
    account_id, email, refreshed, bound, bound_at, token_valid = row[:6]
    return AccountMetadata(
        id=account_id,
        email=email,
        last_refresh_time=None if refreshed is None else _as_utc(refreshed),
        bound=bound,
        bound_at=None if bound_at is None else _as_utc(bound_at),
        token_valid=token_valid,
        verification_code_ciphertext=row[6] if len(row) > 6 else None,
        verification_code_received_at=(
            _as_utc(row[7]) if len(row) > 7 and row[7] is not None else None
        ),
        verification_code_sender=row[8] if len(row) > 8 else None,
        bound_flag=(row[9] if len(row) > 9 and row[9] else
                    ("red" if bound else "")),
        pinned_at=(
            _as_utc(row[10]) if len(row) > 10 and row[10] is not None
            else None
        ),
    )


def _parse_pinned_at(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return _as_utc(parsed)


def _serialize_timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat().replace("+00:00", "Z")


def _serialize_metadata(account: AccountMetadata) -> dict[str, object]:
    return {
        "id": account.id,
        "email": account.email,
        "lastRefreshTime": _serialize_timestamp(account.last_refresh_time),
        "bound": account.bound,
        "flag": getattr(account, "bound_flag", "") or
                ("red" if account.bound else ""),
        "boundAt": _serialize_timestamp(account.bound_at),
        "tokenValid": account.token_valid,
        "verificationCode": getattr(account, "verification_code", None),
        "verificationCodeReceivedAt": _serialize_timestamp(
            getattr(account, "verification_code_received_at", None)
        ),
        "verificationCodeSender": getattr(
            account, "verification_code_sender", None
        ),
        "pinned": getattr(account, "pinned_at", None) is not None,
        "pinnedAt": _serialize_timestamp(
            getattr(account, "pinned_at", None)
        ),
    }


def _validate_import_payload(payload: object, limit: int) -> list[dict[str, str]]:
    if not isinstance(payload, dict) or set(payload) != {"accounts"}:
        raise InvalidAccountPayload
    accounts = payload["accounts"]
    if not isinstance(accounts, list) or not accounts:
        raise InvalidAccountPayload
    if len(accounts) > limit:
        raise InvalidAccountPayload(too_large=True)

    limits = {
        "email": 320,
        "password": 1024,
        "clientId": 256,
        "refreshToken": 8192,
        "clientSecret": 512,
        "recoveryEmail": 320,
    }
    for account in accounts:
        if not isinstance(account, dict) or not (
            _IMPORT_FIELDS <= set(account)
            <= _IMPORT_FIELDS | _OPTIONAL_IMPORT_FIELDS
        ):
            raise InvalidAccountPayload
        for field, maximum in limits.items():
            if field not in account:
                continue
            value = account[field]
            if not isinstance(value, str) or len(value) > maximum:
                raise InvalidAccountPayload
        if "flag" in account and account["flag"] not in FLAG_VALUES:
            raise InvalidAccountPayload
        if "bound" in account and type(account["bound"]) is not bool:
            raise InvalidAccountPayload
        if "pinned" in account and type(account["pinned"]) is not bool:
            raise InvalidAccountPayload
        if "pinnedAt" in account and (
            not isinstance(account["pinnedAt"], str)
            or len(account["pinnedAt"]) > 64
            or _parse_pinned_at(account["pinnedAt"]) is None
        ):
            raise InvalidAccountPayload
        if "pinnedAt" in account and "pinned" not in account:
            account["pinned"] = True
        if "flag" not in account and account.get("bound"):
            account["flag"] = "red"
        elif "flag" not in account and "bound" in account:
            account["flag"] = ""
        if not account["email"].strip():
            raise InvalidAccountPayload
        if bool(account["clientId"].strip()) != bool(
            account["refreshToken"].strip()
        ):
            raise InvalidAccountPayload
        if not account["clientId"].strip() and not account["password"]:
            raise InvalidAccountPayload
    return accounts


def _validate_delete_payload(payload: object) -> list[int]:
    if not isinstance(payload, dict) or set(payload) != {"ids"}:
        raise InvalidAccountPayload
    ids = payload["ids"]
    if not isinstance(ids, list) or not ids:
        raise InvalidAccountPayload
    if len(ids) > BATCH_DELETE_LIMIT:
        raise InvalidAccountPayload(too_large=True)
    if any(type(account_id) is not int or account_id <= 0 for account_id in ids):
        raise InvalidAccountPayload
    if len(ids) != len(set(ids)):
        raise InvalidAccountPayload
    return ids


def _invalid_payload_response(error: InvalidAccountPayload):
    status = 413 if error.too_large else 400
    return jsonify(
        error="request too large" if error.too_large else "invalid request"
    ), status


def _not_found_response():
    return jsonify(error="not found"), 404


@blueprint.get("/api/accounts")
def list_accounts():
    return jsonify(
        [_serialize_metadata(account) for account in _service().list_accounts()]
    )


@blueprint.post("/api/accounts/import")
def import_accounts():
    try:
        imported = _service().import_accounts(
            request.get_json(silent=True), current_app.config["IMPORT_LIMIT"]
        )
    except InvalidAccountPayload as error:
        return _invalid_payload_response(error)
    return jsonify(imported=imported)


@blueprint.post("/api/accounts/<int:account_id>/reveal")
def reveal_account(account_id: int):
    try:
        credentials = _service().reveal(account_id)
    except AccountNotFound:
        return _not_found_response()
    payload = {
        "email": credentials.email,
        "password": credentials.password,
        "clientId": credentials.client_id,
        "refreshToken": credentials.refresh_token,
    }
    if credentials.client_secret:
        payload["clientSecret"] = credentials.client_secret
    if credentials.recovery_email:
        payload["recoveryEmail"] = credentials.recovery_email
    response = jsonify(payload)
    response.headers["Cache-Control"] = "no-store"
    return response


@blueprint.post("/api/accounts/export")
def export_accounts():
    try:
        credentials = _service().export(current_app.config["EXPORT_LIMIT"])
    except ExportLimitError:
        return jsonify(error="request too large"), 413

    def generate_lines():
        try:
            # Start the WSGI response without forcing the first credential read.
            yield ""
            for record in credentials:
                record_payload = {
                    "email": record.email,
                    "password": record.password,
                    "clientId": record.client_id,
                    "refreshToken": record.refresh_token,
                }
                if record.client_secret:
                    record_payload["clientSecret"] = record.client_secret
                if record.recovery_email:
                    record_payload["recoveryEmail"] = record.recovery_email
                if getattr(record, "bound_flag", ""):
                    record_payload["flag"] = record.bound_flag
                if getattr(record, "pinned_at", None) is not None:
                    record_payload["pinned"] = True
                    record_payload["pinnedAt"] = _serialize_timestamp(
                        record.pinned_at
                    )
                yield json.dumps(record_payload, ensure_ascii=False) + "\n"
        finally:
            credentials.close()

    response = Response(
        stream_with_context(generate_lines()),
        content_type="application/x-ndjson; charset=utf-8",
    )
    response.call_on_close(credentials.close)
    response.headers["Content-Disposition"] = "attachment; filename=accounts.jsonl"
    response.headers["Cache-Control"] = "no-store"
    return response


@blueprint.patch("/api/accounts/<int:account_id>")
def update_account(account_id: int):
    try:
        updated = _service().update_bound(account_id, request.get_json(silent=True))
    except InvalidAccountPayload as error:
        return _invalid_payload_response(error)
    except AccountNotFound:
        return _not_found_response()
    return jsonify(_serialize_metadata(updated))


@blueprint.delete("/api/accounts/<int:account_id>")
def delete_account(account_id: int):
    try:
        _service().delete(account_id)
    except AccountNotFound:
        return _not_found_response()
    return jsonify(deleted=True)


@blueprint.post("/api/accounts/delete-batch")
def delete_accounts():
    try:
        deleted = _service().delete_batch(request.get_json(silent=True))
    except InvalidAccountPayload as error:
        return _invalid_payload_response(error)
    except AccountNotFound:
        return _not_found_response()
    return jsonify(deleted=deleted)


def init_app(app: Flask) -> None:
    repository = app.config.get("ACCOUNT_REPOSITORY")
    if repository is None:
        repository = PostgresAccountRepository()
    cipher = app.config.get("CREDENTIAL_CIPHER")
    if cipher is None:
        cipher = CredentialCipher(app.config["CREDENTIALS_ENCRYPTION_KEY"])
    clock = app.config.get("ACCOUNTS_CLOCK", lambda: datetime.now(UTC))
    app.extensions["accounts_service"] = AccountsService(repository, cipher, clock)
    app.register_blueprint(blueprint)
