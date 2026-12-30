"""The pattern reads momwire's own far-field sources (AK#2460, momwire#1664).

momwire#1664 integrates the solved current along each segment for its far
field on the families whose current curves inside one (bs2, sinusoidal), and
hands the sources out as `far_elements`. Until AK read them, the app's
pattern and momwire's printout of one deck disagreed: on a nine-segment arc,
3.8 dB at the peak on bs2. These tests hold the two equal through the paths
the hosted app takes, `MomwireEngine.gain_evaluator` and the server's cuts
(`server.solve`, and the full-body `/cuts` fallback), and hold the families
that keep the trapezoid, and a momwire without the method, to the trapezoid
bit for bit.

They need a momwire whose solvers carry `far_elements`. The recorded pointer
(momwire 0.109.0) has none, so on CI they skip, for that one reason
(`tests/test_far_elements_skips_2460.py`); in dev mode they run.

The decks are invented: a coarse arc, where the trapezoid misses the most,
and a three-element array over Sommerfeld ground.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import momwire
import numpy as np
import pytest

from antennaknobs import AntennaBuilder, WireSpec
from antennaknobs.engines import MomwireEngine
from antennaknobs.engines import momwire as engine_mod
from antennaknobs.nec_import import parse_nec

HAVE_FAR_ELEMENTS = callable(getattr(momwire.BSplineSolver, "far_elements", None))
SKIP_REASON = (
    "this momwire has no far_elements (momwire#1664): the pattern keeps the "
    "trapezoid, and the printout it is compared with is the trapezoid's too"
)
needs_far = pytest.mark.skipif(not HAVE_FAR_ELEMENTS, reason=SKIP_REASON)

BIN = Path(sys.executable).parent

# A 270-degree arc of eight chords, about 0.12 wavelength each: coarse enough
# that the trapezoid's dipole moment is visibly short of the integral.
ARC = """CM invented coarse arc
CE
GA 1 8 11.0 -40 230 0.002
GE 0
FR 0 1 0 0 13.5 0
EX 0 1 4 0 1.0 0
RP 0 3 4 1000 30 0 30 30
EN
"""

# Three parallel elements over Sommerfeld ground: the image, the Fresnel
# coefficients and more than one wire.
ARRAY = """CM invented three-element array over real ground
CE
GW 1 9 -0.2 -5.2 8.0 -0.2 5.2 8.0 0.003
GW 2 9 1.9 -5.0 8.0 1.9 5.0 8.0 0.003
GW 3 9 4.1 -4.8 8.0 4.1 4.8 8.0 0.003
GE 1
GN 2 0 0 0 12.0 0.004
FR 0 1 0 0 14.1 0
EX 0 2 5 0 1.0 0
RP 0 3 4 1000 20 0 30 30
EN
"""

PRINTED = 0.01  # dB: the printout's last digit


def _builder(text):
    deck = parse_nec(text, name="t", network=True)
    freq = float(re.search(r"^FR(?:\s+\S+){4}\s+(\S+)", text, re.M).group(1))

    class B(AntennaBuilder):
        default_params = {"freq": freq}

        def build_wires(self):
            return deck.wire_tuples()

        def build_network(self):
            return deck.network()

        def build_wire_material(self):
            return WireSpec(radius=deck.dominant_radius())

    return B(), deck


def _printout_rows(text, launcher, tmp_path):
    """(theta, phi, total dB) per RP row of the drop-in's printout."""
    deck = tmp_path / "in.nec"
    out = tmp_path / "out.txt"
    deck.write_text(text)
    subprocess.run([str(BIN / launcher), str(deck), str(out)], check=True)
    rows = []
    for line in out.read_text().split("RADIATION PATTERNS")[-1].splitlines():
        f = line.split()
        try:
            rows.append((float(f[0]), float(f[1]), float(f[4])))
        except (IndexError, ValueError):
            continue
    assert rows, "the printout carries no pattern rows"
    return rows


