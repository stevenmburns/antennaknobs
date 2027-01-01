"""AK#2494: the crossing check judges a straight run of wires, joined end to
end, as the one wire it is.

A taper or a split puts a short piece at a joint. The next piece shares no end
with the joint's other wire, but near the joint the two conductors overlap just
as the whole wires would, and that contact is the junction's own. The tests
after the first section hold the other side: splitting a wire must never hide a
contact the whole wire has. All geometry is invented.
"""

from __future__ import annotations

import itertools
import math
import random

import pytest

from antennaknobs.file_designs import builder_from_text
from antennaknobs.wire_catalog import (
    Wire,
    WireSpec,
    crossing_wires_refusal,
    touching_pairs,
)
from antennaknobs.wire_grid import join_crossings

R = 0.01
O = (0.0, 0.0, 0.0)


def _wire(a, b, r=R):
    return Wire(a, b, 3, spec=WireSpec(radius=r))


def _run(a, b, cuts=(), r=R):
    """The wire ``a``-``b`` as pieces cut at ``cuts`` metres from ``a``; ``r``
    is one radius or one per piece."""
    length = math.dist(a, b)
    knots = [
        a,
        *(
            tuple(p + (q - p) * c / length for p, q in zip(a, b, strict=True))
            for c in cuts
        ),
        b,
    ]
    radii = r if isinstance(r, (list, tuple)) else [r] * (len(knots) - 1)
    return [
        _wire(p, q, x)
        for (p, q), x in zip(itertools.pairwise(knots), radii, strict=True)
    ]


def _pairs(wires):
    return [(c.i, c.j) for c in touching_pairs(wires, R)]


def _refused(wires):
    """Judged in both wire orders and with every wire reversed."""
    flipped = [w._replace(p0=w.p1, p1=w.p0) for w in wires]
    got = {
        crossing_wires_refusal(ws, [f"wire {i}" for i in range(len(ws))], R) is None
        for ws in (wires, wires[::-1], flipped)
    }
    assert len(got) == 1, "the answer depends on how the wires are listed"
    return not got.pop()


BAR = _wire((0.0, -5.0, 0.0), O)
V_END = (1.71, -4.70, 0.0)


# --------------------------------------------------------------------------
# a joint stays a joint when a wire at it is written as several
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "wires",
    [
        pytest.param([BAR, *_run(O, V_END, [0.04])], id="acute, first 4 cm"),
        pytest.param([BAR, *_run(O, (5.0, 0.0, 0.0), [0.015])], id="right angle"),
        pytest.param(
            [BAR, *_run(O, (5.0, 0.0, 0.0), [0.005, 0.01, 0.015])], id="three short"
        ),
        pytest.param(
            [BAR, *_run(O, (5.0, 0.0, 0.0), [0.03], [0.001, 0.05])],
            id="taper, thin piece first",
        ),
        pytest.param(
            [BAR, *_run(O, (5.0, 0.0, 0.0), [0.03], [0.05, 0.025])],
            id="taper, fat piece first",
        ),
        pytest.param(
            [*_run(O, (0.0, -5.0, 0.0), [0.02]), *_run(O, V_END, [0.02, 0.05])],
            id="both wires are runs",
        ),
        pytest.param(
            [*_run((0.0, -5.0, 0.0), (0.0, 5.0, 0.0), [5.0]), *_run(O, V_END, [0.04])],
            id="a T whose bar is split at the joint",
        ),
        pytest.param(
            [
                BAR,
                *_run(O, V_END, [0.05]),
                _wire(_run(O, V_END, [0.05])[0].p1, (0.0, 0.0, 3.0), 0.001),
            ],
            id="a third wire on the run's node",
        ),
        pytest.param(
            [BAR, *_run(O, V_END, [0.002 * k for k in range(1, 200)])],
            id="two hundred pieces",
        ),
        pytest.param(
            # Three pieces whose outer two fail the parallel test by rounding.
            [
                _wire((0.0, -5.0, 0.0), (0.0, 0.0, 0.0)),
                _wire((0.0, 0.0, 0.0), (0.0, 0.015, 0.0)),
                _wire((0.0, 0.015, 0.0), (0.00002, 5.0, 0.0)),
            ],
            id="a straight wire with a short middle",
        ),
    ],
)
def test_a_joint_written_in_pieces_is_served(wires):
    assert not _refused(wires)


def test_the_rounding_a_deck_writes_does_not_break_a_run():
    """(.01368, -.03759) is 3.4 um off the line to (1.71, -4.70)."""
    k = (0.01368, -0.03759, 0.0)
    assert not _refused([BAR, _wire(O, k), _wire(k, V_END)])


def _solve(gws):
    from antennaknobs.engines.momwire import MomwireEngine

    text = "CM invented\nCE\n" + "\n".join(gws)
    text += "\nGE 0\nEX 0 1 5 0 1 0\nFR 0 1 0 0 14.05 0\nEN\n"
    builder = builder_from_text("joint.nec", text)()
    return complex(MomwireEngine(builder, ground=None).impedance()[0])


