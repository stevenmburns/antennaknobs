import { reflectionCoefficient } from "./format";
import { gammaDbFromMag, vswrFromGammaMag } from "./math";
import type { SweepData } from "./api";
import {
  DEFAULT_AXES,
  axisFraction,
  DEFAULT_SWR_THRESHOLD,
  sweepAxisDomain,
  type SweepAxes,
} from "./sweepAxis";
import { tunedFloat } from "./tuning";
import { isLogScale, type PatternScale } from "./patternScale";

// Adaptive sampling refinement (issue #744).
//
// A fixed grid renders smooth physics as a kinked polyline wherever the
// curve bends faster than the grid — a sharp resonance on the freq sweep, a
// multi-lobed elevation cut's nulls. The planners below decide WHERE to put
// extra samples, and they decide it in DISPLAY space: the goal is "no
// visible corner", which is a property of the drawn polyline, not of the
// underlying data. Raw-data curvature would over-refine a physically steep
// but visually flat stretch (a VSWR excursion far above the chart's y
// ceiling) and under-refine a physically gentle but visually sharp one (a
// null grazing the polar origin, where the radial map compresses dB into
// almost no radius).
//
// Everything here is pure: parameter values in, parameter values out. The
// callers own the transport (a /sweep re-request, a /cuts re-request) and
// the dwell that decides refinement is allowed to run at all.

/** A polyline vertex in normalized display units. Both planners normalize
 *  so the PLOT EXTENT is 1 on each axis — the sweep charts map to [0,1]²,
 *  the polar cut to [-0.5, 0.5]² — which makes one tolerance and one
 *  minimum-segment constant meaningful for both. Assumes a square-ish plot
 *  rect; a wildly non-square chart would want its own aspect factor.
 *
 *  `clamped` marks a vertex whose value was PINNED to the chart's domain
 *  edge (a cut sample at the radial floor), or, on the sweep charts, which
 *  clip rather than pin, a vertex past SWEEP_SCORE_BAND.
 *  Its drawn position is exact — the chart really does put it on the edge —
 *  so subdividing around it cannot improve the picture: the corner where
 *  the curve enters the clamp is an artifact of clamping, not of sampling,
 *  and chasing it O(h) down to MIN_SEGMENT spends solves on a segment that
 *  redraws identically. The planner zeroes a clamped vertex's deviation in
 *  that projection; the crossing still gets ONE look via its unclamped
 *  neighbour's deviation, which is the visible part of the corner. */
export type DisplayPoint = { x: number; y: number; clamped?: boolean };

/** Display-space error, as a fraction of the plot extent, below which the
 *  drawn polyline is indistinguishable from the true curve. 0.003 is ~1 px
 *  at the 350 px charts this app draws — one stroke width.
 *
 *  This, not the turn angle, is what refinement drives on. A turn angle
 *  says "there is a corner here", but a corner is not automatically a
 *  SAMPLING artifact: a VSWR notch resolved to the last decimal still turns
 *  ~177° at the vertex, because the true curve genuinely spikes at that
 *  aspect ratio. Refining on turn angle therefore never terminates on the
 *  exact features that motivated it. The chord deviation instead measures
 *  how far the drawn line is from where the curve actually goes — it
 *  vanishes as O(h²) for any smooth stretch and as O(h) even across a cusp,
 *  so "the picture is right to within a pixel" is a reachable stopping
 *  condition. */
export const DEVIATION_TOLERANCE = tunedFloat(
  "antennaknobs.refineTolerance",
  0.003,
);

/** Intervals shorter than this (in normalized display units) are never
 *  split again. Two reasons, both about not burning the budget on
 *  something no amount of sampling fixes: a genuine DISCONTINUITY (the
 *  below-horizon floor sentinel on a cut, a VSWR clamp at the chart
 *  ceiling) has a kink that survives every subdivision; and a sub-pixel
 *  segment cannot show a corner in the first place. 0.004 of the plot
 *  extent is ~1.5 px at 380 px. */
