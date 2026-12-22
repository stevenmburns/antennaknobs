"""`wire_grid` / `join_crossings` (AK#2451): a design states per crossing
whether it is a junction, and the helper spells that as coincident wire ends
(joined) or `passes_through` (unjoined). The refusal stays the default: the
same lines drawn without the helper are still refused by name.

All geometry below is invented for the test: a 3 x 3 mesh, 0.25 m pitch, under
a 146 MHz dipole.
"""

from __future__ import annotations

import itertools
from types import MappingProxyType

import pytest

from antennaknobs import AntennaBuilder, join_crossings, wire_grid
from antennaknobs.file_designs import builder_from_text
from antennaknobs.nec_export import export_nec
from antennaknobs.wire_catalog import (
    PASSES_THROUGH_CARD,
    Wire,
    WireSpec,
    split_crossings,
)

R = 0.001
SPEC = WireSpec(radius=R)
THROUGH = WireSpec(radius=R, passes_through=True)
XS = YS = (0.0, 0.25, 0.5, 0.75)
N_LINE = 6  # segments per whole grid line: 2 per cell edge
DIPOLE = Wire((0.375, -0.14, 0.25), (0.375, 0.89, 0.25), 21, ex=1 + 0j)


def _labels(tups):
    return [f"wire {i + 1}" for i in range(len(tups))]


def _nodes(wires):
    return {tuple(p) for w in wires for p in (w.p0, w.p1)}


def _lines(x_spec=SPEC, y_spec=SPEC, rim_spec=None):
    """The grid's eight whole lines, as a hand-written design draws them."""
    rim = rim_spec or x_spec
    xl = [
        Wire(
            (x, YS[0], 0.0),
            (x, YS[-1], 0.0),
            N_LINE,
            spec=rim if x in (XS[0], XS[-1]) else x_spec,
        )
        for x in XS
    ]
    yl = [Wire((XS[0], y, 0.0), (XS[-1], y, 0.0), N_LINE, spec=y_spec) for y in YS]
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


# --------------------------------------------------------------------------
# the shape the helper returns
# --------------------------------------------------------------------------


def test_a_joined_3x3_mesh_is_its_unit_cell_edges():
    grid = wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC)
    assert len(grid) == 24
    assert len(_nodes(grid)) == 16
    # Every node is a junction of the edges that meet there: 4 at the 4
    # interior nodes, 3 on the 8 rim nodes, 2 at the 4 corners.
    degree = {}
    for w in grid:
        for p in (w.p0, w.p1):
            degree[p] = degree.get(p, 0) + 1
    assert sorted(degree.values()) == [2] * 4 + [3] * 8 + [4] * 4
    assert {w.n_seg for w in grid} == {2}
    assert grid == _hand_split()
    allowed, refused = split_crossings(grid, _labels(grid), R)
    assert allowed == [] and refused is None


def test_the_helper_splits_where_the_lines_cross_exactly():
    """Axis-aligned lines are cut at their own coordinates, bitwise, not at a
    computed fraction (0.25 is not 0.25000000000000006)."""
    grid = join_crossings(_lines())
    xs = {p[0] for p in _nodes(grid)}
    ys = {p[1] for p in _nodes(grid)}
    assert xs == set(XS) and ys == set(YS)


def test_the_design_density_is_kept_on_every_piece():
    grid = wire_grid(XS, YS)
    assert {w.n_seg for w in grid} == {None}


def test_an_integer_count_is_shared_out_by_length():
    """Lines cut at 0.1 of their length: 10 segments go 1 + 9."""
    a = Wire((0.0, -0.1, 0.0), (0.0, 0.9, 0.0), 10, spec=SPEC)
    b = Wire((-0.5, 0.0, 0.0), (0.5, 0.0, 0.0), 10, spec=SPEC)
    out = join_crossings([a, b])
    assert [(w.p0, w.p1, w.n_seg) for w in out] == [
        ((0.0, -0.1, 0.0), (0.0, 0.0, 0.0), 1),
        ((0.0, 0.0, 0.0), (0.0, 0.9, 0.0), 9),
        ((-0.5, 0.0, 0.0), (0.0, 0.0, 0.0), 5),
        ((0.0, 0.0, 0.0), (0.5, 0.0, 0.0), 5),
    ]


