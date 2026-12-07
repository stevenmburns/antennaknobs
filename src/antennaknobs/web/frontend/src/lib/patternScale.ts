import { useCallback, useSyncExternalStore } from "react";

// The polar pattern charts' radial scale (AC6LA, 2026-11-02/03).
//
// "arrl" and "eznec" are the same modified-logarithmic radius,
// r = R_max * 0.89^(-dB/3), dB down from the top of the scale: the first 3 dB
// step takes about a tenth of the radius and each later 3 dB step is 89 % of
// the one before, so the main lobe keeps its shape while sidelobes 20-30 dB
// down stay readable. They differ only in their rings (lib/refine.ts
// cutRings): the ARRL Antenna Book's, with a -3 dB half-power ring, or
// EZNEC's. "linear" is the scale the charts drew before: dBi linear in radius
// from a -20 dBi floor, which reads a null's depth directly but squashes
// everything below the floor onto the centre.
//
// The default comes from settings.toml's [pattern_chart] scale (the server
// validates it; "arrl" when the file says nothing), and a choice made in the
// gear menu is remembered in this browser over it: how you like to read a
// plot, not a property of the antenna. A module store (the zoOverride
// idiom), so every chart on the page agrees at once.

export type PatternScale = "arrl" | "eznec" | "linear";

export const PATTERN_SCALES: readonly PatternScale[] = ["arrl", "eznec", "linear"];

export const PATTERN_SCALE_LABELS: Record<PatternScale, string> = {
  arrl: "ARRL",
  eznec: "EZNEC",
  linear: "linear dB",
};

/** The built-in default, before settings.toml says otherwise. */
export const DEFAULT_PATTERN_SCALE: PatternScale = "arrl";

export const PATTERN_SCALE_KEY = "akb.patternScale.v1";

export function isPatternScale(v: unknown): v is PatternScale {
  return v === "arrl" || v === "eznec" || v === "linear";
}

/** The two scales drawn on the modified-log radius (their rings differ). */
export function isLogScale(scale: PatternScale): boolean {
  return scale !== "linear";
}

// The startup default: settings.toml's, once the page has read it.
let startDefault: PatternScale = DEFAULT_PATTERN_SCALE;

// localStorage is user-editable: anything that is not a scale reads as no
// browser choice, so the startup default applies.
function load(): PatternScale {
  try {
    const raw = localStorage.getItem(PATTERN_SCALE_KEY);
    return isPatternScale(raw) ? raw : startDefault;
  } catch {
    return startDefault;
  }
}

let cached: PatternScale | null = null;
const listeners = new Set<() => void>();

function notify(): void {
  for (const l of listeners) l();
}

/** The scale the charts draw with now. Also read outside React (the cut
 *  refinement planner, the settings save), so it is a plain function as well
 *  as a hook. */
export function getPatternScale(): PatternScale {
  if (cached === null) cached = load();
  return cached;
}

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
    // Nothing mounted: the next mount re-reads storage (which also gives
    // each test a fresh read of whatever it put there).
    if (listeners.size === 0) cached = null;
  };
}

/** The settings file's default, from the served startup settings. A browser
 *  that has made its own choice keeps it. */
export function setPatternScaleDefault(scale: PatternScale): void {
  if (!isPatternScale(scale) || scale === startDefault) return;
  startDefault = scale;
  cached = load();
  notify();
}

/** The gear menu's choice. Stored in this browser only when it differs from
 *  the startup default, so a browser that never chose follows the file. */
export function setPatternScale(scale: PatternScale): void {
  if (!isPatternScale(scale)) return;
  cached = scale;
  try {
    if (scale === startDefault) localStorage.removeItem(PATTERN_SCALE_KEY);
    else localStorage.setItem(PATTERN_SCALE_KEY, scale);
  } catch {
    /* storage disabled: the choice still holds for this page's life */
  }
  notify();
}

/** The polar charts' radial scale, and its setter. */
export function usePatternScale(): [PatternScale, (s: PatternScale) => void] {
  const scale = useSyncExternalStore(subscribe, getPatternScale, getPatternScale);
  const set = useCallback((s: PatternScale) => setPatternScale(s), []);
  return [scale, set];
}

// The fixed outer ring (AK#2141). Off, each chart's rim is the highest peak it
// draws (ARRL) or an adaptive top (linear), so two separate charts do not
// compare by lobe size. On, the rim of every polar chart is a dBi the user
// enters, on both scales, until unpinned. Per browser, like the scale, and
// stored as one JSON record so the entered value survives an unpin.

