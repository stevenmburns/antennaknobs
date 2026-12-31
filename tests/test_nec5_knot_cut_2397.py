"""AK#2397 (b), Steve 12-30: a deck read as NEC-5 spells a knot port on bs2 as
a cut plus a node gap, as momwire's NEC-5 drop-in does, with feed_break on or
off.

The drop-in serves a NEC-5 deck on `BSplineSolver` by cutting each wire at
every node a card addresses and feeding a ``node_gaps`` series EMF there, on
the deck's own segments. antennaknobs centred the port on a short piece of its
own instead (12 segments became 3 + 10 on the issue deck, 6.5e-3 of |Z| off),
or, with feed_break on, fed a delta gap at the knot of the whole wire
(`knot_sites`), which matches the cut only while feed_break is on. The
engine's `knot_cuts` now makes the drop-in's cut on such a deck, and a design
NOT read as NEC-5 keeps every old spelling.

The issue deck is `test_nec5_knot_mesh_2397.DECK` (invented): a source at knot
1 of a 12-segment wire next to a five-wire junction, and four sleeve loads at
the middle knot of 8-segment wires.

Bars, from the study (scratch/2397-study, variants.py): the hand-built cut
spelling on both wires is the drop-in to its printout's five figures (3.4e-6);
antennaknobs joins each sleeve's GW 7 and GW 8 into one bent polyline, which
the drop-in keeps as two, and that join was measured at 7e-5. So the bar is
2e-4 in both modes, against 6.5e-3 (off) before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from test_nec5_knot_mesh_2397 import DECK, _dropin_z

import antennaknobs.web.examples  # noqa: F401  registration order
from antennaknobs.engine import SimulationEngine
from antennaknobs.engines import momwire as momwire_engine
from antennaknobs.file_designs import builder_from_text
from antennaknobs.network import PortAtVertex, Wire
from antennaknobs.web import adapter

# A 4nec2 deck with its source and load at knots of the deck's own count, by
# percentage: positioned ports that are knots, on a deck NOT read as NEC-5.
PERCENT_DECK = """\
CM invented 4nec2 dipole, source at 35% (knot 7 of 20), load at 50%
CE
GW 1 20 0 -5.0 10.0 0 5.0 10.0 0.001
GE 0
LD 0 1 50% 50% 10 1e-7 0
EX 0 1 35% 0 1 0
FR 0 1 0 0 14.2 0
XQ
EN
"""


# A NEC-5 deck whose fed wire also carries a port at its own end: the source
# at the ground contact (knot 0, ``EX 0 1 -1``) and a load at knot 4 of 10.
# The first piece carries the contact's gap, so the load's knot is named by
# the second piece's p0.
CONTACT_DECK = """\
CM invented base-fed vertical on perfect ground, load at knot 4 of 10
CE
GW 1 10 0 0 0 0 0 5.0 0.005
GE 1
GN 1
LD 0 1 4 0 30 0 0
EX 0 1 -1 0 1 0
FR 0 1 0 0 14.2 0
XQ
EN
"""


def _offers_feed_break():
    spec = adapter._BACKENDS_BY_NAME.get("bs2")
    return spec is not None and adapter._offers_feature(spec, "feed_break")


FEED_BREAK = [
    False,
    pytest.param(
        True,
        marks=pytest.mark.skipif(
            not _offers_feed_break(),
            reason="the installed momwire does not offer feed_break (momwire#2407)",
        ),
    ),
]


def _engine(deck, dialect, feed_break, model="bs2", pec=False):
    cls = builder_from_text("d.nec", deck, dialect=dialect)
    options = {"feed_break": feed_break} if model == "bs2" else {}
    req = {"momwire_model": model, "model_options": options}
    if pec:
        req.update(ground=True, ground_model="pec")
    return adapter._make_momwire_engine(req, cls())


def _dropin(tmp_path, deck):
    from momwire.dropin.nec5 import _shell

    path = tmp_path / "d.nec"
    path.write_text(deck)
    lines = _shell.run(path, tmp_path / "d.out").splitlines()
    head = next(i for i, line in enumerate(lines) if "ANTENNA INPUT PARAMETERS" in line)
    fields = lines[head + 4].split()
    return complex(float(fields[-5]), float(fields[-4]))


@pytest.mark.parametrize("feed_break", FEED_BREAK)
def test_a_nec5_knot_port_is_a_cut_and_a_node_gap(feed_break):
    eng = _engine(DECK, "nec5", feed_break)
    assert eng.knot_cuts
    # Every port is a node gap at a cut; no delta gap is left.
    assert eng._feeds == []
    assert sorted(name for name, _w, _e in eng._vertex_ports) == [
        "feed",
        "load1",
        "load2",
        "load3",
        "load4",
    ]
    assert all(isinstance(p, PortAtVertex) for p in eng._network.ports.values())
    # The deck's own 96 segments, as the drop-in solves; the fed wire is cut
    # 1 + 11 at its knot.
    assert sum(map(sum, eng._edge_segments)) == 96
    (feed,) = [r for r in eng.fed_segments() if r["port"] == "feed"]
    assert feed["site"] == "knot" and feed["segments"] == 1
    assert feed["length_m"] == pytest.approx(0.025)
    assert feed["length_after_m"] == pytest.approx(0.025)
    # Nothing moved, so there is no split to report.
    assert not [a for a in eng.advisories if a["category"] == "FeedPlacement"]


@pytest.mark.parametrize("feed_break", FEED_BREAK)
def test_it_is_the_dropin_answer_either_way(tmp_path, feed_break):
    z_dropin = _dropin_z(tmp_path)
    (z_ak,) = _engine(DECK, "nec5", feed_break).impedance()
    rel = abs(complex(z_ak) - z_dropin) / abs(z_dropin)
    assert rel < 2e-4, (z_ak, z_dropin, rel)


@pytest.mark.parametrize("feed_break", FEED_BREAK)
def test_a_knot_beside_an_end_port_is_the_later_pieces_p0(tmp_path, feed_break):
    eng = _engine(CONTACT_DECK, "nec5", feed_break, pec=True)
    assert eng._edge_segments == [[4], [6]]
    assert [(f[1], f[2]) for f in eng._feeds] == [(0.0, 0j)]
    ((name, _piece, end),) = eng._vertex_ports
    assert (name, end) == ("load1", "p0")
    (load,) = [r for r in eng.fed_segments() if r["port"] == "load1"]
    assert (load["site"], load["segments"]) == ("knot", 4)
    assert load["length_after_m"] == pytest.approx(0.5)
    # The drop-in's printout to its five figures (7.5e-6 measured); a delta
    # gap at the knot of the whole wire was 1.3e-3 off with feed_break off.
    z_dropin = _dropin(tmp_path, CONTACT_DECK)
    (z_ak,) = eng.impedance()
    assert abs(complex(z_ak) - z_dropin) / abs(z_dropin) < 3e-5, (z_ak, z_dropin)


def _cut(ports, n=10, plane=None):
    stub = SimpleNamespace(
        _split_ports={}, _split_port_at={}, _knot_cut_ports={}, _cut_plane_z=plane
    )
    wire = Wire((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), n, None, "w")
    pieces = SimulationEngine._cut_at_knots(stub, wire, ports, set())
    return pieces, stub


def test_cut_at_knots_names_each_knot_once():
    pieces, stub = _cut([("a", 0.3), ("b", 0.6)])
    assert [p.n_seg for p in pieces] == [3, 3, 4]
    assert [p.p1[2] for p in pieces] == pytest.approx([0.3, 0.6, 1.0])
    assert stub._knot_cut_ports == {"a": "p1", "b": "p1"}
    assert [stub._split_ports[k] for k in "ab"] == [pieces[0].name, pieces[1].name]
    assert pieces[2].name is None
    # The middle (None) of an even count is knot n/2.
    pieces, stub = _cut([("m", None)])
    assert [p.n_seg for p in pieces] == [5, 5]
    # A p0 end port moves its neighbour knot onto the later piece's p0.
    pieces, stub = _cut([("e", 0.0), ("a", 0.3)])
    assert [p.n_seg for p in pieces] == [3, 7]
    assert stub._knot_cut_ports == {"a": "p0"} and stub._split_port_at == {"e": 0.0}
    assert stub._split_ports == {"e": pieces[0].name, "a": pieces[1].name}
    # ... and the knot after it then takes the later piece's p0 too, since a
    # piece names one knot.
    pieces, stub = _cut([("e", 0.0), ("a", 0.3), ("b", 0.6)])
    assert stub._knot_cut_ports == {"a": "p0", "b": "p0"}
    # End ports at both ends of a one-knot wire leave no piece free for it.
    assert _cut([("e", 0.0), ("a", 0.3), ("f", 1.0)])[0] is None
    # A piece through the ground plane cannot name a knot either.
    pieces, stub = _cut([("a", 0.3)], plane=0.1)
    assert stub._knot_cut_ports == {"a": "p0"}
    assert stub._split_ports == {"a": pieces[1].name} and pieces[0].name is None
    # Through the later piece instead: the earlier one names it as usual.
    pieces, stub = _cut([("a", 0.3)], plane=0.5)
    assert stub._knot_cut_ports == {"a": "p1"}
    assert stub._split_ports == {"a": pieces[0].name} and pieces[1].name is None


@pytest.mark.parametrize("feed_break", FEED_BREAK)
def test_a_deck_not_read_as_nec5_keeps_its_spelling(feed_break):
    # The issue deck read as NEC-2: segment-centre ports, no cut.
    eng = _engine(DECK, "nec2", feed_break)
    assert not eng.knot_cuts
    assert not eng._vertex_ports and len(eng._feeds) == 5
    # Knots of the deck's own count on a 4nec2 deck: still delta gaps,
    # whole wire with feed_break on (`knot_sites`), split around each port
    # with it off.
    eng = _engine(PERCENT_DECK, "nec2", feed_break)
    assert not eng.knot_cuts and not eng._vertex_ports
    assert len(eng._feeds) == 2
    if feed_break:
        assert eng._edge_segments == [[20]]
    else:
        assert eng._edge_segments != [[20]]


@pytest.mark.parametrize("model", ["sinusoidal", "razor2p"])
def test_only_the_bs2_family_cuts(model):
    if model not in adapter._BACKENDS_BY_NAME:
        pytest.skip(f"{model} is not on the installed roster")
    eng = _engine(DECK, "nec5", False, model=model)
    assert not eng.knot_cuts


def test_knot_cuts_reads_the_deck_dialect_and_the_family():
    from momwire import BSplineSolver, SinusoidalSolver

    def deck(dialect):
        return SimpleNamespace(dialect=dialect, nec5_dialect=dialect == "nec5")

    cuts = momwire_engine._knot_cuts_for_solver
    assert cuts(BSplineSolver, {}, deck("nec5"))
    assert not cuts(BSplineSolver, {}, deck("nec2"))
    assert not cuts(BSplineSolver, {}, deck("nec4"))
    assert not cuts(BSplineSolver, {}, None)
    assert not cuts(BSplineSolver, {"degree": 1}, deck("nec5"))
    assert not cuts(SinusoidalSolver, {}, deck("nec5"))
    # The reading decides, not the label: an .ez model read the NEC-5 way.
    assert cuts(BSplineSolver, {}, SimpleNamespace(dialect="ez", nec5_dialect=True))
    assert not cuts(
        BSplineSolver, {}, SimpleNamespace(dialect="ez", nec5_dialect=False)
    )
