"""The authoring 3-D view's trace (block_trace, POST /blocks/trace): the
interpreter's own wires, each with the block that made it; the frames each
block ran in, one per pass of its repeats and side of its both_sides; and
the named points, one copy per distinct world position the wires using them
put them at. Numbers are invented."""

from __future__ import annotations

import os
import subprocess
import sys

import numpy as np
import pytest
from fastapi.testclient import TestClient

from antennaknobs import block_design as bd
from antennaknobs import block_trace as bt
from antennaknobs.transform import Transform
from antennaknobs.web.server import app

DIMS = {"a": 9.0, "b": 1.2, "c": 0.5, "d": 0.2, "h": 0.8, "base": 10.0}


def design(*body, params=()):
    return {
        "block": "design",
        "name": "test",
        "freq_mhz": 14.2,
        "params": list(params),
        "body": list(body),
    }


def _ced():
    pt = lambda i, n, at: {"block": "point", "id": i, "name": n, "at": at}  # noqa: E731
    w = lambda i, f, t: {"block": "wire", "id": i, "from": f, "to": t}  # noqa: E731
    return design(
        {
            "block": "move",
            "id": "up",
            "by": [0, 0, "base"],
            "body": [
                pt("pO", "O", [0, "c / 2", 0]),
                pt("pP", "P", ["b", "c / 2", 0]),
                pt("pQ", "Q", [0, "c / 2", "h"]),
                pt("po", "o", [0, "a / 2", 0]),
                pt("pp", "p", ["d", "a / 2", 0]),
                pt("pq", "q", [0, "a / 2", "d"]),
                {
                    "block": "mirror_point",
                    "id": "pO2",
                    "name": "O2",
                    "of": "O",
                    "across": "xz",
                },
                {
                    "block": "wire",
                    "id": "feed",
                    "from": "O",
                    "to": "O2",
                    "feed": "centre",
                },
                {
                    "block": "both_sides",
                    "id": "left_right",
                    "across": "xz",
                    "body": [
                        w("OQ", "O", "Q"),
                        w("Oo", "O", "o"),
                        w("Qq", "Q", "q"),
                        {
                            "block": "both_sides",
                            "id": "fore_aft",
                            "across": "yz",
                            "body": [w("Pp", "P", "p"), w("OP", "O", "P")],
                        },
                    ],
                },
            ],
        },
        params=[{"name": k, "value": v, "unit": "m"} for k, v in DIMS.items()],
    )


def _run(tree):
    cls = bd.blocks_builder(tree)
    return bd.run(cls.block_program, cls())


def _check_ced(t):
    """What the CED's trace must say. A function, so the disabled-hook probe
    below can show these assertions fail without the tracer."""
    ran = _run(_ced())
    assert t["errors"] == []
    # The interpreter's wires, exactly, in its order, each on its block.
    assert len(t["wires"]) == len(ran.wires) == 15
    for got, want, block in zip(t["wires"], ran.wires, ran.block_of_wire, strict=True):
        assert got["p0"] == [float(c) for c in want.p0]
        assert got["p1"] == [float(c) for c in want.p1]
        assert got["ex"] == (want.ex is not None)
        assert got["block"] == block
    by_block = {}
    for wr in t["wires"]:
        by_block.setdefault(wr["block"], []).append(wr)
    assert {k: len(v) for k, v in by_block.items()} == {
        "feed": 1,
        "OQ": 2,
        "Oo": 2,
        "Qq": 2,
        "Pp": 4,
        "OP": 4,
    }
    assert [wr["ex"] for wr in by_block["feed"]] == [True]
    assert [wr["pass"] for wr in by_block["Pp"]] == [
        {"left_right": s, "fore_aft": f} for s in (0, 1) for f in (0, 1)
    ]

    # The inner both_sides runs its body in 2 x 2 frames.
    frames = [f for f in t["frames"] if f["block"] == "fore_aft"]
    assert [f["pass"] for f in frames] == [
        {"left_right": s, "fore_aft": f} for s in (0, 1) for f in (0, 1)
    ]
    for f in frames:
        sy = -1 if f["pass"]["left_right"] else 1
        sx = -1 if f["pass"]["fore_aft"] else 1
        want = Transform.translate(0, 0, DIMS["base"]).A @ np.diag([sx, sy, 1, 1])
        assert np.array_equal(np.array(f["matrix"]), want)

    points = {p["name"]: p for p in t["points"]}
    assert set(points) == {"O", "P", "Q", "o", "p", "q", "O2"}
    assert all(p["used"] for p in points.values())
    assert points["P"]["block"] == "pP"
    # P sits off both mirror planes, so its four frames put it in four places.
    c, b, z = DIMS["c"] / 2, DIMS["b"], DIMS["base"]
    assert sorted(tuple(k["world"]) for k in points["P"]["copies"]) == sorted(
        (sx * b, sy * c, z) for sx in (1, -1) for sy in (1, -1)
    )
    # O is on the yz plane, so the fore-aft mirror leaves it in place: two
    # places, each used by every wire that reaches it there.
    copies = {tuple(k["world"]): k["uses"] for k in points["O"]["copies"]}
    assert set(copies) == {(0.0, c, z), (0.0, -c, z)}
    assert {"block": "feed", "pass": {}} in copies[(0.0, c, z)]
    assert {"block": "OP", "pass": {"left_right": 1, "fore_aft": 1}} in copies[
        (0.0, -c, z)
    ]
    assert t["passes"] == [
        {"block": "left_right", "var": "side", "values": [0, 1]},
        {"block": "fore_aft", "var": "side", "values": [0, 1]},
    ]
    assert t["blocks"]["fore_aft"] == {"kind": "both_sides", "parent": "left_right"}
    assert t["blocks"]["up"] == {"kind": "move", "parent": None}


