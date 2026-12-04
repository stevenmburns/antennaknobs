"""AK#2403 stage 3b: what each network export refuses, stage 3 against 3b.

Stage 3's census (`../stage3/refusal_census.py`: every catalog design plus
the stage-1 invented shapes, over Sommerfeld, ``networks=False`` and
``True``), with the shapes this stage is about added: the five EZNEC
fixtures that drive a virtual segment with a current source (each at its own
frequency and ground) and the invented current-source shapes of
`run_and_match.py`. Run once per code version, then compare:

    PYTHONPATH=<stage 3 src> python .../stage3b/refusal_census.py snap before.json
    PYTHONPATH=src           python .../stage3b/refusal_census.py snap after.json
    python .../stage3b/refusal_census.py cmp before.json after.json
"""

from __future__ import annotations

import importlib.util
import json
import sys
import warnings
from pathlib import Path

import antennaknobs  # first: `baseline` prepends this slot's src otherwise

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
print("antennaknobs from", antennaknobs.__file__, flush=True)
_spec = importlib.util.spec_from_file_location(
    "census3", HERE.parent / "stage3" / "refusal_census.py"
)
c3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(c3)

FIXTURES = [
    "20m-10m-GP-WA7ARK",
    "20m-2-Dipoles-1-CF",
    "K6STI-RX-Loop",
    "W6NBC_40m_Vert_2El_OVF",
    "Basic-NEC5-DLoop-Vert-Inv",
]


def shapes():
    out = c3.shapes()
    from antennaknobs.file_designs import builder_from_file

    for name in FIXTURES:
        cls = builder_from_file(
            ROOT / "tests" / "fixtures" / "ez_lonney9_1958" / f"{name}.ez"
        )
        out[f"ez.{name}"] = (cls, cls.file_ground)
    sys.path.insert(0, str(HERE))
    import run_and_match as rm

    for k, fac in rm.SHAPES.items():
        out[f"inv.{k}"] = ((lambda f=fac: rm.s3._builder(f())), rm.s3.SOMM)
    return out


def snap(out_path):
    warnings.simplefilter("ignore")
    rows = []
    for name, (fac, ground) in shapes().items():
        for dialect in ("nec2", "nec42", "nec5"):
            try:
                c3.write(dialect, fac(), ground, True)
                rows.append([name, dialect, True, None])
            except Exception as exc:  # noqa: BLE001 — a refusal is the datum
                rows.append([name, dialect, True, f"{type(exc).__name__}: {exc}"])
        print(name, flush=True)
    Path(out_path).write_text(json.dumps(rows, indent=1))


NAMES = {"nec2": "NEC-2", "nec42": "NEC-4.2", "nec5": "NEC-5"}


def cmp(before_path, after_path):
    before = {(r[0], r[1]): r[3] for r in json.loads(Path(before_path).read_text())}
    after = {(r[0], r[1]): r[3] for r in json.loads(Path(after_path).read_text())}
    bad = 0
    for dialect in ("nec2", "nec42", "nec5"):
        keys = sorted(k for k in after if k[1] == dialect)
        rb = [k for k in keys if before.get(k)]
        ra = [k for k in keys if after[k]]
        lifted = [k for k in rb if not after[k]]
        new = [k for k in ra if not before.get(k)]
        print(
            f"{dialect}: {len(keys)} shapes; refused before {len(rb)}, after "
            f"{len(ra)}; lifted {len(lifted)}, newly refused {len(new)}"
        )
        for k in lifted:
            print(f"    lifted: {k[0]}: {c3.reason(before[k])}")
        for k in new:
            bad += 1
            print(f"    NEW: {k[0]}: {after[k][:200]}")
        from collections import Counter

        for label, n in Counter(c3.reason(after[k]) for k in ra).most_common():
            print(f"    still {n:3d}  {label}")
        # every remaining sentence names its dialect
        for k in ra:
            if NAMES[dialect] not in after[k] and not (
                dialect == "nec42" and "NEC-4" in after[k]
            ):
                bad += 1
                print(f"    UNNAMED DIALECT: {k[0]}: {after[k][:200]}")
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1] == "snap":
        snap(sys.argv[2])
    else:
        raise SystemExit(cmp(sys.argv[2], sys.argv[3]))
