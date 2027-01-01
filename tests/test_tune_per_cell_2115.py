"""A tune: an `an.Hold` solved once per cell, before the cell's sweep or
pattern runs (AK#2115, ``Analysis(tune=...)``).

The reference for every number is made by hand, never through the new path:
``antennaknobs optimize`` run as a user runs it on one cell's design, its
printed knobs set on a fresh builder, and that builder solved by the engine
directly.
"""

import csv
import json
import re

import numpy as np
import pytest
from starlette.testclient import TestClient

from antennaknobs import analyses as an
from antennaknobs import analyses_text as at
from antennaknobs import analysis_run as ar
from antennaknobs.cli import cli
from antennaknobs import hold as hd
from antennaknobs.cli import make_engine_factory, resolve_ground
from antennaknobs.designs.dipoles.pota_invvee import PVC_WIRES, Builder
from antennaknobs.engines.momwire import MomwireEngine
from antennaknobs.engines.pynec import DEFAULT_GROUND
from antennaknobs.sweep_csv import CsvOut
from antennaknobs.web import server

POTA = "dipoles.pota_invvee"
KNOBS = ("length_factor", "angle_deg")
MATCH = an.Hold("match_z0", adjust=KNOBS)
BAND = an.Hold(
    "swr",
    adjust=KNOBS,
    bands=(an.Band(14.0), an.Band(14.35)),
    mean_weight=0,
    bounds=(an.Knob("angle_deg", 30, 55),),
)
RESONANT = an.Hold("resonance", adjust=("length_factor",))
ENDS = (PVC_WIRES[0], PVC_WIRES[-1])
WIRES2 = an.Cross(step=an.Sweep("wire_type", values=ENDS))
BAND_ARGS = (
    "--bands",
    "14.0,14.35",
    "--mean-weight",
    "0",
    "--bound",
    "angle_deg=30:55",
)
FREQS = (13.8, 14.1, 14.35)


def _optimized(capsys, knobs, *args, **settings) -> dict:
    """The knobs ``antennaknobs optimize`` prints for the design at
    ``settings``."""
    argv = ["optimize", "--builder", POTA, "--ground", "finite", "--fn", "/dev/null"]
    argv += ["--params", *knobs, *args]
    if settings:
        argv += ["--set", *(f"{k}={v}" for k, v in settings.items())]
    capsys.readouterr()
    cli(argv)
    block = capsys.readouterr().out.split("# Optimized knobs")[1]
    return {k: float(re.search(rf"'{k}': ([-\d.e]+),", block)[1]) for k in knobs}


def _engine(**settings):
    b = Builder()
    for k, v in settings.items():
        setattr(b, k, v)
    return MomwireEngine(b, ground=DEFAULT_GROUND)


def _z_by_hand(freqs, **settings):
    out = []
    for f in freqs:
        out.append(_engine(**settings, freq=f).impedance()[0])
    return np.array(out)


def _run(a, tmp_path, *, ground="finite", csv=None, name="x.png", **settings):
    """``antennaknobs analyze`` on ``a``, the design at ``settings``."""

    def design():
        b = Builder()
        for k, v in settings.items():
            setattr(b, k, v)
        return b

    def factory_for(engine, spec, _density):
        return make_engine_factory(engine, resolve_ground(spec or ground, Builder))

    return ar.run(
        a,
        design,
        factory_for=factory_for,
        ground_label_for=lambda spec: spec or ground,
        session_engine="momwire",
        fn=str(tmp_path / name),
        csv=csv,
    )


def _curves(a, tmp_path, **kw):
    return {
        k: np.asarray(z).ravel()
        for k, (_, z) in _run(a, tmp_path, **kw)["curves"].items()
    }


# ── each cell on its own antenna, against `optimize` by hand ─────────────────


def test_a_band_tuned_frequency_sweep_is_optimize_then_sweep(capsys, tmp_path):
    a = an.Analysis("t", an.Sweep(an.FREQUENCY, values=FREQS), cross=WIRES2, tune=BAND)
    got = _curves(a, tmp_path)
    assert len(got) == 2
    knobs = {}
    for wire in ENDS:
        knobs[wire] = _optimized(capsys, KNOBS, *BAND_ARGS, wire_type=wire)
        want = _z_by_hand(FREQS, wire_type=wire, **knobs[wire])
        np.testing.assert_allclose(got[f"wire_type = {wire}"], want, rtol=2e-5)
    # Two antennas, not one tune shared.
    assert abs(knobs[ENDS[0]]["length_factor"] - knobs[ENDS[1]]["length_factor"]) > 0.01


