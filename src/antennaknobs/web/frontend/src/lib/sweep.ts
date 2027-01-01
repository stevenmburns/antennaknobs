import type { FillReport } from "./fillReport";
import type { SweepData } from "./api";
import { tunedInt } from "./tuning";
import { backendSupportsGround, type BackendEntry } from "./backends";
import type { GroundModel } from "./ground";
import type { BandSpec, ExampleDescriptor, SweepRangeSpec } from "./params";

// Sweep frequency plan: the freq list `runSweep` requests.
//
// ONE RANGE (AK#1682). The measurement-freq dial's travel IS the sweep
// range: `resolveSweepRange` produces a single `SweepRange` that the dial
// (VfoPanel) travels and the sweep grids (`sweepGrid`), so the two cannot
// disagree. It is seeded by a fixed precedence, first match wins:
//
//   1. "session" — the user's edit from the dial's right-click menu. Lives
//      in DesignSession state only; nothing persists to settings.toml. A
//      design switch or a band pick clears it.
//   2. "file"    — a file design's own sweep: the `.nec` FR card, the `.ssn`
//      Generator sweep (`sweep_range` with source "file").
//   3. "design"  — a Python design's `ui_params["sweep_range"]`, else its
//      `meas_freq_range` (the dial span it has always declared).
//   4. "policy"  — the design's `sweep_policy` (band lock or factors).
//   5. "default" — ×0.8–×1.25 of the anchor, log-spaced.
//
// Levels 2–3 are the server's (AK#1757): /examples serves them resolved, as
// `sweep_range`, from `frequency_range.declared` — the rule the CLI's
// `sweep --swr` and `analyze` read too — so this file only ranks them.
// Levels 4–5 hang on session state (the band tab, the dial lock) and stay
// here; the server's copy anchors them on the design's own frequency.
//
// "↺ design range" in the menu clears level 1, which lands on 2–5.
//
// Levels 4–5 are relative to an anchor. It must be STABLE while the dial
// moves — a window that followed measFreq would move under the dial that
// travels it — so an unlocked dial anchors on the selected measurement band
// (`measBandAnchor`), not on measFreq itself. Locked, measFreq follows the
// design frequency, and the policy's `anchor` picks between the two exactly
// as before.
//
// Band-locked policy: when the active band contains the anchor, the range is
// that band's [min_mhz, max_mhz], so the trace stays inside the band the
// user is tuning instead of bleeding into adjacent ones. Falls through to
// the multiplicative window if the anchor sits outside every band, or in one
// a design that declares its bands has no element for.
//
// Density: a range may carry its own (`step` MHz for lin, `points` — the
// total count across [lo, hi] — for log); that grid is always solved, and
// refinement still adds points between its points. A range with no density
// gets the historical count (below).
//
// Log density is a plain point count, not points-per-decade (AK#1682
// follow-up): a band-locked range like 14.0-14.35 MHz is 0.011 decades, so
// 17 points used to read back as "≈1,500 points/decade" in the menu. A
// served `points_per_decade` (backward compatibility only — the wire format
// is now `points`) is converted on arrival in `specRange`.
// Sommerfeld ground stays at half resolution when refinement is off:
// momwire 0.7.0's C++ fill + grid cache made warm sweeps fast (~30 ms per
// point once the per-frequency grids are cached; measured 0.6 s for 21
// points at 2 threads), but the FIRST sweep after enabling it still fills
// one grid per point (measured 4.3 s for 21 points at 2 threads; 41 would be
// ~9 s) — half resolution halves that cold hit. Fast (reflection-
// coefficient) ground and momwire PEC ground are cheap enough for full
// resolution.

export type SweepSpacing = "lin" | "log";

/** The one range (AK#1682): the dial's travel and the sweep's span, in MHz,
 *  with an optional density — `step` (MHz between points) when lin,
 *  `points` (the total count across [lo, hi]) when log. No density = the
 *  app's default count. */
