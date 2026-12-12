"""Tests for app/core/database.py's F-12/F-13 fixes (docs/roadmap/AUDIT_FINDINGS.md).

F-12 (blocking I/O inside async handlers): run_db() offloads a blocking
callable to Starlette's threadpool so it never runs inline on the asyncio
event loop. Proving a thread genuinely doesn't block the loop requires a
real concurrency harness; what's feasible and worth locking down here is
that run_db() actually calls through to the given function/args/kwargs and
returns its result, so every call site that does
`await run_db(query.execute)` or `await run_db(some_sync_fn, *args)` keeps
working exactly like the inline blocking call it replaced.

F-13 (unpaginated reads that silently truncate past PostgREST's 1000-row
cap): fetch_all_rows() pages via .range() until a short page signals the
result set is exhausted. The real regression this guards is literal data
loss — a table/result set bigger than one page must still round-trip
every row, not just the first page's worth.
"""
import asyncio
from unittest.mock import MagicMock

import pytest

from app.core.database import run_db, fetch_all_rows


# ---------------------------------------------------------------------------
# run_db (F-12)
# ---------------------------------------------------------------------------

def test_run_db_calls_bound_method_and_returns_result():
    """await run_db(query.execute) must behave like query.execute() did
    inline — same return value, called exactly once."""
    sentinel = object()
    bound_method = MagicMock(return_value=sentinel)

    result = asyncio.run(run_db(bound_method))

    assert result is sentinel
    bound_method.assert_called_once_with()


def test_run_db_forwards_args_and_kwargs():
    """await run_db(check_submit_quota, user_id) style calls must forward
    positional and keyword arguments through to the underlying sync
    function unchanged."""
    def sync_fn(a, b, c=None):
        return (a, b, c)

    result = asyncio.run(run_db(sync_fn, "user-123", "second", c="third"))

    assert result == ("user-123", "second", "third")


def test_run_db_propagates_exceptions():
    """A blocking call that raises (e.g. check_submit_quota's HTTPException
    on a missing user row) must still raise through run_db(), not be
    swallowed by the threadpool offload."""
    def failing():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        asyncio.run(run_db(failing))


def test_run_db_actually_offloads_to_a_worker_thread():
    """Confirms the call genuinely runs off the calling (event loop)
    thread, not just synchronously inline disguised as a coroutine."""
    import threading

    main_thread_id = threading.get_ident()
    seen_thread_id = {}

    def record_thread():
        seen_thread_id["id"] = threading.get_ident()

    asyncio.run(run_db(record_thread))

    assert seen_thread_id["id"] != main_thread_id


# ---------------------------------------------------------------------------
# fetch_all_rows (F-13)
# ---------------------------------------------------------------------------

def _paged_query_factory(all_rows, page_size):
    """Builds a page_query(start, end) callable that mimics a Supabase
    query builder's .range(start, end).execute() against an in-memory list,
    the way PostgREST would for a real table."""

    def page_query(start, end):
        page = all_rows[start:end + 1]
        builder = MagicMock()
        builder.execute = MagicMock(return_value=MagicMock(data=page))
        return builder

    return page_query


def test_fetch_all_rows_single_short_page():
    """A result set smaller than one page returns everything in one round
    trip (the common case: most tables/queries in this app are well under
    1000 rows)."""
    rows = [{"id": i} for i in range(5)]
    page_query = _paged_query_factory(rows, page_size=1000)

    result = asyncio.run(fetch_all_rows(page_query, page_size=1000))

    assert result == rows


def test_fetch_all_rows_pages_past_the_cap():
    """The real regression this guards: a result set larger than a single
    PostgREST page (modeled here with a small page_size instead of the real
    1000, so the test runs fast) must come back complete, not truncated to
    just the first page — this is exactly what get_all_problems()'s
    session_events read, get_mastery()'s/get_stats()'s per-student
    session_events reads, and export_account()'s GDPR export now rely on."""
    rows = [{"id": i} for i in range(2500)]
    page_query = _paged_query_factory(rows, page_size=1000)

    result = asyncio.run(fetch_all_rows(page_query, page_size=1000))

    assert len(result) == 2500
    assert result == rows


def test_fetch_all_rows_exact_multiple_of_page_size():
    """A result set that's an exact multiple of page_size must still stop
    (the last page comes back EMPTY, which is < page_size, signalling
    exhaustion) rather than looping forever or double-fetching."""
    rows = [{"id": i} for i in range(2000)]
    page_query = _paged_query_factory(rows, page_size=1000)

    result = asyncio.run(fetch_all_rows(page_query, page_size=1000))

    assert len(result) == 2000
    assert result == rows


def test_fetch_all_rows_empty_result_set():
    rows = []
    page_query = _paged_query_factory(rows, page_size=1000)

    result = asyncio.run(fetch_all_rows(page_query, page_size=1000))

    assert result == []


def test_fetch_all_rows_builds_a_fresh_query_per_page():
    """A Supabase query builder can only be .execute()'d once — fetch_all_rows
    must call page_query(start, end) again for every page rather than
    reusing one builder, or a >1-page fetch would raise/misbehave against
    the real client."""
    rows = [{"id": i} for i in range(1500)]
    calls = []

    def page_query(start, end):
        calls.append((start, end))
        page = rows[start:end + 1]
        builder = MagicMock()
        builder.execute = MagicMock(return_value=MagicMock(data=page))
        return builder

    result = asyncio.run(fetch_all_rows(page_query, page_size=1000))

    assert len(result) == 1500
    assert calls == [(0, 999), (1000, 1999)]
