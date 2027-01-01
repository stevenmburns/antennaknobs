"""The four fan/hexbeam/trap designs declare their bands (AK#2108).

What is held here: the antennas themselves did not move, the declaration
follows the knobs, and state that still names a per-band frequency is refused
with what to use instead, at every place a knob value is read.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from antennaknobs import analyses as an
from antennaknobs import frequency_range, hold, keep, param_groups
from antennaknobs.builder import resolve_variant_params
from antennaknobs.cli import cli
from antennaknobs.design_snapshot import HOOKS
from antennaknobs.designs.multiband import (
    fandipole,
    hexbeam_5band,
    trap_fan_dipole,
    twoband_fan_dipole,
)
from antennaknobs.network import Load
from antennaknobs.optimize_study import prepared
from antennaknobs.web import server  # (import order: server first)
from antennaknobs.web import adapter, analyses_offer
from antennaknobs.web.examples import REGISTRY

FAN = "multiband.fandipole"
HEX = "multiband.hexbeam_5band"
TRAP = "multiband.trap_fan_dipole"
TWO = "multiband.twoband_fan_dipole"
CLASSES = {
    FAN: fandipole.Builder,
    HEX: hexbeam_5band.Builder,
    TRAP: trap_fan_dipole.Builder,
    TWO: twoband_fan_dipole.Builder,
}

#: (design, retired leaf, the knob to use instead).
RETIRED = [
    (FAN, "freq", "length_factor"),
    (HEX, "freq", "halfdriver_factor"),
    (TWO, "freq", "length"),
    (TRAP, "full_freq", "full_length_factor"),
    (TRAP, "trap_freq", "freq_shift"),
]

FIVE = [("20 m", 14.3), ("17 m", 18.1575), ("15 m", 21.383)]
FIVE += [("12 m", 24.97), ("10 m", 28.47)]


def _built(design, variant="default", **knobs):
    cls = CLASSES[design]
    return cls({**resolve_variant_params(cls, variant), **knobs})


def _rows(design, variant="default"):
    """The variant's rows as JSON carries them."""
    rows = resolve_variant_params(CLASSES[design], variant)["bands"]
    return [dict(r) for r in rows]


def _with(rows, i, **leaves):
    return [{**r, **leaves} if k == i else r for k, r in enumerate(rows)]


# ── the antennas did not move ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("design", "variant", "wires", "segs", "metres"),
    [
        # Read off the designs while each row still carried its frequency.
        (FAN, "default", 21, 295, 36.746404153),
        (FAN, "five_band", 21, 295, 36.746404153),
        (FAN, "pair_12_10", 9, 91, 11.257506139),
        (FAN, "pair_17_15", 9, 123, 15.25306092),
        (TWO, "default", 9, 105, 11.087),
        (TRAP, "default", 17, 113, 13.678242917),
        (TRAP, "band0_full", 17, 113, 13.678242917),
        (HEX, "default", 50, 308, 76.306215452),
        (HEX, "opt", 50, 304, 76.025574032),
        (HEX, "opt_coupled", 50, 307, 75.717680064),
        (HEX, "opt_physical", 50, 309, 76.922042412),
    ],
)
def test_every_antenna_is_the_size_it_was(design, variant, wires, segs, metres):
    got = _built(design, variant).build_wires()
    assert (len(got), sum(w.n_seg for w in got)) == (wires, segs)
    assert sum(math.dist(w.p0, w.p1) for w in got) == pytest.approx(metres, abs=1e-8)


def test_the_traps_resonate_where_they_did():
    loads = [b for b in _built(TRAP).build_network().branches if isinstance(b, Load)]
    f0 = [1e-6 / (2 * math.pi * math.sqrt(b.l * b.c)) for b in loads]
    want = [24.97, 24.97, 28.47 * 0.95, 28.47 * 0.95]
    assert f0 == pytest.approx(want)


# ── the declaration ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("design", "variant", "knobs", "want"),
    [
        (FAN, "default", {}, FIVE),
        (FAN, "default", {"n_bands": 2}, FIVE[:2]),
        (FAN, "pair_17_15", {}, FIVE[1:3]),
        (FAN, "pair_12_10", {}, FIVE[3:]),
        (FAN, "pair_12_10", {"n_bands": 3}, [*FIVE[3:], FIVE[0]]),
        (HEX, "opt", {"n_bands": 4, "daisy_chain": False}, FIVE[:4]),
        (TWO, "default", {}, FIVE[3:]),
        (TWO, "default", {"n_bands": 1}, FIVE[3:4]),
        (TRAP, "default", {}, FIVE[1:]),
    ],
)
def test_the_declaration_follows_the_knobs(design, variant, knobs, want):
    assert frequency_range.operating_bands(_built(design, variant, **knobs)) == want


