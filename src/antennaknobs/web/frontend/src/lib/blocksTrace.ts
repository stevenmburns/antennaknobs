// The authoring 3-D view of "Design with blocks" (docs/design/block-builder.md,
// Decisions, "The authoring view", Steve 2026-11-29): what POST /blocks/trace answers,
// and the pure half of the drawing. `drawList` turns a trace, the outline's
// selected block and the passes picked into what to draw; `fitOf`, `toScreen`
// and `wireAt` place it on a canvas and find the wire under a click. The
// canvas component (components/blocks/AuthoringView.tsx) only paints the list.
//
// A PASS is where in the program's repeats and both_sides something ran: each
// enclosing repeat block's loop value and each enclosing both_sides block's
// side (0 as drawn, 1 mirrored), keyed by block (its id or JSON pointer, the
// key errors use). The TransformStack prototype (branch geometry-proto) keyed
// a Python line; here the unit is a block.

import { cross3, dot3, type Vec3 } from "./view";
import type { BlockErr } from "./blocks";

export type Pass = Record<string, number>;
export type TraceWire = { p0: Vec3; p1: Vec3; ex: boolean; block: string; pass: Pass };
/** A frame a block ran in: its 4×4 matrix, rows. */
export type TraceFrame = { block: string; pass: Pass; matrix: number[][] };
export type TraceUse = { block: string; pass: Pass };
export type TracePoint = {
  name: string;
  /** The point (or mirror point) block that made it. */
  block: string;
  used: boolean;
  /** One per distinct world position the wires using it put it at; for an
   *  unused point, one copy where it was made (no uses), or none. */
  copies: { world: Vec3; uses: TraceUse[] }[];
};
/** `planes` only on a both_sides over several planes: side n is mirrored
 *  across planes[j] when bit (planes.length - 1 - j) of n is set. */
export type TracePasses = { block: string; var: string; values: number[]; planes?: string[] };
export type TraceResponse = {
  errors: BlockErr[];
  wires: TraceWire[];
  frames: TraceFrame[];
  points: TracePoint[];
  passes: TracePasses[];
  blocks: Record<string, { kind: string; parent: string | null }>;
};

/** The passes picked: a value per repeat or both_sides block. */
export type Picks = Record<string, number>;

export type DrawWire = { p0: Vec3; p1: Vec3; fed: boolean; block: string; lit: boolean };
export type DrawFrame = { block: string; origin: Vec3; axes: [Vec3, Vec3, Vec3] };
/** A copy of a named point: labelled (`named`), or a faint unnamed dot. */
export type DrawPoint = { name: string; at: Vec3; named: boolean; unused: boolean; block: string };
export type PickerValue = { value: number; label: string; picked: boolean; possible: boolean };
export type PickerRow = { block: string; label: string; values: PickerValue[] };
export type DrawList = {
  wires: DrawWire[];
  frames: DrawFrame[];
  points: DrawPoint[];
  /** The pass picker's rows: the repeats and both_sides the selected block's
   *  frames, wires and point uses run in. Empty without a selection. */
  picker: PickerRow[];
};

/** Whether `block` is `sel` or inside it. */
export function within(trace: TraceResponse, block: string, sel: string): boolean {
  let b: string | null = block;
  for (let guard = 0; b !== null && guard < 1000; guard++) {
    if (b === sel) return true;
    b = trace.blocks[b]?.parent ?? null;
  }
  return false;
}

/** Whether a thing that ran in `pass` is in the passes picked: a pick on a
 *  block the thing is not inside does not constrain it. */
export function matches(pass: Pass, picks: Picks): boolean {
  for (const [k, v] of Object.entries(picks)) if (k in pass && pass[k] !== v) return false;
  return true;
}

function valueLabel(kind: string | undefined, d: TracePasses, value: number): string {
  if (kind === "both_sides") {
    if (value === 0) return "as drawn";
    const planes = d.planes ?? [];
    if (planes.length < 2) return "mirrored";
    const k = planes.length;
    return `mirrored ${planes.filter((_, j) => (value >> (k - 1 - j)) & 1).join(", ")}`;
  }
  return `${d.var} = ${value}`;
}

