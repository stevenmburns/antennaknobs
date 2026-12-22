"""AK#2450: on NEC-5's multiport-Y route, plain loads are LD cards too.

AK#2133 wrote a plain `Load` that nothing else in the network touches as a
native LD card on NEC-2, NEC-4.2 and PyNEC, and dropped its port from Y. NEC-5
was left on the old route because its LD sits on a KNOT, and its printout has
no current at a knot without a source (the Wire Currents table is segment
centres, which a tent basis cannot interpolate to a knot, AK#1629), so the
``Load <port>`` budget row could not be read back.

The fix is a probe. The single excitation deck carries a `_PROBE_VOLTS` EX at
each stamped load's knot, in series with its LD; its ANTENNA INPUT PARAMETERS
row is the load's current, and the row is ½·Re(Z_L)·|I|² (momwire#2457's
convention). The Y decks carry no probe: there the load is simply part of the
structure. Vertex ports are addressable on NEC-5, so a load on one is stamped
too (`split_native_loads(network, (PortOnWire, PortAtVertex))`).

Three premises, each held below on momwire's NEC-5 drop-in and, where a
licensed binary is installed, on it:

1. an LD and an EX at one knot are in series, so the probe row's current is
   the load's current;
2. a 1e-20 V probe at a LOADED knot moves nothing in the printout;
3. NEC-5's WIRE LOSS line includes the LD losses, so the rows come out of it
   and "Wire loss" stays wire loss.

Measured 2026-12-22 on Rocketlake (recorded pointer f3f64e3c, momwire
0.109.0), new route against the old through the switch
`_multiport.NATIVE_LOADS`; worst relative difference per quantity (a load
row whose power is 0 on both routes is left out, and "W. loss" is in watts
for the lossless split-cuts wire), "probe" the largest change any segment
current takes when the probes are removed:

    ====================  =========  ======  ========  ======  =======  =====
    design                binary     decks   |dZ|/|Z|  rows    W. loss  probe
    ====================  =========  ======  ========  ======  =======  =====
    efhw_autotransformer  razor2p    1 vs 3  4.8e-5    3.1e-5  1.4e-4   0
    efhw_autotransformer  licensed   1 vs 3  2.5e-5    1.7e-5  9.2e-5   0
    beverage              razor2p    1 vs 2  8.7e-6    2.7e-5  3.3e-5   0
    beverage              licensed   1 vs 2  8.7e-6    2.1e-5  7.3e-7   0
    invented              razor2p    2 vs 4  4.1e-5    5.9e-5  1.2e-4   0
    invented              licensed   2 vs 4  4.4e-5    6.4e-5  8.2e-5   0
    two-on-one            razor2p    2 vs 4  1.9e-5    9.7e-6  7.1e-5   0
    two-on-one            licensed   2 vs 4  6.7e-5    7.4e-5  7.4e-5   0
    junctions             razor2p    1 vs 3  3.9e-5    3.0e-5  6.5e-6   0
    junctions             licensed   1 vs 3  3.6e-5    6.5e-5  1.6e-5   0
    split-cuts            razor2p    1 vs 3  1.0e-5    9.6e-5  0 W      0
    split-cuts            licensed   1 vs 3  1.1e-5    4.8e-5  3.2e-9 W 0
    ====================  =========  ======  ========  ======  =======  =====

Efficiency moves at most 1.9e-5. TWO EX CARDS ON ONE KNOT (two loads on one
port, before `_probe_knots`): the licensed binary and both drop-ins print one
row per card, the two identical, and refuse nothing. One probe per knot is
therefore economy; it also keeps two sources from sitting in series there.
All inside the bounds
`test_native_ld_reducer_route_2133.py` derives for a
five-figure printout (Z 2e-4, rows 3e-4, Wire loss per design).
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import MappingProxyType

import numpy as np
import pytest
from conftest import needs_nec5, nec5_fake_y_runs, nec5_source_rows

import antennaknobs.web.server  # noqa: F401 — resolves the adapter import cycle
from antennaknobs import AntennaBuilder, WireSpec
from antennaknobs.engines import _multiport
from antennaknobs.engines.nec5 import (
    _PROBE_VOLTS,
    NEC5Engine,
    NEC5LoadLossNotCounted,
    _check_wire_loss_counts_loads,
    find_nec5,
)
from antennaknobs.network import (
    TL,
    Driven,
    Load,
    Network,
    PortAtVertex,
    PortOnWire,
    PortVirtual,
    Wire,
)

pytestmark = pytest.mark.filterwarnings("ignore")

BIN = Path(sys.executable).parent
DROPIN = BIN / "momwire-nec5-razor2p"


class _LoadedLine(AntennaBuilder):
    """An invented design: a dipole fed through a line from a virtual rig,
    a parasitic wire with a resistor partway along it, a bent wire with an
    LC trap at its bend (a vertex port), and a finite-Q coil that has no LD
    form and so stays the reducer's."""

    default_params = MappingProxyType({"freq": 14.0, "design_freq": 14.0})

    def build_wires(self):
        return [
            Wire((0.0, -5.0, 10.0), (0.0, 5.0, 10.0), n_seg=10, name="a"),
            Wire((2.0, -5.0, 10.0), (2.0, 5.0, 10.0), n_seg=10, name="b"),
            Wire((4.0, -5.0, 10.0), (4.0, 0.0, 10.0), n_seg=6, name="c1"),
            Wire((4.0, 0.0, 10.0), (4.0, 0.0, 15.0), n_seg=6, name="c2"),
            Wire((6.0, -5.0, 10.0), (6.0, 5.0, 10.0), n_seg=10, name="d"),
        ]

    def build_wire_material(self):
        return WireSpec(radius=1e-3, conductivity=5.8e7)

    def build_network(self):
        return Network(
            ports={
                "rig": PortVirtual("rig"),
                "a": PortOnWire("a"),
                "x": PortOnWire("x", wire="b", at=0.3),
                "trap": PortAtVertex("c1", end="p1"),
                "q": PortOnWire("q", wire="d"),
            },
            branches=[
                TL(a="rig", b="a", z0=50.0, length=3.0),
                Load(port="x", r=150.0),
                Load(port="trap", l=2e-6, c=60e-12, parallel=True),
                Load(port="q", l=1e-6, ql=200.0),
            ],
            sources=[Driven(port="rig")],
        )


