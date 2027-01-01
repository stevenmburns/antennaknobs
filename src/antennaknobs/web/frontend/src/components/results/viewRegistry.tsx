import type { ReactElement } from "react";
import type { KnobView } from "../../lib/analysisChart";
import type { MeasuredData, ParamSweepData, SolveResponse, SweepData } from "../../lib/api";
import { DENSITY, RX_AUTO, type RxAxisChoice } from "../../lib/paramSweep";
import type { SweepProgress } from "../../lib/sweep";
import type { SweepPhase } from "../session/useAnalysisRunners";
import type { FrequencyView, PatternViewSpec } from "../../lib/analyses";
import type { SweepAxes, SweepAxisChoice, SweepMode } from "../../lib/sweepAxis";
import type {
  CanvasCamera,
  CombinedFill,
  Projection,
  View,
} from "../../lib/view";
import type { MetricSpec } from "../../lib/analyses";
import type { MetricSeries } from "../../lib/metricPlot";
import { AnalysisPatternChart, type PatternCellTrace } from "../charts/AnalysisPatternChart";
import { MetricPlotChart } from "../charts/MetricPlotChart";
import { CombinedPatternChart } from "../charts/CombinedPatternChart";
import { CurrentCanvas } from "../charts/CurrentCanvas";
import { CurrentAlongChart } from "../charts/CurrentAlongChart";
import type { CurrentAlongViewData } from "../../lib/currentAlong";
import type { CurrentLadder } from "../../lib/currentLadder";
import type { KeptCurves } from "../session/useKeptCurves";
import { FarFieldChart } from "../charts/FarFieldChart";
import { type RxAxis, ZParamChart } from "../charts/ZParamChart";
import { KnobsChart } from "../charts/KnobsChart";
import { MapChart, type MapLive } from "../charts/MapChart";
import type { MapGrid, MapQuantity, MapRefs } from "../../lib/mapGrid";
import type {
  FarFieldCaptions,
  PatternData,
  PinnedPattern,
} from "../charts/types";
import type { ExtraCurve, PinCurve } from "../charts/curves";
import { ChartFrequency, ChartKnobSmith, knobTable } from "./ChartFrequency";
import { ChartLegend, type ChartLegendData, legendShown, refusedCount } from "./ChartLegend";
import { FilesPanel, type FilesViewData } from "./FilesPanel";
import { FillPanel } from "./FillPanel";
import type { FillReport } from "../../lib/fillReport";
import { type PatternCellRow, PatternCellsTable } from "./PatternCellsTable";
import type { BandMarks } from "../../lib/optBands";
import type { SmithBandPicker } from "../charts/SmithBandToggles";
import type { HamBandSpan } from "../../lib/sweepAxis";
import { SchematicPanel } from "./SchematicPanel";
import { StationPanel, type StationContext } from "./StationPanel";
import { BlocksPanel, type BlocksContext } from "./BlocksPanel";

