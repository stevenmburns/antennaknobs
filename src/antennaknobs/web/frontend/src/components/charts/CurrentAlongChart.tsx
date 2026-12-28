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
import { axisTicks, formatTick } from "../../lib/sweepAxis";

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
function describe(c: CurrentCurve): string {
  return `${c.basis}, ${c.segments} seg${c.context ? ` (${c.context})` : ""}`;
}

/** Thumbnail size, below which a non-stage render is the rail's miniature
 *  (FillPanel's rule): the amplitude alone, no controls. */
const THUMB = 240;

const NOT_THIS_AXIS = "another design or knob setting: its s is not this solve's";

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
}: {
  data: CurrentAlongViewData | null;
  size: number;
  fill: boolean;
  /** The session's kept curves (`useKeptCurves`), which outlive this view;
   *  absent, the chart holds its own, for as long as it is mounted. */
  keptCurves?: KeptCurves | null;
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
  const measure = fill && isMobile;
  const [plotsEl, setPlotsEl] = useState<HTMLDivElement | null>(null);
  const measured = usePlotsBox(measure ? plotsEl : null);
  const payload = data?.payload ?? null;
  const live = curveOf(payload, "live", data?.context ?? null);
  const refused = payload && "refused" in payload ? payload.refused : null;
  const loading = !!data?.loading;
  // Kept curves of another axis (another design, a knob moved) stay listed,
  // greyed with why, and are not drawn: their s is not this solve's.
  const onAxis = (k: KeptCurve) => !live || sameAxis(k.curve, live);
  const drawnKept = kept.filter((k) => k.enabled && onAxis(k));
  const curves = live ? [...drawnKept.map((k) => k.curve), live] : drawnKept.map((k) => k.curve);
  const ref = pickReference(curves);
  const wires = (live ?? kept.find(onAxis)?.curve)?.wires ?? [];
  const w = Math.min(wireIdx, Math.max(0, wires.length - 1));
  const wire = wires[w];

  if (!fill && size < THUMB) {
    // The rail's miniature: the live amplitude alone, no controls.
    const got = live ? samples(live, 0, "source") : null;
    return (
      <div className="current-along current-along-thumb" style={{ width: size, height: size }}>
        {got && live ? (
          <Panel
            name="amplitude"
            yLabel="|I|"
            series={[{ key: "live", color: COLORS[0], xs: got.s, ys: amplitude(got.re, got.im) }]}
            length={live.wires[0].length_m}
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

  const colorOf = new Map<string, string>([["live", COLORS[0]], ...kept.map((k) => [k.curve.key, k.color] as [string, string])]);
  const amp: Series[] = [];
  const ph: Series[] = [];
  const diff: Series[] = [];
  for (const c of curves) {
    const got = samples(c, w, mode);
    if (!got) continue;
    const color = colorOf.get(c.key) ?? COLORS[0];
    const dashed = c.key !== "live";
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
  const pins: ChartLegendPin[] = kept.map((k) => ({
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
  const legend: ChartLegendData = {
    entries: live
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
  const head = 64;
  const square = Math.max(80, (size - head) / 3);
  const plotH = measured
    ? Math.max(24, Math.floor((measured.plots - measured.axis - 3 * M.t - 2 * COMPACT_FOOT - M.b) / 3))
    : 0;
  const panelH = measured ? plotH + M.t + COMPACT_FOOT : square;
  const diffH = measured ? plotH + M.t + M.b : square;
  const panelW = measured ? measured.width : size;
  const markers = live ? markersOf(live, w) : ref ? markersOf(ref, w) : [];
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
      className={`current-along current-along-fill${data?.stale ? " stale" : ""}`}
      data-reference={ref ? describe(ref) : ""}
      data-live={live ? describe(live) : ""}
      aria-busy={loading}
      style={fill ? undefined : { width: size, minHeight: size }}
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
        <button type="button" disabled={!canKeep} onClick={keep}>
          Keep curve
        </button>
        <button type="button" disabled={kept.length === 0} onClick={store.clear}>
          Clear
        </button>
      </div>
      {loading && (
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
      {curves.length === 0 && !refused && !loading && !data?.error && kept.length === 0 && (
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
              yLabel={ref ? `|I − I_ref| / max|I_ref|, ref ${describe(ref)}` : "difference"}
              series={diff}
              length={wire.length_m}
              markers={markers}
              width={panelW}
              height={diffH}
              xLabel={true}
              compact={!!measured}
            />
            <div className="current-along-axis">s (m) along wire {wire.number}, from its start</div>
          </>
        )}
      </div>
      {unscaled.length > 0 && <p className="fill-note">No gap feed to divide by on {unscaled.join(", ")}.</p>}
    </div>
  );
}
