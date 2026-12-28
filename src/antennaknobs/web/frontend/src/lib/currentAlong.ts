// The "Current along wire" view's data (AK#2467): the solve's current along
// each DESIGN wire, as POST /current_along serves it for a solve_id
// (`web/adapter._current_along`, `antennaknobs.current_convergence`); never
// part of the solve response, which it would swell by up to most of a MB on a
// many-wire design. Floats arrive rounded to six significant digits. s is arc
// length on the design's own wires, so a curve kept from one solve and a
// curve from the next (another mesh, another basis) share the axis.
//
// The arithmetic mirrors the CLI's `current_convergence` so the view and
// `analyze --analysis "current convergence"` read the same numbers: the
// difference is |I - I_ref| / max |I_ref| on the common grid, the relative L2
// error is sqrt(sum ∫|ΔI|² ds / sum ∫|I_ref|² ds) by the trapezoid on it, and
// the phase is unwrapped along s on the branch that puts the largest
// current's phase in (-180, 180], blank where the current is too small to
// have one.

/** One design wire as served. */
export type CurrentAlongWire = {
  number: number;
  name: string;
  length_m: number;
  closed: boolean;
  junctions_s: number[];
  sample_arc: number[];
  currents_re: number[];
  currents_im: number[];
  /** The sample each point of the common grid reads (right-continuous at a
   *  jump); `points` of them. */
  grid_index: number[];
};

export type CurrentAlongPort = { name: string | null; wire: number; s: number };

/** A solve's `current_along`: the curve, or the server's reason it has
 *  none. */
export type CurrentAlongPayload =
  | {
      basis: string;
      segments: number;
      staircase: boolean;
      points: number;
      wires: CurrentAlongWire[];
      ports: CurrentAlongPort[];
      i_feed: [number, number] | null;
    }
  | { refused: string };

/** POST /current_along's answer: the payload for `solve_id`; or `moved`
 *  (that solve's payload is gone and the request has changed since, so
 *  nothing ran: the newer solve asks for its own); or `superseded` (a newer
 *  request overtook the re-solve). */
export type CurrentAlongReply = {
  solve_id?: string;
  current_along?: CurrentAlongPayload;
  moved?: boolean;
  superseded?: boolean;
};

/** What the view is handed: the payload of the solve it shows, or of the
 *  last one while the next is being fetched (`stale`), and whether a fetch
 *  is out. `error` is the reason a fetch failed outright. */
export type CurrentAlongViewData = {
  payload: CurrentAlongPayload | null;
  solveId: string | null;
  loading: boolean;
  stale: boolean;
  error: string | null;
  /** The slot and density the shown solve was asked with ("slot A, N=15"),
   *  as the session spells them, or null. */
  context?: string | null;
};

/** One curve the view draws: a solve's payload under a label. */
export type CurrentCurve = {
  key: string;
  label: string;
  basis: string;
  segments: number;
  staircase: boolean;
  points: number;
  wires: CurrentAlongWire[];
  ports: CurrentAlongPort[];
  iFeed: [number, number] | null;
  /** The slot and density it was solved with, or null. */
  context?: string | null;
};

export type Normalize = "source" | "feed";

/** The curve a solve's payload is, or null for a refusal or none. */
export function curveOf(
  p: CurrentAlongPayload | null | undefined,
  key: string,
  context: string | null = null,
): CurrentCurve | null {
  if (!p || "refused" in p) return null;
  return {
    key,
    label: `${p.basis} N=${p.segments}`,
    basis: p.basis,
    segments: p.segments,
    staircase: p.staircase,
    points: p.points,
    wires: p.wires,
    ports: p.ports,
    iFeed: p.i_feed,
    context,
  };
}

/** Whether two curves are on one axis: the same wires (count, loops, and
 *  lengths to a part in 10⁶) and the same common grid. A kept curve of
 *  another design, or of the same design with a knob moved, is not. */
export function sameAxis(a: CurrentCurve, b: CurrentCurve): boolean {
  if (a.wires.length !== b.wires.length || a.points !== b.points) return false;
  return a.wires.every((w, i) => {
    const v = b.wires[i];
    return (
      w.closed === v.closed &&
      Math.abs(w.length_m - v.length_m) <= 1e-6 * Math.max(1, Math.abs(w.length_m))
    );
  });
}

type Complex = [number, number];

function scale(c: CurrentCurve, mode: Normalize): Complex | null {
  if (mode === "source") return [1, 0];
  if (!c.iFeed) return null;
  const [a, b] = c.iFeed;
  const d = a * a + b * b;
  return d > 0 ? [a / d, -b / d] : null;
}

/** Wire `w`'s samples, scaled: as solved, or over the curve's own current at
 *  port 0's feed (null when it has none). */
