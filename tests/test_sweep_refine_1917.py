"""AK#1917: adaptive refinement along a knob sweep's x, and the ×¼…×4 density
preset around the converged N.

The refinement is judged on synthetic curves with a known shape: a straight
line (where it must add nothing) and a narrow resonance (where it must add
points, and add them at the resonance). The impedance seams are faked
(``sweep._solve_at`` for the CLI, ``server._solve_z_only`` for the web), so
nothing here solves an antenna and every number is exact.
"""

from __future__ import annotations

import csv
import importlib
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from antennaknobs import sweep_refine as sr
from antennaknobs.cli import cli
from antennaknobs.density import default_nsegs
from antennaknobs.web import server

sw = importlib.import_module("antennaknobs.sweep")

# An invented resonance: a series-resonant feed whose R peaks and X swings
# through a narrow window around x0, on a gentle background.
X0, WIDTH = 1.0, 0.01


def resonant(x: float) -> complex:
    u = (x - X0) / WIDTH
    return complex(50 + 400 / (1 + u * u), 10 - 400 * u / (1 + u * u))


def straight(x: float) -> complex:
    return complex(50 + 20 * x, -30 + 80 * x)


def _solver(fn, calls=None):
    def solve(new):
        if calls is not None:
            calls.append(list(new))
        return [np.array([fn(v)]) for v in new]

    return solve


GRID = list(np.linspace(0.8, 1.2, 11))


# ── the criterion ──────────────────────────────────────────────────────────


def test_a_straight_line_adds_nothing():
    zs = [[straight(x)] for x in GRID]
    assert sr.plan(GRID, zs) == []
    calls = []
    xs, _, added = sr.refine(GRID, zs, _solver(straight, calls))
    assert added == [] and calls == []
    assert list(xs) == GRID


def test_a_straight_line_on_a_log_ladder_adds_nothing():
    xs = list(np.geomspace(1, 100, 9))
    # Straight in the chart's log x.
    zs = [[complex(50 + 3 * np.log(x), 2 * np.log(x))] for x in xs]
    assert sr.plan(xs, zs, log=True) == []


def test_a_flat_curve_with_milliohm_noise_adds_nothing():
    """The chart's auto-fit never spans under 0.02 ohm, so rounding noise on
    a converged trace is not a bend."""
    rng = np.random.default_rng(1917)
    zs = [
        [complex(50 + 1e-4 * rng.standard_normal(), 1e-4 * rng.standard_normal())]
        for _ in GRID
    ]
    assert sr.plan(GRID, zs) == []


def test_a_resonance_gets_points_at_the_resonance():
    zs = [[resonant(x)] for x in GRID]
    first = sr.plan(GRID, zs)
    assert first, "a resonance between grid points must be refined"
    assert len(first) <= sr.ROUND_BUDGET
    assert all(abs(x - X0) <= 0.08 for x in first), first
    xs, zs2, added = sr.refine(GRID, zs, _solver(resonant))
    assert 0 < len(added) <= sr.DEFAULT_BUDGET
    # Every added point is near the feature, and most sit right on it.
    assert all(abs(x - X0) <= 0.08 for x in added), added
    assert sum(abs(x - X0) <= 0.03 for x in added) >= len(added) // 2
    assert list(xs) == sorted(xs) and len(xs) == len(GRID) + len(added)
    assert np.allclose(zs2[:, 0], [resonant(x) for x in xs])

    # The drawn polyline is now closer to the curve than the uniform one.
    def worst(x, z):
        tx = sr._x_unit(np.asarray(x), False)
        return max(
            sr.chord_deviations(tx, y).max() for y in sr._projections(np.asarray(z))
        )

    assert worst(xs, zs2) < worst(GRID, np.array(zs))


def test_refinement_is_deterministic():
    zs = [[resonant(x)] for x in GRID]
    a = sr.refine(GRID, zs, _solver(resonant))
    b = sr.refine(list(reversed(GRID)), list(reversed(zs)), _solver(resonant))
    assert a[2] == b[2]
    assert np.array_equal(a[0], b[0])


def test_the_budget_and_the_point_cap_hold():
    zs = [[resonant(x)] for x in GRID]
    assert len(sr.refine(GRID, zs, _solver(resonant), budget=5)[2]) == 5
    xs, _, added = sr.refine(GRID, zs, _solver(resonant), max_points=15)
    assert len(xs) == 15 and len(added) == 4


def test_a_spent_clock_stops_refinement_before_any_round():
    zs = [[resonant(x)] for x in GRID]
    calls = []
    _, _, added = sr.refine(GRID, zs, _solver(resonant, calls), spent=lambda: True)
    assert added == [] and calls == []


def test_an_integer_knob_refines_at_whole_values():
    xs = list(range(0, 41, 4))

    def step(x):
        return complex(50 + (300 if x >= 21 else 0), 0)

    new = sr.plan(xs, [[step(x)] for x in xs], integer=True)
    assert new and all(float(v).is_integer() for v in new)
    assert all(v not in xs for v in new)
    _, _, added = sr.refine(xs, [[step(x)] for x in xs], _solver(step), integer=True)
    # The step sits between 20 and 21: refinement walks down to it and
    # stops there, an interval one unit wide.
    assert 21.0 in added or 20.0 in added
    assert len(added) == len(set(added))


