"""Google OAuth authorization for Gmail accounts.

The user supplies their own Google Cloud OAuth client (Web application,
redirect URI <PUBLIC_ORIGIN>/google-oauth/callback). Client id/secret are
stored encrypted in app_settings. Per account, the user opens the Google
consent page, signs in, and the callback exchanges the code for a refresh
token that is stored on the account for Gmail API access.
"""
import secrets
import threading
import time
from urllib.parse import urlencode

import requests
from flask import Blueprint, Response, current_app, jsonify, request

from mail_manager import db
from mail_manager.crypto import CredentialCipher

blueprint = Blueprint("google_oauth", __name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
_STATE_TTL_SECONDS = 600
_states = {}
_states_lock = threading.Lock()


def _cipher():
    return CredentialCipher(current_app.config["CREDENTIALS_ENCRYPTION_KEY"])


def _connection():
    return db.connect_database(current_app.config["DATABASE_URL"])


def _load_client():
    connection = _connection()
    try:
        with db.transaction(connection):
            rows = connection.execute(
                "SELECT key, value_ciphertext FROM app_settings "
                "WHERE key IN ('google_client_id', 'google_client_secret')"
            ).fetchall()
    finally:
        connection.close()
    values = {row[0]: _cipher().decrypt(row[1]) for row in rows}
    client_id = values.get("google_client_id", "")
    client_secret = values.get("google_client_secret", "")
    return client_id, client_secret


def _save_client(client_id, client_secret):
    cipher = _cipher()
    connection = _connection()
    try:
        with db.transaction(connection):
            for key, value in (
                ("google_client_id", client_id),
                ("google_client_secret", client_secret),
            ):
                connection.execute(
                    """
                    INSERT INTO app_settings (key, value_ciphertext)
                    VALUES (%s, %s)
                    ON CONFLICT (key) DO UPDATE
                    SET value_ciphertext = EXCLUDED.value_ciphertext
                    """,
                    (key, cipher.encrypt(value)),
                )
    finally:
        connection.close()


def _redirect_uri():
    return current_app.config["PUBLIC_ORIGIN"].rstrip("/") + "/google-oauth/callback"


@blueprint.get("/api/google-oauth/settings")
def get_settings():
    client_id, client_secret = _load_client()
    return jsonify(
        configured=bool(client_id and client_secret),
        clientId=client_id,
        redirectUri=_redirect_uri(),
    )


@blueprint.post("/api/google-oauth/settings")
def save_settings():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="invalid request"), 400
    client_id = str(payload.get("clientId") or "").strip()
    client_secret = str(payload.get("clientSecret") or "").strip()
    if not client_id.endswith(".apps.googleusercontent.com") or not client_secret:
        return jsonify(error="Client ID 或 Secret 不正确"), 400
    _save_client(client_id, client_secret)
    return jsonify(configured=True, clientId=client_id, redirectUri=_redirect_uri())


@blueprint.post("/api/accounts/<int:account_id>/google-auth-url")
def google_auth_url(account_id):
    client_id, client_secret = _load_client()
    if not client_id or not client_secret:
        return jsonify(error="请先填写谷歌授权设置（Client ID/Secret）"), 400
    connection = _connection()
    try:
        with db.transaction(connection):
            row = connection.execute(
                "SELECT email FROM accounts WHERE id = %s", (account_id,)
            ).fetchone()
    finally:
        connection.close()
    if row is None:
        return jsonify(error="not found"), 404
    state = secrets.token_urlsafe(24)
    with _states_lock:
        now = time.monotonic()
        for key in [k for k, (_, exp) in _states.items() if exp <= now]:
            del _states[key]
        _states[state] = (account_id, now + _STATE_TTL_SECONDS)
    params = {
        "client_id": client_id,
        "redirect_uri": _redirect_uri(),
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "login_hint": row[0],
        "state": state,
    }
    return jsonify(url=f"{AUTH_URL}?{urlencode(params)}")


@blueprint.get("/google-oauth/callback")
def google_oauth_callback():
    code = request.args.get("code", "")
    state = request.args.get("state", "")
    with _states_lock:
        entry = _states.pop(state, None)
    if entry is None or entry[1] <= time.monotonic() or not code:
        return _result_page("授权失败：链接已过期，请回程序重新点“授权”。", 400)
    account_id = entry[0]
    client_id, client_secret = _load_client()
    try:
        response = requests.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": _redirect_uri(),
                "grant_type": "authorization_code",
            },
            timeout=(5, 20),
        )
        payload = response.json()
    except (requests.RequestException, ValueError):
        return _result_page("授权失败：无法连接谷歌令牌服务，请重试。", 502)
    refresh_token = payload.get("refresh_token") if isinstance(payload, dict) else None
    if response.status_code != 200 or not refresh_token:
        return _result_page(
            "授权失败：谷歌没有返回刷新令牌，请重新授权并同意全部权限。", 400
        )
    cipher = _cipher()
    connection = _connection()
    try:
        with db.transaction(connection):
            connection.execute(
                """
                UPDATE accounts
                SET client_id = %s,
                    client_secret_ciphertext = %s,
                    refresh_token_ciphertext = %s,
                    token_valid = TRUE,
                    refresh_lease_token = NULL,
                    refresh_lease_expires_at = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (
                    client_id,
                    cipher.encrypt(client_secret),
                    cipher.encrypt(refresh_token),
                    account_id,
                ),
            )
    finally:
        connection.close()
    return _result_page("授权成功！回到 X邮箱页面，点邮箱地址即可查邮件。")


def _result_page(message, status=200):
    html = (
        "<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\">"
        "<title>谷歌授权</title>"
        "<body style=\"font-family:sans-serif;padding:40px;text-align:center\">"
        f"<h2>{message}</h2><p><a href=\"/\">返回 X邮箱</a></p></body></html>"
    )
    return Response(html, status=status, mimetype="text/html")


def init_app(app):
    app.register_blueprint(blueprint)
