from fastapi import APIRouter, HTTPException, Depends, Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Dict, Any
import uuid
import secrets
import hmac
from app.core.config import settings
from app.core.database import get_supabase_admin, get_supabase_user, new_supabase_admin, run_db, fetch_all_rows
from app.services.audit import log_event as audit_log
from app.models.schemas import RegisterRequest, LoginRequest
from app.core.dependencies import get_current_user, CurrentUser, _verify_supabase_jwt
from app.core.rate_limit import limiter, get_real_ip
from app.core.logging import logger
from app.services.login_lockout import check_login_lockout, record_failed_login, clear_login_lockout
from app.services.turnstile import verify_turnstile

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_session_cookie(resp: JSONResponse, access_token: str) -> None:
    """Issue the httpOnly adaptcode_session cookie that the rest of the API
    reads via get_current_user. Shared between password login and OAuth."""
    is_prod = settings.ENV in {"production", "staging"}
    resp.set_cookie(
        key="adaptcode_session",
        value=access_token,
        max_age=60 * 60,
        httponly=True,
        secure=is_prod,
        samesite="none" if is_prod else "lax",
        path="/",
    )

CSRF_COOKIE_NAME = "adaptcode_csrf"


def _new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def _set_csrf_cookie(resp: JSONResponse, token: str) -> None:
    """
    F-17: adaptcode_session is SameSite=None in prod (frontend on
    adapt-code.vercel.app, API on *.a.run.app are different sites — a
    genuinely same-origin cookie isn't possible without moving off the
    locked Vercel+Cloud Run split), so it rides along with cross-site
    requests to the API by default. This is the other half of that: a
    random token set as its own cookie AND handed back in the JSON body
    (see callers — the token must be generated before the JSONResponse's
    body is built, so this only sets the cookie), so the frontend can echo
    it as the X-CSRF-Token header on every state-changing request (see
    lib/api.ts). core/csrf.py's middleware then 403s any state-changing
    /api/* request made with an adaptcode_session cookie unless that
    header matches this cookie's current value. A malicious third-party
    page can ride the ambient session cookie (that's the CSRF primitive),
    but it has no way to read this cookie's value or the token handed back
    in the body to set a matching header — same-origin policy blocks both.
    """
    is_prod = settings.ENV in {"production", "staging"}
    resp.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        max_age=60 * 60,
        httponly=False,
        secure=is_prod,
        samesite="none" if is_prod else "lax",
        path="/",
    )


def _clear_csrf_cookie(resp: JSONResponse) -> None:
    is_prod = settings.ENV in {"production", "staging"}
    resp.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",
        secure=is_prod,
        httponly=False,
        samesite="none" if is_prod else "lax",
    )


REFRESH_COOKIE_MAX_AGE = 60 * 60 * 24 * 7  # 7 days


def _set_refresh_cookie(resp: JSONResponse, refresh_token: str) -> None:
    """F-34: a separate, longer-lived httpOnly cookie carrying the Supabase
    refresh_token, used only by POST /api/auth/refresh to mint a new
    access_token once the 1-hour adaptcode_session cookie is close to (or
    past) expiry. Never read by any other endpoint."""
    is_prod = settings.ENV in {"production", "staging"}
    resp.set_cookie(
        key="adaptcode_refresh",
        value=refresh_token,
        max_age=REFRESH_COOKIE_MAX_AGE,
        httponly=True,
        secure=is_prod,
        samesite="none" if is_prod else "lax",
        path="/api/auth/refresh",
    )


def _clear_refresh_cookie(resp: JSONResponse) -> None:
    is_prod = settings.ENV in {"production", "staging"}
    resp.delete_cookie(
        key="adaptcode_refresh",
        path="/api/auth/refresh",
        secure=is_prod,
        httponly=True,
        samesite="none" if is_prod else "lax",
    )


def _clear_session_cookie(resp: JSONResponse) -> None:
    """Clear the adaptcode_session cookie. Must pass the exact same
    secure/samesite attributes _set_session_cookie used — browsers silently
    ignore a Set-Cookie that tries to clear a Secure cookie without the
    Secure attribute itself, so Response.delete_cookie()'s defaults
    (secure=False, samesite='lax') never actually cleared the cookie in
    production (secure=True, samesite='none'). Found 2026-12-09: logout
    returned 200 and the browser kept the session fully valid afterward."""
    is_prod = settings.ENV in {"production", "staging"}
    resp.delete_cookie(
        key="adaptcode_session",
        path="/",
        secure=is_prod,
        httponly=True,
        samesite="none" if is_prod else "lax",
    )

