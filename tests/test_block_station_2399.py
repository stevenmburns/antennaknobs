"""AK#2399: the station's chain saved with the block program.

``station.chain`` is the rail's chain (`station_rail.check_chain`), from the
rig to the program's one driver. With it, the program is the rail's file for
the antenna the blocks build: one ``.py`` whose ``class Builder(Antenna)``
is `station_rail.to_python`'s, line for line, and whose interpreter builds
the same network. ``schema`` stays 1, and a program without a chain is not
touched (its codegen is byte-identical: measured against main for every
template, block test fixture and the fuzz when this landed).

The oracle: the saved file, imported and solved, gives the same Z at the rig,
to the bit, as ``/station/render`` gives for the chain on the compiled
antenna.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import random
import sys

import pytest
from fastapi.testclient import TestClient

import antennaknobs.web.server  # noqa: F401 — adapter import order (registry)
from antennaknobs import block_codegen as cg
from antennaknobs import block_design as bd
from antennaknobs import station_rail as sr
from antennaknobs.block_templates import NAMES, template
from antennaknobs.web import live_blocks
from antennaknobs.web.adapter import _make_momwire_engine
from antennaknobs.web.server import app

from tests.test_block_equivalence import assert_equivalent

# Invented stations: coax into a current balun, and coax behind a self-tuning
# T tuner (tuned at the solve, from the antenna's own admittance).
COAX_BALUN = {
    "items": [
        {"kind": "cable", "cable": "RG-8X", "length_m": 23.5},
        {"kind": "balun", "n": 1.0, "lmag_uH": 12.0, "qlmag": 80.0},
    ]
}
TUNER_COAX = {
    "rig": "shack",
    "items": [
        {"kind": "t_tuner", "tune_to": 50.0, "ql": 150.0, "c_max_pF": 400.0},
        {"kind": "cable", "cable": "RG-58", "length_m": 11.0},
    ],
}
CHAINS = {"coax_balun": COAX_BALUN, "tuner_coax": TUNER_COAX}


def stationed(tree):
    """``tree`` fed through a station driver: a template written with v1's
    own feed (``feed`` on a wire, ``feed_segment`` on a one-wire path) gets
    that wire named ``feed`` and driven at its centre, the same wires."""
    t = copy.deepcopy(tree)
    if "station" in t:
        return t

    def walk(body):
        for b in body:
            if (
                b.pop("feed", None) is not None
                or b.pop("feed_segment", None) is not None
            ):
                b["name"] = "feed"
            walk(b.get("body", []))

    walk(t["body"])
    t["station"] = {"drivers": [{"wire": "feed", "at": "centre"}]}
    assert (
        bd.blocks_builder(t)().build_wires() == bd.blocks_builder(tree)().build_wires()
    )
    return t


def with_chain(tree, chain):
    t = stationed(tree)
    t["station"]["chain"] = copy.deepcopy(chain)
    return t


def without_chain(tree):
    t = copy.deepcopy(tree)
    t["station"].pop("chain", None)
    return t


def errors(tree):
    with pytest.raises(bd.BlockProgramError) as exc:
        bd.compile_program(tree)
    return exc.value.as_dicts()


def import_file(path, name):
    """The saved file as Python imports it. Tests only: the package reads a
    block file through its trailer and never runs it."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(name, None)
    return mod.Builder


def z_of(builder, req=None):
    return complex(_make_momwire_engine(req or {}, builder).impedance()[0])


@pytest.fixture
def client(monkeypatch):
    """A client over a fresh block store whose registrations are removed
    afterwards: a ``blocks.<hash>`` left in the registry is not a design
    module, and the registry-wide tests that import every entry would meet
    it on the same worker."""
    from antennaknobs.web import live_blocks
    from antennaknobs.web import server

    store = live_blocks.BlocksStore(2, server._register_blocks, server._unregister_deck)
    monkeypatch.setattr(server, "_BLOCKS_STORE", store)
    yield TestClient(app)
    for key in list(server.EXAMPLES):
        if live_blocks.is_blocks(key):
            del server.EXAMPLES[key]


# --- the program: checked by the rail, schema 1 ----------------------------------


def test_a_chain_compiles_under_schema_1_and_is_the_rails_checked_form():
    tree = with_chain(template("dipole"), COAX_BALUN)
    assert tree["schema"] == 1
    prog = bd.compile_program(tree)
    assert prog.chain == sr.check_chain(COAX_BALUN)
    assert bd.compile_program(template("dipole")).chain is None