class _TwoOnOne(_LoadedLine):
    """`_LoadedLine` with a second plain load on port "x": two LD cards on one
    knot, in series, which `split_native_loads` stamps both of."""

    def build_network(self):
        net = super().build_network()
        net.branches = [*net.branches, Load(port="x", l=1e-6)]
        net.branch_paths = [""] * len(net.branches)
        return net


class _Junctions(AntennaBuilder):
    """An invented design: a line-fed tilted dipole beside a cross of wires, two of
    whose knots are junctions of THREE wires. A resistor sits at the vertical's
    p0, where it meets both arms (address segment 1, end 1), and an LC at its
    p1, where it meets two top-hat wires (its last segment, end 2). The trap
    has a parallel R, so both loads burn power and both rows are tested."""

    default_params = MappingProxyType({"freq": 14.0, "design_freq": 14.0})

    def build_wires(self):
        j0, j1 = (3.0, 0.0, 10.0), (3.0, 0.0, 14.0)
        return [
            # Tilted, and the arms unequal: a level dipole square to a
            # symmetric cross puts no current on the vertical at all.
            Wire((0.0, -5.0, 8.0), (0.0, 5.0, 12.0), n_seg=10, name="a"),
            Wire((3.0, -4.0, 10.0), j0, n_seg=6, name="arm1"),
            Wire(j0, (3.0, 2.5, 10.0), n_seg=6, name="arm2"),
            Wire(j0, j1, n_seg=6, name="up"),
            Wire(j1, (1.0, 0.0, 14.0), n_seg=4, name="hat1"),
            Wire(j1, (5.0, 0.0, 14.0), n_seg=4, name="hat2"),
        ]

    def build_wire_material(self):
        return WireSpec(radius=1e-3, conductivity=5.8e7)

    def build_network(self):
        return Network(
            ports={
                "rig": PortVirtual("rig"),
                "a": PortOnWire("a"),
                "base": PortAtVertex("up", end="p0"),
                "top": PortAtVertex("up", end="p1"),
            },
            branches=[
                TL(a="rig", b="a", z0=50.0, length=3.0),
                Load(port="base", r=40.0),
                Load(port="top", r=3000.0, l=1.5e-6, c=40e-12, parallel=True),
            ],
            sources=[Driven(port="rig")],
        )


