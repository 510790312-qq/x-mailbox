import json

from mail_manager import create_app, db as db_module
from mail_manager.config import Settings
from mail_manager.sms import parse_import_text, parse_sms_response

FAKE_URL = "https://api.example.test/api/record?token=FAKETOKEN123"


def test_parse_import_formats():
    entries, errors = parse_import_text(
        f"+1 555-010-1234----{FAKE_URL}\n"
        f"+442071234567\t{FAKE_URL}\n"
        f"13800138000,{FAKE_URL}\n"
        f"+819012345678|{FAKE_URL}\n"
        "no-url-here\n"
    )
    assert [e["phone"] for e in entries] == [
        "+15550101234", "+442071234567", "13800138000", "+819012345678",
    ]
    assert all(e["url"] == FAKE_URL for e in entries)
    assert len(errors) == 1
    assert "FAKETOKEN" not in str(errors)


def test_parse_response_json_with_code_in_content():
    body = json.dumps({
        "code": 200,
        "data": [{
            "content": "Your verification code is 482913. Do not share.",
            "time": "2026-12-23 14:50:00",
        }],
    })
    result = parse_sms_response(body)
    assert result["code"] == "482913"
    assert result["receivedAt"] == "2026-12-23 14:50:00"
    assert not result["empty"] and not result["error"]


def test_parse_response_json_explicit_code_and_chinese():
    result = parse_sms_response(json.dumps(
        {"sms": "【测试】验证码 739201，5分钟内有效", "date": "2026-12-23"}))
    assert result["code"] == "739201"
    result = parse_sms_response(json.dumps(
        {"data": {"otp": "112233", "message": "code sent"}}))
    assert result["code"] == "112233"


def test_parse_response_plain_text_and_no_sms():
    result = parse_sms_response("Google verification code: 654321")
    assert result["code"] == "654321"
    for body in ("暂无短信", '{"code":200,"msg":"暂无短信"}',
                 '{"data":[],"msg":"no sms"}', ""):
        result = parse_sms_response(body)
        assert result["empty"] and result["code"] == "" and not result["error"]


def test_parse_response_error_envelope_no_token():
    result = parse_sms_response(json.dumps(
        {"success": False, "msg": f"bad token {FAKE_URL}"}))
    assert result["error"]
    assert "FAKETOKEN" not in result["error"]


def _app(tmp_path):
    settings = Settings.from_mapping(
        {
            "DATABASE_URL": f"sqlite:{tmp_path / 'mail.db'}",
            "ACCESS_PASSWORD": "",
            "SESSION_SECRET": "s" * 32,
            "CREDENTIALS_ENCRYPTION_KEY":
                "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
            "PUBLIC_ORIGIN": "http://127.0.0.1:5000",
            "AUTH_DISABLED": True,
        }
    )
    app = create_app({"TESTING": True}, settings=settings)
    with app.app_context():
        connection = db_module.connect_database(app.config["DATABASE_URL"])
        try:
            with db_module.transaction(connection):
                db_module.execute_schema(connection, db_module.read_schema())
        finally:
            connection.close()
    return app


def test_sms_import_list_refresh_delete_no_leak(tmp_path, monkeypatch):
    from mail_manager import sms as sms_module

    app = _app(tmp_path)
    client = app.test_client()
    csrf = client.get("/svc/check-auth").get_json()["csrfToken"]
    headers = {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:5000"}

    response = client.post(
        "/svc/sms/import",
        json={"text": f"+15550101234----{FAKE_URL}\n"
                      f"+15550109999----{FAKE_URL}\n"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.get_json()["imported"] == 2
    assert "FAKETOKEN" not in response.get_data(as_text=True)

    # Duplicate phone updates, no extra row.
    client.post("/svc/sms/import",
                json={"text": f"+15550101234----{FAKE_URL}"},
                headers=headers)
    data = client.get("/svc/sms").get_json()
    assert len(data["entries"]) == 2
    assert "FAKETOKEN" not in str(data)
    assert "example.test" not in str(data)

    # Stored encrypted; no mailbox/2FA rows created (separate module).
    connection = db_module.connect_database(app.config["DATABASE_URL"])
    try:
        rows = connection.execute(
            "SELECT api_url_ciphertext FROM sms_entries").fetchall()
        accounts = connection.execute(
            "SELECT COUNT(*) FROM accounts").fetchone()[0]
        twofa = connection.execute(
            "SELECT COUNT(*) FROM twofa_entries").fetchone()[0]
    finally:
        connection.close()
    assert all("FAKETOKEN" not in row[0] for row in rows)
    assert accounts == 0 and twofa == 0

    # Refresh with a mocked API (never a real link).
    monkeypatch.setattr(
        sms_module, "fetch_sms",
        lambda url: {"code": "482913", "content": "code 482913",
                     "receivedAt": "2026-12-23 14:50:00",
                     "empty": False, "error": ""},
    )
    entry_id = data["entries"][0]["id"]
    refreshed = client.post(
        f"/svc/sms/{entry_id}/refresh", json={}, headers=headers)
    assert refreshed.status_code == 200
    assert refreshed.get_json()["code"] == "482913"
    assert "FAKETOKEN" not in refreshed.get_data(as_text=True)

    # Refresh-all tolerates per-row failure.
    def flaky(url):
        return {"code": "", "content": "", "receivedAt": "",
                "empty": False, "error": "请求超时，请稍后刷新"}

    monkeypatch.setattr(sms_module, "fetch_sms", flaky)
    result = client.post("/svc/sms/refresh-all", json={}, headers=headers)
    assert result.status_code == 200
    assert result.get_json()["failed"] == 2

    deleted = client.post(
        "/svc/sms/delete-batch",
        json={"ids": [e["id"] for e in data["entries"]]},
        headers=headers,
    )
    assert deleted.get_json()["deleted"] == 2
    assert client.get("/svc/sms").get_json()["entries"] == []
