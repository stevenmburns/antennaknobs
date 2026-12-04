"""AK#2403 stage 3b: run-and-match of station decks driven by a CURRENT
source (`DrivenCurrent`), in the three dialects.

Stage 3's harness (`../stage3/run_and_match.py`) with the shapes driven by
current. NEC-2 spells the source as a gyrator, whose printout is 1/Z of the
node it drives: the readout is inverted before it is compared.

    PYTHONPATH=src MOMWIRE_PORTAL_RUNTIME_DIR=$(mktemp -d /tmp/mwrt-XXXX) \\
      python scratch/2403-deck-writers/stage3b/run_and_match.py [--licensed]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import warnings
from pathlib import Path

import antennaknobs.nec5_station as station
from antennaknobs.network import (
    TL,
    DrivenCurrent,
    Network,
    PortOnWire,
    PortVirtual,
    Shunt,
    TwoPort,
)

_spec = importlib.util.spec_from_file_location(
    "stage3", Path(__file__).resolve().parent.parent / "stage3" / "run_and_match.py"
)
s3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s3)


def _net(branches, source="rig", virtual=("rig",), current=1.0 + 0j):
    ports = {"feed": PortOnWire("feed")}
    ports.update({p: PortVirtual(p) for p in virtual})
    return Network(
        ports=ports,
        branches=branches,
        sources=[DrivenCurrent(port=source, current=current)],
    )


SHAPES = {
    # A current source at the generator, 3 m of 50 ohm to the feed.
    "cur_tl_feed": lambda: _net([TL(a="rig", b="feed", z0=50.0, length=3.0)]),
    # A current source ON the real feed, an open stub across it.
    "cur_feed_open_stub": lambda: _net(
        [TL(a="feed", b="far", z0=600.0, length=1.7)],
        source="feed",
        virtual=("far",),
        current=0.5 + 0.25j,
    ),
    # The 12-02 shape driven by current.
    "cur_virtual_feed_tl_stub": lambda: _net(
        [
            TL(a="rig", b="feed", z0=50.0, length=3.0),
            TL(a="feed", b="far", z0=600.0, length=1.7),
            Shunt(port="far", l=0.0),
        ],
        virtual=("rig", "far"),
    ),
    # A series RLC between a current generator and the feed.
    "cur_series_rlc": lambda: _net([TwoPort("rig", "feed", r=3.0, l=0.4e-6)]),
}

CASES = [(s, s3.SOMM) for s in SHAPES] + [("cur_virtual_feed_tl_stub", s3.MININEC)]


_raw_deck_z = s3._deck_z
_raw_rounding = s3._printout_rounding
# An inverted readout -> the value the binary printed.
_PRINTED: dict[complex, complex] = {}


def _deck_z(dialect, exe, text):
    z = _raw_deck_z(dialect, exe, text)
    # NEC-2's gyrator prints 1/Z of the node it drives (B = 1 S). The
    # antenna-alone deck (voltage-driven) reads as printed.
    if "is a gyrator" not in text:
        return z
    _PRINTED[1.0 / z] = z
    return 1.0 / z


def _printout_rounding(z):
    """The printout's rounding, taken on the number the binary PRINTED: for a
    gyrator that is 1/Z, whose five figures are a different relative step."""
    return _raw_rounding(_PRINTED.get(z, z))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--licensed", action="store_true")
    ap.add_argument("--out", default="stage3b.json")
    ap.add_argument("--only", default="", help="binary kinds, comma-separated")
    ap.add_argument("--launcher-c", action="store_true")
    args = ap.parse_args(argv)
    warnings.simplefilter("ignore")
    s3.SHAPES = SHAPES
    s3._deck_z = _deck_z
    s3._printout_rounding = _printout_rounding
    binaries = [(d, "launcher", s3.LAUNCHER[d]) for d in ("nec2", "nec42", "nec5")]
    if args.licensed:
        binaries += [(d, "licensed", s3.LICENSED[d]) for d in ("nec42", "nec5")]
        binaries.append(("nec2", "nec2c", "/usr/bin/nec2c"))
    if args.only:
        binaries = [x for x in binaries if x[1] in args.only.split(",")]
    out = []
    for shape, ground in CASES:
        for dialect, kind, exe in binaries:
            patch = args.launcher_c and kind == "launcher" and dialect != "nec5"
            if patch:
                station.NEC_C_LIGHT_MHZ_M[dialect] = 299.792458
            try:
                r = s3.cell(shape, ground, dialect, exe)
            finally:
                station.NEC_C_LIGHT_MHZ_M[dialect] = 299.8
            r.update(shape=shape, ground=ground[0], dialect=dialect, binary=kind)
            out.append(r)
            show = {k: v for k, v in r.items() if k != "deck"}
            print(json.dumps(show), flush=True)
    Path(args.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
