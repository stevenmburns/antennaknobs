"""Files › Source for an EZNEC ``.ez`` is AK's labelled export deck
(AK#2403 stage 4).

An ``.ez`` is binary, and the importer's own card text (`EzImport.nec_text`)
is its internal form, not a deck: it imitated EZNEC's export, ran nowhere,
and wrote ``GE 1`` for a buried wire. The Source tab now shows the deck the
gear menu's download writes in the file's dialect, at the file's frequency and
ground, with a note saying what it is; or that writer's refusal by name.

Every model here is invented, written by this repo's test writer, except the
seven EZNEC-written fixtures under ``tests/fixtures/ez_lonney9_1958`` (MIT,
see their NOTICE). No solve and no engine binary.
"""

from __future__ import annotations

import zlib
from base64 import urlsafe_b64encode
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import antennaknobs.web.server as server
import antennaknobs.nec5_station as station
import antennaknobs.web.adapter as adapter
import antennaknobs.web.cost as cost
from antennaknobs.ez_import import export_dialect, read_ez
from antennaknobs.web import decks
from antennaknobs.web.examples import REGISTRY
from tests.test_ez_import_1958 import DIPOLE, engine_block, ez_file, virtual_block

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ez_lonney9_1958"
NEC5 = engine_block(8, "Ext NEC-5")
NEC4 = engine_block(4, "NEC-4")
# A 7 MHz quarter-wave vertical fed 0.5 m up its base, over four 10 m radials
# that slope from its foot down to 0.3 m into the soil.
VERTICAL = [(0.0, 0.0, 0.0, 0.0, 0.0, 10.4, 0.002, 21)] + [
    (0.0, 0.0, 0.0, x, y, -0.3, 0.002, 9)
    for x, y in ((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0), (0.0, -10.0))
]
# EZNEC's virtual segment: a short wire 100 m out that the virtual-segment
# block names, here fed and joined to the dipole's centre by 3 m of 50-ohm
# line.
VWIRE = (100.0, 100.0, 100.0, 100.0, 100.0, 101.0, 0.001, 2)


def buried(engine=NEC5) -> bytes:
    return ez_file(
        VERTICAL,
        freq=7.1,
        title="buried radials",
        sources=((1, 5.0, 1.0, 0.0, "V"),),
        ground="R",
        blocks=[] if engine is None else [engine],
    )


def virtual_feed() -> bytes:
    return ez_file(
        [*DIPOLE, VWIRE],
        title="virtual feed",
        sources=((2, 25.0, 1.0, 0.0, "V"),),
        lines=((2, 25.0, 1, 50.0, 50.0, 3.0, 1.0),),
        blocks=[virtual_block([1, 2], 2), NEC5],
        counts=(0, 0, 0, 2),
    )


@pytest.fixture()
def client(monkeypatch):
    st = server._DECK_SETTINGS
    monkeypatch.setattr(server, "_DECK_OPENS", decks.RateLimiter(st.opens_per_min))
    monkeypatch.setattr(server, "_DECK_GATE", decks.DeckGate(st))
    store = decks.DeckStore(st, server._register_deck, server._unregister_deck)
    monkeypatch.setattr(server, "_DECK_STORE", store)
    yield TestClient(server.app)
    for key in list(server.EXAMPLES):
        if decks.is_deck(key):
            del server.EXAMPLES[key]


def _open(client, raw: bytes, name: str, dialect: str | None = None) -> str:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    z = urlsafe_b64encode(c.compress(raw) + c.flush()).decode().rstrip("=")
    body = {"name": name, "z": z}
    if dialect is not None:
        body["dialect"] = dialect
    r = client.post("/deck", json=body)
    assert r.status_code == 200, r.text
    return r.json()["key"]


def _source(client, key: str) -> dict:
    r = client.post("/design_source", json={"geometry": key})
    assert r.status_code == 200, r.text
    return r.json()


def _download(client, key: str, dialect: str) -> str:
    """The gear menu's download of that dialect, at the file's own settings."""
    ex = server.example_for(key)
    req = server._file_settings_request(ex, key)
    r = client.post("/export_nec", json={**req, "dialect": dialect})
    assert r.status_code == 200, r.text
    return r.text


# --- the deck, labelled --------------------------------------------------------------


