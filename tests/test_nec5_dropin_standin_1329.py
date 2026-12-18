"""AK#1329: momwire's NEC-5 drop-in stands in for the licensed binary in CI.

``NEC5Engine`` drives a binary by the ``nec5cl`` prompt protocol: it runs
``[NEC5_EXE]`` in a temp dir holding ``model.nec`` and feeds the input and
output file names on stdin. momwire's launchers (``momwire-nec5-bs2``) take
the two names as argv and never read stdin, so ``.github/scripts/
nec5_dropin_shim.sh`` is the whole adapter. With it set as ``NEC5_EXE`` the
engine's deck writer, process plumbing and printout parser run end to end on
a runner that has no licence.

What a pass means, and what it does not. It proves the plumbing: the deck the
engine writes is read by the drop-in, the printout it answers is parsed, and
the impedance matches the in-process momwire engine on the same mesh. It is NOT
NEC-5's physics (the drop-in is bs2, momwire's own basis) and not NEC-5's
convention for the cards it implements by our reading; those stay on the LAN
boxes with the licensed binary.

The buried radial vertical solves over Sommerfeld ground, over the suite's 5 s
ceiling, so it carries ``antenna_computation_check``: the fast lane skips it
and the full lane runs it. The CI step "NEC-5 stand-in" runs this whole file on
every PR with ``NEC5_EXE`` exported and the marker filter lifted, so both
engines' paths are exercised before a merge.

THE TOLERANCE. The two sides share the solver, the mesh and the wire radius,
and still differ by the feed model: the drop-in places a NEC-5 knot source
(``EX ... I4=2``, a point source on the segment end) where the in-process
engine places its delta-gap. Measured at the recorded momwire pointer
(2026-12-18), same mesh: free-space inverted V, |dZ|/|Z| = 1.5e-3 (R 2.2e-4,
X 1.4e-3); buried radial vertical over Sommerfeld ground, 3.6e-4. The printout's
own rounding (five significant figures) is 1e-5 of |Z|, two orders below. The
bound is 5e-3: about three times the worst measured feed-model difference, and
an order of magnitude under the 5 % error the red control plants. The launcher
publishes no tolerance of its own; this number is measured, not inherited.
"""

from __future__ import annotations

import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from antennaknobs import resolve_variant_params
from antennaknobs.designs.dipoles.invvee import Builder as InvVee
from antennaknobs.designs.verticals.buried_radial_vertical import (
    Builder as BuriedRadialVertical,
)
from antennaknobs.engines import MomwireEngine, NEC5Engine
from antennaknobs.engines.nec5 import probe_nec5

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / ".github" / "scripts" / "nec5_dropin_shim.sh"
LAUNCHER = Path(sys.executable).parent / "momwire-nec5-bs2"
TOL = 5e-3


def _launcher() -> Path:
    """A missing launcher is a failure, not a skip: this file exists to run on
    CI, where momwire is installed from the recorded pointer."""
    assert LAUNCHER.is_file(), (
        f"{LAUNCHER} missing: momwire's launchers are not installed"
    )
    return LAUNCHER


@pytest.fixture
def shim_exe(monkeypatch):
    """The shim as ``NEC5_EXE``. The CI lane exports it; elsewhere the repo's
    copy is used, so the module runs the same way on a laptop."""
    exe = os.environ.get("NEC5_EXE")
    if not exe or Path(exe).name != SHIM.name:
        exe = str(SHIM)
    monkeypatch.setenv("NEC5_EXE", exe)
    monkeypatch.setenv("MOMWIRE_NEC5_LAUNCHER", str(_launcher()))
    return exe


def _even(cls):
    """The builder with every fixed segment count made even, which is the
    parity NEC5Engine's deck writer coerces to: the same mesh on both sides."""

    class Even(cls):
        def build_wires(self):
            return [
                w._replace(n_seg=w.n_seg + w.n_seg % 2)
                if isinstance(w.n_seg, int)
                else w
                for w in super().build_wires()
            ]

    return Even


def _invvee():
    return _even(InvVee)(resolve_variant_params(InvVee, "dipole"))


def _brv():
    return BuriedRadialVertical()


FREE = None
SOMMERFELD = ("finite", 13.0, 0.005)


def _assert_close(z_dropin: complex, z_momwire: complex) -> None:
    rel = abs(z_dropin - z_momwire) / abs(z_momwire)
    assert rel <= TOL, (z_dropin, z_momwire, rel)


def _deck_segments(engine: NEC5Engine, freq: float) -> list[int]:
    return [
        int(ln.split()[2])
        for ln in engine.deck([freq]).splitlines()
        if ln.startswith("GW")
    ]


def test_the_shim_passes_the_engines_own_probe(shim_exe):
    """`probe_nec5` runs a one-wire deck through the engine's protocol and
    needs a parsable printout; the shim must be a working NEC-5 to it."""
    assert probe_nec5(shim_exe) == shim_exe


def test_invvee_free_space_matches_momwire_on_the_same_mesh(shim_exe):
    b = _invvee()
    e5 = NEC5Engine(b)
    # The same mesh: the deck's segment counts are the builder's, untouched.
    assert _deck_segments(e5, b.freq) == [w.n_seg for w in b.build_wires()]
    (z5,) = e5.impedance()
    (zm,) = MomwireEngine(b).impedance()
    # The shim ran: a fresh run, and the printout is the drop-in's own.
    assert e5.run_log[-1]["cached"] is False
    stamp = e5.io_runs[-1]["printout"].splitlines()[1]
    assert "momwire" in stamp and "bs2" in stamp, stamp
    _assert_close(complex(z5), complex(zm))


@pytest.mark.antenna_computation_check
def test_buried_radial_vertical_matches_momwire_on_the_same_mesh(shim_exe):
    b = _brv()
    e5 = NEC5Engine(b, ground=SOMMERFELD)
    assert "GE -1 0" in e5.deck([b.freq]).splitlines()  # the buried-wire flag
    (z5,) = e5.impedance()
    (zm,) = MomwireEngine(b, ground=SOMMERFELD).impedance()
    assert "bs2" in e5.io_runs[-1]["printout"].splitlines()[1]
    _assert_close(complex(z5), complex(zm))


def test_red_control_a_shim_that_writes_a_wrong_z_fails(
    tmp_path, monkeypatch, shim_exe
):
    """The comparison above must be able to fail: the same shim, then 5 % off
    the resistance in every ANTENNA INPUT PARAMETERS row."""
    bad = tmp_path / "nec5cl"
    bad.write_text(
        textwrap.dedent(
            f"""\
            #!/bin/sh
            read -r inp
            read -r out
            printf '%s\\n%s\\n' "$inp" "$out" | "{SHIM}" >/dev/null 2>&1
            "{sys.executable}" - "$out" <<'PY'
            import re, sys
            p = sys.argv[1]
            lines = open(p, errors="replace").read().splitlines()
            on = False
            for i, ln in enumerate(lines):
                if "ANTENNA INPUT PARAMETERS" in ln:
                    on = True
                    continue
                t = ln.split()
                if on and len(t) == 12:
                    t[7] = "%.5E" % (float(t[7]) * 1.05)
                    lines[i] = " ".join(t)
                    break
            open(p, "w").write("\\n".join(lines) + "\\n")
            PY
            """
        )
    )
    bad.chmod(bad.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("NEC5_EXE", str(bad))
    b = _invvee()
    (z5,) = NEC5Engine(b).impedance()
    (zm,) = MomwireEngine(b).impedance()
    with pytest.raises(AssertionError):
        _assert_close(complex(z5), complex(zm))
