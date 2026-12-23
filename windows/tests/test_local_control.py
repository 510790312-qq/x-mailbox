import time

from mail_manager import create_app
from mail_manager.config import Settings


def _app(callback=None):
    settings = Settings.from_mapping(
        {
            "DATABASE_URL": "sqlite::memory:",
            "ACCESS_PASSWORD": "",
            "SESSION_SECRET": "s" * 32,
            "CREDENTIALS_ENCRYPTION_KEY":
                "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
            "PUBLIC_ORIGIN": "http://127.0.0.1:5000",
            "AUTH_DISABLED": True,
        }
    )
    config = {"TESTING": True}
    if callback is not None:
        config["SHUTDOWN_CALLBACK"] = callback
    return create_app(config, settings=settings)


def _headers(client):
    csrf = client.get("/svc/check-auth").get_json()["csrfToken"]
    return {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:5000"}


def test_shutdown_disabled_by_default(monkeypatch):
    monkeypatch.delenv("XIAOPINGGUO_ALLOW_SHUTDOWN", raising=False)
    client = _app().test_client()
    response = client.post("/svc/shutdown", json={}, headers=_headers(client))
    assert response.status_code == 404


def test_shutdown_enabled_by_launcher(monkeypatch):
    monkeypatch.setenv("XIAOPINGGUO_ALLOW_SHUTDOWN", "1")
    calls = []
    client = _app(callback=lambda: calls.append(True)).test_client()
    response = client.post("/svc/shutdown", json={}, headers=_headers(client))
    assert response.status_code == 200
    assert response.get_json()["stopping"] is True
    deadline = time.time() + 2
    while not calls and time.time() < deadline:
        time.sleep(0.05)
    assert calls == [True]
