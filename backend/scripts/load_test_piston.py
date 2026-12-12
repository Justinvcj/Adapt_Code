"""
Load test the production Piston sandbox directly over Tailscale, bypassing the
backend's own PISTON_MAX_CONCURRENT=4 semaphore, to find its real capacity
ceiling (not the backend-imposed one).

Context: docs/PROJECT_HISTORY.md's "Dec 10" entry already found this single
EC2 instance buckles under ~473 back-to-back *sequential* submissions. This
script instead ramps real *concurrency* in controlled steps (2, 4, 8, 16, 32,
64, 128) and measures success rate + latency at each step, stopping once
things clearly degrade, so we get an actual ceiling rather than "something
broke, who knows where."

Run from a machine on the Tailscale network (confirmed reachable at
PISTON_URL from backend/.env). Not run in CI; this is a manual, one-off
diagnostic script.
"""
import asyncio
import json
import statistics
import sys
import time

import httpx

PISTON_URL = "http://100.114.155.33:2000/api/v2/execute"

# A real submission-shaped payload: short compute, not a no-op, so timing
# reflects an actual grading workload rather than an empty sandbox spin-up.
PYTHON_PAYLOAD_TEMPLATE = {
    "language": "python",
    "version": "3.12.0",
    "files": [{"content": (
        "import sys\n"
        "def two_sum(nums, target):\n"
        "    seen = {}\n"
        "    for i, n in enumerate(nums):\n"
        "        if target - n in seen:\n"
        "            return [seen[target - n], i]\n"
        "        seen[n] = i\n"
        "    return []\n"
        "data = sys.stdin.read().split()\n"
        "nums = [int(x) for x in data[:-1]]\n"
        "target = int(data[-1])\n"
        "print(two_sum(nums, target))\n"
    )}],
    "stdin": "2 7 11 15 9",
    "run_timeout": 3000,
    "compile_timeout": 10000,
}

CONCURRENCY_STEPS = [2, 4, 8, 16, 32, 64, 128]
REQUESTS_PER_STEP_MULTIPLIER = 3  # e.g. concurrency=8 -> 24 total requests in that step
DEGRADATION_ERROR_RATE = 0.15     # stop ramping once >15% of a step's requests fail
DEGRADATION_P95_SECONDS = 5.0     # or once p95 latency exceeds this


async def _one_request(client: httpx.AsyncClient) -> tuple[bool, float, str]:
    start = time.monotonic()
    try:
        resp = await client.post(PISTON_URL, json=PYTHON_PAYLOAD_TEMPLATE, timeout=20.0)
        elapsed = time.monotonic() - start
        if resp.status_code >= 400:
            return False, elapsed, f"HTTP {resp.status_code}: {resp.text[:200]}"
        body = resp.json()
        run = body.get("run", {})
        if run.get("code") not in (0, None) and run.get("stdout", "").strip() == "":
            # Non-zero exit with no stdout is suspicious (crash/OOM/timeout kill),
            # but a 0 exit or any stdout at all counts as "the sandbox did its job".
            return False, elapsed, f"run.code={run.get('code')} stderr={run.get('stderr', '')[:200]}"
        return True, elapsed, ""
    except Exception as e:
        elapsed = time.monotonic() - start
        return False, elapsed, f"{type(e).__name__}: {e}"


async def _run_step(concurrency: int) -> dict:
    total_requests = concurrency * REQUESTS_PER_STEP_MULTIPLIER
    sem = asyncio.Semaphore(concurrency)
    results: list[tuple[bool, float, str]] = []

    async def _bounded(client):
        async with sem:
            r = await _one_request(client)
            results.append(r)

    limits = httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(limits=limits) as client:
        step_start = time.monotonic()
        await asyncio.gather(*[_bounded(client) for _ in range(total_requests)])
        step_wall_seconds = time.monotonic() - step_start

    successes = [r for r in results if r[0]]
    failures = [r for r in results if not r[0]]
    latencies = sorted(r[1] for r in results)
    error_rate = len(failures) / len(results) if results else 1.0
    p50 = latencies[len(latencies) // 2] if latencies else None
    p95 = latencies[int(len(latencies) * 0.95)] if latencies else None

    return {
        "concurrency": concurrency,
        "total_requests": total_requests,
        "successes": len(successes),
        "failures": len(failures),
        "error_rate": round(error_rate, 3),
        "p50_latency_s": round(p50, 3) if p50 else None,
        "p95_latency_s": round(p95, 3) if p95 else None,
        "max_latency_s": round(max(latencies), 3) if latencies else None,
        "step_wall_seconds": round(step_wall_seconds, 2),
        "throughput_req_per_s": round(len(results) / step_wall_seconds, 2) if step_wall_seconds > 0 else None,
        "sample_errors": list({f[2] for f in failures})[:5],
    }


async def main():
    print(f"Load testing Piston at {PISTON_URL}", file=sys.stderr)
    print(f"Steps: {CONCURRENCY_STEPS}", file=sys.stderr)
    report = []
    for concurrency in CONCURRENCY_STEPS:
        print(f"\n=== concurrency={concurrency} ===", file=sys.stderr)
        step_result = await _run_step(concurrency)
        print(json.dumps(step_result, indent=2), file=sys.stderr)
        report.append(step_result)

        if step_result["error_rate"] > DEGRADATION_ERROR_RATE:
            print(
                f"\nStopping: error rate {step_result['error_rate']:.0%} exceeds "
                f"{DEGRADATION_ERROR_RATE:.0%} threshold at concurrency={concurrency}.",
                file=sys.stderr,
            )
            break
        if step_result["p95_latency_s"] and step_result["p95_latency_s"] > DEGRADATION_P95_SECONDS:
            print(
                f"\nStopping: p95 latency {step_result['p95_latency_s']}s exceeds "
                f"{DEGRADATION_P95_SECONDS}s threshold at concurrency={concurrency}.",
                file=sys.stderr,
            )
            break

        # Brief cooldown between steps so one step's tail doesn't bleed into the next.
        await asyncio.sleep(3)

    with open("piston_load_test_report.json", "w") as f:
        json.dump(report, f, indent=2)
    print("\nFull report written to piston_load_test_report.json", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
