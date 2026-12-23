"use client";
import { useState, useRef, useEffect } from 'react';
import Logo from '@/components/adapt/Logo';
import { useParams, useRouter } from 'next/navigation';
import Link from 'next/link';
import dynamic from 'next/dynamic';
import {
  Menu, ChevronLeft, ChevronRight, Shuffle, Play, Check, FileText, Code2, Terminal,
  List, ThumbsUp, ThumbsDown, MessageSquare, Share2, Info, Bookmark, BookmarkCheck, Undo,
  Maximize2, Settings, Grid3x3, Lock, ClipboardCheck, FileCode, Lightbulb,
  KeyRound, Timer, Sparkles, X,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { LANG_NAMES } from '@/components/adapt/data';
import { PROBLEM_BANK, type Problem } from '@/data/problems';
import { CONCEPT_BY_ID, type ConceptId } from '@/data/concepts';
import HintsPanel from '@/components/adapt/HintsPanel';
import ExplanationPanel, { type Submission } from '@/components/adapt/ExplanationPanel';
import SubmissionsList from '@/components/adapt/SubmissionsList';
import { problemsAPI, API_ENABLED, ApiError, ApiOffline, type SubmitResponse } from '@/lib/api';
import { useAuth } from '@/lib/auth-context';

const MonacoEditor = dynamic(() => import('@monaco-editor/react'), { ssr: false });

const MONACO_LANG: Record<string, string> = {
  java: 'java', python: 'python', javascript: 'javascript', cpp: 'cpp',
};

type MinimalBackendProblem = {
  problem_id?: string;
  title: string;
  description: string;
  concept_tag: string;
  difficulty_level: 'easy' | 'medium' | 'hard';
  test_cases?: Array<{ input: string; expected_output: string; is_hidden?: boolean }>;
  hint_text?: string | null;
  starter_code?: Record<string, unknown>;
  // Backfilled 2026-12-14 (backend/scripts/backfill_problem_examples.py) --
  // previously the ingestion only copied `description`, which left every
  // problem's real examples/constraints missing from the UI entirely.
  examples?: Array<{ input: string; output: string; explanation?: string }>;
  constraints?: string[];
};

function adaptBackendProblem(b: MinimalBackendProblem, slug: string, fallback?: Problem): Problem {
  const diff = (b.difficulty_level.charAt(0).toUpperCase() + b.difficulty_level.slice(1)) as 'Easy' | 'Medium' | 'Hard';
  const firstVisible = (b.test_cases ?? []).find((t) => !t.is_hidden) ?? b.test_cases?.[0];
  // Every problem in the bank now ships real starters across all four
  // languages (PR #27 — backend/scripts/generate_starters.py). Just pass
  // them through; the Python-stub workaround and the lang-tab filter are
  // no longer needed.
  const starter: Record<string, string> = {
    java: typeof b.starter_code?.java === 'string' ? b.starter_code!.java as string : (fallback?.starter.java ?? ''),
    python: typeof b.starter_code?.python === 'string' ? b.starter_code!.python as string : (fallback?.starter.python ?? ''),
    javascript: typeof b.starter_code?.javascript === 'string' ? b.starter_code!.javascript as string : (fallback?.starter.javascript ?? ''),
    cpp: typeof b.starter_code?.cpp === 'string' ? b.starter_code!.cpp as string : (fallback?.starter.cpp ?? ''),
  };
  return {
    slug,
    id: fallback?.id ?? 0,
    title: b.title,
    concept: (b.concept_tag as ConceptId) ?? fallback?.concept ?? 'arrays',
    difficulty: diff,
    acceptance: fallback?.acceptance ?? 55,
    summary: fallback?.summary ?? ((b.description || '').split('\n')[0]?.slice(0, 180) || b.title),
    description: b.description,
    examples: (b.examples && b.examples.length > 0) ? b.examples : (fallback?.examples ?? []),
    constraints: (b.constraints && b.constraints.length > 0) ? b.constraints : (fallback?.constraints ?? []),
    hintText: b.hint_text ?? fallback?.hintText ?? null,
    starter: starter as Problem['starter'],
    solution: fallback?.solution ?? { java: '', python: '', javascript: '', cpp: '' },
    defaultTestcase: fallback?.defaultTestcase ?? {
      input: { stdin: firstVisible?.input ?? '' },
      expected: firstVisible?.expected_output ?? '',
    },
  };
}

export default function ProblemPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const { status: authStatus } = useAuth();
  const slug = params?.id || '';
  const staticFallback = PROBLEM_BANK[slug];
  const [problem, setProblem] = useState<Problem | undefined>(staticFallback);
  // 'idle' — nothing fetched yet; 'loading' — backend request in flight;
  // 'ready' — backend returned a problem (or we fell through to static);
  // 'auth' — backend 401'd, we need the user to sign in;
  // 'missing' — backend reached but slug genuinely does not exist.
  const [loadState, setLoadState] = useState<'idle' | 'loading' | 'ready' | 'auth' | 'missing'>(
    staticFallback ? 'ready' : (API_ENABLED ? 'loading' : 'missing'),
  );

  useEffect(() => {
    if (!API_ENABLED || !slug) return;
    let cancelled = false;
    (async () => {
      try {
        const r = await problemsAPI.get(slug);
        if (cancelled) return;
        if (r.problem) {
          setProblem(adaptBackendProblem(r.problem as MinimalBackendProblem, slug, staticFallback));
          setLoadState('ready');
        } else if (!staticFallback) {
          setLoadState('missing');
        }
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          if (!staticFallback) setLoadState('auth');
        } else if (err instanceof ApiError && err.status === 404) {
          if (!staticFallback) setLoadState('missing');
        } else if (err instanceof ApiOffline) {
          if (!staticFallback) setLoadState('missing');
        } else {
          // Network / 5xx — if we have no fallback, surface it as missing
          if (!staticFallback) setLoadState('missing');
        }
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug]);

  // Server-side timer: POST /api/start when the page mounts, POST /api/abandon
  // if the student navigates away without submitting. The backend uses the
  // start_time it stores to clamp client-reported time_on_task_seconds in
  // /api/submit (prevents spoofing the reward signal).
  //
  // Gated on authStatus !== 'loading': AuthProvider's own mount effect
  // fetches /api/auth/me and only then sets the in-memory CSRF token
  // (lib/api.ts's setCsrfToken) that this POST needs. On a fresh/hard page
  // load both effects fire at the same time, and without this gate /api/start
  // can race ahead of that token being set and get a 403 "CSRF token missing
  // or invalid" — caught and ignored either way (so no visible symptom), but
  // it silently drops the server-side start_time for that attempt. Confirmed
  // live via a real browser console 2026-12-10.
  const submittedRef = useRef(false);
  useEffect(() => {
    if (!API_ENABLED || !slug || authStatus === 'loading') return;
    let cancelled = false;
    (async () => {
      try { await problemsAPI.start(slug); } catch { /* 401 anon, or offline — fine */ }
    })();
    return () => {
      cancelled = true;
      if (submittedRef.current) return;
      // Fire-and-forget: the page is unmounting; we don't need to await.
      problemsAPI.abandon(slug).catch(() => { /* ignore */ });
    };
  }, [slug, authStatus]);

  const concept = problem ? CONCEPT_BY_ID[problem.concept] : undefined;
  // Only Python and Java are offered (2026-12-10): JavaScript and C++ were
  // dropped to cut submission load on the single-EC2-instance Piston sandbox.
  // The backend rejects any other language with a 400.
  const LANGS = ['python', 'java'] as const;
  const [pTab, setPTab] = useState<'desc' | 'hints' | 'explanation' | 'solutions' | 'submissions'>('desc');
  useEffect(() => {
    const h = typeof window !== 'undefined' ? window.location.hash.slice(1) : '';
    if (['desc', 'hints', 'explanation', 'solutions', 'submissions'].includes(h)) {
      setPTab(h as typeof pTab);
    }
  }, []);
  const [cTab, setCTab] = useState<'tc' | 'result'>('tc');
  const [lang, setLang] = useState<string>('python');
  const starter = (l: string) => problem?.starter[l as 'java' | 'python' | 'javascript' | 'cpp'] ?? '';
  const draftKey = (l: string) => `adaptcode.draft.${slug}.${l}`;
  const [code, setCode] = useState<string>(starter('python'));
  // Real local persistence backing the editor's "Restored from local" /
  // "Autosaved" status labels below -- previously both were hardcoded text
  // with no actual localStorage read/write anywhere in this file, so they
  // claimed a safety net that didn't exist (a student who navigated away
  // lost whatever they'd typed, with the UI falsely implying otherwise).
  const [restoredFromLocal, setRestoredFromLocal] = useState(false);
  const [attemptCount, setAttemptCount] = useState(1);
  const [compileErrors, setCompileErrors] = useState(0);
  const [running, setRunning] = useState(false);
  const [timeOnTask, setTimeOnTask] = useState(0);
  const [hintsRevealed, setHintsRevealed] = useState<('nudge'|'scaffold'|'near_solution')[]>([]);
  const [submissions, setSubmissions] = useState<Submission[]>([]);
  const [lastResult, setLastResult] = useState<SubmitResponse | null>(null);
  const latest = submissions[0];
  useEffect(() => {
    const t = setInterval(() => setTimeOnTask((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const [leftW, setLeftW] = useState(50);
  // "Save for later" never showed whether this problem was actually
  // bookmarked -- it always rendered the same static icon (Star, not even
  // Bookmark/BookmarkCheck despite Bookmark being imported and otherwise
  // unused in this file) regardless of localStorage state, so there was no
  // way to tell a saved problem from an unsaved one short of clicking and
  // reading the transient toast. /problems' own bookmark toggle already
  // does this correctly against the same `adaptcode.bookmarks.v1` key.
  const BOOKMARKS_KEY = 'adaptcode.bookmarks.v1';
  const [bookmarked, setBookmarked] = useState(false);
  useEffect(() => {
    if (!problem?.slug) return;
    try {
      const set = new Set<string>(JSON.parse(localStorage.getItem(BOOKMARKS_KEY) || '[]'));
      setBookmarked(set.has(problem.slug));
    } catch { /* storage disabled */ }
  }, [problem?.slug]);
  const defaultInput = problem?.defaultTestcase.input ?? {};
  const defaultExpected = problem?.defaultTestcase.expected ?? '';
  const [conBody, setConBody] = useState<React.ReactNode>(
    <>
      {Object.entries(defaultInput).map(([k, v]) => (
        <div key={k}>
          <div className="cl">{k} =</div>
          <div className="cv" style={{ color: 'var(--tx)' }}>{v}</div>
        </div>
      ))}
    </>
  );
  const dragRef = useRef(false);
  const containerRef = useRef<HTMLDivElement>(null);

  // Also re-syncs when `problem` itself changes identity (the real backend
  // problem replacing the initial static-fallback/undefined one once the
  // async fetch above resolves) -- without this, a student opening any
  // problem for the first time saw an empty or stale editor until they
  // manually switched languages or hit "Reset to starter code", because
  // `problem` arrives asynchronously after this effect's first run.
  //
  // Prefers a real saved draft (see the save effect below) over the starter
  // code when one exists for this problem+language, and tracks whether that
  // happened so the status bar can honestly say so instead of always
  // claiming "Restored from local" regardless of reality.
  useEffect(() => {
    let draft: string | null = null;
    try { draft = localStorage.getItem(draftKey(lang)); } catch { /* storage disabled */ }
    if (draft) {
      setCode(draft);
      setRestoredFromLocal(true);
    } else {
      setCode(starter(lang));
      setRestoredFromLocal(false);
    }
  }, [lang, problem]); // eslint-disable-line react-hooks/exhaustive-deps

  // Debounced autosave of the in-progress code to localStorage, per
  // problem+language, so the "Autosaved" label is true rather than cosmetic.
  useEffect(() => {
    const t = setTimeout(() => {
      try {
        if (code && code !== starter(lang)) {
          localStorage.setItem(draftKey(lang), code);
        } else {
          localStorage.removeItem(draftKey(lang));
        }
      } catch { /* storage disabled */ }
    }, 500);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, lang, slug]);

  useEffect(() => {
    const move = (e: MouseEvent) => {
      if (!dragRef.current || !containerRef.current) return;
      const b = containerRef.current.getBoundingClientRect();
      const p = ((e.clientX - b.left) / b.width) * 100;
      setLeftW(Math.max(25, Math.min(75, p)));
    };
    const up = () => { dragRef.current = false; document.body.style.cursor = ''; document.body.style.userSelect = ''; };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
    return () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up); };
  }, []);

  if (!problem) {
    const heading =
      loadState === 'loading' ? 'Loading problem…' :
      loadState === 'auth'    ? 'Sign in to open this problem' :
                                'Problem Not Available';
    const detail =
      loadState === 'loading' ? 'Fetching from the problem bank.' :
      loadState === 'auth'    ? 'This problem lives on the backend. Sign in to load it.' :
                                'The problem bank does not have this one yet.';
    return (
      <>
        <div className="prob-nav">
          <Link href="/" className="prob-nav-logo" style={{ marginRight: 4 }}>
            <Logo size={22} word={false} />
          </Link>
          <Link className="pn-item" href="/problems"><Menu /> Problem List</Link>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: 'calc(100vh - var(--nav-h))', flexDirection: 'column', gap: 12 }}>
          <h2 style={{ fontSize: 16 }}>{heading}</h2>
          <p style={{ color: 'var(--tx-2)', fontSize: 13 }}>{detail}</p>
          <div style={{ display: 'flex', gap: 8 }}>
            {loadState === 'auth' && (
              <button
                className="btn btn-primary"
                onClick={() => router.push(`/login?next=${encodeURIComponent(`/problem/${slug}`)}`)}
              >
                Sign in
              </button>
            )}
            <Link className="btn btn-outline" href="/problems"><ChevronLeft /> Back to Problems</Link>
          </div>
        </div>
      </>
    );
  }

  const runCode = async () => {
    if (!problem) return;
    setAttemptCount((n) => n + 1);
    setCTab('result');
    setRunning(true);
    setLastResult(null);
    setConBody(<div style={{ color: 'var(--tx-2)' }}>Running...</div>);

    // Offline / no backend: there is nothing real to run against, so fall
    // back to the static example display rather than fake a pass.
    if (!API_ENABLED) {
      setTimeout(() => {
        const inputLine = Object.entries(defaultInput).map(([k, v]) => `${k} = ${v}`).join(', ');
        setConBody(
          <>
            <div style={{ color: 'var(--tx-2)', fontWeight: 600, marginBottom: 8 }}>Offline — backend not configured</div>
            <div className="cl">Input</div><div className="cv">{inputLine}</div>
            <div className="cl">Expected</div><div className="cv" style={{ color: 'var(--tx)' }}>{defaultExpected}</div>
          </>
        );
        setRunning(false);
      }, 400);
      return;
    }

    try {
      const res = await problemsAPI.run({ problem_id: problem.slug, code, language: lang });
      setRunning(false);
      const isAccepted = res.verdict === 'accepted';
      setLastResult({
        event_id: '',
        verdict: res.verdict,
        runtime_ms: null,
        test_cases_passed: res.passed,
        test_cases_total: res.total,
        source: 'run',
      });
      setConBody(
        <>
          {res.results.map((r, i) => (
            <div key={i} style={{ marginBottom: 10 }}>
              <div className="cl">Input</div><div className="cv">{r.input}</div>
              <div className="cl">Output</div>
              <div className="cv" style={{ color: r.passed ? 'var(--tx)' : 'var(--hard)' }}>{r.actual_output || '(no output)'}</div>
              <div className="cl">Expected</div><div className="cv" style={{ color: 'var(--tx)' }}>{r.expected_output}</div>
            </div>
          ))}
        </>
      );
      if (isAccepted) {
        toast.success(`${res.passed} of ${res.total} visible tests passed`);
      } else {
        toast.error('Not all visible tests passed');
      }
    } catch (err) {
      setRunning(false);
      setConBody(<div style={{ color: 'var(--hard)' }}>Could not run your code.</div>);
      if (err instanceof ApiError && err.status === 401) {
        toast.error('Sign in to run code');
      } else if (err instanceof ApiError && err.status === 503) {
        toast.error('Sandbox is busy — try again in a few seconds');
      } else if (err instanceof ApiError && err.status === 429) {
        toast.error('Too many runs — slow down a bit');
      } else {
        toast.error('Could not reach the sandbox');
      }
    }
  };

  // Map backend verdicts (snake_case) to the UI's display verdicts.
  const VERDICT_UI: Record<string, Submission['verdict']> = {
    accepted: 'Accepted',
    wrong_answer: 'Wrong Answer',
    runtime_error: 'Runtime Error',
    compile_error: 'Compile Error',
    tle: 'TLE',
  };

  const simulateSubmission = (): Submission => {
    const willPass = attemptCount >= 2 && Math.random() > 0.3;
    const runtime  = Math.floor(2 + Math.random() * 8);
    const mult     = hintsRevealed.includes('near_solution') ? 0.4
                   : hintsRevealed.includes('scaffold')      ? 0.7
                   : hintsRevealed.includes('nudge')         ? 0.9
                   : 1.0;
    return {
      id: `${Date.now()}`,
      at: Date.now(),
      verdict: willPass ? 'Accepted' : 'Wrong Answer',
      runtime_ms: willPass ? runtime : null,
      language: LANG_NAMES[lang] ?? lang,
      hints: [...hintsRevealed],
      mastery_delta: willPass ? 0.08 * mult : 0,
    };
  };

  const applySubmission = (sub: Submission) => {
    setSubmissions((prev) => [sub, ...prev]);
    setPTab('explanation');
    submittedRef.current = true;
    if (sub.verdict === 'Accepted') {
      const pts = (sub.mastery_delta * 100).toFixed(1);
      toast.success(`Accepted · ${sub.runtime_ms ?? '—'} ms · +${pts} pts mastery`, { duration: 4000 });
    } else {
      toast.error(`${sub.verdict} — tap Explanation`);
    }
  };

  const submitCode = async () => {
    if (!problem) return;
    const t = toast.loading('Submitting…');
    // Offline / no backend: keep the simulator.
    if (!API_ENABLED) {
      setTimeout(() => { toast.dismiss(t); applySubmission(simulateSubmission()); }, 900);
      return;
    }
    try {
      const res = await problemsAPI.submit({
        problem_id: problem.slug,
        code,
        language: lang,
      });
      toast.dismiss(t);
      setLastResult(res);
      const sub: Submission = {
        id: res.event_id,
        at: Date.now(),
        verdict: VERDICT_UI[res.verdict] ?? 'Wrong Answer',
        runtime_ms: res.runtime_ms,
        language: LANG_NAMES[lang] ?? lang,
        hints: [...hintsRevealed],
        mastery_delta: res.mastery_delta ?? 0,
      };
      applySubmission(sub);
    } catch (err) {
      toast.dismiss(t);
      // Never fake a grade when a real backend is configured. Until
      // 2026-12-23 every non-401 error here (sandbox busy 503, rate limit
      // 429, a 500, a network drop) fell through to simulateSubmission(),
      // which shows a random "Accepted"/"Wrong Answer" with a made-up mastery
      // gain that never reached the server. The simulator is only for the
      // offline build (API_ENABLED === false, handled above / ApiOffline).
      if (err instanceof ApiOffline) {
        applySubmission(simulateSubmission());
      } else if (err instanceof ApiError && err.status === 401) {
        toast.error('Sign in to submit for grading');
      } else if (err instanceof ApiError && err.status === 503) {
        toast.error('Sandbox is busy — your code was not graded. Try again in a few seconds.');
      } else if (err instanceof ApiError && err.status === 429) {
        toast.error('Too many submissions — wait a moment and try again');
      } else if (err instanceof ApiError && typeof err.detail === 'string' && err.status < 500) {
        toast.error(err.detail);
      } else {
        toast.error('Could not reach the grader — your code was not graded. Try again.');
      }
    }
  };

  return (
    <>
      <div className="prob-nav">
        <Link href="/" className="prob-nav-logo" style={{ marginRight: 10 }}>
          <Logo size={22} word={false} />
        </Link>
        <Link className="pn-item" href="/mastery"><Menu size={14} /> All concepts</Link>
        {concept && (
          <Link className="pn-item pn-item-concept" href={`/mastery/${concept.id}`}>
            <KeyRound size={13} /> {concept.title}
          </Link>
        )}
        <div className="pn-right">
          <button className="pn-run" onClick={runCode} disabled={running} title="Run against the visible testcase (Ctrl/Cmd+Enter)">
            <Play size={12} fill="currentColor" /> {running ? 'Running…' : 'Run'}
          </button>
          <button className="pn-submit" onClick={submitCode} title="Submit for grading">
            <ClipboardCheck size={14} /> Submit
          </button>
          <span className="pn-sep" />
          <button className="pn-icon" onClick={() => {
            navigator.clipboard?.writeText(code);
            toast.success('Code copied');
          }} title="Copy code"><FileText size={14} /></button>
          <button className="pn-icon" onClick={() => {
            if (document.fullscreenElement) document.exitFullscreen();
            else document.documentElement.requestFullscreen?.();
          }} title="Toggle fullscreen"><Maximize2 size={14} /></button>
        </div>
      </div>
      <div className="prob" ref={containerRef}>
        <div className="prob-l" style={{ width: `${leftW}%` }}>
          <div className="tabs">
            {([
              ['desc',         'Description',   FileText],
              ['hints',        'Hints',         Lightbulb],
              ['explanation',  'Explanation',   Sparkles],
              ['solutions',    'Solutions',     Code2],
              ['submissions',  'Submissions',   Terminal],
            ] as const).map(([k, l, Ic]) => (
              <span
                key={k}
                className={`tab ${pTab === k ? 'act' : ''} ${k === 'explanation' && latest ? 'tab-dot' : ''}`}
                onClick={() => setPTab(k)}
              >
                <Ic /> {l}
                {k === 'submissions' && submissions.length > 0 && <span className="tab-count">{submissions.length}</span>}
              </span>
            ))}
          </div>
          <div className="prob-l-body">
            {pTab === 'desc' && (
              <>
                <div className="p-title">
                  <h2>{problem.title}</h2>
                </div>
                <div className="p-tags">
                  <span className={`p-tag diff-${problem.difficulty === 'Easy' ? 'e' : problem.difficulty === 'Medium' ? 'm' : 'h'}`}>{problem.difficulty}</span>
                  {concept && (
                    <Link href={`/mastery/${concept.id}`} className="p-tag concept">
                      <KeyRound size={11} /> {concept.title} · teaches
                    </Link>
                  )}
                </div>
                <div className="p-desc">
                  <p>{problem.description}</p>
                  {problem.examples.map((ex, i) => (
                    <div className="p-ex" key={i}>
                      <strong>Example {i + 1}</strong>
                      {`${ex.input}\n→ ${ex.output}${ex.explanation ? `\n(${ex.explanation})` : ''}`}
                    </div>
                  ))}
                  {problem.constraints.length > 0 && (
                    <div className="p-constraints">
                      <h4>Constraints</h4>
                      <ul>{problem.constraints.map((c, i) => <li key={i}>{c}</li>)}</ul>
                    </div>
                  )}
                  {concept && (
                    <div className="p-teachbox">
                      <div className="p-teachbox-head"><Lightbulb size={13} /> Why this problem is here</div>
                      <p>{concept.long}</p>
                    </div>
                  )}
                </div>
              </>
            )}
            {pTab === 'hints' && (
              <HintsPanel
                problemId={problem.slug}
                hintText={problem.hintText}
                ctx={{
                  attempt_count:        attemptCount,
                  compile_errors:       compileErrors,
                  time_on_task_seconds: timeOnTask,
                  difficulty:           problem.difficulty,
                }}
                onRevealedChange={setHintsRevealed}
              />
            )}
            {pTab === 'explanation' && (
              <ExplanationPanel
                latest={latest}
                concept={problem.concept}
                onGoToHints={() => setPTab('hints')}
                hintsRevealed={hintsRevealed}
              />
            )}
            {pTab === 'solutions' && (
              <div style={{ padding: '4px 0' }}>
                <h3 style={{ fontSize: 14, marginBottom: 8 }}>Your accepted submissions</h3>
                <p style={{ fontSize: 13, color: 'var(--tx-2)', marginBottom: 12, lineHeight: 1.5 }}>
                  Every time you pass this problem, the code you submitted is saved below.
                  Community solutions arrive once we have enough signed-in users solving this one.
                </p>
                {(() => {
                  const accepted = submissions.filter((s) => s.verdict === 'Accepted');
                  if (accepted.length === 0) {
                    return (
                      <div style={{
                        padding: 20, border: '1px dashed var(--border)',
                        borderRadius: 'var(--r-md)', color: 'var(--tx-2)',
                        fontSize: 13, textAlign: 'center',
                      }}>
                        You haven&apos;t accepted this problem yet. Pass it once and your solution will appear here.
                      </div>
                    );
                  }
                  return (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                      {accepted.map((s) => (
                        <div
                          key={s.id}
                          style={{ padding: 12, border: '1px solid var(--border)', borderRadius: 'var(--r-md)' }}
                        >
                          <div style={{ fontWeight: 600, marginBottom: 4, fontSize: 13 }}>
                            Accepted · {s.runtime_ms ?? '—'} ms
                          </div>
                          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: 'var(--tx-2)' }}>
                            <span>{LANG_NAMES[s.language] || s.language} · {new Date(s.at).toLocaleString()}</span>
                            <span style={{ color: 'var(--solved)' }}>+{(s.mastery_delta * 100).toFixed(1)} pts mastery</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  );
                })()}
              </div>
            )}
            {pTab === 'submissions' && (
              <SubmissionsList submissions={submissions} />
            )}
          </div>
          <div className="p-bottom">
            <span className="p-session-stat"><Timer size={13} /> This session · <b>{Math.floor(timeOnTask / 60)}m {timeOnTask % 60}s</b></span>
            <span className="p-session-stat">Attempt <b>{attemptCount}</b></span>
            <span className="p-session-stat">Compile errors <b>{compileErrors}</b></span>
            <button
              className="p-bottom-action"
              style={bookmarked ? { color: 'var(--accent)' } : undefined}
              onClick={() => {
                let set = new Set<string>();
                try { set = new Set(JSON.parse(localStorage.getItem(BOOKMARKS_KEY) || '[]')); } catch {}
                if (set.has(problem.slug)) {
                  set.delete(problem.slug);
                  setBookmarked(false);
                  toast('Bookmark removed');
                } else {
                  set.add(problem.slug);
                  setBookmarked(true);
                  toast.success('Bookmarked');
                }
                try { localStorage.setItem(BOOKMARKS_KEY, JSON.stringify(Array.from(set))); } catch {}
              }}
              title={bookmarked ? 'Remove bookmark' : 'Save for later'}
            >{bookmarked ? <BookmarkCheck size={14} /> : <Bookmark size={14} />}</button>
            <button className="p-bottom-action" onClick={() => { navigator.clipboard?.writeText(window.location.href); toast.success('Link copied'); }} title="Copy link"><Share2 size={14} /></button>
          </div>
        </div>
        <div
          className="prob-div"
          onMouseDown={(e) => { dragRef.current = true; document.body.style.cursor = 'col-resize'; document.body.style.userSelect = 'none'; e.preventDefault(); }}
        />
        <div className="prob-r" style={{ flex: 'none', width: `${100 - leftW - 0.3}%` }}>
          <div className="ed-head">
            <span className="ed-label"><FileCode size={14} /> Code</span>
            <select className="lang-sel" value={lang} onChange={(e) => setLang(e.target.value)}>
              {LANGS.map((k) => (
                <option key={k} value={k}>{LANG_NAMES[k]}</option>
              ))}
            </select>
            <span className="ed-auto"><Lock size={11} /> Autosaved</span>
            <div className="ed-icons">
              <button
                className="ed-icon"
                title="Reset to starter code"
                onClick={() => {
                  setCode(starter(lang));
                  setRestoredFromLocal(false);
                  try { localStorage.removeItem(draftKey(lang)); } catch { /* storage disabled */ }
                  toast('Reset to starter code');
                }}
              ><Undo size={14} /></button>
            </div>
          </div>
          <div className="ed-area">
            <MonacoEditor
              height="100%"
              theme="vs-dark"
              language={MONACO_LANG[lang]}
              value={code}
              onChange={(v) => setCode(v || '')}
              options={{
                minimap: { enabled: false },
                fontSize: 13,
                fontFamily: "'Fira Code', 'Cascadia Code', monospace",
                lineNumbers: 'on',
                scrollBeyondLastLine: false,
                automaticLayout: true,
                tabSize: 4,
                padding: { top: 12 },
              }}
            />
          </div>
          <div className="ed-status"><span>{restoredFromLocal ? 'Restored from local' : 'Starter code'}</span><span>Ln 1, Col 1</span></div>
          <div className="console">
            <div className="con-tabs">
              {([['tc', 'Testcase', ClipboardCheck], ['result', 'Test Result', Terminal]] as const).map(([k, l, Ic]) => (
                <span key={k} className={`con-tab ${cTab === k ? 'act' : ''}`} onClick={() => setCTab(k)}><Ic /> {l}</span>
              ))}
            </div>
            <div className="con-body">
              {cTab === 'tc' ? (
                <>
                  {Object.entries(defaultInput).map(([k, v]) => (
                    <div key={k}>
                      <div className="cl">{k} =</div>
                      <div className="cv" style={{ color: 'var(--tx)' }}>{v}</div>
                    </div>
                  ))}
                </>
              ) : (
                <>
                  {conBody}
                  {/* ── result panel: test dots + mastery gain ── */}
                  {lastResult && (() => {
                    const passed = lastResult.test_cases_passed;
                    const total = lastResult.test_cases_total;
                    const isAccepted = lastResult.verdict === 'accepted';
                    const delta = lastResult.mastery_delta ?? 0;
                    const conceptTag = problem.concept;
                    const afterMastery = lastResult.mastery?.[conceptTag];
                    const showDots = typeof total === 'number' && typeof passed === 'number' && total <= 24;
                    const showCount = typeof total === 'number' && typeof passed === 'number' && total > 24;
                    const np = lastResult.next_problem;
                    // Run is a sandbox dry-run against the visible test case(s)
                    // only — never show "next problem" / "back to learning" as
                    // if the student had actually submitted for grading.
                    const isRun = lastResult.source === 'run';

                    return (
                      <div className="wr-panel">
                        {/* verdict header */}
                        <div className={`wr-verdict ${isAccepted ? 'ok' : 'fail'}`}>
                          {isAccepted ? <Check size={16} /> : <X size={16} />}
                          <span>
                            {isAccepted
                              ? (isRun ? 'Visible tests passed' : 'Accepted')
                              : (VERDICT_UI[lastResult.verdict] ?? lastResult.verdict)}
                          </span>
                          {typeof passed === 'number' && typeof total === 'number' && (
                            <span className="wr-counts">{passed} of {total} tests passed</span>
                          )}
                        </div>

                        {/* test dots */}
                        {showDots && (
                          <div className="wr-dots" role="img" aria-label={`${passed} of ${total} tests passed`}>
                            {Array.from({ length: total! }, (_, i) => (
                              <span key={i} className={`wr-dot ${i < passed! ? 'ok' : ''}`} style={{ '--i': i } as React.CSSProperties} />
                            ))}
                          </div>
                        )}
                        {showCount && (
                          <div className="wr-dot-count">{passed} / {total} tests</div>
                        )}

                        {/* mastery gain (accepted + delta > 0) */}
                        {isAccepted && delta > 0 && typeof afterMastery === 'number' && (
                          <div className="wr-gain">
                            <div className="wr-ring-wrap">
                              <svg className="wr-ring" viewBox="0 0 44 44" width="68" height="68">
                                <defs>
                                  <linearGradient id="wr-rg" x1="0" y1="0" x2="1" y2="1">
                                    <stop offset="0%" stopColor="var(--blue)" />
                                    <stop offset="100%" stopColor="var(--accent)" />
                                  </linearGradient>
                                </defs>
                                <circle cx="22" cy="22" r="18" fill="none" stroke="var(--bg-sf4)" strokeWidth="4" />
                                <circle cx="22" cy="22" r="18" fill="none" stroke="url(#wr-rg)" strokeWidth="4"
                                  strokeLinecap="round" pathLength="100"
                                  strokeDasharray="100"
                                  strokeDashoffset={100 - afterMastery * 100}
                                  style={{ transform: 'rotate(-90deg)', transformOrigin: 'center', transition: 'stroke-dashoffset 1.2s var(--ease)' }}
                                />
                              </svg>
                              <b className="wr-ring-pct">{Math.round(afterMastery * 100)}%</b>
                            </div>
                            <div className="wr-gain-info">
                              <b>{concept?.title ?? conceptTag}</b>
                              <span className="wr-gain-delta">
                                {Math.round((afterMastery - delta) * 100)}% → {Math.round(afterMastery * 100)}%
                              </span>
                            </div>
                          </div>
                        )}

                        {/* next problem or back to learn */}
                        {isAccepted && !isRun && (
                          <div className="wr-next">
                            {np?.id ? (
                              <Link href={`/problem/${np.id}`} className="btn btn-primary wr-next-btn">
                                Next problem{np.title ? `: ${np.title}` : ''}
                              </Link>
                            ) : (
                              <Link href="/learn" className="btn btn-primary wr-next-btn">
                                Back to learning
                              </Link>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })()}
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
