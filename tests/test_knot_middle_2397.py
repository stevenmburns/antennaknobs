"""AK#2397 (a), Steve 12-30: on a `knot_sites` engine a port at the middle of
an even count is a knot, so the wire keeps its count.

`knot_sites` (bs2's family while feed_break is on) already kept a POSITIONED
port at an interior knot on the whole wire. A port at the middle (``at``
None) was still bumped to the next odd count so a segment centre sat there,
which re-meshed the wire for nothing: the middle of an even count is a knot,
and the gap feeds it exactly. On the issue deck that bump (sleeve loads at
knot 4 of 8, taken to 9) was 5e-4 of the 6.0e-4 left against momwire's NEC-5
drop-in with feed_break on.

The geometry is `test_multi_port_split_1511`'s dipole, ten segments, fed at
the middle.
"""

from __future__ import annotations

import numpy as np
import pytest
from test_multi_port_split_1511 import _b

import antennaknobs.web.examples  # noqa: F401  registration order
from antennaknobs.network import PortOnWire
from antennaknobs.web import adapter

pytestmark = pytest.mark.skipif(
    not hasattr(PortOnWire("x"), "at"),
    reason="the installed momwire's PortOnWire has no wire/at (momwire#1059)",
)


def _needs_feed_break():
    spec = adapter._BACKENDS_BY_NAME.get("bs2")
    if spec is None or not adapter._offers_feature(spec, "feed_break"):
        pytest.skip("the installed momwire does not offer feed_break (momwire#2407)")


def _engine(feed_break, **params):
    req = {"momwire_model": "bs2", "model_options": {"feed_break": feed_break}}
    return adapter._make_momwire_engine(req, _b(**params))


def test_with_feed_break_a_middle_port_keeps_an_even_count():
    _needs_feed_break()
    eng = _engine(True, n_seg=10, feed_at=None)
    assert eng.knot_sites
    assert eng._edge_segments == [[10]], "the middle knot took the parity bump"
    (feed,) = [r for r in eng.fed_segments() if r["port"] == "feed"]
    assert feed["site"] == "knot" and feed["segments"] == 10


def test_the_middle_is_the_knot_at_one_half():
    """``at`` None and an explicit 0.5 are one port on one mesh: the same Z to
    the last bit. Before (a) the first was solved on 11 segments."""
    _needs_feed_break()
    z_none = complex(_engine(True, n_seg=10, feed_at=None).impedance()[0])
    z_half = complex(_engine(True, n_seg=10, feed_at=0.5).impedance()[0])
    assert z_none == z_half


def test_an_odd_count_and_feed_break_off_are_unchanged():
    _needs_feed_break()
    # feed_break off: no knot sites, so the even count still takes the bump.
    eng = _engine(False, n_seg=10, feed_at=None)
    assert not eng.knot_sites and eng._edge_segments == [[11]]
    (feed,) = [r for r in eng.fed_segments() if r["port"] == "feed"]
    assert feed["site"] == "centre"
    # An odd count already has a segment centre at the middle.
    eng = _engine(True, n_seg=11, feed_at=None)
    assert eng._edge_segments == [[11]]
    (feed,) = [r for r in eng.fed_segments() if r["port"] == "feed"]
    assert feed["site"] == "centre"
    assert np.isfinite(complex(eng.impedance()[0]))
