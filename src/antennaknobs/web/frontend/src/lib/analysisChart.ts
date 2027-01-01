// The analysis chart (AK#1757, sweep-framework step 5 units 2 and 3): one
// chart that owns its analysis picker, Run, a dwell switch and the live
// point, and draws whatever it picked — a knob sweep (R/X against the knob,
// the old Z-vs-parameter view, or its trail on the Smith chart, the old
// "param sweep" switch) or a frequency sweep (on the Swr, S11 or Smith view,
// the old standalone views) — in place. A new chart is a frequency sweep of
// the design's own band on the Smith chart: the workbench's first view, as
// the standalone Smith view with the freq-sweep switch on was (unit 3).
// A pattern (step 7 unit 3) is a third kind: no sweep, one solve per cell,
// drawn as the analysis's cuts or its metrics table.
//
// This module is the chart's STATE and the pure rules over it, React-free:
// what a pick sets, what the dwell switch defaults to, which range a
// frequency chart sweeps, and what each of its two runners is asked to run
// (`chartRunInputs`). The session holds one AnalysisChartState per chart and
// hands each chart's run inputs to that chart's runners, so a second, third
// or fourth chart (unit 4) is another state plus another pair of runners.
//
// Session-only by ruling (Steve, 2026-09-28): nothing here is ever written
// to the browser's storage or to settings.toml. Only the design's .py file
// is remembered between sessions.

import type { TuneRun } from "./cellTune";
import type {
  AnalysisWorkbench,
  FrequencyView,
  FrequencyWorkbench,
  HoldRun,
  KnobView,
  MapWorkbench,
  MetricSpec,
  PatternViewSpec,
  PatternWorkbench,
} from "./analyses";
import { analysisSpec, frequencyPick } from "./analyses";
import type { MapQuantity, MapRefs } from "./mapGrid";
import { type ChartCross, CURVE_CAP, type FamilyValue, FOLLOW_ACTIVE, type ListedCross, NOTHING_LISTED } from "./chartCells";
import {
  DEFAULT_DENSITY_SPEC,
  DENSITY,
  type ParamSweepRequest,
  type ParamSweepSpec,
  paramValues,
  RX_AUTO,
  type RxAxisChoice,
  sameSpec,
} from "./paramSweep";
import type { RunOnPickKind } from "./settings";
import type { SweepRange } from "./sweep";
import type { SweepAxes } from "./sweepAxis";

export type ChartKind = "knob" | "frequency" | "pattern" | "map";

/** A knob sweep's views: R/X against the knob, the trail on the Smith
 *  chart, or the numbers (Table, step 5 unit 5). A frequency sweep's are
 *  FrequencyView (Swr, S11, Smith, and R/X against frequency and the Table
 *  since unit 5). */
export type { KnobView };
/** The views every knob sweep can draw; a picked analysis with a MetricPlot
 *  adds "Metric" (AK#1828, `chartViews`). */
export const KNOB_VIEWS: readonly KnobView[] = ["Rx", "Smith", "Table"];
/** A held knob sweep's views (AK#1757 step 6): the knob sweep's, and the
 *  held knobs against the swept one. */
export const HELD_VIEWS: readonly KnobView[] = [...KNOB_VIEWS, "Knobs"];
/** Every frequency view, in the order a new chart offers them. Any frequency
 *  sweep can be drawn on all of them (they are projections of one Z(f), or
 *  its numbers), so an analysis's own views only lead the list: R/X and the
 *  Table are offered on every frequency sweep, not only one that lists them
 *  (step 5 unit 5), as Swr / S11 / Smith always were. */
export const FREQUENCY_VIEWS: readonly FrequencyView[] = ["Smith", "Swr", "S11", "Rx", "Table"];
/** A pattern's view on the chart, by its place among the analysis's views
 *  (AK#1757 step 7): two elevation cuts at different bearings are two
 *  views, so a view is not named by its kind alone. */
export type PatternViewId = `pattern:${number}`;
export type ChartView = KnobView | FrequencyView | PatternViewId | "Map";

/** What a chart showing a two-knob map holds of its own
 *  (docs/design/sweep-framework-map.md): its two axes as the chart edits
 *  them (the knob chart's own spec: lo, hi, points, spacing; an unedited
 *  axis keeps the served values exactly), the pick's own axes (↺ and
 *  "edited" compare against them), the reference lines it contours, what
 *  it is coloured by, and the hosted limits /analyses served. */
export type MapChartState = {
  x: ParamSweepSpec;
  y: ParamSweepSpec;
  served: { x: ParamSweepSpec; y: ParamSweepSpec };
  /** Whether each axis's knob is a whole count (its values rounded). */
  integer: { x: boolean; y: boolean };
  refs: MapRefs;
  quantity: MapQuantity;
  limit: { points: number; seconds: number } | null;
};

/** What a chart showing a pattern holds of its own: the analysis's views,
 *  in its order, and the one on screen (an index into them). `family`: the
 *  "Sweep a knob" chart's own pattern family (AK#1935), not a picked
 *  analysis: one pattern per value of the chart's knob spec (`knob.spec`,
 *  edited in place as the knob sweep's range is), a step cross the session
 *  builds from it (`familyListed`). `options`: that family steps a dropdown
 *  knob instead (AK#2114), one pattern per option ticked; the knob spec then
 *  waits behind it, untouched, for the way back to a knob view. */
export type PatternChartState = {
  views: PatternViewSpec[];
  view: number;
  family?: boolean;
  options?: OptionFamily | null;
};

/** A family over a dropdown knob (AK#2114): the knob, and the options it
 *  steps, each spelled as `enum_options` has it, in the dropdown's order. */
export type OptionFamily = { param: string; values: string[] };

/** A pattern view's words, as the chart's view menu names it. */
export function patternViewLabel(v: PatternViewSpec): string {
  if (v.view === "Elevation") return `Elevation @ ${v.az}° az`;
  if (v.view === "Azimuth") return `Azimuth @ ${v.el}° el`;
  return "Table";
}

/** The pattern views a knob's family draws (AK#1935): `an.patterns()`'s own,
 *  the elevation cut along +x, the azimuth cut at 10°, and the table, so a
 *  family copied as an analysis draws what the chart drew. */
