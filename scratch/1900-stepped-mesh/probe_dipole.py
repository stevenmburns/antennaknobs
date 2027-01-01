"""AK#1900: how far NEC-2 misreads a stepped mesh, against the step ratio and
how many segments the joint sits from the source.

A centre-fed dipole (or a base-fed vertical over PEC) whose arms keep one mesh
while the gap wire at the feed is cut into `2k + 1` equal segments, each
`arm segment / ratio` long. k = 0 puts the joint at the source segment itself,
k = 1 one segment away, and so on. PyNEC (NEC-2) against momwire bs2 on the SAME
wires; the ratio = 1 row is the two engines' difference with no step, so the
`step` column (a row's dR minus the ratio = 1 row's) is what the step costs.

    .venv/bin/python scratch/1900-stepped-mesh/probe_dipole.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from antennaknobs.builder import AntennaBuilder
from antennaknobs.engines import MomwireEngine
from antennaknobs.engines.pynec import PyNECEngine
from antennaknobs.wire_catalog import Wire

RATIOS = (1.0, 1.2, 1.5, 1.7, 2.0, 2.4, 3.0, 4.0, 5.0, 7.0)


def dipole(seg, n_arm, ratio, k, z=0.0):
    half = seg / ratio * (2 * k + 1) / 2

    class D(AntennaBuilder):
        default_params = {"freq": 14.2, "design_freq": 14.2}

        def build_wires(self):
            a, b = (0.0, -half, z), (0.0, half, z)
            # The overall length is held, so the antenna is the same one.
            end = 5.07
            return [
                Wire((0.0, -end, z), a, n_arm),
                Wire(a, b, 2 * k + 1, 1 + 0j),
                Wire(b, (0.0, end, z), n_arm),
            ]

    return D()


def vertical(seg, n_arm, ratio, k):
    """A monopole standing on PEC, fed mid-gap just above its base."""
    gap = seg / ratio * (2 * k + 1)

    class V(AntennaBuilder):
        default_params = {"freq": 14.2, "design_freq": 14.2}

        def build_wires(self):
            a, b = (0.0, 0.0, 0.0), (0.0, 0.0, gap)
            return [
                Wire(a, b, 2 * k + 1, 1 + 0j),
                Wire(b, (0.0, 0.0, 5.07), n_arm),
            ]

    return V()


def table(label, make, ground, radius):
    for k in (0, 1, 2, 4):
        base = None
        for ratio in RATIOS:
            b = make(ratio, k)
            p = complex(
                PyNECEngine(b, ground=ground, wire_radius=radius).impedance()[0]
            )
            m = complex(
                MomwireEngine(b, ground=ground, wire_radius=radius).impedance()[0]
            )
            dr = 100 * (p.real - m.real) / m.real
            dx = p.imag - m.imag
            if base is None:
                base = (dr, dx)
            print(
                f"{label:<24} k={k} {ratio:4.1f}:1  NEC-2 {p:.3f}  bs2 {m:.3f}  "
                f"dR {dr:+6.2f} %  step {dr - base[0]:+6.2f} %  dX step "
                f"{dx - base[1]:+6.2f}",
                flush=True,
            )
        print()


if __name__ == "__main__":
    for n_arm in (10, 20, 40):
        seg = 5.07 / n_arm
        for a in (0.00051, 0.005):
            table(
                f"dipole n={n_arm} a={a * 1e3:g}mm",
                lambda r, k, seg=seg, n=n_arm: dipole(seg, n, r, k),
                "free",
                a,
            )
    for n_arm in (10, 20):
        seg = 5.07 / n_arm
        table(
            f"vertical n={n_arm}",
            lambda r, k, seg=seg, n=n_arm: vertical(seg, n, r, k),
            "pec",
            0.00051,
        )
