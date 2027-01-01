"""AK#2114: the workbench serves a family over a dropdown (enum) knob.

`an.Cross(step=an.Sweep("wire_type", values=("28-awg-pvc", ...)))` ran from
``analyze`` and cost the design its whole list in the workbench: ``/analyses``
cast the options to float and answered 422. Everything here goes through the
endpoints the page uses (``/analyses``, ``/param_sweep``, ``/pattern_cell``,
``/keep``), a cell's request built from what ``/analyses`` served.

- the three *Wire gauge* analyses of ``dipoles.pota_invvee`` are served
  runnable, and each cell is `analyze`'s curve for the wire set over the
  design's defaults (the states they were until now);
- every gauge's cell follows the live knobs: `base` moves each one's curve,
  held curve and pattern;
- an option the dropdown does not offer is refused by name, and so is a
  dropdown with no values and a design that cannot take the option;
- an analysis that cannot be served is one refused entry, whatever the
  reason: the design's others still list.

Mutation notes (run by hand, 2026-12-31; each reverted after):
  - `analyses.option_refusal` returning None always: the unknown-option tests fail
    (the family is served runnable with the unknown wire in it);
  - `_entry` calling `_served_entry` with no try: every refused-entry test
    fails (422 for a ValueError, the exception itself for the others);
  - the designs cross skipping `analyses.family_refusal`: its test fails.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from antennaknobs import analyses as an
from antennaknobs import analysis_run as ar
from antennaknobs.cli import cli, get_builder
from antennaknobs.designs.dipoles.pota_invvee import PVC_WIRES, Builder
from antennaknobs.network import WIRES
from antennaknobs.web import server
from antennaknobs.web.adapter import list_designs

POTA = "dipoles.pota_invvee"
INVVEE = "dipoles.invvee"
YAGI = "beams.owa_yagi"
GAUGE = ("Z vs length by gauge", "resonant length by gauge", "patterns by gauge")
ENDS = (PVC_WIRES[0], PVC_WIRES[-1])
REL = 1e-9


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(server.app)


def _listed(client, req) -> dict:
    r = client.post("/analyses", json=req)
    assert r.status_code == 200, r.text
    return {a["name"]: a for a in r.json()["analyses"]}


def _offer(monkeypatch, *analyses, geometry=POTA):
    cls = type(get_builder(geometry)())
    monkeypatch.setattr(cls, "build_analyses", lambda self: list(analyses))


def _family(name, values, **kw):
    return an.Analysis(
        name,
        an.Sweep("length_factor", 0.93, 0.95, points=2),
        cross=an.Cross(step=an.Sweep("wire_type", values=values)),
        **kw,
    )


def _session(client, **over) -> dict:
    """A fresh session's request for the design, at one pinned density."""
    (ex,) = [e for e in client.get("/examples").json()["examples"] if e["name"] == POTA]
    knobs = {
        p["name"]: p["default"]
        for p in ex["param_schema"]
        if "default" in p and "params" not in p
    }
    return {
        "geometry": POTA,
        **knobs,
        "design_freq_mhz": 14.1,
        "measurement_freq_mhz": 14.1,
        "solver": "momwire",
        "momwire_model": "bs2",
        "n_per_wire": 11,
        "ground": False,
        # Over ground where a test asks for it, the quick reflection-coefficient
        # one: these are about which knobs reach the solve.
        "ground_model": "fast",
        **over,
    }


def _curve(client, w, wire, *, values=None, **over) -> list[dict]:
    """The records the chart gets for the family's ``wire`` cell of the served
    analysis ``w``: the session's request, the step's knob set over it."""
    assert wire in w["step"]["values"]
    body = _session(client, **over)
    body[w["step"]["knob"]] = wire
    body["param"], body["values"] = w["param"], values or w["values"]
    if w["hold"]:
        body["hold"] = w["hold"]["spec"]
    r = client.post("/param_sweep", json=body)
    assert r.status_code == 200, r.text
    recs = [json.loads(line) for line in r.text.splitlines() if line.strip()]
    recs = [x for x in recs if "z_re" in x]
    assert len(recs) == len(body["values"]), r.text
    return recs