export const FAMILY_PATTERN_VIEWS: readonly PatternViewSpec[] = [
  { view: "Elevation", az: 0 },
  { view: "Azimuth", el: 10 },
  { view: "PatternTable" },
];

/** The angle a cut view is taken at (AK#1950): an elevation cut's bearing,
 *  an azimuth cut's elevation; null for the table, which has none. */
export function cutAngle(v: PatternViewSpec): number | null {
  if (v.view === "Elevation") return v.az;
  if (v.view === "Azimuth") return v.el;
  return null;
}

/** Why `deg` is no angle for `v`'s cut, or null. Whole degrees, as
 *  an.Elevation / an.Azimuth take them (analyses.py `_whole_degrees`), so a
 *  kept family writes exactly the cut the chart drew. A bearing is any whole
 *  number: it wraps onto 0–359 (`cutAt`), since a bearing is circular and
 *  the arrow keys should step past north rather than stop there. An
 *  elevation is 1–89, not 0–89: an.Azimuth refuses the horizon (the cone
 *  is degenerate there over ground), and a copy must not fail on a cut the
 *  chart accepted. */
export function cutAngleProblem(v: PatternViewSpec, deg: number): string | null {
  if (v.view === "PatternTable") return "no cut";
  if (!Number.isInteger(deg)) return "whole degrees";
  if (v.view === "Azimuth" && (deg < 1 || deg > 89)) return "1–89";
  return null;
}

/** `v` cut at `deg` (`cutAngleProblem` already passed): a bearing wrapped
 *  onto 0–359. */
export function cutAt(v: PatternViewSpec, deg: number): PatternViewSpec {
  if (v.view === "Elevation") return { view: "Elevation", az: ((deg % 360) + 360) % 360 };
  if (v.view === "Azimuth") return { view: "Azimuth", el: deg };
  return v;
}

/** The pattern views a knob chart's family draws: its own, once it has
 *  drawn one (so a cut angle set on it survives a detour to R / X and back,
 *  AK#1950), else `FAMILY_PATTERN_VIEWS`. Same length and order either way:
 *  a view id `pattern:<k>` names the same kind of view in both. */
export function familyPatternViews(c: AnalysisChartState): readonly PatternViewSpec[] {
  return c.pattern?.family ? c.pattern.views : FAMILY_PATTERN_VIEWS;
}

/** The family's view on screen at cut angle `deg` (AK#1950), or the same
 *  chart back: not a family, the table on screen, or an angle
 *  `cutAngleProblem` refuses. Only a family's: a picked analysis's views
 *  are the analysis's, which a link names and a copy writes as served, so
 *  re-cutting one here would draw what neither carries. */
export function setChartCut(c: AnalysisChartState, deg: number): AnalysisChartState {
  if (!chartFamily(c) || !c.pattern) return c;
  const k = c.pattern.view;
  const v = c.pattern.views[k];
  if (!v || cutAngleProblem(v, deg) !== null) return c;
  const next = cutAt(v, deg);
  if (cutAngle(next) === cutAngle(v)) return c;
  return { ...c, pattern: { ...c.pattern, views: c.pattern.views.map((w, j) => (j === k ? next : w)) } };
}

/** The family's cut angle a link records (AK#1950): the angle of the cut on
 *  screen when it is not the one `FAMILY_PATTERN_VIEWS` opens at, else null,
 *  so a family at its own angles links exactly as it did before there was a
 *  cut to set (`view=pattern:0` alone is Elevation @ 0° az). */
export function chartLinkCut(c: AnalysisChartState): number | null {
  if (!chartFamily(c) || !c.pattern) return null;
  const v = c.pattern.views[c.pattern.view];
  const own = FAMILY_PATTERN_VIEWS[c.pattern.view];
  if (!v || !own) return null;
  const deg = cutAngle(v);
  return deg !== null && deg !== cutAngle(own) ? deg : null;
}

/** The knob a family over the measurement frequency names (AK#1935): the
 *  request's `freq`, as `an.FREQUENCY` resolves. Never a knob sweep's (the
 *  knob sweep sweeps no frequency knob); only a family's. */
export const FAMILY_FREQ = "freq";

/** The most values a family steps: the chart's curve cap (AK#1935 v1; more
 *  overlapping patterns are unreadable). Its points field refuses more, and
 *  entering a family from a longer knob sweep clamps to it. */
export const FAMILY_CAP = CURVE_CAP;

/** Whether the chart shows the knob chart's own pattern family. */
export function chartFamily(c: AnalysisChartState): boolean {
  return c.kind === "pattern" && !!c.pattern?.family;
}

/** The dropdown family the chart draws (AK#2114), or null: no family, or
 *  one over a number. */
export function chartOptions(c: AnalysisChartState): OptionFamily | null {
  return chartFamily(c) ? (c.pattern?.options ?? null) : null;
}

/** The knob the chart's own family steps, whichever kind it is. */
export function familyParam(c: AnalysisChartState): string {
  return chartOptions(c)?.param ?? c.knob.spec.param;
}

/** The options a dropdown's family opens on: all of them, or where there are
 *  more than the chart's curve cap, the first FAMILY_CAP in the dropdown's
 *  order, the last of those giving way to the option the design is on. */
export function defaultOptions(all: readonly string[], current: unknown): string[] {
  const first = all.slice(0, FAMILY_CAP);
  if (typeof current !== "string" || !all.includes(current) || first.includes(current)) return first;
  return [...first.slice(0, FAMILY_CAP - 1), current];
}

/** `chosen` with `option` ticked or unticked, in the dropdown's order (`all`),
 *  or the same list back: the last one stays, and FAMILY_CAP is the most. */
export function toggleOption(
  all: readonly string[],
  chosen: readonly string[],
  option: string,
): readonly string[] {
  const on = chosen.includes(option);
  if (on ? chosen.length <= 1 : chosen.length >= FAMILY_CAP) return chosen;
  return all.filter((o) => (o === option ? !on : chosen.includes(o)));
}

/** The chart as a family of patterns over a dropdown knob (AK#2114), on its
 *  pattern view `view`. No analysis is picked, as in a numeric family; the
 *  knob spec is left as it was. */
