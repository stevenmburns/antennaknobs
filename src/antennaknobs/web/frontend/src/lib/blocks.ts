// "Design with blocks": the block program as the page holds it, the field
// model the outline editor reads and writes, and the /blocks endpoints.
//
// The stored form is v1 JSON (docs/design/block-json-v1.md) and nothing else:
// the outline editor edits it in place, every field through the functions
// below (blockFields / blockFromFields). The server (src/antennaknobs/block_design.py) is the
// authority on what a program may hold; nothing here checks meaning.

import type { ExampleDescriptor } from "./params";
import { apiFetch } from "./pin";
import type { TraceResponse } from "./blocksTrace";
import { chainFromData, chainToJson, type StationChain } from "./stationRail";

export type Expr = number | string | { ref: string };
export type Block = { block: string; id?: string; body?: Block[]; [k: string]: unknown };
export type Param = {
  name: string;
  value: number | string;
  /** "integer" is a whole-number knob with no unit; absent is "real", a
   *  float knob even when its value is whole. */
  type?: "real" | "integer";
  unit?: string;
  min?: number | string;
  max?: number | string;
  id?: string;
};
export type Driver = { wire: string; at: string };
/** `chain`: the station rail's chain from the rig to the one driver (AK#2399;
 *  the server's `station_rail.check_chain` is the authority on it). */
export type Station = { drivers: Driver[]; chain?: StationChain };
export type Program = {
  block: "design";
  schema?: number;
  id?: string;
  name: string;
  freq_mhz: number | string;
  params?: Param[];
  body: Block[];
  station?: Station;
};

// --- the field model -----------------------------------------------------------

export type FieldKind =
  | "expr" // a number or an expression
  | "optExpr" // the same, or absent when empty
  | "ident" // a name
  | "optIdent" // a name, or absent when empty
  | "choice"
  | "pointRef" // a point's name or (x, y, z)
  | "pointList" // pointRefs separated by commas
  | "identList" // names separated by commas: one is a string, more a list
  | "planeList"; // planes separated by commas: one is a string, more a list

export type FieldSpec = { key: string; label: string; kind: FieldKind; choices?: readonly string[] };
export type BlockSpec = {
  kind: string;
  label: string;
  group: "Parameters" | "Points" | "Wires" | "Transforms" | "Repeat" | "Material";
  fields: FieldSpec[];
  body: boolean;
  /** One sentence for a novice (the design note's "why" hint). */
  hint: string;
};

export const PLANES = ["xz", "yz", "xy"] as const;
export const AXES = ["x", "y", "z"] as const;
export const EACH = ["none", "move", "rotate"] as const;

const f = (key: string, label: string, kind: FieldKind, choices?: readonly string[]): FieldSpec =>
  choices ? { key, label, kind, choices } : { key, label, kind };
const triple = (key: string, label: string, kind: FieldKind = "expr"): FieldSpec[] =>
  AXES.map((a, i) => f(`${key}_${i}`, i === 0 ? `${label} ${a}` : a, kind));
const axisWire = (axis: "x" | "y" | "z"): BlockSpec => ({
  kind: `wire_${axis}`,
  label: `wire along ${axis.toUpperCase()}`,
  group: "Wires",
  fields: [
    f("from", "from", "expr"),
    f("to", "to", "expr"),
    ...AXES.filter((a) => a !== axis).map((a) => f(a, `at ${a}`, "optExpr")),
    f("name", "named", "optIdent"),
  ],
  body: false,
  hint: `A straight wire along this frame's ${axis.toUpperCase()} axis.`,
});

