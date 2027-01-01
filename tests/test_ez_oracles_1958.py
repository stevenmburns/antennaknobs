"""EZNEC ``.ez`` models against EZNEC's own ``.nec`` of the same model (AK#1958).

The strongest check of the ``.ez`` reader is EZNEC itself: for each model
here EZNEC wrote a ``.nec`` (a Save As export, or for efhw2 the deck it
handed its NEC-5 engine), and AK already reads those. An ``.ez`` must open as
the design its export opens as -- the same wires, and the same driving-point
impedance once both are solved.

Most of these ``.ez`` files (and some exports) are other people's models,
shared with this project privately, so they are not in the repo: this module
reads them from a local tree and skips a pairing whose files are not there.
``ANTENNAKNOBS_EZ_ORACLES`` names the tree (default: this checkout's
``scratch/``); a path starting with ``~`` is the user's home. The coupled
loop's ``.ez`` and both its exports are already banked under ``scratch/``, so
those pairings run in every checkout and the module as a whole skips only
when even they are missing -- the one reason `test_ez_oracles_skip_1958.py`
allows.

Tolerances are each pairing's measured gap, with headroom, and why:

* SI c here against NEC's 299.8 in the export's reading: 2.5e-5 (coupled loop).
* EZNEC's export rounds every number to 7 digits; the ``.ez`` keeps the
  singles: a few 1e-5 to 1e-4.
* A lossy line: EZNEC's export writes its two-port with a constant that
  closes all but the last digit of the Y parameters: 3.4e-4 (Bydpole).
* The 11-05 sitting's files (``~/ez-sitting-1105-results``, the census
  files AK refused, each opened in EZNEC 7.0.4 and exported both ways): 2e-4
  to 8e-4 against EZNEC's 7-digit exports. The 4Square model (an L network
  with an empty shunt branch) is NOT a pairing: it is 2.3e-2 from both
  exports, past the 5e-3 ceiling every pairing keeps. The file stores that
  network's shunt as open and its series R as 0, and AK reads it so, but
  EZNEC's export writes the network's NT with a 1 Ω series resistance and a
  1 MΩ shunt, a rule one example cannot settle. It is the next sitting's
  question.
* The sitting's split sources (a split moved to a knot inside a wire): 5e-4
  to 1.6e-3. EZNEC's NEC-2 export writes a split voltage as two sources at
  half the voltage, each port seeing about half the feed impedance; the
  import reads them as one source at the joint (AK#2183), so those pairings
  (`JOINED`) compare its one feed with the SUM of the export's two: 1.0e-3
  (Bobtail) and 1.0e-3 (Bobtail, lower). The OCF's NEC-2 export is not a pairing: EZNEC writes its split
  current source as two current sources in series across a wire end, so each
  of its ports carries only part of the voltage, where the import's one
  source carries all of it (the same current, so the same antenna).
* The sitting's second ground media: 2.5e-4 to 5.2e-4, NEC-2 exports only
  (EZNEC's NEC-5 engine deletes the second medium, so it has no NEC-5 export
  of one). The medium does not move Z, in EZNEC or here.
* The NEC-2 export of a current source is NEC-2's gyrator idiom, and its
  virtual wire stays real wire (a phantom wire parks beside it): 1.8e-4
  (cardL, NEC-2). That reading used to come out as 1/Z, and the pairing
  inverted it; the deck now solves to Z directly, so it compares Z with Z.
  The pairing went stale silently, as this module runs only where the
  private tree is, never on CI.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

from antennaknobs.engines import MomwireEngine
from antennaknobs.ez_import import read_ez
from antennaknobs.file_designs import builder_from_file, builder_from_text

ORACLES_ENV = "ANTENNAKNOBS_EZ_ORACLES"
ROOT = Path(
    os.environ.get(ORACLES_ENV) or Path(__file__).resolve().parent.parent / "scratch"
).expanduser()
_CARDL = "ez-census/fetched/github__n8mus__Wiresmith/reference/examples/Cardioid L Network Feed ARRL Example.ez"
# The file whose presence says the tree is here.
SENTINEL = "qrz-lfa-thread/NEC-4 coupled loop.ez"

# name: (.ez, EZNEC's .nec, reading, the reference drives 1/Z, rel tolerance)
PAIRS = {
    "coupled loop, NEC-2 export": (
        SENTINEL,
        "qrz-lfa-thread/coupled-loop-nec2.nec",
        None,
        False,
        1e-4,
    ),
    "coupled loop, NEC-5 export": (
        SENTINEL,
        "qrz-lfa-thread/coupled-loop-nec5.nec",
        "nec5",
        False,
        1e-4,
    ),
    "cardioid L network, NEC-5 export": (
        _CARDL,
        "qrz-lfa-thread/cardL-nec5.nec",
        "nec5",
        False,
        5e-4,
    ),
    "cardioid L network, NEC-2 export": (
        _CARDL,
        "qrz-lfa-thread/cardL-nec2.nec",
        None,
        False,
        1e-3,
    ),
    "Bydpole TL + transformer + L networks, NEC-5 export": (
        "dan-140-144/tl-xfmr-clc/Bydpole-TL-Xfmr-CLC.ez",
        "dan-140-144/tl-xfmr-clc/Bydpole-TL-Xfmr-CLC.nec",
        "nec5",
        False,
        1e-3,
    ),
    "Dipole1, a 6-digit version stamp (700008), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Dipole1.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Dipole1-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "Dipole1, a 6-digit version stamp (700008), NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Dipole1.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Dipole1-nec5.nec",
        "nec5",
        False,
        2e-3,
    ),
    "DipTLxx, a 5-digit version stamp (60023), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/DipTLxx.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/DipTLxx-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "DipTLxx, a 5-digit version stamp (60023), NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/DipTLxx.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/DipTLxx-nec5.nec",
        "nec5",
        False,
        2e-3,
    ),
    "Network connection test (700007), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Network connection test.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Network connection test-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "Network connection test (700007), NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Network connection test.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/version_word/Network connection test-nec5.nec",
        "nec5",
        False,
        2e-3,
    ),
    "logbev, a pre-3.0 load type, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/pre30_load/logbev.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/pre30_load/logbev-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "logbev, a pre-3.0 load type, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/pre30_load/logbev.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/pre30_load/logbev-nec5.nec",
        "nec5",
        False,
        2e-3,
    ),
    "rxvrhat, a Laplace load, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/laplace/rxvrhat.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/laplace/rxvrhat-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "rxvrhat, a Laplace load, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/laplace/rxvrhat.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/laplace/rxvrhat-nec5.nec",
        "nec5",
        False,
        2e-3,
    ),
    "KT34XA, one wire-loss row for 12 wires, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/malformed/KT34XA.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/malformed/KT34XA-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "KT34XA, one wire-loss row for 12 wires, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/malformed/KT34XA.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/malformed/KT34XA-nec5.nec",
        "nec5",
        False,
        2e-3,
    ),
    "Bobtail, a split voltage source mid-wire, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/TOPBOB40.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/TOPBOB40-nec2.nec",
        None,
        False,
        3e-3,
    ),
    "Bobtail, a split voltage source mid-wire, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/TOPBOB40.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/TOPBOB40-nec5.nec",
        "nec5",
        False,
        3e-3,
    ),
    "Bobtail (lower), a split voltage source mid-wire, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/topbob40-lower.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/topbob40-lower-nec2.nec",
        None,
        False,
        3e-3,
    ),
    "Bobtail (lower), a split voltage source mid-wire, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/topbob40-lower.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/topbob40-lower-nec5.nec",
        "nec5",
        False,
        3e-3,
    ),
    "20 m half-square, a split current source on a 1-segment wire, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/halfsq20.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/halfsq20-nec2.nec",
        None,
        False,
        3e-3,
    ),
    "20 m half-square, a split current source on a 1-segment wire, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/halfsq20.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/halfsq20-nec5.nec",
        "nec5",
        False,
        3e-3,
    ),
    "40 m half-square, a split current source on a 1-segment wire, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/HALFSQ40.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/HALFSQ40-nec2.nec",
        None,
        False,
        3e-3,
    ),
    "40 m half-square, a split current source on a 1-segment wire, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/HALFSQ40.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/HALFSQ40-nec5.nec",
        "nec5",
        False,
        3e-3,
    ),
    "Delta loop, a split current source at 33 %, NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/4.6.8c.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/4.6.8c-nec2.nec",
        None,
        False,
        3e-3,
    ),
    "Delta loop, a split current source at 33 %, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/4.6.8c.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/4.6.8c-nec5.nec",
        "nec5",
        False,
        3e-3,
    ),
    "OCF, a split current source across a wire end, NEC-5 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/ocf- feedline.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/split_source_mid/ocf- feedline-v7-nec5.nec",
        "nec5",
        False,
        3e-3,
    ),
    "9-2.ez, a second ground medium (radial boundary at 25 m), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-2.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-2-v7-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "9-2-1.ez, a second ground medium (radial boundary at 10 m), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-2-1.ez",
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-2-1-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "9-2-2.EZ, a second ground medium (linear boundary at X = 30 m), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-2-2.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-2-2-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "9-3-1.EZ, a second ground medium (vertical dipole, linear boundary), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-3-1.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-3-1-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "9-3-2.EZ, a second ground medium (ground plane, medium 2 1 m down), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-3-2.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-3-2-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "9-3-3.EZ, a second ground medium (ground plane, medium 2 50 m down), NEC-2 export": (
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-3-3.EZ",
        "~/ez-sitting-1105-results/ez-sitting-1105/two_media/9-3-3-nec2.nec",
        None,
        False,
        2e-3,
    ),
    "efhw2, EZNEC's NEC-5 engine deck": (
        "~/Downloads/GroundRod/efhw2.ez",
        "~/Downloads/GroundRod/EZN5.NEC",
        None,
        False,
        1e-3,
    ),
}


def _path(rel: str) -> Path:
    return Path(rel).expanduser() if rel.startswith("~") else ROOT / rel


pytestmark = pytest.mark.skipif(
    not _path(SENTINEL).is_file(),
    reason=(
        f"the private oracle tree is not at {ROOT} (set {ORACLES_ENV} to it); "
        "the .ez files are not ours to publish"
    ),
)


def _z(cls) -> complex:
    return complex(MomwireEngine(cls(), ground=cls.file_ground).impedance()[0])


# Pairings whose export writes a split voltage as two half-voltage sources:
# the reference's impedance is the sum of its ports'.
JOINED = {
    "Bobtail, a split voltage source mid-wire, NEC-2 export",
    "Bobtail (lower), a split voltage source mid-wire, NEC-2 export",
}


def _pair(name):
    ez, ref, reading, invert, tol = PAIRS[name]
    ez, ref = _path(ez), _path(ref)
    if not (ez.is_file() and ref.is_file()):
        pytest.skip(f"{name}: {ez if not ez.is_file() else ref} is not here")
    return ez, ref, reading, invert, tol


def _reference(ref: Path):
    return builder_from_text(ref.name, ref.read_text(encoding="latin-1"))


@pytest.mark.parametrize("name", sorted(PAIRS))
def test_an_ez_solves_as_its_eznec_nec_does(name):
    ez, ref, reading, invert, tol = _pair(name)
    ours = builder_from_file(str(ez), dialect=reading)
    theirs = _reference(ref)
    assert ours.file_ground == theirs.file_ground
    z_ours, z_ref = _z(ours), _z(theirs)
    if name in JOINED:
        zs = MomwireEngine(theirs(), ground=theirs.file_ground).impedance()
        assert len(zs) == 2
        z_ref = complex(sum(zs))
    if invert:
        z_ref = 1.0 / z_ref
    assert abs(z_ours - z_ref) <= tol * abs(z_ref), (z_ours, z_ref)


@pytest.mark.parametrize("name", sorted(PAIRS))
def test_an_ez_has_the_wires_of_its_eznec_nec(name):
    ez, ref, reading, _invert, _tol = _pair(name)
    imp = read_ez(ez.read_bytes(), name=ez.name, reading=reading)
    theirs = _reference(ref).file_deck_parsed
    n = len(imp.model.wires)
    for a, b in zip(imp.deck.wires[:n], theirs.wires[:n], strict=True):
        assert a.n_seg == b.n_seg
        for u, v in zip(
            (*a.p1, *a.p2, a.radius), (*b.p1, *b.p2, b.radius), strict=True
        ):
            assert math.isclose(u, v, rel_tol=2e-6, abs_tol=1e-6), (a, b)


def test_the_lossy_line_is_the_two_port_eznec_writes():
    """Bydpole's lossy line, held at the model frequency as EZNEC's export
    writes it: the same Y parameters to its 3.4e-4 constant gap."""
    ez, ref, reading, _invert, _tol = _pair(
        "Bydpole TL + transformer + L networks, NEC-5 export"
    )
    ours = read_ez(
        ez.read_bytes(), name=ez.name, reading=reading, line_loss="held"
    ).deck
    theirs = _reference(ref).file_deck_parsed
    (a,) = [nt for nt in ours.nts if getattr(nt.custom, "held", False)]
    b = theirs.nts[0]
    for ra, rb in zip(a.y, b.y, strict=True):
        for u, v in zip(ra, rb, strict=True):
            assert abs(u - v) <= 4e-4 * abs(v), (u, v)