@pytest.mark.parametrize("tune", [MATCH, RESONANT], ids=["match_z0", "resonance"])
def test_a_one_frequency_tune_is_optimize_then_sweep(capsys, tmp_path, tune):
    a = an.Analysis("t", an.Sweep(an.FREQUENCY, values=FREQS), cross=WIRES2, tune=tune)
    got = _curves(a, tmp_path)
    args = () if tune is MATCH else ("--resonance",)
    # A match by hand takes seconds: the second cell alone, which a tune
    # shared with the first would also move.
    for wire in ENDS[1:] if tune is MATCH else ENDS:
        knobs = _optimized(capsys, tune.adjust, *args, wire_type=wire)
        want = _z_by_hand(FREQS, wire_type=wire, **knobs)
        # Two solvers of one root: to the tolerance each stops at.
        np.testing.assert_allclose(got[f"wire_type = {wire}"], want, atol=0.2)


def test_a_state_cell_tunes_on_its_own_state(capsys, tmp_path):
    low, high = an.State("low", base=5.0), an.State("high", base=10.0)
    a = an.Analysis(
        "t",
        an.Sweep(an.FREQUENCY, values=FREQS),
        cross=an.Cross(states=(low, high)),
        tune=BAND,
    )
    got = _curves(a, tmp_path)
    for s, base in ((low, 5.0), (high, 10.0)):
        knobs = _optimized(capsys, KNOBS, *BAND_ARGS, base=base)
        want = _z_by_hand(FREQS, base=base, **knobs)
        np.testing.assert_allclose(got[s.name], want, rtol=2e-5)


def test_engine_and_ground_cells_each_resonate_on_their_own(tmp_path):
    a = an.Analysis(
        "t",
        an.Sweep(an.FREQUENCY, values=(14.1,)),
        cross=(
            an.Cross(engines=("momwire:bs2", "momwire:sinusoidal")),
            an.Cross(grounds=("free", "finite")),
        ),
        tune=RESONANT,
    )
    out = _run(a, tmp_path)
    assert len(out["curves"]) == 4
    for label, (_, z) in out["curves"].items():
        assert abs(np.ravel(z)[0].imag) < hd.HOLD_TOL, label
    lengths = [t.params["length_factor"] for t in out["tuned"].values()]
    assert len({round(v, 6) for v in lengths}) == 4


def test_a_knob_sweep_is_tuned_once_at_its_start(tmp_path):
    a = an.Analysis("t", an.Sweep("base", values=(5.0, 7.0, 9.0)), tune=MATCH)
    out = _run(a, tmp_path)
    ((_, z),) = out["curves"].values()
    ((_, t),) = out["tuned"].items()
    # Tuned at the design's own 7 m and left there.
    assert abs(np.ravel(z)[1] - 50) < 0.01
    want = [_engine(base=b, **t.params).impedance()[0] for b in (5.0, 7.0, 9.0)]
    np.testing.assert_allclose(np.ravel(z), want, rtol=1e-9)
    assert abs(want[0] - 50) > 1


def test_a_tuned_pattern_is_the_tuned_antennas(capsys, tmp_path):
    out = _run(an.patterns(cross=WIRES2, tune=MATCH), tmp_path)
    # The second cell: a tune shared with the first would show in it.
    wire, label = ENDS[1], f"wire_type = {ENDS[1]}"
    knobs = _optimized(capsys, KNOBS, wire_type=wire)
    for k in KNOBS:
        assert out["tuned"][label].params[k] == pytest.approx(knobs[k], rel=2e-3)

    def peak(**settings):
        got = _run(an.patterns(), tmp_path, wire_type=wire, **settings)
        (w,) = got["patterns"].values()
        return w.metrics["peak_gain_dbi"]

    got = out["patterns"][label].metrics["peak_gain_dbi"]
    assert got == pytest.approx(peak(**knobs), abs=2e-3)
    assert abs(got - peak()) > 0.02


# ── a cell that does not converge, a knob at its bound ───────────────────────


def test_a_cell_with_no_root_is_refused_by_name_and_the_others_drawn(capsys, tmp_path):
    # Over 45-60 degrees only 28 AWG has a 50 ohm root (46.4): 12 AWG's is at
    # 44.9, just outside, so a near miss is exactly what it would be drawn at.
    tune = an.Hold("match_z0", adjust=KNOBS, bounds=(an.Knob("angle_deg", 45, 60),))
    for a in (
        an.Analysis("t", an.Sweep(an.FREQUENCY, values=FREQS), cross=WIRES2, tune=tune),
        an.patterns(cross=WIRES2, tune=tune),
    ):
        out = _run(a, tmp_path)
        drawn = out.get("curves", out.get("patterns"))
        assert list(drawn) == [f"wire_type = {ENDS[0]}"]
        why = out["refused"][f"wire_type = {ENDS[1]}"]
        assert why.startswith("not tuned: no match found"), why
        assert list(out["tuned"]) == [f"wire_type = {ENDS[0]}"]
        assert why in capsys.readouterr().out