export const MIN_SEGMENT = 0.004;

/** Discrete curvature at each vertex of a display polyline: the turn angle
 *  between the incoming and outgoing segments, in radians. Boundary
 *  vertices of an open polyline have no turn (0); a closed one wraps.
 *  Degenerate (zero-length) segments contribute no turn — a repeated point
 *  is not a corner. */
export function turnAngles(
  pts: readonly DisplayPoint[],
  closed = false,
): number[] {
  const n = pts.length;
  const out = new Array<number>(n).fill(0);
  if (n < 3) return out;
  for (let i = 0; i < n; i++) {
    const prev = i === 0 ? (closed ? pts[n - 1] : null) : pts[i - 1];
    const next = i === n - 1 ? (closed ? pts[0] : null) : pts[i + 1];
    if (!prev || !next) continue;
    const ax = pts[i].x - prev.x;
    const ay = pts[i].y - prev.y;
    const bx = next.x - pts[i].x;
    const by = next.y - pts[i].y;
    const na = Math.hypot(ax, ay);
    const nb = Math.hypot(bx, by);
    if (na === 0 || nb === 0) continue;
    // atan2(|a×b|, a·b) — numerically stable at both 0 and π, unlike acos
    // of a dot product that rounds outside [-1, 1].
    out[i] = Math.atan2(Math.abs(ax * by - ay * bx), ax * bx + ay * by);
  }
  return out;
}

/** The worst display-space corner on a polyline, in radians. A diagnostic,
 *  not the refinement criterion — see DEVIATION_TOLERANCE for why. */
export function maxKinkRad(
  pts: readonly DisplayPoint[],
  closed = false,
): number {
  return turnAngles(pts, closed).reduce((a, b) => Math.max(a, b), 0);
}

/** The turn, in degrees, past which an unresolved corner breaks the line
 *  (AK#1969). 5° (decided 10-10) broke ordinary coarse knob sweeps, which
 *  are never refined: an 11-point R/X curve turns 6-7° per sample and was
 *  drawn as dots. A modest first-derivative discontinuity is fine to draw
 *  through; only a sharp one is a corner the true curve may not have. */
export const KINK_BREAK_DEG = 20;

/** Which segments of a sweep polyline to draw, and where to put dots
 *  instead (AK#1969). The rule is "no visible first-derivative
 *  discontinuity": a vertex that turns by more than KINK_BREAK_DEG is a
 *  corner the true curve may not have, so the two segments meeting there are
 *  not drawn and the samples show as dots.
 *
 *  Except where the corner is RESOLVED — a kink that persists under
 *  refinement is a feature, not a sampling artifact (a VSWR notch at an
 *  exact match turns ~177° however finely it is sampled). Resolved means what
 *  makes `planRefinement` stop: the vertex's chord deviation is within
 *  DEVIATION_TOLERANCE, or both segments meeting there are already no longer
 *  than MIN_SEGMENT. Such a vertex stays connected.
 *
 *  A vertex off the plot (`clamped`) is never a break: its corner cannot be
 *  seen, and breaking there would drop the visible segment that crosses the
 *  edge.
 *
 *  `pts` are in screen pixels and `extentPx` is the plot's size, so the
 *  angles are the angles a viewer sees and the length tests are in the same
 *  plot fractions as the planner's. A non-finite vertex draws nothing.
 *  `segments[i]` is the segment from `pts[i]` to `pts[i + 1]`; `dots[i]`
 *  marks a finite vertex with an undrawn segment beside it (or a lone
 *  point). */
