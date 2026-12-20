"""AK#2133: plain loads are LD cards on the multiport-Y route, not ports.

When a network needs the multiport-Y route (a line, a transformer, a virtual
node, ...), the NEC wrappers made every `PortOnWire` a real port, including a
port whose only branch is a plain `Load`. Each real port costs one structure
deck per frequency for its column of Y. A load that connects to nothing else
is a two-terminal impedance in series with the wire, which is what an LD card
is, so NEC-2, NEC-4.2 and PyNEC now write it as one in every deck and drop its
port (`_multiport.split_native_loads`). `wire.efhw_autotransformer` goes from
three decks per frequency to one, `wire.beverage` from two to one.

NOT NEC-5. Its LD would sit on a knot, and its printout carries no current at
a knot that has no source (the Wire Currents table is segment centres, which a
tent basis cannot interpolate to a knot, AK#1629), so the load's own budget
row could not be read back. NEC-5 keeps the old route, its decks byte-
identical to main; a probe EX at each load knot is the follow-up.

THE ANSWER MUST NOT MOVE, AND HOW FAR IT DOES. The reducer's Schur complement
over a loaded port is exactly the solve NEC does with the load in its matrix,
so the two routes agree to roundoff, with one exception that is NEC's own:

  * a frequency-INDEPENDENT load (R, or a fixed z) agrees to 2e-12 on PyNEC;
  * a REACTIVE leg (L or C) does not quite: nec2++ evaluates an LD card's
    reactance at an omega 1.4551e-5 above the 2*pi*f the reducer uses
    (fitted on a pure L, it predicts a pure C to 4e-10). So the reducer's
    answer moves by that much in the load's reactance (|dZ|/|Z| 1.0e-5 to
    1.9e-5 on the EFHW). With the reducer's L and C scaled by that factor,
    the two routes agree to 4e-10. The new route is the one a NEC deck with
    the same LD card gives, which is what the native route already does;
  * through a printout (the momwire drop-ins standing in for NEC-2 and
    NEC-4.2), five significant figures per Y entry bound the agreement:
    measured 4.1e-5 and 4.4e-5 (dev mode, momwire 18cc9f63).

THE BUDGET. Every stamped load keeps its ``Load <port>`` row, under the
reducer's own label. PyNEC reads it from its segment current; NEC-2 and
NEC-4.2 from the printout's current at the LD's segment centre, and subtract
it from the STRUCTURE LOSS line, so "Wire loss" stays wire loss and the
efficiency does not move. P = 0.5 Re(Z_L) |I|^2 with peak phasors
(`_multiport.lumped_load_power`, momwire#2457's convention).
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

import antennaknobs.web.server  # noqa: F401 — resolves the adapter import cycle
from antennaknobs.engines import _multiport
from antennaknobs.network import (
    TL,
    Driven,
    Load,
    Network,
    PortAtVertex,
    PortOnWire,
    PortOnWireFloating,
    PortVirtual,
)

pytestmark = pytest.mark.filterwarnings("ignore")

BIN = Path(sys.executable).parent
_HAVE_PYNEC = importlib.util.find_spec("PyNEC") is not None
needs_pynec = pytest.mark.skipif(not _HAVE_PYNEC, reason="PyNEC is not installed")

# nec2++'s LD reactance runs at omega * (1 + this), measured (module docstring).
NEC2PP_LD_OMEGA = 1.4551e-5


def _net(branches, ports, sources=None):
    return Network(
        ports=ports,
        branches=branches,
        sources=sources or [Driven(port="rig", voltage=1 + 0j)],
    )


def _base_ports(**extra):
    return {"rig": PortVirtual("rig"), "ant": PortOnWire("ant"), **extra}


def _stamped(net, addressable=(PortOnWire,)):
    return [name for name, _br in _multiport.split_native_loads(net, addressable)[1]]


# ---------------------------------------------------------------------
# Which loads are stamped
# ---------------------------------------------------------------------


def test_an_isolated_plain_load_is_stamped_and_leaves_the_reducer():
    load = Load("choke", r=1000.0, l=1e-5, c=1e-10, parallel=True)
    net = _net(
        [TL("rig", "ant", z0=50.0, length=3.0), load],
        _base_ports(choke=PortOnWire("choke")),
    )
    reduced, native = _multiport.split_native_loads(net)
    assert native == [("choke", load)]
    assert "choke" not in reduced.ports
    assert load not in reduced.branches
    assert len(reduced.branch_paths) == len(reduced.branches)
    # The engine's own network is untouched.
    assert "choke" in net.ports and load in net.branches


@pytest.mark.parametrize(
    "why, branches, ports, sources",
    [
        (
            "another branch touches its port",
            [TL("rig", "ant", z0=50.0, length=3.0), Load("ant", r=10.0)],
            _base_ports(),
            None,
        ),
        (
            "a source drives its port",
            [TL("rig", "ant", z0=50.0, length=3.0), Load("feed", r=10.0)],
            _base_ports(feed=PortOnWire("feed")),
            [Driven(port="rig"), Driven(port="feed")],
        ),
        (
            "finite Q moves R with frequency",
            [TL("rig", "ant", z0=50.0, length=3.0), Load("x", l=1e-6, ql=200.0)],
            _base_ports(x=PortOnWire("x")),
            None,
        ),
        (
            "a series C = 0 is an open to the reducer, absent to NEC",
            [TL("rig", "ant", z0=50.0, length=3.0), Load("x", r=5.0, c=0.0)],
            _base_ports(x=PortOnWire("x")),
            None,
        ),
        (
            "z = 0 is no element at all",
            [TL("rig", "ant", z0=50.0, length=3.0), Load("x", z=0j)],
            _base_ports(x=PortOnWire("x")),
            None,
        ),
        (
            "a distributed gap has no single LD segment",
            [TL("rig", "ant", z0=50.0, length=3.0), Load("x", r=5.0)],
            _base_ports(x=PortOnWire("x", distributed=True)),
            None,
        ),
    ],
)
def test_a_load_stays_the_reducers_when(why, branches, ports, sources):
    assert _stamped(_net(branches, ports, sources)) == [], why


def test_a_floating_gap_load_stays_the_reducers():
    net = _net(
        [TL("rig", "ant", z0=50.0, length=3.0), Load("f.p", r=5.0)],
        _base_ports(f=PortOnWireFloating("f")),
    )
    assert _stamped(net) == []


def test_two_loads_on_one_port_stack_as_two_cards():
    """The reducer puts co-located loads in series in one termination; NEC
    adds LD cards on one segment in series. Both are stamped, or neither."""
    a, b = Load("x", r=5.0), Load("x", l=1e-6)
    net = _net(
        [TL("rig", "ant", z0=50.0, length=3.0), a, b], _base_ports(x=PortOnWire("x"))
    )
    assert _multiport.split_native_loads(net)[1] == [("x", a), ("x", b)]
    bad = _net(
        [TL("rig", "ant", z0=50.0, length=3.0), a, Load("x", l=1e-6, ql=100.0)],
        _base_ports(x=PortOnWire("x")),
    )
    assert _stamped(bad) == []


def test_a_vertex_load_is_stamped_only_where_the_engine_can_address_it():
    """NEC-5 writes an LD at a vertex knot (#910); NEC-2 and PyNEC have no
    vertex port at all."""
    net = _net(
        [TL("rig", "ant", z0=50.0, length=3.0), Load("v", r=5.0)],
        _base_ports(v=PortAtVertex("arm", "p0")),
    )
    assert _stamped(net) == []
    assert _stamped(net, (PortOnWire, PortAtVertex)) == ["v"]


def test_no_split_that_would_leave_no_real_port():
    net = _net(
        [TL("rig", "mid", z0=50.0, length=3.0), Load("x", r=5.0)],
        {"rig": PortVirtual("rig"), "mid": PortVirtual("mid"), "x": PortOnWire("x")},
    )
    assert _stamped(net) == []


def test_the_switch_restores_the_old_route(monkeypatch):
    net = _net(
        [TL("rig", "ant", z0=50.0, length=3.0), Load("x", r=5.0)],
        _base_ports(x=PortOnWire("x")),
    )
    monkeypatch.setattr(_multiport, "NATIVE_LOADS", False)
    assert _multiport.split_native_loads(net) == (net, [])


def test_the_catalog_designs_that_gain():
    """Pinned, so the set cannot drift unseen in either direction."""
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
        native = _multiport.split_native_loads(net)[1]
        if native:
            gain[m.name.removeprefix("antennaknobs.designs.")] = sorted(
                n for n, _b in native
            )
    assert gain == {
        "wire.beverage": ["term"],
        "wire.efhw_autotransformer": ["choke", "load"],
    }


# ---------------------------------------------------------------------
# The decks
# ---------------------------------------------------------------------


@pytest.fixture(scope="module")
def stub_exe(tmp_path_factory):
    """An executable that is never executed: the engines resolve a binary
    before they resolve the network, and the decks need none."""
    p = tmp_path_factory.mktemp("bin") / "nec"
    p.write_text("#!/bin/sh\nexit 1\n")
    p.chmod(0o755)
    return str(p)


def _efhw():
    from antennaknobs.designs.wire.efhw_autotransformer import Builder

    return Builder


def test_nec5_keeps_the_old_route_for_want_of_a_knot_current(stub_exe):
    """NEC-5 does NOT stamp (module docstring): an LD on a knot would leave
    the load's budget row unreadable, because NEC-5 prints no current at a
    knot without a source (AK#1629). So its ports, its reducer and its decks
    are main's: every port a Y column, no LD 0 / LD 1 card, a probe EX at
    each undriven port."""
    from antennaknobs.engines.nec5 import _PROBE_VOLTS, NEC5Engine

    eng = NEC5Engine(_efhw()(), nec5_exe=stub_exe)
    assert eng._use_reducer
    assert eng._real_port_names == ["ant", "load", "choke"]
    assert eng._loads == []
    assert not hasattr(eng, "_bare_ports")
    att = [eng._port_attach[n] for n in eng._real_port_names]
    src = [
        (i, 0, complex(1.0 if k == 0 else _PROBE_VOLTS), kn)
        for k, (i, kn) in enumerate(att)
    ]
    deck = eng.deck([eng.builder.freq], sources=src)
    cards = [ln.split()[:2] for ln in deck.splitlines()]
    assert ["LD", "0"] not in cards and ["LD", "1"] not in cards, deck
    assert sum(c[0] == "EX" for c in cards) == 3


@pytest.mark.parametrize("engine", ["nec2", "pynec"])
def test_a_bare_ports_twin_measures_every_port(stub_exe, engine):
    """The station-deck writer measures the BARE antenna's Y at every real
    port and stamps the loads itself (`nec5_station._solver_y`), so an engine
    that stamps them as LD cards hands it a twin that does not, and stays as
    it was."""
    if engine == "nec2":
        from antennaknobs.engines.nec2 import NEC2Engine

        eng = NEC2Engine(_efhw()(), ground=None, nec2_exe=stub_exe)
    else:
        if not _HAVE_PYNEC:
            pytest.skip("PyNEC is not installed")
        from antennaknobs.engines.pynec import PyNECEngine

        eng = PyNECEngine(_efhw()(), ground=None)
    twin = eng._bare_ports()
    assert twin is not eng
    assert twin._real_port_names == ["ant", "load", "choke"]
    assert eng._real_port_names == ["ant"]
    assert twin._bare_ports() is twin


@pytest.mark.parametrize("engine", ["nec2", "nec42"])
def test_the_nec2_family_writes_the_loads_as_ld_cards(stub_exe, engine, monkeypatch):
    if engine == "nec2":
        from antennaknobs.engines.nec2 import NEC2Engine as cls

        kw = {"nec2_exe": stub_exe}
    else:
        from antennaknobs.engines.nec42 import NEC42Engine as cls

        kw = {"nec42_exe": stub_exe}
    eng = cls(_efhw()(), ground=None, **kw)
    assert eng._use_reducer
    assert eng._real_port_names == ["ant"]
    deck = eng.deck(eng.builder.freq, sources=[(1, 1, 1 + 0j)])
    # LD 0 / LD 1 are the loads; LD 5 is the wire material, on both routes.
    loads = [
        ln for ln in deck.splitlines() if ln.split()[:2] in (["LD", "0"], ["LD", "1"])
    ]
    assert len(loads) == 2, deck

    monkeypatch.setattr(_multiport, "NATIVE_LOADS", False)
    old = cls(_efhw()(), ground=None, **kw)
    assert old._real_port_names == ["ant", "load", "choke"]
    deck = old.deck(old.builder.freq, sources=[(1, 1, 1 + 0j)])
    assert not [
        ln for ln in deck.splitlines() if ln.split()[:2] in (["LD", "0"], ["LD", "1"])
    ], deck


# ---------------------------------------------------------------------
# The answer, on PyNEC
# ---------------------------------------------------------------------


def _with_loads(base, swap):
    class B(base):
        def build_network(self):
            net = super().build_network()
            net.branches = [swap(b) if isinstance(b, Load) else b for b in net.branches]
            return net

    return B


def _pynec_z(cls, native, monkeypatch):
    from antennaknobs.engines.pynec import PyNECEngine

    monkeypatch.setattr(_multiport, "NATIVE_LOADS", native)
    eng = PyNECEngine(cls(), ground=None)
    return eng, complex(eng.impedance()[0])


@needs_pynec
@pytest.mark.parametrize(
    "swap",
    [lambda b: Load(b.port, r=300.0), lambda b: Load(b.port, z=300 - 200j)],
    ids=["R", "z"],
)
def test_a_frequency_independent_load_gives_the_same_z_to_roundoff(swap, monkeypatch):
    """Measured 1.9e-12 (R) and 1.0e-12 (z): the Schur complement is the
    solve. The bound is three orders above that and seven below any effect."""
    cls = _with_loads(_efhw(), swap)
    new, z_new = _pynec_z(cls, True, monkeypatch)
    old, z_old = _pynec_z(cls, False, monkeypatch)
    assert new._real_port_names == ["ant"]
    assert old._real_port_names == ["ant", "load", "choke"]
    assert abs(z_new - z_old) / abs(z_old) < 1e-9, (z_new, z_old)


def _scaled(b):
    """`b` with omega * (1 + NEC2PP_LD_OMEGA) folded into its L and C."""
    s = 1.0 + NEC2PP_LD_OMEGA
    return Load(
        b.port,
        r=b.r,
        l=None if b.l is None else b.l * s,
        c=None if b.c is None else b.c * s,
        parallel=b.parallel,
    )


@pytest.mark.antenna_computation_check
@needs_pynec
def test_the_efhw_loads_agree_once_necs_reactance_omega_is_named(monkeypatch):
    """The design's own loads, a series C and a parallel RLC. Unscaled the
    routes differ by 1.9e-5 of Z (nec2++'s LD reactance omega); with the
    reducer's L and C scaled by it, by 3e-10 (measured). The bound 1e-8 is
    thirty times that and three orders under the unscaled difference, so it
    fails if the factor is wrong and passes only if it is the whole story."""
    _new, z_new = _pynec_z(_efhw(), True, monkeypatch)
    _old, z_old = _pynec_z(_efhw(), False, monkeypatch)
    raw = abs(z_new - z_old) / abs(z_old)
    assert 5e-6 < raw < 3e-5, raw
    _o, z_fit = _pynec_z(_with_loads(_efhw(), _scaled), False, monkeypatch)
    assert abs(z_new - z_fit) / abs(z_fit) < 1e-8, (z_new, z_fit)


@pytest.mark.antenna_computation_check
@needs_pynec
def test_pynec_still_itemizes_each_stamped_load(monkeypatch):
    """Same rows, same labels, same order; the efficiency agrees to the
    reactance-omega difference above (measured 6.7e-6 on the EFHW)."""
    from antennaknobs.engines.pynec import PyNECEngine

    out = {}
    for native in (False, True):
        monkeypatch.setattr(_multiport, "NATIVE_LOADS", native)
        eng = PyNECEngine(_efhw()(), ground=None)
        eng.current_distribution()
        out[native] = (eng._excited_efficiency, list(eng._excited_power_budget))
    (eff_o, rows_o), (eff_n, rows_n) = out[False], out[True]
    assert [label for label, _w in rows_n] == [label for label, _w in rows_o]
    assert "Load choke" in [label for label, _w in rows_n]
    for (label, w_n), (_l, w_o) in zip(rows_n, rows_o, strict=True):
        assert w_n == pytest.approx(w_o, rel=1e-4, abs=1e-12), label
    assert eff_n == pytest.approx(eff_o, rel=3e-5)


# ---------------------------------------------------------------------
# The answer, through a printout (momwire's drop-ins)
# ---------------------------------------------------------------------


def _dropin(engine):
    name = {"nec2": "momwire-nec2c-bs2", "nec42": "momwire-nec42-bs2"}[engine]
    if not (BIN / name).is_file():
        pytest.skip(f"{name} is not installed")
    if engine == "nec2":
        from antennaknobs.engines.nec2 import NEC2Engine

        return lambda b: NEC2Engine(b, ground=None, nec2_exe=str(BIN / name))
    from antennaknobs.engines.nec42 import NEC42Engine

    return lambda b: NEC42Engine(b, ground=None, nec42_exe=str(BIN / name))


# Five significant figures: a printed number is good to half a unit in its
# fifth figure, at worst 5e-5 of itself (a leading 1).
_FIGURE = 5e-5


@pytest.mark.antenna_computation_check
@pytest.mark.parametrize("design", ["wire.efhw_autotransformer", "wire.beverage"])
@pytest.mark.parametrize("engine", ["nec2", "nec42"])
def test_a_deck_engine_gives_the_same_answer_in_fewer_decks(
    engine, design, monkeypatch
):
    """Fewer decks per frequency, and the same Z and budget to the printout's
    precision, on momwire's NEC-2 / NEC-4.2 drop-ins.

    Z: five figures put up to 5e-5 on each Y entry, and the old route combines
    up to nine of them through the Schur complement; measured 4.1e-5 / 4.4e-5
    on the EFHW, 8e-6 / 4.0e-5 on the beverage. The bound 2e-4 is four
    roundings' worth, and an order under anything that moves the answer.

    A ``Load <port>`` row: the new one is |I|^2 of a printed current, good to
    2 * 5e-5; the old one is the reducer's, from a Y of printed entries, which
    the Z bound above already prices at 2e-4. So 3e-4 (measured at most
    4.3e-5).

    "Wire loss": the printed loss line (5e-5 of itself) less the load rows
    (3e-4 of theirs), against the old route's printed line (5e-5 of the wire
    loss). Relative to the wire loss that is derived per design below:
    1.4e-3 on the EFHW, whose choke burns four times the wire's loss (measured
    1.1e-4), 4e-4 on the beverage (measured 8e-5)."""
    make = _dropin(engine)
    cls = importlib.import_module(f"antennaknobs.designs.{design}").Builder
    out = {}
    for native in (True, False):
        monkeypatch.setattr(_multiport, "NATIVE_LOADS", native)
        eng = make(cls())
        z = complex(np.atleast_1d(eng.impedance())[0])
        runs = len(eng.io_runs)
        eng.solve_snapshot()
        out[native] = (z, runs, eng._excited_efficiency, eng._excited_power_budget)
    (z_new, runs_new, eff_new, rows_new) = out[True]
    (z_old, runs_old, eff_old, rows_old) = out[False]
    assert runs_new == 1 and runs_old > 1
    assert abs(z_new - z_old) / abs(z_old) < 2e-4, (z_new, z_old)
    # Same rows, same labels, same order.
    assert [lab for lab, _w in rows_new] == [lab for lab, _w in rows_old]
    new, old = dict(rows_new), dict(rows_old)
    loads = [lab for lab in old if lab.startswith("Load ")]
    assert loads
    for lab in loads:
        assert new[lab] == pytest.approx(old[lab], rel=3e-4, abs=1e-15), lab
    p_loads = sum(old[lab] for lab in loads)
    total = old["Wire loss"] + p_loads
    bound = (_FIGURE * total + 3e-4 * p_loads) / old["Wire loss"] + _FIGURE
    assert new["Wire loss"] == pytest.approx(old["Wire loss"], rel=bound)
    assert eff_new == pytest.approx(eff_old, rel=1e-4)
