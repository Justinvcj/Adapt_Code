/**
 * Thin fetch client that talks to the FastAPI backend.
 *
 * - `credentials: 'include'` so the httpOnly `adaptcode_session` cookie flows.
 * - If `NEXT_PUBLIC_API_URL` is unset the client is "offline": every call
 *   throws `ApiOffline` and callers fall back to local / mock behaviour.
 * - Non-2xx responses throw `ApiError` carrying status + server-side detail.
 */

export const API_BASE = (process.env.NEXT_PUBLIC_API_URL || '').replace(/\/$/, '');
export const API_ENABLED = Boolean(API_BASE);

/**
 * F-17: CSRF token cache. The backend hands this back in the JSON body of
 * login / supabase-callback / refresh / me (it also sets the same value as
 * a non-httpOnly adaptcode_csrf cookie, but that cookie belongs to the API's
 * own origin — this frontend page can't read it via document.cookie across
 * origins, so the body is the only way this code ever sees the value). Kept
 * in memory only, not localStorage/sessionStorage: it's re-synced from /me
 * on every page load, and persisting it would outlive a cleared session.
 * Every state-changing request (core/csrf.py's middleware) must echo it as
 * the X-CSRF-Token header or the backend 403s.
 */
let csrfToken: string | null = null;
export function setCsrfToken(token: string | null) {
  csrfToken = token;
}

