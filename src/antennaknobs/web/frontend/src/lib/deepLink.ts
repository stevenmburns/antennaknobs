// Workbench deep links (AK#1838): a URL that opens a design and selects one
// of its analyses in the chart's picker.
//
//   ?design=<family.design>[:<variant>]   the design, and optionally its variant
//   &analysis=<name>                      the chart's analysis (own or a study)
//   &view=<view id>                       the chart's view (Rx, Knobs, Smith, …)
//   &metric=<name>                        beside view=Metric, the metric its
//                                         picker draws (AK#2327), by name;
//                                         absent or unknown, the first
//   &family=<knob>:<from>:<to>:<points>[:log]
//                                         a pattern family's knob and range
//                                         (AK#1935), beside a pattern `view`
//   &family=<knob>:<option>|<option>…     a dropdown knob's family (AK#2114):
//                                         the options it steps, each matched
//                                         exactly, its `|` `,` `:` and `%`
//                                         percent-encoded
//   &cut=<degrees>                        that family's cut angle (AK#1950):
//                                         the bearing of an Elevation view,
//                                         the elevation of an Azimuth view;
//                                         absent, the view's own (0° az,
//                                         10° el), as every link before it
//   &run=1                                press Run once it is selected
//   ?deck=<z>&name=<file name>            an opened deck (lib/decks.ts): the
//                                         file's text, compressed, in place
//                                         of `design`
//   &dialect=nec2|nec4|nec5               the dialect the deck is read in,
//                                         when chosen (absent: detected)
//   &readings=1                           an .ez opened with the readings its
//                                         format leaves undefined (AK#2173),
//                                         part of the deck's key
//   &line_loss=held                       an .ez's lossy lines held at the
//                                         model frequency (AK#1973), part of
//                                         the deck's key (absent: loss ∝ √f)
//   &decimal=<knob>,…                     the deck's whole-number knobs read
//                                         as decimals (AK#2297), part of the
//                                         deck's key
//   &analyses=<z>                         analyses for the deck or design
//                                         (AK#2045): the stylized Python a
//                                         design's build_analyses() returns,
//                                         compressed as the deck is; listed
//                                         in the chart's picker, and
//                                         `analysis=` selects one by name.
//                                         Read by the server, never run.
//                                         Beside `deck` it rides the deck
//                                         (part of its key); beside `design`
//                                         the session sends it with /analyses.
//                                         Copy link writes the listed link
//                                         and built analyses here, at most
//                                         MAX_SHARE_CHARS packed
//   &knobs=<knob>:<value>[:<min>:<max>],…
//                                         knob values (AK#2045), set on the
//                                         knob panel before `analysis` is
//                                         picked or run; each entry a knob
//                                         name, a value, and optionally a
//                                         range. A name is an identifier (an
//                                         SY knob is sy_<name>), or a row of
//                                         a repeated group and its knob,
//                                         bands.0.length_factor, the rows
//                                         from 0. Numbers are decimal (sign,
//                                         point, exponent; nothing else,
//                                         never evaluated). A dropdown knob's
//                                         value is one of its own options,
//                                         matched exactly, its `,` `:` and
//                                         `%` percent-encoded (so the option
//                                         survives whole) and never read as
//                                         anything but text; a switch's is
//                                         true or false; neither takes a
//                                         range (AK#2163). An opened deck's
//                                         range is sent with the deck
//                                         (`ranges`), is part of its key, and
//                                         becomes the knob's min/max on the
//                                         server, so a hold on it can run. On
//                                         any other design it is the knob's
//                                         travel, as its menu sets it
//                                         (AK#2321). The writer writes a knob
//                                         moved off its default, and every
//                                         knob whose range the deck carries
//                                         or the reader changed; at most
//                                         MAX_LINK_KNOBS entries,
//                                         MAX_LINK_KNOBS_CHARS characters
//
// React-free, so the grammar and the resolution are tested alone. The
// session (DesignSession) applies a parsed link in stages and reports what it
// could not resolve by name; nothing here touches the page.

import type { AnalysisEntry } from "./analyses";
import { DECK_NS, isDialect, shareable, type DeckPayload } from "./decks";
import {
  isGroup,
  knobPath,
  retiredKnob,
  setValueAtPath,
  type ExampleDescriptor,
  type KnobOpt,
  type ParamValueBag,
  type SchemaItem,
  type SchemaParamSpec,
} from "./params";
import { MIN_POINTS, type ParamSweepSpec } from "./paramSweep";

/** A family's spec as a link carries it: its knob, range, count and spacing
 *  (never an analysis's explicit `values`: a family's are its range's). */