export function pickOptionFamily(
  c: AnalysisChartState,
  options: OptionFamily,
  view: number = chartFamily(c) ? (c.pattern?.view ?? 0) : 0,
): AnalysisChartState {
  return {
    ...c,
    kind: "pattern",
    picked: null,
    knob: { ...c.knob, hold: null },
    pattern: { views: [...familyPatternViews(c)], view, family: true, options },
  };
}

/** Whether a knob chart can turn into a family of patterns over its knob:
 *  the "Sweep a knob" chart (no analysis picked: a picked one draws its own
 *  crosses, metric or hold, which a family would drop), over any knob but
 *  the density ladder (`analyze` refuses a family over the density knob,
 *  `density_moved`). */
export function familyOffered(c: AnalysisChartState): boolean {
  if (chartFamily(c)) return true;
  return c.kind === "knob" && pickedName(c) === null && c.knob.spec.param !== DENSITY;
}

/** The knobs a family of patterns can step, and the density-role knobs it
 *  leaves out (a deck's mesh-density knob: `analyze` refuses a family over
 *  it, `density_moved`, so the chart does not offer it to solve and fail).
 *  `knobs` are the sweepable ones; the measurement frequency is added. */
export function familyKnobList(knobs: readonly { name: string; label: string; role?: string | null }[]): {
  knobs: { name: string; label: string }[];
  skipped: { name: string; label: string }[];
} {
  const isDensityRole = (k: { role?: string | null }) => k.role === "density";
  return {
    knobs: [
      ...knobs.filter((k) => !isDensityRole(k)).map((k) => ({ name: k.name, label: k.label })),
      { name: FAMILY_FREQ, label: "frequency (MHz)" },
    ],
    skipped: knobs.filter(isDensityRole).map((k) => ({ name: k.name, label: k.label })),
  };
}

/** A knob spec as a family steps it: at most FAMILY_CAP values (an
 *  explicit ladder longer than that is dropped for the range's own). */
export function familySpec(spec: ParamSweepSpec): ParamSweepSpec {
  if (spec.values && spec.values.length <= FAMILY_CAP) return spec;
  const { values: _values, ...rest } = spec;
  void _values;
  return { ...rest, points: Math.min(rest.points, FAMILY_CAP) };
}

/** A linear family's step: the span over its gaps, or null for a log
 *  family (a fixed ratio, not a step) or one of a single value. */
export function familyStep(spec: ParamSweepSpec): number | null {
  if (spec.log || spec.values || spec.points < 2) return null;
  return Number(((spec.hi - spec.lo) / (spec.points - 1)).toPrecision(12));
}

/** A step-size edit of a linear family (AK#1935, Steve: "starting and
 *  ending values and step size"): the values are from, from + step, … up
 *  to `to` and never past it. A step that does not divide the span moves
 *  `to` down onto the last value it reaches (5 → 20 by 4 is 5, 9, 13, 17,
 *  and `to` reads 17), so the range, its points and the values drawn are
 *  always one ladder. Refused (`problem`) when it gives fewer than two
 *  values or more than `cap`. */
export function stepEdit(
  spec: ParamSweepSpec,
  step: number,
  cap: number = FAMILY_CAP,
): { spec: ParamSweepSpec; problem: null } | { spec: null; problem: string } {
  const span = spec.hi - spec.lo;
  const size = Math.abs(step);
  if (!(size > 0) || !Number.isFinite(size)) return { spec: null, problem: "a step above 0" };
  // A hair of slack, so a step that divides the span exactly in decimal
  // (0.1 over 0.3) reaches `to` despite binary rounding.
  const gaps = Math.floor(Math.abs(span) / size + 1e-9);
  const n = gaps + 1;
  if (n < 2) return { spec: null, problem: `at most ${Math.abs(span)}` };
  if (n > cap) {
    const least = Number((Math.abs(span) / (cap - 1)).toPrecision(6));
    return { spec: null, problem: `≥ ${least} (${cap} values at most)` };
  }
  const signed = span < 0 ? -size : size;
  const hi = Number((spec.lo + gaps * signed).toPrecision(12));
  const { values: _values, ...rest } = spec;
  void _values;
  return { spec: { ...rest, hi, points: n, log: false }, problem: null };
}

/** A family cell's label part, `knob = value`: the CLI's `step_label`
 *  (Python's `{v:g}`, six significant digits), so the chart and
 *  `antennaknobs analyze` label a family alike; a dropdown's option as it is
 *  spelled (AK#2114). */
export function familyLabel(knob: string, value: FamilyValue): string {
  return `${knob} = ${typeof value === "number" ? formatG(value) : value}`;
}

/** Python's `format(v, "g")`: six significant digits, trailing zeros
 *  dropped, an exponent outside 1e-4 … 1e6. */
export function formatG(v: number): string {
  if (!Number.isFinite(v)) return String(v);
  if (v === 0) return "0";
  const exp = Math.floor(Math.log10(Math.abs(Number(v.toPrecision(6)))));
  if (exp < -4 || exp >= 6) {
    const [m, e] = v.toExponential(5).split("e");
    const mant = m.includes(".") ? m.replace(/0+$/, "").replace(/\.$/, "") : m;
    const n = Number(e);
    return `${mant}e${n < 0 ? "-" : "+"}${String(Math.abs(n)).padStart(2, "0")}`;
  }
  return String(Number(v.toPrecision(6)));
}

/** The family's step cross, as /analyses serves a step (`_step_entry`):
 *  the knob each cell sets, its values, and each cell's label. `values` is
 *  the knob spec's ladder (the session's `paramValues`), which a dropdown's
 *  family (AK#2114) does not step: its values are its options. Null when
 *  the chart shows no family. */
export function familyListed(c: AnalysisChartState, values: readonly number[]): ListedCross | null {
  if (!chartFamily(c)) return null;
  const knob = familyParam(c);
  const steps: readonly FamilyValue[] = chartOptions(c)?.values ?? values;
  return {
    engines: null,
    grounds: null,
    axes: ["step"],
    step: { knob, values: [...steps], labels: steps.map((v) => familyLabel(knob, v)) },
  };
}

/** An analysis's views first, then the rest of the frequency views. */
export function frequencyViews(named: readonly FrequencyView[]): FrequencyView[] {
  return [...named, ...FREQUENCY_VIEWS.filter((v) => !named.includes(v))];
}

