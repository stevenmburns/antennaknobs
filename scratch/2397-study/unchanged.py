"""AK#2397 (b): Z on designs NOT read as NEC-5, printed to the last bit so a
run before and after the change can be diffed.

Usage: unchanged.py DECK.nec [DECK.nec ...]

Each deck read as NEC-2, and three catalog designs, on bs2 with feed_break
off and on.
"""

import sys
from pathlib import Path

from capture import ak_z

import antennaknobs.web.examples  # noqa: F401  registration order
from antennaknobs.web import adapter
from antennaknobs.web.examples import REGISTRY

if __name__ == "__main__":
    for path in sys.argv[1:]:
        deck = Path(path).read_text()
        for fb in (False, True):
            zs, _ = ak_z(deck, "nec2", {"feed_break": fb})
            print(Path(path).name, "nec2", fb, [repr(z) for z in zs])
    for key in ("dipoles.ocf_dipole", "dipoles.short_dipole_loaded", "dipoles.invvee"):
        ex = REGISTRY.get(key)
        if ex is None:
            print(key, "not in the registry")
            continue
        for fb in (False, True):
            req = {"momwire_model": "bs2", "model_options": {"feed_break": fb}}
            eng = adapter._make_momwire_engine(req, ex.builder_cls())
            print(key, fb, [repr(complex(z)) for z in eng.impedance()])