def _tune_cell(h, **kw):
    from antennaknobs import band_opt

    b = Builder()
    b.wire_type = ENDS[0]
    make = lambda b: MomwireEngine(b, ground=DEFAULT_GROUND)  # noqa: E731
    free = hd.tune_free_of(h, b)
    return hd.tune_cell(
        h,
        free,
        hd.tune_start_of(h, b, free),
        solve_fn=hd.builder_solve_fn(b, make, 50.0),
        sweep_fn=band_opt.builder_sweep_fn(b, make, 50.0),
        **kw,
    )


def test_a_minimax_stopped_short_is_refused_with_its_worst_swr():
    t = _tune_cell(BAND, max_evals=6)
    assert re.match(
        r"the minimax did not converge within \d+ evals; it stopped at", t.refused
    )
    assert _tune_cell(BAND).refused is None


def test_a_knob_at_its_bound_is_named(capsys, tmp_path):
    # 28 AWG over the knob's own 0-60 stalls on a flat dipole.
    wide = an.Hold("swr", adjust=KNOBS, bands=BAND.bands, mean_weight=0)
    cross = an.Cross(step=an.Sweep("wire_type", values=ENDS[:1]))
    a = an.Analysis("t", an.Sweep(an.FREQUENCY, values=(14.1,)), cross=cross, tune=wide)
    out = _run(a, tmp_path)
    (t,) = out["tuned"].values()
    assert [(b["name"], b["bound"]) for b in t.at_bound] == [("angle_deg", "min")]
    assert t.worst_swr == pytest.approx(1.84, abs=0.01)
    assert "angle_deg ended at its min (0)" in capsys.readouterr().out


# ── the numbers where they can be read ───────────────────────────────────────


def test_the_csvs_carry_each_cells_tuned_knobs(tmp_path):
    f = an.Analysis("t", an.Sweep(an.FREQUENCY, values=FREQS), cross=WIRES2, tune=MATCH)
    out = _run(f, tmp_path, csv=CsvOut(str(tmp_path / "f.csv")))
    rows = list(csv.DictReader((tmp_path / "f.csv").open()))
    assert len(rows) == len(FREQS)
    for label, t in out["tuned"].items():
        for k, v in t.params.items():
            assert [float(r[f"{label} {k}"]) for r in rows] == [v] * len(rows)

    p = an.patterns(cross=WIRES2, tune=MATCH, views=(an.PatternTable(),))
    out = _run(p, tmp_path, csv=CsvOut(str(tmp_path / "p.csv")))
    text = (tmp_path / "p.csv").read_text()
    rows = list(csv.DictReader(text.splitlines()))
    assert {r["cell"]: float(r["angle_deg"]) for r in rows} == {
        label: t.params["angle_deg"] for label, t in out["tuned"].items()
    }


def test_the_knobs_view_draws_a_tuned_sweep_and_a_tuned_pattern(tmp_path):
    both = (an.Swr(), an.Knobs())
    f = an.Analysis("t", an.Sweep(an.FREQUENCY, values=FREQS), tune=MATCH, views=both)
    _run(f, tmp_path, name="f.png")
    p = an.patterns(tune=MATCH, views=(an.Knobs(),))
    _run(p, tmp_path, name="p.png")
    names = {x.name for x in tmp_path.iterdir()}
    assert {"f.png", "f-knobs.png", "p.png"} <= names


# ── what is refused, by name ─────────────────────────────────────────────────


def _problems(**kw):
    a = an.Analysis("t", **{"sweep": an.Sweep(an.FREQUENCY, values=FREQS), **kw})
    return " ".join([*an.problems(a, Builder()), *ar.cli_gaps(a, Builder())])


