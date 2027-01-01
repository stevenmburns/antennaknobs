"""AK#2280: the split strategy against the joint search, on catalog designs.

Each case runs both from the same start: the design's own knobs, then
``--seeds`` random points of the box (every knob +/-25 % of its value, `NARROW` aside), over
average ground, with the swept-Y cache cleared before every run.

    builds    the run's own count, each a fresh design solved at every band
    Y solves  the antenna solves momwire really made. Fewer than the builds on
              bs2, whose port Y the engine caches across builds, so a joint
              run's circuit-only builds are already cheap there
    reduced   split evaluations answered from the kept Y

    OMP_NUM_THREADS=1 python scratch/2280-knob-split/bench.py [CASE ...]
        [--engines momwire:bs2,momwire:razor2p] [--seeds 2]

`results.txt` is the record: momwire 0.112.0, one BLAS thread, on a machine
busy with other work, so the builds are the measure and the seconds are not.
"""

from __future__ import annotations

import argparse
import logging
import time
import warnings

import numpy as np

from antennaknobs import band_opt
from antennaknobs.cli import get_builder, make_engine_factory
from antennaknobs.engines import momwire as engine
from antennaknobs.knob_split import builder_split
from antennaknobs.web.optimize_bands import optimize_bands, parse_bands

GROUND = ("finite", 13.0, 0.005)
SPAN = 0.25
#: The trapped fan refuses a spoke that ends inside its trap, 4.4 % down.
NARROW = {"full_length_factor": 0.04}
CASES = {
    # circuit knobs only
    "skyloop": ("loops.skyloop_lmatch", "series_L_uH shunt_C_pF", "18.1,21.2,24.9"),
    "doublet": (
        "wire.doublet_remote_tuner",
        "line_ft tuner_l_uH tuner_c_pF",
        "7.05,7.15,7.25",
    ),
    # both kinds
    "trap": (
        "multiband.trap_dipole",
        "trap_L_uH trap_C_pF outer_arm_m length_factor",
        "14.15,28.4",
    ),
    "efhw": (
        "wire.efhw_sloper",
        "comp_c_pF lmag_uH line_len_m length_factor cp_len_m",
        "14.1,21.2,28.4",
    ),
    "trapfan": (
        "multiband.trap_fan_dipole",
        "bands.0.trap_L_uH bands.0.freq_shift bands.1.trap_L_uH bands.1.freq_shift "
        "bands.0.full_length_factor bands.1.full_length_factor",
        "18.1575,21.383,24.97,28.47",
    ),
    # geometry knobs only
    "fan": (
        "multiband.twoband_fan_dipole",
        "bands.0.length bands.1.length",
        "24.97,28.47",
    ),
}


def run(case, eng, strategy, seed, solves):
    design, names, bands = CASES[case]
    builder = get_builder(design)()
    factory = make_engine_factory(eng, GROUND)
    names = names.split()
    at = {n: float(band_opt._get_path(builder, n)) for n in names}
    span = {n: NARROW.get(n.split(".")[-1], SPAN) for n in names}
    box = {n: (v * (1 - span[n]), v * (1 + span[n])) for n, v in at.items()}
    free = band_opt.free_for(builder, names, bounds=box)
    if seed:
        r = np.random.default_rng(seed)
        at = {n: a + float(r.random()) * (b - a) for n, (a, b) in box.items()}
    kw = {}
    if strategy == "split":
        kw = {"strategy": "split", "split": builder_split(builder, factory, 50.0)}
    engine.clear_z_cache()
    solves[0] = 0
    t0 = time.perf_counter()
    res = optimize_bands(
        at,
        free,
        parse_bands(bands),
        sweep_fn=band_opt.builder_sweep_fn(builder, factory, 50.0),
        **kw,
    )
    return res, time.perf_counter() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*", default=list(CASES))
    ap.add_argument("--engines", default="momwire:bs2,momwire:razor2p")
    ap.add_argument("--seeds", type=int, default=2)
    args = ap.parse_args()
    warnings.simplefilter("ignore")
    logging.disable(logging.WARNING)

    # The one call every cached-Y miss ends in.
    solves = [0]
    real = engine.mw.swept_y

    def counted(*a, **k):
        solves[0] += 1
        return real(*a, **k)

    engine.mw.swept_y = counted
    print(
        f"{'case':8} {'engine':8} {'start':>5} {'run':5} {'J start':>9} {'J end':>8} "
        f"{'builds':>6} {'Y solves':>8} {'reduced':>7} {'s':>6}  SWR per band"
    )
    for case in args.cases or CASES:
        for eng in args.engines.split(","):
            for seed in range(args.seeds + 1):
                for strategy in ("joint", "split"):
                    res, dt = run(case, eng, strategy, seed, solves)
                    # A design with no network never asks for Y.
                    has_y = get_builder(CASES[case][0])().build_network() is not None
                    ys = solves[0] if has_y else "-"
                    swr = " ".join(f"{b['swr']:.3f}" for b in res["bands_after"])
                    print(
                        f"{case:8} {eng.split(':')[1]:8} {seed or 'own':>5} "
                        f"{strategy:5} {res['objective_before']:9.3f} "
                        f"{res['objective_after']:8.4f} {res['n_solves']:6d} "
                        f"{ys:>8} {res.get('n_circuit', 0):7d} {dt:6.2f}  {swr}",
                        flush=True,
                    )


if __name__ == "__main__":
    main()
