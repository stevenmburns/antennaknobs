"""A jacket's dielectric loss in the app and in the decks (AK#1997).

momwire's wire-loading solvers model the loss; the NEC cards' jacket is the
lossless a' + L' pair, so every deck and every answer built on those cards says
the loss was left out. The designs with a `wire_type` have a knob for it, 0 as
shipped. The physics behind leaving EZNEC's series R' out of our decks is
``scratch/1997-jacket-loss/``.
"""

from __future__ import annotations

import importlib
import math

import numpy as np
import pytest
from momwire import BSplineSolver, HarringtonSolver
from momwire._wire_loading import DistributedRLC

from antennaknobs.builder import resolve_variant_params
from antennaknobs.cli import list_builtin_designs
from antennaknobs.designs.dipoles.pota_invvee import Builder as Pota
from antennaknobs.engines._nec_wire import (
    JACKET_LOSS_CARD,
    JACKET_LOSS_CATEGORY,
    _tag_ranges,
    jacket_loss_cards,
)
from antennaknobs.engines.momwire import MomwireEngine
from antennaknobs.engines.nec5 import NEC5Engine
from antennaknobs.engines.pynec import PyNECEngine
from antennaknobs.file_designs import builder_from_file
from antennaknobs.nec5_export import export_nec5
from antennaknobs.nec_export import export_nec
from antennaknobs.nec_import import parse_nec
from antennaknobs.simnec_export import export_ssn
from antennaknobs.web import server  # noqa: F401 — before adapter: import order
from antennaknobs.web import adapter
from antennaknobs.wire_catalog import (
    Wire,
    as_wire,
    wire_from_catalog,
    with_jacket_loss,
)

KNOB = "insulation_loss_tangent"
# Every catalog design whose `wire_type` can be an insulated wire.
DESIGNS = (
    "dipoles.invvee_catenary",
    "dipoles.pota_invvee",
    "verticals.buried_radial_vertical",
    "wire.doublet_remote_tuner",
    "wire.efhw_autotransformer",
    "wire.efhw_sloper",
)

# Settable, but no knob: one wears a jacket in one variant only, the other
# keeps every loss assumption off the workbench.
HIDDEN = ("verticals.buried_radial_vertical", "wire.doublet_remote_tuner")


def _pota(tand=0.05, **params):
    b = Pota()
    setattr(b, KNOB, tand)
    for k, v in params.items():
        setattr(b, k, v)
    return b


WRITERS = {
    "nec2": lambda b: export_nec(b, ground=None, networks=True),
    "nec42": lambda b: export_nec(b, ground=None, networks=True, dialect="nec42"),
    "nec5": lambda b: export_nec5(
        b, ground=None, design="d", rung="r", ground_name="free", networks=True
    ),
}
writers = pytest.mark.parametrize("write", WRITERS.values(), ids=list(WRITERS))


def _cards(deck):
    return [ln for ln in deck.splitlines() if not ln.startswith("CM")]


# --- the decks --------------------------------------------------------------


@writers
def test_a_deck_says_the_loss_was_dropped_and_is_the_lossless_deck(write):
    lossy, lossless = write(_pota(0.05)), write(_pota(0.0))
    said = [ln for ln in lossy.splitlines() if "jacket loss dropped" in ln]
    assert said == [f"{JACKET_LOSS_CARD} loss tangent 0.05, GW 1-3"]
    assert "as lossless (antennaknobs issue #1997)" in lossy
    assert "loss dropped" not in lossless
    assert _cards(lossy) == _cards(lossless)
    # Neither half of EZNEC's lossy LD 2 is half-written: R' is 0.
    ld2 = [ln.split() for ln in _cards(lossy) if ln.startswith("LD 2")]
    assert ld2 and all(float(ln[5]) == 0.0 for ln in ld2)


@writers
def test_a_bare_wire_says_nothing(write):
    assert "loss dropped" not in write(_pota(0.05, wire_type="22-awg"))


