"use client";
import { useState, useEffect } from 'react';
import { Lightbulb, Lock, Unlock, Sparkles, AlertTriangle } from 'lucide-react';
import toast from 'react-hot-toast';
import {
  getHints, isHintAvailable, nextAvailableAt,
  TIER_LABEL, TIER_PENALTY_LABEL,
  type HintTier, type HintCtx, type Hint, type ProblemHints,
} from '@/data/hints';
import { hintsAPI } from '@/lib/api';

type Props = {
  problemId: string;
  ctx: HintCtx;
  // The catalog's real per-problem hint text (backend `problems.hint_text`),
  // when the backend has one. Found during a 2026-12-14 UI sweep: this panel
  // only ever looked up a tiny hardcoded demo dataset (getHints() below,
  // covering a couple of offline-fallback problems) and showed "No hints
  // available" for every real catalog problem, even ones with real hint
  // content in the database. Real hints are a flat string -- usually 1-2
  // LeetCode-style hints joined by a blank line, with no tier labels of
  // their own -- so they're mapped onto the existing nudge/scaffold/
  // near_solution slots in order (as many as exist), reusing the same
  // escalating-availability UX rather than inventing a new one.
  hintText?: string | null;
  onRevealedChange?: (revealed: HintTier[]) => void;
};

const ORDER: HintTier[] = ['nudge', 'scaffold', 'near_solution'];

function hintsFromRealText(hintText: string): ProblemHints {
  const pieces = hintText.split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean);
  const hints = {} as Record<HintTier, Hint>;
  ORDER.forEach((tier, i) => {
    const body = pieces[i];
    if (!body) return;
    hints[tier] = { tier, title: TIER_LABEL[tier], body, mastery_multiplier: 1 };
  });
  return { problem_id: '', hints };
}

export default function HintsPanel({ problemId, hintText, ctx, onRevealedChange }: Props) {
  const data = hintText ? hintsFromRealText(hintText) : getHints(problemId);
  const [revealed, setRevealed] = useState<Set<HintTier>>(new Set());
  const [confirmTier, setConfirmTier] = useState<HintTier | null>(null);

  useEffect(() => {
    onRevealedChange?.(ORDER.filter((t) => revealed.has(t)));
  }, [revealed, onRevealedChange]);

  if (!data) {
    return (
      <div className="hint-empty">
        <Lightbulb size={32} />
        <p>No hints available for this problem yet.</p>
      </div>
    );
  }

  const availableTiers = ORDER.filter((t) => data.hints[t]);

  // Ordering is relative to `availableTiers`, not the fixed 3-slot `ORDER`
  // -- real hint_text data often only fills 1-2 of the 3 slots (see
  // hintsFromRealText above), so a problem with only scaffold+near_solution
  // content must let scaffold unlock first, not perpetually block on a
  // nudge tier that was never rendered.
  const canUnlock = (tier: HintTier): boolean => {
    const idx = availableTiers.indexOf(tier);
    for (let i = 0; i < idx; i++) if (!revealed.has(availableTiers[i])) return false;
    return true;
  };

  const reveal = (tier: HintTier, forceEarly = false) => {
    setRevealed((prev) => new Set(prev).add(tier));
    setConfirmTier(null);
    toast.success(
      forceEarly ? `${TIER_LABEL[tier]} unlocked early — mastery penalty applied.` : `${TIER_LABEL[tier]} unlocked.`,
      { icon: forceEarly ? '⚠️' : '💡' }
    );
    // Tell the backend a hint was actually revealed so /api/submit can
    // derive hint_used server-side (see HintRevealRequest in
    // backend/app/routers/problems.py) instead of trusting a client flag.
    // Fire-and-forget: offline/local dev (ApiOffline) or a transient
    // network error here must never block the hint from showing.
    hintsAPI.reveal(problemId, tier).catch(() => {});
  };

  return (
    <div className="hints-panel">
      <div className="hints-intro">
        <Sparkles size={14} />
        <span>
          {availableTiers.length === 1 ? 'One hint.' : `${availableTiers.length} hints.`} Opening
          {availableTiers.length === 1 ? ' it applies' : ' any of them applies'} the same flat mastery-credit penalty on your next correct solve — it isn&apos;t graduated by tier.
        </span>
      </div>

      {availableTiers.map((tier) => {
        const hint = data.hints[tier]!;
        const available = isHintAvailable(ctx, tier);
        const isRevealed = revealed.has(tier);
        const canOrder = canUnlock(tier);

        return (
          <div
            key={tier}
            className={`hint-card ${isRevealed ? 'revealed' : available && canOrder ? 'available' : 'locked'}`}
          >
            <div className="hint-head">
              <div className="hint-badge">
                {isRevealed ? <Unlock size={14} /> : <Lock size={14} />}
                {TIER_LABEL[tier]}
              </div>
              <span className="hint-penalty">{TIER_PENALTY_LABEL[tier]}</span>
            </div>

            {isRevealed ? (
              <>
                <h4 className="hint-title">{hint.title}</h4>
                <div className={`hint-body ${tier === 'near_solution' ? 'mono' : ''}`}>{hint.body}</div>
              </>
            ) : (
              <>
                <div className="hint-status">
                  {available && canOrder
                    ? 'Ready to reveal.'
                    : !canOrder
                    ? `Unlock ${TIER_LABEL[availableTiers[availableTiers.indexOf(tier) - 1]]} first.`
                    : nextAvailableAt(ctx, tier)}
                </div>
                <div className="hint-progress">
                  Attempt <b>{ctx.attempt_count}</b> · {ctx.compile_errors} compile errors · {ctx.time_on_task_seconds}s
                </div>
                <div className="hint-actions">
                  {available && canOrder ? (
                    <button className="btn btn-primary btn-sm" onClick={() => reveal(tier)}>
                      Reveal {TIER_LABEL[tier]}
                    </button>
                  ) : canOrder ? (
                    <button className="btn btn-ghost btn-sm" onClick={() => setConfirmTier(tier)}>
                      Reveal early
                    </button>
                  ) : null}
                </div>
              </>
            )}
          </div>
        );
      })}

      {confirmTier && (
        <div className="hint-confirm">
          <div className="hint-confirm-box">
            <AlertTriangle size={28} color="var(--med)" />
            <h4>Reveal early?</h4>
            <p>
              {TIER_LABEL[confirmTier]} isn&apos;t available yet. Unlocking it now
              counts as if you&apos;d hit the threshold — the mastery penalty
              ({TIER_PENALTY_LABEL[confirmTier]}) applies on your next correct solve.
            </p>
            <div className="hint-confirm-actions">
              <button className="btn btn-ghost" onClick={() => setConfirmTier(null)}>Cancel</button>
              <button className="btn btn-primary" onClick={() => reveal(confirmTier, true)}>Reveal anyway</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
