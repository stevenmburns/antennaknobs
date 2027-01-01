"""AK#1515: what driving momwire at NEC-5's own knot changed in the census.

Joins one NEC-5 report with three momwire reports on the same decks: the
recorded one (momwire 0.53.0, NEC-2 portal), and the portal and the NEC-5
reader at one momwire. recorded -> portal is the version, portal -> nec5 is the
reader. Prints aggregates, then every deck whose status differs between the
two readers.

    python scratch/896-census/feed_point_1515.py NEC5 RECORDED PORTAL READER TREE
"""

from __future__ import annotations

import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).parent), str(ROOT / "scripts" / "nec5_corpus")]

from census_momwire import deck_feed  # noqa: E402
from census_report import load  # noqa: E402
from nec5_corpus import _DEGENERATE_OHMS, _first_z  # noqa: E402

ARMS = ("recorded", "portal", "nec5")


def pairs(nec5: dict, rows: dict) -> dict:
    """``{deck: (Z_NEC5, Z_momwire)}`` where both solve and neither is
    degenerate, the status page's own population."""
    out = {}
    for k, r in rows.items():
        zs = [_first_z(x) if x.get("status") == "ok" else None for x in (nec5[k], r)]
        if all(z is not None and abs(z) >= _DEGENERATE_OHMS for z in zs):
            out[k] = tuple(zs)
    return out


def rel(pair) -> float:
    return abs(pair[0] - pair[1]) / abs(pair[0])


def main(argv: list[str]) -> None:
    nec5 = load(Path(argv[0]))[1]
    rows = {a: load(Path(p))[1] for a, p in zip(ARMS, argv[1:4], strict=True)}
    tree = Path(argv[4])
    knot = set()
    for k in nec5:
        f = deck_feed((tree / k).read_text(errors="replace"))
        if f and f["resolved"] and f["field4"] == 2:
            knot.add(k)
    print(f"{len(knot)} of {len(nec5)} decks are fed on a knot\n")
    zs = {a: pairs(nec5, r) for a, r in rows.items()}
    common = set.intersection(*(set(z) for z in zs.values()))
    print("| decks | momwire | n | median | p75 | p90 | < 1 % | >= 10 % | X sign |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for label, keys in (
        ("its own", None),
        ("common to all three", common),
        ("common, fed on a knot", common & knot),
    ):
        for a, z in zs.items():
            use = [z[k] for k in (z if keys is None else keys)]
            r = sorted(map(rel, use))
            sign = sum(p.imag * q.imag < 0 for p, q in use)
            print(
                f"| {label} | {a} | {len(r)} | {statistics.median(r):.4f} | "
                f"{r[int(0.75 * (len(r) - 1))]:.4f} | "
                f"{r[int(0.9 * (len(r) - 1))]:.4f} | "
                f"{sum(v < 0.01 for v in r)} | {sum(v >= 0.1 for v in r)} | {sign} |"
            )
    both = (set(zs["portal"]) & set(zs["nec5"])) & knot
    moves = [
        abs(zs["nec5"][k][1] - zs["portal"][k][1]) / abs(zs["portal"][k][1])
        for k in both
    ]
    closer = sum(rel(zs["nec5"][k]) < rel(zs["portal"][k]) for k in both)
    print(
        f"\n{len(both)} knot-fed decks compared under both readers: momwire's Z "
        f"moved by a median {100 * statistics.median(moves):.2f} %, by over 0.1 % "
        f"on {sum(m > 1e-3 for m in moves)}, toward NEC-5 on {closer}\n"
    )
    old, new = rows["portal"], rows["nec5"]
    changed = [k for k in sorted(new) if new[k]["status"] != old[k]["status"]]
    print(Counter((old[k]["status"], new[k]["status"]) for k in changed).most_common())
    for k in changed:
        said = str(new[k].get("error") or old[k].get("error"))[:110]
        print(f"{old[k]['status']} -> {new[k]['status']}\t{k}\t{said}")


if __name__ == "__main__":
    main(sys.argv[1:])
