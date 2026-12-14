"use client";
import { useParams, useRouter } from 'next/navigation';
import Link from 'next/link';
import { Play, ChevronRight, Lock } from 'lucide-react';
import Navbar from '@/components/adapt/Navbar';
import Footer from '@/components/adapt/Footer';
import { CONCEPT_BY_ID, type ConceptId } from '@/data/concepts';
import { PROBLEM_LIST, PROBLEMS_BY_CONCEPT } from '@/data/problems';
import toast from 'react-hot-toast';
import { useLiveMastery } from '@/lib/live-data';
import { useEffect, useState } from 'react';
import { problemsAPI, API_ENABLED, type ApiProblemSummary } from '@/lib/api';

const SLUG_BY_ID: Record<number, string> = PROBLEM_LIST.reduce((acc, p) => { acc[p.id] = p.slug; return acc; }, {} as Record<number, string>);

export default function ConceptMasteryPage() {
  const params = useParams<{ concept: string }>();
  const router = useRouter();
  const conceptId = (params?.concept as ConceptId) || null;
  const concept = conceptId ? CONCEPT_BY_ID[conceptId] : undefined;
  const { mastery: MASTERY } = useLiveMastery();

  // Live problem list — any problem whose concept_tag matches this page's concept.
  // Falls back to the static PROBLEM_LIST below when the backend is unreachable.
  const [livePids, setLivePids] = useState<ApiProblemSummary[] | null>(null);
  useEffect(() => {
    if (!API_ENABLED || !conceptId) return;
    let cancelled = false;
    (async () => {
      try {
        const r = await problemsAPI.list();
        if (!cancelled && r?.data) setLivePids(r.data.filter((p) => p.concept_tag === conceptId));
      } catch { /* stay with static fallback */ }
    })();
    return () => { cancelled = true; };
  }, [conceptId]);

  if (!concept) {
    return (
      <>
        <Navbar />
        <div style={{ padding: 60, textAlign: 'center' }}>
          <h2>Unknown concept</h2>
          <p style={{ color: 'var(--tx-2)', marginTop: 8 }}>
            <Link href="/mastery" style={{ color: 'var(--blue)' }}>← back to Mastery</Link>
          </p>
        </div>
      </>
    );
  }

  const m = MASTERY[concept.id];
  const Icon = concept.icon;

  // Real problems for this concept come first. When live data is available,
  // use it so newly-seeded problems show up without a frontend redeploy; else
  // fall back to the static PROBLEM_LIST so the catalogue is never empty.
  const conceptSlugs = new Set(PROBLEMS_BY_CONCEPT[concept.id] ?? []);
  // `st` ("solved"/"attempted"/"") isn't wired to real per-problem solve
  // status yet for live data -- always "" here -- but is typed as the full
  // union (not narrowed to the `""` literal) since the table below legitimately
  // checks for 'solved'/'attempted' and may be wired up later.
  type Status = '' | 'solved' | 'attempted';
  const inConcept = livePids
    ? livePids.map((p, i) => ({
        id: 10_000 + i,
        title: p.title,
        diff: (p.difficulty_level.charAt(0).toUpperCase() + p.difficulty_level.slice(1)) as 'Easy' | 'Medium' | 'Hard',
        acc: typeof p.acceptance === 'number' ? Math.round(p.acceptance * 100) : -1,
        st: '' as Status,
        _real: true,
        _slug: p.id,
      }))
    : PROBLEM_LIST
        .filter((p) => conceptSlugs.has(p.slug))
        .map((p) => ({ id: p.id, title: p.title, diff: p.difficulty, acc: p.acceptance, st: '' as Status, _real: true, _slug: p.slug }));
  // No more padding the table with unrelated random problems to hit a fixed
  // row count (found 2026-12-14: with the real 473-problem catalog live, a
  // concept with under 18 real problems -- e.g. basic_syntax has 17 -- was
  // getting padded with totally unrelated problems like "Merge Intervals"
  // under the heading "Problems in Basic Syntax". `scoped` is now just the
  // real list; a short concept shows fewer than 18 rows, honestly.
  const scoped = inConcept;

  // Difficulty breakdown and the "Solved X / Y" denominator used to come
  // from `concept.problems`, a hardcoded table that was never updated after
  // the real 473-problem catalog replaced the early mock data -- e.g. it
  // claimed basic_syntax has 24 problems, all Easy, when the live catalog
  // actually has 17 across Easy/Medium/Hard. Compute real counts from
  // `inConcept` (live data) when available; fall back to the static table
  // only when the backend is unreachable, same fallback policy as above.
  const difficulty = livePids
    ? inConcept.reduce(
        (acc, p) => {
          if (p.diff === 'Easy') acc.easy += 1;
          else if (p.diff === 'Medium') acc.medium += 1;
          else acc.hard += 1;
          return acc;
        },
        { easy: 0, medium: 0, hard: 0 },
      )
    : concept.problems;
  const total = livePids ? inConcept.length : concept.problems.easy + concept.problems.medium + concept.problems.hard;

  return (
    <>
      <Navbar active="mastery" />
      <div className="land">
        <main className="cm-main">
          <nav className="cm-breadcrumb">
            <Link href="/mastery">Mastery</Link>
            <ChevronRight size={12} />
            <span style={{ color: 'var(--tx)' }}>{concept.title}</span>
          </nav>

          <section className="cm-hero">
            <div className="cm-hero-icon">
              {m.unlocked
                ? <Icon size={32} color="var(--on-accent)" strokeWidth={1.75} />
                : <Lock size={28} color="var(--on-accent)" strokeWidth={1.75} />}
            </div>
            <div className="cm-hero-info">
              <h1>{concept.title}</h1>
              <p>{concept.long}</p>
              <div className="cm-hero-stats">
                <div><span>Mastery</span><b style={{ color: 'var(--accent)' }}>{Math.round(m.mastery * 100)}%</b></div>
                <div><span>Solved</span><b>{m.solved} / {total}</b></div>
                <div><span>Difficulty</span><b>{difficulty.easy}E · {difficulty.medium}M · {difficulty.hard}H</b></div>
                <div><span>State</span><b style={{ color: m.unlocked ? 'var(--solved)' : 'var(--tx-3)' }}>{m.unlocked ? 'Unlocked' : 'Locked'}</b></div>
              </div>
            </div>
            {m.unlocked && (
              <button className="btn btn-learn" onClick={() => router.push('/learn')}>
                <Play size={13} fill="currentColor" /> Continue learning
              </button>
            )}
          </section>

          <section>
            <div className="section-h">
              <h2 style={{ fontSize: 16 }}>Problems in {concept.title}</h2>
              <span className="meta">{scoped.length} shown · sorted by recommendation</span>
            </div>
            <table className="tbl">
              <thead>
                <tr>
                  <th style={{ width: 36 }}></th>
                  <th style={{ width: 56 }}>#</th>
                  <th>Title</th>
                  <th style={{ width: 100 }}>Acceptance</th>
                  <th style={{ width: 90 }}>Difficulty</th>
                </tr>
              </thead>
              <tbody>
                {scoped.map((p) => {
                  const dc = p.diff === 'Easy' ? 'e' : p.diff === 'Medium' ? 'm' : 'h';
                  return (
                    <tr key={p.id}>
                      <td>{p.st === 'solved' ? <span className="solved-icon">✓</span> : p.st === 'attempted' ? <span className="attempted-icon">○</span> : ''}</td>
                      <td style={{ color: 'var(--tx-2)' }}>{p.id}.</td>
                      <td className="t-link">
                        <Link
                          href={`/problem/${p._slug ?? SLUG_BY_ID[p.id] ?? 'coming-soon'}`}
                          style={{ color: 'inherit' }}
                          onClick={(e) => { if (!m.unlocked) { e.preventDefault(); toast('Concept is locked — complete prerequisites first.'); } }}
                        >
                          {p.title}
                        </Link>
                      </td>
                      <td>{p.acc < 0 ? <span style={{ color: 'var(--tx-3)' }}>—</span> : `${p.acc}%`}</td>
                      <td><span className={`diff diff-${dc}`}>{p.diff}</span></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
        </main>
        <Footer />
      </div>
    </>
  );
}