export type LinkRangeFamily = Pick<ParamSweepSpec, "param" | "lo" | "hi" | "points" | "log">;
/** A dropdown knob's family as a link carries it (AK#2114): the knob and the
 *  options it steps. Whether they are its options is the session's schema's
 *  to say (`linkOptionFamily`). */
export type LinkOptionFamily = { param: string; options: string[] };
export type LinkFamily = LinkRangeFamily | LinkOptionFamily;

/** `knob:from:to:points[:log]`, or `knob:option|option…` (AK#2114), or null
 *  when it is neither. The knob name holds no colon; `points` is a whole
 *  number of at least MIN_POINTS. The two never meet: a range has at least
 *  three colons, and an option's own is percent-encoded, so options have
 *  one. */
export function parseFamily(raw: string): LinkFamily | null {
  const f = raw.split(":");
  if (f.length === 2) {
    const param = f[0].trim();
    const options = f[1].split("|").map(decodeOption);
    if (param === "" || !options.every((o): o is string => o !== null)) return null;
    return { param, options };
  }
  if ((f.length !== 4 && f.length !== 5) || (f.length === 5 && f[4] !== "log")) return null;
  const [param, lo, hi, points] = [f[0].trim(), Number(f[1]), Number(f[2]), Number(f[3])];
  if (param === "" || !Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  if (!Number.isInteger(points) || points < MIN_POINTS) return null;
  return { param, lo, hi, points, log: f.length === 5 };
}

/** The family as `parseFamily` reads it back. */
export function familyParam(f: LinkFamily): string {
  if ("options" in f) {
    return `${f.param}:${f.options.map((o) => encodeOption(o).replace(/\|/g, "%7C")).join("|")}`;
  }
  return [f.param, f.lo, f.hi, f.points, ...(f.log ? ["log"] : [])].join(":");
}

/** At most this many `knobs=` entries, and this many characters of them: a
 *  deck has a few dozen knobs at most (the server's own bounds,
 *  `decks.MAX_RANGES` / `MAX_RANGES_CHARS`). */
export const MAX_LINK_KNOBS = 32;
export const MAX_LINK_KNOBS_CHARS = 2000;

/** One `knobs=` entry: a knob's value, and the range the link gives it. A
 *  value that is not a number is a dropdown option's text (AK#2163), which
 *  only the design's schema can accept or refuse. */
export type LinkKnob = { name: string; value: number | string; min?: number; max?: number };

/** The longest dropdown option a link carries, decoded. */
const MAX_LINK_OPTION_CHARS = 64;

const KNOB_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
/** A row of a repeated group and its knob, as `knobKey` spells it. */
const MEMBER_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}\.(?:0|[1-9][0-9]?)\.[A-Za-z_][A-Za-z0-9_]{0,63}$/;
const LINK_NUMBER = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

/** `raw` as a link's number: decimal, finite; else null. `Number` alone
 *  would also take "", " 1", "0x10", "Infinity". */
export function linkNumber(raw: string): number | null {
  if (!LINK_NUMBER.test(raw)) return null;
  const v = Number(raw);
  return Number.isFinite(v) ? v : null;
}

/** A `knobs=` value read strictly: the entries that read, and each one that
 *  did not, refused by name (the rest stand). Over MAX_LINK_KNOBS entries or
 *  MAX_LINK_KNOBS_CHARS characters, none are read. */
