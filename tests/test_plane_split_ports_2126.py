"""Issue #2126: an opened deck whose driven wire crosses z = 0 mid-span is
served under Sommerfeld, split where momwire's EZNEC seam splits it.

An opened deck is imported in network mode, so the wire that crosses the
plane is a NAMED wire with its source on it as a gap port at a fraction of its
length. `split_wires_at_plane` used to leave every named wire whole, so the
solver's own mid-span refusal reached the user. The split now takes the
wire's ports along (`split_wires_at_plane_with_ports`).

The gate is the mesh momwire's seam documents (momwire#1281, "One card through
the plane"): a card the plane falls ON a segment boundary is cut there; a card
it falls INSIDE has that one segment solved as two, one in each medium, with
the whole segments either side as runs of their own. That is exactly the deck
a user would write by hand, so each crossing deck is solved against its
hand-split twin, written here from the geometry and not from the splitter.

Every deck is invented: a vertical through the plane over four shallow
radials, 7.1 MHz, soil 13 / 0.005.
"""

from __future__ import annotations

import itertools
import math
import pathlib
import shutil
import subprocess
import sys
import tempfile

import numpy as np
import pytest

from antennaknobs.engines.momwire import (
    MomwireEngine,
    split_wires_at_plane,
    split_wires_at_plane_with_ports,
)
from antennaknobs.file_designs import builder_from_text
from antennaknobs.wire_catalog import Wire

SOIL = ("finite", 13.0, 0.005)  # Sommerfeld: what the opened deck is solved under
RADIUS = "1.0E-3"
RADIAL = 5.0


def _radials(z_lo, first_tag):
    """Four radials from the foot of the vertical."""
    ends = ((RADIAL, 0.0), (0.0, RADIAL), (-RADIAL, 0.0), (0.0, -RADIAL))
    return "".join(
        f"GW {first_tag + k},12,0.,0.,{z_lo!r},{x},{y},{z_lo!r},{RADIUS}\n"
        for k, (x, y) in enumerate(ends)
    )


def _cards_after(feed_wire, feed_seg):
    return (
        "GE -1,-1\nFR 0,1,0,0,7.1\nGN 0,0,0,0,13.,.005,1.,0.\n"
        f"EX 0,{feed_wire},{feed_seg},0,1.,0.\nPQ 0\n"
        "RP 0,1,1,1000,90.,0.,0.,0.,0.\nEN\n"
    )


def _through(n, d, h, feed):
    """ONE card from z = -d to z = h, fed on segment ``feed``."""
    return (
        "CM invented vertical through z = 0\nCE\n"
        f"GW 1,{n},0.,0.,{-d!r},0.,0.,{h!r},{RADIUS}\n"
        + _radials(-d, 2)
        + _cards_after(1, feed)
    )


def _hand_split(n, d, h, feed):
    """The same deck as the cards a user would write: a card end at the
    plane's own node, or the one cut segment as two one-segment cards with the
    whole runs either side. Written from the geometry, never from the
    splitter. Returns the deck text."""
    seg = (d + h) / n
    x = d / seg
    k = round(x)
    node_z = lambda i: -d + i * seg  # noqa: E731  (height of node i)
    if abs(x - k) * seg < 1e-6:
        pieces = [(k, -d, 0.0), (n - k, 0.0, h)]
        # whole segments: the source's piece and its segment on that piece
        at = (0, feed) if feed <= k else (1, feed - k)
    else:
        s = math.floor(x)
        pieces = []
        if s > 0:
            pieces.append((s, -d, node_z(s)))
        pieces += [(1, node_z(s), 0.0), (1, 0.0, node_z(s + 1))]
        if s + 1 < n:
            pieces.append((n - s - 1, node_z(s + 1), h))
        first_half = 1 if s > 0 else 0
        if feed <= s:
            at = (0, feed)
        elif feed == s + 1:
            # the half that holds the segment's own centre
            at = (first_half if (s + 0.5) < x else first_half + 1, 1)
        else:
            at = (len(pieces) - 1, feed - s - 1)
    cards = "".join(
        f"GW {11 + i},{cnt},0.,0.,{z0!r},0.,0.,{z1!r},{RADIUS}\n"
        for i, (cnt, z0, z1) in enumerate(pieces)
    )
    return (
        "CM invented vertical, hand-split at z = 0\nCE\n"
        + cards
        + _radials(-d, 21)
        + _cards_after(11 + at[0], at[1])
    )


