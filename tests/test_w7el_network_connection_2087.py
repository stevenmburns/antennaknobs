"""W7EL's "Network Connection Test" through antennaknobs' own .nec import (AK#2087).

momwire gates this triple on its OWN reader (``momwire/tests/test_deck_nec5.py``,
``test_eznec_networks.py``); opening a ``.nec`` in the app goes through
``antennaknobs.nec_import`` instead, which had no gate on these decks. The
model is a 0.5 m dipole whose upper half is two wires end to end (wires 2 and
3 meet at (0, .125, 0)); two one-port ``NT`` loads (100 Ω and 200 Ω, as
Y11 = .01 and .005 S) hang on that joint, each addressed through one wire's
end, ``2,3`` (wire 2's last node) or ``3,-1`` (wire 3's first node):

=====  ==============================  ==========================
deck   addresses (.01 S, .005 S)       captured NEC-5 Z (printed)
=====  ==============================  ==========================
0012   ``3,-1`` and ``3,-1``  (A)      114.47 + j21.096
0014   A again, ``XQ`` for ``RP``      114.47 + j21.096
0016   ``2,3`` and ``2,3``    (B)      114.47 + j21.096
0017   ``3,-1`` and ``2,3``   (C)      195.34 - j57.458
0018   ``2,2`` and ``2,3``             225.39 - j60.593
=====  ==============================  ==========================

A and B name one point through different wires and NEC-5 answers them alike;
C puts the loads on the two sides of the joint's gaps, in series, 70 % away.
A reader that folds ``2,3`` and ``3,-1`` into one node answers A for C.

**The three-wire-end variant.** AK#1886's case (WA7ARK's EFHW) was a joint of
three wire ends with objects on different wires' ends. Each deck above gets a
third wire, ``GW 5,3,0.,.125,0.,.1,.125,0.,.0005``, starting at the joint;
then every wire end there has its own gap, and A and B stop being aliases.
Licensed NEC-5 (``nec5cl``, black box, numbers only), 2026-12-17, the same
binary reproducing every capture above to the printed digit:

=====  ==========================
deck   NEC-5 Z with wire 5
=====  ==========================
0012   100.22 + j91.747
0016   135.46 + j82.847
0017   222.03 - j8.4902
0018   271.11 - j42.376
=====  ==========================

(``test_eznec_parallel_loads_1880.py`` carries Dan's unpinned variant of the
same model, C mirrored, with and without a third wire; this module is the
captured decks themselves.)

The decks are momwire's and stay momwire's: they are read through the
INSTALLED momwire (the submodule at the recorded pointer under this repo's
test lane), exactly as ``tests/*_1299.py`` read ``nec_portal``. A wheel-only
momwire has no ``tests/`` and the gates skip, for that one reason, which
``test_the_skip_is_only_ever_the_missing_corpus`` pins without itself
skipping.

Tolerance: razor2p is NEC-5's own basis and lands within 5e-3 Ω of every
printed value, i.e. within the printout's last digit (five significant
figures: 114.47 is ±0.005). With the third wire the bar is 0.01 Ω, the one
``test_eznec_parallel_loads_1880.py`` uses at its K = 3 node: razor2p's worst
row there is 0018 at 7.2e-3 Ω (271.103 - j42.378 against 271.11 - j42.376),
about 2.7e-5 relative. bs2, AK's default, is a different discretisation
and is gated on agreement with momwire's own ``eznec.serve`` at 5e-4
relative, the bar ``test_eznec_parallel_loads_1880.py`` uses for the same
model.
"""

from __future__ import annotations

from pathlib import Path

import momwire
import numpy as np
import pytest

from antennaknobs.cli import deck_extended_kernel_flag, make_engine_factory
from antennaknobs.file_designs import builder_from_file
from antennaknobs.nec_import import parse_nec
from antennaknobs.network import PortAtVertex, Shunt

MOMWIRE_TESTS = Path(momwire.__file__).resolve().parents[2] / "tests"
EZNEC_DIR = MOMWIRE_TESTS / "fixtures" / "eznec"
DECKS = EZNEC_DIR / "decks"
PRINTOUTS = EZNEC_DIR / "printouts"
SKIP_REASON = (
    f"momwire's EZNEC capture corpus is not on disk at {EZNEC_DIR} — this test "
    "reads it from the momwire submodule (editable install), so a wheel-only "
    "momwire cannot run it"
)

# W7EL's captured answers (the printouts' IMPEDANCE columns).
CAPTURED = {
    "0012": 114.47 + 21.096j,
    "0014": 114.47 + 21.096j,
    "0016": 114.47 + 21.096j,
    "0017": 195.34 - 57.458j,
    "0018": 225.39 - 60.593j,
}
# Licensed NEC-5 with a third wire at the joint (module docstring).
THIRD_WIRE = "GW 5,3,0.,.125,0.,.1,.125,0.,.0005\n"
NEC5_THREE_ENDS = {
    "0012": 100.22 + 91.747j,
    "0016": 135.46 + 82.847j,
    "0017": 222.03 - 8.4902j,
    "0018": 271.11 - 42.376j,
}
PRINTED = 5e-3  # ohms: the printout's last digit
THREE_ENDS_OHMS = 1e-2  # measured worst 7.2e-3 (0018), 1880's K=3 bar
BS2_REL = 5e-4


def _path(cid: str) -> Path:
    return DECKS / f"{cid}_network-connection-test.nec"


