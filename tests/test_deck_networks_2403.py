"""AK#2403 stage 3: the export decks spell the network, gated by run-and-match.

An export (`export_nec(networks=True)` in NEC-2 or NEC-4.2,
`export_nec5(networks=True)`) carries the WHOLE problem at its one
frequency: a lossless line as ``TL``, a two-port as ``NT``, a virtual node as
a pinned phantom segment (NEC-2 / NEC-4.2) or knot (NEC-5), and a lone shunt
at a driven or virtual node, such as a shorted stub at the feed, as a
one-port ``NT``. The gate is the answer, not the text: each deck, run through
momwire's own launcher for its dialect, must give AK's answer on that
launcher.

AK's answer on a launcher is the network reduced on THAT launcher's antenna:
the antenna alone, fed at its port, run through the launcher, gives Z_ant off
its printout, and AK's reducer stamps the network on Y = 1/Z_ant
(`station_deck(engine=...)`). The engine route (`NEC2Engine`, one deck per
port) reads its Y off the CURRENTS table instead, which momwire's NEC-2
launcher prints 0.5 % from its own gap current (`NEC2Engine._check_port_run`;
measured 5.1e-3 on this dipole), so the route would charge the launcher's
inconsistency to the deck. On momwire's NEC-4.2 and NEC-5 launchers, and on
the licensed binaries, the route and the printout agree, and
`scratch/2403-deck-writers/stage3/RESULTS.md` has both columns.

THE TOLERANCE is derived, not chosen, as the sum of four measured parts:

* the pinned knots' residual, each measured by the writer
  (`StationDeck.tolerance`, a few 1e-9 to 3e-8 here);
* the deck's own figures (`StationDeck.written_effect`): an 80-column NT
  card keeps fewer than fifteen (7e-8 on the series RLC here);
* the deck printout's rounding, half a unit in the fifth figure of each part
  of Z;
* Z_ant's printout rounding carried through the network: each part moved by
  its own half unit, the moves summed (first order).

momwire's NEC-2 and NEC-4.2 launchers phase a ``TL`` card at
c = 299.792458 m·MHz (momwire's `deck._networks` reduces at its own c), where
nec2c, the licensed NEC-4.2 and NEC-5 (and momwire's NEC-5 launcher) phase it
at 299.8. A deck is written for the binaries' 299.8. Measured on the λ/4
pair of a 1.5:1 transformer, that difference alone is 7e-5 to 9.5e-5 on
those two launchers. So the run-and-match on them writes the deck at the
launcher's own c (`LAUNCHER_TL_C`), which checks every card's meaning, and
`test_the_shipped_deck_differs_only_in_its_line_lengths` holds that the
shipped deck is that deck with each TL length scaled by 299.8 / c. The
licensed and nec2c runs below take the shipped deck as it is, and
`test_momwires_nec2_and_nec42_launchers_still_phase_tl_at_their_own_c` is the
tripwire that fails when momwire moves to 299.8, so this patch goes too.
"""

from __future__ import annotations

import math
import os
import pathlib
import shutil
import sys
import warnings
from types import MappingProxyType, SimpleNamespace

import numpy as np
import pytest

import antennaknobs.nec5_station as station
from antennaknobs.builder import AntennaBuilder
from antennaknobs.engines import nec2 as e2
from antennaknobs.engines import nec5 as e5
from antennaknobs.engines import nec42 as e42
from antennaknobs.engines.momwire import C_LIGHT_MHZ_M
from antennaknobs.nec5_export import export_nec5
from antennaknobs.nec5_station import _driven_z, station_deck
from antennaknobs.nec_export import export_nec
from antennaknobs.network import (
    TL,
    Driven,
    DrivenCurrent,
    Instance,
    Network,
    PortAtVertex,
    PortOnWire,
    PortVirtual,
    Shunt,
    Transformer,
    TwoPort,
    Wire,
)
from antennaknobs.station import l_network_tuner, t_network_tuner

F_MHZ = 14.2
HALF = 299.792458 / F_MHZ / 4 * 0.96
SOMMERFELD = ("finite", 13.0, 0.005)
MININEC = ("mininec", 13.0, 0.005)
DIALECTS = ("nec2", "nec42", "nec5")
LAUNCHER = {
    "nec2": "momwire-nec2c-bs2",
    "nec42": "momwire-nec42-bs2",
    "nec5": "momwire-nec5-bs2",
}
# The c each momwire launcher phases a TL card at (module docstring).
LAUNCHER_TL_C = {"nec2": 299.792458, "nec42": 299.792458, "nec5": 299.8}