export type SweepRange = {
  lo: number;
  hi: number;
  spacing: SweepSpacing;
  step?: number;
  points?: number;
  /** An explicit grid, swept as given (AK#1757 step 5 unit 4b: a design
   *  cell sweeps exactly the frequencies `antennaknobs analyze` sweeps on
   *  that design, which /analyses serves). `lo`/`hi` are its ends. */
  freqs?: number[];
  /** `freqs` is an analysis's explicit list (`Sweep(values=...)`, AK#1757
   *  step 5 unit 5): swept exactly, with no refinement between its points,
   *  as `antennaknobs analyze` sweeps it. */
  exact?: boolean;
};

/** Which rung of the precedence produced the range (see the header). */
export type SweepRangeLevel = "session" | "file" | "design" | "policy" | "default";

export type ResolvedSweepRange = { range: SweepRange; level: SweepRangeLevel };

/** Everything the range resolution reads. */
export type SweepRangeInputs = {
  currentExample: ExampleDescriptor | undefined;
  currentVariant: string;
  measLocked: boolean;
  measFreq: number;
  designFreq: number;
  currentBands: BandSpec[];
  freqWindowCeiling: number;
  /** The selected measurement band's snap frequency (designFreq before one
   *  is chosen) — the unlocked dial's stable anchor. Defaults to measFreq. */
  measBandAnchor?: number;
  /** The selected measurement band is a custom one (#1487): its window
   *  replaces the design's absolute range, as it replaced the file's dial
   *  span before AK#1682. */
  measBandIsCustom?: boolean;
  /** The bands the design declares, MHz (`operating_bands`, AK#2108): a band
   *  lock then takes only a band holding one of them, as the server's
   *  `frequency_range.design_range` does. None: any band. */
  operatingFreqs?: readonly number[];
  /** Level 1: the user's edit this session, or null. */
  sweepRangeEdit?: SweepRange | null;
};

/** The hosted instance refuses a sweep over this many points
 *  (`MAX_SWEEP_POINTS` in web/cost.py; tests/test_sweep_range_1682.py holds
 *  the two equal). A grid finer than this is clamped to it, and the range
 *  menu says so. */
export const MAX_SWEEP_POINTS = 500;

// A served density, whichever form it came in, as the state's own. The
// adapter (web/adapter.py) already converts a served `points_per_decade` to
// `points` before it reaches /examples, so that fallback is for a spec built
// some other way (a stale cache, a hand-built fixture) rather than the live
// wire format.
export function specRange(spec: SweepRangeSpec): SweepRange {
  const { lo, hi, spacing } = spec;
  const out: SweepRange = { lo, hi, spacing };
  if (spacing === "lin") {
    if (spec.step && spec.step > 0) out.step = spec.step;
    else if (spec.points && spec.points >= 2) out.step = (hi - lo) / (spec.points - 1);
  } else if (spec.points && spec.points >= 2) {
    out.points = spec.points;
  } else if (spec.points_per_decade && spec.points_per_decade > 0) {
    out.points = Math.max(
      2,
      Math.round(spec.points_per_decade * Math.log10(hi / lo)) + 1,
    );
  }
  return out;
}

