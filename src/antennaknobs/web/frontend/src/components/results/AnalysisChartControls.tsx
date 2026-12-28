import { useEffect, useState } from "react";
import {
  chartDataAttrs,
  type ChartView,
  cutAngle,
  cutAngleProblem,
  patternViewLabel,
} from "../../lib/analysisChart";
import type { PatternViewSpec } from "../../lib/analyses";
import type { MeasuredData } from "../../lib/api";
import { MAX_SWEEP_POINTS, type SweepRange } from "../../lib/sweep";
import {
  AnalysisDetails,
  type AnalysisPickerProps,
  AnalysisSelect,
  chartNotes,
} from "./AnalysisPicker";
import { ChartCrossPicker, type CrossPickerProps } from "./ChartCrossPicker";
import { CommitNumber } from "./CommitNumber";
import { FamilyRange, type FamilyRangeProps } from "./FamilyRange";
import { FoldToggle, useHeaderFold } from "./ControlsFold";

// The analysis chart's own controls (AK#1757, sweep-framework step 5 unit 2).
// They sit ON the chart, on the right-hand (output) side: what the chart
// computes and how it draws it, never a design input. The knob sweep's header
// is ZParamControls, which carries the same picker, Run and dwell switch; the
// frequency analysis's is FrequencyChartControls below. Both mark their root
// with the chart's kind, dwell switch and pick (`chartDataAttrs`), which is
// what a test reads rather than the pixels.

/** What every analysis chart header carries beside its own inputs. */
export type ChartChrome = {
  /** The dwell switch: re-run after the knobs settle. */
  dwell: boolean;
  onDwell: (on: boolean) => void;
  /** The engine and ground checkboxes (unit 4): what the chart compares.
   *  Omitted, the chart draws the session's active slot and ground. */
  cross?: CrossPickerProps;
  /** Another chart like this one, in the grid (unit 4); omitted when four
   *  charts are open already. */
  onDuplicate?: () => void;
  /** Close this chart: a duplicate's only (the first chart unpins). */
  onClose?: () => void;
  /** Pin the chart's curves as they stand (AK#1757 item 1): one pin per
   *  drawn curve. `blocked` is why it cannot now (a run in flight, a
   *  refused curve, nothing drawn yet), or null. Omitted: no Pin button. */
  pin?: { onPin: () => void; blocked: string | null };
  /** "Copy as analysis" and "keep as study" (AK#1757 step 7 unit 4): each
   *  opens its dialog; `*Blocked` is why it cannot (no analysis picked, a
   *  chart of other designs for a copy), or null. Omitted: no buttons. */
  keep?: {
    onCopy: () => void;
    copyBlocked: string | null;
    onKeep: () => void;
    keepBlocked: string | null;
  };
  /** "Copy link" (AK#1838, AK#2045): a link that reproduces this tab's
   *  design (or deck), knobs, link and built analyses, and this chart's
   *  analysis and view. Resolves with the link once copied; rejects with
   *  why no link was written (a part over what a link carries). Omitted: no
   *  button. */
  onCopyLink?: () => Promise<string | void> | undefined;
  /** What this tab's link leaves out, said beside the link button while it
   *  holds (AK#2321: a repeated group's edited members), or null. The
   *  address bar follows the same link, so this is its notice too. */
  linkOmits?: string | null;
};

/** The link button's tooltip: the link is one tab's, never the set. */
export const COPY_LINK_TITLE =
  "Copy link: opens this design (or the opened deck itself) with its knobs, the analyses built here or " +
  "carried by its link, and this chart's analysis and view. " +
  "It covers this tab only, not the other open tabs (D1, D2…), and never runs on its own";

/** The chart's own chrome: what it compares, pin / copy / keep / link, and
 *  duplicate / close. The dwell switch sits beside each chart's Run instead
 *  (`DwellSwitch`), so the two wrap as one. */