/** A picker row's name: the block's kind, and its id when it has one (a
 *  JSON pointer says nothing to a reader). */
function rowLabel(kind: string | undefined, d: TracePasses): string {
  const what = kind === "both_sides" ? "both sides" : `repeat ${d.var}`;
  return d.block.startsWith("/") ? what : `${what} · ${d.block}`;
}

const column = (m: number[][], j: number): Vec3 => [m[0][j], m[1][j], m[2][j]];

export function drawList(trace: TraceResponse, selected: string | null, picks: Picks): DrawList {
  const sel = selected !== null && selected in trace.blocks ? selected : null;
  const selWires = (w: TraceWire) => sel !== null && within(trace, w.block, sel);
  const wires: DrawWire[] = trace.wires.map((w) => ({
    p0: w.p0,
    p1: w.p1,
    fed: w.ex,
    block: w.block,
    lit: selWires(w) && matches(w.pass, picks),
  }));

  const selFrames = sel === null ? [] : trace.frames.filter((f) => f.block === sel);
  const frames: DrawFrame[] = selFrames
    .filter((f) => matches(f.pass, picks))
    .map((f) => ({
      block: f.block,
      origin: column(f.matrix, 3),
      axes: [column(f.matrix, 0), column(f.matrix, 1), column(f.matrix, 2)],
    }));

  // The uses the selection stands for: those of wires it made (a block with
  // a body stands for its body), or every use of the point it made.
  const selUse = (p: TracePoint, u: TraceUse) =>
    sel !== null && (p.block === sel || within(trace, u.block, sel));
  const selUses: TraceUse[] = [];
  for (const p of trace.points)
    for (const c of p.copies) for (const u of c.uses) if (selUse(p, u)) selUses.push(u);
  // A selection that touches no point (a let, say) names them as no
  // selection does.
  const byUse = selUses.length > 0;
  const points: DrawPoint[] = [];
  for (const p of trace.points)
    for (const c of p.copies) {
      const named = !p.used
        ? true
        : c.uses.some((u) => (!byUse || selUse(p, u)) && matches(u.pass, picks));
      points.push({ name: p.name, at: c.world, named, unused: !p.used, block: p.block });
    }

  // The picker: every repeat or both_sides the selection's things ran in,
  // in program order. A value is possible when some one of those things ran
  // in it together with the other picks made.
  const items: Pass[] = [
    ...selFrames.map((f) => f.pass),
    ...trace.wires.filter(selWires).map((w) => w.pass),
    ...selUses.map((u) => u.pass),
  ];
  const dims = new Set(items.flatMap((p) => Object.keys(p)));
  const picker: PickerRow[] = trace.passes
    .filter((d) => dims.has(d.block))
    .map((d) => {
      const kind = trace.blocks[d.block]?.kind;
      const others: Picks = { ...picks };
      delete others[d.block];
      return {
        block: d.block,
        label: rowLabel(kind, d),
        values: d.values.map((value) => ({
          value,
          label: valueLabel(kind, d, value),
          picked: picks[d.block] === value,
          possible: items.some((p) => p[d.block] === value && matches(p, others)),
        })),
      };
    });
  return { wires, frames, points, picker };
}

/** The picks a pass picker row's button makes: picking the picked value
 *  again clears it. */
export function togglePick(picks: Picks, block: string, value: number): Picks {
  const next = { ...picks };
  if (next[block] === value) delete next[block];
  else next[block] = value;
  return next;
}

/** "k = 1, both sides · arms: mirrored" for the picks still in the trace. */
export function picksText(trace: TraceResponse, picks: Picks): string {
  return trace.passes
    .filter((d) => d.block in picks)
    .map((d) => {
      const kind = trace.blocks[d.block]?.kind;
      const v = valueLabel(kind, d, picks[d.block]);
      return kind === "both_sides" ? `${rowLabel(kind, d)}: ${v}` : v;
    })
    .join(", ");
}