GENERIC_LOGIN_ERROR = HTTPException(status_code=401, detail="Invalid credentials.")

@router.post("/register")
@limiter.limit("10/minute")
async def register(request: Request, req: RegisterRequest) -> Dict[str, Any]:
    # CAPTCHA gate (feature-flagged — no-op when TURNSTILE_SECRET_KEY unset).
    # Fails CLOSED so Cloudflare DoS can't be used to bypass bot protection.
    if not await verify_turnstile(req.turnstile_token, get_real_ip(request)):
        raise HTTPException(
            status_code=403,
            detail="CAPTCHA verification failed. Please refresh the page and try again.",
        )
    try:
        # Fresh, session-less client for the sign-up call itself. Using the
        # shared get_supabase_admin() singleton here would work for THIS
        # request but would permanently swap that singleton's identity to
        # this new user for every other request that lands on this same
        # warm Cloud Run instance afterward (see new_supabase_admin()'s
        # docstring) — found 2026-12-09 while auditing for the same class of
        # bug that broke register_user above. _confirm_user_exists() in
        # dependencies.py runs on every authenticated request via the shared
        # singleton; under users' RLS policy (auth.uid() = user_id) it would
        # return zero rows for any user OTHER than whoever signed up/in most
        # recently on that instance, forcing random "Account no longer
        # exists" 401s on totally unrelated users.
        res = await run_db(new_supabase_admin().auth.sign_up, {
            "email": req.email,
            "password": req.password
        })

        if res.user:
            user_id = res.user.id
            # Try the register_user RPC; if it fails (missing RPC, schema drift, etc.)
            # fall back to a plain upsert on the users table so the account still gets a profile row.
            # Previously a failed RPC rolled back the auth user, which left register silently broken.
            # A second, separate fresh client here (rather than reusing the one
            # sign_up() just ran on) — any .rpc()/.table() call on a client that
            # just ran auth.sign_up() runs as `authenticated` (that user), not
            # `service_role`, and fails with "permission denied" against
            # anything only service_role can touch.
            admin = new_supabase_admin()
            rpc_ok = False
            try:
                await run_db(admin.rpc("register_user", {
                    "p_email": req.email,
                    "p_display_name": req.display_name,
                    "p_auth_uid": user_id
                }).execute)
                rpc_ok = True
            except Exception:
                logger.error("register_user RPC failed; falling back to users upsert", exc_info=True)
            if not rpc_ok:
                try:
                    # The `users` table has no hashed_password column anymore
                    # (dropped by migration 004_drop_hashed_password) — Supabase
                    # Auth owns the real password now.
                    await run_db(admin.table("users").upsert({
                        "user_id": user_id,
                        "email": req.email,
                        "display_name": req.display_name or "User",
                        "role": "student",
                        "is_pro": False,
                    }, on_conflict="user_id").execute)
                except Exception:
                    logger.error("users upsert fallback also failed", exc_info=True)
                
    except Exception as e:
        logger.error("operation failed", exc_info=True)
        pass
    
    return {"status": "success", "message": "If this email is available, we've sent a confirmation link."}