export function parseKnobs(raw: string): { knobs: LinkKnob[]; problems: string[] } {
  if (raw.length > MAX_LINK_KNOBS_CHARS) {
    return { knobs: [], problems: [`knobs: ${raw.length} characters, over the ${MAX_LINK_KNOBS_CHARS} a link may carry`] };
  }
  const entries = raw.split(",");
  if (entries.length > MAX_LINK_KNOBS) {
    return { knobs: [], problems: [`knobs: ${entries.length} entries, over the ${MAX_LINK_KNOBS} a link may carry`] };
  }
  const knobs: LinkKnob[] = [];
  const problems: string[] = [];
  const seen = new Set<string>();
  for (const entry of entries) {
    const f = entry.split(":");
    const shown = entry.length <= 80 ? entry : `${entry.slice(0, 77)}...`;
    if ((f.length !== 2 && f.length !== 4) || !(KNOB_NAME.test(f[0]) || MEMBER_NAME.test(f[0]))) {
      problems.push(`knobs: "${shown}" is not <knob>:<value>[:<min>:<max>]`);
      continue;
    }
    const [name, ...nums] = f;
    const v = nums.map(linkNumber);
    if (nums.length === 1 && v[0] === null) {
      // A dropdown's option, percent-encoded by the writer (AK#2163).
      const text = decodeOption(nums[0]);
      if (text === null) {
        problems.push(`knobs: ${name}'s "${shown}" has a value that is neither a number nor a dropdown option`);
      } else if (seen.has(name)) {
        problems.push(`knobs: ${name} is given twice`);
      } else {
        seen.add(name);
        knobs.push({ name, value: text });
      }
      continue;
    }
    if (v.some((x) => x === null)) {
      problems.push(`knobs: ${name}'s "${shown}" has a value that is not a finite decimal number`);
    } else if (seen.has(name)) {
      problems.push(`knobs: ${name} is given twice`);
    } else if (v.length === 3 && !(v[1]! < v[2]!)) {
      problems.push(`knobs: ${name}'s range ${nums[1]}:${nums[2]} does not have min < max`);
    } else if (v.length === 3 && (v[0]! < v[1]! || v[0]! > v[2]!)) {
      problems.push(`knobs: ${name}'s value ${nums[0]} is outside its range ${nums[1]}:${nums[2]}`);
    } else {
      seen.add(name);
      knobs.push(v.length === 3 ? { name, value: v[0]!, min: v[1]!, max: v[2]! } : { name, value: v[0]! });
    }
  }
  return { knobs, problems };
}

/** A link's percent-encoded dropdown option as its text, or null: not
 *  decodable, empty, or longer than any option. */
function decodeOption(raw: string): string | null {
  let text: string;
  try {
    text = decodeURIComponent(raw);
  } catch {
    return null;
  }
  return text === "" || text.length > MAX_LINK_OPTION_CHARS ? null : text;
}

/** A dropdown option inside `knobs=`: the grammar's own `,` and `:`, and
 *  `%`, percent-encoded, and nothing else (the URL layer encodes the rest,
 *  `+` included, once). `parseKnobs` decodes it with decodeURIComponent. */
function encodeOption(v: string): string {
  return v.replace(/%/g, "%25").replace(/,/g, "%2C").replace(/:/g, "%3A");
}

/** The entries as `parseKnobs` reads them back. A dropdown option is
 *  escaped (`encodeOption`), so its `,` `:` or `%` never splits or changes it. */
export function knobsParam(knobs: readonly LinkKnob[]): string {
  return knobs
    .map((k) => {
      const value = typeof k.value === "string" ? encodeOption(k.value) : String(k.value);
      return k.min !== undefined && k.max !== undefined ? `${k.name}:${value}:${k.min}:${k.max}` : `${k.name}:${value}`;
    })
    .join(",");
}

/** The ranges alone, `<knob>:<min>:<max>,…`, as /deck takes them (the
 *  values are the panel's, never the deck's key's); "" for none. */
export function knobRanges(knobs: readonly LinkKnob[]): string {
  return knobs
    .filter((k) => k.min !== undefined && k.max !== undefined && !k.name.includes("."))
    .map((k) => `${k.name}:${k.min}:${k.max}`)
    .join(",");
}

/** `/deck`'s `ranges` read back into `{name: [min, max]}` (the page wrote
 *  them, so they read; anything that does not is skipped). */
export function rangesOf(ranges: string | undefined): Map<string, [number, number]> {
  const out = new Map<string, [number, number]>();
  for (const e of (ranges ?? "").split(",")) {
    const f = e.split(":");
    if (f.length !== 3) continue;
    const [lo, hi] = [linkNumber(f[1]), linkNumber(f[2])];
    if (lo !== null && hi !== null) out.set(f[0], [lo, hi]);
  }
  return out;
}

/** A design's flat knob by name. */
function flatKnob(schema: readonly SchemaItem[], name: string): SchemaParamSpec | undefined {
  return schema.find((x): x is SchemaParamSpec => !isGroup(x) && x.name === name);
}

/** The knob a link entry names on this design, a group's row included, or
 *  why there is none. */
function linkedKnob(schema: readonly SchemaItem[], name: string): SchemaParamSpec | string {
  const [head, row, leaf] = name.split(".");
  if (leaf === undefined) return flatKnob(schema, name) ?? `this design has no knob "${name}"`;
  const group = schema.find((x) => x.name === head);
  if (!group || !isGroup(group)) return `this design has no knob "${name}"`;
  const spec = flatKnob(group.params, leaf);
  if (!spec) return retiredKnob(schema, name) ?? `this design has no knob "${name}"`;
  if (Number(row) >= group.max_repeats) {
    return `this design has no knob "${name}": ${head} has ${group.max_repeats} rows, numbered from 0`;
  }
  return spec;
}

