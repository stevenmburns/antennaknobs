// A tuned analysis (AK#2115, `tune=an.Hold(...)`) through a real
// <DesignSession>: every curve asks /tune for its own antenna first, and then
// sweeps or solves THAT request; a drag tunes nothing until it settles and
// aborts a tune in flight; a curve the optimizer did not converge on is a
// refused cell, never a sweep; the legend names each curve's knobs; and a pin
// carries them.
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, fireEvent, screen } from "@testing-library/react";
import type { ExampleDescriptor, SchemaParamSpec } from "../lib/params";
import { clearTuneMemo } from "../lib/cellTune";
import { invveeShape } from "./fixtures/solveShapes";
import { HARNESS_EXAMPLE, mountDesignSession, sessionReady, untilDom } from "./designSessionHarness";

vi.setConfig({ testTimeout: 30_000 });

const WIRES = ["12-awg-pvc", "22-awg-pvc", "28-awg-pvc"];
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


const TUNE_SPEC = { an: "Hold", objective: "swr", adjust: ["length_factor"] };
const tune = {
  objective: "swr",
  knobs: ["length_factor"],
  bounds: { length_factor: [0.8, 1.1] },
  bands: [14, 14.35],
  z0: null,
  spec: TUNE_SPEC,
};
const step = { knob: "wire_type", values: FAMILY, labels: FAMILY.map((w) => `wire_type = ${w}`) };
const entry = (name: string, workbench: object) => ({
  name,
  summary: "",
  code: "",
  problems: [],
  workbench: { runs: true, axes: ["step"], step, note: null, tune, ...workbench },
});
const ANALYSES = {
  analyses: [
    entry("tuned SWR", {
      kind: "frequency",
      range: { lo: 14, hi: 14.35, spacing: "lin", points: 3, source: "design" },
      level: "analysis",
      points: 3,
      freqs: [14, 14.2, 14.35],
      views: ["Swr"],
      swr: { scale: null, threshold: 2 },
    }),
    entry("tuned patterns", { kind: "pattern", views: [{ view: "PatternTable" }], freq: 14.1 }),
    entry("tuned vs height", { kind: "knob", param: "base", values: [5, 9], log: false, views: ["Rx"], metric: null, hold: null }),
  ],
};
// What each wire's tune answers.
const LENGTH: Record<string, number> = { "28-awg-pvc": 0.9355, "12-awg-pvc": 0.9535 };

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

type Opts = { refuse?: string; bound?: string; hang?: () => boolean };

async function open(url: string, o: Opts = {}) {
  const tunes: Body[] = [];
  const sweeps: Body[] = [];
  const params: Body[] = [];
  const cells: Body[] = [];
  const keeps: Body[] = [];
  let aborted = 0;
  const json = (b: unknown) => ({ ok: true, status: 200, json: async () => b }) as unknown as Response;
  const bodyOf = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}")) as Body;
  mountDesignSession({
    url,
    examples: [DESIGN],
    pinned: ["antenna"],
    routes: {
      "/tune": (_url: string, init?: RequestInit) => {
        const b = bodyOf(init);
        tunes.push(b);
        const wire = String(b.wire_type);
        if (o.hang?.()) {
          return new Promise<Response>((_, reject) => {
            init!.signal!.addEventListener("abort", () => {
              aborted += 1;
              reject(new DOMException("aborted", "AbortError"));
            });
          }) as unknown as Response;
        }
        if (wire === o.refuse) return json({ available: false, error: "not tuned: no match found (test)" });
        const at = { length_factor: LENGTH[wire] };
        return json({
          available: true,
          tuned: at,
          set: at,
          at_bound: wire === o.bound ? [{ name: "length_factor", bound: "min", value: 0.8 }] : [],
          notes: wire === o.bound ? ["length_factor ended at its min (0.8)"] : [],
          worst_swr: 1.5,
        });
      },
      "/sweep": (_url: string, init?: RequestInit) => {
        const b = bodyOf(init) as Body & { freqs_mhz: number[] };
        sweeps.push(b);
        return ndjson([
          ...b.freqs_mhz.map((f) => JSON.stringify({ freq_mhz: f, z_re: 50, z_im: 1 })),
          JSON.stringify({ done: true }),
        ]);
      },
      "/param_sweep": (_url: string, init?: RequestInit) => {
        const b = bodyOf(init) as Body & { param: string; values: number[] };
        params.push(b);
        return ndjson([
          ...b.values.map((v) => JSON.stringify({ param: b.param, value: v, z_re: 60, z_im: 1 })),
          JSON.stringify({ done: true }),
        ]);
      },
      "/pattern_cell": (_url: string, init?: RequestInit) => {
        cells.push(bodyOf(init));
        return json({ available: true, solve: { ...invveeShape, feeds: undefined }, metrics: null });
      },
      "/analyses": () => json(ANALYSES),
      "/keep": (_url: string, init?: RequestInit) => {
        keeps.push(bodyOf(init));
        return json({ code: "x", name: "n", problems: [], study_refusal: null });
      },
    },
  });
  await sessionReady(document.body);
  return { tunes, sweeps, params, cells, keeps, aborts: () => aborted };
}

