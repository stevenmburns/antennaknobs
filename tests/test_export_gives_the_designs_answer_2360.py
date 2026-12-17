"""An exported deck, solved at its own frequency, gives the design's answer
(AK#2360).

A ``.nec`` deck is an export, not a save file, so the contract is not that
reopening it gives the design back. It is that the deck, solved at its own
``FR`` by an engine that accepts it, gives the design's driving-point
impedance. This is that check over the catalog: each design is exported at
its own frequency over the export command's default ground (``finite``,
eps_r 13 and sigma 0.005), NEC-5 and NEC-2, with ``networks=True`` as
``antennaknobs export`` writes it. The deck is reopened through
`file_designs.builder_from_file`, the route the app and the CLI open a file
by, solved over the ground the deck itself names, and compared with the
design solved directly, port by port.

THE DECK IS SOLVED AT THE DESIGN'S c, SI 299.792458 m·MHz, not at the
299.8 the seam gives a reopened deck (AK#1607). The deck keeps the design's
dimensions (Steve, 12-17), so a NEC engine reading its FR at 299.8 sees an
antenna 2.5e-5 shorter electrically, which moves Z by about 2e-4 (AK#2359,
documented on the exporters and the CLI page, pinned below). That is the
NEC convention, not an export error, so the gate removes it: `_reopen`
says exactly how, and changes nothing else.

THE ENGINE per dialect is the one whose feed model is the dialect's:

* a NEC-2 deck feeds a segment centre, as the design's own mesh does, and is
  solved on bs2, the default engine;
* a NEC-5 deck feeds a KNOT, and splits a wire at its feed to have one
  (AK#1510). It is solved on razor2p, the NEC-5 twin, which serves a knot
  feed and a centre feed alike (a dipole split at its feed knot reads the
  one-wire dipole's Z to 1e-13). bs2 does not: the same split moves its Z by
  1.2e-3 to 3.5e-3 (40 to 10 segments a half, momwire#2407), and the
  catalog's NEC-5 decks by up to 9e-2 on bs2. That is bs2's feed model, not
  the deck, so bs2 is not the judge of a NEC-5 deck.

THE TOLERANCE, `TOL` = 1e-4, is printed card precision with room, and no
more. Measured over this catalog at the design's c (12-17, 204 decks): the
largest residual is 3.3e-5 in both dialects (`verticals.rectangle`), then
2.6e-5 (`arrays.bowtie4x4`, NEC-5), from seven printed figures (NEC-2's
80-column GW can drop to five). A deck with its coordinates two significant
figures short already misses by 3.9e-4 (the red control below).

What a writer refuses (`NotImplementedError` / its dialect's `ValueError`)
is recorded by name in `REFUSED`, not failed: each is a feed or geometry the
dialect has no card for. A refusal not listed there fails, as does a deck
that reopens or solves with an error.

Cost: the per-PR lane runs AK#2359's own case and three catalog designs (a
few seconds). The whole catalog is `antenna_computation_check` (the main-
only lane): about two minutes serial on Rocketlake. `verticals.elt_whip`
takes 200 s a solve and is `heavy_mesh` (run by hand).
"""

from __future__ import annotations

import dataclasses
import warnings
from types import MappingProxyType

import numpy as np
import pytest

from antennaknobs.builder import AntennaBuilder
from antennaknobs.cli import get_builder, list_builtin_designs, make_engine_factory
from antennaknobs.file_designs import builder_from_file
from antennaknobs.nec_import import NEC_C_LIGHT_MHZ_M
from antennaknobs.nec5_export import export_nec5
from antennaknobs.nec_export import export_nec
from antennaknobs.network import TL, Driven, Load, Network, PortAtVertex, Wire
from antennaknobs.wire_catalog import WireSpec

GROUND = ("finite", 13.0, 0.005)
TOL = 1e-4
ENGINE = {"nec5": "razor2p", "nec2": "bs2"}
DIALECTS = tuple(ENGINE)

# What each writer refuses, and the words that say why.
REFUSED = {
    ("beams.yagi_endport", "nec5"): "PortAtEnd",
    ("beams.yagi_endport", "nec2"): "PortAtEnd",
    ("dipoles.invvee_endport", "nec5"): "PortAtEnd",
    ("dipoles.invvee_endport", "nec2"): "PortAtEnd",
    ("dipoles.invvee_apex", "nec2"): "PortAtVertex",
    ("dipoles.two_wire_doublet", "nec2"): "PortAtVertex",
    ("specialty.buried_dipole", "nec2"): "below z=0",
    ("wire.beverage", "nec2"): "below z=0",
    ("verticals.buried_radial_vertical", "nec2"): "graded mesh",
    ("verticals.elevated_buried_counterpoise", "nec2"): "graded mesh",
    ("wire.sterba_bl", "nec5"): "distributed",
    ("wire.sterba_bl", "nec2"): "PortAtEnd",
    ("wire.sterba_tl", "nec5"): "distributed",
    ("wire.sterba_tl", "nec2"): "distributed",
    ("wire.zepp", "nec5"): "distributed",
    ("wire.zepp", "nec2"): "distributed",
}

