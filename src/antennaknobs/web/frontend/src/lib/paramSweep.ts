// The Z-vs-parameter view's pure half (docs/design/z-vs-param-view.md): which
// parameters sweep, the ladder a spec asks for, and the chart's axis rules.
// React-free, so the ladder and the axes are tested without a chart.

import {
  feedMeshClause,
  feedMeshStep,
  feedwiseZinf,
  zinfEstimate,
  type ZInfEstimate,
  type ZInfStatus,
} from "./zinf";
import { axisTicks, formatTick, type AxisDomain } from "./sweepAxis";
import { isGroup, type SchemaItem, type SchemaParamSpec } from "./params";
import type { HoldRun } from "./analyses";
import type { Tuned } from "./cellTune";
import type { CurrentAlongPayload } from "./currentAlong";

/** The density parameter: the request's `n_per_wire` (segments per λ/4 at the
 *  design frequency), the same name on the wire as in the request. */
export const DENSITY = "n_per_wire";

/** The old convergence switch's ladder, and the CLI's NOMINAL_NSEGS_LADDER:
 *  the default density sweep, kept literal so the migrated trail and its Z*
 *  did not move. Any other density spec is a computed ladder. */
export const DENSITY_LADDER: readonly number[] = [8, 12, 17, 24, 34, 48, 68];

export const MIN_POINTS = 2;
/** The header's cap. A local server admits any count (its cost model caps
 *  only the hosted instance, at 500, and refuses there with a 413 the view
 *  shows), so this is a UI bound on one edit, not the server's: 201 covers a
 *  fine ladder over a decade or two without a typo queueing thousands of
 *  solves. */
export const MAX_POINTS = 201;
/** A knob's default point count (linear). */
export const KNOB_POINTS = 11;
/** A knob without its own min/max sweeps this fraction either side. */
export const KNOB_SPAN_FRACTION = 0.2;

/** What the view sweeps: a parameter and its ladder's shape. */
export type ParamSweepSpec = {
  param: string;
  lo: number;
  hi: number;
  points: number;
  /** Geometric spacing (a fixed ratio, SimNEC's logStep) instead of linear. */
  log: boolean;
  /** An explicit ladder that replaces the one lo…hi / points / log would
   *  make: an analysis's own values (lib/analyses analysisSpec), when the
   *  header's ladder over the same range differs. Any header edit drops it. */
  values?: readonly number[];
  /** Adaptive refinement along x (AK#1917): after the ladder, the server adds
   *  points where R or X bends sharply (antennaknobs/sweep_refine.py). A knob
   *  sweep's only; absent or false, off — the default. */
  refine?: boolean;
};

/** What the runner sends: the parameter, its values, and how to name it. */
export type ParamSweepRequest = {
  param: string;
  values: number[];
  label: string;
  /** Runs by itself whenever its inputs change and something draws it —
   *  density, as the old convergence sweep did. False for a knob sweep,
   *  which runs only when asked (Steve, 2026-09-26: no length_factor sweep
   *  starting on the next design unless he asks). Omitted = true. */
  auto?: boolean;
  /** A metric to read off each point's solve (AK#1828), as /analyses
   *  served it (`an.to_data`), for a MetricPlot chart; absent: none. */
  metric?: unknown;
  /** Several metrics instead (the chart's metric picker, AK#2327): every
   *  MetricPlot the analysis declares, read off each point's one solve, so a
   *  pick draws another without a second sweep. */
  metrics?: unknown[];
  /** A held sweep (AK#1757 step 6): the optimizer re-solves these knobs at
   *  every point, on the server, as `antennaknobs analyze` does. Absent or
   *  null: a plain knob sweep. */
  hold?: HoldRun | null;
  /** Adaptive refinement (AK#1917): the server adds points after `values`
   *  where R or X bends, at geometric midpoints on a `log` ladder. Absent:
   *  none, and the request is exactly what it was before refinement. */
  refine?: { log: boolean };
  /** I(s) along each design wire off every rung's own solve (AK#2467, the
   *  density ladder's Currents view): each record then carries
   *  `current_along`. Absent: none, and the request is what it was. */
  currents?: boolean;
};