def test_an_ez_shows_the_export_deck_of_its_dialect_labelled_as_aks(client):
    raw = ez_file(DIPOLE, title="labelled dipole", blocks=[NEC5])
    key = _open(client, raw, "dp.ez")
    src = _source(client, key)
    assert src["available"] is True
    assert (src["filename"], src["language"], src["dialect"]) == (
        "dp.nec5.nec",
        "nec",
        "nec5",
    )
    # The download's bytes: one writer per dialect, at the file's settings.
    assert src["text"] == _download(client, key, "nec5")
    # A deck that runs: an execute card, which the importer's text never had.
    assert "\nXQ 0\nEN\n" in src["text"]
    # Labelled: whose deck, which dialect, meant to run as-is, not EZNEC's.
    note = src["note"]
    assert note.startswith("AK's NEC-5 deck for dp.ez")
    assert "run as-is in a NEC-5 engine" in note
    assert "not EZNEC's own export" in note
    assert "Download NEC-5 .nec" in note
    # And never the importer's internal text.
    listing = read_ez(raw, name="dp.ez").nec_text
    assert src["text"] != listing
    assert "(EZNEC .ez)" not in src["text"]


@pytest.mark.parametrize(
    ("blocks", "reading", "dialect", "suffix", "why"),
    [
        ((), None, "nec2", ".nec", "the file's engine setting"),
        ((NEC4,), None, "nec4", ".nec4.nec", "the file's engine setting"),
        ((NEC5,), None, "nec5", ".nec5.nec", "the file's engine setting"),
        ((), "nec5", "nec5", ".nec5.nec", "opened in the NEC-5 reading"),
        ((NEC5,), "nec2", "nec2", ".nec", "opened in the NEC-2 reading"),
    ],
)
def test_the_dialect_is_the_reading_chosen_else_the_files_engine(
    client, blocks, reading, dialect, suffix, why
):
    raw = ez_file(DIPOLE, blocks=list(blocks))
    assert export_dialect(read_ez(raw).model, reading) == dialect
    key = _open(client, raw, "m.ez", reading)
    src = _source(client, key)
    assert src["available"] is True and src["dialect"] == dialect
    assert src["filename"] == f"m{suffix}"
    assert f"({why})" in src["note"]
    assert src["text"] == _download(client, key, dialect)


# --- a buried wire: GE -1, which the importer's text got wrong ------------------------


@pytest.mark.parametrize(("engine", "ge"), [(NEC5, "GE -1 0"), (NEC4, "GE -1")])
def test_a_buried_radial_vertical_shows_ge_minus_1(client, engine, ge):
    raw = buried(engine)
    # The importer's internal text wrote GE 1 here (AK#2403's comment): a
    # wrong answer under NEC-5, and refused by name by momwire.
    assert "\nGE 1\n" in read_ez(raw).nec_text
    src = _source(client, _open(client, raw, "vert.ez"))
    assert src["available"] is True, src.get("reason")
    ge_cards = [ln for ln in src["text"].splitlines() if ln.startswith("GE")]
    assert ge_cards == [ge]
    # Below the surface: the radials' far ends.
    assert "-0.3" in src["text"] or "-3.000000E-01" in src["text"]


def test_a_buried_wire_in_a_nec2_file_is_refused_by_name(client):
    """NEC-2 has no below-ground medium: the NEC-2 writer refuses, naming
    the wire and the dialect, and the Source tab shows that sentence."""
    src = _source(client, _open(client, buried(engine=None), "vert2.ez"))
    assert src["available"] is False and src["dialect"] == "nec2"
    assert "text" not in src
    reason = src["reason"]
    assert reason.startswith("AK's NEC-2 deck for vert2.ez")
    assert "cannot be written" in reason
    assert "below z=0" in reason and "NEC-2" in reason


# --- a virtual segment: the far wire and its 1E10 pin, or the refusal ----------------


def test_a_virtual_segment_ez_shows_its_pinned_far_wire(client):
    """The export writers spell the network (AK#2403 stage 3): the Source
    tab shows the deck, its line a TL card and the virtual node a far
    phantom knot pinned by a 1E10-ohm load, the download's text exactly."""
    key = _open(client, virtual_feed(), "vfeed.ez")
    src = _source(client, key)
    assert src["dialect"] == "nec5"
    assert src["available"] is True, src.get("reason")
    text = src["text"]
    assert text == _download(client, key, "nec5")
    pins = [ln.split() for ln in text.splitlines() if ln.startswith("LD 4 ")]
    assert any(float(p[5]) >= 1e10 for p in pins), text
    assert any(ln.startswith("TL ") for ln in text.splitlines()), text


# --- the measuring solve takes the solve gate (AK#2403 stage 3) ----------------------