/** The option of dropdown `spec` a link value names: its text exactly, or,
 *  for a value that read as a number, the option whose text is that number
 *  (an option spelled "20" comes back from the link as 20). */
function linkOption(spec: SchemaParamSpec, value: number | string): string | null {
  const opts = spec.enum_options ?? [];
  if (typeof value === "string") return opts.some((o) => o.value === value) ? value : null;
  return opts.find((o) => linkNumber(o.value) === value)?.value ?? null;
}

/** A dropdown's options as a refusal lists them: the first few, then a count. */
function optionList(spec: SchemaParamSpec): string {
  const opts = (spec.enum_options ?? []).map((o) => o.value);
  const shown = opts.slice(0, 8).join(", ");
  return opts.length > 8 ? `${shown}, … (${opts.length} in all)` : shown;
}

/** A link's dropdown family (AK#2114) on this design (`schema`, the
 *  variant's), or why not, by name: a knob it lacks or one that is no
 *  dropdown, an option the dropdown does not offer, one named twice, or more
 *  than `cap` of them (the chart's curve cap). Refused whole: a comparison
 *  missing one of its curves is not the one that was linked. */
export function linkOptionFamily(
  f: LinkOptionFamily,
  schema: readonly SchemaItem[],
  cap: number,
): Resolved<LinkOptionFamily> {
  const no = (problem: string): Resolved<LinkOptionFamily> => ({ ok: false, problem: `family: ${problem}` });
  const spec = flatKnob(schema, f.param);
  if (!spec) return no(`this design has no knob "${f.param}"`);
  if (spec.kind !== "enum") return no(`${f.param} is not a dropdown: give its range as knob:from:to:points[:log]`);
  const offered = new Set((spec.enum_options ?? []).map((o) => o.value));
  const unknown = f.options.find((o) => !offered.has(o));
  if (unknown !== undefined) return no(`${f.param} has no option "${unknown}"; it offers ${optionList(spec)}`);
  const twice = f.options.find((o, i) => f.options.indexOf(o) !== i);
  if (twice !== undefined) return no(`${f.param} names "${twice}" twice`);
  if (f.options.length > cap) return no(`${f.options.length} options of ${f.param}, over the cap of ${cap} curves`);
  return { ok: true, value: f };
}

/** The link's knob values as the panel takes them on this design
 *  (`schema`, the variant's), and each that it does not, by name:
 *
 *  - a knob the design lacks (a group's row it does not have, or a leaf it
 *    no longer has) is refused;
 *  - an integer knob takes a whole number only, a switch true or false;
 *  - a group's repeat count goes no higher than its rows;
 *  - a range on an opened deck (`deck`) is its knob's min/max already; on any
 *    other design it comes back in `ranges`, for the knob's menu settings;
 *  - a value outside the knob's range (the link's, else one the design
 *    declares) is refused. A knob whose range is only the app's own window
 *    (`auto_range`) takes any value, as its number field does. */
export function linkKnobValues(
  knobs: readonly LinkKnob[],
  schema: readonly SchemaItem[],
  opts: { deck: boolean },
): {
  values: Record<string, number | string | boolean>;
  ranges: Record<string, [number, number]>;
  problems: string[];
} {
  const values: Record<string, number | string | boolean> = {};
  const ranges: Record<string, [number, number]> = {};
  const problems: string[] = [];
  const no = (why: string) => problems.push(`knobs: ${why}`);
  for (const k of knobs) {
    const spec = linkedKnob(schema, k.name);
    if (typeof spec === "string") {
      no(spec);
      continue;
    }
    if (spec.kind === "enum" || spec.kind === "bool") {
      const what = spec.kind === "enum" ? "dropdown" : "switch";
      if (k.min !== undefined) {
        no(`${k.name} is a ${what}, which takes no range`);
        continue;
      }
      if (spec.kind === "bool") {
        if (k.value === "true" || k.value === "false") values[k.name] = k.value === "true";
        else no(`${k.name} is a switch, which takes true or false, not "${k.value}"`);
        continue;
      }
      const option = linkOption(spec, k.value);
      if (option === null) no(`${k.name} has no option "${k.value}"; it offers ${optionList(spec)}`);
      else values[k.name] = option;
      continue;
    }
    if (spec.kind !== "float" && spec.kind !== "int") {
      no(`"${k.name}" is not a knob a link can set`);
      continue;
    }
    if (typeof k.value !== "number") {
      no(`${k.name} takes a number, not "${k.value}"`);
      continue;
    }
    if (spec.kind === "int" && !Number.isInteger(k.value)) {
      no(`"${k.name}" takes a whole number, not ${k.value}`);
      continue;
    }
    const counted = schema.find((g) => isGroup(g) && g.repeat_count === k.name);
    if (counted && isGroup(counted) && Math.max(k.value, k.max ?? k.value) > counted.max_repeats) {
      no(`${k.name} is how many of ${counted.name} are used, at most ${counted.max_repeats}`);
      continue;
    }
    const ranged = k.min !== undefined && k.max !== undefined && !opts.deck;
    const declared = spec.auto_range !== true && spec.min !== null && spec.max !== null;
    if (!ranged && declared && (k.value < spec.min! || k.value > spec.max!)) {
      no(`${k.name}'s value ${k.value} is outside its range ${spec.min} to ${spec.max}`);
      continue;
    }
    values[k.name] = k.value;
    if (ranged) ranges[k.name] = [k.min!, k.max!];
  }
  return { values, ranges, problems };
}