export function kinkBreaks(
  pts: readonly DisplayPoint[],
  extentPx: number,
  opts: { thresholdDeg?: number; tolerance?: number; minSegment?: number } = {},
): { segments: boolean[]; dots: boolean[] } {
  const n = pts.length;
  const ext = extentPx > 0 ? extentPx : 1;
  const thr = ((opts.thresholdDeg ?? KINK_BREAK_DEG) * Math.PI) / 180;
  const tol = opts.tolerance ?? DEVIATION_TOLERANCE;
  const minSeg = opts.minSegment ?? MIN_SEGMENT;
  const ok = pts.map((p) => Number.isFinite(p.x) && Number.isFinite(p.y));
  const norm = pts.map((p) => ({ x: p.x / ext, y: p.y / ext }));
  const turns = turnAngles(norm);
  const devs = chordDeviations(norm);
  const segLen = (i: number) =>
    Math.hypot(norm[i + 1].x - norm[i].x, norm[i + 1].y - norm[i].y);
  const breaks = new Array<boolean>(n).fill(false);
  for (let i = 1; i < n - 1; i++) {
    if (!ok[i - 1] || !ok[i] || !ok[i + 1] || pts[i].clamped) continue;
    if (turns[i] <= thr || devs[i] <= tol) continue;
    if (segLen(i - 1) <= minSeg && segLen(i) <= minSeg) continue;
    breaks[i] = true;
  }
  const segments = new Array<boolean>(Math.max(0, n - 1));
  for (let i = 0; i < n - 1; i++) {
    segments[i] = ok[i] && ok[i + 1] && !breaks[i] && !breaks[i + 1];
  }
  const dots = pts.map(
    (_, i) =>
      ok[i] &&
      (n === 1 ||
        (i > 0 && !segments[i - 1]) ||
        (i < n - 1 && !segments[i])),
  );
  return { segments, dots };
}

/** Per-vertex chord deviation: the perpendicular distance from each vertex
 *  to the chord joining its two neighbours, in the same normalized display
 *  units as the points.
 *
 *  Read it as "how wrong the picture would be here at half this
 *  resolution": it is exactly the error the polyline would acquire if this
 *  vertex were dropped, which makes it a direct estimate of the error the
 *  polyline HAS between the samples it does carry. Boundary vertices of an
 *  open polyline have no chord (0); a closed one wraps. */
export function chordDeviations(
  pts: readonly DisplayPoint[],
  closed = false,
): number[] {
  const n = pts.length;
  const out = new Array<number>(n).fill(0);
  if (n < 3) return out;
  for (let i = 0; i < n; i++) {
    const prev = i === 0 ? (closed ? pts[n - 1] : null) : pts[i - 1];
    const next = i === n - 1 ? (closed ? pts[0] : null) : pts[i + 1];
    if (!prev || !next) continue;
    const cx = next.x - prev.x;
    const cy = next.y - prev.y;
    const chord = Math.hypot(cx, cy);
    const ax = pts[i].x - prev.x;
    const ay = pts[i].y - prev.y;
    // Degenerate chord (the neighbours coincide — a doubling-back spike):
    // fall back to the distance from the vertex to that shared point, which
    // is what the drawn line would miss by.
    out[i] =
      chord === 0
        ? Math.hypot(ax, ay)
        : Math.abs(ax * cy - ay * cx) / chord;
  }
  return out;
}

/** The worst display-space error on a polyline, as a fraction of the plot
 *  extent. The acceptance measure: refinement is judged by whether this
 *  number falls below DEVIATION_TOLERANCE (or at least falls). */
export function maxChordDeviation(
  pts: readonly DisplayPoint[],
  closed = false,
): number {
  return chordDeviations(pts, closed).reduce((a, b) => Math.max(a, b), 0);
}

type Interval = { a: number; b: number; dev: number; len: number };

export type RefineOptions = {
  /** Hard cap on how many new parameter values this plan may contain. */
  budget: number;
  /** Wrap the last vertex back to the first (polar cuts). */
  closed?: boolean;
  /** Parameter-space period, required when `closed` (360 for degrees). */
  period?: number;
  tolerance?: number;
  minSegment?: number;
};

