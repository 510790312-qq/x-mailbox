import base64

import pytest

from mail_manager import gmail
from mail_manager.graph import InvalidGrant


def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_is_gmail_account_by_domain_or_client_id():
    assert gmail.is_gmail_account("a@gmail.com")
    assert gmail.is_gmail_account("a@example.com", "123.apps.googleusercontent.com")
    assert not gmail.is_gmail_account("a@outlook.com", "123e4567-e89b-12d3-a456-426614174000")


def test_refresh_requires_client_secret():
    with pytest.raises(InvalidGrant):
        gmail.GmailClient().refresh("cid.apps.googleusercontent.com", "1//token")


def test_refresh_exchanges_token_and_keeps_refresh_token(requests_mock):
    requests_mock.post(
        gmail.TOKEN_URL, json={"access_token": "ya29.access", "expires_in": 3599}
    )
    access, refresh = gmail.GmailClient().refresh(
        "cid.apps.googleusercontent.com", "1//old", "GOCSPX-secret"
    )
    assert access == "ya29.access"
    assert refresh == "1//old"
    body = requests_mock.last_request.text
    assert "grant_type=refresh_token" in body
    assert "client_secret=GOCSPX-secret" in body


def test_refresh_invalid_grant(requests_mock):
    requests_mock.post(
        gmail.TOKEN_URL, status_code=400, json={"error": "invalid_grant"}
    )
    with pytest.raises(InvalidGrant):
        gmail.GmailClient().refresh("cid", "1//bad", "GOCSPX-secret")


def test_list_messages_normalizes_gmail_payload(requests_mock):
    requests_mock.get(
        f"{gmail.GMAIL_BASE}/messages",
        json={"messages": [{"id": "m1"}, {"id": "m2"}]},
    )
    requests_mock.get(
        f"{gmail.GMAIL_BASE}/messages/m1",
        json={
            "id": "m1",
            "internalDate": "1765843200000",
            "snippet": "Your code is 123456",
            "payload": {
                "mimeType": "multipart/alternative",
                "headers": [
                    {"name": "From", "value": "OpenAI <noreply@openai.com>"},
                    {"name": "Subject", "value": "Your verification code"},
                ],
                "parts": [
                    {
                        "mimeType": "text/plain",
                        "body": {"data": _b64("Your code is 123456")},
                    },
                    {
                        "mimeType": "text/html",
                        "body": {"data": _b64("<p>Your code is <b>123456</b></p>")},
                    },
                ],
            },
        },
    )
    requests_mock.get(
        f"{gmail.GMAIL_BASE}/messages/m2",
        json={
            "id": "m2",
            "internalDate": "1765843100000",
            "snippet": "hello",
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "From", "value": "friend@gmail.com"},
                    {"name": "Subject", "value": "Hi"},
                ],
                "body": {"data": _b64("plain <body>")},
            },
        },
    )

    messages = gmail.GmailClient().list_messages("ya29.access", "inbox", 100)

    assert messages[0]["from"]["emailAddress"]["address"] == "noreply@openai.com"
    assert messages[0]["subject"] == "Your verification code"
    assert messages[0]["body"]["content"] == "<p>Your code is <b>123456</b></p>"
    assert messages[0]["receivedDateTime"].endswith("Z")
    assert messages[1]["body"]["content"] == "<pre>plain &lt;body&gt;</pre>"
    assert "labelIds=INBOX" in requests_mock.request_history[0].url
