"""Quick old/new NEC-5 recheck of open momwire-vs-NEC-5 ground disagreements,
on invented decks shaped like each issue's reproducer.

    OLD=... NEW=... python recheck_issues.py
"""

import math
import os
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from census_fixtures import parse, run_nec5  # noqa: E402


def contact_1663(n):
    # momwire#1663: 10 m vertical, a = 5 mm, 7.1 MHz, foot at z = 0, GN 2, fed at the contact
    return (
        "CM invented: 10 m vertical on finite ground, fed at the contact\nCE\n"
        f"GW 1 {n} 0 0 0 0 0 10 0.005\nGE 1\nGN 2 0 0 0 13 0.005\n"
        "FR 0 1 0 0 7.1 0\nEX 0 1 1 0 1 0\nXQ\nEN\n"
    )


def slant_1687(n_v, n_r):
    # momwire#1687 shape (invented): 5 m vertical, a = 1 mm, four 5.18 m radials
    # from the base at z = 0 sloping to 5 cm down, GN 0 13 / 0.005, 14 MHz,
    # fed in the vertical's bottom segment.
    cards = [f"GW 1 {n_v} 0 0 0 0 0 5 0.001"]
    for k in range(4):
        ang = k * math.pi / 2
        x, y = 5.18 * math.cos(ang), 5.18 * math.sin(ang)
        cards.append(f"GW {k + 2} {n_r} 0 0 0 {x:.4f} {y:.4f} -0.05 0.001")
    return (
        "CM invented: vertical over sloping near-surface radials\nCE\n"
        + "\n".join(cards)
        + "\nGE -1\nGN 0 0 0 0 13 0.005\nFR 0 1 0 0 14 0\nEX 0 1 1 0 1 0\nXQ\nEN\n"
    )


def buried_2496(n):
    # momwire#2496 / #2498 buried part: dipole 0.5 m long at z = -0.5 m, a = 3 mm
    return (
        "CM invented buried dipole\nCE\n"
        f"GW 1 {n} -0.25 0 -0.5 0.25 0 -0.5 0.003\nGE -1\nGN 2 0 0 0 10 0.001\n"
        f"FR 0 1 0 0 300.0 0\nEX 0 1 {n // 2 + 1} 0 1.0 0\nXQ\nEN\n"
    )


CASES = [
    ("momwire#1663 contact", [(f"N={n}", contact_1663(n)) for n in (11, 21, 41, 81)]),
    (
        "momwire#1687 near-surface slant",
        [(f"{v}/{r}", slant_1687(v, r)) for v, r in ((7, 7), (14, 14), (28, 28))],
    ),
    ("momwire#2496 buried", [(f"N={n}", buried_2496(n)) for n in (33, 99)]),
]


def z0(text):
    p = parse(text)
    return p["z"][0] if p["z"] else None


def main():
    from momwire.dropin.nec5._shell import render

    for title, decks in CASES:
        print(f"\n### {title}\n")
        print(
            "| mesh | NEC-5 x13 | NEC-5 patched | new vs old | razor2p | razor2p→old | razor2p→new | bs2 |"
        )
        print("|---|---|---|---:|---|---:|---:|---|")
        for label, deck in decks:
            zo = z0(run_nec5(os.environ["OLD"], deck)[0])
            zn = z0(run_nec5(os.environ["NEW"], deck)[0])
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                zr = z0(render(deck, basis="razor2p"))
                zb = z0(render(deck, basis="bs2"))

            def c(z):
                return "refused" if z is None else f"{z.real:.4f}{z.imag:+.4f}j"

            def d(a, b):
                return "—" if a is None or b is None else f"{abs(a - b) / abs(b):.2e}"

            print(
                f"| {label} | {c(zo)} | {c(zn)} | {d(zn, zo)} | {c(zr)} | {d(zr, zo)} | {d(zr, zn)} | {c(zb)} |",
                flush=True,
            )


if __name__ == "__main__":
    main()
