#!/usr/bin/env python3
"""Check accounts whose refresh tokens are outlook.office.com-scoped
(IMAP/EWS/Outlook REST) rather than Microsoft Graph-scoped.

For each account: refresh with Mail.ReadWrite scope, save the rotated
refresh token back via import, list recent inbox senders via Outlook
REST v2, and update the bound flag (OpenAI sender present).
Prints counts and non-ok emails only; never credential values.
"""
import json
import time
from pathlib import Path

import requests

APP_DIR = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:5000"
SCOPE = "offline_access https://outlook.office.com/Mail.ReadWrite"


def main() -> None:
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

    accounts = s.get(f"{BASE}/api/accounts", timeout=30).json()
    print(f"checking {len(accounts)} accounts via Outlook REST...", flush=True)
    results = {"bound": [], "unbound": [], "token_invalid": [], "error": []}
    for i, acc in enumerate(accounts, 1):
        email = acc["email"]
        try:
            cred = s.post(f"{BASE}/api/accounts/{acc['id']}/reveal",
                          headers=headers, timeout=30).json()
            tr = requests.post(
                "https://login.microsoftonline.com/consumers/oauth2/v2.0/token",
                data={"client_id": cred["clientId"], "grant_type": "refresh_token",
                      "refresh_token": cred["refreshToken"], "scope": SCOPE},
                timeout=(5, 30))
            j = tr.json()
            if tr.status_code != 200:
                desc = (j.get("error_description") or "").split(":")[-1].strip()
                results["token_invalid"].append(
                    f"{email} ({j.get('error')} {j.get('error_codes')}: {desc[:80]})")
                print(f"[{i}/{len(accounts)}] {email}: TOKEN INVALID "
                      f"{j.get('error_codes')}", flush=True)
                continue
            # Save rotated refresh token (also resets token_valid=TRUE)
            if j.get("refresh_token") and j["refresh_token"] != cred["refreshToken"]:
                cred = dict(cred, refreshToken=j["refresh_token"])
                s.post(f"{BASE}/api/accounts/import", json={"accounts": [cred]},
                       headers=headers, timeout=30).raise_for_status()
            mr = requests.get(
                "https://outlook.office365.com/api/v2.0/me/mailFolders/inbox/messages",
                params={"$top": 100, "$orderby": "ReceivedDateTime desc",
                        "$select": "Subject,From,ReceivedDateTime"},
                headers={"Authorization": f"Bearer {j['access_token']}"},
                timeout=(5, 30))
            if mr.status_code != 200:
                results["error"].append(f"{email} (mail HTTP {mr.status_code})")
                print(f"[{i}/{len(accounts)}] {email}: mail HTTP {mr.status_code}",
                      flush=True)
                continue
            senders = []
            for m in mr.json().get("value", []):
                addr = ((m.get("From") or {}).get("EmailAddress") or {}).get("Address", "")
                senders.append(addr.casefold())
            bound = any(a.rsplit("@", 1)[-1] == "openai.com"
                        or a.rsplit("@", 1)[-1].endswith(".openai.com")
                        for a in senders if "@" in a)
            s.patch(f"{BASE}/api/accounts/{acc['id']}", json={"bound": bound},
                    headers=headers, timeout=30).raise_for_status()
            results["bound" if bound else "unbound"].append(email)
            print(f"[{i}/{len(accounts)}] {email}: ok, {len(senders)} msgs, "
                  f"{'BOUND' if bound else 'unbound'}", flush=True)
        except Exception as e:  # noqa: BLE001
            results["error"].append(f"{email} ({type(e).__name__})")
            print(f"[{i}/{len(accounts)}] {email}: error {type(e).__name__}",
                  flush=True)
        time.sleep(0.3)

    after = s.get(f"{BASE}/api/accounts", timeout=30).json()
    s.post(f"{BASE}/api/logout", headers=headers, timeout=30)
    print("\nSUMMARY " + json.dumps({k: len(v) for k, v in results.items()}))
    print(f"db state: total={len(after)} "
          f"bound={sum(1 for a in after if a['bound'])} "
          f"tokenValid={sum(1 for a in after if a['tokenValid'])}")
    for key in ("bound", "token_invalid", "error"):
        if results[key]:
            print(f"{key}:")
            for email in results[key]:
                print(f"  {email}")


if __name__ == "__main__":
    main()
