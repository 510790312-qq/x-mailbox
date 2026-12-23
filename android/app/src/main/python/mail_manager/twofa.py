"""2FA (TOTP) module, fully separate from mailbox accounts.

独立模块：own table (``twofa_entries``), own import/list/delete routes.
Importing a 2FA entry never creates a mailbox account and vice versa;
the account name is free text (not required to be an email address).
Secrets are Fernet-encrypted at rest (same mechanism as credentials) and
are never returned to the frontend, logged, or exported -- the list API
only returns the current dynamic code and its remaining seconds.
"""

import base64
import hashlib
import hmac
import re
import struct
import time
from urllib.parse import parse_qs, unquote, urlparse

from flask import Blueprint, Flask, current_app, jsonify, request

from mail_manager import db
from mail_manager.crypto import CredentialCipher

blueprint = Blueprint("twofa", __name__)

_ALGORITHMS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256,
               "SHA512": hashlib.sha512}
_SECRET_RE = re.compile(r"^[A-Z2-7]+={0,6}$")
_HEADER_WORDS = {
    "account": ("账号", "帐号", "账户", "邮箱", "用户名", "名称", "备注",
                "account", "email", "user", "name", "label"),
    "secret": ("2fa密钥", "密钥", "秘钥", "secret", "totp", "2fa"),
}


def normalize_secret(secret: str) -> str:
    """Canonical Base32: strip spaces/hyphens, uppercase, validate."""
    cleaned = re.sub(r"[\s\-]+", "", str(secret or "")).upper().rstrip("=")
    if len(cleaned) < 12 or not _SECRET_RE.match(cleaned):
        raise ValueError("密钥不是有效的 Base32")
    padded = cleaned + "=" * (-len(cleaned) % 8)
    try:
        decoded = base64.b32decode(padded)
    except Exception:
        raise ValueError("密钥不是有效的 Base32") from None
    if len(decoded) < 5:
        raise ValueError("密钥太短")
    return cleaned


def _secret_bytes(normalized: str) -> bytes:
    return base64.b32decode(normalized + "=" * (-len(normalized) % 8))


