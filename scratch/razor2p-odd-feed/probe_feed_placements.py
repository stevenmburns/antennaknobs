"""Where razor2p puts every feed of every catalog design, as antennaknobs
meshes it (study: razor2p-odd-feed).

For each design under ``antennaknobs.designs`` (default params, the razor2p
engine density, the CLI's ground), build ``MomwireEngine`` on
``momwire:razor2p`` exactly as the CLI's factory does, construct the solver
the engine would solve with, and read the solver's own ``feed_placements()``.
No solve runs. For each feed it reports the fed edge's segment count, the
segment length h there, and ``placed - requested`` in units of h. Node-gap
ports (knot sources by construction) are counted separately.

Usage: python probe_feed_placements.py [design ...]  (default: the catalog)
Writes feed_placements.jsonl beside this file.
"""

import importlib
import json
import sys
import traceback
import warnings
from pathlib import Path

import numpy as np

import antennaknobs.designs
from antennaknobs.engines.momwire import MomwireEngine

# `antennaknobs.cli` is shadowed by the package's `cli` function.
cli = importlib.import_module("antennaknobs.cli")
HERE = Path(__file__).resolve().parent
ENGINE = "momwire:razor2p"


def catalog():
    root = Path(antennaknobs.designs.__file__).resolve().parent
    out = []
    for fam in sorted(p for p in root.iterdir() if p.is_dir()):
        if fam.name.startswith("_"):
            continue
        out += [
            f"{fam.name}.{m.stem}"
            for m in sorted(fam.glob("*.py"))
            if not m.stem.startswith("_")
        ]
    return out


def edge_of(polyline, npe, arc):
    """(edge index, n_seg on that edge, h on that edge) at arclength `arc`."""
    pl = np.asarray(polyline, dtype=float)
    lengths = np.linalg.norm(np.diff(pl, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(lengths)])
    e = int(np.clip(np.searchsorted(cum, arc, side="right") - 1, 0, len(lengths) - 1))
    return e, int(npe[e]), float(lengths[e] / npe[e]), float(cum[-1])


def probe(name, cls=None):
    cls = cls or cli.resolve_class(name)
    builder = cls()
    n = cli.engine_density(ENGINE)
    if "nominal_nsegs" not in getattr(type(builder), "default_params", {}):
        builder.nominal_nsegs = n
    ground = cli.resolve_ground(cli._GROUND_UNSET, builder)
    _engine, kw = cli.parse_engine_spec(ENGINE)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        eng = MomwireEngine(builder, ground=ground, **kw)
        freq = float(getattr(builder, "design_freq", None) or builder.freq)
        solver = eng._make_solver(wavelength=eng._wavelength_for(freq))
        placements = solver.feed_placements()
    rows = []
    for k, (p, (w, arc, _v)) in enumerate(zip(placements, solver.feeds, strict=True)):
        e, nseg, h, total = edge_of(
            solver.wires_polylines[w], solver.n_per_edge_per_wire[w], p.placed
        )
        rows.append(
            {
                "feed": k,
                "wire": int(w),
                "arc_asked": None if arc is None else float(arc),
                "requested": float(p.requested),
                "placed": float(p.placed),
                "edge": e,
                "n_edges": len(solver.n_per_edge_per_wire[w]),
                "n_seg_edge": nseg,
                "n_seg_wire": int(sum(solver.n_per_edge_per_wire[w])),
                "h": h,
                "wire_len": total,
                "offset_h": float(p.offset) / h,
            }
        )
    return {
        "design": name,
        "freq": freq,
        "nominal_nsegs": builder.nominal_nsegs,
        "ground": repr(ground),
        "feeds": rows,
        "node_gaps": len(getattr(solver, "node_gaps", None) or []),
        "junction_ports": len(getattr(solver, "junction_ports", None) or []),
        "warnings": sorted({f"{w.category.__name__}: {w.message}" for w in caught}),
    }


def main(argv):
    names = argv or catalog()
    out = HERE / "feed_placements.jsonl"
    with out.open("w") as fh:
        for name in names:
            try:
                rec = probe(name)
            except Exception as exc:  # noqa: BLE001 — a census row, not a crash
                rec = {
                    "design": name,
                    "error": f"{type(exc).__name__}: {exc}",
                    "trace": traceback.format_exc(limit=3),
                }
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            if "error" in rec:
                print(f"{name:40s} ERROR {rec['error'][:90]}")
                continue
            offs = [f"{r['n_seg_edge']}:{r['offset_h']:+.3f}h" for r in rec["feeds"]]
            print(
                f"{name:40s} feeds={len(rec['feeds'])} gaps={rec['node_gaps']} "
                f"jp={rec['junction_ports']} {' '.join(offs)[:120]}"
            )


if __name__ == "__main__":
    main(sys.argv[1:])
