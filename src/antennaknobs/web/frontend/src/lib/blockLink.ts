// Share links for Design with blocks. The hosted app keeps no files, so a
// design built there leaves as a link (or a downloaded .py): the program's
// canonical JSON, compressed as an opened deck's link carries its text
// (deflate-raw, base64url; lib/decks.ts), in the page address's FRAGMENT,
// `#blocks=<z>`. A fragment never reaches the server, a proxy's URL limit or
// a log line, so a link is bounded by the program cap alone: a program the
// server takes (its 64 KB text cap, served as `blocks.max_program_bytes`)
// compresses to well under MAX_BLOCKS_LINK_CHARS. Opening a link decodes it
// here, under the same cap, and the program then goes to the server like any
// other edit: nothing in a link is run.
//
// React-free, so the grammar is tested alone.

import { canonical, type Program } from "./blocks";
import { compressDeck } from "./decks";

export const BLOCKS_LINK_KEY = "blocks";

/** The longest compressed program a link carries: 64 KB of base64url, ~48 KB
 *  of deflate, which a 64 KB program never needs. */
export const MAX_BLOCKS_LINK_CHARS = 64 * 1024;

/** The program a link opens with when the server names no cap of its own. */
export const DEFAULT_MAX_PROGRAM_BYTES = 64 * 1024;

export type BlocksLink = { url: string } | { refusal: string };

/** `program`'s share link on the page at `href` (its fragment replaced), or
 *  why it cannot have one: over the program cap, or a link too long. */
export async function blocksLink(
  program: Program,
  href: string,
  maxProgramBytes: number = DEFAULT_MAX_PROGRAM_BYTES,
): Promise<BlocksLink> {
  const text = canonical(program);
  const bytes = new TextEncoder().encode(text).length;
  if (bytes > maxProgramBytes) {
    return {
      refusal: `This design is ${Math.ceil(bytes / 1024)} KB, over the ${Math.floor(maxProgramBytes / 1024)} KB a link carries; download the .py instead.`,
    };
  }
  const z = await compressDeck(text);
  if (z.length > MAX_BLOCKS_LINK_CHARS) {
    return { refusal: "This design does not fit in a link; download the .py instead." };
  }
  const base = href.split("#")[0];
  return { url: `${base}#${BLOCKS_LINK_KEY}=${z}` };
}

// A link opens once per page: a second tab, or the view mounted again,
// starts as it would without one.
let consumed = false;

/** The page's link payload the first time it is asked for, then null. */
export function takeLink(hash: string): string | null {
  if (consumed) return null;
  const z = linkPayload(hash);
  if (z !== null) consumed = true;
  return z;
}

/** Tests only: let the next mount read the page's link again. */
export function resetLinkForTests(): void {
  consumed = false;
}

/** The compressed program a page fragment (`location.hash`) carries, or null. */
export function linkPayload(hash: string): string | null {
  const h = hash.startsWith("#") ? hash.slice(1) : hash;
  for (const part of h.split("&")) {
    const [k, v] = part.split("=", 2);
    if (k === BLOCKS_LINK_KEY && v) return v;
  }
  return null;
}

function fromBase64Url(z: string): Uint8Array {
  const b64 = z.replace(/-/g, "+").replace(/_/g, "/");
  const bin = atob(b64 + "=".repeat((4 - (b64.length % 4)) % 4));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** The program a link's payload decodes to. Inflation stops past
 *  `maxProgramBytes`, so a small link cannot expand without bound; a payload
 *  that is not a compressed JSON object throws, with why. */
export async function programFromLink(
  z: string,
  maxProgramBytes: number = DEFAULT_MAX_PROGRAM_BYTES,
): Promise<Program> {
  if (z.length > MAX_BLOCKS_LINK_CHARS) throw new Error("the link is too long");
  let packed: Uint8Array;
  try {
    packed = fromBase64Url(z);
  } catch {
    throw new Error("the link's program is not base64url");
  }
  const input = new ReadableStream<BufferSource>({
    start(c) {
      c.enqueue(new Uint8Array(packed));
      c.close();
    },
  });
  const reader = input.pipeThrough(new DecompressionStream("deflate-raw")).getReader();
  const parts: Uint8Array[] = [];
  let n = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      n += value.length;
      if (n > maxProgramBytes) {
        await reader.cancel();
        throw new Error(`the link's program is over ${Math.floor(maxProgramBytes / 1024)} KB`);
      }
      parts.push(value);
    }
  } catch (e) {
    if (e instanceof Error && e.message.startsWith("the link's program")) throw e;
    throw new Error("the link's program does not decompress", { cause: e });
  }
  const bytes = new Uint8Array(n);
  let at = 0;
  for (const p of parts) {
    bytes.set(p, at);
    at += p.length;
  }
  let tree: unknown;
  try {
    tree = JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new Error("the link's program is not JSON");
  }
  if (!tree || typeof tree !== "object" || Array.isArray(tree)) {
    throw new Error("the link's program is not a block program");
  }
  return tree as Program;
}
