"""Current convergence (AK#2467): I(s) along each design wire, per mesh and
basis.

Mesh convergence of the feed impedance (`an.convergence()`) can settle while
the current along the wires is still wrong: a feed-gap capacitance, the
fat-wire bend correction (momwire#2494), the closed-loop node split
(momwire#2506). This module puts every rung of a density ladder, and every
basis of an engine cross, on ONE axis per wire and compares the currents
there.

THE AXIS. A DESIGN WIRE is a chain of the design's own wire tuples
(``build_wires()``, before any engine coerces, splits or walks them),
continued through a node when

- exactly two tuples meet there (a bend, an arc's chord joint, a loop's
  corner: the chain closes on itself for a loop), or
- more meet, and exactly one other tuple continues straight on (a T's bar
  runs through its stem's junction; an X is two wires).

s is arc length from the chain's start, the start being chosen so the
chain's lowest-numbered tuple runs p0 to p1; on a loop the start is that
tuple's p0. The positive current direction is the direction of increasing
s. Nothing here depends on the mesh, so every rung and every basis shares the
axis, which is the point: the solver's own wires (the translator's
polylines) are split at feeds for parity, at the ground plane, at a loop's
cut and at junctions, and merged across bends, all differently per rung, so s
on a polyline is not comparable across rungs.

THE MAPPING. Each solved polyline edge lies along one tuple of the design,
so it lies on exactly one segment of one design wire; it is found
geometrically (both edge ends on the segment, to the translator's node
tolerance `EPS`), which makes the mapping indifferent to how the engine
split or merged anything. An edge on no design wire is refused by name, not
guessed. Each edge is one PIECE: an interval [u0, u1] of the design wire's
fraction u = s / L, the polyline it is on, and the polyline arc lengths at
its two ends (decreasing when the walk runs against the design wire, which
flips the current's sign).

THE SAMPLES. On each piece, the common grid (``points`` uniform in u, both
ends included) plus the rung's own mesh knots and the piece's ends, so a
kink at a junction, bend or feed is drawn where it is rather than smoothed
across the grid's step. Where two pieces meet the wire carries a sample from
each side; the second is dropped when it repeats the first, so a jump (the
current a junction takes off the wire) survives and a mere split does not.
The pulse basis is drawn as its TRUE staircase, one constant per segment
read off its coefficients, with a sample on each side of every knot:
momwire's ``currents_at_knots`` reads a pulse as a linear interpolation of
knot means, which is a reading of the staircase and not the solution.

COMPARISON. The relative L2 error of a curve against the reference
(the finest rung of the reference cell, bs2's by default) is

    sqrt( sum_w ∫ |I - I_ref|² ds / sum_w ∫ |I_ref|² ds )

on the common grid (trapezoid in s), per wire and over all of them; the
reference rung itself is exactly 0. ``normalize="feed"`` divides each curve
by its own current at port 0's feed first, which compares SHAPE alone; the
default is the current as solved at the design's source. The reference is a
chart of convergence, not of truth.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from .network import as_wire

#: The translator's node tolerance (``geometry.flat_wires_to_polylines``):
#: two ends closer than this are one node, and a point this close to a
#: segment lies on it.
EPS = 1e-6

#: |sin| of the angle between two tuples under which one continues the other
#: straight through a junction.
COLLINEAR = 1e-6

#: The common grid's points per design wire.
DEFAULT_POINTS = 256

#: How a curve is scaled: as solved at the source, or divided by its own
#: current at port 0's feed.
NORMALIZATIONS = ("source", "feed")

#: Two samples at one u are one sample when their currents agree to this
#: fraction of the wire's largest current.
_SAME_CURRENT = 1e-9


class CurrentsRefused(ValueError):
    """A cell or rung whose currents cannot be put on the design's axis; the
    message says why, by name."""


# ── design wires ─────────────────────────────────────────────────────────


@dataclass(eq=False)
class DesignWire:
    """One chain of the design's tuples (module docstring). ``tuples`` are
    0-based tuple indices in chain order and ``points`` the chain's vertices
    (``closed``: the last equals the first). ``junctions`` are the fractions
    u where another design wire meets this one."""

    number: int
    name: str
    tuples: tuple[int, ...]
    points: np.ndarray
    closed: bool
    junctions: tuple[float, ...] = ()

    @property
    def cumulative(self) -> np.ndarray:
        return np.concatenate(
            [[0.0], np.cumsum(np.linalg.norm(np.diff(self.points, axis=0), axis=1))]
        )

    @property
    def length(self) -> float:
        return float(self.cumulative[-1])


def _node_key(p) -> tuple[int, int, int]:
    return tuple(round(float(c) / EPS) for c in p)


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def design_wires(tups, tags: Sequence | None = None) -> list[DesignWire]:
    """The design wires of ``tups`` (a builder's ``build_wires()``), in the
    order of their lowest tuple. ``tags`` (an opened deck's GW tags, one per
    tuple) name an unnamed chain."""
    wires = [as_wire(t) for t in tups]
    if not wires:
        raise CurrentsRefused("the design has no wires")
    p0 = [np.asarray(w.p0, dtype=float) for w in wires]
    p1 = [np.asarray(w.p1, dtype=float) for w in wires]
    ends = [(_node_key(a), _node_key(b)) for a, b in zip(p0, p1, strict=True)]
    at: dict[tuple, list[tuple[int, int]]] = {}
    for i, (a, b) in enumerate(ends):
        at.setdefault(a, []).append((i, 0))
        at.setdefault(b, []).append((i, 1))
    dirs = [_unit(b - a) for a, b in zip(p0, p1, strict=True)]

    def leaving(i: int, end: int) -> np.ndarray:
        """Tuple ``i``'s direction leaving its end ``end`` (0: p0, 1: p1)."""
        return dirs[i] if end == 0 else -dirs[i]

    def onward(i: int, end: int) -> tuple[int, int] | None:
        """The tuple that continues tuple ``i`` through its end ``end``, and
        the end it enters by, or None where the chain stops."""
        here = [m for m in at[ends[i][end]] if m != (i, end)]
        if len(here) == 1:
            return here[0]
        if len(here) < 2:
            return None
        # Arriving along -leaving(i, end); straight on leaves the same way.
        ahead = -leaving(i, end)
        straight = [
            (j, e)
            for j, e in here
            if float(np.linalg.norm(np.cross(ahead, leaving(j, e)))) < COLLINEAR
            and float(np.dot(ahead, leaving(j, e))) > 0
        ]
        return straight[0] if len(straight) == 1 else None

    seen: set[int] = set()
    out: list[DesignWire] = []
    for seed in range(len(wires)):
        if seed in seen:
            continue
        # Forward from the seed's p1, then backward from its p0; a walk that
        # comes back to the seed is a loop.
        chain = [(seed, 1)]  # (tuple, the end it is LEFT by: 1 = run p0->p1)
        closed = False
        i, end = seed, 1
        while (nxt := onward(i, end)) is not None:
            j, entered = nxt
            if j == seed:
                closed = True
                break
            if j in seen or any(j == c for c, _ in chain):
                break
            chain.append((j, 1 - entered))
            i, end = j, 1 - entered
        if not closed:
            i, end = seed, 0
            while (nxt := onward(i, end)) is not None:
                j, entered = nxt
                if j in seen or any(j == c for c, _ in chain):
                    break
                chain.insert(0, (j, entered))
                i, end = j, 1 - entered
        seen.update(c for c, _ in chain)
        points = [p0[chain[0][0]] if chain[0][1] == 1 else p1[chain[0][0]]]
        for t, left_by in chain:
            points.append(p1[t] if left_by == 1 else p0[t])
        out.append(
            DesignWire(
                number=len(out) + 1,
                name=_wire_name([c for c, _ in chain], wires, tags),
                tuples=tuple(c for c, _ in chain),
                points=np.asarray(points, dtype=float),
                closed=closed,
            )
        )
    for w in out:
        w.junctions = _junctions(w, at)
    return out


def _junctions(w: DesignWire, at: Mapping) -> tuple[float, ...]:
    """The fractions u of ``w``'s nodes where a tuple of another chain ends."""
    mine = set(w.tuples)
    cum = w.cumulative
    out = []
    for k, p in enumerate(w.points):
        if w.closed and k == len(w.points) - 1:
            continue
        if any(t not in mine for t, _ in at[_node_key(p)]):
            out.append(float(cum[k] / cum[-1]) if cum[-1] > 0 else 0.0)
    return tuple(out)


def _wire_name(chain: list[int], wires, tags) -> str:
    from .fill_report import _wire_numbers

    names = list(dict.fromkeys(str(wires[t].name) for t in chain if wires[t].name))
    if names:
        return "+".join(names)
    if tags is not None:
        held = list(dict.fromkeys(str(tags[t]) for t in chain if tags[t] is not None))
        if held:
            return ("tag " if len(held) == 1 else "tags ") + "+".join(held)
    return _wire_numbers([t + 1 for t in chain])


def same_wires(a: Sequence[DesignWire], b: Sequence[DesignWire]) -> str | None:
    """Why the design wires ``b`` are not the wires ``a`` (another rung's),
    or None when every wire has the same ends and closure. Lengths may
    differ: a curve refined with the mesh (a helix whose chords follow the
    density) is the same wire, read at the same fraction u."""
    if len(a) != len(b):
        return f"the design has {len(b)} wires here and {len(a)} at the reference"
    for wa, wb in zip(a, b, strict=True):
        if wa.closed != wb.closed or not (
            np.allclose(wa.points[0], wb.points[0], atol=10 * EPS)
            and np.allclose(wa.points[-1], wb.points[-1], atol=10 * EPS)
        ):
            return f"wire {wa.number} ({wa.name}) moves with the mesh"
    return None


# ── pieces: the solved polylines on the design wires ─────────────────────


@dataclass(frozen=True, eq=False)
class Piece:
    """One solved polyline edge on its design wire (module docstring)."""

    wire: int
    u0: float
    u1: float
    polyline: int
    s0: float
    s1: float
    knots: np.ndarray

    @property
    def sign(self) -> float:
        """+1 where the polyline runs with the design wire, -1 against."""
        return 1.0 if self.s1 >= self.s0 else -1.0

    def arc(self, u) -> np.ndarray:
        """Polyline arc length at the design fraction(s) ``u``."""
        if self.u1 == self.u0:
            return np.full(np.shape(u), self.s0)
        return self.s0 + (np.asarray(u) - self.u0) / (self.u1 - self.u0) * (
            self.s1 - self.s0
        )


def pieces(wires: Sequence[DesignWire], polylines, edge_segments) -> list[Piece]:
    """Every solved polyline edge as a `Piece` of its design wire."""
    seg_a, seg_b, seg_wire, seg_c0 = [], [], [], []
    for wi, w in enumerate(wires):
        cum = w.cumulative
        for j in range(len(w.points) - 1):
            seg_a.append(w.points[j])
            seg_b.append(w.points[j + 1])
            seg_wire.append(wi)
            seg_c0.append(cum[j])
    A = np.asarray(seg_a)
    D = np.asarray(seg_b) - A
    seg_len = np.linalg.norm(D, axis=1)
    lengths = np.array([w.length for w in wires])

    def on_segments(p):
        t = np.einsum("ij,ij->i", p - A, D) / (seg_len**2)
        off = np.linalg.norm(p - (A + t[:, None] * D), axis=1)
        tol = EPS / seg_len
        return t, (off < EPS) & (t > -tol) & (t < 1 + tol)

    out = []
    for k, poly in enumerate(polylines):
        poly = np.asarray(poly, dtype=float)
        arc = np.concatenate(
            [[0.0], np.cumsum(np.linalg.norm(np.diff(poly, axis=0), axis=1))]
        )
        for e in range(len(poly) - 1):
            ta, ok_a = on_segments(poly[e])
            tb, ok_b = on_segments(poly[e + 1])
            hit = np.flatnonzero(ok_a & ok_b)
            if hit.size == 0:
                raise CurrentsRefused(
                    f"solved wire {k + 1}, edge {e + 1} lies on no wire of the "
                    "design; its current has no place on the design's axis"
                )
            j = int(hit[0])
            wi = seg_wire[j]
            ua = (seg_c0[j] + ta[j] * seg_len[j]) / lengths[wi]
            ub = (seg_c0[j] + tb[j] * seg_len[j]) / lengths[wi]
            n = int(edge_segments[k][e])
            knots = np.linspace(ua, ub, n + 1)
            if ua <= ub:
                out.append(Piece(wi, ua, ub, k, arc[e], arc[e + 1], knots))
            else:
                out.append(Piece(wi, ub, ua, k, arc[e + 1], arc[e], knots[::-1]))
    return out


# ── one rung's currents ──────────────────────────────────────────────────


@dataclass(frozen=True, eq=False)
class SolvedCurrents:
    """What an engine hands over after its solve (`MomwireEngine.
    solved_currents`): the design's own tuples it was built from, its
    polylines and their edge counts, its feeds as
    ``(port name or None, polyline, arc length)`` in port order, the basis
    by its roster name, ``evaluate(s_arrays)`` (``currents_at_knots`` with
    one arc-length array per polyline), and for the pulse basis each
    polyline's per-segment currents (else None)."""

    tups: Sequence
    polylines: Sequence
    edge_segments: Sequence
    feeds: Sequence[tuple[str | None, int, float]]
    basis: str
    evaluate: Callable[[list[np.ndarray]], list[np.ndarray]]
    segment_currents: Sequence[np.ndarray] | None = None


@dataclass(eq=False)
class WireCurve:
    """One design wire's current at one rung: ``u`` and ``current`` every
    sample (grid, knots, piece ends; a jump twice at one u), ``grid`` the
    current on the common grid alone (right-continuous at a jump), and
    ``on_grid`` the index of the sample each grid point reads."""

    u: np.ndarray
    current: np.ndarray
    grid: np.ndarray
    on_grid: np.ndarray


@dataclass(frozen=True)
class Port:
    """A port on the design's axis: its name (None for an unnamed feed), its
    design wire (0-based) and its fraction u."""

    name: str | None
    wire: int
    u: float


@dataclass(eq=False)
class RungCurrents:
    """One rung of one cell: the rung, the segments it achieved, the basis,
    whether its curves are a staircase, the design wires it solved, a
    `WireCurve` per wire, and its ports (port 0 first) with port 0's current
    (None when it has no gap feed)."""

    rung: int
    n_achieved: int
    basis: str
    staircase: bool
    wires: list[DesignWire]
    curves: list[WireCurve]
    ports: list[Port]
    i_feed: complex | None


def grid(points: int) -> np.ndarray:
    """The common grid: ``points`` fractions, both ends included."""
    if not isinstance(points, int) or points < 2:
        raise ValueError(f"the common grid has 2 or more points, got {points!r}")
    return np.linspace(0.0, 1.0, points)


def capture(
    solved: SolvedCurrents,
    *,
    rung: int,
    n_achieved: int,
    points: int = DEFAULT_POINTS,
    tags: Sequence | None = None,
) -> RungCurrents:
    """One rung's currents on the design's axis (``solved.tups``, the
    design's ``build_wires()`` at that rung)."""
    wires = design_wires(solved.tups, tags)
    ps = pieces(wires, solved.polylines, solved.edge_segments)
    g = grid(points)
    staircase = solved.segment_currents is not None
    knot_arcs = [
        _knot_arcs(p, n)
        for p, n in zip(solved.polylines, solved.edge_segments, strict=True)
    ]

    ports = [_port(name, pl, arc, ps) for name, pl, arc in solved.feeds]
    # Entries per piece: u, grid index or -1, and (pulse) the segment. The
    # ports are samples too, so port 0's current is read where it is.
    per_piece = []
    for pc in ps:
        lo, hi = pc.u0 - 1e-12, pc.u1 + 1e-12
        on = np.flatnonzero((g >= lo) & (g <= hi))
        at_ports = [
            p.u
            for p in ports
            if p is not None and p.wire == pc.wire and lo <= p.u <= hi
        ]
        us = np.concatenate([g[on], pc.knots, at_ports])
        gid = np.concatenate([on, np.full(pc.knots.size + len(at_ports), -1)])
        order = np.lexsort((gid, us))
        us, gid = np.clip(us[order], pc.u0, pc.u1), gid[order]
        if not staircase:
            per_piece.append((pc, us, gid, None))
            continue
        # One run of entries per segment, a knot in both of its segments.
        seg_u, seg_g, seg_i = [], [], []
        for i in range(pc.knots.size - 1):
            a, b = pc.knots[i], pc.knots[i + 1]
            inside = (us >= a - 1e-12) & (us <= b + 1e-12)
            s_mid = float(pc.arc(0.5 * (a + b)))
            k_seg = int(np.searchsorted(knot_arcs[pc.polyline], s_mid) - 1)
            seg_u.append(us[inside])
            seg_g.append(gid[inside])
            seg_i.append(np.full(int(inside.sum()), k_seg))
        per_piece.append(
            (pc, np.concatenate(seg_u), np.concatenate(seg_g), np.concatenate(seg_i))
        )

    values = _evaluate(solved, per_piece, knot_arcs)
    curves = []
    for wi in range(len(wires)):
        mine = [
            (pp, v) for pp, v in zip(per_piece, values, strict=True) if pp[0].wire == wi
        ]
        mine.sort(key=lambda item: (item[0][0].u0, item[0][0].u1))
        if not mine:
            raise CurrentsRefused(
                f"wire {wires[wi].number} ({wires[wi].name}) was not solved"
            )
        u = np.concatenate([pp[1] for pp, _ in mine])
        gid = np.concatenate([pp[2] for pp, _ in mine])
        cur = np.concatenate([v for _, v in mine])
        u, gid, cur = _drop_repeats(u, gid, cur)
        at = np.full(g.size, -1)
        for k in np.flatnonzero(gid >= 0):
            at[gid[k]] = k  # the last write wins: right-continuous
        if (at < 0).any():
            raise CurrentsRefused(
                f"wire {wires[wi].number} ({wires[wi].name}): the solved wires "
                "leave a gap in it"
            )
        curves.append(WireCurve(u=u, current=cur, grid=cur[at], on_grid=at))

    i_feed = None
    if ports and ports[0] is not None:
        i_feed = _current_at(curves[ports[0].wire], ports[0].u)
    return RungCurrents(
        rung=int(rung),
        n_achieved=int(n_achieved),
        basis=solved.basis,
        staircase=staircase,
        wires=wires,
        curves=curves,
        ports=[p for p in ports if p is not None],
        i_feed=i_feed,
    )


def read_rung(
    eng, builder, *, rung: int, n_achieved: int, points: int = DEFAULT_POINTS
) -> RungCurrents | str:
    """One rung's currents off engine ``eng``'s own solve (its
    ``solved_currents``), or why they cannot be read: an engine with no
    momwire basis to evaluate, or a geometry the axis refuses."""
    solved = getattr(eng, "solved_currents", None)
    if solved is None:
        return (
            f"{type(eng).__name__}: I(s) is read off a momwire basis at any arc "
            "length (currents_at_knots), and this engine has none"
        )
    try:
        got = solved()
        deck = getattr(builder, "file_deck_parsed", None)
        deck_wires = getattr(deck, "wires", None)
        tags = (
            [w.tag for w in deck_wires]
            if deck_wires is not None and len(deck_wires) == len(got.tups)
            else None
        )
        return capture(
            got,
            rung=rung,
            n_achieved=n_achieved,
            points=points,
            tags=tags,
        )
    except (ValueError, NotImplementedError) as e:
        return str(e)


def _knot_arcs(polyline, edge_segments) -> np.ndarray:
    """A polyline's mesh-knot arc lengths, as the engine meshes it
    (`engines.momwire._polyline_knots`)."""
    from .engines.momwire import _polyline_knots

    knots = _polyline_knots(np.asarray(polyline, dtype=float), list(edge_segments))
    return np.concatenate(
        [[0.0], np.cumsum(np.linalg.norm(np.diff(knots, axis=0), axis=1))]
    )


def _evaluate(solved: SolvedCurrents, per_piece, knot_arcs) -> list[np.ndarray]:
    """Each piece's entries' currents, in the design wire's direction: one
    ``currents_at_knots`` call for every polyline at once, or the pulse
    staircase off its segment currents."""
    out = []
    if solved.segment_currents is not None:
        for pc, _us, _gid, seg in per_piece:
            vals = np.asarray(solved.segment_currents[pc.polyline])[seg]
            out.append(pc.sign * vals)
        return out
    n = len(solved.polylines)
    s_arrays: list[list[np.ndarray]] = [[] for _ in range(n)]
    for pc, us, _gid, _seg in per_piece:
        s_arrays[pc.polyline].append(pc.arc(us))
    flat = [np.concatenate(a) if a else np.zeros(0) for a in s_arrays]
    got = solved.evaluate(flat)
    cursor = [0] * n
    for pc, us, _gid, _seg in per_piece:
        k = pc.polyline
        vals = np.asarray(got[k])[cursor[k] : cursor[k] + us.size]
        cursor[k] += us.size
        out.append(pc.sign * vals)
    return out


def _drop_repeats(u, gid, cur):
    """Samples at one u that repeat the one before (a split, not a jump) are
    one sample; a grid index rides with the sample that is kept, the LAST
    one at that u."""
    if u.size == 0:
        return u, gid, cur
    scale = max(float(np.max(np.abs(cur))), 1e-300)
    keep = np.ones(u.size, dtype=bool)
    gid = gid.copy()
    for k in range(1, u.size):
        if abs(u[k] - u[k - 1]) < 1e-12 and abs(cur[k] - cur[k - 1]) <= (
            _SAME_CURRENT * scale
        ):
            j = k - 1
            while not keep[j]:
                j -= 1
            keep[k] = False
            if gid[k] >= 0:
                gid[j] = gid[k]
    return u[keep], gid[keep], cur[keep]


def _port(name, polyline, arc, ps) -> Port | None:
    for pc in ps:
        if pc.polyline != polyline:
            continue
        lo, hi = sorted((pc.s0, pc.s1))
        if lo - EPS <= arc <= hi + EPS:
            if pc.s1 == pc.s0:
                return Port(name, pc.wire, pc.u0)
            u = pc.u0 + (arc - pc.s0) / (pc.s1 - pc.s0) * (pc.u1 - pc.u0)
            return Port(name, pc.wire, float(u))
    return None


def _current_at(curve: WireCurve, u: float) -> complex:
    """The curve's current at ``u``: the sample there (on a step, the mean of
    its two sides: a gap feed sits mid-segment on a pulse, so it is the
    segment's own value), else interpolated."""
    hit = np.flatnonzero(np.abs(curve.u - u) < 1e-9)
    if hit.size:
        return complex(np.mean(curve.current[hit]))
    return complex(
        np.interp(u, curve.u, curve.current.real)
        + 1j * np.interp(u, curve.u, curve.current.imag)
    )


# ── comparison ───────────────────────────────────────────────────────────


@dataclass(eq=False)
class CellCurrents:
    """One cell's ladder: its label and a `RungCurrents` per rung that was
    read, in rung order."""

    label: str
    rungs: list[RungCurrents]

    @property
    def basis(self) -> str:
        return self.rungs[0].basis if self.rungs else ""


@dataclass(eq=False)
class Comparison:
    """Every cell against the reference: ``reference`` the cell label and
    ``ref_rung`` its rung; ``errors[label]`` one row per rung, ``(rung,
    N achieved, rel L2 over all wires, [rel L2 per wire], [max |ΔI| /
    max |I_ref| per wire])``; ``slopes[label]`` the fitted order of the rel
    L2 against N achieved (log-log), or None; ``curves[label][k]`` each
    rung's curves as compared (normalized); ``lengths`` the reference's wire
    lengths, which is what s is measured in."""

    reference: str
    ref_rung: int
    ref_n_achieved: int
    normalize: str
    wires: list[DesignWire]
    lengths: np.ndarray
    errors: dict[str, list[tuple]] = field(default_factory=dict)
    slopes: dict[str, float | None] = field(default_factory=dict)
    curves: dict[str, list[list[WireCurve]]] = field(default_factory=dict)
    refused: dict[str, str] = field(default_factory=dict)


def pick_reference(cells: Sequence[CellCurrents], reference: str | None) -> str:
    """The reference cell's label: the one named (a label or a basis), else
    the first bs2 cell, else the first cell."""
    live = [c for c in cells if c.rungs]
    if not live:
        raise CurrentsRefused("no cell read its currents")
    if reference is not None:
        for c in live:
            if c.label == reference:
                return c.label
        for c in live:
            if c.basis == reference:
                return c.label
        names = ", ".join(repr(c.label) for c in live)
        raise CurrentsRefused(
            f"the reference {reference!r} names no cell that read its currents "
            f"(the cells are {names})"
        )
    for c in live:
        if c.basis == "bs2":
            return c.label
    return live[0].label


def normalized(r: RungCurrents, normalize: str) -> list[WireCurve]:
    """``r``'s curves as compared: as solved, or over its port-0 current."""
    if normalize not in NORMALIZATIONS:
        raise ValueError(
            f"normalize is one of {', '.join(NORMALIZATIONS)}, got {normalize!r}"
        )
    if normalize == "source":
        return r.curves
    if r.i_feed is None or r.i_feed == 0:
        raise CurrentsRefused(
            "normalize='feed' divides by the current at port 0's gap feed, and "
            "this solve has none (an end or vertex port only, or no current there)"
        )
    return [
        WireCurve(
            u=c.u,
            current=c.current / r.i_feed,
            grid=c.grid / r.i_feed,
            on_grid=c.on_grid,
        )
        for c in r.curves
    ]


def _trapezoid(y: np.ndarray, x: np.ndarray) -> float:
    return float(np.sum(0.5 * (y[1:] + y[:-1]) * np.diff(x)))


def compare(
    cells: Sequence[CellCurrents],
    *,
    reference: str | None = None,
    normalize: str = "source",
) -> Comparison:
    """Every cell's every rung against the finest rung of the reference
    cell (`pick_reference`). A cell whose wires are not the reference's, or
    that cannot be normalized, is refused by name in ``refused``."""
    label = pick_reference(cells, reference)
    ref_cell = next(c for c in cells if c.label == label)
    ref = ref_cell.rungs[-1]
    ref_curves = normalized(ref, normalize)
    lengths = np.array([w.length for w in ref.wires])
    g = np.linspace(0.0, 1.0, ref_curves[0].grid.size)
    ref_norm2 = [
        _trapezoid(np.abs(c.grid) ** 2, g * L)
        for c, L in zip(ref_curves, lengths, strict=True)
    ]
    ref_max = [float(np.max(np.abs(c.grid))) for c in ref_curves]
    out = Comparison(
        reference=label,
        ref_rung=ref.rung,
        ref_n_achieved=ref.n_achieved,
        normalize=normalize,
        wires=ref.wires,
        lengths=lengths,
    )
    for cell in cells:
        if not cell.rungs:
            continue
        try:
            rows, shown = [], []
            for r in cell.rungs:
                why = same_wires(ref.wires, r.wires)
                if why is not None:
                    raise CurrentsRefused(f"at rung {r.rung}, {why}")
                cur = normalized(r, normalize)
                if cur[0].grid.size != g.size:
                    raise CurrentsRefused("its common grid is not the reference's")
                d2 = [
                    _trapezoid(np.abs(c.grid - rc.grid) ** 2, g * L)
                    for c, rc, L in zip(cur, ref_curves, lengths, strict=True)
                ]
                per_wire = [
                    math.sqrt(d / n) if n > 0 else math.nan
                    for d, n in zip(d2, ref_norm2, strict=True)
                ]
                total = sum(ref_norm2)
                all_wires = math.sqrt(sum(d2) / total) if total > 0 else math.nan
                peak = [
                    float(np.max(np.abs(c.grid - rc.grid))) / m if m > 0 else math.nan
                    for c, rc, m in zip(cur, ref_curves, ref_max, strict=True)
                ]
                rows.append((r.rung, r.n_achieved, all_wires, per_wire, peak))
                shown.append(cur)
        except CurrentsRefused as e:
            out.refused[cell.label] = str(e)
            continue
        out.errors[cell.label] = rows
        out.curves[cell.label] = shown
        out.slopes[cell.label] = order(rows)
    return out


def order(rows: Sequence[tuple]) -> float | None:
    """The slope of log(rel L2) against log(N achieved) over the rungs whose
    error is positive and finite (the reference rung's 0 is not a point), or
    None with fewer than two such rungs or a single N."""
    pts = [(n, e) for _r, n, e, *_ in rows if e > 0 and math.isfinite(e) and n > 0]
    if len(pts) < 2 or len({n for n, _ in pts}) < 2:
        return None
    x = np.log([n for n, _ in pts])
    y = np.log([e for _, e in pts])
    return float(np.polyfit(x, y, 1)[0])


# ── text and CSV ─────────────────────────────────────────────────────────


#: A current this small against the curve's largest has no phase: a free
#: end's zero, where the angle is whatever the rounding left.
_NO_PHASE = 1e-6


def phase_deg(current: np.ndarray) -> np.ndarray:
    """The phase in degrees, unwrapped along the samples, on the branch that
    puts the largest current's phase in (-180, 180]; NaN where the current
    is too small to have one (`_NO_PHASE`)."""
    current = np.asarray(current, dtype=complex)
    out = np.full(current.shape, np.nan)
    mag = np.abs(current)
    if mag.size == 0 or not np.max(mag) > 0:
        return out
    live = mag > _NO_PHASE * np.max(mag)
    ph = np.unwrap(np.angle(current[live]))
    at_peak = ph[int(np.argmax(mag[live]))]
    ph -= 2 * np.pi * np.ceil((at_peak - np.pi) / (2 * np.pi))
    out[live] = np.degrees(ph)
    return out


def _fmt_s(values) -> str:
    return ", ".join(f"{v:.4g}" for v in values)


def wire_lines(cmp: Comparison, ports: Sequence[Port]) -> list[str]:
    """The wire legend: each design wire's number, name, length, and where
    its junctions and ports sit, in metres of s."""
    lines = ["wires (s in metres from each wire's start; + current runs with s):"]
    for wi, w in enumerate(cmp.wires):
        L = float(cmp.lengths[wi])
        bits = [f"L = {L:.4g} m"]
        if w.closed:
            bits.append("a loop")
        for k, p in enumerate(ports):
            if p.wire == wi:
                what = "feed (port 0)" if k == 0 else f"port {p.name or k}"
                bits.append(f"{what} at s = {p.u * L:.4g}")
        if w.junctions:
            bits.append(f"junctions at s = {_fmt_s(u * L for u in w.junctions)}")
        lines.append(f"  {w.number} {w.name}: " + "; ".join(bits))
    return lines


def table_lines(
    cmp: Comparison,
    cells: Sequence[CellCurrents],
    steps: Mapping[str, Sequence] | None = None,
) -> list[str]:
    """The error table: per cell, one row per rung, the rel L2 over every
    wire and per wire, and the fitted order. ``steps`` (AK#2472): each
    cell's `mesh_steps.ladder_steps`, one per rung; a rung where a wire's
    solved count changes model names it in a last ``mesh step`` column."""
    from .mesh_steps import NOTE, steps_text

    by_label = {c.label: c for c in cells}
    ref = by_label[cmp.reference]
    lines = [
        f"reference: {cmp.reference} ({ref.basis}) at its finest rung, N "
        f"{cmp.ref_rung} ({cmp.ref_n_achieved} segments); it reports 0 by "
        "construction",
        "normalized: "
        + (
            "as solved at the design's source"
            if cmp.normalize == "source"
            else "each curve over its own current at port 0's feed"
        ),
        *wire_lines(cmp, ref.rungs[-1].ports),
    ]
    nw = len(cmp.wires)
    shown = min(nw, 6)
    for label, rows in cmp.errors.items():
        basis = by_label[label].basis
        lines.append(f"== current convergence: {label} ({basis}) ==")
        mine = _rung_steps(steps, label, len(rows))
        head = f"{'N':>6} {'N_ach':>6} {'rel L2':>10}"
        head += "".join(f" {'w' + str(k + 1):>9}" for k in range(shown))
        if mine is not None:
            head += "  mesh step"
        lines.append(head)
        for k_row, (rung, n_ach, total, per_wire, _peak) in enumerate(rows):
            line = f"{rung:>6} {n_ach:>6} {total:>10.4g}"
            line += "".join(f" {per_wire[k]:>9.3g}" for k in range(shown))
            text = steps_text(mine[k_row]) if mine is not None else ""
            lines.append(line + (f"  {text}" if text else ""))
        if shown < nw:
            lines.append(f"  (per-wire columns for the first {shown} of {nw} wires)")
        if mine is not None and any(mine):
            lines.append(NOTE)
        slope = cmp.slopes.get(label)
        lines.append(
            f"{label}  order in current: "
            + (
                f"rel L2 ∝ N^{slope:.2f} (log-log fit over its rungs)"
                if slope is not None
                else "not fitted (fewer than two rungs with an error)"
            )
        )
    for label, why in cmp.refused.items():
        lines.append(f"{label}: refused: {why}")
    return lines


CSV_HEADER = [
    "cell",
    "basis",
    "N",
    "N_ach",
    "wire",
    "wire_name",
    "s_m",
    "u",
    "on_grid",
    "I_re",
    "I_im",
    "I_abs",
    "I_phase_deg",
    "dI_over_max_ref",
    "rel_L2_wire",
    "rel_L2",
    "mesh_step",
]


def _rung_steps(
    steps: Mapping[str, Sequence] | None, label: str, n_rows: int
) -> Sequence | None:
    """``label``'s steps per rung, or None when there are none to show (no
    steps given, or not one per rung)."""
    mine = (steps or {}).get(label)
    return mine if mine is not None and len(mine) == n_rows else None


def csv_rows(
    cmp: Comparison,
    cells: Sequence[CellCurrents],
    steps: Mapping[str, Sequence] | None = None,
) -> list[list[str]]:
    """The long CSV: one row per sample of every curve, in the compared
    (normalized) scale. ``on_grid`` marks the common grid's samples, the
    ones the error reads; ``dI_over_max_ref`` is |I - I_ref| / max |I_ref|
    on those, blank elsewhere; the two rel L2 columns repeat the table's
    numbers on every row of their curve, and so does ``mesh_step``, the
    rung's wires whose solved count changed model (``wire 4: 1→3``, AK#2472;
    empty for none)."""
    from .mesh_steps import steps_text

    by_label = {c.label: c for c in cells}
    ref_cell = by_label[cmp.reference]
    ref_curves = normalized(ref_cell.rungs[-1], cmp.normalize)
    ref_max = [float(np.max(np.abs(c.grid))) for c in ref_curves]
    out = []
    for label, rows in cmp.errors.items():
        cell = by_label[label]
        mine = _rung_steps(steps, label, len(rows))
        for k_row, ((rung, n_ach, total, per_wire, _pk), r, curves) in enumerate(
            zip(rows, cell.rungs, cmp.curves[label], strict=True)
        ):
            step = steps_text(mine[k_row]) if mine is not None else ""
            for wi, c in enumerate(curves):
                L = float(cmp.lengths[wi])
                ph = phase_deg(c.current)
                grid_of = {int(k): j for j, k in enumerate(c.on_grid)}
                for k in range(c.u.size):
                    u = float(c.u[k])
                    j = grid_of.get(k)
                    on = j is not None
                    dI = ""
                    if on and ref_max[wi] > 0:
                        d = abs(c.grid[j] - ref_curves[wi].grid[j]) / ref_max[wi]
                        dI = repr(float(d))
                    out.append(
                        [
                            label,
                            r.basis,
                            str(rung),
                            str(n_ach),
                            str(cmp.wires[wi].number),
                            cmp.wires[wi].name,
                            repr(u * L),
                            repr(u),
                            "1" if on else "0",
                            repr(float(c.current[k].real)),
                            repr(float(c.current[k].imag)),
                            repr(float(abs(c.current[k]))),
                            repr(float(ph[k])),
                            dI,
                            repr(float(per_wire[wi])),
                            repr(float(total)),
                            step,
                        ]
                    )
    return out