@writers
def test_a_station_deck_says_it_too(write):
    """The network writers build their own header around the wire cards."""
    from antennaknobs.designs.wire.efhw_sloper import Builder

    b = Builder()
    b.insulation_loss_tangent = 0.02
    deck = write(b)
    assert "station deck" in deck
    assert f"{JACKET_LOSS_CARD} loss tangent 0.02" in deck


@writers
def test_a_round_trip_reports_the_loss_it_lost(write, tmp_path):
    deck = write(_pota(0.05))
    read = parse_nec(deck, network=True)
    why = [r for m, r in read.ignored_detail if m == "LD"]
    assert len(why) == 1 and "loss tangent 0.05, GW 1-3" in why[0], why
    assert "LD" in read.ignored
    path = tmp_path / "d.nec"
    path.write_text(deck)
    cls = builder_from_file(str(path))
    assert {as_wire(t).spec.insulation_loss_tangent for t in cls().build_wires()} == {
        None
    }
    assert "jacket loss was dropped" in cls.default_params["ui_params"]["notes"]
    clean = parse_nec(write(_pota(0.0)), network=True)
    assert not [r for m, r in clean.ignored_detail if m == "LD"]


def test_simnec_carries_the_loss_and_brings_it_back(tmp_path):
    ssn = export_ssn(_pota(0.05), ground=None)
    assert "0.05);" in ssn and "loss dropped" not in ssn
    path = tmp_path / "d.ssn"
    path.write_text(ssn)
    for t in builder_from_file(str(path))().build_wires():
        assert as_wire(t).spec.insulation_loss_tangent == pytest.approx(0.05)


def test_the_cards_name_tags_per_value_inside_eighty_columns():
    a, b = (with_jacket_loss(wire_from_catalog("18-awg-pvc"), t) for t in (0.01, 0.1))
    ends = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
    wires = [Wire(*ends, spec=a if i % 2 else b) for i in range(200)]
    cards = jacket_loss_cards([*wires, Wire(*ends)], None)
    assert max(map(len, cards)) <= 80
    named = {}
    for card in cards:
        if card.startswith(JACKET_LOSS_CARD):
            value, tags = card.split("loss tangent ")[1].split(", GW ")
            named.setdefault(value, []).extend(map(int, tags.split()))
    assert named == {"0.1": list(range(1, 201, 2)), "0.01": list(range(2, 201, 2))}
    assert _tag_ranges([7, 1, 2, 3, 9, 10]) == ["1-3", "7", "9-10"]


# --- the answers ------------------------------------------------------------


def _notes(engine):
    return [a for a in engine.advisories if a["category"] == JACKET_LOSS_CATEGORY]


@pytest.mark.parametrize(
    "make",
    [
        lambda b: PyNECEngine(b, ground=None),
        lambda b: NEC5Engine(b, ground=None, require_exe=False),
    ],
    ids=["pynec", "nec5"],
)
def test_a_card_engine_says_its_answer_lacks_the_loss(make):
    (note,) = _notes(make(_pota(0.05)))
    assert "0.05 on GW 1-3" in note["text"] and "bs2" in note["text"]
    assert not _notes(make(_pota(0.0)))
    assert not _notes(make(_pota(0.05, wire_type="22-awg")))


def test_the_nec2_and_nec42_engines_say_so_too():
    """Built without their binaries, which CI has not; `advisories` needs none."""
    from antennaknobs.engines.nec2 import NEC2Engine
    from antennaknobs.engines.nec42 import NEC42Engine

    for cls in (NEC2Engine, NEC42Engine):
        eng = cls.__new__(cls)
        eng.builder = _pota(0.05)
        eng.tups = eng.builder.build_wires()
        eng._driven_segments = []
        assert len(_notes(eng)) == 1


def test_momwire_has_the_loss_and_the_pulse_basis_says_it_has_not():
    z = {
        t: complex(MomwireEngine(_pota(t), ground=None).impedance()[0])
        for t in (0.0, 0.05)
    }
    assert 1.0 < (z[0.05] - z[0.0]).real < 2.0
    assert not _notes(MomwireEngine(_pota(0.05), ground=None))
    (note,) = _notes(MomwireEngine(_pota(0.05), solver=HarringtonSolver, ground=None))
    assert "bare, lossless metal" in note["text"]
    assert not _notes(MomwireEngine(_pota(0.0), solver=HarringtonSolver, ground=None))


