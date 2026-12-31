"""AK#2397 (b): antennaknobs on bs2 against the NEC-5 drop-in, both modes.

Usage: cut_check.py DECK.nec [DECK.nec ...]

For each deck read as NEC-5, at one frequency: the drop-in's Z (its printout, five figures),
antennaknobs' bs2 Z with feed_break off and on, |dZ|/|Z| against the drop-in,
and how the ports were spelled (delta gaps vs node gaps).
"""

import sys
from pathlib import Path

from capture import CAPTURED, HERE, dropin_z

from antennaknobs.file_designs import builder_from_text
from antennaknobs.web import adapter


def ak_z(deck_text, opts):
    """capture.ak_z, with the deck's perfect ground (``GN 1``) asked for: a
    bare request solves in free space."""
    cls = builder_from_text("d.nec", deck_text, dialect="nec5")
    req = {"momwire_model": "bs2", "model_options": opts}
    if any(line.split()[:2] == ["GN", "1"] for line in deck_text.splitlines()):
        req.update(ground=True, ground_model="pec")
    eng = adapter._make_momwire_engine(req, cls())
    return [complex(z) for z in eng.impedance()], eng


def spelled(kw):
    feeds = kw.get("feeds") or []
    gaps = kw.get("node_gaps") or []
    return f"{len(feeds)} delta gaps, {len(gaps)} node gaps"


if __name__ == "__main__":
    work = HERE / "work"
    work.mkdir(exist_ok=True)
    for path in sys.argv[1:]:
        deck = Path(path).read_text()
        CAPTURED.clear()
        (zd, *_), _ = dropin_z(deck, work)
        print(
            f"{Path(path).name}: drop-in {zd.real:.4f}{zd.imag:+.4f}j, {spelled(CAPTURED[-1])}"
        )
        for fb in (False, True):
            CAPTURED.clear()
            (za, *_), _eng = ak_z(deck, {"feed_break": fb})
            rel = abs(za - zd) / abs(zd)
            print(
                f"  fb={fb!s:5s} {za.real:.6f}{za.imag:+.6f}j  {rel:.2e}  "
                f"{spelled(CAPTURED[-1])}",
                flush=True,
            )