/** Plan the next round of sample points.
 *
 * `t` is the sorted parameter array actually sampled (freqs in MHz, angles
 * in degrees); `projections` are one display polyline per plot that
 * consumes this SAME data array, each index-aligned with `t`. The interval
 * score is the max across projections, because there is only one data array
 * to refine: picking a single projection would leave the others coarse. For
 * the freq sweep that union is VSWR ∪ S11-dB ∪ Smith, which is not
 * redundant — VSWR's steepest bend is off resonance where S11-dB has
 * clamped flat, and the Smith locus moves fastest where neither scalar
 * projection does.
 *
 * An interval's score is the chord deviation at its two endpoints: the
 * display-space error the drawn line already carries there. Intervals below
 * `tolerance` are left alone (the picture is right to within a pixel) and
 * so are intervals already shorter than `minSegment` (no subdivision can
 * change what is drawn, and a genuine discontinuity would otherwise eat the
 * whole budget).
 *
 * Returns midpoints of the worst intervals, sorted ascending, never more
 * than `budget` of them. Within one round the newly inserted points cannot
 * be evaluated, so a split interval's children are scored by the
 * smooth-curve estimate "deviation is O(h²)": halving the interval quarters
 * it. That keeps one interval from swallowing the whole budget while still
 * concentrating points where the picture is worst. Real re-evaluation
 * happens across ROUNDS — the caller solves this plan, then asks again with
 * the densified data.
 */
export function planRefinement(
  t: readonly number[],
  projections: readonly (readonly DisplayPoint[])[],
  opts: RefineOptions,
): number[] {
  const budget = Math.max(0, Math.floor(opts.budget));
  if (budget === 0 || t.length < 3) return [];
  const closed = opts.closed ?? false;
  const tolerance = opts.tolerance ?? DEVIATION_TOLERANCE;
  const minSegment = opts.minSegment ?? MIN_SEGMENT;
  const usable = projections.filter((p) => p.length === t.length);
  if (usable.length === 0) return [];

  const n = t.length;
  const devs = new Array<number>(n).fill(0);
  for (const p of usable) {
    const d = chordDeviations(p, closed);
    for (let i = 0; i < n; i++) {
      // A clamped vertex sits exactly where the chart draws it (on the
      // domain edge) — see DisplayPoint.clamped. Another projection where
      // the same sample is NOT clamped still scores it via the max below.
      if (!p[i].clamped) devs[i] = Math.max(devs[i], d[i]);
    }
  }

  const nIv = closed ? n : n - 1;
  const period = opts.period ?? 0;
  const work: Interval[] = [];
  for (let j = 0; j < nIv; j++) {
    const k = (j + 1) % n;
    // The wrap interval's far endpoint lives one period up, so its midpoint
    // lands between the last and first sample instead of at the middle of
    // the whole range.
    const b = k === 0 ? t[0] + period : t[k];
    let len = 0;
    for (const p of usable) {
      len = Math.max(len, Math.hypot(p[k].x - p[j].x, p[k].y - p[j].y));
    }
    work.push({ a: t[j], b, dev: Math.max(devs[j], devs[k]), len });
  }

  const out: number[] = [];
  while (out.length < budget) {
    let best = -1;
    let bestScore = 0;
    for (let i = 0; i < work.length; i++) {
      const iv = work[i];
      if (iv.dev <= tolerance || iv.len <= minSegment) continue;
      // Strict > keeps ties on the lowest index: the plan must be
      // deterministic for the same input, regardless of iteration order.
      if (iv.dev > bestScore) {
        bestScore = iv.dev;
        best = i;
      }
    }
    if (best < 0) break; // every interval is accurate enough (or unsplittable)
    const iv = work[best];
    const mid = 0.5 * (iv.a + iv.b);
    out.push(period > 0 ? ((mid % period) + period) % period : mid);
    const child = { dev: iv.dev / 4, len: iv.len / 2 };
    work[best] = { a: iv.a, b: mid, ...child };
    work.push({ a: mid, b: iv.b, ...child });
  }
  return out.sort((x, y) => x - y);
}

// --- Freq sweep (SweepChart's linear-MHz x axis, SmithChart's Γ plane) ---

