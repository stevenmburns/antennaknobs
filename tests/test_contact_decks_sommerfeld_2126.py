"""Issue #2126: an opened `GN 0` deck with a wire at or below z = 0 opens on
the Sommerfeld ground (Steve, 2026-12-18).

NEC-2's `GN 0` is imported as the reflection-coefficient ground, which momwire
refuses for ground contact, a buried run and a crossing alike: the image
weight is a specular-ray coefficient, with no ray at zero clearance and no
lower medium. Such a deck now opens on Sommerfeld with the card's own soil,
says so in its import note, and labels its ground card. The deck still
records `GN 0`, every other deck keeps the ground it asked for, and a ground
the user names still wins, the reflection-coefficient ground included, which
then refuses as before.

The invented decks are 7.1 MHz over soil 13 / 0.005; the seven decks the
issue listed are momwire's own fixtures, read in place.
"""

from __future__ import annotations

import importlib
import pathlib

import numpy as np
import pytest

import antennaknobs.web.server  # noqa: F401  (registers the catalog before the adapter is imported)
from antennaknobs.engines.momwire import (
    CONTACT_REFUSAL_MARK,
    OPENED_DECK_CONTACT_HINT,
    MomwireEngine,
)
from antennaknobs.file_designs import builder_from_text
from antennaknobs.nec_import import parse_nec
from antennaknobs.web.adapter import _ui_medium, _ui_scalar

cli = importlib.import_module("antennaknobs.cli")

SOIL = (13.0, 0.005)
FAST = ("finite-fast", *SOIL)
SOMMERFELD = ("finite", *SOIL)
R = "1.0E-3"


def _deck(wires: str, gn: str = "GN 0,0,0,0,13.,.005", ge: str = "GE 1") -> str:
    return (
        "CM invented\nCE\n"
        + wires
        + f"{ge}\nFR 0,1,0,0,7.1\n{gn}\nEX 0,1,1,0,1.,0.\nXQ\nEN\n"
    )


# A base-fed vertical standing on the plane, over four buried radials.
CONTACT = _deck(
    f"GW 1,14,0.,0.,0.,0.,0.,10.,{R}\n"
    + "".join(
        f"GW {2 + k},8,0.,0.,0.,{x},{y},-0.1,{R}\n"
        for k, (x, y) in enumerate(((5.0, 0.0), (0.0, 5.0), (-5.0, 0.0), (0.0, -5.0)))
    )
)
# The bare contact case: one vertical, no radials.
TOUCH = _deck(f"GW 1,14,0.,0.,0.,0.,0.,10.,{R}\n")
# One card from z = -0.5 to 9.5, fed at its foot: the crossing #2441 splits.
CROSSING = _deck(f"GW 1,20,0.,0.,-0.5,0.,0.,9.5,{R}\n")
# A horizontal dipole buried 0.5 m down, fed at its centre.
BURIED = _deck(f"GW 1,21,-10.,0.,-0.5,10.,0.,-0.5,{R}\n").replace(
    "EX 0,1,1,", "EX 0,1,11,"
)
# The control: the same dipole 10 m up, nothing near the plane.
CLEAR = _deck(f"GW 1,21,-10.,0.,10.,10.,0.,10.,{R}\n").replace(
    "EX 0,1,1,", "EX 0,1,11,"
)
REACHING = {"contact": CONTACT, "touch": TOUCH, "crossing": CROSSING, "buried": BURIED}


def _open(text: str, dialect=None):
    return builder_from_text("deck.nec", text, dialect=dialect)


def _z(builder_cls, ground) -> complex:
    return complex(MomwireEngine(builder_cls(), ground=ground).impedance()[0])


# --- the default -------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(REACHING))
def test_a_gn0_deck_reaching_the_ground_opens_on_sommerfeld(name):
    B = _open(REACHING[name])
    ui = B.default_params["ui_params"]
    assert B.file_ground == SOMMERFELD
    assert ui["ground_seed"] == "sommerfeld"
    assert ui["ground_medium"] == {"eps_r": 13.0, "sigma": 0.005}
    assert ui["ground_card"] == "GN 0, a wire reaches the ground"
    # the deck itself still records what it asked for
    assert B.file_deck_parsed.ground_spec == FAST


@pytest.mark.filterwarnings("ignore::UserWarning")  # radials near the surface
@pytest.mark.parametrize("name", sorted(REACHING))
def test_it_solves_as_the_same_deck_on_an_explicit_sommerfeld(name):
    """The default IS the Sommerfeld solve, bit for bit, and it is served."""
    B = _open(REACHING[name])
    z = _z(B, B.file_ground)
    assert np.isfinite(z) and z.real > 0
    assert z == _z(B, SOMMERFELD)


def test_the_note_says_the_ground_changed_and_why():
    note = _open(CONTACT).default_params["ui_params"]["notes"]
    assert (
        "The deck's GN 0 asks for the reflection-coefficient ground, which "
        "cannot solve a wire that touches or goes below the ground (tags 1, "
        "2, 3, 4, ...), so it opens on the Sommerfeld ground with the same soil."
    ) in note
    assert "(tag 1)" in _open(TOUCH).default_params["ui_params"]["notes"]