@pytest.mark.parametrize(
    ("kw", "words"),
    [
        ({"tune": an.Hold("swr", adjust=KNOBS)}, "tune swr at one frequency"),
        (
            {"sweep": an.Sweep(an.DENSITY, values=(10, 20)), "tune": MATCH},
            "a tune on a density ladder: not in this version",
        ),
        (
            {"sweep": an.Sweep("base", values=(5, 7)), "tune": MATCH, "hold": RESONANT},
            "a tune and a hold on one analysis",
        ),
        (
            {"tune": MATCH, "cross": an.Cross(step=an.Sweep("angle_deg", values=(30, 40)))},
            "the tune adjusts angle_deg, which the family steps",
        ),
        (
            {"tune": MATCH, "cross": an.Cross(states=(an.State("s", angle_deg=30),))},
            "sets angle_deg, which the tune adjusts for each cell",
        ),
        ({"tune": an.Hold("resonance", adjust=("nope",))}, "nope"),
    ],
)  # fmt: skip
def test_a_tune_that_cannot_run_is_refused_by_name(kw, words):
    assert words in _problems(**kw)


def test_the_constructor_refuses_a_swept_tuned_knob_and_a_non_hold():
    with pytest.raises(ValueError, match="swept or tuned, not both"):
        an.Analysis("t", an.Sweep("angle_deg", values=(30, 40)), tune=MATCH)
    with pytest.raises(TypeError, match="tune is an an.Hold"):
        an.patterns(tune="match_z0")
    # A hold on a pattern is still refused, and now says what does it.
    with pytest.raises(ValueError, match="tune= takes the same"):
        an.patterns(hold=MATCH)


def test_a_tune_moving_the_frequency_is_refused():
    with pytest.raises(hd.HoldRefused, match="adjusts freq"):
        hd.tune_free_of(
            an.Hold("resonance", ("freq",), bounds=(an.Knob("freq", 13, 15),)),
            Builder(),
        )


# ── kept, copied and linked ──────────────────────────────────────────────────


def test_a_tune_round_trips_as_code_data_and_link_text():
    a = an.Analysis("t", an.Sweep(an.FREQUENCY, values=FREQS), cross=WIRES2, tune=BAND)
    assert an.from_data(json.loads(json.dumps(an.to_data(a)))) == a
    assert eval(an.to_code(a), {"an": an}) == a
    assert tuple(at.read(at.write((a,)))) == (a,)
    plain = an.Analysis("t", an.Sweep(an.FREQUENCY, values=FREQS))
    assert "tune" not in an.to_data(plain) and "tune" not in an.to_code(plain)


# ── the workbench ────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(server.app)


def _served(client, name="band-tuned SWR by gauge", **req):
    r = client.post("/analyses", json={"geometry": POTA, **req})
    assert r.status_code == 200, r.text
    (e,) = [e for e in r.json()["analyses"] if e["name"] == name]
    return e


def _body(**over) -> dict:
    return {
        "geometry": POTA,
        "solver": "momwire",
        "momwire_model": "bs2",
        "ground": True,
        "design_freq_mhz": 14.1,
        "measurement_freq_mhz": 14.1,
        **over,
    }


def _tune(client, h, **over) -> dict:
    r = client.post("/tune", json=_body(tune=an.to_data(h), **over))
    assert r.status_code == 200, r.text
    return r.json()


def test_the_wire_gauge_tunes_are_served_with_their_spec(client):
    w = _served(client)["workbench"]
    assert w["runs"] is True and w["axes"] == ["step"] and w["states"] is None
    assert w["tune"]["knobs"] == list(KNOBS) and w["tune"]["objective"] == "swr"
    assert w["tune"]["bounds"]["angle_deg"] == [30, 55]
    assert w["tune"]["bands"] == [14.0, 14.35] and w["tune"]["z0"] is None
    assert an.from_data(w["tune"]["spec"]) == BAND
    p = _served(client, "matched patterns by gauge")["workbench"]
    assert p["kind"] == "pattern" and an.from_data(p["tune"]["spec"]) == MATCH
    assert "tune" not in _served(client, "patterns by gauge")["workbench"]


@pytest.mark.parametrize("base", [7.0, 10.0])
@pytest.mark.parametrize("wire", ENDS)
def test_the_endpoint_tunes_the_requests_own_antenna(client, capsys, wire, base):
    """The live mast and this curve's wire, from the design's own length and
    droop: a slider left anywhere on a tuned knob changes nothing."""
    got = _tune(client, BAND, wire_type=wire, base=base, length_factor=1.2, angle_deg=0)
    want = _optimized(capsys, KNOBS, *BAND_ARGS, wire_type=wire, base=base)
    assert got["available"] is True
    for k in KNOBS:
        assert got["tuned"][k] == pytest.approx(want[k], rel=2e-4)
    assert got["set"] == got["tuned"] and got["at_bound"] == []
    # The sweep of the tuned request is the tuned antenna's.
    body = _body(wire_type=wire, base=base, **got["set"])
    r = client.post("/sweep", json={**body, "freqs_mhz": list(FREQS)})
    recs = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    z = [complex(x["z_re"], x["z_im"]) for x in recs if "z_re" in x]
    np.testing.assert_allclose(
        z, _z_by_hand(FREQS, wire_type=wire, base=base, **want), rtol=1e-3
    )


