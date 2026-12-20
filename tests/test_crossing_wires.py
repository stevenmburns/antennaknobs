"""Two wires that touch anywhere but at a shared end are refused by name, on
every engine, before any solve.

Every engine here joins wires only where their ENDS meet. A model whose two
wires pass through each other between their ends -- an X drawn as two whole
wires -- therefore solves as an insulated crossover, not the joint the drawing
shows. NEC-5 and momwire solve such a deck silently; EZNEC, NEC-4.2 and PyNEC
(nec2++'s `GEOMETRY DATA ERROR -- WIRE #.. INTERSECTS WIRE #..`) refuse it.
Measured on bs2 at 146 MHz for a dipole with a parasitic crossing it: about
71+j6 ohm unjoined, 66+j164 ohm joined, and 71+j6 with the parasitic raised
2 mm -- so a user who meant the joint silently got the crossover.

The refusal is `wire_catalog.refuse_crossing_wires`, run by
`SimulationEngine._coerce_wire_tuples`, which every engine builds its geometry
from (the same seam as `refuse_degenerate_segments`). All the geometry below is
invented for the test.
"""

from __future__ import annotations

import json
import re
from types import MappingProxyType

import pytest
from fastapi.testclient import TestClient

from antennaknobs import AntennaBuilder
from antennaknobs.file_designs import builder_from_text
from antennaknobs.wire_catalog import (
    Wire,
    WireSpec,
    crossing_wires_refusal,
    refuse_crossing_wires,
    split_crossings,
)

R = 0.001  # every wire's radius below, unless a test says otherwise
SPEC = WireSpec(radius=R)

# A 146 MHz dipole along y, fed in the middle, and a parasitic along x 0.3 m
# away in z ... except where a test puts it through the dipole.
HALF = 0.5


def _labels(tups):
    return [f"wire {i + 1}" for i in range(len(tups))]


def _refusal(tups, radius=R):
    return crossing_wires_refusal(tups, _labels(tups), radius)


# --------------------------------------------------------------------------
# the rule
# --------------------------------------------------------------------------


_NOTE = (
    "For comparison: licensed NEC-5 solves such a crossing as two unconnected "
    "wires unless it falls on the middle of a segment of both, where NEC-5 "
    "(and momwire's razor2p) solves them as connected; licensed NEC-4.2 "
    "refuses it."
)


def test_a_crossing_between_both_wires_ends_is_refused():
    dipole = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None)
    # 20 segments on the parasitic: the crossing is mid-segment on both.
    parasitic = ((-0.4, 0.013, 2.0), (0.4, 0.013, 2.0), 20, None)
    message = _refusal([dipole, parasitic])
    assert message == (
        "wire 1 and wire 2 cross at (0, 0.013, 2) m, between the ends of both, "
        "and no engine joins wires there: they would solve as two wires passing "
        "through each other. If they are meant to be joined, put a junction at "
        "the crossing (split both wires there so four ends meet); if not, move "
        "one off the other so their axes are at least 2 mm apart (the sum of "
        "their radii), or, to solve them as idealized wires passing through "
        "each other, mark one of them as passing through: `passes_through=True` "
        "on its `WireSpec` in a design, or `CM antennaknobs: passes_through "
        "<tag>` in a NEC deck. For comparison: licensed NEC-5 solves such a "
        "crossing as two unconnected wires unless it falls on the middle of a "
        "segment of both, where NEC-5 (and momwire's razor2p) solves them as "
        "connected; licensed NEC-4.2 refuses it."
    )


def test_a_crossing_on_both_wires_knots_is_still_refused():
    """A knot is not a junction: the engines join wire ENDS, so two whole
    wires crossing exactly where both have a segment boundary are unjoined
    too (an opened NEC deck is cut there by the importer, see below)."""
    dipole = ((0, -HALF, 2.0), (0, HALF, 2.0), 20, None)
    parasitic = ((-0.4, 0.0, 2.0), (0.4, 0.0, 2.0), 20, None)
    assert _refusal([dipole, parasitic]).startswith("wire 1 and wire 2 cross at")


def test_wires_inside_the_sum_of_their_radii_touch_and_are_refused():
    dipole = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None)
    above = ((-0.4, 0.013, 2.0019), (0.4, 0.013, 2.0019), 20, None)
    assert _refusal([dipole, above]).startswith("wire 1 and wire 2 cross at")


