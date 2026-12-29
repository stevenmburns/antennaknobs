import { useEffect, useId, useState } from "react";
import { type KeptCurve, type KeptCurves, useKeptCurves } from "../session/useKeptCurves";
import { ChartLegend, type ChartLegendData, type ChartLegendPin } from "../results/ChartLegend";
import { useIsMobile } from "../hooks";
import {
  amplitude,
  type CurrentCurve,
  type CurrentAlongViewData,
  curveOf,
  difference,
  type Normalize,
  phaseDeg,
  pickReference,
  relL2,
  sameAxis,
  samples,
} from "../../lib/currentAlong";
import {
  cellErrors,
  cellSteps,
  cellName,
  cellRefusal,
  type CurrentLadder,
  type LadderCurve,
  ladderCurves,
  ladderReference,
  order,
  rungAlpha,
} from "../../lib/currentLadder";
import { type MeshStep, meshStepText } from "../../lib/paramSweep";
import { axisTicks, formatTick } from "../../lib/sweepAxis";
import { cellColor } from "./palette";

// The "Current along wire" view (AK#2467): the solve's current along one
// design wire, against arc length s on the design's own wire, in three
// panels sharing s: amplitude, phase (unwrapped along s) and the difference
// from a reference curve. The data is fetched per solve while the view is on
// the stage (`useCurrentAlong`, POST /current_along), never carried by the
// solve. The solve on screen is one curve; "Keep curve"
// holds it, so the next solve (another density, another solver slot) draws
// beside it on the same axis, dashed, which is how a mesh or basis comparison
// is built here. The legend reads first, as the pattern charts' does
// (ChartLegend, over the plots' upper right; a chip on a phone): the live
// solve as its entry, each kept curve as a pin with show / hide and delete,
// every row with its rel L2 against the reference, the reference marked. The reference is the kept-or-live bs2 curve with the most
// segments, else the curve with the most (`pickReference`), as the CLI's
// `current convergence` reads its finest bs2 rung. The pulse basis is drawn
// as served, a staircase. SVG, so tests read each curve off its data
// attributes.
//
// The analysis chart's Currents view (`ladder`, AK#2467 part 2) draws the
// same panels from the density ladder instead: one curve per (cell, rung),
// each cell (solver slot × ground slot) in its legend colour and its rungs
// from faint (coarsest) to full (finest), against the finest rung of the
// first bs2 cell (lib/currentLadder.ts, the CLI's rule), with a fourth panel
// below: each cell's rel L2 against N achieved, log-log, and its fitted
// slope. The legend, the wire picker and the phone layout are this view's.

/** The most curves kept, the sweep pins' cap. */
export const MAX_KEPT = 8;

const COLORS = [
  "#76d0ff",
  "#ffc466",
  "#8ce68c",
  "#ff82c8",
  "#b4a0ff",
  "#78dcdc",
  "#ff8c6e",
  "#d0d070",
  "#c0c0c0",
];

const M = { l: 56, r: 12, t: 16, b: 22 };
/** A compact panel's foot when it carries no x tick labels. */
const COMPACT_FOOT = 4;

type Series = {
  key: string;
  color: string;
  dashed?: boolean;
  xs: readonly number[];
  ys: readonly (number | null)[];
};
type Marker = { s: number; kind: "feed" | "port" | "junction"; label: string };

/** The runs of consecutive values, each as its (x, y) pairs: a blank phase
 *  breaks the line rather than bridging it. */
function runs(xs: readonly number[], ys: readonly (number | null)[]): [number, number][][] {
  const out: [number, number][][] = [];
  let cur: [number, number][] = [];
  xs.forEach((x, i) => {
    const y = ys[i];
    if (y === null || !Number.isFinite(y)) {
      if (cur.length) out.push(cur);
      cur = [];
    } else cur.push([x, y]);
  });
  if (cur.length) out.push(cur);
  return out;
}

