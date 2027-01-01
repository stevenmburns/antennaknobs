"""Wire grids whose crossings are junctions (AK#2451).

AK refuses two wires that cross away from a shared end (`wire_catalog.
crossing_wire_contacts`), because every engine joins wires only where their
ENDS meet: an X drawn as two whole wires solves as two wires passing through
each other, not as the joint the drawing shows. That refusal stays the
default (Steve, 12-20). A design that wants a wire grid states its intent per
crossing through this module instead, and gets back ``build_wires()`` entries
that say it:

* a crossing to be **joined** becomes coincident wire ENDS: both wires are
  cut there, so four ends (three at a T) meet at one node, the only
  connection NEC or any engine here makes;
* a crossing to be left **unjoined** is not cut; one piece of the pair
  carries ``passes_through=True`` on its `WireSpec`, so the intent is
  explicit and travels into an exported deck as the `PASSES_THROUGH_CARD`.

`join_crossings` takes any set of straight wires; `wire_grid` builds a
rectangular grid's lines and passes them through it. Neither changes what an
unhelped design gets: wires drawn without them are still refused at the same
crossings, by the same sentence.
"""

from __future__ import annotations

import dataclasses
import itertools
import math
import warnings
from collections.abc import Callable, Iterable

from .wire_catalog import (
    JUNCTION_NODE_M,
    GradedSegments,
    Wire,
    WireSpec,
    as_wire,
    split_crossings,
    touching_pairs,
)

#: The radius a spec-less wire is judged with, as the engines' house default
#: (`engines._nec_wire.AUTO_WIRE_RADIUS`). Only decides which near-misses
#: count as touching; a design's own `build_wire_material()` radius may be
#: larger, and the solve-time check, which reads it, still has the last word.
DEFAULT_RADIUS_M = 0.0005

#: ``join(i, j, point) -> bool``: whether the crossing of input wires ``i`` and
#: ``j`` (``i < j``) at ``point`` is a junction.
JoinRule = Callable[[int, int, tuple], bool]


class UnjoinedOnSegmentEnds(UserWarning):
    """An unjoined crossing falls on a segment end of BOTH wires. The design
    solves it unjoined, as asked; but a NEC deck joins segments whose ends
    coincide, so the deck AK writes for it reopens JOINED there, card or not.
    Change one wire's segment count so the crossing falls mid-segment on it."""


def _point(p) -> tuple:
    return tuple(float(x) for x in p)


def _node(a: Wire, b: Wire, pa: tuple, pb: tuple) -> tuple:
    """The junction point of a crossing: per coordinate, the value of a wire
    that is constant in it (so a grid line at ``y = 0.25`` is cut at exactly
    ``0.25``, as a hand split writes it), else the midpoint of the two
    closest points."""
    out = []
    for k in range(3):
        if float(a.p0[k]) == float(a.p1[k]):
            out.append(float(a.p0[k]))
        elif float(b.p0[k]) == float(b.p1[k]):
            out.append(float(b.p0[k]))
        else:
            out.append(0.5 * (pa[k] + pb[k]))
    return tuple(out)


def _frac(w: Wire, p: tuple) -> float:
    p0 = _point(w.p0)
    u = [float(b) - a for a, b in zip(p0, w.p1, strict=True)]
    uu = sum(c * c for c in u)
    return sum((p[k] - p0[k]) * u[k] for k in range(3)) / uu


def _near(points: Iterable[tuple], p: tuple, tol: float):
    """The first of ``points`` within ``tol`` of ``p``, or None."""
    for q in points:
        if math.dist(p, q) <= tol:
            return q
    return None


def _label(i: int, w: Wire) -> str:
    return f"wire {i + 1}" + (f" {w.name!r}" if w.name else "")


def _apportion(n: int, lengths: list[float]) -> list[int]:
    """Share ``n`` segments over pieces of ``lengths`` in proportion, each
    piece at least 1, summing to exactly ``n`` (largest remainder; ties go to
    the earlier piece). The caller has checked ``n >= len(lengths)``."""
    total = sum(lengths)
    shares = [n * x / total for x in lengths]
    counts = [max(1, math.floor(s)) for s in shares]
    order = sorted(range(len(shares)), key=lambda k: (-(shares[k] - counts[k]), k))
    while sum(counts) < n:
        for k in order:
            if sum(counts) == n:
                break
            counts[k] += 1
    while sum(counts) > n:
        for k in reversed(order):
            if sum(counts) == n:
                break
            if counts[k] > 1:
                counts[k] -= 1
    return counts