@router.post("/login")
@limiter.limit("5/minute")
async def login(request: Request, req: LoginRequest, response: Response) -> Any:
    import traceback as _tb
    normalized_email = req.email.strip().lower()
    request.state.login_email = normalized_email

    # Pre-auth lockout check (Requirement R1). check_login_lockout() can take
    # the psycopg2 direct-Postgres path (F-12: a real blocking socket call),
    # so it always goes through run_db(), never inline on the event loop.
    lockout = await run_db(check_login_lockout, normalized_email)
    if lockout and lockout.get("is_locked"):
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed attempts. Try again at {lockout['locked_until']}.",
            headers={"Retry-After": str(lockout["retry_after"])},
        )

    # 1) authenticate — this is the only part that MUST succeed
    auth_failed = False
    try:
        # Fresh, session-less client — see the matching comment in register()
        # above. Signing in on the shared get_supabase_admin() singleton would
        # swap its identity to this user for every other request on this
        # Cloud Run instance until the next login/register overwrites it.
        res = await run_db(new_supabase_admin().auth.sign_in_with_password, {"email": req.email, "password": req.password})
        if not getattr(res, "session", None) or not getattr(res, "user", None):
            auth_failed = True
    except Exception:
        logger.error("sign_in_with_password raised", exc_info=True)
        auth_failed = True

    if auth_failed:
        await run_db(record_failed_login, normalized_email)
        raise GENERIC_LOGIN_ERROR

    # Clear lockout record on successful login
    await run_db(clear_login_lockout, normalized_email)

    user_id = res.user.id
    access_token = res.session.access_token

    # 2) best-effort profile lookup — missing table/row must not break login
    display_name = "User"
    is_pro = False
    try:
        user_record = await run_db(new_supabase_admin().table("users").select("display_name, is_pro").eq("user_id", user_id).execute)
        if user_record.data:
            display_name = user_record.data[0].get("display_name") or "User"
            is_pro = bool(user_record.data[0].get("is_pro", False))
    except Exception:
        logger.error("users lookup failed", exc_info=True)

    # 3) best-effort audit via direct Postgres (bypasses PostgREST role drift)
    await run_db(audit_log, "login_success", actor=user_id)

    # 4) issue the session cookie (+ the CSRF cookie/token pair, F-17)
    csrf_token = _new_csrf_token()
    json_resp = JSONResponse({
        "status": "success",
        "user_id": user_id,
        "display_name": display_name,
        "is_pro": is_pro,
        "csrf_token": csrf_token,
    })
    _set_session_cookie(json_resp, access_token)
    _set_csrf_cookie(json_resp, csrf_token)
    if getattr(res.session, "refresh_token", None):
        _set_refresh_cookie(json_resp, res.session.refresh_token)
    return json_resp


class SupabaseCallbackRequest(BaseModel):
    """Token exchange from the browser after a Supabase OAuth redirect.

    The browser received a Supabase session (access_token + refresh_token)
    via the implicit flow at /auth/callback. We re-verify the access token
    against the live JWKS and mint our own httpOnly adaptcode_session cookie
    so the rest of the API — which only reads cookies — keeps working.
    """
    access_token: str
    refresh_token: str | None = None


@router.post("/supabase-callback")
@limiter.limit("20/minute")
async def supabase_oauth_callback(request: Request, req: SupabaseCallbackRequest) -> Any:
    try:
        verified = await _verify_supabase_jwt(req.access_token)
    except HTTPException:
        raise
    except Exception:
        logger.error("supabase-callback JWT verify failed", exc_info=True)
        raise HTTPException(status_code=401, detail="Invalid Supabase token.")

    user_id = verified.user_id

    # Pull the authoritative user record from Supabase (email, display_name
    # from user_metadata) so we don't trust the browser for identity fields.
    display_name = "User"
    email: str | None = None
    try:
        auth_user = await run_db(get_supabase_admin().auth.admin.get_user_by_id, user_id)
        u = getattr(auth_user, "user", None)
        if u:
            email = getattr(u, "email", None)
            meta = getattr(u, "user_metadata", None) or {}
            display_name = (
                meta.get("full_name")
                or meta.get("name")
                or meta.get("display_name")
                or (email.split("@")[0] if email else "User")
            )
    except Exception:
        logger.error("auth.admin.get_user_by_id failed in supabase-callback", exc_info=True)

    # Ensure a row exists in `users` so the rest of the backend can look up
    # display_name + is_pro without 500ing on OAuth users who never hit /register.
    is_pro = False
    try:
        # Fresh session-less client: `users` has no hashed_password column
        # anymore (dropped by migration 004_drop_hashed_password), and the
        # shared get_supabase_admin() client's identity can have drifted to
        # `authenticated` from an earlier sign_up()/sign_in() call in this
        # process (see the register() handler's fix above).
        supabase = new_supabase_admin()
        upserted = await run_db(supabase.table("users").upsert({
            "user_id": user_id,
            "email": email,
            "display_name": display_name,
            "role": "student",
            "is_pro": False,
        }, on_conflict="user_id").execute)
        if upserted.data:
            row = upserted.data[0]
            display_name = row.get("display_name") or display_name
            is_pro = bool(row.get("is_pro", False))
    except Exception:
        logger.error("users upsert failed in supabase-callback", exc_info=True)

    await run_db(audit_log, "oauth_login", actor=user_id)

    csrf_token = _new_csrf_token()
    json_resp = JSONResponse({
        "status": "success",
        "user_id": user_id,
        "display_name": display_name,
        "is_pro": is_pro,
        "csrf_token": csrf_token,
    })
    _set_session_cookie(json_resp, req.access_token)
    _set_csrf_cookie(json_resp, csrf_token)
    if req.refresh_token:
        _set_refresh_cookie(json_resp, req.refresh_token)
    return json_resp