/** Where a new chart starts, from the viewer's preferences: the view a
 *  migrated pin named (Smith by default), and the Swr / S11 scales and SWR
 *  threshold the viewer set. */
export type ChartSeed = { view: FrequencyView; axes: SweepAxes; threshold: number };

/** The dwell switch's default per kind, from settings.toml's [switches]:
 *  `freq_sweep` for a frequency sweep, `convergence_sweep` (the old "param
 *  sweep" switch) for a knob or density sweep. */
export type DwellDefaults = { frequency: boolean; knob: boolean };

/** What a chart showing a frequency analysis holds of its own. */
export type FrequencyChartState = {
  /** The analysis's range, or null: the design's own (its band policy
   *  included, so a band that follows the dial moves the sweep with it). */
  analysisRange: SweepRange | null;
  /** The chart's range edit (from / to on the chart), or null: the
   *  analysis's own. */
  rangeEdit: SweepRange | null;
  /** The views the analysis names, in its order, and the one on screen. */
  views: FrequencyView[];
  view: FrequencyView;
  /** The Swr / S11 charts' scales and the SWR threshold: seeded from the
   *  analysis (and the viewer's preferences where it names none), then the
   *  chart's own. Never written back to the preferences. */
  axes: SweepAxes;
  threshold: number;
  /** The R/X-against-frequency view's ranges and x axis (null: follow the
   *  range's spacing), the knob sweep's R/X controls on this view. Absent:
   *  Auto, and the range's spacing. The chart's own; never stored. */
  rx?: { r: RxAxisChoice; x: RxAxisChoice; xLog: boolean | null };
};

/** A frequency chart's R/X ranges and x axis, as they stand. */
export function frequencyRx(f: FrequencyChartState): {
  r: RxAxisChoice;
  x: RxAxisChoice;
  xLog: boolean | null;
} {
  return f.rx ?? { r: RX_AUTO, x: RX_AUTO, xLog: null };
}

export type AnalysisChartState = {
  kind: ChartKind;
  /** The analysis last picked, and (for a knob one) the spec it set: the
   *  picker names it while the chart still runs that. */
  picked: {
    name: string;
    kind: ChartKind;
    spec: ParamSweepSpec | null;
    /** A knob analysis's MetricPlot (AK#1828): what its "Metric" view
     *  draws and its sweep reads off each point. */
    metric?: MetricSpec | null;
    /** Every MetricPlot it declares, when it declares several (AK#2327):
     *  the metric picker's choices, `metric` the first. */
    metrics?: MetricSpec[];
    /** It lists a Currents view on the density ladder (AK#2467): the chart
     *  offers "Currents", and its sweep reads I(s) off every rung. */
    currents?: boolean;
    /** Each curve tuned once before it runs (AK#2115), on any kind that
     *  draws curves (`chartTune`). */
    tune?: TuneRun | null;
  } | null;
  /** The dwell switch: re-run after the knobs settle. Null until the viewer
   *  flips it, and then the kind's default (`chartDwell`). */
  dwell: boolean | null;
  /** The knob sweep's spec, x axis (null: follow the spec's spacing) and
   *  R / X ranges. Kept while the chart shows a frequency analysis, so a
   *  knob pick after one starts from where it was. */
  knob: {
    spec: ParamSweepSpec;
    xLog: boolean | null;
    axes: { r: RxAxisChoice; x: RxAxisChoice };
    view: KnobView;
    /** The picked analysis's hold (AK#1757 step 6), or absent / null: a
     *  plain knob sweep. It runs for as long as the chart runs that pick
     *  (`chartHold`). */
    hold?: HoldRun | null;
    /** The metric picker's choice (AK#2327), by the metric's name; absent
     *  or null: the analysis's first. */
    metric?: string | null;
  };
  /** Null only while the chart has never held a frequency sweep, which a new
   *  chart always has (initialChart). */
  frequency: FrequencyChartState | null;
  /** The picked pattern's views and the one on screen (AK#1757 step 7);
   *  absent until a pattern is picked, and kept across a later pick of
   *  another kind like the other kinds' own state. */
  pattern?: PatternChartState | null;
  /** The picked map's axes, references and colouring; absent until a map
   *  is picked, and kept across a later pick of another kind. */
  map?: MapChartState | null;
  /** The solver slots and ground slots the chart compares (unit 4,
   *  lib/chartCells.ts): null follows the session's active one. The
   *  viewer's, or a pick's preselection; kept across picks and designs,
   *  since it is about the session's slots, not the design. */
  cross: ChartCross;
  /** The engines and grounds the picked analysis lists, which name its
   *  cells (skip the engines no slot holds, refuse the grounds) for as
   *  long as the chart still runs that pick (`chartListed`). */
  listed: ListedCross;
  /** The legend expanded (true) or collapsed to its chip (false); absent
   *  until the viewer flips it, and then collapsed on a phone and open on
   *  a desktop (ChartLegend). */
  legendOpen?: boolean;
};

/** The frequency sweep a new chart shows: the design's own range (the
 *  session's, its range menu edit included), every view, the seed's view
 *  on screen. */
function ownFrequency(seed: ChartSeed): FrequencyChartState {
  return {
    analysisRange: null,
    rangeEdit: null,
    views: frequencyViews([seed.view]),
    view: seed.view,
    axes: seed.axes,
    threshold: seed.threshold,
  };
}

/** A new chart: the design's own frequency sweep on the seed's view (the
 *  Smith chart unless a migrated pin said otherwise), and a density sweep
 *  on Auto ranges waiting behind it for a knob pick. */
export function initialChart(seed: ChartSeed): AnalysisChartState {
  return {
    kind: "frequency",
    picked: null,
    dwell: null,
    knob: { spec: DEFAULT_DENSITY_SPEC, xLog: null, axes: { r: RX_AUTO, x: RX_AUTO }, view: "Rx" },
    frequency: ownFrequency(seed),
    cross: FOLLOW_ACTIVE,
    listed: NOTHING_LISTED,
  };
}

/** The chart after a design switch: a new chart, which keeps only how the
 *  viewer was looking at it — the frequency view on screen, the Swr / S11
 *  scales and threshold, and a flipped dwell switch. What it computed (the
 *  pick, a knob spec, a range edit) belongs to the old design (Steve,
 *  2026-09-26: a length_factor sweep must not follow him onto the next
 *  design). The switch stays because it IS the old freq-sweep checkbox,
 *  which a design switch never reset. */