function Panel({
  name,
  yLabel,
  series,
  length,
  markers,
  width,
  height,
  xLabel,
  compact = false,
}: {
  name: string;
  yLabel: string;
  series: readonly Series[];
  length: number;
  markers: readonly Marker[];
  width: number;
  height: number;
  xLabel: boolean;
  /** A phone page's panels: no foot under a panel without x labels, and two
   *  y ticks once the plot is too short for four. */
  compact?: boolean;
}) {
  const all = series.flatMap((s) => s.ys.filter((y): y is number => y !== null && Number.isFinite(y)));
  const w = Math.max(10, width - M.l - M.r);
  const b = compact && !xLabel ? COMPACT_FOOT : M.b;
  const h = Math.max(10, height - M.t - b);
  let lo = all.length ? Math.min(...all) : 0;
  let hi = all.length ? Math.max(...all) : 1;
  if (!(hi > lo)) {
    lo -= 1;
    hi += 1;
  }
  const pad = 0.05 * (hi - lo);
  const yd = { lo: lo - pad, hi: hi + pad };
  const xd = { lo: 0, hi: length > 0 ? length : 1 };
  const x = (v: number) => M.l + ((v - xd.lo) / (xd.hi - xd.lo)) * w;
  const y = (v: number) => M.t + (1 - (v - yd.lo) / (yd.hi - yd.lo)) * h;
  const yt = axisTicks(yd, compact && h < 60 ? 2 : 4, false);
  const xt = axisTicks(xd, 6);
  return (
    <svg
      className="current-along-panel"
      data-panel={name}
      data-series={JSON.stringify(series.map((s) => ({ key: s.key, xs: s.xs, ys: s.ys })))}
      data-markers={JSON.stringify(markers)}
      width={width}
      height={height}
      role="img"
      aria-label={`${yLabel} against s`}
    >
      <g className="metric-plot-grid">
        {yt.map((t) => (
          <line key={`y${t}`} x1={M.l} x2={M.l + w} y1={y(t)} y2={y(t)} />
        ))}
        {xt.map((t) => (
          <line key={`x${t}`} x1={x(t)} x2={x(t)} y1={M.t} y2={M.t + h} />
        ))}
      </g>
      <g className="metric-plot-ticks">
        {yt.map((t) => (
          <text key={`y${t}`} x={M.l - 5} y={y(t)} textAnchor="end" dominantBaseline="middle">
            {Math.abs(yt[1] - yt[0]) < 0.01 ? t.toPrecision(2) : formatTick(t)}
          </text>
        ))}
        {xLabel &&
          xt.map((t) => (
            <text key={`x${t}`} x={x(t)} y={M.t + h + 14} textAnchor="middle">
              {formatTick(t)}
            </text>
          ))}
      </g>
      <text className="metric-plot-label" x={M.l} y={M.t - 4} textAnchor="start">
        {yLabel}
      </text>
      {markers.map((m, i) => (
        <line
          key={`m${i}`}
          className={`current-along-marker current-along-${m.kind}`}
          x1={x(m.s)}
          x2={x(m.s)}
          y1={M.t}
          y2={M.t + h}
        >
          <title>{m.label}</title>
        </line>
      ))}
      {series.map((s) => (
        <g key={s.key} className="metric-plot-curve">
          {runs(s.xs, s.ys).map((seg, n) => (
            <polyline
              key={n}
              fill="none"
              stroke={s.color}
              {...(s.dashed ? { strokeDasharray: "6 4" } : {})}
              points={seg.map(([a, b]) => `${x(a)},${y(b)}`).join(" ")}
            />
          ))}
        </g>
      ))}
    </svg>
  );
}

