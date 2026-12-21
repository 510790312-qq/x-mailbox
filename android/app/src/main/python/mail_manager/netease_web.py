"""Background NetEase web-login mail fetching (headless Chrome via CDP).

NetEase IMAP only accepts client authorization codes, never the web
login password. For password-imported NetEase accounts
(163/126/yeah.net/188/vip) the remaining route is the webmail session:
launch the user's installed Chrome/Edge headless with a per-account
profile, sign in on the NetEase login page with email + password, then
read the message list through the Coremail web API (js6
mbox:listMessages) from inside the page. No window is shown. The
profile persists cookies so later checks usually skip sign-in.

This is best-effort: NetEase may demand a slider captcha or SMS
verification for a new device/IP, in which case a clear error is
raised for the UI and the authorization-code route remains available.
The web API list carries subject/sender/date/abstract, which is enough
for verification-code extraction; full bodies are not fetched.
"""
import html
import json
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parseaddr

from mail_manager.gmail_web import GmailWebClient, find_browser
from mail_manager.graph import UpstreamUnavailable
from mail_manager.imap_client import ImapLoginFailed

_TIMEOUT_SECONDS = 90

_LOGIN_URLS = {
    "163.com": "https://mail.163.com/",
    "163.net": "https://mail.163.com/",
    "126.com": "https://mail.126.com/",
    "yeah.net": "https://mail.yeah.net/",
    "188.com": "https://mail.188.com/",
    "vip.163.com": "https://mail.vip.163.com/",
    "vip.126.com": "https://mail.vip.126.com/",
    "qiye.163.com": "https://mail.qiye.163.com/",
}

# Coremail folder ids.
_FOLDER_IDS = {"inbox": 1, "junkemail": 5}

_PAGE_STATE = """
(() => {
  const frame = document.querySelector(
    'iframe[id^="x-URS-iframe"], iframe[src*="reg.163.com"], iframe[src*="dl.reg"]');
  return {
    href: location.href,
    origin: location.origin,
    title: document.title,
    frameSrc: frame ? frame.src : '',
    hasEmail: !!document.querySelector(
      'input[name="email"], input[name="account"], .j-inputtext.dlemail'),
    hasPassword: !!document.querySelector(
      'input[name="password"], input[type="password"]'),
    text: (document.body ? document.body.innerText : '').slice(0, 2000),
  };
})()
"""

_FILL_LOGIN = """
(email, password) => {
  const setValue = (input, value) => {
    if (!input) return false;
    input.focus();
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype, 'value').set;
    setter.call(input, value);
    input.dispatchEvent(new Event('input', {bubbles: true}));
    input.dispatchEvent(new Event('change', {bubbles: true}));
    input.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true}));
    return true;
  };
  const emailInput = document.querySelector(
    'input[name="email"], input[name="account"], .j-inputtext.dlemail');
  const passwordInput = document.querySelector(
    'input[name="password"], .j-inputtext.dlpwd, input[type="password"]');
  if (!emailInput || !passwordInput) return false;
  // The NetEase form appends the domain suffix itself; a full address
  // is accepted and split by the page, but the local part is safest
  // when the suffix selector already matches the account domain.
  setValue(emailInput, email);
  setValue(passwordInput, password);
  const button = document.querySelector(
    '#dologin, .u-loginbtn, button[type="submit"]');
  if (button) { button.click(); return true; }
  return false;
}
"""

_FETCH_LIST = """
(async (fid, limit) => {
  const sidMatch = location.href.match(/[?&]sid=([A-Za-z0-9_-]+)/)
    || document.documentElement.innerHTML.match(/sid=([A-Za-z0-9_-]{8,})/);
  if (!sidMatch) return null;
  const sid = sidMatch[1];
  const xml = '<?xml version="1.0"?><object>'
    + '<int name="fid">' + fid + '</int>'
    + '<string name="order">date</string>'
    + '<boolean name="desc">true</boolean>'
    + '<boolean name="topFirst">false</boolean>'
    + '<int name="start">0</int>'
    + '<int name="limit">' + limit + '</int>'
    + '<boolean name="skipLockedFolders">false</boolean>'
    + '<boolean name="returnTag">true</boolean>'
    + '<boolean name="returnTotal">true</boolean></object>';
  try {
    const response = await fetch(
      location.origin + '/js6/s?sid=' + encodeURIComponent(sid)
        + '&func=mbox:listMessages',
      {
        method: 'POST',
        credentials: 'include',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'var=' + encodeURIComponent(xml),
      });
    if (!response.ok) return null;
    const text = await response.text();
    return text.includes('<object') || text.includes('<array')
      ? text : null;
  } catch (e) {
    return null;
  }
})
"""


def _login_url(email_address):
    domain = (email_address or "").rsplit("@", 1)[-1].casefold()
    return _LOGIN_URLS.get(domain, "https://mail.163.com/")