// --- the camera -----------------------------------------------------------------

/** Where the authoring view looks from: `yaw` about z and `pitch` above the
 *  xy plane, in degrees, plus a zoom and pan on top of the fit view. */
export type OrbitCamera = { yaw: number; pitch: number; zoom: number; panX: number; panY: number };

/** The views the Antenna view offers (lib/view PROJECTIONS), as orbits. */
export const ORBIT_PRESETS: { id: "iso" | "xy" | "xz" | "yz"; label: string; yaw: number; pitch: number }[] = [
  { id: "iso", label: "Iso", yaw: 45, pitch: (Math.asin(1 / Math.sqrt(3)) * 180) / Math.PI },
  { id: "xy", label: "Top", yaw: -90, pitch: 90 },
  { id: "xz", label: "Front", yaw: -90, pitch: 0 },
  { id: "yz", label: "Side", yaw: 0, pitch: 0 },
];
export const DEFAULT_ORBIT: OrbitCamera = { yaw: ORBIT_PRESETS[0].yaw, pitch: ORBIT_PRESETS[0].pitch, zoom: 1, panX: 0, panY: 0 };

/** The screen basis of an orbit: `h` to the right, `v` up, the camera ray
 *  (toward the viewer) h × v, as lib/view's PROJECTIONS have it. */
export function orbitBasis(yaw: number, pitch: number): { h: Vec3; v: Vec3 } {
  const y = (yaw * Math.PI) / 180;
  const p = (pitch * Math.PI) / 180;
  const ray: Vec3 = [Math.cos(p) * Math.cos(y), Math.cos(p) * Math.sin(y), Math.sin(p)];
  const h: Vec3 = [-Math.sin(y), Math.cos(y), 0];
  return { h, v: cross3(ray, h) };
}

/** The fit view: the drawing's bounding sphere, so it holds still while the
 *  camera turns. */
export type Fit = { centre: Vec3; radius: number };
export function fitOf(list: DrawList): Fit {
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  const add = (p: Vec3) => {
    for (let a = 0; a < 3; a++) {
      lo[a] = Math.min(lo[a], p[a]);
      hi[a] = Math.max(hi[a], p[a]);
    }
  };
  for (const w of list.wires) {
    add(w.p0);
    add(w.p1);
  }
  for (const p of list.points) add(p.at);
  if (lo[0] === Infinity) return { centre: [0, 0, 0], radius: 1 };
  // The ground (z = 0) is always in the fit, so its plane is on screen and a
  // design's height above it reads at a glance (Steve, 2026-11-30).
  lo[2] = Math.min(lo[2], 0);
  hi[2] = Math.max(hi[2], 0);
  const centre: Vec3 = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2];
  const radius = Math.hypot(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) / 2;
  return { centre, radius: radius > 0 ? radius : 1 };
}

const FILL = 0.9;

/** A step of 1, 2 or 5 times a power of ten, at least `x`. */
function niceStep(x: number): number {
  const e = Math.pow(10, Math.floor(Math.log10(x)));
  for (const m of [1, 2, 5, 10]) if (m * e >= x) return m * e;
  return 10 * e;
}

/** The ground under the drawing (z = 0): a square grid on round coordinates,
 *  centred under the wires and a little wider than their footprint (at least
 *  a quarter of the drawing's radius, so a vertical's base still has one),
 *  and the corner its label sits at. A reference only: the view solves in
 *  free space, and the session's panes over the session's ground. */
