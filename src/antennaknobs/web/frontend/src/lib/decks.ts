// Opened decks (AC6LA, QRZ 1005128 #40/#42): a visitor's own .nec / .ssn / .maa
// / .ez, studied in the workbench with nothing installed, and shared by its link.
//
// The deck travels as its TEXT, never parsed here -- an EZNEC .ez, which is
// binary, as its BYTES (AK#1958). The browser compresses it
// (CompressionStream "deflate-raw", base64url) into the page's address,
// `?deck=<z>&name=<file name>`, and POSTs it to /deck, which parses it with the
// same importer `@path` uses and answers with the design key
// (`deck.<hash12>`) and the catalog record. Every later request for that
// design carries the deck again (`_deck`) so a server that has never seen it
// — a restart, a second machine, an evicted entry — rebuilds it on the spot:
// the link is the whole state. `withDeck` adds it; `ensureDeckTransport`
// wraps `fetch` so every POST naming a deck carries it without each of the
// workbench's two dozen request sites knowing decks exist, and the /ws solve
// channel calls `withDeck` itself.
//
// A link may also carry analyses for the deck (AK#2045), `&analyses=<z>`: the
// same stylized Python a design's `build_analyses()` returns, compressed the
// same way. They travel beside the deck in every payload (`analyses`), so a
// server that rebuilds the deck lists them again; the server reads them
// without running them, and they are part of the deck's key.
//
// The link's knob ranges (`&knobs=`, lib/deepLink.ts) ride the same way
// (`ranges`, `<knob>:<min>:<max>,…`): a deck's SY knob has no range of its
// own, the server makes the link's its min/max (so a hold on it can run), and
// they are part of the key too. The knob values are the panel's, not the
// deck's, and never ride here.
//
// So do the knobs the reader switched from whole numbers to decimals
// (AK#2297, `decimal_knobs`, the link's `&decimal=`): the import's
// whole-number reading of a symbol is a guess, and only the server can read
// the deck the other way.
//
// The block program being built in Design with blocks rides the same seams
// (Steve, 2026-11-29): once it compiles it is the session's design,
// `blocks.<hash12>` (the server's `/blocks/design` names it), and every
// request for it carries the program as `_blocks`, so `withDeck`, the fetch
// wrapper and the /ws solve carry it with no transport of their own. The
// store below keeps each session's current program; the picker shows it by
// its design name, marked unsaved (`deckTitleFor`).
//
// React-free, so the link grammar and the store are tested alone.

import type { ExampleDescriptor } from "./params";
import { apiFetch } from "./pin";

export const DECK_NS = "deck.";

/** The longest compressed deck a shareable link carries (~8 KB). Past it the
 *  deck still opens in this tab; the page says the link cannot share it. */
export const MAX_SHARE_CHARS = 8000;

/** The NEC dialects a reader may choose to read a deck in (the server's
 *  `nec_import.parse_nec(dialect=...)`); absent means detect. */
export const DIALECTS = ["nec2", "nec4", "nec5"] as const;
export type Dialect = (typeof DIALECTS)[number];
export const DIALECT_LABEL: Record<Dialect, string> = { nec2: "NEC-2", nec4: "NEC-4", nec5: "NEC-5" };

export const isDialect = (v: unknown): v is Dialect =>
  typeof v === "string" && (DIALECTS as readonly string[]).includes(v);

/** The laws an EZNEC .ez's lossy lines can follow (AK#1973, the server's
 *  `ez_import.LINE_LOSS_LAWS`), the default first. A payload and a link carry
 *  the choice only when it is not the default. */
export const LINE_LOSS_LAWS = ["sqrt", "held"] as const;
export type LineLossLaw = (typeof LINE_LOSS_LAWS)[number];
export const LINE_LOSS_LABEL: Record<LineLossLaw, string> = {
  sqrt: "loss ∝ √f",
  held: "held at the model frequency",
};

/** `dialect`: the reader's choice, absent to let the server detect it.
 *  `analyses`: the analyses a link carried for the deck (AK#2045), compressed
 *  as the deck is; absent when it carried none. `ranges`: the knob ranges
 *  the link gave it (AK#2045, `deepLink.knobRanges`), absent for none. */
export type DeckPayload = {
  name: string;
  z: string;
  dialect?: Dialect;
  analyses?: string;
  ranges?: string;
  /** An .ez opened with the readings its format leaves undefined (AK#2173:
   *  the refusal's "Open with this reading"); part of the deck's key. */
  accept_guesses?: boolean;
  /** Knobs the import made whole-number, read as decimals instead (AK#2297:
   *  the knob menu's Whole numbers box), sorted; part of the deck's key. */
  decimal_knobs?: string[];
  /** An .ez's lossy lines held at the model frequency (AK#1973); absent for
   *  the default, loss ∝ √f. Part of the deck's key. */
  line_loss?: "held";
};