// The render half of the view registry (the metadata half — id, label,
// defaultPinned — is VIEWS in lib/view.ts, which stays component-free).
//
// Every view receives the same prop bag: the stage hands out one set of
// inputs and each view takes what it needs, so adding a view is one entry
// here plus its component, with no plumbing at the call sites.
export type ViewRenderProps = {
  size: number;
  fill: boolean;
  result: SolveResponse | null;
  preview: SolveResponse | null;
  /** The analysis chart's knob or density sweep (docs/design/z-vs-param-view.md):
   *  R/X against the knob, or its trail on the Smith chart. */
  paramSweep: ParamSweepData | null;
  measured: MeasuredData | null;
  pattern: PatternData | null;
  pinnedPatterns: PinnedPattern[];
  measFreqMhz: number;
  paramSweepRunning: boolean;
  /** The Z-vs-parameter view's settings. Optional: omitted, the view draws a
   *  density sweep on a log axis with both ranges on Auto. */
  zparam?: ZParamViewSettings;
  /** Given, the view's chart opens its range popovers and the lin/log x
   *  toggle. The stage passes these; thumbnails do not. */
  onZparamAxisChange?: (axis: RxAxis, c: RxAxisChoice) => void;
  onZparamXLogChange?: (log: boolean) => void;
  azElevDeg: number;
  elevAzDeg: number;
  cameraProjection: Projection;
  /** The antenna canvas's zoom and pan, held by the session so that leaving
   *  the view and coming back does not throw away the framing (AK#1542).
   *  Optional: a call site that omits it — every thumbnail — gets a canvas
   *  with its own camera, always at the fit view. */
  canvasCamera?: CanvasCamera | undefined;
  /** The Smith chart zooms and pans (wheel, drag, keys). The stage passes
   *  true; thumbnails omit it and draw the whole chart, unzoomed — a thumb is
   *  a button. (`fill` cannot say this: the Smith chart never fills.) */
  chartZoom?: boolean;
  /** The Smith chart's admittance grid (a view pref), and its toggle (stage
   *  only: a thumbnail draws the grid but offers no button). */
  smithYGrid?: boolean;
  onSmithYGridChange?: (on: boolean) => void;
  showHeatmap: boolean;
  showEnvelope: boolean;
  showWireLabels: boolean;
  showFeedNames: boolean;
  multiFeed: boolean;
  fineNorm?: number | null;
  /** The stage's far-field charts hand their corner captions up to this
   *  instead of printing them, so the overlay stacks can show them where no
   *  control covers them. Thumbnail call sites omit it and keep the print. */
  onFarFieldCaptions?: (c: FarFieldCaptions) => void;
  /** Adaptive resolution (issue #744) is ON for this session — the Smith
   *  chart uses it to draw the sweep as a connected locus (the refined,
   *  frequency-sorted samples finally support one), once the sweep has
   *  settled (ChartFrequencyRender.settled). Optional: omitted, the dot
   *  trail. */
  refineEnabled?: boolean;
  // A trial impedance to plot INSTEAD of `result`'s, while something drives
  // the design faster than the solve channel can follow — today the streamed
  // optimizer (#773), whose per-eval frames carry Z but do not touch the
  // knobs until the run ends, so `result` sits at the last real solve for the
  // whole run and the dot appears frozen.
  //
  // Structural rather than the optimizer's own type: the view layer does not
  // care who is proposing the point. REQUIRED, not defaulted — a new view
  // surface that forgot it would silently show a frozen dot again, which is
  // the defect this exists to fix, so the compiler names every call site.
  //
  // `feeds`/`worst_feed` ride along on a multi-feed design (#789): the trial
  // point is then a whole port table, and `z_in_re`/`z_in_im` are just its
  // feed 0. Optional so a single-feed proposer stays a three-field object.
  liveZ: {
    z_in_re: number;
    z_in_im: number;
    z0_ohms: number;
    feeds?: Array<{ z_re: number; z_im: number }>;
    worst_feed?: number;
  } | null;
  /** A band run's per-band Smith markers (AK 0.97.1); null or omitted when
   *  there is no band run to show. */
  liveBands?: BandMarks | null;
  /** The band list's toggles on the Smith chart (which bands' Z to show while
   *  a knob turns); null or omitted with no band list, and on a thumbnail. */
  smithBands?: SmithBandPicker | null;
  /** The design's ham band table, for the SWR charts' band spans (stage
   *  only: a thumbnail omits it). */
  hamBands?: readonly HamBandSpan[];
  schematicSvg: string | null;
  schematicUnavailable: boolean;
  /** The Station view's design and request (the station rail). Optional:
   *  thumbnail call sites omit it, and the thumb draws a placeholder. */
  station?: StationContext | null;
  /** Design with blocks' link to the session (the design it opens, and the
   *  catalog to refresh on a save). Optional: thumbnails omit it, and the
   *  thumb draws a placeholder. */
  blocks?: BlocksContext | null;
  /** The Files view's texts (AK#1428). Optional: thumbnail call sites omit
   *  it, and the panel's thumb carries no text anyway. */
  files?: FilesViewData | null;
  /** The Current along wire view's data (AK#2467), fetched while it is on
   *  the stage. Optional: thumbnails omit it, and the thumb draws a
   *  placeholder. */
  currentAlong?: CurrentAlongViewData | null;
  /** Its kept curves, held by the session so a swipe or a view switch
   *  keeps them (AK#2467). Optional: thumbnails omit it. */
  keptCurves?: KeptCurves | null;
  /** The Fill view's refusal and sweep reports (AK#2327). The solve's own
   *  report rides on `result`. Optional: thumbnails omit them. */
  fillRefusal?: FillReport | null;
  sweepFill?: FillReport | null;
  /** The combined Az + El view's fill and its highlighted designs (AK#1730).
   *  Optional: omitted, the plot is unfilled with nothing highlighted. */
  combinedFill?: CombinedFill;
  combinedHighlight?: readonly string[];
  /** The analysis chart showing a frequency sweep (AK#1757, step 5 units 2
   *  and 3): the zparam view draws the chart's sweep on its Swr, S11 or
   *  Smith view, instead of a knob sweep. Null or omitted: the knob sweep. */
  chartFrequency?: ChartFrequencyRender | null;
  /** The analysis chart showing a pattern (AK#1757 step 7): its view on
   *  screen and its cells. Wins over the other two kinds when given. */
  chartPattern?: ChartPatternRender | null;
  /** The analysis chart showing a two-knob map (docs/design/
   *  sweep-framework-map.md): its grid as landed, and how to draw it. Wins
   *  over the other kinds when given. */
  chartMap?: ChartMapRender | null;
  /** A knob analysis's MetricPlot (AK#1828): the metric and its curves,
   *  one per drawn cell, which the knob chart's Metric view draws. */
  chartMetric?: { metric: MetricSpec; series: readonly MetricSeries[] } | null;
  /** A knob analysis's Currents view on the density ladder (AK#2467): every
   *  cell's rungs' I(s), which the knob chart's Currents view draws. */
  chartCurrents?: CurrentLadder | null;
  /** The analysis chart's other curves, one per further engine x ground
   *  cell (AK#1757 step 5 unit 4), drawn beside its own on whichever view it
   *  shows; and its legend, which names every cell, refused ones with their
   *  reason. Omitted: one curve, no legend. */
  chartCurves?: readonly ExtraCurve[];
  chartLegend?: ChartLegendData | null;
  /** The drawn curves' legend labels, in the order the chart's own curve
   *  and `chartCurves` draw them: the Table view's column groups (AK#1757
   *  step 5 unit 5). Omitted: the groups go unnamed. */
  chartCellLabels?: readonly string[];
  /** The design's name: the Table's CSV file name. */
  chartDesign?: string;
  /** The pinned sweeps that draw on this chart (AK#1757 item 1): the
   *  enabled pins whose x matches its own, cut to its range, drawn dashed
   *  outside the curve cap on every view but the Table. Omitted: none. */
  chartPins?: readonly PinCurve[];
};