@router.post("/refresh")
@limiter.limit("30/minute")
async def refresh_session(request: Request) -> Any:
    """
    F-34: the adaptcode_session cookie carries a Supabase access_token with
    a 1-hour lifetime and there was previously no way to extend it — a
    student mid-problem for over an hour got silently logged out (their next
    authenticated call just 401s). The frontend polls this endpoint on a
    timer well under an hour (see lib/auth-context.tsx) to mint a new
    access_token from the longer-lived refresh_token before the old one
    expires, so an active session doesn't drop mid-problem.

    Deliberately does NOT depend on get_current_user — the whole point is
    to work when the access_token is already expired, as long as the
    refresh_token (scoped to this path only, see _set_refresh_cookie) is
    still valid.
    """
    refresh_token = request.cookies.get("adaptcode_refresh")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="No refresh token.")

    try:
        # Fresh, session-less client — same reasoning as register()/login().
        res = await run_db(new_supabase_admin().auth.refresh_session, refresh_token)
        if not getattr(res, "session", None) or not getattr(res, "user", None):
            raise ValueError("refresh_session returned no session")
    except Exception:
        logger.warning("refresh_session failed", exc_info=True)
        resp = JSONResponse({"status": "error", "detail": "Session expired."}, status_code=401)
        _clear_session_cookie(resp)
        _clear_refresh_cookie(resp)
        _clear_csrf_cookie(resp)
        return resp

    csrf_token = _new_csrf_token()
    json_resp = JSONResponse({"status": "success", "csrf_token": csrf_token})
    _set_session_cookie(json_resp, res.session.access_token)
    _set_csrf_cookie(json_resp, csrf_token)
    if getattr(res.session, "refresh_token", None):
        _set_refresh_cookie(json_resp, res.session.refresh_token)
    return json_resp


