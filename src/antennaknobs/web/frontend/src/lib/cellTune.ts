// An analysis's tune (AK#2115, `Analysis(tune=an.Hold(...))`): each curve's
// own antenna is tuned once, by POST /tune, and its sweep or pattern then
// runs on the tuned request. The chart's runners call `fetchTune` first,
// inside the run their dwell already gates, so nothing here is on a timer: a
// drag aborts and re-dwells the run, and starts no tune of its own.

import type { SolveRequest } from "./api";
import { apiFetch } from "./pin";
import { solveSignature } from "./solveSignature";

/** A tune as /analyses serves it: the objective, the knobs it sets (resolved
 *  on the tab's design) with their bounds, a band tune's frequencies, its Z0
 *  (null: the session's), and `spec`, the an.Hold as data, which every
 *  curve's /tune sends back. Opaque here. */
export type TuneRun = {
  objective: string;
  knobs: string[];
  bounds: Record<string, [number, number]>;
  bands: number[];
  z0: number | null;
  spec: unknown;
};

/** What a tune answered. It is kept ON the curve's own data, so it blanks,
 *  dims and is replaced with the curve it belongs to. */
export type Tuned = {
  /** The tuned knobs by name. */
  knobs: Record<string, number>;
  /** The request fields that carry them. */
  set: Record<string, unknown>;
  atBound: { name: string; bound: string }[];
  /** The optimizer's own sentences about the answer (a bound). */
  notes: string[];
  worstSwr: number | null;
};

/** A curve /tune refused, with the optimizer's reason. */
export class TuneRefused extends Error {
  readonly status: number | undefined;
  constructor(message: string, status?: number) {
    super(message);
    this.name = "TuneRefused";
    this.status = status;
  }
}

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** A served tune; null for none, undefined when malformed (the entry is then
 *  dropped: drawn without its tune it would be another antenna). */
export function parseTune(v: unknown): TuneRun | null | undefined {
  if (v === null || v === undefined) return null;
  if (typeof v !== "object") return undefined;
  const o = v as Record<string, unknown>;
  if (typeof o.objective !== "string" || o.spec === undefined || o.spec === null) return undefined;
  if (!Array.isArray(o.knobs) || o.knobs.length === 0 || !o.knobs.every((k) => typeof k === "string")) {
    return undefined;
  }
  const knobs = o.knobs as string[];
  const b = (o.bounds ?? {}) as Record<string, unknown>;
  const bounds: Record<string, [number, number]> = {};
  for (const k of knobs) {
    const pair = b[k];
    if (Array.isArray(pair) && isNum(pair[0]) && isNum(pair[1])) bounds[k] = [pair[0], pair[1]];
  }
  return {
    objective: o.objective,
    knobs,
    bounds,
    bands: Array.isArray(o.bands) ? o.bands.filter(isNum) : [],
    z0: isNum(o.z0) ? o.z0 : null,
    spec: o.spec,
  };
}

/** A request without the knobs the tune sets: their live values are not
 *  this curve's inputs, since a tune starts from the design's defaults. A
 *  group's leaf (`bands.0.length`) stays, with its group. */
function untuned(req: SolveRequest, tune: TuneRun): SolveRequest {
  const drop = new Set(tune.knobs);
  return Object.fromEntries(Object.entries(req).filter(([k]) => !drop.has(k))) as unknown as SolveRequest;
}

/** A runner's signature (`of`) with the tune in it: the tune itself, and the
 *  two display inputs it turns into physics, the session's Z0 (unless the
 *  tune names its own or needs none) and, for a tune at one frequency, the
 *  measurement dial. Without a tune, `of(req)` exactly. */
export function tunedSignature(
  of: (req: SolveRequest) => string,
  req: SolveRequest,
  tune: TuneRun | null | undefined,
): string {
  if (!tune) return of(req);
  const r = req as unknown as Record<string, unknown>;
  return (
    of(untuned(req, tune)) +
    JSON.stringify([
      tune.spec,
      tune.z0 === null && tune.objective !== "resonance" ? (r.z0_ohms ?? null) : null,
      tune.bands.length === 0 ? (r.measurement_freq_mhz ?? null) : null,
    ])
  );
}