def _split_cuts():
    """AK#1511's line-fed wire with its feed and two 50-ohm loads on one
    wire, which the knot engine cuts into pieces at 0.04, 0.31 and 0.77: the
    loads sit at the first and third cuts, on the NEW route here."""
    from test_multi_port_split_1511 import CASES, _b, _LineFed

    return _b(_LineFed, **CASES["k3"])


_INVENTED = {
    "invented": _LoadedLine,
    "two-on-one": _TwoOnOne,
    "junctions": _Junctions,
    "split-cuts": _split_cuts,
}


def _make(design):
    """A zero-argument builder factory for `design`."""
    if design in _INVENTED:
        return _INVENTED[design]
    return importlib.import_module(f"antennaknobs.designs.{design}").Builder


@pytest.fixture(scope="module")
def stub_exe(tmp_path_factory):
    """An executable that is never executed: the decks need none."""
    p = tmp_path_factory.mktemp("bin") / "nec5"
    p.write_text("#!/bin/sh\nexit 1\n")
    p.chmod(0o755)
    return str(p)


def _cards(deck, *kinds):
    return [ln for ln in deck.splitlines() if ln.split()[0] in kinds]


# ---------------------------------------------------------------------
# The decks, byte for byte
# ---------------------------------------------------------------------

# Every load card and EX card the route writes for `_LoadedLine` at 14 MHz.
# Wire "b" is tag 2: at=0.3 of 10 segments is knot 3, end 2 of segment 3. The
# trap is at c1's p1, tag 3's last segment, end 2. The finite-Q coil on "d"
# is no card: it stays a reducer port, driven in its own Y deck.
_LD = [
    "LD 0 2 3 2 1.500000E+02 0.000000E+00 0.000000E+00",
    "LD 1 3 6 2 0.000000E+00 2.000000E-06 6.000000E-11",
]
_Y_DECK_A = [
    "EX 0 1 5 2 1.000000E+00 0.000000E+00",
    "EX 0 5 5 2 1.000000E-20 0.000000E+00",
]
_Y_DECK_Q = [
    "EX 0 1 5 2 1.000000E-20 0.000000E+00",
    "EX 0 5 5 2 1.000000E+00 0.000000E+00",
]


def test_the_plain_loads_leave_y_and_become_ld_cards(stub_exe):
    eng = NEC5Engine(_LoadedLine(), nec5_exe=stub_exe)
    assert eng._use_reducer
    assert eng._real_port_names == ["a", "q"]
    assert [name for name, _br in eng._native_loads] == ["x", "trap"]
    assert eng._reducer.network.ports.keys() == {"rig", "a", "q"}
    y_decks = []
    eng._run = lambda deck: y_decks.append(deck) or _fail()
    with pytest.raises(_Stop):
        eng._compute_y_matrix(299.792458 / 14.0)
    (deck,) = y_decks  # stopped at the first; the second is built the same way
    assert _cards(deck, "LD")[-2:] == _LD
    assert _cards(deck, "EX") == _Y_DECK_A
    sources = [
        (i, 0, complex(1.0 if k == 1 else _PROBE_VOLTS), kn)
        for k, (i, kn) in enumerate(eng._port_attach.values())
    ]
    deck = eng.deck([14.0], sources=sources)
    assert _cards(deck, "LD")[-2:] == _LD
    assert _cards(deck, "EX") == _Y_DECK_Q


class _Stop(Exception):
    pass


def _fail():
    raise _Stop


def test_the_excitation_deck_probes_each_load_after_the_drives(stub_exe):
    """Drives first, in real-port order, so their rows keep their places;
    then one probe per stamped load, at the load's own knot."""
    eng = NEC5Engine(_LoadedLine(), nec5_exe=stub_exe)
    sources = eng._real_port_sources(np.array([2 - 1j, 0.5 + 0j]))
    deck = eng.deck([14.0], sources=sources)
    assert _cards(deck, "EX") == [
        "EX 0 1 5 2 2.000000E+00 -1.000000E+00",
        "EX 0 5 5 2 5.000000E-01 0.000000E+00",
        "EX 0 2 3 2 1.000000E-20 0.000000E+00",
        "EX 0 3 6 2 1.000000E-20 0.000000E+00",
    ]
    assert _cards(deck, "LD")[-2:] == _LD


