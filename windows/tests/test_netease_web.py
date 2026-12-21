from mail_manager.netease_web import _login_url, parse_coremail_list


SAMPLE_XML = """<?xml version="1.0"?>
<object>
  <string name="code">S_OK</string>
  <array name="var">
    <object>
      <string name="id">123:1tbi</string>
      <int name="fid">1</int>
      <string name="from">OpenAI &lt;noreply@openai.com&gt;</string>
      <string name="subject">Your verification code</string>
      <int name="date">1797480000</int>
      <string name="abstract">Your verification code is 654321</string>
      <boolean name="read">false</boolean>
    </object>
    <object>
      <string name="id">122:1tbi</string>
      <int name="fid">1</int>
      <string name="from">news@example.com</string>
      <string name="subject">Hello</string>
      <int name="date">1797470000</int>
      <string name="abstract">Weekly news</string>
      <boolean name="read">true</boolean>
    </object>
  </array>
  <int name="total">2</int>
</object>
"""


def test_parse_coremail_list():
    messages = parse_coremail_list(SAMPLE_XML)

    assert len(messages) == 2
    first = messages[0]
    assert first["id"] == "123:1tbi"
    assert first["subject"] == "Your verification code"
    assert first["from"]["emailAddress"]["address"] == "noreply@openai.com"
    assert "654321" in first["bodyPreview"]
    assert first["receivedDateTime"].endswith("Z")
    assert messages[1]["from"]["emailAddress"]["address"] == "news@example.com"


def test_parse_coremail_list_rejects_garbage():
    assert parse_coremail_list("not xml") == []
    assert parse_coremail_list("<object></object>") == []


def test_login_url_by_domain():
    assert _login_url("a@126.com") == "https://mail.126.com/"
    assert _login_url("a@163.com") == "https://mail.163.com/"
    assert _login_url("a@yeah.net") == "https://mail.yeah.net/"
    assert _login_url("a@188.com") == "https://mail.188.com/"
    assert _login_url("a@vip.163.com") == "https://mail.vip.163.com/"
