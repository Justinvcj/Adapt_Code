import asyncio
import httpx
import json
import os
import re
from typing import List, Dict, Any, Optional
from app.core.config import settings
from app.core.logging import logger

# Treat PISTON_URL strictly as the base URL
PISTON_BASE_URL = getattr(settings, "PISTON_URL", "http://localhost:2000").rstrip("/")
PISTON_EXECUTE_URL = f"{PISTON_BASE_URL}/api/v2/execute"

# Piston rejects a request if "version" does not match an installed runtime.
# "*" tells Piston to pick the latest installed version — robust across
# runtime upgrades, but means a silent Piston runtime upgrade with a fresh
# CVE lands in prod with no code change here.
#
# `PISTON_PINNED_VERSIONS` (JSON object) overrides specific languages with a
# known-good version string, e.g.:
#   PISTON_PINNED_VERSIONS='{"python":"3.12.0","java":"15.0.2","c++":"10.2.0","javascript":"18.15.0"}'
#
# Get the actual version strings installed on the sandbox with:
#   curl http://100.114.155.33:2000/api/v2/runtimes | jq '[.[] | {language, version}]'
# (from a tailnet-connected machine — the sandbox has no public port.)
#
# Unpinned languages still get "*". A wrong version string makes Piston 400
# on every request for that language, so pin from an actual runtimes listing
# — never guess.


