"""The far-field-source tests may skip, but only for their one reason (AK#2460).

`tests/test_far_elements_2460.py` needs a momwire whose solvers carry
`far_elements` (momwire#1664). The recorded pointer, momwire 0.109.0, has
none, so on CI those tests skip, and in dev mode they run. A skip is a place
a failure can hide: a broken import, a renamed method or a momwire that
dropped it would all read as "this momwire has no far_elements". This file
imports the module, so an ImportError fails here rather than skipping, and
pins the skip to the one cause, checked independently of the module's own
probe.
"""

from __future__ import annotations

import momwire
import test_far_elements_2460 as mod

from antennaknobs.engines import momwire as engine_mod


def test_the_module_imports_cleanly():
    assert mod.HAVE_FAR_ELEMENTS in (True, False)


def test_it_skips_exactly_when_momwire_has_no_far_elements():
    for cls in (momwire.BSplineSolver, momwire.SinusoidalSolver):
        has_method = callable(getattr(cls, "far_elements", None))
        assert mod.HAVE_FAR_ELEMENTS is has_method, cls.__name__


def test_the_engine_probe_agrees_with_the_skip():
    """The engine's live probe and the module's must name the same momwire:
    otherwise the tests could skip while the app reads the sources."""
    assert engine_mod._offers_far_elements(momwire.BSplineSolver) is (
        mod.HAVE_FAR_ELEMENTS
    )


def test_the_skip_names_the_missing_method():
    assert "far_elements" in mod.SKIP_REASON
    mark = mod.needs_far.mark
    assert mark.kwargs["reason"] == mod.SKIP_REASON
    assert mark.args == (not mod.HAVE_FAR_ELEMENTS,)


def test_every_skip_in_the_module_is_that_one():
    """No test there skips for a reason of its own."""
    for name in dir(mod):
        if not name.startswith("test_"):
            continue
        for mark in getattr(getattr(mod, name), "pytestmark", []):
            if mark.name == "skipif":
                assert mark.kwargs["reason"] == mod.SKIP_REASON, name
