// A family over a dropdown knob (AK#2114), React-free: its cells, its
// options (which the chart opens on, how a tick changes them), its way into
// the chart and back out, and its link (`family=<knob>:<option>|<option>`).
import { describe, it, expect } from "vitest";
import {
  chartOptions,
  defaultOptions,
  FAMILY_CAP,
  familyListed,
  familyParam,
  initialChart,
  pickKnob,
  pickOptionFamily,
  setChartCut,
  setChartView,
  toggleOption,
  type AnalysisChartState,
} from "../lib/analysisChart";
import { crossPlan, FOLLOW_ACTIVE, type CrossEnv } from "../lib/chartCells";
import { linkOptionFamily, linkSearch, parseDeepLink, parseFamily } from "../lib/deepLink";
import { dropdownKnobs, sweepableKnobs } from "../lib/paramSweep";
import type { SchemaParamSpec } from "../lib/params";
import { AUTO } from "../lib/sweepAxis";

const WIRES = ["12-awg", "14-awg", "16-awg", "18-awg", "22-awg", "26-awg", "28-awg", "30-awg"];
const knob = (o: Partial<SchemaParamSpec>): SchemaParamSpec => ({
  name: "base",
  label: "Base",
  default: 7,
  kind: "float",
  min: 4,
  max: 14,
  step: 0.5,
  precision: 1,
  unit: "m",
  visible_when: null,
  ...o,
});
const dropdown = (name: string, options: string[]) =>
  knob({
    name,
    label: name,
    default: options[0],
    kind: "enum",
    min: null,
    max: null,
    enum_options: options.map((value) => ({ value, label: value })),
  });
const SCHEMA = [knob({}), dropdown("wire_type", WIRES), dropdown("ratio", ["1:1", "4:1", "a|b,c%"])];

const chart = (): AnalysisChartState =>
  pickKnob(
    initialChart({ view: "Smith", axes: { gamma: AUTO, vswr: AUTO }, threshold: 2 }),
    null,
    { param: "base", lo: 4, hi: 14, points: 9, log: false },
  );
const env: CrossEnv = {
  slots: [{ id: "A", label: "A: bs2", holds: () => false, refusal: null }],
  activeSlot: "A",
  grounds: [{ id: "X", label: "free space", holds: () => false }],
  activeGround: "X",
};

describe("a dropdown knob's family of patterns (AK#2114)", () => {
  it("is one cell per option, its knob set to the option's text, labelled as the CLI labels it", () => {
    const c = pickOptionFamily(chart(), { param: "wire_type", values: ["28-awg", "12-awg"] });
    // The numbers the session passes are the knob spec's: not this family's.
    const listed = familyListed(c, [4, 9, 14])!;
    expect(listed.step).toEqual({
      knob: "wire_type",
      values: ["28-awg", "12-awg"],
      labels: ["wire_type = 28-awg", "wire_type = 12-awg"],
    });
    const plan = crossPlan(FOLLOW_ACTIVE, listed, env);
    expect(plan.cells.map((x) => [x.label, x.step?.value, x.refused])).toEqual([
      ["wire_type = 28-awg", "28-awg", null],
      ["wire_type = 12-awg", "12-awg", null],
    ]);
    expect(new Set(plan.cells.map((x) => x.key)).size).toBe(2);
  });

  it("opens on the dropdown's first options, the one the design is on among them", () => {
    expect(defaultOptions(["a", "b"], "b")).toEqual(["a", "b"]);
    expect(defaultOptions(WIRES, "12-awg")).toEqual(WIRES.slice(0, FAMILY_CAP));
    expect(defaultOptions(WIRES, "30-awg")).toEqual([...WIRES.slice(0, FAMILY_CAP - 1), "30-awg"]);
    expect(defaultOptions(WIRES, "gone")).toEqual(WIRES.slice(0, FAMILY_CAP));
  });

  it("a tick keeps the dropdown's order, the last one stays, and the cap holds", () => {
    expect(toggleOption(WIRES, ["28-awg"], "12-awg")).toEqual(["12-awg", "28-awg"]);
    expect(toggleOption(WIRES, ["12-awg", "28-awg"], "12-awg")).toEqual(["28-awg"]);
    expect(toggleOption(WIRES, ["28-awg"], "28-awg")).toEqual(["28-awg"]);
    const full = WIRES.slice(0, FAMILY_CAP);
    expect(toggleOption(WIRES, full, "30-awg")).toEqual(full);
  });

  it("leaves the knob sweep waiting behind it, and a cut angle with it", () => {
    const from = setChartCut(setChartView(chart(), "pattern:0"), 35);
    const c = pickOptionFamily(from, { param: "wire_type", values: ["28-awg"] });
    expect(familyParam(c)).toBe("wire_type");
    expect(c.pattern?.views[0]).toEqual({ view: "Elevation", az: 35 });
    const back = setChartView(c, "Rx");
    expect(back.kind).toBe("knob");
    expect(chartOptions(back)).toBeNull();
    expect(back.knob.spec.param).toBe("base");
    // The knob chart's own family again: the knob's, not the dropdown's.
    const again = setChartView(back, "pattern:0");
    expect(familyParam(again)).toBe("base");
  });

  it("offers dropdowns to a family and never to a knob sweep", () => {
    expect(dropdownKnobs(SCHEMA).map((k) => k.name)).toEqual(["wire_type", "ratio"]);
    expect(sweepableKnobs(SCHEMA).map((k) => k.name)).toEqual(["base"]);
  });
});

