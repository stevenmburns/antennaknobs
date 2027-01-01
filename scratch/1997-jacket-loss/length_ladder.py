"""The jacket's loss on the charge (momwire's model) against the same loss as
LD 2's series R' (EZNEC's card), over the dipole's length: why no writer here
emits the R'. Capture 0206's wire and jacket, momwire bs2, 81 segments.

    .venv/bin/python scratch/1997-jacket-loss/length_ladder.py
"""

import math
import warnings

import numpy as np
from momwire import BSplineSolver
from momwire._wire_loading import DistributedRLC

warnings.simplefilter("ignore")
A, B, ER, TAND = 5e-4, 1.5e-3, 2.5, 0.01
WL = 299.792458 / 299.7925


def z(length, **kw):
    s = BSplineSolver(
        wires=[np.array([(0, 0, -length / 2), (0, 0, length / 2)], float)],
        n_per_edge_per_wire=[[81]],
        feeds=[(0, length / 2, 1 + 0j)],
        wavelength=WL,
        wire_radius=A,
        insulation_radius=B,
        insulation_eps_r=ER,
        **kw,
    )
    return complex(np.ravel(s.compute_impedance()[0])[0])


# Z' = j w (mu0/2pi) ln(b/a) (1 - 1/eps*), less its loss-free value, as R' and L'.
OMEGA = 2 * math.pi * 299792458.0 / WL
EXTRA = 1j * OMEGA * 2e-7 * math.log(B / A) * (1 / ER - 1 / (ER * (1 - 1j * TAND)))
SERIES = [DistributedRLC("series", EXTRA.real, EXTRA.imag / OMEGA, 0.0)]

if __name__ == "__main__":
    print(f"R' = {EXTRA.real:.5f} ohm/m (the capture's card: 1.655357)")
    print("length/wl     Z, loss off        dR charge   dR series   series/charge")
    for x in (0.1, 0.2, 0.3, 0.4, 0.46, 0.5, 0.6, 1.0, 1.25, 1.5, 2.0):
        z0 = z(x * WL)
        dc = z(x * WL, insulation_loss_tangent=TAND) - z0
        ds = z(x * WL, distributed_rlc=SERIES) - z0
        print(
            f"{x:6.2f} {z0:22.2f} {dc.real:+10.4f} {ds.real:+11.4f} "
            f"{ds.real / dc.real:12.3f}"
        )