def _z(recs) -> list[complex]:
    return [complex(r["z_re"], r["z_im"]) for r in recs]


def _cell(client, wire, **over) -> dict:
    body = _session(client, elev_az_deg=0, az_elev_deg=30, ground=True, **over)
    r = client.post("/pattern_cell", json={**body, "wire_type": wire})
    assert r.status_code == 200, r.text
    return r.json()["metrics"]


# ── what /analyses serves ────────────────────────────────────────────────────


def test_the_wire_gauge_analyses_are_served_as_a_dropdown_family(client):
    listed = _listed(client, {"geometry": POTA})
    for name in GAUGE:
        w = listed[name]["workbench"]
        assert w["runs"] is True, w
        assert w["axes"] == ["step"] and w["states"] is None
        assert w["step"] == {
            "knob": "wire_type",
            "values": list(PVC_WIRES),
            "labels": [f"wire_type = {v}" for v in PVC_WIRES],
        }
        # The CLI's own labels for the same cells.
        (a,) = [a for a in Builder().build_analyses() if a.name == name]
        assert w["step"]["labels"] == [
            c.label for c in ar.cells(a, "momwire", Builder())
        ]
    assert listed[GAUGE[1]]["workbench"]["hold"]["knobs"] == ["length_factor"]
    # Each gauge's own tuning is the same family, tuned per cell (AK#2115).
    assert listed["band-tuned SWR by gauge"]["workbench"]["axes"] == ["step"]


@pytest.mark.parametrize("values", [("28-awg-pvc", "30-awg-pvc"), (28, 22)])
def test_an_option_the_dropdown_does_not_offer_is_refused_by_name(
    monkeypatch, client, values
):
    _offer(monkeypatch, _family("bad", values), _family("good", ENDS))
    listed = _listed(client, {"geometry": POTA})
    w = listed["bad"]["workbench"]
    bad = next(v for v in values if v not in WIRES)
    assert w["runs"] is False
    assert w["why"].startswith(
        f"REFUSED: the family over wire_type: {bad!r} is not an option of wire_type; it offers "
    )
    assert "12-awg-pvc" in w["why"]
    # The others still list, the library's own included.
    assert listed["good"]["workbench"]["runs"] is True
    assert listed["convergence"]["workbench"]["runs"] is True


def test_an_unknown_option_in_a_pattern_family_is_refused_too(monkeypatch, client):
    p = an.patterns(
        name="p", cross=an.Cross(step=an.Sweep("wire_type", values=("nope",)))
    )
    _offer(monkeypatch, p)
    w = _listed(client, {"geometry": POTA})["p"]["workbench"]
    assert w["runs"] is False and "'nope' is not an option" in w["why"]


def test_a_dropdown_family_without_values_says_to_list_them(monkeypatch, client):
    a = an.Analysis(
        "all",
        an.Sweep("length_factor", 0.9, 1.0, points=3),
        cross=an.Cross(step=an.Sweep("wire_type", points=3)),
    )
    _offer(monkeypatch, a)
    w = _listed(client, {"geometry": POTA})["all"]["workbench"]
    assert w["runs"] is False
    assert "it is a dropdown, which has no range; list the options" in w["why"]


def test_text_on_a_numeric_knob_is_refused_by_name(monkeypatch, client):
    a = an.Analysis(
        "t",
        an.Sweep("length_factor", 0.9, 1.0, points=3),
        cross=an.Cross(step=an.Sweep("base", values=("low", "high"))),
    )
    _offer(monkeypatch, a)
    w = _listed(client, {"geometry": POTA})["t"]["workbench"]
    assert w == {
        "runs": False,
        "why": "REFUSED: the family over base: 'low' is not a number",
    }


def test_a_design_without_the_dropdown_is_a_refused_cell(monkeypatch, client):
    # Crossed with a design that has no wire_type: its curves would all be the
    # same wire under different names, so that design's cells are refused.
    a = an.Analysis(
        "d",
        an.Sweep("length_factor", 0.93, 0.95, points=2),
        cross=(
            an.Cross(designs=(POTA, INVVEE)),
            an.Cross(step=an.Sweep("wire_type", values=ENDS)),
        ),
    )
    _offer(monkeypatch, a)
    w = _listed(client, {"geometry": POTA})["d"]["workbench"]
    assert w["runs"] is True
    mine, other = w["designs"]
    assert mine["refused"] is None
    assert "wire_type" in other["refused"]