// The palette, in its order. "param" is not a body block: params live in the
// design's own list, and each editor shows them in their own place.
export const BLOCK_SPECS: BlockSpec[] = [
  {
    kind: "let",
    label: "let",
    group: "Parameters",
    fields: [f("name", "", "ident"), f("value", "=", "expr")],
    body: false,
    hint: "A name for a number, seen by the blocks after it.",
  },
  {
    kind: "point",
    label: "point",
    group: "Points",
    fields: [f("name", "", "ident"), ...triple("at", "at")],
    body: false,
    hint: "A named position. The blocks after it, nested ones too, can use it, each in its own frame.",
  },
  {
    kind: "mirror_point",
    label: "mirror point",
    group: "Points",
    fields: [f("name", "", "identList"), f("of", "of", "identList"), f("across", "across", "planeList", PLANES)],
    body: false,
    hint: "A point's mirror image across a plane. Lists make several: E, F of D, C; across xz, yz reflects across both.",
  },
  {
    kind: "wire",
    label: "wire",
    group: "Wires",
    fields: [f("from", "from", "pointRef"), f("to", "to", "pointRef"), f("name", "named", "optIdent")],
    body: false,
    hint: "A straight wire between two points.",
  },
  axisWire("x"),
  axisWire("y"),
  axisWire("z"),
  {
    kind: "path",
    label: "path",
    group: "Wires",
    fields: [f("points", "through", "pointList"), f("name", "named", "optIdent")],
    body: false,
    hint: "Wires joining the points in turn, sharing their ends exactly.",
  },
  {
    kind: "loop",
    label: "loop",
    group: "Wires",
    fields: [f("points", "through", "pointList"), f("name", "named", "optIdent")],
    body: false,
    hint: "A path closed back to its first point.",
  },
  {
    kind: "move",
    label: "move by",
    group: "Transforms",
    fields: triple("by", "by"),
    body: true,
    hint: "Everything inside, shifted.",
  },
  {
    kind: "rotate",
    label: "rotate",
    group: "Transforms",
    fields: [f("axis", "about", "choice", AXES), f("deg", "by °", "expr")],
    body: true,
    hint: "Everything inside, turned about an axis.",
  },
  {
    kind: "mirror",
    label: "mirror",
    group: "Transforms",
    fields: [f("across", "across", "planeList", PLANES)],
    body: true,
    hint: "Everything inside, reflected across a plane (or across each of a list, xz, yz).",
  },
  {
    kind: "both_sides",
    label: "both sides",
    group: "Repeat",
    fields: [f("across", "across", "planeList", PLANES)],
    body: true,
    hint: "The blocks inside and their mirror image: a symmetric antenna, a balanced load. Across xz, yz: all four quadrants.",
  },
  {
    kind: "repeat",
    label: "repeat",
    group: "Repeat",
    fields: [
      f("count", "times", "expr"),
      f("var", "as", "optIdent"),
      f("each", "each", "choice", EACH),
      ...triple("each_by", "by", "optExpr"),
      f("each_axis", "about", "choice", AXES),
      f("each_deg", "°", "optExpr"),
    ],
    body: true,
    hint: "The blocks inside, again and again, each pass moved or turned.",
  },
  {
    kind: "with_wire",
    label: "with wire",
    group: "Material",
    fields: [f("spec", "", "ident")],
    body: true,
    hint: "The wire stock for every wire inside (a catalog name such as 14-awg).",
  },
];
export const SPEC: Record<string, BlockSpec> = Object.fromEntries(
  BLOCK_SPECS.map((s) => [s.kind, s]),
);
export const PALETTE_KINDS = BLOCK_SPECS.map((s) => s.kind);
export const WIRE_KINDS = ["wire", "wire_x", "wire_y", "wire_z", "path", "loop"];

// --- text <-> JSON for one field --------------------------------------------------

const NUMBER = /^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i;

export function exprText(v: unknown): string {
  if (typeof v === "number") return String(v);
  if (typeof v === "string") return v;
  if (v && typeof v === "object" && "ref" in v) return String((v as { ref: unknown }).ref);
  return "";
}

/** A field's text as JSON: a numeric literal is a number, anything else the
 *  text (an expression the server parses). So `{"ref": "base"}` reads back as
 *  `"base"`, the same expression: that is the normal form (normalizeProgram). */