def test_a_probe_never_stands_in_for_a_drive(stub_exe):
    """Probes are not drives: a network that resolves every real port to
    0 V still refuses, whatever loads it stamps."""
    from antennaknobs.engines.nec5 import NEC5Error

    eng = NEC5Engine(_LoadedLine(), nec5_exe=stub_exe)
    with pytest.raises(NEC5Error, match="every real port to 0 V"):
        eng._real_port_sources(np.zeros(2))


def test_the_switch_restores_the_old_route(stub_exe, monkeypatch):
    monkeypatch.setattr(_multiport, "NATIVE_LOADS", False)
    eng = NEC5Engine(_LoadedLine(), nec5_exe=stub_exe)
    assert eng._real_port_names == ["a", "x", "trap", "q"]
    assert eng._loads == [] and eng._native_loads == []
    deck = eng.deck([14.0], sources=eng._real_port_sources(np.ones(4)))
    assert not [c for c in _cards(deck, "LD") if c.split()[1] in ("0", "1")]
    assert len(_cards(deck, "EX")) == 4


def test_the_load_rows_are_read_from_the_probes(stub_exe):
    """Each row is ½·Re(Z_L)·|I|² of ITS probe's current, matched by tag and
    absolute segment; a printout whose rows sit on other segments refuses."""
    from conftest import nec5_source_rows

    from antennaknobs.engines.nec5 import NEC5Error

    eng = NEC5Engine(_LoadedLine(), nec5_exe=stub_exe)
    sources = eng._real_port_sources(np.array([1 + 0j, 0j + 0.2]))
    deck = eng.deck([14.0], sources=sources)
    amps = [0.1 + 0.02j, 0.03j, 0.004 - 0.001j, 0.002 + 0.0005j]
    text = nec5_source_rows(deck, lambda k, _v: amps[k])
    rows = eng._load_rows(text, sources, 14.0)
    omega = 2 * np.pi * 14e6
    trap = eng._native_loads[1][1]
    assert [lab for lab, _w in rows] == ["Load x", "Load trap"]
    assert rows[0][1] == pytest.approx(0.5 * 150.0 * abs(amps[2]) ** 2, rel=1e-4)
    zt = _multiport.load_impedance(trap, omega)
    assert rows[1][1] == pytest.approx(0.5 * zt.real * abs(amps[3]) ** 2, rel=1e-4)
    with pytest.raises(NEC5Error, match="do not match"):
        eng._load_rows(text, sources[:2] + sources[3:] + sources[2:3], 14.0)


def test_two_loads_on_one_knot_share_one_probe(stub_exe):
    """Two LD cards on one knot, ONE probe there (`_probe_knots`), and both
    rows read its current: in series, one current. Two EX cards on one knot
    would print two identical rows on the licensed binary and both drop-ins
    (measured 2026-12-22), so this is economy, not a refusal avoided."""
    eng = NEC5Engine(_TwoOnOne(), nec5_exe=stub_exe)
    assert [n for n, _b in eng._native_loads] == ["x", "trap", "x"]
    sources = eng._real_port_sources(np.array([1 + 0j, 0.2 + 0j]))
    deck = eng.deck([14.0], sources=sources)
    assert _cards(deck, "LD")[-3:] == [
        *_LD,
        "LD 0 2 3 2 0.000000E+00 1.000000E-06 0.000000E+00",
    ]
    assert _cards(deck, "EX")[2:] == [
        "EX 0 2 3 2 1.000000E-20 0.000000E+00",
        "EX 0 3 6 2 1.000000E-20 0.000000E+00",
    ]
    amps = [0.1 + 0.02j, 0.03j, 0.004 - 0.001j, 0.002 + 0.0005j]
    rows = eng._load_rows(nec5_source_rows(deck, lambda k, _v: amps[k]), sources, 14.0)
    assert [lab for lab, _w in rows] == ["Load x", "Load trap", "Load x"]
    assert rows[0][1] == pytest.approx(0.5 * 150.0 * abs(amps[2]) ** 2, rel=1e-4)
    assert rows[2][1] == 0.0  # a pure L burns nothing, at the same current