@pytest.mark.parametrize("values", [(20.0, 40.0), None])
def test_a_design_without_the_numeric_knob_is_a_refused_cell(
    monkeypatch, client, values
):
    """The same for a NUMERIC family (AK#2114 follow-up): the workbench served
    the other design's cells runnable, its request ignored the field, and the
    curves were one antenna under several names."""
    step = (
        an.Sweep("angle_deg", values=values)
        if values
        else an.Sweep("angle_deg", 20.0, 40.0, points=2)
    )
    a = an.Analysis(
        "n",
        an.Sweep("length_factor", 0.93, 0.95, points=2),
        cross=(an.Cross(designs=(POTA, YAGI)), an.Cross(step=step)),
    )
    assert "angle_deg" not in get_builder(YAGI)()._params
    _offer(monkeypatch, a)
    w = _listed(client, {"geometry": POTA})["n"]["workbench"]
    assert w["runs"] is True
    mine, other = w["designs"]
    assert mine["refused"] is None
    assert other["refused"] == (
        "the family over angle_deg: this design has no knob 'angle_deg'"
    )


def _analyze(monkeypatch, tmp_path, *extra, analysis):
    _offer(monkeypatch, analysis)
    cli(["analyze", "--builder", POTA, *extra, "--ground", "free",
         "--engine", "momwire:bs2", "--nominal-nsegs", "11",
         "--fn", str(tmp_path / "f.png")])  # fmt: skip


@pytest.mark.parametrize("pattern", [False, True])
def test_analyze_refuses_an_unknown_option_by_name(monkeypatch, tmp_path, pattern):
    """``analyze`` set the option, built the design and died on a KeyError
    from the wire table."""
    values = ("28-awg-pvc", "30-awg-pvc")
    a = (
        an.patterns(
            name="bad", cross=an.Cross(step=an.Sweep("wire_type", values=values))
        )
        if pattern
        else _family("bad", values)
    )
    with pytest.raises(SystemExit) as e:
        _analyze(monkeypatch, tmp_path, "--analysis", "bad", analysis=a)
    words = str(e.value)
    assert "REFUSED: the family over wire_type: '30-awg-pvc' is not an option" in words
    assert all(w in words for w in WIRES)


def test_analyze_lists_the_refusal(monkeypatch, tmp_path, capsys):
    _analyze(monkeypatch, tmp_path, "--list", analysis=_family("bad", ("nope",)))
    out = capsys.readouterr().out
    assert "REFUSED: the family over wire_type: 'nope' is not an option" in out


def test_analyze_refuses_the_cells_of_a_design_without_the_knob(
    monkeypatch, tmp_path, capsys
):
    a = an.Analysis(
        "n",
        an.Sweep("length_factor", 0.93, 0.95, points=2),
        cross=(
            an.Cross(designs=(POTA, YAGI)),
            an.Cross(step=an.Sweep("angle_deg", values=(20.0, 40.0))),
        ),
    )
    _analyze(monkeypatch, tmp_path, "--analysis", "n", analysis=a)
    out = capsys.readouterr().out
    assert out.count("the family over angle_deg: this design has no knob") == 2


# ── states ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("option", ["30-awg-pvc", 28])
def test_a_state_naming_an_unknown_option_is_refused_by_name(
    monkeypatch, client, tmp_path, option
):
    def analysis(**kw):
        return an.Analysis(
            "s",
            an.Sweep("length_factor", 0.93, 0.95, points=2),
            cross=an.Cross(
                states=(
                    an.State("thin", wire_type="28-awg-pvc", **kw),
                    an.State("typo", wire_type=option, **kw),
                )
            ),
        )

    words = f"state 'typo' sets wire_type: {option!r} is not an option of wire_type"
    _offer(monkeypatch, analysis())
    w = _listed(client, {"geometry": POTA})["s"]["workbench"]
    assert w["runs"] is False
    assert words in w["why"] and "12-awg-pvc" in w["why"]
    with pytest.raises(SystemExit, match="is not an option of wire_type; it offers"):
        _analyze(monkeypatch, tmp_path, "--analysis", "s", analysis=analysis())
    # A state on a design it names is its own cell's refusal: the rest runs.
    _offer(monkeypatch, analysis(design=POTA))
    w = _listed(client, {"geometry": POTA})["s"]["workbench"]
    assert w["runs"] is True
    good, bad = w["states"]
    assert good["refused"] is None and words in bad["refused"]


