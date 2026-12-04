"""AK#2403 stage 3: what each export refuses, before and after.

Before is the writers as the app's downloads called them until stage 3
(``networks=False``); after is ``networks=True``, which the downloads and
``antennaknobs export`` now pass. Every catalog design, its variants left
out, plus the stage-1 invented shapes, over Sommerfeld (eps_r 13,
sigma 0.005) as the stage-1 baseline ran them.

    PYTHONPATH=src python scratch/2403-deck-writers/stage3/refusal_census.py OUT.json
    python scratch/2403-deck-writers/stage3/refusal_census.py --summary OUT.json
"""

from __future__ import annotations

import collections
import importlib
import json
import re
import sys
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[2] / "tests"))

GROUND = ("finite", 13.0, 0.005)


def shapes():
    import baseline

    from antennaknobs.cli import list_builtin_designs

    out = {}
    for d in list_builtin_designs():
        cls = importlib.import_module(f"antennaknobs.designs.{d}").Builder
        out[f"cat.{d}"] = (cls, GROUND)
    for k, (fac, g) in baseline.invented().items():
        out[k] = (fac, g)
    return out


def write(dialect, b, ground, networks):
    from antennaknobs.nec5_export import export_nec5
    from antennaknobs.nec_export import export_nec

    if dialect == "nec5":
        return export_nec5(
            b, ground=ground, design="d", rung="r", ground_name="g", networks=networks
        )
    if dialect == "nec42" and ground[0] == "mininec":
        pass  # refused by name inside the writer
    return export_nec(
        b, ground=ground, include_rp=False, dialect=dialect, networks=networks
    )


def snap(out_path):
    warnings.simplefilter("ignore")
    rows = []
    for name, (fac, ground) in shapes().items():
        for dialect in ("nec2", "nec42", "nec5"):
            for networks in (False, True):
                try:
                    write(dialect, fac(), ground, networks)
                    rows.append([name, dialect, networks, None])
                except Exception as exc:  # noqa: BLE001 — a refusal is the datum
                    rows.append(
                        [name, dialect, networks, f"{type(exc).__name__}: {exc}"]
                    )
        print(name, flush=True)
    Path(out_path).write_text(json.dumps(rows, indent=1))


# The reason a sentence names, for grouping.
REASONS = [
    ("TL/virtual-driver", "blanket TL / virtual-driver network refusal"),
    ("PortAtEnd", "PortAtEnd (free-end port)"),
    ("PortAtVertex", "PortAtVertex (vertex knot)"),
    ("distributed", "distributed (finite-gap) port"),
    ("below z=0", "buried wire (NEC-2)"),
    ("dips below", "buried wire (NEC-2)"),
    ("crosses the ground plane", "wire crossing z=0 (NEC-2)"),
    ("graded", "graded mesh (NEC-2)"),
    ("MININEC-type", "MININEC-type ground (NEC-4.2)"),
    ("high-impedance node", "high-impedance phantom node"),
    ("current source", "current source behind a network"),
    ("geometrically coincident", "coincident wires"),
    ("ends ON the ground", "wire end on the ground (NEC-5)"),
    ("lies in the ground plane", "wire in the ground plane"),
]


def reason(msg):
    for key, label in REASONS:
        if key in msg:
            return label
    return re.sub(r"\s+", " ", msg)[:90]


def summary(path):
    rows = json.loads(Path(path).read_text())
    for dialect in ("nec2", "nec42", "nec5"):
        for networks in (False, True):
            sel = [r for r in rows if r[1] == dialect and r[2] == networks]
            refused = [r for r in sel if r[3]]
            c = collections.Counter(reason(r[3]) for r in refused)
            tag = "after (networks=True)" if networks else "before"
            print(f"{dialect} {tag}: {len(sel)} shapes, {len(refused)} refused")
            for k, n in c.most_common():
                print(f"    {n:3d}  {k}")
        # what moved
        before = {r[0]: r[3] for r in rows if r[1] == dialect and not r[2]}
        after = {r[0]: r[3] for r in rows if r[1] == dialect and r[2]}
        lifted = sorted(n for n in before if before[n] and not after[n])
        still = sorted(n for n in before if before[n] and after[n])
        new = sorted(n for n in before if not before[n] and after[n])
        print(
            f"  {dialect}: lifted {len(lifted)}, still refused {len(still)}, "
            f"newly refused {len(new)}"
        )
        for n in still:
            print(f"    still: {n}: {reason(after[n])}")
        for n in new:
            print(f"    NEW: {n}: {after[n][:200]}")


if __name__ == "__main__":
    if sys.argv[1] == "--summary":
        summary(sys.argv[2])
    else:
        snap(sys.argv[1])
