"""Adaptive refinement along a knob sweep's x, and the density preset (AK#1917).

Two leftovers of the sweep framework's phase-1 list (AK#1757), both OFF unless
asked for: no default sweep, and no pinned value, moves.

ADAPTIVE REFINEMENT

A uniform grid draws a sharp feature (a resonance as a length passes a
half-wave, a tuner part crossing the match) as a kinked polyline. Refinement
solves the uniform grid first, then adds points where the drawn R or X
polyline is visibly wrong, in rounds, until it is right or the budget is out.

The criterion is the one the frequency sweep's refinement already uses (the
workbench's ``lib/refine.ts``, issue #744), so the two speak one language:

- Each curve is judged in DISPLAY space, as the R/X chart autoscales it: x
  mapped to [0, 1] over the sweep (in log x for a log sweep), R and X each to
  [0, 1] over their own auto-fit domain (the chart's ``autoRxDomain``: the
  values' min…max, never a span below `MIN_SPAN_OHM`, plus 8 % headroom each
  side). One polyline per quantity per port: R and X of every feed.
- A vertex's error is its CHORD DEVIATION: its distance from the line through
  its two neighbours, which is exactly the error the polyline would carry
  there at half the resolution. It vanishes as O(h²) on any smooth stretch,
  so a straight line scores zero and adds nothing, and as O(h) across a
  cusp, so "right to within the tolerance" is a reachable stop.
- An interval scores the larger deviation of its two ends, the max across
  every polyline. Intervals at or under `TOLERANCE` (1 % of the plot extent,
  about 3.5 px on the app's 350 px charts: a corner you can see) are left
  alone, and so are intervals already under `MIN_SEGMENT` of the plot, or
  under `MIN_X_FRACTION` of the sweep's x span (a genuine discontinuity keeps
  its corner under any subdivision and would otherwise eat the budget), or,
  on an integer knob, one step wide.
- A round takes the worst intervals' midpoints, at most `ROUND_BUDGET`. Its
  own new points cannot be scored until they are solved, so a split
  interval's halves are re-scored by the smooth estimate (a quarter of the
  deviation, half the length); the next round re-scores on solved data.
- Refinement stops when a round plans nothing, at `DEFAULT_BUDGET` added
  points (or the caller's), at `MAX_POINTS` in all, or when the caller's
  time budget is spent (the hosted sweep clock, 120 s).

Deterministic: ties go to the lowest x, the plan is sorted, and nothing is
random, so the same solves give the same points.

THE DENSITY PRESET

`density_preset` is ×¼, ×½, ×1, ×2 and ×4 of a converged N (the engine's own
served density, ``density.default_nsegs``): a five-rung convergence look
around the mesh the app already trusts. Halves round up, as the workbench's
``Math.round`` does, so the CLI and the app solve one ladder.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import numpy as np

#: The chord deviation, as a fraction of the plot extent, at or under which a
#: drawn stretch counts as right: about 3.5 px on a 350 px chart.
TOLERANCE = 0.01
#: Intervals shorter than this in display units are never split again.
MIN_SEGMENT = 0.004
#: ...nor intervals narrower than this fraction of the sweep's x span.
MIN_X_FRACTION = 1.0 / 1024
#: The chart's auto-fit floor on a domain's span, ohms (``autoRxDomain``).
MIN_SPAN_OHM = 0.02
#: The auto-fit's headroom each side, as a fraction of the span.
HEADROOM = 0.08
#: Points one round may add.
ROUND_BUDGET = 12
#: Points a refinement may add in all, unless the caller says.
DEFAULT_BUDGET = 40
#: The most points a refined sweep may hold (the workbench's MAX_POINTS).
MAX_POINTS = 201
#: The density preset's multiples of the converged N.
DENSITY_PRESET_FACTORS = (0.25, 0.5, 1.0, 2.0, 4.0)


def density_preset(n: int) -> list[int]:
    """×¼…×4 of ``n``: whole densities, at least 1, ascending, repeats dropped
    (a small ``n`` collides its coarse rungs). Halves round up."""
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or n < 1:
        raise ValueError(f"density preset: N is a whole count >= 1, got {n!r}")
    out: list[int] = []
    for f in DENSITY_PRESET_FACTORS:
        r = max(1, math.floor(n * f + 0.5))
        if r not in out:
            out.append(r)
    return out


def _unit(values: np.ndarray) -> np.ndarray:
    """``values`` mapped to [0, 1] over the chart's auto-fit domain."""
    lo = float(np.min(values))
    hi = float(np.max(values))
    if hi - lo < MIN_SPAN_OHM:
        mid = 0.5 * (lo + hi)
        lo, hi = mid - 0.5 * MIN_SPAN_OHM, mid + 0.5 * MIN_SPAN_OHM
    pad = HEADROOM * (hi - lo)
    return (values - (lo - pad)) / ((hi + pad) - (lo - pad))


def _x_unit(xs: np.ndarray, log: bool) -> np.ndarray:
    t = np.log(xs) if log else xs
    span = float(t[-1] - t[0])
    return (t - t[0]) / span if span > 0 else np.zeros_like(t)


