"""The block program being built is the session's design (Steve, 2026-11-29;
web/live_blocks.py): registered as ``blocks.<hash12>``, carried by every
request as ``_blocks`` the way an opened deck rides as ``_deck``, stripped
before any endpoint sees it, kept in an LRU, and refused on the hosted app."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from antennaknobs import block_design as bd
from antennaknobs.block_templates import template
from antennaknobs.web import live_blocks, server


@pytest.fixture()
def client() -> TestClient:
    return TestClient(server.app)


@pytest.fixture()
def fresh_store(monkeypatch):
    """A clean, small block store, its registrations removed afterwards."""
    store = live_blocks.BlocksStore(2, server._register_blocks, server._unregister_deck)
    monkeypatch.setattr(server, "_BLOCKS_STORE", store)
    yield store
    for key in list(server.EXAMPLES):
        if live_blocks.is_blocks(key):
            del server.EXAMPLES[key]


def _dipole(arm=None):
    t = template("dipole")
    if arm is not None:
        t["name"] = f"Dipole {arm}"
    return t


def _reference_wires(client, monkeypatch, prog) -> list:
    """/geometry's wires for ``blocks_builder(prog)`` registered straight in
    the registry, under a key of its own: what the request path must equal."""
    from antennaknobs.web import adapter

    ref = "test.blocks_reference"
    cls = bd.blocks_builder(prog)
    monkeypatch.setitem(
        server.EXAMPLES, ref, adapter._make_example(ref, cls, defer_hints=True)
    )
    r = client.post("/geometry", json={"geometry": ref})
    assert r.status_code == 200, r.text
    wires = r.json()["wires"]
    assert len(wires) >= 1
    return wires


def test_the_key_is_the_hash_of_the_canonical_program():
    a = _dipole()
    b = json.loads(json.dumps(a, sort_keys=True))  # same program, keys reordered
    assert live_blocks.blocks_key(a) == live_blocks.blocks_key(b)
    assert live_blocks.blocks_key(a).startswith("blocks.")
    assert len(live_blocks.blocks_key(a)) == len("blocks.") + 12
    c = copy.deepcopy(a)
    c["freq_mhz"] = 7.1
    assert live_blocks.blocks_key(c) != live_blocks.blocks_key(a)


def test_design_endpoint_registers_the_program(client, fresh_store):
    r = client.post("/blocks/design", json={"program": _dipole()})
    assert r.status_code == 200, r.text
    body = r.json()
    key = body["key"]
    assert key == live_blocks.blocks_key(_dipole())
    assert body["errors"] == []
    ex = body["example"]
    assert ex["name"] == key and ex["label"] == _dipole()["name"]
    assert ex["blocks"] is True
    # Its params are the knobs.
    names = {p["name"] for p in ex["param_schema"]}
    assert {p["name"] for p in _dipole().get("params", [])} <= names
    # Not in the catalog listing: it is the building browser's.
    assert all(e["name"] != key for e in client.get("/examples").json()["examples"])


def test_design_endpoint_answers_errors_and_no_key(client, fresh_store):
    t = _dipole()
    t["body"][2]["body"][1]["to"] = "eps2"
    body = client.post("/blocks/design", json={"program": t}).json()
    assert body["key"] is None and body["errors"][0]["block_id"] == "feed"
    assert len(fresh_store) == 0


def test_a_request_carrying_blocks_builds_its_wires(client, fresh_store, monkeypatch):
    # Nothing is registered: the key alone is unknown, so a request that
    # gets the right wires got them from its own `_blocks`.
    prog = _dipole()
    key = live_blocks.blocks_key(prog)
    assert key not in server.EXAMPLES
    bare = client.post("/geometry", json={"geometry": key})
    assert bare.status_code == 409 and "no longer loaded" in bare.json()["detail"]

    r = client.post("/geometry", json={"geometry": key, "_blocks": prog})
    assert r.status_code == 200, r.text
    assert r.json()["wires"] == _reference_wires(client, monkeypatch, prog)
    assert key in fresh_store and key in server.EXAMPLES


def test_blocks_never_reaches_the_endpoint(client, fresh_store, monkeypatch):
    seen = []

    def spy(req):
        seen.append(dict(req))
        return {"wires": []}

    prog = _dipole()
    key = live_blocks.blocks_key(prog)
    client.post("/blocks/design", json={"program": prog})
    ex = server.EXAMPLES[key]
    monkeypatch.setitem(
        server.EXAMPLES, key, server.dataclasses.replace(ex, momwire_geometry=spy)
    )
    r = client.post("/geometry", json={"geometry": key, "_blocks": prog})
    assert r.status_code == 200, r.text
    assert seen and "_blocks" not in seen[0] and seen[0]["geometry"] == key


def test_a_program_whose_hash_is_not_the_key_is_refused(client, fresh_store):
    prog = _dipole()
    other = live_blocks.blocks_key(_dipole(arm=2))
    r = client.post("/geometry", json={"geometry": other, "_blocks": prog})
    assert r.status_code == 400 and other in r.json()["detail"]
    assert len(fresh_store) == 0
    # Even when the key is held: the program it carries must be the key's.
    client.post("/blocks/design", json={"program": _dipole(arm=2)})
    r = client.post("/geometry", json={"geometry": other, "_blocks": prog})
    assert r.status_code == 400


def test_eviction_then_reregistration_from_the_request(
    client, fresh_store, monkeypatch
):
    a, b, c = _dipole(arm=1), _dipole(arm=2), _dipole(arm=3)
    ka = client.post("/blocks/design", json={"program": a}).json()["key"]
    client.post("/blocks/design", json={"program": b})
    client.post("/blocks/design", json={"program": c})  # cap 2: `a` goes
    assert ka not in fresh_store and ka not in server.EXAMPLES
    assert client.post("/geometry", json={"geometry": ka}).status_code == 409
    r = client.post("/geometry", json={"geometry": ka, "_blocks": a})
    assert r.status_code == 200, r.text
    assert r.json()["wires"] == _reference_wires(client, monkeypatch, a)
    assert ka in fresh_store


def test_the_ws_solve_registers_from_blocks(client, fresh_store, monkeypatch):
    prog = _dipole()
    key = live_blocks.blocks_key(prog)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"geometry": key, "_seq": 1}))
        missing = json.loads(ws.receive_text())
        while missing.get("_seq") != 1:
            missing = json.loads(ws.receive_text())
        assert missing.get("deck_status") == "missing"
        ws.send_text(json.dumps({"geometry": key, "_blocks": prog, "_seq": 2}))
        got = json.loads(ws.receive_text())
        while got.get("_seq") != 2:
            got = json.loads(ws.receive_text())
    assert "error" not in got, got.get("error")
    assert got["geometry"] == key
    ref = _reference_wires(client, monkeypatch, prog)
    assert [w["knot_positions"] for w in got["wires"]] == [
        w["knot_positions"] for w in ref
    ]


def test_the_hosted_flag_serves_a_block_design_under_the_caps(
    client, fresh_store, monkeypatch
):
    # Registered on the hosted app as locally, with the deck structure caps
    # on its every build (tests/test_hosted_blocks.py).
    monkeypatch.setattr(server, "_HOSTED", True)
    prog = _dipole()
    key = live_blocks.blocks_key(prog)
    r = client.post("/geometry", json={"geometry": key, "_blocks": prog})
    assert r.status_code == 200, r.text
    assert len(fresh_store) == 1


# A fresh app process in each mode, over HTTP: whether /blocks/design is
# mounted, and what a block design's request gets.
_PROBE = (
    "import json; "
    "from fastapi.testclient import TestClient; "
    "from antennaknobs.web import server, live_blocks; "
    "from antennaknobs.block_templates import template; "
    "c = TestClient(server.app); p = template('dipole'); "
    "k = live_blocks.blocks_key(p); "
    "d = c.post('/blocks/design', json={'program': p}); "
    "g = c.post('/geometry', json={'geometry': k, '_blocks': p}); "
    "print(json.dumps([d.status_code, g.status_code, g.json().get('detail')]))"
)


def _probe(hosted):
    env = {k: v for k, v in os.environ.items() if k != "ANTENNAKNOBS_HOSTED"}
    if hosted:
        env["ANTENNAKNOBS_HOSTED"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_the_hosted_app_serves_block_designs_as_local_does():
    assert _probe(hosted=False) == [200, 200, None]
    assert _probe(hosted=True) == [200, 200, None]