@pytest.mark.parametrize(
    ("chain", "why"),
    [
        (
            {"items": [{"kind": "cable", "cable": "nope", "length_m": 3.0}]},
            "unknown cable",
        ),
        (
            {"items": [{"kind": "cable", "cable": "RG-8X", "length_m": -1.0}]},
            "positive",
        ),
        ({"items": [], "colour": "red"}, "no field 'colour'"),
        ({"version": 2, "items": []}, "chain version 2"),
        ("coax", "a chain is an object"),
        # A node the antenna's feed already names: the rail's layout refuses it.
        (
            {
                "items": [
                    {"kind": "cable", "cable": "RG-8X", "length_m": 3.0},
                    {"kind": "balun", "n": 1.0, "node": "feed"},
                ]
            },
            "two nodes are named 'feed'",
        ),
    ],
)
def test_a_chain_the_rail_refuses_is_an_error_on_the_station(chain, why):
    got = errors(with_chain(template("dipole"), chain))
    assert [e["block_id"] for e in got] == ["/station/chain"]
    assert why in got[0]["message"]


def test_a_chain_needs_exactly_one_driver_and_no_feed_of_a_blocks_own():
    two = with_chain(template("dipole"), COAX_BALUN)
    two["body"][2]["body"][0]["body"][0]["name"] = "arm_l"
    two["station"]["drivers"].append({"wire": "arm_l", "at": "centre"})
    bd.compile_program(without_chain(two))  # two drivers, no chain: fine
    got = errors(two)
    assert [e["block_id"] for e in got] == ["/station/chain"]
    assert "this station has 2" in got[0]["message"]

    own = with_chain(template("dipole"), COAX_BALUN)
    arm = own["body"][2]["body"][0]["body"][0]
    arm["feed"] = "centre"
    got = errors(own)
    assert [e["block_id"] for e in got] == ["/station/chain"]
    assert "feeds a wire of its own" in got[0]["message"]


# --- codegen: the rail's file, in the one .py ---------------------------------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("chain", CHAINS)
def test_the_station_is_the_rails_build_network_line_for_line(name, chain):
    tree = with_chain(template(name), CHAINS[chain])
    code = cg.generate_code(tree)
    att = bd.station_attachment()
    rail = sr.to_python(sr.check_chain(CHAINS[chain]), att).rstrip("\n").split("\n")
    # The rail's first line imports the antenna from a module of its own; here
    # the antenna is the blocks' class, so it is the one line left out.
    assert rail[0] == f"from {att.module} import Builder as Antenna"
    start = rail.index("class Builder(Antenna):")
    lines = code.rstrip("\n").split("\n")
    assert lines[-len(rail[start:]) :] == rail[start:]
    imports = [ln for ln in rail[1:start] if ln]
    at = lines.index(imports[0])
    assert lines[at : at + len(imports)] == imports
    # The antenna above it is the program without its chain, the class
    # renamed and the rail's imports added: nothing else moves.
    bare = cg.generate_code(without_chain(tree)).rstrip("\n").split("\n")
    body = lines[: -len(rail[start:]) - 2]
    assert [ln for ln in body if ln not in imports] == [
        "class Antenna(AntennaBuilder):"
        if ln == "class Builder(AntennaBuilder):"
        else ln
        for ln in bare
    ]


def test_each_chain_item_spans_the_lines_the_rail_wrote_for_it():
    tree = with_chain(template("dipole"), COAX_BALUN)
    code, spans = cg.generate_with_spans(tree)
    lines = code.split("\n")
    rail_text, rail_spans = sr.python_and_spans(
        sr.check_chain(COAX_BALUN), bd.station_attachment()
    )
    rail = rail_text.split("\n")
    for i, (a, b) in enumerate(rail_spans):
        got = spans[f"/station/chain/items/{i}"]
        assert lines[got[0] : got[1] + 1] == rail[a : b + 1]
    assert "TL.from_cable" in lines[spans["/station/chain/items/0"][0]]
    # The blocks' own spans are where they were.
    _bare, bare_spans = cg.generate_with_spans(without_chain(tree))
    shift = len(lines[: lines.index("class Antenna(AntennaBuilder):")]) - (
        _bare.split("\n").index("class Builder(AntennaBuilder):")
    )
    for k, (a, b) in bare_spans.items():
        assert spans[k] == [a + shift, b + shift]