export function ChartChromeControls(chrome: ChartChrome) {
  return (
    <>
      {chrome.cross && <ChartCrossPicker {...chrome.cross} />}
      {chrome.pin && (
        <button
          type="button"
          className="zparam-reset chart-pin"
          aria-label="Pin this chart's curves"
          disabled={chrome.pin.blocked !== null}
          title={
            chrome.pin.blocked ??
            "Freeze this chart's curves as pins: dashed, never re-solved, to compare what you change next against"
          }
          // Not also a click on the grid cell under it (as duplicate).
          onClick={(e) => {
            e.stopPropagation();
            chrome.pin?.onPin();
          }}
        >
          pin
        </button>
      )}
      {chrome.keep && (
        <>
          <button
            type="button"
            className="zparam-reset chart-copy-analysis"
            aria-label="Copy this chart as an analysis"
            disabled={chrome.keep.copyBlocked !== null}
            title={
              chrome.keep.copyBlocked ??
              "Copy as analysis: this chart as Python, to paste into the design's build_analyses()"
            }
            onClick={(e) => {
              e.stopPropagation();
              chrome.keep?.onCopy();
            }}
          >
            copy
          </button>
          <button
            type="button"
            className="zparam-reset chart-keep-study"
            aria-label="Keep this chart as a study"
            disabled={chrome.keep.keepBlocked !== null}
            title={
              chrome.keep.keepBlocked ??
              "Keep as study: this chart as a study function, copied or saved to your studies folder"
            }
            onClick={(e) => {
              e.stopPropagation();
              chrome.keep?.onKeep();
            }}
          >
            keep
          </button>
        </>
      )}
      {chrome.onCopyLink && <CopyLinkButton onCopy={chrome.onCopyLink} omits={chrome.linkOmits ?? null} />}
      {chrome.onDuplicate && (
        <button
          type="button"
          className="zparam-reset chart-duplicate"
          aria-label="Duplicate this chart"
          title="Another chart like this one, with its own analysis, switch, range and views (up to four charts)"
          // Not also a click on the grid cell under it, which would focus
          // this chart instead of the new one.
          onClick={(e) => {
            e.stopPropagation();
            chrome.onDuplicate?.();
          }}
        >
          ⧉
        </button>
      )}
      {chrome.onClose && (
        <button
          type="button"
          className="zparam-reset chart-close"
          aria-label="Close this chart"
          title="Close this chart"
          // Not also a click on the grid cell under it, which would focus
          // the chart just closed.
          onClick={(e) => {
            e.stopPropagation();
            chrome.onClose?.();
          }}
        >
          ×
        </button>
      )}
    </>
  );
}

/** The chart's "link" button (AK#1838): copies the link and says so, with
 *  its length; a link it would not write (AK#2045: a part over what a link
 *  carries) says why instead, and nothing is copied. */
function CopyLinkButton({
  onCopy,
  omits,
}: {
  onCopy: () => Promise<string | void> | undefined;
  omits: string | null;
}) {
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!said) return;
    const t = window.setTimeout(() => setSaid(null), said.ok && !omits ? 2500 : 8000);
    return () => window.clearTimeout(t);
  }, [said, omits]);
  return (
    <>
      <button
        type="button"
        className="zparam-reset chart-copy-link"
        aria-label="Copy a link to this chart"
        title={said && !said.ok ? said.text : COPY_LINK_TITLE}
        disabled={busy}
        onClick={(e) => {
          e.stopPropagation();
          const p = onCopy();
          if (!p) return;
          setBusy(true);
          void p.then(
            (href) => {
              setBusy(false);
              const copied = typeof href === "string" ? `link copied (${href.length} characters)` : "link copied";
              setSaid({ ok: true, text: omits ? `${copied}. ${omits}` : copied });
            },
            (err: unknown) => {
              setBusy(false);
              setSaid({ ok: false, text: `No link copied: ${err instanceof Error ? err.message : String(err)}` });
            },
          );
        }}
      >
        {busy ? "…" : said ? (said.ok ? "copied" : "not copied") : "link"}
      </button>
      {said ? (
        <span className="chart-copy-link-why" role={said.ok ? "status" : "alert"} aria-label="Copy link">
          {said.text}
        </span>
      ) : (
        omits && (
          <span className="chart-copy-link-omits" role="status" aria-label="What this link leaves out" title={omits}>
            not all in link
          </span>
        )
      )}
    </>
  );
}

