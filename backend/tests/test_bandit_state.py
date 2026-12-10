"""Unit tests for backend/app/services/bandit_state.py (F-06/F-07/F-08).

Exercises the optimistic-concurrency retry loop and the decision-claim
helpers against a tiny in-memory fake of the two supabase-py call chains
this module relies on (`.table(...).select/insert/update/eq().execute()` and
`.rpc(...).execute()`), rather than hitting a real Supabase project.
"""
import numpy as np
import pytest

from app.services.bandit_state import (
    claim_bandit_decision,
    log_bandit_decision,
    update_agent_state_atomic,
)


class _FakeResult:
    def __init__(self, data):
        self.data = data


class _FakeAgentStateTable:
    """In-memory stand-in for admin.table("agent_state")."""

    def __init__(self):
        self.rows = {}  # student_id -> row dict
        self.concurrent_writer_on_first_update = False

    def select(self, *_a, **_k):
        self._op = ("select", None)
        return self

    def insert(self, payload):
        self._op = ("insert", payload)
        return self

    def update(self, payload):
        self._op = ("update", payload)
        return self

    def eq(self, col, val):
        self._filters = getattr(self, "_filters", {})
        self._filters[col] = val
        return self

    def execute(self):
        kind, payload = self._op
        filters = getattr(self, "_filters", {})
        self._filters = {}
        if kind == "select":
            sid = filters.get("student_id")
            row = self.rows.get(sid)
            return _FakeResult([row] if row else [])
        if kind == "insert":
            sid = payload["student_id"]
            if sid in self.rows:
                raise Exception("duplicate key value violates unique constraint")
            self.rows[sid] = dict(payload)
            return _FakeResult([payload])
        if kind == "update":
            sid = filters.get("student_id")
            want_version = filters.get("version")
            row = self.rows.get(sid)
            if row is None or row.get("version", 0) != want_version:
                return _FakeResult([])
            # Simulate a concurrent writer sneaking in between this test's
            # read and write on the first update attempt only.
            if self.concurrent_writer_on_first_update:
                self.concurrent_writer_on_first_update = False
                row["version"] += 1
                return _FakeResult([])
            row.update(payload)
            self.rows[sid] = row
            return _FakeResult([row])
        raise AssertionError(f"unexpected op {kind}")


class _FakeAdmin:
    def __init__(self):
        self.agent_state = _FakeAgentStateTable()

    def table(self, name):
        assert name == "agent_state"
        return self.agent_state


def _mutate_add_one(db_row):
    """Deterministic mutate_fn: bump a counter stashed in a_matrices."""
    count = (db_row or {}).get("a_matrices", {}).get("count", 0)
    return ({"count": count + 1}, {})


def test_update_agent_state_atomic_creates_row_for_new_student():
    admin = _FakeAdmin()
    ok = update_agent_state_atomic(admin, "student-1", _mutate_add_one)
    assert ok is True
    assert admin.agent_state.rows["student-1"]["a_matrices"] == {"count": 1}
    assert admin.agent_state.rows["student-1"]["version"] == 1


def test_update_agent_state_atomic_retries_on_version_conflict():
    admin = _FakeAdmin()
    admin.agent_state.rows["student-1"] = {
        "student_id": "student-1", "a_matrices": {"count": 0}, "b_vectors": {}, "version": 0,
    }
    admin.agent_state.concurrent_writer_on_first_update = True

    ok = update_agent_state_atomic(admin, "student-1", _mutate_add_one, max_retries=3)

    assert ok is True
    # First attempt lost the race (version bumped underneath it to 1); the
    # retry re-read version=1 and landed count=1+1=... no: retry re-derives
    # from whatever is current, so count should be exactly 1 (base 0 -> +1
    # on the successful attempt, since the "concurrent writer" only bumped
    # the version counter, not the count, in this fake).
    assert admin.agent_state.rows["student-1"]["a_matrices"] == {"count": 1}
    assert admin.agent_state.rows["student-1"]["version"] == 2


def test_update_agent_state_atomic_gives_up_after_max_retries():
    admin = _FakeAdmin()
    admin.agent_state.rows["student-1"] = {
        "student_id": "student-1", "a_matrices": {"count": 0}, "b_vectors": {}, "version": 0,
    }

    # Force every update to look like a lost race by monkeypatching the
    # fake's execute() to always report zero rows affected for updates.
    real_execute = admin.agent_state.execute

    def always_conflict():
        kind, _ = admin.agent_state._op
        if kind == "update":
            admin.agent_state._filters = {}
            return _FakeResult([])
        return real_execute()

    admin.agent_state.execute = always_conflict

    ok = update_agent_state_atomic(admin, "student-1", _mutate_add_one, max_retries=3)
    assert ok is False


class _FakeDecisionsRpc:
    def __init__(self, rows):
        self._rows = rows

    def execute(self):
        return _FakeResult(self._rows)


class _FakeDecisionsTable:
    def __init__(self):
        self.inserted = []

    def insert(self, payload):
        self.inserted.append(payload)
        return self

    def execute(self):
        return _FakeResult(self.inserted[-1:])


class _FakeDecisionsAdmin:
    def __init__(self, claim_rows):
        self._claim_rows = claim_rows
        self.bandit_decisions = _FakeDecisionsTable()

    def rpc(self, name, params):
        assert name == "claim_bandit_decision"
        return _FakeDecisionsRpc(self._claim_rows)

    def table(self, name):
        assert name == "bandit_decisions"
        return self.bandit_decisions


def test_claim_bandit_decision_returns_none_when_nothing_pending():
    admin = _FakeDecisionsAdmin(claim_rows=[])
    assert claim_bandit_decision(admin, "student-1", "problem-1") is None


def test_claim_bandit_decision_returns_the_claimed_row():
    row = {"decision_id": "d1", "action_idx": 2, "context": [0.1, 0.2]}
    admin = _FakeDecisionsAdmin(claim_rows=[row])
    assert claim_bandit_decision(admin, "student-1", "problem-1") == row


def test_log_bandit_decision_serializes_context_as_plain_floats():
    admin = _FakeDecisionsAdmin(claim_rows=[])
    x = np.array([0.1, 0.2, 0.3])
    log_bandit_decision(admin, "student-1", "problem-1", action_idx=3, context=x)
    payload = admin.bandit_decisions.inserted[0]
    assert payload["student_id"] == "student-1"
    assert payload["problem_id"] == "problem-1"
    assert payload["action_idx"] == 3
    assert payload["context"] == [0.1, 0.2, 0.3]
    assert all(isinstance(v, float) for v in payload["context"])
