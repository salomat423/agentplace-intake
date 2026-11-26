"""Run the four required scenarios against a running intake service and print a table.

    python scripts/smoke.py https://your-host  [--key API_KEY]   (or set INTAKE_API_KEY)

Exit code 0 only if every scenario returns the expected status. Each run uses a fresh
customer email, so it can be repeated against the same deployment.
"""
import argparse
import os
import sys
import uuid
from datetime import datetime, timedelta

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import catalog  # noqa: E402


def slot(hour=11, days_ahead=3):
    d = datetime.now(catalog.TZ).date() + timedelta(days=days_ahead)
    while d.weekday() not in catalog.OPEN_DAYS:
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, hour, tzinfo=catalog.TZ).isoformat()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("--key", default=os.environ.get("INTAKE_API_KEY", ""))
    a = ap.parse_args()
    run = uuid.uuid4().hex[:6]
    c = httpx.Client(base_url=a.base_url.rstrip("/"), timeout=20,
                     headers={"Authorization": f"Bearer {a.key}"} if a.key else {})
    good = {"service_id": "mens_haircut", "name": "Smoke Test", "email": f"smoke+{run}@example.com",
            "preferred_time": slot()}
    rows, ok = [], True

    def check(name, resp, expect, note=""):
        nonlocal ok
        passed = resp.status_code == expect
        ok &= passed
        b = resp.json()
        detail = note or b.get("request_id") or b.get("error", "")
        rows.append((("PASS" if passed else "FAIL"), name, f"{resp.status_code} (want {expect})", detail))
        return b

    first = check("1. successful submission", c.post("/v1/requests", json=good, headers={"Idempotency-Key": f"{run}-a"}), 201)
    b = check("2. incomplete data", c.post("/v1/requests", json={"service_id": "mens_haircut", "name": "Smoke Test"}), 422)
    rows[-1] = rows[-1][:3] + ("missing: " + ", ".join(f["field"] for f in b.get("fields", [])),)
    rep = check("3a. repeat, same key", c.post("/v1/requests", json=good, headers={"Idempotency-Key": f"{run}-a"}), 200)
    rep2 = check("3b. repeat, new key", c.post("/v1/requests", json=good, headers={"Idempotency-Key": f"{run}-b"}), 200)
    same = rep.get("request_id") == rep2.get("request_id") == first.get("request_id")
    ok &= same
    rows.append(("PASS" if same else "FAIL", "3c. one request, not three", "", first.get("request_id", "")))
    check("4. unavailable service", c.post("/v1/requests", json={**good, "service_id": "keratin_treatment"}), 409)

    w = max(len(r[1]) for r in rows)
    for r in rows:
        print(f"{r[0]}  {r[1]:<{w}}  {r[2]:<16} {r[3]}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
