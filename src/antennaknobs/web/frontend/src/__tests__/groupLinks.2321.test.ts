// AK#2321: a link carries a group design exactly. The four designs are the
// server's own entries (fixtures/multibandExamples.json, held equal to
// /examples by tests/test_declared_bands_2108.py).
import { describe, expect, it } from "vitest";
import {
  editedRanges,
  linkKnobsOf,
  linkKnobValues,
  linkOverCap,
  linkSearch,
  MAX_LINK_KNOBS,
  parseDeepLink,
  parseKnobs,
  withLinkValues,
} from "../lib/deepLink";
import {
  defaultKnobOpt,
  groupHeading,
  isGroup,
  seedDefaults,
  setValueAtPath,
  type ExampleDescriptor,
  type KnobOpt,
  type ParamValueBag,
  type SchemaParamGroupSpec,
} from "../lib/params";
import served from "./fixtures/multibandExamples.json";

const EXAMPLES = served as unknown as Record<string, ExampleDescriptor>;
const FAN = EXAMPLES["multiband.fandipole"];
const groupOf = (ex: ExampleDescriptor) => ex.param_schema.find(isGroup) as SchemaParamGroupSpec;

/** The panel's values on a variant, as selectVariant leaves them. */
function bagOf(ex: ExampleDescriptor, variant: string): ParamValueBag {
  const base = seedDefaults(ex.param_schema);
  const own = ex.variant_values![variant] as ParamValueBag;
  for (const k of Object.keys(base)) if (k in own) base[k] = own[k];
  return base;
}

/** A design's link, opened: the values and menu settings it lands on. */
function opened(ex: ExampleDescriptor, variant: string, bag: ParamValueBag, settings: Record<string, KnobOpt>) {
  const defaults = bagOf(ex, variant);
  const knobs = linkKnobsOf(ex.param_schema, bag, defaults, editedRanges(ex.param_schema, settings));
  expect(linkOverCap(knobs)).toBeNull();
  const search = linkSearch("", { design: ex.name, variant, analysis: null, view: null, knobs });
  const link = parseDeepLink(search)!;
  expect(link.knobsProblems).toBeUndefined();
  expect([link.design, link.variant]).toEqual([ex.name, variant]);
  const got = linkKnobValues(link.knobs ?? [], ex.param_schema, { deck: false });
  expect(got.problems).toEqual([]);
  return { search, bag: withLinkValues(bagOf(ex, variant), got.values), ranges: got.ranges };
}

const CASES = Object.values(EXAMPLES).flatMap((ex) => ex.variants!.map((v) => [ex.name, v] as const));

describe("a group design's link opens the same antenna", () => {
  it("has the four designs to check", () => {
    expect(Object.keys(EXAMPLES).sort()).toEqual([
      "multiband.fandipole",
      "multiband.hexbeam_5band",
      "multiband.trap_fan_dipole",
      "multiband.twoband_fan_dipole",
    ]);
  });

  it.each(CASES)("%s:%s, every knob turned and every switch thrown", (name, variant) => {
    const ex = EXAMPLES[name];
    let bag = bagOf(ex, variant);
    const count = groupOf(ex).repeat_count;
    let turned = 0;
    for (const item of ex.param_schema) {
      if (isGroup(item)) {
        (bag[item.name] as ParamValueBag[]).forEach((row, i) => {
          for (const p of item.params) {
            if (isGroup(p)) continue;
            // A third of the way between the value and its maximum: digits an
            // optimizer would leave, not a round step.
            const v = (row[p.name] as number) + ((p.max! - (row[p.name] as number)) / 3) * (1 - i / 50);
            bag = setValueAtPath(bag, [item.name, i, p.name], v) as ParamValueBag;
            turned++;
          }
        });
      } else if (item.kind === "bool") {
        bag = { ...bag, [item.name]: !bag[item.name] };
      } else if (item.name === count) {
        bag = { ...bag, [count]: 1 };
      }
    }
    expect(turned).toBeGreaterThan(1);
    // The bag is the request: buildRequest writes it at the request's top
    // level, the rows' own bands included.
    expect(opened(ex, variant, bag, {}).bag).toEqual(bag);
  });

  it.each(CASES)("%s:%s as it ships writes no knobs", (name, variant) => {
    const ex = EXAMPLES[name];
    const got = opened(ex, variant, bagOf(ex, variant), {});
    expect(got.search).not.toContain("knobs=");
    expect(got.bag).toEqual(bagOf(ex, variant));
  });

  it("carries a changed range, and a value past the design's own", () => {
    const bag = setValueAtPath(bagOf(FAN, "default"), ["bands", 1, "length_factor"], 0.61) as ParamValueBag;
    const settings = {
      "bands.0.length_factor": { ...defaultKnobOpt(FAN.param_schema, "bands.0.length_factor"), dispMin: 0.48, dispMax: 0.5 },
      // Marked for the optimizer alone: its travel is the design's.
      "bands.2.length_factor": { ...defaultKnobOpt(FAN.param_schema, "bands.2.length_factor"), vary: true },
      base: { ...defaultKnobOpt(FAN.param_schema, "base"), dispMin: 5, dispMax: 30 },
    };
    const got = opened(FAN, "default", bag, settings);
    expect(got.search).toBe(
      "?design=multiband.fandipole:default&knobs=base:7:5:30,bands.0.length_factor:0.4892:0.48:0.5," +
        "bands.1.length_factor:0.61:0.4:0.61",
    );
    expect(got.bag).toEqual(bag);
    expect(got.ranges).toEqual({
      base: [5, 30],
      "bands.0.length_factor": [0.48, 0.5],
      "bands.1.length_factor": [0.4, 0.61],
    });
  });
});

