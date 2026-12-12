from starlette.concurrency import run_in_threadpool

from supabase import create_client, Client, ClientOptions
from app.core.config import settings


async def run_db(func, *args, **kwargs):
    """F-12: offload a blocking Supabase/PostgREST or psycopg2 call to
    Starlette's threadpool so it doesn't stall the single-threaded asyncio
    event loop under Cloud Run's --concurrency=40 --cpu=1 config. Pass the
    callable un-executed, e.g. `await run_db(query.execute)` instead of
    `query.execute()`, or a plain function plus its args, e.g.
    `await run_db(check_submit_quota, user_id)`."""
    return await run_in_threadpool(func, *args, **kwargs)


async def fetch_all_rows(page_query, page_size: int = 1000) -> list:
    """F-13: PostgREST caps a single response at (by default) 1000 rows, so
    an endpoint that reads a whole table/result set with a plain
    `.select(...).execute()` silently truncates once that table grows past
    the cap -- it doesn't error, it just quietly drops rows. For any query
    whose result set can plausibly exceed 1000 rows for real usage, page
    through it with `.range()` until a page comes back short instead.

    `page_query(start, end)` must return a FRESH, not-yet-executed Supabase
    query builder scoped to that inclusive row range (a builder can only be
    `.execute()`'d once, so a new one has to be built per page), e.g.:

        rows = await fetch_all_rows(
            lambda start, end: supabase.table("session_events")
                .select("problem_id, student_id, final_verdict")
                .range(start, end)
        )
    """
    rows: list = []
    offset = 0
    while True:
        res = await run_db(page_query(offset, offset + page_size - 1).execute)
        page = res.data or []
        rows.extend(page)
        if len(page) < page_size:
            break
        offset += page_size
    return rows

# No-session options for service_role clients. supabase-py persists auth
# sessions across every client instance by default, so even a brand-new client
# picks up the last signed-in user and PostgREST runs its requests as
# `authenticated` instead of `service_role`. Disabling that keeps the client
# strictly service_role.
_NO_SESSION = ClientOptions(auto_refresh_token=False, persist_session=False)

_admin_client: Client | None = None

def get_supabase_admin() -> Client:
    global _admin_client
    if _admin_client is None:
        _admin_client = create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_KEY)
    return _admin_client

def new_supabase_admin() -> Client:
    """Fresh service_role client whose identity won't drift to `authenticated`.
    Used for audit log writes etc. that must stay service_role regardless of
    what the shared admin client has signed into."""
    return create_client(
        settings.SUPABASE_URL,
        settings.SUPABASE_SERVICE_KEY,
        options=_NO_SESSION,
    )

def get_supabase_user(jwt: str) -> Client:
    client = create_client(settings.SUPABASE_URL, settings.SUPABASE_KEY)
    client.postgrest.auth(jwt)
    return client

# Backwards-compat alias used by internal services (bkt, gemini) that run
# without a user JWT and need admin-level access.
get_supabase = get_supabase_admin
