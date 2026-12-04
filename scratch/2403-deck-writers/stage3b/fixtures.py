"""AK#2403 stage 3b: the seven EZNEC-written `.ez` fixtures in Files › Source
(per reading: the file's own, then each of nec2 / nec4 / nec5) and in the
gear menu's three downloads, through the real routes (TestClient).

    PYTHONPATH=src python scratch/2403-deck-writers/stage3b/fixtures.py out.json
"""

from __future__ import annotations

import json
import sys
import warnings
import zlib
from base64 import urlsafe_b64encode
from pathlib import Path

from fastapi.testclient import TestClient

import antennaknobs.web.server as server

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "ez_lonney9_1958"


def _open(client, raw, name, dialect=None):
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    z = urlsafe_b64encode(c.compress(raw) + c.flush()).decode().rstrip("=")
    body = {"name": name, "z": z}
    if dialect is not None:
        body["dialect"] = dialect
    r = client.post("/deck", json=body)
    r.raise_for_status()
    return r.json()["key"]


def main(out):
    warnings.simplefilter("ignore")
    client = TestClient(server.app)
    rows = []
    for path in sorted(FIXTURES.glob("*.ez")):
        raw = path.read_bytes()
        for reading in (None, "nec2", "nec4", "nec5"):
            key = _open(client, raw, path.name, reading)
            src = client.post("/design_source", json={"geometry": key}).json()
            row = {
                "fixture": path.stem,
                "reading": reading or "file's",
                "source_dialect": src.get("dialect"),
                "source": "deck" if src.get("available") else src.get("reason"),
            }
            if src.get("available"):
                row["source_text"] = src["text"]
            if reading is None:
                ex = server.example_for(key)
                req = server._file_settings_request(ex, key)
                for d in ("nec2", "nec4", "nec5"):
                    r = client.post("/export_nec", json={**req, "dialect": d})
                    row[f"download_{d}"] = (
                        "deck" if r.status_code == 200 else f"{r.status_code}: {r.text}"
                    )
                    if r.status_code == 200:
                        row[f"download_{d}_text"] = r.text
            rows.append(row)
            print(
                json.dumps({k: v for k, v in row.items() if not k.endswith("text")}),
                flush=True,
            )
    Path(out).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
