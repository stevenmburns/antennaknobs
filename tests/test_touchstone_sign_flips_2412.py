"""Touchstone 2-ports whose S12/S21 flip sign together between rows (AK#2412).

Every file here is invented: a near-ideal 1:1 transformer (|S21| = 0.995,
small reflections, a smooth -2 deg/MHz transmission phase) written with and
without a port-2 polarity flip on alternate rows, plus the shapes the flip
detector must leave alone (a slow and a fast genuine phase rotation, a real
transmission null, a one-sided sign change). No vendor file is used.
"""

import logging

import numpy as np
import pytest

from antennaknobs.touchstone import Touchstone, parse_touchstone

F_MHZ = np.arange(13.0, 14.0001, 0.25)
S11 = 0.004 + 0.009j
S22 = 0.004 + 0.009j
LOAD = 100.0 + 50.0j


def _s21_smooth(f_mhz, mag=0.995, deg_per_mhz=-2.0, deg0=-26.0):
    return mag * np.exp(1j * np.deg2rad(deg0 + deg_per_mhz * (f_mhz - 13.0)))


def _s2p(freqs, s11, s21, s12, s22, header="# MHz S RI R 50"):
    lines = [header]
    for f, a, b, c, d in zip(freqs, s11, s21, s12, s22, strict=True):
        lines.append(
            f"{f:.4f} {a.real:.9f} {a.imag:.9f} {b.real:.9f} {b.imag:.9f} "
            f"{c.real:.9f} {c.imag:.9f} {d.real:.9f} {d.imag:.9f}"
        )
    return "\n".join(lines) + "\n"


def _file(signs=None, s21=None, s12=None, freqs=F_MHZ):
    n = len(freqs)
    t = _s21_smooth(freqs) if s21 is None else s21
    sg = np.ones(n) if signs is None else np.asarray(signs, float)
    t12 = t if s12 is None else s12
    return _s2p(freqs, [S11] * n, t * sg, t12 * sg, [S22] * n)


def _alt(n=len(F_MHZ)):
    return np.array([(-1.0) ** k for k in range(n)])


def _zin(s, zl=LOAD, z0=50.0):
    gl = (zl - z0) / (zl + z0)
    g = s[0, 0] + s[0, 1] * s[1, 0] * gl / (1.0 - s[1, 1] * gl)
    return z0 * (1 + g) / (1 - g)


def _old_interp(ts: Touchstone, f_hz):
    """The pre-#2412 interpolation, verbatim: raw real/imag per entry."""
    n = ts.nports
    m = np.empty((n, n), dtype=np.complex128)
    for i in range(n):
        for j in range(n):
            col = ts.params[:, i, j]
            m[i, j] = np.interp(f_hz, ts.freqs, col.real) + 1j * np.interp(
                f_hz, ts.freqs, col.imag
            )
    return m


def _tx(m):
    """P12·P21: what a load on port 2 sees of the transmission pair."""
    return m[0, 1] * m[1, 0]


def _midpoints(freqs=F_MHZ):
    return (freqs[:-1] + freqs[1:]) / 2.0 * 1e6


def test_the_issue_reproduction_transmits_between_flipped_rows():
    flipped = parse_touchstone(_file(_alt()), nports=2, name="flip.s2p")
    smooth = parse_touchstone(_file(), nports=2, name="smooth.s2p")
    assert flipped.transmission_sign_flips == len(F_MHZ) - 1
    assert smooth.transmission_sign_flips == 0
    for f in _midpoints():
        s = flipped.s_at(f)
        # before the fix |S21| here was ~0.02 (the line through zero)
        assert abs(abs(s[1, 0]) - 0.995) < 1e-3
        assert abs(abs(s[0, 1]) - 0.995) < 1e-3
        # what a load on port 2 sees is the smooth file's answer
        assert abs(_zin(s) - _zin(smooth.s_at(f))) < 1e-9
    # the reported rows: 13.125 MHz lay at 50.4 + j0.9 ohm before the fix
    z_row0 = _zin(flipped.s_at(13.0e6))
    z_mid = _zin(flipped.s_at(13.125e6))
    z_row1 = _zin(flipped.s_at(13.25e6))
    assert abs(z_row0 - (104.0 - 46.4j)) < 0.2
    assert abs(z_row1 - (102.3 - 47.4j)) < 0.2
    assert min(z_row0.real, z_row1.real) <= z_mid.real <= max(z_row0.real, z_row1.real)
    assert min(z_row0.imag, z_row1.imag) <= z_mid.imag <= max(z_row0.imag, z_row1.imag)


def test_listed_rows_return_exactly_what_the_file_says():
    ts = parse_touchstone(_file(_alt()), nports=2, name="flip.s2p")
    for k, f in enumerate(ts.freqs):
        assert np.array_equal(ts.s_at(float(f)), ts.params[k])  # S21 sign included


