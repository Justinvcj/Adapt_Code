"""Regression tests for AUDIT_FINDINGS.md F-19/F-20.

F-19: /api/diagnostic did `select("*")` and returned the raw problem row
(solution_code + hidden test_cases included) to any signed-in user.

F-20: the deeper root cause — a `problems FOR SELECT TO public USING (true)`
RLS policy, added 2026-12-09 to fix an unrelated grading-404, meant those
same hidden fields were also readable by anyone with the anon/authenticated
Supabase key directly via PostgREST, bypassing FastAPI (and
_strip_answer_fields()) entirely. That policy is dropped in
2026_12_12_lock_down_problems_select.sql; the fix on the backend side is
that every student-reachable read of `problems` now goes through the
service_role client instead of the user-JWT one, since the user-JWT client
no longer has a policy that lets it read this table at all.

These tests cover the half of that fix this test suite *can* exercise
without live Supabase credentials: the FastAPI response layer. They assert
that raw rows containing solution_code/hidden test_cases never reach an
API response, and that the diagnostic/potd/single-problem endpoints read
`problems` via the service_role client rather than the user-JWT client (so
they still work now that the user-JWT client has no SELECT access).
"""
import pytest
from unittest.mock import patch, MagicMock

from app.core.dependencies import get_current_user, CurrentUser


RAW_ROW = {
    "problem_id": "11111111-1111-1111-1111-111111111111",
    "title": "Two Sum",
    "description": "Return indices of the two numbers that add up to target.",
    "concept_tag": "hashing",
    "difficulty_level": "easy",
    "solution_code": "def two_sum(nums, target): return [0, 1]  # THE ANSWER",
    "solution_explanation": "Use a hashmap of value -> index.",
    "hint_text": "Think about what you've already seen.",
    "starter_code": {"python": "def two_sum(nums, target):\n    pass", "_meta": {"function_name": "two_sum"}},
    "test_cases": [
        {"input": "[2,7,11,15]\n9", "expected_output": "[0,1]", "is_hidden": False},
        {"input": "[3,2,4]\n6", "expected_output": "[1,2]", "is_hidden": True},
    ],
}


@pytest.fixture
def override_auth():
    from app.main import app

    async def mock_auth():
        return CurrentUser(user_id="student-1", jwt="user-jwt-token")

    app.dependency_overrides[get_current_user] = mock_auth
    yield
    app.dependency_overrides.clear()


def _mock_admin_returning(rows):
    """A MagicMock standing in for new_supabase_admin()/get_supabase_admin(),
    whose .table(...).select(...)....execute() chain always resolves to
    `rows` regardless of which filters were chained in between."""
    admin = MagicMock()
    terminal = admin.table.return_value.select.return_value
    # Every chained filter call (.eq/.limit/.order/...) returns an object
    # whose own attributes keep resolving back to something that eventually
    # `.execute()`s to `rows` — easiest done by making the mock return itself.
    terminal.eq.return_value = terminal
    terminal.limit.return_value = terminal
    terminal.order.return_value = terminal
    terminal.execute.return_value = MagicMock(data=rows)
    return admin


class TestDiagnosticEndpointNeverLeaksAnswers:
    def test_diagnostic_strips_solution_code_and_hidden_test_cases(self, client, override_auth):
        admin = _mock_admin_returning([RAW_ROW])
        with patch("app.routers.problems.new_supabase_admin", return_value=admin) as mock_admin_factory, \
             patch("app.routers.problems.get_supabase_user") as mock_user_client:
            res = client.get("/api/diagnostic", headers={"Authorization": "Bearer token"})

        assert res.status_code == 200
        body = res.json()
        assert body["total"] > 0
        for problem in body["diagnostic_problems"]:
            assert "solution_code" not in problem
            assert "solution_explanation" not in problem
            for tc in problem.get("test_cases", []):
                assert tc.get("is_hidden") is not True

        # F-20: must read via service_role, never the user-JWT client — the
        # user-JWT client has no SELECT policy on `problems` anymore.
        mock_admin_factory.assert_called()
        mock_user_client.return_value.table.assert_not_called()

    def test_diagnostic_response_never_contains_the_raw_answer_string(self, client, override_auth):
        admin = _mock_admin_returning([RAW_ROW])
        with patch("app.routers.problems.new_supabase_admin", return_value=admin), \
             patch("app.routers.problems.get_supabase_user"):
            res = client.get("/api/diagnostic", headers={"Authorization": "Bearer token"})

        assert "THE ANSWER" not in res.text


class TestStripAnswerFields:
    def test_removes_solution_code(self):
        from app.routers.problems import _strip_answer_fields

        cleaned = _strip_answer_fields(RAW_ROW)
        assert "solution_code" not in cleaned

    def test_removes_only_hidden_test_cases(self):
        from app.routers.problems import _strip_answer_fields

        cleaned = _strip_answer_fields(RAW_ROW)
        assert len(cleaned["test_cases"]) == 1
        assert cleaned["test_cases"][0]["is_hidden"] is False

    def test_does_not_mutate_the_input_row(self):
        """get_problem()/run_diagnostic() still need the un-stripped row
        internally (grading needs hidden test_cases; the Gemini leak-guard
        needs solution_code) — _strip_answer_fields() must return a copy."""
        from app.routers.problems import _strip_answer_fields

        original = {k: (list(v) if isinstance(v, list) else v) for k, v in RAW_ROW.items()}
        _strip_answer_fields(RAW_ROW)
        assert RAW_ROW == original


class TestSingleProblemEndpointNeverLeaksAnswers:
    def test_get_single_problem_strips_solution_code_and_hidden_test_cases(self, client, override_auth):
        admin = _mock_admin_returning([RAW_ROW])
        with patch("app.routers.problems.get_supabase_admin", return_value=admin):
            res = client.get(
                f"/api/problems/{RAW_ROW['problem_id']}",
                headers={"Authorization": "Bearer token"},
            )

        assert res.status_code == 200
        problem = res.json()["problem"]
        assert "solution_code" not in problem
        for tc in problem.get("test_cases", []):
            assert tc.get("is_hidden") is not True


class TestPotdEndpointReadsViaServiceRole:
    def test_potd_reads_problems_via_admin_client_not_user_jwt(self, client, override_auth):
        safe_row = {
            "problem_id": RAW_ROW["problem_id"],
            "title": RAW_ROW["title"],
            "description": RAW_ROW["description"],
            "concept_tag": RAW_ROW["concept_tag"],
            "difficulty_level": RAW_ROW["difficulty_level"],
        }
        admin = _mock_admin_returning([safe_row])
        with patch("app.routers.potd.new_supabase_admin", return_value=admin) as mock_admin_factory:
            res = client.get("/api/problem/potd", headers={"Authorization": "Bearer token"})

        assert res.status_code == 200
        mock_admin_factory.assert_called()
        # F-20: potd.py no longer imports get_supabase_user at all — the
        # user-JWT client has no SELECT policy on `problems` to read with.
        import app.routers.potd as potd_module
        assert not hasattr(potd_module, "get_supabase_user")