def _load_pinned_versions() -> Dict[str, str]:
    raw = os.environ.get("PISTON_PINNED_VERSIONS", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.warning("PISTON_PINNED_VERSIONS ignored (invalid JSON): %s", e)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("PISTON_PINNED_VERSIONS ignored (not an object)")
        return {}
    # Normalise to str/str — Piston rejects anything else anyway.
    return {str(k): str(v) for k, v in parsed.items() if v}


_PINNED = _load_pinned_versions()


def _version_for(lang: str) -> str:
    # Lookup order: exact alias -> Piston canonical name -> "*"
    if lang in _PINNED:
        return _PINNED[lang]
    canonical = {
        "python3":    "python",
        "cpp":        "c++",
        "js":         "javascript",
        "node":       "javascript",
    }.get(lang, lang)
    return _PINNED.get(canonical, "*")


LANGUAGE_MAP = {
    "python":     {"language": "python",     "version": _version_for("python")},
    "python3":    {"language": "python",     "version": _version_for("python3")},
    "java":       {"language": "java",       "version": _version_for("java")},
    "c":          {"language": "c",          "version": _version_for("c")},
    "cpp":        {"language": "c++",        "version": _version_for("cpp")},
    "c++":        {"language": "c++",        "version": _version_for("c++")},
    "javascript": {"language": "javascript", "version": _version_for("javascript")},
    "js":         {"language": "javascript", "version": _version_for("js")},
    "node":       {"language": "javascript", "version": _version_for("node")},
}

if _PINNED:
    logger.info("Piston runtime pins active: %s", _PINNED)

class PistonBusyError(Exception):
    """Raised when the sandbox is saturated and a caller should back off with
    a clear error rather than proceed and risk a silently-wrong verdict.

    The Piston sandbox is a single, non-autoscaled AWS EC2 instance reached
    over Tailscale (see docs/PROJECT_HISTORY.md "Dec 10") — it was already
    observed buckling under a burst of ~473 back-to-back submissions during
    the full-catalog QA pass. Adding a Run endpoint multiplies call volume
    further (F-14), so every outgoing call is now bounded by a process-wide
    semaphore: a burst queues briefly, and a caller that can't get a slot
    within the timeout gets this exception instead of silently falling over.
    """


# Conservative for a single small, non-autoscaled EC2 instance — tune via env
# once there's real production concurrency data to tune against.
_PISTON_MAX_CONCURRENT = int(os.environ.get("PISTON_MAX_CONCURRENT", "4"))
_PISTON_QUEUE_TIMEOUT_SECONDS = float(os.environ.get("PISTON_QUEUE_TIMEOUT_SECONDS", "8"))
_PISTON_SEMAPHORE = asyncio.Semaphore(_PISTON_MAX_CONCURRENT)

# Java compiles on every single run (javac, not just the JVM startup other
# languages pay), and the mixed-load test in docs/PROJECT_HISTORY.md "Dec 12
# (Piston load test, mixed)" showed that a handful of concurrent Java compiles
# drag Python's own latency up too, even though they're sharing one process-wide
# semaphore slot pool fairly — they're not fair in CPU terms, because a compile
# burns far more CPU per slot than an interpreter start. A second, Java-only
# semaphore caps how many of the global slots Java can occupy at once, so a
# burst of Java submissions can no longer crowd out Python regardless of the
# global limit. Python/JS/etc. have no sub-cap beyond the global one — they're
# the cheap case this is protecting room for.
_PISTON_JAVA_MAX_CONCURRENT = int(os.environ.get("PISTON_JAVA_MAX_CONCURRENT", "2"))
_PISTON_JAVA_SEMAPHORE = asyncio.Semaphore(_PISTON_JAVA_MAX_CONCURRENT)


async def execute_on_piston(code: str, language: str, stdin: str = "") -> dict:
    """Execute code on Piston and return stdout, stderr, exit code.

    Bounded by a process-wide semaphore (F-14) so a burst of Run+Submit calls
    queues up to _PISTON_QUEUE_TIMEOUT_SECONDS instead of firing an unbounded
    number of concurrent requests at the single-instance sandbox. A caller
    that can't get a slot in time gets PistonBusyError, never a result.

    Java additionally gates on its own, smaller sub-semaphore (see
    _PISTON_JAVA_SEMAPHORE above) before taking a global slot, so it can never
    out-compete Python/JS for the shared host's CPU no matter how many global
    slots are free.
    """
    is_java = LANGUAGE_MAP.get(language, LANGUAGE_MAP["python"])["language"] == "java"

    java_slot_held = False
    if is_java:
        try:
            await asyncio.wait_for(_PISTON_JAVA_SEMAPHORE.acquire(), timeout=_PISTON_QUEUE_TIMEOUT_SECONDS)
            java_slot_held = True
        except asyncio.TimeoutError:
            raise PistonBusyError(
                f"Piston sandbox busy (Java): no slot available within {_PISTON_QUEUE_TIMEOUT_SECONDS}s"
            )

    try:
        try:
            await asyncio.wait_for(_PISTON_SEMAPHORE.acquire(), timeout=_PISTON_QUEUE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            raise PistonBusyError(
                f"Piston sandbox busy: no slot available within {_PISTON_QUEUE_TIMEOUT_SECONDS}s"
            )

        try:
            lang_config = LANGUAGE_MAP.get(language, LANGUAGE_MAP["python"])

            payload = {
                "language": lang_config["language"],
                "version": lang_config["version"],
                "files": [{"content": code}],
                "stdin": stdin,
                # Our EC2 Piston instance caps run_timeout at 3000ms and compile_timeout at 10000ms.
                # Memory limit also capped — omit to use the instance default rather than guess.
                "run_timeout": 3000,
                "compile_timeout": 10000,
            }

            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(PISTON_EXECUTE_URL, json=payload)
                if response.status_code >= 400:
                    # Surface Piston's own error message so debugging isn't blind.
                    raise httpx.HTTPStatusError(
                        f"Piston {response.status_code}: {response.text[:400]}",
                        request=response.request,
                        response=response,
                    )
                return response.json()
        finally:
            _PISTON_SEMAPHORE.release()
    finally:
        if java_slot_held:
            _PISTON_JAVA_SEMAPHORE.release()

def _python_harness(student_code: str, function_name: str, n_params: int) -> str:
    """Wrap student's Solution class with a stdin driver that calls their function
    and prints the JSON result. One JSON value per line of stdin, in order."""
    return f"""import sys, json

{student_code}

def _ac_main():
    data = sys.stdin.read()
    lines = [l for l in data.split('\\n') if l.strip() != '']
    args = []
    for ln in lines[:{n_params}]:
        try:
            args.append(json.loads(ln))
        except Exception:
            args.append(ln)
    _sol = Solution()
    _result = _sol.{function_name}(*args)
    print(json.dumps(_result, separators=(',', ':')))

_ac_main()
"""


def _javascript_harness(student_code: str, function_name: str, n_params: int) -> str:
    return f"""{student_code}

(function() {{
    const data = require('fs').readFileSync(0, 'utf8');
    const lines = data.split('\\n').filter(l => l.trim() !== '');
    const args = lines.slice(0, {n_params}).map(l => {{ try {{ return JSON.parse(l); }} catch {{ return l; }} }});
    const result = {function_name}(...args);
    process.stdout.write(JSON.stringify(result));
}})();
"""


def _split_top_level_commas(s: str) -> List[str]:
    """Split a Java parameter list on commas that are not inside <...>/[...]/(...),
    so `List<List<Integer>> grid, int target` splits into 2 parts, not 4."""
    parts: List[str] = []
    depth = 0
    cur: List[str] = []
    for ch in s:
        if ch in "<[(":
            depth += 1
        elif ch in ">])":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return [p for p in parts if p.strip()]


_JAVA_METHOD_SIG_RE_TEMPLATE = (
    r"(?:public|private|protected)?\s*(?:static\s+)?[\w<>\[\],\s.?]+?\s+{fn}\s*\(([^)]*)\)\s*\{{"
)


def _extract_java_param_types(student_code: str, function_name: str) -> Optional[List[str]]:
    """Pull the declared parameter types out of the student's own method
    signature for `function_name` (e.g. "int[] nums, int target" ->
    ["int[]", "int"]). Returns None if the signature can't be found —
    callers must fall back to unwrapped code rather than guess, since a
    wrong harness would silently produce a wrong verdict."""
    pattern = re.compile(_JAVA_METHOD_SIG_RE_TEMPLATE.format(fn=re.escape(function_name)))
    m = pattern.search(student_code)
    if not m:
        return None
    raw = m.group(1).strip()
    if not raw:
        return []
    types: List[str] = []
    for part in _split_top_level_commas(raw):
        part = part.strip()
        tokens = part.rsplit(None, 1)  # type is everything before the final "<name>" token
        if len(tokens) != 2:
            return None
        types.append(tokens[0].strip())
    return types


_JAVA_IMPORT_RE = re.compile(r"^\s*import\s+[\w.]+(?:\.\*)?\s*;\s*$", re.MULTILINE)

# A reflection-based driver: reads one JSON value per stdin line, converts
# each to the Solution method's own declared parameter type (parsed from the
# student's own signature — see _extract_java_param_types), invokes the
# method by name via reflection, and prints the result back as JSON. Mirrors
# what _python_harness / _javascript_harness already do for the dynamically
# typed languages; Java needs this extra type-directed conversion step since
# it has no equivalent of json.loads() producing a ready-to-call value.
#
# Supports the primitive/array/String/List shapes the LeetCode-derived
# catalog actually uses (verified against the real Piston sandbox — see
# docs/PROJECT_HISTORY.md "Dec 10 (java harness)"). Custom node types
# (ListNode/TreeNode) aren't handled — the catalog's harness contract is
# JSON-comparable test cases (`_meta.compare_as_json`), same constraint the
# Python/JS harnesses already have.
_JAVA_HARNESS_TEMPLATE = """import java.util.*;
import java.lang.reflect.*;
{extra_imports}

class Main {{
    static int pos; static String s;
    static Object parseValue() {{
        skipWs();
        char c = s.charAt(pos);
        if (c == '[') return parseArray();
        if (c == '"') return parseString();
        if (c == 't' || c == 'f') return parseBool();
        if (c == 'n') {{ pos += 4; return null; }}
        return parseNumber();
    }}
    static void skipWs() {{ while (pos < s.length() && Character.isWhitespace(s.charAt(pos))) pos++; }}
    static List<Object> parseArray() {{
        List<Object> out = new ArrayList<>();
        pos++; skipWs();
        if (s.charAt(pos) == ']') {{ pos++; return out; }}
        while (true) {{
            out.add(parseValue());
            skipWs();
            if (s.charAt(pos) == ',') {{ pos++; skipWs(); continue; }}
            if (s.charAt(pos) == ']') {{ pos++; break; }}
        }}
        return out;
    }}
    static String parseString() {{
        StringBuilder sb = new StringBuilder();
        pos++;
        while (s.charAt(pos) != '"') {{
            char c = s.charAt(pos);
            if (c == '\\\\') {{
                pos++;
                char e = s.charAt(pos);
                if (e == 'n') sb.append('\\n');
                else if (e == 't') sb.append('\\t');
                else sb.append(e);
            }} else sb.append(c);
            pos++;
        }}
        pos++;
        return sb.toString();
    }}
    static Boolean parseBool() {{
        if (s.startsWith("true", pos)) {{ pos += 4; return true; }}
        pos += 5; return false;
    }}
    static Object parseNumber() {{
        int start = pos;
        while (pos < s.length() && (Character.isDigit(s.charAt(pos)) || s.charAt(pos)=='-' || s.charAt(pos)=='+' || s.charAt(pos)=='.' || s.charAt(pos)=='e' || s.charAt(pos)=='E')) pos++;
        String num = s.substring(start, pos);
        if (num.contains(".") || num.contains("e") || num.contains("E")) return Double.parseDouble(num);
        return Long.parseLong(num);
    }}
    static Object parse(String str) {{ s = str; pos = 0; return parseValue(); }}

    @SuppressWarnings("unchecked")
    static Object convert(Object v, String type) {{
        type = type.trim();
        if (type.equals("int") || type.equals("Integer")) return ((Number) v).intValue();
        if (type.equals("long") || type.equals("Long")) return ((Number) v).longValue();
        if (type.equals("double") || type.equals("Double") || type.equals("float") || type.equals("Float")) return ((Number) v).doubleValue();
        if (type.equals("boolean") || type.equals("Boolean")) return (Boolean) v;
        if (type.equals("char") || type.equals("Character")) return ((String) v).charAt(0);
        if (type.equals("String")) return (String) v;
        if (type.equals("int[]")) {{
            List<Object> l = (List<Object>) v;
            int[] a = new int[l.size()];
            for (int i = 0; i < l.size(); i++) a[i] = ((Number) l.get(i)).intValue();
            return a;
        }}
        if (type.equals("long[]")) {{
            List<Object> l = (List<Object>) v;
            long[] a = new long[l.size()];
            for (int i = 0; i < l.size(); i++) a[i] = ((Number) l.get(i)).longValue();
            return a;
        }}
        if (type.equals("double[]")) {{
            List<Object> l = (List<Object>) v;
            double[] a = new double[l.size()];
            for (int i = 0; i < l.size(); i++) a[i] = ((Number) l.get(i)).doubleValue();
            return a;
        }}
        if (type.equals("boolean[]")) {{
            List<Object> l = (List<Object>) v;
            boolean[] a = new boolean[l.size()];
            for (int i = 0; i < l.size(); i++) a[i] = (Boolean) l.get(i);
            return a;
        }}
        if (type.equals("String[]")) {{
            List<Object> l = (List<Object>) v;
            String[] a = new String[l.size()];
            for (int i = 0; i < l.size(); i++) a[i] = (String) l.get(i);
            return a;
        }}
        if (type.equals("char[]")) {{
            List<Object> l = (List<Object>) v;
            char[] a = new char[l.size()];
            for (int i = 0; i < l.size(); i++) a[i] = ((String) l.get(i)).charAt(0);
            return a;
        }}
        if (type.equals("int[][]")) {{
            List<Object> l = (List<Object>) v;
            int[][] a = new int[l.size()][];
            for (int i = 0; i < l.size(); i++) a[i] = (int[]) convert(l.get(i), "int[]");
            return a;
        }}
        if (type.equals("char[][]")) {{
            List<Object> l = (List<Object>) v;
            char[][] a = new char[l.size()][];
            for (int i = 0; i < l.size(); i++) a[i] = (char[]) convert(l.get(i), "char[]");
            return a;
        }}
        if (type.equals("String[][]")) {{
            List<Object> l = (List<Object>) v;
            String[][] a = new String[l.size()][];
            for (int i = 0; i < l.size(); i++) a[i] = (String[]) convert(l.get(i), "String[]");
            return a;
        }}
        if (type.equals("List<Integer>")) {{
            List<Object> l = (List<Object>) v;
            List<Integer> out = new ArrayList<>();
            for (Object o : l) out.add(o == null ? null : ((Number) o).intValue());
            return out;
        }}
        if (type.equals("List<Long>")) {{
            List<Object> l = (List<Object>) v;
            List<Long> out = new ArrayList<>();
            for (Object o : l) out.add(o == null ? null : ((Number) o).longValue());
            return out;
        }}
        if (type.equals("List<Double>")) {{
            List<Object> l = (List<Object>) v;
            List<Double> out = new ArrayList<>();
            for (Object o : l) out.add(o == null ? null : ((Number) o).doubleValue());
            return out;
        }}
        if (type.equals("List<Boolean>")) {{
            List<Object> l = (List<Object>) v;
            List<Boolean> out = new ArrayList<>();
            for (Object o : l) out.add(o == null ? null : (Boolean) o);
            return out;
        }}
        if (type.equals("List<Object>")) {{
            return v;
        }}
        if (type.equals("List<String>")) {{
            List<Object> l = (List<Object>) v;
            List<String> out = new ArrayList<>();
            for (Object o : l) out.add((String) o);
            return out;
        }}
        if (type.equals("List<List<Integer>>")) {{
            List<Object> l = (List<Object>) v;
            List<List<Integer>> out = new ArrayList<>();
            for (Object o : l) out.add((List<Integer>) convert(o, "List<Integer>"));
            return out;
        }}
        return v;
    }}

    static String jsonStr(String s) {{
        return "\\"" + s.replace("\\\\", "\\\\\\\\").replace("\\"", "\\\\\\"") + "\\"";
    }}

    static String toJson(Object v) {{
        if (v == null) return "null";
        if (v instanceof int[]) {{
            int[] a = (int[]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(a[i]); }}
            return sb.append("]").toString();
        }}
        if (v instanceof long[]) {{
            long[] a = (long[]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(a[i]); }}
            return sb.append("]").toString();
        }}
        if (v instanceof double[]) {{
            double[] a = (double[]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(a[i]); }}
            return sb.append("]").toString();
        }}
        if (v instanceof boolean[]) {{
            boolean[] a = (boolean[]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(a[i]); }}
            return sb.append("]").toString();
        }}
        if (v instanceof String[]) {{
            String[] a = (String[]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(jsonStr(a[i])); }}
            return sb.append("]").toString();
        }}
        if (v instanceof int[][]) {{
            int[][] a = (int[][]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(toJson(a[i])); }}
            return sb.append("]").toString();
        }}
        if (v instanceof String[][]) {{
            String[][] a = (String[][]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(toJson(a[i])); }}
            return sb.append("]").toString();
        }}
        if (v instanceof char[][]) {{
            char[][] a = (char[][]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(toJson(a[i])); }}
            return sb.append("]").toString();
        }}
        if (v instanceof char[]) {{
            char[] a = (char[]) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < a.length; i++) {{ if (i > 0) sb.append(","); sb.append(jsonStr(String.valueOf(a[i]))); }}
            return sb.append("]").toString();
        }}
        if (v instanceof List) {{
            List<?> l = (List<?>) v; StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < l.size(); i++) {{ if (i > 0) sb.append(","); sb.append(toJson(l.get(i))); }}
            return sb.append("]").toString();
        }}
        if (v instanceof String) return jsonStr((String) v);
        if (v instanceof Character) return jsonStr(String.valueOf(v));
        return v.toString();
    }}

    static Method findMethod(Class<?> cls, String name, int argc) {{
        for (Method m : cls.getMethods()) {{
            if (m.getName().equals(name) && m.getParameterCount() == argc) return m;
        }}
        throw new RuntimeException("Method not found: " + name);
    }}

    public static void main(String[] args) throws Exception {{
        Scanner sc = new Scanner(System.in);
        List<String> lines = new ArrayList<>();
        while (sc.hasNextLine()) {{
            String l = sc.nextLine();
            if (!l.trim().isEmpty()) lines.add(l);
        }}
        String[] paramTypes = new String[] {{ {param_types_java} }};
        Object[] callArgs = new Object[paramTypes.length];
        for (int i = 0; i < paramTypes.length; i++) {{
            Object parsed = parse(lines.get(i));
            callArgs[i] = convert(parsed, paramTypes[i]);
        }}
        Solution sol = new Solution();
        Method m = findMethod(sol.getClass(), "{function_name}", paramTypes.length);
        Object result = m.invoke(sol, callArgs);
        System.out.println(toJson(result));
    }}
}}

{student_code}
"""


def _java_harness(student_code: str, function_name: str, param_types: List[str]) -> str:
    # Piston runs whichever class is declared first in the file, and all
    # import statements must precede every class declaration — so the
    # driver class goes first, and the student's own imports (if any) are
    # hoisted up next to ours rather than left after it (verified against
    # the real sandbox: either ordering mistake is a compile error, not a
    # runtime one, so getting this wrong is not a silent-failure risk).
    student_imports = "\n".join(_JAVA_IMPORT_RE.findall(student_code))
    student_body = _JAVA_IMPORT_RE.sub("", student_code)
    quoted_types = ", ".join(f'"{t}"' for t in param_types)
    return _JAVA_HARNESS_TEMPLATE.format(
        extra_imports=student_imports,
        param_types_java=quoted_types,
        function_name=function_name,
        student_code=student_body,
    )


def wrap_code(student_code: str, language: str, function_meta: Optional[dict]) -> str:
    """Wrap function-style student code so it reads stdin and prints result.
    Returns code unchanged when meta is missing, the language is unsupported,
    or (Java only) the student's method signature can't be parsed — never
    guesses a harness that could silently produce a wrong verdict."""
    if not function_meta or not function_meta.get("function_name"):
        return student_code
    fn = function_meta["function_name"]
    n = len(function_meta.get("parameters") or [])
    if language in ("python", "python3"):
        return _python_harness(student_code, fn, n)
    if language in ("javascript", "js", "node"):
        return _javascript_harness(student_code, fn, n)
    if language == "java":
        param_types = _extract_java_param_types(student_code, fn)
        if param_types is not None and len(param_types) == n:
            return _java_harness(student_code, fn, param_types)
        logger.warning(
            "Java harness: could not resolve a %d-arg signature for function_name=%r; "
            "running student code unwrapped (will fail with 'no main method' for "
            "function-style problems).",
            n, fn,
        )
        return student_code
    # C++ harnessing is non-trivial — fall through unchanged for now.
    return student_code


def _normalize_for_compare(s: str) -> str:
    """Make the output / expected comparable: parse as JSON when possible so
    [0, 1] matches [0,1], and 'true' matches true."""
    s = s.strip()
    try:
        return json.dumps(json.loads(s), separators=(",", ":"))
    except Exception:
        return s


async def run_test_cases(code: str, language: str, test_cases: List[Dict[str, Any]], function_meta: Optional[dict] = None) -> dict:
    """Run harnessed student code against all test cases and compute a verdict."""
    wrapped = wrap_code(code, language, function_meta)
    passed = 0
    total = len(test_cases)
    first_failure = None
    compile_error = False

    for tc in test_cases:
        try:
            result = await execute_on_piston(wrapped, language, stdin=tc.get("input", ""))
        except (httpx.HTTPStatusError, httpx.TransportError) as e:
            # Piston itself refused or never answered this request. That is a
            # sandbox failure, not the student's code crashing, so it must not
            # become a recorded "Runtime Error" verdict (which /api/submit
            # writes to session_events and feeds to BKT as evidence the student
            # got it wrong). Found 2026-12-23 in a live test: a fresh account's
            # very first submit came back "Runtime Error, 0 of 8" for a stub
            # that the Run button had just executed fine, and the next submit
            # of the identical code graded Wrong Answer 3 of 8 -- the student
            # was penalised for a sandbox hiccup. Raising PistonBusyError makes
            # main.py's handler answer 503 "try again" and records nothing.
            raise PistonBusyError(f"Piston sandbox error: {str(e)[:200]}") from e

        run_result = result.get("run", {}) or {}
        compile_result = result.get("compile", {}) or {}

        if compile_result.get("code") and compile_result["code"] != 0:
            compile_error = True
            first_failure = {
                "input": tc.get("input", ""),
                "expected": tc.get("expected_output", ""),
                "actual": compile_result.get("stderr", "Compilation failed"),
                "verdict": "compile_error",
            }
            break

        if run_result.get("code") and run_result["code"] != 0:
            if not first_failure:
                first_failure = {
                    "input": tc.get("input", ""),
                    "expected": tc.get("expected_output", ""),
                    "actual": run_result.get("stderr", "Runtime error"),
                    "verdict": "runtime_error",
                }
            continue

        actual = _normalize_for_compare(run_result.get("stdout", ""))
        expected = _normalize_for_compare(tc.get("expected_output", ""))

        if actual == expected:
            passed += 1
        elif not first_failure:
            first_failure = {
                "input": tc.get("input", ""),
                "expected": expected,
                "actual": actual,
                "verdict": "wrong_answer",
            }

    if compile_error:
        verdict = "compile_error"
    elif passed == total and total > 0:
        verdict = "accepted"
    else:
        verdict = first_failure.get("verdict", "wrong_answer") if first_failure else "wrong_answer"

    return {
        "verdict": verdict,
        "passed": passed,
        "total": total,
        "first_failure": first_failure,
        "error_output": first_failure.get("actual", "") if first_failure else "",
    }


async def run_visible_cases(code: str, language: str, test_cases: List[Dict[str, Any]], function_meta: Optional[dict] = None) -> dict:
    """Run a small set of (caller-filtered, visible-only) test cases and
    return full per-case detail — used by the /api/run "dry run" endpoint,
    which needs the actual stdout for every case to render in the UI, not
    just the first failure the way run_test_cases() (used by /api/submit)
    does. The caller is responsible for making sure `test_cases` contains no
    hidden cases before calling this."""
    wrapped = wrap_code(code, language, function_meta)
    results: List[Dict[str, Any]] = []
    passed = 0
    compile_error = False
    busy = False

    for tc in test_cases:
        try:
            result = await execute_on_piston(wrapped, language, stdin=tc.get("input", ""))
        except (PistonBusyError, httpx.HTTPStatusError, httpx.TransportError):
            # Same reasoning as run_test_cases(): a sandbox failure is not the
            # student's runtime error, so report "busy" (503) instead of a
            # misleading per-case "Runtime Error".
            busy = True
            break

        run_result = result.get("run", {}) or {}
        compile_result = result.get("compile", {}) or {}

        if compile_result.get("code") and compile_result["code"] != 0:
            compile_error = True
            results.append({
                "input": tc.get("input", ""),
                "expected_output": tc.get("expected_output", ""),
                "actual_output": compile_result.get("stderr", "Compilation failed"),
                "passed": False,
                "verdict": "compile_error",
            })
            break

        if run_result.get("code") and run_result["code"] != 0:
            results.append({
                "input": tc.get("input", ""),
                "expected_output": tc.get("expected_output", ""),
                "actual_output": run_result.get("stderr", "Runtime error"),
                "passed": False,
                "verdict": "runtime_error",
            })
            continue

        actual_raw = run_result.get("stdout", "")
        ok = _normalize_for_compare(actual_raw) == _normalize_for_compare(tc.get("expected_output", ""))
        if ok:
            passed += 1
        results.append({
            "input": tc.get("input", ""),
            "expected_output": tc.get("expected_output", ""),
            "actual_output": actual_raw.strip(),
            "passed": ok,
            "verdict": "accepted" if ok else "wrong_answer",
        })

    total = len(test_cases)
    if busy:
        verdict = "sandbox_busy"
    elif compile_error:
        verdict = "compile_error"
    elif passed == total and total > 0:
        verdict = "accepted"
    else:
        verdict = next((r["verdict"] for r in results if not r["passed"]), "wrong_answer")

    return {
        "verdict": verdict,
        "passed": passed,
        "total": total,
        "results": results,
        "busy": busy,
    }
