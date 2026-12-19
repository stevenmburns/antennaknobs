"""The tab list's solve-cost bands, read from the baked file (AK#1265).

`cost_bands.json` sits beside this module and is written by
`scripts/bake_cost_bands.py` from one catalog cost ladder run on ONE reference
machine; its `_meta` names the box and the date. The server serves each
design's bands with its engine entries (`/examples`' ``backend_cost``) and the
tab list shows them as instant / seconds / slow.

Baked, not measured here: the times are that box's, which is why the UI says
"measured on a reference machine" wherever it shows one. Measuring on the
user's own machine is a follow-up, not this module.

Two things this does NOT answer:

- whether an engine can serve a design at all. That is
  `adapter.design_backend_coverage`, computed live from the solvers' own
  capability rows; the tab list shows a refusal instead of a band;
- a design or engine the ladder did not cover (a user design, an opened deck,
  a design added since the run, an engine the reference box does not have).
  Those get no band, never a guess.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

FILE = "cost_bands.json"
# A peak this large is said in the tooltip (razor2p's 6 GB on
# verticals.elt_whip is the case #1265 names); under it, memory is noise.
PEAK_SAID_FROM_MB = 1000


@lru_cache(maxsize=1)
def table() -> dict:
    """The baked file, parsed once."""
    text = resources.files(__package__).joinpath(FILE).read_text(encoding="utf-8")
    return json.loads(text)


def reference() -> dict:
    """Where and when the bands were measured: the file's own header."""
    meta = table()["_meta"]
    return {"box": meta["box"], "cpus": meta["cpus"], "measured": meta["measured"]}


def design_backend_cost(design: str) -> dict | None:
    """``{"reference": {...}, "bands": {engine: {"band", "peak_gb"}}}`` for a
    design the ladder measured, else None.

    ``peak_gb`` is the measured peak RSS in GB (one decimal) when it reaches
    `PEAK_SAID_FROM_MB`, else None.
    """
    cells = table()["designs"].get(design)
    if not cells:
        return None
    bands = {}
    for engine, cell in cells.items():
        peak = cell.get("peak_mb")
        bands[engine] = {
            "band": cell["band"],
            "peak_gb": (
                round(peak / 1000, 1)
                if peak is not None and peak >= PEAK_SAID_FROM_MB
                else None
            ),
        }
    return {"reference": reference(), "bands": bands}
