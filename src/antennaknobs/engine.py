import copy
import itertools
import logging
import math
from abc import ABC, abstractmethod
from dataclasses import replace
from typing import ClassVar, Literal, NamedTuple

import numpy as np

from .network import GradedSegments, PortAtVertex, PortOnWire, Wire, as_wire
from .wire_catalog import (
    on_site,
    port_at,
    port_wire,
    refuse_coincident_ports,
    refuse_degenerate_segments,
    split_crossings,
    unjoined_crossings_note,
)

_logger = logging.getLogger(__name__)


SegmentParity = Literal["odd", "even", "any"]


class FarField(NamedTuple):
    rings: list
    max_gain: float
    min_gain: float
    thetas: np.ndarray
    phis: np.ndarray
    # Issue #1341: the share of Σ|I·dl| below the ground plane. Zero for a
    # deck with nothing below it, and for the NEC engines, whose RP is their
    # own. Informational — the momwire readout places those currents through
    # the interface (`antennaknobs.in_medium`, momwire#570), so this
    # describes the antenna and not a limit on the pattern.
    in_medium_moment_fraction: float = 0.0


# ---------------------------------------------------------------------------
# The duck-typed power-budget protocol every engine stamps, and its ONE rule
# ---------------------------------------------------------------------------
#
# Three attributes, read by `cli.py`'s pattern/schematic commands and by the web
# adapter's `_budget_rows`, on whichever engine ran:
#
#   _excited_p_in            input power, watts
#   _excited_efficiency      structural efficiency, a fraction
#   _excited_power_budget    [(label, watts), ...]
#
# **THE ROWS ARE LOSSES.** Nothing else. Every consumer derives the remainder
# that reaches the antenna as `p_in - sum(watts)` — `cli.py` prints it as
# "antenna (accepted)" and `SolveReadout.tsx` renders the same subtraction — so a
# row that is not a loss is subtracted from the input as if it were.
#
# This was learned the expensive way (issue #1354). The NEC-5 wrapper stamped
# ("Radiated", P_rad) beside ("Wire loss", P_loss) because its printout's POWER
# BUDGET block lists both, and the NEC-2 wrapper copied it. On a lossless design
# that makes P_rad == P_in, so both consumers printed **"antenna (accepted):
# 0 mW (0.0%)"** where momwire printed 100 %. The web NEC-5 tab had been showing
# that zero on screen; the CLI only started showing it when #1397 first reached
# these rows with the subtraction.
#
# Radiated power is NOT a budget row. It is available as `_excited_efficiency`
# (times `_excited_p_in`) and, on the wrappers that parse it from a printout, as
# `_excited_p_radiated`. The frontend's own "radiated (incl. ground)" row comes
# from the norm check, which is the honest third ledger — a loss list was never
# the channel for it.


def refuse_graded_wires(tups, engine_name):
    """A card deck takes one uniform count per wire; the graded-mesh spelling
    (``GradedSegments``, momwire#674's node grading) carries a count per EDGE.

    NEC-5 expands a graded wire into consecutive GW cards since issue #1108 —
    one per panel, chained, each with its own count — and renumbers every
    tag-addressed site through `NEC5Engine._tag_of`; the NEC-4.2 dialect does
    the same through `expand_graded_wires` (AK#1803). **PyNEC and the NEC-2
    lane are the callers that are left**, and the reason is the one this
    docstring always gave: a
    NEC-2 deck's EX/LD/NT cards reference wires by tag, and this package does
    not renumber them, so expanding there would silently move every downstream
    reference. Doing for PyNEC what #1108 did for NEC-5 is a real change, not
    a config line."""
    for i, t in enumerate(tups):
        if isinstance(as_wire(t).n_seg, GradedSegments):
            raise NotImplementedError(
                f"{engine_name}: wire {i} uses the graded-mesh spelling "
                "(GradedSegments), which only the momwire engine consumes "
                "today — a card deck numbers wires by tag, and a graded "
                "expansion would shift every EX/LD/NT reference"
            )


def graded_panels(w):
    """One authored wire as the GW cards it needs: ``[(p0, p1, n_seg), ...]``.

    An ordinary wire is one card. A `graded_wire` (`GradedSegments`,
    momwire#674's node grading) becomes ONE CARD PER PANEL, chained end to end
    at the panel boundaries, each with that panel's own segment count — the
    same vertices and the same counts `flat_wires_to_polylines` puts inside a
    momwire polyline, so every engine meshes the deck identically (issue
    #1108). NEC has no per-edge count within one GW, so the grading has to
    become geometry.

    Shared by the two card writers that expand rather than refuse: NEC-5's
    (`NEC5Engine`, #1108) and NEC-4.2's (`expand_graded_wires`, AK#1803).
    """
    n_seg = w.n_seg
    if not isinstance(n_seg, GradedSegments):
        return [
            (np.asarray(w.p0, dtype=float), np.asarray(w.p1, dtype=float), int(n_seg))
        ]
    p0 = np.asarray(w.p0, dtype=float)
    p1 = np.asarray(w.p1, dtype=float)
    bounds = [0.0, *n_seg.fracs, 1.0]
    return [
        (p0 + bounds[k] * (p1 - p0), p0 + bounds[k + 1] * (p1 - p0), int(c))
        for k, c in enumerate(n_seg.counts)
    ]


def expand_graded_wires(tups, owners=None):
    """``(tups, owners)`` with every graded wire replaced by its panels, each
    an ordinary uniform `Wire` in the authored direction (AK#1803).

    What makes this safe for a writer whose cards address wires by TAG: a
    graded wire can host nothing — the geometry walk rejects an ``ex`` or a
    port name on one — so no EX/LD/NT card ever names a panel, and every other
    wire keeps its place in the list. Expanding the tuples BEFORE any tag is
    assigned is therefore the whole renumbering: tags are list positions, and
    every tag-addressed card is resolved from the expanded list. Panels are
    unnamed, carry the wire's spec, and meet at bit-identical points (both
    ends of a boundary are the same expression), so a reader re-joins them.

    ``owners`` is the authored index of each entry (an engine's
    ``_tup_authored``); each panel inherits its wire's, which is what lets
    `SimulationEngine._authored_currents` join a graded wire's panels back
    into the one wire the design wrote. Defaults to the list positions.
    """
    owners = list(range(len(tups))) if owners is None else list(owners)
    out, out_owners = [], []
    for t, owner in zip(tups, owners, strict=True):
        w = as_wire(t)
        if not isinstance(w.n_seg, GradedSegments):
            out.append(t)
            out_owners.append(owner)
            continue
        for p0, p1, n in graded_panels(w):
            out.append(
                Wire(
                    tuple(float(c) for c in p0),
                    tuple(float(c) for c in p1),
                    int(n),
                    spec=w.spec,
                )
            )
            out_owners.append(owner)
    return out, out_owners