export function parseExpr(text: string): Expr {
  const t = text.trim();
  if (NUMBER.test(t)) {
    const n = Number(t);
    if (Number.isFinite(n)) return n;
  }
  return t;
}

/** Split on commas outside parentheses. */
export function splitTop(text: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let cur = "";
  for (const ch of text) {
    if (ch === "(") depth++;
    if (ch === ")") depth--;
    if (ch === "," && depth === 0) {
      out.push(cur.trim());
      cur = "";
    } else cur += ch;
  }
  if (cur.trim() || out.length) out.push(cur.trim());
  return out;
}

function pointText(v: unknown): string {
  if (Array.isArray(v)) return `(${v.map(exprText).join(", ")})`;
  return exprText(v);
}

function parsePoint(text: string): unknown {
  const t = text.trim();
  if (t.startsWith("(") && t.endsWith(")")) {
    const parts = splitTop(t.slice(1, -1));
    if (parts.length === 3) return parts.map(parseExpr);
  }
  return t;
}

/** A list field's text as JSON: one entry is the string (the v1 form every
 *  saved program has), more are a list of strings. An empty entry stays in
 *  the list, for the server to name. */
export function parseList(text: string): string | string[] {
  const parts = text.split(",").map((t) => t.trim());
  return parts.length === 1 ? parts[0] : parts;
}

// --- a block <-> its fields ----------------------------------------------------------

export type Fields = Record<string, string>;

/** The keys of a block that its spec's fields own; the rest (id, the v1
 *  feed fields, anything new) ride along untouched as `hidden`. */
function ownedKeys(spec: BlockSpec): Set<string> {
  const keys = new Set<string>(["block", "body"]);
  for (const fs of spec.fields) {
    const m = /^(.*)_(\d)$/.exec(fs.key);
    keys.add(m ? m[1] : fs.key);
  }
  if (spec.kind === "repeat") {
    for (const k of ["each_by", "each_axis", "each_deg"]) keys.delete(k);
    keys.add("each");
  }
  return keys;
}

export function blockFields(b: Block): { fields: Fields; hidden: Record<string, unknown> } {
  const spec = SPEC[b.block];
  const fields: Fields = {};
  const hidden: Record<string, unknown> = {};
  if (!spec) {
    for (const [k, v] of Object.entries(b)) if (k !== "block" && k !== "body") hidden[k] = v;
    return { fields, hidden };
  }
  const owned = ownedKeys(spec);
  for (const [k, v] of Object.entries(b)) if (!owned.has(k)) hidden[k] = v;
  for (const fs of spec.fields) {
    const m = /^(.*)_(\d)$/.exec(fs.key);
    if (spec.kind === "repeat" && fs.key.startsWith("each")) continue;
    const raw = m ? (b[m[1]] as unknown[] | undefined)?.[Number(m[2])] : b[fs.key];
    if (fs.kind === "pointRef") fields[fs.key] = pointText(raw);
    else if (fs.kind === "pointList")
      fields[fs.key] = Array.isArray(raw) ? raw.map(pointText).join(", ") : "";
    else if ((fs.kind === "identList" || fs.kind === "planeList") && Array.isArray(raw))
      fields[fs.key] = raw.map(exprText).join(", ");
    else fields[fs.key] = raw === undefined ? "" : exprText(raw);
  }
  if (spec.kind === "repeat") {
    const each = b.each as Record<string, unknown> | undefined;
    fields.each = "none";
    fields.each_by_0 = fields.each_by_1 = fields.each_by_2 = "";
    fields.each_axis = "z";
    fields.each_deg = "";
    if (each && Array.isArray(each.move)) {
      fields.each = "move";
      each.move.forEach((c, i) => (fields[`each_by_${i}`] = exprText(c)));
    } else if (each && each.rotate && typeof each.rotate === "object") {
      const r = each.rotate as { axis?: unknown; deg?: unknown };
      fields.each = "rotate";
      fields.each_axis = String(r.axis ?? "z");
      fields.each_deg = exprText(r.deg);
    }
  }
  return { fields, hidden };
}