def test_every_catalog_state_and_family_names_real_options():
    """The new refusals cost no shipped analysis its run."""
    for name in list_designs():
        b = get_builder(name)()
        for a in b.build_analyses():
            assert not [p for p in an.problems(a, b) if "not an option" in p], name


# ── one bad analysis is one refused entry ────────────────────────────────────


def test_an_analysis_that_cannot_be_served_is_refused_alone(monkeypatch, client):
    # A cause with nothing to do with a family: a SWEEP over a dropdown,
    # whose text has no place on an axis.
    swept = an.Analysis("swept wire", an.Sweep("wire_type", values=ENDS))
    sound = _family("good", ENDS)
    _offer(monkeypatch, swept, sound)
    listed = _listed(client, {"geometry": POTA})
    w = listed["swept wire"]
    assert w["workbench"]["runs"] is False
    assert "could not be served" in w["workbench"]["why"]
    assert "28-awg-pvc" in w["workbench"]["why"]
    assert w["problems"] == [w["workbench"]["why"]] and w["origin"] == "design"
    # Its Python is still there to read and fix.
    assert 'an.Sweep("wire_type"' in w["code"]
    assert listed["good"]["workbench"]["runs"] is True
    assert listed["convergence"]["workbench"]["runs"] is True


@pytest.mark.parametrize(
    ("raised", "words"),
    [
        (ValueError("its own words"), "could not be served: its own words"),
        (SystemExit("a refusal's words"), "could not be served: a refusal's words"),
        (KeyError("lost"), "could not be served: KeyError: 'lost'"),
        (TypeError("no code form"), "could not be served: TypeError: no code form"),
    ],
)
def test_whatever_an_analysis_raises_the_others_still_list(
    monkeypatch, client, raised, words
):
    before = _listed(client, {"geometry": POTA})
    inner = ar.summary

    def summary(a, builder):
        if a.name == GAUGE[0]:
            raise raised
        return inner(a, builder)

    monkeypatch.setattr(ar, "summary", summary)
    after = _listed(client, {"geometry": POTA})
    assert list(after) == list(before)
    assert after[GAUGE[0]]["workbench"] == {"runs": False, "why": words}
    assert {k: v for k, v in after.items() if k != GAUGE[0]} == {
        k: v for k, v in before.items() if k != GAUGE[0]
    }


def test_an_analysis_with_no_data_form_is_refused_with_neither(monkeypatch, client):
    inner = an.to_data

    def to_data(value):
        if getattr(value, "name", None) == "bad":
            raise TypeError("no data form")
        return inner(value)

    monkeypatch.setattr(an, "to_data", to_data)
    _offer(monkeypatch, _family("bad", ENDS), _family("good", ENDS))
    listed = _listed(client, {"geometry": POTA})
    assert listed["bad"]["workbench"]["runs"] is False
    assert listed["bad"]["spec"] is None
    assert listed["good"]["workbench"]["runs"] is True


def test_a_bad_request_is_still_a_422(client):
    r = client.post("/analyses", json={"geometry": POTA, "n_per_wire": "many"})
    assert r.status_code == 422
    r = client.post("/analyses", json={"geometry": "dipoles.nope"})
    assert r.status_code == 422


# ── the curves ───────────────────────────────────────────────────────────────


