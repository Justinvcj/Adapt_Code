"""A Piston sandbox failure must never be graded as the student's own
Runtime Error (found in a live end-to-end test on 2026-12-23)."""
import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services.piston import PistonBusyError, run_test_cases, run_visible_cases

CASES = [{"input": "4", "expected_output": "false"}, {"input": "1", "expected_output": "true"}]
META = {"function_name": "canWinNim", "parameters": ["n"]}
CODE = "class Solution:\n    def canWinNim(self, n):\n        return n % 4 != 0\n"


def _status_error(code: int) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "http://piston/api/v2/execute")
    return httpx.HTTPStatusError(f"Piston {code}", request=req, response=httpx.Response(code, request=req))


@pytest.mark.parametrize("err", [
    _status_error(500),
    _status_error(400),
    httpx.ConnectError("connection refused"),
    httpx.ReadTimeout("timed out"),
])
def test_submit_path_raises_busy_instead_of_runtime_error(err):
    with patch("app.services.piston.execute_on_piston", new=AsyncMock(side_effect=err)):
        with pytest.raises(PistonBusyError):
            asyncio.run(run_test_cases(CODE, "python", CASES, function_meta=META))


@pytest.mark.parametrize("err", [_status_error(502), httpx.ConnectError("down")])
def test_run_path_reports_busy_instead_of_runtime_error(err):
    with patch("app.services.piston.execute_on_piston", new=AsyncMock(side_effect=err)):
        res = asyncio.run(run_visible_cases(CODE, "python", CASES, function_meta=META))
    assert res["busy"] is True
    assert res["verdict"] == "sandbox_busy"
    assert all(r["verdict"] != "runtime_error" for r in res["results"])


def test_real_student_runtime_error_is_still_a_runtime_error():
    crashed = {"run": {"code": 1, "stdout": "", "stderr": "ZeroDivisionError"}, "compile": {}}
    with patch("app.services.piston.execute_on_piston", new=AsyncMock(return_value=crashed)):
        res = asyncio.run(run_test_cases(CODE, "python", CASES, function_meta=META))
    assert res["verdict"] == "runtime_error"
    assert res["passed"] == 0
