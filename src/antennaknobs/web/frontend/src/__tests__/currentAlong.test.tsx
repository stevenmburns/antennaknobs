// The "Current along wire" view (AK#2467): the payload's arithmetic (it is
// the CLI's `current convergence`, so the two read the same numbers) and the
// panel: its wire picker, its three panels, the curves it keeps, and the
// pulse basis drawn as its staircase.
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { CurrentAlongChart } from "../components/charts/CurrentAlongChart";
import { useKeptCurves } from "../components/session/useKeptCurves";
import {
  amplitude,
  type CurrentAlongPayload,
  type CurrentAlongViewData,
  type CurrentAlongWire,
  curveOf,
  difference,
  phaseDeg,
  pickReference,
  relL2,
  sameAxis,
  samples,
} from "../lib/currentAlong";

const P = 5;

/** A wire of length `L` whose current is `f(s)` at the grid's 5 points. */
function wire(n: number, name: string, L: number, f: (s: number) => [number, number]): CurrentAlongWire {
  const s = [0, 0.25, 0.5, 0.75, 1].map((u) => u * L);
  return {
    number: n,
    name,
    length_m: L,
    closed: false,
    junctions_s: [],
    sample_arc: s,
    currents_re: s.map((x) => f(x)[0]),
    currents_im: s.map((x) => f(x)[1]),
    grid_index: [0, 1, 2, 3, 4],
  };
}

function payload(basis: string, segments: number, k = 1): CurrentAlongPayload {
  return {
    basis,
    segments,
    staircase: false,
    points: P,
    wires: [
      wire(1, "dip", 10, (s) => [k * Math.sin((Math.PI * s) / 10), 0]),
      wire(2, "stem", 3, (s) => [0, k * (1 - s / 3)]),
    ],
    ports: [{ name: "feed", wire: 0, s: 5 }],
    i_feed: [k, 0],
  };
}

/** A pulse wire of 2 segments: one constant each, the knot sampled twice. */
const PULSE: CurrentAlongPayload = {
  basis: "pulse",
  segments: 2,
  staircase: true,
  points: 3,
  wires: [
    {
      number: 1,
      name: "dip",
      length_m: 10,
      closed: false,
      junctions_s: [],
      sample_arc: [0, 5, 5, 10],
      currents_re: [0.4, 0.4, 0.9, 0.9],
      currents_im: [0, 0, 0, 0],
      grid_index: [0, 2, 3],
    },
  ],
  ports: [],
  i_feed: null,
};

const result = (p: CurrentAlongPayload | null, more: Partial<CurrentAlongViewData> = {}): CurrentAlongViewData => ({
  payload: p,
  solveId: p ? "s1" : null,
  loading: false,
  stale: false,
  error: null,
  ...more,
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const legendRows = () => [...document.querySelectorAll(".chart-legend-row")].map((r) => r.textContent);
const keptRows = () => [...document.querySelectorAll(".chart-legend-pin")].map((r) => r.textContent?.replace(/×$/, ""));

const panelHeights = () =>
  [...document.querySelectorAll("svg.current-along-panel")].map((e) => Number(e.getAttribute("height")));

/** A laid-out plots box (jsdom lays nothing out): its size, its caption's
 *  height, and a ResizeObserver that reports at once. */
function measurePlots(height: number, width: number, axis: number) {
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("current-along-plots") ? height : 0;
  });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("current-along-plots") ? width : 0;
  });
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("current-along-axis") ? axis : 0;
  });
  vi.stubGlobal(
    "ResizeObserver",
    class {
      cb: () => void;
      constructor(cb: () => void) {
        this.cb = cb;
      }
      observe() {
        this.cb();
      }
      unobserve() {}
      disconnect() {}
    },
  );
}

function series(panel: string): { key: string; xs: number[]; ys: (number | null)[] }[] {
  const el = document.querySelector(`svg[data-panel="${panel}"]`);
  if (!el) throw new Error(`no ${panel} panel`);
  return JSON.parse(el.getAttribute("data-series") ?? "[]");
}