/** Levels 2–5: the range "↺ design range" returns to. */
export function designSweepRange(inp: SweepRangeInputs): ResolvedSweepRange {
  const {
    currentExample,
    currentVariant,
    measLocked,
    measFreq,
    designFreq,
    currentBands,
    freqWindowCeiling,
    measBandAnchor = measFreq,
    measBandIsCustom = false,
    operatingFreqs = [],
  } = inp;
  if (!measBandIsCustom) {
    const spec = currentExample?.sweep_range ?? null;
    if (spec && spec.hi > spec.lo) {
      return { range: specRange(spec), level: spec.source === "file" ? "file" : "design" };
    }
  }
  const policy =
    currentExample?.variant_ui?.[currentVariant]?.sweep_policy ??
    currentExample?.sweep_policy;
  const measAnchor = measLocked ? measFreq : measBandAnchor;
  const anchor =
    !measLocked || policy?.anchor === "meas_freq" ? measAnchor : designFreq;
  const bandLocked = policy?.band_locked
    ? currentBands.find(
        (b) =>
          anchor >= b.min_mhz &&
          anchor <= b.max_mhz &&
          (operatingFreqs.length === 0 ||
            operatingFreqs.some((f) => f >= b.min_mhz && f <= b.max_mhz)),
      )
    : undefined;
  if (bandLocked) {
    return {
      range: { lo: bandLocked.min_mhz, hi: bandLocked.max_mhz, spacing: "log" },
      level: "policy",
    };
  }
  const loF = policy?.lo_factor ?? 0.8;
  const hiF = policy?.hi_factor ?? 1.25;
  return {
    range: {
      lo: Math.max(0.5, anchor * loF),
      hi: Math.min(freqWindowCeiling, anchor * hiF),
      spacing: "log",
    },
    level: loF !== 0.8 || hiF !== 1.25 ? "policy" : "default",
  };
}

/** The range in force: the session edit when there is one, else the
 *  design's (levels 2–5). */
export function resolveSweepRange(inp: SweepRangeInputs): ResolvedSweepRange {
  const edit = inp.sweepRangeEdit;
  if (edit && edit.hi > edit.lo && edit.lo > 0) {
    return { range: edit, level: "session" };
  }
  return designSweepRange(inp);
}

/** The point count a range with no density of its own gets. */
export function defaultSweepPoints(params: {
  backend: BackendEntry;
  groundEnabled: boolean;
  groundModel: GroundModel;
  /** Adaptive resolution is on for this session (the default): the base
   *  grid's job is then DETECTION, not resolution — it only has to land
   *  samples in a feature's tails for the refinement planner to dig in —
   *  so it starts lean and lets refinement spend points where the curve
   *  actually bends. 17 log-spaced (~6% spacing) keeps every plausible
   *  resonance signature within reach of at least one sample; much below
   *  15 the straddled-feature blindspot (a notch no sample touches at
   *  all) becomes a real risk. With refinement OFF the base grid IS the
   *  final rendering, so the historical 41 (21 on Sommerfeld ground)
   *  stays — the toggle must mean "today's behavior", not "coarser". */
  refineEnabled?: boolean;
}): number {
  const { backend, groundEnabled, groundModel, refineEnabled = true } = params;
  const slowGround =
    backendSupportsGround(backend) &&
    groundEnabled &&
    groundModel === "sommerfeld";
  return refineEnabled ? SWEEP_BASE_N : slowGround ? 21 : 41;
}

export type SweepGrid = {
  freqs: number[];
  /** Points the range's own density asks for, before the cap. */
  requested: number;
  /** The grid was clamped to `MAX_SWEEP_POINTS`. */
  clamped: boolean;
};

function linspace(lo: number, hi: number, n: number): number[] {
  if (n < 2) return [lo];
  return Array.from({ length: n }, (_, i) =>
    i === n - 1 ? hi : lo + (i / (n - 1)) * (hi - lo),
  );
}

function logspace(lo: number, hi: number, n: number): number[] {
  if (n < 2) return [lo];
  return Array.from({ length: n }, (_, i) =>
    Math.exp(Math.log(lo) + (i / (n - 1)) * (Math.log(hi) - Math.log(lo))),
  );
}

/** How many points `range` asks for (its own density, else `defaultN`). */
export function sweepPointCount(range: SweepRange, defaultN: number): number {
  const { lo, hi, spacing, step, points } = range;
  if (hi === lo) return 1;
  // An inverted derived window (a ceiling below the anchor's low factor)
  // keeps the historical default grid; only a real range has a density.
  if (!(hi > lo)) return defaultN;
  if (spacing === "lin" && step && step > 0) {
    const n = Math.floor((hi - lo) / step + 1e-9) + 1;
    // A step that does not divide the span still ends at hi: the sweep must
    // reach the dial's end stop.
    return lo + (n - 1) * step < hi - (hi - lo) * 1e-9 ? n + 1 : n;
  }
  if (spacing === "log" && points && points >= 2) {
    return points;
  }
  return defaultN;
}