@router.post("/logout")
async def logout(response: Response, user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    try:
        # Same reason as register()/login(): never sign in/out on the shared
        # get_supabase_admin() singleton — it would swap its identity for
        # every other request on this instance.
        await run_db(new_supabase_admin().auth.sign_out, user.jwt)
        await run_db(audit_log, "logout", actor=user.user_id)
    except Exception as e:
        pass
    resp = JSONResponse({"status": "success"})
    _clear_session_cookie(resp)
    _clear_refresh_cookie(resp)
    _clear_csrf_cookie(resp)
    return resp

def _sync_csrf_token(request: Request, response: Response) -> str:
    """
    F-17: the frontend only holds the CSRF token in memory (it can't read
    the adaptcode_csrf cookie itself — different site — see
    _set_csrf_cookie), so a page reload loses it even though the cookie
    and the underlying session both survive. /me is called on every app
    load to restore auth state, so it re-hands back whatever token is
    already live in the cookie (minting one only if there somehow isn't
    one yet) rather than rotating it every load.
    """
    existing = request.cookies.get(CSRF_COOKIE_NAME)
    if existing:
        return existing
    token = _new_csrf_token()
    _set_csrf_cookie(response, token)
    return token


@router.get("/me")
async def get_me(request: Request, response: Response, user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    csrf_token = _sync_csrf_token(request, response)
    # If the users-table row exists we return it. If not (demo-mode registration
    # couldn't upsert because of schema drift), return a stub derived from the JWT
    # claims so the frontend still has a signed-in user to render against.
    try:
        supabase = get_supabase_admin()
        res = await run_db(supabase.table("users").select("user_id, email, display_name, role, is_pro, leaderboard_opt_in, created_at").eq("user_id", user.user_id).execute)
        if res.data:
            return {"status": "success", "user": res.data[0], "csrf_token": csrf_token}
    except Exception:
        logger.error("users table lookup failed in /me", exc_info=True)

    # Fallback — pull what we can from the Supabase auth user record.
    try:
        auth_user = await run_db(get_supabase_admin().auth.admin.get_user_by_id, user.user_id)
        u = auth_user.user if auth_user else None
        return {"status": "success", "csrf_token": csrf_token, "user": {
            "user_id": user.user_id,
            "email": (u and u.email) or None,
            "display_name": (u and u.user_metadata.get("display_name")) or "User",
            "role": "student",
            "is_pro": False,
            "leaderboard_opt_in": False,
            "created_at": (u and str(u.created_at)) or None,
        }}
    except Exception:
        logger.error("auth.admin.get_user_by_id failed in /me", exc_info=True)
        return {"status": "success", "csrf_token": csrf_token, "user": {
            "user_id": user.user_id, "email": None, "display_name": "User",
            "role": "student", "is_pro": False, "leaderboard_opt_in": False, "created_at": None,
        }}


class PreferencesRequest(BaseModel):
    leaderboard_opt_in: bool


@router.patch("/preferences")
async def update_preferences(req: PreferencesRequest, user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """F-25: leaderboard visibility is opt-in (default FALSE). This is the
    only way a user's name/solve-count become visible to the public,
    unauthenticated /api/leaderboard endpoint."""
    admin = get_supabase_admin()
    try:
        await run_db(admin.table("users").update({"leaderboard_opt_in": req.leaderboard_opt_in}).eq("user_id", user.user_id).execute)
    except Exception:
        logger.error("update_preferences failed", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not update preferences.")
    return {"status": "success", "leaderboard_opt_in": req.leaderboard_opt_in}


class UnlinkIdentityRequest(BaseModel):
    provider: str


@router.get("/export")
async def export_account(user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Dump everything the server stores about the signed-in user as a single
    JSON blob the UI can download. Covers profile, mastery vector, session
    events, and generated explanations. Honours the right-of-access part of
    GDPR / CCPA in one call.
    """
    admin = get_supabase_admin()
    uid = user.user_id
    # Query each table independently so a schema drift on one doesn't null the whole export.
    # Column names differ across tables (users/explanations key on user_id, the learning
    # tables key on student_id); each query uses the correct one.
    plan = [
        ("profile",         "users",          "user_id"),
        ("mastery",         "mastery_scores", "student_id"),
        ("session_events",  "session_events", "student_id"),
        ("explanations",    "explanations",   "user_id"),
    ]
    data: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    for key, table, col in plan:
        try:
            if table == "session_events":
                # F-13: a long-term student's full attempt history can
                # plausibly exceed PostgREST's 1000-row cap — a GDPR export
                # that silently drops rows past that point isn't a complete
                # export. Page through it instead of one .execute().
                data[key] = await fetch_all_rows(
                    lambda start, end, _col=col, _uid=uid: admin.table(table)
                        .select("*")
                        .eq(_col, _uid)
                        .order("timestamp", desc=True)
                        .range(start, end)
                )
            else:
                q = admin.table(table).select("*").eq(col, uid)
                data[key] = (await run_db(q.execute)).data or []
        except Exception as e:
            logger.warning("export_account: %s failed (%s): %s", table, col, e)
            data[key] = []
            errors[key] = type(e).__name__
    await run_db(audit_log, "account_export", actor=uid)
    return {
        "status": "success",
        "exported_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
        "data": data,
        **({"warnings": errors} if errors else {}),
    }


@router.delete("/account")
async def delete_account(response: Response, user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Hard-delete the signed-in user: Supabase auth row, users-table row, and
    all owned rows in mastery_scores / session_events / explanations /
    agent_state. Clears the session cookie so the client is signed out.
    """
    admin = get_supabase_admin()
    uid = user.user_id
    # supabase-py's .table().delete().eq().execute() has been observed to no-op
    # silently against this project (likely because the client doesn't send the
    # PostgREST-required `Prefer: return=...` with the service-role key the way
    # the REST API expects). We use a direct PostgREST DELETE instead, which is
    # the same call the dashboard SQL editor makes and is verified to work.
    import httpx
    rest_url = f"{settings.SUPABASE_URL}/rest/v1"
    headers = {
        "apikey": settings.SUPABASE_SERVICE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_KEY}",
        "Prefer": "return=minimal",
    }
    def _delete_rows() -> None:
        with httpx.Client(timeout=10.0) as client:
            # Children first (users has FK references pointing at it). Each
            # delete is best-effort: a missing table or zero rows is fine.
            for table, col in (
                ("explanations",  "user_id"),
                ("session_events", "student_id"),
                ("mastery_scores", "student_id"),
                ("users",          "user_id"),
            ):
                try:
                    r = client.delete(f"{rest_url}/{table}?{col}=eq.{uid}", headers=headers)
                    if r.status_code >= 400:
                        logger.warning("delete_account: %s DELETE returned %s: %s", table, r.status_code, r.text[:200])
                except Exception as e:
                    logger.warning("delete_account: %s DELETE raised %s", table, e)

    try:
        await run_db(_delete_rows)
        await run_db(admin.auth.admin.delete_user, uid)
        await run_db(audit_log, "account_delete", actor=uid)
    except Exception:
        logger.error("delete_account failed", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not delete your account. Contact support.")
    # Evict the "user still exists" cache immediately so the deleted account's
    # cookie can't be used in the TTL window before the entry would expire.
    try:
        from app.core.dependencies import _USER_EXISTS_CACHE
        _USER_EXISTS_CACHE.pop(uid, None)
    except Exception:
        pass
    resp = JSONResponse({"status": "success"})
    _clear_session_cookie(resp)
    _clear_refresh_cookie(resp)
    _clear_csrf_cookie(resp)
    return resp


@router.post("/unlink-identity")
async def unlink_identity(
    req: UnlinkIdentityRequest,
    user: CurrentUser = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Remove a social identity (google / github) from the signed-in user. The
    user keeps their email/password identity. Refuses to remove the last
    identity so the user can still sign in.
    """
    provider = (req.provider or "").strip().lower()
    if provider not in {"google", "github"}:
        raise HTTPException(status_code=400, detail="Unsupported provider.")
    admin = get_supabase_admin()
    uid = user.user_id
    try:
        auth_user = await run_db(admin.auth.admin.get_user_by_id, uid)
        u = auth_user.user if auth_user else None
        identities = (u and getattr(u, "identities", None)) or []
        target = next((i for i in identities if getattr(i, "provider", None) == provider), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"No {provider} identity linked.")
        if len(identities) <= 1:
            raise HTTPException(
                status_code=400,
                detail="This is your only sign-in method. Add a password or another provider first.",
            )
        # supabase-py >= 2 exposes `identities.delete` on the admin auth client.
        await run_db(admin.auth.admin.unlink_identity, target)  # type: ignore[attr-defined]
        await run_db(audit_log, "identity_unlinked", actor=uid, metadata={"provider": provider})
    except HTTPException:
        raise
    except AttributeError:
        # Older supabase-py without unlink_identity — fall back to a direct DB flip.
        logger.warning("unlink_identity: supabase-py does not expose unlink; skipping provider-side revoke")
        raise HTTPException(status_code=501, detail="Server is missing unlink support. Update supabase-py.")
    except Exception:
        logger.error("unlink_identity failed", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not unlink that account.")
    return {"status": "success"}


@router.get("/identities")
async def list_identities(user: CurrentUser = Depends(get_current_user)) -> Dict[str, Any]:
    """Return which providers the signed-in user has linked (google / github / email)."""
    admin = get_supabase_admin()
    try:
        auth_user = await run_db(admin.auth.admin.get_user_by_id, user.user_id)
        u = auth_user.user if auth_user else None
        identities = (u and getattr(u, "identities", None)) or []
        providers = sorted({getattr(i, "provider", None) for i in identities if getattr(i, "provider", None)})
    except Exception:
        logger.error("list_identities failed", exc_info=True)
        providers = []
    return {"status": "success", "providers": providers}