def test_the_preview_serves_it_as_the_solve_does():
    req = {"geometry": FAN, "variant": "pair_17_15", "momwire_model": "bs1"}
    ex = REGISTRY[FAN]
    want = [{"label": b, "freq_mhz": f} for b, f in FIVE[1:3]]
    assert ex.momwire_geometry(req)["operating_bands"] == want
    assert ex.momwire_solve(req)["operating_bands"] == want
    single = REGISTRY["dipoles.invvee"].momwire_geometry({"geometry": "dipoles.invvee"})
    assert "operating_bands" not in single


def test_a_band_lock_takes_only_a_declared_band():
    b = _built(FAN, "pair_17_15")
    b.freq = 21.1
    r = frequency_range.builder_range(b)
    assert (r.lo, r.hi) == (21.0, 21.45)
    b.freq = 14.2  # a ham band this pair has no element for
    r = frequency_range.builder_range(b)
    assert (r.lo, r.hi) == pytest.approx((14.2 * 0.8, 14.2 * 1.25))
    b.n_bands = 3
    r = frequency_range.builder_range(b)
    assert (r.lo, r.hi) == (14.0, 14.35)


def test_the_hook_reaches_a_snapshot():
    assert "operating_bands" in HOOKS


def test_ocf_and_trap_dipole_declare_nothing():
    for name in ("dipoles.ocf_dipole", "multiband.trap_dipole"):
        b = REGISTRY[name].builder_cls()
        assert frequency_range.operating_bands(b) == []


# ── no frequency knob per band ──────────────────────────────────────────────


def _groups(schema):
    return [p for p in schema if hasattr(p, "params")]


def test_no_design_has_a_band_frequency_knob():
    seen = 0
    for name, ex in REGISTRY.items():
        for g in _groups(ex.param_schema):
            seen += 1
            assert not [p.name for p in g.params if "freq" in p.name.split("_")[-1]], (
                name
            )
    assert seen >= len(CLASSES)


def test_each_row_is_headed_by_its_band():
    for name in (FAN, HEX, TWO):
        (g,) = _groups(REGISTRY[name].param_schema)
        assert (g.label_template, g.slot) == ("{band}", ("band",))
    (g,) = _groups(REGISTRY[TRAP].param_schema)
    assert g.label_template == "{full_band} / {trap_band}"


# ── old state is refused by name ────────────────────────────────────────────


@pytest.mark.parametrize(("design", "leaf", "instead"), RETIRED)
def test_a_builder_refuses_a_row_with_the_old_leaf(design, leaf, instead):
    rows = _with(_rows(design), 1, **{leaf: 21.2})
    want = rf"bands\.1\.{leaf} is no longer a knob.*bands\.1\.{instead}"
    with pytest.raises(ValueError, match=want):
        _built(design).bands = tuple(rows)
    with pytest.raises(ValueError, match=want):
        _built(design, bands=tuple(rows))


@pytest.mark.parametrize(("design", "leaf", "instead"), RETIRED)
def test_a_request_with_the_old_leaf_is_refused(design, leaf, instead):
    ex = REGISTRY[design]
    want = rf"{leaf} is no longer a knob.*{instead}"
    # Even at the value the element is built for: nothing would read it.
    for req in (
        {"bands": _with(_rows(design), 0, **{leaf: 14.3})},
        {"params": {"bands": _with(_rows(design), 0, **{leaf: 14.3})}},
        {f"bands.0.{leaf}": 14.3},
    ):
        for run in (ex.momwire_geometry, ex.momwire_solve, ex.params_source):
            with pytest.raises(ValueError, match=want):
                run({"geometry": design, **req})


def test_a_request_row_is_checked_whole():
    def build(**req):
        return adapter._build_builder(fandipole.Builder, {"geometry": FAN, **req})

    rows = [{"length_factor": 0.48}, {"length_factor": 0.47}]
    b = build(variant="pair_12_10", bands=rows)
    # The slots' own bands, and the variant's own rows after the last one sent.
    assert [(r["band"], r["length_factor"]) for r in b.bands[:3]] == [
        ("12 m", 0.48),
        ("10 m", 0.47),
        ("20 m", 0.4892),
    ]
    for bad, why in (
        ([{"length_factor": float("nan")}], "takes a number"),
        ([{"length_factor": "0.5"}], "takes a number"),
        ([{"length_factor": 0.5, "droop": 1}], "no knob 'bands.0.droop'"),
        ([{"length_factor": 0.5, "band": "80 m"}], "this design has 20 m"),
        ([{"band": "20 m"}], "has no length_factor"),
        ([{"length_factor": 0.5}] * 6, "at most 5"),
        ("x", "give its rows"),
    ):
        with pytest.raises(ValueError, match=why):
            build(bands=bad)