class NeteaseWebClient:
    def list_messages(self, access_token, folder, limit):
        parts = access_token.split("\0")
        email_address = parts[0]
        password = parts[1] if len(parts) > 1 else ""
        browser = find_browser()
        if not browser:
            raise UpstreamUnavailable(
                "未找到 Chrome/Edge，无法后台登录网易邮箱"
            )
        profile = GmailWebClient._profile_dir(email_address)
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
            cdp = GmailWebClient._connect(profile)
            try:
                return self._run(cdp, email_address, password, folder, limit)
            finally:
                cdp.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    def _run(self, cdp, email_address, password, folder, limit):
        login_url = _login_url(email_address)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Page.navigate", {"url": login_url})
        deadline = time.monotonic() + _TIMEOUT_SECONDS
        submitted_at = None
        went_to_frame = False
        returned_home = False
        while time.monotonic() < deadline:
            time.sleep(1)
            state = cdp.evaluate(_PAGE_STATE)
            if not isinstance(state, dict):
                continue
            href = state.get("href", "")
            text = state.get("text", "")
            # Signed-in webmail carries a sid and the folder tree.
            if "sid=" in href or ("收件箱" in text and "退出" in text):
                messages = self._fetch_list(cdp, folder, limit)
                if messages is not None:
                    print(f"网易网页登录成功 {email_address}", flush=True)
                    return messages[:limit]
            if any(marker in text for marker in (
                "拖动滑块", "请完成验证", "安全验证", "短信验证",
                "请进行验证", "验证码错误",
            )):
                raise ImapLoginFailed(
                    "网易要求滑块/短信验证，后台登录被拦截；"
                    "请改用客户端授权码导入",
                    host="netease-web",
                )
            if submitted_at and any(marker in text for marker in (
                "密码错误", "账号或密码错误", "帐号或密码错误",
                "登录失败", "密码不正确",
            )):
                raise ImapLoginFailed(
                    "网易账号密码错误（后台网页登录被拒）；"
                    "确认导入的是网页登录密码，或改用客户端授权码",
                    host="netease-web",
                )
            # The login form lives in a cross-origin iframe; open it
            # top-level so it can be filled directly.
            frame_src = state.get("frameSrc") or ""
            if frame_src and not went_to_frame and not state.get("hasPassword"):
                went_to_frame = True
                cdp.call("Page.navigate", {"url": frame_src})
                continue
            if state.get("hasEmail") and state.get("hasPassword"):
                if submitted_at is None:
                    filled = cdp.evaluate(
                        f"({_FILL_LOGIN})({json.dumps(email_address)}, "
                        f"{json.dumps(password)})"
                    )
                    if filled:
                        submitted_at = time.monotonic()
                        continue
                elif (
                    not returned_home
                    and time.monotonic() - submitted_at > 8
                ):
                    # Login may have set cookies without redirecting the
                    # top page (the form expected a parent frame). Go
                    # back to webmail; the session should carry over.
                    returned_home = True
                    cdp.call("Page.navigate", {"url": login_url})
                    continue
        raise ImapLoginFailed(
            "网易后台登录超时，可能需要滑块/短信验证；"
            "请改用客户端授权码导入",
            host="netease-web",
        )

    @staticmethod
    def _fetch_list(cdp, folder, limit):
        fid = _FOLDER_IDS.get(folder, 1)
        result = cdp.evaluate(f"({_FETCH_LIST})({fid}, {int(limit)})")
        if not isinstance(result, str):
            return None
        return parse_coremail_list(result)


def _coremail_value(element):
    """Convert a Coremail XML var/object/array node to Python data."""
    if element.tag == "object":
        return {
            child.get("name"): _coremail_value(child)
            for child in element
            if child.get("name")
        }
    if element.tag == "array":
        return [_coremail_value(child) for child in element]
    text = (element.text or "").strip()
    if element.tag == "int":
        try:
            return int(text)
        except ValueError:
            return text
    if element.tag == "boolean":
        return text.casefold() == "true"
    return text


def parse_coremail_list(xml_text):
    """Parse a Coremail mbox:listMessages XML response into messages."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    data = _coremail_value(root)
    items = []
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                items = [item for item in value if isinstance(item, dict)]
                if items:
                    break
    messages = []
    for item in items:
        sender = str(item.get("from") or "")
        sender_address = parseaddr(sender)[1] or sender
        date_value = item.get("date") or item.get("sentDate") or ""
        date = ""
        if isinstance(date_value, int) or (
            isinstance(date_value, str) and date_value.isdigit()
        ):
            timestamp = int(date_value)
            if timestamp > 10_000_000_000:  # milliseconds
                timestamp //= 1000
            date = datetime.fromtimestamp(timestamp, UTC).isoformat()
            date = date.replace("+00:00", "Z")
        elif isinstance(date_value, str):
            date = date_value
        preview = str(
            item.get("abstract") or item.get("summary")
            or item.get("preview") or ""
        )
        messages.append({
            "id": str(item.get("id") or ""),
            "subject": str(item.get("subject") or ""),
            "from": {"emailAddress": {"address": sender_address}},
            "receivedDateTime": date,
            "bodyPreview": preview[:300],
            "body": {
                "contentType": "html",
                "content": "<pre>" + html.escape(preview) + "</pre>",
            },
        })
    return messages
