"""AK#2403 stage 2: AK's solved impedance for the .ez shapes whose listing
numbers changed (bs2 engine path through the momwire NEC-5 launcher), so the
before / after pair can be diffed.

    AK_SRC=<old src> python ez_answers.py OUT.json   # before
    python ez_answers.py OUT.json                    # after
"""

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get("AK_SRC", str(HERE.parents[1] / "src")))
sys.path.insert(0, str(HERE.parents[1] / "tests"))
sys.path.insert(0, str(HERE))
import antennaknobs  # noqa: E402

os.environ.setdefault(
    "MOMWIRE_PORTAL_RUNTIME_DIR", tempfile.mkdtemp(prefix="mwrt-", dir="/tmp")
)
import baseline  # noqa: E402
from antennaknobs.file_designs import builder_from_text  # noqa: E402

print("antennaknobs from", antennaknobs.__file__)
CHANGED = {
    "ez.vfeed_tl_stub_mininec",
    "ez.series_c_feed",
    "ez.parallel_load",
    "ezfx.W6NBC_40m_Vert_2El_OVF",
}
out = {}
for k, raw in baseline.ez_shapes().items():
    if k not in CHANGED:
        continue
    cls = builder_from_text(f"{k}.ez", raw.decode("latin-1"))
    r = baseline.engine_answer(cls, cls.file_ground, "nec5", baseline.LAUNCHER["nec5"])
    out[k] = r
    print(k, r.get("z"), r.get("reason", ""))
Path(sys.argv[1]).write_text(json.dumps(out, indent=1))
