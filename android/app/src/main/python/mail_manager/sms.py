"""API短信接码 module, independent from mailbox accounts and 2FA.

独立模块：own table (``sms_entries``), own import/list/refresh routes.
Each entry is 手机号 + API链接 (the link carries a token, so it is
Fernet-encrypted at rest and never returned to the frontend, logged, or
exported). Refreshing fetches the link server-side and extracts the
verification code from the latest SMS.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from flask import Blueprint, Flask, current_app, jsonify, request

from mail_manager import db
from mail_manager.crypto import CredentialCipher
from mail_manager.mail import _extract_contextual_code

blueprint = Blueprint("sms", __name__)

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
_NO_SMS_MARKERS = (
    "暂无短信", "没有短信", "暂无记录", "暂无数据", "暂无消息",
    "未收到短信", "等待短信", "no sms", "no message", "no messages",
    "no record", "no data", "waiting for sms",
)
_CONTENT_FIELDS = ("sms", "content", "message", "text", "body", "msg",
                   "detail", "sms_content", "smsContent")
_CODE_FIELDS = ("otp", "verification_code", "verificationCode",
                "verify_code", "verifyCode", "captcha", "code")
_TIME_FIELDS = ("received_at", "receivedAt", "receive_time", "time",
                "date", "created_at", "createdAt", "timestamp", "datetime",
                "send_time", "sendTime")
_LIST_FIELDS = ("data", "records", "messages", "list", "result", "items",
                "rows", "sms_list", "smsList")


def normalize_phone(raw: str) -> str:
    phone = re.sub(r"[\s\-()]+", "", str(raw or "").strip())
    digits = phone[1:] if phone.startswith("+") else phone
    if not digits.isdigit() or not 5 <= len(digits) <= 15:
        raise ValueError("手机号格式不正确")
    return phone


def parse_import_text(text: str) -> tuple[list[dict], list[dict]]:
    """Parse 手机号----API链接 lines. Errors never echo line content."""
    entries: list[dict] = []
    errors: list[dict] = []
    for line_number, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            match = _URL_RE.search(line)
            if not match:
                raise ValueError("找不到 API 链接")
            url = match.group(0).rstrip("，。；;,")
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("API 链接不正确")
            rest = (line[:match.start()] + " " + line[match.end():])
            rest = rest.strip(" \t|,;，；-")
            # Phone is the first phone-looking token outside the URL.
            phone = None
            for token in re.split(r"[\t|,;，；]+|----", rest):
                token = token.strip()
                if not token:
                    continue
                try:
                    phone = normalize_phone(token)
                    break
                except ValueError:
                    continue
            if phone is None:
                raise ValueError("找不到手机号")
            entries.append({"phone": phone, "url": url})
        except ValueError as error:
            errors.append({"line": line_number, "error": str(error)})
    return entries, errors


def _extract_code(content: str) -> str:
    code = _extract_contextual_code(content)
    if code:
        return code
    # SMS fallback: a standalone 4-8 digit group (prefer 6) that is not
    # part of a longer number; skip bare years when alternatives exist.
    candidates = re.findall(r"(?<!\d)(\d{4,8})(?!\d)", content)
    candidates = [c for c in candidates
                  if not (len(c) == 4 and c[:2] in ("19", "20"))]
    for candidate in candidates:
        if len(candidate) == 6:
            return candidate
    return candidates[0] if candidates else ""


def _is_no_sms(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _NO_SMS_MARKERS)


def _clean_message(text: str) -> str:
    # Never surface a URL (may carry a token) in an error/preview.
    return _URL_RE.sub("[链接]", str(text or "")).strip()[:500]


def _entry_from_mapping(item: dict) -> dict | None:
    content = ""
    for field in _CONTENT_FIELDS:
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            # A bare status message is not SMS content.
            if field == "msg" and _is_no_sms(value):
                continue
            content = value.strip()
            break
    code = ""
    for field in _CODE_FIELDS:
        value = item.get(field)
        if value is None:
            continue
        candidate = str(value).strip()
        # Status codes (200/0/1) are not verification codes; an explicit
        # code field is only trusted at verification-code length, and a
        # bare "code" field only when SMS content accompanies it.
        if not re.fullmatch(r"[A-Za-z0-9]{4,8}", candidate):
            continue
        if field == "code" and not content:
            continue
        code = candidate
        break
    if content and not code:
        code = _extract_code(content)
    received = ""
    for field in _TIME_FIELDS:
        value = item.get(field)
        if value not in (None, ""):
            received = str(value)[:40]
            break
    if not content and not code:
        return None
    return {"code": code, "content": _clean_message(content),
            "receivedAt": received, "empty": False, "error": ""}


def _collect_mappings(node, out: list[dict]) -> None:
    if isinstance(node, dict):
        out.append(node)
        for field in _LIST_FIELDS:
            if field in node:
                _collect_mappings(node[field], out)
    elif isinstance(node, list):
        for item in node:
            _collect_mappings(item, out)


def parse_sms_response(text: str) -> dict:
    """Parse an API response body into code/content/receivedAt.

    Handles JSON object/array shapes and plain text; 暂无短信类返回 is
    reported as empty (not an error, no digits extracted from it).
    """
    body = str(text or "").strip()
    empty = {"code": "", "content": "", "receivedAt": "",
             "empty": True, "error": ""}
    if not body:
        return empty
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        data = None
    if data is None:
        if _is_no_sms(body):
            return empty
        return {"code": _extract_code(body),
                "content": _clean_message(body), "receivedAt": "",
                "empty": False, "error": ""}
    if isinstance(data, str):
        return parse_sms_response(data)
    if isinstance(data, (int, float)):
        return {"code": "", "content": "", "receivedAt": "",
                "empty": False, "error": "接口返回异常"}
    # Explicit failure envelope.
    if isinstance(data, dict):
        success = data.get("success")
        status = data.get("code")
        message = str(data.get("msg") or data.get("message")
                      or data.get("error") or "")
        if success is False or (
            isinstance(status, int) and status not in (0, 1, 200)
            and not any(f in data for f in _CONTENT_FIELDS if f != "msg")
        ):
            if _is_no_sms(message):
                return empty
            return {"code": "", "content": "", "receivedAt": "",
                    "empty": False,
                    "error": _clean_message(message) or "接口返回异常"}
    mappings: list[dict] = []
    _collect_mappings(data, mappings)
    candidates = []
    for item in mappings:
        entry = _entry_from_mapping(item)
        if entry:
            candidates.append(entry)
    if not candidates:
        if _is_no_sms(body):
            return empty
        return empty
    # Prefer the newest by received time when times are comparable;
    # otherwise the first (record APIs list newest first).
    timed = [c for c in candidates if c["receivedAt"]]
    if len(timed) == len(candidates) and len(candidates) > 1:
        return max(candidates, key=lambda c: c["receivedAt"])
    return candidates[0]


def fetch_sms(url: str) -> dict:
    """GET the entry's API link and parse it. Errors carry no token."""
    try:
        response = requests.get(
            url,
            timeout=10,
            headers={"User-Agent": "X-Mailbox-SMS"},
        )
    except requests.Timeout:
        return {"code": "", "content": "", "receivedAt": "",
                "empty": False, "error": "请求超时，请稍后刷新"}
    except requests.RequestException:
        return {"code": "", "content": "", "receivedAt": "",
                "empty": False, "error": "无法连接接码接口，请检查链接"}
    if response.status_code != 200:
        return {"code": "", "content": "", "receivedAt": "",
                "empty": False,
                "error": f"接码接口返回 HTTP {response.status_code}，链接可能已失效"}
    return parse_sms_response(response.text[:262144])


