// Mesh steps on the density ladder (AK#2472, option 3): the rungs where a
// wire's solved segment count changes model (the delta loop's 0.1 m feed
// wire goes 1 → 3 at N = 48, the invvee's gap wire likewise) are labelled
// wherever the ladder's rungs are drawn: the Rx chart (a dashed rule and a
// tick, named in the hover), the Currents view's summary and legend, and
// the Table and its CSV ("mesh step" column, the CLI's wording). The server
// decides the steps (`mesh_steps.mesh_step`); the app only shows them. The
// real case is the fixture's: /param_sweep's stream for the invvee on bs2
// and the CLI's mesh_step column for the same ladder
// (scripts/gen_current_convergence_fixture.py).
import { afterEach, describe, expect, it, vi } from "vitest";
import { render, renderHook, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { chartTable, MESH_STEP_COLUMN, tableCsv } from "../lib/chartTable";
import {
  DENSITY,
  type MeshStep,
  meshStepOf,
  meshStepText,
  type ParamSweepData,
  sortSweepByValue,
} from "../lib/paramSweep";
import type { CurrentAlongPayload } from "../lib/currentAlong";
import { cellSteps, type LadderCell, ladderCurves } from "../lib/currentLadder";
import { useParamSweep } from "../components/session/useParamSweep";
import { ZParamChart } from "../components/charts/ZParamChart";
import { CurrentAlongChart } from "../components/charts/CurrentAlongChart";
import FIXTURE from "./fixtures/currentConvergenceInvvee.json";

HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];

type Fixture = {
  ladder: number[];
  rungs: { value: number; n_seg: number; mesh_step: MeshStep[]; current_along: CurrentAlongPayload }[];
  cli: { rows: { N: number; N_ach: number; rel_L2: number; mesh_step: string }[] };
};
const FX = FIXTURE as unknown as Fixture;
const STEP: MeshStep = { wire: "wire 4", from: 1, to: 3 };

afterEach(() => vi.unstubAllGlobals());

describe("the steps as the CLI words them", () => {
  it("prints `wire: from→to`, several joined by '; ', nothing for none", () => {
    expect(meshStepText([STEP])).toBe("wire 4: 1→3");
    expect(meshStepText([STEP, { wire: "wire 2 'feed'", from: 4, to: 5 }])).toBe("wire 4: 1→3; wire 2 'feed': 4→5");
    expect(meshStepText([])).toBe("");
    expect(meshStepText(null)).toBe("");
  });

  it("reads a record's mesh_step, and a record without one as not read", () => {
    expect(meshStepOf([{ wire: "wire 4", from: 1, to: 3 }])).toEqual([STEP]);
    expect(meshStepOf([])).toEqual([]);
    expect(meshStepOf(undefined)).toBeNull();
    expect(meshStepOf([{ wire: 4 }])).toEqual([]);
  });

  it("the fixture's stream words each rung as the CLI's mesh_step column does", () => {
    expect(FX.rungs.map((r) => meshStepText(r.mesh_step))).toEqual(FX.cli.rows.map((r) => r.mesh_step));
    // The invvee's gap wire steps 1 → 3 at N = 48, and nowhere else.
    expect(FX.cli.rows.filter((r) => r.mesh_step).map((r) => [r.N, r.mesh_step])).toEqual([[48, "wire 3: 1→3"]]);
  });
});

