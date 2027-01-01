// The analysis chart's Currents view (AK#2467 part 2): the density ladder
// read in current across the chart's engine-slot × ground-slot cells. The
// offer is parsed with its view, the chart asks /param_sweep for currents per
// cell and keeps each rung's, the curves reach the Current along wire panels
// one per (cell, rung), and the summary reads the CLI's numbers: the
// fixture's rungs are what /param_sweep streamed for the invvee on bs2, and
// its `cli` block is `antennaknobs analyze --analysis "current convergence"`
// on the same design, cell and ladder (scripts/gen_current_convergence_
// fixture.py; tests/test_current_convergence_2467.py holds both to today).
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { type KnobWorkbench, parseAnalyses } from "../lib/analyses";
import {
  type AnalysisChartState,
  chartCurrents,
  chartRunInputs,
  chartView,
  chartViews,
  initialChart as newChart,
  pickKnob,
  setChartView,
} from "../lib/analysisChart";
import { DENSITY, type ParamSweepSpec } from "../lib/paramSweep";
import { DEFAULT_AXES } from "../lib/sweepAxis";
import { paramSweepSignature } from "../components/session/useAnalysisRunners";
import { useParamSweep } from "../components/session/useParamSweep";
import type { CurrentAlongPayload } from "../lib/currentAlong";
import {
  cellErrors,
  cellRefusal,
  type LadderCell,
  ladderCurves,
  ladderReference,
  order,
} from "../lib/currentLadder";
import { CurrentAlongChart } from "../components/charts/CurrentAlongChart";
import FIXTURE from "./fixtures/currentConvergenceInvvee.json";

type Fixture = {
  ladder: number[];
  rungs: { value: number; n_seg: number; current_along: CurrentAlongPayload }[];
  cli: { cell: string; rows: { N: number; N_ach: number; rel_L2: number }[]; slope: number };
};
const FX = FIXTURE as unknown as Fixture;

const PREFS = { axes: DEFAULT_AXES, threshold: 2 };
const initialChart = (): AnalysisChartState => newChart({ view: "Smith", ...PREFS });
const LADDER: ParamSweepSpec = { param: DENSITY, lo: 8, hi: 68, points: 7, log: true };
const env = {
  resident: true,
  dwellDefaults: { frequency: true, knob: false },
  designRange: { lo: 28, hi: 29.7, spacing: "lin" as const, step: 0.1 },
  values: FX.ladder,
  label: "N",
};

const CURRENT_CONVERGENCE = {
  runs: true,
  kind: "knob",
  param: DENSITY,
  values: FX.ladder,
  log: true,
  views: ["Currents"],
  metric: null,
  hold: null,
  note: null,
};

afterEach(() => vi.unstubAllGlobals());

describe("the offer and the pick", () => {
  it("parses the served Currents view of the density ladder", () => {
    const [a] = parseAnalyses({ analyses: [{ name: "current convergence", workbench: CURRENT_CONVERGENCE }] });
    expect((a.workbench as KnobWorkbench).views).toEqual(["Currents"]);
  });

  it("opens on Currents and asks every cell's ladder for its currents", () => {
    const c = pickKnob(initialChart(), "current convergence", LADDER, ["Currents"]);
    expect(chartCurrents(c)).toBe(true);
    expect(chartView(c)).toBe("Currents");
    expect(chartViews(c)).toContain("Currents");
    const req = chartRunInputs(c, env).param.req;
    expect(req.currents).toBe(true);
    expect(req.values).toEqual(FX.ladder);
    // R / X of the same ladder needs no second sweep: the currents ride on.
    expect(chartRunInputs(setChartView(c, "Rx"), env).param.req.currents).toBe(true);
  });

  it("offers no Currents off the ladder, and leaves it with the pick", () => {
    const knob: ParamSweepSpec = { param: "base", lo: 6.5, hi: 7.5, points: 5, log: false };
    const off = pickKnob(initialChart(), "x", knob, ["Rx", "Currents"]);
    expect(chartViews(off)).not.toContain("Currents");
    expect(chartRunInputs(off, env).param.req.currents).toBeUndefined();
    const on = pickKnob(initialChart(), "current convergence", LADDER, ["Currents"]);
    const next = pickKnob(on, "convergence", LADDER, ["Rx", "Table", "Smith"]);
    expect(chartView(next)).toBe("Rx");
    expect(chartRunInputs(next, env).param.req.currents).toBeUndefined();
  });

  it("makes the currents part of the sweep's signature, and nothing else moves", () => {
    const req = { geometry: "dipoles.invvee" } as never;
    const plain = paramSweepSignature(req, { param: DENSITY, values: [8, 12] });
    expect(paramSweepSignature(req, { param: DENSITY, values: [8, 12], currents: true })).not.toBe(plain);
    expect(paramSweepSignature(req, { param: DENSITY, values: [8, 12], currents: false })).toBe(plain);
  });
});