export function chartForNewDesign(c: AnalysisChartState, seed: ChartSeed): AnalysisChartState {
  const f = c.frequency;
  const view: FrequencyView =
    c.kind === "frequency" && f ? f.view : c.kind === "knob" && c.knob.view === "Smith" ? "Smith" : seed.view;
  const next = initialChart({
    view,
    axes: f?.axes ?? seed.axes,
    threshold: f?.threshold ?? seed.threshold,
  });
  return {
    ...next,
    dwell: c.dwell,
    cross: c.cross,
    // How the viewer looks at the legend, like the scales, stays.
    ...(c.legendOpen !== undefined ? { legendOpen: c.legendOpen } : {}),
  };
}

/** Back to the design's own frequency sweep (the picker's first entry):
 *  a new chart's, on the frequency view on screen (or the seed's, from a
 *  knob sweep on R/X), with the chart's scales and its dwell switch. */
export function pickOwnFrequency(c: AnalysisChartState, seed: ChartSeed): AnalysisChartState {
  const f = c.frequency;
  const view: FrequencyView =
    c.kind === "frequency" && f ? f.view : c.kind === "knob" && c.knob.view === "Smith" ? "Smith" : seed.view;
  return {
    ...c,
    kind: "frequency",
    picked: null,
    frequency: ownFrequency({ view, axes: f?.axes ?? seed.axes, threshold: f?.threshold ?? seed.threshold }),
  };
}

/** The dwell switch as it stands: the viewer's flip, else the kind's
 *  default from settings.toml (`defaults`; built in, a frequency sweep
 *  follows the knobs, as the freq-sweep checkbox did, and a knob or density
 *  sweep, which rebuilds or re-meshes per point, waits for Run). */
export function chartDwell(c: AnalysisChartState, defaults: DwellDefaults): boolean {
  if (c.dwell !== null) return c.dwell;
  // A held sweep (AK#1757 step 6) is an optimisation at every point: it
  // runs on Run, never by itself after a drag, unless the viewer flips this
  // chart's switch on (the step-5 dwell, per chart, as for any analysis).
  if (chartHold(c)) return false;
  // A map (docs/design/sweep-framework-map.md, decision 7): hundreds of
  // solves, so it waits for Run unless the viewer flips this chart's
  // switch on.
  if (c.kind === "map") return false;
  // A knob's family of patterns (AK#1935) is the knob chart's, a solve per
  // value of its knob: it waits for Run as that knob sweep does, by the
  // knob sweep's default.
  if (chartFamily(c)) return defaults.knob;
  // A pattern is one solve per cell, as cheap as the live solve's: it
  // follows the knobs as a frequency sweep does.
  return c.kind === "knob" ? defaults.knob : defaults.frequency;
}

/** The views the chart can draw what it shows, and the one on screen. */
/** The kind of analysis a pick is, as settings.toml's
 *  [workbench.run_on_pick] names it (AC6LA, QRZ 1003328 #179), from what
 *  /analyses serves: a frequency sweep, a pattern, and a knob sweep split
 *  three ways by what it costs — a held one (an.Hold: an optimisation at
 *  every point), a density ladder (the knob is n_per_wire, DENSITY: the
 *  convergence analysis), else a plain knob sweep. A study is classified by
 *  its own workbench, so it is the kind of analysis it is. Null for one the
 *  workbench cannot run (a two-sweep map today, until step 5 draws it):
 *  there is nothing to start. */
export function runOnPickKind(w: AnalysisWorkbench): RunOnPickKind | null {
  if (!w.runs) return null;
  if (w.kind === "frequency" || w.kind === "pattern" || w.kind === "map") return w.kind;
  if (w.hold) return "held";
  return w.param === DENSITY ? "convergence" : "knob";
}

/** Whether picking `w` starts it, by the served table. */
export function pickRuns(w: AnalysisWorkbench, runOnPick: Record<RunOnPickKind, boolean>): boolean {
  const kind = runOnPickKind(w);
  return kind !== null && runOnPick[kind];
}

export function chartViews(c: AnalysisChartState): readonly ChartView[] {
  if (c.kind === "map") return ["Map"];
  // The knob chart's family (AK#1935): its pattern views after the knob
  // sweep's, so R / X is one pick away.
  if (chartFamily(c)) return [...KNOB_VIEWS, ...familyPatternViews(c).map((_, k) => patternViewId(k))];
  if (c.kind === "pattern") return (c.pattern?.views ?? []).map((_, k) => patternViewId(k));
  if (c.kind === "knob") {
    // A picked MetricPlot adds "Metric" (AK#1828), a picked hold "Knobs"
    // (AK#1757 step 6).
    const base = chartHold(c) ? HELD_VIEWS : KNOB_VIEWS;
    const metricViews = chartMetric(c) ? [...base, "Metric" as const] : base;
    // A picked Currents view (AK#2467): I(s) per rung of the ladder.
    const own = chartCurrents(c) ? [...metricViews, "Currents" as const] : metricViews;
    // Any knob can be drawn as a family of patterns over its values
    // (AK#1935): the pattern views follow the knob sweep's.
    return familyOffered(c) ? [...own, ...familyPatternViews(c).map((_, k) => patternViewId(k))] : own;
  }
  return c.frequency?.views ?? FREQUENCY_VIEWS;
}

/** Whether the chart draws I(s) per rung (AK#2467): the picked analysis
 *  lists a Currents view and the chart still runs its density ladder. */
export function chartCurrents(c: AnalysisChartState): boolean {
  return (
    c.kind === "knob" && pickedName(c) !== null && !!c.picked?.currents && c.knob.spec.param === DENSITY
  );
}

/** The hold the chart runs (AK#1757 step 6): the picked analysis's, while
 *  the chart still runs that pick (an edit of its range keeps it); null
 *  once the viewer sweeps another knob or picks something else. */
export function chartHold(c: AnalysisChartState): HoldRun | null {
  return c.kind === "knob" && pickedName(c) !== null ? (c.knob.hold ?? null) : null;
}
/** The tune the chart runs (AK#2115): the picked analysis's, while the chart
 *  still runs that pick, whatever it sweeps. */