// The last answers, so an edit that leaves the antenna alone (a new
// frequency range, a view, a knob scrubbed back) sweeps at once. Not for a
// user design or a deck: its file can change under an unchanged request.
const MEMO_MAX = 48;
const memo = new Map<string, Tuned>();

/** Forget every answer (tests). */
export function clearTuneMemo(): void {
  memo.clear();
}

/** One curve tuned, or null for a run the server dropped (its Cancel).
 *  Throws TuneRefused with the server's reason, and AbortError when
 *  `signal` trips. */
export async function fetchTune(
  req: SolveRequest,
  tune: TuneRun,
  opts: { signal: AbortSignal; approved: boolean },
): Promise<Tuned | null> {
  const body = untuned(req, tune);
  const geometry = String(req.geometry ?? "");
  const key = geometry.startsWith("user.") || geometry.startsWith("@")
    ? null
    : tunedSignature(solveSignature, req, tune);
  const have = key === null ? undefined : memo.get(key);
  if (key !== null && have) {
    memo.delete(key);
    memo.set(key, have);
    return have;
  }
  const resp = await apiFetch("/tune", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, tune: tune.spec, _approved: opts.approved }),
    signal: opts.signal,
  });
  const j = (await resp.json().catch(() => null)) as Record<string, unknown> | null;
  if (!resp.ok) {
    throw new TuneRefused(
      typeof j?.detail === "string" ? j.detail : `the server refused the tune (${resp.status})`,
      resp.status,
    );
  }
  if (j?.available !== true || !j.tuned || !j.set) {
    if (typeof j?.error === "string") throw new TuneRefused(j.error);
    return null;
  }
  const out: Tuned = {
    knobs: j.tuned as Record<string, number>,
    set: j.set as Record<string, unknown>,
    atBound: Array.isArray(j.at_bound) ? (j.at_bound as Tuned["atBound"]) : [],
    notes: Array.isArray(j.notes) ? j.notes.map(String) : [],
    worstSwr: isNum(j.worst_swr) ? j.worst_swr : null,
  };
  if (key !== null) {
    memo.set(key, out);
    if (memo.size > MEMO_MAX) memo.delete(memo.keys().next().value as string);
  }
  return out;
}

/** The request of the tuned antenna. */
export function applyTuned<T extends object>(req: T, tuned: Tuned | null | undefined): T {
  return tuned ? { ...req, ...tuned.set } : req;
}

/** The lane generation a curve's batch carries: none for a tuned one. It
 *  does not follow the knobs it tunes, so a drag of one of them must not
 *  supersede it on the server with nothing here to ask again; the runner
 *  aborts it itself when an input it does follow moves. */
export function batchGen(tuned: Tuned | null | undefined, gen: number): { _gen?: number } {
  return tuned ? {} : { _gen: gen };
}

/** A curve's tuned knobs as its legend row says them, to four figures so a row
 *  is one line; the Table and the CSV carry them whole. */
export function tunedText(t: Tuned): string {
  const knobs = Object.entries(t.knobs).map(([k, v]) => `${k} ${Number(v.toPrecision(4))}`);
  return knobs.join(", ") + (t.worstSwr !== null ? `; worst SWR ${t.worstSwr.toFixed(2)}` : "");
}

/** What a row adds of a tune that wants a second look: the knobs that ended
 *  at a bound, in a few words (six curves can each have one), with the
 *  optimizer's whole sentences for a tooltip. Null: nothing to add. */
export function tunedNote(t: Tuned): { short: string; full: string } | null {
  if (t.notes.length === 0) return null;
  const full = t.notes.join("; ");
  const short = t.atBound.map((b) => `${b.name} at its ${b.bound}`).join(", ");
  return { short: short || full, full };
}
