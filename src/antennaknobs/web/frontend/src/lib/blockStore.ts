// Saved block designs for the prototype: kept in this browser only
// (localStorage), keyed by the design's name. The shipped editor saves into
// the design picker's own group instead (Steve, 2026-11-27); this is enough
// to start from scratch, keep a copy, and come back to it.
import { canonical, MINIMAL_STATION, type Program } from "./blocks";

const KEY = "antennaknobs.blocks.designs.v1";

export type Saved = Record<string, Program>;

export function readSaved(): Saved {
  try {
    const raw = localStorage.getItem(KEY);
    const v: unknown = raw ? JSON.parse(raw) : {};
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Saved) : {};
  } catch {
    return {};
  }
}

function writeSaved(s: Saved): boolean {
  try {
    localStorage.setItem(KEY, JSON.stringify(s));
    return true;
  } catch {
    return false;
  }
}

/** Saves `p` under its own name; false when the browser refuses storage. */
export function saveDesign(p: Program): boolean {
  return writeSaved({ ...readSaved(), [p.name]: p });
}

export function deleteDesign(name: string): boolean {
  const s = readSaved();
  delete s[name];
  return writeSaved(s);
}

/** Whether `p` is saved, unchanged, under its own name. */
export function isSaved(p: Program, saved: Saved): boolean {
  const s = saved[p.name];
  return !!s && canonical(s) === canonical(p);
}

/** A name not yet taken: "base", else "base 2", "base 3", … */
export function freeName(base: string, saved: Saved): string {
  if (!(base in saved)) return base;
  let i = 2;
  while (`${base} ${i}` in saved) i++;
  return `${base} ${i}`;
}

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
