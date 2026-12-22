"""The multiport-Y route, shared by the card-deck engines (AK#1280, AK#1678).

A network no card expresses (a line, a transformer, a virtual driver, a
self-tuning tuner, ...) is solved outside the field solve: the engine measures
the antenna's short-circuit admittance Y at its real ports, one run per port,
and the shared `NetworkReducer` stamps the network on it. PyNEC has done this
since #575, NEC-5 since #1280, NEC-2 since #1678.

What differs between NEC-5 and NEC-2 is only how a port is ADDRESSED (NEC-5's
EX sits on a knot, NEC-2's on a segment centre), how a deck is written and how
a printout is read. Everything downstream of Y is the same arithmetic, and it
lives here so the two cannot drift: the port index map and the reducer, the
reduced impedance and sweep, the network-resolved drive with the power its
sources deliver, the budget with the engine's conductor loss folded in, the
per-source-watt gain factor, and the asymmetry backstop (AK#1689).

Every function takes the ENGINE and reads ``eng._compute_y_matrix`` and
``eng._reducer`` at call time, never a bound method captured earlier: the gates
replace an engine's ``_compute_y_matrix`` on the instance, and a captured one
would run the binary behind their back.
"""

from __future__ import annotations

import copy
from collections import Counter
from typing import NamedTuple

import numpy as np

from ..auto_match import design_freq_mhz, make_reducer
from ..builder import C_LIGHT_MHZ_M
from ..mw.networks._reduce import frequency_mhz
from ..mw.networks._spec import load_impedance
from ..network import Load, PortOnWire, PortOnWireFloating, PortVirtual
from ..network import _branch_port_refs as branch_port_refs

# AK#2133: on this route, a plain `Load` that nothing else in the network
# touches is written as a native LD card in every structure deck instead of
# being a real port the reducer stamps. Read at call time, so a gate can turn
# it off and compare the two routes on one design.
NATIVE_LOADS = True


def _native_load_ok(br) -> bool:
    """Whether `br` is a load an LD card spells exactly as the reducer stamps
    it: plain R/L/C (no finite Q, whose R moves with frequency) or a fixed z,
    with no leg the two read differently. NEC takes a zero R/L/C as "element
    absent", while the reducer reads a series C = 0 as an open and a parallel
    R or L = 0 as a short, so a zero leg stays the reducer's, and so does a
    load with no element at all."""
    if not isinstance(br, Load) or br.ql is not None or br.qc is not None:
        return False
    if br.z is not None:
        return complex(br.z) != 0
    legs = [v for v in (br.r, br.l, br.c) if v is not None]
    return bool(legs) and all(float(v) != 0.0 for v in legs)


def split_native_loads(network, addressable=(PortOnWire,), *, enabled=True):
    """``(network_for_the_reducer, [(port_name, Load), ...])`` (AK#2133).

    A `Load` on a real gap that connects to NOTHING else in the network (no
    other branch and no source references its port) is a two-terminal
    impedance in series with the wire, which is exactly NEC's LD card.
    Written as an LD in every deck, it is part of the structure Y is measured
    on, so its port needs no Y column: the Schur complement the reducer would
    take over that port is the solve NEC does with the load in place. Several
    such loads on one port stack in series on both sides.

    `addressable` is the port types the engine's LD card can address: NEC-5
    passes `PortAtVertex` too, and reads each load's row from a probe EX at
    its knot (AK#2450, `NEC5Engine._load_rows`). A floating or distributed
    gap, a virtual node, a
    finite-Q or degenerate load (`_native_load_ok`) and a load inside a
    self-tuning tuner all stay the reducer's. So does everything when the
    split would leave no real port at all: the route then has nothing to
    drive, and the engine's own refusal is the one that says so.

    The network returned is a shallow copy with those ports and branches gone
    (``branch_paths`` kept aligned), so the engine's own network is untouched
    for everything else that reads it. ``enabled=False`` stamps nothing: an
    engine's `_bare_ports` twin, for a caller that measures the bare antenna's
    Y at every real port (the station-deck writer).
    """
    if not (NATIVE_LOADS and enabled) or network is None:
        return network, []
    refs = Counter()
    for br in network.branches:
        refs.update(branch_port_refs(br))
    sourced = {src.port for src in network.sources}
    tuner_paths = [
        p
        for p, comp in (getattr(network, "composites", None) or {}).items()
        if getattr(comp, "tuner", None) is not None
    ]
    paths = list(network.branch_paths or [""] * len(network.branches))
    loads_at = {}
    for br, path in zip(network.branches, paths, strict=True):
        if isinstance(br, Load):
            ok = _native_load_ok(br) and not any(
                path.startswith(t) for t in tuner_paths
            )
            loads_at.setdefault(br.port, []).append(ok)
    stamped = set()
    for name, oks in loads_at.items():
        port = network.ports.get(name)
        if (
            isinstance(port, addressable)
            and not isinstance(port, PortOnWireFloating)
            and not (isinstance(port, PortOnWire) and port.distributed)
            and name not in sourced
            and refs[name] == len(oks)
            and all(oks)
        ):
            stamped.add(name)
    if not stamped:
        return network, []
    if not any(
        n not in stamped and isinstance(p, addressable)
        for n, p in network.ports.items()
    ):
        return network, []
    kept = [
        (br, path)
        for br, path in zip(network.branches, paths, strict=True)
        if not (isinstance(br, Load) and br.port in stamped)
    ]
    reduced = copy.copy(network)
    reduced.ports = {n: p for n, p in network.ports.items() if n not in stamped}
    reduced.branches = [br for br, _p in kept]
    reduced.branch_paths = [p for _b, p in kept]
    native = [
        (br.port, br)
        for br in network.branches
        if isinstance(br, Load) and br.port in stamped
    ]
    return reduced, native