/** `bag` with the link's values set, a group's rows by their path. */
export function withLinkValues(
  bag: ParamValueBag,
  values: Readonly<Record<string, number | string | boolean>>,
): ParamValueBag {
  let out = bag;
  for (const [name, v] of Object.entries(values)) {
    out = setValueAtPath(out, knobPath(name), v) as ParamValueBag;
  }
  return out;
}

/** The knobs whose travel the reader changed in the knob menu (`settings`,
 *  the design's `KnobOpt`s), each with the range it has now. */
export function editedRanges(
  schema: readonly SchemaItem[],
  settings: Readonly<Record<string, Pick<KnobOpt, "dispMin" | "dispMax">>>,
): Map<string, [number, number]> {
  const out = new Map<string, [number, number]>();
  for (const [name, o] of Object.entries(settings)) {
    const spec = linkedKnob(schema, name);
    if (typeof spec === "string" || !(o.dispMin < o.dispMax)) continue;
    if (o.dispMin !== (spec.min ?? 0) || o.dispMax !== (spec.max ?? 1)) out.set(name, [o.dispMin, o.dispMax]);
  }
  return out;
}

/** What a link writes of a design's knobs (`knobs=`), in the schema's order:
 *  every knob moved off its default (`defaults`, the variant's), a group's
 *  rows in use or not, and every knob in `ranges` with its range. A value
 *  outside the range it would be read against widens that range to hold it,
 *  or the link would be refused; not an opened deck's (`deck`), whose ranges
 *  are part of what it was opened as. */
export function linkKnobsOf(
  schema: readonly SchemaItem[],
  values: Readonly<Record<string, unknown>>,
  defaults: Readonly<Record<string, unknown>>,
  ranges: ReadonlyMap<string, [number, number]>,
  opts: { deck: boolean } = { deck: false },
): LinkKnob[] {
  const out: LinkKnob[] = [];
  const row = (v: unknown, i: number) =>
    ((Array.isArray(v) ? v[i] : undefined) ?? {}) as Readonly<Record<string, unknown>>;
  for (const item of schema) {
    if (isGroup(item)) {
      for (let i = 0; i < item.max_repeats; i++) {
        const at = `${item.name}.${i}.`;
        const own = new Map([...ranges].flatMap(([n, r]) => (n.startsWith(at) ? [[n.slice(at.length), r]] : [])));
        const leaves = item.params.filter((p) => !isGroup(p));
        for (const k of linkKnobsOf(leaves, row(values[item.name], i), row(defaults[item.name], i), own, opts)) {
          out.push({ ...k, name: at + k.name });
        }
      }
      continue;
    }
    const v = values[item.name];
    const moved = v !== defaults[item.name];
    if (item.kind === "enum") {
      if (typeof v === "string" && v !== String(defaults[item.name])) out.push({ name: item.name, value: v });
    } else if (item.kind === "bool") {
      if (typeof v === "boolean" && moved) out.push({ name: item.name, value: String(v) });
    } else if (typeof v === "number" && Number.isFinite(v)) {
      const declared = item.auto_range !== true && item.min !== null && item.max !== null;
      const outside = declared && (v < item.min! || v > item.max!);
      const r = ranges.get(item.name) ?? (moved && outside && !opts.deck ? ([item.min!, item.max!] as const) : undefined);
      if (r) out.push({ name: item.name, value: v, min: Math.min(r[0], v), max: Math.max(r[1], v) });
      else if (moved) out.push({ name: item.name, value: v });
    }
  }
  return out;
}