def test_vertex_loads_at_three_wire_junctions(stub_exe):
    """A load at a vertex p0 takes segment 1 end 1 of its wire, one at a
    vertex p1 its last segment end 2, as the native route spells them
    (#910); its probe sits on the same address."""
    eng = NEC5Engine(_Junctions(), nec5_exe=stub_exe)
    assert eng._real_port_names == ["a"]
    assert [n for n, _b in eng._native_loads] == ["base", "top"]
    deck = eng.deck([14.0], sources=eng._real_port_sources(np.array([1 + 0j])))
    assert _cards(deck, "LD")[-2:] == [
        "LD 0 4 1 1 4.000000E+01 0.000000E+00 0.000000E+00",
        "LD 1 4 6 2 3.000000E+03 1.500000E-06 4.000000E-11",
    ]
    assert _cards(deck, "EX") == [
        "EX 0 1 5 2 1.000000E+00 0.000000E+00",
        "EX 0 4 1 1 1.000000E-20 0.000000E+00",
        "EX 0 4 6 2 1.000000E-20 0.000000E+00",
    ]


def test_loads_at_split_wire_cuts_take_the_cuts_knots():
    """AK#1511's three-port wire on the NEW route: the feed stays the one
    real port, and each load is an LD at the p1 knot of its own piece, the
    first and the third cuts (pieces of 1, 3, 5 and 2 segments)."""
    eng = NEC5Engine(_split_cuts(), require_exe=False)
    assert eng._real_port_names == ["feed"]
    assert eng._port_attach == {"feed": (1, "p1")}
    deck = eng.deck([14.0], sources=eng._real_port_sources(np.array([1 + 0j])))
    assert _cards(deck, "LD")[-2:] == [
        "LD 0 1 1 2 5.000000E+01 0.000000E+00 0.000000E+00",
        "LD 0 3 5 2 5.000000E+01 0.000000E+00 0.000000E+00",
    ]
    assert _cards(deck, "EX") == [
        "EX 0 2 3 2 1.000000E+00 0.000000E+00",
        "EX 0 1 1 2 1.000000E-20 0.000000E+00",
        "EX 0 3 5 2 1.000000E-20 0.000000E+00",
    ]


def test_a_bare_ports_twin_measures_every_port(stub_exe, monkeypatch):
    """The station-deck writer measures the BARE antenna's Y at every real
    port and stamps the loads itself (`nec5_station._solver_y`). The twin's
    Y decks are the old route's, byte for byte, and making it leaves the
    engine's own decks as they were."""
    eng = NEC5Engine(_LoadedLine(), nec5_exe=stub_exe)
    before = eng.deck([14.0], sources=eng._real_port_sources(np.ones(2)))
    twin = eng._bare_ports()
    assert twin is not eng
    assert twin._real_port_names == ["a", "x", "trap", "q"]
    assert twin._loads == [] and twin._probe_knots == []
    assert eng._real_port_names == ["a", "q"]
    assert len(eng._loads) == 2
    assert twin._bare_ports() is twin
    assert eng.deck([14.0], sources=eng._real_port_sources(np.ones(2))) == before
    assert len(_cards(before, "LD")) == 3  # the copper, and the two loads

    Y = np.diag([1e-2, 2e-3, 3e-3, 4e-3]) + 1e-4j
    wl = 299.792458 / 14.0
    twin_decks = nec5_fake_y_runs(twin, Y)
    twin._compute_y_matrix(wl)
    monkeypatch.setattr(_multiport, "NATIVE_LOADS", False)
    old = NEC5Engine(_LoadedLine(), nec5_exe=stub_exe)
    old_decks = nec5_fake_y_runs(old, Y)
    old._compute_y_matrix(wl)
    assert len(twin_decks) == 4
    assert twin_decks == old_decks


def test_the_efhw_and_the_beverage_take_one_deck(stub_exe):
    """The catalog designs that gain, as on NEC-2 (`..._2133.py` pins the
    set): one real port each, the loads as LD cards."""
    for design, loads in (
        ("wire.efhw_autotransformer", ["load", "choke"]),
        ("wire.beverage", ["term"]),
    ):
        cls = importlib.import_module(f"antennaknobs.designs.{design}").Builder
        eng = NEC5Engine(cls(), nec5_exe=stub_exe)
        assert len(eng._real_port_names) == 1, design
        assert [n for n, _b in eng._native_loads] == loads


