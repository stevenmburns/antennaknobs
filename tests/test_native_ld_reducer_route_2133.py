"""AK#2133: plain loads are LD cards on the multiport-Y route, not ports.

When a network needs the multiport-Y route (a line, a transformer, a virtual
node, ...), the NEC wrappers made every `PortOnWire` a real port, including a
port whose only branch is a plain `Load`. Each real port costs one structure
deck per frequency for its column of Y. A load that connects to nothing else
is a two-terminal impedance in series with the wire, which is what an LD card
is, so it is now written as one in every deck and its port is dropped
(`_multiport.split_native_loads`). `wire.efhw_autotransformer` goes from three
decks per frequency to one, `wire.beverage` from two to one.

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
  * through a printout (the momwire drop-ins standing in for NEC-2, NEC-4.2
    and NEC-5), five significant figures per Y entry bound the agreement:
    measured 1.0e-5 to 4.5e-5 (dev mode, momwire 18cc9f63).

THE BUDGET. PyNEC itemizes each stamped load as before, under the reducer's
own label (``Load <port>``), from its segment current. The deck engines read
the loss of an LD card in the deck's own loss line, as their native route
does, so on NEC-2, NEC-4.2 and NEC-5 the load's row folds into "Wire loss";
the efficiency is unchanged (gated below on the drop-ins).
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

ROOT = Path(__file__).resolve().parents[1]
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


def test_nec5_writes_the_loads_as_ld_cards_and_drives_one_port(stub_exe, monkeypatch):
    from antennaknobs.engines.nec5 import NEC5Engine

    eng = NEC5Engine(_efhw()(), nec5_exe=stub_exe)
    assert eng._real_port_names == ["ant"]
    assert sorted(br.port for _i, _k, br in eng._loads) == ["choke", "load"]
    deck = eng.deck([eng.builder.freq], sources=eng._real_port_sources([1.0]))
    lds = [ln for ln in deck.splitlines() if ln.split()[0] == "LD" and ln[3] in "01"]
    assert len(lds) == 2, deck
    assert sum(ln.startswith("EX ") for ln in deck.splitlines()) == 1

    # Each LD sits on the knot the old route drove that port at.
    on_knot = {br.port: (i, k) for i, k, br in eng._loads}

    monkeypatch.setattr(_multiport, "NATIVE_LOADS", False)
    old = NEC5Engine(_efhw()(), nec5_exe=stub_exe)
    assert old._real_port_names == ["ant", "load", "choke"]
    assert old._loads == []
    assert on_knot == {n: old._port_attach[n] for n in ("load", "choke")}


@pytest.mark.parametrize("engine", ["nec5", "nec2", "pynec"])
def test_a_bare_ports_twin_measures_every_port(stub_exe, engine):
    """The station-deck writer measures the BARE antenna's Y at every real
    port and stamps the loads itself (`nec5_station._solver_y`), so an engine
    that stamps them as LD cards hands it a twin that does not, and stays as
    it was."""
    if engine == "nec5":
        from antennaknobs.engines.nec5 import NEC5Engine

        eng = NEC5Engine(_efhw()(), nec5_exe=stub_exe)
    elif engine == "nec2":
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


def _dropin(engine, monkeypatch):
    if engine == "nec5":
        from antennaknobs.engines.nec5 import NEC5Engine

        launcher = BIN / "momwire-nec5-bs2"
        if not launcher.is_file():
            pytest.skip(f"{launcher.name} is not installed")
        monkeypatch.setenv("MOMWIRE_NEC5_LAUNCHER", str(launcher))
        shim = str(ROOT / ".github" / "scripts" / "nec5_dropin_shim.sh")
        return lambda b: NEC5Engine(b, nec5_exe=shim)
    name = {"nec2": "momwire-nec2c-bs2", "nec42": "momwire-nec42-bs2"}[engine]
    if not (BIN / name).is_file():
        pytest.skip(f"{name} is not installed")
    if engine == "nec2":
        from antennaknobs.engines.nec2 import NEC2Engine

        return lambda b: NEC2Engine(b, ground=None, nec2_exe=str(BIN / name))
    from antennaknobs.engines.nec42 import NEC42Engine

    return lambda b: NEC42Engine(b, ground=None, nec42_exe=str(BIN / name))


@pytest.mark.antenna_computation_check
@pytest.mark.parametrize("engine", ["nec2", "nec42", "nec5"])
def test_a_deck_engine_gives_the_same_z_in_fewer_decks(engine, monkeypatch):
    """One deck per frequency where there were three, and the same Z to the
    printout's precision. Five significant figures put up to 5e-5 relative
    on each Y entry, and the old route combines nine of them through the
    Schur complement; measured 1.0e-5 to 4.5e-5. The bound 2e-4 is four
    roundings' worth, and an order under anything that moves the answer."""
    make = _dropin(engine, monkeypatch)
    out = {}
    for native in (True, False):
        monkeypatch.setattr(_multiport, "NATIVE_LOADS", native)
        eng = make(_efhw()())
        z = complex(np.atleast_1d(eng.impedance())[0])
        runs = len(eng.io_runs)
        eng.solve_snapshot()
        rows = dict(eng._excited_power_budget)
        out[native] = (z, runs, eng._excited_efficiency, rows)
    (z_new, runs_new, eff_new, rows_new) = out[True]
    (z_old, runs_old, eff_old, rows_old) = out[False]
    assert (runs_new, runs_old) == (1, 3)
    assert abs(z_new - z_old) / abs(z_old) < 2e-4, (z_new, z_old)
    # The budget: the loads' rows fold into the deck's own loss line, as on
    # the native route, and the efficiency does not move (measured 6e-6).
    assert "Load choke" in rows_old and "Load choke" not in rows_new
    folded = rows_old["Wire loss"] + rows_old["Load choke"] + rows_old["Load load"]
    assert rows_new["Wire loss"] == pytest.approx(folded, rel=1e-3)
    assert eff_new == pytest.approx(eff_old, rel=1e-4)
