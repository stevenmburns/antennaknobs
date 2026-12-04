"""AK#2403 stage 3: the catalog's network designs, exported with their
network spelled in NEC-2 and NEC-4.2, run against AK's engine route on the
same binary.

nec2c stands in for NEC-2 (momwire's NEC-2 launcher reads its route's Y off
a currents table 0.5 % from its own gap current, `NEC2Engine._check_port_run`);
NEC-4.2 is the licensed binary and momwire's launcher. The NEC-5 twin is
`tests/test_nec5_export_networks.py`'s catalog test.

    PYTHONPATH=src python scratch/2403-deck-writers/stage3/catalog_check.py OUT.json
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import time
import warnings
from pathlib import Path

from antennaknobs.cli import list_builtin_designs
from antennaknobs.engines import nec2 as e2
from antennaknobs.engines import nec42 as e42
from antennaknobs.engines.nec5 import _network_needs_reducer
from antennaknobs.nec_export import export_nec
from antennaknobs.network import as_wire

GROUND = ("finite", 13.0, 0.005)
BINARIES = [
    ("nec2", "nec2c", "/usr/bin/nec2c"),
    ("nec42", "licensed", os.path.expanduser("~/antennas/nec42-build/nec42cl")),
    ("nec42", "launcher", str(Path(sys.executable).parent / "momwire-nec42-bs2")),
]
MAX_SEGMENTS = 800


def main(out):
    warnings.simplefilter("ignore")
    rows = []
    for d in list_builtin_designs():
        cls = importlib.import_module(f"antennaknobs.designs.{d}").Builder
        b = cls()
        if b.build_network() is None or not _network_needs_reducer(b.build_network()):
            continue
        nseg = sum(int(as_wire(t).n_seg) for t in b.build_wires())
        if nseg > MAX_SEGMENTS:
            rows.append({"design": d, "skipped": f"{nseg} segments"})
            continue
        for dialect, kind, exe in BINARIES:
            r = {"design": d, "dialect": dialect, "binary": kind}
            t0 = time.perf_counter()
            try:
                text = export_nec(
                    cls(),
                    ground=GROUND,
                    include_rp=False,
                    dialect=dialect,
                    networks=True,
                )
            except Exception as exc:  # noqa: BLE001 — a refusal is the datum
                r["refused"] = f"{type(exc).__name__}: {exc}"[:300]
                rows.append(r)
                print(json.dumps(r), flush=True)
                continue
            run = e42.run_deck if dialect == "nec42" else e2.run_deck
            cls_e = e42.NEC42Engine if dialect == "nec42" else e2.NEC2Engine
            kw = "nec42_exe" if dialect == "nec42" else "nec2_exe"
            try:
                out_text = run(exe, text, timeout=900)
                z = complex(e2.NEC2Engine._parse_input_parameters(out_text)[0][0][2])
                eng = cls_e(cls(), ground=GROUND, timeout=900, **{kw: exe})
                zr = complex(eng.impedance()[0])
                r.update(
                    z_deck=[z.real, z.imag],
                    z_route=[zr.real, zr.imag],
                    rel=abs(z - zr) / abs(zr),
                    tuner="self-tuning tuner" in text,
                    reduced="REDUCED" in text,
                    widest=max(len(ln) for ln in text.splitlines()),
                )
            except Exception as exc:  # noqa: BLE001 — record and go on
                r["error"] = f"{type(exc).__name__}: {exc}"[:300]
            r["s"] = round(time.perf_counter() - t0, 1)
            rows.append(r)
            print(json.dumps(r), flush=True)
    Path(out).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