@pytest.mark.parametrize(
    ("whole", "split"),
    [
        (
            "GW 2 9 0 0 0 1.71 -4.70 0 .01",
            [
                "GW 2 1 0 0 0 .01368 -.03759 0 .01",
                "GW 3 9 .01368 -.03759 0 1.71 -4.70 0 .01",
            ],
        ),
        (
            "GW 2 9 0 0 0 5 0 0 .01",
            ["GW 2 1 0 0 0 .015 0 0 .01", "GW 3 9 .015 0 0 5 0 0 .01"],
        ),
    ],
    ids=["acute", "right angle"],
)
def test_the_split_deck_solves_as_the_whole_one(whole, split):
    """Within the change that doubling the whole wire's count makes (bs2)."""
    bar = "GW 1 9 0 -5 0 0 0 0 .01"
    z = _solve([bar, whole])
    mesh = abs(_solve([bar, whole.replace("GW 2 9", "GW 2 19")]) - z)
    assert abs(_solve([bar, *split]) - z) < mesh < 0.01 * abs(z)


def test_join_crossings_leaves_a_joined_run_alone():
    wires = [BAR, *_run(O, (5.0, 0.0, 0.0), [0.015])]
    assert join_crossings(wires) == wires
    assert join_crossings(wires, join=False) == wires


# --------------------------------------------------------------------------
# a real contact stays refused however the wires are split
# --------------------------------------------------------------------------

CUTS = [(), (1.0,), (0.996,), (1.004,), (0.985,), (0.996, 1.004), (0.99, 1.0, 1.01)]


@pytest.mark.parametrize("angle", [90.0, 20.0, 3.0])
@pytest.mark.parametrize(("ca", "cb"), list(itertools.product(CUTS, CUTS)))
def test_a_crossing_is_refused_unless_both_wires_are_cut_there(ca, cb, angle):
    """Two 2 m wires crossing at their middles, cut at, beside and around the
    crossing. Only a node of both at the crossing joins them."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    a = _run((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), ca)
    b = _run((-c, -s, 0.0), (c, s, 0.0), cb)
    assert _refused(a + b) == (not (1.0 in ca and 1.0 in cb))


@pytest.mark.parametrize("bar_cuts", [(), (0.996,), (1.004,), (0.985, 1.015)])
@pytest.mark.parametrize("stem_cuts", [(), (0.004,), (0.015,), (0.004, 0.03)])
def test_a_t_whose_bar_has_no_node_there_is_refused(bar_cuts, stem_cuts):
    bar = _run((0.0, -1.0, 0.0), (0.0, 1.0, 0.0), bar_cuts)
    assert _refused(bar + _run(O, (1.0, 0.0, 0.0), stem_cuts))


def test_two_nodes_that_are_not_one_node_are_refused():
    """Both wires cut at the crossing, 10 um apart: no engine joins them."""
    a = _run((-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), [1.0])
    b = _run((0.0, -1.0, 1e-5), (0.0, 1.0, 1e-5), [1.0])
    assert _refused(a + b)


def test_a_joint_elsewhere_on_a_run_does_not_excuse_a_crossing():
    """The run is joined to the bar's far end by a third wire, and crosses the
    bar: near a joint is not the joint."""
    bar = _run((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), [0.02, 0.5])
    link = _wire(O, (-0.02, 0.01, 0.0))
    run = _run((-0.02, 0.01, 0.0), (1.0, 0.01, 0.0), [0.01, 0.03])
    assert _refused([*bar, link, *run])


@pytest.mark.parametrize("gap", [2e-6, 1e-4, 2e-3])
def test_a_gap_ends_a_run(gap):
    """The piece past a gap is another conductor lying against the bar."""
    first = _wire(O, (0.012, 0.0, 0.0))
    rest = _wire((0.012 + gap, 0.0, 0.0), (5.0, 0.0, 0.0))
    assert _refused([BAR, first, rest])


def test_pieces_that_overlap_without_sharing_an_end_are_not_a_run():
    assert _refused(
        [BAR, _wire(O, (0.013, 0.0, 0.0)), _wire((0.012, 0.0, 0.0), (5.0, 0.0, 0.0))]
    )


@pytest.mark.parametrize("degrees", [2.0, 10.0, 80.0])
def test_a_bend_ends_a_run(degrees):
    """A polyline is not the wire it approximates: its far piece is judged as
    its own, at any bend past what rounding makes."""
    k = (0.015, 0.0, 0.0)
    t = math.radians(degrees)
    far = (k[0] + 5 * math.cos(t), -5 * math.sin(t), 0.0)
    assert _refused([BAR, _wire(O, k), _wire(k, far)])


def test_a_curve_of_short_fat_pieces_is_not_a_run():
    """Pieces a third of their radius long, turning 5 degrees each."""
    p, wires = (0.3, 0.0, 0.0), []
    for k in range(4):
        t = math.radians(90 + 5 * k)
        q = (p[0] + 0.1 * math.cos(t), p[1] + 0.1 * math.sin(t), 0.0)
        wires.append(_wire(p, q, 0.3))
        p = q
    assert _pairs(wires) == [(0, 2), (0, 3), (1, 3)]


def test_a_wire_that_doubles_back_over_the_joint_is_refused():
    """Out from the joint and back through it: the second wire passes the joint
    between its own ends, where nothing is joined to it."""
    out = _wire(O, (1.0, 0.0, 0.0))
    back = _wire((1.0, 0.0, 0.0), (-1.0, 0.0, 0.0))
    assert _pairs([BAR, out, back]) == [(0, 2)]


def test_a_run_that_doubles_back_short_of_the_joint_is_refused():
    """The third wire ends 5 mm from the bar and reaches it only by way of a
    fold, so it is not the bar's own run."""
    fold = (1.0, 0.0, 0.0)
    wires = [BAR, _wire(O, fold), _wire(fold, (0.005, 0.0, 0.0))]
    assert _pairs(wires) == [(0, 2)]


