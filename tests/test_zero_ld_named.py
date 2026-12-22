"""A load card with R = L = C = 0 is named by each importer, not passed
through: a parallel one has no impedance (momwire refuses it; dropping it read
as a short). The decks are invented."""

import pytest

from antennaknobs.ez_import import EzUndefined, read_ez
from antennaknobs.maa_import import read_maa
from antennaknobs.nec_import import parse_nec
from tests.test_ez_import_1958 import DIPOLE, ez_file
from tests.test_maa_import_1897 import _load_model


def _deck(ld):
    return (
        "CM invented dipole with one load card\nCE\n"
        "GW 1 11 0 -5.1 0 0 5.1 0 0.001\nGE 0\n"
        f"{ld}\n"
        "EX 0 1 6 0 1 0\nFR 0 1 0 0 14.2 0\nEN\n"
    )


@pytest.mark.parametrize(
    "card",
    ["LD 1 1 3 3 0 0 0", "LD 1 1 3 4 0.0 0.0E+00 0", "LD 1 1 3 3"],
)
def test_nec_refuses_an_all_zero_parallel_load_by_name(card):
    with pytest.raises(ValueError, match=r"LD card: LD 1 with R = L = C = 0 \(tag 1"):
        parse_nec(_deck(card), network=True)


@pytest.mark.parametrize("card", ["LD 0 1 3 3 0 0 0", "LD 4 1 3 3 0 0"])
def test_nec_keeps_an_all_zero_series_load_as_the_short_it_is(card):
    assert parse_nec(_deck(card), network=True).loads == ()


def test_nec_keeps_a_partly_zero_parallel_load():
    (load,) = parse_nec(_deck("LD 1 1 3 3 220 0 0"), network=True).loads
    assert (load.parallel, load.r, load.l, load.c) == (True, 220.0, None, None)


def test_ez_refuses_an_all_zero_parallel_load_by_name():
    load = {"wire": 1, "pct": 75.0, "rlc": ("P", 0.0, 0.0, 0.0, 0.0)}
    raw = ez_file(DIPOLE, loads=(load,), load_type="R")
    with pytest.raises(EzUndefined, match=r"load 1: .*R = L = C = 0"):
        read_ez(raw)


def test_maa_names_a_load_with_no_elements():
    imp = read_maa(_load_model("w1b5,\t0,\t0.0,\t0.0,\t0.0"))
    assert imp.deck.loads == ()
    assert any(
        "L = 0 and C = 0" in note and "not applied" in note for note in imp.notes
    )
