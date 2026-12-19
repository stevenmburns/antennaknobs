import {
  DENSITY,
  DENSITY_PRESET_WORDS,
  densityPresetSpec,
  isDensity,
  MAX_POINTS,
  MIN_POINTS,
  type ParamSweepSpec,
  pointsProblem,
} from "../../lib/paramSweep";
import { CommitNumber } from "./CommitNumber";
import {
  AnalysisDetails,
  type AnalysisPickerProps,
  AnalysisSelect,
  chartNotes,
} from "./AnalysisPicker";
import { chartDataAttrs, familyStep, stepEdit } from "../../lib/analysisChart";
import { STEP_TITLE } from "./FamilyRange";
import {
  type ChartChrome,
  ChartViewPick,
  type ChartViewPickProps,
  ChartChromeControls,
  ClearButton,
  DwellSwitch,
} from "./AnalysisChartControls";
import type { SchemaParamSpec } from "../../lib/params";
import { FoldToggle, useHeaderFold } from "./ControlsFold";

// The Z-vs-parameter view's header (docs/design/z-vs-param-view.md): which
// parameter, over what range, how many points, lin or log spacing. Every
// edit is a new spec, and a new spec is a new sweep (after the usual dwell).
// One row, so it clears the chart below it; the ladder as solved is the
// points field's tooltip, and the sweep's advisory sits bottom-left with
// the other sweep advisories (SweepAdvisoryOverlay).
export function ZParamControls({
  spec,
  knobs,
  densityLabel,
  onSpec,
  onParam,
  onReset,
  isDefault,
  resetTitle,
  values,
  run,
  costHint = null,
  analyses = null,
  viewPick = null,
  chrome = null,
  convergedN = null,
}: {
  spec: ParamSweepSpec;
  /** The design's sweepable knobs (lib/paramSweep sweepableKnobs). */
  knobs: readonly SchemaParamSpec[];
  densityLabel: string;
  onSpec: (next: ParamSweepSpec) => void;
  /** Pick a parameter: its default range, points and spacing. */
  onParam: (param: string) => void;
  onReset: () => void;
  /** The spec is what ↺ goes back to (the reset button has nothing to do). */
  isDefault: boolean;
  /** The reset button's tooltip, when it goes back to something other than
   *  the parameter's default range (a picked analysis's own). */
  resetTitle?: string | undefined;
  /** The values the spec sweeps, for the tooltip. */
  values: readonly number[];
  /** The sweep in hand: its progress, and the Stop / Run it offers. */
  run: {
    running: boolean;
    received: number;
    partial: boolean;
    /** Drawn for inputs that have since changed (a knob sweep, which does
     *  not re-run by itself): the button asks "re-run?". */
    stale: boolean;
    done: boolean;
    onStop: () => void;
    onRun: () => void;
    /** Points drawn or a run under way: Clear is offered. */
    canClear?: boolean;
    /** Stop whatever runs and drop the points. */
    onClear?: () => void;
  };
  /** A word on cost when the request is large, or null. */
  costHint?: string | null;
  /** The design's analyses (AK#1757): the picker, and under the row the
   *  picked one's note and every one as Python. Null or empty: no picker. */
  analyses?: AnalysisPickerProps | null;
  /** The analysis chart's view (R / X or Smith) and, on Smith, its measured
   *  overlay (AK#1757 step 5 unit 3). Null: no view choice. */
  viewPick?: ChartViewPickProps | null;
  /** The analysis chart's dwell switch (AK#1757 step 5): given, the header
   *  is an analysis chart's and carries it. */
  chrome?: ChartChrome | null;
  /** The slot's converged N (the engine's own served density): the density
   *  preset's ×1 (AK#1917). Null: no preset offered. */
  convergedN?: number | null;
}) {
  // An edit is the header's own ladder again: an analysis's explicit values
  // (ParamSweepSpec.values) do not survive it.
  const set = (patch: Partial<Omit<ParamSweepSpec, "values">>) => {
    const next: ParamSweepSpec = { ...spec, ...patch };
    delete next.values;
    onSpec(next);
  };
  // The arrow keys step the range by a hundredth of its span, at a round
  // magnitude (0.01 on 0.8…1.25, 1 on 8…68, 10 on 10…500).
  const span = Math.abs(spec.hi - spec.lo) || Math.abs(spec.hi) || 1;
  const rangeStep = 10 ** Math.floor(Math.log10(span / 10));
  const step = familyStep(spec);
  const [folded, setFolded] = useHeaderFold();
  const paramLabel =
    spec.param === DENSITY
      ? densityLabel
      : (knobs.find((k) => k.name === spec.param)?.label ?? spec.param);
  const density = isDensity(spec.param);
  // A refined sweep solves its ladder and then whatever refinement adds: the
  // count it will reach is not known up front (AK#1917).
  const refining = !!spec.refine && !density;
  const planned = `${values.length}${refining ? "+" : ""}`;
  const preset = density && convergedN !== null ? densityPresetSpec(convergedN) : null;
  const summary = `${paramLabel} ${spec.lo}–${spec.hi}${spec.log ? " log" : ""}${refining ? " refined" : ""} · ${values.length} pts`;
  // Stop while it runs (the count is the progress); Run when it was stopped,
  // refused, or has not started — a stopped sweep does not restart by itself.
  // Folded, the header keeps this group, so progress and Run stay in reach.
  const runGroup = (
    <span className="zparam-group">
      {run.running ? (
        <button
          type="button"
          className="zparam-run is-running"
          title="Stop the sweep: keep the points so far, solve no more"
          onClick={run.onStop}
        >
          {run.received}/{planned} · stop
        </button>
      ) : run.stale ? (
        <button
          type="button"
          className="zparam-run is-stale"
          title="The design changed since this sweep ran; a knob sweep re-runs only when asked"
          onClick={run.onRun}
        >
          run · re-run?
        </button>
      ) : run.done ? (
        // Finished: the count, and Run again (an analysis chart's Run
        // always re-runs, AK#1757).
        <button
          type="button"
          className="zparam-run zparam-run-done"
          title="The sweep has finished: run it again"
          onClick={run.onRun}
        >
          {run.received}/{planned} · run
        </button>
      ) : (
        <button
          type="button"
          className="zparam-run"
          title={run.partial ? "Run the whole sweep again" : "Run the sweep"}
          onClick={run.onRun}
        >
          {run.partial ? `${run.received}/${values.length} · run` : "run"}
        </button>
      )}
      <ClearButton run={run} />
      {chrome && <DwellSwitch dwell={chrome.dwell} onDwell={chrome.onDwell} />}
    </span>
  );
  return (
    <div
      className="zparam-overlay"
      {...(chrome
        ? {
            role: "group",
            "aria-label": "Analysis chart",
            ...chartDataAttrs("knob", chrome.dwell, analyses?.current ?? null),
          }
        : {})}
    >
      <div className="zparam-controls" role="group" aria-label="Parameter sweep">
        <FoldToggle folded={folded} onFolded={setFolded} summary={summary} />
        {folded ? (
          runGroup
        ) : (
          <>
            {analyses && (analyses.entries.length > 0 || !!analyses.onSweepKnob) && (
              <AnalysisSelect {...analyses} />
            )}
            {viewPick && <ChartViewPick {...viewPick} />}
            <label>
              <span>sweep</span>
              <select
                aria-label="Parameter"
                value={spec.param}
                onChange={(e) => onParam(e.target.value)}
              >
                <option value={DENSITY}>{densityLabel}</option>
                {knobs.map((k) => (
                  <option key={k.name} value={k.name}>
                    {k.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>from</span>
              <CommitNumber label="from" value={spec.lo} step={rangeStep} onCommit={(v) => set({ lo: v })} />
            </label>
            <label>
              <span>to</span>
              <CommitNumber label="to" value={spec.hi} step={rangeStep} onCommit={(v) => set({ hi: v })} />
            </label>
            {/* The step is the range's other spelling (from, to, points): an
                edit sets the points and moves `to` onto the last value it
                reaches. A direct child of the wrapping row, not of the nowrap
                group below, so it adds a wrap point rather than header width. */}
            {step !== null && (
              <label className="chart-family-step" title={STEP_TITLE}>
                <span>step</span>
                <CommitNumber
                  label="step"
                  value={step}
                  step={rangeStep}
                  problem={(v) => stepEdit(spec, v, MAX_POINTS).problem}
                  onCommit={(v) => {
                    const r = stepEdit(spec, v, MAX_POINTS);
                    if (r.spec) onSpec(r.spec);
                  }}
                />
              </label>
            )}
            <span className="zparam-group">
              <label
                className="zparam-points"
                // The ladder itself, as solved: a rounded integer ladder can hold
                // fewer points than asked for.
                title={`${values.length} points (${MIN_POINTS}–${MAX_POINTS}): ${values.join(", ")}`}
              >
                <span>points</span>
                <CommitNumber
                  label="points"
                  value={spec.points}
                  problem={pointsProblem}
                  onCommit={(v) => set({ points: v })}
                />
                {/* A rounded integer ladder (density, an int knob) drops repeats,
                    so a big count over a narrow range solves fewer: say so. */}
                {values.length !== spec.points && (
                  <span className="zparam-actual">
                    → {values.length} {isDensity(spec.param) ? "rungs" : "points"}
                  </span>
                )}
              </label>
              <label
                className="zparam-log"
                title="Space the points by a fixed ratio (SimNEC's logStep) instead of a fixed step. An integer parameter is rounded to whole values."
              >
                <input
                  type="checkbox"
                  checked={spec.log}
                  onChange={(e) => set({ log: e.target.checked })}
                />
                log spacing
              </label>
              {density ? (
                preset && (
                  // The density preset (AK#1917): a quick convergence look
                  // around the mesh the engine already trusts.
                  <button
                    type="button"
                    className="zparam-preset"
                    aria-label="Density preset"
                    title={`Sweep ${DENSITY_PRESET_WORDS} of this engine's converged N = ${convergedN}: ${preset.values!.join(", ")}`}
                    onClick={() => onSpec(preset)}
                  >
                    ×¼…×4 N
                  </button>
                )
              ) : (
                <label
                  className="zparam-refine"
                  title="After the points, add more where R or X bends sharply (a corner over 1% of the chart), up to 40 more, within the sweep's time budget"
                >
                  <input
                    type="checkbox"
                    checked={!!spec.refine}
                    // Not a ladder edit: an analysis's explicit values stay.
                    onChange={(e) => onSpec({ ...spec, refine: e.target.checked })}
                  />
                  refine
                </label>
              )}
            </span>
            {runGroup}
            {chrome && <ChartChromeControls {...chrome} />}
            <button
              type="button"
              className="zparam-reset"
              disabled={isDefault}
              title={resetTitle ?? "Back to this parameter's default range"}
              onClick={onReset}
            >
              ↺
            </button>
            {/* The cost hint is a chart note like an analysis's: behind the
                row's ⓘ, opened on demand, never in the flow that sizes the
                plot (AnalysisDetails). */}
            <AnalysisDetails
              entries={analyses?.entries ?? []}
              notes={chartNotes(analyses?.entries ?? [], analyses?.current ?? null, [costHint, analyses?.metricNote])}
              blocked={analyses?.blocked ?? (() => null)}
            />
          </>
        )}
      </div>
    </div>
  );
}