def test_a_failed_point_is_left_out_of_the_judgement():
    zs = [[straight(x)] for x in GRID]
    zs[4] = [complex(np.nan, np.nan)]
    assert sr.plan(GRID, zs) == []


def test_every_port_is_judged():
    """A two-feed design: port 1 resonates, port 0 is a straight line."""
    zs = [[straight(x), resonant(x)] for x in GRID]
    assert sr.plan(GRID, zs)
    assert sr.plan(GRID, [[straight(x), straight(x)] for x in GRID]) == []


# ── the density preset ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("n", "want"),
    [
        (15, [4, 8, 15, 30, 60]),
        (16, [4, 8, 16, 32, 64]),
        (40, [10, 20, 40, 80, 160]),
        (21, [5, 11, 21, 42, 84]),
        # Halves round up, as the workbench's Math.round does.
        (10, [3, 5, 10, 20, 40]),
        (2, [1, 2, 4, 8]),
        (1, [1, 2, 4]),
    ],
)
def test_the_density_preset_is_the_stated_multiples(n, want):
    assert sr.density_preset(n) == want


def test_the_preset_reads_the_engines_converged_n():
    assert sr.density_preset(default_nsegs("bs2")) == [4, 8, 15, 30, 60]
    assert sr.density_preset(default_nsegs("razor2p")) == [10, 20, 40, 80, 160]


@pytest.mark.parametrize("bad", [0, -3, True, 2.5, None])
def test_the_preset_refuses_a_non_count(bad):
    with pytest.raises(ValueError):
        sr.density_preset(bad)


# ── the command line ───────────────────────────────────────────────────────


def _fake_solve_at(fn):
    def solve(antenna_builder, nm, xs, factory, on_engine=None):
        return [np.array([fn(float(x))]) for x in xs]

    return solve


def _csv_rows(path):
    with open(path, newline="") as f:
        return [r for r in csv.reader(f) if r and not r[0].startswith("#")][1:]


def _cli_sweep(tmp_path, extra, fn):
    out = tmp_path / "s.csv"
    cli(["sweep", "--builder", "dipoles.invvee", "--param", "length_factor",
         "--range", "0.8", "1.2", "--npoints", "11",
         "--fn", str(tmp_path / "s.png"), "--csv", str(out), *extra])  # fmt: skip
    return [float(r[0]) for r in _csv_rows(out)]


def test_cli_adaptive_adds_points_at_the_resonance(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sw, "_solve_at", _fake_solve_at(resonant))
    xs = _cli_sweep(tmp_path, ["--adaptive"], resonant)
    err = capsys.readouterr().err
    assert len(xs) > 11 and xs == sorted(xs)
    extra = [x for x in xs if not any(abs(x - g) < 1e-12 for g in GRID)]
    assert extra and all(abs(x - X0) <= 0.08 for x in extra)
    assert f"adaptive: {len(extra)} points added" in err


def test_cli_adaptive_on_a_straight_line_adds_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sw, "_solve_at", _fake_solve_at(straight))
    assert len(_cli_sweep(tmp_path, ["--adaptive", "10"], straight)) == 11
    assert "adaptive: 0 points added" in capsys.readouterr().err


def test_cli_without_adaptive_is_the_uniform_grid(tmp_path, monkeypatch):
    monkeypatch.setattr(sw, "_solve_at", _fake_solve_at(resonant))
    assert np.allclose(_cli_sweep(tmp_path, [], resonant), GRID)


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        (["--param", "nominal_nsegs", "--adaptive"], "refines a knob sweep"),
        (["--adaptive", "--swr"], "refines the impedance sweep"),
        (
            ["--adaptive", "--engine", "momwire:bs2,momwire:razor2p"],
            "exactly one engine",
        ),
        (["--adaptive", "0"], "BUDGET is a count"),
        (["--density-preset"], "is for a --param nominal_nsegs study"),
    ],
)
def test_cli_refuses_the_options_where_they_do_not_apply(tmp_path, extra, why):
    with pytest.raises(SystemExit, match=why):
        cli(["sweep", "--builder", "dipoles.invvee", "--param", "length_factor",
             "--fn", str(tmp_path / "s.png"), *extra])  # fmt: skip


def _capture_convergence(monkeypatch):
    seen = {}

    def fake(antenna_builder, engines, **kw):
        seen.update(kw, engines=[name for name, _ in engines])

    monkeypatch.setattr(sw, "_sweep_convergence", fake)
    return seen