def _builder(network, n=21):
    class Design(AntennaBuilder):
        default_params = MappingProxyType({"freq": F_MHZ})

        def build_wires(self):
            return [Wire((0, -HALF, 10.0), (0, HALF, 10.0), n, name="feed")]

        def build_network(self):
            return network

    return Design()


def _net(branches, source="rig", virtual=("rig",)):
    ports = {"feed": PortOnWire("feed")}
    ports.update({p: PortVirtual(p) for p in virtual})
    return Network(ports=ports, branches=branches, sources=[Driven(port=source)])


def _tuner(box):
    return Network(
        ports={"feed": PortOnWire("feed"), "rig": PortVirtual("rig")},
        branches=[Instance("match", box, rig="rig", out="feed")],
        sources=[Driven(port="rig")],
    )


# Every network shape the export claims, invented: a dipole at 14.2 MHz and
# the network on its one gap.
SHAPES = {
    # a virtual generator, 3 m of 50-ohm line to the feed
    "tl_feed": lambda: _net([TL(a="rig", b="feed", z0=50.0, length=3.0)]),
    # a shorted 600-ohm stub across the driven feed: reduced, a one-port NT
    "shorted_stub": lambda: _net(
        [TL(a="feed", b="far", z0=600.0, length=1.7), Shunt(port="far", l=0.0)],
        source="feed",
        virtual=("far",),
    ),
    # the same stub open: a TL to a pinned phantom node
    "open_stub": lambda: _net(
        [TL(a="feed", b="far", z0=600.0, length=1.7)],
        source="feed",
        virtual=("far",),
    ),
    # a parallel RLC across the driven feed: a one-port NT
    "parallel_load": lambda: _net(
        [Shunt(port="feed", r=400.0, l=2e-6, c=3.3e-11, parallel=True)],
        source="feed",
        virtual=(),
    ),
    # the 12-02 shape: virtual feed, 3 m of 50-ohm line, a shorted 600-ohm
    # stub at the feed
    "virtual_feed": lambda: _net(
        [
            TL(a="rig", b="feed", z0=50.0, length=3.0),
            TL(a="feed", b="far", z0=600.0, length=1.7),
            Shunt(port="far", l=0.0),
        ],
        virtual=("rig", "far"),
    ),
    # a series R + L between the generator and the feed: one NT
    "series_rlc": lambda: _net([TwoPort("rig", "feed", r=3.0, l=0.4e-6)]),
    "l_tuner": lambda: _tuner(l_network_tuner(series_l_uH=1.2, shunt_c_pF=150.0)),
    "t_tuner": lambda: _tuner(t_network_tuner(c1_pF=200.0, c2_pF=250.0, l_uH=1.5)),
    # an ideal 1.5:1 transformer: two λ/4 TL cards through a phantom node
    "transformer": lambda: _net([Transformer(a="rig", b="feed", n=1.5)]),
}

# Free space for speed, but the 12-02 shape on its own MININEC-type ground
# (NEC-4.2 refuses that ground by name, so it takes Sommerfeld's).
CASES = [
    (shape, dialect, None)
    for shape in SHAPES
    for dialect in DIALECTS
    if shape != "virtual_feed"
] + [
    ("virtual_feed", "nec2", MININEC),
    ("virtual_feed", "nec42", SOMMERFELD),
    ("virtual_feed", "nec5", MININEC),
]


def _launcher(dialect):
    name = LAUNCHER[dialect]
    exe = pathlib.Path(sys.executable).parent / name
    return str(exe) if exe.is_file() else shutil.which(name)


def _run(dialect, exe, text):
    """The binary's printed impedance at the deck's one source."""
    if dialect == "nec5":
        out = e5.run_deck(exe, text, timeout=600)
        return complex(e5.NEC5Engine._parse_input_parameters(out)[0][0][2])
    run = e42.run_deck if dialect == "nec42" else e2.run_deck
    out = run(exe, text, timeout=600)
    return complex(e2.NEC2Engine._parse_input_parameters(out)[0][0][2])


def _export(dialect, b, ground):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if dialect == "nec5":
            return export_nec5(
                b, ground=ground, design="d", rung="r", ground_name="g", networks=True
            )
        return export_nec(
            b,
            ground="free" if ground is None else ground,
            include_rp=False,
            dialect=dialect,
            networks=True,
        )


