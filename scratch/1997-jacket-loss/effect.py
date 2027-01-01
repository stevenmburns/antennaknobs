"""Feed resistance of a 14.1 MHz half-wave dipole in free space with and
without the jacket's loss tangent, for the catalog's thin and middle PVC wires.
momwire bs2; each wire cut to resonance at loss tangent 0.

    .venv/bin/python scratch/1997-jacket-loss/effect.py
"""

import warnings
from types import MappingProxyType

from antennaknobs import AntennaBuilder
from antennaknobs.engines.momwire import MomwireEngine

warnings.simplefilter("ignore")


class Dipole(AntennaBuilder):
    default_params = MappingProxyType(
        {
            "freq": 14.1,
            "length": 10.0,
            "wire_type": "18-awg-pvc",
            "insulation_loss_tangent": 0.0,
        }
    )

    def build_wires(self):
        h = self.length / 2
        return [((0.0, -h, 0.0), (0.0, h, 0.0), 41, 1 + 0j)]


def solve(wire, length, tand):
    b = Dipole()
    b.wire_type, b.length, b.insulation_loss_tangent = wire, length, tand
    e = MomwireEngine(b, ground=None)
    z = e.impedance()[0]
    e.current_distribution()
    return complex(z), 1 - e._excited_efficiency


if __name__ == "__main__":
    print("wire         length m  tan d      Z ohm            dR     wire loss")
    for wire in ("18-awg-pvc", "28-awg-pvc"):
        lo, hi = 9.0, 11.0
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if solve(wire, mid, 0.0)[0].imag < 0 else (lo, mid)
        z0 = solve(wire, lo, 0.0)[0]
        for tand in (0.0, 0.01, 0.05, 0.16):
            z, loss = solve(wire, lo, tand)
            print(
                f"{wire} {lo:9.3f} {tand:6.2f} {z:18.2f} {z.real - z0.real:+8.2f} "
                f"{100 * loss:7.1f} %"
            )