def test_s12_s21_product_is_preserved_and_continuous():
    flipped = parse_touchstone(_file(_alt()), nports=2)
    smooth = parse_touchstone(_file(), nports=2)
    for k, f in enumerate(flipped.freqs):
        a, b = flipped.s_at(float(f)), smooth.s_at(float(f))
        assert _tx(a) == _tx(b)  # bit-identical at rows
        assert a[0, 0] == b[0, 0] and a[1, 1] == b[1, 1]
    fine = np.linspace(flipped.freqs[0], flipped.freqs[-1], 201)
    prod = np.array([_tx(flipped.s_at(f)) for f in fine])
    ref = np.array([_tx(smooth.s_at(f)) for f in fine])
    assert np.max(np.abs(prod - ref)) < 1e-12


def test_a_file_without_flips_is_bit_identical_to_before(caplog):
    text = _file()
    with caplog.at_level(logging.WARNING):
        ts = parse_touchstone(text, nports=2, name="smooth.s2p")
    assert ts.transmission_sign_flips == 0 and "AK#2412" not in caplog.text
    for f in np.linspace(ts.freqs[0], ts.freqs[-1], 57):
        assert np.array_equal(ts._interp(f), _old_interp(ts, f))


def test_unflipped_intervals_of_a_flipped_file_are_bit_identical_to_before():
    # flips only between rows 1-2 and 3-4; intervals 0-1 and 2-3 hold sign
    signs = [1, 1, -1, -1, 1]
    ts = parse_touchstone(_file(signs), nports=2)
    assert ts.transmission_sign_flips == 2
    for lo in (0, 2):
        for f in np.linspace(ts.freqs[lo], ts.freqs[lo + 1], 9):
            assert np.array_equal(ts._interp(f), _old_interp(ts, f))


@pytest.mark.parametrize("deg_per_row", [10.0, 30.0, -40.0, 120.0])
def test_a_genuine_phase_rotation_is_left_alone(deg_per_row):
    # 10-40 deg/row is an ordinary delay; 120 deg/row an under-sampled one,
    # whose raw step is outside the flip window — neither is a polarity flip.
    k = np.arange(len(F_MHZ))
    t = 0.98 * np.exp(1j * np.deg2rad(deg_per_row * k))
    ts = parse_touchstone(_file(s21=t), nports=2)
    assert ts.transmission_sign_flips == 0
    for f in np.linspace(ts.freqs[0], ts.freqs[-1], 41):
        assert np.array_equal(ts._interp(f), _old_interp(ts, f))


def test_a_real_transmission_null_is_interpolated_through_zero():
    # |S21| dips through a true null between rows 2 and 3: two small rows of
    # opposite sign with large neighbours. That is physics, not convention.
    freqs = np.arange(13.0, 14.5001, 0.25)
    t = np.array([0.6, 0.35, 0.04, -0.04, -0.35, -0.6, -0.8], dtype=complex)
    ts = parse_touchstone(_file(s21=t, freqs=freqs), nports=2)
    assert ts.transmission_sign_flips == 0
    s = ts.s_at(float(freqs[2] + freqs[3]) / 2 * 1e6)
    assert abs(s[1, 0]) < 1e-9


def test_one_transmission_term_changing_sign_alone_is_not_a_polarity_flip():
    t = _s21_smooth(F_MHZ)
    ts = parse_touchstone(_s2p(F_MHZ, [S11] * 5, t * _alt(), t, [S22] * 5), nports=2)
    assert ts.transmission_sign_flips == 0


def test_flips_are_logged_once_with_the_file_and_count(caplog):
    with caplog.at_level(logging.WARNING, logger="antennaknobs.touchstone"):
        parse_touchstone(_file(_alt()), nports=2, name="choke.s2p")
    recs = [r for r in caplog.records if "AK#2412" in r.getMessage()]
    assert len(recs) == 1
    assert "choke.s2p" in recs[0].getMessage() and " 4 " in recs[0].getMessage()


def _z_file(z):
    lines = ["# MHz Z RI R 50"]
    for f, m in zip(F_MHZ, z, strict=True):
        vals = (m[0, 0], m[1, 0], m[0, 1], m[1, 1])  # Touchstone column order
        lines.append(
            f"{f:.4f} " + " ".join(f"{float(v.real)!r} {float(v.imag)!r}" for v in vals)
        )
    return "\n".join(lines) + "\n"


def test_z_data_flips_through_its_off_diagonal_pair():
    # the same transformer carried as Z: a port-2 polarity flip is D·Z·D too
    smooth = parse_touchstone(_file(), nports=2)
    z = np.array([smooth.z_at(float(f)) for f in smooth.freqs])
    zf = z.copy()
    zf[:, 0, 1] *= _alt()
    zf[:, 1, 0] *= _alt()
    zs = parse_touchstone(_z_file(z), nports=2)
    ts = parse_touchstone(_z_file(zf), nports=2)
    assert zs.transmission_sign_flips == 0
    assert ts.transmission_sign_flips == len(F_MHZ) - 1
    for f in _midpoints():
        a, b = ts.z_at(f), zs.z_at(f)
        assert abs(_tx(a) - _tx(b)) < 1e-12 * abs(_tx(b))
        assert a[0, 0] == b[0, 0] and a[1, 1] == b[1, 1]
