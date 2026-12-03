"""`deck_numbers.field`, the one number formatter for every NEC deck writer
(AK#2403 stage 2, AK#2402). The licensed NEC-5 and NEC-4.2 read only the
first 20 characters of a numeric field, silently, so the guarantee is a
length: no finite float spells longer than 20 characters.
"""

from __future__ import annotations

import math
import random
import struct

import pytest

from antennaknobs.deck_numbers import FIELD_MAX, field

EDGES = [
    0.0,
    -0.0,
    1.0,
    -1.0,
    5e-324,  # the smallest subnormal
    -5e-324,
    2.2250738585072014e-308,
    1.7976931348623157e308,
    -1.7976931348623157e308,
    1e308,
    -1e308,
    1e-300,
    -1e-300,
    -1.6699999832781032e-05,  # 22 characters as repr (the AK#2403 W6NBC fixture)
    5.310000009139948e-11,
    -0.000123456789012345,  # 21 characters, no exponent (nec5_station's old hole)
    0.1 + 0.2,
    1 / 3,
    -2 / 3,
    123456789.12345678,
    1e22,
    1e16,
    -9.999999999999999e-05,
]


def _randoms(n: int) -> list[float]:
    rng = random.Random(2403)
    out = []
    while len(out) < n:
        k = rng.random()
        if k < 0.4:  # log-uniform over the usable magnitudes
            x = 10 ** rng.uniform(-30, 30) * rng.choice((-1, 1))
        elif k < 0.7:  # any finite bit pattern
            (x,) = struct.unpack("<d", struct.pack("<Q", rng.getrandbits(64)))
            if not math.isfinite(x):
                continue
        elif k < 0.9:  # short decimals, as a design gives them
            x = round(rng.uniform(-100, 100), rng.randint(0, 6))
        else:  # long decimals with a leading-zero run
            x = float(
                f"{rng.choice('+-')}0.{'0' * rng.randint(0, 6)}{rng.getrandbits(60)}"
            )
        out.append(x)
    return out


RANDOMS = _randoms(6000)
MODES = [
    {"sig": 7},
    {"sig": 7, "bare": True},
    {"sig": 6},
    {"sig": 15},
    {"sig": 17},
    {"sig": None},
    {"sig": 7, "style": "E"},
    {"sig": 17, "style": "E"},
]


def _digits(text: str) -> int:
    """Significant digits a spelling carries."""
    mant = text.lower().split("e")[0].lstrip("+-").replace(".", "").lstrip("0")
    return max(1, len(mant.rstrip("0")))


@pytest.mark.parametrize(
    "kw", MODES, ids=lambda k: ",".join(f"{a}={b}" for a, b in k.items())
)
def test_no_finite_float_spells_longer_than_20_characters(kw):
    for x in [*EDGES, *RANDOMS]:
        t = field(x, **kw)
        assert len(t) <= FIELD_MAX, (x, kw, t)
        assert " " not in t and t.strip() == t


@pytest.mark.parametrize(
    "kw", MODES, ids=lambda k: ",".join(f"{a}={b}" for a, b in k.items())
)
def test_the_text_reads_back_to_the_precision_the_mode_promises(kw):
    for x in [*EDGES, *RANDOMS]:
        t = field(x, **kw)
        back = float(t)
        if kw.get("sig", 7) is None and len(repr(x)) <= FIELD_MAX:
            assert back == x  # full mode is repr when repr fits: exact
            continue
        # Otherwise the spelling's own precision: half a unit in its last
        # digit, relative (plus the subnormal grid for the tiniest values).
        d = _digits(t)
        want = kw.get("sig", 7)
        assert want is None or d <= want
        tol = 0.5 * 10 ** (1 - d) * abs(x) * (1 + 1e-9) + 5e-324
        assert abs(back - x) <= tol, (x, kw, t)


def test_full_mode_is_repr_when_it_fits_and_the_stepped_g_when_it_does_not():
    assert field(0.1 + 0.2, sig=None) == "0.30000000000000004"  # 19 characters
    t = field(-1.6699999832781032e-05, sig=None)
    assert len(t) <= 20 and t.startswith("-1.66999998327")
    # A stepped spelling is `%.{n}g` for the largest n that fits.
    for n in range(17, 0, -1):
        s = f"{-1.6699999832781032e-05:.{n}g}"
        if len(s) <= 20:
            assert t == s
            break


def test_the_long_spellings_that_stage_1_found_now_fit():
    assert len(field(-0.000123456789012345, sig=15)) <= 20
    assert len(field(-1.6699999832781032e-05, sig=None)) <= 20
    assert field(-1.6699999832781032e-05, sig=7) == "-1.67e-05"


def test_the_two_historical_spellings_are_unchanged_when_they_fit():
    assert field(5.682399) == "5.682399"
    assert field(7.0) == "7"
    assert field(-0.0) == "0"
    assert field(5.8e7) == "5.8e+07"
    assert field(-0.05, bare=True) == "-.05"
    assert field(1.0, style="E") == "1.000000E+00"
    assert field(-0.0, style="E") == "-0.000000E+00"
    assert field(12345.678, style="E") == "1.234568E+04"
    assert field(0.0, sig=None) == "0" and field(-0.0, sig=None) == "0"


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_nan_and_infinity_are_refused_by_name(bad):
    with pytest.raises(ValueError, match=repr(bad)):
        field(bad)
    with pytest.raises(ValueError, match=repr(bad)):
        field(bad, sig=None)


def test_a_non_number_is_a_value_error():
    with pytest.raises(ValueError, match="not-a-number"):
        field("not-a-number")


def test_the_old_private_formatters_are_gone():
    import antennaknobs.engines.nec2 as nec2
    import antennaknobs.nec_export as nec_export

    assert not hasattr(nec_export, "_num")
    assert not hasattr(nec2, "_num")