def test_a_crossing_beside_a_joint_of_the_same_run_is_still_found():
    """One run, joined at its start and crossing an unsplit wire 15 mm on: the
    joint is exempt and the crossing is not."""
    run = _run(O, (5.0, 0.0, 0.0), [0.012, 0.018])
    other = _wire((0.015, -1.0, 0.0), (0.015, 1.0, 0.0), 0.001)
    wires = [BAR, *run, other]
    assert {j for _, j in _pairs(wires)} == {4}
    assert (2, 4) in _pairs(wires)


def _random_model(rng):
    """Whole wires (joints, acute joints, crossings, Ts, near misses), and the
    same wires cut at random, often close to an end or to a contact."""

    def point(scale=1.0):
        return tuple(rng.uniform(-scale, scale) for _ in range(3))

    whole = [(point(), point())]
    for _ in range(rng.randint(2, 5)):
        a, b = rng.choice(whole)
        t = rng.choice([0.0, 1.0, rng.uniform(0.1, 0.9)])
        on = tuple(p + (q - p) * t for p, q in zip(a, b, strict=True))
        if t == 0.0:
            on = a
        elif t == 1.0:
            on = b
        if rng.random() < 0.2:
            on = tuple(
                c + d for c, d in zip(on, point(0.015), strict=True)
            )  # near, not on
        way = point()
        if rng.random() < 0.3:  # nearly along the wire it meets
            way = tuple(
                (q - p) * 0.7 + 0.1 * w for p, q, w in zip(a, b, way, strict=True)
            )
        end = tuple(c + d for c, d in zip(on, way, strict=True))
        if rng.random() < 0.4:  # carry on past the contact
            on = tuple(c - 0.6 * d for c, d in zip(on, way, strict=True))
        whole.append((on, end))

    pieces, owner = [], []
    spots = [
        (c.i, c.s * c.length_i, c.j, c.t * c.length_j)
        for c in touching_pairs([_wire(*w) for w in whole], R)
    ]
    # One wire cut at the contact itself, where no other wire has an end to join.
    at_contact, nodes = [], [p for w in whole for p in w]
    for i, s, j, t in spots:
        k, at = rng.choice([(i, s), (j, t)])
        a, b = whole[k]
        f = at / math.dist(a, b)
        p = tuple(x + (y - x) * f for x, y in zip(a, b, strict=True))
        if min(math.dist(p, q) for q in nodes) > 2e-3:
            at_contact.append((k, at))
            nodes.append(p)
    for k, (a, b) in enumerate(whole):
        length = math.dist(a, b)
        near = [s for i, s, _, _ in spots if i == k]
        near += [t for _, _, j, t in spots if j == k]
        cuts = {rng.uniform(0.0, length) for _ in range(rng.randint(0, 2))}
        for at in (0.0, length, *near):
            for _ in range(rng.randint(0, 2)):
                cuts.add(at + rng.uniform(-0.03, 0.03))
        cuts |= {s for i, s in at_contact if i == k}
        cuts = sorted(c for c in cuts if 2e-3 < c < length - 2e-3)
        for w in _run(a, b, cuts):
            pieces.append(w)
            owner.append(k)
    return whole, pieces, owner


def test_cutting_wires_at_random_changes_no_verdict():
    """The wires that touch, as pieces, are the wires that touch whole."""
    rng = random.Random(2494)
    contacts = joints = 0
    for _ in range(400):
        whole, pieces, owner = _random_model(rng)
        want = set(_pairs([_wire(*w) for w in whole]))
        got = {tuple(sorted((owner[i], owner[j]))) for i, j in _pairs(pieces)}
        assert got == want, whole
        contacts += len(want)
        joints += sum(
            min(math.dist(p, q) for p in a for q in b) == 0.0
            for a, b in itertools.combinations(whole, 2)
        )
    assert contacts > 200 and joints > 200  # both sides were exercised