# (n segments, depth of the foot, top, fed segment): what the plane meets
DECKS = {
    # z = 0 inside segment 1, the source on a whole segment above it
    "through": (14, 0.04, 7.0, 2),
    # ... the source ON the cut segment
    "cut_segment_fed": (14, 0.04, 7.0, 1),
    # ... deep enough that a whole segment lies below the cut one
    "run_below": (14, 0.9, 7.0, 6),
    # ... many segments, the source well up the wire
    "fine": (40, 0.04, 7.0, 15),
    # z = 0 on a segment boundary (node 2 of 20), source above
    "on_a_node": (20, 1.0, 9.0, 5),
    # ... and the source below the plane, on a whole segment of the buried run
    "on_a_node_fed_below": (20, 1.0, 9.0, 1),
}


def _z(text, ground=SOIL, dialect=None, **kw):
    builder = builder_from_text("deck.nec", text, dialect=dialect)
    return complex(MomwireEngine(builder(), ground=ground, **kw).impedance()[0])


@pytest.mark.antenna_computation_check
@pytest.mark.parametrize("name", sorted(DECKS))
def test_a_crossing_deck_solves_as_its_hand_split_twin(name):
    """The served crossing deck IS the deck written by hand with a card end
    at the plane, to rounding: same segments, same junction, same source
    segment. Under the old behaviour the one-card spelling is refused."""
    deck = _through(*DECKS[name])
    twin = _hand_split(*DECKS[name])
    z, z_twin = _z(deck), _z(twin)
    assert np.isfinite(z) and z.real > 0
    assert abs(z - z_twin) <= 1e-9 * abs(z_twin), (name, z, z_twin)


def _launcher():
    exe = pathlib.Path(sys.executable).parent / "momwire-nec5-bs2"
    return str(exe) if exe.is_file() else shutil.which("momwire-nec5-bs2")


def _run_launcher(text):
    from antennaknobs.engines.nec5 import NEC5Engine

    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td)
        (p / "m.nec").write_text(text)
        subprocess.run(
            [_launcher()],
            input="m.nec\nm.out\n\n",
            cwd=td,
            capture_output=True,
            text=True,
            timeout=900,
        )
        out = (p / "m.out").read_text(errors="replace")
    return complex(NEC5Engine._parse_input_parameters(out)[0][0][2])


@pytest.mark.skipif(_launcher() is None, reason="momwire-nec5-bs2 not installed")
@pytest.mark.parametrize("name", ["through", "cut_segment_fed"])
def test_momwires_nec5_launcher_splits_the_same_way(name):
    """The reference's own statement of the same fact: on momwire's NEC-5
    launcher the one-card deck and its hand-split twin print the same
    impedance to the printed digits (momwire#1281), and AK's answer on the
    deck, read as NEC-5, sits within the engines' ordinary distance of it.

    That distance is NOT zero on an ordinary non-crossing deck either (0.3 %
    on a plain elevated dipole over the same soil), so the gate on AK against
    the launcher is the 2 % that catches a wrong mesh, and the exact gate is
    the twin above."""
    deck = _through(*DECKS[name])
    twin = _hand_split(*DECKS[name])
    ref, ref_twin = _run_launcher(deck), _run_launcher(twin)
    assert abs(ref - ref_twin) <= 1e-4 * abs(ref)
    ours = _z(deck, dialect="nec5", extended_kernel=True)
    assert abs(ours - ref) <= 0.02 * abs(ref), (ours, ref)


# --- the splitter -----------------------------------------------------------


def _w(p0, p1, n, name=None):
    return Wire(p0, p1, n, None, name)


def test_a_cut_segment_becomes_two_with_the_runs_either_side_whole():
    """z = 0 inside segment 3 of 10 on a 10 m wire from z = -2.5: runs of 2
    below and 7 above, and the cut segment as two."""
    out = split_wires_at_plane([_w((0, 0, -2.5), (0, 0, 7.5), 10)], 0.0)
    got = [(Wire(*t).p0[2], Wire(*t).p1[2], Wire(*t).n_seg) for t in out]
    # nodes at -2.5 .. 7.5 step 1.0, so the plane is node 2.5: inside segment 3
    assert got[0] == (-2.5, -0.5, 2)
    assert sorted(got[1:]) == sorted([(-0.5, 0.0, 1), (0.0, 0.5, 1), (0.5, 7.5, 7)])


def test_the_plane_on_a_node_cuts_into_two_runs():
    out = split_wires_at_plane([_w((0, 0, -2.0), (0, 0, 8.0), 10)], 0.0)
    assert [(Wire(*t).n_seg) for t in out] == [2, 8]


def test_a_named_wire_is_left_whole_without_its_ports():
    tups = [_w((0, 0, -1.0), (0, 0, 3.0), 8, "feed")]
    assert split_wires_at_plane(tups, 0.0) is tups
    out, ports = split_wires_at_plane_with_ports(tups, 0.0, [])
    assert out is tups and ports == []