/** The frequencies `range` sweeps: its own grid when it has a density
 *  (a lin step lands on lo, lo + step, … and closes on hi; a log density is
 *  evenly log-spaced from lo to hi), else `defaultN` points at its spacing.
 *  Clamped to `cap` points. */
export function sweepGrid(
  range: SweepRange,
  defaultN: number,
  cap: number = MAX_SWEEP_POINTS,
): SweepGrid {
  const { lo, hi, spacing, step } = range;
  if (range.freqs && range.freqs.length > 0 && range.freqs.length <= cap) {
    return { freqs: [...range.freqs], requested: range.freqs.length, clamped: false };
  }
  const requested = sweepPointCount(range, defaultN);
  if (requested > cap) {
    return {
      freqs: spacing === "lin" ? linspace(lo, hi, cap) : logspace(lo, hi, cap),
      requested,
      clamped: true,
    };
  }
  if (spacing === "lin" && step && step > 0 && hi > lo) {
    const freqs = Array.from({ length: requested }, (_, i) =>
      Math.min(hi, lo + i * step),
    );
    freqs[freqs.length - 1] = hi;
    return { freqs, requested, clamped: false };
  }
  return {
    freqs:
      spacing === "lin"
        ? linspace(lo, hi, requested)
        : logspace(lo, hi, requested),
    requested,
    clamped: false,
  };
}

/** The density the menu shows for `range` — its own, or the one its
 *  `n`-point default grid works out to. Log's `points` is `n` itself when
 *  the range has none of its own: no ppd/log10 conversion needed, since the
 *  field IS the point count now. */
export function effectiveDensity(
  range: SweepRange,
  n: number,
): { step: number; points: number } {
  const { lo, hi } = range;
  const gaps = Math.max(1, n - 1);
  return {
    step: range.step ?? (hi - lo) / gaps,
    points: range.points ?? n,
  };
}

/** Apply one menu edit to the range in force, or null when the result is
 *  not a range (lo ≥ hi, a non-positive density, a log `points` below 2).
 *  The first edit materialises the density the grid was using, so changing
 *  lo alone keeps the spacing the user was looking at; a spacing switch
 *  keeps the point count exactly — log's density IS the point count, so no
 *  ppd/log10 round trip is needed to preserve it. */
export function editSweepRange(
  current: SweepRange,
  n: number,
  patch: Partial<SweepRange>,
): SweepRange | null {
  const d = effectiveDensity(current, n);
  const base: SweepRange =
    current.spacing === "lin"
      ? { lo: current.lo, hi: current.hi, spacing: "lin", step: d.step }
      : { lo: current.lo, hi: current.hi, spacing: "log", points: d.points };
  const next: SweepRange = { ...base, ...patch };
  if (patch.spacing && patch.spacing !== current.spacing) {
    const gaps = Math.max(1, n - 1);
    delete next.step;
    delete next.points;
    if (patch.spacing === "lin") next.step = (next.hi - next.lo) / gaps;
    else next.points = n;
  }
  if (next.spacing === "lin") delete next.points;
  else delete next.step;
  if (next.points !== undefined) next.points = Math.round(next.points);
  const ok =
    Number.isFinite(next.lo) &&
    Number.isFinite(next.hi) &&
    next.lo > 0 &&
    next.hi > next.lo &&
    (next.spacing === "lin"
      ? next.step !== undefined && next.step > 0
      : next.points !== undefined && next.points >= 2);
  return ok ? next : null;
}