def reducer_c_light(eng):
    """The c the reducer reads a frequency back from a wavelength with
    (AK#2226): the design's own, as the momwire engine's is (AK#1685).

    A NEC computes the lines and lumped parts in its OWN cards at its own c,
    so a deck-loaded design (c = 299.8) reduced at SI c read a lossy line's
    phase 25 ppm off and its composite ~1.6e-4 off NEC's. None for an SI
    design, which keeps the reducer's SI expression and so stays bit-identical.
    """
    c = float(eng.builder.c_light_mhz_m)
    return None if c == C_LIGHT_MHZ_M else c


def wavelength(eng, freq_mhz):
    """The wavelength this route hands the reducer at `freq_mhz`: made with the
    design's c, so a line's phase (which reads the wavelength as given) is the
    one the design's own NEC would compute. Spelled ``c*1e6 / (f*1e6)`` so an
    SI design stays bit-identical to ``C_LIGHT / (f*1e6)``
    (``299.792458 * 1e6`` is exactly ``299792458.0``)."""
    return float(eng.builder.c_light_mhz_m) * 1e6 / (float(freq_mhz) * 1e6)


def frequency(eng, wl):
    """`wavelength`'s inverse: the frequency an engine's Y run solves at."""
    return frequency_mhz(wl, reducer_c_light(eng))


def make_port_reducer(eng, network, real_names):
    """The engine's reducer over `network`, with its real ports first (in
    `real_names` order, which is Y's) and the virtual ports after them.

    A self-tuning tuner (AK#1646, #1661) is tuned from this engine's OWN port
    admittance, so the reducer's ``y_at`` calls back into the engine."""
    port_to_idx = {n: i for i, n in enumerate(real_names)}
    next_idx = len(real_names)
    for name, port in network.ports.items():
        if isinstance(port, PortVirtual):
            port_to_idx[name] = next_idx
            next_idx += 1
    return make_reducer(
        network,
        port_to_idx,
        next_idx,
        y_at=lambda wl: eng._compute_y_matrix(wl),
        design_freq_mhz=design_freq_mhz(eng.builder),
        wavelength_for=lambda f: wavelength(eng, f),
        c_light_mhz_m=reducer_c_light(eng),
    )


def reduced_impedance(eng, freq_mhz):
    """The driven impedances at `freq_mhz`, one per network source."""
    wl = wavelength(eng, freq_mhz)
    return np.atleast_1d(eng._reducer.driven_impedance(eng._compute_y_matrix(wl), wl))


def reduced_impedance_sweep(eng, freqs):
    """(n_freqs, n_driven) driven impedances, one reduction per frequency: the
    antenna Y and every branch the reducer stamps are frequency-dependent, so a
    single multi-frequency printout cannot serve this route."""
    freqs = np.asarray(freqs, dtype=float)
    if freqs.ndim != 1 or freqs.size == 0:
        raise ValueError("freqs must be a 1-D non-empty array")
    out = [np.atleast_1d(reduced_impedance(eng, f)) for f in freqs]
    return np.array(out).reshape(freqs.size, -1)


class ReducedState(NamedTuple):
    """One frequency's reduction. ``zs`` is None unless it was asked for."""

    Y: np.ndarray
    wavelength: float
    V: np.ndarray
    zs: list | None
    efficiency: float
    p_in: float
    budget: list


def reduced_state(eng, freq_mhz, *, impedances=False) -> ReducedState:
    """Y once, then everything a single-deck reading needs from it: the voltage
    the network resolves at every real port (which is what drives the one
    structure deck), the source power and the network's own losses — and, with
    ``impedances``, the driven impedances too."""
    wl = wavelength(eng, freq_mhz)
    Y = eng._compute_y_matrix(wl)
    red = eng._reducer
    zs = list(np.atleast_1d(red.driven_impedance(Y, wl))) if impedances else None
    V = red.resolve_voltages(red.apply_branches(Y, wl))
    _v, efficiency, p_in, budget = red.excited_state(Y, wl)
    return ReducedState(Y, wl, V, zs, efficiency, p_in, budget)