/** Why no link can carry these knobs, or null: more entries or characters
 *  than `parseKnobs` reads. */
export function linkOverCap(knobs: readonly LinkKnob[]): string | null {
  const chars = knobsParam(knobs).length;
  return knobs.length > MAX_LINK_KNOBS || chars > MAX_LINK_KNOBS_CHARS
    ? `The knobs are ${knobs.length} entries, ${chars} characters: over the ${MAX_LINK_KNOBS} entries or ` +
        `${MAX_LINK_KNOBS_CHARS} characters a link carries`
    : null;
}

/** A parsed link. Every field is optional: an absent one is not part of the
 *  link. `run` is true only for `run=1`. */
export type DeepLink = {
  design: string | null;
  variant: string | null;
  analysis: string | null;
  view: string | null;
  /** The metric a Metric view draws, by name (AK#2327); null: the first. */
  metric?: string | null;
  run: boolean;
  /** An opened deck the link carries (`deck` + `name`); the shell opens it
   *  and sets `design` to its key before the session reads the link. */
  deck?: DeckPayload | null;
  /** A pattern family's knob and range, to be applied beside `view`. */
  family?: LinkFamily | null;
  /** What was wrong with the link's `family`, for the link notice. */
  familyProblem?: string | null;
  /** The family's cut angle (AK#1950), a whole number of degrees; whether
   *  it suits the view is the session's to judge (`cutAngleProblem`). */
  cut?: number | null;
  /** What was wrong with the link's `cut`, for the link notice. */
  cutProblem?: string | null;
  /** What went wrong opening the link's deck, for the link notice. */
  problem?: string | null;
  /** The knob values (and ranges) the link sets (AK#2045, `knobs=`); the
   *  ranges also ride the deck (`deck.ranges`) when there is one. */
  knobs?: LinkKnob[] | null;
  /** The `knobs=` entries that did not read, by name, for the link notice. */
  knobsProblems?: string[] | null;
  /** A catalog design's `analyses=` (AK#2045), packed: the session lists
   *  them with /analyses. A deck's ride the deck (`deck.analyses`). */
  analyses?: string | null;
};

/** The query parameters a link owns; any other is left as it is. */
export const LINK_PARAMS = [
  "design",
  "analysis",
  "view",
  "metric",
  "run",
  "deck",
  "name",
  "dialect",
  "readings",
  "line_loss",
  "decimal",
  "analyses",
  "knobs",
  "family",
  "cut",
] as const;

/** A non-empty, trimmed parameter, else null. */
function param(q: URLSearchParams, k: string): string | null {
  const v = q.get(k)?.trim() ?? "";
  return v === "" ? null : v;
}

/** `location.search` as a link, or null when it names none of the link's
 *  parameters (a plain visit). `design=a.b:v` splits at the first colon:
 *  a design name never holds one. */
export function parseDeepLink(search: string): DeepLink | null {
  const q = new URLSearchParams(search);
  const raw = param(q, "design");
  let design: string | null = null;
  let variant: string | null = null;
  if (raw !== null) {
    const at = raw.indexOf(":");
    design = at < 0 ? raw : raw.slice(0, at).trim() || null;
    variant = at < 0 ? null : raw.slice(at + 1).trim() || null;
  }
  const z = param(q, "deck");
  // A dialect the workbench does not know is dropped: the deck opens detected.
  const dialect = param(q, "dialect");
  const decimal = (param(q, "decimal") ?? "")
    .split(",")
    .map((n) => n.trim())
    .filter((n) => n !== "");
  const analyses = param(q, "analyses");
  const rawFamily = param(q, "family");
  const family = rawFamily === null ? null : parseFamily(rawFamily);
  // A whole number here; its range is the view's (a bearing wraps, an
  // elevation is 1–89), which only the session knows.
  const rawKnobs = param(q, "knobs");
  const parsedKnobs = rawKnobs === null ? null : parseKnobs(rawKnobs);
  const ranges = parsedKnobs ? knobRanges(parsedKnobs.knobs) : "";
  const rawCut = param(q, "cut");
  const cut = rawCut !== null && /^-?\d+$/.test(rawCut) ? Number(rawCut) : null;
  const link: DeepLink = {
    design,
    variant,
    analysis: param(q, "analysis"),
    view: param(q, "view"),
    ...(param(q, "metric") !== null ? { metric: param(q, "metric") } : {}),
    run: q.get("run") === "1",
    ...(family ? { family } : {}),
    ...(rawFamily !== null && family === null
      ? { familyProblem: `family "${rawFamily}" is not knob:from:to:points[:log] or knob:option|option` }
      : {}),
    ...(cut !== null ? { cut } : {}),
    ...(rawCut !== null && cut === null ? { cutProblem: `cut "${rawCut}" is not a whole number of degrees` } : {}),
    ...(z === null
      ? {}
      : {
          deck: {
            z,
            name: param(q, "name") ?? "deck.nec",
            ...(isDialect(dialect) ? { dialect } : {}),
            ...(param(q, "readings") === "1" ? { accept_guesses: true } : {}),
            ...(param(q, "line_loss") === "held" ? { line_loss: "held" as const } : {}),
            ...(decimal.length > 0 ? { decimal_knobs: [...new Set(decimal)].sort() } : {}),
            ...(analyses !== null ? { analyses } : {}),
            ...(ranges ? { ranges } : {}),
          },
        }),
    ...(parsedKnobs && parsedKnobs.knobs.length > 0 ? { knobs: parsedKnobs.knobs } : {}),
    ...(parsedKnobs && parsedKnobs.problems.length > 0 ? { knobsProblems: parsedKnobs.problems } : {}),
    ...(z === null && analyses !== null ? { analyses } : {}),
  };
  return link.design ||
    link.variant ||
    link.analysis ||
    link.view ||
    link.run ||
    link.deck ||
    link.family ||
    link.familyProblem ||
    link.cut !== undefined ||
    link.cutProblem ||
    link.knobs ||
    link.knobsProblems ||
    link.analyses
    ? link
    : null;
}

