"""The "Design with blocks" view's server side: wire names and the program's
station through compile, codegen and the interpreter; the /blocks router
(check, render, solve, and saving a design as a ``.py`` with its trailer),
which the hosted app does not mount; and a saved block file in the
user-design list."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from antennaknobs import block_codegen as cg
from antennaknobs import block_design as bd
from antennaknobs import user_designs as ud
from antennaknobs.block_templates import template
from antennaknobs.web.server import app


def _dipole():
    return template("dipole")


def _with_reflector(tree):
    t = copy.deepcopy(tree)
    t["body"][2]["body"].append(
        {
            "block": "move",
            "id": "reflector",
            "by": ["-0.15 * λ", 0, 0],
            "body": [{"block": "wire_y", "from": "-arm * 1.05", "to": "arm * 1.05"}],
        }
    )
    return t


def _wires(tree):
    cls = bd.blocks_builder(tree)
    b = cls()
    return bd.run(cls.block_program, b)


def _errors(tree):
    with pytest.raises(bd.BlockProgramError) as exc:
        bd.compile_program(tree)
    return exc.value.as_dicts()


# --- named wires and the station, in the engine --------------------------------


def test_the_driver_feeds_the_named_wire_and_names_stay_labels():
    ran = _wires(_dipole())
    assert ran.wire_names == ["arm", "arm", "feed"]
    fed = [w.ex for w in ran.wires]
    assert fed == [None, None, 1 + 0j]
    # A label for the station, not Wire.name: a named wire is a port edge to
    # the engines, and with no network every named wire would be a feed.
    assert all(w.name is None for w in ran.wires)


def test_the_station_driver_is_the_v1_feed_field_bit_for_bit():
    """The driver is ``ex`` on its wire: the same wires and the same code as
    the v1 spelling, ``feed: "centre"`` on an unnamed wire."""
    new = _dipole()
    old = copy.deepcopy(new)
    del old["station"]
    for w in (old["body"][2]["body"][0]["body"][0], old["body"][2]["body"][1]):
        del w["name"]
    old["body"][2]["body"][1]["feed"] = "centre"
    assert _wires(new).wires == _wires(old).wires
    assert cg.generate_code(new) == cg.generate_code(old)
    assert "st.wire_y(-eps, eps, ex=1 + 0j)" in cg.generate_code(new)
    assert "name=" not in cg.generate_code(new)


def test_the_generated_python_runs_to_the_interpreters_wires():
    tree = _with_reflector(_dipole())
    ns = {}
    exec(compile(cg.generate(tree), "<generated>", "exec"), ns)  # noqa: S102 — the test's oracle
    assert ns["Builder"]().build_wires() == bd.blocks_builder(tree)().build_wires()


def test_a_driver_on_a_wire_nobody_named_is_an_error_on_the_station():
    t = _dipole()
    t["station"]["drivers"][0]["wire"] = "nope"
    (e,) = _errors(t)
    assert e["block_id"] == "/station/drivers/0"
    assert "no wire is named 'nope'" in e["message"]
    assert "arm, feed" in e["message"]


@pytest.mark.parametrize(
    ("station", "says"),
    [
        ({"drivers": []}, "at least one driver"),
        ({"drivers": [{"wire": "feed", "at": "end"}]}, "centre"),
        ({"drivers": [{"wire": "feed"}]}, "missing 'at'"),
        ({"drivers": [{"wire": "feed", "at": "centre"}] * 2}, "already has a driver"),
        ({"ports": []}, "'ports' is not a field"),
    ],
)
def test_the_station_is_checked(station, says):
    t = _dipole()
    t["station"] = station
    assert any(says in e["message"] for e in _errors(t))


def test_a_driver_on_a_repeated_wire_is_refused_when_it_runs():
    t = _dipole()
    t["station"]["drivers"][0]["wire"] = "arm"
    with pytest.raises(bd.BlockError) as exc:
        _wires(t)
    assert exc.value.block_id == "/station/drivers/0"
    assert "made 2 times" in exc.value.message


def test_a_name_shared_by_two_blocks_cannot_be_driven():
    t = _dipole()
    t["body"][2]["body"][1]["name"] = "arm"
    t["station"]["drivers"][0]["wire"] = "arm"
    (e,) = _errors(t)
    assert "names 2 wire blocks" in e["message"]


def test_wire_names_are_checked_and_paths_take_one_base_name():
    t = _dipole()
    t["body"][2]["body"][1]["name"] = "1bad"
    assert any("not a wire name" in e["message"] for e in _errors(t))
    t = template("hentenna")
    t["body"][0]["body"][-1]["name"] = "feed"
    del t["body"][0]["body"][-1]["feed_segment"]
    t["body"][0]["body"][-2]["name"] = "bottom"
    t["station"] = {"drivers": [{"wire": "feed", "at": "centre"}]}
    assert _wires(t).wires == _wires(template("hentenna")).wires
    ran = _wires(t)
    assert ran.wire_names.count("bottom") == 3
    t["station"]["drivers"][0]["wire"] = "bottom"
    assert any("its centre is not one place" in e["message"] for e in _errors(t))


def test_codegen_spans_name_each_blocks_lines():
    code, spans = cg.generate_with_spans(_dipole())
    lines = code.split("\n")
    assert lines[spans["feed"][0]].strip() == "st.wire_y(-eps, eps, ex=1 + 0j)"
    a, b = spans["mast"]
    assert lines[a].strip().startswith("with st.push_pop_tr(Transform.translate(")
    assert a < spans["arms"][0] <= spans["arms"][1] < spans["feed"][0] == b
    # A block with no id is named by its pointer, as its errors are.
    assert lines[spans["/body/2/body/0/body/0"][0]].strip() == "st.wire_y(eps, arm)"
    assert code == cg.generate(_dipole())


# --- the router --------------------------------------------------------------------


@pytest.fixture
def client():
    return TestClient(app)


def test_check_and_render_put_errors_on_blocks(client):
    t = _dipole()
    t["body"][2]["body"][1]["to"] = "eps2"
    got = client.post("/blocks/check", json={"program": t}).json()
    assert got["errors"] == [
        {"block_id": "feed", "message": "to: no param or let is named 'eps2'"}
    ]
    got = client.post("/blocks/render", json={"program": t}).json()
    assert got["python"] is None and got["errors"]
    got = client.post("/blocks/render", json={"program": _dipole()}).json()
    assert got["errors"] == [] and got["python"] == cg.generate(_dipole())
    assert got["spans"]["feed"] == cg.generate_with_spans(_dipole())[1]["feed"]


def test_solve_gives_z_at_the_driver_and_a_reflector_moves_it(client):
    a = client.post("/blocks/solve", json={"program": _dipole()}).json()
    b = client.post(
        "/blocks/solve", json={"program": _with_reflector(_dipole())}
    ).json()
    assert a["errors"] == [] and b["errors"] == []
    assert (a["wires"], b["wires"]) == (3, 4)
    assert a["fed_blocks"] == ["feed"]
    za, zb = complex(a["z_re"], a["z_im"]), complex(b["z_re"], b["z_im"])
    assert 60 < za.real < 80  # a free-space half-wave dipole
    assert abs(zb - za) > 10
    assert a["swr"] > 1


def test_solve_reports_a_station_error_and_an_unfed_design(client):
    t = _dipole()
    t["station"]["drivers"][0]["wire"] = "arm"
    got = client.post("/blocks/solve", json={"program": t}).json()
    assert got["errors"][0]["block_id"] == "/station/drivers/0"
    del t["station"]
    got = client.post("/blocks/solve", json={"program": t}).json()
    assert "nothing feeds the design" in got["errors"][0]["message"]


def test_the_router_keeps_the_engines_bounds(client):
    assert client.post("/blocks/check", json={}).status_code == 422
    big = _dipole()
    big["name"] = "x" * 10
    big["pad"] = "x" * (bd.MAX_FILE_BYTES + 1)
    assert client.post("/blocks/check", json={"program": big}).status_code == 413
    t = _dipole()
    t["body"].append({"block": "repeat", "count": 257, "body": []})
    errs = client.post("/blocks/check", json={"program": t}).json()["errors"]
    assert any("0 to 256" in e["message"] for e in errs)


def test_template_endpoint(client):
    assert client.get("/blocks/template/dipole").json() == _dipole()
    assert client.get("/blocks/template/nope").status_code == 404


# Whether /blocks/save answers, asked of a fresh app over HTTP with the
# environment variable itself set (the hosted app serves Design with
# blocks but keeps no files). A probe in each mode, so it is seen to tell
# them apart; tests/test_hosted_blocks.py has the rest of the hosted
# routes, on this process's app.
_PROBE = (
    "from fastapi.testclient import TestClient; "
    "from antennaknobs.web import server; "
    "c = TestClient(server.app); "
    "s = c.post('/blocks/save', json={'program': {}}); "
    "r = c.post('/blocks/check', json={'program': {}}); "
    "print(s.status_code, r.status_code, 'errors' in r.text)"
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


def test_the_hosted_app_refuses_save_and_serves_the_rest():
    # Locally a save with no file name is the file name's 422.
    assert _probe(hosted=False) == ["422", "200", "True"]
    assert _probe(hosted=True) == ["403", "200", "True"]


def test_the_local_app_mounts_it(client):
    assert client.post("/blocks/check", json={"program": _dipole()}).json() == {
        "errors": []
    }


# --- saving a design as a .py, and opening it again ------------------------------


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """An empty designs folder, and the trust gate ON: a saved block file
    must load without the blanket trust the rest of the suite runs under."""
    d = tmp_path / "designs"
    d.mkdir()
    monkeypatch.setenv("ANTENNAKNOBS_USER_DIR", str(d))
    monkeypatch.delenv("ANTENNAKNOBS_TRUST_USER_DESIGNS", raising=False)
    monkeypatch.setenv("ANTENNAKNOBS_TRUST_FILE", str(tmp_path / "trust.json"))
    monkeypatch.chdir(tmp_path)  # no ./antenna_designs from the cwd
    return d


def _save(client, tree, file, **kw):
    return client.post("/blocks/save", json={"program": tree, "file": file, **kw})


def _canon(tree):
    return json.dumps(tree, sort_keys=True)


def _tamper(path):
    """A hand edit to the code, the trailer left as it was."""
    text = path.read_text()
    assert "st.wire_y(-eps, eps, ex=1 + 0j)" in text
    path.write_text(
        text.replace(
            "st.wire_y(-eps, eps, ex=1 + 0j)", "st.wire_y(-eps, 2 * eps, ex=1 + 0j)"
        )
    )


def test_save_writes_the_generated_file_and_it_reopens_as_the_same_program(
    client, folder
):
    tree = _with_reflector(_dipole())
    got = _save(client, tree, "my_yagi").json()
    assert got["design"] == "user.my_yagi" and got["file"] == "my_yagi"
    path = folder / "my_yagi.py"
    text = path.read_text()
    assert text == cg.generate(tree)
    assert text.rstrip("\n").rsplit("\n", 1)[1].startswith(cg.TRAILER_PREFIX)
    assert _canon(cg.reopen(text)) == _canon(tree)
    opened = client.get("/blocks/open", params={"design": "user.my_yagi"}).json()
    assert opened["state"] == "blocks" and opened["file"] == "my_yagi"
    assert _canon(opened["program"]) == _canon(tree)
    listed = client.get("/blocks/designs").json()["designs"]
    assert listed == [
        {
            "design": "user.my_yagi",
            "file": "my_yagi",
            "name": "Dipole",
            "state": "blocks",
        }
    ]


def test_a_saved_block_design_joins_the_user_designs_tagged_and_untrusted(
    client, folder
):
    """Q3: beside hand-written designs, tagged. It loads through the
    interpreter, so it needs no trust and is never executed."""
    _save(client, _dipole(), "blocky")
    (folder / "handmade.py").write_text(cg.generate_code(_dipole()))
    got = client.get("/examples").json()
    by_name = {e["name"]: e for e in got["examples"]}
    assert by_name["user.blocky"]["blocks"] is True
    # The hand-written twin (the same code, no trailer) is Python: it waits
    # for trust, and the catalog's own designs are untagged.
    assert "user.handmade" not in by_name
    assert any(
        e["name"] == "user.handmade" and e.get("trust_required") for e in got["errors"]
    )
    assert by_name["dipoles.invvee"]["blocks"] is False
    kind, cls = ud.load_user_file(folder / "blocky.py")
    assert kind == "design" and cls.__name__ == "BlocksBuilder"
    assert not any(
        m.startswith("antennaknobs._user_designs.blocky") for m in sys.modules
    )
    assert cls().build_wires() == bd.blocks_builder(_dipole())().build_wires()


def test_a_tampered_body_reads_as_hand_written(client, folder):
    _save(client, _dipole(), "edited")
    path = folder / "edited.py"
    _tamper(path)
    state, tree = cg.read_block_file(path)
    assert state == "hand_edited" and _canon(tree) == _canon(_dipole())
    opened = client.get("/blocks/open", params={"design": "user.edited"}).json()
    assert opened["state"] == "hand_edited" and opened["file"] is None
    assert "edited by hand" in opened["message"]
    assert _canon(opened["program"]) == _canon(_dipole())
    # Python again: the trust gate, no tag.
    got = client.get("/examples").json()
    assert "user.edited" not in {e["name"] for e in got["examples"]}
    assert any(
        e["name"] == "user.edited" and e.get("trust_required") for e in got["errors"]
    )
    with pytest.raises(Exception, match="not trusted|trust"):
        ud.load_user_file(path)
    assert client.get("/blocks/designs").json()["designs"][0]["state"] == "hand_edited"


def test_save_never_writes_over_hand_written_or_hand_edited_python(client, folder):
    (folder / "mine.py").write_text("# my own design\n")
    r = _save(client, _dipole(), "mine", overwrite=True)
    assert r.status_code == 409 and "written by hand" in r.json()["detail"]["message"]
    assert r.json()["detail"]["taken_by"] == "python"
    assert (folder / "mine.py").read_text() == "# my own design\n"
    _save(client, _dipole(), "edited")
    _tamper(folder / "edited.py")
    before = (folder / "edited.py").read_text()
    r = _save(client, _dipole(), "edited", overwrite=True)
    assert r.status_code == 409 and "edited by hand" in r.json()["detail"]["message"]
    assert (folder / "edited.py").read_text() == before
    assert client.get("/blocks/open", params={"design": "user.mine"}).status_code == 422


def test_save_overwrites_its_own_file_only_when_asked(client, folder):
    assert _save(client, _dipole(), "d").status_code == 200
    moved = _with_reflector(_dipole())
    r = _save(client, moved, "d")
    assert r.status_code == 409 and "already saved" in r.json()["detail"]["message"]
    assert r.json()["detail"]["taken_by"] == "blocks"
    assert _save(client, moved, "d", overwrite=True).status_code == 200
    assert _canon(cg.reopen((folder / "d.py").read_text())) == _canon(moved)
    assert [p.name for p in folder.iterdir()] == ["d.py"]  # no temp file left


@pytest.mark.parametrize(
    "file", ["", "1x", "a-b", "../x", "_private", "TEMPLATE", "x" * 65, None]
)
def test_save_checks_the_file_name(client, folder, file):
    assert _save(client, _dipole(), file).status_code == 422
    assert list(folder.iterdir()) == []


def test_save_refuses_a_program_with_errors_on_its_blocks(client, folder):
    t = _dipole()
    t["body"][2]["body"][1]["to"] = "eps2"
    r = _save(client, t, "broken")
    assert r.status_code == 422
    assert r.json()["detail"]["errors"][0]["block_id"] == "feed"
    assert list(folder.iterdir()) == []


def test_open_an_unknown_design(client, folder):
    assert client.get("/blocks/open", params={"design": "user.nope"}).status_code == 404
    assert (
        client.get("/blocks/open", params={"design": "dipoles.invvee"}).status_code
        == 404
    )
