"""How much a half-segment feed offset moves razor2p's answer, against
razor2p fed exactly and licensed NEC-5 fed at the same centre knot (study:
razor2p-odd-feed).

Two parts, both at the CLI's engine density (40) and the CLI's ground:

``distributed``: the two catalog designs whose ports are distributed
(finite-gap) ports, the only off-centre feeds the census found. As shipped,
antennaknobs expands such a port into one sub-feed per SEGMENT CENTRE of its
gap edge, and razor2p snaps each sub-feed to a knot. Compared with the same
design whose ports are ordinary (point) gaps at the gap edge's centre knot,
on razor2p and on NEC-5 (which refuses a distributed port by name).

``parity``: the catalog sample from the brief, as shipped (razor2p gives a
fed wire an EVEN count, so a centre feed is a knot) and with razor2p handed
bs2's ODD rule instead, which is what the brief asks about: the feed then
snaps half a segment off the centre. NEC-5 fed at the centre knot of the
shipped (even) mesh is the reference.

NEC-5 runs through `NEC5Engine` with ``NEC5_EXE`` pointed at
``nec5_on_haswell.sh`` (licensed NEC-5 runs on Haswell only, as a black box).

Usage: NEC5_EXE=.../nec5_on_haswell.sh python probe_feed_offset_dz.py
Writes feed_offset_dz.json beside this file.
"""

import dataclasses
import importlib
import json
import os
import sys
import warnings
from pathlib import Path

from antennaknobs.engines import momwire as mw_engine
from antennaknobs.engines.momwire import MomwireEngine
from antennaknobs.engines.nec5 import NEC5Engine

cli = importlib.import_module("antennaknobs.cli")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
edge_of = importlib.import_module("probe_feed_placements").edge_of
RAZOR = cli.parse_engine_spec("momwire:razor2p")[1]
BS2 = cli.parse_engine_spec("momwire:bs2")[1]

DISTRIBUTED = ["wire.zepp", "wire.sterba_tl"]
SAMPLE = [
    "dipoles.dipole_turnstile",
    "dipoles.invvee",
    "dipoles.ocf_dipole",
    "beams.yagi",
    "verticals.vertical",
    "loops.quad",
    "loops.horizontal_loop",
]


def builder(name, *, point_ports=False):
    cls = cli.resolve_class(name)
    if point_ports:
        # A subclass, not an instance attribute: a builder routes attribute
        # writes to its parameters.
        class PointPorts(cls):
            def build_network(self):
                net = super().build_network()
                net.ports = {
                    k: (
                        dataclasses.replace(p, distributed=False)
                        if getattr(p, "distributed", False)
                        else p
                    )
                    for k, p in net.ports.items()
                }
                return net

        cls = PointPorts
    b = cls()
    b.nominal_nsegs = cli.engine_density("momwire:razor2p")
    return b


def ground(b):
    return cli.resolve_ground(cli._GROUND_UNSET, b)


def solve(make):
    """(Z of the driven port, advisories, engine) for one engine.

    The momwire engine absorbs momwire's warnings into ``engine.advisories``
    (what the app and the CLI show), so that is where a snap is looked for;
    the far-mesh class note every razor2p solve carries is left out."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        eng = make()
        z = complex(eng.impedance()[0])
    notes = [
        f"{a['category']}: {a['text'][:200]}"
        for a in (getattr(eng, "advisories", None) or [])
        if a.get("category") != "RazorFarMeshClass"
    ]
    notes += [
        f"{w.category.__name__}: {str(w.message)[:200]}"
        for w in caught
        if "RazorFarMesh" not in w.category.__name__
    ]
    return z, sorted(set(notes)), eng


def razor(name, **kw):
    b = builder(name, **kw)
    return solve(lambda: MomwireEngine(b, ground=ground(b), **RAZOR))


def bs2(name, **kw):
    b = builder(name, **kw)
    return solve(lambda: MomwireEngine(b, ground=ground(b), **BS2))


def nec5(name, **kw):
    b = builder(name, **kw)
    return solve(lambda: NEC5Engine(b, ground=ground(b)))


def razor_odd(name):
    """razor2p handed bs2's odd-count rule (the accident the brief asks about)."""
    real = mw_engine._parity_for_solver

    def odd(solver, solver_kwargs):
        return (
            "odd" if solver.__name__ == "RazorSolver" else real(solver, solver_kwargs)
        )

    mw_engine._parity_for_solver = odd
    try:
        return razor(name)
    finally:
        mw_engine._parity_for_solver = real


def placements(eng):
    """``[(n_seg of the fed edge, placed - requested in units of its h)]``."""
    s = eng._make_solver(wavelength=eng._wavelength_for(eng.builder.freq))
    out = []
    for p in s.feed_placements():
        _e, nseg, h, _len = edge_of(
            s.wires_polylines[p.wire], s.n_per_edge_per_wire[p.wire], p.placed
        )
        out.append((nseg, round(p.offset / h, 6)))
    return out


def rel(a, b):
    return abs(a - b) / abs(b)


def fmt(z):
    return f"{z.real:.3f}{z.imag:+.3f}j"


def main():
    if not os.environ.get("NEC5_EXE"):
        sys.exit("set NEC5_EXE (nec5_on_haswell.sh)")
    out = {"distributed": {}, "parity": {}}
    print("== distributed ports ==")
    for name in DISTRIBUTED:
        z_rd, w_rd, e_rd = razor(name)
        z_rp, w_rp, _ = razor(name, point_ports=True)
        z_bd, _, _ = bs2(name)
        z_n5, _, _ = nec5(name, point_ports=True)
        row = {
            "razor2p_distributed": fmt(z_rd),
            "razor2p_point": fmt(z_rp),
            "bs2_distributed": fmt(z_bd),
            "nec5_point": fmt(z_n5),
            "d_razor_dist_vs_point": rel(z_rd, z_rp),
            "d_razor_dist_vs_nec5": rel(z_rd, z_n5),
            "d_razor_point_vs_nec5": rel(z_rp, z_n5),
            "subfeed_offsets_h": placements(e_rd),
            "warnings_distributed": w_rd,
            "warnings_point": w_rp,
        }
        out["distributed"][name] = row
        print(name, json.dumps(row, indent=1))
    print("== parity: shipped even vs bs2's odd rule ==")
    for name in SAMPLE:
        z_e, w_e, e_e = razor(name)
        z_n5, _, _ = nec5(name)
        row = {
            "razor2p_even": fmt(z_e),
            "nec5_even": fmt(z_n5),
            "offsets_even_h": placements(e_e),
            "d_even_vs_nec5": rel(z_e, z_n5),
            "warnings_even": w_e,
        }
        try:
            z_o, w_o, e_o = razor_odd(name)
        except NotImplementedError as exc:
            row["razor2p_odd"] = f"refused: {exc}"
        else:
            row |= {
                "razor2p_odd": fmt(z_o),
                "offsets_odd_h": placements(e_o),
                "d_odd_vs_even": rel(z_o, z_e),
                "d_odd_vs_nec5": rel(z_o, z_n5),
                "warnings_odd": w_o,
            }
        out["parity"][name] = row
        print(name, json.dumps(row, indent=1))
    (HERE / "feed_offset_dz.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
