"""One MNA assembly for both solve paths, and what it fixed: a multiport whose
ports repeat a node SUMS its entries there.

`antennaknobs.mw.networks` assembles every network's MNA system once, as COO
triples in stamp order (`_reduce._MNAStamps.triples`), then densifies it below
`_reduce.SPARSE_MIN_UNKNOWNS` or sums it into CSC at and above. Before that,
the dense path stamped a multiport with ``G[np.ix_(idxs, idxs)] += yb``, a
buffered fancy-index add: with ``idxs = [a, a]`` the four entries land on one
element and only one survives. A two-port with both terminals node-to-datum on
one node injects I1 + I2 = (y11 + y12 + y21 + y22)·V there, and that sum is
also what licensed NEC-5 and NEC-4.2 do with an ``NT`` card whose two ends are
one segment (momwire#1887: ``NT 1 6 1 6`` equals ``LD 4`` with
Z = 1/(y11 + 2·y12 + y22) to every printed digit, and a zero-sum Y leaves the
gap open).

Recorded on origin/main 25886e90 (before this change), the 2-port case below
(`test_a_two_port_on_one_node_is_its_summed_one_port`, 14.2 MHz, the antenna
40 − j25 Ω): dense 37.0429 − j19.8409 Ω, which is 1/(y_ant + y22), i.e. y22
alone; forced sparse 22.6262 − j14.7805 Ω, the right answer. The two paths
disagreed, and the dense one is what every real network took. All three
repeated-port tests here fail on that tree, on the dense path.

momwire's own `momwire.networks` dropped them too until momwire 0.90.0
(momwire#1887 is its side); it now sums them, and AK#2266 measured the two
sums bit for bit equal. The repeated-port cases therefore live in
``test_mw_networks_ab_2219.py`` (the ``case_repeated_*`` cases and
``test_repeated_ports_sum_the_same_on_the_sparse_path``), byte for byte
against momwire, dense and forced sparse, each also checked to the closed
form. The recorded-before numbers above are the history of the bug.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import antennaknobs.mw.networks as ak
from antennaknobs.mw.networks import _reduce

C = 299_792_458.0
F_HZ = 14.2e6
WL = C / F_HZ
TOL = 1e-12


# --- the densify step accumulates in triple order --------------------------------


_NO_ANTENNA = (np.arange(0), np.zeros((0, 0), dtype=np.complex128))
_MZ = complex(-0.0, -0.0)


def _signs(z):
    return (math.copysign(1.0, z.real), math.copysign(1.0, z.imag))


def test_densify_accumulates_in_triple_order():
    """1e16 + 1 rounds back to 1e16, so the three orders of one entry's
    triples give different sums; `_densify` must give the in-order one."""
    keys = np.zeros(3, dtype=np.int64)
    for order, want in (((0, 1, 2), 0.0), ((0, 2, 1), 1.0), ((2, 1, 0), 0.0)):
        vals = np.array([1e16, 1.0, -1e16], dtype=np.complex128)[list(order)]
        D = _reduce._densify(1, 1, _NO_ANTENNA, False, keys, vals)
        assert D[0, 0] == want, (order, D[0, 0])


def test_densify_keeps_a_negative_zero_the_old_code_assigned():
    """N = 3 with n = 2 nodes: entry (0, 0) is the assigned antenna block,
    (2, 2) the Group-2 diagonal the old code assigned ``c_j`` to, and (1, 1)
    a node entry it only ever added to. A −0j lands as −0j on the first two
    and as +0 (0 + −0) on the third, as it did."""
    antenna = (np.arange(1), np.array([[_MZ]]))
    keys = np.array([1 * 3 + 1, 2 * 3 + 2], dtype=np.int64)
    D = _reduce._densify(3, 2, antenna, True, keys, np.array([_MZ, _MZ]))
    assert _signs(D[0, 0]) == (-1.0, -1.0)
    assert _signs(D[2, 2]) == (-1.0, -1.0)
    assert _signs(D[1, 1]) == (1.0, 1.0)


# --- NEC: an NT card with both ends on one segment --------------------------------

_DECK = (
    "CM synthetic: two parallel dipoles, the second's centre loaded\n"
    "CE\n"
    "GW 1 11 0 -5 10 0 5 10 0.001\n"
    "GW 2 11 3 -5 10 3 5 10 0.001\n"
    "GE 0\n"
    "{card}\n"
    "EX 0 1 6 0 1 0\n"
    "FR 0 1 0 0 14.2 0\n"
    "EN\n"
)


def _deck_z(card, y_ant):
    from antennaknobs.nec_import import parse_nec

    net = parse_nec(_DECK.format(card=card), name="t.nec", network=True).network()
    real = [n for n, p in net.ports.items() if not isinstance(p, ak.PortVirtual)]
    # The feed first, then the loaded gap: the order `y_ant` is written in.
    real.sort(key=lambda n: n != "feed")
    idx = {n: i for i, n in enumerate(real)}
    for n in net.ports:
        idx.setdefault(n, len(idx))
    z = ak.NetworkReducer(net, idx, len(idx)).driven_impedance(y_ant, WL)
    return complex(np.ravel(z)[0])


#: A synthetic coupled two-gap admittance (feed, loaded gap).
_Z2 = np.array([[73.0 + 42.0j, 18.0 - 30.0j], [18.0 - 30.0j, 70.0 + 38.0j]])
_Y_ANT2 = np.linalg.inv(_Z2)


def _nt(y11, y12, y22):
    return (
        f"NT 2 6 2 6 {y11.real!r} {y11.imag!r} {y12.real!r} {y12.imag!r} "
        f"{y22.real!r} {y22.imag!r}"
    )


@pytest.mark.parametrize(
    "y11, y12, y22",
    [
        # momwire#1887's measured card: susceptance, so a general Admittance.
        (0.01 + 0.005j, 0.002j, 0.003 + 0j),
        # All real: the importer's resistive pi, whose series leg runs from
        # the node to itself and whose two shunts sum.
        (0.01 + 0j, -0.002 + 0j, 0.004 + 0j),
    ],
)
def test_an_nt_card_on_one_segment_reduces_as_its_ld4(y11, y12, y22):
    zsum = 1.0 / (y11 + 2.0 * y12 + y22)
    z_nt = _deck_z(_nt(y11, y12, y22), _Y_ANT2)
    z_ld = _deck_z(f"LD 4 2 6 6 {zsum.real!r} {zsum.imag!r}", _Y_ANT2)
    assert abs(z_nt - z_ld) <= TOL * abs(z_ld), (z_nt, z_ld)


def test_a_zero_sum_nt_card_on_one_segment_leaves_the_gap_open():
    # Complex, so it imports as an Admittance whose entries cancel.
    z = _deck_z(_nt(0.01 + 0.004j, -0.01 - 0.004j, 0.01 + 0.004j), _Y_ANT2)
    z_open = _Z2[0, 0]  # no current in the second gap
    assert abs(z - z_open) <= TOL * abs(z_open), (z, z_open)
