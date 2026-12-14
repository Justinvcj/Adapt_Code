"use client";
import { useEffect, useState, useCallback } from 'react';

export type Profile = {
  name: string;
  display_name: string;
  avatar_data_uri: string | null;    // base64 data URI, null = initials fallback
  bio: string;
  socials: {
    github?: string;
    website?: string;
    twitter?: string;
    linkedin?: string;
  };
};

export type Theme = 'dark' | 'light' | 'violet';

export type LearningPrefs = {
  daily_goal: number;                       // problems/day target
  hint_mode: 'strict' | 'standard' | 'eager';
  default_difficulty: 'adaptive' | 'Easy' | 'Medium' | 'Hard';
  show_explanations: 'on_wrong' | 'always' | 'never';
  theme: Theme;
  reduced_motion: boolean;
  // Found 2026-12-14: the Notifications tab's three checkboxes were plain
  // uncontrolled <input defaultChecked> elements with no onChange handler
  // at all -- every other toggle on the Settings page persists via this
  // store, but these silently discarded any change and reset to their
  // hardcoded default on every reload. No email/push-sending backend
  // exists yet, so toggling these still doesn't cause a real notification
  // to be sent -- but the preference itself is now at least remembered,
  // consistent with the rest of this page, instead of being pure theater.
  notify_daily_streak: boolean;
  notify_weekly_summary: boolean;
  notify_contest_reminders: boolean;
  // Same fix, Privacy tab's "Help improve AdaptCode" toggle. Its sibling,
  // "Public submissions", was removed outright rather than wired up here:
  // no "public_submission"/anything like it exists anywhere in the backend
  // (grepped for it), so unlike notifications there's no real future
  // feature this represents -- it implied a privacy-relevant state
  // (your code becoming visible to others) that can never actually happen,
  // which is worse than inert, it's actively misleading either way the
  // toggle sits.
  share_telemetry: boolean;
};

// Empty defaults — each browser starts with no identity. Real values come
// from the authenticated user via useAuth(); the edit modal is what writes
// into this store. Shipping hardcoded demo values meant a brand-new signup
// saw someone else's name and handle on the home page.
const DEFAULT_PROFILE: Profile = {
  name: '',
  display_name: '',
  avatar_data_uri: null,
  bio: '',
  socials: {},
};

const DEFAULT_PREFS: LearningPrefs = {
  daily_goal: 3,
  hint_mode: 'standard',
  default_difficulty: 'adaptive',
  show_explanations: 'on_wrong',
  theme: 'light',
  reduced_motion: false,
  notify_daily_streak: true,
  notify_weekly_summary: true,
  notify_contest_reminders: false,
  share_telemetry: true,
};

const PROFILE_KEY = 'adaptcode.profile.v1';
const PREFS_KEY   = 'adaptcode.prefs.v1';

function safeGet<T>(key: string, fallback: T): T {
  if (typeof window === 'undefined') return fallback;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return { ...fallback, ...JSON.parse(raw) };
  } catch {
    return fallback;
  }
}

function safeSet(key: string, value: unknown) {
  if (typeof window === 'undefined') return;
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* quota */ }
}

/**
 * useProfile — client-side profile store backed by localStorage.
 * Returns the profile and a setter that persists. Server-render safe
 * (returns defaults until hydrated, then syncs).
 */
export function useProfile() {
  const [profile, setProfile] = useState<Profile>(DEFAULT_PROFILE);
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    setProfile(safeGet(PROFILE_KEY, DEFAULT_PROFILE));
    setHydrated(true);
  }, []);

  const update = useCallback((patch: Partial<Profile>) => {
    setProfile((prev) => {
      const next = { ...prev, ...patch, socials: { ...prev.socials, ...(patch.socials || {}) } };
      safeSet(PROFILE_KEY, next);
      return next;
    });
  }, []);

  const reset = useCallback(() => {
    safeSet(PROFILE_KEY, DEFAULT_PROFILE);
    setProfile(DEFAULT_PROFILE);
  }, []);

  return { profile, update, reset, hydrated };
}

export function usePrefs() {
  const [prefs, setPrefs] = useState<LearningPrefs>(DEFAULT_PREFS);
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    setPrefs(safeGet(PREFS_KEY, DEFAULT_PREFS));
    setHydrated(true);
  }, []);

  const update = useCallback((patch: Partial<LearningPrefs>) => {
    setPrefs((prev) => {
      const next = { ...prev, ...patch };
      safeSet(PREFS_KEY, next);
      return next;
    });
  }, []);

  const reset = useCallback(() => {
    safeSet(PREFS_KEY, DEFAULT_PREFS);
    setPrefs(DEFAULT_PREFS);
  }, []);

  return { prefs, update, reset, hydrated };
}

export function getInitials(name: string): string {
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p[0]?.toUpperCase() ?? '').join('') || 'U';
}

/**
 * Read an image File and return a resized, compressed data URI
 * (max 256×256 to keep localStorage usage reasonable).
 */
export async function fileToAvatarDataUri(file: File): Promise<string> {
  const img = await new Promise<HTMLImageElement>((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const i = new Image();
    i.onload = () => { URL.revokeObjectURL(url); resolve(i); };
    i.onerror = (e) => { URL.revokeObjectURL(url); reject(e); };
    i.src = url;
  });

  const MAX = 256;
  const scale = Math.min(1, MAX / Math.max(img.width, img.height));
  const w = Math.round(img.width * scale);
  const h = Math.round(img.height * scale);
  const canvas = document.createElement('canvas');
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Canvas unavailable');
  ctx.drawImage(img, 0, 0, w, h);
  return canvas.toDataURL('image/jpeg', 0.82);
}