export function chartTune(c: AnalysisChartState): TuneRun | null {
  return pickedName(c) !== null ? (c.picked?.tune ?? null) : null;
}
export function chartView(c: AnalysisChartState): ChartView {
  if (c.kind === "map") return "Map";
  if (c.kind === "pattern") return patternViewId(c.pattern?.view ?? 0);
  if (c.kind === "knob") {
    // The metric view leaves with the analysis that drew it, and the Knobs
    // view with its hold (step 6): off either, R/X again.
    if (c.knob.view === "Metric" && !chartMetric(c)) return "Rx";
    if (c.knob.view === "Knobs" && !chartHold(c)) return "Rx";
    // ...and the Currents view with the ladder that reads them (AK#2467).
    if (c.knob.view === "Currents" && !chartCurrents(c)) return "Rx";
    return c.knob.view;
  }
  return c.frequency?.view ?? "Smith";
}

/** The MetricPlots the chart can draw (AK#1828, AK#2327): the picked knob
 *  analysis's, while the chart still runs it; none otherwise. */
export function chartMetrics(c: AnalysisChartState): MetricSpec[] {
  if (c.kind !== "knob" || pickedName(c) === null) return [];
  const p = c.picked;
  if (p?.metrics && p.metrics.length > 0) return p.metrics;
  return p?.metric ? [p.metric] : [];
}

/** The MetricPlot the chart draws: the one its metric picker holds
 *  (`knob.metric`, by name), else the first; null with none to draw. A name
 *  the analysis does not declare (another pick, a link's unknown id) is the
 *  first. */
export function chartMetric(c: AnalysisChartState): MetricSpec | null {
  const all = chartMetrics(c);
  return all.find((m) => m.name === c.knob.metric) ?? all[0] ?? null;
}

/** The index of the metric drawn among `chartMetrics`, or -1 with none. */
export function chartMetricIndex(c: AnalysisChartState): number {
  const m = chartMetric(c);
  return m === null ? -1 : chartMetrics(c).indexOf(m);
}

/** The chart drawing another of its analysis's metrics (the picker,
 *  AK#2327). Kept across view switches, reruns and picks: a pick that does
 *  not declare it draws its first. */
export function setChartMetric(c: AnalysisChartState, name: string): AnalysisChartState {
  return { ...c, knob: { ...c.knob, metric: name } };
}

const patternViewId = (k: number): PatternViewId => `pattern:${k}`;

/** The pattern view on screen, or null when the chart shows no pattern. */
export function chartPatternView(c: AnalysisChartState): PatternViewSpec | null {
  if (c.kind !== "pattern" || !c.pattern) return null;
  return c.pattern.views[c.pattern.view] ?? c.pattern.views[0] ?? null;
}

/** The chart on another of its views. A view its kind cannot draw is
 *  refused (the same chart back). */
export function setChartView(c: AnalysisChartState, v: ChartView): AnalysisChartState {
  if (!chartViews(c).includes(v)) return c;
  if (c.kind === "map") return c;
  const pattern = v.startsWith("pattern:");
  // Into a family (AK#1935): the knob chart's knob and range become a step
  // cross, one pattern per value, capped. Offered only on the "Sweep a knob"
  // chart (`familyOffered`), so there is no pick to leave; `picked` is
  // cleared all the same, so a knob chart that had merely left one never
  // carries it in.
  if (c.kind === "knob" && pattern) {
    return {
      ...c,
      kind: "pattern",
      picked: null,
      knob: { ...c.knob, spec: familySpec(c.knob.spec), hold: null },
      // The family's own views when it has drawn before: its cut angles
      // (AK#1950) stay across a detour to a knob view.
      pattern: { views: [...familyPatternViews(c)], view: Number(v.slice("pattern:".length)), family: true },
    };
  }
  // Out of a family onto a knob view: the knob sweep of the same knob and
  // range.
  if (chartFamily(c) && !pattern) return { ...c, kind: "knob", knob: { ...c.knob, view: v as KnobView } };
  if (c.kind === "pattern") {
    return c.pattern ? { ...c, pattern: { ...c.pattern, view: Number(v.slice("pattern:".length)) } } : c;
  }
  if (c.kind === "knob") return { ...c, knob: { ...c.knob, view: v as KnobView } };
  return c.frequency ? { ...c, frequency: { ...c.frequency, view: v as FrequencyView } } : c;
}

/** The range a frequency chart sweeps: its edit, else the analysis's own,
 *  else the session's (`designRange`: lib/sweep.ts resolveSweepRange, the
 *  design's own with the measurement dial's range-menu edit applied, which
 *  is what the standalone sweep views swept). */
export function chartFrequencyRange(f: FrequencyChartState, designRange: SweepRange): SweepRange {
  return f.rangeEdit ?? f.analysisRange ?? designRange;
}

/** Picking a knob analysis (or the header's own spec): the chart shows that
 *  knob sweep. `views` are the ones the analysis lists (step 5 unit 5): the
 *  view on screen stays when the analysis lists it, else the chart opens
 *  on the analysis's first (a Table-only analysis opens on its table). */
export function pickKnob(
  c: AnalysisChartState,
  name: string | null,
  spec: ParamSweepSpec,
  views?: readonly KnobView[],
  metric?: MetricSpec | null,
  hold?: HoldRun | null,
  metrics?: readonly MetricSpec[],
  tune?: TuneRun | null,
): AnalysisChartState {
  const held = name === null ? null : (hold ?? null);
  // The Currents view (AK#2467) only on the density ladder it reads.
  const currents = name !== null && !!views?.includes("Currents") && spec.param === DENSITY;
  // The metric view only with a metric to draw (AK#1828), the Knobs view
  // only with a hold (AK#1757 step 6).
  const own = views?.filter(
    (v) => (v !== "Metric" || !!metric) && (v !== "Knobs" || !!held) && (v !== "Currents" || currents),
  );
  const was =
    (c.knob.view === "Metric" && !metric) ||
    (c.knob.view === "Knobs" && !held) ||
    (c.knob.view === "Currents" && !currents)
      ? "Rx"
      : c.knob.view;
  // A metric analysis that leads with its MetricPlot opens on it: the view
  // is new with the pick, so staying on the old one would hide it.
  const leads = !!metric && own?.[0] === "Metric";
  const view = leads ? "Metric" : own && own.length > 0 && !own.includes(was) ? own[0] : was;
  return {
    ...c,
    kind: "knob",
    // A null name is a pick of no analysis ("Sweep a knob", the knob menu):
    // it leaves the analysis, so the old pick and its crosses go, and its
    // hold (step 6) with them.
    picked:
      name === null
        ? null
        : {
            name,
            kind: "knob",
            spec,
            ...(metric ? { metric } : {}),
            ...(metric && metrics && metrics.length > 1 ? { metrics: [...metrics] } : {}),
            ...(currents ? { currents: true } : {}),
            ...(tune ? { tune } : {}),
          },
    knob: { ...c.knob, spec, xLog: null, view, hold: held },
  };
}