def chord_deviations(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Each vertex's distance from the chord through its neighbours (0 at the
    two ends), in the units of ``x`` and ``y``."""
    out = np.zeros(len(x))
    for i in range(1, len(x) - 1):
        cx, cy = x[i + 1] - x[i - 1], y[i + 1] - y[i - 1]
        ax, ay = x[i] - x[i - 1], y[i] - y[i - 1]
        chord = math.hypot(cx, cy)
        out[i] = math.hypot(ax, ay) if chord == 0 else abs(ax * cy - ay * cx) / chord
    return out


def _projections(zs: np.ndarray) -> list[np.ndarray]:
    """Every drawn quantity, normalised: R and X of each port."""
    zs = zs.reshape(len(zs), -1)
    out = []
    for j in range(zs.shape[1]):
        out.append(_unit(zs[:, j].real))
        out.append(_unit(zs[:, j].imag))
    return out


def plan(
    xs: Sequence[float],
    zs,
    *,
    budget: int = ROUND_BUDGET,
    log: bool = False,
    integer: bool = False,
    tolerance: float = TOLERANCE,
) -> list[float]:
    """One round: the new x values to solve, ascending, at most ``budget``.

    ``xs`` are the solved values (any order; duplicates and non-finite
    impedances are left out of the judgement), ``zs`` their impedances, one
    row per point (a column per port). Empty when every stretch is drawn
    right, or nothing left is worth splitting."""
    budget = max(0, int(budget))
    x = np.asarray(xs, dtype=float)
    z = np.asarray(zs, dtype=complex).reshape(len(x), -1)
    keep = np.isfinite(x) & np.all(np.isfinite(z), axis=1)
    x, z = x[keep], z[keep]
    order = np.argsort(x, kind="stable")
    x, z = x[order], z[order]
    if len(x) > 1:
        first = np.concatenate([[True], np.diff(x) > 0])
        x, z = x[first], z[first]
    if budget == 0 or len(x) < 3 or (log and x[0] <= 0):
        return []
    tx = _x_unit(x, log)
    devs = np.zeros(len(x))
    polys = _projections(z)
    for y in polys:
        devs = np.maximum(devs, chord_deviations(tx, y))
    # (a, b) in x, their display length, their x fraction, their score.
    work = []
    for j in range(len(x) - 1):
        length = max(math.hypot(tx[j + 1] - tx[j], y[j + 1] - y[j]) for y in polys)
        work.append(
            [x[j], x[j + 1], length, tx[j + 1] - tx[j], max(devs[j], devs[j + 1])]
        )
    out: list[float] = []
    have = set(x.tolist())
    while len(out) < budget:
        best = -1
        for i, (a, b, length, frac, dev) in enumerate(work):
            if dev <= tolerance or length <= MIN_SEGMENT or frac <= MIN_X_FRACTION:
                continue
            if integer and b - a <= 1:
                continue
            # Strict >: a tie keeps the lowest x (the list is in x order
            # until a split appends), so the plan is deterministic.
            if (
                best < 0
                or dev > work[best][4]
                or (dev == work[best][4] and a < work[best][0])
            ):
                best = i
        if best < 0:
            break
        a, b, length, frac, dev = work[best]
        mid = math.sqrt(a * b) if log else 0.5 * (a + b)
        # Whole values on an integer knob; else 12 significant digits, the
        # workbench ladder's own rounding (1.15, not 1.1500000000000001).
        mid = float(math.floor(mid + 0.5)) if integer else float(f"{mid:.12g}")
        child = (length / 2, frac / 2, dev / 4)
        work[best] = [a, mid, *child]
        work.append([mid, b, *child])
        if mid not in have and a < mid < b:
            have.add(mid)
            out.append(mid)
    return sorted(out)


def refine(
    xs: Sequence[float],
    zs,
    solve: Callable[[list[float]], Sequence],
    *,
    budget: int = DEFAULT_BUDGET,
    max_points: int = MAX_POINTS,
    log: bool = False,
    integer: bool = False,
    spent: Callable[[], bool] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[float]]:
    """A uniform sweep's ``(xs, zs)`` refined: rounds of `plan`, each solved
    by ``solve(new_xs)`` (one impedance row per value, in order), until a
    round plans nothing, ``budget`` points have been added, the sweep holds
    ``max_points``, or ``spent()`` says the time budget is gone.

    Returns ``(xs, zs, added)``: every point sorted by x, and the values
    refinement added, in the order solved."""
    x = [float(v) for v in xs]
    z = [np.atleast_1d(np.asarray(r, dtype=complex)) for r in zs]
    added: list[float] = []
    while True:
        room = min(budget - len(added), max_points - len(x), ROUND_BUDGET)
        if room <= 0 or (spent is not None and spent()):
            break
        new = plan(x, np.array(z), budget=room, log=log, integer=integer)
        if not new:
            break
        rows = solve(new)
        x.extend(new)
        z.extend(np.atleast_1d(np.asarray(r, dtype=complex)) for r in rows)
        added.extend(new)
    order = np.argsort(np.array(x), kind="stable")
    return np.array(x)[order], np.array(z)[order], added