def test_three_lines_through_one_point_share_one_node():
    lines = [
        Wire((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), 8, spec=SPEC),
        Wire((0.0, -1.0, 0.0), (0.0, 1.0, 0.0), 8, spec=SPEC),
        Wire((-1.0, -1.0, 0.0), (1.0, 1.0, 0.0), 8, spec=SPEC),
    ]
    out = join_crossings(lines)
    assert len(out) == 6
    assert len(_nodes(out)) == 7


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


# --------------------------------------------------------------------------
# unjoined crossings: passes_through, not a cut
# --------------------------------------------------------------------------


def test_join_false_marks_one_wire_of_every_crossing():
    grid = wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC, join=False)
    # Nothing is cut; the y-lines pass through, and so do the two rim x-lines,
    # whose middles the y-lines' ends touch (a T is a crossing too).
    assert grid == _lines(x_spec=SPEC, y_spec=THROUGH, rim_spec=THROUGH)
    allowed, refused = split_crossings(grid, _labels(grid), R)
    assert refused is None and len(allowed) == 4 + 8


def test_a_rule_joins_some_crossings_and_not_others():
    """Join everything but the two interior crossings on x = 0.25: that line
    passes over them uncut, and the y-line piece under each is marked."""

    def join(i, j, p):
        return not (p[0] == 0.25 and p[1] in (0.25, 0.5))

    grid = wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC, join=join)
    through = [w for w in grid if w.spec.passes_through]
    assert [(w.p0, w.p1) for w in through] == [
        ((0.0, 0.25, 0.0), (0.5, 0.25, 0.0)),
        ((0.0, 0.5, 0.0), (0.5, 0.5, 0.0)),
    ]
    assert Wire((0.25, 0.0, 0.0), (0.25, 0.75, 0.0), N_LINE, spec=SPEC) in grid
    assert len(_nodes(grid)) == 14
    assert split_crossings(grid, _labels(grid), R)[1] is None


def test_an_unjoined_crossing_on_a_wire_without_a_spec_is_refused_by_name():
    with pytest.raises(ValueError, match=r"has no spec: give it one"):
        wire_grid(XS, YS, n_seg=N_LINE, join=False)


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
    [({"ex": 1 + 0j}, "an excitation"), ({"name": "bar"}, "a name")],
)
def test_a_cut_wire_may_not_carry_a_feed_or_a_name(field, words):
    lines = _lines()
    lines[0] = lines[0]._replace(**field)
    with pytest.raises(ValueError, match=rf"^wire 1.* carries {words}"):
        join_crossings(lines)


# --------------------------------------------------------------------------
# the solve: the helper's spelling IS the hand spelling
# --------------------------------------------------------------------------


def test_joined_solves_as_the_hand_split_grid():
    helped = _z(_builder(wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC)))
    hand = _z(_builder(_hand_split()))
    assert abs(helped - hand) <= 1e-10 * abs(hand), (helped, hand)


def test_unjoined_solves_as_the_hand_flagged_lines():
    helped = _z(_builder(wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC, join=False)))
    hand = _z(_builder(_lines(y_spec=THROUGH, rim_spec=THROUGH)))
    assert abs(helped - hand) <= 1e-10 * abs(hand), (helped, hand)


def test_joined_and_unjoined_are_different_antennas():
    """The two branches really ran: a screen of junctions is not a screen
    of crossovers."""
    joined = _z(_builder(wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC)))
    unjoined = _z(_builder(wire_grid(XS, YS, n_seg=N_LINE, spec=SPEC, join=False)))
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


@pytest.mark.parametrize(("n_line", "join"), [(N_LINE, True), (5, _rim)])
def test_the_nec_export_reopens_as_the_same_grid(n_line, join):
    """The deck keeps every piece, count and passes_through flag, so it
    reopens as the grid it was written from.

    Z agrees to the design-versus-deck source offset, not to 1e-10: the bare
    dipole with no screen moves the same few hundredths of an ohm on this
    round trip (measured 12-22: 83.555+49.824j against 83.548+49.797j).

    The unjoined case keeps its crossings off segment ends (5 segments on a
    0.75 m line): where an unjoined crossing falls on segment ends of BOTH
    wires, the deck importer joins it as NEC would, card or not."""
    from antennaknobs.wire_catalog import as_wire

    grid = wire_grid(XS, YS, n_seg=n_line, spec=SPEC, join=join)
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
