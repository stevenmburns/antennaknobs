"""AK#1900: what a mesh step near a source costs NEC-2 on every catalog design,
and whether evening the mesh out (the advisory's remedy) removes it.

Each design is solved in free space by PyNEC (NEC-2) and momwire bs2 as shipped,
then again with every wire that carries no source refined by ceil(worst step),
so the source's neighbours come down to its own length. `step` is how much of
the two engines' difference the refinement removes, as a percentage of |Z|:
    |(Zp - Zm) - (Zp' - Zm')| / |Zm'|
It is the step's own cost, free of whatever else the engines disagree about.

    .venv/bin/python scratch/1900-stepped-mesh/catalog.py OUT.jsonl
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import math
import os
import subprocess
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))


LIMIT_S = 150


def one(name: str) -> dict:
    warnings.filterwarnings("ignore")
    from antennaknobs.cli import get_builder
    from antennaknobs.engines import MomwireEngine
    from antennaknobs.engines.pynec import PyNECEngine
    from antennaknobs.network import as_wire
    from antennaknobs.source_step import misread_steps, source_steps

    cls = get_builder(name)
    b = cls()
    eng = PyNECEngine(b, ground="free")
    src = eng._source_segments()
    steps = source_steps(eng.tups, src)
    rec = {
        "design": name,
        "segments": sum(int(t[2]) for t in eng.tups),
        "steps": {
            str(k): [
                round(f((s.mean for s in steps if s.away == k), default=1.0), 3)
                for f in (min, max)
            ]
            for k in range(3)
        },
    }
    past = misread_steps(eng.tups, src)
    rec["fires"] = [[p.away, round(p.mean, 3), round(p.ratio, 3)] for p in past]
    if "--mesh" in sys.argv:
        return {**rec, "error": "not solved: over the time limit"}
    worst = max([s.ratio for s in steps], default=1.0)
    f = math.ceil(worst - 1e-6)
    fed = {eng.tups[tag - 1][:2] for tag, _ in src}
    zp = [complex(z) for z in eng.impedance()]
    zm = [complex(z) for z in MomwireEngine(b, ground="free").impedance()]
    rec["zp"], rec["zm"] = ([[z.real, z.imag] for z in zs] for zs in (zp, zm))
    if f <= 1:
        return rec

    class Even(cls):
        def build_wires(self):
            out = []
            for t in super().build_wires():
                w = as_wire(t)
                if (w.p0, w.p1) in fed or (w.p1, w.p0) in fed:
                    out.append(t)
                else:
                    out.append(w._replace(n_seg=int(w.n_seg) * f))
            return out

    e = Even()
    ze = PyNECEngine(e, ground="free")
    rec["even_segments"] = sum(int(t[2]) for t in ze.tups)
    rec["even_ratio"] = max(
        [s.ratio for s in source_steps(ze.tups, ze._source_segments())], default=1.0
    )
    zpe = [complex(z) for z in ze.impedance()]
    zme = [complex(z) for z in MomwireEngine(e, ground="free").impedance()]
    rec["zp_even"], rec["zm_even"] = (
        [[z.real, z.imag] for z in zs] for zs in (zpe, zme)
    )
    rec["refine"] = f
    rows = list(zip(zp, zm, zpe, zme, strict=True))
    rec["step_pct"] = max(
        100 * abs((p - m) - (pe - me)) / abs(me) for p, m, pe, me in rows
    )
    rec["before_pct"] = max(100 * abs(p - m) / abs(m) for p, m, _, _ in rows)
    rec["after_pct"] = max(100 * abs(p - m) / abs(m) for _, _, p, m in rows)
    return rec


def child(name: str) -> dict:
    env = dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")
    cmd = [sys.executable, __file__, "--one", name]
    run = dict(capture_output=True, text=True, env=env)
    try:
        p = subprocess.run(cmd, timeout=LIMIT_S, **run)
    except subprocess.TimeoutExpired:
        # The mesh alone: whether the note fires needs no solve.
        p = subprocess.run([*cmd, "--mesh"], **run)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"design": name, "error": (p.stderr.strip().splitlines() or ["?"])[-1]}


if __name__ == "__main__":
    if sys.argv[1] == "--one":
        print(json.dumps(one(sys.argv[2])))
        sys.exit()
    import antennaknobs.web.examples  # noqa: F401 — the registry, before the adapter
    from antennaknobs.web.adapter import list_designs

    names = list_designs()
    with cf.ThreadPoolExecutor(6) as ex, open(sys.argv[1], "w") as fh:
        for rec in ex.map(child, names):
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
