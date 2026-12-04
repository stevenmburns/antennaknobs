"""AK#2403 stage 3: run-and-match of the export decks that spell networks.

For each invented network shape and each dialect, the station deck
(`nec5_station.station_deck`, the writer behind `export_nec(networks=True)`
and `export_nec5(networks=True)`) is written on the engine route's own
antenna Y, run through a binary of that dialect, and compared with AK's
answer on the SAME binary: `NEC2Engine` / `NEC42Engine` / `NEC5Engine`
reducing the network over one deck per port.

    PYTHONPATH=src MOMWIRE_PORTAL_RUNTIME_DIR=$(mktemp -d /tmp/mwrt-XXXX) \\
      python scratch/2403-deck-writers/stage3/run_and_match.py [--licensed]

Columns: z_route (the engine's impedance()), z_deck (the binary on the
station deck), rel = |z_deck - z_route| / |z_route|, tol = the derived
bound (knots + written figures + the deck printout's rounding + the
route's five-figure Y carried through the network), and the deck's widest
card.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import warnings
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import numpy as np

import antennaknobs.nec5_station as station
from antennaknobs.builder import AntennaBuilder
from antennaknobs.engines import nec2 as e2
from antennaknobs.engines import nec5 as e5
from antennaknobs.engines import nec42 as e42
from antennaknobs.engines.momwire import C_LIGHT_MHZ_M
from antennaknobs.nec5_export import export_nec5
from antennaknobs.nec5_station import _driven_z, station_deck
from antennaknobs.nec_export import export_nec
from antennaknobs.network import (
    TL,
    Driven,
    Instance,
    Network,
    PortOnWire,
    PortVirtual,
    Shunt,
    Transformer,
    TwoPort,
    Wire,
)
from antennaknobs.station import l_network_tuner, t_network_tuner

BIN = Path(sys.executable).parent
LAUNCHER = {
    "nec2": str(BIN / "momwire-nec2c-bs2"),
    "nec42": str(BIN / "momwire-nec42-bs2"),
    "nec5": str(BIN / "momwire-nec5-bs2"),
}
LICENSED = {
    "nec42": os.path.expanduser("~/antennas/nec42-build/nec42cl"),
    "nec5": os.path.expanduser("~/bin/nec5-licensed"),
}
SOMM = ("finite", 13.0, 0.005)
MININEC = ("mininec", 13.0, 0.005)
F = 14.2
HALF = 299.792458 / F / 4 * 0.96


def _builder(network, n=21):
    class B(AntennaBuilder):
        default_params = MappingProxyType({"freq": F})

        def build_wires(self):
            return [Wire((0, -HALF, 10.0), (0, HALF, 10.0), n, name="feed")]

        def build_network(self):
            return network

    return B()


def _net(branches, source="rig", virtual=("rig",)):
    ports = {"feed": PortOnWire("feed")}
    ports.update({p: PortVirtual(p) for p in virtual})
    return Network(ports=ports, branches=branches, sources=[Driven(port=source)])


def _tuned(box):
    return Network(
        ports={"feed": PortOnWire("feed"), "rig": PortVirtual("rig")},
        branches=[Instance("match", box, rig="rig", out="feed")],
        sources=[Driven(port="rig")],
    )


SHAPES = {
    "tl_feed": lambda: _net([TL(a="rig", b="feed", z0=50.0, length=3.0)]),
    "shorted_stub": lambda: _net(
        [TL(a="feed", b="far", z0=600.0, length=1.7), Shunt(port="far", l=0.0)],
        source="feed",
        virtual=("far",),
    ),
    "open_stub": lambda: _net(
        [TL(a="feed", b="far", z0=600.0, length=1.7)],
        source="feed",
        virtual=("far",),
    ),
    "parallel_rlc_at_feed": lambda: _net(
        [Shunt(port="feed", r=400.0, l=2e-6, c=3.3e-11, parallel=True)],
        source="feed",
        virtual=(),
    ),
    "virtual_feed_tl_stub": lambda: _net(
        [
            TL(a="rig", b="feed", z0=50.0, length=3.0),
            TL(a="feed", b="far", z0=600.0, length=1.7),
            Shunt(port="far", l=0.0),
        ],
        virtual=("rig", "far"),
    ),
    "series_rlc": lambda: _net([TwoPort("rig", "feed", r=3.0, l=0.4e-6)]),
    "l_tuner": lambda: _tuned(l_network_tuner(series_l_uH=1.2, shunt_c_pF=150.0)),
    "t_tuner": lambda: _tuned(t_network_tuner(c1_pF=200.0, c2_pF=250.0, l_uH=1.5)),
    "transformer": lambda: _net([Transformer(a="rig", b="feed", n=1.5)]),
}

CASES = [(s, SOMM) for s in SHAPES] + [("virtual_feed_tl_stub", MININEC)]


def _half(x):
    return 0.0 if x == 0 else 0.5 * 10 ** (math.floor(math.log10(abs(x))) - 4)


def _printout_rounding(z):
    return math.hypot(_half(z.real), _half(z.imag)) / abs(z)


def _y_rounding(sd, builder):
    c = float(builder.c_light_mhz_m)
    wl = c / sd.freq_mhz
    cl = None if c == C_LIGHT_MHZ_M else c
    y, names = sd.antenna_y, list(sd.antenna_ports)

    def z(yy):
        return complex(_driven_z(sd.network, yy, names, wl, cl)[0])

    z0 = z(y)
    total = 0.0
    for i in range(y.shape[0]):
        for j in range(y.shape[1]):
            for step in (_half(y[i, j].real), 1j * _half(y[i, j].imag)):
                if step:
                    yy = y.copy()
                    yy[i, j] += step
                    total += abs(z(yy) - z0)
    return total / abs(z0)


def _engine(dialect, builder, ground, exe):
    if dialect == "nec2":
        return e2.NEC2Engine(builder, ground=ground, nec2_exe=exe, timeout=600)
    if dialect == "nec42":
        return e42.NEC42Engine(builder, ground=ground, nec42_exe=exe, timeout=600)
    return e5.NEC5Engine(builder, ground=ground, nec5_exe=exe, timeout=600)


def _deck_z(dialect, exe, text):
    if dialect == "nec5":
        rows = e5.NEC5Engine._parse_input_parameters(
            e5.run_deck(exe, text, timeout=600)
        )
    elif dialect == "nec42":
        rows = e2.NEC2Engine._parse_input_parameters(
            e42.run_deck(exe, text, timeout=600)
        )
    else:
        rows = e2.NEC2Engine._parse_input_parameters(
            e2.run_deck(exe, text, timeout=600)
        )
    return complex(rows[0][0][2])


def _antenna_alone_z(dialect, exe, ground):
    """The binary's own printed Z of the antenna with nothing on it, fed at
    the port: the antenna Y the deck's network sees on that binary."""
    b = _builder(
        Network(
            ports={"feed": PortOnWire("feed")},
            branches=[],
            sources=[Driven(port="feed")],
        )
    )
    if dialect == "nec5":
        text = export_nec5(b, ground=ground, design="a", rung="r", ground_name="g")
    else:
        text = export_nec(
            b,
            ground="free" if ground is None else ground,
            include_rp=False,
            dialect=dialect,
        )
    return _deck_z(dialect, exe, text)