class WireCurrents(NamedTuple):
    """Per-wire knot positions + complex currents at the solve frequency.

    Engines decompose geometry differently — MomwireEngine returns one
    entry per polyline (post-translator), PyNECEngine returns one entry
    per build_wires() tuple. Callers (e.g. the web UI) treat each entry
    as an independent rendering primitive rather than assuming the lists
    are aligned across engines.
    """

    knot_positions: np.ndarray  # (M, 3) float
    knot_currents: np.ndarray  # (M,)   complex


def placement_note(port, wire, at, placed, offset_m, site):
    """AK's advisory for a positioned port an engine could not place exactly
    (AK#1469): where it was asked for, where it went, and how far that is."""
    return {
        "category": "FeedPlacement",
        "text": (
            f"Port {port!r} asks for {at:.4g} of the way along wire {wire!r}. "
            f"This engine's nearest {site} is at {placed:.4g}, "
            f"{abs(offset_m) * 1000:.3g} mm away, so the port is placed there. "
            "Nothing was refused (AK#1469)."
        ),
    }


def _and_list(items):
    """'a', 'a and b', 'a, b and c'."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def split_note(wire, ports, site, n_seg):
    """AK's advisory for a wire an engine split so every positioned port on it
    is fed exactly (AK#1511): the ports and their positions, that they are not
    all sites of the wire's own `n_seg` segments, and how each port is fed. The
    feeds are exact, so there is no offset to report. `ports` is
    ``[(port, at)]`` in order along the wire."""
    listed = _and_list([f"{port!r} at {at:.4g}" for port, at in ports])
    one = len(ports) == 1
    # A port at the wire's OWN end is a site of both families already and no
    # cut can reach it, so it is placed there rather than cut to (AK#1619).
    # It is here because a DIFFERENT port forced the split.
    ends = [port for port, at in ports if at in (0.0, 1.0)]
    who = f"port {listed}" if one else f"ports {listed}"
    segments = f"{n_seg} segment" if n_seg == 1 else f"{n_seg} segments"
    fact = (
        f"which is not a {site} of its {segments}"
        if one
        else f"which are not all {site}s of its {segments}"
    )
    each = "the port is" if one else "every port is"
    if site == "knot" and one:
        how = (
            "so the wire is split there and the port is fed exactly, at the knot "
            "the two pieces share"
        )
    elif site == "knot":
        how = (
            "so the wire is split at each port and every port is fed exactly, at "
            "the knot the pieces on either side share"
        )
    else:
        how = (
            f"so the wire is split and {each} fed exactly, at the middle of a "
            "short piece of its own"
        )
    if ends:
        how += (
            f" — except {_and_list([repr(p) for p in ends])}, which "
            f"{'sits' if len(ends) == 1 else 'sit'} at the wire's own end: that "
            "is a site already, and no cut can reach it, so it is placed there"
        )
    issues = "AK#1511, AK#1619" if ends else "AK#1511"
    return {
        "category": "FeedPlacement",
        "text": (
            f"Wire {wire!r} carries {who} of its length, {fact}, {how} ({issues})."
        ),
    }


# A value within this of a half counts as the half. A piece's length in
# segments comes out of floating point: (1 - 0.77) * 150 is 34.49999999999999,
# where its mirror image, 0.23 * 150, may be 34.5. Without the tolerance a wire
# and its mirror image could get different counts.
_HALF_TOL = 1e-9


def _nearest_count(segments):
    """The count, at least 1, nearest `segments`. A half rounds up, 46.5 -> 47,
    to within `_HALF_TOL`, the same convention as `_nearest_odd_count`."""
    return max(1, math.floor(segments + 0.5 + _HALF_TOL))


def _nearest_odd_count(segments):
    """The odd count, at least 1, nearest `segments`: its middle is a segment
    centre. A tie, an even `segments` exactly between two odd counts (to within
    `_HALF_TOL`), takes the larger one, so the rule never depends on which odd
    count sits at an even half-index: 2 -> 3, 4 -> 5, 6 -> 7."""
    return max(1, 2 * math.floor((segments - 1) / 2 + 0.5 + _HALF_TOL) + 1)


class SplitSpan(NamedTuple):
    """One piece of a split wire, as fractions of the wire (AK#1511)."""

    lo: float
    hi: float
    n_seg: int
    # The index, in order along the wire, of the port this piece feeds: at its
    # middle on a segment-centre engine, at its `hi` knot on a knot engine.
    # None for a plain filler (or a knot engine's last piece).
    port: int | None
    # A port at the WIRE'S OWN end rides on the piece that bounds it, at that
    # end, instead of being cut to (AK#1619): `p0_port` only on the piece whose
    # `lo` is 0.0, `p1_port` only on the piece whose `hi` is 1.0. They are
    # independent of `port`, so one piece can carry an end port and a port of
    # its own, and a single-piece plan can carry both ends.
    p0_port: int | None = None
    p1_port: int | None = None


class SplitPlan(NamedTuple):
    """How `split_spans` cuts a wire (AK#1511)."""

    spans: tuple[SplitSpan, ...]
    # Centre engines: each INTERIOR port's half-width x, so its piece is
    # [u - x, u + x], in order along the wire. A port at the wire's own end is
    # placed, not cut to, and has no entry here (AK#1619). Empty for a knot
    # engine.
    half: tuple[float, ...]
    # Centre engines: whether the end guard fired at the wire's p0 / p1 end.
    guard: tuple[bool, bool]


def split_spans(n_seg, positions, parity):
    """The pieces a wire of `n_seg` segments is cut into so that every port at
    `positions` (fractions in [0, 1], distinct) is fed exactly (AK#1511). The
    deterministic rule decided on the issue; with h = 1/n_seg:

    A port AT a wire end (0.0 or 1.0) is PLACED there, never cut to (AK#1619).
    It is already on a site of both families — that is `wire_catalog.on_site`'s
    rule — and no cut can put a segment centre at a wire end, so it takes no
    part in the geometry below: the cuts are decided by the INTERIOR ports
    alone and the end port is recorded on the piece that bounds it, as that
    piece's `p0_port` or `p1_port`. Before AK#1619 an end port was fed like any
    other, which centred it in a piece running out to the end — 1/16 of the way
    up a base-fed vertical on a six-segment wire — whenever a second port on
    the wire forced a split at all.

    A knot engine (even parity) cuts at every port. Each piece takes the count
    nearest length/h, at least 1, a half rounding up (`_nearest_count`), and
    port i is fed at the `hi` knot of piece i, which it shares with piece i + 1.

    A segment-centre engine (odd parity) gives port i a short piece
    [u_i - x_i, u_i + x_i] centred on it, with the odd count nearest 2 x_i / h
    (at least 1), so its middle segment's centre is the port. x_i is the
    smallest of its limits:

    - g/4 for each neighbouring port at gap g;
    - for an end port, b/3 for its wire end at distance b. The guard: with
      OTHER the smallest of the port's remaining limits (its neighbour's g/4
      and, for a lone port, the other end's b'/3), an end with b <= h and
      b <= OTHER has the limit b instead, so the piece runs to that end with no
      filler. The two ends of a lone port cannot both fire (b <= b'/3 and
      b' <= b/3 together need b = 0).

    Plain fillers take the gaps, each the count nearest length/h, at least 1, a
    half rounding up, and the zero-length filler where the guard fired is
    omitted. So a filler between
    two ports is at least g/2, an end filler at least 2b/3, and every piece has
    a lower bound set by the local geometry: no slivers."""
    n = max(int(n_seg), 1)
    u = sorted(float(a) for a in positions)
    # The end ports, by their index in `u`, and the interior ports that alone
    # decide the cuts (AK#1619). `u` is sorted and its entries are distinct, so
    # an end port can only be the first or the last of them.
    at_p0 = 0 if u and u[0] == 0.0 else None
    at_p1 = len(u) - 1 if u and u[-1] == 1.0 else None
    inner = [i for i, x in enumerate(u) if x not in (0.0, 1.0)]
    v = [u[i] for i in inner]
    k = len(v)
    if parity == "even":
        # A knot engine cuts at every interior port. An end port needs no cut
        # either way — it is already on the wire's own end knot, and cutting
        # there duplicates 0.0 or 1.0 in `cuts` and emits a zero-length piece,
        # which reaches the geometry layer as a degenerate edge (AK#1605, the
        # ground-contact feed).
        cuts = [0.0, *v, 1.0]
        spans = [
            SplitSpan(
                lo, hi, _nearest_count((hi - lo) * n), inner[j] if j < k else None
            )
            for j, (lo, hi) in enumerate(itertools.pairwise(cuts))
        ]
        return SplitPlan(
            spans=_end_ports(spans, at_p0, at_p1), half=(), guard=(False, False)
        )
    h = 1.0 / n
    half = []
    guard = [False, False]
    for i, ui in enumerate(v):
        near = []
        if i > 0:
            near.append((ui - v[i - 1]) / 4)
        if i < k - 1:
            near.append((v[i + 1] - ui) / 4)
        ends = []
        if i == 0:
            ends.append((0, ui))
        if i == k - 1:
            ends.append((1, 1.0 - ui))
        limits = list(near)
        for side, b in ends:
            other = min(near + [b2 / 3 for s2, b2 in ends if s2 != side])
            if b <= h and b <= other:
                guard[side] = True
                # `b` is the room between the port and that end, reserved so
                # the span does not overrun it. A port exactly AT the end no
                # longer reaches here — `inner` filtered it out (AK#1619) — but
                # one a hair off it still can, and a zero would cap the
                # half-width on BOTH sides, since one `half` serves
                # `lo = ui - xi` and `hi = ui + xi`, collapsing the span to zero
                # width and reaching the geometry layer as a degenerate edge
                # (AK#1605). Every b > 0 keeps its old limit, so no existing
                # split moves.
                if b:
                    limits.append(b)
            else:
                limits.append(b / 3)
        half.append(min(limits))
    spans = []
    edge = 0.0
    for i, (ui, xi) in enumerate(zip(v, half, strict=True)):
        lo = 0.0 if i == 0 and guard[0] else ui - xi
        hi = 1.0 if i == k - 1 and guard[1] else ui + xi
        if not (i == 0 and guard[0]):
            spans.append(SplitSpan(edge, lo, _nearest_count((lo - edge) * n), None))
        spans.append(SplitSpan(lo, hi, _nearest_odd_count(2 * xi * n), inner[i]))
        edge = hi
    if not guard[1]:
        spans.append(SplitSpan(edge, 1.0, _nearest_count((1.0 - edge) * n), None))
    # With no interior port at all the loop emitted nothing and the wire is one
    # uncut piece, which is the whole plan for a wire whose only ports are at
    # its ends.
    return SplitPlan(
        spans=_end_ports(spans, at_p0, at_p1),
        half=tuple(half),
        guard=tuple(guard),
    )


def _end_ports(spans, at_p0, at_p1):
    """`spans` as a tuple, with a port at the WIRE's own end recorded on the
    piece that bounds it (AK#1619). The two pieces are the same one when the
    plan has a single piece, which carries both ends."""
    if at_p0 is not None:
        spans[0] = spans[0]._replace(p0_port=at_p0)
    if at_p1 is not None:
        spans[-1] = spans[-1]._replace(p1_port=at_p1)
    return tuple(spans)


class WireSplit(NamedTuple):
    """One authored wire as an engine split it (AK#1511)."""

    # (port name, at) in order along the wire, the middle as 0.5.
    ports: tuple[tuple[str, float], ...]
    # The wire name of the piece each port feeds, in the same order.
    pieces: tuple[str, ...]
    plan: SplitPlan
    # The wire's authored segment count, which the split kept.
    n_seg: int


def _piece_name(wire, port, taken):
    """The wire name of the piece `port` feeds on split wire `wire`:
    ``"<wire>@<port>"``, with ``#2``, ``#3``, ... appended in the rare case a
    wire of the design already carries that name. Deterministic, and never a
    name in `taken`, which it joins (AK#1511)."""
    base = f"{wire}@{port}"
    name, i = base, 1
    while name in taken:
        i += 1
        name = f"{base}#{i}"
    taken.add(name)
    return name


def _fed_record(port, index, wire, site):
    """One `SimulationEngine.fed_segments` record for a straight wire. A knot
    record carries the segment on the knot's far side too, the same length
    unless a split says otherwise."""
    n = int(wire.n_seg)
    length = float(np.linalg.norm(np.subtract(wire.p1, wire.p0)))
    rec = {
        "port": port,
        "wire": index,
        "segments": n,
        "length_m": length / n,
        "site": site,
    }
    if site == "knot":
        rec["length_after_m"] = length / n
    return rec


def knot_ports_only(n_seg, ports):
    """Whether every ``(name, at)`` in `ports` (``at`` None the middle) sits on
    a knot of an `n_seg`-segment wire, one of them strictly inside it: the
    wires a `knot_cuts` engine cuts (AK#2397 (b)). A wire end is a knot, but
    one alone needs no cut."""
    ats = [0.5 if at is None else float(at) for _name, at in ports]
    return all(on_site(n_seg, at, "knot") for at in ats) and any(
        0.0 < at < 1.0 for at in ats
    )


def gap_site(port, site, n_seg=None, knot_sites=False):
    """The `fed_segments` site of a gap port in a family whose gaps sit at
    ``site``: ``"end"`` for a `PortOnWire` AT its wire's end (``at`` 0 or 1),
    which is a port at the wire's end however the family addresses its
    interior, else ``site`` (AK#1620). On a ``knot_sites`` engine (AK#2397) a
    port at an interior knot of its ``n_seg``-segment wire that is no segment
    centre is fed at that knot, so it reports ``"knot"``. That includes a port
    at the middle (``at`` None) of an even count, which such an engine keeps
    (Steve 12-30)."""
    if not isinstance(port, PortOnWire):
        return site
    at = port_at(port)
    if at in (0.0, 1.0):
        return "end"
    if (
        knot_sites
        and site == "centre"
        and n_seg is not None
        and on_site(n_seg, at, "knot")
        and not on_site(n_seg, at, "centre")
    ):
        return "knot"
    return site


def _builder_network(builder):
    """The builder's `build_network()`, or None when it has none."""
    build = getattr(builder, "build_network", None)
    return build() if callable(build) else None


def fed_records(wires, network, parity, owners=None, knot_sites=False):
    """`SimulationEngine.fed_segments` over an engine's COERCED wire list and
    its network AS MESHED (AK#1456): the legacy ``ex`` wires, then every gap
    or end port, each on the wire it names.

    A port NEC-5 feeds through a wire split at its ports (AK#1510, AK#1511)
    arrives as a `PortAtVertex` at the p1 end of the piece named for it
    (``<wire>@<port>``), and `owners` (the authored entry each wire came from)
    says the next piece is the same wire. That source is the knot the two
    pieces share, so its record is a knot whose two segments are that piece's
    last and the next piece's first. A segment-centre engine's split port
    arrives as a gap at the middle of its own piece, and reports that piece."""
    from .network import PortAtEnd

    wires = [as_wire(t) for t in wires]
    site = "knot" if parity == "even" else "centre"
    out = [
        _fed_record(None, i, w, site)
        for i, w in enumerate(wires)
        if w.ex is not None and not isinstance(w.n_seg, GradedSegments)
    ]
    if network is None:
        return out
    by_name = {w.name: i for i, w in enumerate(wires) if w.name is not None}
    for name, port in network.ports.items():
        if isinstance(port, PortOnWire):
            index = by_name.get(port_wire(port))
            n_here = None
            if index is not None and not isinstance(wires[index].n_seg, GradedSegments):
                n_here = int(wires[index].n_seg)
            where = gap_site(port, site, n_here, knot_sites)
        elif isinstance(port, (PortAtVertex, PortAtEnd)):
            index, where = by_name.get(port.wire), "end"
        else:
            continue
        if index is None or isinstance(wires[index].n_seg, GradedSegments):
            continue
        nxt = index + 1
        same_owner = owners is not None and len(owners) == len(wires)
        if (
            where == "end"
            and getattr(port, "end", None) == "p1"
            and same_owner
            and nxt < len(wires)
            and owners[nxt] == owners[index]
        ):
            rec = _fed_record(name, index, wires[index], "knot")
            rec["length_after_m"] = _fed_record(None, nxt, wires[nxt], "knot")[
                "length_m"
            ]
        elif (
            where == "end"
            and getattr(port, "end", None) == "p0"
            and same_owner
            and index > 0
            and owners[index - 1] == owners[index]
        ):
            # A knot cut (AK#2397 (b)) can name the knot by the LATER piece's
            # p0: the same knot, reported from the earlier piece as above.
            rec = _fed_record(name, index - 1, wires[index - 1], "knot")
            rec["length_after_m"] = _fed_record(None, index, wires[index], "knot")[
                "length_m"
            ]
        else:
            rec = _fed_record(name, index, wires[index], where)
        out.append(rec)
    return out


def _port_positions(builder):
    """``({wire name: [(port name, at), ...]}, referenced)`` for the gap ports
    of the builder's network (AK#1469): every wire carrying a gap port with an
    explicit position, and the set of wire names any port references.

    A wire whose ports all sit at the middle is absent: the parity rule already
    serves it, and the old counts must not move. No builder (a stub borrowing
    the coercion) means no positions."""
    positions, referenced, _gaps, _other = _port_layout(builder)
    return positions, referenced


def _port_layout(builder):
    """`_port_positions`' pair, then ``{wire name: [(port name, at), ...]}``
    for EVERY lumped gap port, the middle ones (``at`` None) included, and the
    wire names some other port touches: a distributed gap, or an end or
    vertex port. A wire in neither of the last two carries no port."""
    build = getattr(builder, "build_network", None)
    net = build() if callable(build) else None
    if net is None:
        return {}, set(), {}, frozenset()
    by_wire: dict = {}
    referenced = set()
    other = set()
    for name, port in net.ports.items():
        if isinstance(port, PortOnWire):
            referenced.add(port_wire(port))
            if getattr(port, "distributed", False):
                other.add(port_wire(port))
            else:
                by_wire.setdefault(port_wire(port), []).append((name, port_at(port)))
        elif isinstance(getattr(port, "wire", None), str):
            referenced.add(port.wire)
            other.add(port.wire)
    positions = {
        w: ports
        for w, ports in by_wire.items()
        if any(at is not None for _name, at in ports)
    }
    return positions, referenced, by_wire, frozenset(other)


def vertex_only_names(network):
    """The wire names whose only attachment in `network` is a `PortAtVertex`
    (issue #898), as a frozenset: empty for no network.

    A vertex source sits at a wire's END knot, which every count provides, so
    parity coercion, which exists to put a site at the MIDDLE, has nothing to
    do for such a wire and would only change the author's mesh. Any other port
    touching a wire (a gap port by the wire it names, an end port by its
    `.wire`) keeps the wire under the normal rule. A `PortVirtual`'s name is a
    circuit node, not a wire; a coincidental match only costs an unnecessary
    parity bump, never a wrong mesh."""
    if network is None:
        return frozenset()
    vertex = {p.wire for p in network.ports.values() if isinstance(p, PortAtVertex)}
    other = set()
    for p in network.ports.values():
        if isinstance(p, PortAtVertex):
            continue
        name = (
            port_wire(p)
            if isinstance(p, PortOnWire)
            else getattr(p, "name", None) or getattr(p, "wire", None)
        )
        if name:
            other.add(name)
    return frozenset(vertex - other)


class _PieceLabels:
    """``_wire_labels`` for an opened deck whose wires were cut: each entry is
    named on first use (a refusal names two wires; the lookup is a pass over
    the deck, which no solve that passes its checks should pay)."""

    def __init__(self, tups, deck_wires):
        self._tups = tups
        self._q0 = np.array([[float(c) for c in dw.p1] for dw in deck_wires])
        self._q1 = np.array([[float(c) for c in dw.p2] for dw in deck_wires])
        self._tags = [dw.tag for dw in deck_wires]
        self._cache = {}

    def __len__(self):
        return len(self._tups)

    def __getitem__(self, i):
        if i not in self._cache:
            w = as_wire(self._tups[i])
            tag = self._tag_of(w.p0, w.p1)
            label = f"wire {i + 1}" if tag is None else f"wire tag {tag}"
            if w.name:
                label += f" {w.name!r}"
            self._cache[i] = label
        return self._cache[i]

    def _tag_of(self, p0, p1):
        """The tag of the one deck wire whose axis holds both ends, or None."""
        v = self._q1 - self._q0
        vv = np.einsum("ij,ij->i", v, v)
        scale = np.maximum(1.0, np.max(np.abs(np.hstack([self._q0, self._q1])), axis=1))
        on = vv > 0.0
        for p in (np.asarray(p0, dtype=float), np.asarray(p1, dtype=float)):
            with np.errstate(divide="ignore", invalid="ignore"):
                s = np.einsum("ij,ij->i", p - self._q0, v) / vv
            off = np.linalg.norm(self._q0 + s[:, None] * v - p, axis=1)
            on &= (s >= -1e-9) & (s <= 1 + 1e-9) & (off <= 1e-9 * scale)
        tags = {self._tags[k] for k in np.flatnonzero(on)}
        return tags.pop() if len(tags) == 1 else None


class SimulationEngine(ABC):
    supports_far_field: ClassVar[bool] = False
    # Engines that demand a specific basis parity override this. The
    # geometry loader bumps a FED or NAMED wire's n_seg up to the next
    # valid value so the attachment lands on a middle segment (we never
    # bump down — n=0 is invalid); unmarked wires keep their exact count
    # (issue #450). "any" disables coercion.
    segment_parity: ClassVar[SegmentParity] = "any"
    # An engine whose gap can only sit on a site of its own grid sets this: a
    # wire carrying positioned ports that are not all sites of its own count,
    # one port or several, is split so every port sits exactly on one (AK#1511;
    # `split_spans`): at the middle of a short piece of its own for a
    # segment-centre engine, at the knot two pieces share for a knot engine.
    # No engine changes the count to reach a site. The momwire engine sets it
    # per instance, for every solver whose parity is "odd" or "even" (AK#1519).
    splits_wire_at_feed: ClassVar[bool] = False
    # A segment-centre engine whose gap also sits EXACTLY at an interior knot,
    # without a cut, sets this (AK#2397): a knot of the wire's own count is
    # then a site too, so a port there keeps the wire whole and its count, as
    # a NEC-5 deck's knot source does on momwire's NEC-5 drop-in. The middle
    # of an even count is such a knot, so a wire whose ports all sit at its
    # middle keeps an even count too (Steve 12-30). The momwire engine sets it
    # per instance, for the degree-2 B-spline family while feed_break is on
    # (`_knot_sites_for_solver`).
    knot_sites: ClassVar[bool] = False
    # A segment-centre engine that spells a port at an interior knot as
    # momwire's NEC-5 drop-in does sets this (AK#2397 (b), Steve 12-30): the
    # wire is cut at every such knot, on the deck's own segments, and the port
    # is a series node gap at the knot two pieces share — a knot engine's
    # spelling, applied to the knot ports alone. The momwire engine sets it
    # per instance, for the degree-2 B-spline family on a deck read as NEC-5
    # (`_knot_cuts_for_solver`); it then wins over `knot_sites`.
    knot_cuts: ClassVar[bool] = False

    def __init__(self, builder):
        self.builder = builder

    def _refuse_ge_minus_one_contact(self, ground):
        """Refuse a file design whose deck says `GE -1` and has a FREE wire
        end in the ground plane, when this engine applies a ground
        (antennaknobs#1460; the rule is `nec_import.ge_minus_one_contact_refusal`).

        Every engine calls this right after resolving its ground, before any
        binary probe. Catalog designs carry no parsed deck and never refuse.
        """
        deck = getattr(self.builder, "file_deck_parsed", None)
        if deck is None:
            return
        from .nec_import import ge_minus_one_contact_refusal

        message = ge_minus_one_contact_refusal(deck, ground)
        if message is not None:
            raise ValueError(message)

    @staticmethod
    def coerce_n_seg(n_seg: int, parity: SegmentParity) -> int:
        # Floor below the parity step. n_seg=0 is invalid for every engine
        # (momwire divides edge length by it), and even-parity engines need
        # at least 2 segments to host a feed straddling a midpoint.
        if parity == "even":
            n_seg = max(2, n_seg)
            return n_seg + 1 if n_seg % 2 == 1 else n_seg
        if parity == "odd":
            n_seg = max(1, n_seg)
            return n_seg + 1 if n_seg % 2 == 0 else n_seg
        return max(1, n_seg)

    @property
    def advisories(self):
        """AK's own notes on how this engine meshed the design, as
        ``{"category", "text"}``: one per wire it split so the positioned ports
        on it are fed exactly (AK#1511). Empty for an ordinary design, whose
        ports all sit at a wire's middle or on sites of the wire's own count.

        A splitting engine never places a port on a nearest site, so there is
        no offset note here. A design whose wires pass through others
        (`WireSpec.passes_through`) gets one more note, naming each pair
        (`_refuse_or_note_crossings`), and one with a lossy jacket this engine
        solves without its loss gets another (`_jacket_loss_note`)."""
        loss = self._jacket_loss_note()
        site = {"odd": "segment centre", "even": "knot"}.get(self.segment_parity)
        notes = [
            split_note(wire, split.ports, site, split.n_seg)
            for wire, split in (getattr(self, "_split_wires", None) or {}).items()
        ] + list(getattr(self, "_crossing_notes", None) or [])
        return notes + ([] if loss is None else [loss])

    def _jacket_loss_note(self):
        """The advisory for a jacket whose dielectric loss this engine leaves
        out, else None (AK#1997). Here, the card engines': their jacket is
        lossless. The momwire engine has its own."""
        from .engines._nec_wire import jacket_loss_note

        wires = getattr(self, "tups", None)
        if not wires:
            return None
        return jacket_loss_note(wires, self.builder.build_wire_material())

    def _network_as_meshed(self, net):
        """`net` as this engine meshes it (AK#1510, AK#1511), so every reader
        of a split port's position (segment, knot, card, drive point, reducer
        attach) feeds the site the split made, never `at` re-applied to a
        piece. A shallow copy: the builder's network is untouched.

        Each port on a split wire maps to the piece named for it
        (`_piece_name`). On a segment-centre engine the port sits at the MIDDLE
        of that piece. On a knot engine it is the series source at the piece's
        p1 end, the knot it shares with the next piece: the `PortAtVertex`
        NEC-5 serves natively (issue #898), whose source and loads sit at that
        knot as they would at an interior one.

        A port at the WIRE's own end is the exception, and the one AK#1619
        fixed: it keeps that end — arclength 0.0 or 1.0 of the piece that
        bounds it, which both families place exactly — instead of the middle or
        the shared knot, neither of which is where the design put it."""
        pieces = getattr(self, "_split_ports", None)
        at_site = getattr(self, "_split_port_at", None) or {}
        knot_cut = getattr(self, "_knot_cut_ports", None) or {}
        if net is None or not pieces:
            return net

        def meshed_port(name, port):
            piece = pieces.get(name)
            if piece is None:
                return port
            if name in knot_cut:
                return PortAtVertex(wire=piece, end=knot_cut[name])
            frac = at_site.get(name)
            if frac is not None:
                # A port at the WIRE's own end keeps the POSITIONED spelling on
                # BOTH families (AK#1619). A knot engine's `PortAtVertex` is a
                # series EMF at the knot two pieces SHARE; a wire's outer end
                # is no such knot, and asking momwire for a node gap there is
                # refused by name — "wire 0 'start' is not a member of any
                # junction group ... for a feed inside a wire use feeds=". It
                # is also what this port is spelled as when nothing splits the
                # wire, and what `momwire.eznec.serve` hands the solver for
                # every network end (AK#1617).
                return replace(port, wire=piece, at=frac)
            if self.segment_parity == "even":
                return PortAtVertex(wire=piece, end="p1")
            return replace(port, wire=piece, at=None)

        meshed = copy.copy(net)
        meshed.ports = {name: meshed_port(name, p) for name, p in net.ports.items()}
        return meshed

    def _authored_currents(self, currents):
        """One `WireCurrents` per authored ``build_wires()`` entry (AK#1510).
        Every piece of a split wire joins back into that wire, in order, so a
        caller indexing currents by the design's own wires finds each one where
        the design wrote it. The knot at each cut takes the mean of the two
        pieces' end currents, the rule every interior knot follows."""
        owners = getattr(self, "_tup_authored", None)
        # A wire split at its ports (AK#1510) or a graded wire expanded into
        # panels (AK#1803) is the only way an owner repeats.
        if owners is None or len(set(owners)) == len(owners):
            return currents
        out, last = [], None
        for owner, wc in zip(owners, currents, strict=True):
            if owner == last:
                prev = out[-1]
                joint = 0.5 * (prev.knot_currents[-1] + wc.knot_currents[0])
                out[-1] = WireCurrents(
                    knot_positions=np.concatenate(
                        [prev.knot_positions, wc.knot_positions[1:]]
                    ),
                    knot_currents=np.concatenate(
                        [prev.knot_currents[:-1], [joint], wc.knot_currents[1:]]
                    ),
                )
            else:
                out.append(wc)
            last = owner
        return out

    def fed_segments(self):
        """The segment each feed and port sits on, as THIS engine meshes it
        (AK#1456): ``[{"port", "wire", "segments", "length_m", "site"}]``.

        Engines differ here by construction. The parity coercion puts a delta
        gap mid-segment on an odd count (momwire's bs2, PyNEC, NEC-2) and a
        NEC-5 source on the centre knot of an even count, so the house 50 mm
        gap wire is one 50 mm segment on one engine and two 25 mm segments on
        the other. A near-open driving point is sensitive to that size, so a
        row comparing engines records both.

        ``site`` is ``"centre"`` (a gap in the middle of a segment
        ``length_m`` long), ``"knot"`` (a source between two such segments)
        or ``"end"`` (a port at the wire's end: a vertex or end port, or a
        gap port positioned at 0 or 1, AK#1620, whose ``length_m`` is the
        segment it stands at the edge of). ``port`` is the network
        port's name, or None for a legacy ``ex`` feed; ``wire`` indexes the
        engine's coerced wire list, or is None where the engine keeps none.
        A knot record also carries ``length_after_m``, the segment on the
        knot's far side. It equals ``length_m`` except where a wire is split at
        its ports (AK#1510, AK#1511) and the source is the knot two pieces
        share. Read
        from the engine's own coerced wires and its network as meshed, so it
        reports what the engine solves, and it needs no solve."""
        tups = getattr(self, "tups", None)
        if tups is None:
            return []
        return fed_records(
            tups,
            self._network_as_meshed(_builder_network(self.builder)),
            self.segment_parity,
            getattr(self, "_tup_authored", None),
            self.knot_sites,
        )

    def _split_wire(self, t, at_here, parity, taken):
        """Wire entry `t` cut by `split_spans` so every port in `at_here`
        (``[(port name, at)]``, None the middle) is fed exactly (AK#1511),
        recording the split on `_split_wires` and `_split_ports`. Returns the
        pieces in p0 -> p1 order.

        Every piece keeps the wire's orientation and spec, and neighbours meet
        at the same point. The piece a port feeds is named for it
        (`_piece_name`), so the meshed network can point that port at it;
        fillers are unnamed. A legacy ``ex`` on the wire rides on the first fed
        piece: a positioned port only exists in a `build_network()` design,
        where PyNEC and NEC-2 ignore ``ex`` and NEC-5 refuses the mix, and the
        refusal must still see it."""
        wire = as_wire(t)
        refuse_coincident_ports(wire.name, at_here)
        middle = [(port, 0.5 if at is None else float(at)) for port, at in at_here]
        ordered = tuple(sorted(middle, key=lambda p: p[1]))
        plan = split_spans(wire.n_seg, [at for _port, at in ordered], parity)
        # One name per NAMED piece, and the site each port takes on it: the
        # middle (None) for a port the piece is cut around, 0.0 or 1.0 for one
        # at the wire's own end (AK#1619). A piece can carry an end port and a
        # port of its own, so it is named once, for the first port along it,
        # and both ports point at that one name.
        piece_names = [None] * len(plan.spans)
        site = {}
        for j, span in enumerate(plan.spans):
            on_it = [
                (i, frac)
                for i, frac in (
                    (span.p0_port, 0.0),
                    (span.port, None),
                    (span.p1_port, 1.0),
                )
                if i is not None
            ]
            if not on_it:
                continue
            if parity == "even" and span.port is not None and len(on_it) > 1:
                # A knot engine spells a port at a shared knot as a series
                # `PortAtVertex`, and a piece cannot carry one of those AND a
                # gap port — `validate_named_wires_referenced` refuses the pair
                # by name (issues #579, #898). An end port has nowhere else to
                # go, so the port sharing its piece takes the POSITIONED
                # spelling instead, at the same knot: `momwire.eznec.serve`
                # spells EVERY network end that way, and AK#1617 already moved
                # a crowded junction onto it.
                on_it = [(i, 1.0 if i == span.port else frac) for i, frac in on_it]
            piece_names[j] = _piece_name(wire.name, ordered[on_it[0][0]][0], taken)
            for i, frac in on_it:
                site[ordered[i][0]] = (piece_names[j], frac)
        names = tuple(site[port][0] for port, _at in ordered)

        def point(frac):
            if frac == 0.0:
                return wire.p0
            if frac == 1.0:
                return wire.p1
            return tuple(
                float(a + frac * (b - a)) for a, b in zip(wire.p0, wire.p1, strict=True)
            )

        pieces = []
        ex = wire.ex
        for span, name in zip(plan.spans, piece_names, strict=True):
            here, ex = (ex, None) if name is not None else (None, ex)
            p0, p1 = point(span.lo), point(span.hi)
            if isinstance(t, Wire) or len(t) == 6:
                pieces.append(
                    wire._replace(p0=p0, p1=p1, n_seg=span.n_seg, ex=here, name=name)
                )
            else:
                pieces.append((p0, p1, span.n_seg, here, name))
        self._split_wires[wire.name] = WireSplit(
            ports=ordered, pieces=names, plan=plan, n_seg=int(wire.n_seg)
        )
        self._split_ports.update(
            {port: name for (port, _at), name in zip(ordered, names, strict=True)}
        )
        self._split_port_at.update({port: frac for port, (_n, frac) in site.items()})
        _logger.info(
            "%s split wire %r into %d pieces so %s sit(s) exactly on its sites",
            type(self).__name__,
            wire.name,
            len(pieces),
            ", ".join(f"{port!r} at {at:.6g}" for port, at in ordered),
        )
        return pieces

    def _cut_at_knots(self, t, ports, taken):
        """Wire entry `t` cut at the knot of every interior port in `ports`
        (``[(port name, at)]``, every ``at`` a knot of its own count, None the
        middle), as momwire's NEC-5 drop-in cuts it (AK#2397 (b)); the pieces
        in p0 -> p1 order, or None for a wire the cut cannot spell.

        Every piece is an exact run of the wire's own segments, so no segment
        moves. Each interior port is a series `PortAtVertex` at the knot two
        pieces share (`_network_as_meshed`), which momwire serves as a node
        gap, named by the earlier piece's p1 or else the later piece's p0. A
        piece can name it only if it carries nothing else: no port at the
        wire's own end, which keeps its positioned spelling there (AK#1619)
        and cannot share a piece with a vertex port
        (`validate_named_wires_referenced`, issue #898), and no other vertex
        port. Nor may it cross the ground plane (`_cut_plane_z`): the plane
        split keeps a vertex port's piece whole, and momwire refuses a
        polyline through the interface. A knot neither piece can name leaves
        the wire to the old rules."""
        wire = as_wire(t)
        refuse_coincident_ports(wire.name, ports)
        n = int(wire.n_seg)
        placed = sorted(
            ((0.5 if at is None else float(at), name) for name, at in ports),
            key=lambda p: p[0],
        )
        at_p0 = [name for at, name in placed if at == 0.0]
        at_p1 = [name for at, name in placed if at == 1.0]
        inner = [(round(at * n), name) for at, name in placed if 0.0 < at < 1.0]
        bounds = [0, *[k for k, _name in inner], n]
        plane = getattr(self, "_cut_plane_z", None)

        def point(k):
            if k == 0:
                return wire.p0
            if k == n:
                return wire.p1
            return tuple(
                float(a + k / n * (b - a))
                for a, b in zip(wire.p0, wire.p1, strict=True)
            )

        def crosses(j):
            if plane is None:
                return False
            z0 = float(point(bounds[j])[2]) - float(plane)
            z1 = float(point(bounds[j + 1])[2]) - float(plane)
            return (z0 < -1e-6 and z1 > 1e-6) or (z0 > 1e-6 and z1 < -1e-6)

        carries = [[] for _ in range(len(bounds) - 1)]
        carries[0] += at_p0
        carries[-1] += at_p1
        ends = {}
        # Interior port i sits at bounds[i + 1]: piece i's p1 or piece i + 1's p0.
        for i, (_k, name) in enumerate(inner):
            for j, end in ((i, "p1"), (i + 1, "p0")):
                if not carries[j] and not crosses(j):
                    carries[j].append(name)
                    ends[name] = end
                    break
            else:
                return None
        names = [_piece_name(wire.name, on[0], taken) if on else None for on in carries]
        pieces = []
        for (a, b), name in zip(itertools.pairwise(bounds), names, strict=True):
            if isinstance(t, Wire) or len(t) == 6:
                pieces.append(
                    wire._replace(p0=point(a), p1=point(b), n_seg=b - a, name=name)
                )
            else:
                pieces.append((point(a), point(b), b - a, None, name))
        for j, on in enumerate(carries):
            for name in on:
                self._split_ports[name] = names[j]
        for name in at_p0:
            self._split_port_at[name] = 0.0
        for name in at_p1:
            self._split_port_at[name] = 1.0
        self._knot_cut_ports.update(ends)
        _logger.info(
            "%s cut wire %r at knot(s) %s of %d for the NEC-5 node-gap spelling",
            type(self).__name__,
            wire.name,
            ", ".join(str(k) for k, _name in inner),
            n,
        )
        return pieces

    def _parity_exempt_names(self):
        """Wire names exempt from parity coercion even though marked.

        Coercion exists to land a MID-WIRE attachment on a middle segment;
        an engine whose port sits at a wire END (NEC-5's EX-at-knot for
        `PortAtVertex`, issue #898) overrides this to exempt wires whose
        only attachment is such a port — bumping their count would change
        the author's mesh for nothing."""
        return frozenset()

    def _coerce_wire_tuples(self, tups):
        """Returns the input tuples with each n_seg bumped to the engine's
        required parity. Logs once per distinct (n_in, n_out) shift so a
        converge sweep doesn't spam the log per-edge. Reads
        self.segment_parity so subclasses can set it per-instance (e.g.
        MomwireEngine, where the parity depends on the chosen solver).

        Every engine builds its geometry from what this returns, so it is also
        where a wire no engine can mesh is refused, by name, before any engine
        sees it (`refuse_degenerate_segments`): a coordinate or radius that is
        not finite, or a segment under the floor. OpenNEC aborts the process
        on one and PyNEC hangs, so the check runs on every engine, whatever
        its parity, and again on the pieces a split cuts.

        Two wires whose conductors touch anywhere but at a shared end are
        refused here too (`crossing_wire_contacts`), on the wires as authored:
        no engine joins them there, so a drawn X would solve as an unjoined
        crossover on the engines that do not refuse it themselves. A pair in
        which one wire passes through (`WireSpec.passes_through`, or the deck
        card) is solved as drawn instead, and every result carries a note
        naming such pairs (`advisories`)."""
        labels = self._wire_labels(tups)
        refuse_degenerate_segments(tups, labels)
        self._refuse_or_note_crossings(tups, labels)
        parity = self.segment_parity
        if parity == "any":
            return tups
        positions, referenced, gaps, touched = _port_layout(
            getattr(self, "builder", None)
        )
        family = {"odd": "centre", "even": "knot"}.get(parity)
        splits = getattr(self, "splits_wire_at_feed", False)
        # Authored wire name -> WireSplit for each wire split at its ports, port
        # name -> the piece that feeds it, and the authored entry each output
        # entry came from (AK#1510, AK#1511).
        self._split_wires = {}
        self._split_ports = {}
        self._split_port_at = {}
        self._knot_cut_ports = {}
        self._tup_authored = []
        taken = referenced | {as_wire(t).name for t in tups} - {None}
        seen = set()
        out = []
        for index, t in enumerate(tups):
            w = as_wire(t)
            if isinstance(w.n_seg, GradedSegments):
                # Graded wires are structural (no ex/name — the geometry
                # walk enforces it) and carry explicit per-panel counts;
                # parity coercion never applies to them.
                out.append(t)
                self._tup_authored.append(index)
                continue
            # Parity coercion exists to land an engine attachment on a wire's
            # middle segment: a feed's delta gap (odd parity) or an even-parity
            # solver's midpoint. Only wires that HOST an attachment — a legacy
            # EX (``ex``) or a named network port (``name``: feed/load/TL/NT) —
            # need it. Coercing an UNMARKED wire's segment count is gratuitous,
            # and for a deck whose author chose an exact mesh (nec_import) on a
            # tightly-coupled structure like a capacity hat it changes the
            # modeled coupling enough to corrupt the impedance — reactance sign
            # flip on the spiral-hat verticals (issue #450). Preserve unmarked
            # wires' n_seg verbatim; NEC-2 and every momwire basis accept any
            # per-edge count (the count only has to be valid, i.e. ≥ 1).
            # Catalog consequence: a native design whose ``segs_for`` lands an
            # EVEN count on an unfed wire now keeps it (was silently bumped to
            # odd), so its impedance shifts a hair under the odd-parity engines,
            # and a knob move can flip an unfed wire's parity mid-sweep — a
            # ~0.01 Ω wobble, not a bug. Measured design deltas: 0.00 Ω for
            # PyNEC/Sinusoidal/BSpline-d2, 0.05 Ω for the d=1 tent basis.
            marked = (
                w.ex is not None or w.name is not None
            ) and w.name not in self._parity_exempt_names()
            n_new = self.coerce_n_seg(w.n_seg, parity) if marked else max(1, w.n_seg)
            ports_here = gaps.get(w.name) if marked else None
            if (
                getattr(self, "knot_cuts", False)
                and ports_here
                and w.ex is None
                and w.name not in touched
                and knot_ports_only(int(w.n_seg), ports_here)
            ):
                # AK#2397 (b), Steve 12-30: momwire's NEC-5 drop-in cuts the
                # wire at every addressed knot and feeds a node gap there, on
                # the deck's own segments, with feed_break on or off. A wire
                # whose ports are not all knots (or its ends) keeps the
                # segment-centre rules below, and so does the one shape the
                # cut cannot spell (`_cut_at_knots`).
                pieces = self._cut_at_knots(t, ports_here, taken)
                if pieces is not None:
                    self._tup_authored += [index] * len(pieces)
                    out.extend(pieces)
                    continue
            if (
                marked
                and getattr(self, "knot_sites", False)
                and w.ex is None
                and w.name not in touched
                and gaps.get(w.name)
                and all(at is None for _name, at in gaps[w.name])
                and int(w.n_seg) >= 2
                and int(w.n_seg) % 2 == 0
            ):
                # The middle of an even count is a knot, which a `knot_sites`
                # engine feeds exactly, so the wire keeps its count (AK#2397,
                # Steve 12-30). The bump to n + 1 was a re-mesh: on the issue
                # deck it was 5e-4 of the 6.0e-4 left against the NEC-5
                # drop-in with feed_break on. A legacy ``ex`` is excluded: it
                # is no network port and keeps the bump.
                n_new = int(w.n_seg)
            # A wire carrying a positioned port (AK#1469) keeps its authored
            # count: no parity bump, and no re-count to put a port on a site,
            # which moved the impedance whenever some count happened to fit
            # (AK#1511, split-always). When every port on it is already a site
            # of that count (a segment centre, or a knot), the wire stays whole
            # and each port feeds its site. Otherwise an engine that splits cuts
            # the wire so every port on it, one or several, sits exactly on a
            # site; a knot engine then cuts at every port, on a knot or not.
            at_here = positions.get(w.name) if marked else None
            if at_here and family is not None:
                n_new = max(1, int(w.n_seg))
                on_grid = all(
                    on_site(n_new, at, family)
                    or (self.knot_sites and on_site(n_new, at, "knot"))
                    for _name, at in at_here
                )
                if splits and not on_grid:
                    pieces = self._split_wire(t, at_here, parity, taken)
                    self._tup_authored += [index] * len(pieces)
                    out.extend(pieces)
                    continue
            if n_new != w.n_seg and (w.n_seg, n_new) not in seen:
                seen.add((w.n_seg, n_new))
                _logger.info(
                    "%s bumped n_seg=%d → %d for %s parity",
                    type(self).__name__,
                    w.n_seg,
                    n_new,
                    parity,
                )
            # Preserve the entry's original shape: plain tuples stay plain
            # (so tests and shape-sensitive callers see what they passed),
            # Wire entries keep name and spec.
            if isinstance(t, Wire) or len(t) == 6:
                out.append(w._replace(n_seg=n_new))
            elif len(t) == 5:
                out.append((w.p0, w.p1, n_new, w.ex, w.name))
            else:
                out.append((w.p0, w.p1, n_new, w.ex))
            self._tup_authored.append(index)
        if self._split_wires:
            refuse_degenerate_segments(out)
        return out

    def _wire_labels(self, tups):
        """How a refusal names each ``build_wires()`` entry: ``wire <i>``, the
        GW tag too when the design is an opened deck whose wires are these one
        for one, and the wire's own name when it has one.

        An opened deck whose wires were cut where another wire touches them
        (`NecDeck._junction_cuts`) or around a fed segment no longer lines up
        one for one; there each entry is named ``wire tag <t>`` for the deck
        wire it is a piece of, since its position in the cut list is a number
        the user never sees."""
        deck = getattr(getattr(self, "builder", None), "file_deck_parsed", None)
        deck_wires = getattr(deck, "wires", None)
        tags = (
            [w.tag for w in deck_wires]
            if deck_wires is not None and len(deck_wires) == len(tups)
            else None
        )
        if deck_wires is not None and tags is None:
            return _PieceLabels(tups, deck_wires)
        labels = []
        for i, t in enumerate(tups):
            name = as_wire(t).name
            label = f"wire {i + 1}"
            if tags is not None:
                label += f" (tag {tags[i]})"
            if name:
                label += f" {name!r}"
            labels.append(label)
        return labels

    def _refuse_or_note_crossings(self, tups, labels):
        """Refuse the first pair of wires that touch where no engine joins
        them and neither passes through; keep the note `advisories` serves
        naming every pair one of them does pass through."""
        allowed, refused = split_crossings(tups, labels, self._default_wire_radius())
        if refused is not None:
            raise ValueError(refused.sentence)
        note = unjoined_crossings_note(allowed)
        self._crossing_notes = [] if note is None else [note]

    def _default_wire_radius(self):
        """The radius a spec-less ``build_wires()`` entry gets from the design:
        its ``build_wire_material()`` radius, else the house 0.5 mm. The slot's
        wire-radius field is an engine option and is not read here, so the
        geometry checks judge one design the same way on every engine."""
        from .engines._nec_wire import AUTO_WIRE_RADIUS

        material = getattr(getattr(self, "builder", None), "build_wire_material", None)
        spec = material() if callable(material) else None
        radius = getattr(spec, "radius", None)
        return AUTO_WIRE_RADIUS if radius is None else float(radius)

    @abstractmethod
    def impedance(self): ...

    @abstractmethod
    def impedance_sweep(self, freqs): ...

    def far_field(self, *, n_theta, n_phi, del_theta, del_phi):
        raise NotImplementedError(
            f"{type(self).__name__} does not support far-field computation"
        )

    def current_distribution(self):
        """Return list[WireCurrents] at the builder's frequency."""
        raise NotImplementedError(f"{type(self).__name__} does not expose currents yet")
