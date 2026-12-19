"""Bake the web tab list's cost bands from a catalog cost ladder (AK#1265).

    python scripts/bake_cost_bands.py <ladder.jsonl> [--out <json>]

The ladder (`scripts/bench_catalog_ladder.py --rungs default`) measured each
design x engine's WARM solve on one box. This reads its DEFAULT rung and
writes `src/antennaknobs/web/cost_bands.json`, which the server serves with
each design's engine entries and the tab list shows as a band:

- ``instant``  warm solve under ``INSTANT_BELOW_S``
- ``seconds``  under ``SLOW_FROM_S``
- ``slow``     ``SLOW_FROM_S`` or more, or the cell ran past the ladder's
  per-cell timeout (two solves did not finish in that time, which is slow by
  any reading of the word)

A BAND, not a number: the times are one box's, and the median design is tens
of milliseconds on every engine, so a figure would read as noise for most rows
and as a promise for the rest. The header names the box and the date so the
UI can say "measured on a reference machine".

What it leaves out, on purpose:

- a cell that errored for any reason other than the timeout. A refusal is the
  server's coverage question (`design_backend_coverage`), computed live, and a
  fault is no measurement. No band is not a guess;
- an engine name that is not a web tab (`bs1` is the bs2 tab's degree knob,
  #1006's `sin` is the `sinusoidal` tab under its old ladder name).

`tests/test_cost_bands_1265.py` holds the file and the served band equal.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "src" / "antennaknobs" / "web" / "cost_bands.json"

INSTANT_BELOW_S = 1.0
SLOW_FROM_S = 10.0
# The ladder's spelling for the sinusoidal tab (#1235 named it `sin`).
_LADDER_SPELLINGS = {"sin": "sinusoidal"}


def band_of(warm_s: float) -> str:
    if warm_s < INSTANT_BELOW_S:
        return "instant"
    if warm_s < SLOW_FROM_S:
        return "seconds"
    return "slow"


def _sig(x: float, digits: int = 3) -> float:
    return float(f"{x:.{digits}g}")


def bake(rows: list[dict], meta: dict, tab_names: set[str]) -> dict:
    designs: dict[str, dict[str, dict]] = {}
    for row in rows:
        if row.get("rung") != "default":
            continue
        engine = _LADDER_SPELLINGS.get(row["engine"], row["engine"])
        if engine not in tab_names:
            continue
        err = row.get("error")
        if err is None and row.get("warm_s") is not None:
            # Banded from the STORED figure, so the file reads the same rule
            # back (0.9996 s rounds to 1.0 and is "seconds" on both sides).
            warm = _sig(row["warm_s"])
            cell = {
                "band": band_of(warm),
                "warm_s": warm,
                "peak_mb": round(row["peak_rss_mb"]),
            }
        elif isinstance(err, str) and err.startswith("timeout"):
            cell = {"band": "slow", "warm_s": None, "peak_mb": None, "note": err}
        else:
            continue
        designs.setdefault(row["design"], {})[engine] = cell
    return {
        "_meta": {
            "about": (
                "Solve-cost bands for the web tab list (AK#1265), baked from one "
                "run of the catalog cost ladder on ONE reference machine. Warm "
                "solve at each design's default mesh. Regenerate, never edit."
            ),
            "box": meta.get("box"),
            "cpus": meta.get("cpus"),
            "measured": (meta.get("started") or "")[:10],
            "antennaknobs_sha": meta.get("antennaknobs_sha"),
            "momwire_sha": meta.get("momwire_sha"),
            "ground": meta.get("ground"),
            "timeout_s": meta.get("timeout_s"),
            "thresholds_s": {
                "instant_below": INSTANT_BELOW_S,
                "slow_from": SLOW_FROM_S,
            },
            "measure": (
                "python scripts/bench_catalog_ladder.py --rungs default "
                f"--engines {' '.join(meta.get('engines') or [])} --out <ladder.jsonl>"
            ),
            "regenerate": "python scripts/bake_cost_bands.py <ladder.jsonl>",
        },
        "designs": {d: dict(sorted(e.items())) for d, e in sorted(designs.items())},
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ladder", type=Path)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args(argv)

    # The registry first: importing the adapter alone is a circular import.
    import antennaknobs.web.examples  # noqa: F401
    from antennaknobs.web.adapter import _BACKENDS

    lines = [json.loads(x) for x in a.ladder.read_text().splitlines() if x.strip()]
    meta = next((x["_meta"] for x in lines if "_meta" in x), {})
    rows = [x for x in lines if "_meta" not in x]
    out = bake(rows, meta, {b.name for b in _BACKENDS})
    a.out.write_text(json.dumps(out, indent=1) + "\n")
    n = sum(len(v) for v in out["designs"].values())
    print(f"wrote {a.out}: {len(out['designs'])} designs, {n} cells", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
