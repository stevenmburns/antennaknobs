// The authoring 3-D view's drawing, without a canvas (lib/blocksTrace): what
// a selection lights, which frames it draws, which copies of a named point
// it labels, and the pass picker's rows, possible values greyed out.
import { describe, expect, it } from "vitest";
import {
  drawList,
  fitOf,
  groundGrid,
  ORBIT_PRESETS,
  orbitBasis,
  picksText,
  splitAtGround,
  togglePick,
  toScreen,
  wireAt,
  type TraceResponse,
} from "../lib/blocksTrace";
import { PROJECTIONS, type Vec3 } from "../lib/view";

// POST /blocks/trace's answer for this program (invented numbers), as the
// server gave it: a point A used by a stub inside two nested repeats whose
// inner count is the outer loop value (so rows i = 0 makes no stub and
// (i = 1, j = 1) never runs), an unused point U, and a fed wire.
//   point A (1,0,0); point U (0,0,5)
//   repeat rows: i < 3, each move (0,0,i)
//     repeat cols: j < i, each move (0,j,0)
//       wire stub: A -> (2,0,0)
//   wire_x feed: -1 -> 1, fed
const I = [
  [1, 0, 0, 0],
  [0, 1, 0, 0],
  [0, 0, 1, 0],
  [0, 0, 0, 1],
];
const at = (y: number, z: number) => [
  [1, 0, 0, 0],
  [0, 1, 0, y],
  [0, 0, 1, z],
  [0, 0, 0, 1],
];
const TRACE: TraceResponse = {
  errors: [],
  wires: [
    { p0: [1, 0, 1], p1: [2, 0, 1], ex: false, block: "stub", pass: { rows: 1, cols: 0 } },
    { p0: [1, 0, 2], p1: [2, 0, 2], ex: false, block: "stub", pass: { rows: 2, cols: 0 } },
    { p0: [1, 1, 2], p1: [2, 1, 2], ex: false, block: "stub", pass: { rows: 2, cols: 1 } },
    { p0: [-1, 0, 0], p1: [1, 0, 0], ex: true, block: "feed", pass: {} },
  ],
  frames: [
    { block: "pA", pass: {}, matrix: I },
    { block: "pU", pass: {}, matrix: I },
    { block: "rows", pass: { rows: 0 }, matrix: I },
    { block: "rows", pass: { rows: 1 }, matrix: at(0, 1) },
    { block: "cols", pass: { rows: 1, cols: 0 }, matrix: at(0, 1) },
    { block: "stub", pass: { rows: 1, cols: 0 }, matrix: at(0, 1) },
    { block: "rows", pass: { rows: 2 }, matrix: at(0, 2) },
    { block: "cols", pass: { rows: 2, cols: 0 }, matrix: at(0, 2) },
    { block: "stub", pass: { rows: 2, cols: 0 }, matrix: at(0, 2) },
    { block: "cols", pass: { rows: 2, cols: 1 }, matrix: at(1, 2) },
    { block: "stub", pass: { rows: 2, cols: 1 }, matrix: at(1, 2) },
    { block: "feed", pass: {}, matrix: I },
  ],
  points: [
    {
      name: "A",
      block: "pA",
      used: true,
      copies: [
        { world: [1, 0, 1], uses: [{ block: "stub", pass: { rows: 1, cols: 0 } }] },
        { world: [1, 0, 2], uses: [{ block: "stub", pass: { rows: 2, cols: 0 } }] },
        { world: [1, 1, 2], uses: [{ block: "stub", pass: { rows: 2, cols: 1 } }] },
      ],
    },
    { name: "U", block: "pU", used: false, copies: [{ world: [0, 0, 5], uses: [] }] },
  ],
  passes: [
    { block: "rows", var: "i", values: [0, 1, 2] },
    { block: "cols", var: "j", values: [0, 1] },
  ],
  blocks: {
    pA: { kind: "point", parent: null },
    pU: { kind: "point", parent: null },
    rows: { kind: "repeat", parent: null },
    cols: { kind: "repeat", parent: "rows" },
    stub: { kind: "wire", parent: "cols" },
    feed: { kind: "wire_x", parent: null },
  },
};

const lit = (l: ReturnType<typeof drawList>) => l.wires.flatMap((w, i) => (w.lit ? [i] : []));
const named = (l: ReturnType<typeof drawList>) =>
  l.points.filter((p) => p.named).map((p) => `${p.name}@${p.at.join(",")}`);