// SweepChart's y domains are no longer constants (AK#1738): each chart's
// range is the viewer's choice — a preset, a custom min/max, or Auto, which
// fits the sweep's dip. lib/sweepAxis.ts's sweepAxisDomain is the one rule,
// and both sides call it — the chart over what it draws, this planner over
// the sweep it refines — so a sample lands at the same height in both. The
// vitest suite pins the chart's published domain (its data-y-lo/-hi) against
// this function's.
//
// One deliberate gap: the chart's Auto only GROWS while a knob is live and
// re-fits once the inputs have been quiet for a dwell. The planner always
// plans against the fresh fit, which is what the chart shows once settled —
// and refinement runs only after the settle, so the two agree whenever a
// plan is made against a settled chart.

/** Top of the S11 axis for a set of dB samples: 0 for anything passive, and
 *  ceil(max + 1 dB headroom) when any sample crosses 0 dB. A driven-array
 *  port's ACTIVE reflection is not bounded by |Γ| ≤ 1 — mutual coupling can
 *  push more power into a detuned element than its own generator supplies
 *  (bowtiearray2x4 with length_otop pulled 10% reads +1.3 dB) — and
 *  clamping that onto the 0 dB line hid over-unity behind near-unity, the
 *  most interesting single fact a sweep can tell you about an array tuning.
 *  Exported for SweepChart, exactly as cutDbiTop is for FarFieldChart, so
 *  the chart and the refinement planner cannot disagree about the axis. The
 *  headroom also means no sample sits AT the adaptive top, so over-unity
 *  peaks are never clamp-marked and refinement resolves them like any other
 *  feature. */
export function s11DbTop(dbSamples: readonly number[]): number {
  let m = 0;
  for (const d of dbSamples) if (Number.isFinite(d) && d > m) m = d;
  return m > 0 ? Math.ceil(m + 1) : 0;
}

const clamp01 = (v: number) => (v < 0 ? 0 : v > 1 ? 1 : v);

/** Which of the three sweep-consuming charts are actually on screen. All
 *  true is the pre-residency behavior; the planner refines only for the
 *  projections listed true, because polishing a chart nobody can see spends
 *  real solves for zero visible change (a view pinned LATER gets its own
 *  refinement pass — the dwell machinery re-plans, and the server's per-freq
 *  cache makes the shared points free). */
export type SweepProjectionSet = {
  vswr: boolean;
  gamma: boolean;
  smith: boolean;
};

export const ALL_SWEEP_PROJECTIONS: SweepProjectionSet = {
  vswr: true,
  gamma: true,
  smith: true,
};

/** How far past the plot, as fractions of its height, a scalar sweep
 *  chart's samples still count for refinement (see sweepProjections). A
 *  quarter plot on each side: enough to see the segments that cross the
 *  edge, not so far that an off-scale excursion competes with the curve on
 *  screen. */
export const SWEEP_SCORE_BAND: readonly [number, number] = [-0.25, 1.25];

/** The display polylines a sweep feeds: VSWR vs f, S11 dB vs f, and the
 *  Smith Γ locus — only those `include` lists, in that order. x for the two
 *  scalar charts is LINEAR in MHz over the swept span — that is what
 *  SweepChart's `xOf` does, whatever the freq PLAN's spacing was.
 *  The scalar charts' samples keep their true heights out to
 *  SWEEP_SCORE_BAND, since the charts clip their trails at the plot edge
 *  and the crossing segments are drawn; beyond it they saturate and carry
 *  the `clamped` mark. */
