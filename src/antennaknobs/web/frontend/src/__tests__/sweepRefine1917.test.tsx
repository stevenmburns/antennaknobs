// AK#1917: a knob sweep's adaptive refinement along x, and the ×¼…×4 density
// preset around the slot's converged N — both off unless asked for. The
// refinement criterion itself is the server's (antennaknobs/sweep_refine.py,
// tests/test_sweep_refine_1917.py); this side asks for it, keeps its
// out-of-order points sorted, and offers the two controls.
import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { ZParamControls } from "../components/results/ZParamControls";
import { paramSweepSignature } from "../components/session/useAnalysisRunners";
import { chartRunInputs, initialChart, pickKnob } from "../lib/analysisChart";
import {
  DEFAULT_DENSITY_SPEC,
  DENSITY,
  densityPreset,
  densityPresetSpec,
  paramValues,
  sameSpec,
  sortSweepByValue,
  type ParamSweepData,
  type ParamSweepSpec,
} from "../lib/paramSweep";
import type { SolveRequest } from "../lib/api";
import { DEFAULT_AXES } from "../lib/sweepAxis";

const KNOB: ParamSweepSpec = { param: "length_factor", lo: 0.8, hi: 1.2, points: 11, log: false };

describe("the density preset", () => {
  it.each([
    [15, [4, 8, 15, 30, 60]],
    [16, [4, 8, 16, 32, 64]],
    [40, [10, 20, 40, 80, 160]],
    [21, [5, 11, 21, 42, 84]],
    // Halves round up — the CLI's sweep_refine.density_preset, same table.
    [10, [3, 5, 10, 20, 40]],
    [2, [1, 2, 4, 8]],
    [1, [1, 2, 4]],
  ])("N = %i sweeps ×¼…×4: %j", (n, want) => {
    expect(densityPreset(n)).toEqual(want);
  });

  it("refuses a non-count", () => {
    expect(densityPreset(0)).toEqual([]);
    expect(densityPreset(2.5)).toEqual([]);
  });

  it("is a spec whose ladder is exactly the preset", () => {
    const s = densityPresetSpec(15)!;
    expect(s).toMatchObject({ param: DENSITY, lo: 4, hi: 60, points: 5, log: true });
    expect(paramValues(s, true)).toEqual([4, 8, 15, 30, 60]);
  });
});

function Harness({
  initial,
  onSpec,
  convergedN = 15,
}: {
  initial: ParamSweepSpec;
  onSpec: (s: ParamSweepSpec) => void;
  convergedN?: number | null;
}) {
  const [spec, setSpec] = useState(initial);
  return (
    <ZParamControls
      spec={spec}
      knobs={[{ name: "length_factor", label: "length factor", kind: "float" } as never]}
      densityLabel="density"
      onSpec={(s) => {
        onSpec(s);
        setSpec(s);
      }}
      onParam={() => {}}
      onReset={() => {}}
      isDefault={false}
      values={paramValues(spec, true)}
      convergedN={convergedN}
      run={{
        running: false,
        received: 0,
        partial: false,
        stale: false,
        done: false,
        onStop: () => {},
        onRun: () => {},
      }}
    />
  );
}

