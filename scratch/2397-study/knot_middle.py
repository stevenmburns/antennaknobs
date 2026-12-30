"""AK#2397: does keeping a middle-knot port's count close the rest of the gap?

antennaknobs feeds a port at the middle of its wire at a segment centre, so a
middle KNOT of an even count (a NEC-5 source or load at end 2 of segment n/2)
bumps the wire to n + 1 segments, even with feed_break on (`knot_sites`).
This experiment reports such a port at at=0.5 instead of "the middle", so
`_coerce_wire_tuples` sees it as a knot of the authored count and keeps the
wire whole. Experiment only: it would also reach native centre-fed designs.

Usage: knot_middle.py DECK.nec
"""

import sys
from pathlib import Path

from capture import HERE, ak_z, dropin_z

from antennaknobs import engine

_orig_positions = engine._port_positions


def _middle_as_half(builder):
    positions, referenced = _orig_positions(builder)
    net = builder.build_network() if hasattr(builder, "build_network") else None
    if net is None:
        return positions, referenced
    for name, port in net.ports.items():
        if isinstance(port, engine.PortOnWire) and engine.port_at(port) is None:
            wire = engine.port_wire(port)
            entries = [e for e in positions.get(wire, []) if e[0] != name]
            positions[wire] = [*entries, (name, 0.5)]
    return positions, referenced


if __name__ == "__main__":
    deck = Path(sys.argv[1]).read_text()
    work = HERE / "work"
    work.mkdir(exist_ok=True)
    (zd,), _ = dropin_z(deck, work)
    print(f"drop-in            {zd.real:9.4f} {zd.imag:+9.4f}j")
    for patched in (False, True):
        engine._port_positions = _middle_as_half if patched else _orig_positions
        for fb in (False, True):
            (za,), eng = ak_z(deck, "nec5", {"feed_break": fb})
            rel = abs(za - zd) / abs(zd)
            print(
                f"middle-as-knot={patched!s:5s} fb={fb!s:5s} "
                f"{za.real:9.4f} {za.imag:+9.4f}j  {rel:.2e}  "
                f"segments {sum(eng._edge_segments[0])} on wire 0"
            )