const possible = (l: ReturnType<typeof drawList>) =>
  Object.fromEntries(l.picker.map((r) => [r.block, r.values.map((v) => (v.possible ? v.value : `(${v.value})`))]));

describe("drawList", () => {
  it("with nothing selected: every wire, the fed one marked, every copy named, no frames, no picker", () => {
    const l = drawList(TRACE, null, {});
    expect(l.wires.map((w) => w.fed)).toEqual([false, false, false, true]);
    expect(lit(l)).toEqual([]);
    expect(l.frames).toEqual([]);
    expect(l.picker).toEqual([]);
    expect(named(l)).toEqual(["A@1,0,1", "A@1,0,2", "A@1,1,2", "U@0,0,5"]);
    expect(l.points.find((p) => p.name === "U")!.unused).toBe(true);
  });

  it("a selected wire block lights its wires, draws its frames and offers its passes", () => {
    const l = drawList(TRACE, "stub", {});
    expect(lit(l)).toEqual([0, 1, 2]);
    expect(l.frames.map((f) => f.origin)).toEqual([
      [0, 0, 1],
      [0, 0, 2],
      [0, 1, 2],
    ]);
    expect(l.frames[0].axes).toEqual([
      [1, 0, 0],
      [0, 1, 0],
      [0, 0, 1],
    ]);
    expect(l.picker.map((r) => r.label)).toEqual(["repeat i · rows", "repeat j · cols"]);
    // No stub runs with i = 0: greyed.
    expect(possible(l)).toEqual({ rows: ["(0)", 1, 2], cols: [0, 1] });
  });

  it("a pick narrows the highlight, the frames and the named copies, and greys what cannot go with it", () => {
    const l = drawList(TRACE, "stub", { rows: 1 });
    expect(lit(l)).toEqual([0]);
    expect(l.frames.map((f) => f.origin)).toEqual([[0, 0, 1]]);
    // A's other copies stay, unnamed; the unused U keeps its name.
    expect(named(l)).toEqual(["A@1,0,1", "U@0,0,5"]);
    expect(l.points.filter((p) => !p.named).map((p) => p.at)).toEqual([
      [1, 0, 2],
      [1, 1, 2],
    ]);
    // With i = 1 there is no j = 1; another i is still possible.
    expect(possible(l)).toEqual({ rows: ["(0)", 1, 2], cols: [0, "(1)"] });
    expect(l.picker[0].values.map((v) => v.picked)).toEqual([false, true, false]);
  });

  it("a block with a body stands for its body", () => {
    const l = drawList(TRACE, "rows", { cols: 1 });
    expect(lit(l)).toEqual([2]);
    // Its own frames: one per pass, a pick on the inner repeat not
    // constraining them.
    expect(l.frames.map((f) => f.origin)).toEqual([
      [0, 0, 0],
      [0, 0, 1],
      [0, 0, 2],
    ]);
    expect(named(l)).toEqual(["A@1,1,2", "U@0,0,5"]);
  });

  it("a selected point names its copies; a selection touching no point names them all", () => {
    expect(named(drawList(TRACE, "pA", { rows: 2 }))).toEqual(["A@1,0,2", "A@1,1,2", "U@0,0,5"]);
    expect(named(drawList(TRACE, "feed", {}))).toEqual(["A@1,0,1", "A@1,0,2", "A@1,1,2", "U@0,0,5"]);
    expect(drawList(TRACE, "feed", {}).picker).toEqual([]);
    expect(lit(drawList(TRACE, "feed", {}))).toEqual([3]);
  });

  it("a selection the trace does not have is no selection", () => {
    expect(drawList(TRACE, "/body/9", {})).toEqual(drawList(TRACE, null, {}));
  });
});

describe("picks", () => {
  it("toggle: picking the picked value clears it", () => {
    expect(togglePick({}, "rows", 1)).toEqual({ rows: 1 });
    expect(togglePick({ rows: 1 }, "rows", 2)).toEqual({ rows: 2 });
    expect(togglePick({ rows: 1, cols: 0 }, "rows", 1)).toEqual({ cols: 0 });
  });

  it("reads back in program order, a both_sides by its side", () => {
    const both: TraceResponse = {
      ...TRACE,
      passes: [...TRACE.passes, { block: "arms", var: "side", values: [0, 1] }],
      blocks: { ...TRACE.blocks, arms: { kind: "both_sides", parent: null } },
    };
    expect(picksText(both, { cols: 0, rows: 2, arms: 1 })).toBe("i = 2, j = 0, both sides · arms: mirrored");
  });
});