function markersOf(c: CurrentCurve, w: number): Marker[] {
  const wire = c.wires[w];
  if (!wire) return [];
  return [
    ...wire.junctions_s.map((s) => ({ s, kind: "junction" as const, label: `junction, s = ${s.toPrecision(4)} m` })),
    ...c.ports.flatMap((p, k) =>
      p.wire === w
        ? [
            {
              s: p.s,
              kind: k === 0 ? ("feed" as const) : ("port" as const),
              label: `${k === 0 ? "feed" : `port ${p.name ?? k}`}, s = ${p.s.toPrecision(4)} m`,
            },
          ]
        : [],
    ),
  ];
}

/** Basis, segments and, when the session said, the slot and density. */
/** A ladder rung's legend suffix for its mesh steps (AK#2472). */
function stepTag(steps: readonly MeshStep[] | null | undefined): string {
  const text = meshStepText(steps);
  return text ? ` · mesh step ${text}` : "";
}

function describe(c: CurrentCurve): string {
  return `${c.basis}, ${c.segments} seg${c.context ? ` (${c.context})` : ""}`;
}

/** Thumbnail size, below which a non-stage render is the rail's miniature
 *  (FillPanel's rule): the amplitude alone, no controls. */
const THUMB = 240;

const NOT_THIS_AXIS = "another design or knob setting: its s is not this solve's";

/** The summary panel's ticks on a log axis: 1, 2 and 5 times each power of
 *  ten inside the domain (only the powers when those are many enough). */
function logTicks(lo: number, hi: number): number[] {
  const out: number[] = [];
  for (let k = Math.floor(lo) - 1; k <= Math.ceil(hi) + 1; k++) {
    for (const m of [1, 2, 5]) {
      const t = Math.log10(m) + k;
      if (t >= lo - 1e-9 && t <= hi + 1e-9) out.push(t);
    }
  }
  const powers = out.filter((t) => Math.abs(t - Math.round(t)) < 1e-9);
  return powers.length >= 2 ? powers : out;
}

type Summary = {
  key: string;
  label: string;
  color: string;
  pts: { n: number; e: number }[];
  slope: number | null;
  /** The cell's mesh steps (AK#2472, `cellSteps`): marked on N. */
  steps: { n: number; text: string }[];
};

/** Each cell's rel L2 against N achieved, log-log, one line per cell, with
 *  its fitted slope named (the CLI's summary panel). The reference rung's
 *  zero is not a point. */
