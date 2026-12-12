import asyncio
from unittest.mock import patch, MagicMock

from app.routers.problems import get_unsolved_problem


def _problems(n, concept="arrays", difficulty="easy"):
    return [
        {"problem_id": f"p{i}", "title": f"Problem {i}", "concept_tag": concept, "difficulty_level": difficulty}
        for i in range(n)
    ]


def _make_supabase_mock(problems, solved_ids=()):
    mock = MagicMock()
    problems_res = MagicMock()
    problems_res.data = problems
    solved_res = MagicMock()
    solved_res.data = [{"problem_id": pid} for pid in solved_ids]

    def table_side_effect(name):
        t = MagicMock()
        if name == "problems":
            # .select(...).eq(...).eq(...).execute() — concept + difficulty bucket
            t.select.return_value.eq.return_value.eq.return_value.execute.return_value = problems_res
            # .select(...).eq(...).execute() — concept-only fallback
            t.select.return_value.eq.return_value.execute.return_value = problems_res
            # .select(...).limit(...).execute() — absolute fallback
            t.select.return_value.limit.return_value.execute.return_value = problems_res
        elif name == "session_events":
            t.select.return_value.eq.return_value.eq.return_value.execute.return_value = solved_res
        return t

    mock.table.side_effect = table_side_effect
    return mock


def _run(user_id, problems, solved_ids=(), concept="arrays", difficulty="easy"):
    # F-20: get_unsolved_problem() now reads `problems` via the service_role
    # client (new_supabase_admin()), not the user-JWT one — the user-JWT
    # client has no SELECT policy on `problems` left to read with.
    with patch("app.routers.problems.new_supabase_admin", return_value=_make_supabase_mock(problems, solved_ids)):
        return asyncio.run(get_unsolved_problem("jwt", user_id, concept, difficulty))


def test_unsolved_problem_not_always_first_row():
    # F-09: the old implementation always returned unsolved[0] — the first
    # row in whatever order the DB happened to return — so every student
    # got the identical lockstep sequence. Across enough distinct students,
    # the pick must vary.
    problems = _problems(25)
    picks = {_run(f"student-{i}", problems)["id"] for i in range(15)}
    assert len(picks) > 1


def test_unsolved_problem_stable_for_same_student_and_bucket():
    problems = _problems(25)
    first = _run("student-x", problems)
    second = _run("student-x", problems)
    assert first["id"] == second["id"]


def test_unsolved_problem_excludes_already_solved():
    problems = _problems(5)
    solved = {p["problem_id"] for p in problems[:4]}
    result = _run("student-y", problems, solved_ids=solved)
    assert result["id"] == problems[4]["problem_id"]


def test_unsolved_problem_falls_back_to_any_when_all_solved():
    problems = _problems(3)
    solved = {p["problem_id"] for p in problems}
    result = _run("student-z", problems, solved_ids=solved)
    assert result["id"] in {p["problem_id"] for p in problems}
