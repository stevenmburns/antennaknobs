"""The tab list's solve-cost bands (AK#1265): the baked file and the served
band must not drift apart.

`src/antennaknobs/web/cost_bands.json` is baked by `scripts/bake_cost_bands.py`
from one ladder run on a reference machine; `/examples` serves it per design as
``backend_cost``. These hold the two equal, hold every band equal to the rule
applied to its own measured time, and hold the file's names to the current
catalog and roster so a renamed design or tab fails here instead of silently
losing its band.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import antennaknobs.web.examples  # noqa: F401 — import for registration order
from antennaknobs.web import adapter, cost_bands

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "src" / "antennaknobs" / "web" / "cost_bands.json"


def _bake_module():
    spec = importlib.util.spec_from_file_location(
        "bake_cost_bands", ROOT / "scripts" / "bake_cost_bands.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def baked() -> dict:
    return json.loads(FILE.read_text())


@pytest.fixture(scope="module")
def served() -> dict[str, dict]:
    from antennaknobs.web import server

    examples = TestClient(server.app).get("/examples").json()["examples"]
    return {e["name"]: e for e in examples}


def test_the_served_band_is_the_files(baked, served):
    designs = baked["designs"]
    matched = 0
    for name, entry in served.items():
        cost = entry["backend_cost"]
        cells = designs.get(name)
        if not cells:
            # Not measured: no band, never a guess.
            assert cost is None, name
            continue
        matched += 1
        assert set(cost["bands"]) == set(cells), name
        for engine, cell in cells.items():
            got = cost["bands"][engine]
            assert got["band"] == cell["band"], (name, engine)
            peak = cell["peak_mb"]
            if peak is not None and peak >= cost_bands.PEAK_SAID_FROM_MB:
                assert got["peak_gb"] == round(peak / 1000, 1), (name, engine)
            else:
                assert got["peak_gb"] is None, (name, engine)
        meta = baked["_meta"]
        assert cost["reference"] == {
            "box": meta["box"],
            "cpus": meta["cpus"],
            "measured": meta["measured"],
        }
    # Every design in the file is served (the next test holds the names), so
    # this is not a vacuous pass over an empty intersection.
    assert matched == len(designs) > 50


def test_every_band_is_the_rule_applied_to_its_own_time(baked):
    th = baked["_meta"]["thresholds_s"]
    bake = _bake_module()
    assert (th["instant_below"], th["slow_from"]) == (
        bake.INSTANT_BELOW_S,
        bake.SLOW_FROM_S,
    )
    for name, cells in baked["designs"].items():
        for engine, cell in cells.items():
            if cell["warm_s"] is None:
                # The ladder's timeout: two solves did not finish in time.
                assert cell["band"] == "slow", (name, engine)
                assert cell["note"].startswith("timeout"), (name, engine)
            else:
                assert cell["band"] == bake.band_of(cell["warm_s"]), (name, engine)


def test_the_file_names_only_catalog_designs_and_roster_tabs(baked):
    from antennaknobs.cli import list_builtin_designs

    tabs = {b.name for b in adapter._BACKENDS}
    catalog = set(list_builtin_designs())
    for name, cells in baked["designs"].items():
        assert name in catalog, name
        assert set(cells) <= tabs, (name, set(cells) - tabs)


def test_the_header_names_the_box_and_the_date(baked):
    meta = baked["_meta"]
    assert meta["box"]
    assert meta["cpus"] > 0
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta["measured"])
    assert meta["antennaknobs_sha"] and meta["momwire_sha"]


def test_the_motivating_slow_case_reads_slow(baked):
    """verticals.elt_whip is the design #1265 is about: slow on the B-spline
    tab, where the median design is instant."""
    assert baked["designs"]["verticals.elt_whip"]["bs2"]["band"] == "slow"
    bs2 = [c["bs2"]["band"] for c in baked["designs"].values() if "bs2" in c]
    assert bs2.count("instant") > len(bs2) / 2


def test_the_file_ships_in_the_wheel():
    """`package_data` lists it, or a wheel install has no bands and the
    server fails reading it."""
    assert '"cost_bands.json"' in (ROOT / "setup.py").read_text()


def test_bake_keeps_measurements_and_drops_everything_else():
    bake = _bake_module()
    rows = [
        {
            "design": "d",
            "engine": "bs2",
            "rung": "default",
            "error": None,
            "warm_s": 0.0123456,
            "peak_rss_mb": 101.4,
        },
        {
            "design": "d",
            "engine": "sin",
            "rung": "default",
            "error": None,
            "warm_s": 2.5,
            "peak_rss_mb": 1500.0,
        },
        {
            "design": "d",
            "engine": "razor2p",
            "rung": "default",
            "error": "timeout > 600.0s",
        },
        # A refusal is coverage's question, not the bake's.
        {
            "design": "d",
            "engine": "pulse",
            "rung": "default",
            "error": "NotImplementedError: no junction ports",
        },
        # Not a tab: bs1 is the bs2 tab's degree knob.
        {
            "design": "d",
            "engine": "bs1",
            "rung": "default",
            "error": None,
            "warm_s": 0.01,
            "peak_rss_mb": 100.0,
        },
        # The refined rung is #1235's scaling study, not a band.
        {
            "design": "d",
            "engine": "pynec",
            "rung": "refined",
            "error": None,
            "warm_s": 50.0,
            "peak_rss_mb": 100.0,
        },
    ]
    out = bake.bake(
        rows,
        {"box": "b", "cpus": 8, "started": "2026-12-19 08:00:00"},
        {"bs2", "sinusoidal", "razor2p", "pulse", "pynec"},
    )
    assert out["designs"] == {
        "d": {
            "bs2": {"band": "instant", "warm_s": 0.0123, "peak_mb": 101},
            "razor2p": {
                "band": "slow",
                "warm_s": None,
                "peak_mb": None,
                "note": "timeout > 600.0s",
            },
            "sinusoidal": {"band": "seconds", "warm_s": 2.5, "peak_mb": 1500},
        }
    }
    assert out["_meta"]["measured"] == "2026-12-19"
    assert [bake.band_of(t) for t in (0.999, 1.0, 9.99, 10.0)] == [
        "instant",
        "seconds",
        "seconds",
        "slow",
    ]


def test_an_unmeasured_design_has_no_band():
    assert cost_bands.design_backend_cost("user.never_measured") is None