def join_crossings(
    wires: Iterable,
    *,
    join: bool | JoinRule = True,
    default_radius: float = DEFAULT_RADIUS_M,
) -> list[Wire]:
    """The ``build_wires()`` entries for ``wires`` with every crossing either
    joined or marked unjoined, so the result passes the crossing check
    (`wire_catalog.split_crossings`) with no refusal.

    ``wires`` are ``build_wires()`` entries (``Wire`` or plain tuples), each
    straight from ``p0`` to ``p1``. Every pair that touches away from a shared
    end (the rule the refusal applies: closest approach under the REACH, the
    sum of the two radii; a straight run of pieces counts as one wire) is a
    crossing, and ``join`` decides it: ``True`` (the default) joins every
    crossing, ``False`` leaves every one unjoined, and a callable
    ``join(i, j, point)`` decides each, ``i < j`` indexing ``wires``.

    A **joined** crossing cuts both wires at one node, so the pieces share
    their ends there. Where the contact lies within the reach of one wire's
    END (a T, such as a grid's rim, or a stem that overshoots its bar by less
    than the reach), that end is the node and only the other wire is cut.
    Crossings within the reach of a node already made share it, so three
    nearly concurrent lines meet at one node, not in a sliver triangle.

    The node is not always on both drawn axes. Where a wire is constant in a
    coordinate the node takes that exact value (so an axis-aligned grid is
    cut where a hand split would cut it), else the midpoint of the two
    closest points; at a T it is the stem's end. The other wire then bends
    through the node, by at most the reach: a two-layer grid drawn at ``z``
    and ``z + 0.8 mm`` joins with its second layer kinked down to ``z`` at
    every node. This is the junction the refusal asks for, and it is not
    reported.

    An **unjoined** crossing cuts nothing: one wire's piece there gets
    ``passes_through=True`` on a copy of its spec, the later wire's if it has
    a spec and the crossing is not on its end or cut, else the earlier
    wire's. Neither having a spec is refused by name, rather than inventing a
    radius that would override the design's default. One that falls on a
    segment end of both wires warns `UnjoinedOnSegmentEnds`.

    Each piece keeps its wire's ``spec`` (radius, material, jacket). Segment
    counts follow the house rule: a wire meshed at the design density
    (``n_seg=None``) gives pieces at that density, so the grid meshes like the
    unsplit lines; an integer count is shared over the pieces by length,
    at least one each and summing to the count (largest remainder). A wire
    that is not cut is returned unchanged.

    Refused by name (ValueError): cutting a wire that carries an excitation,
    a name (a port names ONE wire), a graded mesh, fewer segments than
    pieces, or ``passes_through`` already (its pieces would hide every
    contact the check below should catch); a piece shorter than the reach;
    an unjoined pair that another junction cuts at the same node. Two wire
    ends that touch without meeting are left alone, and the crossing check
    that ends the call raises its sentence for them, naming the caller's
    wires (``wire 3 (piece 2 of 4)`` for a piece).
    """
    ws = [as_wire(t) for t in wires]
    cuts: list[list[tuple]] = [[] for _ in ws]
    unjoined = []
    for c in touching_pairs(ws, default_radius):
        a, b = ws[c.i], ws[c.j]
        reach = c.reach
        end_a = c.s * c.length_i <= reach or (1.0 - c.s) * c.length_i <= reach
        end_b = c.t * c.length_j <= reach or (1.0 - c.t) * c.length_j <= reach
        if end_a and end_b:
            continue  # ends that touch without meeting: the check names them
        if end_a:
            node = _point(a.p0 if c.s < 0.5 else a.p1)  # the stem's own end
        elif end_b:
            node = _point(b.p0 if c.t < 0.5 else b.p1)
        else:
            node = _near(cuts[c.i], c.point_i, reach) or _near(
                cuts[c.j], c.point_j, reach
            )
            if node is None:
                node = _node(a, b, c.point_i, c.point_j)
        decide = join if isinstance(join, bool) else join(c.i, c.j, node)
        if not decide:
            unjoined.append((c, node))
            continue
        for k, end in ((c.i, end_a), (c.j, end_b)):
            if not end and _near(cuts[k], node, JUNCTION_NODE_M) is None:
                cuts[k].append(node)

    pieces: list[list[Wire]] = []
    for i, w in enumerate(ws):
        if not cuts[i]:
            pieces.append([w])
            continue
        p0, p1 = _point(w.p0), _point(w.p1)
        knots = [p0, *sorted(cuts[i], key=lambda q: _frac(w, q)), p1]
        lengths = [math.dist(q0, q1) for q0, q1 in itertools.pairwise(knots)]
        why = (
            "an excitation"
            if w.ex is not None
            else "a name"
            if w.name
            else "a graded mesh"
            if isinstance(w.n_seg, GradedSegments)
            else "passes_through=True, which would let its pieces pass through "
            "every wire they touch, unseen"
            if w.spec is not None and w.spec.passes_through
            else f"{w.n_seg} segments, fewer than its {len(lengths)} pieces"
            if w.n_seg is not None and int(w.n_seg) < len(lengths)
            else None
        )
        if why is not None:
            raise ValueError(
                f"{_label(i, w)} carries {why}, and crosses another wire to be "
                "joined, so it would be cut into pieces; draw it as its own "
                "pieces (or keep it out of the grid and end it on a grid node)"
            )
        reach = 2.0 * (w.spec.radius if w.spec is not None else default_radius)
        for (q0, q1), length in zip(itertools.pairwise(knots), lengths, strict=True):
            if length < reach:
                raise ValueError(
                    f"{_label(i, w)} would be cut into a piece "
                    f"{length * 1e3:.3g} mm long, from {q0} to {q1}, shorter "
                    f"than the {reach * 1e3:.3g} mm reach of its conductor: two "
                    "of its junctions are not one node and are too close to be "
                    "two; draw them at one point"
                )
        counts = (
            [None] * len(lengths)
            if w.n_seg is None
            else _apportion(int(w.n_seg), lengths)
        )
        pieces.append(
            [
                Wire(q0, q1, n, spec=w.spec)
                for (q0, q1), n in zip(itertools.pairwise(knots), counts, strict=True)
            ]
        )

    for c, node in unjoined:
        on_i = _boundary(ws[c.i], pieces[c.i], node, c.reach)
        on_j = _boundary(ws[c.j], pieces[c.j], node, c.reach)
        if on_i and on_j:
            raise ValueError(
                f"{_label(c.i, ws[c.i])} and {_label(c.j, ws[c.j])} were asked "
                f"to stay unjoined at {node}, but both are cut there for another "
                "joined crossing, which joins them too"
            )
        choices = [k for k, on in ((c.j, on_j), (c.i, on_i)) if not on]
        with_spec = [k for k in choices if _piece(ws[k], pieces[k], node)[1].spec]
        if not with_spec:
            raise ValueError(
                f"{_label(c.i, ws[c.i])} and {_label(c.j, ws[c.j])} are to pass "
                f"each other unjoined at {node}, which `passes_through=True` on "
                "a `WireSpec` says, and neither has a spec: give one of them "
                "the spec it is built from"
            )
        k = with_spec[0]
        m, piece = _piece(ws[k], pieces[k], node)
        if not piece.spec.passes_through:
            pieces[k][m] = piece._replace(
                spec=dataclasses.replace(piece.spec, passes_through=True)
            )
        _warn_on_segment_ends(c, node, ws, pieces)

    result, labels = [], []
    for i, group in enumerate(pieces):
        for m, p in enumerate(group):
            result.append(p)
            label = _label(i, ws[i])
            labels.append(
                label if len(group) == 1 else f"{label} (piece {m + 1} of {len(group)})"
            )
    _allowed, refused = split_crossings(result, labels, default_radius)
    if refused is not None:
        raise ValueError(refused.sentence)
    return result