export function blockFromFields(
  kind: string,
  fields: Fields,
  hidden: Record<string, unknown>,
  body?: Block[],
): Block {
  const spec = SPEC[kind];
  const out: Block = { block: kind, ...hidden };
  if (!spec) {
    if (body) out.body = body;
    return out;
  }
  const tri: Record<string, unknown[]> = {};
  for (const fs of spec.fields) {
    if (kind === "repeat" && fs.key.startsWith("each")) continue;
    const text = fields[fs.key] ?? "";
    const m = /^(.*)_(\d)$/.exec(fs.key);
    let v: unknown;
    switch (fs.kind) {
      case "expr":
        v = parseExpr(text);
        break;
      case "optExpr":
        v = text.trim() === "" ? undefined : parseExpr(text);
        break;
      case "optIdent":
        v = text.trim() === "" ? undefined : text.trim();
        break;
      case "pointRef":
        v = parsePoint(text);
        break;
      case "pointList":
        v = splitTop(text).map(parsePoint);
        break;
      case "identList":
      case "planeList":
        v = parseList(text);
        break;
      default:
        v = text.trim();
    }
    if (m) (tri[m[1]] ??= [])[Number(m[2])] = v;
    else if (v !== undefined) out[fs.key] = v;
  }
  for (const [k, arr] of Object.entries(tri)) out[k] = arr;
  if (kind === "repeat") {
    if (fields.each === "move") {
      out.each = { move: [0, 1, 2].map((i) => parseExpr(fields[`each_by_${i}`] ?? "")) };
    } else if (fields.each === "rotate") {
      out.each = { rotate: { axis: fields.each_axis || "z", deg: parseExpr(fields.each_deg ?? "") } };
    }
  }
  if (spec.body) out.body = body ?? [];
  return out;
}

export function newBlock(kind: string): Block {
  const defaults: Record<string, Fields> = {
    let: { name: "x", value: "0" },
    point: { name: "P", at_0: "0", at_1: "0", at_2: "0" },
    mirror_point: { name: "Q", of: "P", across: "xz" },
    wire: { from: "(0, 0, 0)", to: "(0, 1, 0)" },
    wire_x: { from: "0", to: "1" },
    wire_y: { from: "0", to: "1" },
    wire_z: { from: "0", to: "1" },
    path: { points: "(0, 0, 0), (0, 1, 0), (0, 1, 1)" },
    loop: { points: "(0, 0, 0), (0, 1, 0), (0, 1, 1)" },
    move: { by_0: "0", by_1: "0", by_2: "0" },
    rotate: { axis: "z", deg: "90" },
    mirror: { across: "xz" },
    both_sides: { across: "xz" },
    repeat: { count: "2", each: "none" },
    with_wire: { spec: "14-awg" },
  };
  return blockFromFields(kind, defaults[kind] ?? {}, {}, SPEC[kind]?.body ? [] : undefined);
}

// --- the program ------------------------------------------------------------------

function normalizeBlock(b: Block): Block {
  const { fields, hidden } = blockFields(b);
  return blockFromFields(b.block, fields, hidden, b.body?.map(normalizeBlock));
}

export function normalizeParam(p: Param): Param {
  const out: Param = { ...p, value: parseExpr(exprText(p.value)) as number, unit: p.unit ?? "" };
  if (out.type !== "integer") delete out.type;
  else out.unit = "";
  for (const k of ["min", "max"] as const) {
    if (p[k] === undefined || p[k] === "") delete out[k];
    else out[k] = parseExpr(exprText(p[k])) as number;
  }
  return out;
}

/** A param number as its editor shows it: a real one keeps a decimal point,
 *  so 7.0 reads back as typed (JSON holds it as 7). */
export function paramText(v: unknown, integer: boolean): string {
  if (!integer && typeof v === "number" && Number.isInteger(v)) return v.toFixed(1);
  return exprText(v);
}