def _engine(text, solver):
    builder, deck = _builder(text)
    return MomwireEngine(builder, solver=solver, ground=_engine_ground(deck))


def _engine_ground(deck):
    """The deck's GN card as the engine's ``ground`` (None: free space)."""
    return deck.ground_spec


@needs_far
@pytest.mark.parametrize(
    ("solver", "launcher"),
    [
        (momwire.BSplineSolver, "momwire-nec42-bs2"),
        (momwire.SinusoidalSolver, "momwire-nec42-sinusoidal"),
    ],
    ids=["bs2", "sinusoidal"],
)
def test_the_engine_pattern_is_the_printouts(solver, launcher, tmp_path):
    rows = _printout_rows(ARC, launcher, tmp_path)
    gain = _engine(ARC, solver).gain_evaluator()
    app = np.array([gain([th], [ph])[0, 0] for th, ph, _ in rows])
    printed = np.array([r[2] for r in rows])
    np.testing.assert_allclose(app, printed, atol=PRINTED)


@needs_far
def test_the_trapezoid_was_visibly_short_on_that_arc(monkeypatch, tmp_path):
    """The control: the same comparison without the sources fails, by dB."""
    monkeypatch.setattr(engine_mod, "_offers_far_elements", lambda sim: False)
    rows = _printout_rows(ARC, "momwire-nec42-bs2", tmp_path)
    gain = _engine(ARC, momwire.BSplineSolver).gain_evaluator()
    app = np.array([gain([th], [ph])[0, 0] for th, ph, _ in rows])
    assert np.max(np.abs(app - np.array([r[2] for r in rows]))) > 1.0


@pytest.fixture
def user_decks(tmp_path, monkeypatch):
    import antennaknobs.web.examples as examples
    import antennaknobs.web.user_designs as web_user_designs

    monkeypatch.setenv("ANTENNAKNOBS_USER_DIR", str(tmp_path))
    monkeypatch.delenv("ANTENNAKNOBS_TRUST_USER_DESIGNS", raising=False)
    (tmp_path / "arc2460.nec").write_text(ARC)
    (tmp_path / "array2460.nec").write_text(ARRAY)
    web_user_designs.refresh()
    yield {"arc": "user.arc2460", "array": "user.array2460"}
    for key in [k for k in examples.REGISTRY if k.startswith("user.")]:
        del examples.REGISTRY[key]


def _cut_at(out, theta, phi):
    from antennaknobs.web import server

    return server._pattern_cuts(out, 90.0 - theta, 0.0, az_angles_deg=[phi])["azimuth"][
        0
    ]


@needs_far
@pytest.mark.parametrize(
    ("model", "launcher"),
    [("bs2", "momwire-nec42-bs2"), ("sinusoidal", "momwire-nec42-sinusoidal")],
)
@pytest.mark.parametrize("deck", ["arc", "array"])
def test_the_servers_cuts_are_the_printouts(
    user_decks, deck, model, launcher, tmp_path
):
    """The hosted app's chart: `server.solve` on the deck as a user design,
    its cuts at the printout's directions, and the full-body `/cuts`
    fallback, which re-sends the response and must answer the same."""
    from antennaknobs.web import server

    text = ARC if deck == "arc" else ARRAY
    req = {"geometry": user_decks[deck], "momwire_model": model}
    if deck == "array":
        # The app's ground is the request's, not the deck's GN card.
        req.update(ground=True, soil={"eps_r": 12.0, "sigma": 0.004})
    out = server.solve(req)
    n_seg = sum(len(w["knot_positions"]) - 1 for w in out["wires"])
    mid, _dr, _i = server._moment_segments(out)
    assert len(mid) >= 4 * n_seg
    body = json.loads(json.dumps(out))
    rows = _printout_rows(text, launcher, tmp_path)
    for th, ph, printed in rows:
        app = _cut_at(out, th, ph)
        assert _cut_at(body, th, ph) == app
        if printed > -100.0:
            # The server's k is SI where an imported deck's solve uses NEC's
            # c (AK#1607), which moves a deep null's last digit: half a
            # printed digit more than the engine's own comparison.
            assert abs(app - printed) <= PRINTED + 0.005, (th, ph, app, printed)


