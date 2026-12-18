"""AK#2432: every CORES entry must agree with its own toroid geometry.

Ae, le and Ve are recomputed from OD, ID and height and the table is held to
them. Before the fix FT-240, FT-140 and FT-114 had Ae about 2x the geometric
bound.
"""

import math

import pytest

from antennaknobs.ferrite import CORES

# (OD, ID, height) in mm, nominal.
DIMS_MM = {
    "FT-240": (61.0, 35.55, 12.7),
    "FT-140": (35.55, 22.95, 12.7),
    "FT-114": (29.0, 19.0, 7.5),
    "FT-82": (21.0, 13.1, 6.35),
    "FT-50": (12.7, 7.15, 4.9),
}


def effective(od_mm, id_mm, h_mm):
    od, id_, h = od_mm * 1e-3, id_mm * 1e-3, h_mm * 1e-3
    c1 = 2 * math.pi / (h * math.log(od / id_))  # sum(l/A), 1/m
    ve = math.pi * h * (od**2 - id_**2) / 4  # m^3
    return math.sqrt(ve / c1), math.sqrt(c1 * ve), ve  # Ae, le, Ve


def test_every_core_has_dimensions():
    assert set(CORES) == set(DIMS_MM)


@pytest.mark.parametrize("size", sorted(DIMS_MM))
def test_ae_le_ve_match_geometry(size):
    od, id_, h = DIMS_MM[size]
    ae, le = CORES[size]
    ae_g, le_g, ve_g = effective(od, id_, h)
    assert ae <= h * 1e-3 * (od - id_) * 1e-3 / 2  # rectangular bound
    assert ae == pytest.approx(ae_g, rel=0.05)
    assert le == pytest.approx(le_g, rel=0.06)
    assert ae * le == pytest.approx(ve_g, rel=0.10)


def test_ft240_matches_published_ae():
    # Amidon / Fair-Rite FT-240: Ae 1.58 cm^2, le 14.5 cm, Ve 22.8 cm^3.
    ae, le = CORES["FT-240"]
    assert ae == pytest.approx(1.58e-4, rel=0.01)
    assert le == pytest.approx(0.145, rel=0.02)
    assert ae * le == pytest.approx(22.8e-6, rel=0.02)
