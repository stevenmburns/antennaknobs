"""AK#2280: the adjoint derivatives of a reduced network's driven impedance.

Every element type and every value it carries is checked against central
differences of the reducer's own public answer (`driven_impedance`), which
shares no code with the derivative. Each case also asserts that the value
MATTERS there, so a term that returned zero would fail, not pass quietly.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from antennaknobs.mw.networks import (
    TL,
    Admittance,
    Autotransformer,
    BalancedLine,
    Driven,
    DrivenCurrent,
    FloatingBalun,
    Load,
    Network,
    NetworkReducer,
    PortOnWire,
    PortVirtual,
    Shunt,
    TouchstoneTwoPort,
    Transformer,
    TwoPort,
)
from antennaknobs.network_grad import (
    STENCILS,
    DrivenAdjoint,
    NoDerivative,
    value_rates,
)
from antennaknobs.touchstone import parse_touchstone

WL = 299_792_458.0 / 14.2e6


def _antenna_y(n=2):
    """A passive, non-symmetric-looking two-port antenna."""
    z = np.array([[62.0 + 31.0j, 11.0 - 24.0j], [11.0 - 24.0j, 140.0 - 85.0j]])
    return np.linalg.inv(z[:n, :n])


class _Mix:
    """A ferrite: one Debye relaxation (`Autotransformer.core`)."""

    def at(self, f_mhz):
        return 1.0 + 799.0 / (1.0 + 1j * f_mhz / 6.0)


def _net(branches, source=None, virtual=("rig", "m")):
    ports = {n: PortOnWire(n, n) for n in ("ant", "ant2")}
    ports |= {n: PortVirtual(n) for n in virtual}
    return Network(
        ports=ports, branches=list(branches), sources=[source or Driven("rig")]
    )


def _reducer(net):
    return NetworkReducer(net, {n: i for i, n in enumerate(net.ports)}, len(net.ports))


def _z(net):
    return complex(_reducer(net).driven_impedance(_antenna_y(), WL)[0])


FEED = TwoPort("rig", "ant", r=1.0)
LINE = TL("rig", "ant", z0=75.0, length=6.3, vf=0.82, k1=0.4, k2=0.01)
SKIN = dataclasses.replace(LINE, k0=0.05, skin=True)
MID = TwoPort("rig", "m", r=2.0)
BAL = TwoPort("ant", "ant2", r=300.0)
AUTO = Autotransformer("ant", "rig", l_lower=2e-6, l_upper=14e-6, k=0.985, ql=90.0)
PAIR = BalancedLine(
    "rig", "m", "ant", "ant2", zdiff=450.0, zcomm=250.0, length=7.1, vf=0.91,
    k1=0.3, k2=0.02,
)  # fmt: skip

#: (the element, its fields to check, the branches beside it, the source)
CASES = {
    "TL": (LINE, "z0 length vf k1 k2", [BAL], None),
    "TL transposed": (
        dataclasses.replace(LINE, transposed=True),
        "z0 length vf k1 k2",
        [TwoPort("rig", "ant2", r=40.0), BAL],
        None,
    ),
    "TL skin": (SKIN, "z0 length vf k0 k1 k2", [BAL], None),
    "TwoPort": (
        TwoPort("rig", "ant", r=3.0, l=1.1e-6, c=90e-12, ql=120.0, qc=600.0),
        "r l c ql qc",
        [BAL],
        None,
    ),
    "TwoPort C=0": (
        TwoPort("rig", "ant", c=0.0),
        "c",
        [TwoPort("rig", "ant", r=80.0)],
        None,
    ),
    "Shunt series": (
        Shunt("rig", r=3.0, l=1.1e-6, c=70e-12, ql=120.0, qc=600.0),
        "r l c ql qc",
        [FEED, BAL],
        None,
    ),
    "Shunt parallel": (
        Shunt("m", r=900.0, l=1.1e-6, c=70e-12, parallel=True, ql=120.0, qc=600.0),
        "r l c ql qc",
        [MID, TwoPort("m", "ant", r=5.0), BAL],
        None,
    ),
    "Load series": (
        Load("ant", r=3.0, l=1.1e-6, c=70e-12, ql=120.0, qc=600.0),
        "r l c ql qc",
        [FEED, BAL],
        None,
    ),
    "Load z": (Load("ant", z=12.0 + 40.0j), "z", [FEED, BAL], None),
    "Load trap": (
        Load("ant", r=9e3, l=1.1e-6, c=70e-12, parallel=True, ql=120.0, qc=600.0),
        "r l c ql qc",
        [FEED, BAL],
        None,
    ),
    "Load trap at the source": (
        Load("ant", l=1.1e-6, c=70e-12, parallel=True),
        "l c",
        [BAL],
        Driven("ant"),
    ),
    "Load trap in a chain": (
        Load("ant", l=1.1e-6, c=70e-12, parallel=True, ql=120.0),
        "l c ql",
        [Load("ant", r=5.0), FEED, BAL],
        None,
    ),
    "Load at a forced current": (
        Load("ant", r=3.0, l=1.1e-6, c=70e-12),
        "r l c",
        [BAL],
        DrivenCurrent("ant"),
    ),
    "Transformer": (
        Transformer("rig", "ant", n=0.5, r=0.4, lmag=6e-6, qlmag=40.0),
        "n r lmag qlmag",
        [BAL],
        None,
    ),
    "FloatingBalun": (
        FloatingBalun("rig", "ant", "ant2", n=2.0, r=0.4, lmag=6e-6, qlmag=40.0),
        "n r lmag qlmag",
        [BAL],
        None,
    ),
    "Autotransformer": (AUTO, "l_lower l_upper k ql", [BAL], None),
    "Autotransformer core": (
        dataclasses.replace(AUTO, ql=None, core=_Mix(), mu_ref=800.0),
        "l_lower l_upper k mu_ref",
        [BAL],
        None,
    ),
    "BalancedLine": (
        PAIR,
        "zdiff zcomm length vf k1 k2",
        [Shunt("m", r=30.0), Shunt("ant", r=200.0)],
        None,
    ),
}


def _case_net(name, **change):
    el, _f, rest, source = CASES[name]
    branches = [dataclasses.replace(el, **change), *rest]
    # An unused node has nothing to pin it.
    used = {v for b in branches for v in vars(b).values() if isinstance(v, str)}
    return _net(branches, source, [n for n in ("rig", "m") if n in used])


def _analytic(net_at, h, side=0):
    steps, weights = STENCILS[side]
    rates = value_rates([net_at(s * h) for s in steps], weights, h)
    return DrivenAdjoint(_reducer(net_at(0.0)), _antenna_y(), WL).dz(rates)


@pytest.mark.parametrize(
    "name, field", [(n, f) for n, c in CASES.items() for f in c[1].split()]
)
def test_every_element_value_has_the_slope_the_reducer_shows(name, field):
    v0 = getattr(CASES[name][0], field)
    scale = abs(v0) or 50e-12

    def net_at(t):
        return _case_net(name, **{field: v0 + t * scale})

    side = 1 if v0 == 0 else 0
    got = _analytic(net_at, 1e-3, side)
    h = 2e-3
    steps, weights = STENCILS[side]
    want = sum(w * _z(net_at(s * h)) for s, w in zip(steps, weights, strict=True))
    want /= 12 * h
    z = _z(net_at(0.0))
    assert abs(want) > 1e-7 * abs(z), "the value does nothing here: no test"
    # The reference's own error: round-off over its step, and h⁴ truncation.
    assert abs(got - want) < 1e-6 * abs(want) + 1e-11 * abs(z)


def test_a_fixed_admittance_has_its_slope():
    def net_at(t):
        y = ((0.01 + 0.002j + 0.01 * t, -0.004 * t), (-0.004 * t, 0.006j * (1 + t)))
        return _net([Admittance(("rig", "ant"), y), FEED, BAL], virtual=("rig",))

    h = 1e-3
    want = (8 * (_z(net_at(h)) - _z(net_at(-h))) - _z(net_at(2 * h)) + _z(net_at(-2 * h))) / (12 * h)  # fmt: skip
    assert _analytic(net_at, 1e-3) == pytest.approx(want, rel=1e-6)


def test_one_knob_through_several_elements_sums_their_slopes():
    """A knob is rarely one value: here a trap pair's L and a line's length."""

    def net_at(t):
        trap = Load("ant", l=1e-6 * (1 + t), c=70e-12, parallel=True)
        return _net(
            [trap, dataclasses.replace(trap, port="ant2"),
             dataclasses.replace(LINE, length=6.3 - 2 * t), BAL],
            virtual=("rig",),
        )  # fmt: skip

    h = 1e-3
    want = (8 * (_z(net_at(h)) - _z(net_at(-h))) - _z(net_at(2 * h)) + _z(net_at(-2 * h))) / (12 * h)  # fmt: skip
    assert _analytic(net_at, 1e-3) == pytest.approx(want, rel=1e-6)


def test_a_trap_through_its_own_resonance_stays_finite():
    c = 1.0 / ((2 * math.pi * 14.2e6) ** 2 * 1.1e-6)

    def net_at(t):
        trap = Load("ant", l=1.1e-6, c=c * (1 + t), parallel=True)
        return _net([trap, FEED, BAL], virtual=("rig",))

    h = 1e-4
    want = (8 * (_z(net_at(h)) - _z(net_at(-h))) - _z(net_at(2 * h)) + _z(net_at(-2 * h))) / (12 * h)  # fmt: skip
    got = _analytic(net_at, 1e-4)
    assert abs(want) > 1.0
    assert got == pytest.approx(want, rel=1e-5)


@pytest.mark.parametrize(
    "a, b, words",
    [
        ([LINE], [LINE, Shunt("rig", r=50.0)], "topology"),
        ([FEED], [dataclasses.replace(LINE, b="ant")], "topology"),
        ([LINE], [dataclasses.replace(LINE, transposed=True)], "not a continuous"),
        (
            [Transformer("rig", "ant", n=2.0, core=_Mix())],
            [Transformer("rig", "ant", n=2.0, core=object())],
            "core",
        ),
    ],
)
def test_what_has_no_derivative_is_named(a, b, words):
    with pytest.raises(NoDerivative, match=words):
        value_rates([_net(a), _net(b), _net(a), _net(b)], STENCILS[0][1], 1e-3)


def test_one_file_read_twice_is_not_a_change():
    """A design that reads its .s2p at every build hands over a new object
    each time, one of them with its derived values already cached."""
    text = "# MHz S RI R 50\n14 0.1 0 0.9 0 0.9 0 0.1 0\n15 0.1 0 0.8 0 0.8 0 0.1 0\n"
    nets = []
    for t in STENCILS[0][0]:
        data = parse_touchstone(text, nports=2)
        if t > 0:
            assert data.transmission_sign_flips == 0
        box = TouchstoneTwoPort("rig", "ant", data=data)
        nets.append(_net([box, Shunt("rig", c=(50 + t) * 1e-12), BAL], None, ("rig",)))
    rates = value_rates(nets, STENCILS[0][1], 1.0)
    assert rates[0] == {} and rates[1]["c"] == pytest.approx(1e-12)
    nets[0].branches[0] = TouchstoneTwoPort(
        "rig", "ant", data=parse_touchstone(text.replace("0.8", "0.7"), nports=2)
    )
    with pytest.raises(NoDerivative, match="data has no derivative"):
        value_rates(nets, STENCILS[0][1], 1.0)