function SummaryPanel({
  series,
  refLabel,
  width,
  height,
}: {
  series: readonly Summary[];
  refLabel: string;
  width: number;
  height: number;
}) {
  const w = Math.max(10, width - M.l - M.r);
  const h = Math.max(10, height - M.t - M.b);
  const all = series.flatMap((s) => s.pts);
  // A mesh step's N is on the axis even at the reference rung, whose zero
  // error is not a point.
  const ns = [...all.map((p) => p.n), ...series.flatMap((s) => s.steps.map((t) => t.n))].map((n) =>
    Math.log10(n),
  );
  const es = all.map((p) => Math.log10(p.e));
  const span = (v: number[]) => {
    let lo = v.length ? Math.min(...v) : 0;
    let hi = v.length ? Math.max(...v) : 1;
    if (!(hi > lo)) {
      lo -= 0.5;
      hi += 0.5;
    }
    const pad = 0.05 * (hi - lo);
    return { lo: lo - pad, hi: hi + pad };
  };
  const xd = span(ns);
  const yd = span(es);
  const x = (n: number) => M.l + ((Math.log10(n) - xd.lo) / (xd.hi - xd.lo)) * w;
  const y = (e: number) => M.t + (1 - (Math.log10(e) - yd.lo) / (yd.hi - yd.lo)) * h;
  // Each N achieved once, and none within 28 px of the last kept: two
  // cells' rungs land a segment or two apart.
  const nTicks: number[] = [];
  for (const n of [...new Set(all.map((p) => p.n))].sort((a, b) => a - b)) {
    if (nTicks.length === 0 || x(n) - x(nTicks[nTicks.length - 1]) >= 28) nTicks.push(n);
  }
  const yt = logTicks(yd.lo, yd.hi);
  return (
    <svg
      className="current-along-panel current-along-summary"
      data-panel="summary"
      data-series={JSON.stringify(series.map((s) => ({ key: s.key, xs: s.pts.map((p) => p.n), ys: s.pts.map((p) => p.e) })))}
      data-slopes={JSON.stringify(Object.fromEntries(series.map((s) => [s.key, s.slope])))}
      data-mesh-steps={JSON.stringify(Object.fromEntries(series.map((s) => [s.key, s.steps])))}
      width={width}
      height={height}
      role="img"
      aria-label="rel L2 of I(s) against N achieved, log-log"
    >
      <g className="metric-plot-grid">
        {yt.map((t) => (
          <line key={`y${t}`} x1={M.l} x2={M.l + w} y1={y(10 ** t)} y2={y(10 ** t)} />
        ))}
        {nTicks.map((n) => (
          <line key={`x${n}`} x1={x(n)} x2={x(n)} y1={M.t} y2={M.t + h} />
        ))}
      </g>
      <g className="metric-plot-ticks">
        {yt.map((t) => (
          <text key={`y${t}`} x={M.l - 5} y={y(10 ** t)} textAnchor="end" dominantBaseline="middle">
            {(10 ** t).toPrecision(1)}
          </text>
        ))}
        {nTicks.map((n) => (
          <text key={`x${n}`} x={x(n)} y={M.t + h + 14} textAnchor="middle">
            {n}
          </text>
        ))}
      </g>
      <text className="metric-plot-label" x={M.l} y={M.t - 4} textAnchor="start">
        {"rel L2 against N achieved (log-log)"}
        <title>{`rel L2 of I(s) against ${refLabel}`}</title>
      </text>
      {/* A mesh step (AK#2472): a faint dashed rule at the rung where a
          wire's solved count changed model and a tick on the N axis, the
          wire and its counts in the tooltip. A plateau that ends in a drop
          there is the step between two meshes. */}
      {series.flatMap((s) =>
        s.steps.map((t) => (
          <g key={`${s.key}@${t.n}`} className="current-along-mesh-step" data-n={t.n}>
            <title>{`mesh step at N achieved ${t.n}${series.length > 1 ? ` (${s.label})` : ""}: ${t.text}`}</title>
            <line
              x1={x(t.n)}
              x2={x(t.n)}
              y1={M.t}
              y2={M.t + h}
              stroke={s.color}
              strokeOpacity={0.5}
              strokeDasharray="2 4"
            />
            <path d={`M${x(t.n)},${M.t + h - 7} l-3.5,7 l7,0 z`} fill={s.color} />
          </g>
        )),
      )}
      {series.map((s) => (
        <g key={s.key} className="metric-plot-curve">
          <polyline fill="none" stroke={s.color} points={s.pts.map((p) => `${x(p.n)},${y(p.e)}`).join(" ")} />
          {s.pts.map((p) => (
            <circle key={p.n} cx={x(p.n)} cy={y(p.e)} r={2.5} fill={s.color} />
          ))}
        </g>
      ))}
      <g className="current-along-slopes">
        {series.map((s, i) => (
          <text key={s.key} x={M.l + w - 6} y={M.t + 12 + 13 * i} fill={s.color} textAnchor="end">
            {`${s.label}: ${s.slope === null ? "slope —" : `slope ${s.slope.toFixed(2)}`}`}
          </text>
        ))}
      </g>
    </svg>
  );
}

interface PlotsBox {
  plots: number;
  axis: number;
  width: number;
}

/** The plots box's size and its axis caption's height, watched; null until
 *  the box has laid out (a zero box, as jsdom gives, keeps the square). */
