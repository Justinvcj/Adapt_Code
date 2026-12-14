"use client";
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import {
  User, Mail, Phone, Key, GraduationCap, Palette, Target,
  Lightbulb, Gauge, EyeOff, Eye, Bell,
} from 'lucide-react';
import toast from 'react-hot-toast';
import Navbar from '@/components/adapt/Navbar';
import Footer from '@/components/adapt/Footer';
import { usePrefs, useProfile } from '@/lib/profile-store';
import { useAuth } from '@/lib/auth-context';
import { authAPI, ApiError, ApiOffline, API_ENABLED } from '@/lib/api';

type TabKey = 'account' | 'learning' | 'appearance' | 'notif' | 'privacy';

const TABS: { k: TabKey; label: string; icon: typeof User }[] = [
  { k: 'account',    label: 'Account',             icon: User          },
  { k: 'learning',   label: 'Learning',            icon: GraduationCap },
  { k: 'appearance', label: 'Appearance',          icon: Palette       },
  { k: 'notif',      label: 'Notifications',       icon: Bell          },
  { k: 'privacy',    label: 'Privacy',             icon: EyeOff        },
];

/** Tiny visual swatch for each theme card. */
function ThemePreview({ theme }: { theme: 'dark' | 'light' | 'violet' }) {
  const palettes = {
    dark:   { bg: '#0A0C18', card: '#131629', ring: '#FFC53D', dot: '#8E97FF' },
    light:  { bg: '#F2F3F9', card: '#ffffff', ring: '#B07600', dot: '#4F5BE0' },
    violet: { bg: '#0A0C18', card: '#131629', ring: '#8E97FF', dot: '#A7AEFF' },
  };
  const p = palettes[theme];
  const stroke = theme === 'light' ? '#DFE2F0' : 'rgba(150,160,255,.16)';
  return (
    <div className="theme-preview" style={{ background: p.bg, borderColor: stroke }}>
      <div className="theme-preview-nav" style={{ borderColor: stroke }}>
        <span style={{ background: p.ring }} />
        <i style={{ background: stroke }} />
        <i style={{ background: stroke }} />
      </div>
      <div className="theme-preview-row">
        <svg viewBox="0 0 36 36" width="28" height="28">
          <circle cx="18" cy="18" r="14" fill="none" stroke={stroke} strokeWidth="3" />
          <circle cx="18" cy="18" r="14" fill="none" stroke={p.ring} strokeWidth="3" strokeDasharray="60 100" strokeLinecap="round" transform="rotate(-90 18 18)" />
        </svg>
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 4 }}>
          <i style={{ height: 5, borderRadius: 2, background: stroke, width: '70%' }} />
          <i style={{ height: 4, borderRadius: 2, background: stroke, width: '45%', opacity: 0.6 }} />
        </div>
        <span className="theme-preview-dot" style={{ background: p.dot }} />
      </div>
    </div>
  );
}

