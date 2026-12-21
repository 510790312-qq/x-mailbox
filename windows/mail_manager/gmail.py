"""Gmail API client with the same interface as GraphClient.

Gmail accounts are imported with a Google OAuth client id
(*.apps.googleusercontent.com), client secret (GOCSPX-...) and refresh
token (1//...). Refreshing exchanges the refresh token at Google's token
endpoint; Google usually does not rotate the refresh token, so the same
token is returned when no new one is issued. Messages are normalized to
the Graph shape mail.py expects.
"""
import base64
import html
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from email.utils import parseaddr

import requests

from mail_manager.graph import (
    InvalidGrant,
    UpstreamProtocolError,
    UpstreamRateLimited,
    UpstreamUnavailable,
)

TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
REQUEST_TIMEOUT = (5, 20)
_FOLDER_LABELS = {"inbox": "INBOX", "junkemail": "SPAM"}


def is_gmail_account(email, client_id=""):
    email = (email or "").strip().casefold()
    client_id = (client_id or "").strip().casefold()
    return (
        email.endswith(("@gmail.com", "@googlemail.com"))
        or client_id.endswith(".apps.googleusercontent.com")
    )


class GmailClient:
    def __init__(self, session=None):
        self._session = session or requests.Session()

    def refresh(self, client_id, refresh_token, client_secret=None):
        if not client_secret:
            # Google token refresh requires the client secret; without it
            # the account must be re-imported including the secret.
            raise InvalidGrant("Gmail client secret is missing")
        try:
            response = self._session.post(
                TOKEN_URL,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException:
            raise UpstreamUnavailable("Google token endpoint unreachable") from None
        payload = self._json(response)
        if response.status_code == 429:
            raise UpstreamRateLimited()
        if response.status_code != 200:
            error = payload.get("error") if isinstance(payload, dict) else None
            if error in {"invalid_grant", "invalid_client", "unauthorized_client"}:
                raise InvalidGrant("Google refresh token invalid")
            raise UpstreamUnavailable("Google token refresh failed")
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            raise UpstreamProtocolError("Google returned no access token")
        new_refresh_token = payload.get("refresh_token") or refresh_token
        return access_token.strip(), new_refresh_token

    def list_messages(self, access_token, folder, limit):
        label = _FOLDER_LABELS.get(folder, "INBOX")
        payload = self._get(
            access_token,
            f"{GMAIL_BASE}/messages",
            params={"labelIds": label, "maxResults": limit},
        )
        stubs = payload.get("messages") or []
        ids = [stub["id"] for stub in stubs if isinstance(stub, dict) and stub.get("id")]
        if not ids:
            return []
        with ThreadPoolExecutor(max_workers=min(8, len(ids))) as pool:
            messages = list(pool.map(
                lambda message_id: self._get(
                    access_token,
                    f"{GMAIL_BASE}/messages/{message_id}",
                    params={"format": "full"},
                ),
                ids,
            ))
        return [_normalize(message) for message in messages]

    def _get(self, access_token, url, params=None):
        try:
            response = self._session.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException:
            raise UpstreamUnavailable("Gmail API unreachable") from None
        if response.status_code == 429:
            raise UpstreamRateLimited()
        if response.status_code in {401, 403}:
            raise InvalidGrant("Gmail access token rejected")
        if response.status_code != 200:
            raise UpstreamUnavailable("Gmail API request failed")
        return self._json(response)

    @staticmethod
    def _json(response):
        try:
            payload = response.json()
        except ValueError:
            raise UpstreamProtocolError("Google returned invalid JSON") from None
        if not isinstance(payload, dict):
            raise UpstreamProtocolError("Google returned an invalid response")
        return payload


def _normalize(message):
    payload = message.get("payload") or {}
    headers = {
        (header.get("name") or "").casefold(): header.get("value") or ""
        for header in payload.get("headers") or []
        if isinstance(header, dict)
    }
    sender = parseaddr(headers.get("from", ""))[1] or headers.get("from", "")
    internal_date = message.get("internalDate")
    try:
        date = datetime.fromtimestamp(
            int(internal_date) / 1000, tz=UTC
        ).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError):
        date = headers.get("date", "")
    body_html = _extract_body(payload)
    return {
        "id": str(message.get("id") or ""),
        "subject": headers.get("subject", ""),
        "from": {"emailAddress": {"address": sender}},
        "receivedDateTime": date,
        "bodyPreview": message.get("snippet") or "",
        "body": {"contentType": "html", "content": body_html},
    }


def _extract_body(part):
    """Prefer text/html, fall back to escaped text/plain, recursively."""
    mime = (part.get("mimeType") or "").casefold()
    data = (part.get("body") or {}).get("data")
    if mime == "text/html" and data:
        return _decode(data)
    html_body = None
    text_body = None
    for child in part.get("parts") or []:
        child_mime = (child.get("mimeType") or "").casefold()
        if child_mime.startswith("multipart/"):
            nested = _extract_body(child)
            if nested and html_body is None:
                html_body = nested
            continue
        child_data = (child.get("body") or {}).get("data")
        if not child_data:
            continue
        if child_mime == "text/html" and html_body is None:
            html_body = _decode(child_data)
        elif child_mime == "text/plain" and text_body is None:
            text_body = _decode(child_data)
    if html_body is not None:
        return html_body
    if mime == "text/plain" and data:
        text_body = _decode(data)
    if text_body is not None:
        return "<pre>" + html.escape(text_body) + "</pre>"
    return ""


def _decode(data):
    try:
        padded = data + "=" * (-len(data) % 4)
        return base64.urlsafe_b64decode(padded).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""
