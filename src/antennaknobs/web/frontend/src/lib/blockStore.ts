// Naming and starting block designs. A saved block design is a `.py` in the
// user-design folder (lib/blocks' saveProgram), listed beside the hand-written
// designs (Steve, 2026-11-29, Q3); nothing is kept in the browser.
import { MINIMAL_STATION, type Program } from "./blocks";

/** A name not yet taken: "base", else "base_2", "base_3", … */
export function freeName(base: string, taken: Iterable<string>): string {
  const t = new Set(taken);
  if (!t.has(base)) return base;
  let i = 2;
  while (t.has(`${base}_${i}`)) i++;
  return `${base}_${i}`;
}

/** The file name a design's name suggests: letters, digits and `_`, a letter
 *  first, at most 64 characters (the server's rule for a design's file). */
export function fileStem(name: string): string {
  const s = name
    .normalize("NFKD")
    .replace(/[^A-Za-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();
  const lead = /^[a-z]/.test(s) ? s : `blocks_${s}`;
  return lead.slice(0, 64).replace(/_+$/, "");
}

export const FILE_RE = /^[A-Za-z][A-Za-z0-9_]{0,63}$/;

/** An empty canvas: a name, a frequency, the minimal station and no blocks.
 *  It solves once a wire named `feed` exists. */
export function emptyProgram(name: string): Program {
  return {
    block: "design",
    schema: 1,
    name,
    freq_mhz: 14.2,
    params: [],
    body: [],
    station: structuredClone(MINIMAL_STATION),
  };
}