/** The program in the editors' normal form: what either editor writes back
 *  for it. Refs become names, numeric text becomes numbers; nothing else
 *  moves. Both editors open a program through this, once. */
export function normalizeProgram(p: Program): Program {
  const out: Program = { ...p, body: p.body.map(normalizeBlock) };
  if (p.params) out.params = p.params.map(normalizeParam);
  out.freq_mhz = parseExpr(exprText(p.freq_mhz)) as number;
  return out;
}

/** The minimal station every new program starts with: one driver, on the
 *  centre of the wire named `feed`. */
export const MINIMAL_STATION: Station = { drivers: [{ wire: "feed", at: "centre" }] };

/** The program's station chain, or null when it has none or one of the
 *  wrong shape (its error is the server's, on `/station/chain`). */
export function programChain(p: Program): StationChain | null {
  const c = p.station?.chain;
  if (!c) return null;
  try {
    return chainFromData(c);
  } catch {
    return null;
  }
}

/** `p` with `chain` as its station's chain. An empty chain is no chain: the
 *  rig on the driver, which saves and generates as a program that never had
 *  one. */
export function withChain(p: Program, chain: StationChain | null): Program {
  const empty = !chain || chain.items.length === 0;
  if (!p.station && empty) return p;
  const station: Station = { ...(p.station ?? MINIMAL_STATION) };
  delete station.chain;
  if (empty) return { ...p, station };
  return { ...p, station: { ...station, chain: JSON.parse(chainToJson(chain)) as StationChain } };
}

/** The antenna the station feeds: `p` without its chain. The station rail
 *  solves this design and lays the chain on it. */
export function antennaProgram(p: Program): Program {
  return withChain(p, null);
}

/** The block key a chain item's lines carry in the render's spans. */
export const chainItemKey = (i: number) => `/station/chain/items/${i}`;

/** The chain item a block key names, or null. */
export function chainItemOf(key: string | null): number | null {
  const m = key ? /^\/station\/chain\/items\/(\d+)$/.exec(key) : null;
  return m ? Number(m[1]) : null;
}

/** JSON with sorted keys: two programs are the same program when these are
 *  equal (the server's canonical_json). */