@pytest.mark.antenna_computation_check
def test_at_the_defaults_a_gauge_is_the_curve_its_state_was(
    monkeypatch, client, capsys, tmp_path
):
    """The chart's family cell at the design's defaults against `analyze` of
    the same sweep crossed with STATES (what these analyses were): the plain
    sweep and the held one."""
    states = an.Cross(states=tuple(an.State(w, wire_type=w) for w in ENDS))
    plain = an.Analysis(
        "plain", an.Sweep("length_factor", 0.93, 0.95, points=2), cross=states
    )
    held = an.Analysis(
        "held",
        an.Sweep("base", 5, 9, points=2),
        cross=states,
        hold=an.Hold("resonance", adjust=("length_factor",)),
    )
    listed = _listed(client, {"geometry": POTA})
    runs: list[dict] = []
    inner = ar.run

    def run(*args, **kwargs):
        runs.append(inner(*args, **kwargs))
        return runs[-1]

    monkeypatch.setattr(ar, "run", run)
    _offer(monkeypatch, plain, held)
    for a, name in ((plain, GAUGE[0]), (held, GAUGE[1])):
        cli(["analyze", "--builder", POTA, "--analysis", a.name, "--ground", "free",
             "--engine", "momwire:bs2", "--nominal-nsegs", "11",
             "--fn", str(tmp_path / "f.png")])  # fmt: skip
        capsys.readouterr()
        for wire in ENDS:
            xs, want = runs[-1]["curves"][wire]
            recs = _curve(
                client, listed[name]["workbench"], wire, values=[float(x) for x in xs]
            )
            for got, z in zip(_z(recs), want, strict=True):
                assert abs(got - z) <= REL * abs(z), (name, wire)


def test_the_live_base_moves_every_gauge(client):
    w = _listed(client, {"geometry": POTA})[GAUGE[0]]["workbench"]
    for wire in PVC_WIRES:
        at7, at9 = (
            _z(_curve(client, w, wire, values=[0.94], base=b, ground=True))[0]
            for b in (7.0, 9.0)
        )
        assert abs(at9 - at7) > 1.0, wire
        # Not only the base: every live knob is under the family.
        flat = _z(_curve(client, w, wire, values=[0.94], angle_deg=10.0, ground=True))
        assert abs(flat[0] - at7) > 1.0, wire


def test_a_held_gauge_follows_the_live_knobs(client):
    w = _listed(client, {"geometry": POTA})[GAUGE[1]]["workbench"]
    for wire in ENDS:
        stock, flat = (
            _curve(client, w, wire, values=[7.0], angle_deg=a, ground=True)[0]
            for a in (30.0, 5.0)
        )
        assert abs(stock["z_im"]) < 0.1 and abs(flat["z_im"]) < 0.1
        assert stock["z_re"] != pytest.approx(flat["z_re"], abs=0.5)


def test_the_live_base_moves_every_gauges_pattern(client):
    for wire in ENDS:
        low, high = (_cell(client, wire, base=b) for b in (7.0, 12.0))
        assert low["takeoff_deg"] != high["takeoff_deg"]
    # And the wires differ at one height: the option reached the solve.
    thin, thick = (_cell(client, wire, base=7.0)["peak_gain_dbi"] for wire in ENDS)
    assert thick - thin > 0.2


# ── keep ─────────────────────────────────────────────────────────────────────


def _keep(client, options, form="analysis"):
    return client.post(
        "/keep",
        json={
            "origin": "chart",
            "form": form,
            "spec": None,
            "family": {"knob": "wire_type", "options": options},
            "tab": {"geometry": POTA, "wire_type": "18-awg", "base": 9.0},
        },
    )


def test_a_dropdown_family_is_kept_as_its_values(client):
    r = _keep(client, list(ENDS))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["problems"] == []
    assert (
        'an.Cross(step=an.Sweep("wire_type", values=("28-awg-pvc", "12-awg-pvc")))'
        in out["code"]
    )
    # As a study: the tab's other knobs, never the one the family steps.
    code = _keep(client, list(ENDS), "study").json()["code"]
    assert "base=9.0" in code and "18-awg" not in code


@pytest.mark.parametrize(
    ("options", "words"),
    [
        ([], "family.options is a list"),
        ([28], "family.options is a list"),
        ("28-awg-pvc", "family.options is a list"),
        ([f"{g}" for g in range(7)], "over the cap of 6"),
    ],
)
def test_a_dropdown_family_the_keep_cannot_write_is_refused(client, options, words):
    r = _keep(client, options)
    assert r.status_code == 422
    assert words in r.json()["detail"]