function usePlotsBox(el: HTMLDivElement | null): PlotsBox | null {
  const [h, setH] = useState<PlotsBox | null>(null);
  useEffect(() => {
    if (!el) return;
    const update = () => {
      const plots = el.clientHeight;
      const width = el.clientWidth;
      if (plots <= 0 || width <= 0) return;
      const axis = el.querySelector<HTMLElement>(".current-along-axis")?.offsetHeight ?? 0;
      setH((p) => (p && p.plots === plots && p.axis === axis && p.width === width ? p : { plots, axis, width }));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return el ? h : null;
}

export function CurrentAlongChart({
  data,
  size,
  fill,
  keptCurves,
  ladder,
  thumb,
}: {
  data: CurrentAlongViewData | null;
  size: number;
  fill: boolean;
  /** The session's kept curves (`useKeptCurves`), which outlive this view;
   *  absent, the chart holds its own, for as long as it is mounted. */
  keptCurves?: KeptCurves | null;
  /** The analysis chart's density ladder (AK#2467 part 2): drawn instead of
   *  the live solve and its kept curves, one curve per (cell, rung). */
  ladder?: CurrentLadder | null;
  /** The ladder drawn as the rail's miniature: the analysis chart says so,
   *  since its stage can be smaller than a thumbnail on a phone. */
  thumb?: boolean;
}) {
  const id = useId();
  const { isMobile } = useIsMobile();
  const own = useKeptCurves();
  const store = keptCurves ?? own;
  const kept = store.kept;
  const [legendOpen, setLegendOpen] = useState<boolean | null>(null);
  const [wireIdx, setWireIdx] = useState(0);
  const [mode, setMode] = useState<Normalize>("source");
  const [db, setDb] = useState(false);
  // The ladder's reference cell, by key; null: the CLI's (the first bs2).
  const [refCell, setRefCell] = useState<string | null>(null);
  const lad = ladder ?? null;
  // A phone page sizes the panels from the measured free height; so does the
  // ladder's box on a phone, which is the analysis chart's square.
  const measure = (fill || !!lad) && isMobile;
  const [plotsEl, setPlotsEl] = useState<HTMLDivElement | null>(null);
  const measured = usePlotsBox(measure ? plotsEl : null);
  const payload = lad ? null : (data?.payload ?? null);
  const live = curveOf(payload, "live", data?.context ?? null);
  const refused = payload && "refused" in payload ? payload.refused : null;
  const loading = lad ? lad.running : !!data?.loading;
  // Kept curves of another axis (another design, a knob moved) stay listed,
  // greyed with why, and are not drawn: their s is not this solve's.
  const onAxis = (k: KeptCurve) => !live || sameAxis(k.curve, live);
  const drawnKept = lad ? [] : kept.filter((k) => k.enabled && onAxis(k));
  const rungs: LadderCurve[] = lad ? ladderCurves(lad.cells) : [];
  const ladRef = lad ? ladderReference(rungs, refCell) : null;
  const readCells = lad ? lad.cells.filter((c) => rungs.some((r) => r.cell === c)) : [];
  const curves = lad
    ? rungs.map((r) => r.curve)
    : live
      ? [...drawnKept.map((k) => k.curve), live]
      : drawnKept.map((k) => k.curve);
  const ref = lad ? (ladRef?.curve ?? null) : pickReference(curves);
  const wires = (lad ? rungs[0]?.curve : (live ?? kept.find(onAxis)?.curve))?.wires ?? [];
  const w = Math.min(wireIdx, Math.max(0, wires.length - 1));
  const wire = wires[w];

  // A ladder rung's colour: its cell's, faint (coarsest) to full (finest).
  const rungColor = (r: LadderCurve) => cellColor(r.cell.colorIndex ?? 0, rungAlpha(r.rung, r.of));

  if (lad ? !!thumb : !fill && size < THUMB) {
    // The rail's miniature: the live amplitude alone (the ladder's every
    // rung), no controls.
    const thumbCurves: { c: CurrentCurve; color: string }[] = lad
      ? rungs.map((r) => ({ c: r.curve, color: rungColor(r) }))
      : live
        ? [{ c: live, color: COLORS[0] }]
        : [];
    const thumbSeries: Series[] = thumbCurves.flatMap(({ c, color }) => {
      const got = samples(c, 0, "source");
      return got ? [{ key: c.key, color, xs: got.s, ys: amplitude(got.re, got.im) }] : [];
    });
    return (
      <div className="current-along current-along-thumb" style={{ width: size, height: size }}>
        {thumbSeries.length > 0 ? (
          <Panel
            name="amplitude"
            yLabel="|I|"
            series={thumbSeries}
            length={thumbCurves[0].c.wires[0].length_m}
            markers={[]}
            width={size}
            height={size}
            xLabel={false}
          />
        ) : (
          <span className="metric-plot-empty">{refused ?? (loading ? "Reading the currents…" : "Current along wire")}</span>
        )}
      </div>
    );
  }

  const colorOf = new Map<string, string>(
    lad
      ? rungs.map((r) => [r.curve.key, rungColor(r)] as [string, string])
      : [["live", COLORS[0]], ...kept.map((k) => [k.curve.key, k.color] as [string, string])],
  );
  const amp: Series[] = [];
  const ph: Series[] = [];
  const diff: Series[] = [];
  for (const c of curves) {
    const got = samples(c, w, mode);
    if (!got) continue;
    const color = colorOf.get(c.key) ?? COLORS[0];
    const dashed = !lad && c.key !== "live";
    amp.push({ key: c.key, color, dashed, xs: got.s, ys: amplitude(got.re, got.im, db) });
    ph.push({ key: c.key, color, dashed, xs: got.s, ys: phaseDeg(got.re, got.im) });
    const d = ref ? difference(c, ref, w, mode) : null;
    if (d) diff.push({ key: c.key, color, dashed, xs: d.s, ys: d.d });
  }
  const tag = (c: CurrentCurve): string => {
    if (c === ref) return " · reference";
    const e = ref ? relL2(c, ref, mode) : null;
    return e !== null ? ` · rel L2 ${e.toPrecision(3)}` : "";
  };
  const pins: ChartLegendPin[] = (lad ? [] : kept).map((k) => ({
    id: k.curve.key,
    label: `${describe(k.curve)}${k.enabled && onAxis(k) ? tag(k.curve) : ""}`,
    cell: "",
    color: k.color,
    enabled: k.enabled,
    reason: onAxis(k) ? null : NOT_THIS_AXIS,
    z0Note: null,
    onToggle: () => store.toggle(k.curve.key),
    onDelete: () => store.remove(k.curve.key),
  }));
  // The ladder's legend: each (cell, rung) by name with its rel L2, a cell
  // the chart or its engine refuses as one refused row, and a cell still
  // solving by its name alone.
  const ladderEntries = (l: CurrentLadder): ChartLegendData["entries"] =>
    l.cells.flatMap((cell): ChartLegendData["entries"] => {
      const why = cellRefusal(cell);
      if (why) return [{ key: cell.key, label: cellName(cell, rungs), color: null, refused: why }];
      const mine = rungs.filter((r) => r.cell === cell);
      if (mine.length === 0) {
        return [
          { key: cell.key, label: cellName(cell, rungs), color: cellColor(cell.colorIndex ?? 0), refused: null },
        ];
      }
      return mine.map((r) => ({
        key: r.curve.key,
        label: `${cellName(cell, rungs)} N=${cell.rungs[r.rung]?.value ?? "?"} · ${r.curve.segments} seg${tag(r.curve)}${stepTag(cell.rungs[r.rung]?.meshStep)}`,
        color: rungColor(r),
        refused: null,
      }));
    });
  const legend: ChartLegendData = {
    entries: lad
      ? ladderEntries(lad)
      : live
        ? [{ key: "live", label: `this solve: ${describe(live)}${tag(live)}`, color: COLORS[0], refused: null }]
        : refused
          ? [{ key: "live", label: "this solve", color: null, refused }]
          : [],
    pins,
    pinsHead: "kept, dashed",
    capRefusal: null,
    open: legendOpen ?? !isMobile,
    onOpen: setLegendOpen,
  };
  const unscaled = mode === "feed" ? curves.filter((c) => !c.iFeed).map(describe) : [];
  // A phone page sizes the three panels from the plots box's measured free
  // height: its controls wrap to two rows and the dots row sits under the
  // stage (cleared by the fill's bottom padding), neither of which the
  // square's `size` knows about. The desktop keeps the square's split.
  // The three plot areas share what is left once the y labels, the two bare
  // feet and the difference panel's tick row are taken; below a floor they
  // overflow and the page scrolls.
  // The ladder adds a fourth panel, the summary, with its own tick row.
  const head = 64;
  const nPanels = lad ? 4 : 3;
  const ticked = lad ? 2 : 1;
  const square = Math.max(80, (size - head) / nPanels);
  const plotH = measured
    ? Math.max(
        lad ? 40 : 24,
        Math.floor(
          (measured.plots - measured.axis - nPanels * M.t - 2 * COMPACT_FOOT - ticked * M.b) / nPanels,
        ),
      )
    : 0;
  const panelH = measured ? plotH + M.t + COMPACT_FOOT : square;
  const diffH = measured ? plotH + M.t + M.b : square;
  const panelW = measured ? measured.width : size;
  const markers = live ? markersOf(live, w) : ref ? markersOf(ref, w) : [];
  const refName =
    lad && ladRef
      ? `${cellName(ladRef.cell, rungs)} N=${ladRef.cell.rungs[ladRef.rung]?.value ?? "?"} (${ladRef.curve.segments} seg)`
      : ref
        ? describe(ref)
        : "";
  // Each cell's rel L2 against N achieved and its order (the CLI's table).
  const summary: Summary[] =
    lad && ladRef
      ? lad.cells.flatMap((cell) => {
          if (cellRefusal(cell) || !rungs.some((r) => r.cell === cell)) return [];
          const errs = cellErrors(rungs, cell, ladRef, mode);
          return [
            {
              key: cell.key,
              label: cellName(cell, rungs),
              color: cellColor(cell.colorIndex ?? 0),
              pts: errs.filter((p): p is { n: number; e: number } => p.e !== null && p.e > 0),
              slope: order(errs),
              steps: cellSteps(rungs, cell),
            },
          ];
        })
      : [];
  const ladStale = !!lad?.cells.some((c) => c.stale);
  const unit = mode === "feed" ? " / I_feed" : "";
  const canKeep =
    !!live &&
    kept.length < MAX_KEPT &&
    !kept.some((k) => describe(k.curve) === describe(live) && sameAxis(k.curve, live));
  const keep = () => {
    if (!live) return;
    const used = new Set(kept.map((k) => k.color));
    const color = COLORS.slice(1).find((c) => !used.has(c)) ?? COLORS[1 + (kept.length % (COLORS.length - 1))];
    store.keep(live, color);
  };

  return (
    <div
      className={`current-along ${lad && !fill ? "current-along-ladder" : "current-along-fill"}${
        data?.stale || ladStale ? " stale" : ""
      }`}
      data-reference={refName}
      data-live={live ? describe(live) : ""}
      aria-busy={loading}
      // The ladder takes the chart's square; a phone's page width as well,
      // the panels being wider than tall there.
      style={
        fill
          ? undefined
          : lad
            ? { width: isMobile ? "100%" : size, height: size }
            : { width: size, minHeight: size }
      }
    >
      <div className="current-along-controls">
        {wires.length > 1 ? (
          <>
            <label htmlFor={`${id}-wire`}>Wire</label>
            <select id={`${id}-wire`} aria-label="Wire" value={w} onChange={(e) => setWireIdx(Number(e.target.value))}>
              {wires.map((x, i) => (
                <option key={x.number} value={i}>
                  {`${x.number} ${x.name}${x.closed ? " (loop)" : ""}`}
                </option>
              ))}
            </select>
          </>
        ) : wire ? (
          <span className="current-along-wire" data-testid="one-wire">
            {`1 wire: ${wire.name}${wire.closed ? " (loop)" : ""}`}
          </span>
        ) : null}
        <select aria-label="Scale" value={mode} onChange={(e) => setMode(e.target.value as Normalize)}>
          <option value="source">as solved</option>
          <option value="feed">÷ I at the feed</option>
        </select>
        <label className="current-along-db">
          <input type="checkbox" checked={db} onChange={(e) => setDb(e.target.checked)} /> dB
        </label>
        {lad && readCells.length > 1 && (
          <select
            aria-label="Reference"
            value={ladRef && refCell === ladRef.cell.key ? refCell : ""}
            onChange={(e) => setRefCell(e.target.value || null)}
          >
            <option value="">ref: first bs2 (as analyze)</option>
            {readCells.map((c) => (
              <option key={c.key} value={c.key}>{`ref: ${cellName(c, rungs)}`}</option>
            ))}
          </select>
        )}
        {!lad && (
          <>
            <button type="button" disabled={!canKeep} onClick={keep}>
              Keep curve
            </button>
            <button type="button" disabled={kept.length === 0} onClick={store.clear}>
              Clear
            </button>
          </>
        )}
      </div>
      {lad && loading && (
        <p className="fill-note" role="status">
          {curves.length > 0 ? "Solving the ladder: more rungs to come." : "Solving the ladder…"}
        </p>
      )}
      {lad && !loading && curves.length === 0 && !lad.cells.some((c) => cellRefusal(c)) && (
        <p className="fill-note">No currents yet: run the ladder on a momwire slot.</p>
      )}
      {!lad && loading && (
        <p className="fill-note" role="status">
          {live ? "Reading this solve's currents; the curve shown is the last solve's." : "Reading the currents…"}
        </p>
      )}
      {data?.error && <p className="fill-refusal">{data.error}</p>}
      {!live && refused && (
        <p className="fill-refusal" role="alert">
          {refused}
        </p>
      )}
      {!lad && curves.length === 0 && !refused && !loading && !data?.error && kept.length === 0 && (
        <p className="fill-note">No currents yet: solve on a momwire slot.</p>
      )}
      <div className={`current-along-plots${measure ? " current-along-plots-measured" : ""}`} ref={setPlotsEl}>
        {(legend.entries.length > 0 || pins.length > 0) && <ChartLegend legend={legend} />}
        {wire && curves.length > 0 && (
          <>
            <Panel
              name="amplitude"
              yLabel={`|I${unit}|${db ? " (dB)" : mode === "source" ? " (A)" : ""}`}
              series={amp}
              length={wire.length_m}
              markers={markers}
              width={panelW}
              height={panelH}
              xLabel={false}
              compact={!!measured}
            />
            <Panel
              name="phase"
              yLabel="phase (deg), unwrapped along s"
              series={ph}
              length={wire.length_m}
              markers={markers}
              width={panelW}
              height={panelH}
              xLabel={false}
              compact={!!measured}
            />
            <Panel
              name="difference"
              yLabel={ref ? `|I − I_ref| / max|I_ref|, ref ${refName}` : "difference"}
              series={diff}
              length={wire.length_m}
              markers={markers}
              width={panelW}
              height={diffH}
              xLabel={true}
              compact={!!measured}
            />
            <div className="current-along-axis">s (m) along wire {wire.number}, from its start</div>
            {lad && summary.length > 0 && (
              <SummaryPanel series={summary} refLabel={refName} width={panelW} height={diffH} />
            )}
          </>
        )}
      </div>
      {unscaled.length > 0 && <p className="fill-note">No gap feed to divide by on {unscaled.join(", ")}.</p>}
    </div>
  );
}