/** Picking a frequency analysis: its range (null when it is the design's
 *  own), its views, its SWR scale and threshold where it names them, else
 *  the viewer's (`prefs`, read here and never written). */
export function pickFrequency(
  c: AnalysisChartState,
  name: string,
  w: FrequencyWorkbench,
  designRange: SweepRange,
  prefs: { axes: SweepAxes; threshold: number },
): AnalysisChartState {
  const pick = frequencyPick(w, designRange);
  return {
    ...c,
    kind: "frequency",
    picked: { name, kind: "frequency", spec: null, ...(w.tune ? { tune: w.tune } : {}) },
    frequency: {
      analysisRange: pick.range,
      rangeEdit: null,
      views: frequencyViews(w.views),
      view: w.views[0],
      axes: pick.vswr ? { ...prefs.axes, vswr: pick.vswr } : prefs.axes,
      threshold: pick.threshold ?? prefs.threshold,
      // How the viewer set the R/X view's ranges stays, as the knob
      // sweep's does across picks.
      ...(c.frequency?.rx ? { rx: c.frequency.rx } : {}),
    },
  };
}

/** Picking a pattern (AK#1757 step 7): its views, the first on screen. A
 *  pattern has no range of its own to set; each cell is one solve. */
export function pickPattern(c: AnalysisChartState, name: string, w: PatternWorkbench): AnalysisChartState {
  return {
    ...c,
    kind: "pattern",
    picked: { name, kind: "pattern", spec: null, ...(w.tune ? { tune: w.tune } : {}) },
    pattern: { views: [...w.views], view: 0 },
  };
}

/** A map axis as the chart edits it: the knob chart's spec over the served
 *  values (`analysisSpec`: an explicit ladder only where the header's own
 *  over the same range would differ). */
function mapAxisSpec(a: MapWorkbench["x"], integer: boolean): ParamSweepSpec {
  return analysisSpec(
    { runs: true, kind: "knob", note: null, param: a.param, values: a.values, log: a.log },
    integer,
  );
}

/** Picking a map (docs/design/sweep-framework-map.md): its axes, its Ref
 *  lines, |Γ| as the colour (decision 4) unless the chart already shows a
 *  map in the other quantity, which the viewer chose. `integer` says which
 *  knobs are whole counts. */
export function pickMap(
  c: AnalysisChartState,
  name: string,
  w: MapWorkbench,
  integer: { x: boolean; y: boolean },
): AnalysisChartState {
  const x = mapAxisSpec(w.x, integer.x);
  const y = mapAxisSpec(w.y, integer.y);
  return {
    ...c,
    kind: "map",
    picked: { name, kind: "map", spec: null },
    map: {
      x,
      y,
      served: { x, y },
      integer,
      refs: w.refs,
      quantity: c.map?.quantity ?? "rho",
      limit: w.limit,
    },
  };
}

/** The map with one axis edited (a new spec), or both restored (↺). */
export function editMapAxis(
  c: AnalysisChartState,
  axis: "x" | "y",
  spec: ParamSweepSpec,
): AnalysisChartState {
  return c.map ? { ...c, map: { ...c.map, [axis]: spec } } : c;
}
export function restoreMapAxes(c: AnalysisChartState): AnalysisChartState {
  return c.map ? { ...c, map: { ...c.map, x: c.map.served.x, y: c.map.served.y } } : c;
}

/** A map's node values per axis, as /map takes them. */
export function mapAxisValues(m: MapChartState): { x: number[]; y: number[] } {
  return { x: paramValues(m.x, m.integer.x), y: paramValues(m.y, m.integer.y) };
}

/** A pick's listed engines and grounds, and the slots they preselect
 *  (lib/chartCells.ts preselect): an axis the analysis lists takes the
 *  preselection, one it does not keeps the chart's own. A `cells=` pick
 *  whose every cell is skipped (`cellsFallback`) preselects every slot,
 *  and takes that too. */
export function withListed(
  c: AnalysisChartState,
  listed: ListedCross,
  preselected: ChartCross,
): AnalysisChartState {
  return {
    ...c,
    listed,
    cross: {
      slots:
        listed.engines || (listed.cells && preselected.slots !== null) ? preselected.slots : c.cross.slots,
      grounds: listed.grounds ? preselected.grounds : c.cross.grounds,
    },
  };
}

/** What the picked analysis lists, while the chart still runs that pick;
 *  nothing once the viewer has moved it off (another pick, a range edit of
 *  a knob sweep), so a refused cell never outlives the analysis that
 *  named it. */
export function chartListed(c: AnalysisChartState): ListedCross {
  return pickedName(c) !== null ? c.listed : NOTHING_LISTED;
}

/** The picked analysis's name while the chart still runs it. A knob
 *  analysis stays picked through an edit of its range, points or spacing
 *  (AK#1757, Steve's phone: 33 → 5 points on "tuning family" dropped the
 *  family); it is left by picking something else or by sweeping another
 *  knob (`knob.spec.param` no longer the pick's). */
export function pickedName(c: AnalysisChartState): string | null {
  const p = c.picked;
  if (!p || p.kind !== c.kind) return null;
  if (p.kind === "frequency" || p.kind === "pattern" || p.kind === "map") return p.name;
  return p.spec && p.spec.param === c.knob.spec.param ? p.name : null;
}

/** A picked analysis whose range the viewer has edited: a knob one's
 *  range, points or spacing, or a frequency one's from / to (an explicit
 *  frequency list edited becomes a range, step 5 unit 5). Still picked (its
 *  crosses stay), no longer its own range. Picking it again, or the chart's
 *  ↺, restores the range. */