/** What /deck says the deck was read as, and why. */
export type DeckDialect = {
  read_as: Dialect;
  reason: string;
  /** What detection alone reads it as (null: detection refuses it). */
  detected: Dialect | null;
  chosen: Dialect | null;
  /** The reading the page offers in one line (AK#2397): "nec5" for an
   *  untagged deck (no marker either way, read as NEC-2) that also reads as
   *  NEC-5; null or absent otherwise. */
  offer?: Dialect | null;
};

export type OpenedDeck = DeckPayload & {
  key: string;
  example: ExampleDescriptor;
  readAs?: DeckDialect | null;
  /** The law the deck's lossy lines follow, as the server ran it (AK#1973);
   *  null or absent for a deck with no line to choose for. */
  lineLoss?: LineLossLaw | null;
  /** Why the server refused the link's analyses (the deck opened without
   *  them), in its words; null or absent when it read them or there were none. */
  analysesRefusal?: string | null;
  /** The link's knob ranges the server did not take, by name (the deck
   *  opened with the rest); null or absent for none. */
  rangesRefusal?: string | null;
};

export const isDeck = (g: unknown): g is string =>
  typeof g === "string" && g.startsWith(DECK_NS);

/** An opened deck's hover (AK#2071): its file name, and the dialect when the
 *  reader chose one -- the same file read two ways is two entries, labelled
 *  alike. Browsers never expose the folder, so the name is all there is. */
export const deckTitle = (d: DeckPayload): string =>
  (d.dialect ? `${d.name}, read as ${DIALECT_LABEL[d.dialect]}` : d.name) +
  (d.accept_guesses ? ", with the readings taken" : "") +
  (d.decimal_knobs?.length ? `, ${d.decimal_knobs.join(", ")} in decimals` : "") +
  (d.line_loss === "held" ? ", lossy lines held at the model frequency" : "");

/** The hover for a picker entry: an opened deck's `deckTitle`, a block
 *  design being built's `blocksTitle`, nothing for a catalog or user design. */
export function deckTitleFor(name: string): string | undefined {
  if (isBlocksKey(name)) {
    const b = blockDesigns.get(name);
    return b ? blocksTitle(b) : undefined;
  }
  const d = isDeck(name) ? deckFor(name) : undefined;
  return d ? deckTitle(d) : undefined;
}

/** Whether a deck's compressed form fits a link someone can share. The cap is
 *  per part: the deck, and its analyses (AK#2045), each at most
 *  MAX_SHARE_CHARS (the doublet's three analyses take about 400). */
export const shareable = (d: DeckPayload): boolean =>
  d.z.length <= MAX_SHARE_CHARS && (d.analyses ?? "").length <= MAX_SHARE_CHARS;

// --- The store (module-level: every tab of the page shares it) -------------

const decks = new Map<string, OpenedDeck>();
const listeners = new Set<() => void>();
let snapshot: readonly OpenedDeck[] = [];

