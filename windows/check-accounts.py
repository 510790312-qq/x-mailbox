#!/usr/bin/env python3
"""Check token validity + OpenAI-bound status for all local accounts.

Checks one account at a time via POST /api/accounts/check-bound so a single
invalid token doesn't fail the whole batch. Prints counts and the emails
in each non-ok category; never prints credential values.
"""
import json
import time
from pathlib import Path

import requests

APP_DIR = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:5000"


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
    print(f"checking {len(accounts)} accounts...", flush=True)
    results = {"bound": [], "unbound": [], "token_invalid": [], "error": []}
    for i, acc in enumerate(accounts, 1):
        email = acc["email"]
        try:
            r = s.post(f"{BASE}/api/accounts/check-bound",
                       json={"ids": [acc["id"]]}, headers=headers, timeout=90)
            if r.status_code == 200:
                bound = r.json()[0]["bound"]
                results["bound" if bound else "unbound"].append(email)
                status = "bound" if bound else "ok-unbound"
            elif r.status_code == 409 and "token invalid" in r.text:
                results["token_invalid"].append(email)
                status = "TOKEN INVALID"
            else:
                results["error"].append(f"{email} (HTTP {r.status_code}: {r.text[:80]})")
                status = f"error HTTP {r.status_code}"
        except requests.RequestException as e:
            results["error"].append(f"{email} ({type(e).__name__})")
            status = f"error {type(e).__name__}"
        print(f"[{i}/{len(accounts)}] {email}: {status}", flush=True)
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