def test_wires_further_apart_than_the_sum_of_their_radii_are_served():
    dipole = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None)
    for dz in (0.0021, 0.3):
        above = ((-0.4, 0.013, 2.0 + dz), (0.4, 0.013, 2.0 + dz), 20, None)
        assert _refusal([dipole, above]) is None, dz


def test_the_radius_is_each_wires_own():
    """A fat wire reaches further: 10 mm + 1 mm touch at 10.5 mm."""
    dipole = Wire((0, -HALF, 2.0), (0, HALF, 2.0), 21, spec=WireSpec(radius=0.01))
    above = Wire((-0.4, 0.013, 2.0105), (0.4, 0.013, 2.0105), 20, spec=SPEC)
    assert _refusal([dipole, above]).startswith("wire 1 and wire 2 cross at")
    clear = Wire((-0.4, 0.013, 2.0115), (0.4, 0.013, 2.0115), 20, spec=SPEC)
    assert _refusal([dipole, clear]) is None


def test_a_proper_x_junction_is_served():
    """Both wires split at the crossing: four wire ends meet at one point."""
    c = (0.0, 0.013, 2.0)
    tups = [
        ((0, -HALF, 2.0), c, 10, None),
        (c, (0, HALF, 2.0), 10, None),
        ((-0.4, 0.013, 2.0), c, 10, None),
        (c, (0.4, 0.013, 2.0), 10, None),
    ]
    assert _refusal(tups) is None


def test_a_proper_t_junction_is_served():
    """The bar split where the stem meets it: three ends at one point."""
    c = (0.0, 0.013, 2.0)
    tups = [
        ((0, -HALF, 2.0), c, 10, None),
        (c, (0, HALF, 2.0), 10, None),
        (c, (0.4, 0.013, 2.0), 10, None),
    ]
    assert _refusal(tups) is None


def test_a_t_whose_bar_is_not_split_is_refused():
    bar = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None)
    stem = ((0.4, 0.013, 2.0), (0.0, 0.013, 2.0), 10, None)
    assert _refusal([bar, stem]) == (
        "wire 2's end p1 touches wire 1 at (0, 0.013, 2) m, between wire 1's "
        "ends, and no engine joins wires there: they would solve as two wires "
        "that touch without meeting. If they are meant to be joined, put a "
        "junction there (split wire 1 at that point so the ends meet); if not, "
        "move one off the other so their axes are at least 2 mm apart (the sum "
        "of their radii), or, to solve them as idealized wires passing through "
        "each other, mark one of them as passing through: `passes_through=True` "
        "on its `WireSpec` in a design, or `CM antennaknobs: passes_through "
        "<tag>` in a NEC deck. For comparison: licensed NEC-5 solves such a "
        "crossing as two unconnected wires unless it falls on the middle of a "
        "segment of both, where NEC-5 (and momwire's razor2p) solves them as "
        "connected; licensed NEC-4.2 refuses it."
    )


def test_a_crossing_near_a_junction_but_not_on_it_is_refused():
    """A T split 5 mm from where the stem lands: the junction exists, but
    the stem touches the bar's other piece, not the junction."""
    c = (0.0, 0.0, 2.0)
    tups = [
        ((0, -HALF, 2.0), c, 10, None),
        (c, (0, HALF, 2.0), 10, None),
        ((0.4, 0.005, 2.0), (0.0, 0.005, 2.0), 10, None),
    ]
    message = _refusal(tups)
    assert message.startswith(
        "wire 3's end p1 touches wire 2 at (0, 0.005, 2) m, between wire 2's ends"
    ), message


def test_two_ends_that_touch_without_meeting_are_refused():
    a = ((0, -HALF, 2.0), (0, 0.0, 2.0), 10, None)
    b = ((0.4, 0.0, 2.0), (0.0005, 0.0, 2.0), 10, None)
    assert _refusal([a, b]).startswith(
        "wire 1's end p1 and wire 2's end p1 are 0.5 mm apart: their conductors "
        "touch, but the ends are not the same point"
    )


def test_wires_sharing_an_end_are_served_at_any_angle():
    for dx in (0.4, 0.01, 0.0001):
        a = ((0, -HALF, 2.0), (0, 0.0, 2.0), 10, None)
        b = ((0, 0.0, 2.0), (dx, -HALF, 2.0), 10, None)
        assert _refusal([a, b]) is None, dx


