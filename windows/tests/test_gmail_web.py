from mail_manager.gmail_web import parse_atom_feed

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Your verification code</title>
    <summary>Your code is 123456</summary>
    <author><name>OpenAI</name><email>noreply@openai.com</email></author>
    <issued>2026-12-16T00:00:00Z</issued>
    <id>tag:gmail.google.com,2004:123</id>
  </entry>
</feed>"""


def test_parse_atom_feed():
    messages = parse_atom_feed(FEED)
    assert len(messages) == 1
    assert messages[0]["subject"] == "Your verification code"
    assert messages[0]["from"]["emailAddress"]["address"] == "noreply@openai.com"
    assert "123456" in messages[0]["bodyPreview"]


def test_parse_atom_feed_invalid():
    assert parse_atom_feed("not xml") == []
