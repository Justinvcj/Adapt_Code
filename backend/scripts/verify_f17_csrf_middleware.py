"""
Standalone proof for the F-17 CSRF middleware (app/core/csrf.py).
Builds a tiny FastAPI app with ONLY CSRFMiddleware attached (no real
routers/DB/Supabase needed) and drives it with TestClient to prove the
actual blocking behavior, not just read the code.

Run: python backend/scripts/verify_f17_csrf_middleware.py
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.core.csrf import CSRFMiddleware

app = FastAPI()
app.add_middleware(CSRFMiddleware)


@app.post("/api/submit")
def submit():
    return {"ok": True}


@app.post("/api/auth/login")
def login():
    return {"ok": True}


@app.get("/api/mastery")
def mastery():
    return {"ok": True}


client = TestClient(app, raise_server_exceptions=True)

# 1. Attacker's forged cross-site POST: the browser attaches the ambient
#    session cookie automatically (TestClient simulates this by just
#    sending the cookie), but the attacker's page has no way to also send
#    a matching X-CSRF-Token header.
r = client.post("/api/submit", cookies={"adaptcode_session": "victim-jwt", "adaptcode_csrf": "real-token"})
assert r.status_code == 403, f"expected 403 for missing header, got {r.status_code}: {r.text}"
print("PASS: state-changing request with session cookie but NO X-CSRF-Token header -> 403")

# 2. Attacker guesses/sends a wrong header value (can't read the real cookie value cross-origin).
r = client.post(
    "/api/submit",
    cookies={"adaptcode_session": "victim-jwt", "adaptcode_csrf": "real-token"},
    headers={"X-CSRF-Token": "attacker-guess"},
)
assert r.status_code == 403, f"expected 403 for mismatched token, got {r.status_code}: {r.text}"
print("PASS: mismatched X-CSRF-Token header -> 403")

# 3. The legitimate frontend: header matches the cookie (it got both from
#    the same login/me response) -> request proceeds.
r = client.post(
    "/api/submit",
    cookies={"adaptcode_session": "victim-jwt", "adaptcode_csrf": "real-token"},
    headers={"X-CSRF-Token": "real-token"},
)
assert r.status_code == 200, f"expected 200 for matching token, got {r.status_code}: {r.text}"
print("PASS: matching cookie + header -> request proceeds (200)")

# 4. No session cookie at all (not logged in / Bearer-token API client) ->
#    nothing to forge, CSRF check doesn't apply.
r = client.post("/api/submit")
assert r.status_code == 200, f"expected 200 with no session cookie, got {r.status_code}: {r.text}"
print("PASS: no adaptcode_session cookie present -> CSRF check skipped")

# 5. Login itself is exempt (it's what ISSUES the cookie pair) even if a
#    stale session cookie happens to be present from a previous login.
r = client.post("/api/auth/login", cookies={"adaptcode_session": "stale-jwt"})
assert r.status_code == 200, f"expected login to be exempt, got {r.status_code}: {r.text}"
print("PASS: /api/auth/login is exempt even with a session cookie present")

# 6. GET requests are never subject to CSRF (no state change).
r = client.get("/api/mastery", cookies={"adaptcode_session": "victim-jwt"})
assert r.status_code == 200, f"expected GET to be unaffected, got {r.status_code}: {r.text}"
print("PASS: GET requests are unaffected regardless of cookies")

print("\nALL ASSERTIONS PASSED")