def test_a_wire_loss_short_of_the_loads_refuses():
    """Premise 3 is checked on every run: a WIRE LOSS short of the stamped
    rows by more than the printout's rounding refuses by name, where it would
    have clamped "Wire loss" to 0 and overstated the efficiency."""
    rows = [("Load x", 1.0e-3), ("Load trap", 2.0e-4)]
    _check_wire_loss_counts_loads(1.3e-3, rows)  # copper on top: fine
    _check_wire_loss_counts_loads(1.2e-3, rows)  # lossless copper: fine
    # The rounding allowance: 2 * (5e-5 * P_wire + 1e-4 * sum of rows).
    _check_wire_loss_counts_loads(1.2e-3 * (1 - 2.9e-4), rows)
    with pytest.raises(NEC5LoadLossNotCounted, match="not counting lumped-load"):
        _check_wire_loss_counts_loads(1.2e-3 * (1 - 3.1e-4), rows)
    with pytest.raises(NEC5LoadLossNotCounted):
        _check_wire_loss_counts_loads(1.0e-4, rows)
    _check_wire_loss_counts_loads(0.0, [])


@pytest.mark.antenna_computation_check
def test_a_binary_that_leaves_ld_loss_out_refuses(monkeypatch):
    """The drop-in's printout with its WIRE LOSS line rewritten to the
    copper's alone, as a binary that did not count LD loss would print."""
    import re

    eng = _dropin()(_LoadedLine())
    run = eng._run

    def no_ld_loss(deck):
        return re.sub(
            r"(WIRE LOSS\s*=\s*)\S+", lambda m: m.group(1) + "1.0000E-09", run(deck)
        )

    monkeypatch.setattr(eng, "_run", no_ld_loss)
    with pytest.raises(NEC5LoadLossNotCounted):
        eng.solve_snapshot()


def test_vertex_ports_add_no_catalog_design():
    """NEC-5 addresses vertex ports too, and still gains on exactly the two
    designs NEC-2 does (`test_the_catalog_designs_that_gain`)."""
    import pkgutil

    import antennaknobs.designs as pkg
    from antennaknobs.engines.nec5 import _network_needs_reducer

    gain = {}
    for m in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + "."):
        if m.ispkg:
            continue
        try:
            net = importlib.import_module(m.name).Builder().build_network()
        except Exception:  # noqa: BLE001 — capability probe over the catalog
            continue
        if net is None or not _network_needs_reducer(net):
            continue
        native = _multiport.split_native_loads(net, (PortOnWire, PortAtVertex))[1]
        if native:
            gain[m.name.removeprefix("antennaknobs.designs.")] = sorted(
                n for n, _b in native
            )
    assert gain == {
        "wire.beverage": ["term"],
        "wire.efhw_autotransformer": ["choke", "load"],
    }


# ---------------------------------------------------------------------
# The answer, through a printout
# ---------------------------------------------------------------------

# Five significant figures: a printed number is good to half a unit in its
# fifth figure, at worst 5e-5 of itself.
_FIGURE = 5e-5


def _routes(make, factory, monkeypatch):
    out, gains = {}, {}
    for native in (True, False):
        monkeypatch.setattr(_multiport, "NATIVE_LOADS", native)
        eng = make(factory())
        z = complex(np.atleast_1d(eng.impedance())[0])
        runs = len(eng.io_runs)
        eng.solve_snapshot()
        out[native] = (z, runs, eng._excited_efficiency, eng._excited_power_budget)
        gains[native] = eng.gain_grid([30.0, 55.0, 80.0], [0.0, 90.0])[0]
    # Gain is per SOURCE watt on both routes (`_to_source_gain`): the old
    # route's structure input counts the power its load ports take back out,
    # the new route's does not, and the loads burn it inside the structure.
    # The printout gives gain to 0.01 dB.
    np.testing.assert_allclose(gains[True], gains[False], rtol=0, atol=0.02)
    return out[True], out[False]