def test_the_sliders_of_the_tuned_knobs_do_not_move_the_tune(client):
    """Exactly, and on the minimax: it is a local search, so its answer keeps
    a trace of its start. The two-knob root lands on the same digits from
    either start and would not show one."""
    slid = _tune(client, BAND, length_factor=0.99, angle_deg=50)
    still = _tune(client, BAND)
    assert (slid["tuned"], slid["n_solves"]) == (still["tuned"], still["n_solves"])


def test_the_endpoint_refuses_a_cell_by_name_with_no_values(client):
    tune = an.Hold("match_z0", adjust=KNOBS, bounds=(an.Knob("angle_deg", 45, 60),))
    got = _tune(client, tune, wire_type=ENDS[1])
    assert set(got) == {"available", "error"} and got["available"] is False
    assert got["error"].startswith("not tuned: no match found")
    assert _tune(client, tune, wire_type=ENDS[0])["available"] is True


def test_the_endpoint_reports_a_bound(client):
    wide = an.Hold("swr", adjust=KNOBS, bands=BAND.bands, mean_weight=0)
    got = _tune(client, wide, wire_type=ENDS[0])
    assert [(b["name"], b["bound"]) for b in got["at_bound"]] == [("angle_deg", "min")]
    assert any("angle_deg ended at its min (0)" in n for n in got["notes"])


def test_the_tunes_own_z0_wins_over_the_requests(client):
    own = an.Hold("match_z0", adjust=KNOBS, z0=60)
    got = _tune(client, own, z0_ohms=50)
    assert complex(got["z_re"], got["z_im"]) == pytest.approx(60, abs=0.01)
    live = _tune(client, MATCH, z0_ohms=55)
    assert complex(live["z_re"], live["z_im"]) == pytest.approx(55, abs=0.01)


@pytest.mark.parametrize(
    ("tune", "words"),
    [
        (None, "tune"),
        ({"type": "Hold", "objective": "nope"}, "tune"),
        (an.to_data(an.Hold("swr", adjust=KNOBS)), "tune swr at one frequency"),
        (an.to_data(an.Hold("resonance", adjust=("wire_type",))), "wire_type"),
    ],
)
def test_a_bad_tune_is_a_422_by_name(client, tune, words):
    r = client.post("/tune", json=_body(tune=tune))
    assert r.status_code == 422 and words in r.json()["detail"]


def test_a_kept_chart_keeps_its_tune_and_not_the_sliders(client):
    e = _served(client)
    tab = _body(base=10.0, length_factor=1.1, angle_deg=5)
    chart = {"origin": "chart", "spec": e["spec"], "tab": tab}
    r = client.post("/keep", json={**chart, "form": "analysis", "name": "k"})
    assert r.status_code == 200, r.text
    assert eval(r.json()["code"], {"an": an}).tune == BAND
    r = client.post("/keep", json={**chart, "form": "study", "name": "k"})
    assert r.status_code == 200, r.text
    code = r.json()["code"]
    assert "tune=an.Hold(" in code and "base=10" in code
    assert "length_factor=1.1" not in code and "angle_deg=5" not in code


# ── the wire-gauge charts ────────────────────────────────────────────────────


def test_the_band_tuned_chart_keeps_the_hand_tuned_numbers_and_follows_the_mast(
    tmp_path,
):
    (a,) = [
        a for a in Builder().build_analyses() if a.name == "band-tuned SWR by gauge"
    ]

    def tuned(base, cross):
        edges = an.Sweep(an.FREQUENCY, values=(14.0, 14.35))
        quick = an.Analysis("q", edges, cross=cross, tune=a.tune)
        out = _run(quick, tmp_path, base=base)
        assert not out["refused"]
        return list(out["tuned"].values())

    at7, at10 = tuned(7.0, a.crosses[0]), tuned(10.0, WIRES2)
    # The worst edge SWRs of the optimize runs this chart's constants were
    # (28 down to 12 AWG).
    assert [round(t.worst_swr, 2) for t in at7] == [1.51, 1.47, 1.45, 1.44, 1.42, 1.41]
    for t, u in zip((at7[0], at7[-1]), at10, strict=True):
        assert not t.at_bound and not u.at_bound
        assert abs(t.params["angle_deg"] - u.params["angle_deg"]) > 3
        assert u.worst_swr < 1.52