@pytest.fixture
def solves(monkeypatch):
    """Every measuring solve a writer starts, with the token it carried."""
    seen = []
    real = station._measuring_engine

    def spy(builder, ground, cancel, require_gate):
        engine = real(builder, ground, cancel, require_gate)  # refuses first
        seen.append(cancel)
        return engine

    monkeypatch.setattr(station, "_measuring_engine", spy)
    return seen


def _hosted(monkeypatch):
    monkeypatch.setattr(server, "_HOSTED", True)
    monkeypatch.setattr(adapter, "_HOSTED", True)


def test_a_hosted_virtual_segment_ez_solves_once_through_the_gate(
    client, monkeypatch, solves
):
    _hosted(monkeypatch)
    key = _open(client, virtual_feed(), "vfeed.ez")
    src = _source(client, key)
    assert src["available"] is True, src.get("reason")
    assert any(ln.startswith("TL ") for ln in src["text"].splitlines())
    assert len(solves) == 1 and solves[0] is not None


def test_a_hosted_virtual_segment_ez_over_the_cap_shows_the_refusal(
    client, monkeypatch, solves
):
    _hosted(monkeypatch)
    monkeypatch.setattr(cost, "MAX_BASIS", 5)
    key = _open(client, virtual_feed(), "vfeed.ez")
    src = _source(client, key)
    assert src["available"] is False
    reason = src["reason"]
    assert reason.startswith("AK's NEC-5 deck for vfeed.ez"), reason
    assert "cannot be written: " + server.DECK_SOLVE_REFUSAL in reason, reason
    assert "over the live momwire limit of 5" in reason, reason
    assert "text" not in src
    assert solves == []


# --- the EZNEC-written fixtures ------------------------------------------------------


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.ez")), ids=lambda p: p.stem)
def test_every_ez_fixture_shows_a_deck_or_a_refusal_never_the_listing(client, path):
    raw = path.read_bytes()
    key = _open(client, raw, path.name)
    src = _source(client, key)
    dialect = export_dialect(read_ez(raw, name=path.name).model)
    assert src["dialect"] == dialect
    word = server._DECK_WORDS[dialect]
    if src["available"]:
        assert src["text"] == _download(client, key, dialect)
        assert src["note"].startswith(f"AK's {word} deck for {path.name}")
    else:
        reason = src["reason"]
        assert reason.startswith(f"AK's {word} deck for {path.name}")
        assert "cannot be written" in reason


# --- a designs-folder .ez -------------------------------------------------------------


def test_a_designs_folder_ez_shows_the_same_labelled_deck(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTENNAKNOBS_USER_DIR", str(tmp_path))
    monkeypatch.delenv("ANTENNAKNOBS_TRUST_USER_DESIGNS", raising=False)
    (tmp_path / "my_vert.ez").write_bytes(buried())
    client = TestClient(server.app)
    try:
        assert client.get("/examples").status_code == 200  # registers it
        src = _source(client, "user.my_vert")
        assert src["available"] is True, src.get("reason")
        assert src["filename"] == "my_vert.nec5.nec"
        assert src["note"].startswith("AK's NEC-5 deck for my_vert.ez")
        assert "GE -1 0" in src["text"].splitlines()
    finally:
        for k in [k for k in REGISTRY if k.startswith("user.")]:
            del REGISTRY[k]


def test_other_design_files_are_still_their_own_text(client):
    """Only an .ez changes: a .nec opened in the app is shown as written,
    with no note."""
    deck = "CM d\nCE\nGW 1 21 0 -5.15 10 0 5.15 10 0.001\nGE 0\nEX 0 1 11 0 1 0\nFR 0 1 0 0 14.2 0\nEN\n"
    r = client.post("/deck", json={"name": "d.nec", "text": deck})
    assert r.status_code == 200, r.text
    src = _source(client, r.json()["key"])
    assert src == {
        "available": True,
        "geometry": r.json()["key"],
        "filename": "d.nec",
        "language": "nec",
        "text": deck,
    }


def test_design_source_is_callable_without_a_request():
    """`.github/scripts/wheel_solve_smoke.py` calls the endpoint directly,
    with no Starlette request (the wheel-smoke cell that caught this). The
    gated `.ez` path takes the request only to stop a solve on disconnect, so
    the endpoint must still answer without one."""
    import asyncio

    geometry = next(iter(server.EXAMPLES))
    src = asyncio.run(server.design_source_endpoint({"geometry": geometry}))
    assert src["geometry"] == geometry and "available" in src
