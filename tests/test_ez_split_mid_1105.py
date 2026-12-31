"""A split source inside a wire (the 11-05 EZNEC sitting).

EZNEC moves a split source (W voltage, J current) placed inside a wire to a
knot, the one its NEC-5 export names. Its NEC-2 export then writes a split
voltage as two sources at half the voltage on the segments either side
(TOPBOB40: EX 0 on segments 1 and 2 of a 2-segment wire, .707 V each), and a
split current as the current on the segment meeting the knot (4.6.8c, the
half-squares). Under NEC-5 it is one source at the knot. The import used to
refuse a split anywhere but a wire end.
"""

from __future__ import annotations

import math

import pytest

from antennaknobs.ez_import import read_ez
from test_ez_import_1958 import ez_file

# One straight 10-segment wire.
WIRE = [(0.0, -5.15, 10.0, 0.0, 5.15, 10.0, 0.002, 10)]


def _ex(raw, reading=None):
    imp = read_ez(raw, reading=reading)
    return [l.split() for l in imp.nec_text.splitlines() if l.startswith("EX ")]


def test_a_split_voltage_inside_a_wire_is_two_half_sources_either_side_of_its_knot():
    ex = _ex(ez_file(WIRE, sources=((1, 30.0, 1.0, 0.0, "W"),)))
    # 30 % of 10 segments is knot 3: segments 3 and 4, half of 1 V rms each.
    assert [(e[1], e[2], e[3]) for e in ex] == [("0", "1", "3"), ("0", "1", "4")]
    for e in ex:
        assert float(e[5]) == pytest.approx(math.sqrt(2) / 2)


def test_a_split_current_inside_a_wire_is_one_source_on_the_segment_meeting_its_knot():
    ex = _ex(ez_file(WIRE, sources=((1, 30.0, 1.0, 0.0, "J"),)))
    assert len(ex) == 1
    assert ex[0][2:4] == ["1", "3"]
    assert float(ex[0][5]) == pytest.approx(math.sqrt(2))  # the full current


@pytest.mark.parametrize("kind", ["W", "J"])
def test_under_nec5_it_is_one_source_at_the_knot(kind):
    ex = _ex(ez_file(WIRE, sources=((1, 30.0, 1.0, 0.0, kind),)), reading="nec5")
    assert len(ex) == 1
    assert ex[0][2:4] == ["1", "3"]
    assert float(ex[0][5]) == pytest.approx(math.sqrt(2))


def test_it_solves_as_one_feed_point_would(monkeypatch):
    """EZNEC's NEC-2 export writes the split as two half-voltage sources
    either side of one knot; the model reads them back as the one source at
    that knot that the NEC-5 reading has, so it shows one feed with the whole
    impedance (AK#2183), the same as the NEC-5 reading's.

    Solved with the NEC-5 reading's cut turned off: on bs2 a model read the
    NEC-5 way spells a knot source as momwire's NEC-5 drop-in does, a cut
    plus a node gap (AK#2397 (b), Steve 12-30), and the NEC-2 reading keeps a
    delta gap at the same knot, 6.3e-3 apart here. The feed, its knot and its
    one impedance are what this pins."""
    from antennaknobs.engines import MomwireEngine
    from antennaknobs.engines import momwire as momwire_engine
    from antennaknobs.file_designs import builder_from_text

    monkeypatch.setattr(momwire_engine, "_knot_cuts_for_solver", lambda *_a: False)

    raw = ez_file(WIRE, sources=((1, 50.0, 1.0, 0.0, "W"),))
    text = raw.decode("latin-1")
    two = builder_from_text("split.ez", text)
    one = builder_from_text("split.ez", text, dialect="nec5")
    # The NEC-5 reading also solves at NEC's speed of light (299.8, AK#1607);
    # this is about the feed, so both readings take one constant.
    two.c_light_mhz_m = one.c_light_mhz_m
    z2 = MomwireEngine(two(), ground=two.file_ground).impedance()
    z1 = complex(MomwireEngine(one(), ground=one.file_ground).impedance()[0])
    assert len(z2) == 1
    assert complex(z2[0]) == pytest.approx(z1, rel=1e-9)


def test_the_deck_keeps_eznecs_two_cards_and_the_notes_say_why():
    raw = ez_file(WIRE, sources=((1, 50.0, 1.0, 0.0, "W"),))
    assert len(_ex(raw)) == 2
    imp = read_ez(raw, name="s.ez")
    assert len(imp.deck.feeds) == 1
    (f,) = imp.deck.feeds
    assert f.edge == 2 and f.seg == 5 and f.voltage == pytest.approx(math.sqrt(2))
    assert any("read as one source at the joint" in n for n in imp.notes)


def test_a_split_current_is_not_joined():
    imp = read_ez(ez_file(WIRE, sources=((1, 50.0, 1.0, 0.0, "J"),)), name="s.ez")
    assert not any("read as one source at the joint" in n for n in imp.notes)