/** What a sweep runner keys a re-sweep on (AK#1765): the grid `range`
 *  sweeps and whether it is swept exactly, not the range object. Two ranges
 *  that grid the same frequencies are the same sweep, whatever rung they came
 *  from or however their density is spelled (the file's `step` and a menu
 *  edit's re-derived one), so re-entering the range in force is a no-op.
 *
 *  A range with no density of its own grids the caller's default count,
 *  which is not this key's business: it follows the engine and ground
 *  (already in the sweep's signature) and the refinement switch (which is
 *  deliberately not a re-sweep). Gridded at 2 points, such a range keys on
 *  its ends and spacing, which with that count fix its grid.
 *
 *  Frequencies compare at 12 significant figures (a µHz at 14 MHz): a step
 *  re-derived as (hi − lo) / gaps differs from the file's 0.025 in the last
 *  bits, and that is the same sweep. */
export function sweepGridKey(range: SweepRange): string {
  const freqs = sweepGrid(range, 2).freqs.map((f) => Number(f.toPrecision(12)));
  return JSON.stringify([freqs, range.spacing, !!range.exact]);
}

export function planSweepFreqs(
  params: SweepRangeInputs & {
    backend: BackendEntry;
    groundEnabled: boolean;
    groundModel: GroundModel;
    refineEnabled?: boolean;
  },
): number[] {
  return sweepGrid(resolveSweepRange(params).range, defaultSweepPoints(params))
    .freqs;
}

// The lean base grid used when refinement will polish the curve (see
// defaultSweepPoints). Overridable without a rebuild (lib/tuning.ts) for the
// design that manages to straddle a feature at ~6% spacing.
const SWEEP_BASE_N = tunedInt("antennaknobs.sweepBaseN", 17, 101);

// Point budget for adaptive sweep refinement (issue #744), summed across
// rounds. 17 planned + 48 refined = 65 points, an order of magnitude under
// the hosted MAX_SWEEP_POINTS=500 cap (web/cost.py) and — thanks to the
// server's per-freq Z cache — nearly free to re-request on a later dwell.
// Overridable without a rebuild (lib/tuning.ts).
export const SWEEP_REFINE_BUDGET = tunedInt(
  "antennaknobs.sweepRefineBudget",
  48,
  400,
);
// Per round, so one round's plan (which cannot re-evaluate its own inserted
// points) never commits the whole budget on an estimate.
export const SWEEP_REFINE_ROUND_BUDGET = 12;

/** Merge refinement points into an accumulated sweep, re-sorted by
 *  frequency for display.
 *
 * Every row array is permuted by the SAME ordering — the per-feed Z rows
 * (bowtie arrays) are index-aligned with `freqs_mhz` by SweepData's
 * contract, and a chart that reads `feeds_z_re[i]` next to `freqs_mhz[i]`
 * would otherwise plot one feed's impedance at another frequency's x. A
 * frequency already present wins over the incoming duplicate: the existing
 * value came from the same cached solve, so preferring it keeps the merge
 * idempotent.
 */
export function mergeSweepPoints(base: SweepData, extra: SweepData): SweepData {
  const eps =
    Math.abs(
      (base.freqs_mhz[base.freqs_mhz.length - 1] ?? 0) -
        (base.freqs_mhz[0] ?? 0),
    ) * 1e-9;
  type Row = { from: "base" | "extra"; i: number };
  const rows: Row[] = base.freqs_mhz.map((_, i) => ({ from: "base", i }));
  for (let i = 0; i < extra.freqs_mhz.length; i++) {
    const f = extra.freqs_mhz[i];
    if (base.freqs_mhz.some((have) => Math.abs(have - f) <= eps)) continue;
    rows.push({ from: "extra", i });
  }
  const freqAt = (r: Row) =>
    (r.from === "base" ? base : extra).freqs_mhz[r.i];
  rows.sort((a, b) => freqAt(a) - freqAt(b));
  // Per-feed rows survive the merge only when every contributing row has
  // one. A half-populated feeds array would be worse than none: the chart
  // indexes it positionally, so a hole reads as another feed's impedance.
  const pick = (
    get: (s: SweepData) => number[][] | undefined,
  ): number[][] | undefined => {
    const got = rows.map((r) => get(r.from === "base" ? base : extra)?.[r.i]);
    return got.length > 0 && got.every((row) => Array.isArray(row))
      ? (got as number[][])
      : undefined;
  };
  const feedsRe = pick((s) => s.feeds_z_re);
  const feedsIm = pick((s) => s.feeds_z_im);
  return {
    freqs_mhz: rows.map(freqAt),
    z_re: rows.map((r) => (r.from === "base" ? base : extra).z_re[r.i]),
    z_im: rows.map((r) => (r.from === "base" ? base : extra).z_im[r.i]),
    ...(feedsRe ? { feeds_z_re: feedsRe } : {}),
    ...(feedsIm ? { feeds_z_im: feedsIm } : {}),
    // One antenna's points: refinement solves at the base sweep's tune.
    ...(base.tuned ? { tuned: base.tuned } : {}),
  };
}

