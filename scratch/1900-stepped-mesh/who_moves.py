"""AK#1900: on the designs `catalog.py` left apart after its refinement, which
engine moves when only the wires BESIDE the source are evened out (the note's
own remedy), and when the whole mesh is refined as `catalog.py` does.

    .venv/bin/python scratch/1900-stepped-mesh/who_moves.py DESIGN...
"""

from __future__ import annotations

import math
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from antennaknobs.cli import get_builder
from antennaknobs.engines import MomwireEngine
from antennaknobs.engines.pynec import PyNECEngine
from antennaknobs.network import as_wire
from antennaknobs.source_step import misread_steps

warnings.filterwarnings("ignore")


def refined(cls, wires, factor):
    class Refined(cls):
        def build_wires(self):
            return [
                as_wire(t)._replace(n_seg=int(t[2]) * factor) if i + 1 in wires else t
                for i, t in enumerate(super().build_wires())
            ]

    return Refined()


for name in sys.argv[1:]:
    cls = get_builder(name)
    eng = PyNECEngine(cls(), ground="free")
    src = eng._source_segments()
    past = misread_steps(eng.tups, src)
    beside = {j.outer for s in past for j in s.joints if j.ratio > 1.2}
    everywhere = {i + 1 for i in range(len(eng.tups))} - {t for t, _ in src}
    f = math.ceil(max(s.ratio for s in past) - 1e-6)
    print(f"{name}: x{f} on wires {sorted(beside)}, or on all {len(everywhere)}")
    for label, wires, factor in (
        ("as shipped", set(), 1),
        ("beside", beside, f),
        ("everywhere", everywhere, f),
    ):
        b = refined(cls, wires, factor)
        zp = complex(PyNECEngine(b, ground="free").impedance()[0])
        zm = complex(MomwireEngine(b, ground="free").impedance()[0])
        print(
            f"  {label:11s} NEC-2 {zp:22.2f}  bs2 {zm:22.2f}  "
            f"|dZ|/|Z| {100 * abs(zp - zm) / abs(zm):5.1f} %"
        )