/** A sweep chart's Clear: stop a run and drop its points, or empty a chart
 *  whose curve is no longer wanted. Nothing re-runs by itself afterwards;
 *  Run (or a changed input, with the dwell switch on) draws it again. */
export function ClearButton({
  run,
}: {
  run: { canClear?: boolean; onClear?: () => void };
}) {
  if (!run.onClear || !run.canClear) return null;
  return (
    <button
      type="button"
      className="zparam-clear"
      title="Clear: stop the sweep and drop its points"
      onClick={run.onClear}
    >
      clear
    </button>
  );
}

/** The per-chart dwell switch: today's freq-sweep checkbox, moved onto the
 *  chart and applied to whatever it shows. */
export function DwellSwitch({ dwell, onDwell }: Pick<ChartChrome, "dwell" | "onDwell">) {
  return (
    <label
      className="zparam-log chart-dwell"
      title="Re-run this chart's analysis once the knobs have stopped moving (500 ms). Off, a change marks the curve stale and Run re-runs it. The live point follows every change either way."
    >
      <input type="checkbox" checked={dwell} onChange={(e) => onDwell(e.target.checked)} />
      auto re-run
    </label>
  );
}

const VIEW_LABEL: Record<string, string> = {
  Rx: "R / X",
  Swr: "SWR",
  S11: "S11 (dB)",
  Smith: "Smith",
  Table: "Table",
  // A knob analysis's MetricPlot (AK#1828).
  Metric: "Metric",
  Knobs: "Knobs",
  // I(s) along each wire per rung of the density ladder (AK#2467).
  Currents: "Currents",
};

/** The chart's view, and on the Smith chart its measured overlay: what the
 *  standalone Smith / VSWR / S11 views were, as a choice on the chart
 *  (AK#1757 step 5 unit 3). */
export type ChartViewPickProps = {
  /** The views the chart's kind can draw: R / X, Smith or Table for a knob sweep,
   *  SWR, S11, Smith, R / X or Table for a frequency sweep. */
  views: readonly ChartView[];
  view: ChartView;
  onView: (v: ChartView) => void;
  /** The measured .s1p overlay (issue #595), on the Smith view only (null
   *  elsewhere): the file control the Smith view's overlay carried. */
  measured: {
    data: MeasuredData | null;
    onLoad: (f: File) => void;
    onClear: () => void;
  } | null;
  /** A pattern's views (AK#1757 step 7), which name their own: the view
   *  id `pattern:<k>` is the k-th of these. */
  patternViews?: readonly PatternViewSpec[];
  /** The Metric view's metrics (AK#1828, AK#2327): the view is named by the
   *  one it draws, and with several each is an entry of its own, the view
   *  id staying "Metric". */
  metricPick?: {
    labels: readonly string[];
    picked: number;
    onPick: (index: number) => void;
  } | null;
};

// A metric's entry in the view select: "Metric" and its index.
const METRIC_OPTION = "Metric\u0001";