describe("a group's knob is read as strictly as a flat one", () => {
  const read = (raw: string, ex = FAN) => {
    const p = parseKnobs(raw);
    const v = linkKnobValues(p.knobs, ex.param_schema, { deck: false });
    return { values: v.values, problems: [...p.problems, ...v.problems] };
  };

  it.each([
    "bands.00.length_factor:0.49",
    "bands.-1.length_factor:0.49",
    "bands.0:0.49",
    "bands.0.length_factor.x:0.49",
    "bands.0.length_factor:0x1",
    "bands.0.length_factor:0.49:0.5:0.6",
    "bands.0.length_factor:0.3",
    "bands.0.angle:3",
    "bands.5.length_factor:0.49",
    "rows.0.length_factor:0.49",
    "n_bands:6",
    "n_bands:6:1:9",
    "n_bands:2:1:9",
    "n_bands:2.5",
  ])("refuses %s by name", (raw) => {
    const got = read(raw);
    expect(got.values).toEqual({});
    expect(got.problems).toHaveLength(1);
    expect(got.problems[0]).toContain(raw.split(":")[0]);
  });

  it("says what to use instead of a per-band frequency, in the server's words", () => {
    expect(read("bands.3.freq:3.75").problems).toEqual([
      "knobs: bands.3.freq is no longer a knob of this design: each element is built for a fixed band. " +
        "Resize it with bands.3.length_factor, and move the measurement frequency to measure on a band.",
    ]);
    expect(read("bands.0.band:20").problems).toEqual(["knobs: bands.0.band says what the element is for and is not a knob"]);
    expect(read("bands.1.trap_freq:28", EXAMPLES["multiband.trap_fan_dipole"]).problems[0]).toContain("bands.1.freq_shift");
  });

  it("over the cap is no link, and is refused whole by the reader", () => {
    const knobs = Array.from({ length: MAX_LINK_KNOBS + 1 }, (_, i) => ({ name: `bands.${i}.length_factor`, value: 0.49 }));
    expect(linkOverCap(knobs)).toContain(`over the ${MAX_LINK_KNOBS} entries`);
    const search = linkSearch("", { design: FAN.name, variant: null, analysis: null, view: null, knobs });
    const link = parseDeepLink(search)!;
    expect(link.knobs).toBeUndefined();
    expect(link.knobsProblems).toEqual([expect.stringContaining(`over the ${MAX_LINK_KNOBS}`)]);
  });
});

describe("a row is headed by what it is", () => {
  it("names the band of the row on the variant in hand", () => {
    const g = groupOf(FAN);
    const rows = bagOf(FAN, "pair_12_10").bands as ParamValueBag[];
    expect([0, 1, 2].map((i) => groupHeading(g, i, rows[i]))).toEqual(["12 m", "10 m", "20 m"]);
    expect(groupHeading(groupOf(EXAMPLES["multiband.trap_fan_dipole"]), 0, undefined)).toBe("17 m / 12 m");
    expect(groupHeading({ ...g, label_template: "el {i} {nope}" }, 3, rows[3])).toBe("el 3 {nope}");
  });
});
