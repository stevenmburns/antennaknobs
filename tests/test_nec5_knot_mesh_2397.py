"""AK#2397: a NEC-5 deck's knot source, antennaknobs against the NEC-5 drop-in.

The deck below is invented. Read as NEC-5, its ``EX 0 1 1`` is a voltage
source at knot 1 of a 12-segment wire, one segment from a five-wire junction.
momwire's NEC-5 drop-in solves it on the deck's own segments and CUTS the wire
at that knot, so the basis is only C0 there.

bs2 places a delta gap at any arclength without snapping, but the gap is C1
unless `feed_break` (momwire#2407) is on. With feed_break on, a gap at the knot
on the whole wire is the drop-in's cut, so the engine keeps the deck's mesh
(`knot_sites`). The two then agree to the printout's digits on the feed. The
sleeve loads sit at the middle knot of 8 segments, which took the parity bump
to 9 and left 6.0e-4 until Steve's 12-30 decision (a) kept that count too;
7.4e-5 remains, the sleeve's two GW cards joined into one bent polyline.
Before the fix the wire was split to centre the port on a short piece (12
segments became 3 + 10), which left them 0.43 % apart.

Without feed_break that split is kept: it is the closer of the two to the
drop-in's cut while the gap is C1 (1.3 % against 2.2 % on this deck).

Since Steve's 12-30 decision (b), a deck READ as NEC-5 takes the drop-in's own
spelling on bs2 instead, a cut plus a node gap, in both modes
(`test_nec5_knot_cut_2397`). `knot_sites` still serves every other design with
a port at a knot, such as a 4nec2 percentage, so the tests here solve the deck
with the cut turned off: the same geometry and ports through `knot_sites`
alone.
"""

import pytest

import antennaknobs.web.examples  # noqa: F401  registration order
from antennaknobs.engines import momwire as momwire_engine
from antennaknobs.file_designs import builder_from_text
from antennaknobs.web import adapter

DECK = """\
CM invented sleeve whip, 4 radials, 4 sleeve loads, free space
CE
GW 1 12 0 0 1.0 0 0 1.3 0.002
GW 2 8 0 0 1.3 0 0 1.5 0.002
GW 3 10 0 0 1.0 0.5000 0.0000 1.0 0.002
GW 4 10 0 0 1.0 0.0000 0.5000 1.0 0.002
GW 5 10 0 0 1.0 -0.5000 0.0000 1.0 0.002
GW 6 10 0 0 1.0 0.0000 -0.5000 1.0 0.002
GW 7 1 0 0 1.3 0.0200 0.0000 1.3 0.002
GW 8 8 0.0200 0.0000 1.3 0.0200 0.0000 1.1 0.002
GW 9 1 0 0 1.3 0.0000 0.0200 1.3 0.002
GW 10 8 0.0000 0.0200 1.3 0.0000 0.0200 1.1 0.002
GW 11 1 0 0 1.3 -0.0200 0.0000 1.3 0.002
GW 12 8 -0.0200 0.0000 1.3 -0.0200 0.0000 1.1 0.002
GW 13 1 0 0 1.3 0.0000 -0.0200 1.3 0.002
GW 14 8 0.0000 -0.0200 1.3 0.0000 -0.0200 1.1 0.002
GE 0
LD 0 8 4 0 10 1e-7 0
LD 0 10 4 0 10 1e-7 0
LD 0 12 4 0 10 1e-7 0
LD 0 14 4 0 10 1e-7 0
EX 0 1 1 0 1 0
FR 0 1 0 0 143 0
XQ
EN
"""


def _needs_feed_break():
    spec = adapter._BACKENDS_BY_NAME.get("bs2")
    if spec is None or not adapter._offers_feature(spec, "feed_break"):
        pytest.skip("the installed momwire does not offer feed_break (momwire#2407)")


@pytest.fixture(autouse=True)
def _no_knot_cuts(monkeypatch):
    """`knot_sites` alone, as on a design not read as NEC-5."""
    monkeypatch.setattr(momwire_engine, "_knot_cuts_for_solver", lambda *_a: False)


def _engine(feed_break):
    cls = builder_from_text("sleeve.nec", DECK, dialect="nec5")
    req = {"momwire_model": "bs2", "model_options": {"feed_break": feed_break}}
    return adapter._make_momwire_engine(req, cls())


def test_with_feed_break_the_knot_source_keeps_the_deck_mesh():
    _needs_feed_break()
    eng = _engine(True)
    assert eng.knot_sites and not eng.knot_cuts
    assert not eng._split_wires, "bs2 split a wire whose port sits on a knot"
    # The fed wire is the deck's 12 segments, fed at knot 1: 0.3 m / 12.
    assert eng._edge_segments[0] == [12]
    ((piece, arc, _v),) = [f for f in eng._feeds if f[0] == 0]
    assert piece == 0 and arc == pytest.approx(0.025, abs=1e-12)
    (feed,) = [r for r in eng.fed_segments() if r["port"] == "feed"]
    assert feed["site"] == "knot" and feed["segments"] == 12
    assert all("split" not in a["text"] for a in eng.advisories)


def test_without_feed_break_the_split_stands():
    eng = _engine(False)
    assert not eng.knot_sites
    assert "feed" in eng._split_wires
    assert eng._edge_segments[0] == [3, 10]


def _dropin_z(tmp_path):
    from momwire.dropin.nec5 import _shell

    deck = tmp_path / "sleeve.nec"
    deck.write_text(DECK)
    text = _shell.run(deck, tmp_path / "sleeve.out")
    lines = text.splitlines()
    head = next(i for i, line in enumerate(lines) if "ANTENNA INPUT PARAMETERS" in line)
    fields = lines[head + 4].split()
    return complex(float(fields[-5]), float(fields[-4]))


def test_with_feed_break_it_is_the_dropin_answer(tmp_path):
    _needs_feed_break()
    z_dropin = _dropin_z(tmp_path)
    (z_ak,) = _engine(True).impedance()
    # 7.4e-5 here: 0.43 % before the fix, 6.0e-4 while the sleeve's middle
    # knot still took the parity bump to 9. What remains is the sleeve's GW 7
    # and GW 8 joined into one bent polyline, where the drop-in keeps two.
    assert abs(complex(z_ak) - z_dropin) / abs(z_dropin) < 2e-4, (z_ak, z_dropin)
    sleeve = [r for r in _engine(True).fed_segments() if r["port"] == "load1"]
    assert [(r["site"], r["segments"]) for r in sleeve] == [("knot", 8)]