/** A held point the optimizer did not converge at: drawn as a GAP at its x,
 *  never as a value, with its reason in the tooltip (AK#1757 step 6). */
export type HeldGap = { value: number; reason: string };

/** A wire whose solved segment count changed model at a density rung
 *  (AK#2472, the server's `mesh_step`, `mesh_steps.mesh_step`): it left one
 *  segment, or its parity, which places a feed, flipped. */
export type MeshStep = { wire: string; from: number; to: number };

/** A rung's mesh steps as the CLI's tables print them: `wire 4: 1→3`,
 *  several joined by "; ", empty for none (`mesh_steps.steps_text`). */
export function meshStepText(steps: readonly MeshStep[] | null | undefined): string {
  return (steps ?? []).map((s) => `${s.wire}: ${s.from}→${s.to}`).join("; ");
}

/** The record's `mesh_step` as the data keeps it: the steps when the
 *  server read the rung's counts, null when it carries none (not read). */
export function meshStepOf(raw: unknown): MeshStep[] | null {
  if (!Array.isArray(raw)) return null;
  return raw.flatMap((s): MeshStep[] =>
    s && typeof s === "object" && typeof s.wire === "string" && Number.isFinite(s.from) && Number.isFinite(s.to)
      ? [{ wire: s.wire, from: s.from, to: s.to }]
      : [],
  );
}

/** One sweep's result, streamed point by point. `values` is the swept
 *  parameter at each point (a failed point is skipped, so it may be shorter
 *  than the request's). `z_*_extrap` is the Z∞ estimate (lib/zinf.ts, the
 *  CLI's own), density only, and null until three points are in;
 *  `z_extrap_p` / `z_extrap_status` say how it was reached. */
export type ParamSweepData = {
  /** A tuned curve's knobs (AK#2115), set once before its first point. */
  tuned?: Tuned;
  param: string;
  label: string;
  values: number[];
  /** The achieved total segment count at each point (the server's `n_seg`,
   *  the CLI density study's N_ach): Z∞'s refinement variable. Absent when
   *  any point came without one, and then `values` stands in. */
  n_seg?: number[];
  /** The fed segment's length at each point (the server's `fed_seg_m`),
   *  on the same all-or-nothing rule as `n_seg`. */
  fed_seg_m?: number[];
  z_re: number[];
  z_im: number[];
  /** The request's metric at each point (AK#1828), null where the server
   *  could not read it there (`metric_error`, the first kept); absent when
   *  the request asked for none. */
  metric?: (number | null)[];
  metric_error?: string;
  /** With `metrics` asked for: each metric's values at each point, and the
   *  first reason each could not be read (null: none), in the request's
   *  order. `projectMetric` turns one of them into `metric`. */
  metrics?: (number | null)[][];
  metric_errors?: (string | null)[];
  z_re_extrap: number | null;
  z_im_extrap: number | null;
  z_extrap_p?: number | null;
  z_extrap_status?: ZInfStatus | null;
  /** Why a rough Z∞ is rough, when the feed mesh says so (paramZinfReason),
   *  as a clause for the readout: ": fed segment 100.0→33.3 mm at N 65→95". */
  z_extrap_reason?: string | null;
  /** Multi-feed designs: per-point per-feed Z (outer index = point). */
  feeds_z_re?: number[][];
  feeds_z_im?: number[][];
  feeds_z_re_extrap?: (number | null)[];
  feeds_z_im_extrap?: (number | null)[];
  feeds_z_extrap_p?: (number | null)[];
  feeds_z_extrap_status?: ZInfStatus[];
  /** The closing record's advisories (the gap-fed density warning). */
  advisories?: { category: string; text: string }[];
  /** The server refused the sweep (a 413 over the hosted instance's point
   *  cap, a 403 poor-match withhold, a 422): its own words, shown in the
   *  view rather than the request being clamped quietly. */
  error?: string;
  /** The refusal's HTTP status: 403 is the poor-match gate, which the
   *  session's "Solve anyway" approves. */
  errorStatus?: number;
  /** Stopped before the ladder finished (the header's Stop, or the app's
   *  Cancel): the points drawn are all there will be until a Run or a
   *  parameter change. */
  partial?: boolean;
  /** The hosted wall-time budget stopped the run (the closing record's
   *  `stopped: "time"`): its budget in seconds, null when the server named
   *  none. Absent otherwise. `partial` is set with it. */
  timeLimitS?: number | null;
  /** A knob sweep whose inputs have changed since it ran (another knob, the
   *  engine, the ground): drawn dimmed, and re-run only when asked. */
  stale?: boolean;
  /** A held sweep (AK#1757 step 6): each held knob's value at every point
   *  of `values` (index aligned, converged points only), and the points that
   *  did not converge, which `values` leaves out and every view draws as a
   *  gap. Absent on a plain knob sweep. */
  held?: Record<string, number[]>;
  gaps?: HeldGap[];
  /** How many of the points adaptive refinement added (AK#1917): set only
   *  on a refined sweep, whose points are kept sorted by `values`. */
  refined?: number;
  /** With `currents` asked for (AK#2467): each point's I(s) along the design
   *  wires, read off its own solve, aligned with `values`; a point whose
   *  engine has no momwire basis carries the server's refusal. */
  current_along?: CurrentAlongPayload[];
  /** A density ladder's mesh steps (AK#2472), aligned with `values`: the
   *  wires whose solved count changed model since the rung before ([] for
   *  none), null at a rung whose counts the server could not read. Absent
   *  when no record carried any (a knob sweep). */
  mesh_step?: (MeshStep[] | null)[];
};