def test_a_ced_traces_to_the_interpreters_wires_blocks_frames_and_points():
    _check_ced(bt.trace(_ced()))


def test_without_the_tracer_hook_the_ced_check_fails(monkeypatch):
    # The disabled path: the trace's emits come from TransformStack.tracer.
    # With the base interpreter's hook in its place nothing is recorded, and
    # the check above must not pass (it would be comparing nothing).
    monkeypatch.setattr(bt._Tracer, "_trace", bd._Interpreter._trace)
    with pytest.raises((ValueError, AssertionError)):
        _check_ced(bt.trace(_ced()))


def test_a_repeat_with_a_rotate_each_has_one_frame_per_pass_with_its_value():
    tree = design(
        {
            "block": "repeat",
            "id": "spokes",
            "count": 3,
            "var": "k",
            "each": {"rotate": {"axis": "z", "deg": "120 * k"}},
            "body": [{"block": "wire_x", "id": "spoke", "from": 1, "to": 2}],
        }
    )
    t = bt.trace(tree)
    frames = [f for f in t["frames"] if f["block"] == "spokes"]
    assert [f["pass"] for f in frames] == [{"spokes": k} for k in range(3)]
    for k, f in enumerate(frames):
        assert np.array_equal(np.array(f["matrix"]), Transform.rotZ(120 * k).A)
    assert [w["pass"] for w in t["wires"]] == [{"spokes": k} for k in range(3)]
    assert {w["block"] for w in t["wires"]} == {"spoke"}
    assert t["passes"] == [{"block": "spokes", "var": "k", "values": [0, 1, 2]}]


def test_an_unused_point_is_marked_and_drawn_where_it_was_made():
    tree = design(
        {
            "block": "move",
            "by": [1, 2, 3],
            "body": [
                {"block": "point", "id": "spare", "name": "U", "at": [0, 0, 1]},
                {"block": "wire_z", "from": 0, "to": 1},
            ],
        }
    )
    (u,) = bt.trace(tree)["points"]
    assert u == {
        "name": "U",
        "block": "spare",
        "used": False,
        "copies": [{"world": [1.0, 2.0, 4.0], "uses": []}],
    }


@pytest.fixture
def client():
    return TestClient(app)


def test_the_route_answers_the_trace_and_puts_errors_on_blocks(client):
    got = client.post("/blocks/trace", json={"program": _ced()}).json()
    _check_ced(got)

    bad = design({"block": "wire_x", "id": "w", "from": 0, "to": "nope"})
    r = client.post("/blocks/trace", json={"program": bad}).json()
    assert [e["block_id"] for e in r["errors"]] == ["w"]
    assert r["wires"] == []

    # A refusal at run time, on its block.
    zero = design({"block": "wire_x", "id": "z", "from": 1, "to": 1})
    r = client.post("/blocks/trace", json={"program": zero}).json()
    assert r["errors"] == [
        {"block_id": "z", "message": "the wire starts and ends at the same point"}
    ]


_PROBE = (
    "from fastapi.testclient import TestClient; "
    "from antennaknobs.web import server; "
    "r = TestClient(server.app).post('/blocks/trace', json={'program': {}}); "
    "print(r.status_code, 'errors' in r.text)"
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
    return proc.stdout.split()


def test_the_hosted_app_serves_the_trace():
    # Design with blocks runs on the hosted app; the trace runs the
    # interpreter only, under the program cap. Both modes answer alike.
    assert _probe(hosted=False) == ["200", "True"]
    assert _probe(hosted=True) == ["200", "True"]