def _aip_engine(z_ant):
    return SimpleNamespace(
        _reducer=SimpleNamespace(port_to_idx={"feed": 0}),
        _compute_y_matrix=lambda _wl: np.array([[1.0 / z_ant]]),
    )


def _zant_rounding(sd, builder, z_ant):
    """First-order move of the composite when the antenna's printed Z moves
    by its own half unit, part by part."""
    c = float(builder.c_light_mhz_m)
    wl = c / sd.freq_mhz
    cl = None if c == C_LIGHT_MHZ_M else c

    def z(za):
        return complex(_driven_z(sd.network, np.array([[1 / za]]), ["feed"], wl, cl)[0])

    z0 = z(z_ant)
    total = sum(
        abs(z(z_ant + step) - z0)
        for step in (_half(z_ant.real), 1j * _half(z_ant.imag))
        if step
    )
    return total / abs(z0)


def cell(shape, ground, dialect, exe):
    t0 = time.perf_counter()
    b = _builder(SHAPES[shape]())
    try:
        eng = _engine(dialect, b, ground, exe)
        z_route = complex(eng.impedance()[0])
        sd = station_deck(b, ground=ground, engine=eng, dialect=dialect, title=shape)
    except Exception as exc:  # noqa: BLE001 — a refusal is a recorded cell
        return {"refused": f"{type(exc).__name__}: {exc}"[:300]}
    try:
        z = _deck_z(dialect, exe, sd.text)
    except Exception as exc:  # noqa: BLE001 — a binary's refusal is a cell
        return {"deck_rejected": f"{type(exc).__name__}: {exc}"[:300]}
    tol = sd.tolerance + _printout_rounding(z) + _y_rounding(sd, b)
    # The binary's own antenna, read off its printout (the route reads NEC-2
    # currents off the CURRENTS table, which momwire's NEC-2 launcher prints
    # 0.5 % from its gap current: `NEC2Engine._check_port_run`).
    z_ant = _antenna_alone_z(dialect, exe, ground)
    sa = station_deck(b, ground=ground, engine=_aip_engine(z_ant), dialect=dialect)

    def cards(t):
        return [ln for ln in t.splitlines() if not ln.startswith("CM")]

    assert cards(sa.text) == cards(sd.text), "the deck's cards moved with the engine"
    tol_aip = sa.tolerance + _printout_rounding(z) + _zant_rounding(sa, b, z_ant)
    widest = max(
        len(ln) for ln in sd.text.splitlines() if not ln.startswith(("CM", "CE"))
    )
    return {
        "z_route": [z_route.real, z_route.imag],
        "z_composite": [sd.z_composite.real, sd.z_composite.imag],
        "z_deck": [z.real, z.imag],
        "rel": abs(z - z_route) / abs(z_route),
        "rel_composite": abs(z - sd.z_composite) / abs(sd.z_composite),
        "tol": tol,
        "z_aip": [sa.z_composite.real, sa.z_composite.imag],
        "rel_aip": abs(z - sa.z_composite) / abs(sa.z_composite),
        "tol_aip": tol_aip,
        "knots": sum(k.effect for k in sd.knots),
        "written": sd.written_effect,
        "widest": widest,
        "s": round(time.perf_counter() - t0, 2),
        "deck": sd.text,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--licensed", action="store_true")
    ap.add_argument("--out", default="stage3.json")
    ap.add_argument("--only", default="", help="binary kinds, comma-separated")
    ap.add_argument(
        "--launcher-c",
        action="store_true",
        help="write the TL cards at momwire's NEC-2 / NEC-4.2 launchers' own "
        "c (299.792458) for their cells",
    )
    args = ap.parse_args(argv)
    warnings.simplefilter("ignore")
    binaries = [(d, "launcher", LAUNCHER[d]) for d in ("nec2", "nec42", "nec5")]
    if args.licensed:
        binaries += [(d, "licensed", LICENSED[d]) for d in ("nec42", "nec5")]
        # nec2c is no licensed engine, but it is the reference NEC-2 the
        # launcher stands in for, and it is not on CI.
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
                r = cell(shape, ground, dialect, exe)
            finally:
                station.NEC_C_LIGHT_MHZ_M[dialect] = 299.8
            r.update(shape=shape, ground=ground[0], dialect=dialect, binary=kind)
            out.append(r)
            show = {k: v for k, v in r.items() if k != "deck"}
            print(json.dumps(show), flush=True)
    Path(args.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
