"""Background Gmail web-login mail fetching (headless Chrome via CDP).

Google rejects ordinary-password IMAP for personal Gmail, and some
accounts cannot create app passwords. The remaining password-only route
is the Gmail web session: launch the user's installed Chrome/Edge
headless with a per-account profile, sign in with email + password
(+ recovery email when challenged), then read the Gmail Atom feed from
inside the page. No window is shown. The profile persists cookies so
later checks usually skip sign-in.

This is best-effort: Google may still demand CAPTCHA/device verification,
in which case a clear error is raised for the UI.
"""
import base64
import hashlib
import html
import json
import os
import shutil
import socket
import struct
import subprocess
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from mail_manager.graph import UpstreamUnavailable
from mail_manager.imap_client import ImapLoginFailed

_BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "microsoft-edge",
)
_TIMEOUT_SECONDS = 90


def find_browser():
    override = os.environ.get("XIAOPINGGUO_CHROME")
    if override and Path(override).exists():
        return override
    for candidate in _BROWSER_CANDIDATES:
        if os.path.isabs(candidate):
            if Path(candidate).exists():
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    return None


class _WebSocket:
    """Minimal RFC6455 client, enough for Chrome DevTools Protocol."""

    def __init__(self, url):
        # ws://127.0.0.1:port/devtools/page/<id>
        rest = url[len("ws://"):]
        host_port, _, path = rest.partition("/")
        host, _, port = host_port.partition(":")
        self._socket = socket.create_connection((host, int(port)), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET /{path} HTTP/1.1\r\nHost: {host_port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self._socket.sendall(request.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self._socket.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake failed")
            response += chunk
        if b"101" not in response.split(b"\r\n", 1)[0]:
            raise ConnectionError("websocket handshake rejected")
        self._buffer = response.split(b"\r\n\r\n", 1)[1]

    def send_text(self, text):
        payload = text.encode()
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._socket.sendall(bytes(header) + mask + masked)

    def _read_exact(self, count):
        while len(self._buffer) < count:
            chunk = self._socket.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self._buffer += chunk
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def recv_text(self):
        chunks = []
        while True:
            first, second = self._read_exact(2)
            fin = first & 0x80
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            if second & 0x80:
                mask = self._read_exact(4)
            else:
                mask = None
            payload = self._read_exact(length) if length else b""
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0x8A, payload)
                continue
            if opcode == 0x8:
                raise ConnectionError("websocket closed by peer")
            chunks.append(payload)
            if fin:
                return b"".join(chunks).decode("utf-8", "replace")

    def _send_frame(self, first_byte, payload):
        mask = os.urandom(4)
        header = bytes([first_byte, 0x80 | len(payload)])
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._socket.sendall(header + mask + masked)

    def close(self):
        try:
            self._socket.close()
        except OSError:
            pass


class _Cdp:
    def __init__(self, ws_url):
        self._ws = _WebSocket(ws_url)
        self._next_id = 0

    def call(self, method, params=None):
        self._next_id += 1
        request_id = self._next_id
        self._ws.send_text(json.dumps(
            {"id": request_id, "method": method, "params": params or {}}
        ))
        while True:
            message = json.loads(self._ws.recv_text())
            if message.get("id") == request_id:
                if "error" in message:
                    raise RuntimeError(f"CDP {method} failed: {message['error']}")
                return message.get("result") or {}

    def evaluate(self, expression):
        result = self.call("Runtime.evaluate", {
            "expression": expression,
            "awaitPromise": True,
            "returnByValue": True,
        })
        if result.get("exceptionDetails"):
            return None
        return (result.get("result") or {}).get("value")

    def close(self):
        self._ws.close()


_FILL_AND_NEXT = """
(value, selector, nextSelectors) => {
  const input = document.querySelector(selector);
  if (!input) return false;
  input.focus();
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype, 'value').set;
  setter.call(input, value);
  input.dispatchEvent(new Event('input', {bubbles: true}));
  input.dispatchEvent(new Event('change', {bubbles: true}));
  for (const sel of nextSelectors) {
    const btn = document.querySelector(sel);
    if (btn) { btn.click(); return true; }
  }
  const buttons = [...document.querySelectorAll('button')];
  const next = buttons.find(b => /下一步|Next|继续|Continue/.test(b.textContent));
  if (next) { next.click(); return true; }
  return false;
}
"""

_PAGE_STATE = """
(() => ({
  href: location.href,
  title: document.title,
  hasEmail: !!document.querySelector('input[type="email"]'),
  hasPassword: !!document.querySelector('input[type="password"]'),
  hasCaptcha: !!document.querySelector('iframe[src*="recaptcha"], #captchaimg, input[name="ca"]'),
  text: (document.body ? document.body.innerText : '').slice(0, 2000),
}))()
"""


class GmailWebClient:
    def list_messages(self, access_token, folder, limit):
        parts = access_token.split("\0")
        email_address = parts[0]
        password = parts[1] if len(parts) > 1 else ""
        recovery = parts[2] if len(parts) > 2 else ""
        browser = find_browser()
        if not browser:
            raise UpstreamUnavailable(
                "未找到 Chrome/Edge，无法后台登录谷歌邮箱"
            )
        profile = self._profile_dir(email_address)
        profile.mkdir(parents=True, exist_ok=True)
        process = subprocess.Popen(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--disable-blink-features=AutomationControlled",
                "--lang=zh-CN",
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            cdp = self._connect(profile)
            try:
                return self._run(cdp, email_address, password, recovery,
                                 folder, limit)
            finally:
                cdp.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    @staticmethod
    def _profile_dir(email_address):
        root = os.environ.get("XIAOPINGGUO_DATA_DIR")
        base = Path(root) if root else Path.home() / ".xiaopingguo"
        digest = hashlib.sha256(email_address.casefold().encode()).hexdigest()[:16]
        return base / "chrome-profiles" / digest

    @staticmethod
    def _connect(profile):
        port_file = profile / "DevToolsActivePort"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if port_file.exists():
                lines = port_file.read_text().splitlines()
                if lines:
                    port = int(lines[0])
                    opener = urllib.request.build_opener(
                        urllib.request.ProxyHandler({})
                    )
                    with opener.open(
                        f"http://127.0.0.1:{port}/json/list", timeout=5
                    ) as response:
                        targets = json.loads(response.read())
                    page = next(
                        (t for t in targets if t.get("type") == "page"), None
                    )
                    if page:
                        return _Cdp(page["webSocketDebuggerUrl"])
            time.sleep(0.3)
        raise UpstreamUnavailable("Chrome 后台启动失败")

    def _run(self, cdp, email_address, password, recovery, folder, limit):
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Page.navigate", {
            "url": "https://mail.google.com/mail/u/0/#inbox",
        })
        deadline = time.monotonic() + _TIMEOUT_SECONDS
        filled_email = filled_password = filled_recovery = False
        while time.monotonic() < deadline:
            time.sleep(1)
            state = cdp.evaluate(_PAGE_STATE)
            if not isinstance(state, dict):
                continue
            href = state.get("href", "")
            text = state.get("text", "")
            if "mail.google.com/mail" in href and not state.get("hasPassword"):
                feed = self._fetch_feed(cdp, folder)
                if feed is not None:
                    print(f"谷歌网页登录成功 {email_address}", flush=True)
                    return parse_atom_feed(feed)[:limit]
            if state.get("hasCaptcha"):
                raise ImapLoginFailed("谷歌要求验证码验证，后台登录被拦截")
            if any(marker in text for marker in (
                "账号已停用", "account has been disabled", "此账号已被停用",
            )):
                raise ImapLoginFailed("谷歌账号已停用")
            if state.get("hasEmail") and not filled_email:
                filled_email = bool(cdp.evaluate(
                    f"({_FILL_AND_NEXT})({json.dumps(email_address)}, "
                    "'input[type=\"email\"]', ['#identifierNext button'])"
                ))
                continue
            if state.get("hasPassword") and not filled_password:
                filled_password = bool(cdp.evaluate(
                    f"({_FILL_AND_NEXT})({json.dumps(password)}, "
                    "'input[type=\"password\"]', ['#passwordNext button'])"
                ))
                continue
            if filled_password and recovery and not filled_recovery:
                if self._try_recovery(cdp, recovery, text):
                    filled_recovery = True
                    continue
            if filled_password and any(marker in text for marker in (
                "密码错误", "Wrong password", "密码不正确",
            )):
                raise ImapLoginFailed("谷歌密码错误")
        raise ImapLoginFailed(
            "谷歌后台登录超时，可能需要人工验证（验证码/设备确认）"
        )

    @staticmethod
    def _try_recovery(cdp, recovery, text):
        # Challenge chooser: click the recovery-email option if present.
        clicked = cdp.evaluate("""
        (() => {
          const options = [...document.querySelectorAll(
            '[data-challengetype], li, div[role="link"], button')];
          const target = options.find(el =>
            /辅助邮箱|恢复邮箱|recovery email|Confirm your recovery/i
              .test(el.textContent || ''));
          if (target) { target.click(); return true; }
          return false;
        })()
        """)
        if clicked:
            time.sleep(1)
        filled = cdp.evaluate(
            f"({_FILL_AND_NEXT})({json.dumps(recovery)}, "
            "'input[type=\"email\"], input[type=\"text\"]', [])"
        )
        return bool(filled)

    @staticmethod
    def _fetch_feed(cdp, folder):
        label = "spam" if folder == "junkemail" else ""
        path = f"/mail/u/0/feed/atom/{label}" if label else "/mail/u/0/feed/atom"
        result = cdp.evaluate(f"""
        (async () => {{
          try {{
            const r = await fetch({json.dumps(path)}, {{credentials: 'include'}});
            if (!r.ok) return null;
            const text = await r.text();
            return text.includes('<feed') ? text : null;
          }} catch (e) {{ return null; }}
        }})()
        """)
        return result if isinstance(result, str) else None


def parse_atom_feed(xml_text):
    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    messages = []
    for entry in root.findall("atom:entry", namespace):
        def text_of(tag):
            node = entry.find(f"atom:{tag}", namespace)
            return node.text.strip() if node is not None and node.text else ""

        author = entry.find("atom:author", namespace)
        sender = ""
        if author is not None:
            email_node = author.find("atom:email", namespace)
            if email_node is not None and email_node.text:
                sender = email_node.text.strip()
        summary = text_of("summary")
        messages.append({
            "id": text_of("id"),
            "subject": text_of("title"),
            "from": {"emailAddress": {"address": sender}},
            "receivedDateTime": text_of("issued") or text_of("modified"),
            "bodyPreview": summary[:300],
            "body": {
                "contentType": "html",
                "content": "<pre>" + html.escape(summary) + "</pre>",
            },
        })
    return messages
