"""The antenna's short-circuit Y off a NEC-2 / NEC-4.2 binary's ANTENNA INPUT
PARAMETERS rather than its CURRENTS table: each port's column is one run with
that port at 1 V and every other port at an explicit 0 V source, whose AIP
row prints the current there. The "aip" comparator for a multi-port design
(stage 3 had it for one port only: Y = 1/Z_ant).

momwire's NEC-2 launcher prints its CURRENTS table 0.5 % from its gap current
(`NEC2Engine._check_port_run`), which the route (CURRENTS) charges to a deck.
"""

from __future__ import annotations

import numpy as np

from antennaknobs.engines import _multiport
from antennaknobs.engines.nec2 import _AIP_HEADER, NEC2Engine


def aip_y(eng):
    """Y at ``eng``'s real ports, in its `_real_port_names` order, read off
    the AIP rows of one run per port. ``eng`` is a `NEC2Engine` or
    `NEC42Engine` on the reducer route."""
    freq = float(eng.builder.freq)
    names = eng._real_port_names
    drive = {n: eng._port_drive[n] for n in names}
    n = len(names)
    Y = np.zeros((n, n), complex)
    for j, drv in enumerate(names):
        sources = []
        for name in names:
            for tag, seg, w in drive[name]:
                sources.append((tag, seg, complex(w) if name == drv else 0j))
        text = eng._run(eng.deck(freq, sources=sources))
        per_tag = eng._parse_currents(text)[0]
        offset, total = {}, 0
        for tag in sorted(per_tag):
            offset[tag] = total
            total += len(per_tag[tag])
        rows = NEC2Engine._aip_rows(text.split(_AIP_HEADER)[1])
        cur = {(t, s): complex(v[2], v[3]) for t, s, v in rows}
        for i, name in enumerate(names):
            Y[i, j] = sum(
                w * cur[(tag, offset[tag] + seg)] for tag, seg, w in drive[name]
            )
    return Y


class AipEngine:
    """The station writer's measuring engine on ``eng``'s binary: its
    reducer, and Y off the AIP rows."""

    def __init__(self, eng):
        self._eng = eng
        self._reducer = eng._reducer
        self._y = aip_y(eng)

    def _compute_y_matrix(self, _wl):
        return self._y

    def _wavelength_for(self, freq_mhz):
        return _multiport.wavelength(self._eng, freq_mhz)
