"""A stitched antenna + station network as ONE deck, at one frequency
(AK#2209), in NEC-5, NEC-2 or NEC-4.2 (AK#2403).

`nec5_export.export_nec5` refuses any network with a line, a two-port or a
virtual node: the app solves those outside the field solve, one deck per
port. A station (`simnec_import.SsnStation.network` on any antenna's
network, AK#2200) is exactly such a network, and users build its deck by
hand. This writer spells the whole station with NEC cards instead, the way
EZNEC writes its own virtual segments, lossy lines and L networks:

=========================================  ==================================
part of the model                          card
=========================================  ==================================
antenna wires, ground, wire material,      GW / GE / GN / LD, written by
loads on wires                             `NEC5Engine.deck` as today
a virtual node (the generator's, one       a knot of ONE phantom wire parked
between chain blocks)                      far from the structure, pinned
                                           open by an ``LD 4`` of `PIN_OHMS`
a lossless line                            ``TL`` (length in NEC's c)
a lossy line (the Johnson line), an S      ``NT``: the two-port Y AK computes
block, a series R/L/C, a fixed Y           at the deck's frequency
a shunt element, a load on a node that     folded into the Y11/Y22 of an
also carries the network                   ``NT``, or a ``TL``'s end shunt
an ideal transformer (no Y exists)         two λ/4 ``TL`` cards through a
                                           phantom knot (`quarter_wave_pair`)
an ideal 1:1 through-connection            the two nodes become one knot
a shunt no other card reaches, on an       an ``LD 4`` of 1/Y in that segment
undriven real knot                         (the gap closed through it)
a shunt no other card reaches, on a        a ONE-PORT ``NT`` (Y12 = Y22 = 0)
driven or virtual node (a shorted stub     to a pinned phantom knot of its own
at the feed, reduced)
the generator                              ``EX 0`` on its node's knot
a current generator (`DrivenCurrent`)      NEC-5 ``EX 4`` on its knot;
                                           NEC-4.2 ``EX 6`` on its segment;
                                           NEC-2 a gyrator (`nec_export.
                                           gyrator_pair`) from a pinned
                                           phantom segment of its own
=========================================  ==================================

DIALECTS (AK#2403). One writer per dialect, and the station is spelled
inside it: NEC-5's is `NEC5Engine.deck`, NEC-2's and NEC-4.2's is
`nec_export`'s (`nec_export.station_text`). The circuit work above is
the same for all three; what differs is the address of a card end and the
record. NEC-5 names a KNOT (segment, end); NEC-2 and NEC-4.2 name a segment
CENTRE, so a phantom node is a phantom SEGMENT, each pinned by an
``LD 4 tag k k`` of `PIN_OHMS`, and a vertex port has no spelling. Their
cards must fit NEC-2's 80 columns and NEC-4.2's 120 (`nec_export.fit_card`),
which can cost an ``NT`` its last figures: `StationDeck.written_effect`
measures what that does to Z and adds it to the tolerance. All three
binaries phase a ``TL`` card at c = 299.8 m·MHz (`NEC_C_LIGHT_MHZ_M`).

CURRENT SOURCES (AK#2403 stage 3b). NEC-5 and NEC-4.2 have one, and EZNEC
writes it on its pinned virtual segments too: ``EX 4`` / ``EX 6`` on the
node's knot or segment, a pinned phantom one included. NEC-2 has none, so a
current source is `export_nec`'s gyrator idiom, `nec_export.gyrator_pair`,
from a pinned phantom segment of its own onto the node: ``NT`` Y12 = Y21 = j
and ``EX 0`` of j*I. Its source fixes that segment's voltage, so the forced
current is exact and the pin moves only the readout: what NEC-2 prints there
is 1/Z of the node (B = 1 S), plus the pin's 1/R, which the writer records
as that segment's effect, 1/(R·|Z|). Measured, all three spellings give AK's
answer on nec2c, the licensed NEC-4.2 and NEC-5, and momwire's launchers
(`scratch/2403-deck-writers/stage3b/RESULTS.md`).

ONE FREQUENCY. ``NT`` and the λ/4 lines hold only at the frequency they
were computed for, so the deck has one ``FR`` point and says so in its
``CM`` header. A sweep is a deck per frequency (or one deck of blocks, the
follow-up), never this one with a wider ``FR``.

PHANTOM KNOTS ARE PINNED. A phantom knot is a real piece of wire to NEC-5,
and unpinned it sits in parallel with whatever the network connects there:
measured on the licensed binary, a 4-segment phantom of λ/200 reads
j2.6e-5 S per knot (EZNEC's own virtual wire read j3.88e-5 S in Dan #118),
which is 0.13 % on a 50 Ω node and 2.6 % on a 1 kΩ one. A knot
carrying an ``LD 4`` of R = `PIN_OHMS` instead reads 1/R: measured, two
pinned knots in series with nothing else read 2.0000e-10 S at R = 1e10 and
2.0001e-12 S at 1e12, and a source or a network card on a pinned knot still
sees the network, not the pin (an NT series 10 Ω from a pinned generator
knot read Z_ant + 10.000 Ω to the printout's five figures). EZNEC pins its
virtual segments the same way, with the same 1e10, and `nec_import` reads
such a wire back as circuit nodes (`_virtual_segment_wires`).

What is left is the pin's own conductance, `PIN_RESIDUAL_S` per knot, and
the writer measures what it does: `station_deck` solves the design once
(momwire by default), rebuilds the CARDS it wrote as a circuit on that
antenna Y, and re-solves with 1/R on each pinned knot in turn. A knot whose
residual moves the driving-point impedance by more than `NODE_EFFECT_LIMIT`
is refused by name. The same circuit, unperturbed, must reproduce the
composite solve; it is the writer's check on its own cards.

Addressing is NEC-5's: a source, load or network end sits on a KNOT, named
by tag, segment and end (`NEC5Engine._source_address`). On ``NT``/``TL`` the
end rides the segment field's sign, positive end 2 and negative end 1 (the
reading `nec_import._attach` pins). Measured on the licensed binary, a
vertex port (`PortAtVertex`, the knot where two wires meet) takes ``NT`` and
``TL`` cards exactly as a centre knot does: an inverted V fed through an NT
series 10 Ω read Z_vertex + 10.000 Ω addressed either as end 2 of wire 1's
last segment or end 1 of wire 2's first, so a knot-fed antenna is written,
not refused.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass

import numpy as np

from .card_text import card_text
from .deck_numbers import field as deck_field
from .network import (
    TL,
    Admittance,
    Driven,
    DrivenCurrent,
    Load,
    PortAtEnd,
    PortAtVertex,
    PortOnWire,
    PortOnWireFloating,
    PortVirtual,
    Shunt,
    Through,
    TouchstoneLoad,
    TouchstoneTwoPort,
    Transformer,
    TwoPort,
    load_impedance,
)
from .network import Network as _Network

# NEC-5's metre-megahertz product for a line's phase. Measured on the
# licensed binary: a λ/4 pair (100 Ω then 50 Ω) into a dipole reads exactly
# 4·Z_ant (308.46 + j142.34 against 4 x 77.114 + j35.586) when λ = 299.8/f,
# and 308.40 + j142.38 when λ = 299.792458/f.
NEC5_C_LIGHT_MHZ_M = 299.8

# The same product in each dialect a station deck is written in. NEC-2 and
# NEC-4.2 phase a TL card as NEC-5 does: measured, the λ/4 pair of a 1.5:1
# transformer into a dipole read n²·Z_ant through each dialect's momwire
# launcher and through the licensed NEC-4.2 at 299.8, not at 299.792458
# (scratch/2403-deck-writers/stage3/RESULTS.md).
NEC_C_LIGHT_MHZ_M = {"nec5": NEC5_C_LIGHT_MHZ_M, "nec2": 299.8, "nec42": 299.8}

DIALECT_NAME = {"nec5": "NEC-5", "nec2": "NEC-2", "nec42": "NEC-4.2"}


# A deck whose network cards' figures move Z by at least this says so in a
# CM line: NEC-5's fifteen figures never do, an 80-column NT card can.
_WRITTEN_NOTE = 1e-9

# The open-circuit pin on every phantom knot, EZNEC's own value for its
# virtual segments. Measured residual: 1/R per knot (module docstring).
PIN_OHMS = 1e10
PIN_RESIDUAL_S = 1.0 / PIN_OHMS

# The most a phantom knot's residual may move the driving-point impedance,
# relative. NEC-5 prints five significant figures, so its own rounding of an
# impedance is at least half a unit in the fifth figure of a mantissa below
# 10: 5e-6 relative at the least. A knot under 1e-6 moves the answer by less
# than a fifth of the printout's smallest rounding, so it cannot be seen in
# the deck's output; above it, it can. At `PIN_RESIDUAL_S` that is a node
# whose effective impedance |V_k|²/|V·I|_in reaches 1e4 Ω — no 50 Ω station
# node comes near it, and a phantom node that does belongs on a real
# segment.
NODE_EFFECT_LIMIT = 1e-6

# A real with an exponent must fit in 20 characters, the WHOLE token: past
# that the licensed binary misreads it, and not always loudly. Measured
# (black box, an NT card's Y12 read back from its NETWORK DATA echo):
# `-5.7936425383252e-06`, `5.79364253832523e-06` and `-5.79364253832523e-6`
# (20 characters) read as written, while `-5.79364253832523e-06` and
# `-5.79364253832523e+06` (21) read as -5.7936 -- the exponent silently
# dropped. The earlier measurement fits the same rule: `-1.23456789012345e-1`
# and `1.234567890123456e-1` (20) read, `-1.234567890123456e-1` and
# `1.2345678901234567e-1` (21) stop the run with "INVALID NUMBER". A token
# with no exponent read at 26 characters. momwire's NEC-5 launchers read
# all of these as written, so only the licensed binary can catch it.
# Fifteen significant figures are written where they fit, fourteen where a
# sign and a two-digit exponent take the room.
_DIGITS = 15
_TOKEN_MAX = 20

# The phantom wire's geometry follows `nec_export._gyrator_cards`, whose
# constraints are the importer's: more than one segment, under 0.05 λ end to
# end, and parked 10x the structure's extent plus 200 λ away.
_PHANTOM_EXTENT_LAMBDA = 1.0 / 200.0
_PHANTOM_PARK_LAMBDA = 200.0

# Agreement of the writer's own cards, rebuilt as a circuit, with the
# composite solve: both are the same arithmetic on the same Y, so anything
# above rounding is a card the writer got wrong.
_SELF_CHECK_RTOL = 1e-9


class StationDeckRefusal(NotImplementedError):
    """A station this writer cannot spell faithfully as one deck of its
    dialect."""


class _NoCardSpelling(StationDeckRefusal):
    """A branch (or a floating gap) with no card of its own. Not a refusal
    of the deck: the writer falls back to the network REDUCED onto its
    terminals (`_reduced_cards`), and refuses only if that fails too."""


@dataclass(frozen=True)
class PhantomKnot:
    """One pinned knot of the phantom wire: the circuit node(s) it carries,
    its segment on the phantom wire (the knot is that segment's end 2), and
    the measured relative move of the driving-point impedance that its
    pin's residual conductance causes."""

    nodes: tuple[str, ...]
    segment: int
    effect: float


@dataclass(frozen=True)
class StationDeck:
    """`station_deck`'s result: the deck text and what was measured."""

    text: str
    freq_mhz: float
    knots: tuple[PhantomKnot, ...]
    # The network reduced on the engine's antenna Y (the composite) and the
    # writer's cards rebuilt as a circuit on the same antenna Y.
    z_composite: complex
    z_cards: complex
    # What the measurement stood on: the network as written (a tuner's
    # tuned parts in place), and the antenna Y it was reduced on, with the
    # real port names in Y's order. A caller bounding how Y's own rounding
    # moves `z_composite` (a NEC-5 printout's Y holds five figures) needs
    # all three.
    network: object = None
    antenna_y: np.ndarray | None = None
    antenna_ports: tuple[str, ...] = ()
    # The relative move of Z when the cards' values are read as the deck
    # spells them (a dialect's record limit costs figures) instead of exact.
    written_effect: float = 0.0

    @property
    def tolerance(self) -> float:
        """The derived bound on how far the deck's answer can sit from the
        composite's, relative, from the circuit alone: the sum of every
        pinned knot's measured effect and of the written figures' effect
        (first order, so they add)."""
        return float(sum(k.effect for k in self.knots) + self.written_effect)


def _full(x: float) -> str:
    """A real at up to `_DIGITS` significant figures, inside NEC-5's token
    limit: the one deck formatter (`deck_numbers.field`, AK#2403) steps the
    figures down until the whole token, sign and exponent included, fits."""
    return deck_field(x, sig=_DIGITS)


def quarter_wave_pair(n: float) -> tuple[tuple[float, bool], tuple[float, bool]]:
    """``((Z1, transposed1), (Z2, transposed2))``: the two λ/4 lossless lines
    whose cascade IS the ideal transformer ``Transformer(a, b, n)``
    (v_a = n·v_b, i_a = i_b/n).

    A λ/4 line of Z0 has the chain matrix [[0, jZ0], [j/Z0, 0]], an exact
    impedance inverter, so two in cascade give [[-Z1/Z2, 0], [0, -Z2/Z1]]:
    an ideal transformer of ratio -Z1/Z2. A transposed line negates its port
    b, which cancels the sign. So |n| = Z1/Z2, and the second line is
    transposed for n > 0. Z2 = 50·sqrt(|n|) puts the knot between them at
    Z2²/Z_b = 2500·|n|/Z_b: on a 50 Ω side, 50·|n| Ω, so the pinned knot
    there stays a low-impedance node."""
    n = float(n)
    if not math.isfinite(n) or n == 0.0:
        raise StationDeckRefusal(f"a transformer of ratio {n!r} has no λ/4 pair")
    z2 = 50.0 * math.sqrt(abs(n))
    return (abs(n) * z2, False), (z2, n > 0.0)


class _Nodes:
    """Union-find over network node names, for ideal through-connections."""

    def __init__(self, names):
        self.parent = {n: n for n in names}

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _is_real(port) -> bool:
    """A port that IS a knot of the antenna: a centre or positioned gap, a
    floating one included (its knot is the gap; the drop across it is the
    knot's voltage), or a vertex knot."""
    return isinstance(port, PortAtVertex) or (
        isinstance(port, PortOnWire) and not port.distributed
    )


def _as_knot_port(port):
    """`port` as the deck sees it: a floating gap is an ordinary gap whose
    knot voltage is the drop across it, so the antenna engine and the
    measurement circuit take it as a plain `PortOnWire`."""
    if not isinstance(port, PortOnWireFloating):
        return port
    return PortOnWire(
        **{f.name: getattr(port, f.name) for f in dataclasses.fields(PortOnWire)}
    )


def _refuse_ports(net, dialect="nec5"):
    from .engines.nec5 import DISTRIBUTED_PORT_REFUSAL  # noqa: PLC0415 — on use

    for name, port in net.ports.items():
        if isinstance(port, PortVirtual):
            continue
        if dialect != "nec5" and isinstance(port, PortAtVertex):
            # NEC-2 and NEC-4.2 put a source and a network end at a segment
            # CENTRE (`nec_export`), and a vertex knot is no segment's centre.
            raise StationDeckRefusal(
                f"port {name!r} (PortAtVertex) is the knot where two wires "
                f"meet, and a {DIALECT_NAME[dialect]} deck puts a source or a "
                "network end at a segment centre, never at a knot. The NEC-5 "
                "deck addresses that knot"
            )
        if _is_real(port):
            continue
        if isinstance(port, PortOnWire) and port.distributed:
            if dialect == "nec5":
                raise StationDeckRefusal(f"port {name!r} is {DISTRIBUTED_PORT_REFUSAL}")
            raise StationDeckRefusal(
                f"port {name!r} is distributed (a finite-gap port spanning its "
                f"whole named wire), and a {DIALECT_NAME[dialect]} network card "
                "ends on ONE segment: no TL or NT spells a port spread over a "
                "wire"
            )
        if isinstance(port, PortAtEnd):
            if dialect == "nec5":
                raise StationDeckRefusal(
                    f"port {name!r} (PortAtEnd) feeds a free wire end, and a "
                    "NEC-5 deck cannot: NEC-5's current at a free end is zero "
                    "by its end condition, and the binary refuses a source at "
                    "that knot (measured), so the end-port feed has no NEC-5 "
                    "spelling. Run the design on momwire (bs2)"
                )
            raise StationDeckRefusal(
                f"port {name!r} (PortAtEnd) feeds a free wire end, and a "
                f"{DIALECT_NAME[dialect]} deck puts a source or a network end "
                "at a segment centre, never at a wire's end. Run the design on "
                "momwire (bs2)"
            )
        raise StationDeckRefusal(
            f"port {name!r} ({type(port).__name__}) has no "
            f"{DIALECT_NAME[dialect]} station-deck spelling: only a centre or "
            "positioned gap (PortOnWire, floating or not), a vertex knot "
            "(PortAtVertex, NEC-5 only) and virtual nodes are written"
        )


@dataclass
class _Cards:
    """The network as card material, before addressing."""

    nt: dict  # (u, v) with u before v in node order -> 2x2 complex Y
    tl: list  # (u, v, z0, nec_length, transposed)
    shunt: dict  # node -> complex Y to datum
    ld4: list  # (real node, complex Z) loads written as a fixed LD 4


def _branch_cards(net, nodes: _Nodes, order, freq_mhz, wl, c_light, cl_reducer, c_nec):
    """Every branch of ``net`` as card material on the merged ``nodes``."""
    omega = 2.0 * math.pi * freq_mhz * 1e6
    f_hz = freq_mhz * 1e6
    from .mw.networks import (  # noqa: PLC0415 — the layer's line math, on use
        magnetizing_impedance,
        tl_admittance_2x2,
    )

    # The RLC helpers through network.py's compatibility re-exports, the one
    # sanctioned path to them (tests/test_momwire_private_imports.py).
    from .network import (  # noqa: PLC0415 — on use
        _parallel_rlc_admittance,
        _series_rlc_impedance,
    )

    cards = _Cards(nt={}, tl=[], shunt={}, ld4=[])
    rank = {n: i for i, n in enumerate(order)}

    def add_shunt(node, y):
        if y:
            cards.shunt[node] = cards.shunt.get(node, 0j) + complex(y)

    def add_nt(a, b, y):
        y = np.asarray(y, dtype=complex)
        a, b = nodes.find(a), nodes.find(b)
        if a == b:
            add_shunt(a, y.sum())
            return
        if rank[a] > rank[b]:
            a, b = b, a
            y = y[::-1, ::-1]
        cards.nt[(a, b)] = cards.nt.get((a, b), np.zeros((2, 2), complex)) + y

    def add_line(a, b, z0, nec_length, transposed):
        a, b = nodes.find(a), nodes.find(b)
        if a == b:
            raise _NoCardSpelling(
                f"a line from node {a!r} back to itself has no TL spelling"
            )
        cards.tl.append((a, b, float(z0), float(nec_length), bool(transposed)))

    for k, br in enumerate(net.branches):
        if isinstance(br, Load):
            continue  # placed once every other card is known (below)
        if isinstance(br, Through):
            continue  # merged into one node (`_merge_throughs`)
        if isinstance(br, Shunt):
            if br.parallel:
                y = _parallel_rlc_admittance(br.r, br.l, br.c, omega, br.ql, br.qc)
            else:
                z = _series_rlc_impedance(br.r, br.l, br.c, omega, br.ql, br.qc)
                if z == 0:
                    raise _NoCardSpelling(
                        f"Shunt on {br.port!r} is a dead short to ground, which "
                        "no NEC card spells"
                    )
                y = 1.0 / z if np.isfinite(z) else 0j
            add_shunt(nodes.find(br.port), y)
        elif isinstance(br, TouchstoneLoad):
            add_shunt(nodes.find(br.port), br.data.y_at(f_hz)[0, 0])
        elif isinstance(br, Admittance):
            y = np.asarray(br.y, dtype=complex)
            if len(br.ports) == 1:
                add_shunt(nodes.find(br.ports[0]), y[0, 0])
            elif len(br.ports) == 2:
                add_nt(*br.ports, y)
            else:
                raise _NoCardSpelling(
                    f"a {len(br.ports)}-port Admittance has no NT spelling (NT "
                    "is a two-port)"
                )
        elif isinstance(br, TouchstoneTwoPort):
            add_nt(br.a, br.b, br.data.y_at(f_hz))
        elif isinstance(br, TwoPort):
            z = _series_rlc_impedance(br.r, br.l, br.c, omega, br.ql, br.qc)
            if z == 0 or not np.isfinite(z):
                continue  # a short is merged into one node; an open is no card
            y = 1.0 / z
            add_nt(br.a, br.b, [[y, -y], [-y, y]])
        elif isinstance(br, TL):
            lossless = not (br.k0 or br.k1 or br.k2)
            if lossless and br.length == 0:
                continue  # merged into one node
            if lossless:
                # NEC's phase is 2π·f·len/c_nec at velocity c; AK's is
                # 2π·length/(vf·λ) with λ = c_design/f. Equal at this length.
                add_line(
                    br.a,
                    br.b,
                    br.z0,
                    br.length * c_nec / (br.vf * c_light),
                    br.transposed,
                )
            else:
                add_nt(
                    br.a,
                    br.b,
                    tl_admittance_2x2(
                        br.z0,
                        br.length,
                        wl,
                        transposed=br.transposed,
                        vf=br.vf,
                        k1=br.k1,
                        k2=br.k2,
                        c_light_mhz_m=cl_reducer,
                        skin=br.skin,
                        k0=br.k0,
                    ),
                )
        elif isinstance(br, Transformer):
            zm = magnetizing_impedance(br, omega)
            if zm is not None:
                add_shunt(nodes.find(br.a), 1.0 / zm)
            n = complex(br.n)
            if n.imag:
                raise _NoCardSpelling(
                    f"Transformer {br.a!r}→{br.b!r} has a complex ratio {n!r}"
                )
            n = n.real
            if br.r:
                # v_a = n·v_b + r·i_a, i_b = n·i_a: Y = (1/r)[[1, -n], [-n, n²]].
                r = float(br.r)
                add_nt(br.a, br.b, np.array([[1.0, -n], [-n, n * n]]) / r)
                continue
            if n == 1.0:
                continue  # merged into one node, its magnetizing shunt on it
            (z1, t1), (z2, t2) = quarter_wave_pair(n)
            mid = f"{br.a}~{br.b}#{k}"
            nodes.parent[mid] = mid
            rank[mid] = len(rank)
            order.append(mid)
            quarter = c_nec / freq_mhz / 4.0
            add_line(br.a, mid, z1, quarter, t1)
            add_line(mid, br.b, z2, quarter, t2)
        else:
            raise _NoCardSpelling(
                f"a {type(br).__name__} branch has no NEC-5 station-deck spelling"
            )
    return cards


def _merge_throughs(net, nodes: _Nodes, omega):
    """Fuse the nodes an ideal through-connection joins: a `Through`
    (SimNEC's bare wire between blocks, `simnec_import._through`), a 1:1
    lossless Transformer, a zero series impedance and a zero-length lossless
    line. NEC has no zero-impedance card, and one knot is that connection
    exactly. A 1:1 transformer's magnetizing branch, if it has one, is a
    shunt on that knot, which is where it sits on either winding."""
    from .network import _series_rlc_impedance  # noqa: PLC0415 — on use

    for br in net.branches:
        if isinstance(br, Through):
            nodes.union(br.a, br.b)
        elif isinstance(br, Transformer):
            if complex(br.n) == 1 and not br.r:
                nodes.union(br.a, br.b)
        elif isinstance(br, TwoPort):
            if _series_rlc_impedance(br.r, br.l, br.c, omega, br.ql, br.qc) == 0:
                nodes.union(br.a, br.b)
        elif isinstance(br, TL):
            if br.length == 0 and not (br.k0 or br.k1 or br.k2):
                nodes.union(br.a, br.b)


# A transfer admittance this far below the largest entry of the reduced Y is
# the solve's rounding, not a coupling: written, it would be an NT card for
# nothing. The self-check (`_SELF_CHECK_RTOL`) holds what dropping it costs.
_REDUCED_ZERO_RTOL = 1e-13

# The reduced Y of a reciprocal network is symmetric to the solve's rounding;
# NT carries one transfer admittance, so anything above this is refused.
_RECIPROCITY_RTOL = 1e-9


def _reduced_cards(net, terminals, wl, cl_reducer) -> _Cards:
    """``net`` (its `Load`s left out: `station_deck` places those) REDUCED
    onto ``terminals``, as card material: the real ports, then the virtual
    nodes a source drives. Every other node of the network is eliminated.

    This is the spelling for a network some part of which has no card of
    its own (`_NoCardSpelling`): an autotransformer, a floating balun, a
    balanced line, a dead short to ground, a floating gap. Whatever the
    parts, the network seen from its terminals at ONE frequency is a
    symmetric admittance matrix Y_T, and NEC's network cards are exactly
    that: every ``NT`` relates the voltages of two knots, all against the
    one common return, and the cards at a knot add. So an off-diagonal
    Y_T[i, j] is an ``NT`` between knots i and j and a diagonal entry rides
    any card at its knot (`station_deck`'s shunt fold) — the sum of the
    cards IS Y_T, with no approximation beyond the frequency.

    A floating gap's terminal is the drop ACROSS it, ``v(p) - v(n)``: that
    is the voltage NEC-5's knot carries, since the antenna only ever sees
    gap voltage and gap current (`PortOnWireFloating`), and its ``n`` side
    is an interior node like any other here.

    Y_T is read off the reducer's own MNA system, the one the composite
    solve stamps, with the antenna left out (Y = 0) and each terminal's
    voltage pinned in turn: column j of Y_T is the current the network
    draws at each terminal with terminal j at 1 V and the others at 0 V.
    """
    from .mw.networks import NetworkReducer  # noqa: PLC0415 — on use

    real = [n for n in terminals if _is_real(net.ports[n])]
    branches = [br for br in net.branches if not isinstance(br, Load)]
    # A `Network` needs a source; its termination row is struck out below,
    # since the terminals are pinned here instead.
    bare = _Network(
        ports=dict(net.ports),
        branches=branches,
        sources=[
            Driven(
                port=next(
                    n
                    for n in terminals
                    if not isinstance(net.ports[n], PortOnWireFloating)
                ),
                voltage=0.0,
            )
        ],
    )
    idx = {n: i for i, n in enumerate(real)}
    k = len(real)
    for name, port in net.ports.items():
        if isinstance(port, PortVirtual):
            idx[name] = k
            k += 1
    red = NetworkReducer(bare, idx, k, c_light_mhz_m=cl_reducer)
    system = red.apply_branches(np.zeros((len(real), len(real)), complex), wl)
    keep = np.ones(system.A.shape[0], dtype=bool)
    for col, *_rest in system.terminations.values():
        keep[system.n_nodes + col] = False
    a = system.A[np.ix_(keep, keep)]
    m, t = a.shape[0], len(terminals)
    pin = np.zeros((m, t), complex)
    for j, name in enumerate(terminals):
        pin[red.port_to_idx[name], j] = 1.0
        if isinstance(net.ports[name], PortOnWireFloating):
            pin[red.port_to_idx[f"{name}.n"], j] = -1.0
    kkt = np.block([[a, pin], [pin.T, np.zeros((t, t), complex)]])
    rhs = np.vstack([np.zeros((m, t), complex), np.eye(t, dtype=complex)])
    # Equilibrated first, as the reducer's own solve is (`MNASystem.solve`):
    # an MNA matrix mixes admittance rows with unit constitutive rows and
    # spans twenty orders unscaled. Then a solve, or least squares where the
    # interior has a floating common mode (a balanced line open at the far
    # gap, an ideal floating balun): an undetermined interior voltage is no
    # obstacle to the terminal currents. Whether the reduction is right is
    # what `station_deck`'s self-check holds, against the composite solve.
    rows = 1.0 / np.maximum(np.abs(kkt).max(axis=1), np.finfo(float).tiny)
    scaled = kkt * rows[:, None]
    cols = 1.0 / np.maximum(np.abs(scaled).max(axis=0), np.finfo(float).tiny)
    scaled = scaled * cols[None, :]
    try:
        sol = np.linalg.solve(scaled, rhs * rows[:, None])
    except np.linalg.LinAlgError:
        sol, *_ = np.linalg.lstsq(scaled, rhs * rows[:, None], rcond=1e-14)
    sol = sol * cols[:, None]
    resid = np.linalg.norm((kkt @ sol - rhs) * rows[:, None]) / np.sqrt(t)
    if not np.all(np.isfinite(sol)) or resid > 1e-9:
        raise StationDeckRefusal(
            "reduced onto its terminals ("
            + ", ".join(terminals)
            + ") the network has no admittance matrix: an ideal element "
            "fixes a terminal's voltage or current outright, which no NT "
            "card can carry"
        )
    # Pin rows read +lambda; the current the network draws is -lambda.
    y = -sol[m:, :]
    scale = float(np.abs(y).max()) if y.size else 0.0
    if not np.allclose(y, y.T, rtol=0.0, atol=_RECIPROCITY_RTOL * scale):
        raise StationDeckRefusal(
            "the network is not reciprocal (Y12 ≠ Y21 between two of its "
            "terminals), and NT carries one transfer admittance"
        )
    y = 0.5 * (y + y.T)
    cards = _Cards(nt={}, tl=[], shunt={}, ld4=[])
    zero = _REDUCED_ZERO_RTOL * scale
    for i, u in enumerate(terminals):
        for j in range(i + 1, t):
            if abs(y[i, j]) > zero:
                cards.nt[(u, terminals[j])] = np.array(
                    [[0j, y[i, j]], [y[i, j], 0j]], dtype=complex
                )
    # A terminal's diagonal is a shunt there. One that no NT reaches is
    # placed by `station_deck` with every other lone shunt (`_lone_shunts`).
    for i, u in enumerate(terminals):
        if abs(y[i, i]) > zero:
            cards.shunt[u] = complex(y[i, i])
    return cards


def _antenna_engine(builder, real, net, native, ground, wire_radius, dialect="nec5"):
    """The deck-writing engine over the antenna alone: the real ports, each
    driven (so the engine resolves its knot or segment), and the loads it
    writes as its own LD cards. `NEC5Engine` for NEC-5, `nec_export`'s
    resolving `PyNECEngine` for NEC-2 / NEC-4.2. Never solved."""
    inner = _Network(
        ports={n: _as_knot_port(net.ports[n]) for n in real},
        branches=list(native),
        sources=[Driven(port=n) for n in real],
    )
    # The same builder state behind a class whose network is the antenna's
    # (a builder's __getattr__ reads its params, so copy.copy recurses). The
    # subclass keeps the design's __module__: `design_data.read_data` finds a
    # design's folder from it, so a design that reads its .nec or .ssn from
    # beside itself reads it here too.
    cls = type(builder)
    sub = type(
        cls.__name__,
        (cls,),
        {"build_network": lambda _s: inner, "__module__": cls.__module__},
    )
    b = object.__new__(sub)
    b.__dict__.update(builder.__dict__)
    if dialect == "nec5":
        from .engines.nec5 import NEC5Engine  # noqa: PLC0415 — on use

        return NEC5Engine(b, ground=ground, require_exe=False, wire_radius=wire_radius)
    from .nec_export import deck_engine_cls  # noqa: PLC0415 — on use

    return deck_engine_cls(dialect)(
        b, ground="free" if ground is None else ground, wire_radius=wire_radius
    )


def _solver_y(engine, freq_mhz):
    """``(Y, real port names in Y's order)``: the antenna's short-circuit Y
    at ``freq_mhz`` from an engine on the reducer route (momwire, NEC-5,
    NEC-2), which is all of an engine the measurement reads. The BARE
    antenna's: an engine that stamps plain loads as LD cards (AK#2133) hands
    over its twin that does not, since the cards here stamp them."""
    from .engines import _multiport
    from .engines.nec2 import NEC2Engine
    from .engines.nec5 import NEC5Engine
    from .network_reduce import C_LIGHT  # noqa: PLC0415 — on use

    bare = getattr(engine, "_bare_ports", None)
    if bare is not None:
        engine = bare()
    wl_for = getattr(engine, "_wavelength_for", None)
    if wl_for is not None:
        wl = wl_for(freq_mhz)
    elif isinstance(engine, (NEC2Engine, NEC5Engine)):
        # The card-deck engines make their wavelengths in the design's c and
        # read a frequency back from it the same way (AK#2226), so the Y run
        # is at `freq_mhz` itself.
        wl = _multiport.wavelength(engine, freq_mhz)
    else:
        wl = C_LIGHT / (freq_mhz * 1e6)
    reducer = getattr(engine, "_reducer", None)
    if reducer is None:
        raise StationDeckRefusal(
            "the engine handed to the station writer does not solve this "
            "network by reduction, so it has no antenna Y to measure on"
        )
    Y = np.asarray(engine._compute_y_matrix(wl), dtype=complex)
    # A tuner's reducer keeps its map private; a floating gap adds its two
    # dotted terminals at the port's own row (and a new one), which are
    # circuit nodes, not Y's ports, so only the port names are read.
    port_to_idx = getattr(reducer, "port_to_idx", None) or reducer._port_to_idx
    ports = reducer.network.ports if hasattr(reducer, "network") else None
    names = [
        n
        for n, i in sorted(port_to_idx.items(), key=lambda t: t[1])
        if i < Y.shape[0] and (ports is None or n in ports)
    ]
    return Y, names


def _driven_z(net, Y, real_names, wl, c_light_reducer):
    from .mw.networks import NetworkReducer  # noqa: PLC0415 — on use

    idx = {n: i for i, n in enumerate(real_names)}
    k = len(idx)
    for name, port in net.ports.items():
        if isinstance(port, PortVirtual):
            idx[name] = k
            k += 1
    red = NetworkReducer(net, idx, k, c_light_mhz_m=c_light_reducer)
    return np.atleast_1d(red.driven_impedance(Y, wl))


def station_deck(
    builder,
    *,
    freq=None,
    ground=None,
    title=None,
    wire_radius=None,
    engine=None,
    dialect="nec5",
    sommerfeld=2,
    include_rp=False,
    jacket_pair=True,
    near_field=None,
    cancel=None,
    require_gate=False,
) -> StationDeck:
    """The deck of ``builder``'s antenna and network at ONE frequency (MHz,
    default ``builder.freq``), in ``dialect``, with the per-knot
    measurement.

    ground      : the engines' spec — None/"free", "pec", ("finite", eps_r,
                  sigma), ("mininec", eps_r, sigma), and for NEC-2 / NEC-4.2
                  ("finite-fast", eps_r, sigma).
    title       : the header's name for the design.
    wire_radius : the web slot's radius field, as the exporters take it.
    engine      : an engine already built on ``builder`` that solves its
                  network by reduction (``_reducer`` and
                  ``_compute_y_matrix``), whose antenna Y the knots are
                  measured on. Default: momwire's ``bs2`` over
                  ``ground``. The measurement needs a node-voltage map, not
                  the target binary's own digits, so another basis serves.
    dialect     : "nec5" (`NEC5Engine.deck`), "nec2" or "nec42"
                  (`nec_export`'s writer, with ``sommerfeld``,
                  ``include_rp``, ``jacket_pair`` and ``near_field`` as
                  `export_nec` takes them).
    cancel      : the momwire CancelToken the default measuring solve runs
                  under (a server's solve turn and its budget watchdog).
    require_gate: refuse, before any solve, when the measurement would need
                  the default solve and no ``cancel`` came with it. The
                  hosted server sets it, so a caller that did not take the
                  solve gate (`web/server._gated_deck_write`) never solves
                  inline (AK#2403).

    Raises `StationDeckRefusal` for what no card spells (module docstring),
    by name, and for a phantom knot over `NODE_EFFECT_LIMIT`.
    """
    if dialect not in DIALECT_NAME:
        raise ValueError(f"unknown station deck dialect {dialect!r}")
    label = DIALECT_NAME[dialect]
    c_nec = NEC_C_LIGHT_MHZ_M[dialect]
    if freq is not None and np.ndim(freq) != 0:
        raise StationDeckRefusal(
            f"a {label} station deck holds ONE frequency: its NT cards and λ/4 "
            "lines are computed at that frequency and are wrong at any other, "
            "so a sweep is one deck per frequency"
        )
    freq_mhz = float(builder.freq if freq is None else freq)
    if builder.build_tls():
        raise StationDeckRefusal("legacy build_tls() lines are not written here")
    net = builder.build_network()
    if net is None or not net.sources:
        raise StationDeckRefusal("the design has no network source to drive")
    from .auto_match import find_tuners  # noqa: PLC0415 — on use

    tuned = None
    if find_tuners(net):
        # A self-tuning tuner's parts are not known until a solve, and the
        # measurement below solves anyway: tune it on the measuring engine's
        # own antenna Y, as that engine's solve does, and write the parts it
        # tuned to as fixed elements.
        if engine is None:
            engine = _measuring_engine(builder, ground, cancel, require_gate)
        red = getattr(engine, "_reducer", None)
        if not hasattr(red, "tuned_network"):
            raise StationDeckRefusal(
                "a self-tuning tuner tunes from the solved load, and the "
                "engine handed to the station writer has no tuner to tune it "
                "with; tune it, then write its parts as fixed elements"
            )
        tuned = red.tune()
        net = red.tuned_network()
    _refuse_ports(net, dialect)

    c_light = float(builder.c_light_mhz_m)
    from .engines.momwire import C_LIGHT_MHZ_M  # noqa: PLC0415 — on use

    cl_reducer = None if c_light == C_LIGHT_MHZ_M else c_light
    wl = c_light / freq_mhz
    omega = 2.0 * math.pi * freq_mhz * 1e6

    reduced = None
    try:
        floating = [
            n for n, p in net.ports.items() if isinstance(p, PortOnWireFloating)
        ]
        if floating:
            raise _NoCardSpelling(
                f"the floating gap {floating[0]!r} connects its two sides to "
                "different nodes, and a card end is one knot"
            )
        nodes = _Nodes(net.ports)
        _merge_throughs(net, nodes, omega)
        for root in {nodes.find(n) for n in net.ports}:
            members = [n for n in net.ports if nodes.find(n) == root]
            real = [n for n in members if _is_real(net.ports[n])]
            if len(real) > 1:
                raise StationDeckRefusal(
                    f"an ideal through-connection joins the real ports {real}: "
                    "two places on the antenna cannot be one knot"
                )
            rep = real[0] if real else min(members, key=lambda n: (len(n), n))
            for n in members:
                nodes.parent[n] = n
            for n in members:
                nodes.parent[n] = rep
        order = [n for n in net.ports if nodes.find(n) == n]
        cards = _branch_cards(
            net, nodes, order, freq_mhz, wl, c_light, cl_reducer, c_nec
        )
    except _NoCardSpelling as why:
        # Card by card fails; the network reduced onto its terminals does
        # not (`_reduced_cards`). Its terminals are the real ports and the
        # virtual nodes a source drives; every other node is eliminated.
        reduced = str(why)
        nodes = _Nodes(net.ports)
        order = [n for n in net.ports if _is_real(net.ports[n])]
        order += [
            s.port
            for s in net.sources
            if not _is_real(net.ports[s.port]) and s.port not in order
        ]
        cards = _reduced_cards(net, order, wl, cl_reducer)

    real_nodes = [n for n in order if n in net.ports and _is_real(net.ports[n])]
    driven = {nodes.find(s.port): s for s in net.sources}
    if len(driven) != len(net.sources):
        raise StationDeckRefusal("two sources drive one node")
    touched = {u for u, _v in cards.nt} | {v for _u, v in cards.nt}
    touched |= {e for line in cards.tl for e in line[:2]}

    # A Load is a termination from the datum into its port, in parallel with
    # the antenna and the network there (the reducer's reading). On a knot
    # that carries only the antenna (and perhaps its source) that is NEC's
    # series LD; where the network also attaches it is a shunt, folded in.
    # (The reducer refuses a Load on a virtual node, so none reaches here.)
    native = []
    for br in net.branches:
        if not isinstance(br, Load):
            continue
        node = nodes.find(br.port)
        if node not in touched:
            if br.ql is None and br.qc is None:
                native.append(br)
            else:
                cards.ld4.append((node, load_impedance(br, omega)))
            continue
        if node in driven:
            raise StationDeckRefusal(
                f"the load on {br.port!r} sits behind a source that also "
                f"drives the network there; {label} puts an LD in series with "
                "the antenna, not with the source"
            )
        z = load_impedance(br, omega)
        if z == 0:
            raise StationDeckRefusal(
                f"the load on {br.port!r} is a dead short to ground, which no "
                "NEC card spells"
            )
        if np.isfinite(z):
            cards.shunt[node] = cards.shunt.get(node, 0j) + 1.0 / z
    dummies = _lone_shunts(cards, touched, real_nodes, driven, native, nodes, omega)
    touched |= {v for _u, v in cards.nt}

    phantoms = [n for n in order if n not in real_nodes] + dummies
    # NEC-2 has no current-source card: each current source is a gyrator
    # (`nec_export.gyrator_pair`) from a pinned segment of its own on the
    # phantom wire, after every circuit node's (AK#2403 stage 3b).
    gyros = {
        node: f"{node}#gyrator"
        for node, src in driven.items()
        if dialect == "nec2" and isinstance(src, DrivenCurrent)
    }
    loose = [
        n
        for n in real_nodes
        if n not in touched
        and n not in driven
        and not any(nodes.find(b.port) == n for b in native)
        and n not in {node for node, _z in cards.ld4}
    ]
    eng = _antenna_engine(
        builder, real_nodes, net, native, ground, wire_radius, dialect
    )
    addr = {}
    if dialect == "nec5":
        for name, (idx, _t, _v, knot) in zip(real_nodes, eng._sources, strict=True):
            seg, end = eng._source_address(idx, knot)
            addr[name] = (eng._tag_of(idx), seg, end)
        ptag = len(eng._cards) + 1
        for k, name in enumerate(phantoms, start=1):
            addr[name] = (ptag, k, 2)
    else:
        # A segment CENTRE, NEC-2's port (`PyNECEngine._network_port_loc`):
        # the end field is unused, and the LD and EX cards name the segment.
        for name in real_nodes:
            addr[name] = (*eng._network_port_loc[name], 0)
        ptag = len(eng.tups) + 1
        for k, name in enumerate([*phantoms, *gyros.values()], start=1):
            addr[name] = (ptag, k, 0)

    def where(name):
        """The card's tag and segment for `name`: NEC-5 signs the segment
        by the knot's end (positive end 2), NEC-2 names the segment."""
        tag, seg, end = addr[name]
        if dialect == "nec5":
            return f"{tag} {seg if end == 2 else -seg}"
        return f"{tag} {seg}"

    def ld_where(name):
        tag, seg, end = addr[name]
        return f"{tag} {seg} {end if dialect == 'nec5' else seg}"

    # NEC-5 has no record limit, only the 20-character token; NEC-2 and
    # NEC-4.2 drop whatever passes their record without a word.
    if dialect == "nec5":
        columns = None
    else:
        from .nec_export import DIALECT_COLUMNS, fit_card  # noqa: PLC0415

        columns = DIALECT_COLUMNS[dialect]

    def spell(prefix, reals):
        """``prefix`` and ``reals`` as one card inside the dialect's record
        (NEC-2's 80 columns, NEC-4.2's 120), and the reals as written."""
        card = prefix + " " + " ".join(_full(x) for x in reals)
        if columns is not None:
            card = fit_card(card, columns)
        return card, [float(t) for t in card.split()[-len(reals) :]]

    # Shunts ride a card end at their node: an NT's diagonal, else a TL's
    # end admittance. Exact either way, since a shunt to datum is in
    # parallel with every card at that knot.
    tl_shunt = [[0j, 0j] for _ in cards.tl]
    for node, y in cards.shunt.items():
        for (u, v), ymat in cards.nt.items():
            if node in (u, v):
                ymat[(0, 1)[node == v], (0, 1)[node == v]] += y
                break
        else:
            for i, line in enumerate(cards.tl):
                if node in line[:2]:
                    tl_shunt[i][line[:2].index(node)] += y
                    break

    # Every TL before every NT: momwire's NEC-5 drop-in refuses an NT read
    # before a TL (its NETWORK DATA printout follows the order every captured
    # mixed deck writes), and the licensed binary reads either order.
    net_lines, tl_rows, nt_rows = [], [], []
    for (u, v, z0, length, transposed), (ya, yb) in zip(
        cards.tl, tl_shunt, strict=True
    ):
        exact = [
            -z0 if transposed else z0,
            length,
            ya.real,
            ya.imag,
            yb.real,
            yb.imag,
        ]
        card, back = spell(f"TL {where(u)} {where(v)}", exact)
        net_lines.append(card)
        tl_rows.append(((u, v), exact, back))
    for (u, v), y in cards.nt.items():
        if not np.allclose(y[0, 1], y[1, 0], rtol=1e-12, atol=0.0):
            raise StationDeckRefusal(
                f"the two-port between {u!r} and {v!r} is not reciprocal "
                "(Y12 ≠ Y21), and NT carries one transfer admittance"
            )
        exact = [c for z in (y[0, 0], y[0, 1], y[1, 1]) for c in (z.real, z.imag)]
        card, back = spell(f"NT {where(u)} {where(v)}", exact)
        net_lines.append(card)
        nt_rows.append(((u, v), exact, back))
    ld4_rows = []
    for node, z in cards.ld4:
        exact = [z.real, z.imag]
        card, back = spell(f"LD 4 {ld_where(node)}", exact)
        ld4_rows.append((node, card + " 0", back))

    # --- the measurement: the cards as a circuit on the antenna's Y -------
    if engine is None:
        engine = _measuring_engine(builder, ground, cancel, require_gate)
    Y, y_names = _solver_y(engine, freq_mhz)
    if sorted(y_names) != sorted(real_nodes):
        missing = set(real_nodes) ^ set(y_names)
        raise StationDeckRefusal(
            f"the engine's real ports differ from the network's: {sorted(missing)}"
        )
    # Both sides reduce in the DESIGN's c, the one the NT values were
    # computed in, whatever c the engine made its wavelengths with: Y is the
    # antenna at f either way.
    z_composite = complex(_driven_z(net, Y, y_names, wl, cl_reducer)[0])
    circuit_ports = {n: _as_knot_port(net.ports[n]) for n in real_nodes}
    circuit_ports.update({n: PortVirtual(n) for n in phantoms if n not in dummies})

    def circuit(written: bool):
        """The cards as AK branches, from the exact values or from the values
        as the deck spells them."""
        pick = 2 if written else 1
        out = list(native)
        for node, z in cards.ld4:
            if written:
                row = next(r for r in ld4_rows if r[0] == node)
                z = complex(*row[2])
            out.append(Load(port=node, z=z))
        for row in nt_rows:
            (u, v), vals = row[0], row[pick]
            y11, y12, y22 = (complex(vals[i], vals[i + 1]) for i in (0, 2, 4))
            if v in dummies:
                # A one-port NT: its far knot carries no transfer admittance,
                # so to the circuit it is a shunt at `u` alone.
                out.append(Admittance(ports=(u,), y=((y11,),)))
            else:
                out.append(Admittance(ports=(u, v), y=((y11, y12), (y12, y22))))
        for row in tl_rows:
            (u, v), vals = row[0], row[pick]
            z0, length, ar, ai, br_, bi = vals
            # The card's NEC phase 2π·f·len/c_nec, at the design's wavelength.
            out.append(
                TL(
                    a=u,
                    b=v,
                    z0=abs(z0),
                    length=length * c_light / c_nec,
                    transposed=z0 < 0,
                )
            )
            for node, y in ((u, complex(ar, ai)), (v, complex(br_, bi))):
                if y:
                    out.append(Admittance(ports=(node,), y=((y,),)))
        return out

    branches = circuit(written=False)
    sources = [
        DrivenCurrent(port=n, current=s.current)
        if isinstance(s, DrivenCurrent)
        else Driven(port=n, voltage=s.voltage)
        for n, s in driven.items()
    ]
    z_cards = complex(
        _driven_z(
            _Network(ports=circuit_ports, branches=branches, sources=sources),
            Y,
            y_names,
            wl,
            cl_reducer,
        )[0]
    )
    if abs(z_cards - z_composite) > _SELF_CHECK_RTOL * abs(z_composite):
        if reduced is not None:
            # Not a card spelled wrong: the reduction's own solve is what
            # disagrees, which an ill-posed interior does to it.
            raise StationDeckRefusal(
                f"reduced onto its terminals the network solves to {z_cards} "
                f"where it solves to {z_composite} whole, so its reduced Y is "
                f"not trustworthy ({reduced})"
            )
        raise AssertionError(
            f"the station deck's cards solve to {z_cards} where the network "
            f"solves to {z_composite}: a card is wrong"
        )
    # What the deck's own spelling of each value costs: the same circuit
    # from the numbers as written. Rounding only, so it is first order and
    # adds to the knots' effects.
    z_written = complex(
        _driven_z(
            _Network(
                ports=circuit_ports, branches=circuit(written=True), sources=sources
            ),
            Y,
            y_names,
            wl,
            cl_reducer,
        )[0]
    )
    written_effect = abs(z_written - z_cards) / abs(z_cards)
    pinned = [n for n in phantoms if n not in dummies] + loose
    knots = []
    for name in pinned:
        probe = _Network(
            ports=circuit_ports,
            branches=[*branches, Admittance(ports=(name,), y=((PIN_RESIDUAL_S,),))],
            sources=sources,
        )
        z = complex(_driven_z(probe, Y, y_names, wl, cl_reducer)[0])
        effect = abs(z - z_cards) / abs(z_cards)
        members = tuple(n for n in net.ports if nodes.find(n) == name) or (name,)
        if effect > NODE_EFFECT_LIMIT:
            raise StationDeckRefusal(
                f"node {name!r} is a high-impedance node: the open pin a "
                f"phantom knot needs moves the impedance by {effect:.2g} "
                f"relative, over the {NODE_EFFECT_LIMIT:g} below which a "
                f"{label} printout cannot show it. Put that node on a real "
                "antenna segment"
            )
        knots.append(
            PhantomKnot(
                nodes=members,
                segment=addr[name][1] if name in phantoms else 0,
                effect=effect,
            )
        )
    # A one-port NT's far knot: it couples to nothing (Y12 = 0), so its pin's
    # residual moves no other node, and its effect is zero exactly.
    for name in dummies:
        knots.append(PhantomKnot(nodes=(name,), segment=addr[name][1], effect=0.0))
    # A gyrator's phantom segment: its source fixes the voltage there, so the
    # forced current, and with it every node, is untouched by the pin. What
    # the pin moves is the READOUT, the admittance NEC-2 prints at the
    # phantom, B²·Z + 1/R with B = 1 S: read back as Z, that is 1/(R·|Z|).
    if gyros:
        z_each = _driven_z(
            _Network(ports=circuit_ports, branches=branches, sources=sources),
            Y,
            y_names,
            wl,
            cl_reducer,
        )
        z_at = dict(zip(driven, z_each, strict=True))
        for node, name in gyros.items():
            knots.append(
                PhantomKnot(
                    nodes=(name,),
                    segment=addr[name][1],
                    effect=PIN_RESIDUAL_S / abs(complex(z_at[node])),
                )
            )

    # --- the deck ------------------------------------------------------------
    lam = c_nec / freq_mhz
    if dialect == "nec5":
        lines = eng.deck([freq_mhz], sources=[]).splitlines()
        assert lines[0] == "CM antennaknobs NEC5Engine deck", lines[0]
        gws = [ln.split() for ln in lines if ln.startswith("GW ")]
        extent = max((abs(float(c)) for g in gws for c in g[3:9]), default=0.0)
        # One segment more than knots: every knot interior, since NEC-5
        # refuses a source at a free wire end's knot (`NEC5Engine._init_reducer`).
        nseg = len(phantoms) + 1
        pin_segments = range(1, nseg)
    else:
        extent = max(
            (abs(float(c)) for t in eng.tups for p_ in t[:2] for c in p_),
            default=0.0,
        )
        # A NEC-2 port is a segment, so a knot per segment; more than one
        # segment, the importer's rule (`nec_export._gyrator_cards`).
        nseg = max(2, len(phantoms) + len(gyros))
        pin_segments = range(1, len(phantoms) + len(gyros) + 1)
    zbase = 10.0 * extent + _PHANTOM_PARK_LAMBDA * lam
    total = _PHANTOM_EXTENT_LAMBDA * lam
    if not phantoms and not gyros:
        phantom_gw = []
    elif dialect == "nec5":
        phantom_gw = [
            f"GW {ptag} {nseg} 0 0 {_full(zbase)} {_full(total)} 0 "
            f"{_full(zbase)} {_full(total / nseg / 200.0)}"
        ]
    else:
        from .nec_export import _gw  # noqa: PLC0415 — the dialect's GW, on use

        phantom_gw = [
            _gw(ptag, nseg, (0.0, 0.0, zbase), (total, 0.0, zbase), total / nseg / 200)
        ]
    pins = [
        f"LD 4 {ptag} {k} {2 if dialect == 'nec5' else k} {_full(PIN_OHMS)} 0 0"
        for k in pin_segments
    ]
    for name in loose:
        pins.append(f"LD 4 {ld_where(name)} {_full(PIN_OHMS)} 0 0")
    pins += [card for _node, card, _back in ld4_rows]
    excite = []
    for node, src in driven.items():
        tag, seg, end = addr[node]
        if not isinstance(src, DrivenCurrent):
            v = complex(src.voltage)
            excite.append(f"EX 0 {tag} {seg} {end} {_full(v.real)} {_full(v.imag)}")
        elif dialect == "nec5":
            # NEC-5's own current source, at the knot (EZNEC writes the same
            # card on its pinned virtual knots).
            i = complex(src.current)
            excite.append(f"EX 4 {tag} {seg} {end} {_full(i.real)} {_full(i.imag)}")
        elif dialect == "nec42":
            # NEC-4.2's segment current source, at the segment centre
            # (`nec_export._ex6_cards`; EZNEC writes it on a pinned virtual
            # segment too).
            i = complex(src.current)
            excite.append(f"EX 6 {tag} {seg} 0 {_full(i.real)} {_full(i.imag)}")
        else:
            from .nec_export import gyrator_pair  # noqa: PLC0415 — on use

            nt_card, ex_card = gyrator_pair(
                addr[gyros[node]][:2], (tag, seg), src.current, num=_full
            )
            net_lines.append(nt_card)
            excite.append(ex_card)

    name = title or f"{type(builder).__module__}.{type(builder).__qualname__}"
    header = [
        f"CM NT/TL station cards valid at {freq_mhz:g} MHz only",
        "CM (NT values and the lambda/4 transformer lines are computed at it)",
    ]
    if reduced is not None:
        header.append(
            "CM the network is written REDUCED onto its terminals (NT cards of "
            "its Y there), because " + card_text(reduced)
        )
    if tuned is not None:
        header.append(
            f"CM the self-tuning tuner is written as the parts it tuned to on "
            f"{card_text(type(engine).__name__)}: {card_text(tuned.summary)}"
        )
    if phantoms or gyros:
        header.append(
            f"CM wire {ptag} is the phantom wire for virtual nodes, each knot "
            f"pinned open by LD 4 {PIN_OHMS:g} ohm"
        )
    for node, name in gyros.items():
        header.append(
            f"CM the current source on node {card_text(node)} is a gyrator: EX 0 "
            f"on segment {ptag}/{addr[name][1]} through an NT of Y12 = j, so "
            f"the impedance printed there is 1/Z of node {card_text(node)}"
        )
    for kn in knots:
        at = f"knot {ptag}/{kn.segment}" if kn.segment else "real knot"
        header.append(
            f"CM {at}: node {card_text(', '.join(kn.nodes))}, pin moves Z "
            f"{kn.effect:.1e}"
        )
    if written_effect >= _WRITTEN_NOTE:
        header.append(
            f"CM the network cards' figures (the {columns}-column record) move "
            f"Z {written_effect:.1e}"
        )
    if dialect == "nec5":
        out = [f"CM antennaknobs NEC-5 station deck: {card_text(name)}"]
        out += header + lines[1:]
        ge = next(i for i, ln in enumerate(out) if ln.startswith("GE "))
        out[ge:ge] = phantom_gw
        fr = next(i for i, ln in enumerate(out) if ln.startswith("FR "))
        # NEC drops a voltage source read before a network card, so every
        # NT/TL precedes every EX (`nec_export._deck_text`).
        out[fr:fr] = pins + net_lines + excite
        text = "\n".join(out) + "\n"
    else:
        from .nec_export import StationCards, station_text  # noqa: PLC0415

        text = station_text(
            eng,
            freq=freq_mhz,
            title=name,
            include_rp=include_rp,
            jacket_pair=jacket_pair,
            dialect=dialect,
            sommerfeld=sommerfeld,
            near_field=near_field,
            cards=StationCards(
                header=tuple(
                    _wrapped_comments(
                        [f"CM antennaknobs {label} station deck", *header], columns
                    )
                ),
                gw=tuple(phantom_gw),
                ld=tuple(pins),
                net=tuple(net_lines),
                ex=tuple(excite),
            ),
        )
    return StationDeck(
        text=text,
        freq_mhz=freq_mhz,
        knots=tuple(knots),
        z_composite=z_composite,
        z_cards=z_cards,
        network=net,
        antenna_y=Y,
        antenna_ports=tuple(y_names),
        written_effect=written_effect,
    )


# Why a gated caller's measurement is refused when it came without its gate.
UNGATED_SOLVE_REFUSAL = (
    "writing its network measures the antenna with a momwire bs2 solve, and "
    "on the hosted server that solve runs only through the solve gate (the "
    "size cap, the session's lane and the solve budget), which this request "
    "did not take"
)


def _measuring_engine(builder, ground, cancel, require_gate):
    """The default measuring engine, momwire's ``bs2`` over ``ground``,
    carrying ``cancel`` so a solve budget can stop it mid-solve."""
    if require_gate and cancel is None:
        raise StationDeckRefusal(UNGATED_SOLVE_REFUSAL)
    from .cli import make_engine_factory  # noqa: PLC0415 — on use

    factory = make_engine_factory("momwire:bs2", ground)
    return factory(builder) if cancel is None else factory(builder, cancel=cancel)


def _wrapped_comments(lines, columns):
    """``CM`` lines inside ``columns``, a long one split at spaces. nec2c
    reads 133 characters of a line and takes the rest as the next card, so
    a long comment stops the run ("INCORRECT LABEL FOR A COMMENT CARD",
    measured); a Fortran reader cuts it at its record, which loses words."""
    import textwrap  # noqa: PLC0415 — on use

    out = []
    for ln in lines:
        body = ln[3:] if ln.startswith("CM ") else ln[2:]
        out += [f"CM {part}" for part in textwrap.wrap(body, columns - 3)] or ["CM"]
    return out


def _lone_shunts(cards, touched, real_nodes, driven, native, nodes, omega):
    """Place every shunt no card end reaches, and return the one-port knots
    that needed one.

    On an UNDRIVEN real knot a shunt is the gap closed through 1/Y, which is
    NEC's own series LD in that segment (a Load already there is folded in:
    two terminations across one gap are in parallel). Anywhere else (a
    driven knot, where an LD would sit in series with the source, or a
    phantom one) it is a ONE-PORT NT: Y11 the shunt, Y12 = Y22 = 0, its far
    end on a pinned phantom knot of its own. A shorted stub at the feed is
    this shunt after the reduction."""
    dummies = []
    for node in [n for n in cards.shunt if n not in touched]:
        y = cards.shunt.pop(node)
        if node in real_nodes and node not in driven:
            for br in [b for b in native if nodes.find(b.port) == node]:
                native.remove(br)
                y += 1.0 / load_impedance(br, omega)
            cards.ld4.append((node, 1.0 / y))
            continue
        dummy = f"{node}#shunt"
        dummies.append(dummy)
        cards.nt[(node, dummy)] = np.array([[y, 0j], [0j, 0j]], dtype=complex)
    return dummies


def export_nec5_station(builder, **kwargs) -> str:
    """The deck text of `station_deck` (same arguments)."""
    return station_deck(builder, **kwargs).text