def _present() -> bool:
    return all(_path(c).is_file() for c in CAPTURED)


needs_corpus = pytest.mark.skipif(not _present(), reason=SKIP_REASON)


def _deck_text(cid: str, third_wire: bool = False) -> str:
    text = _path(cid).read_text(errors="replace")
    if third_wire:
        assert text.count("GW 4,3,") == 1
        text = text.replace("GW 4,3,", THIRD_WIRE + "GW 4,3,")
    return text


def _write(tmp_path: Path, cid: str, third_wire: bool) -> Path:
    path = tmp_path / f"{cid}{'_k3' if third_wire else ''}.nec"
    path.write_text(_deck_text(cid, third_wire))
    return path


def _z(path: Path, basis: str) -> complex:
    """The ``@file.nec`` route: `builder_from_file` plus the CLI's engine
    factory, as ``antennaknobs analyze @deck.nec`` and the app take it."""
    cls = builder_from_file(str(path))
    factory = make_engine_factory(
        f"momwire:{basis}",
        getattr(cls, "file_ground", None),
        deck_extended_kernel=deck_extended_kernel_flag(cls),
    )
    return complex(np.atleast_1d(np.asarray(factory(cls()).impedance()))[0])


def _seam(path: Path, basis: str) -> complex:
    from momwire.deck._nec5 import parse_nec5
    from momwire.eznec import serve

    run = serve(parse_nec5(path.read_text(errors="replace")), basis=basis)
    return complex(run.sources[0].impedance)


def _printed_z(cid: str) -> complex:
    lines = (
        (PRINTOUTS / f"{cid}_network-connection-test.out")
        .read_text(errors="replace")
        .splitlines()
    )
    at = next(i for i, ln in enumerate(lines) if "ANTENNA INPUT PARAMETERS" in ln)
    tok = lines[at + 4].split()  # tag, seg, ?, V re/im, I re/im, Z re/im, ...
    return complex(float(tok[7]), float(tok[8]))


def test_the_skip_is_only_ever_the_missing_corpus():
    """Not skipped itself: a renamed fixture cannot pose as a wheel install."""
    if MOMWIRE_TESTS.is_dir():
        missing = [c for c in CAPTURED if not _path(c).is_file()]
        assert not missing, f"momwire's tests/ is present but lacks {missing}"
        assert "antennaknobs/tests/fixtures" not in str(DECKS)
    else:
        assert not _present()


@needs_corpus
@pytest.mark.parametrize("cid", sorted(CAPTURED))
def test_the_pins_are_the_captured_printouts(cid):
    assert _printed_z(cid) == CAPTURED[cid]


def _ports_and_shunts(cid: str):
    net = parse_nec(_deck_text(cid), name=f"{cid}.nec", network=True).network()
    shunts = sorted(b.port for b in net.branches if isinstance(b, Shunt))
    return net.ports, shunts


@needs_corpus
def test_one_address_is_one_port_and_two_addresses_are_two():
    """A and B put both loads on one address: one port, the loads in
    parallel, on wire 3's start (A) or wire 2's end (B). C names the joint
    through both wires: two ports, which the solve puts in series. Folding
    ``2,3`` and ``3,-1`` into one port would answer A for C."""
    a_ports, a_shunts = _ports_and_shunts("0012")
    b_ports, b_shunts = _ports_and_shunts("0016")
    c_ports, c_shunts = _ports_and_shunts("0017")
    assert a_shunts == b_shunts == ["nt1a", "nt1a"]
    assert isinstance(a_ports["nt1a"], PortAtVertex)
    assert isinstance(b_ports["nt1a"], PortAtVertex)
    assert a_ports["nt1a"].end != b_ports["nt1a"].end
    assert c_shunts == ["nt1a", "nt2a"]


@needs_corpus
@pytest.mark.parametrize("cid", sorted(CAPTURED))
def test_razor2p_answers_the_captured_printout(cid, tmp_path):
    z = _z(_write(tmp_path, cid, False), "razor2p")
    assert abs(z - CAPTURED[cid]) < PRINTED, (cid, z)


@needs_corpus
def test_a_and_b_agree_and_c_does_not(tmp_path):
    z = {c: _z(_write(tmp_path, c, False), "razor2p") for c in ("0012", "0016", "0017")}
    assert abs(z["0012"] - z["0016"]) < 1e-9 * abs(z["0012"])
    assert abs(z["0017"] - z["0012"]) > 0.5 * abs(z["0012"])


@needs_corpus
@pytest.mark.parametrize("cid", sorted(NEC5_THREE_ENDS))
def test_razor2p_answers_nec5_with_a_third_wire_at_the_joint(cid, tmp_path):
    """AK#1886's shape: three wire ends, the loads on different wires' ends."""
    z = _z(_write(tmp_path, cid, True), "razor2p")
    assert abs(z - NEC5_THREE_ENDS[cid]) < THREE_ENDS_OHMS, (cid, z)


@needs_corpus
@pytest.mark.parametrize("third_wire", [False, True], ids=["two-ends", "three-ends"])
@pytest.mark.parametrize("cid", ["0012", "0016", "0017", "0018"])
def test_bs2_answers_momwires_own_serve(cid, third_wire, tmp_path):
    path = _write(tmp_path, cid, third_wire)
    z, ref = _z(path, "bs2"), _seam(path, "bs2")
    assert abs(z - ref) / abs(ref) < BS2_REL, (cid, z, ref)