/** The gaps strictly between two drawn x values: a line between them would
 *  pass through a point the hold never reached, so a held curve breaks
 *  there (AK#1757 step 6). */
export function gapBetween(gaps: readonly HeldGap[] | undefined, a: number, b: number): boolean {
  if (!gaps || gaps.length === 0) return false;
  const lo = Math.min(a, b);
  const hi = Math.max(a, b);
  return gaps.some((g) => g.value > lo && g.value < hi);
}

export const isDensity = (param: string) => param === DENSITY;

// Knobs that set a frequency are not swept: the measurement frequency stays
// fixed during a knob sweep, and moving either is a frequency sweep in
// disguise. The server refuses the same names.
const FREQUENCY_KNOBS = new Set(["freq", "design_freq"]);

/** The design's knobs the view can sweep: visible top-level float/int knobs
 *  that set no frequency. Groups (per-band knobs), enums and bools are phase 2
 *  or never. */
export function sweepableKnobs(schema: readonly SchemaItem[]): SchemaParamSpec[] {
  return schema.filter(
    (item): item is SchemaParamSpec =>
      !isGroup(item) &&
      (item.kind === "float" || item.kind === "int") &&
      !item.linked_to_design_freq &&
      !item.link_meas_freq_to_param &&
      !FREQUENCY_KNOBS.has(item.name),
  );
}

/** The design's dropdown knobs a family of patterns can step (AK#2114): its
 *  visible top-level enum knobs. Never a knob sweep's: a dropdown has no
 *  range, so it is a family's cells, not an x axis. */
export function dropdownKnobs(schema: readonly SchemaItem[]): SchemaParamSpec[] {
  return schema.filter(
    (item): item is SchemaParamSpec =>
      !isGroup(item) && item.kind === "enum" && (item.enum_options?.length ?? 0) > 0,
  );
}

export const DEFAULT_DENSITY_SPEC: ParamSweepSpec = {
  param: DENSITY,
  lo: DENSITY_LADDER[0],
  hi: DENSITY_LADDER[DENSITY_LADDER.length - 1],
  points: DENSITY_LADDER.length,
  log: true,
};

/** A knob's default sweep: its own min…max (the slider's travel), else
 *  ±KNOB_SPAN_FRACTION of its value; KNOB_POINTS linear points. */
