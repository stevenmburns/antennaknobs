// A family over a dropdown knob (AK#2114), through a real <DesignSession>:
// the requests its cells send, from a picked analysis (a knob sweep, and a
// held one) and from the "Sweep a knob" chart's own family.
//
// What is pinned: each cell's request carries its option as text over the
// LIVE knobs (so moving `base` moves every gauge's curve), the header's
// option boxes set which cells are asked for, copy sends the options, and the
// link opens and follows the family.
//
// Mutation notes (run by hand, 2026-12-31; each reverted after):
//   - parseStep refusing text values: the first two tests fail (one curve,
//     no wire_type of its own);
//   - familyListed ignoring `options`: the family and link tests fail (the
//     cells step `base`);
//   - the copy body without its options branch: the copy assertion fails.
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import type { ExampleDescriptor, SchemaParamSpec } from "../lib/params";
import { invveeShape } from "./fixtures/solveShapes";
import { HARNESS_EXAMPLE, mountDesignSession, sessionReady, untilDom } from "./designSessionHarness";

vi.setConfig({ testTimeout: 30_000 });

const WIRES = ["12-awg-pvc", "14-awg-pvc", "16-awg-pvc", "18-awg-pvc", "20-awg-pvc", "22-awg-pvc", "28-awg-pvc"];
const FAMILY = ["28-awg-pvc", "12-awg-pvc"];
const spec = (o: Partial<SchemaParamSpec>): SchemaParamSpec => ({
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
const DESIGN: ExampleDescriptor = {
  ...HARNESS_EXAMPLE,
  name: "dipoles.wires",
  bands: [{ key: "14.1 MHz", label: "14.1 MHz", freq_mhz: 14.1, min_mhz: 14, max_mhz: 14.35 }],
  default_freq: 14.1,
  meas_freq_range_mhz: [14, 14.35],
  param_schema: [
    spec({}),
    spec({ name: "length_factor", label: "Length factor", default: 0.94, min: 0.8, max: 1.1, unit: null }),
    spec({
      name: "wire_type",
      label: "Wire",
      kind: "enum",
      default: "22-awg-pvc",
      min: null,
      max: null,
      enum_options: WIRES.map((value) => ({ value, label: value })),
    }),
  ],
};

const HOLD_SPEC = { type: "Hold", objective: "resonance", adjust: ["length_factor"] };
const workbench = (param: string, values: number[], hold: boolean) => ({
  runs: true,
  kind: "knob",
  param,
  values,
  log: false,
  views: ["Rx"],
  metric: null,
  hold: hold
    ? {
        objective: "resonance",
        knobs: ["length_factor"],
        bounds: { length_factor: [0.8, 1.1] },
        z0: null,
        warm_start: true,
        spec: HOLD_SPEC,
      }
    : null,
  axes: ["step"],
  step: { knob: "wire_type", values: FAMILY, labels: FAMILY.map((w) => `wire_type = ${w}`) },
  note: null,
});
const ANALYSES = {
  analyses: [
    { name: "Z by gauge", summary: "", code: "", problems: [], workbench: workbench("length_factor", [0.9, 1], false) },
    { name: "held by gauge", summary: "", code: "", problems: [], workbench: workbench("base", [5, 9], true) },
  ],
};

class EchoWebSocket {
  static OPEN = 1;
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() {
    setTimeout(() => {
      this.readyState = EchoWebSocket.OPEN;
      this.onopen?.();
    }, 0);
  }
  send(payload: string) {
    const req = JSON.parse(payload) as Record<string, unknown>;
    if (!("geometry" in req) || typeof req._seq !== "number") return;
    const reply = { ...invveeShape, feeds: undefined, geometry: req.geometry, _seq: req._seq, z0_ohms: 50 };
    setTimeout(() => this.onmessage?.({ data: JSON.stringify(reply) } as MessageEvent), 0);
  }
  close() {}
}

type Body = Record<string, unknown>;

function ndjson(lines: string[]): Response {
  const chunks = [new TextEncoder().encode(lines.join("\n") + "\n")];
  return {
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () =>
          chunks.length > 0 ? { done: false, value: chunks.shift() } : { done: true, value: undefined },
      }),
    },
  } as unknown as Response;
}

async function open(url: string) {
  const sweeps: Body[] = [];
  const cells: Body[] = [];
  const keeps: Body[] = [];
  const json = (b: unknown) => ({ ok: true, status: 200, json: async () => b }) as unknown as Response;
  const bodyOf = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}")) as Body;
  mountDesignSession({
    url,
    examples: [DESIGN],
    pinned: ["antenna"],
    routes: {
      "/sweep": () => ndjson([JSON.stringify({ done: true })]),
      "/param_sweep": (_url: string, init?: RequestInit) => {
        const b = bodyOf(init) as Body & { param: string; values: number[] };
        sweeps.push(b);
        const lines = b.values.map((v) =>
          JSON.stringify({ param: b.param, value: v, z_re: 60, z_im: 1, held: { length_factor: 0.94 }, converged: true }),
        );
        return ndjson([...lines, JSON.stringify({ done: true, solver: "momwire" })]);
      },
      "/pattern_cell": (_url: string, init?: RequestInit) => {
        cells.push(bodyOf(init));
        return json({ available: false });
      },
      "/analyses": () => json(ANALYSES),
      "/keep": (_url: string, init?: RequestInit) => {
        keeps.push(bodyOf(init));
        return json({ code: "an.patterns(...)", name: "n", problems: [], study_refusal: null });
      },
    },
  });
  await sessionReady(document.body);
  return { sweeps, cells, keeps };
}

