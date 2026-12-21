from collections.abc import Mapping
import hashlib
import json
import posixpath
import threading
import time
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import requests

from mail_manager.models import MailManagerError


TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"
OAUTH_SCOPE = "offline_access openid profile Mail.Read"
# Many imported accounts carry outlook.office.com-scoped refresh tokens
# (IMAP/EWS/Outlook REST) instead of Graph-scoped ones. Refresh tries the
# Outlook scope first, then falls back to Graph; list_messages then uses
# the matching API for that access token. A failed refresh attempt does
# not consume or rotate the refresh token.
OUTLOOK_BASE = "https://outlook.office365.com/api/v2.0"
OUTLOOK_SCOPE = "offline_access https://outlook.office.com/Mail.ReadWrite"
_TOKEN_MODE_TTL_SECONDS = 3600
_token_modes = {}
_token_modes_lock = threading.Lock()


def _remember_token_mode(access_token, mode):
    digest = hashlib.sha256(access_token.encode()).hexdigest()
    now = time.monotonic()
    with _token_modes_lock:
        expired = [k for k, (_, exp) in _token_modes.items() if exp <= now]
        for key in expired:
            del _token_modes[key]
        _token_modes[digest] = (mode, now + _TOKEN_MODE_TTL_SECONDS)


def _token_mode(access_token):
    digest = hashlib.sha256(access_token.encode()).hexdigest()
    with _token_modes_lock:
        entry = _token_modes.get(digest)
    if entry is None or entry[1] <= time.monotonic():
        return "graph"
    return entry[0]
MAX_RETRY_AFTER_SECONDS = 3600
TOKEN_RESPONSE_MAX_BYTES = 64 * 1024
GRAPH_RESPONSE_MAX_BYTES = 2 * 1024 * 1024
GRAPH_TOTAL_MAX_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = (5, 15)
RESPONSE_CHUNK_SIZE = 64 * 1024


class GraphClientError(MailManagerError):
    """Base class for sanitized Microsoft Graph failures."""


class InvalidGrant(GraphClientError):
    pass


class UpstreamRateLimited(GraphClientError):
    def __init__(self, retry_after=None):
        self.retry_after = retry_after
        super().__init__("Microsoft Graph rate limited the request")


class UpstreamUnavailable(GraphClientError):
    pass


class UpstreamProtocolError(GraphClientError):
    pass