def test_a_port_goes_with_the_piece_that_holds_it():
    tups = [_w((0, 0, -1.0), (0, 0, 3.0), 8, "feed")]
    # segment 5 centre of 8: 0.5625 of the wire, above the plane (at 0.25)
    out, ports = split_wires_at_plane_with_ports(tups, 0.0, [("feed", "feed", 4.5 / 8)])
    assert [Wire(*t).name for t in out] == [None, "feed"]
    assert [Wire(*t).n_seg for t in out] == [2, 6]
    (port,) = ports
    assert port[1] == "feed"
    assert port[2] == pytest.approx((4.5 / 8 - 0.25) / 0.75)  # segment 3 of 6, centre


def test_two_ports_on_two_pieces_each_get_a_wire_name():
    tups = [_w((0, 0, -1.0), (0, 0, 3.0), 8, "a")]
    out, ports = split_wires_at_plane_with_ports(
        tups, 0.0, [("p_lo", "a", 0.5 / 8), ("p_hi", "a", 6.5 / 8)]
    )
    names = {p[0]: p[1] for p in ports}
    assert names["p_lo"] != names["p_hi"]
    assert sorted(n for n in (Wire(*t).name for t in out) if n) == sorted(
        names.values()
    )


def test_a_wire_an_end_or_distributed_port_names_stays_whole():
    tups = [_w((0, 0, -1.0), (0, 0, 3.0), 8, "feed")]
    out, _ = split_wires_at_plane_with_ports(
        tups, 0.0, [("feed", "feed", 0.5)], keep_whole={"feed"}
    )
    assert out is tups


def test_a_fed_wire_is_still_never_split():
    tups = [Wire((0, 0, -1.0), (0, 0, 3.0), 8, 1 + 0j)]
    out, _ = split_wires_at_plane_with_ports(tups, 0.0, [])
    assert out is tups


# --- the tab's coverage derivation -------------------------------------------


def test_the_tab_reads_an_opened_crossing_deck_as_a_crossing_junction():
    """The coverage derivation splits the way the engine does, so an opened
    deck whose driven wire crosses the plane is reported as needing the
    crossing junction rather than as a mid-span crossing nothing serves."""
    from antennaknobs.web import server  # noqa: F401  (breaks the adapter import cycle)
    from antennaknobs.web.adapter import _CROSSING_NEED, _design_capability_needs

    text = _through(*DECKS["through"])
    needs = _design_capability_needs(builder_from_text("deck.nec", text))
    assert "buried" in needs and _CROSSING_NEED in needs


def test_the_pieces_cover_the_wire_without_a_gap():
    """Every piece starts where the last ended, and the counts add to N + 1
    when the plane cuts a segment, N when it falls on a node."""
    for n, d, h, _feed in DECKS.values():
        out = split_wires_at_plane([_w((0, 0, -d), (0, 0, h), n)], 0.0)
        pieces = sorted((Wire(*t) for t in out), key=lambda w: w.p0[2])
        for a, b in itertools.pairwise(pieces):
            assert a.p1 == b.p0
        assert sum(p.n_seg for p in pieces) in (n, n + 1)


# --- the contact refusal's pointer --------------------------------------------

FAST = ("finite-fast", 13.0, 0.005)  # what an opened deck's GN 0 imports as
CONTACT_DECK = (
    "CM invented vertical on the ground\nCE\n"
    f"GW 1,20,0.,0.,0.,0.,0.,7.0,{RADIUS}\n"
    + _cards_after(1, 1).replace("GE -1,-1", "GE 1")
)


def test_an_opened_decks_contact_refusal_says_to_switch_to_sommerfeld():
    builder = builder_from_text("deck.nec", CONTACT_DECK)
    with pytest.raises(NotImplementedError) as err:
        MomwireEngine(builder(), ground=FAST).impedance()
    text = str(err.value)
    # momwire's own sentence is kept whole, and ours follows it
    assert "ground CONTACT under ground_model='refl-coef'" in text
    assert text.endswith("switch the ground to Sommerfeld to solve it as drawn")


def test_the_same_opened_deck_is_served_under_sommerfeld():
    builder = builder_from_text("deck.nec", CONTACT_DECK)
    z = complex(MomwireEngine(builder(), ground=SOIL).impedance()[0])
    assert np.isfinite(z) and z.real > 0


def test_a_design_that_is_not_an_opened_deck_keeps_momwires_sentence():
    from antennaknobs.builder import AntennaBuilder
    from antennaknobs.wire_catalog import WireSpec

    class OnTheGround(AntennaBuilder):
        default_params = {"freq": 7.1}

        def build_wires(self):
            return [Wire((0, 0, 0.0), (0, 0, 7.0), 20, 1 + 0j)]

        def build_wire_material(self):
            return WireSpec(radius=1.0e-3)

    with pytest.raises(NotImplementedError) as err:
        MomwireEngine(OnTheGround(), ground=FAST).impedance()
    assert "ground CONTACT under ground_model='refl-coef'" in str(err.value)
    assert "switch the ground to Sommerfeld" not in str(err.value)