export function subscribeDecks(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

/** Every deck opened in this page, oldest first (a stable snapshot for
 *  useSyncExternalStore). */
export function openedDecks(): readonly OpenedDeck[] {
  return snapshot;
}

export function deckFor(key: string): OpenedDeck | undefined {
  return decks.get(key);
}

export function rememberDeck(d: OpenedDeck): void {
  decks.set(d.key, d);
  snapshot = [...decks.values()];
  ensureDeckTransport();
  for (const fn of listeners) fn();
}

/** Tests only: forget every deck. */
export function clearDecks(): void {
  decks.clear();
  snapshot = [];
  for (const fn of listeners) fn();
}

// --- The block program being built (Design with blocks) ---------------------

export const BLOCKS_NS = "blocks.";

export const isBlocksKey = (g: unknown): g is string =>
  typeof g === "string" && g.startsWith(BLOCKS_NS);

/** A compiled block program, registered on the server under `key`. `program`
 *  is the v1 JSON exactly as it was registered: the server checks its hash
 *  against the key, so it travels unchanged. */
export type LiveBlocksDesign = { key: string; program: unknown; example: ExampleDescriptor };

/** How many programs the page keeps for transport. Each compiling edit is a
 *  new one; only each session's current one is in the picker. */
export const MAX_BLOCK_DESIGNS = 16;

const blockDesigns = new Map<string, LiveBlocksDesign>();
// The key each session (its owner id) is on: what the picker lists.
const currentBlocks = new Map<string, string>();
const blocksListeners = new Set<() => void>();
let blocksSnapshot: readonly LiveBlocksDesign[] = [];

/** The hover of a block design being built: its name, and that it is not
 *  saved. */
export const blocksTitle = (b: LiveBlocksDesign): string =>
  `${b.example.label} (unsaved, in Design with blocks)`;

export function subscribeBlockDesigns(fn: () => void): () => void {
  blocksListeners.add(fn);
  return () => {
    blocksListeners.delete(fn);
  };
}

/** Each session's current block design (a stable snapshot for
 *  useSyncExternalStore). */
export function liveBlockDesigns(): readonly LiveBlocksDesign[] {
  return blocksSnapshot;
}

export function blockDesignFor(key: string): LiveBlocksDesign | undefined {
  return blockDesigns.get(key);
}

/** `d` is now `owner`'s block design. Older programs stay for transport (a
 *  request already built for one still carries it) up to MAX_BLOCK_DESIGNS,
 *  never dropping a session's current one. */
export function rememberBlockDesign(d: LiveBlocksDesign, owner: string): void {
  blockDesigns.delete(d.key);
  blockDesigns.set(d.key, d);
  currentBlocks.set(owner, d.key);
  const current = new Set(currentBlocks.values());
  for (const k of blockDesigns.keys()) {
    if (blockDesigns.size <= MAX_BLOCK_DESIGNS) break;
    if (!current.has(k)) blockDesigns.delete(k);
  }
  blocksSnapshot = [...current].map((k) => blockDesigns.get(k)!).filter(Boolean);
  ensureDeckTransport();
  for (const fn of blocksListeners) fn();
}

/** Tests only: forget every block design. */
export function clearBlockDesigns(): void {
  blockDesigns.clear();
  currentBlocks.clear();
  blocksSnapshot = [];
  for (const fn of blocksListeners) fn();
}

// --- Compression -----------------------------------------------------------

function toBase64Url(bytes: Uint8Array): string {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function drain(stream: ReadableStream<Uint8Array>): Promise<Uint8Array> {
  const reader = stream.getReader();
  const parts: Uint8Array[] = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    n += value.length;
  }
  const out = new Uint8Array(n);
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}

/** A deck's text as the link carries it: deflate-raw, base64url. */
export async function compressDeck(text: string): Promise<string> {
  return compressBytes(new TextEncoder().encode(text));
}

/** A file's bytes as the link carries them (a binary .ez, AK#1958): the same
 *  deflate-raw + base64url as a text deck, with no text encoding between. The
 *  server reads an .ez's payload as bytes. */
export async function compressBytes(bytes: Uint8Array): Promise<string> {
  const input = new ReadableStream<BufferSource>({
    start(c) {
      // A copy backed by a plain ArrayBuffer, which BufferSource requires.
      c.enqueue(new Uint8Array(bytes));
      c.close();
    },
  });
  return toBase64Url(await drain(input.pipeThrough(new CompressionStream("deflate-raw"))));
}

// --- The server ------------------------------------------------------------

/** What /deck refused, in its words, and its kind ("refused", "rate", ...).
 *  `reading` is the reading an .ez refusal can take on request (AK#2173),
 *  null for every other refusal; `payload` is what was sent, so the page can
 *  open it again with that reading. */
export class DeckOpenError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly deckStatus: string | null,
    readonly reading: string | null = null,
    readonly payload: DeckPayload | null = null,
  ) {
    super(message);
  }
}

/** Open a deck on the server: its key and catalog record, remembered. */
export async function openDeck(payload: DeckPayload): Promise<OpenedDeck> {
  const resp = await apiFetch("/deck", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let body: {
    key?: string;
    example?: ExampleDescriptor;
    dialect?: DeckDialect | null;
    line_loss?: LineLossLaw | null;
    analyses_refusal?: string | null;
    ranges_refusal?: string | null;
    detail?: string;
    deck_status?: string;
    reading?: string;
  } = {};
  try {
    body = await resp.json();
  } catch {
    /* no JSON: the status says it */
  }
  if (!resp.ok || !body.key || !body.example) {
    throw new DeckOpenError(
      body.detail ?? `Could not open ${payload.name} (${resp.status}).`,
      resp.status,
      body.deck_status ?? null,
      body.reading ?? null,
      payload,
    );
  }
  const d: OpenedDeck = {
    ...payload,
    key: body.key,
    // Labelled by its file name, extension included (AK#2071): the server
    // names it by the stem, so foo.ez and foo.nec would read alike.
    example: { ...body.example, label: payload.name },
    readAs: body.dialect ?? null,
    lineLoss: body.line_loss ?? null,
    analysesRefusal: body.analyses_refusal ?? null,
    rangesRefusal: body.ranges_refusal ?? null,
  };
  rememberDeck(d);
  return d;
}

/** An MMANA-GAL `.maa` file's text from its bytes. MMANA writes ASCII or
 *  cp1251 (Cyrillic headers and comments, never UTF-8), so the bytes are read
 *  as UTF-8 when they are valid UTF-8 and as windows-1251 otherwise -- the
 *  server's `maa_import.decode_maa` rule. Read as UTF-8 regardless, a Cyrillic
 *  `с` in a position (`w1с`, which MMANA accepts) would arrive as U+FFFD. */
export function decodeMaaBytes(bytes: Uint8Array): string {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1251").decode(bytes);
  }
}

