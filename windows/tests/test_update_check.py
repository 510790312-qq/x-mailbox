from mail_manager import create_app
from mail_manager.config import Settings
from mail_manager.update_check import check_update, is_newer

MANIFEST = {
    "windows": {
        "version": "2026-12-22a",
        "downloadUrl": "https://example.test/windows.zip",
        "notes": "修复问题",
    },
    "android": {
        "version": "1.2.0",
        "downloadUrl": "https://example.test/android.apk",
        "notes": "",
    },
}


def test_is_newer_compares_date_and_semver_versions():
    assert is_newer("2026-12-22a", "2026-12-21b")
    assert is_newer("2026-12-21c", "2026-12-21b")
    assert not is_newer("2026-12-21b", "2026-12-21b")
    assert not is_newer("2026-12-19a", "2026-12-21b")
    assert is_newer("1.2.0", "1.1.0")
    assert not is_newer("1.1.0", "1.1.0")
    assert not is_newer("", "1.1.0")
    assert not is_newer("1.2.0", "")


def test_check_update_uses_platform_entry():
    result = check_update("android", "1.1.0", MANIFEST)
    assert result["updateAvailable"] is True
    assert result["latestVersion"] == "1.2.0"
    assert result["downloadUrl"].endswith("android.apk")

    result = check_update("windows", "2026-12-22a", MANIFEST)
    assert result["updateAvailable"] is False


def _app(monkeypatch, platform, version):
    monkeypatch.setenv("XIAOPINGGUO_PLATFORM", platform)
    monkeypatch.setenv("XIAOPINGGUO_VERSION", version)
    settings = Settings.from_mapping(
        {
            "DATABASE_URL": "sqlite::memory:",
            "ACCESS_PASSWORD": "",
            "SESSION_SECRET": "s" * 32,
            "CREDENTIALS_ENCRYPTION_KEY": "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
            "PUBLIC_ORIGIN": "http://127.0.0.1:5000",
            "AUTH_DISABLED": True,
        }
    )
    return create_app(
        {
            "TESTING": True,
            "UPDATE_MANIFEST_FETCHER": lambda url: MANIFEST,
        },
        settings=settings,
    )


def test_check_update_route_reports_new_windows_version(monkeypatch):
    client = _app(monkeypatch, "windows", "2026-12-21b").test_client()
    response = client.get("/svc/check-update")
    assert response.status_code == 200
    data = response.get_json()
    assert data["updateAvailable"] is True
    assert data["latestVersion"] == "2026-12-22a"
    assert data["notes"] == "修复问题"


def test_check_update_route_up_to_date_android(monkeypatch):
    client = _app(monkeypatch, "android", "1.2.0").test_client()
    data = client.get("/svc/check-update").get_json()
    assert data["updateAvailable"] is False
    assert data["platform"] == "android"


def test_ui_settings_round_trip(monkeypatch, tmp_path):
    from mail_manager import db as db_module

    app = _app(monkeypatch, "android", "1.4.0")
    app.config["DATABASE_URL"] = f"sqlite:{tmp_path / 'mail.db'}"
    with app.app_context():
        connection = db_module.connect_database(app.config["DATABASE_URL"])
        try:
            with db_module.transaction(connection):
                db_module.execute_schema(connection, db_module.read_schema())
        finally:
            connection.close()
    client = app.test_client()
    assert client.get("/svc/ui-settings").get_json() == {}
    csrf = client.get("/svc/check-auth").get_json()["csrfToken"]
    headers = {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:5000"}
    saved = client.post(
        "/svc/ui-settings",
        json={"mode": "dark", "navOpacity": 60, "autoUpdate": False},
        headers=headers,
    ).get_json()
    assert saved == {"mode": "dark", "navOpacity": 60, "autoUpdate": False}
    assert client.get("/svc/ui-settings").get_json() == saved
    bad = client.post(
        "/svc/ui-settings", json={"mode": "blue"}, headers=headers
    )
    assert bad.status_code == 400


def _manifest(android, windows="2026-12-23b"):
    return {
        "windows": {"version": windows},
        "android": {"version": android},
    }


def test_fetch_manifest_queries_all_sources_and_picks_newest(monkeypatch):
    from mail_manager import update_check

    calls = []
    stale = _manifest("1.6.17")
    fresh = _manifest("1.6.20", "2026-12-23c")

    def fake_fetch(url):
        calls.append(url)
        # githack (last source) is days-stale; jsDelivr is fresh.
        if "githack" in url:
            return stale
        if "jsdelivr" in url:
            return fresh
        return stale

    monkeypatch.setattr(update_check, "_fetch_one", fake_fetch)
    assert update_check.fetch_manifest() == fresh
    assert sorted(calls) == sorted(update_check.MANIFEST_URLS)


def test_fetch_manifest_api_failure_stale_source_fresh_mirror(monkeypatch):
    from mail_manager import update_check

    stale = _manifest("1.6.17")
    fresh = _manifest("1.6.20", "2026-12-23c")

    def fake_fetch(url):
        if "api.github.com" in url:
            raise TimeoutError("timed out")
        if "jsdelivr" in url:
            return fresh
        return stale

    monkeypatch.setattr(update_check, "_fetch_one", fake_fetch)
    assert update_check.fetch_manifest() == fresh


def test_fetch_manifest_all_sources_fail(monkeypatch):
    from mail_manager import update_check

    def fake_fetch(url):
        raise TimeoutError("timed out")

    monkeypatch.setattr(update_check, "_fetch_one", fake_fetch)
    try:
        update_check.fetch_manifest()
        raise AssertionError("should have raised")
    except update_check.UpdateCheckFailed as error:
        assert "检测更新失败" in str(error)


def test_fetch_manifest_override_url_tried_alone(monkeypatch):
    from mail_manager import update_check

    calls = []

    def fake_fetch(url):
        calls.append(url)
        return MANIFEST

    monkeypatch.setattr(update_check, "_fetch_one", fake_fetch)
    override = "https://example.test/version.json"
    assert update_check.fetch_manifest(override) == MANIFEST
    assert calls == [override]