/** A frequency sweep as the analysis chart draws it: the chart's sweep
 *  runner's output and the chart's own scales (the standalone Smith / VSWR /
 *  S11 views' options, moved onto the chart in unit 3). */
export type ChartFrequencyRender = {
  view: FrequencyView;
  sweep: SweepData | null;
  running: boolean;
  phase: SweepPhase;
  progress: SweepProgress | null;
  settled: boolean;
  /** Drawn for inputs that have since changed (the dwell switch off), or of
   *  the pre-run design while an optimizer run proposes points. Only the
   *  swept curve dims; the live point does not (unit 3). */
  stale: boolean;
  axes: SweepAxes;
  threshold: number;
  onAxisChange?: (mode: SweepMode, c: SweepAxisChoice) => void;
  onThresholdChange?: (t: number) => void;
  /** The SWR / S11 charts' "Sweep this span" (stage only): the chart's own
   *  range edit, to the zoomed window. */
  onSweepSpan?: (lo: number, hi: number) => void;
  /** The R/X view's ranges and x axis (step 5 unit 5), and their edits
   *  (stage only). Omitted: Auto, linear x. */
  rx?: { r: RxAxisChoice; x: RxAxisChoice; xLog: boolean };
  onRxAxisChange?: (axis: RxAxis, c: RxAxisChoice) => void;
  onRxXLogChange?: (log: boolean) => void;
};

/** A map as the analysis chart draws it (MapChart's props). */
export type ChartMapRender = {
  grid: MapGrid;
  xLabel: string;
  yLabel: string;
  xLog: boolean;
  yLog: boolean;
  z0: number;
  refs: MapRefs;
  quantity: MapQuantity;
  live: MapLive | null;
  status: string | null;
  stale: boolean;
  /** "Set knobs here" (stage only; a thumbnail selects nothing). */
  onSetKnobs?: (x: number, y: number) => void;
};