const head = () => document.querySelector<HTMLElement>("[data-chart-kind]");
const query = () => new URLSearchParams(window.location.search);
const notice = () => screen.queryByRole("alert", { name: "Link problems" });
const wires = (bs: Body[]) => bs.map((b) => b.wire_type);
const boxes = () => within(screen.getByRole("group", { name: "Options of wire_type" }));
const box = (name: string) => boxes().getByRole("checkbox", { name }) as HTMLInputElement;
const onPattern = () =>
  untilDom(() => (head()?.dataset.chartKind === "pattern" && query().get("family") ? true : null));

beforeEach(() => {
  vi.stubGlobal("WebSocket", EchoWebSocket);
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("a picked analysis with a family over a dropdown (AK#2114)", () => {
  it("runs one curve per option, each over the live knobs", async () => {
    const { sweeps } = await open("/?design=dipoles.wires&knobs=base:9&analysis=Z%20by%20gauge&run=1");
    await vi.waitFor(() => expect(sweeps.length).toBeGreaterThanOrEqual(2), { timeout: 5000 });
    expect(wires(sweeps)).toEqual(FAMILY);
    // `base` is the panel's 9, not the design's 7: what the states could not do.
    for (const b of sweeps) expect(b).toMatchObject({ base: 9, param: "length_factor", values: [0.9, 1] });
    expect(notice()).toBeNull();
  });

  it("holds each option's own curve", async () => {
    const { sweeps } = await open("/?design=dipoles.wires&analysis=held%20by%20gauge&run=1");
    await vi.waitFor(() => expect(sweeps.length).toBeGreaterThanOrEqual(2), { timeout: 5000 });
    expect(wires(sweeps)).toEqual(FAMILY);
    for (const b of sweeps) expect(b).toMatchObject({ param: "base", values: [5, 9], hold: HOLD_SPEC });
  });
});

describe("the chart's own family of patterns over a dropdown (AK#2114)", () => {
  const LINK = "/?design=dipoles.wires&knobs=base:9&family=wire_type:12-awg-pvc|28-awg-pvc&view=pattern:1";

  it("opens from its link, one pattern per option over the live knobs", async () => {
    const { cells } = await open(LINK);
    await onPattern();
    await vi.waitFor(() => expect(cells.length).toBeGreaterThanOrEqual(2), { timeout: 5000 });
    expect(wires(cells)).toEqual(["12-awg-pvc", "28-awg-pvc"]);
    for (const b of cells) expect(b.base).toBe(9);
    expect((screen.getByRole("combobox", { name: "Parameter" }) as HTMLSelectElement).value).toBe("wire_type");
    // Options in the range's place.
    expect(screen.queryByRole("textbox", { name: "from" })).toBeNull();
    expect(WIRES.filter((w) => box(w).checked)).toEqual(["12-awg-pvc", "28-awg-pvc"]);
    expect(query().get("family")).toBe("wire_type:12-awg-pvc|28-awg-pvc");
    expect(notice()).toBeNull();
  });

  it("a tick adds a curve and rides the link and the copy; the last box cannot be unticked", async () => {
    const { cells, keeps } = await open(LINK);
    await onPattern();
    await vi.waitFor(() => expect(cells.length).toBeGreaterThanOrEqual(2), { timeout: 5000 });
    fireEvent.click(box("18-awg-pvc"));
    await untilDom(() => query().get("family") === "wire_type:12-awg-pvc|18-awg-pvc|28-awg-pvc" || null);
    await vi.waitFor(() => expect(wires(cells)).toContain("18-awg-pvc"), { timeout: 5000 });
    fireEvent.click(screen.getByRole("button", { name: "Copy this chart as an analysis" }));
    const body = await untilDom(() => keeps[0] ?? null);
    expect(body.family).toMatchObject({
      knob: "wire_type",
      options: ["12-awg-pvc", "18-awg-pvc", "28-awg-pvc"],
    });
    fireEvent.click(box("12-awg-pvc"));
    fireEvent.click(box("18-awg-pvc"));
    await untilDom(() => query().get("family") === "wire_type:28-awg-pvc" || null);
    expect(box("28-awg-pvc").disabled).toBe(true);
  });

  it("the family's knob list goes from a number to a dropdown and back", async () => {
    await open("/?design=dipoles.wires&family=base:4:14:3&view=pattern:0");
    await onPattern();
    const over = () => screen.getByRole("combobox", { name: "Parameter" }) as HTMLSelectElement;
    fireEvent.change(over(), { target: { value: "wire_type" } });
    // Seven options, six curves: the design's own wire is among them.
    await untilDom(() => query().get("family") === `wire_type:${WIRES.slice(0, 6).join("|")}` || null);
    expect(box("28-awg-pvc").disabled).toBe(true);
    fireEvent.change(over(), { target: { value: "base" } });
    await untilDom(() => query().get("family")?.startsWith("base:") || null);
    expect(screen.queryByRole("group", { name: "Options of wire_type" })).toBeNull();
  });

  it("off its patterns, the chart sweeps a knob again", async () => {
    await open(LINK);
    await onPattern();
    fireEvent.change(screen.getByRole("combobox", { name: "Chart view" }), { target: { value: "Rx" } });
    await untilDom(() => head()?.dataset.chartKind === "knob" || null);
    expect((screen.getByRole("combobox", { name: "Parameter" }) as HTMLSelectElement).value).toBe("base");
  });

  it("an option the design does not offer is named, and the chart left as it was", async () => {
    const { cells } = await open("/?design=dipoles.wires&family=wire_type:28-awg-pvc|9-awg&view=pattern:0");
    await untilDom(() => notice() || null);
    expect(notice()!.textContent).toContain('wire_type has no option "9-awg"');
    expect(head()!.dataset.chartKind).not.toBe("pattern");
    expect(cells).toHaveLength(0);
  });
});