def totp_code(secret: str, at_time: float | None = None, digits: int = 6,
              period: int = 30, algorithm: str = "SHA1") -> str:
    """RFC 6238 TOTP. ``secret`` may be raw or normalized Base32."""
    counter = int((time.time() if at_time is None else at_time) // period)
    digest = hmac.new(
        _secret_bytes(normalize_secret(secret)),
        struct.pack(">Q", counter),
        _ALGORITHMS[algorithm.upper()],
    ).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def _looks_like_secret(field: str) -> bool:
    try:
        normalize_secret(field)
        return True
    except ValueError:
        return False


def _split_line(line: str) -> list[str]:
    if "\t" in line:
        fields = line.split("\t")
    elif "----" in line:
        fields = line.split("----")
    elif "|" in line:
        fields = line.split("|")
    elif ";" in line:
        fields = line.split(";")
    elif "," in line:
        fields = line.split(",")
    else:
        fields = line.split()
    return [f.strip().strip('"').strip() for f in fields if f.strip()]


def _parse_otpauth(line: str) -> dict:
    parsed = urlparse(line)
    if parsed.netloc.lower() != "totp":
        raise ValueError("只支持 otpauth://totp 链接")
    label = unquote(parsed.path.lstrip("/"))
    params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    issuer = params.get("issuer", "").strip()
    account = label
    if ":" in label:
        label_issuer, account = label.split(":", 1)
        issuer = issuer or label_issuer.strip()
        account = account.strip()
    if not account:
        account = issuer
    if not account:
        raise ValueError("otpauth 链接缺少账号")
    algorithm = params.get("algorithm", "SHA1").upper()
    if algorithm not in _ALGORITHMS:
        raise ValueError("不支持的算法")
    try:
        digits = int(params.get("digits", "6"))
        period = int(params.get("period", "30"))
    except ValueError:
        raise ValueError("digits/period 不正确") from None
    if not 4 <= digits <= 10 or not 5 <= period <= 300:
        raise ValueError("digits/period 超出范围")
    return {
        "account": account,
        "issuer": issuer,
        "secret": normalize_secret(params.get("secret", "")),
        "digits": digits,
        "period": period,
        "algorithm": algorithm,
    }


def parse_import_text(text: str) -> tuple[list[dict], list[dict]]:
    """Parse pasted 2FA lines. Returns (entries, errors).

    Errors carry only the line number and a generic reason -- never the
    line content, which contains the secret.
    """
    entries: list[dict] = []
    errors: list[dict] = []
    header: dict[str, int] | None = None
    for line_number, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            if line.lower().startswith("otpauth://"):
                entries.append(_parse_otpauth(line))
                continue
            fields = _split_line(line)
            lowered = [f.lower().replace(" ", "") for f in fields]
            if header is None and any(
                word in lowered for word in _HEADER_WORDS["secret"]
            ) and any(word in lowered for word in _HEADER_WORDS["account"]):
                header = {}
                for index, field in enumerate(lowered):
                    for name, words in _HEADER_WORDS.items():
                        if field in words and name not in header:
                            header[name] = index
                continue
            if header and "account" in header and "secret" in header:
                account = fields[header["account"]]
                secret = fields[header["secret"]]
            elif len(fields) >= 2:
                # Secret is the last Base32-looking field (handles
                # 账号----密钥 and 邮箱----密码----密钥); account is the
                # first field unless the secret came first.
                secret_index = None
                for index in range(len(fields) - 1, -1, -1):
                    if _looks_like_secret(fields[index]):
                        secret_index = index
                        break
                if secret_index is None:
                    raise ValueError("找不到有效的 2FA 密钥")
                secret = fields[secret_index]
                account = fields[0] if secret_index != 0 else fields[1]
            else:
                raise ValueError("格式应为 账号----密钥")
            account = account.strip()
            if not account:
                raise ValueError("账号为空")
            entries.append({
                "account": account,
                "issuer": "",
                "secret": normalize_secret(secret),
                "digits": 6,
                "period": 30,
                "algorithm": "SHA1",
            })
        except ValueError as error:
            errors.append({"line": line_number, "error": str(error)})
    return entries, errors


def _cipher() -> CredentialCipher:
    return CredentialCipher(current_app.config["CREDENTIALS_ENCRYPTION_KEY"])


def _connect():
    return db.connect_database(current_app.config["DATABASE_URL"])


@blueprint.get("/api/twofa")
def list_twofa():
    connection = _connect()
    try:
        with db.transaction(connection):
            rows = connection.execute(
                "SELECT id, account, issuer, secret_ciphertext, digits,"
                " period, algorithm FROM twofa_entries"
                " ORDER BY account_normalized"
            ).fetchall()
    finally:
        connection.close()
    now = time.time()
    cipher = _cipher()
    entries = []
    for row in rows:
        entry_id, account, issuer, ciphertext, digits, period, algorithm = row
        try:
            code = totp_code(cipher.decrypt(ciphertext), now,
                             int(digits), int(period), algorithm)
        except Exception:
            code = ""
        entries.append({
            "id": entry_id,
            "account": account,
            "issuer": issuer or "",
            "code": code,
            "digits": int(digits),
            "period": int(period),
            "algorithm": algorithm,
            "remaining": int(period) - int(now % int(period)),
        })
    return jsonify({"entries": entries, "serverTime": now})


@blueprint.post("/api/twofa/import")
def import_twofa():
    payload = request.get_json(silent=True) or {}
    entries, errors = parse_import_text(str(payload.get("text") or ""))
    if not entries:
        return jsonify(
            error="没有可导入的 2FA 条目，格式：账号----密钥",
            errors=errors,
        ), 400
    cipher = _cipher()
    connection = _connect()
    try:
        with db.transaction(connection):
            for entry in entries:
                connection.execute(
                    """
                    INSERT INTO twofa_entries
                        (account, account_normalized, issuer,
                         secret_ciphertext, digits, period, algorithm)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (account_normalized) DO UPDATE SET
                        account = EXCLUDED.account,
                        issuer = EXCLUDED.issuer,
                        secret_ciphertext = EXCLUDED.secret_ciphertext,
                        digits = EXCLUDED.digits,
                        period = EXCLUDED.period,
                        algorithm = EXCLUDED.algorithm,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        entry["account"],
                        entry["account"].strip().lower(),
                        entry["issuer"],
                        cipher.encrypt(entry["secret"]),
                        entry["digits"],
                        entry["period"],
                        entry["algorithm"],
                    ),
                )
    finally:
        connection.close()
    return jsonify({"imported": len(entries), "errors": errors})


@blueprint.delete("/api/twofa/<int:entry_id>")
def delete_twofa(entry_id: int):
    connection = _connect()
    try:
        with db.transaction(connection):
            row = connection.execute(
                "DELETE FROM twofa_entries WHERE id = %s RETURNING id",
                (entry_id,),
            ).fetchone()
            deleted = row is not None
    finally:
        connection.close()
    if not deleted:
        return jsonify(error="2FA 条目不存在"), 404
    return jsonify({"deleted": True})


def init_app(app: Flask) -> None:
    app.register_blueprint(blueprint)