/** A pattern as the analysis chart draws it (AK#1757 step 7): the view on
 *  screen, the cut angles its cells' solves shipped with (a cut view at
 *  another re-cuts them), a trace per drawn cell, and a table row per cell
 *  (the refused ones by name). */
export type ChartPatternRender = {
  view: PatternViewSpec;
  azElevDeg: number;
  elevAzDeg: number;
  cells: readonly PatternCellTrace[];
  rows: readonly PatternCellRow[];
  running: boolean;
};

/** What the Z-vs-parameter view draws against: the parameter chosen (the
 *  sweep in hand may still be a previous one's), how to label it, where the
 *  live solve sits on it, and the chart's axis choices. */
export type ZParamViewSettings = {
  param: string;
  label: string;
  unit: string | null;
  /** Points the sweep asks for, for the "k/N" status. */
  total: number;
  currentValue: number | null;
  xLog: boolean;
  rAxis: RxAxisChoice;
  xAxis: RxAxisChoice;
  /** The reference impedance: the design's Zo or the session's override
   *  (AK#1735), the value the VSWR chart measures against. */
  z0: number;
  /** The runner's phase (idle / queued / running), published on the chart
   *  for tests that must show no sweep follows. Optional. */
  phase?: "idle" | "queued" | "running";
  /** The end-value boxes on the R/X plot, and their toggle (stage only):
   *  a phone starts with them off. Omitted, on and no toggle. */
  callouts?: boolean;
  onCalloutsChange?: (on: boolean) => void;
  /** R/X against the knob, or the sweep's trail on the Smith chart (the old
   *  Smith view's "param sweep" switch, AK#1757 step 5 unit 3). Optional:
   *  omitted, R/X. */
  view?: KnobView;
  /** A held sweep's knobs (AK#1757 step 6), which the Knobs view draws
   *  against the swept one. Omitted: no hold. */
  heldKnobs?: readonly string[];
};

const DEFAULT_ZPARAM: ZParamViewSettings = {
  param: DENSITY,
  label: "N",
  unit: null,
  total: 7,
  currentValue: null,
  xLog: true,
  rAxis: RX_AUTO,
  xAxis: RX_AUTO,
  z0: 50,
};

const NO_HIGHLIGHT: readonly string[] = [];

