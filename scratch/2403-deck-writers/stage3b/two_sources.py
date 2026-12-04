"""AK#2403 stage 3b: TWO current sources, where current drive and voltage
drive give different port impedances (a single source cannot tell them
apart: Z = V/I either way).

Two parallel dipoles 5 m apart, each fed through 3 m of 50 ohm from its
own virtual generator, driven 1 A and -j A. The station deck in each
dialect, on each binary, per source, against AK's engine route on that
binary (`impedance()` per source). `z_volt` is the same deck with voltage
sources of the composite's own V: what a writer that dropped the current
drive would print, which the deck must NOT match.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import warnings
from pathlib import Path
from types import MappingProxyType

import numpy as np

from antennaknobs.builder import AntennaBuilder
from antennaknobs.engines import nec2 as e2
from antennaknobs.engines import nec5 as e5
from antennaknobs.engines import nec42 as e42
from antennaknobs.nec5_station import station_deck
from antennaknobs.network import (
    TL,
    DrivenCurrent,
    Network,
    PortOnWire,
    PortVirtual,
    Wire,
)

BIN = Path(sys.executable).parent
BINARIES = [
    ("nec2", "launcher", str(BIN / "momwire-nec2c-bs2")),
    ("nec42", "launcher", str(BIN / "momwire-nec42-bs2")),
    ("nec5", "launcher", str(BIN / "momwire-nec5-bs2")),
    ("nec42", "licensed", os.path.expanduser("~/antennas/nec42-build/nec42cl")),
    ("nec5", "licensed", os.path.expanduser("~/bin/nec5-licensed")),
    ("nec2", "nec2c", "/usr/bin/nec2c"),
]
SOMM = ("finite", 13.0, 0.005)
F = 14.2
HALF = 299.792458 / F / 4 * 0.96


def network(currents=(1.0 + 0j, -1j)):
    return Network(
        ports={
            "a": PortOnWire("a"),
            "b": PortOnWire("b"),
            "ra": PortVirtual("ra"),
            "rb": PortVirtual("rb"),
        },
        branches=[
            TL(a="ra", b="a", z0=50.0, length=3.0),
            TL(a="rb", b="b", z0=50.0, length=3.0),
        ],
        sources=[
            DrivenCurrent(port="ra", current=currents[0]),
            DrivenCurrent(port="rb", current=currents[1]),
        ],
    )


class Pair(AntennaBuilder):
    default_params = MappingProxyType({"freq": F})

    def build_wires(self):
        return [
            Wire((0, -HALF, 10.0), (0, HALF, 10.0), 21, name="a"),
            Wire((5.0, -HALF, 10.0), (5.0, HALF, 10.0), 21, name="b"),
        ]

    def build_network(self):
        return network()


def engine(dialect, b, exe):
    if dialect == "nec2":
        return e2.NEC2Engine(b, ground=SOMM, nec2_exe=exe, timeout=600)
    if dialect == "nec42":
        return e42.NEC42Engine(b, ground=SOMM, nec42_exe=exe, timeout=600)
    return e5.NEC5Engine(b, ground=SOMM, nec5_exe=exe, timeout=600)


def run(dialect, exe, text):
    if dialect == "nec5":
        out = e5.run_deck(exe, text, timeout=600)
        rows = e5.NEC5Engine._parse_input_parameters(out)[0]
    else:
        run_deck = e42.run_deck if dialect == "nec42" else e2.run_deck
        rows = e2.NEC2Engine._parse_input_parameters(run_deck(exe, text, timeout=600))[
            0
        ]
    return [complex(r[2]) for r in rows]


def _half(x):
    import math  # noqa: PLC0415

    return 0.0 if x == 0 else 0.5 * 10 ** (math.floor(math.log10(abs(x))) - 4)


def _half_rel(z):
    import math  # noqa: PLC0415

    return math.hypot(_half(z.real), _half(z.imag)) / abs(z)


def y_rounding(sd, k):
    """First-order move of source k's composite Z when each entry of the
    route's five-figure Y moves by its half unit."""
    from antennaknobs.nec5_station import _driven_z  # noqa: PLC0415

    wl = 299.792458 / sd.freq_mhz
    y, names = sd.antenna_y, list(sd.antenna_ports)

    def z(yy):
        return complex(_driven_z(sd.network, yy, names, wl, None)[k])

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


def cell(dialect, kind, exe):
    b = Pair()
    eng = engine(dialect, b, exe)
    z_route = [complex(z) for z in eng.impedance()]
    sd = station_deck(b, ground=SOMM, engine=eng, dialect=dialect, title="pair")
    z = run(dialect, exe, sd.text)
    if "is a gyrator" in sd.text:
        z = [1.0 / v for v in z]
    rel = [abs(a - r) / abs(r) for a, r in zip(z, z_route, strict=True)]
    printed = [1.0 / v for v in z] if "is a gyrator" in sd.text else z
    tol = [
        sd.tolerance + _half_rel(p) + y_rounding(sd, k) for k, p in enumerate(printed)
    ]
    # The same deck with EX 0 of the same numbers (1 V, -j V): what a writer
    # that dropped the current drive would write. It must NOT match.
    v = [1.0 + 0j, -1j]
    from antennaknobs.network import Driven  # noqa: PLC0415

    class PairV(Pair):
        def build_network(self):
            n = network()
            return Network(
                ports=n.ports,
                branches=n.branches,
                sources=[
                    Driven(port="ra", voltage=v[0]),
                    Driven(port="rb", voltage=v[1]),
                ],
            )

    sv = station_deck(
        PairV(), ground=SOMM, engine=engine(dialect, PairV(), exe), dialect=dialect
    )
    z_volt = run(dialect, exe, sv.text)
    rel_volt = [abs(a - r) / abs(r) for a, r in zip(z_volt, z_route, strict=True)]
    return {
        "z_route": [[c.real, c.imag] for c in z_route],
        "z_deck": [[c.real, c.imag] for c in z],
        "rel": rel,
        "tol_knots_written": sd.tolerance,
        "tol": tol,
        "rel_if_voltage_driven": rel_volt,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="two_sources.json")
    args = ap.parse_args()
    warnings.simplefilter("ignore")
    out = []
    for dialect, kind, exe in BINARIES:
        if args.only and kind not in args.only.split(","):
            continue
        import antennaknobs.nec5_station as station  # noqa: PLC0415

        if kind == "launcher" and dialect != "nec5":
            # momwire's NEC-2 / NEC-4.2 launchers phase TL at 299.792458
            # (stage 3's RESULTS.md).
            station.NEC_C_LIGHT_MHZ_M[dialect] = 299.792458
        try:
            r = cell(dialect, kind, exe)
        except Exception as exc:  # noqa: BLE001 — a refusal is a recorded cell
            r = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        finally:
            station.NEC_C_LIGHT_MHZ_M[dialect] = 299.8
        r.update(dialect=dialect, binary=kind)
        out.append(r)
        print(json.dumps(r), flush=True)
    Path(args.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    np.set_printoptions(precision=4)
    main()