def _cipher() -> CredentialCipher:
    return CredentialCipher(current_app.config["CREDENTIALS_ENCRYPTION_KEY"])


def _connect():
    return db.connect_database(current_app.config["DATABASE_URL"])


def _public(row) -> dict:
    (entry_id, phone, code, content, received, error, checked) = row
    return {
        "id": entry_id,
        "phone": phone,
        "code": code or "",
        "content": content or "",
        "receivedAt": received or "",
        "error": error or "",
        "checkedAt": checked.isoformat() if hasattr(checked, "isoformat")
        else (str(checked) if checked else ""),
    }


_SELECT = (
    "SELECT id, phone, last_code, last_content, last_received_at,"
    " last_error, last_checked_at FROM sms_entries"
)


@blueprint.get("/api/sms")
def list_sms():
    connection = _connect()
    try:
        with db.transaction(connection):
            rows = connection.execute(
                _SELECT + " ORDER BY phone_normalized").fetchall()
    finally:
        connection.close()
    return jsonify({"entries": [_public(row) for row in rows]})


@blueprint.post("/api/sms/import")
def import_sms():
    payload = request.get_json(silent=True) or {}
    entries, errors = parse_import_text(str(payload.get("text") or ""))
    if not entries:
        return jsonify(
            error="没有可导入的接码条目，格式：手机号----API链接",
            errors=errors,
        ), 400
    cipher = _cipher()
    connection = _connect()
    try:
        with db.transaction(connection):
            for entry in entries:
                connection.execute(
                    """
                    INSERT INTO sms_entries
                        (phone, phone_normalized, api_url_ciphertext)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (phone_normalized) DO UPDATE SET
                        phone = EXCLUDED.phone,
                        api_url_ciphertext = EXCLUDED.api_url_ciphertext,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (entry["phone"], entry["phone"].lstrip("+"),
                     cipher.encrypt(entry["url"])),
                )
    finally:
        connection.close()
    return jsonify({"imported": len(entries), "errors": errors})


def _refresh_one(entry_id: int, database_url=None, cipher_key=None):
    # Config is captured by the caller: refresh-all runs in threads
    # without a Flask app context.
    if database_url is None:
        database_url = current_app.config["DATABASE_URL"]
        cipher_key = current_app.config["CREDENTIALS_ENCRYPTION_KEY"]
    connection = db.connect_database(database_url)
    try:
        with db.transaction(connection):
            row = connection.execute(
                "SELECT api_url_ciphertext FROM sms_entries WHERE id = %s",
                (entry_id,),
            ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    try:
        url = CredentialCipher(cipher_key).decrypt(row[0])
    except Exception:
        result = {"code": "", "content": "", "receivedAt": "",
                  "empty": False, "error": "链接解密失败，请重新导入"}
    else:
        result = fetch_sms(url)
    connection = db.connect_database(database_url)
    try:
        with db.transaction(connection):
            if result["error"]:
                connection.execute(
                    "UPDATE sms_entries SET last_error = %s,"
                    " last_checked_at = CURRENT_TIMESTAMP WHERE id = %s",
                    (result["error"], entry_id),
                )
            elif result["empty"]:
                connection.execute(
                    "UPDATE sms_entries SET last_code = '',"
                    " last_content = '', last_error = '',"
                    " last_checked_at = CURRENT_TIMESTAMP WHERE id = %s",
                    (entry_id,),
                )
            else:
                connection.execute(
                    "UPDATE sms_entries SET last_code = %s,"
                    " last_content = %s, last_received_at = %s,"
                    " last_error = '',"
                    " last_checked_at = CURRENT_TIMESTAMP WHERE id = %s",
                    (result["code"], result["content"],
                     result["receivedAt"], entry_id),
                )
            row = connection.execute(
                _SELECT + " WHERE id = %s", (entry_id,)).fetchone()
    finally:
        connection.close()
    return _public(row) if row else None


@blueprint.post("/api/sms/<int:entry_id>/refresh")
def refresh_sms(entry_id: int):
    entry = _refresh_one(entry_id)
    if entry is None:
        return jsonify(error="接码条目不存在"), 404
    return jsonify(entry)


@blueprint.post("/api/sms/refresh-all")
def refresh_all_sms():
    payload = request.get_json(silent=True) or {}
    ids = payload.get("ids")
    connection = _connect()
    try:
        with db.transaction(connection):
            rows = connection.execute(
                "SELECT id FROM sms_entries ORDER BY phone_normalized"
            ).fetchall()
    finally:
        connection.close()
    all_ids = [row[0] for row in rows]
    if isinstance(ids, list) and ids:
        wanted = {int(i) for i in ids if str(i).isdigit()}
        all_ids = [i for i in all_ids if i in wanted]
    database_url = current_app.config["DATABASE_URL"]
    cipher_key = current_app.config["CREDENTIALS_ENCRYPTION_KEY"]
    with ThreadPoolExecutor(max_workers=5) as pool:
        entries = [e for e in pool.map(
            lambda i: _refresh_one(i, database_url, cipher_key), all_ids)
            if e]
    return jsonify({
        "entries": entries,
        "refreshed": len(entries),
        "withCode": sum(1 for e in entries if e["code"]),
        "failed": sum(1 for e in entries if e["error"]),
    })


@blueprint.delete("/api/sms/<int:entry_id>")
def delete_sms(entry_id: int):
    connection = _connect()
    try:
        with db.transaction(connection):
            row = connection.execute(
                "DELETE FROM sms_entries WHERE id = %s RETURNING id",
                (entry_id,),
            ).fetchone()
    finally:
        connection.close()
    if row is None:
        return jsonify(error="接码条目不存在"), 404
    return jsonify({"deleted": True})


@blueprint.post("/api/sms/delete-batch")
def delete_sms_batch():
    payload = request.get_json(silent=True) or {}
    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        return jsonify(error="没有选择接码条目"), 400
    clean = [int(i) for i in ids if str(i).isdigit()]
    connection = _connect()
    try:
        with db.transaction(connection):
            rows = connection.execute(
                "DELETE FROM sms_entries WHERE id = ANY(%s) RETURNING id",
                (clean,),
            ).fetchall()
    finally:
        connection.close()
    return jsonify({"deleted": len(rows)})


def init_app(app: Flask) -> None:
    app.register_blueprint(blueprint)
