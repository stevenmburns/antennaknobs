// A multiband design in the real session (AK#2108, #2110): the bands it
// declares fill the band list, the Smith chart's toggles and the dial's tabs,
// follow the knobs, and only the reader moves the dial.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen, within } from "@testing-library/react";
import type { ExampleDescriptor, ParamValueBag } from "../lib/params";
import { invveeShape } from "./fixtures/solveShapes";
import served from "./fixtures/multibandExamples.json";
import { mountDesignSession, sessionReady, untilDom } from "./designSessionHarness";

vi.setConfig({ testTimeout: 20_000 });

const FAN = (served as unknown as Record<string, ExampleDescriptor>)["multiband.fandipole"];
const MHZ: Record<string, number> = { "20 m": 14.3, "17 m": 18.1575, "15 m": 21.383, "12 m": 24.97, "10 m": 28.47 };

type Body = Record<string, unknown>;
let asked: Body[];

/** The rows in use, by their band, as the server declares them. */
function declared(req: Body) {
  const rows = (req.bands ?? []) as ParamValueBag[];
  const bands = rows.slice(0, Number(req.n_bands)).map((b) => ({ label: b.band, freq_mhz: MHZ[String(b.band)] }));
  return bands.length ? { operating_bands: bands } : {};
}

// A socket that answers every solve at once.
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
    const req = JSON.parse(payload) as Body;
    if (!("geometry" in req) || typeof req._seq !== "number") return;
    asked.push(req);
    const reply = { ...invveeShape, feeds: undefined, geometry: req.geometry, _seq: req._seq, z0_ohms: 50, ...declared(req) };
    setTimeout(() => this.onmessage?.({ data: JSON.stringify(reply) } as MessageEvent), 0);
  }
  close() {}
}

beforeEach(() => {
  asked = [];
  vi.stubGlobal("WebSocket", EchoWebSocket);
  // jsdom has no canvas; nothing here reads a pixel.
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

async function open(search = "", examples = [FAN]) {
  const r = mountDesignSession({
    url: `/${search}`,
    examples,
    pinned: ["antenna", "smith"],
    routes: {
      "/geometry": (_url, init) => {
        const req = JSON.parse(String(init?.body)) as Body;
        asked.push(req);
        const body = { geometry: req.geometry, wires: [], ...declared(req) };
        return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as Response;
      },
    },
  });
  await sessionReady(r.container);
  return r;
}

const lcd = () => document.querySelector(".lcd-live")!.textContent;
const tabs = () => screen.queryByRole("group", { name: "Design bands" });
const tabNames = () => (tabs() ? within(tabs()!).getAllByRole("button").map((b) => b.textContent) : []);
const tabsAre = (...want: string[]) => untilDom(() => tabNames().join() === want.join());
const knob = (id: string) =>
  untilDom(() => document.querySelector<HTMLElement>(`[data-knob-id="${id}"] [role=slider], [data-knob-id="${id}"][role=slider]`));

async function press(id: string, key: string, times: number) {
  const k = await knob(id);
  for (let i = 0; i < times; i++) {
    await act(async () => {
      fireEvent.keyDown(k, { key });
    });
  }
}

describe("a design that declares its bands", () => {
  it("has a tab per band, and a tab moves the dial and nothing else", async () => {
    await open();
    await tabsAre("20 m", "17 m", "15 m", "12 m", "10 m");
    expect(lcd()).toBe("28.470");
    const before = window.location.search;
    fireEvent.click(within(tabs()!).getByText("17 m"));
    await untilDom(() => lcd() === "18.157" || lcd() === "18.158");
    expect(within(tabs()!).getByText("17 m").getAttribute("aria-pressed")).toBe("true");
    expect(within(tabs()!).getByText("10 m").getAttribute("aria-pressed")).toBe("false");
    expect(window.location.search).toBe(before);
  });

  it("turning a band's knob leaves the dial where it is", async () => {
    await open();
    await tabsAre("20 m", "17 m", "15 m", "12 m", "10 m");
    await press("bands.0.length_factor", "ArrowUp", 1);
    await untilDom(() => window.location.search.includes("bands.0.length_factor:0.489"));
    expect(lcd()).toBe("28.470");
  });

  it("the tabs and the Smith toggles follow the count, a hidden band staying hidden", async () => {
    await open("?view=Smith");
    await tabsAre("20 m", "17 m", "15 m", "12 m", "10 m");
    const group = await untilDom(() => screen.queryByRole("group", { name: "Bands on the Smith chart" }));
    const smith = () => within(group).getAllByRole("button").map((b) => [b.textContent, b.getAttribute("aria-pressed")]);
    expect(smith().map(([, on]) => on)).toEqual(["true", "true", "true", "true", "true"]);
    fireEvent.click(within(group).getByText("15 m"));
    await press("n_bands", "ArrowDown", 2);
    await tabsAre("20 m", "17 m", "15 m");
    expect(smith()).toEqual([
      ["20 m", "true"],
      ["17 m", "true"],
      ["15 m", "false"],
    ]);
    // One that comes back with the count is shown again.
    await press("n_bands", "ArrowUp", 1);
    await tabsAre("20 m", "17 m", "15 m", "12 m");
    expect(smith()[3]).toEqual(["12 m", "true"]);
    await untilDom(() => String(asked[asked.length - 1].band_freqs) === "14.3,18.1575,24.97");
    expect(lcd()).toBe("28.470");
  });
});

it("a list the reader switched off stays off when the count changes", async () => {
  await open();
  await tabsAre("20 m", "17 m", "15 m", "12 m", "10 m");
  fireEvent.click(document.querySelector(".opt-gear-btn")!);
  const on = screen.getByRole("menuitemcheckbox", { name: /Several bands at once/ });
  expect(on.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(on);
  await press("n_bands", "ArrowDown", 1);
  // The tabs are the design's bands still; the list is not switched back on.
  await tabsAre("20 m", "17 m", "15 m", "12 m");
  expect(on.getAttribute("aria-checked")).toBe("false");
  expect(asked[asked.length - 1].band_freqs).toBeUndefined();
});

it("a design that declares none has no tabs", async () => {
  const plain = { ...FAN, name: "multiband.plain", variants: ["default"], param_schema: [], variant_values: {} };
  await open("", [plain as ExampleDescriptor]);
  expect(tabs()).toBeNull();
});

describe("a link with a group's knobs", () => {
  it("opens on the values and is asked of the server whole", async () => {
    await open("?design=multiband.fandipole:pair_17_15&knobs=n_bands:3,bands.0.length_factor:0.4875,bands.2.length_factor:0.47:0.45:0.5");
    await tabsAre("17 m", "15 m", "20 m");
    await untilDom(() => window.location.search.includes("bands.2.length_factor:0.47:0.45:0.5"));
    const last = asked[asked.length - 1];
    expect(last.n_bands).toBe(3);
    expect((last.bands as unknown[]).slice(0, 3)).toEqual([
      { band: "17 m", length_factor: 0.4875 },
      { band: "15 m", length_factor: 0.4984 },
      { band: "20 m", length_factor: 0.47 },
    ]);
  });

  it("with a per-band frequency says what to use instead", async () => {
    await open("?design=multiband.fandipole&knobs=bands.0.freq:3.75,base:9");
    await untilDom(() => document.body.textContent?.includes("bands.0.freq is no longer a knob of this design"));
    expect(document.body.textContent).toContain("bands.0.length_factor");
  });
});
