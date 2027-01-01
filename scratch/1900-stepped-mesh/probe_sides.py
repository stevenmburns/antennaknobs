"""AK#1900: the two cases `probe_dipole.py` leaves out: a step on ONE side of the
source only, and a source LONGER than its neighbours. Ratio is neighbour :
source, so a value under 1 is a long source. Same columns.

    .venv/bin/python scratch/1900-stepped-mesh/probe_sides.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from antennaknobs.builder import AntennaBuilder
from antennaknobs.engines import MomwireEngine
from antennaknobs.engines.pynec import PyNECEngine
from antennaknobs.wire_catalog import Wire

GAP, ARM = 0.25, 5.07


def dipole(left, right):
    """A 0.25 m one-segment gap; the arms' segments next to it are `left` and
    `right` times as long, over a stretch of 4 of them, then 0.25 m again."""

    class D(AntennaBuilder):
        default_params = {"freq": 14.2, "design_freq": 14.2}

        def build_wires(self):
            h = GAP / 2
            out = [Wire((0.0, -h, 0.0), (0.0, h, 0.0), 1, 1 + 0j)]
            for sign, r in ((-1, left), (1, right)):
                y1 = h + 4 * r * GAP if r < 1 else ARM
                n1 = 4 if r < 1 else max(round((ARM - h) / (r * GAP)), 1)
                out.append(Wire((0.0, sign * h, 0.0), (0.0, sign * y1, 0.0), n1))
                if r < 1:
                    n2 = round((ARM - y1) / GAP)
                    out.append(Wire((0.0, sign * y1, 0.0), (0.0, sign * ARM, 0.0), n2))
            return out

    return D()


base = None
for left, right in [(1, 1), (1, 2), (2, 2), (1, 3), (3, 3), (1, 5), (5, 5)] + [
    (a, b) for r in (0.8, 0.5, 0.33, 0.2, 0.125) for a, b in ((1, r), (r, r))
]:
    b = dipole(left, right)
    p = complex(PyNECEngine(b, ground="free").impedance()[0])
    m = complex(MomwireEngine(b, ground="free").impedance()[0])
    d = 100 * (p.real - m.real) / m.real
    base = d if base is None else base
    print(
        f"{left:5g} {right:5g}  NEC-2 {p:.3f}  bs2 {m:.3f}  dR {d:+.2f} %  "
        f"step {d - base:+.2f} %  dX {p.imag - m.imag:+.2f}"
    )