export type FixedRim = { enabled: boolean; dbi: number };

export const FIXED_RIM_MIN_DBI = -30;
export const FIXED_RIM_MAX_DBI = 40;
export const DEFAULT_FIXED_RIM_DBI = 10;
export const FIXED_RIM_KEY = "akb.patternFixedRim.v1";

const OFF_RIM: FixedRim = { enabled: false, dbi: DEFAULT_FIXED_RIM_DBI };

/** A rim value typed by the user: a finite number inside the allowed range,
 *  else null. Blank, "abc", "1e9" and NaN are all refused. */
export function parseRimDbi(text: string): number | null {
  const t = text.trim();
  if (t === "") return null;
  const n = Number(t);
  if (!Number.isFinite(n) || n < FIXED_RIM_MIN_DBI || n > FIXED_RIM_MAX_DBI)
    return null;
  return n;
}

/** What storage holds, read fresh (exported for the tests). */
export function loadRim(): FixedRim {
  try {
    const raw = localStorage.getItem(FIXED_RIM_KEY);
    if (raw === null) return OFF_RIM;
    const v: unknown = JSON.parse(raw);
    if (typeof v !== "object" || v === null) return OFF_RIM;
    const { enabled, dbi } = v as { enabled?: unknown; dbi?: unknown };
    const ok = typeof dbi === "number" && parseRimDbi(String(dbi)) !== null;
    return {
      enabled: enabled === true && ok,
      dbi: ok ? (dbi as number) : DEFAULT_FIXED_RIM_DBI,
    };
  } catch {
    return OFF_RIM;
  }
}

let cachedRim: FixedRim | null = null;
const rimListeners = new Set<() => void>();

/** The pinned rim record now (also read outside React, by the planner). */
export function getFixedRimState(): FixedRim {
  if (cachedRim === null) cachedRim = loadRim();
  return cachedRim;
}

/** The rim in dBi, or null when the pin is off: what cutDbiTop takes. */
export function getFixedRim(): number | null {
  const r = getFixedRimState();
  return r.enabled ? r.dbi : null;
}

function subscribeRim(onChange: () => void): () => void {
  rimListeners.add(onChange);
  return () => {
    rimListeners.delete(onChange);
    if (rimListeners.size === 0) cachedRim = null;
  };
}

/** Pin or unpin, and/or change the value. An out-of-range or non-finite dBi
 *  is ignored, so the chart can never be handed a bad rim. */
export function setFixedRim(next: Partial<FixedRim>): void {
  const cur = getFixedRimState();
  const dbi = next.dbi ?? cur.dbi;
  if (parseRimDbi(String(dbi)) === null) return;
  const rec: FixedRim = { enabled: next.enabled ?? cur.enabled, dbi };
  if (rec.enabled === cur.enabled && rec.dbi === cur.dbi) return;
  cachedRim = rec;
  try {
    if (!rec.enabled && rec.dbi === DEFAULT_FIXED_RIM_DBI)
      localStorage.removeItem(FIXED_RIM_KEY);
    else localStorage.setItem(FIXED_RIM_KEY, JSON.stringify(rec));
  } catch {
    /* storage disabled: the pin still holds for this page's life */
  }
  for (const l of rimListeners) l();
}

/** The fixed-rim record, and its setter. Components read `rim.enabled ?
 *  rim.dbi : null` for cutDbiTop. */
export function useFixedRim(): [FixedRim, (n: Partial<FixedRim>) => void] {
  const rim = useSyncExternalStore(subscribeRim, getFixedRimState, getFixedRimState);
  const set = useCallback((n: Partial<FixedRim>) => setFixedRim(n), []);
  return [rim, set];
}

/** The rim value for cutDbiTop from a record. */
export function rimOf(rim: FixedRim): number | null {
  return rim.enabled ? rim.dbi : null;
}

/** The chart's note when a lobe is above the pinned rim and so drawn clamped
 *  on it, else null. Names the highest such peak. */
export function rimClampNote(
  peaks: readonly number[],
  fixedRim: number | null,
): string | null {
  if (fixedRim === null) return null;
  const finite = peaks.filter(Number.isFinite);
  if (!finite.length) return null;
  const top = finite.reduce((a, b) => Math.max(a, b));
  if (top <= fixedRim) return null;
  return `peak ${top.toFixed(1)} dBi above the fixed ${fixedRim} dBi rim`;
}