def _antenna_z(dialect, exe, ground):
    """The binary's own Z of the antenna alone, fed at the port."""
    b = _builder(
        Network(
            ports={"feed": PortOnWire("feed")},
            branches=[],
            sources=[Driven(port="feed")],
        )
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if dialect == "nec5":
            text = export_nec5(b, ground=ground, design="a", rung="r", ground_name="g")
        else:
            text = export_nec(
                b,
                ground="free" if ground is None else ground,
                include_rp=False,
                dialect=dialect,
            )
    return _run(dialect, exe, text)


def _on_antenna(z_ant):
    """An engine whose antenna Y is the binary's printed 1/Z_ant."""
    return SimpleNamespace(
        _reducer=SimpleNamespace(port_to_idx={"feed": 0}),
        _compute_y_matrix=lambda _wl: np.array([[1.0 / z_ant]]),
    )


def _half(x):
    return 0.0 if x == 0 else 0.5 * 10 ** (math.floor(math.log10(abs(x))) - 4)


def _printout_rounding(z):
    """Half a unit in the fifth significant figure of each part, over |Z|."""
    return math.hypot(_half(z.real), _half(z.imag)) / abs(z)


def _antenna_rounding(sd, b, z_ant):
    """How far Z_ant's own printout rounding moves the composite, relative:
    each part moved by its half unit, the moves summed (first order)."""
    c = float(b.c_light_mhz_m)
    wl = c / sd.freq_mhz
    cl = None if c == C_LIGHT_MHZ_M else c

    def z(za):
        y = np.array([[1.0 / za]])
        return complex(_driven_z(sd.network, y, ["feed"], wl, cl)[0])

    z0 = z(z_ant)
    moves = [
        abs(z(z_ant + step) - z0)
        for step in (_half(z_ant.real), 1j * _half(z_ant.imag))
        if step
    ]
    return sum(moves) / abs(z0)


def _cards(text):
    return [ln for ln in text.splitlines() if not ln.startswith("CM")]


def _match(shape, dialect, ground, exe, *, tl_c=None):
    """``(rel, tol, deck)``: the export of `shape` run through `exe`, against
    AK's reducer on `exe`'s own antenna. With `tl_c`, the deck's TL cards
    are written at that c (the launcher's) rather than NEC's 299.8."""
    b = _builder(SHAPES[shape]())
    z_ant = _antenna_z(dialect, exe, ground)
    saved = station.NEC_C_LIGHT_MHZ_M[dialect]
    if tl_c is not None:
        station.NEC_C_LIGHT_MHZ_M[dialect] = tl_c
    try:
        text = _export(dialect, b, ground)
        sd = station_deck(
            b, ground=ground, engine=_on_antenna(z_ant), dialect=dialect, title="d"
        )
    finally:
        station.NEC_C_LIGHT_MHZ_M[dialect] = saved
    # The export measured on momwire's bs2 and the deck measured on this
    # binary's antenna are one deck: only the comments carry the measurement.
    assert _cards(text) == _cards(sd.text)
    z = _run(dialect, exe, text)
    tol = sd.tolerance + _printout_rounding(z) + _antenna_rounding(sd, b, z_ant)
    return abs(z - sd.z_composite) / abs(sd.z_composite), tol, text


@pytest.mark.parametrize(("shape", "dialect", "ground"), CASES)
def test_the_exported_deck_gives_aks_answer_on_momwires_launcher(
    shape, dialect, ground
):
    exe = _launcher(dialect)
    if exe is None:
        pytest.skip(f"{LAUNCHER[dialect]} is not installed")
    rel, tol, _text = _match(shape, dialect, ground, exe, tl_c=LAUNCHER_TL_C[dialect])
    assert rel <= tol, (shape, dialect, rel, tol)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_the_shipped_deck_differs_only_in_its_line_lengths(dialect):
    """The deck the launcher run-and-match writes at the launcher's c is the
    shipped deck with every TL length scaled by 299.8 / c, and nothing else."""
    b = _builder(SHAPES["transformer"]())
    shipped = _cards(_export(dialect, b, None))
    saved = station.NEC_C_LIGHT_MHZ_M[dialect]
    station.NEC_C_LIGHT_MHZ_M[dialect] = LAUNCHER_TL_C[dialect]
    try:
        patched = _cards(_export(dialect, b, None))
    finally:
        station.NEC_C_LIGHT_MHZ_M[dialect] = saved
    assert len(shipped) == len(patched)
    ratio = 299.8 / LAUNCHER_TL_C[dialect]
    tls = 0
    for a, p in zip(shipped, patched, strict=True):
        if a.startswith("GW 2 "):
            continue  # the phantom wire is parked and sized in NEC wavelengths
        if not a.startswith("TL "):
            assert a == p
            continue
        tls += 1
        fa, fp = a.split(), p.split()
        assert fa[:6] == fp[:6] and fa[7:] == fp[7:]
        assert float(fa[6]) == pytest.approx(float(fp[6]) * ratio, rel=1e-14)
    assert tls == 2  # the transformer's λ/4 pair


@pytest.mark.parametrize("dialect", ("nec2", "nec42"))
def test_momwires_nec2_and_nec42_launchers_still_phase_tl_at_their_own_c(dialect):
    """The tripwire for `LAUNCHER_TL_C`: the shipped deck's λ/4 pair, read
    at the launcher's c, misses AK's answer by more than the tolerance. When
    momwire phases a NEC-2 / NEC-4.2 TL card at 299.8 this fails, and the
    patch above goes."""
    exe = _launcher(dialect)
    if exe is None:
        pytest.skip(f"{LAUNCHER[dialect]} is not installed")
    rel, tol, _text = _match("transformer", dialect, None, exe)
    assert rel > tol, (dialect, rel, tol)


# --- the shapes' spelling ----------------------------------------------------------


def test_a_shorted_stub_at_the_feed_is_a_one_port_nt():
    text = _export("nec2", _builder(SHAPES["shorted_stub"]()), None)
    (nt,) = [ln for ln in _cards(text) if ln.startswith("NT ")]
    f = nt.split()
    # NT feed -> its own phantom segment: Y11 the stub, Y12 = Y22 = 0.
    assert f[1:3] == ["1", "11"] and f[3] == "2"
    assert [float(x) for x in f[7:]] == [0.0, 0.0, 0.0, 0.0]
    assert float(f[6]) < 0.0  # an inductive shunt: B < 0
    assert "LD 4 2 1 1 10000000000 0 0" in text


def test_every_card_of_a_nec2_deck_fits_80_columns_and_of_nec42_120():
    for dialect, columns in (("nec2", 80), ("nec42", 120)):
        for shape in SHAPES:
            ground = SOMMERFELD if dialect == "nec42" else None
            text = _export(dialect, _builder(SHAPES[shape]()), ground)
            assert max(len(ln) for ln in text.splitlines()) <= columns, shape


def test_the_nec2_dialect_names_segments_and_writes_its_own_ex():
    text = _export("nec2", _builder(SHAPES["tl_feed"]()), None)
    body = _cards(text)
    assert "TL 2 1 1 11 50 3.00007547221218 0 0 0 0" in body
    assert "EX 0 2 1 0 1 0" in body
    order = [ln.split()[0] for ln in body]
    assert order.index("TL") < order.index("EX") < order.index("FR")
    assert "RP" not in order and order[-2:] == ["XQ", "EN"]


# --- what a dialect cannot carry is refused by name --------------------------------


def _vertex_fed():
    class Vee(AntennaBuilder):
        default_params = MappingProxyType({"freq": F_MHZ})

        def build_wires(self):
            return [
                Wire((0, -5.0, 6.0), (0, 0, 10.0), 10, name="a"),
                Wire((0, 0, 10.0), (0, 5.0, 6.0), 10, name="b"),
            ]

        def build_network(self):
            return Network(
                ports={
                    "apex": PortAtVertex(wire="a", end="p1"),
                    "rig": PortVirtual("rig"),
                },
                branches=[TL(a="rig", b="apex", z0=50.0, length=3.0)],
                sources=[Driven(port="rig")],
            )

    return Vee()


@pytest.mark.parametrize(("dialect", "name"), [("nec2", "NEC-2"), ("nec42", "NEC-4.2")])
def test_a_vertex_port_is_refused_by_name_in_the_segment_dialects(dialect, name):
    with pytest.raises((NotImplementedError, ValueError)) as exc:
        _export(dialect, _vertex_fed(), None)
    msg = str(exc.value)
    assert "PortAtVertex" in msg and name in msg


def test_a_sweep_with_a_network_is_refused_naming_the_dialect():
    with pytest.raises(NotImplementedError, match=r"NEC-2 deck .* ONE frequency"):
        export_nec(
            _builder(SHAPES["tl_feed"]()),
            ground="free",
            npoints=3,
            df=0.1,
            networks=True,
        )


def test_a_current_source_behind_a_network_is_refused_naming_the_dialect():
    net = Network(
        ports={"feed": PortOnWire("feed"), "rig": PortVirtual("rig")},
        branches=[TL(a="rig", b="feed", z0=50.0, length=3.0)],
        sources=[DrivenCurrent(port="rig")],
    )
    with pytest.raises(NotImplementedError) as exc:
        export_nec(_builder(net), ground="free", networks=True, dialect="nec42")
    msg = str(exc.value)
    assert "NEC-4.2 deck" in msg and "current source on 'rig'" in msg


def test_without_networks_the_writer_keeps_its_refusal():
    """The engines' multiport-Y route and the catalog corpus write per-port
    decks, so the default stays the refusal."""
    with pytest.raises(NotImplementedError, match="TL/virtual-driver"):
        export_nec(_builder(SHAPES["tl_feed"]()), ground="free")


def test_a_station_deck_refuses_an_unknown_dialect():
    with pytest.raises(ValueError, match="dialect"):
        station_deck(_builder(SHAPES["tl_feed"]()), dialect="nec3")


def test_a_lone_shunt_on_an_undriven_gap_is_an_ld_in_that_segment():
    """A shunt across a gap nothing else reaches is the gap closed through
    1/Y: an LD 4 in that segment, not a one-port NT."""

    class Two(AntennaBuilder):
        default_params = MappingProxyType({"freq": F_MHZ})

        def build_wires(self):
            return [
                Wire((0, -HALF, 10.0), (0, HALF, 10.0), 21, name="feed"),
                Wire((3, -HALF, 10.0), (3, HALF, 10.0), 21, name="par"),
            ]

        def build_network(self):
            return Network(
                ports={
                    "feed": PortOnWire("feed"),
                    "par": PortOnWire("par"),
                    "rig": PortVirtual("rig"),
                },
                branches=[
                    TL(a="rig", b="feed", z0=50.0, length=3.0),
                    Shunt(port="par", l=1e-6),
                ],
                sources=[Driven(port="rig")],
            )

    text = _export("nec2", Two(), None)
    (ld,) = [ln for ln in _cards(text) if ln.startswith("LD 4 2 ")]
    f = ld.split()
    assert f[3:5] == ["11", "11"]
    wl = 2 * math.pi * F_MHZ * 1e6 * 1e-6
    assert float(f[5]) == pytest.approx(0.0, abs=1e-9)
    assert float(f[6]) == pytest.approx(wl, rel=1e-6)
    assert not [ln for ln in _cards(text) if ln.startswith("NT ")]


# --- the licensed binaries and nec2c (local; skip on CI) ---------------------------


def _licensed(dialect):
    if dialect == "nec5":
        exe = e5.find_nec5(os.environ.get("NEC5_EXE"))
        alt = os.path.expanduser("~/bin/nec5-licensed")
    else:
        exe = e42.find_nec42(os.environ.get("NEC42_EXE"))
        alt = os.path.expanduser("~/antennas/nec42-build/nec42cl")
    if exe is None and os.access(alt, os.X_OK):
        exe = alt
    return exe


LICENSED_CASES = [
    (shape, dialect, ground)
    for shape, dialect, ground in CASES
    if dialect in ("nec42", "nec5")
]


@pytest.mark.parametrize(("shape", "dialect", "ground"), LICENSED_CASES)
def test_the_shipped_deck_gives_aks_answer_on_the_licensed_binary(
    shape, dialect, ground
):
    exe = _licensed(dialect)
    if exe is None:
        pytest.skip(f"no licensed {dialect} binary")
    rel, tol, _text = _match(shape, dialect, ground, exe)
    assert rel <= tol, (shape, dialect, rel, tol)


@pytest.mark.parametrize(
    ("shape", "ground"),
    [(s, g) for s, d, g in CASES if d == "nec2"],
)
def test_the_shipped_nec2_deck_gives_aks_answer_on_nec2c(shape, ground):
    exe = shutil.which("nec2c")
    if exe is None:
        pytest.skip("nec2c is not installed")
    rel, tol, _text = _match(shape, "nec2", ground, exe)
    assert rel <= tol, (shape, rel, tol)