/** How far the sweep in flight has got (AK#1682), for the charts' status
 *  line. Counts are points RECEIVED, never points requested — a point is
 *  counted when its NDJSON record lands, so a stream that dies part way
 *  stops the count where the curve stops.
 *
 *  The two phases are kept distinct because they promise different things.
 *  A base sweep asks for a known grid, so `received / planned` is an honest
 *  fraction. A refinement pass has no fixed size: the planner decides round
 *  by round and may conclude long before the budget, so the budget is shown
 *  as the ceiling it is ("≤"), never as a denominator to be reached. */
export type SweepProgress =
  | { phase: "base"; received: number; planned: number }
  | { phase: "refine"; received: number; budget: number };

/** The status line the charts print for `p` — "sweeping 12/17",
 *  "refining +8 (≤48)". */
export function sweepProgressLabel(p: SweepProgress): string {
  return p.phase === "base"
    ? `sweeping ${p.received}/${p.planned}`
    : `refining +${p.received} (≤${p.budget})`;
}

/** The fraction a progress bar may honestly fill: the base grid only. A
 *  refinement pass has no known end (see SweepProgress), so it gets none. */
export function sweepProgressFraction(p: SweepProgress): number | null {
  if (p.phase !== "base" || p.planned <= 0) return null;
  return Math.min(1, p.received / p.planned);
}

/** A sweep stream's closing `{done}` record, as far as the runners read it:
 *  its advisories, and the hosted wall-time budget's stop (the server's
 *  `_SweepClock`: `stopped: "time"` and the budget in seconds) when the run
 *  ended at its next point rather than its last. */
export type SweepClosing = {
  advisories?: { category: string; text: string }[];
  stopped?: string | null;
  time_budget_s?: number | null;
  /** What the sweep's fills did (AK#2327); absent when no solver ran. */
  fill_report?: FillReport;
};

/** The advisory category the time-limit note travels under. */
export const SWEEP_TIME_LIMIT = "SweepTimeLimit";

/** What a sweep the hosted time limit stopped says, or null when it was not
 *  stopped: "stopped at the time limit (120 s): partial". */
export function sweepTimeLimitNote(closing: SweepClosing | null | undefined): string | null {
  if (closing?.stopped !== "time") return null;
  const s = closing.time_budget_s;
  return `stopped at the time limit${typeof s === "number" && Number.isFinite(s) ? ` (${s} s)` : ""}: partial`;
}

/** The closing record's advisories, with the time-limit note first when the
 *  budget stopped the run: every sweep view already shows advisories. */
export function closingAdvisories(
  closing: SweepClosing | null | undefined,
): { category: string; text: string }[] {
  const out = Array.isArray(closing?.advisories) ? closing.advisories.slice() : [];
  const note = sweepTimeLimitNote(closing);
  if (note) out.unshift({ category: SWEEP_TIME_LIMIT, text: note });
  return out;
}
