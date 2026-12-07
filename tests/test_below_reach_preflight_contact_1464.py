"""AK#1464: a deck with nothing strictly below the plane is never pre-flighted.

momwire's `below_reach_refusal` keeps every point AT or below the plane, so a
ground-contact end reads as buried there. Two contact ends at different places
then pair at depth sum 0, which gives theta = 0 at any spacing and R1 equal to
their distance. The engine used to hand it every vertex, so a deck with no
buried wire at all was refused on a below/below limit that the fill never
applies to it:
- `wire.terminated_longwire` (two ground terminations) was refused on range;
- two ground-mounted verticals were refused on the grazing floor.

momwire's fill serves both under finite ground: 450.06-21.37j and
26.80-32.82j Ohm on the laptop, 2026-09-13.
"""

import numpy as np
import pytest

from antennaknobs.cli import get_builder
from antennaknobs.engines.momwire import MomwireEngine, _below_reach_refusal

pytest.importorskip("momwire")

SOIL_A = ("finite", 13.0, 0.005)

TWO_CONTACT_VERTICALS = [
    np.array([(0.0, 0.0, 20.0), (0.0, 0.0, 0.0)]),
    np.array([(0.0, 12.0, 20.0), (0.0, 12.0, 0.0)]),
]


def _builder(name):
    b = get_builder(name)
    return b() if isinstance(b, type) else b


def test_two_contact_ends_are_not_a_below_below_pair():
    """The vertex helper alone reads this pair as theta = 0. Nothing is
    buried, so the engine must not ask it."""
    from momwire import below_reach_refusal

    pts = np.concatenate(TWO_CONTACT_VERTICALS)
    assert "theta = 0 deg" in below_reach_refusal(pts, 0.0, (13.0, 0.005), 3.5e6)
    assert (
        _below_reach_refusal(
            TWO_CONTACT_VERTICALS, 0.0, (13.0, 0.005), "sommerfeld", 3.5
        )
        is None
    )


def test_the_terminated_longwire_constructs_over_finite_ground():
    """Its two terminations are in-plane vertices 180 m apart. The old
    pre-flight refused the design on the below/below range."""
    MomwireEngine(_builder("wire.terminated_longwire"), ground=SOIL_A)


# Two buried wires 40 m apart at 5 mm with an elevated dipole: nothing
# crosses the plane, so momwire#2209's floor clamp (crossing decks only) does
# not reach it, and their facing ends pair at theta = 0.0119 deg, under the
# 0.016667 deg floor, inside the R1 cap over low-loss dry soil. Measured on
# momwire 0.102.0: the pre-flight refuses with the fill's sentence, and the
# fill refuses the same deck with the same sentence when the pre-flight is
# bypassed. At 10 m apart the same deck constructs and solves.
BURIED_PAIR = """\
CM two buried wires, no crossing node (AK#1464)
CE
GW 1 21 -10 0 10 10 0 10 0.001
GW 2 9 -24 5 -0.005 -20 5 -0.005 0.001
GW 3 9 20 5 -0.005 24 5 -0.005 0.001
GE -1
GN 2 0 0 0 5 0.001
EX 0 1 11 0 1 0
FR 0 1 0 0 7.1 0
EN
"""


def test_a_wire_strictly_below_is_still_asked():
    """The guard is 'strictly below', not 'no crossing': a deck momwire
    still refuses is refused by momwire's own sentence.

    The deck moves as momwire serves more, and it has now moved three times.
    Until 0.55.0 this used the #1135 corner at spade depth, which refused on
    the below/below range; 0.55.0 served that range (momwire#1058) and the
    corner became `radial_factor` 3.0 at 20 mm. 0.56.0 extended the
    below/below table to 0.016667 deg (U9) and served that corner too, so it
    became `radial_factor` 6.0 at 20 mm over low-loss dry soil (5 / 0.001),
    where #1187's R1 cap kept the refusing pairs inside it.

    momwire#2209 G1 (0.101.0) then serves a CROSSING deck's sub-floor pairs at
    the floor, and the buried-radial vertical is one: that corner now
    constructs and solves (145.9+214.8j ohm on the laptop, 2026-12-07), as
    every BRV corner does. So the refused deck is now one with no crossing
    node, `BURIED_PAIR` above, which is the class momwire still refuses."""
    from antennaknobs.file_designs import builder_from_text

    b = builder_from_text("buried_pair.nec", BURIED_PAIR)()
    with pytest.raises(ValueError, match="below/below pair elevation"):
        MomwireEngine(b, ground=("finite", 5.0, 0.001))
