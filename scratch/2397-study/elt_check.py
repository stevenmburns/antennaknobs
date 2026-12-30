"""AK#2397: both paths on a deck, Z and a summary of the solver inputs.

Usage: elt_check.py DECK.nec [dialect]

Prints the NEC-5 drop-in's Z, antennaknobs' Z with feed_break off (today's
default) and on, and for each run the fed wire's mesh and how its ports are
spelled (delta-gap ``feeds`` vs ``node_gaps``).
"""

import sys
from pathlib import Path

from capture import CAPTURED, HERE, ak_z, dropin_z


def summary(kw):
    feeds = kw.get("feeds") or []
    gaps = kw.get("node_gaps") or []
    npe = kw["n_per_edge_per_wire"]
    return (
        f"{len(kw['wires'])} wires, {sum(map(sum, npe))} segments, "
        f"{len(feeds)} delta gaps, {len(gaps)} node gaps; "
        f"first feeds {feeds[:2]} gaps {gaps[:2]}; wire 0 edges {npe[0]}"
    )


if __name__ == "__main__":
    deck = Path(sys.argv[1]).read_text()
    dialect = sys.argv[2] if len(sys.argv) > 2 else "nec5"
    work = HERE / "work"
    work.mkdir(exist_ok=True)
    CAPTURED.clear()
    (zd,), _ = dropin_z(deck, work)
    print(f"drop-in        {zd.real:9.4f} {zd.imag:+9.4f}j  {summary(CAPTURED[-1])}")
    for fb in (False, True):
        CAPTURED.clear()
        (za,), eng = ak_z(deck, dialect, {"feed_break": fb})
        rel = abs(za - zd) / abs(zd)
        print(
            f"AK fb={fb!s:5s}    {za.real:9.4f} {za.imag:+9.4f}j  {rel:.2e}  "
            f"{summary(CAPTURED[-1])}  knot_sites={eng.knot_sites}"
        )
