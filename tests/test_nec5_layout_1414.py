"""AK#1414: the NEC-5 printout LAYOUT gate, now that the captures are gone.

The parser tests read printouts momwire's NEC-5 drop-in writes
(``conftest.fixture_printout``). That only measures the parsers if the drop-in
lays its printout out as NEC-5 does, so this file pins the layout: the section
titles and column headers verbatim, and the character column at which every
token of a data row ends. The expected values were read once off the licensed
captures (``invvee_dipole_single`` and the EZNEC-export ``w7el_a_rp``) before
those were deleted; the drop-in matched them section for section, column for
column. The numbers inside the rows are not pinned here: they are the physics
gates' business (the razor2p anchors).
"""

from __future__ import annotations

import re

from conftest import fixture_printout


def _ends(line: str) -> list[int]:
    return [m.end() for m in re.finditer(r"\S+", line)]


def _after(lines: list[str], title: str, offset: int) -> str:
    i = next(k for k, ln in enumerate(lines) if title in ln)
    return lines[i + offset]


def test_input_parameters_and_currents_and_power_budget_layout():
    lines = fixture_printout("invvee_dipole_single").splitlines()
    assert "- - - ANTENNA INPUT PARAMETERS - - -" in " ".join(lines[79].split())
    assert lines[81].split() == (
        "TAG SEG. VOLTAGE (VOLTS) CURRENT (AMPS) IMPEDANCE (OHMS) "
        "ADMITTANCE (MHOS) POWER".split()
    )
    assert _ends(lines[82]) == [6, 12, 20, 33, 44, 57, 68, 81, 92, 105, 117]
    assert _ends(lines[83]) == [4, 10, 12, 24, 36, 48, 60, 72, 84, 96, 108, 120]

    assert _after(lines, "Wire Currents", 2).split()[0] == "Lengths"
    assert _ends(_after(lines, "Wire Currents", 2)) == [36, 47, 50, 61, 65, 80]
    head = _after(lines, "Wire Currents", 4)
    assert head.split()[:2] == ["Elem.", "Tag"]
    assert _after(lines, "Wire Currents", 5).split() == (
        "No. No. X Y Z Length Real Imag. Mag. Phase".split()
    )
    assert _ends(lines[93]) == [7, 12, 25, 38, 51, 64, 77, 90, 103, 113]

    i = next(k for k, ln in enumerate(lines) if "POWER BUDGET" in ln)
    assert [ln.split("=")[0].split()[-1] for ln in lines[i + 2 : i + 6]] == [
        "POWER",
        "POWER",
        "LOSS",
        "EFFICIENCY",
    ]
    # Values are column-aligned: the "=" sits in one column on every row.
    assert len({ln.index("=") for ln in lines[i + 2 : i + 6]}) == 1


def test_radiation_pattern_layout_x1():
    lines = fixture_printout("w7el_a_rp", "eznec_nec5").splitlines()
    i = next(k for k, ln in enumerate(lines) if "RADIATION PATTERNS" in ln)
    assert lines[i + 2].split() == (
        "- - ANGLES - - - POWER GAINS - - - - POLARIZATION - - - "
        "- - - E(THETA) - - - - - - E(PHI) - - -".split()
    )
    assert (
        lines[i + 3].split()
        == (
            "THETA PHI VERT. HOR. TOTAL AXIAL TILT SENSE MAGNITUDE PHASE MAGNITUDE PHASE"
        ).split()
    )
    assert lines[i + 4].split() == (
        "DEGREES DEGREES DB DB DB RATIO DEG. VOLTS DEGREES VOLTS DEGREES".split()
    )
    row = lines[i + 5]
    assert _ends(row) == [8, 17, 28, 36, 44, 55, 64, 72, 87, 96, 111, 120]
