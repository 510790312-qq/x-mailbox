import base64

from mail_manager import create_app, db as db_module
from mail_manager.config import Settings
from mail_manager.twofa import normalize_secret, parse_import_text, totp_code

# RFC 4226/6238 test secret: ASCII "12345678901234567890" in Base32.
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")


def test_totp_rfc6238_vectors():
    # RFC 6238 Appendix B, SHA1, 8 digits.
    assert totp_code(RFC_SECRET, 59, digits=8) == "94287082"
    assert totp_code(RFC_SECRET, 1111111109, digits=8) == "07081804"
    assert totp_code(RFC_SECRET, 1234567890, digits=8) == "89005924"
    # SHA256 with its 32-byte RFC secret.
    secret256 = base64.b32encode(
        b"12345678901234567890123456789012").decode().rstrip("=")
    assert totp_code(secret256, 59, digits=8, algorithm="SHA256") == "46119246"
    secret512 = base64.b32encode(
        b"1234567890123456789012345678901234567890123456789012345678901234"
    ).decode().rstrip("=")
    assert totp_code(secret512, 59, digits=8, algorithm="SHA512") == "90693936"
    # Default 6 digits is the low 6 of the 8-digit value.
    assert totp_code(RFC_SECRET, 59) == "287082"


def test_normalize_secret_tolerates_spaces_hyphens_lowercase():
    spaced = " ".join(
        RFC_SECRET[i:i + 4].lower() for i in range(0, len(RFC_SECRET), 4))
    assert normalize_secret(spaced) == RFC_SECRET
    assert normalize_secret(RFC_SECRET.lower().replace("GEZD", "gezd-")) \
        == RFC_SECRET


def test_parse_import_formats():
    entries, errors = parse_import_text(
        f"alice----{RFC_SECRET}\n"
        f"bob@example.com\t{RFC_SECRET.lower()}\n"
        f"carol,{RFC_SECRET}\n"
        f"dave|{RFC_SECRET}\n"
        # 邮箱----密码----密钥: secret is the last Base32 field.
        f"erin@example.com----some-password----{RFC_SECRET}\n"
        f"otpauth://totp/GitHub:frank?secret={RFC_SECRET}"
        "&issuer=GitHub&digits=8&period=60&algorithm=SHA256\n"
        "bad-line-without-secret\n"
        f"grace----not-a-secret!!\n"
    )
    assert [e["account"] for e in entries] == [
        "alice", "bob@example.com", "carol", "dave",
        "erin@example.com", "frank",
    ]
    frank = entries[-1]
    assert frank["issuer"] == "GitHub"
    assert frank["digits"] == 8 and frank["period"] == 60
    assert frank["algorithm"] == "SHA256"
    assert len(errors) == 2
    # Errors never echo line content (contains the secret).
    assert RFC_SECRET not in str(errors)


def test_parse_import_header_row():
    entries, errors = parse_import_text(
        f"账号\t2FA密钥\nheidi\t{RFC_SECRET}\n")
    assert errors == []
    assert entries[0]["account"] == "heidi"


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
                db_module.execute_schema(
                    connection, db_module.read_schema())
        finally:
            connection.close()
    return app


def _client(app):
    client = app.test_client()
    csrf = client.get("/svc/check-auth").get_json()["csrfToken"]
    headers = {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:5000"}
    return client, headers


def test_twofa_import_list_delete_and_no_secret_leak(tmp_path):
    app = _app(tmp_path)
    client, headers = _client(app)

    response = client.post(
        "/svc/twofa/import",
        json={"text": f"alice----{RFC_SECRET}\n"
                      f"bob----{RFC_SECRET}\n"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.get_json()["imported"] == 2
    assert RFC_SECRET not in response.get_data(as_text=True)

    # Re-import same account updates instead of duplicating.
    client.post("/svc/twofa/import",
                json={"text": f"alice----{RFC_SECRET}"}, headers=headers)
    data = client.get("/svc/twofa").get_json()
    assert [e["account"] for e in data["entries"]] == ["alice", "bob"]
    entry = data["entries"][0]
    assert len(entry["code"]) == 6 and entry["code"].isdigit()
    assert 1 <= entry["remaining"] <= 30
    assert RFC_SECRET not in str(data)
    assert "secret" not in str(data).lower()

    # Stored encrypted, not plaintext.
    connection = db_module.connect_database(app.config["DATABASE_URL"])
    try:
        rows = connection.execute(
            "SELECT secret_ciphertext FROM twofa_entries").fetchall()
        accounts = connection.execute(
            "SELECT COUNT(*) FROM accounts").fetchone()[0]
    finally:
        connection.close()
    assert all(RFC_SECRET not in row[0] for row in rows)
    # 2FA import created no mailbox accounts (separate module).
    assert accounts == 0

    deleted = client.delete(
        f"/svc/twofa/{entry['id']}", headers=headers)
    assert deleted.status_code == 200
    remaining = client.get("/svc/twofa").get_json()["entries"]
    assert [e["account"] for e in remaining] == ["bob"]
    assert client.delete(
        f"/svc/twofa/{entry['id']}", headers=headers).status_code == 404


def test_twofa_import_rejects_garbage(tmp_path):
    app = _app(tmp_path)
    client, headers = _client(app)
    response = client.post(
        "/svc/twofa/import", json={"text": "hello world"}, headers=headers)
    assert response.status_code == 400
