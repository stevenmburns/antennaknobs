"""AK#2397: capture what each path hands BSplineSolver for the issue deck."""

import functools
import pickle
import sys
from pathlib import Path

import numpy as np
from momwire import bspline

import antennaknobs.web.examples  # noqa: F401  registration order
from antennaknobs.file_designs import builder_from_text
from antennaknobs.web import adapter

HERE = Path(__file__).resolve().parent
CAPTURED = []
_orig = bspline.BSplineSolver.__init__


# wraps: the engine probes the constructor's signature (feature_served), and a
# bare **kw spy would hide every keyword from it.
@functools.wraps(_orig)
def _spy(self, **kw):
    CAPTURED.append(kw)
    _orig(self, **kw)


bspline.BSplineSolver.__init__ = _spy


def dropin_z(deck_text, work):
    from momwire.dropin.nec5 import _shell

    deck = work / "d.nec"
    deck.write_text(deck_text)
    text = _shell.run(deck, work / "d.out")
    lines = text.splitlines()
    rows = [i for i, s in enumerate(lines) if "ANTENNA INPUT PARAMETERS" in s]
    out = []
    for head in rows:
        f = lines[head + 4].split()
        out.append(complex(float(f[-5]), float(f[-4])))
    return out, text


def ak_z(deck_text, dialect, opts=None):
    cls = builder_from_text("d.nec", deck_text, dialect=dialect)
    req = {"momwire_model": "bs2"}
    if opts:
        req["model_options"] = opts
    eng = adapter._make_momwire_engine(req, cls())
    return [complex(z) for z in eng.impedance()], eng


if __name__ == "__main__":
    deck_text = Path(sys.argv[1]).read_text()
    work = HERE / "work"
    work.mkdir(exist_ok=True)
    CAPTURED.clear()
    zd, _ = dropin_z(deck_text, work)
    cap_d = list(CAPTURED)
    CAPTURED.clear()
    za, eng = ak_z(deck_text, "nec5")
    cap_a = list(CAPTURED)
    print("dropin", zd)
    print("ak", za)
    with open(work / "cap.pkl", "wb") as fh:
        pickle.dump({"dropin": cap_d, "ak": cap_a}, fh)
    for name, caps in (("dropin", cap_d), ("ak", cap_a)):
        print("==", name, len(caps))
        kw = caps[-1]
        for k, v in sorted(kw.items()):
            if k == "wires":
                for w in v:
                    print("  wire", np.round(np.asarray(w), 4).tolist())
            else:
                print(" ", k, repr(v)[:300])
