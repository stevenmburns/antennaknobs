import type { SolveRequest } from "./api";

// Client-side twin of the server's cache key (web/server.py::
// _CACHE_KEY_BLOCKLIST) — the same idea at the other end of the wire:
// every request field is load-bearing unless explicitly exempted. Keying
// the background-analysis effects on this signature flips the invalidation
// polarity (issue #692): a new SolveRequest field invalidates every
// analysis by default, and opting *out* takes an exemption entry — the
// safe failure mode. (The old polarity — nothing invalidates unless
// hand-listed — is how the measurement plane was forgotten in #652 c.)
//
// These are the pure-metadata fields: scheduling identity, zero physics.
// Kept in lockstep with the server blocklist's metadata entries.
const METADATA_EXEMPT = [
  "_request_id",
  "_client_ts",
  "_seq",
  "_session",
  "_gen",
  "_approved",
  // Adaptive refinement's lane-kind marker (issue #744) — scheduling, not
  // physics. Never reaches a signature today (it is attached to the sweep
  // BODY, not to buildRequest's output), but the two blocklists are kept in
  // lockstep on purpose: the next field to travel both paths should not
  // have to rediscover this.
  "_refine",
  // The lane stream a chart's curve runs on (AK#1757 step 5 unit 4):
  // scheduling only, and it DOES ride buildRequest's output (a cell's
  // request builder stamps it), so leaving it out of this list would key
  // each curve's runner on its own stream name.
  "_stream",
  // An opened deck's text (lib/decks.ts): transport only, added on the way
  // out (withDeck); the design key already names the deck by its hash.
  "_deck",
  // A block program being built (lib/decks.ts): the same, named by its hash.
  "_blocks",
] as const;

/** Stable stringification of a solve request minus the metadata fields and
 *  a per-caller exemption list — the one physics dependency an analysis
 *  effect needs. Keys are sorted recursively so the signature doesn't
 *  depend on construction order (the server hashes with sort_keys=True for
 *  the same reason), and exempt keys are dropped at every nesting level,
 *  matching the server's quantise() walk. */
export function solveSignature(
  req: SolveRequest,
  opts: { exempt?: readonly string[] } = {},
): string {
  const drop = new Set<string>([...METADATA_EXEMPT, ...(opts.exempt ?? [])]);
  const strip = (x: unknown): unknown => {
    if (Array.isArray(x)) return x.map(strip);
    if (x !== null && typeof x === "object") {
      const rec = x as Record<string, unknown>;
      return Object.fromEntries(
        Object.keys(rec)
          .filter((k) => !drop.has(k))
          .sort()
          .map((k) => [k, strip(rec[k])]),
      );
    }
    return x;
  };
  return JSON.stringify(strip(req));
}

// The request fields that say WHICH ground and WHICH engine a solve was for
// (AK#1796): the ground switch, model, terrain and soil, and the solver, its
// momwire model and options. Not the knobs, frequencies or plane — a knob
// drag streams intermediate results by design, and each is a fair answer
// for a design one tick back.
const GROUND_ENGINE_FIELDS = [
  "ground",
  "ground_fast",
  "ground_model",
  "terrain",
  "soil",
  "solver",
  "momwire_model",
  "model_options",
] as const;

/** The ground-and-engine part of a request, as a stable string: two requests
 *  with equal signatures ask for the same ground on the same engine. The
 *  readout compares the request that produced its result with the one the
 *  controls ask for now, and shows no impedance for another ground's solve
 *  (AK#1796). */
export function groundEngineSignature(req: SolveRequest): string {
  const rec = req as unknown as Record<string, unknown>;
  const picked = Object.fromEntries(
    GROUND_ENGINE_FIELDS.filter((k) => rec[k] !== undefined).map((k) => [k, rec[k]]),
  );
  return solveSignature(picked as unknown as SolveRequest);
}