export function sweepProjections(
  sweep: SweepData,
  z0: number,
  include: SweepProjectionSet = ALL_SWEEP_PROJECTIONS,
  axes: SweepAxes = DEFAULT_AXES,
  swrThreshold = DEFAULT_SWR_THRESHOLD,
): DisplayPoint[][] {
  const f = sweep.freqs_mhz;
  const n = f.length;
  if (n < 3) return [];
  const span = f[n - 1] - f[0] || 1;
  const vswr: DisplayPoint[] = [];
  const gamma: DisplayPoint[] = [];
  const smith: DisplayPoint[] = [];
  // A scalar chart's vertex. The chart CLIPS its trail at the plot edge
  // rather than pinning off-range samples onto it, so the segment through
  // the crossing is drawn at its true slope and is worth refining: a sample
  // just off the plot keeps its real height and scores like any other. Past
  // SWEEP_SCORE_BAND the height saturates and the vertex is marked clamped
  // (its deviation zeroed), so a far off-scale stretch — SWR 99 regions on a
  // 1–2 range — cannot eat the budget on a curve nobody can see.
  const scored = (x: number, raw: number): DisplayPoint => {
    const [lo, hi] = SWEEP_SCORE_BAND;
    return {
      x,
      y: Math.min(hi, Math.max(lo, raw)),
      ...(raw <= lo || raw >= hi ? { clamped: true } : {}),
    };
  };
  const gs = f.map((_, i) =>
    reflectionCoefficient(sweep.z_re[i], sweep.z_im[i], z0),
  );
  // The S11 axis top adapts to over-unity samples (see s11DbTop) — computed
  // over the whole sweep first, the same number SweepChart derives, so the
  // planner refines against the geometry actually drawn.
  const dbs = include.gamma ? gs.map((g) => gammaDbFromMag(g.gMag)) : [];
  const vs = include.vswr ? gs.map((g) => vswrFromGammaMag(g.gMag)) : [];
  // The drawn domains (AK#1738): the viewer's choice, Auto fitting these
  // same values, exactly as SweepChart derives them.
  const vDom = sweepAxisDomain("vswr", axes.vswr, vs, 0, swrThreshold);
  const gDom = sweepAxisDomain("gamma", axes.gamma, dbs, s11DbTop(dbs), swrThreshold);
  // Each sample's drawn height, unclamped: the chart's own axisFraction
  // (1 − 1/SWR on the compressed VSWR scale, linear otherwise).
  const vFrac = axisFraction("vswr", axes.vswr, vDom);
  const gFrac = axisFraction("gamma", axes.gamma, gDom);
  for (let i = 0; i < n; i++) {
    const x = (f[i] - f[0]) / span;
    const g = gs[i];
    if (include.vswr) {
      vswr.push(scored(x, vFrac(vs[i])));
    }
    if (include.gamma) {
      gamma.push(scored(x, gFrac(dbs[i])));
    }
    // Γ plane: the [0,1]² box the chart's circle inscribes, clamp-marked
    // outside it — |Γ| ≤ 1 for a passive port, but a driven-array port's
    // ACTIVE Γ can exceed 1 (see s11DbTop) and the chart clips the disc.
    if (include.smith) {
      const outside = g.gMag > 1;
      smith.push({
        x: (g.gRe + 1) / 2,
        y: (g.gIm + 1) / 2,
        ...(outside ? { clamped: true } : {}),
      });
    }
  }
  return [vswr, gamma, smith].filter((p) => p.length > 0);
}

/** Frequencies (MHz) to add to an existing sweep. Deduped against what is
 *  already sampled: a midpoint that collides with a point the previous
 *  round already inserted would buy nothing and cost a solve. */
export function refineSweepFreqs(
  sweep: SweepData,
  z0: number,
  budget: number,
  include: SweepProjectionSet = ALL_SWEEP_PROJECTIONS,
  axes: SweepAxes = DEFAULT_AXES,
  swrThreshold = DEFAULT_SWR_THRESHOLD,
): number[] {
  const planned = planRefinement(
    sweep.freqs_mhz,
    sweepProjections(sweep, z0, include, axes, swrThreshold),
    { budget },
  );
  // Relative tolerance: sweep spans run 1.8–54 MHz, so an absolute epsilon
  // would be meaningless at one end of that range.
  const span = sweep.freqs_mhz[sweep.freqs_mhz.length - 1] - sweep.freqs_mhz[0];
  const eps = Math.abs(span) * 1e-6;
  return planned.filter(
    (f) => !sweep.freqs_mhz.some((have) => Math.abs(have - f) <= eps),
  );
}

