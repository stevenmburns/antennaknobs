"""razor2p refuses a distributed (finite-gap) port, with NEC-5's sentence.

Licensed NEC-5 refuses `PortOnWire(distributed=True)` by name
(antennaknobs#1410). razor2p is NEC-5's twin in what it can do, so it refuses
the same port with the same sentence instead of spreading sub-feeds at segment
centres and snapping each to a knot (`scratch/razor2p-odd-feed/README.md`).
Three catalog designs carry such a port: `wire.sterba_bl`, `wire.sterba_tl`
and `wire.zepp`. bs2 and every other solver are unchanged.
"""

from __future__ import annotations

import pytest

import antennaknobs.engines.momwire as mw
import antennaknobs.web.examples  # noqa: F401 — import for registration order
from antennaknobs.engines.momwire import MomwireEngine
from antennaknobs.engines.nec5 import DISTRIBUTED_PORT_REFUSAL
from antennaknobs.momwire_bases import resolve
from antennaknobs.web import adapter
from antennaknobs.web.examples import REGISTRY

DISTRIBUTED_DESIGNS = ("wire.sterba_tl", "wire.zepp")


def _builder(name):
    return getattr(REGISTRY[name], "builder_cls")()


def _engine(name, basis):
    _roster, solver, bound = resolve(basis)
    return MomwireEngine(_builder(name), solver=solver, solver_kwargs=dict(bound))


@pytest.mark.parametrize("name", DISTRIBUTED_DESIGNS)
def test_razor2p_refuses_a_distributed_port_with_the_nec5_sentence(name):
    with pytest.raises(NotImplementedError) as exc:
        _engine(name, "razor2p")
    msg = str(exc.value)
    assert DISTRIBUTED_PORT_REFUSAL in msg, msg
    assert "razor2p" in msg, msg
    # The port is named: its name is the one the design gave it.
    ports = [
        n
        for n, p in _builder(name).build_network().ports.items()
        if getattr(p, "distributed", False)
    ]
    assert ports and all(repr(n) in msg for n in ports), (ports, msg)


@pytest.mark.parametrize("name", DISTRIBUTED_DESIGNS)
def test_bs2_still_serves_the_distributed_port(name):
    z = _engine(name, "bs2").impedance()
    assert z is not None and z == z


def test_the_sentence_is_the_nec5_engines_one_constant():
    assert "finite-gap port" in DISTRIBUTED_PORT_REFUSAL
    assert (
        adapter._WRAPPER_PORT_SCOPE["distributed_ports"]["nec5"][1]
        == "a port is " + DISTRIBUTED_PORT_REFUSAL
    )


@pytest.mark.parametrize("name", [*DISTRIBUTED_DESIGNS, "wire.sterba_bl"])
def test_the_grid_greys_razor2p_and_only_razor2p_among_momwire_solvers(name):
    cov = adapter.design_backend_coverage(name)
    assert "distributed_ports" in cov["needs"], cov["needs"]
    found = cov["refusals"].get("razor2p")
    assert found is not None, cov["refusals"]
    if name == "wire.sterba_bl":
        # A junction-port design keeps momwire's own junction sentence first.
        assert found["capability"] == "junction_ports", found
    else:
        assert found["capability"] == "distributed_ports", found
        assert DISTRIBUTED_PORT_REFUSAL in found["reason"], found
    for other in ("bs2", "sg", "hmatrix", "arrayblock"):
        got = cov["refusals"].get(other)
        assert got is None or got["capability"] != "distributed_ports", (other, got)


def test_plain_razor_and_other_momwire_solvers_are_not_razor2p():
    from momwire import RazorSolver
    from momwire.bspline import BSplineSolver

    assert mw._is_razor2p(RazorSolver, {"nec5_quadrature": True})
    assert not mw._is_razor2p(RazorSolver, {})
    assert not mw._is_razor2p(RazorSolver, None)
    assert not mw._is_razor2p(BSplineSolver, {"nec5_quadrature": True})


@pytest.mark.parametrize("name", DISTRIBUTED_DESIGNS)
def test_red_control_without_the_guard_razor2p_expands_the_port(name, monkeypatch):
    """With the guard off, construction succeeds and the sub-feed expansion
    runs: this is the behaviour the refusal replaces, and the reason the tests
    above would fail if the guard were removed."""
    monkeypatch.setattr(mw, "_is_razor2p", lambda *_a, **_k: False)
    eng = _engine(name, "razor2p")
    assert eng._feed_W is not None
    assert eng._feed_W.shape[0] > eng._feed_W.shape[1]
