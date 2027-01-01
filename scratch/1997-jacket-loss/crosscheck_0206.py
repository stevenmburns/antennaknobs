"""EZNEC capture 0206 (Dipole1, 0.5 m, eps_r 2.5, 1.0 mm, loss tangent 0.01)
with the loss written as EZNEC wrote it (LD 2's R') and as momwire models it
(on the charge), loss on and off. momwire's own engines and NEC-2 (PyNEC) only:
the README's NEC-5 row is the licensed program on the same two decks.

    .venv/bin/python scratch/1997-jacket-loss/crosscheck_0206.py
"""

import math
import warnings

import numpy as np
import PyNEC
from momwire import BSplineSolver, SinusoidalGalerkinSolver, SinusoidalSolver
from momwire._wire_loading import DistributedRLC
from momwire.razor import RazorSolver

warnings.simplefilter("ignore")
F_MHZ, L, A, B, ER, TAND, N = 299.7925, 0.5, 5e-4, 1.5e-3, 2.5, 0.01, 11
A_EQ, R_P, L_P = 9.666e-4, 1.655357, 1.3184e-7  # the capture's GW and LD 2
L_P0 = 1.318335e-7  # the same jacket's L' at loss tangent 0
KNOT = 6 * L / N  # EX 4,1,6,0: the far end of segment 6
SOLVERS = {
    "bs2": (BSplineSolver, {}),
    "sg": (SinusoidalGalerkinSolver, {}),
    "sinusoidal": (SinusoidalSolver, {}),
    "razor2p": (RazorSolver, {"nec5_quadrature": True}),
}


def momwire_z(name, at, **kw):
    cls, extra = SOLVERS[name]
    s = cls(
        wires=[np.array([(0, -L / 2, 0), (0, L / 2, 0)], float)],
        n_per_edge_per_wire=[[N]],
        feeds=[(0, at, 1 + 0j)],
        wavelength=299.792458 / F_MHZ,
        **extra,
        **kw,
    )
    return complex(np.ravel(s.compute_impedance()[0])[0])


def nec2_z(r, ind):
    c = PyNEC.nec_context()
    c.get_geometry().wire(1, N, 0, -L / 2, 0, 0, L / 2, 0, A_EQ, 1, 1)
    c.geometry_complete(0)
    c.ld_card(2, 1, 0, 0, r, ind, 0)
    c.fr_card(0, 1, F_MHZ, 0)
    c.ex_card(0, 1, 6, 0, 1, 0, 0, 0, 0, 0)
    c.xq_card(0)
    return complex(c.get_input_parameters(0).get_impedance()[0])


def row(name, z0, z1):
    d = z1 - z0
    print(f"{name:34} {z0:20.3f} {z1:20.3f}  {d.real:+.3f} {d.imag:+.3f}j")


if __name__ == "__main__":
    print(f"{'':34} {'loss off':>20} {'loss on':>20}  change")
    for name in SOLVERS:
        # sinusoidal's gap is a segment: its source is the middle of segment 6.
        at = L / 2 if name == "sinusoidal" else KNOT
        jacket = {"wire_radius": A, "insulation_radius": B, "insulation_eps_r": ER}
        row(
            f"{name}, loss on the charge",
            momwire_z(name, at, **jacket),
            momwire_z(name, at, **jacket, insulation_loss_tangent=TAND),
        )

        def card(r, ind, name=name, at=at):
            rlc = [DistributedRLC("series", r, ind, 0.0)]
            return momwire_z(name, at, wire_radius=A_EQ, distributed_rlc=rlc)

        row(f"{name}, EZNEC's cards", card(0.0, L_P0), card(R_P, L_P))
    row("NEC-2 (PyNEC), EZNEC's cards", nec2_z(0.0, L_P0), nec2_z(R_P, L_P))
    print(f"R'L/2 = {R_P * L / 2:.3f} ohm, the sinusoidal-current estimate")
    assert math.isclose(KNOT, 6 * L / 11)