export class ApiOffline extends Error {
  constructor() {
    super('Backend not configured (NEXT_PUBLIC_API_URL is unset).');
    this.name = 'ApiOffline';
  }
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown, message?: string) {
    super(message ?? (typeof detail === 'string' ? detail : `Request failed with status ${status}`));
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

type FetchOpts = Omit<RequestInit, 'headers'> & {
  json?: unknown;
  headers?: Record<string, string>;
};

async function request<T>(path: string, opts: FetchOpts = {}): Promise<T> {
  if (!API_ENABLED) throw new ApiOffline();

  const { json, headers = {}, body, ...init } = opts;
  const url = `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;
  const method = (init.method || 'GET').toUpperCase();
  const isStateChanging = method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS';

  const res = await fetch(url, {
    ...init,
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(isStateChanging && csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
      ...headers,
    },
    body: json !== undefined ? JSON.stringify(json) : body,
  });

  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try { data = JSON.parse(text); } catch { data = text; }
  }

  if (!res.ok) {
    const detail = (data && typeof data === 'object' && 'detail' in data)
      ? (data as { detail: unknown }).detail
      : data;
    throw new ApiError(res.status, detail);
  }

  return data as T;
}

export const api = {
  get:  <T>(path: string, opts?: FetchOpts) => request<T>(path, { ...opts, method: 'GET' }),
  post: <T>(path: string, json?: unknown, opts?: FetchOpts) => request<T>(path, { ...opts, method: 'POST', json }),
  patch:<T>(path: string, json?: unknown, opts?: FetchOpts) => request<T>(path, { ...opts, method: 'PATCH', json }),
  del:  <T>(path: string, opts?: FetchOpts) => request<T>(path, { ...opts, method: 'DELETE' }),
};

// ---- typed call surface ----

export type ApiUser = {
  user_id: string;
  email: string;
  display_name: string | null;
  role: string | null;
  is_pro: boolean;
  leaderboard_opt_in: boolean;
  created_at: string;
};

export const authAPI = {
  me:       () => api.get<{ status: string; user: ApiUser; csrf_token: string }>('/api/auth/me'),
  login:    (email: string, password: string) =>
    api.post<{ status: string; csrf_token: string }>('/api/auth/login', { email, password }),
  register: (email: string, password: string, display_name?: string, turnstile_token?: string) =>
    api.post<unknown>('/api/auth/register', { email, password, display_name, turnstile_token }),
  logout:   () => api.post<unknown>('/api/auth/logout'),
  refresh:  () => api.post<{ status: string; csrf_token?: string }>('/api/auth/refresh'),
  identities:     () => api.get<{ status: string; providers: string[] }>('/api/auth/identities'),
  unlinkIdentity: (provider: string) =>
    api.post<{ status: string }>('/api/auth/unlink-identity', { provider }),
  export:         () => api.get<{
    status: string;
    exported_at: string;
    data: Record<string, unknown>;
  }>('/api/auth/export'),
  deleteAccount:  () => api.del<{ status: string }>('/api/auth/account'),
  updatePreferences: (leaderboard_opt_in: boolean) =>
    api.patch<{ status: string; leaderboard_opt_in: boolean }>('/api/auth/preferences', { leaderboard_opt_in }),
};

export type SubmitRequest = { problem_id: string; code: string; language: string };
export type SubmitResponse = {
  event_id: string;
  verdict: 'accepted' | 'wrong_answer' | 'runtime_error' | 'compile_error' | 'tle';
  runtime_ms: number | null;
  mastery_delta?: number;
  concept?: string;
  explanation?: string;
  // Fields the backend sends but the frontend previously ignored:
  test_cases_passed?: number;
  test_cases_total?: number;
  mastery?: Record<string, number>;        // concept → probability after update
  next_problem?: { id?: string; title?: string; concept?: string; difficulty?: string } | null;
  effective_weight?: number;
  explanation_status?: string;
  // 'run' vs 'submit' (default) — the Run button fills this with 'run' so the
  // result panel knows NOT to show mastery-gain / next-problem UI for what
  // is only a sandbox dry-run against the visible test case(s), never the
  // real grading pass.
  source?: 'run' | 'submit';
};

export type RunRequest = { problem_id: string; code: string; language: string };
export type RunCaseResult = {
  input: string;
  expected_output: string;
  actual_output: string;
  passed: boolean;
  verdict: string;
};
export type RunResponse = {
  verdict: 'accepted' | 'wrong_answer' | 'runtime_error' | 'compile_error';
  passed: number;
  total: number;
  results: RunCaseResult[];
};

export type ApiHistoryEvent = {
  event_id: string;
  concept_tag: string;
  difficulty_level: string;
  final_verdict: string;
  timestamp: string;
  problems: { title: string } | null;
};

export const historyAPI = {
  page: (page: number, limit = 50) =>
    api.get<{ status: string; data: ApiHistoryEvent[] }>(`/api/history?page=${page}&limit=${limit}`),
  /** Every submission event for the signed-in student, newest first. The
   *  backend caps a page at 50, so this pages until a short page (bounded by
   *  maxPages so a very long history can't fire unbounded requests). */
  all: async (maxPages = 20): Promise<ApiHistoryEvent[]> => {
    const out: ApiHistoryEvent[] = [];
    for (let p = 1; p <= maxPages; p++) {
      const r = await historyAPI.page(p, 50);
      const rows = r?.data ?? [];
      out.push(...rows);
      if (rows.length < 50) break;
    }
    return out;
  },
};

export const problemsAPI = {
  start:    (problem_id: string) => api.post<{ status: string }>('/api/start', { problem_id }),
  abandon:  (problem_id: string) => api.post<{ status: string }>('/api/abandon', { problem_id }),
  submit:   (req: SubmitRequest) => api.post<SubmitResponse>('/api/submit', req),
  run:      (req: RunRequest) => api.post<RunResponse>('/api/run', req),
  next:     (opts?: { easier?: boolean }) =>
    api.get<{ problem_id: string }>(opts?.easier ? '/api/next-problem?easier=true' : '/api/next-problem'),
  list:     () => api.get<{ status: string; data: ApiProblemSummary[] }>('/api/problems'),
  get:      (id: string) => api.get<{ status: string; problem: ApiProblem }>(`/api/problems/${id}`),
};

// ---- hints ----
// Backend record that a hint was actually revealed for the current attempt
// (see backend/app/routers/problems.py's /api/hints/reveal) — used so
// /api/submit can derive hint_used server-side instead of trusting a
// client-supplied flag.
export const hintsAPI = {
  reveal: (problem_id: string, tier: string) =>
    api.post<{ status: string }>('/api/hints/reveal', { problem_id, tier }),
};

export type ApiProblemSummary = {
  id: string;
  title: string;
  difficulty_level: 'easy' | 'medium' | 'hard';
  concept_tag: string;
  attempts?: number;
  accepted?: number;
  acceptance?: number | null;
};

export type ApiProblem = ApiProblemSummary & {
  problem_id: string;
  description: string;
  test_cases: Array<{ input: string; expected_output: string }>;
  hint_text?: string;
  starter_code?: Record<string, string>;
};

// ---- mastery + stats ----

export type ApiMasteryEntry = {
  concept_tag: string;
  mastery_probability: number;
  is_unlocked: boolean;
  prerequisites: string[];
  problems_attempted: number;
  problems_solved: number;
};

export const masteryAPI = {
  list: () => api.get<{ status: string; data: ApiMasteryEntry[] }>('/api/mastery'),
};

export type ApiStatsSummary = {
  total_problems_solved: number;
  total_sessions: number;
  current_streak: number;
  strongest_concept: string | null;
  weakest_concept: string | null;
  avg_mastery: number;
};

export const statsAPI = {
  summary: () => api.get<{ status: string; data: ApiStatsSummary }>('/api/stats'),
  heatmap: () => api.get<{ status: string; data: Array<{ date: string; count: number }> }>('/api/stats/heatmap'),
};

// ---- leaderboard ----

export type ApiLeaderboardEntry = {
  display_name: string | null;
  solved_count: number;
  avg_mastery: number;
};

export const leaderboardAPI = {
  list: () => api.get<{ status: string; data: ApiLeaderboardEntry[] }>('/api/leaderboard'),
};

// ---- problem of the day ----

export type ApiPotd = {
  problem_id: string;
  title: string;
  description: string;
  concept_tag: string;
  difficulty_level: 'easy' | 'medium' | 'hard';
  hint_text?: string | null;
  is_solved: boolean;
};

export const potdAPI = {
  today: () => api.get<{ status: string; data: ApiPotd }>('/api/problem/potd'),
};

// ---- admin ----

export type ApiAdminProblem = {
  problem_id: string;
  title: string;
  description: string;
  concept_tag: string;
  difficulty_level: 'easy' | 'medium' | 'hard';
  test_cases: Array<{ input: string; expected_output: string }>;
  hint_text?: string | null;
  solution_code?: string | null;
  solution_explanation?: string | null;
  starter_code?: Record<string, string> | null;
  created_at?: string;
};

export type ApiAdminStats = {
  total_users: number;
  total_sessions: number;
  total_submissions: number;
};

export type ApiAdminUser = {
  user_id: string;
  email: string;
  display_name: string | null;
  role: string | null;
  created_at: string;
};

export type ProblemInput = Omit<ApiAdminProblem, 'problem_id' | 'created_at'>;

export const adminAPI = {
  stats: () => api.get<{ status: string; data: ApiAdminStats }>('/api/admin/stats'),
  users: () => api.get<{ status: string; data: ApiAdminUser[] }>('/api/admin/users'),
  listProblems:   () => api.get<{ status: string; data: ApiAdminProblem[] }>('/api/admin/problems'),
  createProblem:  (p: ProblemInput) => api.post<{ status: string; data: ApiAdminProblem }>('/api/admin/problems', p),
  updateProblem:  (id: string, p: Partial<ProblemInput>) => api.patch<{ status: string; data: ApiAdminProblem }>(`/api/admin/problems/${id}`, p),
  deleteProblem:  (id: string) => api.del<{ status: string; deleted_id: string }>(`/api/admin/problems/${id}`),
};