def _boundary(w: Wire, group: list[Wire], node: tuple, reach: float) -> bool:
    """Whether ``node`` is an end of one of the wire's pieces (its own ends
    within the reach, as a T is judged)."""
    ends = [_point(p) for g in group for p in (g.p0, g.p1)]
    return (
        _near(ends, node, JUNCTION_NODE_M) is not None
        or _near((_point(w.p0), _point(w.p1)), node, reach) is not None
    )


def _piece(w: Wire, group: list[Wire], node: tuple) -> tuple[int, Wire]:
    """The index and piece of wire ``w`` whose span carries ``node``."""
    f = _frac(w, node)
    for m, piece in enumerate(group):
        lo, hi = sorted((_frac(w, _point(piece.p0)), _frac(w, _point(piece.p1))))
        if lo <= f <= hi:
            return m, piece
    raise ValueError(
        f"internal: no piece of the wire from {w.p0} to {w.p1} carries {node}"
    )


def _on_segment_end(piece: Wire, node: tuple) -> bool:
    n = piece.n_seg
    if n is None or isinstance(n, GradedSegments):
        return False  # meshed later: not knowable here
    q0, q1 = _point(piece.p0), _point(piece.p1)
    seg = math.dist(q0, q1) / int(n)
    along = math.dist(q0, node)
    return abs(along - round(along / seg) * seg) <= JUNCTION_NODE_M