export function ChartViewPick({ views, view, onView, measured, patternViews, metricPick }: ChartViewPickProps) {
  const label = (v: ChartView): string => {
    if (v.startsWith("pattern:")) {
      const spec = patternViews?.[Number(v.slice("pattern:".length))];
      if (!spec) return v;
      // Beside the knob sweep's own Table (a knob's family, AK#1935), the
      // pattern's is named as one.
      const words = patternViewLabel(spec);
      return words === "Table" && views.includes("Table") ? "Pattern table" : words;
    }
    if (v === "Metric" && metricPick && metricPick.labels.length > 0) {
      return metricPick.labels[metricPick.picked] ?? metricPick.labels[0];
    }
    return VIEW_LABEL[v] ?? v;
  };
  // The Metric view as one entry per metric when the analysis declares
  // several (AK#2327): picking one is the Metric view drawing it.
  const several = !!metricPick && metricPick.labels.length > 1;
  const value = several && view === "Metric" ? `${METRIC_OPTION}${metricPick!.picked}` : view;
  const pick = (raw: string) => {
    if (several && raw.startsWith(METRIC_OPTION)) {
      metricPick!.onPick(Number(raw.slice(METRIC_OPTION.length)));
      if (view !== "Metric") onView("Metric");
      return;
    }
    onView(raw as ChartView);
  };
  return (
    <>
      {(views.length > 1 || (metricPick?.labels.length ?? 0) > 1) && (
        <label>
          <span>view</span>
          <select aria-label="Chart view" value={value} onChange={(e) => pick(e.target.value)}>
            {views.flatMap((v) =>
              v === "Metric" && several
                ? metricPick!.labels.map((l, k) => (
                    <option key={`${METRIC_OPTION}${k}`} value={`${METRIC_OPTION}${k}`}>
                      {l}
                    </option>
                  ))
                : [
                    <option key={v} value={v}>
                      {label(v)}
                    </option>,
                  ],
            )}
          </select>
        </label>
      )}
      {measured && (
        <label
          className="overlay-file chart-measured"
          title="Overlay a measured VNA sweep (one-port Touchstone .s1p, e.g. from a NanoVNA) against the modeled locus"
        >
          <input
            type="file"
            accept=".s1p,.S1P"
            onChange={(e) => {
              const f = e.target.files?.[0];
              // Reset the input so re-picking the same file (after a
              // re-measure) fires onChange again.
              e.target.value = "";
              if (f) measured.onLoad(f);
            }}
          />
          {measured.data ? `measured: ${measured.data.label}` : "measured .s1p…"}
        </label>
      )}
      {measured?.data && (
        <button
          type="button"
          className="overlay-clear"
          title="Remove the measured overlay"
          onClick={measured.onClear}
        >
          clear
        </button>
      )}
    </>
  );
}

/** A family's cut angle (AK#1950): the bearing of the Elevation cut on
 *  screen, or the elevation of the Azimuth cut. */
export type CutAngleProps = {
  /** The view on screen; nothing is drawn for the table, which has no cut. */
  view: PatternViewSpec;
  /** A whole degree `cutAngleProblem` passed: a bearing as typed (the
   *  session wraps it onto 0–359), an elevation 1–89. */
  onCut: (deg: number) => void;
  /** "at peak": the cut through the live design's 3-D maximum (its bearing
   *  for an elevation cut, its take-off angle for an azimuth cut).
   *  `blocked` is why it cannot now, or null. Omitted: no button. */
  peak?: { onPeak: () => void; blocked: string | null } | null;
};

/** The family's cut angle box, beside the view menu (AK#1950). Dan AC6LA
 *  (QRZ 1005128 #61): the two fixed cuts (0° az, 10° el) cannot follow a
 *  design whose peak is elsewhere, so the angle is the viewer's. */
export function CutAngle({ view, onCut, peak = null }: CutAngleProps) {
  const deg = cutAngle(view);
  if (deg === null) return null;
  const elevation = view.view === "Elevation";
  return (
    <span className="zparam-group chart-cut" role="group" aria-label="Cut angle">
      <label
        title={
          elevation
            ? "The elevation cut's bearing, whole degrees from +x (0–359; 360 wraps to 0). The view menu and the chart follow it, re-cut from the same solves."
            : "The azimuth cut's elevation above the horizon, whole degrees 1–89. The view menu and the chart follow it, re-cut from the same solves."
        }
      >
        <span>at</span>
        <CommitNumber
          label={elevation ? "cut azimuth" : "cut elevation"}
          value={deg}
          problem={(v) => cutAngleProblem(view, v)}
          onCommit={onCut}
        />
        <span>° {elevation ? "az" : "el"}</span>
      </label>
      {peak && (
        <button
          type="button"
          className="zparam-reset chart-cut-peak"
          disabled={peak.blocked !== null}
          title={
            peak.blocked ??
            (elevation
              ? "Cut through the live design's peak gain: its bearing, from the design as the knobs now set it"
              : "Cut through the live design's peak gain: its take-off angle, from the design as the knobs now set it")
          }
          onClick={peak.onPeak}
        >
          at peak
        </button>
      )}
    </span>
  );
}

