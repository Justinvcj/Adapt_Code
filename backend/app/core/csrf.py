"""
F-17: CSRF protection for the cookie-authenticated API.

adaptcode_session is SameSite=None in production because the frontend
(adapt-code.vercel.app) and the API (*.a.run.app) are different sites — a
genuinely same-origin cookie would need moving off the locked Vercel +
Cloud Run split (see CLAUDE.md). SameSite=None means the browser attaches
the session cookie to state-changing cross-site requests too, which is
exactly the CSRF primitive: a malicious page can make the victim's browser
POST to our API with their session cookie attached.

The mitigation is a synchronizer / double-submit token (see
app/routers/auth.py's _set_csrf_cookie, _new_csrf_token, _sync_csrf_token):
login, OAuth callback, refresh, and /me each hand back a `csrf_token` in
the JSON body AND set the same value as a separate, readable
adaptcode_csrf cookie. The frontend caches the token in memory
(frontend/src/lib/api.ts) and echoes it as the X-CSRF-Token header on
every state-changing call. This middleware requires that header to equal
the adaptcode_csrf cookie's current value whenever a request both (a)
changes state and (b) carries an adaptcode_session cookie. A third-party
page riding the ambient session cookie has no way to read either the
cookie's value or the token handed back in a JSON body it can't see
(blocked by the same cross-origin policy that makes CSRF a problem in the
first place), so it can't produce a matching header.

Requests that don't carry a session cookie at all (not yet logged in, or
using the Authorization: Bearer path instead of the cookie — see
core/dependencies.py's get_current_user) are exempt: there's no ambient
credential for a forged cross-site request to ride in that case, and the
handful of endpoints that establish the session in the first place
(login/register/supabase-callback/refresh) by definition run before a
session cookie exists yet.
"""
import hmac
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from fastapi import Request

SESSION_COOKIE_NAME = "adaptcode_session"
CSRF_COOKIE_NAME = "adaptcode_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Endpoints that legitimately run before a CSRF cookie can exist (they're
# what ISSUES the session + CSRF cookie pair in the first place).
_EXEMPT_PATHS = {
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/supabase-callback",
    "/api/auth/refresh",
}


class CSRFMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if (
            request.method in STATE_CHANGING_METHODS
            and request.url.path.startswith("/api/")
            and request.url.path not in _EXEMPT_PATHS
            and SESSION_COOKIE_NAME in request.cookies
        ):
            cookie_token = request.cookies.get(CSRF_COOKIE_NAME, "")
            header_token = request.headers.get(CSRF_HEADER_NAME, "")
            if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
                return JSONResponse({"detail": "CSRF token missing or invalid."}, status_code=403)
        return await call_next(request)