/** A chosen design file's text: a `.maa` through `decodeMaaBytes`, every
 *  other file as UTF-8. */
export async function readDesignFile(file: File): Promise<string> {
  if (/\.maa$/i.test(file.name) && typeof file.arrayBuffer === "function") {
    return decodeMaaBytes(new Uint8Array(await file.arrayBuffer()));
  }
  return file.text();
}

/** Whether a file name is an EZNEC .ez model, which travels as bytes. */
export const isBinaryDesign = (name: string): boolean => /\.ez$/i.test(name);

/** Read a chosen file and open it: the browser reads the text (an .ez's
 *  bytes), nothing parses it here. */
export async function openDeckFile(file: File): Promise<OpenedDeck> {
  if (isBinaryDesign(file.name)) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    return openDeck({ name: file.name, z: await compressBytes(bytes) });
  }
  const text = await readDesignFile(file);
  return openDeck({ name: file.name, z: await compressDeck(text) });
}

// --- Carrying the deck on every request ------------------------------------

/** What a request carries to rebuild a deck: its name, text, the dialect
 *  it was chosen to be read in (none when detected), and the analyses and
 *  knob ranges its link carried (none when it carried none), all part of its
 *  key. */
export function deckPayload(d: DeckPayload): DeckPayload {
  return {
    name: d.name,
    z: d.z,
    ...(d.dialect ? { dialect: d.dialect } : {}),
    ...(d.analyses ? { analyses: d.analyses } : {}),
    ...(d.ranges ? { ranges: d.ranges } : {}),
    ...(d.accept_guesses ? { accept_guesses: true } : {}),
    ...(d.decimal_knobs?.length ? { decimal_knobs: [...d.decimal_knobs] } : {}),
    ...(d.line_loss === "held" ? { line_loss: "held" as const } : {}),
  };
}

/** `list` with `name` read as decimals (`decimal`) or as whole numbers,
 *  sorted and once each, as the server keys it. */
export function withDecimalKnob(list: readonly string[] | undefined, name: string, decimal: boolean): string[] {
  const out = new Set(list ?? []);
  if (decimal) out.add(name);
  else out.delete(name);
  return [...out].sort();
}

/** `body` with its design's deck added as `_deck`, when it names an opened
 *  deck this page holds, or its block program as `_blocks`, when it names a
 *  block design being built; `body` itself otherwise. */
export function withDeck<T extends Record<string, unknown>>(body: T): T {
  const g = body.geometry;
  if (isBlocksKey(g)) {
    if ("_blocks" in body) return body;
    const b = blockDesigns.get(g);
    return b ? { ...body, _blocks: b.program } : body;
  }
  if (!isDeck(g) || "_deck" in body) return body;
  const d = decks.get(g);
  return d ? { ...body, _deck: deckPayload(d) } : body;
}

/** A JSON request body string with `_deck` or `_blocks` added (see
 *  `withDeck`); any other body is returned as it was. */
export function withDeckBody(body: unknown): unknown {
  if (typeof body !== "string" || !(body.includes(`"${DECK_NS}`) || body.includes(`"${BLOCKS_NS}`))) return body;
  try {
    const parsed: unknown = JSON.parse(body);
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return body;
    const out = withDeck(parsed as Record<string, unknown>);
    return out === parsed ? body : JSON.stringify(out);
  } catch {
    return body;
  }
}

const WRAPPED = Symbol.for("antennaknobs.deckFetch");

/** Wrap the page's `fetch` (once) so a POST naming an opened deck or a block
 *  design being built carries it. Idempotent; re-wraps a `fetch` someone
 *  replaced since. */
export function ensureDeckTransport(): void {
  const current = globalThis.fetch as typeof fetch & { [WRAPPED]?: true };
  if (typeof current !== "function" || current[WRAPPED]) return;
  const wrapped = ((input: RequestInfo | URL, init?: RequestInit) => {
    if (init && init.body !== undefined && (decks.size > 0 || blockDesigns.size > 0)) {
      const body = withDeckBody(init.body);
      if (body !== init.body) init = { ...init, body: body as BodyInit };
    }
    return current(input, init);
  }) as typeof fetch & { [WRAPPED]?: true };
  wrapped[WRAPPED] = true;
  globalThis.fetch = wrapped;
}