describe("the runner keeps them aligned with the rungs", () => {
  const run = async (lines: object[]) => {
    const text = lines.map((l) => JSON.stringify(l)).join("\n") + "\n";
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(text, { status: 200 })),
    );
    const { result } = renderHook(() => {
      const seqRef = useRef(1);
      const approvedComboRef = useRef(false);
      return useParamSweep({
        req: { param: DENSITY, values: [8, 12, 17, 24], label: "N" },
        sig: "s",
        wanted: true,
        autoSim: true,
        active: true,
        comboApproved: false,
        recommendedBackend: null,
        buildRequest: () => ({ geometry: "loops.delta_loop" }) as never,
        solveWithheld: () => false,
        seqRef,
        approvedComboRef,
      });
    });
    result.current.runNow();
    await waitFor(() => expect(result.current.data?.values.length).toBe(lines.length - 1));
    return result.current.data!;
  };

  it("a rung without one is null, whichever comes first", async () => {
    const d = await run([
      { param: DENSITY, value: 8, n_seg: 36, z_re: 102, z_im: 41 },
      { param: DENSITY, value: 12, n_seg: 52, z_re: 102, z_im: 41, mesh_step: [] },
      { param: DENSITY, value: 17, n_seg: 74, z_re: 102, z_im: 41, mesh_step: [{ wire: "wire 4", from: 1, to: 3 }] },
      { param: DENSITY, value: 24, n_seg: 104, z_re: 102, z_im: 41 },
      { done: true },
    ]);
    expect(d.mesh_step).toEqual([null, [], [STEP], null]);
  });

  it("a sweep whose records carry none has none (a knob sweep's shape)", async () => {
    const d = await run([
      { param: DENSITY, value: 8, n_seg: 36, z_re: 102, z_im: 41 },
      { param: DENSITY, value: 12, n_seg: 52, z_re: 102, z_im: 41 },
      { done: true },
    ]);
    expect(d.mesh_step).toBeUndefined();
  });

  it("sorting by value carries them with their rungs", () => {
    const d: ParamSweepData = {
      param: DENSITY,
      label: "N",
      values: [48, 34],
      z_re: [1, 2],
      z_im: [3, 4],
      z_re_extrap: null,
      z_im_extrap: null,
      mesh_step: [[STEP], []],
    };
    expect(sortSweepByValue(d).mesh_step).toEqual([[], [STEP]]);
  });
});

describe("the Table and its CSV", () => {
  const curve = {
    label: "",
    xs: [34, 48, 68],
    re: [102.463, 102.549, 102.549],
    im: [41.585, 41.496, 41.496],
    nAch: [146, 209, 295],
  };

  it("a density ladder with the server's steps ends each curve's group in a mesh step column", () => {
    const t = chartTable("density", DENSITY, [{ ...curve, meshStep: ["", "wire 4: 1→3", ""] }], 50);
    expect(t.groups[0].columns).toEqual(["N_ach", "R (Ω)", "X (Ω)", "|ΔΓ|", MESH_STEP_COLUMN]);
    expect(t.rows.map((r) => r[r.length - 1])).toEqual(["", "wire 4: 1→3", ""]);
    const csv = tableCsv(t).trimEnd().split("\n");
    expect(csv[0]).toBe("nominal_N,N_ach,R (Ω),X (Ω),|ΔΓ|,mesh step");
    expect(csv[2]).toBe("48,209,102.549,+41.496,0.0000,wire 4: 1→3");
  });

  it("without steps the table is the CLI's five columns, as before", () => {
    const t = chartTable("density", DENSITY, [curve], 50);
    expect(t.groups[0].columns).toEqual(["N_ach", "R (Ω)", "X (Ω)", "|ΔΓ|"]);
    expect(t.rows[1]).toEqual(["48", "209", "102.549", "+41.496", "0.0000"]);
  });

  it("a knob table never grows the column", () => {
    const t = chartTable("knob", "len", [{ ...curve, meshStep: ["a", "b", "c"] }], 50);
    expect(t.groups[0].columns).toEqual(["R (Ω)", "X (Ω)"]);
  });
});