def test_parallel_wires_are_not_judged():
    """Collinear pieces meet end to end, a duplicate is momwire's to serve or
    refuse (momwire#1042), and partial overlaps are served today: nec2++ does
    not judge parallel pairs either."""
    w = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None)
    piece = ((0, -0.2, 2.0), (0, 0.2, 2.0), 5, None)
    beside = ((0.001, -HALF, 2.0), (0.001, HALF, 2.0), 21, None)
    assert _refusal([w, w]) is None
    assert _refusal([w, piece]) is None
    assert _refusal([w, beside]) is None


def test_the_first_pair_in_wire_order_is_named():
    a = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None)
    b = ((-0.4, 0.013, 2.0), (0.4, 0.013, 2.0), 20, None)
    c = ((-0.4, 0.2, 2.0), (0.4, 0.2, 2.0), 20, None)
    assert _refusal([a, b, c]).startswith("wire 1 and wire 2 cross")
    assert _refusal([b, c, a]).startswith("wire 1 and wire 3 cross")


def test_refuse_names_wires_by_their_own_names():
    a = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None, "driven")
    b = ((-0.4, 0.013, 2.0), (0.4, 0.013, 2.0), 20, None)
    with pytest.raises(ValueError, match=r"^wire 1 'driven' and wire 2 cross at"):
        refuse_crossing_wires([a, b])


# --------------------------------------------------------------------------
# the seam: every engine, a Python design and an opened deck
# --------------------------------------------------------------------------


class _Crossed(AntennaBuilder):
    """A 146 MHz dipole with a parasitic through it, mid-segment on both."""

    label = "crossed"
    default_params = MappingProxyType({"freq": 146.0, "lift": 0.0})

    def build_wires(self):
        z = 2.0 + self.lift
        return [
            ((0, -HALF, 2.0), (0, HALF, 2.0), 21, 1 + 0j),
            ((-0.4, 0.013, z), (0.4, 0.013, z), 20, None),
        ]

    def build_wire_material(self):
        return SPEC


_CROSS_WORDS = r"^wire 1 and wire 2 cross at \(0, 0\.013, 2\) m, between the ends"


def _engines():
    from antennaknobs.engines import opennec as opennec_mod
    from antennaknobs.engines import pynec as pynec_mod

    out = {"momwire-bs2": None, "momwire-razor2p": None}
    if pynec_mod.nec is not None:
        out["pynec"] = None
    if opennec_mod.porty is not None:
        out["opennec"] = None
    return [*out, "nec2", "nec42", "nec5"]


def _build(engine, builder, monkeypatch):
    from antennaknobs.engines import nec2, nec5, nec42
    from antennaknobs.engines.momwire import MomwireEngine
    from antennaknobs.engines.opennec import OpenNECEngine
    from momwire import RazorSolver
    from antennaknobs.engines.pynec import PyNECEngine

    # The external engines are built without their binary: the refusal comes
    # before any binary is looked for or run.
    monkeypatch.setattr(nec2.NEC2Engine, "_resolve_exe", lambda self, exe: "nec2")
    monkeypatch.setattr(nec42.NEC42Engine, "_resolve_exe", lambda self, exe: "nec42")
    return {
        "momwire-bs2": lambda: MomwireEngine(builder, ground=None),
        "momwire-razor2p": lambda: MomwireEngine(
            builder, ground=None, solver=RazorSolver
        ),
        "pynec": lambda: PyNECEngine(builder, ground=None),
        "opennec": lambda: OpenNECEngine(builder, ground=None),
        "nec2": lambda: nec2.NEC2Engine(builder, ground=None),
        "nec42": lambda: nec42.NEC42Engine(builder, ground=None),
        "nec5": lambda: nec5.NEC5Engine(builder, ground=None, require_exe=False),
    }[engine]()


@pytest.mark.parametrize("engine", _engines())
def test_every_engine_refuses_a_python_design_before_solving(engine, monkeypatch):
    with pytest.raises(ValueError, match=_CROSS_WORDS):
        _build(engine, _Crossed(), monkeypatch)