def _retry_after_seconds(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or not value.isascii() or not value.isdigit():
        return None
    significant_digits = value.lstrip("0") or "0"
    if len(significant_digits) > len(str(MAX_RETRY_AFTER_SECONDS)):
        return MAX_RETRY_AFTER_SECONDS
    return min(int(significant_digits), MAX_RETRY_AFTER_SECONDS)


def _json_mapping(body):
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        raise UpstreamProtocolError("Microsoft Graph returned invalid JSON") from None
    if not isinstance(payload, Mapping):
        raise UpstreamProtocolError(
            "Microsoft Graph returned an invalid response"
        ) from None
    return payload


def _bounded_response_body(response, max_bytes):
    try:
        content_length = response.headers.get("Content-Length")
        if content_length is not None:
            try:
                declared_length = int(content_length, 10)
            except (TypeError, ValueError):
                raise UpstreamProtocolError(
                    "Microsoft Graph returned an invalid content length"
                ) from None
            if declared_length < 0:
                raise UpstreamProtocolError(
                    "Microsoft Graph returned an invalid content length"
                ) from None
            if declared_length > max_bytes:
                raise UpstreamProtocolError(
                    "Microsoft Graph response exceeded the size limit"
                ) from None

        chunks = []
        total_bytes = 0
        for chunk in response.iter_content(chunk_size=RESPONSE_CHUNK_SIZE):
            if not chunk:
                continue
            if not isinstance(chunk, (bytes, bytearray)):
                raise UpstreamProtocolError(
                    "Microsoft Graph returned an invalid response body"
                ) from None
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise UpstreamProtocolError(
                    "Microsoft Graph response exceeded the size limit"
                ) from None
            chunks.append(bytes(chunk))
        return b"".join(chunks), total_bytes
    except requests.RequestException:
        raise UpstreamUnavailable("Microsoft Graph is unavailable") from None
    finally:
        try:
            response.close()
        except Exception:
            pass


def _close_response(response):
    try:
        response.close()
    except Exception:
        pass


def _raise_for_upstream_status(response, *, oauth):
    if response.status_code == 429:
        retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
        _close_response(response)
        raise UpstreamRateLimited(retry_after) from None
    if 500 <= response.status_code < 600:
        _close_response(response)
        raise UpstreamUnavailable("Microsoft Graph is unavailable") from None
    if 400 <= response.status_code < 500:
        if oauth and response.status_code == 400:
            return
        _close_response(response)
        raise UpstreamProtocolError("Microsoft Graph rejected the request") from None
    if not 200 <= response.status_code < 300:
        _close_response(response)
        raise UpstreamProtocolError(
            "Microsoft Graph returned an unexpected status"
        ) from None


def _response_json(response, max_bytes, *, oauth):
    _raise_for_upstream_status(response, oauth=oauth)
    body, bytes_read = _bounded_response_body(response, max_bytes)
    payload = _json_mapping(body)
    if oauth and response.status_code == 400:
        if payload.get("error") == "invalid_grant":
            raise InvalidGrant("Microsoft refresh token is invalid") from None
        raise UpstreamProtocolError("Microsoft Graph rejected the request") from None
    return payload, bytes_read


class GraphClient:
    def __init__(self, session=None):
        self.session = session if session is not None else requests.Session()

    def refresh(self, client_id, refresh_token):
        client_id = self._require_secret(client_id, "client_id")
        refresh_token = self._require_secret(refresh_token, "refresh_token")
        last_error = None
        for mode, scope in (("outlook", OUTLOOK_SCOPE), ("graph", OAUTH_SCOPE)):
            try:
                access_token, new_refresh_token = self._refresh_with_scope(
                    client_id, refresh_token, scope
                )
            except InvalidGrant as error:
                # Token was issued for the other API family; try that scope.
                # Only if both reject it is the token truly invalid.
                last_error = error
                continue
            _remember_token_mode(access_token, mode)
            return access_token, new_refresh_token
        raise last_error

    def _refresh_with_scope(self, client_id, refresh_token, scope):
        try:
            response = self.session.post(
                TOKEN_URL,
                data={
                    "client_id": client_id,
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "scope": scope,
                },
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException:
            raise UpstreamUnavailable("Microsoft Graph is unavailable") from None

        payload, _ = _response_json(response, TOKEN_RESPONSE_MAX_BYTES, oauth=True)
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            raise UpstreamProtocolError(
                "Microsoft Graph omitted the access token"
            ) from None
        access_token = access_token.strip()
        new_refresh_token = payload.get("refresh_token")
        if not isinstance(new_refresh_token, str) or not new_refresh_token.strip():
            new_refresh_token = refresh_token
        else:
            new_refresh_token = new_refresh_token.strip()
        return access_token, new_refresh_token

    def list_messages(self, access_token, folder, limit):
        access_token = self._require_secret(access_token, "access_token")
        if folder not in {"inbox", "junkemail"}:
            raise ValueError("folder must be inbox or junkemail")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise ValueError("limit must be an integer from 1 to 100")

        if _token_mode(access_token) == "outlook":
            return self._list_messages_paged(
                access_token, folder, limit,
                base=OUTLOOK_BASE,
                orderby="ReceivedDateTime desc",
                select="Id,Subject,From,ReceivedDateTime,Body,BodyPreview",
                host="outlook.office365.com",
                path_prefix="/api/v2.0/",
                normalize=_normalize_outlook_message,
            )
        return self._list_messages_paged(
            access_token, folder, limit,
            base=GRAPH_BASE,
            orderby="receivedDateTime desc",
            select="id,subject,from,receivedDateTime,body,bodyPreview",
            host="graph.microsoft.com",
            path_prefix="/v1.0/",
            normalize=None,
        )

    def _list_messages_paged(self, access_token, folder, limit, *,
                             base, orderby, select, host, path_prefix,
                             normalize):
        url = f"{base}/me/mailFolders/{folder}/messages"
        params = {
            "$top": min(50, limit),
            "$orderby": orderby,
            "$select": select,
        }
        messages = []
        remaining_total_bytes = GRAPH_TOTAL_MAX_BYTES
        _, initial_url_key = _trusted_next_link(url, host, path_prefix)
        seen_urls = {initial_url_key}
        page_count = 0
        while page_count < limit:
            page_count += 1
            try:
                response = self.session.get(
                    url,
                    headers={"Authorization": f"Bearer {access_token}"},
                    params=params,
                    timeout=REQUEST_TIMEOUT,
                    allow_redirects=False,
                    stream=True,
                )
            except requests.RequestException:
                raise UpstreamUnavailable("Microsoft Graph is unavailable") from None

            page_max_bytes = min(GRAPH_RESPONSE_MAX_BYTES, remaining_total_bytes)
            payload, page_bytes = _response_json(response, page_max_bytes, oauth=False)
            remaining_total_bytes -= page_bytes
            page_messages = payload.get("value")
            if not isinstance(page_messages, list):
                raise UpstreamProtocolError(
                    "Microsoft Graph returned an invalid message page"
                ) from None
            if not page_messages:
                return messages

            previous_count = len(messages)
            remaining = limit - len(messages)
            page_slice = page_messages[:remaining]
            if normalize is not None:
                page_slice = [normalize(item) for item in page_slice]
            messages.extend(page_slice)
            if len(messages) >= limit:
                return messages
            if len(messages) == previous_count:
                return messages

            next_link = payload.get("@odata.nextLink")
            if next_link is None:
                return messages
            if remaining_total_bytes <= 0:
                raise UpstreamProtocolError(
                    "Microsoft Graph pagination exceeded the total size limit"
                ) from None
            trusted_next_link, next_link_key = _trusted_next_link(
                next_link, host, path_prefix
            )
            if next_link_key in seen_urls:
                raise UpstreamProtocolError(
                    "Microsoft Graph returned a repeated next link"
                ) from None
            seen_urls.add(next_link_key)
            url = trusted_next_link
            params = None
        return messages

    @staticmethod
    def _require_secret(value, field_name):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} must be a non-empty string")
        return value.strip()


def _normalize_outlook_message(raw):
    """Convert an Outlook REST v2 message (PascalCase) to Graph shape."""
    if not isinstance(raw, Mapping):
        raise UpstreamProtocolError("Outlook returned an invalid message")

    def text(value):
        return value if isinstance(value, str) else ""

    sender = raw.get("From")
    email_address = sender.get("EmailAddress") if isinstance(sender, Mapping) else None
    if not isinstance(email_address, Mapping):
        email_address = {}
    body = raw.get("Body")
    if not isinstance(body, Mapping):
        body = {}
    content_type = text(body.get("ContentType")).casefold()
    if content_type not in {"html", "text"}:
        content_type = "text"
    return {
        "id": text(raw.get("Id")),
        "subject": text(raw.get("Subject")),
        "from": {"emailAddress": {
            "address": text(email_address.get("Address")),
            "name": text(email_address.get("Name")),
        }},
        "receivedDateTime": text(raw.get("ReceivedDateTime")),
        "bodyPreview": text(raw.get("BodyPreview")),
        "body": {"contentType": content_type, "content": text(body.get("Content"))},
    }


def _trusted_next_link(value, host="graph.microsoft.com", path_prefix="/v1.0/"):
    if (
        not isinstance(value, str)
        or value != value.strip()
        or "#" in value
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise UpstreamProtocolError("Microsoft Graph returned an unsafe next link")
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except (UnicodeError, ValueError):
        raise UpstreamProtocolError(
            "Microsoft Graph returned an unsafe next link"
        ) from None
    if (
        parsed.scheme != "https"
        or hostname != host
        or port not in {None, 443}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise UpstreamProtocolError(
            "Microsoft Graph returned an unsafe next link"
        ) from None

    decoded_path = parsed.path
    try:
        for _ in range(2):
            next_path = unquote(decoded_path, errors="strict")
            if next_path == decoded_path:
                break
            decoded_path = next_path
        else:
            if unquote(decoded_path, errors="strict") != decoded_path:
                raise UpstreamProtocolError(
                    "Microsoft Graph returned an unsafe next link"
                ) from None
    except (UnicodeError, ValueError):
        raise UpstreamProtocolError(
            "Microsoft Graph returned an unsafe next link"
        ) from None

    path_segments = decoded_path.split("/")
    if (
        "\\" in decoded_path
        or any(
            ord(character) < 32 or ord(character) == 127 for character in decoded_path
        )
        or any(segment in {".", ".."} for segment in path_segments)
        or posixpath.normpath(decoded_path) != decoded_path
        or not decoded_path.startswith(path_prefix)
    ):
        raise UpstreamProtocolError(
            "Microsoft Graph returned an unsafe next link"
        ) from None

    canonical_path = quote(decoded_path, safe="/!$&'()*+,-.:;=@_~")
    canonical_url = urlunsplit(
        ("https", host, canonical_path, parsed.query, "")
    )
    return value, canonical_url