@pytest.mark.parametrize(
    ("engine", "extra", "want"),
    [
        ("momwire:bs2", [], [4, 8, 15, 30, 60]),
        ("momwire:razor2p", [], [10, 20, 40, 80, 160]),
        ("momwire:bs2", ["12"], [3, 6, 12, 24, 48]),
    ],
)
def test_cli_density_preset_is_the_studys_ladder(
    tmp_path, monkeypatch, capsys, engine, extra, want
):
    seen = _capture_convergence(monkeypatch)
    cli(["sweep", "--builder", "dipoles.invvee", "--param", "nominal_nsegs",
         "--engine", engine, "--density-preset", *extra,
         "--fn", str(tmp_path / "s.png")])  # fmt: skip
    # The preset is the study's whole ladder: no range, points or markers.
    assert seen["ladder"] == want
    assert seen["rng"] is None and seen["npoints"] is None and seen["markers"] == []
    assert "density preset:" in capsys.readouterr().err


def test_cli_density_preset_refuses_engines_converging_apart(tmp_path, monkeypatch):
    _capture_convergence(monkeypatch)
    with pytest.raises(SystemExit, match="different N"):
        cli(["sweep", "--builder", "dipoles.invvee", "--param", "nominal_nsegs",
             "--engine", "momwire:bs2,momwire:razor2p", "--density-preset",
             "--fn", str(tmp_path / "s.png")])  # fmt: skip


def test_cli_density_preset_refuses_a_range(tmp_path, monkeypatch):
    _capture_convergence(monkeypatch)
    with pytest.raises(SystemExit, match="replaces"):
        cli(["sweep", "--builder", "dipoles.invvee", "--param", "nominal_nsegs",
             "--density-preset", "--range", "8", "40",
             "--fn", str(tmp_path / "s.png")])  # fmt: skip


# ── the web ────────────────────────────────────────────────────────────────

DIPOLE = {
    "geometry": "dipoles.invvee",
    "variant": "dipole",
    "measurement_freq_mhz": 28.47,
    "design_freq_mhz": 28.47,
    "momwire_model": "bs2",
    "n_per_wire": 9,
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(server.app)


def _records(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _fake_server(monkeypatch, fn):
    def fake(req, cancel=None):
        return fn(req["length_factor"]), None, None

    monkeypatch.setattr(server, "_solve_z_only", fake)


def _post(client, **extra):
    return client.post(
        "/param_sweep",
        json={**DIPOLE, "param": "length_factor", "values": GRID, **extra},
    )


def test_web_refine_adds_points_at_the_resonance(client, monkeypatch):
    _fake_server(monkeypatch, resonant)
    *points, done = _records(_post(client, refine=True).text)
    assert done["done"] is True
    given = [p for p in points if not p.get("refined")]
    refined = [p for p in points if p.get("refined")]
    assert [p["value"] for p in given] == GRID
    assert 0 < len(refined) <= sr.DEFAULT_BUDGET
    assert all(abs(p["value"] - X0) <= 0.08 for p in refined)
    # The same points the pure refinement picks: one criterion, CLI and web.
    _, _, added = sr.refine(GRID, [[resonant(x)] for x in GRID], _solver(resonant))
    assert [p["value"] for p in refined] == added


def test_web_refine_on_a_straight_line_adds_nothing(client, monkeypatch):
    _fake_server(monkeypatch, straight)
    *points, _ = _records(_post(client, refine=True).text)
    assert len(points) == len(GRID) and not any(p.get("refined") for p in points)


def test_web_without_refine_is_unchanged(client, monkeypatch):
    _fake_server(monkeypatch, resonant)
    for extra in ({}, {"refine": False}, {"refine": None}):
        *points, done = _records(_post(client, **extra).text)
        assert [p["value"] for p in points] == GRID
        assert all("refined" not in p for p in points)
        assert done == {"done": True, "solver": "momwire"}


def test_web_refine_budget(client, monkeypatch):
    _fake_server(monkeypatch, resonant)
    *points, _ = _records(_post(client, refine={"budget": 3}).text)
    assert sum(1 for p in points if p.get("refined")) == 3


def test_web_refine_stops_at_the_hosted_clock(client, monkeypatch):
    _fake_server(monkeypatch, resonant)
    monkeypatch.setattr(server, "_HOSTED", True)
    monkeypatch.setattr(server, "_MAX_SWEEP_SECONDS", 0)
    *points, done = _records(_post(client, refine=True).text)
    assert not any(p.get("refined") for p in points)
    assert done["stopped"] == "time"


@pytest.mark.parametrize(
    "extra",
    [
        {"refine": True, "param": "n_per_wire", "values": [8, 12, 17]},
        {"refine": {"budget": 0}},
        {"refine": {"budget": True}},
        {"refine": {"nope": 1}},
        {"refine": "yes"},
        {"refine": {"log": 1}},
        {"refine": True, "hold": {"knobs": ["length_factor"]}},
    ],
)
def test_web_refine_refusals_are_422_before_any_solve(client, monkeypatch, extra):
    def boom(*a, **k):
        raise AssertionError("solved")

    monkeypatch.setattr(server, "_solve_z_only", boom)
    assert _post(client, **extra).status_code == 422