/** The header of a chart showing a pattern (AK#1757 step 7): the picker,
 *  the view (a cut or the table), Run / Stop and the chart's chrome. A
 *  pattern has no range: each cell is one solve at its own frequency. A
 *  knob's family of patterns (AK#1935, `family`) adds its knob and values,
 *  which are its range. */
export function PatternChartControls({
  analyses,
  viewPick,
  run,
  chrome,
  family = null,
  cut = null,
}: {
  analyses: AnalysisPickerProps;
  viewPick: ChartViewPickProps;
  run: {
    running: boolean;
    /** Cells solved so far, and how many there are. */
    solved: number;
    total: number;
    stale: boolean;
    /** Why Run cannot (the curve cap), or null / absent: it can. */
    blocked?: string | null;
    onStop: () => void;
    onRun: () => void;
  };
  chrome: ChartChrome;
  family?: FamilyRangeProps | null;
  /** A family's cut angle (AK#1950); null on a picked analysis, whose
   *  views are its own. */
  cut?: CutAngleProps | null;
}) {
  const [folded, setFolded] = useHeaderFold();
  // Folded, the header keeps Run / Stop (with its count) beside the toggle.
  const runGroup = (
    <span className="zparam-group">
      {run.running ? (
        <button
          type="button"
          className="zparam-run is-running"
          title="Stop: keep the patterns solved so far"
          onClick={run.onStop}
        >
          {run.solved}/{run.total} · stop
        </button>
      ) : (
        <button
          type="button"
          className={run.stale ? "zparam-run is-stale" : "zparam-run"}
          disabled={!!run.blocked}
          title={
            run.blocked ??
            (run.stale
              ? "The design changed since these patterns were solved: solve them again"
              : "Solve this chart's patterns again")
          }
          onClick={run.onRun}
        >
          {run.stale ? "run · re-run?" : "run"}
        </button>
      )}
      <DwellSwitch dwell={chrome.dwell} onDwell={chrome.onDwell} />
    </span>
  );
  return (
    <div
      className="zparam-overlay"
      role="group"
      aria-label="Analysis chart"
      {...chartDataAttrs("pattern", chrome.dwell, analyses.current)}
    >
      <div className="zparam-controls" role="group" aria-label="Pattern">
        <FoldToggle folded={folded} onFolded={setFolded} summary={analyses.current ?? "pattern"} />
        {folded ? (
          runGroup
        ) : (
          <>
            <AnalysisSelect {...analyses} />
            <ChartViewPick {...viewPick} />
            {cut && <CutAngle {...cut} />}
            {family && <FamilyRange {...family} />}
            {runGroup}
            <ChartChromeControls {...chrome} />
            <AnalysisDetails
              entries={analyses.entries}
              notes={chartNotes(analyses.entries, analyses.current)}
              blocked={analyses.blocked}
            />
          </>
        )}
      </div>
    </div>
  );
}

/** The header of a chart showing a frequency sweep: the picker, the view,
 *  the range, Run / Stop, the dwell switch, and back to the analysis's own
 *  range. */
