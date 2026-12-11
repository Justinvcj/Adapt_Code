#!/usr/bin/env python3
"""Ad-hoc resume pass (2026-12-10) for the specific set of problem_ids listed
in remaining_ids.json -- the rows still needing a healthy (accepted/
wrong_answer) Java verdict after combining results from two separate QA
accounts (qa_full_catalog.py's run + an earlier qa_resume_catalog.py run),
to avoid re-testing (and burning daily-quota on) rows already confirmed
healthy. See fix_java_function_starters.py / fix_corrupted_test_data.py for
the underlying fixes being verified.
"""
from __future__ import annotations

import json
import os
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
LANGUAGE = os.environ.get("QA_LANGUAGE", "java")
DELAY = float(os.environ.get("QA_DELAY", "5.0"))
RETRIES = int(os.environ.get("QA_RETRIES", "2"))
RETRY_BACKOFF = float(os.environ.get("QA_RETRY_BACKOFF", "10.0"))
REQUEST_TIMEOUT = float(os.environ.get("QA_REQUEST_TIMEOUT", "20.0"))
IDS_FILE = Path(os.environ.get("QA_IDS_FILE", str(HERE / "remaining_ids.json")))
REPORT_PATH = Path(os.environ.get("QA_REPORT", str(HERE / "qa_remaining_report.json")))

HEALTHY = {"accepted", "wrong_answer"}


def main() -> int:
    ids = json.loads(IDS_FILE.read_text(encoding="utf-8"))
    print(f"{len(ids)} problem_ids to resume.", flush=True)

    sb = get_supabase_admin()
    rows = sb.table("problems").select("problem_id,title,starter_code").in_("problem_id", ids).execute().data or []
    by_id = {r["problem_id"]: r for r in rows}
    print(f"Fetched {len(rows)} matching rows from DB.", flush=True)

    session = requests.Session()
    login_resp = session.post(
        f"{API_BASE}/api/auth/login",
        json={"email": QA_EMAIL, "password": QA_PASSWORD},
        timeout=REQUEST_TIMEOUT,
    )
    if login_resp.status_code != 200:
        print(f"LOGIN FAILED: {login_resp.status_code} {login_resp.text[:400]}", flush=True)
        return 1
    csrf_token = login_resp.json().get("csrf_token")
    if not csrf_token:
        print("LOGIN OK but no csrf_token in response body.", flush=True)
        return 1
    session.headers["X-CSRF-Token"] = csrf_token
    print("Logged in OK.", flush=True)

    results = []
    counts: dict = {}
    persistent_failures = []

    for i, pid in enumerate(ids, 1):
        row = by_id.get(pid)
        if not row:
            results.append({"problem_id": pid, "error": "not found in DB"})
            continue
        title = row["title"]
        code = (row.get("starter_code") or {}).get(LANGUAGE)
        if not code:
            results.append({"problem_id": pid, "title": title, "error": f"no {LANGUAGE} starter_code"})
            continue

        attempts = []
        final = None
        for attempt in range(RETRIES + 1):
            try:
                resp = session.post(
                    f"{API_BASE}/api/submit",
                    json={
                        "problem_id": pid, "code": code, "language": LANGUAGE,
                        "compile_error_count": 0, "time_on_task_seconds": 5,
                        "hint_used": False, "attempt_count": 1,
                    },
                    timeout=REQUEST_TIMEOUT,
                )
            except Exception as exc:
                attempts.append({"attempt": attempt, "error": f"request exception: {exc}"})
                final = "request_exception"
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
                    break

            if attempt < RETRIES:
                time.sleep(RETRY_BACKOFF)

        results.append({"title": title, "problem_id": pid, "final": final, "attempts": attempts})
        counts[final] = counts.get(final, 0) + 1
        if final not in HEALTHY:
            persistent_failures.append({"title": title, "problem_id": pid, "attempts": attempts})

        print(f"[{i}/{len(ids)}] {title}: {final}", flush=True)
        time.sleep(DELAY)

    REPORT_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nWrote report to {REPORT_PATH}", flush=True)
    print("=== FINAL COUNTS ===", flush=True)
    print(json.dumps(counts, indent=2), flush=True)
    print(f"\n=== {len(persistent_failures)} PERSISTENT FAILURES ===", flush=True)
    for r in persistent_failures:
        print(json.dumps(r), flush=True)

    return 0 if not persistent_failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