def test_the_descriptor_carries_the_sommerfeld_seed():
    dp = dict(_open(CROSSING).default_params)
    assert _ui_scalar(dp, "ground_seed", None) == "sommerfeld"
    assert _ui_scalar(dp, "ground_card", None) == "GN 0, a wire reaches the ground"
    assert _ui_medium(dp) == {"eps_r": 13.0, "sigma": 0.005}


# --- what does not move ------------------------------------------------------


def test_a_gn0_deck_clear_of_the_ground_is_unchanged():
    """The control: ground, seed and note as before, and the impedance is the
    reflection-coefficient solve of the deck's own ground, bit for bit."""
    B = _open(CLEAR)
    ui = B.default_params["ui_params"]
    assert B.file_ground == FAST
    assert ui["ground_seed"] == "fast"
    assert "ground_card" not in ui
    assert "reflection-coefficient" not in ui.get("notes", "")
    z = _z(B, B.file_ground)
    assert np.isfinite(z) and z.real > 0
    assert z == _z(B, parse_nec(CLEAR, name="deck.nec", network=True).ground_spec)


@pytest.mark.parametrize(
    "gn, ground",
    [
        ("GN 2,0,0,0,13.,.005", SOMMERFELD),  # already Sommerfeld
        ("GN 1", "pec"),  # perfect ground serves contact
    ],
)
def test_a_contact_deck_on_another_ground_keeps_it(gn, ground):
    B = _open(_deck(f"GW 1,14,0.,0.,0.,0.,0.,10.,{R}\n", gn=gn))
    assert B.file_ground == ground
    assert "ground_card" not in B.default_params["ui_params"]
    assert "reflection-coefficient" not in B.default_params["ui_params"].get(
        "notes", ""
    )


def test_a_nec5_reading_of_gn0_is_sommerfeld_already_and_says_nothing_new():
    B = _open(TOUCH, dialect="nec5")
    ui = B.default_params["ui_params"]
    assert B.file_ground == SOMMERFELD
    assert ui["ground_card"] == "NEC-5 GN 0"
    assert "reflection-coefficient" not in ui.get("notes", "")


def test_the_reach_test_is_never_looser_than_the_solvers():
    """An end a hair above the plane, beyond momwire's 1e-6-of-length touch
    band, is clear: the deck keeps GN 0's ground."""
    deck = parse_nec(
        _deck(f"GW 1,14,0.,0.,1e-4,0.,0.,10.,{R}\n"), name="d.nec", network=True
    )
    assert deck.wires_reaching_ground() == ()
    deck = parse_nec(TOUCH, name="d.nec", network=True)
    assert deck.wires_reaching_ground() == (1,)


# --- an explicit choice wins -------------------------------------------------


def test_an_explicit_reflection_coefficient_ground_still_refuses():
    """The CLI's `--ground` and the app's ground switch both reach the engine
    as a named ground; naming the reflection-coefficient one on a contact
    deck is today's refusal, with the pointer to Sommerfeld, never a silent
    switch."""
    B = _open(TOUCH)
    assert cli.file_ground_default(FAST, B) == FAST
    assert cli.file_ground_default(cli._GROUND_UNSET, B) == SOMMERFELD
    with pytest.raises(NotImplementedError) as err:
        MomwireEngine(B(), ground=FAST).impedance()
    text = str(err.value)
    assert CONTACT_REFUSAL_MARK in text
    assert text.endswith(OPENED_DECK_CONTACT_HINT)


def test_the_web_requests_named_ground_is_the_one_solved():
    """The app sends the ground the switch shows; the seed only sets where the
    switch starts."""
    from antennaknobs.web.adapter import _ground_for_engine

    soil = {"eps_r": 13.0, "sigma": 0.005}
    req = {"ground": True, "ground_model": "fast", "soil": soil}
    assert _ground_for_engine(req) == FAST


# --- the decks the issue listed ----------------------------------------------

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "momwire/tests/fixtures"
# (id, path under momwire's fixtures): ground contact, then a z = 0 crossing
ISSUE_DECKS = [
    ("contact-1282-seg1end2", "eznec_crossing_source_1282/dan_seg1end2.nec"),
    ("contact-1619-hub", "eznec_exact_buried_1619/fat_hub.nec"),
    ("contact-1619-slant", "eznec_exact_buried_1619/fat_slant.nec"),
    ("contact-0800-near-field", "refusal_coverage_0800/buried_near_field.nec"),
    ("crossing-printout-screen", "bspline_printout_crossing/aca_vertical_screen.nec"),
    ("crossing-1281-through", "eznec_split_1281/dan_through.nec"),
    ("crossing-1281-n21", "eznec_split_1281/thr_n21.nec"),
]


@pytest.mark.filterwarnings("ignore::UserWarning")
@pytest.mark.parametrize(
    "rel", [p for _i, p in ISSUE_DECKS], ids=[i for i, _p in ISSUE_DECKS]
)
def test_the_issues_decks_open_on_sommerfeld_and_solve(rel):
    path = FIXTURES / rel
    B = builder_from_text(path.name, path.read_text())
    assert B.file_deck_parsed.ground_spec[0] == "finite-fast"
    assert B.file_ground[0] == "finite"
    z = _z(B, B.file_ground)
    assert np.isfinite(z) and z.real > 0