export function defaultKnobSpec(knob: SchemaParamSpec, current: number): ParamSweepSpec {
  const span = Math.abs(current) * KNOB_SPAN_FRACTION || 1;
  // A design's own start for this knob (AK#1975): a tuner's part sweeps
  // log-spaced and finely, so one sweep traces its whole Smith-chart path.
  const hint = knob.sweep ?? {};
  const lo = hint.lo ?? knob.min ?? current - span;
  const hi = hint.hi ?? knob.max ?? current + span;
  // Log spacing needs a range above zero; the server refuses a hint that
  // asks otherwise, and a hint-less knob stays linear.
  const log = (hint.log ?? false) && lo > 0 && hi > lo;
  return { param: knob.name, lo, hi, points: hint.points ?? KNOB_POINTS, log };
}

export function sameSpec(a: ParamSweepSpec, b: ParamSweepSpec): boolean {
  return (
    a.param === b.param &&
    a.lo === b.lo &&
    a.hi === b.hi &&
    a.points === b.points &&
    a.log === b.log &&
    !!a.refine === !!b.refine &&
    sameValues(a.values, b.values)
  );
}

/** The density preset's multiples of the converged N (AK#1917), and how the
 *  header names them. */
export const DENSITY_PRESET_FACTORS: readonly number[] = [0.25, 0.5, 1, 2, 4];
export const DENSITY_PRESET_WORDS = "×¼ ×½ ×1 ×2 ×4";

/** ×¼…×4 of a converged N (the engine's own served density): whole densities,
 *  at least 1, ascending, repeats dropped. Halves round up — the CLI's
 *  `sweep_refine.density_preset`, so both tools solve one ladder. */
export function densityPreset(n: number): number[] {
  if (!Number.isInteger(n) || n < 1) return [];
  const out: number[] = [];
  for (const f of DENSITY_PRESET_FACTORS) {
    const r = Math.max(1, Math.round(n * f));
    if (!out.includes(r)) out.push(r);
  }
  return out;
}

/** The density preset as a spec: the ladder as explicit values, its ends as
 *  from / to, so the header reads what it solves. */
export function densityPresetSpec(n: number): ParamSweepSpec | null {
  const values = densityPreset(n);
  if (values.length < 2) return null;
  return {
    param: DENSITY,
    lo: values[0],
    hi: values[values.length - 1],
    points: values.length,
    log: true,
    values,
  };
}

/** A refined sweep's points sorted by the swept value (AK#1917): refinement
 *  streams its points after the ladder, out of x order, and every view draws
 *  the arrays as a polyline in index order. Every index-aligned array is
 *  permuted by the SAME order (as lib/sweep.ts mergeSweepPoints does for a
 *  frequency sweep): a per-feed row read beside another point's x would draw
 *  one point's impedance at another's value. */
export function sortSweepByValue(d: ParamSweepData): ParamSweepData {
  const order = d.values.map((_, i) => i).sort((a, b) => d.values[a] - d.values[b] || a - b);
  if (order.every((v, i) => v === i)) return d;
  const p = <T>(xs: readonly T[]): T[] => order.map((i) => xs[i]);
  return {
    ...d,
    values: p(d.values),
    z_re: p(d.z_re),
    z_im: p(d.z_im),
    ...(d.n_seg ? { n_seg: p(d.n_seg) } : {}),
    ...(d.fed_seg_m ? { fed_seg_m: p(d.fed_seg_m) } : {}),
    ...(d.mesh_step ? { mesh_step: p(d.mesh_step) } : {}),
    ...(d.metric ? { metric: p(d.metric) } : {}),
    ...(d.metrics ? { metrics: d.metrics.map(p) } : {}),
    ...(d.feeds_z_re ? { feeds_z_re: p(d.feeds_z_re) } : {}),
    ...(d.feeds_z_im ? { feeds_z_im: p(d.feeds_z_im) } : {}),
    ...(d.held
      ? { held: Object.fromEntries(Object.entries(d.held).map(([k, v]) => [k, p(v)])) }
      : {}),
  };
}

