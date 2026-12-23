import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock
from app.models.schemas import RegisterRequest, LoginRequest, CodeSubmission
from app.core.dependencies import get_current_user
from pydantic import ValidationError

@pytest.fixture
def override_auth():
    from app.main import app
    async def mock_auth():
        return "mocked-user-id"
    app.dependency_overrides[get_current_user] = mock_auth
    yield
    app.dependency_overrides.clear()

def test_unauthenticated(client):
    res = client.get("/api/next-problem")
    assert res.status_code == 401

def test_get_next_problem(client):
    """GET /api/next-problem picks a problem and logs the bandit decision.

    Rewritten 2026-12-23: the old version patched
    app.routers.problems.get_supabase (removed when the router moved to
    new_supabase_admin()/run_db) and accepted a 500, so it neither ran nor
    checked anything useful.
    """
    from app.main import app
    from app.core.dependencies import CurrentUser
    from unittest.mock import AsyncMock

    async def mock_auth():
        return CurrentUser(user_id="mocked-user-id", jwt="mock-jwt")
    app.dependency_overrides[get_current_user] = mock_auth

    admin = MagicMock()
    admin.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    picked = {"id": "p1", "title": "Two Sum", "concept": "hashing", "difficulty": "easy"}
    try:
        with patch("app.routers.problems.get_mastery_vector", new=AsyncMock(return_value={"basic_syntax": 0.5})), \
             patch("app.routers.problems.get_recent_events", new=AsyncMock(return_value=[])), \
             patch("app.routers.problems.new_supabase_admin", return_value=admin), \
             patch("app.routers.problems.select_next_problem", new=AsyncMock(return_value=picked)) as mock_select, \
             patch("app.routers.problems.log_bandit_decision") as mock_log:
            res = client.get("/api/next-problem")
    finally:
        app.dependency_overrides.clear()

    assert res.status_code == 200
    assert res.json()["id"] == "p1"
    assert mock_select.await_args.kwargs["user_id"] == "mocked-user-id"
    mock_log.assert_called_once()


def test_get_next_problem_easier_forces_easier_action(client):
    """?easier=true (the Today page's "Give me something easier") must ask for
    an easier problem regardless of what LinUCB would have picked."""
    from app.main import app
    from app.core.dependencies import CurrentUser
    from unittest.mock import AsyncMock

    async def mock_auth():
        return CurrentUser(user_id="mocked-user-id", jwt="mock-jwt")
    app.dependency_overrides[get_current_user] = mock_auth

    admin = MagicMock()
    admin.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    picked = {"id": "p1", "title": "Two Sum", "concept": "hashing", "difficulty": "easy"}
    try:
        with patch("app.routers.problems.get_mastery_vector", new=AsyncMock(return_value={"basic_syntax": 0.5})), \
             patch("app.routers.problems.get_recent_events", new=AsyncMock(return_value=[])), \
             patch("app.routers.problems.new_supabase_admin", return_value=admin), \
             patch("app.routers.problems.LinUCBAgent.select_action", return_value=2), \
             patch("app.routers.problems.select_next_problem", new=AsyncMock(return_value=picked)) as mock_select, \
             patch("app.routers.problems.log_bandit_decision") as mock_log:
            plain = client.get("/api/next-problem")
            plain_action = mock_select.await_args.kwargs["action"]
            easier = client.get("/api/next-problem?easier=true")
            easier_action = mock_select.await_args.kwargs["action"]
    finally:
        app.dependency_overrides.clear()

    assert plain.status_code == 200 and easier.status_code == 200
    assert plain_action == "harder_problem"
    assert easier_action == "easier_problem"
    # The forced action is what gets logged, so reward attribution matches.
    from app.services.linucb import LinUCBAgent
    assert mock_log.call_args.args[3] == LinUCBAgent.ACTIONS.index("easier_problem")