describe("the runner", () => {
  it("sends currents: true and keeps each rung's current_along, aligned with the rungs", async () => {
    const refused: CurrentAlongPayload = { refused: "no basis" };
    const lines = [
      { param: DENSITY, value: 8, n_seg: 17, z_re: 50, z_im: 1, current_along: FX.rungs[0].current_along },
      { param: DENSITY, value: 12, n_seg: 23, z_re: 50, z_im: 2, current_along: refused },
      { param: DENSITY, value: 17, n_seg: 33, z_re: 50, z_im: 3 },
      { done: true },
    ];
    const text = lines.map((l) => JSON.stringify(l)).join("\n") + "\n";
    const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(
      async () => new Response(text, { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => {
      const seqRef = useRef(1);
      const approvedComboRef = useRef(false);
      return useParamSweep({
        req: { param: DENSITY, values: [8, 12, 17], label: "N", currents: true },
        sig: "s",
        wanted: true,
        autoSim: true,
        active: true,
        comboApproved: false,
        recommendedBackend: null,
        buildRequest: () => ({ geometry: "dipoles.invvee" }) as never,
        solveWithheld: () => false,
        seqRef,
        approvedComboRef,
      });
    });
    result.current.runNow();
    await waitFor(() => expect(result.current.data?.values).toEqual([8, 12, 17]));
    const body = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(body.currents).toBe(true);
    const along = result.current.data!.current_along!;
    expect(along).toHaveLength(3);
    // As the wire carried it (a -0 in the fixture reads back as 0).
    expect(JSON.stringify(along[0])).toBe(JSON.stringify(FX.rungs[0].current_along));
    expect(along[1]).toEqual(refused);
    expect("refused" in along[2]).toBe(true);
  });
});

const bs2Cell = (key = "A|X", label = "A"): LadderCell => ({
  key,
  label,
  colorIndex: 0,
  refused: null,
  rungs: FX.rungs.map((r) => ({ value: r.value, payload: r.current_along })),
});

describe("the CLI's numbers", () => {
  it("reads every rung's rel L2 and the order as analyze does, on the same cell and ladder", () => {
    const cell = bs2Cell();
    const curves = ladderCurves([cell]);
    const ref = ladderReference(curves)!;
    expect(ref.curve.segments).toBe(FX.cli.rows[FX.cli.rows.length - 1].N_ach);
    const errs = cellErrors(curves, cell, ref, "source");
    expect(errs.map((e) => e.n)).toEqual(FX.cli.rows.map((r) => r.N_ach));
    errs.forEach((e, i) => {
      const want = FX.cli.rows[i].rel_L2;
      // The payload's six significant digits against the CLI's doubles: an
      // absolute error near 1e-7 whatever the rung's (test_current_convergence_2467.py).
      expect(Math.abs(e.e! - want)).toBeLessThanOrEqual(1e-4 * want + 5e-7);
    });
    expect(Math.abs(order(errs)! - FX.cli.slope)).toBeLessThan(1e-3);
  });

  it("takes the first bs2 cell's finest rung as the reference, a picked cell's when asked", () => {
    const pulse: LadderCell = {
      ...bs2Cell("B|X", "B"),
      rungs: FX.rungs.slice(0, 3).map((r) => ({ value: r.value, payload: { ...r.current_along, basis: "pulse" } })),
    };
    const curves = ladderCurves([pulse, bs2Cell()]);
    expect(ladderReference(curves)!.cell.key).toBe("A|X");
    expect(ladderReference(curves, "B|X")!.cell.key).toBe("B|X");
    expect(ladderReference(curves, "B|X")!.curve.segments).toBe(FX.rungs[2].n_seg);
  });

  it("refuses a cell whole when a rung is refused, in the server's words", () => {
    const cell: LadderCell = {
      ...bs2Cell("C|X", "C"),
      rungs: [{ value: 8, payload: { refused: "PyNEC: no momwire basis" } }],
    };
    expect(cellRefusal(cell)).toBe("PyNEC: no momwire basis");
    expect(ladderCurves([cell])).toEqual([]);
    expect(order([{ n: 17, e: 0.01 }])).toBeNull();
  });
});

describe("the chart", () => {
  const refusedCell: LadderCell = {
    key: "C|X",
    label: "C: PyNEC",
    colorIndex: 1,
    refused: null,
    rungs: [{ value: 8, payload: { refused: "PyNEC: no momwire basis" } }],
  };
  const mount = () =>
    render(
      <CurrentAlongChart
        data={null}
        size={600}
        fill={false}
        ladder={{ cells: [bs2Cell("A|X", "A: B-spline d=2"), refusedCell], running: false }}
      />,
    );

  it("draws one curve per rung, each named in the legend, the refused cell as a row with why", () => {
    mount();
    const amp = document.querySelector('svg[data-panel="amplitude"]')!;
    expect(JSON.parse(amp.getAttribute("data-series")!)).toHaveLength(FX.rungs.length);
    const rows = [...document.querySelectorAll(".chart-legend-row")].map((r) => r.textContent);
    expect(rows).toHaveLength(FX.rungs.length + 1);
    expect(rows[0]).toContain(`A: B-spline d=2 N=8 · ${FX.rungs[0].n_seg} seg · rel L2`);
    expect(rows[FX.rungs.length - 1]).toContain("· reference");
    expect(rows[FX.rungs.length]).toContain("C: PyNEC");
    expect(rows[FX.rungs.length]).toContain("PyNEC: no momwire basis");
    // No kept curves on the ladder: its curves are the ladder's.
    expect(screen.queryByRole("button", { name: "Keep curve" })).toBeNull();
  });

  it("draws the summary, log-log, with the cell's fitted order", () => {
    mount();
    const sum = document.querySelector('svg[data-panel="summary"]')!;
    const series = JSON.parse(sum.getAttribute("data-series")!);
    // The reference's zero is not a point.
    expect(series[0].xs).toEqual(FX.cli.rows.slice(0, -1).map((r) => r.N_ach));
    const slopes = JSON.parse(sum.getAttribute("data-slopes")!);
    expect(Math.abs(slopes["A|X"] - FX.cli.slope)).toBeLessThan(1e-3);
    expect(sum.textContent).toContain(`slope ${FX.cli.slope.toFixed(2)}`);
  });

  it("offers a reference pick with two cells that read, and reads against the pick", () => {
    const pulse: LadderCell = {
      ...bs2Cell("B|X", "B: pulse"),
      colorIndex: 1,
      rungs: FX.rungs.map((r) => ({ value: r.value, payload: { ...r.current_along, basis: "pulse" } })),
    };
    render(
      <CurrentAlongChart
        data={null}
        size={600}
        fill={false}
        ladder={{ cells: [bs2Cell("A|X", "A: B-spline d=2"), pulse], running: false }}
      />,
    );
    const pick = screen.getByRole("combobox", { name: "Reference" });
    expect(document.querySelector(".current-along")!.getAttribute("data-reference")).toContain("A: B-spline d=2");
    fireEvent.change(pick, { target: { value: "B|X" } });
    expect(document.querySelector(".current-along")!.getAttribute("data-reference")).toContain("B: pulse");
  });

  it("is the rail's miniature only when the chart says so", () => {
    const { container } = render(
      <CurrentAlongChart data={null} size={200} fill={false} thumb ladder={{ cells: [bs2Cell()], running: false }} />,
    );
    expect(container.querySelector(".current-along-thumb")).not.toBeNull();
    const stage = render(
      <CurrentAlongChart data={null} size={200} fill={false} ladder={{ cells: [bs2Cell()], running: false }} />,
    );
    expect(stage.container.querySelector(".current-along-ladder")).not.toBeNull();
  });
});