// --- Pattern cuts (FarFieldChart's polar projection) ---

/** Origin of FarFieldChart's radial axis, in dBi. */
export const CUT_DBI_FLOOR = -20;

/** The ARRL grid's radius ratio per 3 dB down: r = 0.89^(dB down / 3). */
export const ARRL_RATIO_PER_3DB = 0.89;

/** How far below the top the ARRL grid is drawn, in dB: −100 dB is about 2 %
 *  of the radius, which reads as the centre. */
export const ARRL_DEPTH_DB = 100;

/** FarFieldChart's radial map: absolute dBi → fraction of the plot radius,
 *  given the top of the (adaptive) radial scale and the scale in use
 *  (lib/patternScale.ts). Exported so the chart and the refinement planner
 *  cannot drift apart about where a sample lands.
 *
 *  linear: dBi linear in radius from the −20 dBi floor to the top.
 *  arrl:   r = 0.89^((top − dBi) / 3), the ARRL modified-log grid. */
export function cutDbiToFrac(
  dbiTop: number,
  scale: PatternScale = "linear",
): (db: number) => number {
  if (isLogScale(scale))
    return (db: number) =>
      clamp01(Math.pow(ARRL_RATIO_PER_3DB, (dbiTop - db) / 3));
  const span = dbiTop - CUT_DBI_FLOOR;
  return (db: number) => clamp01((db - CUT_DBI_FLOOR) / span);
}

/** One ring of a polar chart: where it sits, in dBi, and its text. An empty
 *  label draws the ring without one. */
export type PolarRing = { dbi: number; label: string };

/** The log scales' rings, in dB down from the peak: labelled, then
 *  unlabelled where the rings crowd toward the centre. AC6LA compared EZNEC,
 *  AutoEZ, 4nec2 and the ARRL Antenna Book (2026-11-03):
 *    arrl:  the Antenna Book's, 3/6/9/12/18/24 with 36 and 48 unlabelled; the
 *           −3 dB ring is the half-power level.
 *    eznec: EZNEC v7's, 5/10/15/20/30 with 40 and 50 unlabelled. */
export const LOG_SCALE_RINGS_DB_DOWN: Record<
  "arrl" | "eznec",
  { labelled: readonly number[]; unlabelled: readonly number[] }
> = {
  arrl: { labelled: [3, 6, 9, 12, 18, 24], unlabelled: [36, 48] },
  eznec: { labelled: [5, 10, 15, 20, 30], unlabelled: [40, 50] },
};

/** The rings for a scale.
 *
 *  linear:      its fixed dBi rings, +6/0/−6/−12/−18.
 *  arrl, eznec: LOG_SCALE_RINGS_DB_DOWN, labelled in dB down, then the
 *               unlabelled ones; the rim carries the peak's own dBi, the one
 *               absolute number the plot needs. */
export function cutRings(
  dbiTop: number,
  scale: PatternScale = "linear",
): PolarRing[] {
  if (scale !== "linear") {
    const { labelled, unlabelled } = LOG_SCALE_RINGS_DB_DOWN[scale];
    return [
      { dbi: dbiTop, label: `${dbiTop.toFixed(1)} dBi` },
      ...labelled.map((down) => ({ dbi: dbiTop - down, label: `\u2212${down}` })),
      ...unlabelled.map((down) => ({ dbi: dbiTop - down, label: "" })),
    ];
  }
  return [6, 0, -6, -12, -18].map((db) => ({
    dbi: db,
    label: `${db > 0 ? "+" : ""}${db}`,
  }));
}

/** The top of the radial scale for a set of trace peaks.
 *
 *  linear: +10 dBi by default, expanded (with 1 dB headroom) to fit the
 *  highest lobe on screen.
 *  arrl:   the highest peak itself, R_max in r = R_max·0.89^(−dB/3): the
 *  strongest lobe touches the rim and every ring reads dB down from it, as on
 *  an ARRL or EZNEC plot. Over several traces (pins, both cuts, analysis
 *  cells) it is the highest of them, so they compare on one reference. With
 *  no finite peak it is 0 dBi.
 *  fixedRim: given (the gear menu's pinned rim), the top on either scale. */
