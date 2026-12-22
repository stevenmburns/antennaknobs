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


def _is_end(frac: float, length: float) -> bool:
    return frac * length <= JUNCTION_NODE_M or (1.0 - frac) * length <= JUNCTION_NODE_M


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
    p0 = [float(c) for c in w.p0]
    u = [float(b) - a for a, b in zip(p0, w.p1, strict=True)]
    uu = sum(c * c for c in u)
    return sum((p[k] - p0[k]) * u[k] for k in range(3)) / uu


def _near(cuts: list, p: tuple):
    for q in cuts:
        if math.dist(p, q) <= JUNCTION_NODE_M:
            return q
    return None


def _label(i: int, w: Wire) -> str:
    return f"wire {i + 1}" + (f" {w.name!r}" if w.name else "")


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
    end (the rule the refusal applies: closest approach under the sum of the
    radii) is a crossing, and ``join`` decides it: ``True`` (the default) joins
    every crossing, ``False`` leaves every one unjoined, and a callable
    ``join(i, j, point)`` decides each, ``i < j`` indexing ``wires``.

    A **joined** crossing cuts both wires at one node, so the pieces share
    their ends there. Where one wire's END lies on the other (a T, such as a
    grid's rim), only the other wire is cut, at that end. Where the two wires
    are constant in a coordinate the node takes their exact value, so an
    axis-aligned grid is cut where a hand split would cut it.

    An **unjoined** crossing cuts nothing: the piece of one wire carrying the
    crossing gets ``passes_through=True`` on a copy of its spec, the later
    wire's unless the crossing lies on that wire's end or cut. Such a wire
    needs an explicit `WireSpec`; one without is refused by name rather than
    given a radius that would override the design's default.

    Each piece keeps its wire's ``spec`` (radius, material, jacket). Segment
    counts follow the house rule: a wire meshed at the design density
    (``n_seg=None``) gives pieces at that density, so the grid meshes like the
    unsplit lines; an integer count is shared out by length,
    ``max(1, round(n * piece / wire))``. A wire that is not cut is returned
    unchanged. A cut wire may not carry an excitation, a name (a port names
    ONE wire) or a graded mesh: each is refused by name.

    Two wire ends that touch without meeting cannot be joined without moving
    one, so they are left alone, and the crossing check that ends the call
    raises its own sentence for them as a ValueError.
    """
    ws = [as_wire(t) for t in wires]
    cuts: list[list[tuple]] = [[] for _ in ws]
    unjoined = []
    for c in touching_pairs(ws, default_radius):
        a, b = ws[c.i], ws[c.j]
        end_a, end_b = _is_end(c.s, c.length_i), _is_end(c.t, c.length_j)
        if end_a and end_b:
            continue  # ends that touch without meeting: the check names them
        if end_a:
            # a T: the stem's own end point, bitwise
            node = tuple(float(x) for x in (a.p0 if c.s < 0.5 else a.p1))
        elif end_b:
            node = tuple(float(x) for x in (b.p0 if c.t < 0.5 else b.p1))
        else:
            node = _near(cuts[c.i], c.point_i) or _near(cuts[c.j], c.point_j)
            if node is None:
                node = _node(a, b, c.point_i, c.point_j)
        decide = join if isinstance(join, bool) else join(c.i, c.j, node)
        if not decide:
            unjoined.append((c, node))
            continue
        for k, end in ((c.i, end_a), (c.j, end_b)):
            if not end and _near(cuts[k], node) is None:
                cuts[k].append(node)

    pieces: list[list[Wire]] = []
    for i, w in enumerate(ws):
        if not cuts[i]:
            pieces.append([w])
            continue
        why = (
            "an excitation"
            if w.ex is not None
            else "a name"
            if w.name
            else "a graded mesh"
            if isinstance(w.n_seg, GradedSegments)
            else None
        )
        if why is not None:
            raise ValueError(
                f"{_label(i, w)} carries {why} and crosses another wire to be "
                "joined, so it would be cut into pieces; draw it as its own "
                "pieces (or keep it out of the grid and end it on a grid node)"
            )
        p0 = tuple(float(x) for x in w.p0)
        p1 = tuple(float(x) for x in w.p1)
        knots = [p0, *sorted(cuts[i], key=lambda q: _frac(w, q)), p1]
        total = math.dist(p0, p1)
        out = []
        for q0, q1 in itertools.pairwise(knots):
            n = w.n_seg
            if n is not None:
                n = max(1, round(int(n) * math.dist(q0, q1) / total))
            out.append(Wire(q0, q1, n, spec=w.spec))
        pieces.append(out)

    for c, node in unjoined:
        on_i = _boundary(ws[c.i], pieces[c.i], node)
        on_j = _boundary(ws[c.j], pieces[c.j], node)
        if on_i and on_j:
            raise ValueError(
                f"{_label(c.i, ws[c.i])} and {_label(c.j, ws[c.j])} were asked "
                f"to stay unjoined at {node}, but both are cut there for another "
                "joined crossing, which joins them too"
            )
        k = c.i if on_j else c.j
        _flag(k, ws[k], pieces[k], node)

    result = [p for group in pieces for p in group]
    labels = [_label(i, w) for i, w in enumerate(result)]
    _allowed, refused = split_crossings(result, labels, default_radius)
    if refused is not None:
        raise ValueError(refused.sentence)
    return result


def _boundary(w: Wire, group: list[Wire], node: tuple) -> bool:
    """Whether ``node`` is an end of one of the wire's pieces."""
    ends = [tuple(float(x) for x in p) for g in group for p in (g.p0, g.p1)]
    return _near(ends, node) is not None or _is_end(
        _frac(w, node), math.dist(w.p0, w.p1)
    )


def _flag(k: int, w: Wire, group: list[Wire], node: tuple) -> None:
    """Mark the piece of wire ``k`` carrying ``node`` as passing through."""
    f = _frac(w, node)
    for m, piece in enumerate(group):
        lo, hi = sorted((_frac(w, piece.p0), _frac(w, piece.p1)))
        if lo <= f <= hi:
            break
    if piece.spec is None:
        raise ValueError(
            f"{_label(k, w)} is to pass through a crossing at {node} unjoined, "
            "which `passes_through=True` on its `WireSpec` says, and it has no "
            "spec: give it one (the radius it is built from)"
        )
    if not piece.spec.passes_through:
        group[m] = piece._replace(
            spec=dataclasses.replace(piece.spec, passes_through=True)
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

    Lines are numbered for ``join(i, j, point)`` as ``xs`` first, then ``ys``.
    ``n_seg`` is each whole line's segment count (None: the design density),
    shared out over its pieces by length; ``spec`` rides on every line, and is
    needed for an unjoined crossing. With ``join=True`` the result is the
    grid's unit cell edges, every crossing a junction: four lines of each
    family give a 3 x 3 mesh of 24 edges meeting at 16 nodes. Transform the
    result to place or tilt it."""
    xs = [float(x) for x in xs]
    ys = [float(y) for y in ys]
    if len(xs) < 2 or len(ys) < 2:
        raise ValueError("a wire grid needs at least two lines in each direction")
    z = float(z)
    lines = [Wire((x, ys[0], z), (x, ys[-1], z), n_seg, spec=spec) for x in xs]
    lines += [Wire((xs[0], y, z), (xs[-1], y, z), n_seg, spec=spec) for y in ys]
    return join_crossings(lines, join=join, default_radius=default_radius)
