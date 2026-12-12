import pytest
from unittest.mock import patch, MagicMock

import app.services.bkt as bkt


@pytest.fixture(autouse=True)
def _clear_bkt_cache():
    # Module-level cache persists across tests in the same process; start
    # each test from a clean slate so one test's concept keys can't leak
    # cached values into another.
    bkt.invalidate_bkt_params_cache()
    yield
    bkt.invalidate_bkt_params_cache()


def _db_result(rows):
    res = MagicMock()
    res.data = rows
    return res


def test_get_bkt_params_returns_db_values_when_present():
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = (
        _db_result([{"l0": "0.4", "p_t": "0.2", "p_g": "0.1", "p_s": "0.05"}])
    )
    with patch("app.services.bkt.get_supabase", return_value=mock_supabase):
        params = bkt.get_bkt_params("arrays")
    assert params == (0.4, 0.2, 0.1, 0.05)


def test_get_bkt_params_falls_back_to_defaults_when_no_rows():
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = _db_result([])
    with patch("app.services.bkt.get_supabase", return_value=mock_supabase):
        params = bkt.get_bkt_params("some_unseeded_concept")
    assert params == bkt.DEFAULT_BKT_PARAMS


def test_get_bkt_params_caches_within_ttl():
    # F-29: the old cache never expired or could be invalidated at all, and
    # (separately) never cached the no-rows-yet fallback path, so that case
    # hit the DB on literally every call. Verify a repeat lookup for the
    # same concept doesn't touch the DB again.
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = (
        _db_result([{"l0": "0.4", "p_t": "0.2", "p_g": "0.1", "p_s": "0.05"}])
    )
    with patch("app.services.bkt.get_supabase", return_value=mock_supabase) as mock_get:
        bkt.get_bkt_params("hashing")
        bkt.get_bkt_params("hashing")
        bkt.get_bkt_params("hashing")
    assert mock_get.call_count == 1


def test_get_bkt_params_fallback_path_is_also_cached():
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = _db_result([])
    with patch("app.services.bkt.get_supabase", return_value=mock_supabase) as mock_get:
        bkt.get_bkt_params("no_rows_concept")
        bkt.get_bkt_params("no_rows_concept")
    assert mock_get.call_count == 1


def test_get_bkt_params_cache_expires_after_ttl():
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.side_effect = [
        _db_result([{"l0": "0.1", "p_t": "0.1", "p_g": "0.1", "p_s": "0.1"}]),
        _db_result([{"l0": "0.9", "p_t": "0.9", "p_g": "0.9", "p_s": "0.9"}]),
    ]
    with patch("app.services.bkt.get_supabase", return_value=mock_supabase):
        with patch("app.services.bkt._time.time", return_value=1000.0):
            first = bkt.get_bkt_params("loops")
        # Jump past the TTL — the cached value must be refetched, not served stale forever.
        with patch("app.services.bkt._time.time", return_value=1000.0 + bkt._BKT_CACHE_TTL_SECONDS + 1):
            second = bkt.get_bkt_params("loops")
    assert first == (0.1, 0.1, 0.1, 0.1)
    assert second == (0.9, 0.9, 0.9, 0.9)


def test_invalidate_bkt_params_cache_single_concept():
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.side_effect = [
        _db_result([{"l0": "0.1", "p_t": "0.1", "p_g": "0.1", "p_s": "0.1"}]),
        _db_result([{"l0": "0.9", "p_t": "0.9", "p_g": "0.9", "p_s": "0.9"}]),
    ]
    with patch("app.services.bkt.get_supabase", return_value=mock_supabase):
        first = bkt.get_bkt_params("recursion")
        bkt.invalidate_bkt_params_cache("recursion")
        second = bkt.get_bkt_params("recursion")
    assert first != second


def test_invalidate_bkt_params_cache_all_concepts():
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value = (
        _db_result([{"l0": "0.4", "p_t": "0.2", "p_g": "0.1", "p_s": "0.05"}])
    )
    with patch("app.services.bkt.get_supabase", return_value=mock_supabase):
        bkt.get_bkt_params("trees")
        bkt.get_bkt_params("strings")
    assert "trees" in bkt.bkt_cache and "strings" in bkt.bkt_cache
    bkt.invalidate_bkt_params_cache()
    assert bkt.bkt_cache == {} and bkt._bkt_cache_fetched_at == {}