export function FrequencyChartControls({
  analyses,
  viewPick,
  range,
  onRange,
  onResetRange,
  rangeIsOwn,
  points,
  run,
  chrome,
}: {
  analyses: AnalysisPickerProps;
  viewPick: ChartViewPickProps;
  range: SweepRange;
  onRange: (lo: number, hi: number) => void;
  onResetRange: () => void;
  /** The range is the analysis's own (the reset has nothing to do). */
  rangeIsOwn: boolean;
  /** The grid's point count, which the box edits (AC6LA, QRZ #222). With
   *  refinement on it is the base grid, and refinement adds points where the
   *  curve bends. */
  points: { value: number; refine: boolean; onCommit: (n: number) => void };
  run: {
    running: boolean;
    received: number;
    stale: boolean;
    /** Points drawn or a run under way: Clear is offered. */
    canClear?: boolean;
    /** Stop whatever runs and drop the curve. */
    onClear?: () => void;
    onStop: () => void;
    onRun: () => void;
  };
  chrome: ChartChrome;
}) {
  const span = range.hi - range.lo || range.hi || 1;
  const step = 10 ** Math.floor(Math.log10(span / 10));
  const positive = (v: number) => (v > 0 ? null : "> 0");
  const [folded, setFolded] = useHeaderFold();
  // Folded, the header keeps Run / Stop (with its count) beside the toggle.
  const runGroup = (
    <span className="zparam-group">
      {run.running ? (
        <button
          type="button"
          className="zparam-run is-running"
          title="Stop the sweep: keep the points so far"
          onClick={run.onStop}
        >
          {run.received} · stop
        </button>
      ) : (
        <button
          type="button"
          className={run.stale ? "zparam-run is-stale" : "zparam-run"}
          title={
            run.stale
              ? "The design changed since this sweep ran: run it again"
              : "Run this chart's analysis again"
          }
          onClick={run.onRun}
        >
          {run.stale ? "run · re-run?" : "run"}
        </button>
      )}
      <ClearButton run={run} />
      <DwellSwitch dwell={chrome.dwell} onDwell={chrome.onDwell} />
    </span>
  );
  return (
    <div
      className="zparam-overlay"
      role="group"
      aria-label="Analysis chart"
      {...chartDataAttrs("frequency", chrome.dwell, analyses.current)}
    >
      <div className="zparam-controls" role="group" aria-label="Frequency sweep">
        <FoldToggle folded={folded} onFolded={setFolded} summary={`${range.lo}–${range.hi} MHz`} />
        {folded ? (
          runGroup
        ) : (
          <>
            <AnalysisSelect {...analyses} />
            <ChartViewPick {...viewPick} />
            <label>
              <span>from</span>
              <CommitNumber
                label="from MHz"
                value={range.lo}
                step={step}
                problem={positive}
                onCommit={(v) => onRange(v, range.hi)}
              />
            </label>
            <label>
              <span>to</span>
              <CommitNumber
                label="to MHz"
                value={range.hi}
                step={step}
                problem={positive}
                onCommit={(v) => onRange(range.lo, v)}
              />
              <span>MHz</span>
            </label>
            {!(range.exact && range.freqs) && (
              <label
                className="chart-freq-points"
                title={
                  points.refine
                    ? "Points in the base grid; refinement adds more where the curve bends"
                    : "Points in the sweep"
                }
              >
                <span>points</span>
                <CommitNumber
                  label="points"
                  value={points.value}
                  problem={(v) =>
                    Number.isInteger(v) && v >= 2 && v <= MAX_SWEEP_POINTS ? null : `2–${MAX_SWEEP_POINTS}`
                  }
                  onCommit={points.onCommit}
                />
              </label>
            )}
            {range.exact && range.freqs && (
              // An analysis's explicit frequency list (step 5 unit 5): the
              // sweep is these values, not a range; an edit of from / to makes
              // it one, and ↺ brings the list back.
              <span
                className="chart-freq-list"
                data-values={range.freqs.join(",")}
                title={`Swept at exactly ${range.freqs.join(", ")} MHz. An edit of from / to makes it a range; ↺ brings the list back.`}
              >
                {range.freqs.length} value{range.freqs.length === 1 ? "" : "s"}
              </span>
            )}
            {runGroup}
            <ChartChromeControls {...chrome} />
            <button
              type="button"
              className="zparam-reset"
              disabled={rangeIsOwn}
              title="Back to the analysis's own range"
              onClick={onResetRange}
            >
              ↺
            </button>
            <AnalysisDetails
              entries={analyses.entries}
              notes={chartNotes(analyses.entries, analyses.current)}
              blocked={analyses.blocked}
            />
          </>
        )}
      </div>
    </div>
  );
}
