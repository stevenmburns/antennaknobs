"""`wire_grid` / `join_crossings` (AK#2451): a design states per crossing
whether it is a junction, and the helper spells that as coincident wire ends
(joined) or `passes_through` (unjoined). The refusal stays the default: the
same lines drawn without the helper are still refused by name.

All geometry below is invented for the test: a 3 x 3 mesh, 0.25 m pitch, under
a 146 MHz dipole, and a few small sets of crossing wires.
"""

from __future__ import annotations

import itertools
import math
import warnings
from types import MappingProxyType

import pytest

from antennaknobs import AntennaBuilder, join_crossings, wire_grid
from antennaknobs.file_designs import builder_from_text
from antennaknobs.nec_export import export_nec
from antennaknobs.wire_catalog import (
    PASSES_THROUGH_CARD,
    Wire,
    WireSpec,
    as_wire,
    split_crossings,
)
from antennaknobs.wire_grid import UnjoinedOnSegmentEnds

R = 0.001
SPEC = WireSpec(radius=R)
THROUGH = WireSpec(radius=R, passes_through=True)
XS = YS = (0.0, 0.25, 0.5, 0.75)
N_LINE = 6  # segments per whole grid line: 2 per cell edge, on every crossing
N_ODD = 5  # 0.15 m segments: the interior crossings fall mid-segment
DIPOLE = Wire((0.375, -0.14, 0.25), (0.375, 0.89, 0.25), 21, ex=1 + 0j)
ORIGIN = (0.0, 0.0, 0.0)


def _labels(tups):
    return [f"wire {i + 1}" for i in range(len(tups))]


def _nodes(wires):
    return {tuple(p) for w in wires for p in (w.p0, w.p1)}


def _degree(wires):
    out = {}
    for w in wires:
        for p in (w.p0, w.p1):
            out[tuple(p)] = out.get(tuple(p), 0) + 1
    return out


def _lines(n=N_LINE, x_spec=SPEC, y_spec=SPEC, rim_spec=None):
    """The grid's eight whole lines, as a hand-written design draws them."""
    rim = rim_spec or x_spec
    xl = [
        Wire(
            (x, YS[0], 0.0),
            (x, YS[-1], 0.0),
            n,
            spec=rim if x in (XS[0], XS[-1]) else x_spec,
        )
        for x in XS
    ]
    yl = [Wire((XS[0], y, 0.0), (XS[-1], y, 0.0), n, spec=y_spec) for y in YS]
    return xl + yl


def _hand_split():
    """The same grid split by hand into unit cell edges, in the helper's order."""
    out = [
        Wire((x, a, 0.0), (x, b, 0.0), 2, spec=SPEC)
        for x in XS
        for a, b in itertools.pairwise(YS)
    ]
    out += [
        Wire((a, y, 0.0), (b, y, 0.0), 2, spec=SPEC)
        for y in YS
        for a, b in itertools.pairwise(XS)
    ]
    return out


class _Screen(AntennaBuilder):
    """A dipole over a wire screen; the screen is whatever a test hands it."""

    label = "screen"
    default_params = MappingProxyType({"freq": 146.0})
    screen: tuple = ()

    def build_wires(self):
        return [DIPOLE, *self.screen]

    def build_wire_material(self):
        return SPEC


def _builder(screen):
    return type("_S", (_Screen,), {"screen": tuple(screen)})()


def _z(builder):
    from antennaknobs.engines.momwire import MomwireEngine

    return complex(MomwireEngine(builder, ground=None).impedance()[0])


