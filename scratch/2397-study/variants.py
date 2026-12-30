"""AK#2397: the issue deck's mesh, built by hand, one choice at a time.

Each variant is a direct BSplineSolver construction (the same kwargs the two
paths hand it, captured by capture.py), solved for its 5-port admittance and
terminated with the four sleeve loads, so the fed wire and the sleeve wires
can be swapped independently between the drop-in's spelling and antennaknobs'.

  fed wire (GW 1, 12 segments, EX at knot 1):
    cut    the drop-in's: cut at the knot, 1 + 11 pieces, node gap (C0)
    split  antennaknobs' (AK#1511): one polyline, edges 3 + 10, delta gap
    whole  the deck's mesh, 12 segments uncut, delta gap at knot 1
  sleeve (GW 7 + GW 8, LD at knot 4 of 8):
    cut    the drop-in's: GW 7 its own wire, GW 8 cut 4 + 4, node gap
    poly9  antennaknobs': GW 7 + 8 one polyline, edges 1 + 9, delta gap
    poly8  the same polyline at the deck's count, edges 1 + 8, gap at the knot
    sep8   GW 7 its own wire, GW 8 whole at 8, delta gap at its knot 4

Measured 2026-12-30, AK a1813c53, momwire 9e1cff6c (dev mode), |dZ|/|Z|
against the drop-in's 17.912 + j71.447 (its printout, so 3.4e-6 is rounding):

    cut   / cut    fb off  17.9118 + j71.4471  3.4e-6  (the drop-in itself)
    split / poly9  fb off  17.6832 + j71.0230  6.5e-3  (antennaknobs today)
    whole / sep8   fb off  17.5136 + j70.6615  1.2e-2
    whole / sep8   fb on   17.9118 + j71.4471  3.4e-6  (2.2e-9 from cut/cut)
    whole / poly8  fb on   17.9113 + j71.4416  7.4e-5  (the polyline bend)
    whole / poly9  fb on   17.9121 + j71.4912  6.0e-4  (AK with feed_break)

``ladder`` refines every count x2, x4, x8: the C0 spellings (cut, and whole
with feed_break) stay bit-for-bit together and the C1 ones about 1.5 % below
in R at every rung, so refinement does not arbitrate between them here.
"""

import itertools
import sys

import numpy as np
from momwire.bspline import BSplineSolver

C = 299.8e6
F = 143e6
ZL = 10 + 2j * np.pi * F * 1e-7
R = 0.002
DIRS = [(1, 0), (0, 1), (-1, 0), (0, -1)]


def build(fed, sleeve, m=1):
    wires, npe, junc, feeds, gaps = [], [], [], [], []

    def add(points, edges):
        wires.append([list(map(float, p)) for p in points])
        npe.append(list(edges))
        return len(wires) - 1

    if fed == "cut":
        a = add([(0, 0, 1.0), (0, 0, 1.025)], [m])
        b = add([(0, 0, 1.025), (0, 0, 1.3)], [11 * m])
        junc.append([(a, "end"), (b, "start")])
        gaps.append((b, "start", 0j))
        bottom, top = (a, "start"), (b, "end")
    elif fed == "split":
        a = add([(0, 0, 1.0), (0, 0, 1.05), (0, 0, 1.3)], [3 * m, 10 * m])
        feeds.append((a, 0.025, 0j))
        bottom, top = (a, "start"), (a, "end")
    else:
        a = add([(0, 0, 1.0), (0, 0, 1.3)], [12 * m])
        feeds.append((a, 0.025, 0j))
        bottom, top = (a, "start"), (a, "end")
    j_bot, j_top = [bottom], [top]
    for dx, dy in DIRS:
        j_bot.append((add([(0, 0, 1.0), (0.5 * dx, 0.5 * dy, 1.0)], [10 * m]), "start"))
    j_top.append((add([(0, 0, 1.3), (0, 0, 1.5)], [8 * m]), "start"))
    for dx, dy in DIRS:
        x, y = 0.02 * dx, 0.02 * dy
        if sleeve == "cut":
            h = add([(0, 0, 1.3), (x, y, 1.3)], [m])
            v1 = add([(x, y, 1.3), (x, y, 1.2)], [4 * m])
            v2 = add([(x, y, 1.2), (x, y, 1.1)], [4 * m])
            junc += [[(h, "end"), (v1, "start")], [(v1, "end"), (v2, "start")]]
            gaps.append((v2, "start", 0j))
        elif sleeve in ("poly9", "poly8"):
            n = 8 * m + 1 if sleeve == "poly9" else 8 * m
            h = add([(0, 0, 1.3), (x, y, 1.3), (x, y, 1.1)], [m, n])
            feeds.append((h, 0.12, 0j))
        else:
            h = add([(0, 0, 1.3), (x, y, 1.3)], [m])
            v = add([(x, y, 1.3), (x, y, 1.1)], [8 * m])
            junc.append([(h, "end"), (v, "start")])
            feeds.append((v, 0.1, 0j))
        j_top.append((h, "start"))
    junc += [j_bot, j_top]
    return {
        "wires": wires,
        "n_per_edge_per_wire": npe,
        "junctions": junc,
        "feeds": feeds,
        "node_gaps": gaps or None,
    }, (len(feeds) if fed == "cut" else 0)


def z_in(built, feed_break):
    kw, port = built
    s = BSplineSolver(
        **kw,
        wavelength=C / F,
        wire_radius=R,
        extended_kernel=True,
        exact_kernel="auto",
        feed_break=feed_break,
    )
    z = np.linalg.inv(s.compute_port_solution().y)
    rest = [i for i in range(len(z)) if i != port]
    d = np.diag([ZL] * len(rest))
    zfl = z[np.ix_([port], rest)][0]
    zlf = z[np.ix_(rest, [port])][:, 0]
    return z[port, port] - zfl @ np.linalg.solve(z[np.ix_(rest, rest)] + d, zlf)


def ladder():
    for m in (1, 2, 4, 8):
        row = []
        for fed, sleeve, fb in (
            ("cut", "cut", False),
            ("split", "poly9", False),
            ("whole", "sep8", False),
            ("whole", "sep8", True),
        ):
            z = z_in(build(fed, sleeve, m), fb)
            row.append(f"{z.real:8.4f}{z.imag:+9.4f}j")
        print(f"x{m}", "  ".join(row), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["ladder"]:
        ladder()
        sys.exit()
    ref = complex(sys.argv[1]) if len(sys.argv) > 1 else None
    for fed, sleeve, fb in itertools.product(
        ("cut", "split", "whole"), ("cut", "poly9", "poly8", "sep8"), (False, True)
    ):
        z = z_in(build(fed, sleeve), fb)
        rel = "" if ref is None else f"  {abs(z - ref) / abs(ref):.2e}"
        print(f"{fed:6s} {sleeve:6s} fb={fb!s:5s} {z.real:9.4f} {z.imag:+9.4f}j{rel}")