function sameValues(a?: readonly number[], b?: readonly number[]): boolean {
  if (!a || !b) return a === b;
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

/** Why a points count is refused, or null when it is fine: a whole number
 *  in MIN_POINTS…MAX_POINTS. The header reverts a refused edit and shows
 *  this. */
export function pointsProblem(n: number): string | null {
  return Number.isInteger(n) && n >= MIN_POINTS && n <= MAX_POINTS
    ? null
    : `${MIN_POINTS}–${MAX_POINTS}`;
}

export const clampPoints = (n: number) =>
  Math.min(MAX_POINTS, Math.max(MIN_POINTS, Math.round(Number.isFinite(n) ? n : MIN_POINTS)));

/** The values a spec sweeps, ascending in the order the spec runs.
 *
 *  A spec's explicit `values` are the ladder as given. The default density
 *  spec is the literal DENSITY_LADDER. Otherwise linear
 *  or geometric from lo to hi (a geometric ladder needs both ends above
 *  zero, else it falls back to linear), and an integer parameter — density,
 *  or an `int` knob — rounded to integers with duplicates dropped, since
 *  rounding collides points at a coarse end (the CLI's gen_xs rule, so
 *  10…500 × 20 solves only whole counts). Density never goes below 1. */
export function paramValues(spec: ParamSweepSpec, integer: boolean): number[] {
  if (spec.values) return [...spec.values];
  if (isDensity(spec.param) && sameSpec(spec, DEFAULT_DENSITY_SPEC)) {
    return [...DENSITY_LADDER];
  }
  const n = clampPoints(spec.points);
  const { lo, hi } = spec;
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [];
  const geometric = spec.log && lo > 0 && hi > 0;
  const raw: number[] = [];
  for (let i = 0; i < n; i++) {
    const t = n === 1 ? 0 : i / (n - 1);
    raw.push(geometric ? lo * (hi / lo) ** t : lo + (hi - lo) * t);
  }
  if (!integer) return raw.map((v) => Number(v.toPrecision(12)));
  const floor = isDensity(spec.param) ? 1 : -Infinity;
  const out: number[] = [];
  for (const v of raw) {
    const r = Math.max(floor, Math.round(v));
    if (!out.includes(r)) out.push(r);
  }
  return out;
}

/** Z∞'s refinement variable for a sweep's points: the achieved segment
 *  counts when every point carried one (the CLI's N_ach, so both tools
 *  extrapolate against the same x — AK#1781), else the swept values. */
export function refinementX(
  values: readonly number[],
  nSeg: readonly number[] | undefined,
): readonly number[] {
  return nSeg && nSeg.length === values.length ? nSeg : values;
}

/** Z∞ — density sweeps only (a knob has no limit to extrapolate to).
 *  Status "insufficient" (no estimate) until three points are in. */
export function paramZinf(
  param: string,
  x: readonly number[],
  zRe: readonly number[],
  zIm: readonly number[],
): ZInfEstimate | null {
  if (!isDensity(param)) return null;
  return zinfEstimate(x, zRe, zIm);
}

/** The reason beside a rough Z∞ (AK#1781): the step where the fed segment
 *  stopped following the mesh, as feedMeshClause words it, or null. Only
 *  when x is the achieved N (every point carried `n_seg`), since the clause
 *  names N, and only for the primary feed, whose segment `fed_seg_m` is. */
export function paramZinfReason(
  est: ZInfEstimate | null,
  nSeg: readonly number[] | undefined,
  fedLen: readonly number[] | undefined,
): string | null {
  if (est?.status !== "rough" || !nSeg || !fedLen || fedLen.length !== nSeg.length) {
    return null;
  }
  const k = feedMeshStep(nSeg, fedLen);
  return k == null ? null : feedMeshClause(nSeg, fedLen, k);
}

export function paramFeedZinf(
  param: string,
  x: readonly number[],
  feedsRe: number[][],
  feedsIm: number[][],
): ZInfEstimate[] | null {
  if (!isDensity(param)) return null;
  return feedwiseZinf(x, feedsRe, feedsIm);
}

// --- the chart's axes ---------------------------------------------------------

/** One y axis's range: Auto fits its own trace; fixed is the viewer's. */
export type RxAxisChoice = { kind: "auto" } | { kind: "fixed"; lo: number; hi: number };
export const RX_AUTO: RxAxisChoice = { kind: "auto" };

/** Auto's fit: the trace's min…max plus 8 % headroom each side, and never a
 *  span below 0.02 Ω — a converged trace that moves by milliohms would
 *  otherwise fill the axis with rounding noise. Empty: 0…1. */
export function autoRxDomain(values: readonly number[]): AxisDomain {
  const f = values.filter((v) => Number.isFinite(v));
  if (f.length === 0) return { lo: 0, hi: 1 };
  let lo = Math.min(...f);
  let hi = Math.max(...f);
  const minSpan = 0.02;
  if (hi - lo < minSpan) {
    const mid = (lo + hi) / 2;
    lo = mid - minSpan / 2;
    hi = mid + minSpan / 2;
  }
  const pad = 0.08 * (hi - lo);
  return { lo: lo - pad, hi: hi + pad };
}

export function rxDomain(choice: RxAxisChoice, values: readonly number[]): AxisDomain {
  return choice.kind === "fixed" ? { lo: choice.lo, hi: choice.hi } : autoRxDomain(values);
}

export function validRxChoice(c: RxAxisChoice): boolean {
  return c.kind === "auto" || (Number.isFinite(c.lo) && Number.isFinite(c.hi) && c.hi > c.lo);
}

/** Where a reference line (R = Z0, X = 0) falls on an axis: its height as a
 *  fraction of the axis (0 bottom, 1 top) when inside, else which edge it is
 *  past. The auto range is never widened to take it in — that would flatten
 *  a converging curve into a line — so off the range it becomes an edge
 *  marker instead. */
export type RefPlacement = { at: "in"; frac: number } | { at: "above" | "below" };
export function refPlacement(value: number, d: AxisDomain): RefPlacement {
  if (value > d.hi) return { at: "above" };
  if (value < d.lo) return { at: "below" };
  return { at: "in", frac: (value - d.lo) / (d.hi - d.lo) };
}

/** The popover's "include the reference" preset: the trace's auto range
 *  widened just enough to hold the reference value too. */
export function rangeWithRef(values: readonly number[], ref: number): RxAxisChoice {
  const d = autoRxDomain([...values, ref]);
  return { kind: "fixed", lo: Number(d.lo.toPrecision(6)), hi: Number(d.hi.toPrecision(6)) };
}

/** Tick values for a y axis: lib/sweepAxis's 1-2-2.5-5 steps, without the
 *  off-grid floor tick it adds (an auto range's padded edge, which would
 *  crowd the first real tick). */
export function rxTicks(d: AxisDomain): number[] {
  const t = axisTicks(d);
  if (t.length > 2) {
    const step = t[2] - t[1];
    const k = t[0] / step;
    if (Math.abs(k - Math.round(k)) > 1e-6) return t.slice(1);
  }
  return t;
}

/** The x range the chart draws: the swept values' span (a single point gets
 *  a unit span around it). */
export function xDomain(values: readonly number[]): AxisDomain {
  if (values.length === 0) return { lo: 0, hi: 1 };
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  if (hi > lo) return { lo, hi };
  return { lo: lo - 0.5, hi: hi + 0.5 };
}

/** Whether a log x axis is drawable: every value above zero. */
export const canLogX = (d: AxisDomain) => d.lo > 0 && d.hi > 0;

/** Parameter value → its x as a fraction of the plot width (unclamped). */
export function xFraction(d: AxisDomain, log: boolean): (v: number) => number {
  if (log && canLogX(d)) {
    const a = Math.log(d.lo);
    const b = Math.log(d.hi);
    return (v) => (Math.log(v) - a) / (b - a);
  }
  return (v) => (v - d.lo) / (d.hi - d.lo);
}

/** A log axis's ticks: 1-2-5 per decade inside the domain, plus its ends
 *  (10 20 50 100 200 500 over 10…500, as the CLI labels it). */
export function logTicks(d: AxisDomain): number[] {
  if (!canLogX(d)) return [];
  const out: number[] = [];
  for (let e = Math.floor(Math.log10(d.lo)); e <= Math.ceil(Math.log10(d.hi)); e++) {
    for (const m of [1, 2, 5]) {
      const v = Number((m * 10 ** e).toPrecision(12));
      if (v >= d.lo * (1 - 1e-9) && v <= d.hi * (1 + 1e-9)) out.push(v);
    }
  }
  return out;
}

export function xTicks(d: AxisDomain, log: boolean): number[] {
  if (log && canLogX(d)) {
    const t = logTicks(d);
    if (t.length >= 2) return t;
  }
  return axisTicks(d).filter((v) => v >= d.lo && v <= d.hi);
}

/** The index of the swept point nearest a pointer's x fraction, or -1. */
export function nearestIndex(
  values: readonly number[],
  frac: (v: number) => number,
  at: number,
): number {
  let best = -1;
  let bestD = Infinity;
  values.forEach((v, i) => {
    const d = Math.abs(frac(v) - at);
    if (d < bestD) {
      best = i;
      bestD = d;
    }
  });
  return best;
}

/** A parameter value as the chart prints it: integers bare, else 4
 *  significant digits. */
export function formatParam(v: number): string {
  if (Number.isInteger(v)) return String(v);
  return String(Number(v.toPrecision(4)));
}

/** The dashed guide's label on the R/X chart: the parameter's name (N for a
 *  density sweep) and the current value as the axis formats it. */
export function guideLabel(name: string, value: number): string {
  return `${name} = ${formatParam(value)} (now)`;
}

/** An impedance component as the chart prints it: enough digits to see a
 *  converging trace move (72.15 against 72.09), no more. */
export function formatOhm(v: number): string {
  const a = Math.abs(v);
  const digits = a >= 1000 ? 0 : a >= 100 ? 1 : a >= 1 ? 2 : 3;
  return v.toFixed(digits).replace("-", "−");
}


/** A value box's y, moved clear of every box already placed that it would
 *  overlap: below it if that still fits above `bottom`, else above it (not
 *  above `top`). (The Z-vs-parameter chart's value boxes.) */
export function nudgeClear(
  y: number,
  b: { x: number; w: number; h: number },
  placed: readonly { x: number; y: number; w: number; h: number }[],
  top: number,
  bottom: number,
): number {
  const gap = 2;
  let out = y;
  for (let pass = 0; pass < placed.length + 1; pass++) {
    const hit = placed.find(
      (p) =>
        b.x < p.x + p.w && p.x < b.x + b.w && out < p.y + p.h + gap && p.y < out + b.h + gap,
    );
    if (!hit) return out;
    const below = hit.y + hit.h + gap;
    const above = hit.y - b.h - gap;
    out = below <= bottom ? below : Math.max(top, above);
  }
  return out;
}

export { formatTick };

/** The radius of the per-point circles on a knob sweep's R and X traces:
 *  0 (none: lines only) on a phone, where even 1.2 px circles let the stroke
 *  dominate (Steve's phone review; a tap reads the nearest point either
 *  way); 1.2 px on a desktop from three curves; 2.6 px for one or two. The
 *  drawing skips a 0 rather than drawing zero-radius arcs. Never applied to
 *  the live marker. */
export const TRACE_DOT_R = 2.6;
export const TRACE_DOT_R_SMALL = 1.2;
export function traceDotRadius(isMobile: boolean, nCurves: number): number {
  if (isMobile) return 0;
  return nCurves >= 3 ? TRACE_DOT_R_SMALL : TRACE_DOT_R;
}

/** `d` as the chart draws metric `index` of several (the metric picker,
 *  AK#2327): that metric's values as `metric`, its reason as `metric_error`.
 *  A sweep that read one metric, or none, comes back as it is. */
export function projectMetric(d: ParamSweepData | null, index: number): ParamSweepData | null {
  if (!d || !d.metrics) return d;
  const values = d.metrics[index] ?? d.values.map(() => null);
  const why = d.metric_errors?.[index] ?? null;
  const out: ParamSweepData = { ...d, metric: values };
  if (why === null) delete out.metric_error;
  else out.metric_error = why;
  return out;
}
