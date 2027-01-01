"""A wire's material as NEC cards: the GW radius, LD 5 and LD 2 (issue #1523).

NEC has no insulated-wire card (NEC-2 never had one, and NEC-5 dropped NEC-4's
IS), so every deck writer here spells a dielectric jacket with the cards it does
have. momwire models the jacket as the Popović–Nešić PAIR (momwire#865):

  * the kernel sees the equivalent radius a′ = a·(b/a)^((εr−1)/εr), which is
    the jacket's effect on the charge;
  * a distributed series inductance L′ = (μ0/2π)·(1 − 1/εr)·ln(b/a) puts back
    the inductance that enlarging the radius removed.

The NEC writers used to write L′ alone, on the bare radius. That gets the
phase velocity right only to first order and overstates the V/I line impedance
by 2–9 %. On a jacketed dipole the two spellings differ by 1.6–5 % of |Z|, by
the same amount on bs2, razor2p and NEC-5 (#1523's verdict). This module is
the one place the pair is spelled, so the NEC-5 deck, PyNEC's card calls and the
exported NEC-2 deck cannot disagree about what a jacket is.

WRITING a′ ON THE GW CARD MOVES LD 5 TOO. NEC evaluates a conductor's internal
impedance at the GW radius, and at a′ that is a thicker wire: the copper's
resistance would fall by 41–80 % on the catalog's PVC wires. Scaling the
conductivity by (a/a′)² puts it back exactly. A round conductor's internal
impedance is Z = k·I0(ka) / (2πaσ·I1(ka)) with k = √(jωμ0σ), and σ′ = σ·(a/a′)²
leaves both k·a and k/(aσ) unchanged at a′. That holds at every frequency, so
one card still serves a sweep.

READING THE PAIR BACK (issue #1591): ``jacket_from_equivalent_radius`` inverts
``equivalent_radius``/``insulation_inductance`` — from a GW radius a′ and an
LD 2 inductance L′ alone, ``ln(a'/a) = L' / (mu0/2pi)`` gives back the exact
conductor radius a, no root-finding needed. (b, εr) is NOT recoverable the
same way: only the product k·ln(b/a) (k = 1 − 1/εr) is pinned by a′ and L′, so
every (b, εr) on that curve is electrically identical (same a′, same L′). The
inverse reports one canonical member of that family, not a measurement of the
physical jacket.

A LOSSY JACKET'S LOSS IS DROPPED, AND SAID (AK#1997). The pair above is a
lossless jacket. Its dielectric loss is a charge-side term (½ω·Im(S′)·|q|² watts
per metre, momwire#765), and LD 2's one place for a loss is a series R′, which
burns where the CURRENT is large instead. EZNEC writes that R′ (capture 0206).
It comes near the charge-side answer around a half wave only: on 0206's own wire
the R′ gives 0.93 of the added feed resistance at 0.5 λ, 0.82 at 0.46 λ, 0.61 at
0.4 λ, 0.09 at 0.2 λ and 0.006 at 0.1 λ (``scratch/1997-jacket-loss/``), and it holds
at one frequency only. So no writer here emits it. The cards are the lossless
jacket's, the deck says the loss was dropped (`jacket_loss_cards`), and the
engine solving it says so beside the answer (`jacket_loss_note`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from momwire import equivalent_radius, insulation_inductance

from ..wire_catalog import as_wire

if TYPE_CHECKING:
    from ..wire_catalog import WireSpec

# mu0/2pi, DERIVED from momwire's own constant rather than copied, so this
# can never drift from the value `equivalent_radius`/`insulation_inductance`
# actually used: probe radii chosen so ln(b/a) = 1 and (1 - 1/eps_r) = 0.5
# make `insulation_inductance` return exactly (mu0/2pi)/2.
_MU0_2PI = 2.0 * float(insulation_inductance(1.0, math.e, 2.0))

# The one-parameter family of (insulation_radius, eps_r) pairs that share a
# given a'/L' is reported through this eps_r — an arbitrary but fixed choice
# (>1, so `insulation_inductance`'s own validation accepts it) with no
# physical significance; see the module docstring.
CANONICAL_INSULATION_EPS_R = 2.0

# A deck that carries a jacket says so, because its GW radius is larger than the
# wire gauge's and a reader comparing the two would otherwise suspect a bug.
JACKET_COMMENT_CARDS = (
    "CM jacketed wire: GW radius = equivalent radius a' = a*(b/a)^((er-1)/er)",
    "CM its LD 5 conductivity is scaled by (a/a')^2; LD 2 = jacket inductance",
)

# AK#1677: momwire#1154 adds a charge-side elastance dS' = ln(b/a)/(2*pi*eps0*
# epsr)*(1 - 1/eps~) for a jacketed wire IN SOIL, on top of the free-space a'+L'
# pair `JACKET_COMMENT_CARDS` documents above. No NEC card (NEC-2 or NEC-5) has
# a place to put a charge-side term at all, so a deck with a jacketed BURIED
# wire is silently the wrong antenna by tens of ohms at the feed once momwire
# carries the correction (measured -9.7-j46 ohm on a 5 m buried dipole, soil A,
# 7 MHz) — this says so instead of leaving it unstated. Plain-English text for
# a response-level advisory, kept beside the deck spelling so the two can never
# say something different about the same wire.
BURIED_JACKET_ADVISORY_TEXT = (
    "The insulated wire below ground carries an in-soil charge correction "
    "(momwire) that no NEC card can express; this deck models its jacket as "
    "if in air, so its impedance will differ from antennaknobs'."
)
BURIED_JACKET_ADVISORY_CARDS = (
    "CM insulated wire below ground: momwire's in-soil charge correction has",
    "CM no NEC card; this deck models the jacket as if in air, so its",
    "CM impedance will differ from antennaknobs' (issue #1677)",
)

# The card naming a jacket loss tangent a deck leaves out (AK#1997), one per
# value, whole on its own line so `nec_import` can report it on reading the
# deck back.
JACKET_LOSS_CARD = "CM jacket loss dropped:"
JACKET_LOSS_CATEGORY = "JacketLossDropped"
_JACKET_LOSS_WHY = (
    "CM the jacket cards here (GW radius and LD 2) hold no dielectric loss, so",
    "CM this deck solves those jackets as lossless (antennaknobs issue #1997)",
)


def jacket_loss_tangent(spec: WireSpec | None) -> float:
    """The loss tangent of the jacket `spec` wears; 0.0 for a lossless jacket
    or none."""
    if spec is None or not spec.insulation_radius:
        return 0.0
    return float(spec.insulation_loss_tangent or 0.0)


def _lossy_tags(wires, default_spec, tags_of=None) -> dict[float, list[int]]:
    """``{loss tangent: GW tags}`` over ``wires`` (``build_wires()`` entries),
    a wire without its own spec taking ``default_spec``'s. ``tags_of[i]`` is
    the tags wire ``i`` is written as; without it, tag ``i + 1``."""
    found: dict[float, list[int]] = {}
    for i, t in enumerate(wires):
        spec = as_wire(t).spec
        tand = jacket_loss_tangent(spec if spec is not None else default_spec)
        if tand:
            tags = tags_of[i] if tags_of is not None else (i + 1,)
            found.setdefault(tand, []).extend(tags)
    return found


def _tag_ranges(tags) -> list[str]:
    """``[1, 2, 3, 7]`` as ``["1-3", "7"]``."""
    runs: list[list[int]] = []
    for tag in sorted(tags):
        if runs and tag == runs[-1][1] + 1:
            runs[-1][1] = tag
        else:
            runs.append([tag, tag])
    return [str(a) if a == b else f"{a}-{b}" for a, b in runs]


def jacket_loss_cards(wires, default_spec, tags_of=None) -> list[str]:
    """The comment cards saying which jackets' loss a deck leaves out, or
    ``[]`` when no jacket has any."""
    lossy = _lossy_tags(wires, default_spec, tags_of)
    cards = []
    for tand, tags in lossy.items():
        ranges = _tag_ranges(tags)
        # Four ranges a card, so it stays inside NEC-2's 80 columns.
        for k in range(0, len(ranges), 4):
            cards.append(
                f"{JACKET_LOSS_CARD} loss tangent {tand:g}, "
                f"GW {' '.join(ranges[k : k + 4])}"
            )
    return [*cards, *_JACKET_LOSS_WHY] if cards else []


def jacket_loss_note(wires, default_spec) -> dict | None:
    """The advisory beside an answer from the NEC cards, whose jackets are
    lossless (AK#1997); None when no jacket has a loss tangent."""
    lossy = _lossy_tags(wires, default_spec)
    if not lossy:
        return None
    what = "; ".join(
        f"{tand:g} on GW {', '.join(_tag_ranges(tags))}" for tand, tags in lossy.items()
    )
    return {
        "category": JACKET_LOSS_CATEGORY,
        "text": (
            f"The wire insulation has a dielectric loss tangent ({what}). The NEC "
            "cards for an insulated wire hold no such loss, so this answer treats "
            "the insulation as lossless: the resistance and the lost power it adds "
            "are missing here. The momwire solvers bs2, sinusoidal and razor2p "
            "include them (antennaknobs#1997)."
        ),
    }


def has_buried_jacketed_wire(wires, default_spec, *, ground_z: float = 0.0) -> bool:
    """True if some wire carrying an insulation jacket has an endpoint
    strictly below the ground plane at ``ground_z`` (AK#1677).

    A wire's EFFECTIVE spec is its own ``spec``, else ``default_spec`` — the
    design's ``build_wire_material()`` — the same fallback every writer here
    already uses for the LD cards (`nec_wire_material`, `_build_material_lines`
    in `engines/nec5.py`), so a spec-less buried radial that inherits a
    jacketed design default is caught exactly as it is for the LD cards.

    Checking either endpoint is enough: a wire crossing the plane mid-span is
    refused upstream, by name, before this ever runs
    (`engines.nec2.refuse_nec2_geometry`,
    `NEC5Engine._check_geometry_against_ground`), so a wire that reaches here
    with one end below ``ground_z`` is wholly on that side or ends AT the
    plane — never straddling it.
    """
    for w in wires:
        eff = w.spec if w.spec is not None else default_spec
        if eff is None or not getattr(eff, "insulation_radius", None):
            continue
        if float(w.p0[2]) < ground_z or float(w.p1[2]) < ground_z:
            return True
    return False


# The web slot's "wire radius (m)" field sends this when the user has not
# touched it, so it means "auto" (the design's own radius), never an override.
AUTO_WIRE_RADIUS = 0.0005


def effective_default_radius(wire_radius: float | None, spec: WireSpec | None) -> float:
    """The radius a spec-less wire gets — MomwireEngine's precedence, shared by
    every NEC deck writer so the slot's field means the same thing on every
    engine (QRZ #170).

    A non-None ``wire_radius`` other than ``AUTO_WIRE_RADIUS`` wins; else the
    design-level ``spec`` (``build_wire_material()``) radius; else
    ``AUTO_WIRE_RADIUS``. A wire's own ``Wire.spec`` beats all three — callers
    apply that per wire, since this only moves the default.
    """
    if wire_radius is not None and wire_radius != AUTO_WIRE_RADIUS:
        return float(wire_radius)
    if spec is not None:
        return spec.radius
    return AUTO_WIRE_RADIUS


@dataclass(frozen=True)
class NecWireMaterial:
    """One wire's material cards."""

    radius: float  # GW card radius, m
    conductivity: float | None  # LD 5, S/m; None = no card (PEC)
    inductance: float | None  # LD 2, H/m; None = no card (bare wire)


def nec_wire_material(
    radius: float,
    conductivity: float | None,
    spec: WireSpec | None,
    *,
    pair: bool = True,
) -> NecWireMaterial:
    """The NEC cards for a wire of conductor radius ``radius`` [m] and
    ``conductivity`` [S/m, None = PEC], jacketed as ``spec`` says.

    A bare wire (``spec`` None, or no ``insulation_radius``) passes through
    unchanged. ``pair=False`` is the inductance-only spelling: the bare radius,
    the unscaled conductivity and L′. It is for a consumer that drops the LD
    cards (SimNEC's portal), where a′ without its L′ would be half of a model.

    A jacket's loss tangent is in none of the three (see the module docstring):
    every caller that writes or solves these cards says so with
    `jacket_loss_cards` or `jacket_loss_note`.
    """
    if spec is None or not spec.insulation_radius:
        return NecWireMaterial(radius, conductivity, None)
    b, eps_r = spec.insulation_radius, spec.insulation_eps_r
    # momwire's own refusal, verbatim, so every engine says the same thing when
    # the slot's radius override (QRZ #170) swallows a jacket: without it the
    # coated-wire pair has a negative thickness and writes a GW radius SMALLER
    # than the conductor.
    if not b > radius:
        raise ValueError(
            f"insulation_radius ({b}) must exceed the conductor radius ({radius})"
        )
    inductance = float(insulation_inductance(radius, b, eps_r))
    if not pair:
        return NecWireMaterial(radius, conductivity, inductance)
    a_eq = float(equivalent_radius(radius, b, eps_r))
    if conductivity is not None:
        conductivity = conductivity * (radius / a_eq) ** 2
    return NecWireMaterial(a_eq, conductivity, inductance)


def jacket_from_equivalent_radius(
    a_eq: float, inductance: float
) -> tuple[float, float, float] | None:
    """Invert the a′+L′ pair (issue #1591): given a GW card's radius ``a_eq``
    and an LD 2 card's inductance ``inductance`` [H/m], recover a (conductor
    radius, insulation_radius, insulation_eps_r) triple that reproduces both
    exactly through ``nec_wire_material`` — see the module docstring for why
    the radius is exact and (b, εr) is one member of a family rather than a
    measurement.

    Returns ``None`` when ``inductance`` does not correspond to a physical
    jacket on ``a_eq``: a jacket only ever inflates the equivalent radius
    (a < a′), so ``inductance`` must be positive and imply a radius strictly
    less than ``a_eq``. A non-jacket LD 2 card (no inductance to invert, or
    one that fails this check) is the caller's cue to report the card as
    untranslated rather than call this function at all.
    """
    if inductance <= 0.0:
        return None
    ln_ratio = inductance / _MU0_2PI  # ln(a_eq / a), from the identity above
    radius = a_eq * math.exp(-ln_ratio)
    if not (0.0 < radius < a_eq):
        return None
    k = 1.0 - 1.0 / CANONICAL_INSULATION_EPS_R
    insulation_radius = radius * math.exp(ln_ratio / k)
    return radius, insulation_radius, CANONICAL_INSULATION_EPS_R


def jacket_resting_at(
    a_eq: float, inductance: float, height: float
) -> tuple[float, float, float] | None:
    """The member of the a′+L′ family (:func:`jacket_from_equivalent_radius`)
    whose jacket RESTS on a ground ``height`` below the wire's axis: outer
    radius b = ``height``, with the εr that keeps a′ and L′ exactly (AK#2355).

    A deck cannot say which (b, εr) it meant, and every member is
    electrically the same wire. But a wire laid alongside the ground at a
    height under the canonical member's b would read as a jacket sunk into
    the soil, which the deck never described: the engines judge the stand-off
    by b. The resting member is the one reading of such a deck that is a wire
    lying ON the ground, and it is what AK's own writers emit for a jacketed
    wire laid there (axis one jacket radius up).

    ``None`` when no member rests there: every member has b > a′, so a
    ``height`` at or under a′ cannot be one; and a ``height`` at or above the
    canonical b needs no other member.
    """
    inverted = jacket_from_equivalent_radius(a_eq, inductance)
    if inverted is None:
        return None
    radius, canonical_b, _ = inverted
    if not (a_eq < height < canonical_b):
        return None
    # k ln(b/a) = ln(a'/a) pins k = 1 - 1/εr for the chosen b.
    k = math.log(a_eq / radius) / math.log(height / radius)
    return radius, height, 1.0 / (1.0 - k)