def _quiet(fn, *args, **kwargs):
    """Call ``fn`` with `UnjoinedOnSegmentEnds` an error: a test that means
    no crossing on segment ends of both wires says so."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", UnjoinedOnSegmentEnds)
        return fn(*args, **kwargs)


# --------------------------------------------------------------------------
# the shape the helper returns
# --------------------------------------------------------------------------


def test_a_joined_3x3_mesh_is_its_unit_cell_edges():
    """Against `_hand_split`, built without the helper."""
    grid = wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC)
    assert len(grid) == 24
    assert len(_nodes(grid)) == 16
    # 4 at the 4 interior nodes, 3 on the 8 rim nodes, 2 at the 4 corners.
    assert sorted(_degree(grid).values()) == [2] * 4 + [3] * 8 + [4] * 4
    assert {w.n_seg for w in grid} == {2}
    assert grid == _hand_split()
    allowed, refused = split_crossings(grid, _labels(grid), R)
    assert allowed == [] and refused is None


def test_the_helper_splits_where_the_lines_cross_exactly():
    """Axis-aligned lines are cut at their own coordinates, bitwise, not at a
    computed fraction (0.25 is not 0.25000000000000006)."""
    grid = join_crossings(_lines())
    assert {p[0] for p in _nodes(grid)} == set(XS)
    assert {p[1] for p in _nodes(grid)} == set(YS)


def test_the_design_density_is_kept_on_every_piece():
    assert {w.n_seg for w in wire_grid(XS, YS)} == {None}


def test_an_integer_count_is_shared_out_by_length():
    """Lines cut at 0.1 of their length: 10 segments go 1 + 9."""
    a = Wire((0.0, -0.1, 0.0), (0.0, 0.9, 0.0), 10, spec=SPEC)
    b = Wire((-0.5, 0.0, 0.0), (0.5, 0.0, 0.0), 10, spec=SPEC)
    out = join_crossings([a, b])
    assert [(w.p0, w.p1, w.n_seg) for w in out] == [
        ((0.0, -0.1, 0.0), ORIGIN, 1),
        (ORIGIN, (0.0, 0.9, 0.0), 9),
        ((-0.5, 0.0, 0.0), ORIGIN, 5),
        (ORIGIN, (0.5, 0.0, 0.0), 5),
    ]


@pytest.mark.parametrize(
    ("xs", "n", "want"),
    [
        ((0.0, 0.25, 0.5, 0.75, 1.0), 10, [3, 3, 2, 2]),  # 2.5 each
        ((0.0, 0.25, 0.5, 0.75), 5, [2, 2, 1]),  # 1.67 each
        ((0.0, 0.1, 0.5, 1.0), 7, [1, 3, 3]),  # 0.7, 2.8, 3.5
    ],
)
def test_a_count_that_does_not_divide_is_conserved(xs, n, want):
    """Largest remainder: every line keeps exactly the count it was given,
    where rounding each share would give 8 for 10 or 6 for 5."""
    grid = wire_grid(xs, (0.0, 1.0), n_seg=n, spec=SPEC)
    rows = [w for w in grid if w.p0[1] == w.p1[1]]
    for y in (0.0, 1.0):
        assert [w.n_seg for w in rows if w.p0[1] == y] == want
    columns = [w for w in grid if w.p0[0] == w.p1[0]]
    assert {w.n_seg for w in columns} == {n}  # not cut: ends on the rows


def test_fewer_segments_than_pieces_is_refused_by_name():
    with pytest.raises(
        ValueError, match=r"^wire 5 carries 2 segments, fewer than its 3 pieces"
    ):
        wire_grid(XS, (0.0, 1.0), n_seg=2, spec=SPEC)


def test_three_lines_through_one_point_share_one_node():
    lines = [
        Wire((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), 8, spec=SPEC),
        Wire((0.0, -1.0, 0.0), (0.0, 1.0, 0.0), 8, spec=SPEC),
        Wire((-1.0, -1.0, 0.0), (1.0, 1.0, 0.0), 8, spec=SPEC),
    ]
    out = join_crossings(lines)
    assert len(out) == 6
    assert _degree(out)[ORIGIN] == 6


def test_three_nearly_concurrent_lines_share_one_node():
    """Crossings 0.4 mm apart, inside the 2 mm reach: one node, not a sliver
    triangle the crossing check would refuse."""
    lines = [
        Wire((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), 8, spec=SPEC),
        Wire((0.0, -1.0, 0.0), (0.0, 1.0, 0.0), 8, spec=SPEC),
        Wire((-1.0, -1.0004, 0.0), (1.0, 0.9996, 0.0), 8, spec=SPEC),
    ]
    out = join_crossings(lines)
    assert len(out) == 6
    assert _degree(out)[ORIGIN] == 6


def test_lines_with_no_constant_coordinate_meet_at_the_midpoint():
    a = Wire((0.0, 0.0, 0.0), (1.0, 1.0, 1.0), 8, spec=SPEC)
    b = Wire((1.0, 0.0, 0.0), (0.0, 1.0, 1.0), 8, spec=SPEC)
    out = join_crossings([a, b])
    assert len(out) == 4
    ((node, degree),) = [(p, d) for p, d in _degree(out).items() if d == 4]
    assert math.dist(node, (0.5, 0.5, 0.5)) < 1e-12, node
    assert [w.n_seg for w in out] == [4, 4, 4, 4]
    assert split_crossings(out, _labels(out), R)[1] is None


def test_a_stem_that_overshoots_its_bar_is_a_t():
    """0.2 mm past the bar, inside the reach: the stem's end is the node and
    only the bar is cut, so no 0.2 mm piece is made."""
    stem = Wire((0.0, -1.0, 0.0), (0.0, 0.0002, 0.0), 10, spec=SPEC)
    bar = Wire((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), 10, spec=SPEC)
    out = join_crossings([stem, bar])
    assert out[0] is stem
    assert [(w.p0, w.p1, w.n_seg) for w in out[1:]] == [
        ((-1.0, 0.0, 0.0), (0.0, 0.0002, 0.0), 5),
        ((0.0, 0.0002, 0.0), (1.0, 0.0, 0.0), 5),
    ]


def test_two_junctions_too_close_to_be_two_are_refused_by_name():
    bar = Wire((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), 10, spec=SPEC)
    cross = Wire((0.0, -1.0, 0.0), (0.0, 1.0, 0.0), 10, spec=SPEC)
    stem = Wire((0.0015, 0.0, 0.0), (0.3, 0.5, 0.0), 10, spec=SPEC)
    with pytest.raises(ValueError, match=r"shorter than the 2 mm reach"):
        join_crossings([bar, cross, stem])


def test_a_spec_rides_on_every_piece():
    jacket = WireSpec(
        radius=R, conductivity=5.8e7, insulation_radius=2e-3, insulation_eps_r=3.5
    )
    grid = wire_grid(XS, YS, n_seg=N_LINE, spec=jacket)
    assert {w.spec for w in grid} == {jacket}


def test_a_line_that_is_not_cut_comes_back_unchanged():
    feed = Wire((5.0, 0.0, 0.0), (5.0, 1.0, 0.0), 11, ex=1 + 0j, name="feed")
    out = join_crossings([*_lines(), feed])
    assert out[-1] is feed


def test_wire_grid_sorts_its_lines():
    assert wire_grid(
        (0.5, 0.0, 0.75, 0.25), (0.75, 0.25, 0.0, 0.5), n_seg=N_LINE, spec=SPEC
    ) == (_hand_split())


def test_wire_grid_refuses_coincident_lines_by_name():
    with pytest.raises(
        ValueError, match=r"^wire grid lines at x = 0 and x = 0 are 0 mm"
    ):
        wire_grid((0.0, 0.0, 1.0), YS, spec=SPEC)
    with pytest.raises(ValueError, match=r"y = 0.25 and y = 0.2505 are 0.5 mm apart"):
        wire_grid(XS, (0.0, 0.25, 0.2505, 0.75), spec=SPEC)


def test_a_refusal_after_cutting_names_the_callers_wire():
    """A stub whose end touches the bar's end without meeting it: the check
    names the bar's piece by the caller's numbering."""
    bar = Wire((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), 10, spec=SPEC)
    cross = Wire((0.0, -1.0, 0.0), (0.0, 1.0, 0.0), 10, spec=SPEC)
    stub = Wire((1.0005, 0.0, 0.0), (1.0005, 0.5, 0.0), 5, spec=SPEC)
    with pytest.raises(
        ValueError, match=r"^wire 1 \(piece 2 of 2\)'s end p1 and wire 3's end p0"
    ):
        join_crossings([bar, cross, stub])


# --------------------------------------------------------------------------
# unjoined crossings: passes_through, not a cut
# --------------------------------------------------------------------------


def test_join_false_marks_one_wire_of_every_crossing():
    grid = _quiet(wire_grid, XS, YS, n_seg=N_ODD, spec=SPEC, join=False)
    # Nothing is cut; the y-lines pass through, and so do the two rim x-lines,
    # whose middles the y-lines' ends touch (a T is a crossing too).
    assert grid == _lines(n=N_ODD, y_spec=THROUGH, rim_spec=THROUGH)
    allowed, refused = split_crossings(grid, _labels(grid), R)
    assert refused is None and len(allowed) == 4 + 8


def test_an_unjoined_crossing_on_segment_ends_of_both_wires_warns():
    """6 segments a line put every crossing on a segment end of both: the
    deck written for it would reopen joined there."""
    with pytest.warns(UnjoinedOnSegmentEnds, match=r"falls on a segment end of both"):
        wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC, join=False)


def test_a_rule_joins_some_crossings_and_not_others():
    """Join everything but the two interior crossings on x = 0.25: that line
    passes over them uncut, and the y-line piece under each is marked."""

    def join(i, j, p):
        return not (p[0] == 0.25 and p[1] in (0.25, 0.5))

    with pytest.warns(UnjoinedOnSegmentEnds):  # 0.125 m segments
        grid = wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC, join=join)
    through = [w for w in grid if w.spec.passes_through]
    assert [(w.p0, w.p1) for w in through] == [
        ((0.0, 0.25, 0.0), (0.5, 0.25, 0.0)),
        ((0.0, 0.5, 0.0), (0.5, 0.5, 0.0)),
    ]
    assert Wire((0.25, 0.0, 0.0), (0.25, 0.75, 0.0), N_LINE, spec=SPEC) in grid
    assert len(_nodes(grid)) == 14
    assert split_crossings(grid, _labels(grid), R)[1] is None


def test_the_wire_with_a_spec_is_the_one_marked():
    with_spec = Wire((-0.5, 0.0, 0.0), (0.5, 0.0, 0.0), 5, spec=SPEC)
    without = Wire((0.0, -0.5, 0.0), (0.0, 0.5, 0.0), 5)
    out = _quiet(join_crossings, [with_spec, without], join=False)
    assert out == [with_spec._replace(spec=THROUGH), without]


def test_an_unjoined_crossing_on_wires_without_a_spec_is_refused_by_name():
    with pytest.raises(ValueError, match=r"neither has a spec: give one of them"):
        wire_grid(XS, YS, n_seg=N_ODD, join=False)


def test_unjoined_where_another_junction_joins_them_anyway_is_refused():
    lines = [
        Wire((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), 8, spec=SPEC),
        Wire((0.0, -1.0, 0.0), (0.0, 1.0, 0.0), 8, spec=SPEC),
        Wire((-1.0, -1.0, 0.0), (1.0, 1.0, 0.0), 8, spec=SPEC),
    ]
    with pytest.raises(ValueError, match=r"which joins them too"):
        join_crossings(lines, join=lambda i, j, p: (i, j) != (0, 1))


@pytest.mark.parametrize(
    ("field", "words"),
    [
        ({"ex": 1 + 0j}, "an excitation"),
        ({"name": "bar"}, "a name"),
        ({"spec": THROUGH}, "passes_through=True, which would let its pieces"),
    ],
)
def test_a_cut_wire_may_not_carry_a_feed_a_name_or_a_pass(field, words):
    lines = _lines()
    lines[0] = lines[0]._replace(**field)
    with pytest.raises(ValueError, match=rf"^wire 1.* carries {words}"):
        join_crossings(lines)


# --------------------------------------------------------------------------
# the solve: the helper's spelling IS the hand spelling
# --------------------------------------------------------------------------


def test_joined_solves_as_the_hand_split_grid_in_another_order():
    """The shape tests show the pieces equal `_hand_split`; this solves the
    hand split listed in REVERSE wire order, so the agreement is not one list
    solved twice."""
    helped = _z(_builder(wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC)))
    hand = _z(_builder(_hand_split()[::-1]))
    assert abs(helped - hand) <= 1e-10 * abs(hand), (helped, hand)


def test_unjoined_solves_as_the_hand_flagged_lines():
    """Crossings mid-segment (5 segments a line), the case a deck keeps.

    Same wire order on purpose: with conductors passing through each other
    the solve is order-sensitive at the 1e-6 level (measured 12-22: the hand
    list reversed moves Z by 5e-5 ohm, 6e-7 relative), where the joined
    screen agrees reversed to 1e-10. The helper's list equals the hand list
    (`test_join_false_marks_one_wire_of_every_crossing`)."""
    helped = _z(_builder(_quiet(wire_grid, XS, YS, n_seg=N_ODD, spec=SPEC, join=False)))
    hand = _z(_builder(_lines(n=N_ODD, y_spec=THROUGH, rim_spec=THROUGH)))
    assert abs(helped - hand) <= 1e-10 * abs(hand), (helped, hand)


def test_joined_and_unjoined_are_different_antennas():
    """The two branches really ran: a screen of junctions is not a screen
    of crossovers."""
    joined = _z(_builder(wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC)))
    unjoined = _z(
        _builder(_quiet(wire_grid, XS, YS, n_seg=N_ODD, spec=SPEC, join=False))
    )
    assert abs(joined - unjoined) > 1.0, (joined, unjoined)


def test_without_the_helper_the_crossing_is_still_refused():
    from antennaknobs.engines.momwire import MomwireEngine

    with pytest.raises(
        ValueError, match=r"^wire 7's end p0 touches wire 2 at \(0, 0\.25, 0\) m"
    ):
        MomwireEngine(_builder(_lines()), ground=None)


def _rim(i, j, p):
    """Join the rim's T's, leave the four interior crossings unjoined."""
    return p[0] in (XS[0], XS[-1]) or p[1] in (YS[0], YS[-1])


@pytest.mark.parametrize(("n_line", "join"), [(N_LINE, True), (N_ODD, _rim)])
def test_the_nec_export_reopens_as_the_same_grid(n_line, join):
    """The deck keeps every piece, count and passes_through flag, so it
    reopens as the grid it was written from.

    Z agrees to the design-versus-deck source offset, not to 1e-10: the bare
    dipole with no screen moves the same few hundredths of an ohm on this
    round trip (measured 12-22: 83.555+49.824j against 83.548+49.797j).

    The unjoined case keeps its crossings off segment ends (5 segments on a
    0.75 m line): where an unjoined crossing falls on segment ends of BOTH
    wires, the deck importer joins it as NEC would, card or not, and the
    helper warns (`UnjoinedOnSegmentEnds`)."""
    grid = _quiet(wire_grid, XS, YS, n_seg=n_line, spec=SPEC, join=join)
    builder = _builder(grid)
    deck = export_nec(builder, ground=None)
    assert (PASSES_THROUGH_CARD in deck) is (join is not True)
    reopened = builder_from_text("grid.nec", deck)()
    back = [as_wire(t) for t in reopened.build_wires()][1:]
    assert [(w.p0, w.p1, w.n_seg, w.spec.passes_through) for w in back] == [
        (w.p0, w.p1, w.n_seg, w.spec.passes_through) for w in grid
    ]
    z, z2 = _z(builder), _z(reopened)
    assert abs(z - z2) <= 1e-3 * abs(z), (z, z2)


# --------------------------------------------------------------------------
# the issue's gate: elt_whip's hand mesh, rebuilt from whole lines
# --------------------------------------------------------------------------


def _elt_lines(b):
    """`elt_whip`'s square ground mesh as WHOLE straight lines: every column
    and row of the grid spanning its outline, the fine mesh's two lines each
    way at half pitch, and each centre line under post feet as three lines
    (its middle is meshed at the feet's finer density, which no proportional
    share of one whole line reproduces). The posts' feet cut it as T's."""
    from antennaknobs.designs.verticals import elt_whip

    h, p, s = b.height, b.grid_pitch, 2
    n = max(2, round(b.plane_radius / p))
    extent = elt_whip._circle_extent if b.symmetric else elt_whip._column_extent
    ecol = [extent(i, n) for i in range(n + 1)]

    def row_extent(j):
        return max((i for i in range(n + 1) if ecol[i] >= j), default=0)

    def fine(k):
        return math.copysign(p, k) if abs(k) == s else k * p / s

    seg = min(max(1e-6, b.cage_radius), p / s)
    feet = [
        (float(w.p0[0]), float(w.p0[1]))
        for w in map(as_wire, b.build_wires())
        if w.name and w.name.startswith("post")
    ]
    on_axis = {
        True: sorted({fx for fx, fy in feet if fy == 0.0}),
        False: sorted({fy for fx, fy in feet if fx == 0.0}),
    }

    def family(k, along_x):
        e = row_extent(abs(k)) if along_x else ecol[abs(k)]
        per = s if abs(k) <= 1 else 1

        def pt(t):
            return (t, k * p, h) if along_x else (k * p, t, h)

        fs = on_axis[along_x]
        if e == 0:
            return []
        if k == 0 and fs:
            knots = sorted({fine(m) for m in range(-s, s + 1)} | set(fs))
            middle = sum(
                max(1, round((bb - aa) / seg)) for aa, bb in itertools.pairwise(knots)
            )
            return [
                Wire(pt(-e * p), pt(-p), per * (e - 1)),
                Wire(pt(-p), pt(p), middle),
                Wire(pt(p), pt(e * p), per * (e - 1)),
            ]
        return [Wire(pt(-e * p), pt(e * p), per * 2 * e)]

    lines = [w for i in range(-n, n + 1) for w in family(i, along_x=False)]
    lines += [w for j in range(-n, n + 1) for w in family(j, along_x=True)]
    for u in (-1, 1):
        lines.append(Wire((fine(u), -p, h), (fine(u), p, h), 2 * s))
        lines.append(Wire((-p, fine(u), h), (p, fine(u), h), 2 * s))
    return lines


@pytest.mark.parametrize(
    "params", [{}, {"symmetric": True, "num_posts": 4}], ids=["deck", "sym4"]
)
def test_elt_whips_ground_mesh_is_its_lines_joined(params):
    """The helper rebuilds the design's 3,734 (sym4: 3,520) hand-emitted cell
    edges bit-exactly, coordinates and segment counts, from about a hundred
    whole lines plus the design's own posts, feed and cage, which come back
    unchanged. Only the ORDER differs (line by line, not the design's
    columns-then-rows-then-fine-mesh), and so do the wire numbers a refusal
    or a deck's tags would name; the design keeps its own spelling.
    The hex6 form is a triangular lattice with split radials, not attempted."""
    from collections import Counter

    from antennaknobs.designs.verticals import elt_whip

    b = elt_whip.Builder(params={**elt_whip.Builder.default_params, **params})
    h = b.height
    ws = [as_wire(t) for t in b.build_wires()]

    def flat(w):
        return float(w.p0[2]) == h and float(w.p1[2]) == h

    ground = [w for w in ws if flat(w)]
    rest = [w for w in ws if not flat(w)]
    out = join_crossings(_elt_lines(b) + rest, default_radius=b.wire_radius)

    def key(w):
        return (tuple(map(float, w.p0)), tuple(map(float, w.p1)), w.n_seg)

    assert Counter(map(key, filter(flat, out))) == Counter(map(key, ground))
    assert [w for w in out if not flat(w)] == rest