export function pickedEdited(c: AnalysisChartState): boolean {
  const p = c.picked;
  if (pickedName(c) === null || !p) return false;
  // A pattern has no range to edit.
  if (p.kind === "pattern") return false;
  if (p.kind === "map") {
    const m = c.map;
    return !!m && !(sameSpec(m.x, m.served.x) && sameSpec(m.y, m.served.y));
  }
  if (p.kind === "frequency") return !!c.frequency?.rangeEdit;
  return !!p.spec && !sameSpec(p.spec, c.knob.spec);
}

/** One axis of a map run: the knob and its node values. */
export type MapRunAxis = { param: string; values: number[] };

/** What a chart asks of its two runners this render.
 *
 *  `param` is the knob sweep's request (its `auto` is the dwell switch) and
 *  whether the chart wants it run; `freq` is the frequency sweep's range,
 *  whether it is wanted, its `auto`, and the projections refinement should
 *  judge (only the view on screen). A runner whose kind the chart is not
 *  showing is not wanted, so it runs nothing. */
export function chartRunInputs(
  c: AnalysisChartState,
  env: {
    resident: boolean;
    dwellDefaults: DwellDefaults;
    designRange: SweepRange;
    /** The knob sweep's values (paramLadder) and display name. */
    values: number[];
    label: string;
  },
): {
  param: { req: ParamSweepRequest; wanted: boolean };
  freq: {
    range: SweepRange;
    wanted: boolean;
    auto: boolean;
    views: { vswr: boolean; gamma: boolean; smith: boolean };
  };
  /** A pattern's one solve per cell (AK#1757 step 7), and the cut angles
   *  its solve ships with: the chart's first elevation cut's bearing and
   *  first azimuth cut's elevation (another view re-cuts off the same
   *  solve, as a cut dial does). */
  pattern: { wanted: boolean; auto: boolean; elevAzDeg: number; azElevDeg: number };
  /** A map's one grid (docs/design/sweep-framework-map.md): the two axes
   *  /map takes, wanted while the chart shows the map on screen. */
  map: { wanted: boolean; auto: boolean; x: MapRunAxis; y: MapRunAxis };
} {
  const dwell = chartDwell(c, env.dwellDefaults);
  const metric = chartMetric(c);
  // I(s) per rung (AK#2467). The server reads currents or a metric off a
  // rung, not both: on the Currents view the currents, else the metric.
  const currents = chartCurrents(c);
  const onCurrents = currents && chartView(c) === "Currents";
  const metrics = onCurrents ? [] : chartMetrics(c);
  const f = c.kind === "frequency" ? c.frequency : null;
  const shown = env.resident && f !== null;
  const pv = c.kind === "pattern" ? (c.pattern?.views ?? []) : [];
  const el = pv.find((v) => v.view === "Elevation");
  const az = pv.find((v) => v.view === "Azimuth");
  const mapState = c.kind === "map" ? (c.map ?? null) : null;
  const mapValues = mapState ? mapAxisValues(mapState) : { x: [], y: [] };
  return {
    map: {
      wanted: env.resident && mapState !== null,
      auto: dwell,
      x: { param: mapState?.x.param ?? "", values: mapValues.x },
      y: { param: mapState?.y.param ?? "", values: mapValues.y },
    },
    pattern: {
      wanted: env.resident && c.kind === "pattern" && pv.length > 0,
      auto: dwell,
      elevAzDeg: el?.view === "Elevation" ? el.az : 0,
      azElevDeg: az?.view === "Azimuth" ? az.el : 15,
    },
    param: {
      req: {
        param: c.knob.spec.param,
        values: env.values,
        label: env.label,
        auto: dwell,
        // Read off every point while the chart can show it (AK#1828), so
        // flipping to the Metric view needs no second sweep; with several,
        // all of them (AK#2327), so the picker needs none either.
        ...(metrics.length > 1
          ? { metrics: metrics.map((m) => m.spec) }
          : metric && !onCurrents
            ? { metric: metric.spec }
            : {}),
        ...(currents && (onCurrents || metrics.length === 0) ? { currents: true } : {}),
        // A held pick's hold rides with every curve's request (step 6).
        ...(chartHold(c) ? { hold: chartHold(c) } : {}),
        // Adaptive refinement (AK#1917): a plain knob sweep's only (the
        // server refuses it on a density ladder or a held sweep).
        ...(c.knob.spec.refine && c.knob.spec.param !== DENSITY && !chartHold(c)
          ? { refine: { log: c.knob.spec.log && c.knob.spec.lo > 0 && c.knob.spec.hi > 0 } }
          : {}),
      },
      wanted: env.resident && c.kind === "knob",
    },
    freq: {
      range: f ? chartFrequencyRange(f, env.designRange) : env.designRange,
      wanted: shown,
      auto: dwell,
      // R/X against frequency judges refinement on the Smith projection,
      // which is Z itself; the Table judges none (it lists the points
      // swept, and refinement would only add rows between them).
      views: {
        vswr: shown && f.view === "Swr",
        gamma: shown && f.view === "S11",
        smith: shown && (f.view === "Smith" || f.view === "Rx"),
      },
    },
  };
}

/** A range edit from the chart's from / to: the same spacing and step (or
 *  count), new ends. An explicit frequency list (step 5 unit 5) becomes a
 *  linear range over the new ends with as many points as the list had: an
 *  edit of the ends is a range. Null when the ends are not a range. */
export function editRange(r: SweepRange, lo: number, hi: number): SweepRange | null {
  if (!(Number.isFinite(lo) && Number.isFinite(hi) && lo > 0 && hi > lo)) return null;
  if (r.freqs) {
    const n = r.freqs.length;
    return n >= 2 ? { lo, hi, spacing: "lin", step: (hi - lo) / (n - 1) } : { lo, hi, spacing: "lin" };
  }
  return { ...r, lo, hi };
}

/** The chart header's data attributes: its kind, dwell switch and pick, for
 *  a test to read rather than the pixels. */
export function chartDataAttrs(kind: ChartKind, dwell: boolean, picked: string | null) {
  return {
    "data-chart-kind": kind,
    "data-dwell": dwell ? "1" : "0",
    "data-analysis": picked ?? "",
  };
}