@needs_far
@pytest.mark.parametrize(
    ("solver", "kwargs"),
    [
        (momwire.RazorSolver, {"nec5_quadrature": True}),
        (momwire.BSplineSolver, {"degree": 1}),
        (momwire.HarringtonSolver, None),
    ],
    ids=["razor2p", "bs1", "pulse"],
)
def test_a_trapezoid_family_keeps_the_trapezoid_bit_for_bit(solver, kwargs):
    """razor2p, bs1 and pulse answer one source per segment, which is the
    trapezoid: the engine reads its own walk, the same arrays as before."""
    builder, _deck = _builder(ARC)
    eng = MomwireEngine(builder, solver=solver, solver_kwargs=kwargs)
    eng.impedance()
    sim, coeffs, _z = eng._solved_excited(eng._wavelength_for(builder.freq))
    got = eng._far_sources(sim, coeffs)
    want = eng._segment_dipoles(sim, coeffs)
    for a, b in zip(got, want, strict=True):
        assert a.dtype == b.dtype
        np.testing.assert_array_equal(a, b)
    assert eng.far_sources() is None


@needs_far
@pytest.mark.parametrize("text", [ARC, ARRAY], ids=["arc", "array"])
def test_the_sources_lie_on_ak_s_segments_in_ak_s_order(text):
    """`far_elements` walks the solver's caller wires; the pattern's buried
    split and image act per source, so each must sit on the segment AK's own
    walk puts there. Each run of sources shares its segment's midpoint, in
    `_segment_dipoles`' order, and the split moment multiplies back."""
    builder, deck = _builder(text)
    eng = MomwireEngine(builder, ground=_engine_ground(deck))
    eng.impedance()
    sim, coeffs, _z = eng._solved_excited(eng._wavelength_for(builder.freq))
    mid, moment, seg_mid = sim.far_elements(np.asarray(coeffs), segment_mids=True)
    seg_ak, _dr, _i = eng._segment_dipoles(sim, coeffs)
    first = np.r_[True, np.any(seg_mid[1:] != seg_mid[:-1], axis=1)]
    np.testing.assert_allclose(seg_mid[first], seg_ak, rtol=0, atol=1e-12)
    f_mid, f_dr, f_i = eng._far_sources(sim, coeffs)
    np.testing.assert_array_equal(f_mid, mid)
    np.testing.assert_allclose(
        f_i[:, None] * f_dr, moment, rtol=0, atol=1e-15 * np.abs(moment).max()
    )
    np.testing.assert_allclose(np.linalg.norm(f_dr, axis=1)[np.abs(f_i) > 0], 1.0)


def test_a_momwire_without_far_elements_reads_the_trapezoid(monkeypatch):
    """The fallback, on any momwire: no `far_elements`, the old walk, the very
    arrays `_segment_dipoles` returns, and nothing shipped beside the wires."""
    monkeypatch.setattr(engine_mod, "_offers_far_elements", lambda sim: False)
    builder, _deck = _builder(ARC)
    eng = MomwireEngine(builder)
    eng.impedance()
    sim, coeffs, _z = eng._solved_excited(eng._wavelength_for(builder.freq))
    got = eng._far_sources(sim, coeffs)
    want = eng._segment_dipoles(sim, coeffs)
    for a, b in zip(got, want, strict=True):
        np.testing.assert_array_equal(a, b)
    assert eng.far_sources() is None


def test_a_zero_moment_splits_as_zeros():
    dr, i_mid = engine_mod._split_moments(np.zeros((2, 3), dtype=complex))
    assert not dr.any()
    assert not i_mid.any()
