// The tune's pure parts (AK#2115, lib/cellTune.ts): what re-tunes a curve,
// what a malformed one does, and that a sweep's refinement keeps its antenna.
import { describe, it, expect } from "vitest";
import type { SolveRequest } from "../lib/api";
import { parseAnalyses } from "../lib/analyses";
import { applyTuned, parseTune, tunedSignature, type Tuned, type TuneRun } from "../lib/cellTune";
import { chartTable, tableCsv } from "../lib/chartTable";
import { mergeSweepPoints } from "../lib/sweep";
import { freqSweepSignature } from "../components/session/useAnalysisRunners";

const TUNE: TuneRun = {
  objective: "match_z0",
  knobs: ["length_factor", "angle_deg"],
  bounds: {},
  bands: [],
  z0: null,
  spec: { an: "Hold" },
};
const REQ = {
  geometry: "dipoles.v",
  length_factor: 0.94,
  angle_deg: 30,
  base: 7,
  z0_ohms: 50,
  measurement_freq_mhz: 14.1,
} as unknown as SolveRequest;
const sig = (over: object, tune: TuneRun | null = TUNE) =>
  tunedSignature(freqSweepSignature, { ...REQ, ...over } as SolveRequest, tune);

describe("what re-tunes a curve", () => {
  it("is every input but the knobs it tunes", () => {
    expect(sig({ length_factor: 1, angle_deg: 0 })).toBe(sig({}));
    expect(sig({ base: 8 })).not.toBe(sig({}));
  });
  it("includes Zo and the dial only where the objective reads them", () => {
    // Both are display to a plain sweep.
    expect(sig({ z0_ohms: 75, measurement_freq_mhz: 14.3 }, null)).toBe(sig({}, null));
    expect(sig({ z0_ohms: 75 })).not.toBe(sig({}));
    expect(sig({ measurement_freq_mhz: 14.3 })).not.toBe(sig({}));
    const own = { ...TUNE, z0: 50 };
    expect(sig({ z0_ohms: 75 }, own)).toBe(sig({}, own));
    const resonance = { ...TUNE, objective: "resonance" };
    expect(sig({ z0_ohms: 75 }, resonance)).toBe(sig({}, resonance));
    const bands = { ...TUNE, bands: [14, 14.35] };
    expect(sig({ measurement_freq_mhz: 14.3 }, bands)).toBe(sig({}, bands));
  });
  it("is the plain signature without a tune", () => {
    expect(sig({}, null)).toBe(freqSweepSignature(REQ));
  });
});

describe("the tune as served", () => {
  const good = { objective: "swr", knobs: ["a"], bounds: { a: [0, 1] }, bands: [14], z0: null, spec: {} };
  it("parses, and a malformed one drops its analysis rather than drawing it untuned", () => {
    expect(parseTune(good)).toMatchObject({ knobs: ["a"], bounds: { a: [0, 1] }, bands: [14] });
    expect(parseTune(undefined)).toBeNull();
    const w = (tune: unknown) => ({
      runs: true,
      kind: "pattern",
      views: [{ view: "PatternTable" }],
      tune,
    });
    const list = (tune: unknown) => parseAnalyses({ analyses: [{ name: "p", workbench: w(tune) }] });
    expect(list(good)).toHaveLength(1);
    expect(list({ ...good, knobs: [] })).toHaveLength(0);
    expect(list({ ...good, spec: null })).toHaveLength(0);
  });
});

it("a refinement's merged points keep the curve's tune; a tune sets whole fields", () => {
  const tuned: Tuned = { knobs: { a: 1 }, set: { a: 1 }, atBound: [], notes: [], worstSwr: null };
  const pts = (f: number) => ({ freqs_mhz: [f], z_re: [50], z_im: [0] });
  expect(mergeSweepPoints({ ...pts(14), tuned }, pts(14.1)).tuned).toBe(tuned);
  expect(mergeSweepPoints(pts(14), pts(14.1))).not.toHaveProperty("tuned");
  expect(applyTuned({ a: 0, b: 2 }, tuned)).toEqual({ a: 1, b: 2 });
});

it("the Table and its CSV carry each curve's tuned knobs, one value down the column", () => {
  const curve = (label: string, a: number) => ({ label, xs: [14, 14.1], re: [50, 50], im: [0, 0], tuned: { a } });
  const t = chartTable("frequency", "freq", [curve("p", 0.9355), curve("q", 0.95)], 50);
  expect(tableCsv(t).split("\n")[0]).toBe(
    "MHz,p R (Ω),p X (Ω),p SWR,p a,q R (Ω),q X (Ω),q SWR,q a",
  );
  expect(t.rows.map((r) => [r[4], r[8]])).toEqual([
    ["0.9355", "0.95"],
    ["0.9355", "0.95"],
  ]);
});
