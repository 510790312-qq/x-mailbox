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