def _warn_on_segment_ends(c, node, ws, pieces) -> None:
    if all(
        _on_segment_end(_piece(ws[k], pieces[k], node)[1], node) for k in (c.i, c.j)
    ):
        warnings.warn(
            f"{_label(c.i, ws[c.i])} and {_label(c.j, ws[c.j])} pass each other "
            f"unjoined at {node}, which falls on a segment end of both: the "
            "design solves it unjoined, but the NEC deck written for it joins "
            "coincident segment ends and reopens joined there. Change one "
            "wire's segment count so the crossing falls mid-segment on it.",
            UnjoinedOnSegmentEnds,
            stacklevel=3,
        )


def wire_grid(
    xs: Iterable[float],
    ys: Iterable[float],
    *,
    z: float = 0.0,
    n_seg: int | None = None,
    spec: WireSpec | None = None,
    join: bool | JoinRule = True,
    default_radius: float = DEFAULT_RADIUS_M,
) -> list[Wire]:
    """A rectangular wire grid in the plane at height ``z``: a line along y at
    every ``x`` in ``xs`` and a line along x at every ``y`` in ``ys``, each
    spanning the grid, passed through `join_crossings`.

    ``xs`` and ``ys`` are sorted; two lines closer than the reach (twice the
    radius) are refused by name, as they would be one conductor. Lines are
    numbered for ``join(i, j, point)`` as the sorted ``xs`` first, then
    ``ys``. ``n_seg`` is each whole line's segment count (None: the design
    density), shared over its pieces by length; ``spec`` rides on every line,
    and is needed for an unjoined crossing. With ``join=True`` the result is
    the grid's unit cell edges, every crossing a junction: four lines of each
    family give a 3 x 3 mesh of 24 edges meeting at 16 nodes. Transform the
    result to place or tilt it."""
    xs = sorted(float(x) for x in xs)
    ys = sorted(float(y) for y in ys)
    if len(xs) < 2 or len(ys) < 2:
        raise ValueError("a wire grid needs at least two lines in each direction")
    reach = 2.0 * (spec.radius if spec is not None else default_radius)
    for axis, values in (("x", xs), ("y", ys)):
        for a, b in itertools.pairwise(values):
            if b - a < reach:
                raise ValueError(
                    f"wire grid lines at {axis} = {a:g} and {axis} = {b:g} are "
                    f"{(b - a) * 1e3:.3g} mm apart, closer than the "
                    f"{reach * 1e3:.3g} mm reach of their conductors: one line "
                    "or two lines further apart"
                )
    z = float(z)
    lines = [Wire((x, ys[0], z), (x, ys[-1], z), n_seg, spec=spec) for x in xs]
    lines += [Wire((xs[0], y, z), (xs[-1], y, z), n_seg, spec=spec) for y in ys]
    return join_crossings(lines, join=join, default_radius=default_radius)