def test_the_attachment_is_what_the_rail_makes_of_the_blocks_antenna():
    tree = template("dipole")
    att = sr.attach("blocks.x", bd.blocks_builder(tree)(), "m")
    mine = bd.station_attachment()
    assert (att.form, att.feed, att.reserved, att.antenna) == (
        mine.form,
        mine.feed,
        mine.reserved,
        mine.antenna,
    )


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("chain", CHAINS)
def test_interpreter_and_generated_file_build_the_same_station(name, chain):
    tree = with_chain(template(name), CHAINS[chain])
    assert assert_equivalent(tree, random.Random(name + chain)) > 0
    ns: dict = {}
    exec(compile(cg.generate(tree), "<generated>", "exec"), ns)  # noqa: S102 — the oracle
    ours, theirs = bd.blocks_builder(tree)(), ns["Builder"]()
    assert repr(ours.build_network()) == repr(theirs.build_network())
    assert [w.name for w in ours.build_wires()].count("feed") == 1


# --- the oracle: the saved file solves to the rail's Z at the rig -------------------


@pytest.mark.parametrize("chain", CHAINS)
def test_the_saved_file_solves_to_the_rails_z_at_the_rig_to_the_bit(
    chain, client, tmp_path
):
    tree = with_chain(template("dipole"), CHAINS[chain])
    antenna = without_chain(tree)
    key = live_blocks.blocks_key(antenna)
    # The rail's request is the session's solve request on the antenna, with
    # the program riding as ``_blocks`` inside it (the middleware's nested
    # seam registers it).
    r = client.post(
        "/station/render",
        json={
            "request": {"geometry": key, "_blocks": antenna},
            "rails": [CHAINS[chain]],
        },
    )
    assert r.status_code == 200, r.text
    rail = r.json()["rails"][0]
    z_rail = complex(rail["z_re"], rail["z_im"])

    path = tmp_path / f"station_{chain}.py"
    path.write_text(cg.generate(tree), encoding="utf-8")
    z_file = z_of(import_file(path, f"station_{chain}")())
    z_blocks = z_of(bd.blocks_builder(tree)())
    assert z_file == z_rail, (z_file, z_rail)
    assert z_blocks == z_rail
    # The seam carries the chain: the antenna alone reads otherwise.
    z_bare = z_of(bd.blocks_builder(antenna)())
    assert abs(z_bare - z_rail) > 1e-3 * abs(z_rail)


# --- round trip: program -> .py -> trailer -> the same program ----------------------


def test_round_trip_keeps_the_chain(client, tmp_path, monkeypatch):
    folder = tmp_path / "designs"
    folder.mkdir()
    monkeypatch.setenv("ANTENNAKNOBS_USER_DIR", str(folder))
    monkeypatch.chdir(tmp_path)
    tree = with_chain(template("hentenna"), TUNER_COAX)
    got = client.post("/blocks/save", json={"program": tree, "file": "hent_station"})
    assert got.status_code == 200, got.text
    path = folder / "hent_station.py"
    canon = json.dumps(tree, sort_keys=True)
    state, back = cg.read_block_file(path)
    assert state == "blocks" and json.dumps(back, sort_keys=True) == canon
    opened = client.get("/blocks/open", params={"design": "user.hent_station"}).json()
    assert opened["state"] == "blocks"
    assert json.dumps(opened["program"], sort_keys=True) == canon
    assert opened["program"]["station"]["chain"] == TUNER_COAX


def test_blocks_solve_stays_at_the_driver(client):
    tree = with_chain(template("dipole"), COAX_BALUN)
    a = client.post("/blocks/solve", json={"program": tree}).json()
    b = client.post("/blocks/solve", json={"program": without_chain(tree)}).json()
    assert not a["errors"]
    assert (a["z_re"], a["z_im"]) == (b["z_re"], b["z_im"])


def test_the_rails_nested_request_goes_through_the_blocks_seam(client):
    """``/station`` carries the solve request as ``request``: a block design
    in it is registered from its ``_blocks``, and one this process does not
    hold, carried without it, is the seam's own refusal, not a 500."""
    tree = stationed(template("invvee"))
    tree["name"] = "Seam probe"
    key = live_blocks.blocks_key(tree)
    r = client.post("/station/render", json={"request": {"geometry": key}})
    assert r.status_code == 409 and r.json()["deck_status"] == "missing"
    r = client.post(
        "/station/render", json={"request": {"geometry": key, "_blocks": tree}}
    )
    assert r.status_code == 200, r.text
    assert r.json()["antenna"]["form"] == "wire"