export type GroundGrid = { lines: [Vec3, Vec3][]; corner: Vec3 };
export function groundGrid(list: DrawList, fit: Fit): GroundGrid {
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const w of list.wires)
    for (const p of [w.p0, w.p1]) {
      x0 = Math.min(x0, p[0]);
      x1 = Math.max(x1, p[0]);
      y0 = Math.min(y0, p[1]);
      y1 = Math.max(y1, p[1]);
    }
  if (x0 === Infinity) x0 = x1 = y0 = y1 = 0;
  const half = Math.max((x1 - x0) / 2, (y1 - y0) / 2, fit.radius / 4) * 1.1;
  const step = niceStep(half / 4);
  const cx = Math.round((x0 + x1) / 2 / step) * step;
  const cy = Math.round((y0 + y1) / 2 / step) * step;
  const n = Math.ceil(half / step);
  const lines: [Vec3, Vec3][] = [];
  for (let i = -n; i <= n; i++) {
    lines.push([[cx + i * step, cy - n * step, 0], [cx + i * step, cy + n * step, 0]]);
    lines.push([[cx - n * step, cy + i * step, 0], [cx + n * step, cy + i * step, 0]]);
  }
  return { lines, corner: [cx + n * step, cy - n * step, 0] };
}

/** A wire cut at the ground: its part at or above z = 0 and its part below
 *  (a buried run, drawn dashed), either null when the wire has none. */
export function splitAtGround(p0: Vec3, p1: Vec3): { above: [Vec3, Vec3] | null; below: [Vec3, Vec3] | null } {
  const a = p0[2] >= 0;
  const b = p1[2] >= 0;
  if (a && b) return { above: [p0, p1], below: null };
  if (!a && !b) return { above: null, below: [p0, p1] };
  const t = p0[2] / (p0[2] - p1[2]);
  const m: Vec3 = [p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1]), 0];
  return a ? { above: [p0, m], below: [m, p1] } : { above: [m, p1], below: [p0, m] };
}

/** World to canvas pixels, for a canvas `width` × `height`. */
export function toScreen(cam: OrbitCamera, fit: Fit, width: number, height: number) {
  const { h, v } = orbitBasis(cam.yaw, cam.pitch);
  const scale = ((FILL * Math.min(width, height)) / (2 * fit.radius)) * cam.zoom;
  const hc = dot3(h, fit.centre);
  const vc = dot3(v, fit.centre);
  return (p: Vec3): [number, number] => [
    width / 2 + (dot3(h, p) - hc) * scale + cam.panX,
    height / 2 - (dot3(v, p) - vc) * scale + cam.panY,
  ];
}

/** The block of the wire nearest canvas point (x, y), within `tol` pixels. */
export function wireAt(
  list: DrawList,
  screen: (p: Vec3) => [number, number],
  x: number,
  y: number,
  tol = 6,
): string | null {
  let best: string | null = null;
  let bestD = tol;
  for (const w of list.wires) {
    const [ax, ay] = screen(w.p0);
    const [bx, by] = screen(w.p1);
    const dx = bx - ax;
    const dy = by - ay;
    const len2 = dx * dx + dy * dy;
    const t = len2 > 0 ? Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / len2)) : 0;
    const d = Math.hypot(x - (ax + t * dx), y - (ay + t * dy));
    if (d <= bestD) {
      bestD = d;
      best = w.block;
    }
  }
  return best;
}

/** The block whose labelled point's NAME is under (x, y), or null. The hit
 *  is the label's box, drawn 5 px right of and above the dot in an 11 px
 *  font (AuthoringView), not the dot: a dot sits on the end of the wires
 *  through it, and a click there keeps selecting the wire. `charPx` bounds
 *  a glyph's width at that size. */
export function pointLabelAt(
  list: DrawList,
  screen: (p: Vec3) => [number, number],
  x: number,
  y: number,
  charPx = 7,
): string | null {
  for (const p of list.points) {
    if (!p.named) continue;
    const [sx, sy] = screen(p.at);
    const chars = p.name.length + (p.unused ? 1 : 0);
    if (x >= sx + 3 && x <= sx + 7 + chars * charPx && y >= sy - 18 && y <= sy - 2) return p.block;
  }
  return null;
}