def fold_wire_loss(efficiency, p_in, net_budget, p_wire, load_rows=()):
    """``(efficiency, budget rows)`` with the engine's conductor loss folded in.

    The network's input power and losses come from the reducer, which the
    structure deck cannot see; the wire loss comes from the deck, which the
    reducer cannot see. LOSSES ONLY in the rows (issue #1354).

    `load_rows` are the loads the deck carried as LD cards (AK#2133), each
    ``("Load <port>", watts)`` read from its segment current. The deck's loss
    line counts them, so they come out of `p_wire` and "Wire loss" is wire
    loss again; the efficiency is taken from the deck's whole loss, so it does
    not move. A wire loss the subtraction leaves below zero is the printout's
    rounding on a lossless conductor, and reads 0."""
    if p_wire > 0.0 and p_in > 0.0:
        efficiency = max(0.0, min(1.0, efficiency - p_wire / p_in))
    load_rows = list(load_rows)
    if load_rows:
        p_wire = max(0.0, p_wire - sum(w for _label, w in load_rows))
    return efficiency, list(net_budget) + load_rows + [("Wire loss", p_wire)]


def lumped_load_power(load, omega, current) -> float:
    """½·Re(Z_L(ω))·|I|², in watts, with `current` a peak phasor: the power
    a lumped load burns, in momwire's convention (momwire#2457)."""
    return float(0.5 * load_impedance(load, omega).real * abs(current) ** 2)


def source_gain_factor(p_struct, p_source, error_cls):
    """P_structure / P_source, the factor turning a NEC gain per STRUCTURE watt
    into gain per SOURCE watt (AK#1637); 1.0 when `p_source` is None (the
    native route, where the structure's input power already is the source's).

    A NEC normalises gain by the power into the structure, the sum over its EX
    cards. On this route the network sits between the sources and those cards,
    and a lossy one burns its share first."""
    if p_source is None:
        return 1.0
    if p_source <= 0.0 or p_struct <= 0.0:
        raise error_cls(
            f"cannot normalise the pattern per source watt: structure "
            f"input {p_struct} W, source power {p_source} W"
        )
    return p_struct / p_source


# The gross-error backstop on Y's asymmetry (AK#1689). NOT a bookkeeping
# check: each engine checks its port bookkeeping DIRECTLY, run by run (NEC-5
# matches every source row to its card by tag and segment; NEC-2 checks the
# driven port's rows, voltages and currents), which needs no tolerance. The
# asymmetry itself is the formulation's: neither NEC tests by Galerkin, so its
# discrete Y is not symmetric by a mesh- and design-dependent amount
# (`multiband.hexbeam_5band` reads 1.96e-2 on NEC-2, on nec2c and PyNEC alike).
# A bar tuned to that number per engine was fragile and, once loosened to
# admit it, no longer caught the misreads it was for. So the measured value is
# kept as information (`_y_reciprocity_rel`), and only an asymmetry no solver
# produces on a sane mesh is refused. One bar for every engine.
Y_ASYMMETRY_BACKSTOP = 0.5


def y_asymmetry(Y, names):
    """``(rel, (name_i, name_j))``: the worst |Y[i,j] - Y[j,i]| relative to
    sqrt(|Y[i,i]| |Y[j,j]|), the ports' own scale (AK#1629), and the pair it is
    at (None when there is no pair to compare)."""
    n = len(names)
    worst = (0.0, None)
    for i in range(n):
        for j in range(i + 1, n):
            scale = np.sqrt(abs(Y[i, i]) * abs(Y[j, j]))
            if scale <= 0:
                continue
            rel = float(abs(Y[i, j] - Y[j, i]) / scale)
            if rel > worst[0]:
                worst = (rel, (names[i], names[j]))
    return worst


def check_reciprocity(Y, names, error_cls, engine):
    """Y's asymmetry (`y_asymmetry`), returned as information; raises
    `error_cls` only past `Y_ASYMMETRY_BACKSTOP`, read at call time.

    Y[i, j] and Y[j, i] come from DIFFERENT runs, so a gross misread shows up
    here — but agreement is not evidence the entries are right (an error that
    is itself symmetric passes, AK#1629), and a modest asymmetry is the
    formulation, not a defect. The port bookkeeping has its own direct check
    in each engine."""
    rel, pair = y_asymmetry(Y, names)
    if rel > Y_ASYMMETRY_BACKSTOP:
        a, b = pair
        raise error_cls(
            f"the multiport Y is not reciprocal: ports {a!r} and {b!r} "
            f"disagree by {rel:.3e} of the ports' own admittance, over the "
            f"{Y_ASYMMETRY_BACKSTOP:g} gross-error backstop. No {engine} "
            "formulation is that asymmetric on a sane mesh, and each run's port "
            "bookkeeping already passed its direct check, so suspect the "
            "printout or the mesh rather than the network."
        )
    return rel
