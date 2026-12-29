// The analysis chart's Currents view (AK#2467): the density ladder read in
// current, one curve per (cell, rung), each cell a solver slot × ground slot
// of the chart. Each rung's I(s) rides its /param_sweep record
// (`current_along`, read off that rung's own solve). The arithmetic is the
// CLI's `current_convergence.compare`, so the chart and `antennaknobs analyze
// --analysis "current convergence"` read the same numbers: the reference is
// the FINEST rung of the first bs2 cell (else the first cell), a cell is
// refused whole when any of its rungs is, and the order of convergence is
// the log-log slope of the rel L2 against the segments achieved, over the
// rungs whose error is positive (`order`).

import { curveOf, type CurrentAlongPayload, type CurrentCurve, type Normalize, relL2 } from "./currentAlong";
import { type MeshStep, meshStepText } from "./paramSweep";

/** One rung of a cell: the swept density value, what its solve read, and
 *  its mesh steps (AK#2472: the wires whose solved count changed model
 *  since the rung before; null or absent when the server read none). */
export type LadderRung = { value: number; payload: CurrentAlongPayload; meshStep?: MeshStep[] | null };

/** One cell of the chart (a solver slot × ground slot): its legend caption,
 *  its colour index (`palette.cellColor`; null for a cell that is refused
 *  before it solves), the chart's refusal of it, and its rungs so far. */
export type LadderCell = {
  key: string;
  label: string;
  colorIndex: number | null;
  refused: string | null;
  rungs: LadderRung[];
  stale?: boolean;
};

/** What the chart hands the Currents view. */
export type CurrentLadder = { cells: LadderCell[]; running: boolean };

/** A drawn rung: its curve (keyed `cell#rung`), its cell and its place on
 *  the cell's ladder. */
export type LadderCurve = { curve: CurrentCurve; cell: LadderCell; rung: number; of: number };

/** Why a cell has no curves: the chart's refusal, else its first refused
 *  rung in the server's words (an engine with no momwire basis), as the CLI
 *  refuses the whole cell. Null for a cell that reads. */
export function cellRefusal(cell: LadderCell): string | null {
  if (cell.refused) return cell.refused;
  for (const r of cell.rungs) if ("refused" in r.payload) return r.payload.refused;
  return null;
}

/** Every rung's curve of every cell that reads, in cell then rung order. */
export function ladderCurves(cells: readonly LadderCell[]): LadderCurve[] {
  const out: LadderCurve[] = [];
  for (const cell of cells) {
    if (cellRefusal(cell)) continue;
    cell.rungs.forEach((r, k) => {
      const curve = curveOf(r.payload, `${cell.key}#${k}`, cell.label);
      if (curve) out.push({ curve, cell, rung: k, of: cell.rungs.length });
    });
  }
  return out;
}

/** The reference: the finest rung of the cell `prefer` names when it reads
 *  (the chart's reference picker, the CLI's `Currents(reference=...)`),
 *  else of the first bs2 cell that reads, else of the first cell that reads
 *  (`current_convergence.pick_reference`). */
export function ladderReference(curves: readonly LadderCurve[], prefer: string | null = null): LadderCurve | null {
  const cells: LadderCell[] = [];
  for (const c of curves) if (!cells.includes(c.cell)) cells.push(c.cell);
  const finest = (cell: LadderCell) => {
    const mine = curves.filter((c) => c.cell === cell);
    return mine[mine.length - 1] ?? null;
  };
  const named = prefer === null ? undefined : cells.find((cell) => cell.key === prefer);
  const bs2 = cells.find((cell) => finest(cell)?.curve.basis === "bs2");
  const pick = named ?? bs2 ?? cells[0];
  return pick ? finest(pick) : null;
}

/** A cell's rel L2 against the reference at each rung: N achieved (the
 *  solve's segments) and the error; null where the two are not on one axis
 *  or cannot be scaled. */
export function cellErrors(
  curves: readonly LadderCurve[],
  cell: LadderCell,
  ref: LadderCurve,
  mode: Normalize,
): { n: number; e: number | null }[] {
  return curves
    .filter((c) => c.cell === cell)
    .map((c) => ({ n: c.curve.segments, e: c === ref ? 0 : relL2(c.curve, ref.curve, mode) }));
}

/** The order of convergence: the least-squares slope of log(rel L2) against
 *  log(N) over the points whose error is positive and finite and N > 0;
 *  null with fewer than two such points or a single N
 *  (`current_convergence.order`). */
export function order(points: readonly { n: number; e: number | null }[]): number | null {
  const pts = points.filter(
    (p): p is { n: number; e: number } => p.e !== null && p.e > 0 && Number.isFinite(p.e) && p.n > 0,
  );
  if (pts.length < 2 || new Set(pts.map((p) => p.n)).size < 2) return null;
  const x = pts.map((p) => Math.log(p.n));
  const y = pts.map((p) => Math.log(p.e));
  const mx = x.reduce((a, b) => a + b, 0) / x.length;
  const my = y.reduce((a, b) => a + b, 0) / y.length;
  let sxy = 0;
  let sxx = 0;
  x.forEach((xi, i) => {
    sxy += (xi - mx) * (y[i] - my);
    sxx += (xi - mx) ** 2;
  });
  return sxx > 0 ? sxy / sxx : null;
}

/** A cell's mesh steps on the summary's axis (AK#2472): each drawn rung
 *  where a wire's solved count changed model, at its N achieved, with the
 *  steps as the CLI prints them (`wire 4: 1→3`). */
export function cellSteps(curves: readonly LadderCurve[], cell: LadderCell): { n: number; text: string }[] {
  return curves
    .filter((c) => c.cell === cell)
    .flatMap((c) => {
      const text = meshStepText(cell.rungs[c.rung]?.meshStep);
      return text ? [{ n: c.curve.segments, text }] : [];
    });
}

/** A cell's name in the legend: its caption, else (a chart of one cell,
 *  which names none) its basis. */
export function cellName(cell: LadderCell, curves: readonly LadderCurve[]): string {
  return cell.label || curves.find((c) => c.cell === cell)?.curve.basis || "this slot";
}

/** A rung's colour strength on its cell's ladder: the coarsest faint, the
 *  finest full, as the CLI's chart shades them (0.35 → 1). */
export function rungAlpha(rung: number, of: number): number {
  return 0.35 + (0.65 * (rung + 1)) / Math.max(1, of);
}