describe("the arithmetic", () => {
  it("scales as solved or over the feed current", () => {
    const c = curveOf(payload("bs2", 31, 2), "a")!;
    expect(samples(c, 0, "source")!.re[2]).toBeCloseTo(2);
    expect(samples(c, 0, "feed")!.re[2]).toBeCloseTo(1);
    const none = curveOf({ ...payload("bs2", 31), i_feed: null }, "b")!;
    expect(samples(none, 0, "feed")).toBeNull();
    expect(curveOf({ refused: "no" }, "x")).toBeNull();
  });

  it("reads the error the CLI reads: 0 against itself, the scale difference otherwise", () => {
    const a = curveOf(payload("bs2", 61), "a")!;
    const b = curveOf(payload("razor2p", 40, 1.1), "b")!;
    expect(relL2(a, a, "source")).toBe(0);
    expect(relL2(b, a, "source")).toBeCloseTo(0.1, 12);
    // Shape alone: over the feed current the two are one curve.
    expect(relL2(b, a, "feed")).toBeCloseTo(0, 12);
    const d = difference(b, a, 0, "source")!;
    expect(Math.max(...d.d)).toBeCloseTo(0.1, 12);
  });

  it("compares nothing across axes", () => {
    const a = curveOf(payload("bs2", 61), "a")!;
    const moved = curveOf({ ...payload("bs2", 61), wires: [wire(1, "dip", 12, () => [1, 0])] }, "m")!;
    expect(sameAxis(a, moved)).toBe(false);
    expect(relL2(moved, a, "source")).toBeNull();
  });

  it("picks the bs2 curve with the most segments, else the most", () => {
    const c = (b: string, n: number) => curveOf(payload(b, n), `${b}${n}`)!;
    expect(pickReference([c("razor2p", 200), c("bs2", 31), c("bs2", 61)])!.label).toBe("bs2 N=61");
    expect(pickReference([c("razor2p", 40), c("pulse", 81)])!.label).toBe("pulse N=81");
    expect(pickReference([])).toBeNull();
  });

  it("unwraps the phase through ±180° and leaves a zero blank", () => {
    const ang = [170, 178, -176, -170].map((d) => (d * Math.PI) / 180);
    const ph = phaseDeg([0, ...ang.map(Math.cos)], [0, ...ang.map(Math.sin)]);
    expect(ph[0]).toBeNull();
    expect(ph.slice(1).map((v) => Math.round(v!))).toEqual([170, 178, 184, 190]);
    expect(amplitude([3], [4])).toEqual([5]);
    expect(amplitude([1], [0], true)).toEqual([0]);
  });
});

