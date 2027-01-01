"""AK#1515: the corpus census drives momwire where NEC-5 is driven.

A translated deck spells a centre feed as the knot `EX 0 tag k 2`. The census
ran such decks through momwire's NEC-2 portal, whose EX has no end selector,
so momwire was fed at the centre of segment k, half a segment away. It runs
momwire's NEC-5 reader now, and a refusal there is a refusal.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in ("scratch/896-census", "scripts/nec5_corpus"):
    sys.path.insert(0, str(ROOT / p))

import census_momwire as census  # noqa: E402

# The issue's probe: a 10-segment dipole, whose middle is the knot between
# segments 5 and 6.
DECK = """CM NEC-5
CE
GW 1 10 0 -5 10 0 5 10 0.001
GE 0
FR 0 1 0 0 14.3 0
EX 0 1 {feed} 1 0
XQ
EN
"""


def _z(feed, *reader):
    rec = census.run_one_in_process(DECK.format(feed=feed), *reader)
    assert rec["status"] == "ok", rec
    ((_, _, r, x),) = rec["z"]
    return complex(r, x)


def test_the_census_feeds_the_knot_antennaknobs_feeds():
    from antennaknobs.engines.momwire import MomwireEngine
    from antennaknobs.file_designs import builder_from_text

    cls = builder_from_text("p.nec", DECK.format(feed="5 2"), dialect="nec5")
    engine = MomwireEngine(cls(), ground="free")
    want = complex(engine.impedance()[0])
    # R to the printed digit, X 0.002 ohm apart (2.8e-5 of |Z|); the portal is
    # 2.6e-2 away.
    assert _z("5 2") == pytest.approx(want, rel=5e-5)
    # The same knot from the next segment's first end, and its mirror images.
    assert _z("6 1") == _z("5 2")
    assert _z("5 1") == _z("6 2") != _z("5 2")


def test_the_portal_feeds_half_a_segment_away():
    """What the census did, kept behind ``--reader portal`` to measure it."""
    portal = _z("5 2", "portal")
    assert portal == _z("5 1", "portal") == _z("6 2", "portal")
    assert abs(portal - _z("5 2")) / abs(portal) > 0.02


def test_the_row_says_where_each_engine_feeds():
    feed = census.deck_feed(DECK.format(feed="5 2"))
    assert feed["nec5_drives"] == "end of segment (knot)"
    assert (feed["momwire_drives"], feed["offset_m"]) == ("as NEC-5", 0.0)
    assert census.deck_feed(DECK.format(feed="5 2"), "portal")["offset_m"] == 0.5


def test_a_refusal_keeps_its_sentence_and_never_goes_to_the_portal(monkeypatch):
    monkeypatch.setattr(
        "momwire.portal.run_deck", lambda *_: pytest.fail("rerouted to the portal")
    )
    deck = DECK.format(feed="5 2").replace("XQ", "ZZ")
    rec = census.run_one_in_process(deck)
    assert rec["status"] == "error" and not rec["z"]
    assert "ZZ is not a card" in rec["error"]


def test_the_report_names_the_basis_it_asked_for():
    basis = census.environment_meta(1, "nec5")["basis"]
    assert (basis["name"], basis["degree"]) == ("bs2", 2)
    assert " bs2 " in f"{basis['banner']} "
