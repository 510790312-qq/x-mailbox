#!/usr/bin/env python3
"""Import mailbox accounts into the local xiaopingguo instance.

Usage: .venv/bin/python import-accounts.py <file.txt|file.jsonl>
Parses the same formats as the web UI, logs in with .env ACCESS_PASSWORD,
imports via the API, and prints only counts (never credential values).
"""
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

import requests

APP_DIR = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:5000"
FIELDS = ("email", "password", "clientId", "refreshToken")


EMAIL_RE = re.compile(r"^[^\s@|]+@[^\s@|]+\.[^\s@|]+$")
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
HEADER_ALIASES = {
    "email": ["email", "mail", "邮箱", "邮箱账号", "邮箱地址", "账号", "帐号", "用户名", "outlook", "微软账号"],
    "password": ["password", "pass", "pwd", "密码", "邮箱密码", "账号密码", "授权码", "客户端授权码", "网易授权码"],
    "clientId": ["clientid", "client", "客户端id", "客户端", "应用id", "appid"],
    "refreshToken": ["refreshtoken", "refresh", "token", "刷新令牌", "令牌"],
    "clientSecret": ["clientsecret", "secret", "客户端密钥", "密钥"],
    "recoveryEmail": ["recoveryemail", "recovery", "恢复邮箱", "辅助邮箱", "备用邮箱"],
}


def _split_line(line: str) -> list[str]:
    if "\t" in line:
        parts = line.split("\t")
    elif "----" in line:
        parts = line.split("----")
    elif "|" in line:
        parts = line.split("|")
    elif ";" in line:
        parts = line.split(";")
    elif "," in line:
        parts = next(csv.reader([line]))
    else:
        parts = line.split()
    return [p.strip().strip('"').strip() for p in parts]


def _header_mapping(fields: list[str]):
    mapping = {}
    for index, field in enumerate(fields):
        key = re.sub(r"[\s_-]+", "", field.lower())
        for name, aliases in HEADER_ALIASES.items():
            normalized = [re.sub(r"[\s_-]+", "", a.lower()) for a in aliases]
            if key in normalized and name not in mapping:
                mapping[name] = index
    return mapping if "email" in mapping and len(mapping) >= 2 else None


def _record_from_fields(fields: list[str]) -> dict:
    clean = [f for f in fields if f]
    email_i = next((i for i, f in enumerate(clean) if EMAIL_RE.match(f)), -1)
    recovery_i = next(
        (i for i, f in enumerate(clean)
         if i != email_i and EMAIL_RE.match(f)), -1)
    if email_i >= 0 and recovery_i >= 0:
        password_i = next(
            (i for i, f in enumerate(clean)
             if i not in (email_i, recovery_i) and not f.isdigit()), -1)
        if password_i >= 0:
            return {
                "email": clean[email_i],
                "password": clean[password_i],
                "clientId": "",
                "refreshToken": "",
                "recoveryEmail": clean[recovery_i],
            }
    domain = clean[email_i].rsplit("@", 1)[-1].lower() if email_i >= 0 else ""
    if domain in {"163.com", "126.com", "yeah.net", "188.com",
                  "vip.163.com", "vip.126.com", "163.net"}:
        password_i = next(
            (i for i in range(len(clean)) if i not in (email_i, recovery_i)), -1)
        if password_i >= 0:
            record = {
                "email": clean[email_i],
                "password": clean[password_i],
                "clientId": "",
                "refreshToken": "",
            }
            if recovery_i >= 0:
                record["recoveryEmail"] = clean[recovery_i]
            return record
    if len(clean) == 2 and email_i >= 0:
        return {
            "email": clean[email_i],
            "password": clean[1 - email_i],
            "clientId": "",
            "refreshToken": "",
        }
    google_i = next(
        (i for i, f in enumerate(clean)
         if f.lower().endswith(".apps.googleusercontent.com")), -1)
    secret_i = next((i for i, f in enumerate(clean) if f.startswith("GOCSPX-")), -1)
    gmail_token_i = next((i for i, f in enumerate(clean) if f.startswith("1//")), -1)
    if email_i >= 0 and google_i >= 0 and gmail_token_i >= 0:
        used = {email_i, google_i, gmail_token_i, secret_i}
        password_i = next(
            (i for i, f in enumerate(clean) if i not in used and not f.isdigit()), -1)
        record = {
            "email": clean[email_i],
            "password": clean[password_i] if password_i >= 0 else "",
            "clientId": clean[google_i],
            "refreshToken": clean[gmail_token_i],
        }
        if secret_i >= 0:
            record["clientSecret"] = clean[secret_i]
        return record
    uuid_i = next((i for i, f in enumerate(clean) if UUID_RE.match(f)), -1)
    token_i, token_len = -1, 39
    for i, f in enumerate(clean):
        if i not in (email_i, uuid_i) and len(f) > token_len:
            token_i, token_len = i, len(f)
    if email_i >= 0 and uuid_i >= 0 and token_i >= 0:
        password_i = next(
            (i for i, f in enumerate(clean)
             if i not in (email_i, uuid_i, token_i) and not f.isdigit()),
            -1,
        )
        if password_i >= 0:
            return {
                "email": clean[email_i],
                "password": clean[password_i],
                "clientId": clean[uuid_i],
                "refreshToken": clean[token_i],
            }
    if len(clean) == 4 and email_i == 0:
        return dict(zip(FIELDS, clean))
    raise ValueError("cannot identify email/password/clientId/refreshToken columns")