/** What a link resolves to, or why it does not, in words the UI shows. */
export type Resolved<T> = { ok: true; value: T } | { ok: false; problem: string };

const USER_NS = "user.";

/** The design a link names in the catalog: its full name, or a bare design
 *  name that exactly one catalog family holds (as the CLI's `--design moxon`
 *  resolves; a bare name never reaches a user design, so none can shadow a
 *  catalog one). */
export function resolveDesign(name: string, examples: readonly ExampleDescriptor[]): Resolved<string> {
  if (examples.some((e) => e.name === name)) return { ok: true, value: name };
  if (!name.includes(".")) {
    const hits = examples.filter(
      (e) => !e.name.startsWith(USER_NS) && e.name.slice(e.name.lastIndexOf(".") + 1) === name,
    );
    if (hits.length === 1) return { ok: true, value: hits[0].name };
    if (hits.length > 1) {
      return {
        ok: false,
        problem: `design "${name}" is ambiguous: give one of ${hits.map((e) => `"${e.name}"`).join(", ")}`,
      };
    }
  }
  if (name.startsWith(USER_NS)) {
    return {
      ok: false,
      problem: `design "${name}" is not here: a user design opens only on the machine that has it`,
    };
  }
  if (name.startsWith(DECK_NS)) {
    return {
      ok: false,
      problem:
        `design "${name}" is an opened deck this page does not hold: its link was too long ` +
        "to carry the deck, so open the file again",
    };
  }
  return { ok: false, problem: `no design "${name}" in this workbench's catalog` };
}

/** A variant the design has, by its name. */
export function resolveVariant(variant: string, example: ExampleDescriptor): Resolved<string> {
  const have = example.variants ?? [];
  if (have.includes(variant)) return { ok: true, value: variant };
  return {
    ok: false,
    problem:
      `design "${example.name}" has no variant "${variant}"` +
      (have.length > 1 ? `; its variants: ${have.join(", ")}` : ""),
  };
}

/** The analysis a link names among the ones the design's picker lists (POST
 *  /analyses: its own, and the studies that include it, each a study by its
 *  full `source:name`). The order is `studies.find`'s, the rule `analyze
 *  --study` resolves a name by, over this picker's entries: the full name
 *  (an own analysis's name is its full name), then a source that holds one
 *  study, then a study's own short name when one study has it. A rule that
 *  matches more than one entry names them and resolves nothing. */
export function resolveAnalysis(name: string, entries: readonly AnalysisEntry[]): Resolved<AnalysisEntry> {
  const studies = entries.filter((e) => e.study);
  const rules = [
    entries.filter((e) => e.name === name),
    studies.filter((e) => e.study!.source === name),
    studies.filter((e) => e.study!.name === name),
  ];
  for (const hits of rules) {
    if (hits.length === 1) return { ok: true, value: hits[0] };
    if (hits.length > 1) {
      return {
        ok: false,
        problem: `analysis "${name}" is ambiguous: give one of ${hits.map((e) => `"${e.name}"`).join(", ")}`,
      };
    }
  }
  return {
    ok: false,
    problem:
      entries.length === 0
        ? `no analysis "${name}": this design lists none`
        : `no analysis "${name}" on this design; it lists ${entries.map((e) => `"${e.name}"`).join(", ")}`,
  };
}