def _assert_same_answer(new, old):
    """The bounds `test_native_ld_reducer_route_2133.py` derives for a
    five-figure printout: Z 2e-4 (Y entries combined through the Schur
    complement), a load row 3e-4, Wire loss from the printed loss line less
    the rows, efficiency 1e-4. `_routes` holds the gain."""
    (z_new, runs_new, eff_new, rows_new), (z_old, runs_old, eff_old, rows_old) = (
        new,
        old,
    )
    assert runs_new < runs_old
    assert abs(z_new - z_old) / abs(z_old) < 2e-4, (z_new, z_old)
    # The same rows. Not always in the same order: the stamped loads' rows
    # follow the reducer's (`fold_wire_loss`), as on NEC-2 since AK#2133.
    assert sorted(lab for lab, _w in rows_new) == sorted(lab for lab, _w in rows_old)
    assert rows_new[-1][0] == "Wire loss"
    # Per label, in order: two loads on one port are two rows with ONE label
    # ("Load x" twice), so a dict would compare only the last of them.
    n, o = _by_label(rows_new), _by_label(rows_old)
    loads = [lab for lab in o if lab.startswith("Load ")]
    assert any(w > 0.0 for lab in loads for w in o[lab])
    for lab in loads:
        assert len(n[lab]) == len(o[lab]), lab
        for wn, wo in zip(n[lab], o[lab], strict=True):
            assert wn == pytest.approx(wo, rel=3e-4, abs=1e-15), lab
    # The printed loss line (5e-5 of all it holds) less the rows (3e-4 of
    # theirs), against the old route's printed line (5e-5 of the wire loss),
    # in watts, so a lossless conductor (a "Wire loss" of 0) is no special
    # case.
    p_loads = sum(w for lab in loads for w in o[lab])
    (w_new,), (w_old,) = n["Wire loss"], o["Wire loss"]
    total = w_old + p_loads
    bound = _FIGURE * total + 3e-4 * p_loads + _FIGURE * w_old
    assert abs(w_new - w_old) <= bound, (n, o)
    assert eff_new == pytest.approx(eff_old, rel=1e-4)


_CATALOG = ["wire.efhw_autotransformer", "wire.beverage"]
_DESIGNS = [*_CATALOG, *_INVENTED]


def _by_label(rows):
    out = {}
    for lab, w in rows:
        out.setdefault(lab, []).append(w)
    return out


def _dropin():
    assert DROPIN.is_file(), f"{DROPIN} missing: momwire launchers not installed"
    return lambda b: NEC5Engine(b, nec5_exe=str(DROPIN))


@pytest.mark.antenna_computation_check
@pytest.mark.parametrize("design", _DESIGNS)
def test_the_nec5_dialect_gives_the_same_answer_in_fewer_decks(design, monkeypatch):
    """New route against old on momwire's NEC-5 drop-in (razor2p, NEC-5's
    formulation twin): the deck AK now writes, solved through the nec5
    dialect, gives the reducer's answer. The catalog designs take one deck
    per frequency."""
    new, old = _routes(_dropin(), _make(design), monkeypatch)
    if design in _CATALOG:
        assert new[1] == 1
    _assert_same_answer(new, old)


@pytest.mark.antenna_computation_check
def test_a_probe_at_a_loaded_knot_moves_nothing():
    """Premise 2: the excitation deck with and without its probes prints the
    same segment currents, to the printout's figures."""
    eng = _dropin()(_LoadedLine())
    state = _multiport.reduced_state(eng, 14.0)
    with_probes = eng._real_port_sources(state.V)
    without = with_probes[: -len(eng._probe_knots)]
    a, b = (
        eng._parse_wire_currents(eng._run(eng.deck([14.0], sources=s)))[0]
        for s in (with_probes, without)
    )
    assert a.keys() == b.keys()
    scale = max(abs(c) for cur in b.values() for c in cur)
    for tag in b:
        np.testing.assert_allclose(a[tag], b[tag], rtol=0, atol=_FIGURE * scale)


@needs_nec5
@pytest.mark.antenna_computation_check
@pytest.mark.parametrize("design", _DESIGNS)
def test_the_licensed_binary_gives_the_same_answer_in_fewer_decks(design, monkeypatch):
    """The issue's gate, on the licensed binary: it holds all three premises
    as a black box, and one deck per frequency on the catalog designs. Skips
    without `$NEC5_EXE`."""
    exe = find_nec5()
    new, old = _routes(
        lambda b: NEC5Engine(b, nec5_exe=exe), _make(design), monkeypatch
    )
    if design in _CATALOG:
        assert new[1] == 1
    _assert_same_answer(new, old)
