"""AK scripts/bench_nec5_ground.py's Sommerfeld height sweep, NEC-5 arm only,
on the unpatched x13 build and the patched oracle, with razor2p on the same
mesh. A 5 m dipole at 28.5 MHz over (finite, 13, 0.005), 0.02-1.0 wavelength.

    OLD=... NEW=... python rerun_bench_nec5_ground.py
"""

import os
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import bench_nec5_ground as bg  # noqa: E402


def main():
    from antennaknobs.engines import MomwireEngine, NEC5Engine
    from antennaknobs.momwire_bases import BASES

    razor = BASES["razor2p"]
    print(
        "| h/λ | N | NEC-5 x13 | NEC-5 patched | |new−old|/|old| | razor2p | razor2p→old | razor2p→new |"
    )
    print("|---:|---:|---|---|---:|---|---:|---:|")
    for hl in bg.HEIGHTS_LAMBDA:
        h = hl * bg.LAM
        for n in (20, 40, 80):
            b = bg.make_builder(h, n)
            zo = NEC5Engine(
                b, ground=bg.GROUND, nec5_exe=os.environ["OLD"]
            ).impedance()[0]
            zn = NEC5Engine(
                b, ground=bg.GROUND, nec5_exe=os.environ["NEW"]
            ).impedance()[0]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                zr = MomwireEngine(
                    b,
                    solver=razor.solver,
                    solver_kwargs=dict(razor.bound),
                    ground=bg.GROUND,
                ).impedance()[0]
            print(
                f"| {hl} | {n} | {zo.real:.3f}{zo.imag:+.3f}j | {zn.real:.3f}{zn.imag:+.3f}j "
                f"| {abs(zn - zo) / abs(zo):.2e} | {zr.real:.3f}{zr.imag:+.3f}j "
                f"| {abs(zr - zo) / abs(zo):.2e} | {abs(zr - zn) / abs(zn):.2e} |",
                flush=True,
            )


if __name__ == "__main__":
    main()
