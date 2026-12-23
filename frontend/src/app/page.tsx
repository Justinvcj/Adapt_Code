"use client";
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Play, Route, ChevronRight } from 'lucide-react';
import Navbar from '@/components/adapt/Navbar';
import Footer from '@/components/adapt/Footer';
import Onboarding from '@/components/adapt/Onboarding';
import Landing from '@/components/adapt/Landing';
import { CONCEPTS, CONCEPT_BY_ID } from '@/data/concepts';
import { useProfile } from '@/lib/profile-store';
import { useAuth } from '@/lib/auth-context';
import { useLiveMastery, useLiveStats, useLiveHeatmap, pickWeakestUnlocked } from '@/lib/live-data';

const LEARNED = 0.85;
const DAYS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];

function greeting(): string {
  const h = new Date().getHours();
  if (h < 5) return 'Still up';
  if (h < 12) return 'Good morning';
  if (h < 18) return 'Good afternoon';
  return 'Good evening';
}

// This week's submission counts (Monday..Sunday) from the real
// /api/stats/heatmap data -- previously `seededWeek(42)` (a hardcoded,
// seeded-PRNG fake week, identical for every account, every load) was
// shown here instead. Found during a 2026-12-14 UI sweep: the same "25
// submissions" and bar pattern appeared for every account tested, which
// is what gave it away -- real activity should vary per account.
function thisWeekCounts(entries: { date: string; count: number }[]): number[] {
  const byDate = new Map(entries.map((e) => [e.date, e.count]));
  const now = new Date();
  // ISO week: Monday = 0 .. Sunday = 6.
  const dow = (now.getDay() + 6) % 7;
  const monday = new Date(now);
  monday.setDate(now.getDate() - dow);
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(monday);
    d.setDate(monday.getDate() + i);
    const key = d.toISOString().slice(0, 10);
    return byDate.get(key) ?? 0;
  });
}

