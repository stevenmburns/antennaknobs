"""AK#2403 stage 3b: the five EZNEC fixtures that drive a virtual segment
with a current source (plus the two that never refused), as station decks
run on each binary against AK's engine route on that binary.

For each fixture, at the file's frequency and ground, in each dialect: the
station deck measured on the route engine (its cards are the shipped deck's:
asserted), run through the binary; the printout per source against the
route's `impedance()`. A NEC-2 gyrator's printout is 1/Z of its node.
tol = knots + written figures (the writer's own) + the printout's rounding
(on the printed number) + the route's five-figure Y carried through the
network, first order.

    PYTHONPATH=src MOMWIRE_PORTAL_RUNTIME_DIR=$(mktemp -d /tmp/mwrt-XXXX) \\
      python scratch/2403-deck-writers/stage3b/fixtures_run.py out.json [kinds]
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import warnings
from pathlib import Path

import numpy as np

import antennaknobs.nec5_station as station
from antennaknobs.engines import nec2 as e2
from antennaknobs.engines import nec5 as e5
from antennaknobs.engines import nec42 as e42
from antennaknobs.engines.momwire import C_LIGHT_MHZ_M
from antennaknobs.file_designs import builder_from_file

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "ez_lonney9_1958"
NAMES = [
    "20m-10m-GP-WA7ARK",
    "20m-2-Dipoles-1-CF",
    "K6STI-RX-Loop",
    "W6NBC_40m_Vert_2El_OVF",
    "Basic-NEC5-DLoop-Vert-Inv",
    "40m-Dipole",
    "Basic-NEC5-Dipole-40m",
]
BIN = Path(sys.executable).parent
BINARIES = [
    ("nec2", "launcher", str(BIN / "momwire-nec2c-bs2")),
    ("nec42", "launcher", str(BIN / "momwire-nec42-bs2")),
    ("nec5", "launcher", str(BIN / "momwire-nec5-bs2")),
    ("nec2", "nec2c", "/usr/bin/nec2c"),
    ("nec42", "licensed", os.path.expanduser("~/antennas/nec42-build/nec42cl")),
    ("nec5", "licensed", os.path.expanduser("~/bin/nec5-licensed")),
]


def _half(x):
    return 0.0 if x == 0 else 0.5 * 10 ** (math.floor(math.log10(abs(x))) - 4)


def _rounding(z):
    return math.hypot(_half(z.real), _half(z.imag)) / abs(z)


def _y_rounding(sd, builder, k):
    c = float(builder.c_light_mhz_m)
    wl = c / sd.freq_mhz
    cl = None if c == C_LIGHT_MHZ_M else c
    y, names = sd.antenna_y, list(sd.antenna_ports)

    def z(yy):
        return complex(station._driven_z(sd.network, yy, names, wl, cl)[k])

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


def _engine(dialect, b, ground, exe):
    if dialect == "nec2":
        return e2.NEC2Engine(b, ground=ground, nec2_exe=exe, timeout=900)
    if dialect == "nec42":
        return e42.NEC42Engine(b, ground=ground, nec42_exe=exe, timeout=900)
    return e5.NEC5Engine(b, ground=ground, nec5_exe=exe, timeout=900)


def _run(dialect, exe, text):
    if dialect == "nec5":
        rows = e5.NEC5Engine._parse_input_parameters(
            e5.run_deck(exe, text, timeout=900)
        )
    else:
        rd = e42.run_deck if dialect == "nec42" else e2.run_deck
        rows = e2.NEC2Engine._parse_input_parameters(rd(exe, text, timeout=900))
    return [complex(r[2]) for r in rows[0]]


def _cards(t):
    return [ln for ln in t.splitlines() if not ln.startswith("CM")]


def cell(name, dialect, exe, aip=False):
    """With ``aip`` (momwire's NEC-2 / NEC-4.2 launchers), the comparator is
    AK's reducer on the binary's Y read off its AIP rows (`aip_y`), since
    those launchers print their CURRENTS table apart from their gap current."""
    cls = builder_from_file(FIXTURES / f"{name}.ez")
    b = cls()
    ground = cls.file_ground
    eng = _engine(dialect, b, ground, exe)
    try:
        if aip:
            from aip_y import AipEngine  # noqa: PLC0415

            eng = AipEngine(eng)
        sd = station.station_deck(b, ground=ground, engine=eng, dialect=dialect)
        z_route = (
            [
                complex(z)
                for z in np.atleast_1d(
                    station._driven_z(
                        sd.network,
                        sd.antenna_y,
                        list(sd.antenna_ports),
                        float(b.c_light_mhz_m) / sd.freq_mhz,
                        None
                        if float(b.c_light_mhz_m) == C_LIGHT_MHZ_M
                        else float(b.c_light_mhz_m),
                    )
                )
            ]
            if aip
            else [complex(z) for z in eng.impedance()]
        )
    except Exception as exc:  # noqa: BLE001 — a refusal is a recorded cell
        return {"refused": f"{type(exc).__name__}: {exc}"[:300]}
    shipped = station.station_deck(cls(), ground=ground, dialect=dialect)
    assert _cards(shipped.text) == _cards(sd.text), "cards moved with the engine"
    printed = _run(dialect, exe, sd.text)
    z = [1.0 / p for p in printed] if "is a gyrator" in sd.text else printed
    rel = [abs(a - r) / abs(r) for a, r in zip(z, z_route, strict=True)]
    tol = [
        sd.tolerance + _rounding(p) + _y_rounding(sd, b, k)
        for k, p in enumerate(printed)
    ]
    return {
        "z_route": [[c.real, c.imag] for c in z_route],
        "z_deck": [[c.real, c.imag] for c in z],
        "rel": rel,
        "tol": tol,
        "ok": all(r <= t for r, t in zip(rel, tol, strict=True)),
        "excite": [ln for ln in sd.text.splitlines() if ln.startswith("EX")],
        "deck": sd.text,
    }


def main(out, kinds=""):
    warnings.simplefilter("ignore")
    rows = []
    for name in NAMES:
        for dialect, kind, exe in BINARIES:
            if kinds and kind not in kinds.split(","):
                continue
            t0 = time.perf_counter()
            if kind == "launcher" and dialect != "nec5":
                station.NEC_C_LIGHT_MHZ_M[dialect] = 299.792458
            try:
                r = cell(
                    name, dialect, exe, aip=kind == "launcher" and dialect != "nec5"
                )
            except Exception as exc:  # noqa: BLE001 — recorded, not raised
                r = {"error": f"{type(exc).__name__}: {exc}"[:400]}
            finally:
                station.NEC_C_LIGHT_MHZ_M[dialect] = 299.8
            r.update(fixture=name, dialect=dialect, binary=kind)
            r["s"] = round(time.perf_counter() - t0, 1)
            rows.append(r)
            print(json.dumps({k: v for k, v in r.items() if k != "deck"}), flush=True)
    Path(out).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
