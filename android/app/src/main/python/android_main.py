"""X邮箱 Android entry point.

Starts the same Flask backend as the Windows package on 127.0.0.1
inside the app process. Data (SQLite + secrets) lives in the
app-private files directory passed in from Java. No access password:
the server is only reachable from inside this app.
"""
import json
import os
import secrets
import threading
from pathlib import Path

_server = None
_port = None


def _load_or_create_secrets(data_dir: Path) -> dict:
    secrets_file = data_dir / "secrets.json"
    if secrets_file.exists():
        return json.loads(secrets_file.read_text(encoding="utf-8"))
    from cryptography.fernet import Fernet

    values = {
        "SESSION_SECRET": secrets.token_urlsafe(48),
        "CREDENTIALS_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    }
    secrets_file.write_text(json.dumps(values, indent=2), encoding="utf-8")
    return values


def start(data_dir_path: str) -> int:
    """Start the backend (once) and return its loopback port."""
    global _server, _port
    if _port is not None:
        return _port

    data_dir = Path(data_dir_path)
    data_dir.mkdir(parents=True, exist_ok=True)
    values = _load_or_create_secrets(data_dir)
    db_path = (data_dir / "mail.db").as_posix()

    # Pick a free loopback port, preferring 5000 like the Windows package.
    import socket

    port = None
    for candidate in range(5000, 5010):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", candidate))
            except OSError:
                continue
            port = candidate
            break
    if port is None:
        raise RuntimeError("找不到可用的本地端口")

    os.environ.update(
        {
            "DATABASE_URL": f"sqlite:{db_path}",
            "AUTH_DISABLED": "true",
            "SESSION_SECRET": values["SESSION_SECRET"],
            "CREDENTIALS_ENCRYPTION_KEY": values["CREDENTIALS_ENCRYPTION_KEY"],
            "PUBLIC_ORIGIN": f"http://127.0.0.1:{port}",
            "COOKIE_SECURE": "false",
            "TRUST_PROXY": "false",
            "XIAOPINGGUO_DATA_DIR": str(data_dir),
            "XIAOPINGGUO_ANDROID": "true",
            "XIAOPINGGUO_PLATFORM": "android",
            "XIAOPINGGUO_VERSION": "1.6.23",
        }
    )

    from mail_manager import create_app, db

    app = create_app()
    with app.app_context():
        connection = db.connect_database(os.environ["DATABASE_URL"])
        try:
            with db.transaction(connection):
                db.execute_schema(connection, db.read_schema())
        finally:
            connection.close()

    from werkzeug.serving import make_server

    _server = make_server("127.0.0.1", port, app, threaded=True)
    thread = threading.Thread(target=_server.serve_forever, daemon=True)
    thread.start()
    _port = port
    print(f"X邮箱 Android backend on 127.0.0.1:{port}", flush=True)
    return port