export default function TodayPage() {
  const router = useRouter();
  const { status, user } = useAuth();
  const { profile } = useProfile();
  const { mastery } = useLiveMastery();
  const { stats } = useLiveStats();
  const { entries: heatmapEntries } = useLiveHeatmap();

  if (status === 'loading') {
    return <div style={{ minHeight: '100dvh', background: 'var(--bg)' }} />;
  }
  if (status === 'anonymous') return <Landing />;

  const displayName = user?.display_name || profile.name || user?.email?.split('@')[0] || 'Learner';
  const firstName = displayName.split(/\s+/)[0];

  const entries = CONCEPTS.map((c) => ({ c, m: mastery[c.id] }));
  const learnedCount = entries.filter((e) => e.m.unlocked && e.m.mastery >= LEARNED).length;
  const inProgress = entries
    .filter((e) => e.m.unlocked && e.m.mastery < LEARNED)
    .sort((a, b) => a.m.mastery - b.m.mastery);
  const totalSolved = stats?.total_problems_solved
    ?? Object.values(mastery).reduce((a, b) => a + b.solved, 0);
  const streak = stats?.current_streak ?? 0;

  const nextId = pickWeakestUnlocked(mastery);
  const next = CONCEPT_BY_ID[nextId] ?? CONCEPTS[0];
  const nextM = mastery[next.id];
  const nextPct = Math.round((nextM?.mastery ?? 0) * 100);
  const opens = CONCEPTS.filter((c) => c.prereqs.includes(next.id) && !mastery[c.id]?.unlocked);
  const NextIcon = next.icon;

  const why = inProgress.length <= 1
    ? `${next.title} is the concept you have open right now, at ${nextPct}%.`
    : `${next.title} is the weakest of your ${inProgress.length} open concepts, at ${nextPct}%.`;
  const opensLine = opens.length
    ? ` Learning it opens ${opens.map((c) => c.title).join(' and ')}.`
    : '';

  const weekData = thisWeekCounts(heatmapEntries);
  const weekTotal = weekData.reduce((a, b) => a + b, 0);
  const weekMax = Math.max(...weekData, 1);

  return (
    <>
      <Navbar active="home" />
      <div className="land">
        <main className="td-wrap">
          <header className="td-head ac-rise">
            <div>
              <h1 className="td-greeting">{greeting()}, {firstName}</h1>
              <p className="td-sub">
                {inProgress.length === 0
                  ? 'Every open concept is learned. Review keeps them that way.'
                  : `${inProgress.length} ${inProgress.length === 1 ? 'concept' : 'concepts'} in progress.`}
              </p>
            </div>
          </header>

          <div className="td-grid">
            {/* ---- Stage card (left, 8 cols) ---- */}
            <section className="ac-stage td-c8 ac-rise" style={{ ['--i' as string]: 1 }}>
              <div className="ac-stage-body">
                <span className="ac-stage-label">Next up</span>
                <h2 className="ac-stage-title">
                  <span className="ac-stage-icon"><NextIcon size={22} strokeWidth={1.8} /></span>
                  {next.title}
                </h2>
                <p className="ac-stage-sub">{next.short}</p>

                <div className="ac-stage-meter" role="img" aria-label={`${next.title} mastery ${nextPct} percent`}>
                  <div className="ac-meter"><span style={{ width: `${nextPct}%` }} /></div>
                  <b>{nextPct}%</b>
                </div>

                <div className="ac-stage-why">
                  <Route size={18} />
                  <p>{why}{opensLine}</p>
                </div>

                <div className="ac-stage-actions">
                  <button className="btn btn-primary ac-btn-lg" onClick={() => router.push('/learn')}>
                    <Play size={15} fill="currentColor" /> Start practising
                  </button>
                  <button className="btn ac-btn-quiet ac-btn-lg" onClick={() => router.push('/learn?easier=1')}>Give me something easier</button>
                </div>
              </div>
            </section>

            {/* ---- Right stack (4 cols) ---- */}
            <div className="td-c4 td-stack">
              {/* Stats */}
              <div className="td-card ac-rise" style={{ ['--i' as string]: 2 }}>
                <div className="td-stats">
                  <div>
                    <span className="td-big">{learnedCount}</span>
                    <span className="td-stat-label">of 12 topics learned</span>
                  </div>
                  <div>
                    <span className="td-big">{totalSolved}</span>
                    <span className="td-stat-label">problems solved</span>
                  </div>
                  <div>
                    <span className="td-big">{streak}</span>
                    <span className="td-stat-label">day streak</span>
                  </div>
                </div>
              </div>

              {/* Weekly chart */}
              <div className="td-card ac-rise" style={{ ['--i' as string]: 3 }}>
                <div className="td-card-head">
                  <h3>This week</h3>
                  <span className="td-small">{weekTotal} submissions</span>
                </div>
                <div className="td-week">
                  {weekData.map((v, i) => (
                    <b key={i} style={{ ['--v' as string]: v / weekMax, ['--i' as string]: i }} />
                  ))}
                </div>
                <div className="td-week-days">
                  {DAYS.map((d, i) => <span key={i}>{d}</span>)}
                </div>
              </div>

              {/* Open topics */}
              <div className="td-card ac-rise" style={{ ['--i' as string]: 4 }}>
                <div className="td-card-head">
                  <h3>Open topics</h3>
                  <Link href="/mastery" className="td-see-all">See all</Link>
                </div>
                <div className="td-topics">
                  {inProgress.slice(0, 5).map(({ c, m }) => (
                    <Link key={c.id} href={`/mastery/${c.id}`} className="td-topic-row">
                      <span className="td-topic-name">{c.title}</span>
                      <span className="td-topic-pct">{Math.round(m.mastery * 100)}%</span>
                      <div className="ac-meter td-topic-meter"><span style={{ width: `${m.mastery * 100}%` }} /></div>
                      <ChevronRight size={14} />
                    </Link>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </main>
        <Footer />
      </div>
      <Onboarding />
    </>
  );
}