def test_an_analysis_state_with_the_old_leaf_is_refused():
    rows = tuple(_with(_rows(FAN), 0, freq=3.75))
    a = an.Analysis(
        "old",
        an.Sweep(an.FREQUENCY, 14.0, 14.3),
        cross=an.Cross(states=[an.State("80 m", bands=rows)]),
    )
    (why,) = an.problems(a, fandipole.Builder())
    assert "'80 m' sets bands: bands.0.freq is no longer a knob" in why
    # A saved state that never wrote the band takes the slot's.
    fine = tuple({"length_factor": r["length_factor"]} for r in rows)
    st = an.State("fine", bands=fine)
    assert an.state_refusal(st, a, fandipole.Builder()) is None


def test_a_kept_run_with_the_old_leaf_is_refused():
    def kept(knob, **start):
        return an.Optimize(
            "kept",
            start=an.State("start", FAN, **start),
            knobs=[an.Knob(knob, 0.4, 20.0)],
            bands=[an.Band(14.3)],
        )

    b = fandipole.Builder()
    (why,) = an.problems(kept("bands.0.freq"), b)
    assert "bands.0.freq is no longer a knob" in why
    rows = tuple(_with(_rows(FAN), 0, freq=14.3))
    (why,) = an.problems(kept("bands.0.length_factor", bands=rows), b)
    assert "the start sets bands: bands.0.freq is no longer a knob" in why
    with pytest.raises(ValueError, match="no longer a knob"):
        prepared(kept("bands.0.length_factor", bands=rows), lambda _: fandipole.Builder)
    o = kept("bands.0.length_factor", bands=tuple(_rows(FAN)))
    assert an.problems(o, b) == []
    # The workbench's jump gets each row with its band, written or not.
    bare = tuple({"length_factor": r["length_factor"]} for r in _rows(FAN))
    run = analyses_offer._optimize_run(kept("bands.0.length_factor", bands=bare), b, {})
    assert [r["band"] for r in run["state"]["bands"]] == [band for band, _ in FIVE]


def test_a_hold_and_a_keep_of_the_old_leaf_are_refused():
    h = an.Hold(
        "swr",
        adjust=["bands.0.freq"],
        bands=[an.Band(14.3)],
        bounds=[an.Knob("bands.0.freq", 13.0, 15.0)],
    )
    with pytest.raises(hold.HoldRefused, match="no longer a knob"):
        hold.tune_free_of(h, fandipole.Builder())
    v = {"bands.0.freq": 14.3}
    with pytest.raises(keep.KeepError, match="no longer a knob"):
        keep.optimize_from_run(
            {
                "tab": {"geometry": FAN},
                "free": [{"name": "bands.0.freq", "min": 13.5, "max": 15.0}],
                "bands": [{"freq": 14.3}],
                "result": {"params": v, "params_before": v},
            }
        )


def test_an_optimize_request_naming_the_old_leaf_is_refused():
    c = TestClient(server.app)
    free = [{"name": "bands.0.freq", "min": 13.5, "max": 15.0}]
    for extra in ({}, {"bands": [{"freq": 14.3}]}):
        opt = {"free": free, "objective": "swr", **extra}
        out = c.post("/optimize", json={"geometry": FAN, "optimize": opt}).json()
        assert "bands.0.freq is no longer a knob" in out["error"]


def test_the_command_line_refuses_it():
    for argv in (
        ["optimize", "--params", "bands.0.freq"],
        ["optimize", "--params", "bands.0.freq", "--bands", "14.3"],
        ["sweep", "--param", "bands.0.freq"],
        ["sweep", "--set", "bands.0.freq=14.2"],
        ["fit", "--measured", "none.s1p", "--params", "bands.0.freq"],
    ):
        with pytest.raises(SystemExit, match="no longer a knob"):
            cli([argv[0], "--builder", FAN, *argv[1:]])


def test_a_group_that_says_nothing_is_not_checked():
    class Own(fandipole.Builder):
        default_params = {
            **fandipole.Builder.default_params,
            "bands": ({"freq": 3.75, "length_factor": 0.49},),
            "ui_params": {"bands": {"repeat_count": "n_bands"}},
        }

    b = Own()
    rows = ({"freq": 7.1, "anything": "x"},) * 3
    b.bands = rows
    assert b.bands is rows
    assert param_groups.refusal(Own, "bands.0.freq") is None


# ── the frontend's fixture ──────────────────────────────────────────────────

FIXTURE = (
    Path(server.__file__).parent
    / "frontend/src/__tests__/fixtures/multibandExamples.json"
)


def _fixture() -> str:
    got = {d: server._example_entry(d, REGISTRY[d]) for d in CLASSES}
    text = json.dumps(got, indent=1, default=list, sort_keys=True, ensure_ascii=False)
    return text + "\n"


def test_the_frontend_fixture_is_what_the_server_serves():
    """Regenerate with `python tests/test_declared_bands_2108.py`."""
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == json.loads(_fixture())


if __name__ == "__main__":
    FIXTURE.write_text(_fixture(), encoding="utf-8")
