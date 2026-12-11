#!/usr/bin/env python3
"""Resume/retry pass for qa_full_catalog.py (2026-12-10).

The first full pass (qa_full_catalog.py) was interrupted when its session
ended partway through (408/473 submitted) and showed a persistent ~32%
"Runtime Error" rate that didn't correlate with parameter count, problem
age, or any other obvious pattern - including on rows re-verified correct
by hand earlier (e.g. Maximum Depth of Binary Tree graded Accepted with a
real solution, then came back Runtime Error here with the exact same
unmodified stub). That inconsistency on the *same* problem is the key signal:
it points at infrastructure flakiness (the single remote Piston EC2 instance
over Tailscale, under load from a rapid run of submissions) rather than a
reintroduced code/data bug.

This script re-targets only what still needs resolving - problems with no
"healthy" (Wrong Answer or Accepted) result yet from the first pass - and,
critically, retries each one in-process up to RETRIES extra times before
giving up, which is exactly what tells transient flakiness (resolves on
retry) apart from a real, reproducible bug (fails the same way every time).
Paced slower than the first pass to reduce load on Piston.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

ENV_FILE = BACKEND / ".env"
if ENV_FILE.exists():
    with ENV_FILE.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if k not in os.environ:
                os.environ[k] = v

from app.core.database import get_supabase_admin  # noqa: E402

API_BASE = os.environ["API_BASE"].rstrip("/")
QA_EMAIL = os.environ["QA_EMAIL"]
QA_PASSWORD = os.environ["QA_PASSWORD"]
PRIOR_STUDENT_ID = os.environ["PRIOR_STUDENT_ID"]
PRIOR_CUTOFF = os.environ["PRIOR_CUTOFF"]  # e.g. "2026-12-09 15:00:00+00"
LANGUAGE = os.environ.get("QA_LANGUAGE", "python")
DELAY = float(os.environ.get("QA_DELAY", "5.0"))
RETRIES = int(os.environ.get("QA_RETRIES", "2"))
RETRY_BACKOFF = float(os.environ.get("QA_RETRY_BACKOFF", "8.0"))
REPORT_PATH = Path(os.environ.get("QA_REPORT", str(HERE / "qa_resume_report.json")))

HEALTHY = {"accepted", "wrong_answer"}


def slugify(title: str) -> str:
    s = (title or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def fetch_targets(sb) -> list:
    """Every problem with no Wrong Answer / Accepted result yet in the prior run."""
    all_rows = []
    page, offset = 500, 0
    while True:
        res = sb.table("problems").select("problem_id,title,starter_code").order("title").range(offset, offset + page - 1).execute()
        data = res.data or []
        all_rows.extend(data)
        if len(data) < page:
            break
        offset += page

    ok_res = (
        sb.table("session_events")
        .select("problem_id,final_verdict,timestamp")
        .eq("student_id", PRIOR_STUDENT_ID)
        .gte("timestamp", PRIOR_CUTOFF)
        .execute()
    )
    ok_ids = {
        r["problem_id"] for r in (ok_res.data or [])
        if r.get("final_verdict") in ("Wrong Answer", "Accepted")
    }
    return [r for r in all_rows if r["problem_id"] not in ok_ids]


def main() -> int:
    sb = get_supabase_admin()
    rows = fetch_targets(sb)
    print(f"{len(rows)} problems still need a healthy result.")
    limit = int(os.environ["QA_LIMIT"]) if os.environ.get("QA_LIMIT") else None
    if limit:
        rows = rows[:limit]
        print(f"QA_LIMIT set - testing only {len(rows)}.")

    session = requests.Session()
    login_resp = session.post(
        f"{API_BASE}/api/auth/login",
        json={"email": QA_EMAIL, "password": QA_PASSWORD},
        timeout=20,
    )
    if login_resp.status_code != 200:
        print(f"LOGIN FAILED: {login_resp.status_code} {login_resp.text[:400]}")
        return 1
    csrf_token = login_resp.json().get("csrf_token")
    if not csrf_token:
        print("LOGIN OK but no csrf_token in response body — can't submit anything.")
        return 1
    session.headers["X-CSRF-Token"] = csrf_token
    print("Logged in OK.")

    results = []
    counts: dict = {}
    persistent_failures = []

    for i, row in enumerate(rows, 1):
        title = row["title"]
        slug = slugify(title)
        code = (row.get("starter_code") or {}).get(LANGUAGE)
        if not code:
            results.append({"title": title, "slug": slug, "error": f"no {LANGUAGE} starter_code"})
            counts["no_starter"] = counts.get("no_starter", 0) + 1
            continue

        attempts = []
        final = None
        for attempt in range(RETRIES + 1):
            try:
                resp = session.post(
                    f"{API_BASE}/api/submit",
                    json={
                        "problem_id": slug, "code": code, "language": LANGUAGE,
                        "compile_error_count": 0, "time_on_task_seconds": 5,
                        "hint_used": False, "attempt_count": 1,
                    },
                    timeout=30,
                )
            except Exception as exc:
                attempts.append({"attempt": attempt, "error": f"request exception: {exc}"})
                time.sleep(RETRY_BACKOFF)
                continue

            if resp.status_code != 200:
                attempts.append({"attempt": attempt, "http_status": resp.status_code, "body": resp.text[:300]})
                final = f"http_{resp.status_code}"
            else:
                data = resp.json()
                verdict = data.get("verdict", "unknown")
                attempts.append({"attempt": attempt, "verdict": verdict})
                final = verdict
                if verdict in HEALTHY:
                    break  # resolved - no need to retry further

            if attempt < RETRIES:
                time.sleep(RETRY_BACKOFF)

        results.append({"title": title, "slug": slug, "final": final, "attempts": attempts})
        counts[final] = counts.get(final, 0) + 1
        if final not in HEALTHY:
            persistent_failures.append({"title": title, "slug": slug, "attempts": attempts})

        if i % 10 == 0 or i == len(rows):
            print(f"[{i}/{len(rows)}] counts so far: {counts}")

        time.sleep(DELAY)

    REPORT_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nWrote full report to {REPORT_PATH}")
    print("\n=== FINAL COUNTS (after retries) ===")
    print(json.dumps(counts, indent=2))

    print(f"\n=== {len(persistent_failures)} PERSISTENT FAILURES (failed on every attempt) ===")
    for r in persistent_failures:
        print(json.dumps(r))

    return 0 if not persistent_failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
