#!/usr/bin/env python3
"""All-in-one launcher (Windows package; also runs on Linux for testing).

First run generates secrets into data/secrets.json and an empty SQLite
database in data/mail.db. Prints the access password and URL, opens the
browser, and serves on 127.0.0.1:5000 via Waitress. No other software
needs to be installed: Python and all dependencies are bundled.
"""
import json
import os
import secrets
import shutil
import sys
import threading
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent
DATA_DIR = ROOT_DIR / "data"
SECRETS_FILE = DATA_DIR / "secrets.json"
HOST = os.environ.get("XIAOPINGGUO_HOST", "127.0.0.1")
PORT = int(os.environ.get("XIAOPINGGUO_PORT", "5000"))


def find_previous_data(root_dir: Path) -> Path | None:
    """Newest sibling package's data folder, for automatic upgrade migration.

    A sibling counts only if it looks like an older copy of this package
    (launcher batch file or app/launcher.py) and holds both mail.db and
    secrets.json, so an unrelated folder is never copied in.
    """
    candidates = []
    try:
        siblings = list(root_dir.parent.iterdir())
    except OSError:
        return None
    for sibling in siblings:
        if not sibling.is_dir() or sibling.resolve() == root_dir.resolve():
            continue
        data = sibling / "data"
        if not (data / "mail.db").is_file() or not (data / "secrets.json").is_file():
            continue
        if not (
            (sibling / "启动X邮箱.bat").is_file()
            or (sibling / "app" / "launcher.py").is_file()
        ):
            continue
        candidates.append(data)
    if not candidates:
        return None
    return max(candidates, key=lambda d: (d / "mail.db").stat().st_mtime)


def maybe_migrate_previous_data(root_dir: Path = ROOT_DIR) -> Path | None:
    """On first run (no mail.db yet), copy the previous version's data in.

    This removes the manual "copy the old data folder" upgrade step when
    the new package is unzipped next to the old one. An existing mail.db
    is never touched.
    """
    data_dir = root_dir / "data"
    if (data_dir / "mail.db").exists():
        return None
    previous = find_previous_data(root_dir)
    if previous is None:
        return None
    data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(previous, data_dir, dirs_exist_ok=True)
    print(f"已自动从旧版迁移账号数据：{previous.parent.name}（不用再手动复制 data 文件夹）")
    return previous


def load_or_create_secrets() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SECRETS_FILE.exists():
        return json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    from cryptography.fernet import Fernet

    values = {
        "SESSION_SECRET": secrets.token_urlsafe(48),
        "CREDENTIALS_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    }
    SECRETS_FILE.write_text(
        json.dumps(values, indent=2), encoding="utf-8"
    )
    try:
        os.chmod(SECRETS_FILE, 0o600)
    except OSError:
        pass
    return values


def setup_windowless_logging() -> None:
    """pythonw has no console: send prints/logs to data/launcher.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log = open(DATA_DIR / "launcher.log", "a", encoding="utf-8",
               buffering=1)
    sys.stdout = log
    sys.stderr = log


def show_error_box(message: str) -> None:
    """Visible failure on Windows windowless runs; no-op elsewhere."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, message, "X邮箱启动失败", 0x10)
    except Exception:
        pass


def already_running(url: str) -> bool:
    """True when our own server already answers on the port."""
    import urllib.request

    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        with opener.open(f"{url}api/check-auth", timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def main() -> None:
    setup_windowless_logging()
    url = f"http://{HOST}:{PORT}/"
    if already_running(url):
        # Double-clicking again just opens the existing page.
        print("X邮箱已在运行，打开已有页面")
        if os.environ.get("XIAOPINGGUO_NO_BROWSER") != "1":
            webbrowser.open(url)
        return
    sys.path.insert(0, str(APP_DIR))
    maybe_migrate_previous_data()
    values = load_or_create_secrets()
    db_path = (DATA_DIR / "mail.db").as_posix()
    os.environ.update({
        "DATABASE_URL": f"sqlite:///{db_path}",
        "AUTH_DISABLED": "true",
        "SESSION_SECRET": values["SESSION_SECRET"],
        "CREDENTIALS_ENCRYPTION_KEY": values["CREDENTIALS_ENCRYPTION_KEY"],
        "PUBLIC_ORIGIN": f"http://{HOST}:{PORT}",
        "COOKIE_SECURE": "false",
        "TRUST_PROXY": "false",
        "XIAOPINGGUO_DATA_DIR": str(DATA_DIR),
        "XIAOPINGGUO_PLATFORM": "windows",
        "XIAOPINGGUO_VERSION": "2026-12-25c",
        "XIAOPINGGUO_ALLOW_SHUTDOWN": "1",
    })

    from mail_manager import create_app, db

    app = create_app()
    with app.app_context():
        connection = db.connect_database(os.environ["DATABASE_URL"])
        try:
            with db.transaction(connection):
                db.execute_schema(connection, db.read_schema())
        finally:
            connection.close()

    import logging

    logging.getLogger("werkzeug").setLevel(logging.INFO)
    from werkzeug.serving import make_server

    try:
        server = make_server(HOST, PORT, app, threaded=True)
    except OSError as error:
        print(f"启动失败：{HOST}:{PORT} 无法监听（{error}）")
        show_error_box(
            f"X邮箱启动失败：端口 {PORT} 被占用。\n"
            "如果旧版还在运行，请先在页面右上角点「退出 X邮箱」，"
            "再重新双击启动。\n"
            f"日志：{DATA_DIR / 'launcher.log'}")
        raise SystemExit(1) from error

    print("=" * 56)
    print("  X邮箱已启动（免密版 2026-12-25c）")
    print(f"  地址：{url}")
    print("  无需密码，打开即可直接查看（仅本机可访问）")
    print("  导入账号：点「导入账号」，直接粘贴表格数据即可")
    print("  查邮件：点账号列表里的邮箱地址；点「刷新邮件」或「一键刷新邮件」获取验证码")
    print("  退出：在页面右上角点「退出 X邮箱」；数据保存在 data 文件夹")
    print("=" * 56, flush=True)


    def open_browser_when_ready() -> None:
        import time
        import urllib.request

        for _ in range(50):
            try:
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({})
                )
                with opener.open(f"{url}api/check-auth", timeout=2) as response:
                    print(f"自检：接口正常（HTTP {response.status}）", flush=True)
                    break
            except Exception as error:  # noqa: BLE001 - diagnostic only
                last_error = error
                time.sleep(0.2)
        else:
            print(f"自检：接口无响应（{last_error}）", flush=True)
        if os.environ.get("XIAOPINGGUO_NO_BROWSER") != "1":
            webbrowser.open(url)

    threading.Thread(target=open_browser_when_ready, daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:  # windowless: never fail silently
        setup_windowless_logging()
        import traceback

        traceback.print_exc()
        show_error_box(
            f"X邮箱启动失败：{error}\n日志：{DATA_DIR / 'launcher.log'}")
        raise SystemExit(1) from error