# Far past the per-test budget: a solve of the whip takes 200 s.
HEAVY = {"verticals.elt_whip"}


def _export(builder, dialect, design, **kw):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if dialect == "nec5":
            return export_nec5(
                builder,
                ground=GROUND,
                design=design,
                rung="default",
                ground_name="finite",
                networks=True,
                **kw,
            )
        return export_nec(builder, ground=GROUND, include_rp=False, networks=True, **kw)


def _z(builder, engine, ground):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        solve = make_engine_factory(f"momwire:{engine}", ground)
        return np.atleast_1d(np.asarray(solve(builder).impedance(), dtype=complex))


def _reopen(text, dialect, tmp_path, c_light_mhz_m):
    """The deck through the production seam, `file_designs.builder_from_file`,
    re-read at ``c_light_mhz_m`` instead of the deck's own 299.8 (AK#1607).

    Exactly how: the class the seam returns is subclassed, and the subclass
    sets the class attribute ``c_light_mhz_m``, the one place a reopened design
    reads its metre-megahertz product (the field solve's wavelength and the
    network reducer's line phase, AK#1685). Everything else is the real import.

    One consequence needs undoing, and only it: a ``TL`` card's length is
    written for NEC's c (`nec5_station`: physical length x 299.8 / c_design),
    so that NEC phases the line as the design does. Read at another c, every
    line would be phased 2.5e-5 off, which moves a design whose network is
    phase-sensitive (a lambda/4 transformer pair) by up to 4.9e-3. So the
    subclass's network scales each ``TL`` length by c / 299.8 too: the line's
    electrical length the deck states, unchanged. NT, loads and the
    geometry are the seam's, untouched."""
    path = tmp_path / "exported.nec"
    path.write_text(text)
    seam = builder_from_file(str(path), dialect=dialect)
    ratio = c_light_mhz_m / float(seam.c_light_mhz_m)

    class AtC(seam):
        def build_network(self):
            net = super().build_network()
            if net is None or ratio == 1.0:
                return net
            branches = [
                dataclasses.replace(br, length=br.length * ratio)
                if isinstance(br, TL)
                else br
                for br in net.branches
            ]
            # `branch_paths` is derived by the constructor and refuses to be
            # passed back in, so rebuild from every other field.
            kept = {
                f.name: getattr(net, f.name)
                for f in dataclasses.fields(net)
                if f.init and f.name != "branch_paths"
            }
            return type(net)(**{**kept, "branches": branches})

    AtC.c_light_mhz_m = c_light_mhz_m
    AtC.__name__ = seam.__name__
    return AtC


def _rel(builder, text, dialect, engine, tmp_path, c_light_mhz_m=None):
    """The largest |ΔZ|/|Z| over the ports, the reopened deck against the
    design, both at the design's frequency (the deck's FR), the deck solved
    at ``c_light_mhz_m`` (default: the DESIGN's own c)."""
    if c_light_mhz_m is None:
        c_light_mhz_m = float(builder.c_light_mhz_m)
    reopened = _reopen(text, dialect, tmp_path, c_light_mhz_m)
    assert float(reopened().freq) == pytest.approx(float(builder.freq), rel=1e-6)
    native = _z(builder, engine, GROUND)
    again = _z(reopened(), engine, reopened.file_ground)
    assert again.shape == native.shape, (native, again)
    return float(np.max(np.abs(again - native) / np.abs(native))), native, again


def _check(spec, dialect, tmp_path):
    want = REFUSED.get((spec, dialect))
    b = get_builder(spec)()
    try:
        text = _export(b, dialect, spec)
    except (NotImplementedError, ValueError) as exc:
        assert want is not None, f"{spec} ({dialect}) refused unexpectedly: {exc}"
        assert want in str(exc), (spec, dialect, str(exc))
        return
    assert want is None, f"{spec} ({dialect}) exported; expected a refusal ({want})"
    rel, native, again = _rel(b, text, dialect, ENGINE[dialect], tmp_path)
    assert rel <= TOL, (spec, dialect, ENGINE[dialect], native, again, rel)


# --- AK#2359's case: an invented radial vertical over soil ---------------------

FREQ = 7.15
MAST = WireSpec(radius=0.0254, conductivity=2.5e7)
RADIAL = WireSpec(radius=0.00102616, conductivity=5.8e7)  # bare #12