// Plain functions, not components: ViewPanel calls the entry rather than
// mounting it, so the rendered tree has exactly the depth it had when this
// was a conditional — no extra fiber between the panel and the chart.
//
// Record<View, …> is the exhaustiveness gate: a new member of the View union
// fails to typecheck until it has an entry.
export const VIEW_RENDERERS: Record<View, (p: ViewRenderProps) => ReactElement> = {
  antenna: (p) => {
    // Fall back to the geometry-only preview while the real solve is in
    // flight, but with the current heatmap/waveform overlays forced off —
    // the preview has no currents, so only the bare wires + feed are drawn.
    const showingPreview = !p.result && !!p.preview;
    return (
      <div className={p.fill ? "antenna-fill" : "antenna-thumb"}
           style={p.fill ? undefined : { width: p.size, height: p.size }}>
        <CurrentCanvas
          result={p.result ?? p.preview}
          projection={p.cameraProjection}
          showHeatmap={showingPreview ? false : p.showHeatmap}
          showEnvelope={showingPreview ? false : p.showEnvelope}
          showWireLabels={p.showWireLabels}
          showFeedNames={p.showFeedNames}
          interactive={p.fill}
          // Tied to `fill` for the same reason `interactive` is: the camera
          // belongs to the one canvas a drag can reach, and a thumbnail
          // drawing the stage's zoom would be a crop of an antenna, not a
          // picture of one.
          camera={p.fill ? p.canvasCamera : undefined}
        />
      </div>
    );
  },
  azimuth: (p) => (
    <FarFieldChart
      result={p.result}
      pattern={p.pattern}
      pinned={p.pinnedPatterns}
      size={p.size}
      cut="xy"
      azElevDeg={p.azElevDeg}
      elevAzDeg={p.elevAzDeg}
      fineNorm={p.fineNorm}
      onCaptions={p.onFarFieldCaptions}
    />
  ),
  elevation: (p) => (
    <FarFieldChart
      result={p.result}
      pattern={p.pattern}
      pinned={p.pinnedPatterns}
      size={p.size}
      cut="yz"
      azElevDeg={p.azElevDeg}
      elevAzDeg={p.elevAzDeg}
      fineNorm={p.fineNorm}
      onCaptions={p.onFarFieldCaptions}
    />
  ),
  combined: (p) => (
    <CombinedPatternChart
      result={p.result}
      pattern={p.pattern}
      pinned={p.pinnedPatterns}
      size={p.size}
      azElevDeg={p.azElevDeg}
      elevAzDeg={p.elevAzDeg}
      fill={p.combinedFill ?? "none"}
      highlight={p.combinedHighlight ?? NO_HIGHLIGHT}
      onCaptions={p.onFarFieldCaptions}
    />
  ),
  schematic: (p) => (
    <SchematicPanel
      svg={p.schematicSvg}
      unavailable={p.schematicUnavailable}
      size={p.size}
      fill={p.fill}
    />
  ),
  station: (p) => <StationPanel station={p.station ?? null} size={p.size} fill={p.fill} />,
  // Live only where the stage lends its context (thumbnails do not), the
  // same stage-or-thumb test the Station view makes.
  blocks: (p) => <BlocksPanel size={p.size} fill={p.fill} context={p.blocks ?? null} />,
  files: (p) => <FilesPanel data={p.files ?? null} size={p.size} fill={p.fill} />,
  fill: (p) => (
    <FillPanel
      report={p.result?.fill_report ?? null}
      refusal={p.fillRefusal ?? null}
      sweep={p.sweepFill ?? null}
      size={p.size}
      fill={p.fill}
    />
  ),
  currents: (p) => (
    <CurrentAlongChart
      data={p.currentAlong ?? null}
      keptCurves={p.keptCurves ?? null}
      size={p.size}
      fill={p.fill}
    />
  ),
  // The analysis chart (AK#1757 step 5): a frequency sweep on its Swr, S11
  // or Smith view (the old standalone views, unit 3), or a knob sweep as R/X
  // against the knob (docs/design/z-vs-param-view.md) or as its trail on the
  // Smith chart. The live R/X ride on the current-value guide; liveZ wins
  // while an optimizer run is proposing points, as on the Smith chart.
  zparam: (p) => currentsChart(p) ?? withLegend(p, analysisChart(p)),
  // A duplicated chart (AK#1757 step 5 unit 4) draws exactly as the chart:
  // the session hands each its own props.
  zparam2: (p) => currentsChart(p) ?? withLegend(p, analysisChart(p)),
  zparam3: (p) => currentsChart(p) ?? withLegend(p, analysisChart(p)),
  zparam4: (p) => currentsChart(p) ?? withLegend(p, analysisChart(p)),
};

// The knob chart's Currents view (AK#2467): the density ladder's I(s), one
// curve per (cell, rung), with its own legend (the Current along wire view's,
// which names every rung), so the chart's cell legend is not laid over it.
function currentsChart(p: ViewRenderProps): ReactElement | null {
  const z = p.zparam ?? DEFAULT_ZPARAM;
  if (z.view !== "Currents" || !p.chartCurrents || p.chartFrequency || p.chartPattern || p.chartMap) return null;
  // The stage passes the axis handlers; a rail thumbnail does not.
  return (
    <CurrentAlongChart
      data={null}
      size={p.size}
      fill={false}
      ladder={p.chartCurrents}
      thumb={!p.onZparamAxisChange}
    />
  );
}

// The legend over a multi-curve chart; a one-curve chart is returned as it
// is, so its DOM is the chart's as before crosses.
function withLegend(p: ViewRenderProps, chart: ReactElement): ReactElement {
  if (!legendShown(p.chartLegend)) return chart;
  // The Table names every drawn curve in its column groups, and the legend
  // laid over it covered the header (AK#1757 unit 6); it stays only to name
  // a refused cell, which has no column, or a tuned knob that ended at its
  // bound (AK#2115), whose column cannot say so.
  // A pattern's table names every cell, refused ones too, in its rows.
  if (p.chartPattern?.view.view === "PatternTable") return chart;
  const table = p.chartFrequency
    ? p.chartFrequency.view === "Table"
    : (p.zparam ?? DEFAULT_ZPARAM).view === "Table";
  const bound = p.chartLegend.entries.some((e) => e.tuned?.note);
  if (table && refusedCount(p.chartLegend) === 0 && !bound) return chart;
  return (
    <div className="analysis-chart-cells" style={{ width: p.size, height: p.size }}>
      {chart}
      <ChartLegend legend={p.chartLegend} />
    </div>
  );
}