/** A view the chart can draw what it shows, by its id. */
export function resolveView<V extends string>(view: string, views: readonly V[]): Resolved<V> {
  const hit = views.find((v) => v === view);
  return hit !== undefined
    ? { ok: true, value: hit }
    : { ok: false, problem: `no view "${view}" on this chart; it draws ${views.join(", ")}` };
}

/** What the URL records of a tab: its design and variant (null: the
 *  design's first, which the link then leaves out), and the chart's analysis
 *  and view (the view only beside an analysis). */
export type LinkState = {
  design: string;
  variant: string | null;
  analysis: string | null;
  view: string | null;
  /** The metric the Metric view draws, written only where it is not the
   *  analysis's first (AK#2327). */
  metric?: string | null;
  /** The opened deck the design is, when it is one: the link carries it in
   *  place of the design's key, when it fits (`decks.shareable`). */
  deck?: DeckPayload | null;
  /** The pattern family the chart draws (AK#1935): its knob and range,
   *  beside its pattern `view`; no analysis names it. */
  family?: LinkFamily | null;
  /** That family's cut angle (AK#1950), only where it is not the view's
   *  own (`chartLinkCut`); written only beside a `family`. */
  cut?: number | null;
  /** The knob values the link carries (AK#2045): a knob moved off its
   *  default, and every knob the deck has a range for (with it). */
  knobs?: readonly LinkKnob[] | null;
  /** A catalog design's analyses (AK#2045, packed): written beside the
   *  design. A deck's are its payload's (`deck.analyses`). */
  analyses?: string | null;
};

/** `search` with the link's parameters replaced by `state`'s (any other
 *  parameter kept, in its place), as `?…`, or "" when nothing is left. Never
 *  `run`: a link someone copies does not spend the visitor's solves. */
export function linkSearch(search: string, state: LinkState): string {
  const q = new URLSearchParams(search);
  for (const k of LINK_PARAMS) q.delete(k);
  const carried = !!state.deck && shareable(state.deck);
  if (state.deck && carried) {
    // The deck itself: any browser that opens the link rebuilds the design
    // from it. (Too long to carry, the key stands in: this page still opens
    // it, and the session says the link cannot share it.)
    q.set("deck", state.deck.z);
    q.set("name", state.deck.name);
    if (state.deck.dialect) q.set("dialect", state.deck.dialect);
    if (state.deck.accept_guesses) q.set("readings", "1");
    if (state.deck.line_loss === "held") q.set("line_loss", "held");
    if (state.deck.decimal_knobs?.length) q.set("decimal", state.deck.decimal_knobs.join(","));
    if (state.deck.analyses) q.set("analyses", state.deck.analyses);
  } else {
    q.set("design", state.variant ? `${state.design}:${state.variant}` : state.design);
    if (state.analyses && !state.deck) q.set("analyses", state.analyses);
  }
  if (state.knobs && state.knobs.length > 0) {
    // A deck's range rides only beside the deck: the key alone (the deck too
    // long to carry) already holds it.
    const knobs = carried || !state.deck ? state.knobs : state.knobs.map((k) => ({ name: k.name, value: k.value }));
    q.set("knobs", knobsParam(knobs));
  }
  if (state.analysis) {
    q.set("analysis", state.analysis);
    if (state.view) q.set("view", state.view);
    if (state.view === "Metric" && state.metric) q.set("metric", state.metric);
  } else if (state.family) {
    q.set("family", familyParam(state.family));
    if (state.view) q.set("view", state.view);
    if (state.view && state.cut !== null && state.cut !== undefined) q.set("cut", String(state.cut));
  }
  // URLSearchParams writes a space as "+" and escapes a colon, a comma and
  // parentheses; %20 and the bare characters (legal in a query) read the
  // same, and are what a person reading the link expects to see.
  const s = q
    .toString()
    .replace(/\+/g, "%20")
    .replace(/%3A/g, ":")
    .replace(/%2C/g, ",")
    .replace(/%28/g, "(")
    .replace(/%29/g, ")");
  return s ? `?${s}` : "";
}

/** The whole link for `state`, at this page's own origin and path. */
export function linkHref(loc: Pick<Location, "origin" | "pathname" | "search" | "hash">, state: LinkState): string {
  return `${loc.origin}${loc.pathname}${linkSearch(loc.search, state)}${loc.hash}`;
}