def parse(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig")
    accounts, errors = [], []
    mapping = None
    first = True
    for i, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or set(line) == {"-"}:
            continue
        try:
            if line.startswith("{"):
                record = json.loads(line)
                account = {f: record[f] for f in FIELDS}
                if record.get("clientSecret"):
                    account["clientSecret"] = record["clientSecret"]
            else:
                fields = _split_line(line)
                if first:
                    mapping = _header_mapping(fields)
                    if mapping:
                        required = (
                            list(FIELDS)
                            if "clientId" in mapping or "refreshToken" in mapping
                            else ["email", "password"]
                        )
                        missing = [f for f in required if f not in mapping]
                        if missing:
                            raise ValueError(f"header missing columns: {missing}")
                        first = False
                        continue
                if mapping:
                    account = {
                        f: fields[mapping[f]] if f in mapping else ""
                        for f in FIELDS
                    }
                    if "clientSecret" in mapping:
                        account["clientSecret"] = fields[mapping["clientSecret"]]
                    if "recoveryEmail" in mapping:
                        account["recoveryEmail"] = fields[mapping["recoveryEmail"]]
                else:
                    account = _record_from_fields(fields)
            first = False
            if not all(isinstance(account[f], str) for f in FIELDS):
                raise ValueError("fields must be strings")
            if "clientSecret" in account and not isinstance(
                account["clientSecret"], str
            ):
                raise ValueError("fields must be strings")
            if not account["email"].strip():
                raise ValueError("empty required field")
            if bool(account["clientId"].strip()) != bool(
                account["refreshToken"].strip()
            ):
                raise ValueError("clientId/refreshToken must come together")
            if not account["clientId"].strip() and not account["password"]:
                raise ValueError("empty required field")
            accounts.append(account)
        except Exception as e:  # noqa: BLE001 - report line only, no content
            errors.append(f"line {i}: {e}")
    if errors:
        print("PARSE ERRORS:\n" + "\n".join(errors))
        sys.exit(1)
    if not accounts:
        print("No accounts found in file")
        sys.exit(1)
    return accounts



def main() -> None:
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    accounts = parse(Path(sys.argv[1]))
    emails = [a["email"].strip().casefold() for a in accounts]
    dupes = [e for e, n in Counter(emails).items() if n > 1]
    domains = Counter(e.rsplit("@", 1)[-1] for e in emails if "@" in e)
    print(f"parsed: {len(accounts)} accounts, domains={dict(domains)}, "
          f"duplicate emails in file: {len(dupes)}")

    env = dict(
        line.strip().split("=", 1)
        for line in (APP_DIR / ".env").read_text().splitlines() if "=" in line
    )
    s = requests.Session()
    headers = {"Origin": BASE}
    r = s.post(f"{BASE}/api/login", json={"password": env["ACCESS_PASSWORD"]},
               headers=headers, timeout=30)
    r.raise_for_status()
    headers["X-CSRF-Token"] = r.json()["csrfToken"]

    before = len(s.get(f"{BASE}/api/accounts", timeout=30).json())
    imported = 0
    for start in range(0, len(accounts), 500):
        chunk = accounts[start:start + 500]
        r = s.post(f"{BASE}/api/accounts/import", json={"accounts": chunk},
                   headers=headers, timeout=60)
        if r.status_code != 200:
            print(f"import failed: HTTP {r.status_code} {r.text[:200]}")
            sys.exit(1)
        imported += r.json().get("imported", len(chunk))
    after_list = s.get(f"{BASE}/api/accounts", timeout=30).json()
    print(f"imported: {imported}, accounts before={before}, after={len(after_list)}")
    s.post(f"{BASE}/api/logout", headers=headers, timeout=30)


if __name__ == "__main__":
    main()
