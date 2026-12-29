"""Mesh steps on a density ladder (AK#2472).

A density ladder refines every wire together, but a SHORT wire's count only
moves when the rung crosses a threshold: its nominal count is its length at
the rung's per-quarter-wave density, rounded, and the engine then coerces a
fed or named wire to its basis' parity. So a 0.1 m feed wire can sit at 1
segment for five rungs and then jump to 3, and the ladder's answers, which
converge smoothly within each run of rungs, step between the two feed
models. The step is the mesh changing model, not the solver failing to
converge, and these helpers name the rungs where it happens so a chart and a
table can label them.

The counts compared are the ones each engine SOLVED: the engine's own
`_coerce_wire_tuples` over the design's ``build_wires()`` at that rung, the
seam the density study's N achieved is read from (`sweep._achieved_n`), so
the per-wire counts here sum to that N. They differ per engine (an
odd-parity basis rounds a nominal 2 to 3, an even-parity engine keeps it),
which is why each engine cell carries its own.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple


class WireCount(NamedTuple):
    """One design wire's solved count at one rung: how the wire is named
    (the engines' own refusal labels, ``wire 4``, ``wire 2 (tag 7)``,
    ``wire 3 'feed'``), its segments, and whether its parity PLACES an
    attachment (``hosts``): a wire the engine coerces to its basis' parity
    (it carries a feed, a load or a name, and is not exempt as a vertex
    port's), so that an odd count puts the attachment at a segment centre
    and an even one on a knot. A wire split at its ports is fed exactly
    whatever its count, so its parity places nothing."""

    wire: str
    n: int
    hosts: bool = False


class MeshStep(NamedTuple):
    """A wire whose solved count changes model between two rungs."""

    wire: str
    before: int
    after: int

    def text(self) -> str:
        return f"{self.wire}: {self.before}→{self.after}"


def solved_wire_segments(eng, builder) -> list[WireCount] | None:
    """Each ``build_wires()`` entry's solved segment count on engine
    ``eng``, after the engine's parity coercion, its splits at ports and its
    graded panels (summed back onto the entry they came from), or None when
    the engine cannot say (no coercion seam, or a split it does not map
    back). Read after the engine's solve: coercion is deterministic, and the
    density study already reads N achieved this way."""
    from .network import as_wire
    from .wire_catalog import GradedSegments

    coerce = getattr(eng, "_coerce_wire_tuples", None)
    if coerce is None:
        return None
    try:
        tups = builder.build_wires()
        coerced = coerce(tups)
        authored = list(getattr(eng, "_tup_authored", None) or ())
        if len(authored) != len(coerced):
            if len(coerced) != len(tups):
                return None
            authored = list(range(len(tups)))
        counts = [0] * len(tups)
        for index, t in zip(authored, coerced, strict=True):
            n_seg = as_wire(t).n_seg
            counts[index] += (
                sum(n_seg.counts) if isinstance(n_seg, GradedSegments) else int(n_seg)
            )
        labels = eng._wire_labels(tups)
        exempt = eng._parity_exempt_names()
        out = []
        for i, t in enumerate(tups):
            w = as_wire(t)
            hosts = (
                (w.ex is not None or w.name is not None)
                and w.name not in exempt
                and authored.count(i) == 1
                and not isinstance(w.n_seg, GradedSegments)
            )
            out.append(WireCount(str(labels[i]), counts[i], hosts))
        return out
    except (ValueError, NotImplementedError, AttributeError, TypeError):
        return None


def mesh_step(
    before: Sequence[WireCount] | None, after: Sequence[WireCount] | None
) -> list[MeshStep]:
    """The wires whose solved count changes MODEL from rung ``before`` to
    rung ``after`` (each a `solved_wire_segments`, the same design's wires
    in the same order).

    A wire is a step when its count goes from a single segment to several
    or back (one segment carries a single unknown, so the wire's current
    has no shape until it splits), or when it HOSTS an attachment (a feed,
    a load, a named port) and its count changes parity: an odd count puts
    the attachment at a segment centre, an even one on a knot, which is a
    different model of the gap. An unattached wire's parity carries no
    such meaning (nothing sits at its middle) and flips at almost every
    rung of a ladder, so it is not a step. Any other change, 2→4 or 3→5, is
    the ordinary refinement the ladder is made of.

    Nothing is compared, and the answer is empty, when either rung is
    missing or the two do not have the same number of wires (a design whose
    wire list moves with the mesh)."""
    if before is None or after is None or len(before) != len(after):
        return []
    out = []
    for was, now in zip(before, after, strict=True):
        a, b = was.n, now.n
        if a == b:
            continue
        hosts = was.hosts or now.hosts
        if (a == 1) != (b == 1) or (hosts and a % 2 != b % 2):
            out.append(MeshStep(now.wire, a, b))
    return out


def ladder_steps(
    rungs: Sequence[Sequence[WireCount] | None],
) -> list[list[MeshStep] | None]:
    """Each rung's `mesh_step` against the last rung before it whose counts
    were read: the first such rung has none (``[]``), and a rung whose own
    counts were not read is None (not checked)."""
    out: list[list[MeshStep] | None] = []
    last = None
    for counts in rungs:
        if counts is None:
            out.append(None)
            continue
        out.append([] if last is None else mesh_step(last, counts))
        last = counts
    return out


def steps_text(steps: Sequence[MeshStep] | None) -> str:
    """The steps as the tables print them: ``wire 4: 1→3``, several joined
    by ``; ``, empty for none."""
    return "; ".join(s.text() for s in steps or ())


#: The line under a table that labels a step: what the column means.
NOTE = (
    "  mesh step = a wire leaves one segment, or a fed wire's count changes "
    "parity, at this rung: a plateau that ends in a jump there is the step "
    "between two meshes, not a failure to converge"
)
