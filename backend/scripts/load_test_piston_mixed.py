"""
Load test the production Piston sandbox with a REALISTIC MIXED Python/Java
workload, rather than single-language synthetic bursts (see
load_test_piston.py for the single-language version this builds on).

Context: backend/scripts/load_test_piston.py found Python handles 128
concurrent requests with zero errors (throughput plateaus ~16-22 req/s),
while Java is already near-saturated at concurrency 4 (compile-bound, not
request-bound). Real traffic will be a MIX of both languages hitting the
SAME single Piston instance at the same time, which could behave worse than
either pure-language test alone — a few concurrent Java compiles could stall
CPU that Python requests in the same window need too. No real user traffic
exists yet to measure the true language split, so this defaults to a
70% Python / 30% Java mix (Python/Java are this app's only two offered
languages; 70/30 is a reasonable assumption pending real data, not a
measured fact) — override via PYTHON_RATIO env var if a better number shows
up later.

Run from a machine on the Tailscale network. Manual diagnostic script, not
run in CI.
"""
import asyncio
import json
import os
import random
import sys
import time

import httpx

PISTON_URL = "http://100.114.155.33:2000/api/v2/execute"
PYTHON_RATIO = float(os.environ.get("PYTHON_RATIO", "0.7"))

PYTHON_PAYLOAD = {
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

JAVA_PAYLOAD = {
    "language": "java",
    "version": "15.0.2",
    "files": [{"content": (
        "import java.util.*;\n"
        "public class Main {\n"
        "    public static void main(String[] args) {\n"
        "        Scanner sc = new Scanner(System.in);\n"
        "        List<Integer> nums = new ArrayList<>();\n"
        "        while (sc.hasNextInt()) nums.add(sc.nextInt());\n"
        "        int target = nums.remove(nums.size()-1);\n"
        "        Map<Integer,Integer> seen = new HashMap<>();\n"
        "        for (int i = 0; i < nums.size(); i++) {\n"
        "            if (seen.containsKey(target - nums.get(i))) {\n"
        "                System.out.println(\"[\" + seen.get(target - nums.get(i)) + \",\" + i + \"]\");\n"
        "                return;\n"
        "            }\n"
        "            seen.put(nums.get(i), i);\n"
        "        }\n"
        "    }\n"
        "}\n"
    )}],
    "stdin": "2 7 11 15 9",
    "run_timeout": 3000,
    "compile_timeout": 10000,
}

# Mirror PISTON_MAX_CONCURRENT=8 (the live production setting as of 2026-12-12)
# as the centerpoint, with steps below and above it.
CONCURRENCY_STEPS = [4, 8, 16, 32]
REQUESTS_PER_STEP_MULTIPLIER = 4
DEGRADATION_ERROR_RATE = 0.15
DEGRADATION_P95_SECONDS = 6.0


async def _one_request(client: httpx.AsyncClient) -> tuple[bool, float, str, str]:
    lang = "python" if random.random() < PYTHON_RATIO else "java"
    payload = PYTHON_PAYLOAD if lang == "python" else JAVA_PAYLOAD
    start = time.monotonic()
    try:
        resp = await client.post(PISTON_URL, json=payload, timeout=25.0)
        elapsed = time.monotonic() - start
        if resp.status_code >= 400:
            return False, elapsed, lang, f"HTTP {resp.status_code}: {resp.text[:200]}"
        body = resp.json()
        run = body.get("run", {})
        if run.get("code") not in (0, None) and run.get("stdout", "").strip() == "":
            return False, elapsed, lang, f"run.code={run.get('code')} stderr={run.get('stderr', '')[:200]}"
        return True, elapsed, lang, ""
    except Exception as e:
        return False, time.monotonic() - start, lang, f"{type(e).__name__}: {e}"


async def _run_step(concurrency: int) -> dict:
    total_requests = concurrency * REQUESTS_PER_STEP_MULTIPLIER
    sem = asyncio.Semaphore(concurrency)
    results: list[tuple[bool, float, str, str]] = []

    async def _bounded(client):
        async with sem:
            results.append(await _one_request(client))

    limits = httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(limits=limits) as client:
        step_start = time.monotonic()
        await asyncio.gather(*[_bounded(client) for _ in range(total_requests)])
        step_wall_seconds = time.monotonic() - step_start

    def _summarize(subset):
        succ = [r for r in subset if r[0]]
        fail = [r for r in subset if not r[0]]
        lat = sorted(r[1] for r in subset)
        if not lat:
            return {"n": 0}
        return {
            "n": len(subset),
            "successes": len(succ),
            "failures": len(fail),
            "error_rate": round(len(fail) / len(subset), 3),
            "p50_latency_s": round(lat[len(lat) // 2], 3),
            "p95_latency_s": round(lat[int(len(lat) * 0.95)], 3),
            "max_latency_s": round(max(lat), 3),
        }

    python_results = [r for r in results if r[2] == "python"]
    java_results = [r for r in results if r[2] == "java"]

    overall = _summarize(results)
    return {
        "concurrency": concurrency,
        "total_requests": total_requests,
        "python_requests": len(python_results),
        "java_requests": len(java_results),
        "overall": overall,
        "python": _summarize(python_results),
        "java": _summarize(java_results),
        "step_wall_seconds": round(step_wall_seconds, 2),
        "throughput_req_per_s": round(len(results) / step_wall_seconds, 2) if step_wall_seconds > 0 else None,
        "sample_errors": list({r[3] for r in results if not r[0]})[:5],
    }


async def main():
    print(f"Mixed-language load test: {PYTHON_RATIO:.0%} Python / {1 - PYTHON_RATIO:.0%} Java", file=sys.stderr)
    print(f"Steps: {CONCURRENCY_STEPS}", file=sys.stderr)
    report = []
    for concurrency in CONCURRENCY_STEPS:
        print(f"\n=== concurrency={concurrency} ===", file=sys.stderr)
        step_result = await _run_step(concurrency)
        print(json.dumps(step_result, indent=2), file=sys.stderr)
        report.append(step_result)

        overall = step_result["overall"]
        if overall.get("error_rate", 0) > DEGRADATION_ERROR_RATE:
            print(f"\nStopping: overall error rate {overall['error_rate']:.0%} exceeds threshold.", file=sys.stderr)
            break
        if overall.get("p95_latency_s") and overall["p95_latency_s"] > DEGRADATION_P95_SECONDS:
            print(f"\nStopping: overall p95 latency {overall['p95_latency_s']}s exceeds threshold.", file=sys.stderr)
            break

        await asyncio.sleep(3)

    with open("piston_load_test_mixed_report.json", "w") as f:
        json.dump(report, f, indent=2)
    print("\nFull report written to piston_load_test_mixed_report.json", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