def test_the_apps_solve_response_carries_both_halves():
    ex = adapter._make_example("dipoles.pota_invvee", Pota, defer_hints=True)
    req = {"example": "dipoles.pota_invvee", "ground": "free", "momwire_model": "bs2"}
    r = {t: ex.momwire_solve({**req, KNOB: t})["z_in_re"] for t in (0.0, 0.05)}
    assert r[0.05] > r[0.0] + 1.0
    out = ex.pynec_solve({**req, KNOB: 0.05})
    assert JACKET_LOSS_CATEGORY in [a["category"] for a in out["advisories"]]


# --- the knob ---------------------------------------------------------------


def _class(dotted):
    return importlib.import_module(f"antennaknobs.designs.{dotted}").Builder


def test_every_wire_type_design_has_the_knob_at_zero():
    have = {
        d for d in list_builtin_designs() if "wire_type" in _class(d).default_params
    }
    assert have == set(DESIGNS)
    for d in DESIGNS:
        params = _class(d).default_params
        assert params[KNOB] == 0.0
        ex = adapter._make_example(d, _class(d), defer_hints=True)
        shown = [p for p in ex.param_schema if p.name == KNOB]
        assert len(shown) == (d not in HIDDEN)
        for p in shown:
            assert (p.min, p.max, p.label) == (0.0, 0.3, "jacket loss tangent")


@pytest.mark.parametrize("dotted", DESIGNS)
def test_the_knob_reaches_the_jacketed_wires_and_zero_is_the_catalogs(dotted):
    cls = _class(dotted)
    variant = "surface" if "buried" in dotted else "default"
    b = cls(resolve_variant_params(cls, variant))
    b.wire_type = "18-awg-pvc"
    assert b.build_wire_material() == wire_from_catalog("18-awg-pvc")
    b.insulation_loss_tangent = 0.03
    assert b.build_wire_material().insulation_loss_tangent == 0.03
    for t in b.build_wires():
        spec = as_wire(t).spec
        if spec is not None:
            assert bool(spec.insulation_radius) == bool(spec.insulation_loss_tangent)


@pytest.mark.parametrize("bad", [-0.1, math.inf, math.nan])
def test_a_loss_tangent_that_is_no_loss_tangent_is_refused(bad):
    with pytest.raises(ValueError, match="insulation_loss_tangent"):
        with_jacket_loss(wire_from_catalog("18-awg-pvc"), bad)


# --- against EZNEC's card ---------------------------------------------------


def _capture_wire(length, **kw):
    """Capture 0206's wire (b/a 3, eps_r 2.5, 299.7925 MHz), ``length`` m."""
    s = BSplineSolver(
        wires=[np.array([(0, 0, -length / 2), (0, 0, length / 2)], float)],
        n_per_edge_per_wire=[[11]],
        feeds=[(0, length / 2, 1 + 0j)],
        wavelength=299.792458 / 299.7925,
        wire_radius=5e-4,
        insulation_radius=1.5e-3,
        insulation_eps_r=2.5,
        **kw,
    )
    return complex(np.ravel(s.compute_impedance()[0])[0]).real


@pytest.mark.parametrize(("length", "low", "high"), [(0.5, 0.94, 0.98), (0.1, 0, 0.05)])
def test_eznecs_series_r_is_near_the_jackets_loss_at_a_half_wave_only(
    length, low, high
):
    """Why no deck here carries LD 2's R' (1.655357 ohm/m on capture 0206): on
    the capture's half wave it adds the feed resistance the loss on the charge
    does, and on a tenth of a wave almost none of it."""
    off = _capture_wire(length)
    charge = _capture_wire(length, insulation_loss_tangent=0.01) - off
    card = [DistributedRLC("series", 1.655357, 0.0, 0.0)]
    series = _capture_wire(length, distributed_rlc=card) - off
    assert charge > 0
    assert low < series / charge < high
