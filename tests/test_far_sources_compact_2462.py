"""AK#2462: the response's `far_sources` carry one current moment per source,
and the server rebuilds positions and directions from the wires. The rebuilt
sources must be the engine's own, so the full-body `/cuts` fallback draws what
the whole lists drew."""

from __future__ import annotations

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from momwire import _element_currents

from antennaknobs.web import far_sources, server

# The two large designs solve for over the per-PR time budget (issue #393), so
# they run on main.
DESIGNS = [
    "dipoles.invvee",
    "beams.yagi",
    pytest.param("wire.rhombic", marks=pytest.mark.antenna_computation_check),
    pytest.param("arrays.bowtie4x4", marks=pytest.mark.antenna_computation_check),
]


def _solve(req, monkeypatch):
    """`server.solve`'s response and the engine's sources as they were packed."""
    seen = []
    real = far_sources.pack

    def spy(wires, sources):
        seen.append(sources)
        return real(wires, sources)

    monkeypatch.setattr(far_sources, "pack", spy)
    server._SOLVE_CACHE.clear()
    out = server.solve(req)
    assert len(seen) == 1
    # What the client holds and re-sends.
    return json.loads(json.dumps(out)), seen[0]


def _whole(out, sources):
    """The response as it was before AK#2462: the engine's sources whole."""
    mid, dr, i_mid = sources
    return {
        **out,
        "far_sources": {
            "mid": mid.tolist(),
            "dr": dr.tolist(),
            "i_re": i_mid.real.tolist(),
            "i_im": i_mid.imag.tolist(),
        },
    }


def _field(out):
    """|M_perp|² on a coarse sphere grid plus the two chart circles."""
    th = np.radians(np.arange(1.0, 180.0, 7.0))
    ph = np.radians(np.arange(0.0, 360.0, 11.0))
    rhat = np.stack(
        [
            np.outer(np.sin(th), np.cos(ph)),
            np.outer(np.sin(th), np.sin(ph)),
            np.outer(np.cos(th), np.ones_like(ph)),
        ],
        axis=-1,
    ).reshape(-1, 3)
    mid, dr, i_mid = server._moment_segments(out)
    return server._mag2_at_directions(out, rhat, mid=mid, dr=dr, i_mid=i_mid)


def _assert_the_same_sources(out, sources):
    mid, dr, i_mid = sources
    got_mid, got_dr, got_i = server._moment_segments(out)
    np.testing.assert_array_equal(got_mid, mid)
    moment = i_mid[:, None] * dr
    np.testing.assert_allclose(
        got_i[:, None] * got_dr,
        moment,
        rtol=0,
        atol=1e-15 * np.abs(moment).max(),
    )
    whole = _whole(out, sources)
    want = _field(whole)
    np.testing.assert_allclose(_field(out), want, rtol=0, atol=1e-12 * want.max())
    assert server._pattern_cuts(out, 15.0, 0.0) == server._pattern_cuts(
        whole, 15.0, 0.0
    )


@pytest.mark.parametrize("model", ["bs2", "sinusoidal"])
@pytest.mark.parametrize("design", DESIGNS)
def test_the_rebuilt_sources_are_the_engines(design, model, monkeypatch):
    out, sources = _solve({"geometry": design, "momwire_model": model}, monkeypatch)
    n_seg = sum(len(w["knot_positions"]) - 1 for w in out["wires"])
    assert set(out["far_sources"]) == {"moment"}
    assert sources[0].shape[0] == 4 * n_seg
    _assert_the_same_sources(out, sources)


def test_a_segment_feed_break_halves_is_named(monkeypatch):
    """`feed_break` breaks the basis at a fed segment's centre and momwire
    integrates that segment as two halves (momwire#1664)."""
    req = {
        "geometry": "dipoles.invvee",
        "momwire_model": "bs2",
        "model_options": {"feed_break": True},
    }
    out, sources = _solve(req, monkeypatch)
    n_seg = sum(len(w["knot_positions"]) - 1 for w in out["wires"])
    halved = out["far_sources"]["halved"]
    assert sources[0].shape[0] == 4 * (n_seg + len(halved))
    assert halved
    _assert_the_same_sources(out, sources)


def test_the_rule_is_momwires():
    assert far_sources.GAUSS_T == _element_currents.FAR_GAUSS_T


def test_sources_off_the_rule_go_whole(monkeypatch):
    """Positions or moments the wires cannot give back are shipped as they
    are, never approximated."""
    out, (mid, dr, i_mid) = _solve({"geometry": "dipoles.invvee"}, monkeypatch)
    moved = mid.copy()
    moved[5, 2] += 1e-6
    turned = dr.copy()
    turned[5] = np.roll(turned[5], 1)
    for sources in (
        (moved, dr, i_mid),
        (mid, turned, i_mid),
        (mid[:-1], dr[:-1], i_mid[:-1]),
    ):
        packed = far_sources.pack(out["wires"], sources)
        assert set(packed) == {"mid", "dr", "i_re", "i_im"}
        for got, want in zip(
            far_sources.unpack(packed, out["wires"]), sources, strict=True
        ):
            np.testing.assert_array_equal(got, want)


def test_cuts_reads_both_forms_and_refuses_a_broken_one(monkeypatch):
    out, sources = _solve({"geometry": "dipoles.invvee"}, monkeypatch)
    client = TestClient(server.app)
    new = client.post("/cuts", json={"solve": out})
    old = client.post("/cuts", json={"solve": _whole(out, sources)})
    assert new.status_code == old.status_code == 200
    assert new.json() == old.json()
    moment = out["far_sources"]["moment"]
    for broken in (
        {"moment": moment[: len(moment) // 2]},
        {"moment": "not base64!"},
        {"moment": moment, "halved": [10**9]},
        {"moment": moment, "halved": [-1]},
        {"moment": moment, "halved": [0]},
    ):
        r = client.post("/cuts", json={"solve": {**out, "far_sources": broken}})
        assert r.status_code == 400, (broken.keys(), r.status_code)