@pytest.mark.parametrize("engine", ["momwire-bs2", "momwire-razor2p"])
def test_the_same_design_lifted_clear_is_served(engine, monkeypatch):
    eng = _build(engine, _Crossed(params={"freq": 146.0, "lift": 0.3}), monkeypatch)
    z = complex(eng.impedance()[0])
    assert z.real > 0.0


CROSSED_DECK = """CM invented: a dipole with a parasitic through it, no junction
CE
GW 1 21 0 -0.5 2 0 0.5 2 0.001
GW 2 20 -0.4 0.013 2 0.4 0.013 2 0.001
GE 0
EX 0 1 11 0 1 0
FR 0 1 0 0 146 0
EN
"""


def test_an_opened_deck_is_refused_by_its_gw_tags():
    builder = builder_from_text("crossed.nec", CROSSED_DECK)()
    from antennaknobs.engines.momwire import MomwireEngine

    with pytest.raises(
        ValueError,
        match=r"^wire 1 \(tag 1\) 'feed' and wire 2 \(tag 2\) cross at \(0, 0\.013",
    ) as raised:
        MomwireEngine(builder, ground=None)
    # The way out names the wire flag and the deck card.
    assert "`CM antennaknobs: passes_through <tag>` in a NEC deck" in str(raised.value)
    assert str(raised.value).endswith(_NOTE)


# The parasitic crosses the dipole on both wires' segment boundaries (NEC
# joins segment ends there, and the importer cuts both wires so the engines
# join them too), and a third wire crosses the dipole mid-segment.
CUT_DECK = """CM invented: a joined X and a crossing that is not joined
CE
GW 1 20 0 -0.5 2 0 0.5 2 0.001
GW 2 20 -0.4 0 2 0.4 0 2 0.001
GW 3 20 -0.4 0.237 2 0.4 0.237 2 0.001
GE 0
EX 0 1 5 0 1 0
FR 0 1 0 0 146 0
EN
"""


def test_a_deck_cut_at_its_joints_names_the_tags_it_was_cut_from():
    builder = builder_from_text("cut.nec", CUT_DECK)()
    from antennaknobs.engines.momwire import MomwireEngine

    assert len(builder.build_wires()) > 3  # cut at the joined X
    with pytest.raises(
        ValueError, match=r"^wire tag 1 and wire tag 3 cross at \(0, 0\.237, 2\) m"
    ):
        MomwireEngine(builder, ground=None)


def test_a_deck_joined_at_its_knots_is_served():
    joined = CUT_DECK.replace("GW 3 20 -0.4 0.237 2 0.4 0.237 2 0.001\n", "")
    builder = builder_from_text("joined.nec", joined)()
    from antennaknobs.engines.momwire import MomwireEngine

    assert complex(MomwireEngine(builder, ground=None).impedance()[0]).real > 0.0


# --------------------------------------------------------------------------
# the web app: an opened deck's live solve, sweep and SimNEC tab
# --------------------------------------------------------------------------


def _open(monkeypatch, text, name):
    import base64
    import zlib

    from antennaknobs.web import decks, server

    st = server._DECK_SETTINGS
    monkeypatch.setattr(server, "_DECK_OPENS", decks.RateLimiter(st.opens_per_min))
    monkeypatch.setattr(server, "_DECK_GATE", decks.DeckGate(st))
    store = decks.DeckStore(st, server._register_deck, server._unregister_deck)
    monkeypatch.setattr(server, "_DECK_STORE", store)
    client = TestClient(server.app)
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = c.compress(text.encode()) + c.flush()
    payload = {
        "name": name,
        "z": base64.urlsafe_b64encode(packed).decode().rstrip("="),
    }
    r = client.post("/deck", json=payload)
    assert r.status_code == 200, r.text
    return client, r.json()["key"]


@pytest.fixture()
def _deck_store():
    from antennaknobs.web import decks, server

    yield
    for key in list(server.EXAMPLES):
        if decks.is_deck(key):
            del server.EXAMPLES[key]


@pytest.fixture()
def opened(monkeypatch, _deck_store):
    return _open(monkeypatch, CROSSED_DECK, "crossed.nec")


_DECK_WORDS = (
    r"wire 1 \(tag 1\) 'feed' and wire 2 \(tag 2\) cross at \(0, 0\.013, 2\) m"
)


