"""Check the GitHub repository manifest for a newer X邮箱 release.

The manifest (``version.json`` in the repo root) is the single source of
truth: publishing a new version means bumping it there, and installed
PC/Android copies pick it up on startup or via the 检测更新 button.
"""

import os
import re

import requests
from flask import Blueprint, Flask, current_app, jsonify

DEFAULT_MANIFEST_URL = (
    "https://raw.githubusercontent.com/510790312-qq/x-mailbox/main/version.json"
)

blueprint = Blueprint("update_check", __name__)


class UpdateCheckFailed(Exception):
    pass


def parse_version(version: str) -> tuple:
    """Comparable key for versions like 2026-12-21b or 1.1.0."""
    parts = re.findall(r"\d+|[a-zA-Z]+", str(version or ""))
    return tuple(
        (1, int(part), "") if part.isdigit() else (0, 0, part.lower())
        for part in parts
    )


def is_newer(latest: str, current: str) -> bool:
    if not latest or not current:
        return False
    return parse_version(latest) > parse_version(current)


def fetch_manifest(url: str) -> dict:
    try:
        response = requests.get(
            url,
            timeout=10,
            headers={"User-Agent": "X-Mailbox-UpdateCheck"},
        )
        response.raise_for_status()
        data = response.json()
    except Exception as error:  # network, HTTP, or bad JSON
        raise UpdateCheckFailed(
            "检测更新失败：无法连接 GitHub 仓库，请检查网络后重试"
        ) from error
    if not isinstance(data, dict):
        raise UpdateCheckFailed("检测更新失败：仓库版本清单格式不正确")
    return data


def check_update(platform: str, current_version: str, manifest: dict) -> dict:
    entry = manifest.get(platform) or {}
    latest = str(entry.get("version") or "")
    return {
        "platform": platform,
        "currentVersion": current_version,
        "latestVersion": latest,
        "updateAvailable": is_newer(latest, current_version),
        "downloadUrl": str(entry.get("downloadUrl") or ""),
        "notes": str(entry.get("notes") or ""),
    }


@blueprint.get("/api/check-update")
def check_update_route():
    platform = os.environ.get("XIAOPINGGUO_PLATFORM", "windows")
    if platform not in ("windows", "android"):
        platform = "windows"
    current_version = os.environ.get("XIAOPINGGUO_VERSION", "")
    manifest_url = os.environ.get(
        "XIAOPINGGUO_UPDATE_MANIFEST_URL", DEFAULT_MANIFEST_URL
    )
    fetcher = current_app.config.get("UPDATE_MANIFEST_FETCHER", fetch_manifest)
    try:
        manifest = fetcher(manifest_url)
    except UpdateCheckFailed as error:
        return jsonify(error=str(error)), 502
    return jsonify(check_update(platform, current_version, manifest))


def init_app(app: Flask) -> None:
    app.register_blueprint(blueprint)
