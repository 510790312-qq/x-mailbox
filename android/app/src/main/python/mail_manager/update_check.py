"""Check the GitHub repository manifest for a newer X邮箱 release.

The manifest (``version.json`` in the repo root) is the single source of
truth: publishing a new version means bumping it there, and installed
PC/Android copies pick it up on startup or via the 检测更新 button.
"""

import os
import re
import time

import requests
from flask import Blueprint, Flask, current_app, jsonify

DEFAULT_MANIFEST_URL = (
    "https://raw.githubusercontent.com/510790312-qq/x-mailbox/main/version.json"
)

# No single source is authoritative: raw.githubusercontent.com is slow or
# blocked on some networks (freddy hit "request timed out"), the
# jsDelivr/statically CDN mirrors cache the branch file for hours/days, and
# githack served a days-stale manifest on 2026-12-23 while the GitHub API,
# raw and jsDelivr were current -- first-success on githack hid 1.6.20 from
# a 1.6.19 install ("后台检测不到这个版本"). So every source is queried
# concurrently and the newest manifest wins; one stale or unreachable
# source can neither mask nor block a newer one.
MANIFEST_URLS = (
    "https://api.github.com/repos/510790312-qq/x-mailbox/contents/version.json?ref=main",
    DEFAULT_MANIFEST_URL,
    "https://cdn.jsdelivr.net/gh/510790312-qq/x-mailbox@main/version.json",
    "https://cdn.statically.io/gh/510790312-qq/x-mailbox/main/version.json",
    "https://raw.githack.com/510790312-qq/x-mailbox/main/version.json",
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


def _fetch_one(url: str) -> dict:
    separator = "&" if "?" in url else "?"
    response = requests.get(
        f"{url}{separator}t={int(time.time())}",
        timeout=6,
        headers={
            "User-Agent": "X-Mailbox-UpdateCheck",
            # GitHub API returns the raw file with this Accept header;
            # harmless for the other sources.
            "Accept": "application/vnd.github.raw+json",
            "Cache-Control": "no-cache",
        },
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("manifest is not an object")
    return data


def _manifest_rank(manifest: dict) -> tuple:
    return (
        parse_version(str((manifest.get("android") or {}).get("version") or "")),
        parse_version(str((manifest.get("windows") or {}).get("version") or "")),
    )


def fetch_manifest(url: str | None = None) -> dict:
    # An explicit override (env var / tests) is tried alone. Otherwise all
    # sources are queried concurrently (per-source 6s timeout in _fetch_one,
    # so the whole check stays ~6-8s) and the newest manifest wins. Never
    # first-success: a stale source answering quickly must not hide a newer
    # manifest from another source.
    if url and url != DEFAULT_MANIFEST_URL:
        try:
            return _fetch_one(url)
        except Exception as error:
            raise UpdateCheckFailed(
                "检测更新失败：无法连接更新服务器，请检查网络后重试"
            ) from error
    from concurrent.futures import ThreadPoolExecutor

    best = None
    last_error = None
    with ThreadPoolExecutor(max_workers=len(MANIFEST_URLS)) as pool:
        futures = [pool.submit(_fetch_one, candidate)
                   for candidate in MANIFEST_URLS]
        for future in futures:
            try:
                manifest = future.result()
            except Exception as error:  # network, HTTP, or bad JSON
                last_error = error
                continue
            if best is None or _manifest_rank(manifest) > _manifest_rank(best):
                best = manifest
    if best is not None:
        return best
    raise UpdateCheckFailed(
        "检测更新失败：无法连接更新服务器，请检查网络后重试"
    ) from last_error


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
        "size": int(entry.get("size") or 0),
        "sha256": str(entry.get("sha256") or ""),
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


# --- In-app update download with progress (bottom-sheet dialog) ---
import hashlib
import threading
from pathlib import Path
from urllib.parse import urlparse

from flask import request, send_file

_download_state = {
    "status": "idle",  # idle | downloading | done | error | cancelled
    "downloaded": 0,
    "total": 0,
    "filename": "",
    "error": "",
    "sha256": "",
}
_download_lock = threading.Lock()
_download_cancel = threading.Event()


def _updates_dir() -> Path:
    base = os.environ.get("XIAOPINGGUO_DATA_DIR") or "."
    path = Path(base) / "updates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _run_download(url: str, expected_sha256: str) -> None:
    filename = Path(urlparse(url).path).name or "update.bin"
    target = _updates_dir() / filename
    digest = hashlib.sha256()
    downloaded = 0
    try:
        with requests.get(
            url,
            stream=True,
            timeout=30,
            headers={"User-Agent": "X-Mailbox-UpdateCheck"},
        ) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            with _download_lock:
                _download_state.update(
                    status="downloading", total=total, filename=filename,
                    downloaded=0, error="",
                )
            with open(target, "wb") as handle:
                for chunk in response.iter_content(chunk_size=262144):
                    if _download_cancel.is_set():
                        handle.close()
                        target.unlink(missing_ok=True)
                        with _download_lock:
                            _download_state["status"] = "cancelled"
                        return
                    if not chunk:
                        continue
                    handle.write(chunk)
                    digest.update(chunk)
                    downloaded += len(chunk)
                    with _download_lock:
                        _download_state["downloaded"] = downloaded
        actual = digest.hexdigest()
        if expected_sha256 and actual.lower() != expected_sha256.lower():
            target.unlink(missing_ok=True)
            with _download_lock:
                _download_state.update(
                    status="error", error="安装包校验失败（SHA-256 不一致）"
                )
            return
        with _download_lock:
            _download_state.update(status="done", sha256=actual)
    except Exception:
        with _download_lock:
            _download_state.update(
                status="error", error="下载失败，请检查网络后重试"
            )


@blueprint.post("/api/download-update")
def start_download():
    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url") or "")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in (
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    ):
        return jsonify(error="只允许从 GitHub 下载更新"), 400
    with _download_lock:
        if _download_state["status"] == "downloading":
            return jsonify(_download_state)
        _download_state.update(
            status="downloading", downloaded=0, total=0, error=""
        )
    _download_cancel.clear()
    thread = threading.Thread(
        target=_run_download,
        args=(url, str(payload.get("sha256") or "")),
        daemon=True,
    )
    thread.start()
    return jsonify(_download_state)


@blueprint.get("/api/download-update/progress")
def download_progress():
    with _download_lock:
        return jsonify(dict(_download_state))


@blueprint.post("/api/download-update/cancel")
def cancel_download():
    _download_cancel.set()
    return jsonify(cancelled=True)


@blueprint.get("/api/download-update/file")
def download_file():
    with _download_lock:
        filename = _download_state["filename"]
        status = _download_state["status"]
    if status != "done" or not filename:
        return jsonify(error="安装包还没下载完成"), 409
    path = _updates_dir() / Path(filename).name
    if not path.is_file():
        return jsonify(error="安装包文件不存在"), 404
    return send_file(path, as_attachment=True, download_name=path.name)
