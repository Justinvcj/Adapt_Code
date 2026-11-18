"use client";
import { useMemo } from 'react';
import Link from 'next/link';
import { Lock, Network } from 'lucide-react';
import Navbar from '@/components/adapt/Navbar';
import Footer from '@/components/adapt/Footer';
import { CONCEPTS, CONCEPT_BY_ID, type ConceptId } from '@/data/concepts';
import { useLiveMastery, type LiveMasteryMap } from '@/lib/live-data';

const MASTERY_THRESHOLD = 0.85;

type GroupedConcept = {
  concept: (typeof CONCEPTS)[number];
  m: LiveMasteryMap[ConceptId];
};

export default function MasteryPage() {
  const { mastery } = useLiveMastery();

  const { inProgress, learned, locked } = useMemo(() => {
    const ip: GroupedConcept[] = [];
    const lr: GroupedConcept[] = [];
    const lk: GroupedConcept[] = [];

    for (const c of CONCEPTS) {
      const m = mastery[c.id];
      const entry = { concept: c, m };
      if (!m.unlocked) {
        lk.push(entry);
      } else if (m.mastery >= MASTERY_THRESHOLD) {
        lr.push(entry);
      } else {
        ip.push(entry);
      }
    }
    // In progress: weakest first
    ip.sort((a, b) => a.m.mastery - b.m.mastery);
    return { inProgress: ip, learned: lr, locked: lk };
  }, [mastery]);

  return (
    <>
      <Navbar active="mastery" />
      <div className="land">
        <main className="mast-main">
          <header className="mast-head" style={{ marginBottom: 8 }}>
            <div className="mast-head-text">
              <h1>Mastery</h1>
              <p>Twelve concepts, prerequisite-gated. Earn each ring to unlock what builds on top of it.</p>
            </div>
          </header>

          <div className="mc-summary">
            <span><b>{inProgress.length}</b> in progress</span>
            <span><b>{learned.length}</b> learned</span>
            <span><b>{locked.length}</b> locked</span>
            <Link href="/graph"><Network size={14} /> Concept map</Link>
          </div>

          {inProgress.length > 0 && (
            <div className="mc-group ac-rise" style={{ '--i': 0 } as React.CSSProperties}>
              <div className="mc-group-label">In progress</div>
              <div className="mc-rows">
                {inProgress.map(({ concept: c, m }) => {
                  const Icon = c.icon;
                  const total = c.problems.easy + c.problems.medium + c.problems.hard;
                  return (
                    <Link key={c.id} href={`/mastery/${c.id}`} className="mc-row" tabIndex={0}>
                      <div className="mc-row-icon"><Icon size={18} /></div>
                      <div className="mc-row-text">
                        <div className="mc-row-title">{c.title}</div>
                        <div className="mc-row-short">{c.short}</div>
                      </div>
                      <div className="mc-row-meter">
                        <div className="ac-meter"><span style={{ width: `${m.mastery * 100}%` }} /></div>
                      </div>
                      <div className="mc-row-pct">{Math.round(m.mastery * 100)}%</div>
                      <div className="mc-row-solved">{m.solved} solved</div>
                      <div className="mc-row-action">
                        <span style={{ color: 'var(--accent)', fontWeight: 560, fontSize: 13 }}>Practise</span>
                      </div>
                    </Link>
                  );
                })}
              </div>
            </div>
          )}

          {learned.length > 0 && (
            <div className="mc-group ac-rise" style={{ '--i': 1 } as React.CSSProperties}>
              <div className="mc-group-label">Learned</div>
              <div className="mc-rows">
                {learned.map(({ concept: c, m }) => {
                  const Icon = c.icon;
                  return (
                    <Link key={c.id} href={`/mastery/${c.id}`} className="mc-row" tabIndex={0}>
                      <div className="mc-row-icon" style={{ background: 'rgba(var(--accent-rgb),.12)', color: 'var(--accent)' }}><Icon size={18} /></div>
                      <div className="mc-row-text">
                        <div className="mc-row-title">{c.title}</div>
                        <div className="mc-row-short">{c.short}</div>
                      </div>
                      <div className="mc-row-meter">
                        <div className="ac-meter"><span style={{ width: `${m.mastery * 100}%` }} /></div>
                      </div>
                      <div className="mc-row-pct" style={{ color: 'var(--accent)' }}>{Math.round(m.mastery * 100)}%</div>
                      <div className="mc-row-solved">{m.solved} solved</div>
                      <div className="mc-row-action">
                        <span style={{ color: 'var(--accent)', fontWeight: 560, fontSize: 13 }}>Practise</span>
                      </div>
                    </Link>
                  );
                })}
              </div>
            </div>
          )}

          {locked.length > 0 && (
            <div className="mc-group ac-rise" style={{ '--i': 2 } as React.CSSProperties}>
              <div className="mc-group-label">Locked</div>
              <div className="mc-rows">
                {locked.map(({ concept: c, m }) => {
                  const Icon = c.icon;
                  const missingPrereqs = c.prereqs
                    .filter((p) => !mastery[p]?.unlocked || mastery[p].mastery < MASTERY_THRESHOLD)
                    .map((p) => CONCEPT_BY_ID[p]?.title ?? p);
                  return (
                    <div key={c.id} className="mc-row" style={{ opacity: 0.6, cursor: 'default' }}>
                      <div className="mc-row-icon"><Lock size={18} /></div>
                      <div className="mc-row-text">
                        <div className="mc-row-title">{c.title}</div>
                        <div className="mc-row-short">{c.short}</div>
                        {missingPrereqs.length > 0 && (
                          <div className="mc-row-lock"><Lock size={11} /> Needs {missingPrereqs.join(' & ')}</div>
                        )}
                      </div>
                      <div className="mc-row-meter">
                        <div className="ac-meter"><span style={{ width: '0%' }} /></div>
                      </div>
                      <div className="mc-row-pct">0%</div>
                      <div className="mc-row-solved">{m.solved} solved</div>
                      <div className="mc-row-action">
                        <button disabled>Locked</button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </main>
        <Footer />
      </div>
    </>
  );
}