class _RadialVertical(AntennaBuilder):
    """A 10 m vertical, a 2 uH loading coil at 5 m, on four bare 8 m radials
    5 mm over the soil, fed at the hub: the shape AK#2359 measured."""

    default_params = MappingProxyType({"freq": FREQ, "design_freq": FREQ})

    def build_wires(self):
        h = 0.005
        wires = [
            Wire((0, 0, h), (0, 0, 5.0), 10, name="mast", spec=MAST),
            Wire((0, 0, 5.0), (0, 0, 10.0), 10, spec=MAST),
        ]
        for x, y in ((8, 0), (-8, 0), (0, 8), (0, -8)):
            wires.append(Wire((0, 0, h), (x, y, h), 12, spec=RADIAL))
        return wires

    def build_network(self):
        return Network(
            ports={
                "feed": PortAtVertex(wire="mast", end="p0"),
                "coil": PortAtVertex(wire="mast", end="p1"),
            },
            branches=[Load(port="coil", l=2e-6, ql=300.0)],
            sources=[Driven(port="feed", voltage=1 + 0j)],
        )


# The vertex feed is a knot in the design too, so bs2 judges this NEC-5 deck
# as well as razor2p does.
@pytest.mark.parametrize("engine", ["razor2p", "bs2"])
def test_the_2359_radial_vertical_gives_its_answer(engine, tmp_path):
    b = _RadialVertical()
    rel, native, again = _rel(b, _export(b, "nec5", "t"), "nec5", engine, tmp_path)
    assert rel <= TOL, (native, again, rel)


def test_a_nec_solve_of_the_deck_sits_2e_4_off_at_nec_s_c(tmp_path):
    """AK#2359, as documented rather than changed: the deck keeps the design's
    dimensions, and a NEC engine reads its FR with c = 299.8 m·MHz where the
    design is solved at the SI 299.792458. Reopened at the deck's c, as the
    seam does, the deck is 2.5e-5 shorter electrically and moves Z about
    2e-4; at the design's c it IS the design, to the printed figures."""
    b = _RadialVertical()
    text = _export(b, "nec5", "t")
    for engine in ("razor2p", "bs2"):
        at_nec, _n, _a = _rel(b, text, "nec5", engine, tmp_path, NEC_C_LIGHT_MHZ_M)
        at_design, _n, _a = _rel(b, text, "nec5", engine, tmp_path)
        assert 1e-4 < at_nec < 4e-4, (engine, at_nec)
        assert at_design <= 1e-8, (engine, at_design)


def test_the_gate_catches_a_deck_two_figures_short(tmp_path, monkeypatch):
    """The red control, kept: `dipoles.invvee`'s NEC-5 deck printed to five
    figures instead of seven misses its design by 3.9e-4, past `TOL`. (Six
    figures reads 1.6e-5 and passes: the gate is card precision, not finer.)"""
    import antennaknobs.engines.nec5 as nec5

    monkeypatch.setattr(nec5, "_num", lambda x: f"{float(x):.4E}")
    spec = "dipoles.invvee"
    b = get_builder(spec)()
    rel, _native, _again = _rel(
        b, _export(b, "nec5", spec), "nec5", "razor2p", tmp_path
    )
    assert rel > TOL, rel


# --- the catalog ---------------------------------------------------------------

# The per-PR lane: a plain centre-fed dipole in both dialects, and two network
# designs whose NEC-5 deck is the station deck (TL cards; an autotransformer
# reduced to NT cards).
FAST = [
    ("dipoles.invvee", "nec5"),
    ("dipoles.invvee", "nec2"),
    ("broadband.lpda", "nec5"),
    ("wire.efhw_autotransformer", "nec2"),
]


@pytest.mark.parametrize(("spec", "dialect"), FAST)
def test_a_catalog_deck_gives_its_designs_answer(spec, dialect, tmp_path):
    _check(spec, dialect, tmp_path)


def _catalog():
    out = []
    for spec in list_builtin_designs():
        for dialect in DIALECTS:
            mark = (
                pytest.mark.heavy_mesh
                if spec in HEAVY
                else pytest.mark.antenna_computation_check
            )
            out.append(pytest.param(spec, dialect, marks=mark))
    return out


@pytest.mark.parametrize(("spec", "dialect"), _catalog())
def test_every_catalog_deck_gives_its_designs_answer(spec, dialect, tmp_path):
    _check(spec, dialect, tmp_path)


def test_the_refusals_name_catalog_designs():
    """`REFUSED` and `HEAVY` name designs that exist, so a renamed design
    cannot leave a stale entry that excuses nothing."""
    catalog = set(list_builtin_designs())
    assert {spec for spec, _d in REFUSED} <= catalog
    assert catalog >= HEAVY
