"""antennaknobs#1231: the NEC-2 engines note a source segment much shorter than
a segment joined to it (the sensitivity measured in #1130)."""

import pytest

from antennaknobs.builder import AntennaBuilder
from antennaknobs.cli import _ECHOED
from antennaknobs.engines import MomwireEngine
from antennaknobs.engines.pynec import PyNECEngine
from antennaknobs.network import TL, Driven, Network, PortOnWire, PortVirtual
from antennaknobs.source_step import SOURCE_STEP_CATEGORY, source_steps
from antennaknobs.wire_catalog import Wire

pytest.importorskip("PyNEC")

ARM_SEG = 0.25  # m
ARM_SEGS = 10


def _dipole(gap, *, gap_segs=1, via=None):
    """A centre-fed dipole whose arms have 0.25 m segments beside a `gap` m
    feed wire. `via` None feeds the gap with EX; "network" drives it as a port;
    "tl" drives it through a line (the reducer route)."""

    class Dipole(AntennaBuilder):
        default_params = {"freq": 14.2, "design_freq": 14.2}

        def build_wires(self):
            a, b = (0.0, -gap / 2, 0.0), (0.0, gap / 2, 0.0)
            arm = ARM_SEG * ARM_SEGS
            ex = 1 + 0j if via is None else None
            name = None if via is None else "feed"
            return [
                Wire((0.0, -gap / 2 - arm, 0.0), a, ARM_SEGS),
                Wire(a, b, gap_segs, ex, name),
                Wire(b, (0.0, gap / 2 + arm, 0.0), ARM_SEGS),
            ]

        def build_network(self):
            if via is None:
                return None
            if via == "network":
                return Network(
                    ports={"feed": PortOnWire("feed")},
                    branches=[],
                    sources=[Driven("feed", 1 + 0j)],
                )
            return Network(
                ports={"feed": PortOnWire("feed"), "in": PortVirtual("in")},
                branches=[TL("in", "feed", z0=50.0, length=1.0)],
                sources=[Driven("in", 1 + 0j)],
            )

    return Dipole()


def _notes(engine):
    return [a for a in engine.advisories if a["category"] == SOURCE_STEP_CATEGORY]


@pytest.mark.parametrize("via", [None, "network", "tl"])
def test_a_short_source_segment_is_noted(via):
    engine = PyNECEngine(_dipole(0.05, via=via), ground="free")
    assert engine._use_reducer is (via == "tl")
    (note,) = _notes(engine)
    assert "50 mm" in note["text"]
    assert "250 mm" in note["text"]
    assert "5.0:1" in note["text"]


@pytest.mark.parametrize("via", [None, "network", "tl"])
def test_a_source_comparable_to_its_neighbours_is_not(via):
    assert _notes(PyNECEngine(_dipole(0.2, via=via), ground="free")) == []


def test_the_threshold_is_two_to_one_on_both_sides():
    """AK#1900: about 4 % low in R (`source_step`)."""
    assert _notes(PyNECEngine(_dipole(ARM_SEG / 2), ground="free")) == []
    assert len(_notes(PyNECEngine(_dipole(ARM_SEG / 2.1), ground="free"))) == 1


def test_a_gap_meshed_into_several_segments_is_not_noted():
    """Short segments are not the trouble, the step at the source is: the
    source sits mid-gap with neighbours of its own length."""
    engine = PyNECEngine(_dipole(0.05, gap_segs=9), ground="free")
    assert _notes(engine) == []


def test_momwire_says_nothing():
    engine = MomwireEngine(_dipole(0.05), ground="free")
    engine.impedance()
    assert _notes(engine) == []


def test_the_cli_echoes_it():
    assert SOURCE_STEP_CATEGORY in _ECHOED


def test_the_step_is_read_across_a_junction_and_at_a_mid_wire_knot():
    # A source segment (0.05 m) at the end of its own 3-segment wire, with a
    # longer segment joined there: the far wire, not the source's own, is it.
    own = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.15), 3)
    joined = ((0.0, 0.0, 0.15), (0.0, 0.0, 1.15), 4)
    (at_end, *_) = source_steps([own, joined], [(1, 3)])
    far = max(at_end.joints)
    assert (far.ratio, far.inner, far.outer) == (pytest.approx(5.0), 1, 2)
    assert at_end.mean == pytest.approx(3.0)  # its own wire's next segment is even
    assert source_steps([own, joined], [(1, 2)])[0].mean == pytest.approx(1.0)
    # NEC joins an end that lands on another wire's interior knot.
    tee = ((0.0, 0.0, 0.05), (1.0, 0.0, 0.05), 4)
    assert source_steps([own, tee], [(1, 2)])[0].ratio == pytest.approx(5.0)
    assert source_steps([own[:2] + (1,)], [(1, 1)]) == []
