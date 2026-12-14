"use client";
import { useEffect, useState, useCallback } from 'react';
import { Search } from 'lucide-react';
import Link from 'next/link';
import { PROBLEMS } from './data';
import { problemsAPI, API_ENABLED } from '@/lib/api';

type Row = { id: number; title: string; diff: 'Easy' | 'Medium' | 'Hard'; slug: string };

// Matches titleToSlug() in app/(app)/problems/page.tsx -- the backend's own
// slug resolution (_build_slug_map() in app/routers/problems.py) is built
// from exactly this transform of each problem's title, so it must stay
// identical to both.
function titleToSlug(title: string): string {
  return title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

const FALLBACK_ROWS: Row[] = PROBLEMS.map((p) => ({
  id: p.id, title: p.title, diff: p.diff, slug: p.id === 1 ? 'two-sum' : 'coming-soon',
}));

export default function SearchModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [q, setQ] = useState('');
  const [focus, setFocus] = useState(-1);
  // Real catalog titles/slugs from the backend -- previously this modal
  // only ever searched the static offline-fallback PROBLEMS list and
  // hardcoded every result except "Two Sum" to link to /problem/coming-soon
  // regardless of what was actually clicked, so searching for any of the
  // other 472 real catalog problems was a guaranteed dead end. Found during
  // the 2026-12-14 UI sweep.
  const [rows, setRows] = useState<Row[]>(FALLBACK_ROWS);

  useEffect(() => {
    if (!API_ENABLED) return;
    let cancelled = false;
    (async () => {
      try {
        const r = await problemsAPI.list();
        if (!cancelled && r?.data) {
          setRows(r.data.map((p, i) => ({
            id: i + 1,
            title: p.title,
            diff: (p.difficulty_level.charAt(0).toUpperCase() + p.difficulty_level.slice(1)) as Row['diff'],
            slug: titleToSlug(p.title),
          })));
        }
      } catch { /* keep offline fallback */ }
    })();
    return () => { cancelled = true; };
  }, []);

  const results = (q
    ? rows.filter((p) => p.title.toLowerCase().includes(q.toLowerCase()))
    : rows
  ).slice(0, 8);

  useEffect(() => {
    if (open) { setQ(''); setFocus(-1); }
  }, [open]);

  const handleKey = useCallback((e: KeyboardEvent) => {
    if (!open) return;
    if (e.key === 'Escape') onClose();
    if (e.key === 'ArrowDown') { e.preventDefault(); setFocus((f) => Math.min(f + 1, results.length - 1)); }
    if (e.key === 'ArrowUp') { e.preventDefault(); setFocus((f) => Math.max(f - 1, 0)); }
    if (e.key === 'Enter' && focus >= 0) {
      const p = results[focus];
      if (p) { window.location.href = `/problem/${p.slug}`; onClose(); }
    }
  }, [open, results, focus, onClose]);

  useEffect(() => {
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [handleKey]);

  if (!open) return null;
  return (
    <div className="sm-overlay open" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="sm">
        <div className="sm-input">
          <Search />
          <input autoFocus placeholder="Search questions" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="sm-results">
          {results.length === 0 ? (
            <div style={{ padding: 16, textAlign: 'center', color: 'var(--tx-2)', fontSize: 13 }}>No results found</div>
          ) : (
            results.map((p, i) => {
              const dc = p.diff === 'Easy' ? 'e' : p.diff === 'Medium' ? 'm' : 'h';
              return (
                <Link
                  key={p.id}
                  href={`/problem/${p.slug}`}
                  onClick={onClose}
                  className={`sm-r ${focus === i ? 'focused' : ''}`}
                >
                  <span className="num">{p.id}</span>
                  <span>{p.title}</span>
                  <span className="d"><span className={`diff diff-${dc}`}>{p.diff}</span></span>
                </Link>
              );
            })
          )}
        </div>
        <div className="sm-hint">
          <span><kbd>↑</kbd><kbd>↓</kbd> Navigate</span>
          <span><kbd>↵</kbd> Open</span>
          <span><kbd>esc</kbd> Close</span>
        </div>
      </div>
    </div>
  );
}