describe("a dropdown family in a link (AK#2114)", () => {
  const base = { design: "dipoles.pota_invvee", variant: null, analysis: null };
  const read = (search: string) => parseDeepLink(search)?.family;

  it("reads the options as written, and writes them back", () => {
    const f = { param: "wire_type", options: ["28-awg-pvc", "22-awg-pvc"] };
    expect(read("?design=dipoles.pota_invvee&family=wire_type:28-awg-pvc|22-awg-pvc")).toEqual(f);
    const search = linkSearch("", { ...base, family: f, view: "pattern:1" });
    expect(search).toBe("?design=dipoles.pota_invvee&family=wire_type:28-awg-pvc%7C22-awg-pvc&view=pattern:1");
    expect(read(search)).toEqual(f);
  });

  it("an option holding the grammar's own characters survives whole", () => {
    const f = { param: "ratio", options: ["1:1", "a|b,c%", "4:1"] };
    expect(read(linkSearch("", { ...base, family: f, view: "pattern:0" }))).toEqual(f);
  });

  it("a numeric family still reads as its range", () => {
    expect(parseFamily("base:4:14:6")).toEqual({ param: "base", lo: 4, hi: 14, points: 6, log: false });
    for (const bad of ["wire_type:", "wire_type:a||b", ":a|b", "wire_type:%zz", "wire_type"]) {
      expect(parseFamily(bad), bad).toBeNull();
    }
  });

  it("is refused by name: no such knob, not a dropdown, an unknown or repeated option, too many", () => {
    const why = (param: string, options: string[]) => {
      const r = linkOptionFamily({ param, options }, SCHEMA, FAMILY_CAP);
      return r.ok ? null : r.problem;
    };
    expect(why("wire_type", ["28-awg", "12-awg"])).toBeNull();
    expect(why("nope", ["a"])).toBe('family: this design has no knob "nope"');
    expect(why("base", ["5"])).toMatch(/^family: base is not a dropdown/);
    expect(why("wire_type", ["28-awg", "9-awg"])).toMatch(
      /^family: wire_type has no option "9-awg"; it offers 12-awg, .*30-awg$/,
    );
    expect(why("wire_type", ["28-awg", "28-awg"])).toBe('family: wire_type names "28-awg" twice');
    expect(why("wire_type", WIRES.slice(0, 7))).toMatch(/7 options of wire_type, over the cap of 6 curves/);
  });
});