def test_the_live_solve_refuses_an_opened_deck_by_name(opened):
    client, key = opened
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"geometry": key, "_session": "s1", "_seq": 1}))
        out = json.loads(ws.receive_text())
    assert re.search(_DECK_WORDS, out.get("error", "")), out
    assert _NOTE in out["error"], out


def test_the_sweep_refuses_an_opened_deck_by_name(opened):
    client, key = opened
    r = client.post(
        "/sweep", json={"geometry": key, "_session": "s1", "freqs_mhz": [146.0]}
    )
    text = r.text
    assert re.search(_DECK_WORDS, text), text
    assert _NOTE in json.loads(text).get("error", text), text


def test_the_simnec_tab_says_the_same_as_the_solve(opened):
    """The SimNEC export builds its deck through the same engine seam, so it
    refuses with the solve's sentence, not nec2++'s INTERSECTS message."""
    client, key = opened
    out = client.post("/design_ssn", json={"geometry": key}).json()
    assert out["available"] is False
    assert re.match(_DECK_WORDS, out["reason"]), out
    assert _NOTE in out["reason"], out


# --------------------------------------------------------------------------
# the override: a wire that passes through others (WireSpec.passes_through)
# --------------------------------------------------------------------------

THROUGH = WireSpec(radius=R, passes_through=True)


class _Through(_Crossed):
    """The parasitic passes through the dipole: the flag on ONE wire only."""

    def build_wires(self):
        dipole, parasitic = super().build_wires()
        return [dipole, Wire(*parasitic, spec=THROUGH)]


def _notes(eng):
    return [a for a in eng.advisories if a.get("category") == "UnjoinedCrossing"]


def test_a_flag_on_either_wire_of_the_pair_allows_it():
    dipole = ((0, -HALF, 2.0), (0, HALF, 2.0), 21, None)
    parasitic = ((-0.4, 0.013, 2.0), (0.4, 0.013, 2.0), 20, None)
    for flagged in (0, 1):
        tups = [dipole, parasitic]
        tups[flagged] = Wire(*tups[flagged], spec=THROUGH)
        assert _refusal(tups) is None, flagged
        allowed, refused = split_crossings(tups, _labels(tups), R)
        assert refused is None and [(c.i, c.j) for c in allowed] == [(0, 1)]


def test_a_flagged_wire_allows_every_crossing_it_makes_and_no_other():
    """A boom flagged to pass through two elements; a third element crossed
    by an unflagged wire still refuses."""
    boom = Wire((0, -1.0, 2.0), (0, 1.0, 2.0), 41, spec=THROUGH)
    a = ((-0.4, -0.5013, 2.0), (0.4, -0.5013, 2.0), 20, None)
    b = ((-0.4, 0.5013, 2.0), (0.4, 0.5013, 2.0), 20, None)
    assert _refusal([boom, a, b]) is None
    allowed, _ = split_crossings([boom, a, b], _labels([boom, a, b]), R)
    assert [(c.i, c.j) for c in allowed] == [(0, 1), (0, 2)]
    # An unflagged strut through element b refuses, flagged boom or not.
    strut = ((0.2013, 0.3, 2.0), (0.2013, 0.7, 2.0), 9, None)
    assert _refusal([boom, a, b, strut]).startswith(
        "wire 3 and wire 4 cross at (0.2013, 0.5013, 2) m"
    )


@pytest.mark.parametrize("engine", ["momwire-bs2", "momwire-razor2p", "pynec"])
def test_a_passing_wire_solves_and_says_so(engine, monkeypatch):
    if engine == "pynec" and "pynec" not in _engines():
        pytest.skip("PyNEC is not installed")
    eng = _build(engine, _Through(), monkeypatch)
    z = complex(eng.impedance()[0])
    assert z.real > 0.0
    (note,) = _notes(eng)
    assert note["text"].startswith(
        "Solved as an idealized crossing with no junction, as the wires declare "
        "(passes_through): wire 1 and wire 2 cross at (0, 0.013, 2) m. The "
        "wires pass through each other unjoined"
    ), note


def test_pynec_keeps_its_validator_without_an_allowed_pair(monkeypatch):
    """The nec2++ check steps aside only for a design that has an allowed
    pair: a flagged wire touching nothing leaves it on."""
    eng = _build("pynec", _Through(params={"freq": 146.0, "lift": 0.3}), monkeypatch)
    assert eng._check_intersections is True
    assert _build("pynec", _Through(), monkeypatch)._check_intersections is False