// A pattern on its view (AK#1757 step 7): a cut through every cell's solve,
// or the metrics table. An elevation cut at its bearing, an azimuth cut at
// its elevation; the other angle is the one the solves shipped with.
function patternChart(p: ViewRenderProps, c: ChartPatternRender): ReactElement {
  const v = c.view;
  if (v.view === "PatternTable") return <PatternCellsTable rows={c.rows} size={p.size} />;
  return (
    <AnalysisPatternChart
      cut={v.view === "Elevation" ? "yz" : "xy"}
      elevAzDeg={v.view === "Elevation" ? v.az : c.elevAzDeg}
      azElevDeg={v.view === "Azimuth" ? v.el : c.azElevDeg}
      cells={c.cells}
      size={p.size}
    />
  );
}

// The analysis chart on its view (AK#1757 step 5): a frequency sweep on its
// Swr, S11 or Smith view, or a knob sweep as R/X or its Smith trail.
function analysisChart(p: ViewRenderProps): ReactElement {
  if (p.chartMap) {
    const c = p.chartMap;
    return (
      <MapChart
        grid={c.grid}
        xLabel={c.xLabel}
        yLabel={c.yLabel}
        xLog={c.xLog}
        yLog={c.yLog}
        z0={c.z0}
        refs={c.refs}
        quantity={c.quantity}
        live={c.live}
        size={p.size}
        status={c.status}
        stale={c.stale}
        {...(c.onSetKnobs ? { onSetKnobs: c.onSetKnobs } : {})}
      />
    );
  }
  if (p.chartPattern) return patternChart(p, p.chartPattern);
  if (p.chartFrequency) return <ChartFrequency p={p} f={p.chartFrequency} />;
  const z = p.zparam ?? DEFAULT_ZPARAM;
  if (z.view === "Metric" && p.chartMetric) {
    return (
      <MetricPlotChart
        metric={p.chartMetric.metric}
        series={p.chartMetric.series}
        xLabel={z.unit ? `${z.label} (${z.unit})` : z.label}
        name={z.label}
        currentValue={z.currentValue}
        size={p.size}
        running={p.paramSweepRunning}
      />
    );
  }
  if (z.view === "Smith") return <ChartKnobSmith p={p} />;
  if (z.view === "Table") return knobTable(p, z.param);
  if (z.view === "Knobs") {
    return (
      <KnobsChart
        data={p.paramSweep}
        param={z.param}
        label={z.label}
        unit={z.unit}
        knobs={z.heldKnobs ?? []}
        total={z.total}
        size={p.size}
        running={p.paramSweepRunning}
        xLog={z.xLog}
        {...(p.chartCurves ? { curves: p.chartCurves } : {})}
      />
    );
  }
  const r = p.liveZ?.z_in_re ?? p.result?.z_in_re ?? null;
  const x = p.liveZ?.z_in_im ?? p.result?.z_in_im ?? null;
  return (
    <ZParamChart
      data={p.paramSweep}
      param={z.param}
      label={z.label}
      unit={z.unit}
      total={z.total}
      currentValue={z.currentValue}
      liveR={r}
      liveX={x}
      size={p.size}
      running={p.paramSweepRunning}
      xLog={z.xLog}
      rAxis={z.rAxis}
      xAxis={z.xAxis}
      // The trial point's reference during an optimizer run, as the Smith
      // chart does; else the session's.
      z0={p.liveZ?.z0_ohms ?? z.z0}
      {...(z.phase ? { phase: z.phase } : {})}
      // The end-value callouts belong to the stage (Steve, laptop review of
      // AK#1757 unit 4): a thumbnail is a button, and its boxes only clutter
      // it. The stage is the call site that passes the axis handlers.
      callouts={p.onZparamAxisChange ? (z.callouts ?? true) : false}
      {...(z.onCalloutsChange ? { onCalloutsChange: z.onCalloutsChange } : {})}
      {...(p.onZparamXLogChange ? { onXLogChange: p.onZparamXLogChange } : {})}
      {...(p.onZparamAxisChange ? { onAxisChange: p.onZparamAxisChange } : {})}
      {...(p.chartCurves ? { curves: p.chartCurves } : {})}
      {...(p.chartPins ? { pins: p.chartPins } : {})}
    />
  );
}
