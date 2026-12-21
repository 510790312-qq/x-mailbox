"""Persist non-sensitive UI preferences (theme, glass, update toggle).

Stored server-side in app_settings so the frontend never needs
localStorage, which stays banned for credential safety.
"""

import json
import re

from flask import Blueprint, Flask, current_app, jsonify, request

from mail_manager import db
from mail_manager.crypto import CredentialCipher

blueprint = Blueprint("ui_settings", __name__)

_KEY = "ui_settings"
_ALLOWED = {
    "mode": ("light", "dark"),
    "glass": ("liquid", "frosted"),
}
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _cipher() -> CredentialCipher:
    return CredentialCipher(current_app.config["CREDENTIALS_ENCRYPTION_KEY"])


def _load() -> dict:
    connection = db.connect_database(current_app.config["DATABASE_URL"])
    try:
        with db.transaction(connection):
            rows = connection.execute(
                "SELECT value_ciphertext FROM app_settings WHERE key = %s",
                (_KEY,),
            ).fetchall()
    finally:
        connection.close()
    if not rows:
        return {}
    try:
        return json.loads(_cipher().decrypt(rows[0][0]))
    except Exception:
        return {}


def _save(settings: dict) -> None:
    ciphertext = _cipher().encrypt(json.dumps(settings))
    connection = db.connect_database(current_app.config["DATABASE_URL"])
    try:
        with db.transaction(connection):
            connection.execute(
                """
                INSERT INTO app_settings (key, value_ciphertext)
                VALUES (%s, %s)
                ON CONFLICT (key) DO UPDATE
                SET value_ciphertext = EXCLUDED.value_ciphertext
                """,
                (_KEY, ciphertext),
            )
    finally:
        connection.close()


def validate(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("设置格式不正确")
    settings = {}
    for key, allowed in _ALLOWED.items():
        if key in payload:
            if payload[key] not in allowed:
                raise ValueError("设置值不正确")
            settings[key] = payload[key]
    if "themeColor" in payload:
        if not isinstance(payload["themeColor"], str) or not _COLOR.match(
            payload["themeColor"]
        ):
            raise ValueError("主题颜色不正确")
        settings["themeColor"] = payload["themeColor"]
    if "themeName" in payload:
        settings["themeName"] = str(payload["themeName"])[:20]
    if "navOpacity" in payload:
        value = payload["navOpacity"]
        if not isinstance(value, (int, float)) or not 30 <= value <= 100:
            raise ValueError("透明度不正确")
        settings["navOpacity"] = int(value)
    if "dismissedUpdate" in payload:
        settings["dismissedUpdate"] = str(payload["dismissedUpdate"])[:40]
    if "autoUpdate" in payload:
        settings["autoUpdate"] = bool(payload["autoUpdate"])
    return settings


@blueprint.get("/api/ui-settings")
def get_ui_settings():
    return jsonify(_load())


@blueprint.post("/api/ui-settings")
def save_ui_settings():
    try:
        settings = validate(request.get_json(silent=True))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    merged = {**_load(), **settings}
    _save(merged)
    return jsonify(merged)


def init_app(app: Flask) -> None:
    app.register_blueprint(blueprint)