describe("the panel", () => {
  it("draws amplitude, phase and difference for the picked wire, with the feed marked", () => {
    render(<CurrentAlongChart data={result(payload("bs2", 31))} size={400} fill={true} />);
    expect(["amplitude", "phase", "difference"].map((p) => series(p).length)).toEqual([1, 1, 1]);
    const markers = JSON.parse(document.querySelector('svg[data-panel="amplitude"]')!.getAttribute("data-markers")!);
    expect(markers).toEqual([{ s: 5, kind: "feed", label: "feed, s = 5.000 m" }]);
    expect(series("amplitude")[0].xs).toEqual([0, 2.5, 5, 7.5, 10]);
    // The wire picker lists every design wire and redraws on the pick.
    const pick = screen.getByLabelText("Wire") as HTMLSelectElement;
    expect([...pick.options].map((o) => o.text)).toEqual(["1 dip", "2 stem"]);
    fireEvent.change(pick, { target: { value: "1" } });
    expect(series("amplitude")[0].xs).toEqual([0, 0.75, 1.5, 2.25, 3]);
    expect(series("amplitude")[0].ys[0]).toBeCloseTo(1);
  });

  it("keeps a curve and draws the next solve beside it, dashed, against the reference", () => {
    const { rerender } = render(
      <CurrentAlongChart data={result(payload("bs2", 61), { context: "slot A, N=31" })} size={400} fill={true} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Keep curve" }));
    rerender(<CurrentAlongChart data={result(payload("razor2p", 40, 1.1), { context: "slot B, N=15" })} size={400} fill={true} />);
    expect(series("amplitude")).toHaveLength(2);
    // The legend reads first: the live solve's entry, the kept curve's pin,
    // each with its rel L2 against the reference, the reference marked.
    expect(legendRows()).toEqual(["this solve: razor2p, 40 seg (slot B, N=15) · rel L2 0.100"]);
    expect(keptRows()).toEqual(["bs2, 61 seg (slot A, N=31) · reference"]);
    expect(document.querySelector(".current-along")!.getAttribute("data-reference")).toBe("bs2, 61 seg (slot A, N=31)");
    const dashes = [...document.querySelectorAll('svg[data-panel="amplitude"] polyline')].map((l) => l.getAttribute("stroke-dasharray"));
    expect(dashes).toEqual(["6 4", null]);
  });

  it("hides and shows a kept curve from its legend row, and deletes it", () => {
    const { rerender } = render(<CurrentAlongChart data={result(payload("bs2", 61))} size={400} fill={true} />);
    fireEvent.click(screen.getByRole("button", { name: "Keep curve" }));
    // Kept twice over the same solve is one curve.
    expect((screen.getByRole("button", { name: "Keep curve" }) as HTMLButtonElement).disabled).toBe(true);
    rerender(<CurrentAlongChart data={result(payload("razor2p", 40, 1.1))} size={400} fill={true} />);
    const toggle = screen.getByLabelText("Show pin bs2, 61 seg · reference") as HTMLInputElement;
    // The whole row is the toggle: tapping the label hides the curve.
    fireEvent.click(screen.getByText("bs2, 61 seg · reference"));
    expect(toggle.checked).toBe(false);
    expect(series("amplitude")).toHaveLength(1);
    // Hidden, it is no longer the reference: the live solve is.
    expect(legendRows()).toEqual(["this solve: razor2p, 40 seg · reference"]);
    expect(keptRows()).toEqual(["bs2, 61 seg"]);
    fireEvent.click(screen.getByLabelText("Show pin bs2, 61 seg"));
    expect(series("amplitude")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Delete pin bs2, 61 seg · reference" }));
    expect(keptRows()).toEqual([]);
    expect(series("amplitude")).toHaveLength(1);
    // No CSV button: a kept curve is not a sweep.
    expect(screen.queryByRole("button", { name: /as CSV/ })).toBeNull();
  });

  it("lists a kept curve of another axis greyed with why, and draws it not", () => {
    const { rerender } = render(<CurrentAlongChart data={result(payload("bs2", 61))} size={400} fill={true} />);
    fireEvent.click(screen.getByRole("button", { name: "Keep curve" }));
    const moved = { ...payload("bs2", 31), wires: [wire(1, "dip", 12, () => [1, 0])] };
    rerender(<CurrentAlongChart data={result(moved)} size={400} fill={true} />);
    expect(series("amplitude")).toHaveLength(1);
    const row = document.querySelector(".chart-legend-pin")!;
    expect(row.classList).toContain("is-greyed");
    expect(row.getAttribute("data-drawable")).toBe("0");
    expect(row.textContent).toMatch(/its s is not this solve's/);
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(document.querySelector(".chart-legend-pin")).toBeNull();
  });

  it("keeps its curves in the session: unmounted and mounted again, the view still has them", () => {
    // The session owns the store; the view comes and goes, as a phone's
    // page swipe or a view switch takes it away and brings it back.
    function Session({ shown, p }: { shown: boolean; p: CurrentAlongPayload }) {
      const keptCurves = useKeptCurves();
      return shown ? <CurrentAlongChart data={result(p)} keptCurves={keptCurves} size={400} fill={true} /> : <div />;
    }
    const { rerender } = render(<Session shown={true} p={payload("bs2", 61)} />);
    fireEvent.click(screen.getByRole("button", { name: "Keep curve" }));
    rerender(<Session shown={false} p={payload("bs2", 61)} />);
    expect(document.querySelector(".current-along")).toBeNull();
    rerender(<Session shown={true} p={payload("razor2p", 40, 1.1)} />);
    expect(keptRows()).toEqual(["bs2, 61 seg · reference"]);
    expect(series("amplitude")).toHaveLength(2);
  });

  it("names a single design wire in words instead of a greyed-out picker", () => {
    const one = { ...payload("bs2", 31), wires: [wire(1, "wires 1–3", 10, () => [1, 0])] };
    render(<CurrentAlongChart data={result(one)} size={400} fill={true} />);
    expect(screen.queryByLabelText("Wire")).toBeNull();
    expect(screen.getByTestId("one-wire").textContent).toBe("1 wire: wires 1–3");
  });

  it("folds the legend to its chip on a phone, and opens it on a tap", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
    const { rerender } = render(<CurrentAlongChart data={result(payload("bs2", 61))} size={360} fill={true} />);
    fireEvent.click(screen.getByRole("button", { name: "Keep curve" }));
    rerender(<CurrentAlongChart data={result(payload("razor2p", 40))} size={360} fill={true} />);
    const chip = screen.getByRole("button", { name: /^Show the legend/ });
    expect(chip.textContent).toBe("1 curve · 1 pin ▾");
    expect(document.querySelector(".chart-legend")).toBeNull();
    fireEvent.click(chip);
    expect(keptRows()).toHaveLength(1);
    // The controls stay on the page while the legend is folded or open.
    expect(screen.getByRole("button", { name: "Keep curve" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Clear" })).toBeTruthy();
  });

  it("splits a phone page's measured free height among its panels, so nothing runs under the dots", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
    measurePlots(200, 374, 15);
    render(<CurrentAlongChart data={result(payload("bs2", 61))} size={316} fill={true} />);
    const hs = panelHeights();
    // 200 - 15 caption - 3x16 labels - 2x4 bare feet - 22 tick row = 107; 35 each.
    expect(hs).toEqual([35 + 16 + 4, 35 + 16 + 4, 35 + 16 + 22]);
    expect(hs.reduce((a, b) => a + b, 0)).toBeLessThanOrEqual(200 - 15);
    expect(document.querySelector('svg[data-panel="amplitude"]')?.getAttribute("width")).toBe("374");
  });

  it("keeps the desktop's square split whatever the box measures", () => {
    measurePlots(200, 374, 15);
    render(<CurrentAlongChart data={result(payload("bs2", 61))} size={400} fill={true} />);
    expect(panelHeights()).toEqual([112, 112, 112]);
    expect(document.querySelector('svg[data-panel="amplitude"]')?.getAttribute("width")).toBe("400");
  });

  it("draws the pulse basis as its staircase: two samples at a knot, a step between", () => {
    render(<CurrentAlongChart data={result(PULSE)} size={400} fill={true} />);
    const [amp] = series("amplitude");
    expect(amp.xs).toEqual([0, 5, 5, 10]);
    expect(amp.ys).toEqual([0.4, 0.4, 0.9, 0.9]);
    // One polyline through both samples at s = 5: a vertical riser, no ramp.
    const pts = document
      .querySelector('svg[data-panel="amplitude"] polyline')!
      .getAttribute("points")!
      .split(" ")
      .map((p) => p.split(",").map(Number));
    expect(pts).toHaveLength(4);
    expect(pts[1][0]).toBe(pts[2][0]);
    expect(pts[1][1]).not.toBe(pts[2][1]);
    expect(pts[0][1]).toBe(pts[1][1]);
  });

  it("says why when the server could not put the currents on the design's axis", () => {
    render(<CurrentAlongChart data={result({ refused: "solved wire 2 lies on no wire" })} size={400} fill={true} />);
    expect(screen.getByRole("alert").textContent).toBe("solved wire 2 lies on no wire");
  });

  it("says it is reading while the solve's currents are fetched, the last curve kept up dimmed", () => {
    const { rerender } = render(<CurrentAlongChart data={result(null, { loading: true })} size={400} fill={true} />);
    expect(screen.getByRole("status").textContent).toBe("Reading the currents…");
    expect(document.querySelector("svg.current-along-panel")).toBeNull();
    rerender(<CurrentAlongChart data={result(payload("bs2", 31), { loading: true, stale: true })} size={400} fill={true} />);
    expect(screen.getByRole("status").textContent).toMatch(/the curve shown is the last solve's/);
    expect(document.querySelector(".current-along-fill.stale")).not.toBeNull();
    expect(series("amplitude")).toHaveLength(1);
    rerender(<CurrentAlongChart data={result(null, { error: "The currents could not be fetched (the server answered 500)." })} size={400} fill={true} />);
    expect(screen.getByText(/server answered 500/)).toBeTruthy();
  });

  it("draws a thumbnail as the live amplitude alone, only at a rail miniature's size", () => {
    render(<CurrentAlongChart data={result(payload("bs2", 31))} size={120} fill={false} />);
    expect(document.querySelectorAll("svg.current-along-panel")).toHaveLength(1);
    expect(screen.queryByLabelText("Wire")).toBeNull();
  });

  it("draws in full in a chart square too, not only over a whole stage", () => {
    // `fill` is the stage layout, not "full or miniature": a page-sized
    // square is the whole view (the phone-page miniature, AK#2467).
    render(<CurrentAlongChart data={result(payload("bs2", 31))} size={390} fill={false} />);
    expect(screen.getByLabelText("Wire")).toBeTruthy();
    expect(document.querySelectorAll("svg.current-along-panel")).toHaveLength(3);
  });
});
