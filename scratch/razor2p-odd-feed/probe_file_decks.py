"""Where razor2p puts the feed of an imported NEC deck whose fed wire has an
ODD segment count (study: razor2p-odd-feed).

A file design keeps the deck's own segment counts, so the catalog's parity
coercion cannot reach it. Invented decks: a 10 m, 1 mm dipole in free space
at 14.2 MHz, fed on the centre segment of 21 and of 11, and on segment 10 of
20 (the NEC-2 centre of a segment beside the middle knot). Each is read
through the same `builder_from_text` the workbench uses and placed through
`probe_feed_placements.probe`.
"""

import importlib
import sys
from pathlib import Path

from antennaknobs.file_designs import builder_from_text

sys.path.insert(0, str(Path(__file__).resolve().parent))
probe = importlib.import_module("probe_feed_placements").probe


def deck(n, seg):
    return (
        "CM invented: 10 m dipole, free space\nCE\n"
        f"GW 1 {n} 0 -5 10 0 5 10 0.001\nGE 0\n"
        f"EX 0 1 {seg} 0 1 0\nFR 0 1 0 0 14.2 0\nEN\n"
    )


CASES = {"n21_seg11": (21, 11), "n11_seg6": (11, 6), "n20_seg10": (20, 10)}

for label, (n, seg) in CASES.items():
    cls = builder_from_text(f"{label}.nec", deck(n, seg))
    rec = probe(label, cls)
    for f in rec["feeds"]:
        print(
            f"{label:10s} wire={f['wire']} edges={f['n_edges']} "
            f"n_edge={f['n_seg_edge']} n_wire={f['n_seg_wire']} "
            f"req={f['requested']:.6f} placed={f['placed']:.6f} "
            f"offset={f['offset_h']:+.3f}h"
        )
    print(f"{label:10s} node_gaps={rec['node_gaps']}")