export function samples(
  c: CurrentCurve,
  w: number,
  mode: Normalize,
): { s: number[]; re: number[]; im: number[] } | null {
  const k = scale(c, mode);
  const wire = c.wires[w];
  if (!k || !wire) return null;
  const re = wire.currents_re.map((r, i) => r * k[0] - wire.currents_im[i] * k[1]);
  const im = wire.currents_re.map((r, i) => r * k[1] + wire.currents_im[i] * k[0]);
  return { s: wire.sample_arc, re, im };
}

/** |I| at each sample, or 20 log10 |I| with `db`. */
export function amplitude(re: readonly number[], im: readonly number[], db = false): number[] {
  return re.map((r, i) => {
    const m = Math.hypot(r, im[i]);
    return db ? 20 * Math.log10(Math.max(m, 1e-300)) : m;
  });
}

/** A current this small against the curve's largest has no phase. */
const NO_PHASE = 1e-6;

/** The phase in degrees, unwrapped along the samples (module comment);
 *  null where the current has none. */
export function phaseDeg(re: readonly number[], im: readonly number[]): (number | null)[] {
  const mag = re.map((r, i) => Math.hypot(r, im[i]));
  const peak = Math.max(0, ...mag);
  const out: (number | null)[] = re.map(() => null);
  if (!(peak > 0)) return out;
  let prev: number | null = null;
  let best = -1;
  const raw: number[] = [];
  const at: number[] = [];
  re.forEach((r, i) => {
    if (mag[i] <= NO_PHASE * peak) return;
    let ph = Math.atan2(im[i], r);
    if (prev !== null) {
      while (ph - prev > Math.PI) ph -= 2 * Math.PI;
      while (ph - prev < -Math.PI) ph += 2 * Math.PI;
    }
    prev = ph;
    raw.push(ph);
    at.push(i);
    if (best < 0 || mag[i] > mag[at[best]]) best = raw.length - 1;
  });
  const shift = 2 * Math.PI * Math.ceil((raw[best] - Math.PI) / (2 * Math.PI));
  raw.forEach((ph, j) => {
    out[at[j]] = ((ph - shift) * 180) / Math.PI;
  });
  return out;
}

/** Wire `w`'s scaled current on the common grid: s and the complex value
 *  there. */
function onGrid(c: CurrentCurve, w: number, mode: Normalize): { s: number[]; v: Complex[] } | null {
  const got = samples(c, w, mode);
  const wire = c.wires[w];
  if (!got || !wire) return null;
  const n = wire.grid_index.length;
  return {
    s: wire.grid_index.map((_, j) => (n > 1 ? (j / (n - 1)) * wire.length_m : 0)),
    v: wire.grid_index.map((k) => [got.re[k], got.im[k]] as Complex),
  };
}

/** |I - I_ref| / max |I_ref| on wire `w`'s common grid, or null when the two
 *  are not on one axis or either cannot be scaled. */
export function difference(
  c: CurrentCurve,
  ref: CurrentCurve,
  w: number,
  mode: Normalize,
): { s: number[]; d: number[] } | null {
  if (!sameAxis(c, ref)) return null;
  const a = onGrid(c, w, mode);
  const b = onGrid(ref, w, mode);
  if (!a || !b) return null;
  const peak = Math.max(0, ...b.v.map(([r, i]) => Math.hypot(r, i)));
  if (!(peak > 0)) return null;
  return {
    s: a.s,
    d: a.v.map(([r, i], j) => Math.hypot(r - b.v[j][0], i - b.v[j][1]) / peak),
  };
}

function trapezoid(y: readonly number[], x: readonly number[]): number {
  let t = 0;
  for (let i = 1; i < y.length; i++) t += 0.5 * (y[i] + y[i - 1]) * (x[i] - x[i - 1]);
  return t;
}

/** The relative L2 error of `c` against `ref` over every wire, or null. */
export function relL2(c: CurrentCurve, ref: CurrentCurve, mode: Normalize): number | null {
  if (!sameAxis(c, ref)) return null;
  let num = 0;
  let den = 0;
  for (let w = 0; w < c.wires.length; w++) {
    const a = onGrid(c, w, mode);
    const b = onGrid(ref, w, mode);
    if (!a || !b) return null;
    num += trapezoid(
      a.v.map(([r, i], j) => (r - b.v[j][0]) ** 2 + (i - b.v[j][1]) ** 2),
      a.s,
    );
    den += trapezoid(
      b.v.map(([r, i]) => r * r + i * i),
      b.s,
    );
  }
  return den > 0 ? Math.sqrt(num / den) : null;
}

/** The reference among `curves`: the bs2 curve with the most segments, else
 *  the curve with the most; the first of equals. Null for none. */
export function pickReference(curves: readonly CurrentCurve[]): CurrentCurve | null {
  let best: CurrentCurve | null = null;
  for (const c of curves) {
    if (!best) {
      best = c;
      continue;
    }
    const cb = c.basis === "bs2";
    const bb = best.basis === "bs2";
    if ((cb && !bb) || (cb === bb && c.segments > best.segments)) best = c;
  }
  return best;
}
