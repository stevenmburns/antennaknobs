"""The mesh step beside a source that NEC-2 and NEC-4.2 misread (AK#1231,
AK#1900): where it is, how large, and the advisory that says so.

Both engines put the source's volts on one segment and read the input
resistance wrong when the segments near it change length. momwire and NEC-5 do
not. Measured on a 14.2 MHz dipole, NEC-2 (PyNEC) against momwire bs2 on the
same wires (``scratch/1900-stepped-mesh/``, ``probe_dipole.py``), R low by:

    joint beside the source     1.2:1  1 %    2:1  4-8 %     2.4:1  6-11 %
    joint one segment away      2.4:1  1 %    5.5:1  4 %     7:1    5-6 %
    joint two segments away     5:1  1.5 %    9.5:1  4 %     11.8:1 6 %

Three facts from the same probes shape the rule (`probe_sides.py`):

* the two sides of the source ADD: a step on one side costs half what it costs
  on both (3:1 on one side is 3.4 %, 2:1 on both is 4.0 %). So the number
  compared with the bar is the MEAN of the two sides, a side with no joint
  counting 1;
* a source LONGER than its neighbours reads high instead, and saturates: 4:1 on
  both sides is 4 %, 8:1 is 5 %, and one side alone never passes 2.5 %;
* NEC-4.2 reads what NEC-2 reads. Its six rungs on `specialty.buried_dipole`
  (``scratch/1767-buried-dipole/README.md``, against NEC-5) are low by 6.8 % at
  2.4:1 beside the source and 1.1 % at 1.2:1, 6.1 % and 2.2 % at 7:1 and 3.5:1
  one segment away, 6.2 % and 2.4 % at 11.8:1 and 5.9:1 two away: the table's
  figures, so one rule serves both engines.

Every bar below is therefore the same error, about 4 % of R on a plain dipole.
On a design it varies, and can go either way through a matching network. The
note fires on 26 of 104 catalog designs (``catalog.py``); refining the mesh
around the source moves NEC-2's Z by 2 to 37 % on those, and bs2's by under 2 %
on 24 of them. It brings the two together on 15. On the rest (several wires at
the feed, radials) NEC-2 has not settled, which is why the note offers momwire
and NEC-5 first and does not promise that an even mesh is the cure.

Nothing is refused and nothing is re-meshed (Steve, 2026-12-18: an advisory,
and never a re-mesh of the exports alone).
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

SOURCE_STEP_CATEGORY = "SourceSegmentStep"

# The mean step of the two sides of a source that draws the note, for a joint
# 0, 1 and 2 segments away from it.
SOURCE_STEP_BARS = (2.0, 5.5, 9.5)
# The same for a source longer than the segments on both sides of it.
LONG_SOURCE_BAR = 0.25


class Joint(NamedTuple):
    """A change of segment length on one side of a source: ``outer`` is the
    wire (1-based, as GW tags are) whose segments come next after ``inner``'s,
    and ``ratio`` is outer : inner length."""

    ratio: float
    inner: int
    outer: int


class SourceStep(NamedTuple):
    """The step ``away`` segments from a source (0: at the ends of the source
    segment itself), with one `Joint` per side that has a next segment."""

    source: tuple[int, int]  # 1-based (tag, segment)
    away: int
    joints: tuple[Joint, ...]

    @property
    def mean(self) -> float:
        """Outer : inner length averaged over the source's two sides, a side
        with no next segment counting 1."""
        return (sum(j.ratio for j in self.joints) + 2 - len(self.joints)) / 2

    @property
    def ratio(self) -> float:
        """Outer : inner length on the worse side, the one furthest from 1."""
        ratios = [j.ratio for j in self.joints]
        return max(ratios) if self.mean >= 1 else min(ratios)


def source_steps(tups, sources) -> list[SourceStep]:
    """The step at each distance from each of `sources` (1-based ``(tag,
    segment)`` into `tups`), for every distance `SOURCE_STEP_BARS` covers.

    Segments are joined as NEC joins them: an end that lands on any knot of
    any wire. Where several wires meet, the longest next segment is the
    step."""
    sources = list(dict.fromkeys(sources or ()))
    if not sources:
        return []
    p0 = np.array([t[0] for t in tups], dtype=float)
    d = np.array([t[1] for t in tups], dtype=float) - p0
    n = np.array([int(t[2]) for t in tups])
    length2 = np.einsum("ij,ij->i", d, d)
    seg_len = np.sqrt(length2) / n

    def joined(i, seg, knot):
        """``(wire, segment, far knot)`` of every other segment on `knot` of
        wire `i`, whose own segment `seg` is not counted. Wires are 0-based
        here, segments 1-based: segment k lies between knots k - 1 and k."""
        point = p0[i] + d[i] * (knot / n[i])
        k = np.rint(np.einsum("ij,ij->i", point - p0, d) / length2 * n)
        k = np.clip(k, 0, n).astype(int)
        gap = np.linalg.norm(p0 + d * (k / n)[:, None] - point, axis=1)
        out = []
        for j in np.flatnonzero(gap <= 1e-3 * np.minimum(seg_len, seg_len[i])):
            for other, far in ((int(k[j]), int(k[j]) - 1), (int(k[j]) + 1,) * 2):
                if 1 <= other <= n[j] and (j, other) != (i, seg):
                    out.append((int(j), other, far))
        return out

    found = []
    for tag, seg in sources:
        i = tag - 1
        sides = []
        for knot in (seg - 1, seg):
            row = []
            front = [(i, seg, knot)]
            seen = {(i, seg)}
            for _away in SOURCE_STEP_BARS:
                worst = None
                ahead = []
                for a, s, k in front:
                    for b, other, far in joined(a, s, k):
                        if (b, other) in seen:
                            continue
                        seen.add((b, other))
                        ahead.append((b, other, far))
                        ratio = float(seg_len[b] / seg_len[a])
                        if worst is None or ratio > worst.ratio:
                            worst = Joint(ratio, a + 1, b + 1)
                row.append(worst)
                front = ahead
            sides.append(row)
        for away, pair in enumerate(zip(*sides, strict=True)):
            joints = tuple(joint for joint in pair if joint is not None)
            if joints:
                found.append(SourceStep((tag, seg), away, joints))
    return found


def _severity(step: SourceStep) -> float:
    """How far past its bar a step is; above 1 draws the note. The tolerance
    keeps a step AT the bar quiet whatever its float noise."""
    tol = 1 + 1e-6
    short = (step.mean - 1) / (SOURCE_STEP_BARS[step.away] * tol - 1)
    if step.away == 0 and step.mean < 1:
        return LONG_SOURCE_BAR / (step.mean * tol)
    return short


def misread_steps(tups, sources) -> list[SourceStep]:
    """Each source's worst step that is past its bar, the worst source
    first."""
    worst: dict[tuple[int, int], SourceStep] = {}
    for step in source_steps(tups, sources):
        if _severity(step) > 1 and (
            step.source not in worst or _severity(step) > _severity(worst[step.source])
        ):
            worst[step.source] = step
    return sorted(worst.values(), key=_severity, reverse=True)


def _segment_m(tups, tag) -> float:
    p0, p1, n = tups[tag - 1][:3]
    return float(np.linalg.norm(np.subtract(p1, p0, dtype=float)) / int(n))


def _listed(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _wires(tups, tags) -> str:
    """ "wire 2 ('feed')", "wires 1 and 3"."""
    tags = sorted(set(tags))
    words = []
    for tag in tags:
        t = tups[tag - 1]
        name = t[4] if len(t) >= 5 else None
        words.append(f"{tag} ({name!r})" if name else str(tag))
    return ("wire " if len(tags) == 1 else "wires ") + _listed(words)


def source_step_note(tups, sources, engine: str) -> dict | None:
    """The advisory for `engine` ("NEC-2", "NEC-4.2") solving, or reading a
    deck of, `tups` driven at `sources`; None when no step is past its bar.
    Wires are numbered as the deck's GW tags are. With several sources past
    it, the worst is described and the others are named."""
    steps = misread_steps(tups, sources)
    if not steps:
        return None
    step = steps[0]
    low = step.mean >= 1
    # The sides that step the way the note is about, so the remedy never asks
    # for more segments on a side that is already even.
    joints = [j for j in step.joints if (j.ratio > 1.2 if low else j.ratio < 0.8)]
    inner, outer = (
        _wires(tups, [getattr(j, side) for j in joints]) for side in ("inner", "outer")
    )
    worst = next(j for j in joints if j.ratio == step.ratio)
    inner_m, outer_m = _segment_m(tups, worst.inner), _segment_m(tups, worst.outer)
    size = f"{step.ratio:.1f}:1" if low else f"1:{1 / step.ratio:.1f}"
    if step.away == 0:
        what = (
            f"The source segment, on {_wires(tups, [step.source[0]])}, is "
            f"{inner_m * 1000:.3g} mm long and the segments next to it, on {outer}, "
            f"are {outer_m * 1000:.3g} mm, a {size} step"
        )
    else:
        apart = "One segment" if step.away == 1 else "Two segments"
        what = (
            f"{apart} from the source on {_wires(tups, [step.source[0]])}, the "
            f"segments step from {inner_m * 1000:.3g} mm on {inner} to "
            f"{outer_m * 1000:.3g} mm on {outer}, {size}"
        )
    fix = (
        f"give {outer} more segments, about {step.ratio:.1f} times as many"
        if low
        else f"give {inner} more segments, an odd number so the source stays in "
        "the middle"
    )
    others = {s.source[0] for s in steps[1:]} - {step.source[0]}
    also = f" The same goes for the source on {_wires(tups, others)}." if others else ""
    return {
        "category": SOURCE_STEP_CATEGORY,
        "text": (
            f"{what}. On a plain dipole {engine} reads the input resistance too "
            f"{'low' if low else 'high'} at a step this large, by about 4 % or "
            f"more, and its gain too {'high' if low else 'low'} to match; momwire "
            "and NEC-5 do not. Solve it on one of those, or even the segment "
            f"lengths out from the source: {fix}, then the joints beyond, and "
            f"check that the answer settles.{also} Nothing was refused or remeshed "
            "(antennaknobs#1231, #1900)."
        ),
    }
