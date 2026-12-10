"use client";
import { createContext, useContext, useEffect, useState, useCallback, ReactNode } from 'react';
import { authAPI, setCsrfToken, type ApiUser, ApiError, ApiOffline, API_ENABLED } from './api';

type Status = 'loading' | 'authed' | 'anonymous' | 'offline';

type AuthValue = {
  status: Status;
  user: ApiUser | null;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, displayName?: string, turnstileToken?: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
};

const AuthCtx = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<ApiUser | null>(null);
  const [status, setStatus] = useState<Status>(API_ENABLED ? 'loading' : 'offline');

  const refresh = useCallback(async () => {
    if (!API_ENABLED) { setStatus('offline'); return; }
    try {
      const { user, csrf_token } = await authAPI.me();
      setUser(user);
      setCsrfToken(csrf_token);
      setStatus('authed');
    } catch (e) {
      setUser(null);
      setCsrfToken(null);
      if (e instanceof ApiOffline) setStatus('offline');
      else setStatus('anonymous');
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  // F-34: the adaptcode_session cookie carries a 1-hour access_token with
  // no way to extend itself. While the app is open and the user is signed
  // in, silently mint a new one well before it expires so a student mid-
  // problem for over an hour doesn't get logged out under them. A failed
  // refresh (refresh_token also expired/revoked) is left alone here — the
  // next real API call will 401 and the normal "signed out" flow handles it.
  useEffect(() => {
    if (status !== 'authed') return;
    const REFRESH_INTERVAL_MS = 20 * 60 * 1000; // 1/3 of the 1h access_token lifetime
    const id = setInterval(() => {
      authAPI.refresh()
        .then((r) => { if (r.csrf_token) setCsrfToken(r.csrf_token); })
        .catch(() => { /* best-effort; next real call will 401 if truly expired */ });
    }, REFRESH_INTERVAL_MS);
    return () => clearInterval(id);
  }, [status]);

  const login = useCallback(async (email: string, password: string) => {
    await authAPI.login(email, password);
    await refresh();
  }, [refresh]);

  const register = useCallback(async (email: string, password: string, displayName?: string, turnstileToken?: string) => {
    await authAPI.register(email, password, displayName, turnstileToken);
    // /api/auth/register never sets the session cookie (it only creates the
    // Supabase user), so without this we'd leave the user in an anonymous
    // state after a successful sign-up. When "Confirm email" is disabled in
    // Supabase, the follow-up login mints the cookie and we're signed in.
    // When it's enabled, login legitimately 401s; we swallow it so the
    // register-then-"check your email" flow still works end-to-end.
    try {
      await authAPI.login(email, password);
    } catch { /* confirmation required or similar — handled by the caller */ }
    await refresh();
  }, [refresh]);

  const logout = useCallback(async () => {
    try { await authAPI.logout(); } catch { /* best-effort */ }
    setUser(null);
    setCsrfToken(null);
    setStatus('anonymous');
  }, []);

  return (
    <AuthCtx.Provider value={{ status, user, login, register, logout, refresh }}>
      {children}
    </AuthCtx.Provider>
  );
}

export function useAuth(): AuthValue {
  const v = useContext(AuthCtx);
  if (!v) throw new Error('useAuth must be used inside <AuthProvider>');
  return v;
}

export { ApiError, ApiOffline };