export function cutDbiTop(
  peaks: readonly number[],
  scale: PatternScale = "linear",
  fixedRim: number | null = null,
): number {
  // The fixed outer ring (AK#2141): the user's dBi replaces whichever top the
  // scale would choose, so every chart agrees. A lobe above it clamps on the
  // rim (cutDbiToFrac, cutProjection's clamped mark).
  if (fixedRim !== null && Number.isFinite(fixedRim)) return fixedRim;
  const finite = peaks.filter(Number.isFinite);
  if (isLogScale(scale))
    return finite.length ? finite.reduce((a, b) => Math.max(a, b)) : 0;
  const maxPeak = finite.reduce((a, b) => Math.max(a, b), 10);
  return Math.max(10, Math.ceil(maxPeak + 1));
}

/** One cut's polyline in polar display units, normalized to a plot extent
 *  of 1 (radius 0.5) so the shared tolerance/min-segment constants mean the
 *  same thing here as on the sweep charts. `anglesDeg` is the explicit
 *  parameterisation when the cut is non-uniform; a uniform cut is at
 *  t = 2π·i/n, exactly as the chart draws it. */
export function cutProjection(
  dbi: readonly number[],
  anglesDeg: readonly number[] | undefined,
  dbiTop: number,
  scale: PatternScale = "linear",
): DisplayPoint[] {
  const toFrac = cutDbiToFrac(dbiTop, scale);
  const n = dbi.length;
  const span = dbiTop - CUT_DBI_FLOOR;
  return Array.from({ length: n }, (_, i) => {
    const t = anglesDeg
      ? (anglesDeg[i] * Math.PI) / 180
      : (2 * Math.PI * i) / n;
    const frac = 0.5 * toFrac(dbi[i]);
    // Radial-clamp mark (same contract as the sweep charts' domain edges):
    // a sample at/below the −20 dBi floor draws at the origin and one
    // at/above the adaptive top draws on the rim, wherever the true value
    // sits — the below-horizon floor sentinel is the common case, and
    // sharpening the corner where a null dives under the floor redraws
    // nothing.
    // The ARRL grid has no floor (its centre is ARRL_DEPTH_DB down) and its
    // top IS the peak, so the peak sample is real data on the rim, not a
    // clamp: only a sample above the top or past the depth is clamped.
    const clamped =
      isLogScale(scale)
        ? dbi[i] > dbiTop || dbiTop - dbi[i] >= ARRL_DEPTH_DB
        : (dbi[i] - CUT_DBI_FLOOR) / span <= 0 ||
          (dbi[i] - CUT_DBI_FLOOR) / span >= 1;
    // Canvas flips y, but a reflection changes no turn ANGLE — the planner
    // only reads |turn|, so the sign convention here is free.
    return {
      x: Math.cos(t) * frac,
      y: Math.sin(t) * frac,
      ...(clamped ? { clamped: true } : {}),
    };
  });
}

/** The angles (degrees, ascending in [0, 360)) a cut should additionally be
 *  sampled at. Deduped against the angles already held. */
export function refineCutAngles(
  dbi: readonly number[],
  anglesDeg: readonly number[] | undefined,
  dbiTop: number,
  budget: number,
  scale: PatternScale = "linear",
): number[] {
  const n = dbi.length;
  if (n < 3) return [];
  const t = anglesDeg
    ? Array.from(anglesDeg)
    : Array.from({ length: n }, (_, i) => (360 * i) / n);
  const planned = planRefinement(t, [cutProjection(dbi, anglesDeg, dbiTop, scale)], {
    budget,
    closed: true,
    period: 360,
  });
  const eps = 1e-6;
  return planned.filter((a) => !t.some((have) => Math.abs(have - a) <= eps));
}
