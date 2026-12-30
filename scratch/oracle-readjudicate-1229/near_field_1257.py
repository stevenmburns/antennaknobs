"""Near fields on the three committed decks the patched oracle moves
(momwire fixtures eznec_ne_spherical_1257 / somm_far_1258): x13 vs patched vs
razor2p, per point, with the near-zenith band (81.5-90 deg elevation, which
momwire's tests exclude as "the licensed engine's own near-zenith defect")
reported separately.

    OLD=... NEW=... python near_field_1257.py
"""

import os
import sys
import warnings
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from census_fixtures import run_nec5  # noqa: E402

FIX = Path("momwire/tests/fixtures")
DECKS = (
    FIX / "eznec_ne_spherical_1257/dipole-ne1-ground.nec",
    FIX / "somm_far_1258/grazing-near.nec",
    FIX / "somm_far_1258/grazing-far.nec",
)


def rows(text):
    out, on = [], False
    for ln in text.splitlines():
        if "NEAR ELECTRIC FIELDS" in ln:
            on = True
            continue
        if not on:
            continue
        t = ln.split()
        try:
            f = [float(x) for x in t]
        except ValueError:
            if out:
                break
            continue
        if len(f) != 9:
            if out:
                break
            continue
        e = np.array(
            [f[3 + 2 * c] * np.exp(1j * np.radians(f[4 + 2 * c])) for c in range(3)]
        )
        out.append((np.array(f[:3]), e))
    return out


def main():
    from momwire.dropin.nec5._shell import render

    for deck in DECKS:
        text = deck.read_text()
        o, _ = run_nec5(os.environ["OLD"], text)
        n, _ = run_nec5(os.environ["NEW"], text)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = render(text, basis="razor2p")
        ro, rn, rr = rows(o), rows(n), rows(r)
        assert len(ro) == len(rn) == len(rr), (len(ro), len(rn), len(rr))
        print(f"\n### `{deck}` ({len(ro)} points)\n")
        print(
            "| range | band | pts | max |E_new-E_old|/|E_old| | max razor2p vs old | max razor2p vs new |"
        )
        print("|---|---|---:|---:|---:|---:|")
        bands = {}
        for (p, eo), (_, en), (_, er) in zip(ro, rn, rr, strict=True):
            rad = float(np.linalg.norm(p))
            el = float(np.degrees(np.arcsin(np.clip(p[2] / rad, -1, 1))))
            band = (
                "zenith cone 81.5-90 deg"
                if 81.5 < el < 90 - 1e-9
                else ("low <=15 deg" if el <= 15 else "mid")
            )
            key = (round(rad), band)
            no = np.linalg.norm(eo)
            nn = np.linalg.norm(en)
            if no == 0 or nn == 0:
                continue
            b = bands.setdefault(key, [0, 0.0, 0.0, 0.0])
            b[0] += 1
            b[1] = max(b[1], np.linalg.norm(en - eo) / no)
            b[2] = max(b[2], np.linalg.norm(er - eo) / no)
            b[3] = max(b[3], np.linalg.norm(er - en) / nn)
        for (rad, band), (k, a, b_, c) in sorted(bands.items()):
            print(f"| {rad} m | {band} | {k} | {a:.3g} | {b_:.3g} | {c:.3g} |")


if __name__ == "__main__":
    main()
