"""Design with blocks and the station rail on the hosted app.

A block program is a stranger's model there, held to an opened deck's hosted
budgets (web/decks.py): the text cap, the structure caps on every build, the
deck slot and its watchdog on every solve, an opens limit; and the routes
that touch the server's designs folder are refused. These are the
adversarial probes, each against the guard it names, and the route census
that keeps a later route from reaching the hosted app undecided.

The hosted app is this process's app with the flag flipped (``_HOSTED``
and the deck settings, as tests/test_opened_decks.py flips them): every
hosted check in server.py reads the flag at call time. The one check that
the environment variable itself flips the app is the subprocess probe in
tests/test_blocks_api.py.

Every design here is invented: the dipole template, and a curtain of
parasitic wires behind it whose row count sets the size.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from antennaknobs.block_templates import template
from antennaknobs.engines import momwire as momwire_engine
from antennaknobs.web import blocks_api, decks, live_blocks, server

MARKER = "HOSTED_BLOCKS_REQUEST_CODE_MARKER"


def curtain(rows: int, *, knob: bool = False) -> dict:
    """The dipole template and ``rows`` parasitic wires behind it, 1 m apart:
    about 20 segments a row at the template's density. With ``knob`` the row
    count is an integer knob ``rows`` (default ``rows``), so a knob, not the
    program, can push it past a cap."""
    t = template("dipole")
    t["name"] = f"Curtain {rows}"
    count = {"ref": "rows"} if knob else rows
    if knob:
        t["params"].append(
            {"name": "rows", "value": rows, "type": "integer", "min": 0, "max": 256}
        )
    t["body"].append(
        {
            "block": "repeat",
            "id": "rows",
            "count": count,
            "each": {"move": [{"ref": "i"}, 0, 0]},
            "body": [
                {
                    "block": "move",
                    "by": [1, 0, {"ref": "base"}],
                    "body": [{"block": "wire_y", "from": -2.5, "to": 2.5}],
                }
            ],
        }
    )
    return t


def padded(tree: dict, nbytes: int) -> dict:
    """``tree`` grown past ``nbytes`` with a field the compiler would refuse:
    the size check must come first, so its refusal is the one answered."""
    t = copy.deepcopy(tree)
    t["padding"] = "x" * nbytes
    return t


@pytest.fixture()
def hosted(monkeypatch):
    """This process's app as the hosted app: the flag, hosted deck settings
    (the 60 s budget, the slot), a fresh gate, limiters and block store. The
    block designs it registers are removed afterwards."""
    st = dataclasses.replace(
        server._DECK_SETTINGS, hosted=True, budget_s=60.0, opens_per_min=10
    )
    monkeypatch.setattr(server, "_HOSTED", True)
    monkeypatch.setattr(server, "_DECK_SETTINGS", st)
    monkeypatch.setattr(server, "_DECK_GATE", decks.DeckGate(st))
    monkeypatch.setattr(server, "_DECK_OPENS", decks.RateLimiter(10))
    monkeypatch.setattr(server, "_BLOCKS_OPENS", decks.RateLimiter(60))
    store = live_blocks.BlocksStore(4, server._register_blocks, server._unregister_deck)
    monkeypatch.setattr(server, "_BLOCKS_STORE", store)
    yield st
    for key in list(server.EXAMPLES):
        if live_blocks.is_blocks(key):
            del server.EXAMPLES[key]


@pytest.fixture()
def client():
    return TestClient(server.app)


@pytest.fixture()
def fills(monkeypatch):
    """Every momwire fill this test starts (an ``impedance`` call), counted."""
    calls = []
    real = momwire_engine.MomwireEngine.impedance

    def counted(self, *a, **kw):
        calls.append(1)
        return real(self, *a, **kw)

    monkeypatch.setattr(momwire_engine.MomwireEngine, "impedance", counted)
    return calls


def _hold_slot(owner="another-visitor"):
    gate = server._DECK_GATE
    assert gate._try_acquire(owner)[0]
    gate._since -= 1.0


def _ws(client, req):
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps(req))
        return json.loads(ws.receive_text())


# --- the route census ------------------------------------------------------------


def _routes(routes, out):
    """Every (method, path) under /blocks and /station: FastAPI keeps an
    included router as one entry holding the router (``original_router``),
    so this walks into it."""
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            _routes(inner.routes, out)
            continue
        path, methods = getattr(r, "path", None), getattr(r, "methods", None)
        if isinstance(path, str) and path.startswith(("/blocks", "/station")):
            for m in methods or ():
                out.add((m, path))
    return out


def test_every_authoring_route_has_a_hosted_decision():
    found = _routes(server.app.routes, set())
    allowed = set(server._HOSTED_AUTHORING)
    refused = set(server._LOCAL_AUTHORING)
    assert not allowed & refused
    # Equal, not a subset: a route added without a decision fails here, and
    # a walk that stopped seeing routes (a FastAPI change) fails too.
    assert found == allowed | refused, (
        found - allowed - refused,
        (allowed | refused) - found,
    )
    assert all(server._HOSTED_AUTHORING.values())  # each names its guard


def _probe(client, method, path):
    url = path.replace("{name}", "dipole")
    if method == "GET":
        return client.get(url, params={"design": "user.x"})
    body = {"program": template("dipole"), "file": "x", "text": "", "request": {}}
    return client.post(url, json=body)


def test_the_hosted_app_answers_its_routes_and_refuses_the_rest(client, hosted):
    for method, path in server._HOSTED_AUTHORING:
        r = _probe(client, method, path)
        assert r.status_code != 403, (method, path, r.text)
    for method, path in server._LOCAL_AUTHORING:
        r = _probe(client, method, path)
        assert r.status_code == 403, (method, path, r.text)
        assert r.json()["detail"] == server._HOSTED_REFUSED_ROUTE


def test_a_route_added_without_a_decision_is_refused_hosted(client, hosted):
    @blocks_api.router.get("/undecided-route")
    async def undecided():
        return {"ok": True}

    try:
        assert client.get("/blocks/undecided-route").status_code == 403
        server._HOSTED = False  # the fixture's monkeypatch restores it
        assert client.get("/blocks/undecided-route").status_code == 200
    finally:
        blocks_api.router.routes[:] = [
            r for r in blocks_api.router.routes if r.path != "/blocks/undecided-route"
        ]


# --- size: the program, the body ----------------------------------------------------


def test_an_oversize_program_is_refused_by_name_on_every_route(client, hosted):
    big = padded(template("dipole"), hosted.max_bytes)
    for path in ("/blocks/check", "/blocks/render", "/blocks/trace", "/blocks/solve"):
        r = client.post(path, json={"program": big})
        assert r.status_code == 413, (path, r.text)
        assert "at most 65536 bytes" in r.json()["detail"], path
    r = client.post("/blocks/design", json={"program": big})
    assert r.status_code == 413 and "at most 64 KB" in r.json()["detail"]
    # Carried as a request's own design (the session's seam).
    key = live_blocks.blocks_key(big)
    r = client.post("/geometry", json={"geometry": key, "_blocks": big})
    assert r.status_code == 413 and "at most 64 KB" in r.json()["detail"]
    assert len(server._BLOCKS_STORE) == 0


def test_the_same_program_is_taken_locally(client, hosted):
    # The probe above, with the guard's flag off: the cap is hosted's own.
    server._HOSTED = False
    big = padded(template("dipole"), hosted.max_bytes)
    r = client.post("/blocks/check", json={"program": big})
    assert r.status_code == 200 and r.json()["errors"]


def test_an_oversize_body_is_refused_before_it_is_parsed(client, hosted):
    blob = b'{"program": {"pad": "' + b"x" * (hosted.max_py_bytes + 1) + b'"}}'
    for path in ("/blocks/render", "/station/read"):
        r = client.post(
            path, content=blob, headers={"content-type": "application/json"}
        )
        assert r.status_code == 413, (path, r.text)
        assert "at most 256 KB" in r.json()["detail"]


# --- structure: segments and wires, before any fill -----------------------------------


def test_a_program_over_the_segment_cap_is_refused_before_any_fill(
    client, hosted, fills
):
    tree = curtain(160)  # 3241+ segments > 3000, 163 wires < 200
    r = client.post("/blocks/solve", json={"program": tree, "_session": "s1"})
    assert r.status_code == 422, r.text
    assert "is over the limit for a block design" in r.json()["detail"]
    assert "3000 segments" in r.json()["detail"]
    r = client.post("/blocks/design", json={"program": tree})
    assert r.status_code == 422 and "3000 segments" in r.json()["detail"]
    assert fills == []
    assert len(server._BLOCKS_STORE) == 0


def test_a_program_over_the_wire_cap_is_refused(client, hosted, fills):
    tree = curtain(250)  # 253 wires > 200
    r = client.post("/blocks/design", json={"program": tree})
    assert r.status_code == 422 and "253 wires" in r.json()["detail"]
    assert fills == []


def test_a_knob_past_the_cap_is_refused_before_any_fill(client, hosted, fills):
    tree = curtain(10, knob=True)
    r = client.post("/blocks/design", json={"program": tree})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    # At its default it solves; moved to 160 rows the same design is over
    # the cap, and admission refuses it unsized (fail closed) with why.
    ok = _ws(client, {"geometry": key, "_blocks": tree, "_session": "s1", "_seq": 1})
    assert "error" not in ok, ok
    n = len(fills)
    out = _ws(
        client,
        {"geometry": key, "_blocks": tree, "_session": "s1", "_seq": 2, "rows": 160},
    )
    assert "could not be judged" in out["error"], out
    assert "3000 segments" in out["error"]
    assert len(fills) == n


# --- time: the watchdog -----------------------------------------------------------------


def test_a_block_solve_over_budget_is_the_budget_refusal(client, hosted, monkeypatch):
    # 2041 segments: ~0.9 s on the dev laptop, far past a 0.05 s budget.
    monkeypatch.setattr(hosted, "budget_s", 0.05)
    t0 = time.perf_counter()
    r = client.post("/blocks/solve", json={"program": curtain(50), "_session": "s1"})
    assert time.perf_counter() - t0 < 30.0
    assert r.status_code == 503, r.text
    body = r.json()
    assert body["deck_status"] == "budget"
    assert (
        "This block design took longer than the hosted server's 0.05 s"
        in (body["detail"])
    )


def test_a_station_solve_over_budget_is_the_budget_refusal(client, hosted, monkeypatch):
    tree = curtain(50)
    key = client.post("/blocks/design", json={"program": tree}).json()["key"]
    monkeypatch.setattr(hosted, "budget_s", 0.05)
    r = client.post(
        "/station/render",
        json={"request": {"geometry": key, "_blocks": tree, "_session": "s1"}},
    )
    assert r.status_code == 503, r.text
    assert r.json()["deck_status"] == "budget"


def test_a_live_block_solve_over_budget_says_so(client, hosted, monkeypatch):
    tree = curtain(50)
    key = client.post("/blocks/design", json={"program": tree}).json()["key"]
    monkeypatch.setattr(hosted, "budget_s", 0.05)
    out = _ws(client, {"geometry": key, "_blocks": tree, "_session": "s1", "_seq": 1})
    assert out.get("deck_status") == "budget", out
    assert "solve budget" in out["error"]


# --- concurrency: the deck slot ---------------------------------------------------------


def test_a_block_solve_while_another_visitor_holds_the_slot_is_busy(
    client, hosted, fills
):
    _hold_slot()
    t0 = time.perf_counter()
    r = client.post(
        "/blocks/solve", json={"program": template("dipole"), "_session": "s1"}
    )
    assert time.perf_counter() - t0 < 2.0  # at once: the 10 s wait is not taken
    assert r.status_code == 503 and r.json()["deck_status"] == "busy", r.text
    assert fills == []


def test_a_station_solve_of_a_block_design_is_busy_too(client, hosted, fills):
    tree = template("dipole")
    key = client.post("/blocks/design", json={"program": tree}).json()["key"]
    _hold_slot()
    r = client.post(
        "/station/render",
        json={"request": {"geometry": key, "_blocks": tree, "_session": "s1"}},
    )
    assert r.status_code == 503 and r.json()["deck_status"] == "busy", r.text
    # A batch route answers busy before it queues (the middleware's check).
    r = client.post(
        "/sweep",
        json={"geometry": key, "_blocks": tree, "_session": "s1", "freqs_mhz": [28.0]},
    )
    assert r.status_code == 503 and r.json()["deck_status"] == "busy", r.text
    assert fills == []


def test_two_visitors_solve_one_at_a_time(client, hosted, monkeypatch):
    # The slot, not a refusal, orders two short solves: the second waits for
    # the first (its wait is under busy_wait_s) and both answer.
    seen, lock = [], threading.Lock()
    active = [0]
    real = momwire_engine.MomwireEngine.impedance

    def watched(self, *a, **kw):
        with lock:
            active[0] += 1
            seen.append(active[0])
        try:
            time.sleep(0.2)
            return real(self, *a, **kw)
        finally:
            with lock:
                active[0] -= 1

    monkeypatch.setattr(momwire_engine.MomwireEngine, "impedance", watched)
    monkeypatch.setattr(hosted, "budget_s", 5.0)
    out = {}

    def post(who):
        out[who] = client.post(
            "/blocks/solve", json={"program": template("dipole"), "_session": who}
        )

    threads = [threading.Thread(target=post, args=(w,)) for w in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert [out[w].status_code for w in ("a", "b")] == [200, 200]
    assert max(seen) == 1, seen


# --- no files, no Python from a request ---------------------------------------------------


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    d = tmp_path / "designs"
    d.mkdir()
    monkeypatch.setenv("ANTENNAKNOBS_USER_DIR", str(d))
    monkeypatch.chdir(tmp_path)
    return d


def test_save_on_the_hosted_app_is_refused_and_writes_nothing(client, hosted, folder):
    r = client.post(
        "/blocks/save", json={"program": template("dipole"), "file": "mine"}
    )
    assert r.status_code == 403 and r.json()["detail"] == server._HOSTED_REFUSED_ROUTE
    assert list(folder.iterdir()) == []
    assert client.get("/blocks/designs").status_code == 403
    assert client.get("/blocks/open", params={"design": "user.mine"}).status_code == 403


_EXECUTED: list = []
_ARMED: list = []


def _audit(event, args):
    if event != "exec" or not _ARMED:
        return
    code = args[0]

    def names(c):
        yield from getattr(c, "co_names", ())
        for k in getattr(c, "co_consts", ()):
            if isinstance(k, str):
                yield k
            elif hasattr(k, "co_names"):
                yield from names(k)

    if any(MARKER in str(n) for n in names(code)):
        _EXECUTED.append(code)


sys.addaudithook(_audit)


def test_nothing_on_the_hosted_app_runs_python_from_a_request(client, hosted, tmp_path):
    sentinel = tmp_path / "ran"
    payload = (
        f"import pathlib\n{MARKER} = pathlib.Path({str(sentinel)!r}).write_text('x')\n"
    )
    tree = template("dipole")
    tree["name"] = payload.replace("\n", " ")[:80]
    evil = copy.deepcopy(tree)
    evil["body"][1]["value"] = f"__import__('os').system('touch {sentinel}')"
    key = live_blocks.blocks_key(tree)
    _ARMED.append(1)
    try:
        client.post("/station/read", json={"text": payload})
        client.post(
            "/station/read", json={"text": payload, "request": {"geometry": key}}
        )
        for path in (
            "/blocks/check",
            "/blocks/render",
            "/blocks/trace",
            "/blocks/solve",
        ):
            client.post(path, json={"program": tree})
            client.post(path, json={"program": evil})
        client.post("/blocks/design", json={"program": tree})
        client.post("/blocks/design", json={"program": evil})
        client.post("/blocks/save", json={"program": tree, "file": "x"})
        client.post("/geometry", json={"geometry": key, "_blocks": tree})
    finally:
        _ARMED.clear()
    assert _EXECUTED == []
    assert not sentinel.exists()


def test_the_probe_can_see_python_run():
    # The audit probe above, shown to catch what it looks for.
    _ARMED.append(1)
    try:
        exec(compile(f"{MARKER} = 1", "<request>", "exec"), {})
    finally:
        _ARMED.clear()
    assert len(_EXECUTED) == 1
    _EXECUTED.clear()


# --- what the page is told ------------------------------------------------------------------


def test_capabilities_say_how_blocks_work_here(client, hosted):
    caps = client.get("/capabilities").json()["blocks"]
    assert caps == {
        "save": False,
        "auto_solve_segments": 1000,
        "max_program_bytes": hosted.max_bytes,
    }
    server._HOSTED = False
    caps = client.get("/capabilities").json()["blocks"]
    assert caps["save"] is True and caps["auto_solve_segments"] is None


def test_render_names_the_size_the_page_compares(client, hosted):
    size = client.post("/blocks/render", json={"program": curtain(50)}).json()["size"]
    assert size["wires"] == 53 and size["segments"] > 2000


def test_a_block_design_solves_on_the_hosted_app(client, hosted):
    tree = template("dipole")
    r = client.post("/blocks/solve", json={"program": tree, "_session": "s1"})
    assert r.status_code == 200 and r.json()["errors"] == [], r.text
    key = client.post("/blocks/design", json={"program": tree}).json()["key"]
    r = client.post(
        "/station/render",
        json={"request": {"geometry": key, "_blocks": tree, "_session": "s1"}},
    )
    assert r.status_code == 200 and r.json()["rails"][0]["swr"] > 1.0, r.text


def test_a_registered_block_design_is_never_a_metrics_label(client, hosted):
    # Registered in the catalog under its hash while it is built; the usage
    # counters' labels are a fixed roster, never a hash.
    from antennaknobs.web import hosting

    key = client.post("/blocks/design", json={"program": template("dipole")}).json()[
        "key"
    ]
    assert key in server.EXAMPLES
    assert hosting.design_label(key, server.EXAMPLES) == "blocks"
    assert hosting.session_kind(key, server.EXAMPLES) == "blocks"


def test_new_block_designs_are_rate_limited(client, hosted, monkeypatch):
    monkeypatch.setattr(server, "_BLOCKS_OPENS", decks.RateLimiter(2))
    keys = []
    for i in range(3):
        t = template("dipole")
        t["name"] = f"Dipole {i}"
        keys.append(client.post("/blocks/design", json={"program": t}))
    assert [r.status_code for r in keys] == [200, 200, 429]
    assert keys[2].json()["deck_status"] == "rate"
    # One already registered costs nothing.
    t = template("dipole")
    t["name"] = "Dipole 0"
    assert client.post("/blocks/design", json={"program": t}).status_code == 200


def test_a_long_station_is_refused(client, hosted):
    tree = template("dipole")
    key = client.post("/blocks/design", json={"program": tree}).json()["key"]
    chain = {
        "items": [{"kind": "cable", "cable": "RG-8X", "length_m": 1.0}]
        * (server._HOSTED_CHAIN_ITEMS + 1)
    }
    r = client.post(
        "/station/render",
        json={"request": {"geometry": key, "_blocks": tree}, "rails": [chain]},
    )
    assert r.status_code == 413 and "at most 32 parts" in r.json()["detail"]
