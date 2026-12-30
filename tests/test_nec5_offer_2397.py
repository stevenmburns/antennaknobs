"""AK#2397: an untagged deck is offered its NEC-5 reading, in one line.

Steve's decision (12-18 backlog triage): content detection plus a one-line
"open as NEC-5?" offer for an untagged deck. Detection is unchanged: a deck
with no marker either way still reads as NEC-2. What is new is that the server
says so (`NecDeck.untagged`) and offers NEC-5 when the deck also reads that way
(`nec_import.nec5_offer`), and the page shows the offer beside the dialect
control. A deck with a tell, either way, or one the reader chose a dialect for,
gets no offer.

The deck is the issue's invented sleeve whip. Its ``EX 0 1 1`` is segment 1's
centre in NEC-2 and node 1 (the end of segment 1) in NEC-5, which is why the
two readings answer differently and why the reader is asked.
"""

import base64
import zlib

import pytest
from fastapi.testclient import TestClient

from antennaknobs.nec_import import nec5_offer, parse_nec
from antennaknobs.web import decks, server

SLEEVE = """\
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

# 4nec2's percentage position, which no NEC-5 segment end can spell: this one
# reads as NEC-2 only, so offering NEC-5 would offer a refusal.
NEC2_ONLY = SLEEVE.replace("EX 0 1 1 0 1 0", "EX 0 1 30% 0 1 0")


def _deck(text=SLEEVE, **kw):
    return parse_nec(text, name="sleeve.nec", network=True, **kw)


def test_an_untagged_deck_reads_nec2_and_is_offered_nec5():
    d = _deck()
    assert d.dialect == "nec2" and d.untagged
    assert nec5_offer(d, SLEEVE)


@pytest.mark.parametrize(
    "text",
    [
        "CM NEC-5\n" + SLEEVE,
        "CM ! Written by EZNEC/Pro+ v. 7.0 in NEC-5 format.\n" + SLEEVE,
        "CM ! Written by EZNEC/Pro+ v. 7.0 in NEC-2 format.\n" + SLEEVE,
        "CM dialect=nec2\n" + SLEEVE,
    ],
    ids=["cm-nec5", "eznec-nec5", "eznec-nec2", "keyed-nec2"],
)
def test_a_tell_either_way_is_no_offer(text):
    # EZNEC's NEC-2 stamp reads NEC-2 either way and leaves no reason behind,
    # so only the offer says it is a tell.
    assert not nec5_offer(_deck(text), text)


@pytest.mark.parametrize("dialect", ["nec2", "nec5"])
def test_a_chosen_dialect_is_no_offer(dialect):
    d = _deck(dialect=dialect)
    assert d.dialect_detected == "nec2" and not d.untagged
    assert not nec5_offer(d, SLEEVE)


def test_an_untagged_deck_that_does_not_read_as_nec5_is_no_offer():
    d = _deck(NEC2_ONLY)
    assert d.untagged
    assert not nec5_offer(d, NEC2_ONLY)


# --------------------------------------------------------------------------
# /deck
# --------------------------------------------------------------------------
def _payload(text=SLEEVE, name="sleeve.nec", **kw) -> dict:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = c.compress(text.encode()) + c.flush()
    return {
        "name": name,
        "z": base64.urlsafe_b64encode(packed).decode().rstrip("="),
        **kw,
    }


@pytest.fixture()
def client(monkeypatch):
    st = server._DECK_SETTINGS
    monkeypatch.setattr(server, "_DECK_OPENS", decks.RateLimiter(0))
    monkeypatch.setattr(server, "_DECK_GATE", decks.DeckGate(st))
    store = decks.DeckStore(st, server._register_deck, server._unregister_deck)
    monkeypatch.setattr(server, "_DECK_STORE", store)
    yield TestClient(server.app)
    for key in list(server.EXAMPLES):
        if decks.is_deck(key):
            del server.EXAMPLES[key]


def test_deck_offers_nec5_for_an_untagged_deck_and_taking_it_opens(client):
    auto = client.post("/deck", json=_payload()).json()
    assert auto["dialect"]["read_as"] == "nec2"
    assert auto["dialect"]["offer"] == "nec5"
    taken = client.post("/deck", json=_payload(dialect="nec5")).json()
    assert taken["key"] != auto["key"]
    assert taken["dialect"]["read_as"] == "nec5"
    assert taken["dialect"]["offer"] is None
    # Back to auto: the same key, and the offer still stands.
    again = client.post("/deck", json=_payload()).json()
    assert again["key"] == auto["key"] and again["dialect"]["offer"] == "nec5"


@pytest.mark.parametrize(
    ("text", "dialect"),
    [
        ("CM NEC-5\n" + SLEEVE, None),
        (SLEEVE, "nec2"),
        (NEC2_ONLY, None),
    ],
    ids=["tagged", "chosen", "nec2-only"],
)
def test_deck_offers_nothing_otherwise(client, text, dialect):
    kw = {} if dialect is None else {"dialect": dialect}
    r = client.post("/deck", json=_payload(text, **kw))
    assert r.status_code == 200, r.text
    assert r.json()["dialect"]["offer"] is None


def test_an_ez_is_no_offer():
    assert not decks._nec5_offer(object(), "model.ez", SLEEVE)


def test_an_evicted_deck_drops_its_offer(client):
    key = client.post("/deck", json=_payload()).json()["key"]
    assert server._DECK_STORE.nec5_offer(key)
    for i in range(server._DECK_SETTINGS.max_open):
        text = SLEEVE.replace("CM invented", f"CM {i} invented")
        client.post("/deck", json=_payload(text, name=f"d{i}.nec"))
    assert key not in server._DECK_STORE
    assert not server._DECK_STORE.nec5_offer(key)