describe("the camera", () => {
  it("each preset is the Antenna view's projection of the same name", () => {
    for (const p of ORBIT_PRESETS) {
      const want = PROJECTIONS.find((q) => q.id === p.id)!;
      const { h, v } = orbitBasis(p.yaw, p.pitch);
      for (let a = 0; a < 3; a++) {
        expect(h[a]).toBeCloseTo(want.h[a], 12);
        expect(v[a]).toBeCloseTo(want.v[a], 12);
      }
    }
  });

  it("a click on a wire finds the block that made it", () => {
    const l = drawList(TRACE, null, {});
    const top = ORBIT_PRESETS.find((p) => p.id === "xz")!;
    const screen = toScreen({ yaw: top.yaw, pitch: top.pitch, zoom: 1, panX: 0, panY: 0 }, fitOf(l), 400, 300);
    const mid = (a: Vec3, b: Vec3): Vec3 => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
    const [x, y] = screen(mid(TRACE.wires[3].p0, TRACE.wires[3].p1));
    expect(wireAt(l, screen, x, y)).toBe("feed");
    const [sx, sy] = screen(mid(TRACE.wires[1].p0, TRACE.wires[1].p1));
    expect(wireAt(l, screen, sx, sy + 2)).toBe("stub");
    expect(wireAt(l, screen, 2, 2)).toBeNull();
  });
});

describe("the ground under the authoring view (2026-11-30)", () => {
  const wires = (...ws: [Vec3, Vec3][]) =>
    ({ wires: ws.map(([p0, p1]) => ({ p0, p1, fed: false, block: "b", lit: false })), frames: [], points: [], pickers: [] }) as unknown as ReturnType<typeof drawList>;

  it("the fit always holds z = 0, so a raised design shows its height", () => {
    const l = wires([[-5, 0, 10], [5, 0, 10]]);
    const f = fitOf(l);
    // The sphere reaches the ground under the wire.
    expect(f.centre[2]).toBeCloseTo(5);
    expect(f.radius).toBeGreaterThanOrEqual(Math.hypot(10, 10) / 2 - 1e-9);
  });

  it("the grid lies on z = 0, under the wires, on round coordinates", () => {
    const l = wires([[-5, 0, 10], [5, 0, 10]]);
    const g = groundGrid(l, fitOf(l));
    expect(g.lines.length).toBeGreaterThan(4);
    for (const [a, b] of g.lines) {
      expect(a[2]).toBe(0);
      expect(b[2]).toBe(0);
    }
    const xs = g.lines.flatMap(([a, b]) => [a[0], b[0]]);
    expect(Math.min(...xs)).toBeLessThanOrEqual(-5);
    expect(Math.max(...xs)).toBeGreaterThanOrEqual(5);
    // A line through the origin: the steps are round, centred on a step.
    expect(g.lines.some(([a, b]) => a[0] === 0 && b[0] === 0)).toBe(true);
    expect(g.corner[2]).toBe(0);
  });

  it("a vertical still has a grid at its base", () => {
    const l = wires([[2, 3, 0], [2, 3, 10]]);
    const g = groundGrid(l, fitOf(l));
    const xs = g.lines.flatMap(([a, b]) => [a[0], b[0]]);
    expect(Math.max(...xs) - Math.min(...xs)).toBeGreaterThan(0);
    expect(Math.min(...xs)).toBeLessThan(2);
    expect(Math.max(...xs)).toBeGreaterThan(2);
  });

  it("a wire through the ground splits there; its buried part is the below run", () => {
    expect(splitAtGround([0, 0, 1], [0, 0, 5])).toEqual({ above: [[0, 0, 1], [0, 0, 5]], below: null });
    expect(splitAtGround([0, 0, -1], [4, 0, -1])).toEqual({ above: null, below: [[0, 0, -1], [4, 0, -1]] });
    const s = splitAtGround([0, 0, 2], [4, 0, -2]);
    expect(s.above).toEqual([[0, 0, 2], [2, 0, 0]]);
    expect(s.below).toEqual([[2, 0, 0], [4, 0, -2]]);
    const r = splitAtGround([4, 0, -2], [0, 0, 2]);
    expect(r.below).toEqual([[4, 0, -2], [2, 0, 0]]);
    expect(r.above).toEqual([[2, 0, 0], [0, 0, 2]]);
  });
});