describe("the header", () => {
  it("offers the density preset on a density sweep, around the converged N", async () => {
    const user = userEvent.setup();
    const onSpec = vi.fn();
    render(<Harness initial={DEFAULT_DENSITY_SPEC} onSpec={onSpec} />);
    expect(screen.queryByLabelText("refine")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Density preset" }));
    const got = onSpec.mock.calls.at(-1)![0] as ParamSweepSpec;
    expect(paramValues(got, true)).toEqual([4, 8, 15, 30, 60]);
  });

  it("offers no preset without a converged N", () => {
    render(<Harness initial={DEFAULT_DENSITY_SPEC} onSpec={() => {}} convergedN={null} />);
    expect(screen.queryByRole("button", { name: "Density preset" })).toBeNull();
  });

  it("offers refinement on a knob sweep, off by default, keeping the ladder", async () => {
    const user = userEvent.setup();
    const onSpec = vi.fn();
    const own = { ...KNOB, values: [0.8, 0.9, 1.0, 1.1, 1.2] };
    render(<Harness initial={own} onSpec={onSpec} />);
    expect(screen.queryByRole("button", { name: "Density preset" })).toBeNull();
    const box = screen.getByLabelText("refine") as HTMLInputElement;
    expect(box.checked).toBe(false);
    await user.click(box);
    expect(onSpec).toHaveBeenLastCalledWith({ ...own, refine: true });
  });
});

const SEED = { view: "Rx" as const, axes: DEFAULT_AXES, threshold: 2 };
const ENV = {
  resident: true,
  dwellDefaults: { frequency: true, knob: false },
  designRange: { lo: 14, hi: 14.35, spacing: "lin" as const },
  values: [0.8, 1.0, 1.2],
  label: "length factor",
};

describe("the request", () => {
  it("carries no refine unless the spec asks", () => {
    const off = chartRunInputs(pickKnob(initialChart(SEED), null, KNOB), ENV).param.req;
    expect("refine" in off).toBe(false);
    const on = chartRunInputs(pickKnob(initialChart(SEED), null, { ...KNOB, refine: true }), ENV)
      .param.req;
    expect(on.refine).toEqual({ log: false });
    const log = { ...KNOB, log: true, refine: true };
    expect(chartRunInputs(pickKnob(initialChart(SEED), null, log), ENV).param.req.refine).toEqual({
      log: true,
    });
  });

  it("never asks a density ladder to refine", () => {
    const d = { ...DEFAULT_DENSITY_SPEC, refine: true };
    expect("refine" in chartRunInputs(pickKnob(initialChart(SEED), null, d), ENV).param.req).toBe(
      false,
    );
  });

  it("is another sweep with refinement, and the same sweep without", () => {
    const req = { geometry: "dipoles.invvee" } as unknown as SolveRequest;
    const base = { param: "length_factor", values: [1, 2] };
    expect(paramSweepSignature(req, base)).toBe(paramSweepSignature(req, { ...base }));
    expect(paramSweepSignature(req, { ...base, refine: { log: false } })).not.toBe(
      paramSweepSignature(req, base),
    );
  });

  it("is a different spec with refinement", () => {
    expect(sameSpec(KNOB, { ...KNOB, refine: true })).toBe(false);
    expect(sameSpec(KNOB, { ...KNOB, refine: false })).toBe(true);
  });
});

describe("a refined sweep's points", () => {
  it("are drawn sorted, every index-aligned array permuted together", () => {
    const d: ParamSweepData = {
      param: "length_factor",
      label: "length factor",
      values: [0.8, 1.2, 1.0, 0.9],
      z_re: [1, 3, 2, 1.5],
      z_im: [10, 30, 20, 15],
      metric: [null, 3, 2, 1.5],
      metrics: [[0, 3, 2, 1.5]],
      feeds_z_re: [[1], [3], [2], [1.5]],
      feeds_z_im: [[10], [30], [20], [15]],
      held: { k: [8, 12, 10, 9] },
      z_re_extrap: null,
      z_im_extrap: null,
      refined: 2,
    };
    const s = sortSweepByValue(d);
    expect(s.values).toEqual([0.8, 0.9, 1.0, 1.2]);
    expect(s.z_re).toEqual([1, 1.5, 2, 3]);
    expect(s.z_im).toEqual([10, 15, 20, 30]);
    expect(s.metric).toEqual([null, 1.5, 2, 3]);
    expect(s.metrics).toEqual([[0, 1.5, 2, 3]]);
    expect(s.feeds_z_re).toEqual([[1], [1.5], [2], [3]]);
    expect(s.held).toEqual({ k: [8, 9, 10, 12] });
    expect(s.refined).toBe(2);
  });

  it("leave a sorted sweep as it is", () => {
    const d = {
      param: "x",
      label: "x",
      values: [1, 2],
      z_re: [1, 2],
      z_im: [0, 0],
      z_re_extrap: null,
      z_im_extrap: null,
    } as ParamSweepData;
    expect(sortSweepByValue(d)).toBe(d);
  });
});
