"use client";
import { useEffect, useState } from 'react';
import Link from 'next/link';
import Navbar from '@/components/adapt/Navbar';
import Footer from '@/components/adapt/Footer';
import { leaderboardAPI, API_ENABLED, type ApiLeaderboardEntry } from '@/lib/api';
import { useAuth } from '@/lib/auth-context';

type Row = ApiLeaderboardEntry & { rank: number };

export default function LeaderboardPage() {
  const { user } = useAuth();
  const [rows, setRows] = useState<Row[]>([]);
  const [loading, setLoading] = useState(API_ENABLED);
  const [live, setLive] = useState(false);

  useEffect(() => {
    if (!API_ENABLED) { setLoading(false); return; }
    let cancelled = false;
    (async () => {
      try {
        const r = await leaderboardAPI.list();
        if (cancelled) return;
        const ranked: Row[] = (r?.data ?? [])
          .sort((a, b) => b.solved_count - a.solved_count || b.avg_mastery - a.avg_mastery)
          .map((e, i) => ({ ...e, rank: i + 1 }));
        setRows(ranked);
        setLive(true);
      } catch {
        // backend unreachable — keep empty state, UI handles it below
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  // F-25: the leaderboard API no longer returns user_id (it only exposes
  // display_name + rank to unauthenticated callers), so "is this me" is now
  // a best-effort match on display_name — it can't be exact if two opted-in
  // users share a display name.
  const myRow = user ? rows.find((r) => r.display_name === user.display_name) : null;

  return (
    <>
      <Navbar active="leaderboard" />
      <div className="land">
        <main className="mast-main">
          <header className="mast-head">
            <div className="mast-head-text">
              <h1>Leaderboard</h1>
              <p>Ranked by problems solved, with average mastery as the tie-break.</p>
            </div>
            {myRow && (
              <div className="mast-overall" style={{ textAlign: 'center' }}>
                <div style={{ fontSize: 44, fontWeight: 700, color: 'var(--accent)' }}>#{myRow.rank}</div>
                <div style={{ fontSize: 12, color: 'var(--tx-2)' }}>your rank</div>
              </div>
            )}
          </header>

          {loading && (
            <section style={{ padding: 60, textAlign: 'center', color: 'var(--tx-2)' }}>
              Loading leaderboard…
            </section>
          )}

          {!loading && rows.length === 0 && (
            <section style={{ padding: 60, textAlign: 'center', color: 'var(--tx-2)' }}>
              <p style={{ fontSize: 15 }}>
                {live
                  ? 'No ranked learners yet. Solve a problem to be the first on the board.'
                  : 'Leaderboard is offline. Try again in a moment.'}
              </p>
              <Link href="/learn" style={{ color: 'var(--accent)', marginTop: 12, display: 'inline-block' }}>
                Start learning →
              </Link>
            </section>
          )}

          {!loading && rows.length > 0 && (
            <section>
              <div className="section-h">
                <h2 style={{ fontSize: 16 }}>Top learners</h2>
                <span className="meta">{rows.length} ranked{live ? ' · live' : ''}</span>
              </div>
              {rows.length >= 3 && (
                <div className="ac-podium">
                  {[rows[1], rows[0], rows[2]].map((r) => {
                    const name = r.display_name || 'anonymous';
                    const isMe = user && r.display_name === user.display_name;
                    return (
                      <div key={r.rank} className={`ac-podium-step p${r.rank}`}>
                        <span className="ac-podium-avatar">{name.split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase()}</span>
                        <b>{name}{isMe ? ' (you)' : ''}</b>
                        <span className="ac-podium-meta">{r.solved_count} solved</span>
                        <span className="ac-podium-rank">{r.rank}</span>
                      </div>
                    );
                  })}
                </div>
              )}
              <table className="tbl">
                <thead>
                  <tr>
                    <th style={{ width: 70 }}>Rank</th>
                    <th>Learner</th>
                    <th style={{ width: 120 }}>Solved</th>
                    <th style={{ width: 140 }}>Avg mastery</th>
                  </tr>
                </thead>
                <tbody>
                  {(rows.length >= 3 ? rows.slice(3) : rows).map((r) => {
                    const isMe = user && r.display_name === user.display_name;
                    const name = r.display_name || 'anonymous';
                    return (
                      <tr key={r.rank} style={isMe ? { background: 'rgba(var(--accent-rgb),.08)' } : undefined}>
                        <td style={{ fontWeight: 600 }}>
                          {r.rank}
                        </td>
                        <td>
                          {name}
                          {isMe && <span style={{ color: 'var(--accent)', marginLeft: 8, fontSize: 11 }}>you</span>}
                        </td>
                        <td>{r.solved_count}</td>
                        <td>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                            <div style={{ flex: 1, maxWidth: 80, height: 5, background: 'var(--border-t)', borderRadius: 3, overflow: 'hidden' }}>
                              <div style={{ width: `${Math.round(r.avg_mastery * 100)}%`, height: '100%', background: 'var(--accent)' }} />
                            </div>
                            <span style={{ fontVariantNumeric: 'tabular-nums', color: 'var(--tx-2)' }}>{Math.round(r.avg_mastery * 100)}%</span>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </section>
          )}
        </main>
        <Footer />
      </div>
    </>
  );
}