const link = (name: string, knobs = "base:9") =>
  `/?design=dipoles.wires&knobs=${knobs}&analysis=${encodeURIComponent(name)}&run=1`;
const wires = (bs: Body[]) => bs.map((b) => b.wire_type);
const until = (n: number, bs: Body[]) =>
  vi.waitFor(() => expect(bs.length).toBeGreaterThanOrEqual(n), { timeout: 5000 });
const rows = () => [...document.querySelectorAll<HTMLElement>(".chart-legend-row")].map((r) => r.textContent ?? "");
const slider = (name: string) => screen.getByRole("slider", { name });
const press = (name: string, key: string) => fireEvent.keyDown(slider(name), { key });
const settle = (ms: number) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

beforeEach(() => {
  clearTuneMemo();
  vi.stubGlobal("WebSocket", EchoWebSocket);
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("a tuned analysis in the chart (AK#2115)", () => {
  it("tunes each curve's own antenna over the live knobs, then sweeps it", async () => {
    const { tunes, sweeps } = await open(link("tuned SWR", "base:9,length_factor:1.05"));
    await until(2, sweeps);
    expect(wires(tunes).sort()).toEqual([...FAMILY].sort());
    for (const b of tunes) {
      expect(b).toMatchObject({ base: 9, tune: TUNE_SPEC });
      // The slider's length is not the curve's: the server starts from the
      // design's own.
      expect(b).not.toHaveProperty("length_factor");
    }
    expect(sweeps).toHaveLength(2);
    for (const b of sweeps) {
      expect(b.length_factor).toBe(LENGTH[String(b.wire_type)]);
      expect(b.base).toBe(9);
      // No lane generation: a drag of the tuned knob must not drop it.
      expect(b).not.toHaveProperty("_gen");
    }
    await untilDom(() => (rows().length === 2 && rows().every((t) => t.includes("worst SWR")) ? true : null));
    expect(rows()[0]).toContain("length_factor 0.9355; worst SWR 1.50");
    expect(rows()[1]).toContain("length_factor 0.9535");
  });

  it("tunes a pattern cell, and its table names the knobs", async () => {
    const a = await open(link("tuned patterns"));
    await until(2, a.cells);
    for (const b of a.cells) expect(b.length_factor).toBe(LENGTH[String(b.wire_type)]);
    await untilDom(() => (document.querySelector(".analysis-pattern-table")?.textContent?.includes("length_factor 0.9355") || null));
  });

  it("tunes a knob sweep once, at its start", async () => {
    const { tunes, params } = await open(link("tuned vs height"));
    await until(2, params);
    expect(tunes).toHaveLength(2);
    for (const b of params) {
      expect(b).toMatchObject({ param: "base", values: [5, 9], length_factor: LENGTH[String(b.wire_type)] });
      expect(b).not.toHaveProperty("hold");
    }
  });

  it("a drag tunes nothing until it settles, and then once per curve", async () => {
    const { tunes, sweeps } = await open(link("tuned SWR"));
    await until(2, sweeps);
    await settle(0);
    const before = tunes.length;
    for (let k = 1; k <= 12; k++) {
      press("Base", k <= 8 ? "ArrowUp" : "ArrowDown");
      await settle(50);
      // Blank at once: no curve, and no tuned knobs, of another mast.
      expect(rows().some((t) => t.includes("length_factor"))).toBe(false);
    }
    expect(tunes).toHaveLength(before);
    await until(before + 2, tunes);
    await until(4, sweeps);
    await settle(700);
    expect(tunes).toHaveLength(before + 2);
    for (const b of tunes.slice(before)) expect(b.base).toBe(11);
  });

  it("a drag of the knob it tunes re-tunes and re-sweeps nothing", async () => {
    const { tunes, sweeps } = await open(link("tuned SWR"));
    await until(2, sweeps);
    await untilDom(() => (rows().every((t) => t.includes("length_factor")) ? true : null));
    press("Length factor", "ArrowUp");
    await settle(800);
    expect([tunes.length, sweeps.length]).toEqual([2, 2]);
    expect(rows()[0]).toContain("length_factor 0.9355");
  });

  it("a tune in flight is aborted by the next change, and nothing is swept at its answer", async () => {
    let hang = true;
    const { tunes, sweeps, aborts } = await open(link("tuned SWR"), { hang: () => hang });
    await until(2, tunes);
    expect(sweeps).toHaveLength(0);
    hang = false;
    press("Base", "ArrowDown");
    await vi.waitFor(() => expect(aborts()).toBe(2));
    await until(2, sweeps);
    for (const b of sweeps) expect(b.base).toBe(8.5);
  });

  it.each(["tuned SWR", "tuned patterns", "tuned vs height"])(
    "%s: a curve that did not converge is refused with the reason, and never solved",
    async (name) => {
      const { tunes, sweeps, params, cells } = await open(link(name), { refuse: "12-awg-pvc" });
      await until(2, tunes);
      // The pattern table names a refused cell in its row, the charts in the
      // legend.
      const no = await untilDom(() => document.querySelector('li[data-refused="1"], tr[data-refused="1"]'));
      expect(no.textContent).toContain("12-awg-pvc");
      expect(no.textContent).toContain("not tuned: no match found (test)");
      await settle(100);
      const ran = [...sweeps, ...params, ...cells];
      expect(ran.length).toBeGreaterThan(0);
      expect(wires(ran)).not.toContain("12-awg-pvc");
    },
  );

  it("names a knob that ended at its bound", async () => {
    const { sweeps } = await open(link("tuned SWR"), { bound: "28-awg-pvc" });
    await until(2, sweeps);
    await untilDom(() => document.querySelector(".chart-legend-tuned-note"));
    expect(rows()[0]).toContain("length_factor at its min");
    expect(document.querySelector<HTMLElement>(".chart-legend-tuned-note")!.title).toContain("ended at its min (0.8)");
    expect(rows()[1]).not.toContain("at its");
  });

  it("a pin is the tuned antenna: its request carries the knobs, and its label says so", async () => {
    const { sweeps, keeps } = await open(link("tuned SWR", "base:9,length_factor:1.05"));
    await until(2, sweeps);
    const pin = await untilDom(() => {
      const b = screen.queryByRole("button", { name: "Pin this chart's curves" }) as HTMLButtonElement | null;
      return b && !b.disabled ? b : null;
    });
    fireEvent.click(pin);
    await untilDom(() => (document.querySelectorAll(".chart-legend-pin").length === 2 ? true : null));
    expect(document.querySelector(".chart-legend-pin")!.textContent).toContain("tuned: length_factor 0.9355");
    fireEvent.click(screen.getByRole("button", { name: "Keep the pins drawn here as a study" }));
    const body = await untilDom(() => keeps[0] ?? null);
    const reqs = (body.pins as { req: Body }[]).map((p) => p.req);
    expect(reqs.map((r) => r.length_factor)).toEqual(FAMILY.map((w) => LENGTH[w]));
    for (const r of reqs) expect(r.base).toBe(9);
  });

  it("a scrub back to a tuned mast sweeps without tuning again", async () => {
    const { tunes, sweeps } = await open(link("tuned SWR"));
    await until(2, sweeps);
    press("Base", "ArrowDown");
    await until(4, sweeps);
    press("Base", "ArrowUp");
    await until(6, sweeps);
    expect(tunes).toHaveLength(4);
    for (const b of sweeps.slice(4)) expect(b.length_factor).toBe(LENGTH[String(b.wire_type)]);
  });
});