describe("the Rx chart", () => {
  const ladder: ParamSweepData = {
    param: DENSITY,
    label: "N",
    values: [8, 12, 17, 24, 34, 48, 68],
    z_re: [102.463, 102.463, 102.463, 102.463, 102.463, 102.549, 102.549],
    z_im: [41.588, 41.586, 41.586, 41.586, 41.585, 41.496, 41.496],
    z_re_extrap: null,
    z_im_extrap: null,
    mesh_step: [[], [], [], [], [], [STEP], []],
  };
  const props = {
    param: DENSITY,
    label: "N",
    total: 7,
    currentValue: null,
    liveR: null,
    liveX: null,
    size: 400,
    running: false,
    xLog: true,
  };

  it("marks the rung where a wire changed model, each curve's own", () => {
    const other = { ...ladder, mesh_step: [[], [], [STEP], [], [], [], []] };
    const { container } = render(
      <ZParamChart {...props} data={ladder} curves={[{ key: "B|X", color: "#123", paramSweep: other }]} />,
    );
    const c = container.querySelector("canvas.zparam") as HTMLElement;
    expect(c.dataset.meshSteps).toBe("48:wire 4: 1→3;B|X@17:wire 4: 1→3");
  });

  it("marks nothing on a ladder without a step, or without steps at all", () => {
    const none = { ...ladder, mesh_step: ladder.mesh_step!.map(() => []) };
    const view = render(<ZParamChart {...props} data={none} />);
    expect((view.container.querySelector("canvas.zparam") as HTMLElement).dataset.meshSteps).toBe("");
    view.unmount();
    const plain = Object.fromEntries(Object.entries(ladder).filter(([k]) => k !== "mesh_step")) as ParamSweepData;
    const again = render(<ZParamChart {...props} data={plain} />);
    expect((again.container.querySelector("canvas.zparam") as HTMLElement).dataset.meshSteps).toBe("");
  });
});

describe("the Currents view", () => {
  const cell = (withSteps: boolean): LadderCell => ({
    key: "A|X",
    label: "A: B-spline d=2",
    colorIndex: 0,
    refused: null,
    rungs: FX.rungs.map((r) => ({
      value: r.value,
      payload: r.current_along,
      ...(withSteps ? { meshStep: r.mesh_step } : {}),
    })),
  });
  const at48 = FX.cli.rows.find((r) => r.N === 48)!;

  it("names the step at its N achieved", () => {
    const c = cell(true);
    expect(cellSteps(ladderCurves([c]), c)).toEqual([{ n: at48.N_ach, text: "wire 3: 1→3" }]);
    const bare = cell(false);
    expect(cellSteps(ladderCurves([bare]), bare)).toEqual([]);
  });

  it("marks it on the summary's N axis with a tooltip, and in the rung's legend row", () => {
    render(<CurrentAlongChart data={null} size={600} fill={false} ladder={{ cells: [cell(true)], running: false }} />);
    const sum = document.querySelector('svg[data-panel="summary"]')!;
    expect(JSON.parse(sum.getAttribute("data-mesh-steps")!)).toEqual({
      "A|X": [{ n: at48.N_ach, text: "wire 3: 1→3" }],
    });
    const marks = sum.querySelectorAll(".current-along-mesh-step");
    expect(marks).toHaveLength(1);
    expect(marks[0].querySelector("title")!.textContent).toBe(`mesh step at N achieved ${at48.N_ach}: wire 3: 1→3`);
    const rows = [...document.querySelectorAll(".chart-legend-row")].map((r) => r.textContent ?? "");
    expect(rows.filter((r) => r.includes("mesh step"))).toHaveLength(1);
    expect(rows.find((r) => r.includes("mesh step"))).toContain("N=48");
    expect(rows.find((r) => r.includes("mesh step"))).toContain("mesh step wire 3: 1→3");
  });

  it("draws no mark without steps", () => {
    render(<CurrentAlongChart data={null} size={600} fill={false} ladder={{ cells: [cell(false)], running: false }} />);
    const sum = document.querySelector('svg[data-panel="summary"]')!;
    expect(sum.querySelectorAll(".current-along-mesh-step")).toHaveLength(0);
  });
});