export function canonical(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return `{${Object.keys(o)
      .filter((k) => o[k] !== undefined)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${canonical(o[k])}`)
      .join(",")}}`;
  }
  return JSON.stringify(v);
}

/** The key the server names a block by: its id, else its JSON pointer. */
export function blockKey(b: Block, pointer: string): string {
  return typeof b.id === "string" && b.id ? b.id : pointer;
}

/** Every block, depth first, with its pointer and path of body indices. */
export function walk(
  body: Block[],
  visit: (b: Block, pointer: string, path: number[]) => void,
  prefix = "",
  path: number[] = [],
) {
  body.forEach((b, i) => {
    const p = `${prefix}/body/${i}`;
    visit(b, p, [...path, i]);
    if (b.body) walk(b.body, visit, p, [...path, i]);
  });
}

/** The names the program's wire blocks give, in order, once each. */
export function wireNames(p: Program): string[] {
  const out: string[] = [];
  walk(p.body, (b) => {
    if (WIRE_KINDS.includes(b.block) && typeof b.name === "string" && !out.includes(b.name))
      out.push(b.name);
  });
  return out;
}

/** The innermost block whose lines hold `line`. */
export function keyAtLine(spans: Record<string, [number, number]>, line: number): string | null {
  let best: string | null = null;
  let size = Infinity;
  for (const [k, [a, b]] of Object.entries(spans)) {
    if (a <= line && line <= b && b - a < size) {
      best = k;
      size = b - a;
    }
  }
  return best;
}

// --- tree edits (the outline editor's; pure) ----------------------------------------

export function getAt(body: Block[], path: number[]): Block | undefined {
  let list = body;
  let b: Block | undefined;
  for (const i of path) {
    b = list[i];
    if (!b) return undefined;
    list = b.body ?? [];
  }
  return b;
}

function mapList(body: Block[], parent: number[], fn: (list: Block[]) => Block[]): Block[] {
  if (parent.length === 0) return fn(body);
  const [i, ...rest] = parent;
  return body.map((b, k) => (k === i ? { ...b, body: mapList(b.body ?? [], rest, fn) } : b));
}

export function replaceAt(body: Block[], path: number[], b: Block): Block[] {
  const parent = path.slice(0, -1);
  const i = path[path.length - 1];
  return mapList(body, parent, (list) => list.map((x, k) => (k === i ? b : x)));
}

export function removeAt(body: Block[], path: number[]): Block[] {
  const i = path[path.length - 1];
  return mapList(body, path.slice(0, -1), (list) => list.filter((_x, k) => k !== i));
}

export function insertAt(body: Block[], path: number[], b: Block): Block[] {
  const i = path[path.length - 1];
  return mapList(body, path.slice(0, -1), (list) => [...list.slice(0, i), b, ...list.slice(i)]);
}

/** Move the block at `from` to the place `to` names in the tree AFTER the
 *  removal; the editor computes `to` from the drop target. */
export function moveTo(body: Block[], from: number[], to: number[]): Block[] {
  const b = getAt(body, from);
  if (!b) return body;
  return insertAt(removeAt(body, from), to, b);
}

/** Where `to` lands once the block at `from` is removed (a later sibling, or
 *  anything inside a later sibling, shifts up one). Null when `to` is inside
 *  the moved block itself. */
export function adjustAfterRemoval(from: number[], to: number[]): number[] | null {
  const n = from.length;
  if (to.length >= n && from.every((v, i) => to[i] === v) && to.length > n) return null;
  const sameParent = from.slice(0, -1).every((v, i) => to[i] === v) && to.length >= n;
  if (sameParent && to[n - 1] > from[n - 1]) {
    const out = [...to];
    out[n - 1] -= 1;
    return out;
  }
  return to;
}

// --- the server --------------------------------------------------------------------

export type BlockErr = { block_id: string; message: string };
/** The design's meshed size, as the server's structure caps count it; null
 *  when it does not build. */
export type DesignSize = { wires: number; segments: number };
export type RenderResponse = {
  errors: BlockErr[];
  python: string | null;
  spans: Record<string, [number, number]>;
  /** Absent from a server predating it. */
  size?: DesignSize | null;
};

/** How Design with blocks works on this server (/capabilities `blocks`):
 *  whether Save writes the designs folder (the hosted app keeps no files:
 *  Download .py and a share link instead), the size above which an edit
 *  waits for Solve (null: every edit solves), and the program cap. */
export type BlocksCaps = {
  save: boolean;
  autoSolveSegments: number | null;
  maxProgramBytes: number | null;
};

/** A local workbench's, and a server's predating the field. */
export const LOCAL_BLOCKS_CAPS: BlocksCaps = { save: true, autoSolveSegments: null, maxProgramBytes: null };

export function readBlocksCaps(v: unknown): BlocksCaps {
  if (!v || typeof v !== "object") return LOCAL_BLOCKS_CAPS;
  const o = v as { save?: unknown; auto_solve_segments?: unknown; max_program_bytes?: unknown };
  const positive = (x: unknown) => (typeof x === "number" && x > 0 ? x : null);
  return {
    save: o.save !== false,
    autoSolveSegments: positive(o.auto_solve_segments),
    maxProgramBytes: positive(o.max_program_bytes),
  };
}
export type SolveResponse = {
  errors: BlockErr[];
  z_re?: number;
  z_im?: number;
  swr?: number | null;
  z_ref?: number;
  freq_mhz?: number;
  wires?: number;
  ms?: number;
};

export class BlocksRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
    /** The block errors a refused save names, each on its block. */
    readonly errors: BlockErr[] = [],
    /** A refused save's name is taken: by a block file, or by Python. */
    readonly takenBy: "blocks" | "python" | null = null,
  ) {
    super(message);
  }
}

async function failure(r: Response): Promise<BlocksRequestError> {
  let detail = `${r.status} ${r.statusText}`;
  let errors: BlockErr[] = [];
  let takenBy: "blocks" | "python" | null = null;
  try {
    const j = (await r.json()) as { detail?: unknown };
    const d = j.detail;
    if (typeof d === "string") detail = d;
    else if (d && typeof d === "object") {
      const o = d as { message?: unknown; errors?: unknown; taken_by?: unknown };
      if (typeof o.message === "string") detail = o.message;
      if (o.taken_by === "blocks" || o.taken_by === "python") takenBy = o.taken_by;
      if (Array.isArray(o.errors)) {
        errors = o.errors as BlockErr[];
        detail = errors.map((e) => e.message).join("; ") || detail;
      }
    }
  } catch {
    // not JSON: keep the status line
  }
  return new BlocksRequestError(detail, r.status, errors, takenBy);
}

async function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const init: RequestInit = {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  if (signal) init.signal = signal;
  const r = await apiFetch(path, init);
  if (!r.ok) throw await failure(r);
  return (await r.json()) as T;
}

export const renderProgram = (program: Program, signal?: AbortSignal) =>
  post<RenderResponse>("/blocks/render", { program }, signal);
/** `session`: the workbench tab's session id, so the hosted server takes the
 *  solve in that session's turn (its own work never reads as busy). */
export const solveProgram = (program: Program, signal?: AbortSignal, session?: string) =>
  post<SolveResponse>("/blocks/solve", session ? { program, _session: session } : { program }, signal);
/** The program's trace, for the authoring 3-D view (lib/blocksTrace). */
export const traceProgram = (program: Program, signal?: AbortSignal) =>
  post<TraceResponse>("/blocks/trace", { program }, signal);

/** What `/blocks/design` answers: the program's design key and catalog
 *  record, or its compile errors (and no key). */
export type DesignResponse = {
  errors: BlockErr[];
  key: string | null;
  example: ExampleDescriptor | null;
};
/** Register `program` as the design the session solves (`blocks.<hash12>`;
 *  web/live_blocks.py). */
export const registerProgram = (program: Program, signal?: AbortSignal) =>
  post<DesignResponse>("/blocks/design", { program }, signal);

export async function fetchTemplate(name: string): Promise<Program> {
  const r = await apiFetch(`/blocks/template/${encodeURIComponent(name)}`);
  if (!r.ok) throw new BlocksRequestError(`${r.status} ${r.statusText}`, r.status);
  return (await r.json()) as Program;
}

// --- saved designs: .py files in the user-design folder ---------------------------

/** A block file in the designs folder. `file` is the name Save writes it back
 *  under (null for one outside the folder's top level); `state` is
 *  "hand_edited" once its code no longer matches its blocks. */
export type SavedDesign = {
  design: string;
  file: string | null;
  name: string | null;
  state: "blocks" | "hand_edited";
};
export type OpenedDesign = SavedDesign & { program: Program; message?: string };
export type SavedFile = { design: string; file: string; path: string };

export async function listSavedDesigns(): Promise<SavedDesign[]> {
  const r = await apiFetch("/blocks/designs");
  if (!r.ok) throw await failure(r);
  return ((await r.json()) as { designs: SavedDesign[] }).designs;
}

export async function openSavedDesign(design: string): Promise<OpenedDesign> {
  const r = await apiFetch(`/blocks/open?design=${encodeURIComponent(design)}`);
  if (!r.ok) throw await failure(r);
  return (await r.json()) as OpenedDesign;
}

/** Saves `program` as `<file>.py` in the designs folder. A 409 means the
 *  name is taken: by a block file (pass `overwrite` to replace it) or by
 *  Python someone wrote or edited by hand, which is never replaced. */
export const saveProgram = (program: Program, file: string, overwrite = false) =>
  post<SavedFile>("/blocks/save", { program, file, overwrite });