def test_a_passing_crossing_is_the_limit_of_an_insulated_one(monkeypatch):
    """Zero spacing against 2 mm of clearance: the same answer to a few
    tenths of an ohm (Steve measured 71+j6.3 against 71+j5.8 on bs2)."""
    crossed = complex(_build("momwire-bs2", _Through(), monkeypatch).impedance()[0])
    clear = complex(
        _build(
            "momwire-bs2",
            _Through(params={"freq": 146.0, "lift": 0.0021}),
            monkeypatch,
        ).impedance()[0]
    )
    assert abs(crossed - clear) < 0.02 * abs(clear), (crossed, clear)


@pytest.mark.parametrize("engine", ["momwire-bs2", "momwire-razor2p"])
def test_the_flag_changes_nothing_without_a_crossing(engine, monkeypatch):
    plain = _build(engine, _Crossed(params={"freq": 146.0, "lift": 0.3}), monkeypatch)
    flagged = _build(engine, _Through(params={"freq": 146.0, "lift": 0.3}), monkeypatch)
    assert complex(flagged.impedance()[0]) == complex(plain.impedance()[0])
    assert _notes(flagged) == [] and _notes(plain) == []


THROUGH_DECK = CROSSED_DECK.replace(
    "CE\n", "CM antennaknobs: passes_through 2\nCE\n", 1
)


def _flags(builder):
    from antennaknobs.wire_catalog import passes_through

    return [passes_through(t) for t in builder.build_wires()]


def test_a_deck_marks_its_wires_with_the_card():
    from antennaknobs.engines.momwire import MomwireEngine

    builder = builder_from_text("through.nec", THROUGH_DECK)()
    assert _flags(builder) == [False, True]
    eng = MomwireEngine(builder, ground=None)
    assert complex(eng.impedance()[0]).real > 0.0
    (note,) = _notes(eng)
    assert (
        "wire 1 (tag 1) 'feed' and wire 2 (tag 2) cross at (0, 0.013, 2) m"
        in note["text"]
    )
    # Case, spacing and commas are not the deck's business; cards add up.
    loose = CROSSED_DECK.replace(
        "CE\n",
        "CM  AntennaKnobs:   Passes_Through 1,\nCM antennaknobs: passes_through 2\nCE\n",
    )
    assert _flags(builder_from_text("loose.nec", loose)()) == [True, True]
    assert _flags(builder_from_text("plain.nec", CROSSED_DECK)()) == [False, False]


@pytest.mark.parametrize(
    ("card", "words"),
    [
        ("passes_through 7", r"names GW tag 7, which no GW card in the deck carries"),
        ("passes_through two", r"'two' is not a GW tag"),
        ("passes_through", r"names no wire"),
    ],
)
def test_a_card_that_names_no_wire_is_refused_by_name(card, words):
    text = CROSSED_DECK.replace("CE\n", f"CM antennaknobs: {card}\nCE\n", 1)
    with pytest.raises(ValueError, match=words):
        builder_from_text("bad.nec", text)


def test_every_piece_of_a_cut_wire_inherits_the_flag():
    """CUT_DECK's tag 1 is cut at the joined X (and around its feed): every
    piece passes through, so tag 3's crossing stands, and the export writes
    each piece's new tag back."""
    from antennaknobs.engines.momwire import MomwireEngine
    from antennaknobs.nec_export import export_nec

    text = CUT_DECK.replace("CE\n", "CM antennaknobs: passes_through 1\nCE\n", 1)
    builder = builder_from_text("cut.nec", text)()
    wires = builder.build_wires()
    assert len(wires) > 3
    flags = _flags(builder)
    from antennaknobs.network import as_wire

    on_tag1 = [
        abs(as_wire(w).p0[0]) < 1e-12 and abs(as_wire(w).p1[0]) < 1e-12 for w in wires
    ]
    assert flags == on_tag1 and sum(flags) > 1
    eng = MomwireEngine(builder, ground=None)
    (note,) = _notes(eng)
    assert "wire tag 1" in note["text"] and "wire tag 3" in note["text"]

    exported = export_nec(builder, ground=None)
    cards = [ln for ln in exported.splitlines() if "passes_through" in ln]
    assert cards, exported
    again = builder_from_text("again.nec", exported)()
    assert sum(_flags(again)) == sum(flags)
    MomwireEngine(again, ground=None)  # still allowed after the round trip


