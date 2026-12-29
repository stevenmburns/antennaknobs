"""Regenerate the in-app current convergence fixture (AK#2467).

    PYTHONPATH=src python scripts/gen_current_convergence_fixture.py

writes ``src/antennaknobs/web/frontend/src/__tests__/fixtures/
currentConvergenceInvvee.json``: the invvee's density ladder on bs2 over the
default ground, as ``/param_sweep`` with ``currents: true`` streams it (each
rung's ``current_along``, what the app's chart reads), and the CLI's own
numbers for the same design, cell and ladder, read from
``antennaknobs analyze --analysis "current convergence" --csv``: each rung's
rel L2 against the finest rung, its mesh step (AK#2472: the wires whose
solved count changed model at that rung, ``wire 3: 1→3``, empty for none)
and the fitted order (`current_convergence.order`). pytest (``tests/test_current_convergence_2467.py``) holds the file to
a fresh CLI run and a fresh server stream; vitest (``currentConvergence.
test.ts``) holds the app's arithmetic over the rungs to the CLI's numbers.
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = (
    ROOT
    / "src/antennaknobs/web/frontend/src/__tests__/fixtures/currentConvergenceInvvee.json"
)
COMMAND = "PYTHONPATH=src python scripts/gen_current_convergence_fixture.py"

DESIGN = "dipoles.invvee"
ENGINE = "momwire:bs2"
#: The app's request for that cell: the bs2 basis over the built-in ground
#: (Sommerfeld over average soil, the CLI's default ground, AK#1856).
REQUEST = {
    "geometry": DESIGN,
    "momwire_model": "bs2",
    "ground": True,
    "ground_model": "sommerfeld",
}


def ladder() -> list[int]:
    from antennaknobs import analyses as an
    from antennaknobs import analysis_run as ar

    return list(ar.density_rungs(an.Sweep(an.DENSITY))[0])


def stream(values: list[int]) -> list[dict]:
    """The ladder as `/param_sweep` streams it with ``currents: true``."""
    from fastapi.testclient import TestClient

    from antennaknobs.web import server

    with TestClient(server.app) as c:
        r = c.post(
            "/param_sweep",
            json={**REQUEST, "param": "n_per_wire", "values": values, "currents": True},
        )
        r.raise_for_status()
        recs = [json.loads(line) for line in r.text.splitlines() if line.strip()]
    return [
        {
            "value": x["value"],
            "n_seg": x["n_seg"],
            "mesh_step": x["mesh_step"],
            "current_along": x["current_along"],
        }
        for x in recs
        if "value" in x
    ]


def cli() -> dict:
    """The CLI's table for the same cell and ladder: ``{reference, rows:
    [{N, N_ach, rel_L2, mesh_step}], slope}``, from its CSV (every digit)."""
    from antennaknobs import current_convergence as cc

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "currents.csv"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "antennaknobs",
                "analyze",
                "--builder",
                DESIGN,
                "--engine",
                ENGINE,
                "--analysis",
                "current convergence",
                "--csv",
                str(path),
                "--fn",
                str(Path(tmp) / "chart.png"),
            ],
            check=True,
            capture_output=True,
            cwd=ROOT,
        )
        with path.open() as f:
            by_n: dict[int, tuple[int, float, str]] = {}
            for row in csv.DictReader(f):
                by_n[int(row["N"])] = (
                    int(row["N_ach"]),
                    float(row["rel_L2"]),
                    row["mesh_step"],
                )
    rows = [(n, ach, e, step) for n, (ach, e, step) in sorted(by_n.items())]
    return {
        "cell": ENGINE,
        "rows": [
            {"N": n, "N_ach": ach, "rel_L2": e, "mesh_step": step}
            for n, ach, e, step in rows
        ],
        "slope": cc.order([(n, ach, e) for n, ach, e, _s in rows]),
    }


def build() -> dict:
    values = ladder()
    return {
        "about": (
            "The invvee's current convergence on bs2 (AK#2467): each rung's "
            "current_along as /param_sweep streams it, and the CLI's numbers for "
            "the same cell and ladder. Do not edit by hand: regenerate."
        ),
        "generator": COMMAND,
        "request": REQUEST,
        "ladder": values,
        "rungs": stream(values),
        "cli": cli(),
    }


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), separators=(",", ":")) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}")