export default function SettingsPage() {
  const router = useRouter();
  const [tab, setTab] = useState<TabKey>('account');
  const { prefs, update, reset } = usePrefs();
  const { profile } = useProfile();
  const { user, logout } = useAuth();

  const [linked, setLinked] = useState<string[]>([]);
  const [linkedLoaded, setLinkedLoaded] = useState(false);
  const [busyProvider, setBusyProvider] = useState<string | null>(null);
  const [busyExport, setBusyExport] = useState(false);
  const [busyDelete, setBusyDelete] = useState(false);
  const [leaderboardOptIn, setLeaderboardOptIn] = useState(false);
  const [busyLeaderboard, setBusyLeaderboard] = useState(false);

  useEffect(() => {
    setLeaderboardOptIn(Boolean(user?.leaderboard_opt_in));
  }, [user?.leaderboard_opt_in]);

  const toggleLeaderboardOptIn = async (next: boolean) => {
    if (!API_ENABLED) { toast.error('Backend is not configured.'); return; }
    setBusyLeaderboard(true);
    setLeaderboardOptIn(next); // optimistic
    try {
      await authAPI.updatePreferences(next);
      toast.success(next ? 'You are now visible on the leaderboard' : 'You are now hidden from the leaderboard');
    } catch (err) {
      setLeaderboardOptIn(!next); // revert
      if (err instanceof ApiError) toast.error(typeof err.detail === 'string' ? err.detail : 'Could not update.');
      else if (err instanceof ApiOffline) toast.error('Cannot reach the backend.');
      else toast.error('Network error.');
    } finally {
      setBusyLeaderboard(false);
    }
  };

  useEffect(() => {
    if (!API_ENABLED) { setLinkedLoaded(true); return; }
    let cancelled = false;
    (async () => {
      try {
        const r = await authAPI.identities();
        if (!cancelled) setLinked(r.providers || []);
      } catch { /* leave empty */ }
      finally { if (!cancelled) setLinkedLoaded(true); }
    })();
    return () => { cancelled = true; };
  }, []);

  const disconnect = async (provider: 'google' | 'github') => {
    if (!API_ENABLED) {
      toast.error('Backend is not configured.');
      return;
    }
    if (!confirm(`Disconnect ${provider[0].toUpperCase() + provider.slice(1)} from your account?`)) return;
    setBusyProvider(provider);
    try {
      await authAPI.unlinkIdentity(provider);
      setLinked((prev) => prev.filter((p) => p !== provider));
      toast.success(`${provider[0].toUpperCase() + provider.slice(1)} disconnected`);
    } catch (err) {
      if (err instanceof ApiError) toast.error(typeof err.detail === 'string' ? err.detail : 'Could not disconnect.');
      else if (err instanceof ApiOffline) toast.error('Cannot reach the backend.');
      else toast.error('Network error.');
    } finally {
      setBusyProvider(null);
    }
  };

  const exportData = async () => {
    if (!API_ENABLED) { toast.error('Backend is not configured.'); return; }
    setBusyExport(true);
    try {
      const r = await authAPI.export();
      const blob = new Blob([JSON.stringify(r, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const stamp = new Date().toISOString().slice(0, 10);
      a.href = url;
      a.download = `adaptcode-export-${stamp}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast.success('Export downloaded');
    } catch (err) {
      if (err instanceof ApiError) toast.error(typeof err.detail === 'string' ? err.detail : 'Export failed.');
      else if (err instanceof ApiOffline) toast.error('Cannot reach the backend.');
      else toast.error('Network error.');
    } finally {
      setBusyExport(false);
    }
  };

  const deleteAccount = async () => {
    if (!API_ENABLED) { toast.error('Backend is not configured.'); return; }
    const email = user?.email || profile.name;
    const confirmation = prompt(
      `This will PERMANENTLY delete your account, mastery, submissions, and explanations.\n\n` +
      `Type "${email}" to confirm.`,
    );
    if (confirmation !== email) {
      if (confirmation !== null) toast.error('Confirmation did not match.');
      return;
    }
    setBusyDelete(true);
    try {
      await authAPI.deleteAccount();
      await logout();
      toast.success('Account deleted');
      router.push('/');
    } catch (err) {
      if (err instanceof ApiError) toast.error(typeof err.detail === 'string' ? err.detail : 'Delete failed.');
      else if (err instanceof ApiOffline) toast.error('Cannot reach the backend.');
      else toast.error('Network error.');
      setBusyDelete(false);
    }
  };

  const googleLinked = linked.includes('google');

  return (
    <>
      <Navbar active="settings" />
      <div className="land">
        <div className="set-wrap">
          <nav className="set-nav">
            <h2>Settings</h2>
            {TABS.map(({ k, label, icon: Ic }) => (
              <a key={k} className={`set-link ${tab === k ? 'act' : ''}`} onClick={() => setTab(k)}>
                <Ic size={14} style={{ marginRight: 8, verticalAlign: -2 }} />
                {label}
              </a>
            ))}
          </nav>
          <div className="set-body">
            {tab === 'account' && (
              <>
                <h3>Account</h3>
                <p className="set-sub">You can log in using your email, phone number, or AdaptCode ID.</p>
                <div className="set-row"><div className="set-row-icon"><User /></div><div><div className="set-row-label">Display name</div></div><div className="set-row-val">{user?.display_name || profile.display_name || profile.name || '—'}</div><div className="set-row-arrow" /></div>
                <div className="set-row"><div className="set-row-icon"><Mail /></div><div><div className="set-row-label">Email</div></div><div className="set-row-val">{user?.email || '—'}</div><div className="set-row-arrow" /></div>
                <div className="set-row"><div className="set-row-icon"><Phone /></div><div><div className="set-row-label">Member since</div></div><div className="set-row-val">{user?.created_at ? new Date(user.created_at).toLocaleDateString() : '—'}</div><div className="set-row-arrow" /></div>
                <div className="set-row"><div className="set-row-icon"><Key /></div><div><div className="set-row-label">Password</div></div><div className="set-row-val">••••••••</div><div className="set-row-arrow" /></div>
                <div className="set-section">
                  <h4>Social accounts</h4>
                  <p className="set-sub">Connect a social account to sign in to AdaptCode.</p>
                  <div className="social-row">
                    <div className="social-row-icon">
                      <svg viewBox="0 0 24 24" width="18" height="18">
                        <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92a5.06 5.06 0 01-2.2 3.32v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.1z" fill="#4285F4" />
                        <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
                        <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18A10.96 10.96 0 001 12c0 1.77.42 3.45 1.18 4.93l3.66-2.84z" fill="#FBBC05" />
                        <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335" />
                      </svg>
                    </div>
                    <div className="social-row-name">Google</div>
                    {!linkedLoaded ? (
                      <span style={{ fontSize: 12, color: 'var(--tx-3)' }}>…</span>
                    ) : googleLinked ? (
                      <button
                        className="btn-disconnect"
                        disabled={busyProvider === 'google'}
                        onClick={() => disconnect('google')}
                      >
                        {busyProvider === 'google' ? 'Disconnecting…' : 'Disconnect'}
                      </button>
                    ) : (
                      <span style={{ fontSize: 12, color: 'var(--tx-3)' }}>Not connected</span>
                    )}
                  </div>
                  {/* GitHub row removed 2026-12-14: no GitHub provider is
                      configured in Supabase, so this could never actually
                      connect -- see login/page.tsx for the full story. */}
                </div>
              </>
            )}

            {tab === 'learning' && (
              <>
                <h3>Learning</h3>
                <p className="set-sub">How AdaptCode adapts to you.</p>

                <div className="pref-group">
                  <div className="pref-label">
                    <Target size={14} /> Daily goal
                    <span className="pref-help">How many problems per day you&apos;re aiming for.</span>
                  </div>
                  <div className="pref-chips">
                    {[1, 3, 5, 10].map((n) => (
                      <button
                        key={n}
                        className={`pref-chip ${prefs.daily_goal === n ? 'act' : ''}`}
                        onClick={() => update({ daily_goal: n })}
                      >
                        {n} / day
                      </button>
                    ))}
                  </div>
                </div>

                <div className="pref-group">
                  <div className="pref-label">
                    <Lightbulb size={14} /> Hint policy
                    <span className="pref-help">When hints become available and how eagerly the UI surfaces them.</span>
                  </div>
                  <div className="pref-chips">
                    {([
                      ['strict',   'Strict',   'Only after you cross the thresholds'],
                      ['standard', 'Standard', 'The default thresholds (recommended)'],
                      ['eager',    'Eager',    'Surface hints sooner for easier practice'],
                    ] as const).map(([v, label, desc]) => (
                      <button
                        key={v}
                        className={`pref-chip pref-chip-wide ${prefs.hint_mode === v ? 'act' : ''}`}
                        onClick={() => update({ hint_mode: v })}
                      >
                        <b>{label}</b><span>{desc}</span>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="pref-group">
                  <div className="pref-label">
                    <Gauge size={14} /> Default difficulty
                    <span className="pref-help">Where the adaptive engine starts you for a new concept.</span>
                  </div>
                  <div className="pref-chips">
                    {(['adaptive', 'Easy', 'Medium', 'Hard'] as const).map((d) => (
                      <button
                        key={d}
                        className={`pref-chip ${prefs.default_difficulty === d ? 'act' : ''}`}
                        onClick={() => update({ default_difficulty: d })}
                      >
                        {d === 'adaptive' ? 'Let AdaptCode choose' : d}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="pref-group">
                  <div className="pref-label">
                    <Eye size={14} /> Explanations
                    <span className="pref-help">When to generate an AI explanation of your submission.</span>
                  </div>
                  <div className="pref-chips">
                    {([
                      ['on_wrong', 'On wrong answers'],
                      ['always',   'Every submission'],
                      ['never',    'Never'],
                    ] as const).map(([v, label]) => (
                      <button
                        key={v}
                        className={`pref-chip ${prefs.show_explanations === v ? 'act' : ''}`}
                        onClick={() => update({ show_explanations: v })}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="pref-foot">
                  <button className="btn btn-ghost" onClick={() => { reset(); toast('Learning preferences reset'); }}>
                    Reset to defaults
                  </button>
                  <span className="pref-saved">Changes save automatically</span>
                </div>
              </>
            )}

            {tab === 'appearance' && (
              <>
                <h3>Appearance</h3>
                <p className="set-sub">Three themes. Pick the one that lets you focus.</p>

                <div className="pref-group">
                  <div className="pref-label">
                    <Palette size={14} /> Theme
                    <span className="pref-help">Applies instantly, remembered across sessions.</span>
                  </div>
                  <div className="theme-cards">
                    {([
                      { k: 'dark',   label: 'Dark',   sub: 'Near-black + warm amber' },
                      { k: 'light',  label: 'Light',  sub: 'Paper white + muted copper' },
                      { k: 'violet', label: 'Violet', sub: 'Night surfaces + Iris accent' },
                    ] as const).map(({ k, label, sub }) => (
                      <button
                        key={k}
                        className={`theme-card ${prefs.theme === k ? 'act' : ''}`}
                        onClick={() => update({ theme: k })}
                        aria-pressed={prefs.theme === k}
                      >
                        <ThemePreview theme={k} />
                        <div className="theme-card-meta">
                          <b>{label}</b>
                          <span>{sub}</span>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="pref-group">
                  <label className="pref-toggle">
                    <input
                      type="checkbox"
                      checked={prefs.reduced_motion}
                      onChange={(e) => update({ reduced_motion: e.target.checked })}
                    />
                    <span>
                      <b>Reduce motion</b>
                      <small>Dim transitions and disable the pulse animations.</small>
                    </span>
                  </label>
                </div>
              </>
            )}

            {tab === 'notif' && (
              <>
                <h3>Notifications</h3>
                <p className="set-sub">Choose what you hear from AdaptCode.</p>
                <div className="pref-group">
                  <label className="pref-toggle">
                    <input
                      type="checkbox"
                      checked={prefs.notify_daily_streak}
                      onChange={(e) => update({ notify_daily_streak: e.target.checked })}
                    />
                    <span><b>Daily streak reminder</b><small>Pings you if you haven&apos;t solved anything by evening.</small></span>
                  </label>
                  <label className="pref-toggle">
                    <input
                      type="checkbox"
                      checked={prefs.notify_weekly_summary}
                      onChange={(e) => update({ notify_weekly_summary: e.target.checked })}
                    />
                    <span><b>Weekly summary</b><small>Mastery deltas, longest streak, top concept each week.</small></span>
                  </label>
                  <label className="pref-toggle">
                    <input
                      type="checkbox"
                      checked={prefs.notify_contest_reminders}
                      onChange={(e) => update({ notify_contest_reminders: e.target.checked })}
                    />
                    <span><b>Contest reminders</b><small>Day-of ping for contests you joined.</small></span>
                  </label>
                </div>
              </>
            )}

            {tab === 'privacy' && (
              <>
                <h3>Privacy</h3>
                <p className="set-sub">Who can see what you do on AdaptCode.</p>
                <div className="pref-group">
                  <label className="pref-toggle">
                    <input
                      type="checkbox"
                      checked={leaderboardOptIn}
                      disabled={busyLeaderboard}
                      onChange={(e) => toggleLeaderboardOptIn(e.target.checked)}
                    />
                    {' '}<span><b>Public profile</b><small>Your display name and solved count appear on the leaderboard. Off by default.</small></span>
                  </label>
                  {/* "Public submissions" removed 2026-12-14: no public-
                      submissions feature exists anywhere in the backend --
                      this toggle implied a privacy-relevant state change
                      that could never actually happen either way it sat. */}
                  <label className="pref-toggle">
                    <input
                      type="checkbox"
                      checked={prefs.share_telemetry}
                      onChange={(e) => update({ share_telemetry: e.target.checked })}
                    />
                    <span><b>Help improve AdaptCode</b><small>Share anonymised attempt patterns to tune the engine.</small></span>
                  </label>
                </div>
                <div className="pref-foot" style={{ marginTop: 16 }}>
                  <button
                    className="btn btn-ghost"
                    disabled={busyExport}
                    onClick={exportData}
                  >
                    {busyExport ? 'Exporting…' : 'Export my data'}
                  </button>
                  <button
                    className="btn btn-ghost"
                    style={{ color: 'var(--hard)' }}
                    disabled={busyDelete}
                    onClick={deleteAccount}
                  >
                    {busyDelete ? 'Deleting…' : 'Delete account'}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
        <Footer />
      </div>
    </>
  );
}