def test_the_nec_export_writes_the_card_back():
    from antennaknobs.nec_export import export_nec

    text = export_nec(_Through(), ground=None)
    assert "CM antennaknobs: passes_through 2" in text.splitlines()
    again = builder_from_text("again.nec", text)()
    assert _flags(again) == [False, True]
    assert "passes_through" not in export_nec(
        _Crossed(params={"freq": 146.0, "lift": 0.3}), ground=None
    )


def _nec5_export(builder):
    from antennaknobs.nec5_export import export_nec5

    return export_nec5(
        builder, ground=None, design="crossed", rung="native", ground_name="free"
    )


def test_a_flagged_design_exported_as_nec5_reopens_allowed():
    from antennaknobs.engines.momwire import MomwireEngine

    text = _nec5_export(_Through())
    assert "CM antennaknobs: passes_through 2" in text.splitlines()
    again = builder_from_text("again.nec", text)()
    assert _flags(again) == [False, True]
    eng = MomwireEngine(again, ground=None)
    assert complex(eng.impedance()[0]).real > 0.0
    assert len(_notes(eng)) == 1
    assert "passes_through" not in _nec5_export(
        _Crossed(params={"freq": 146.0, "lift": 0.3})
    )


class _GradedThrough(_Crossed):
    """The flagged parasitic is graded, so the NEC-5 deck writes it as
    several chained GW cards: the card must name every one of their tags."""

    def build_wires(self):
        from antennaknobs.network import as_wire
        from antennaknobs.wire_catalog import graded_wire

        dipole, parasitic = super().build_wires()
        w = as_wire(parasitic)
        return [dipole, graded_wire(w.p0, w.p1, toward="p0", spec=THROUGH)]


def test_the_nec5_export_names_every_card_of_a_graded_flagged_wire():
    from antennaknobs.engines.momwire import MomwireEngine

    text = _nec5_export(_GradedThrough())
    gw_tags = [int(ln.split()[1]) for ln in text.splitlines() if ln.startswith("GW ")]
    assert len(gw_tags) > 2
    (card,) = [ln for ln in text.splitlines() if "passes_through" in ln]
    assert card == "CM antennaknobs: passes_through " + " ".join(map(str, gw_tags[1:]))
    again = builder_from_text("again.nec", text)()
    flags = _flags(again)
    assert flags[0] is False and all(flags[1:]), flags
    MomwireEngine(again, ground=None)  # still allowed after the round trip


def test_a_flagged_design_exported_as_ssn_reopens_allowed():
    from antennaknobs.engines.momwire import MomwireEngine
    from antennaknobs.simnec_export import export_ssn

    text = export_ssn(_Through(), freq_mhz=146.0, ground=None)
    assert "CM antennaknobs: passes_through 2\n" in text
    again = builder_from_text("again.ssn", text)()
    assert _flags(again) == [False, True]
    MomwireEngine(again, ground=None)  # still allowed after the round trip
    assert "passes_through" not in export_ssn(
        _Crossed(params={"freq": 146.0, "lift": 0.3}), freq_mhz=146.0, ground=None
    )


def test_the_hosted_design_snapshot_carries_the_flag():
    """A design .py run in the sandbox crosses back as data
    (`design_snapshot`): the flag must survive the trip."""
    from antennaknobs import design_snapshot

    wires = _Through().build_wires()
    back = design_snapshot.decode(design_snapshot.encode(wires))
    from antennaknobs.wire_catalog import passes_through

    assert [passes_through(t) for t in back] == [False, True]
    assert back == wires


def test_the_live_solve_of_a_marked_deck_carries_the_note(monkeypatch, _deck_store):
    client, key = _open(monkeypatch, THROUGH_DECK, "through.nec")
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"geometry": key, "_session": "s1", "_seq": 1}))
        out = json.loads(ws.receive_text())
    assert "error" not in out, out
    notes = [a for a in out["advisories"] if a["category"] == "UnjoinedCrossing"]
    assert len(notes) == 1, out["advisories"]
    assert re.search(_DECK_WORDS, notes[0]["text"]), notes
