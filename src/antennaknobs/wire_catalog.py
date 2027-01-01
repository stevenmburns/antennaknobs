"""Wire and cable stock: the physical-materials half of the old `network`
module (momwire#456 workstream 2, phases A and B).

`network.py` grew two unrelated populations: the circuit spec (ports,
branches, sources, `Network`), which moved down into `momwire.networks`
(and back into `antennaknobs.mw.networks`, AK#2219),
and this — the catalog of physical wire and feedline stock
(`WireSpec`/`WIRES`, `CABLES`), the named `build_wires()` entry
(`Wire`/`as_wire`), the two-wire line geometry (`two_wire_params`,
`balanced_line_from_geometry`), and the named-wire/port cross-check
(`validate_named_wires_referenced`). None of it is circuit math; all of it
is geometry and engine-contract code that stays in antennaknobs.

This module is where physical STOCK is resolved to electrical numbers, so
it owns both name→spec resolvers the circuit types no longer carry:
`cable_from_catalog` (momwire's `TL.from_cable` takes a `Cable`, never a
name — momwire ships no catalog) and `balanced_line_from_geometry`
(momwire's `BalancedLine` has no `from_geometry`, because deriving zdiff/vf
from conductors needs `WIRES`).

Import compatibility: `antennaknobs.network` re-exports everything here, so
existing `from antennaknobs.network import Wire, CABLES, ...` imports keep
working unchanged.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, replace
from typing import NamedTuple

# `Cable` is the network layer's — promoted in momwire#456 ws2 from a local
# catalog record to the FORMAL line spec `TL.from_cable` takes, and copied
# back into antennaknobs' momwire layer with the rest of the reducer (AK#2219
# stage 1). Re-exported from here (and, through here, from
# `antennaknobs.network`) so the catalog's entries and every
# `from antennaknobs.network import Cable` keep their one type.
from .mw.networks import BalancedLine, Cable, PortAtEnd, PortAtVertex, PortOnWire

# Nominal catalog values assembled from typical published matched-loss tables
# (dB/100 ft at HF/VHF) — vendor datasheets vary by a few tens of percent
# between constructions, so treat these as representative, not as any one
# manufacturer's spec.
CABLES = {
    "RG-58": Cable(z0=50.0, vf=0.66, k1=0.40, k2=0.008),
    "RG-8X": Cable(z0=50.0, vf=0.80, k1=0.27, k2=0.0055),
    "RG-213": Cable(z0=50.0, vf=0.66, k1=0.18, k2=0.003),
    "LMR-400": Cable(z0=50.0, vf=0.85, k1=0.122, k2=0.0003),
    "window-450": Cable(z0=450.0, vf=0.91, k1=0.035, k2=0.0002),
    "openwire-600": Cable(z0=600.0, vf=0.95, k1=0.02, k2=0.0001),
}


def cable_from_catalog(name):
    """The `CABLES` entry for `name` — e.g. ``cable_from_catalog("RG-8X")``,
    with the same unknown-key ergonomics as `wire_from_catalog`.

    This is the name→spec step `TL.from_cable` used to do for itself
    (momwire#456 ws2): the branch class lives in momwire, which ships no
    cable table, so the catalog lookup belongs here and the resulting `Cable`
    is what gets passed down::

        TL.from_cable(cable_from_catalog("RG-8X"), "rig", "feed", 30.48)
    """
    if name not in CABLES:
        raise KeyError(
            f"unknown cable {name!r}; available: {', '.join(sorted(CABLES))}"
        )
    return CABLES[name]


COPPER_CONDUCTIVITY = 5.8e7  # S/m (annealed copper, the IACS reference)


@dataclass(frozen=True)
class WireSpec:
    """Catalog entry for the antenna wire itself (issue #316): conductor
    radius and conductivity for skin-effect loss, optional dielectric
    jacket for the insulated-wire velocity-factor effect, and weight per
    meter (jacket included) for the how-heavy-is-this-antenna readout.

    `conductivity=None` means PEC (today's idealization with a real
    radius); `insulation_radius=None` means bare wire. Engines consume
    this via `Builder.build_wire_material()` — momwire models both
    effects, and the NEC engines write both as cards: conductor loss as
    LD 5, a jacket as the equivalent radius plus LD 2 (issue #1523,
    `engines/_nec_wire.py`). A jacket's loss tangent is in momwire's answers
    (except the pulse basis) and not in the NEC cards, whose decks and answers
    say so (AK#1997).
    """

    radius: float  # conductor radius, m
    conductivity: float | None = None  # S/m; None = PEC
    insulation_radius: float | None = None  # jacket outer radius, m
    insulation_eps_r: float | None = None  # jacket relative permittivity
    # The jacket's dielectric loss tangent tan δ (AK#2035, momwire#765);
    # None or 0 is a lossless jacket. Needs insulation_radius.
    insulation_loss_tangent: float | None = None
    weight_g_per_m: float = 0.0  # conductor + jacket
    # This wire may pass through (or touch) other wires without joining them
    # (Steve, 12-16): every engine joins wires only where their ends meet, so
    # a contact anywhere else is refused by name unless one of the two wires
    # says so here (`crossing_wire_contacts`). Such a contact solves as two
    # idealized wires passing through each other, the zero-spacing limit of
    # an insulated crossover, and every result names it. A NEC deck spells it
    # `PASSES_THROUGH_CARD`. Not a material property: it is the geometry's,
    # carried on the spec because the spec is a wire's one attribute record.
    passes_through: bool = False


# Nominal catalog values: bare-copper AWG diameters, copper at 5.8e7 S/m,
# and for the insulated variants a representative PVC hookup-wire jacket
# (εr ≈ 3.5 at HF, jacket ODs typical of stranded hookup wire — vendor
# constructions vary, treat as representative). Weights from copper at
# 8.96 g/cm³ + PVC at 1.4 g/cm³. No jacket here has a loss tangent: it varies
# several-fold with the compound, and a design's ``insulation_loss_tangent``
# sets it (`with_jacket_loss`).
WIRES = {
    "28-awg": WireSpec(
        radius=0.160e-3, conductivity=COPPER_CONDUCTIVITY, weight_g_per_m=0.72
    ),
    "22-awg": WireSpec(
        radius=0.321e-3, conductivity=COPPER_CONDUCTIVITY, weight_g_per_m=2.91
    ),
    "18-awg": WireSpec(
        radius=0.512e-3, conductivity=COPPER_CONDUCTIVITY, weight_g_per_m=7.37
    ),
    "16-awg": WireSpec(
        radius=0.6455e-3, conductivity=COPPER_CONDUCTIVITY, weight_g_per_m=11.73
    ),
    "14-awg": WireSpec(
        radius=0.814e-3, conductivity=COPPER_CONDUCTIVITY, weight_g_per_m=18.65
    ),
    "12-awg": WireSpec(
        radius=1.0265e-3, conductivity=COPPER_CONDUCTIVITY, weight_g_per_m=29.66
    ),
    "28-awg-pvc": WireSpec(
        radius=0.160e-3,
        conductivity=COPPER_CONDUCTIVITY,
        insulation_radius=0.50e-3,
        insulation_eps_r=3.5,
        weight_g_per_m=1.71,
    ),
    "22-awg-pvc": WireSpec(
        radius=0.321e-3,
        conductivity=COPPER_CONDUCTIVITY,
        insulation_radius=0.80e-3,
        insulation_eps_r=3.5,
        weight_g_per_m=5.27,
    ),
    "18-awg-pvc": WireSpec(
        radius=0.512e-3,
        conductivity=COPPER_CONDUCTIVITY,
        insulation_radius=1.05e-3,
        insulation_eps_r=3.5,
        weight_g_per_m=11.07,
    ),
    "16-awg-pvc": WireSpec(
        radius=0.6455e-3,
        conductivity=COPPER_CONDUCTIVITY,
        insulation_radius=1.20e-3,
        insulation_eps_r=3.5,
        weight_g_per_m=16.23,
    ),
    "14-awg-pvc": WireSpec(
        radius=0.814e-3,
        conductivity=COPPER_CONDUCTIVITY,
        insulation_radius=1.45e-3,
        insulation_eps_r=3.5,
        weight_g_per_m=24.98,
    ),
    "12-awg-pvc": WireSpec(
        radius=1.0265e-3,
        conductivity=COPPER_CONDUCTIVITY,
        insulation_radius=1.70e-3,
        insulation_eps_r=3.5,
        weight_g_per_m=37.74,
    ),
}


def wire_from_catalog(name):
    """The `WIRES` entry for `name`, with the same unknown-key ergonomics
    as `TL.from_cable`."""
    if name not in WIRES:
        raise KeyError(f"unknown wire {name!r}; available: {', '.join(sorted(WIRES))}")
    return WIRES[name]


# The workbench knob over a design's ``insulation_loss_tangent``, for the
# ``ui_params`` of a design with a ``wire_type``.
JACKET_LOSS_KNOB = {
    "label": "jacket loss tangent",
    "description": (
        "Dielectric loss tangent of the wire's insulation; 0 is lossless. "
        "A bare wire ignores it."
    ),
    "min": 0.0,
    "max": 0.3,
    "step": 0.001,
    "precision": 3,
}


def with_jacket_loss(spec: WireSpec | None, tan_delta: float | None):
    """``spec`` with its jacket's dielectric loss tangent set to ``tan_delta``
    (AK#1997). A bare wire (or None) has no jacket to be lossy and comes back
    as it is, so a ``wire_type`` dropdown can move between bare and insulated
    wires with the knob left where it is. 0 or None is the catalog's own."""
    tand = float(tan_delta or 0.0)
    if not (math.isfinite(tand) and tand >= 0.0):
        raise ValueError(
            f"insulation_loss_tangent must be finite and >= 0, got {tan_delta!r}"
        )
    if not tand or spec is None or not spec.insulation_radius:
        return spec
    return replace(spec, insulation_loss_tangent=tand)


# ---------------------------------------------------------------------------
# Two-wire line geometry: physical stock → the electrical numbers a
# `BalancedLine` takes. Moved here from `network.py` in momwire#456 ws2 phase
# B — it resolves conductors out of `WIRES`, which is this module's business,
# and momwire's `BalancedLine` has no catalog to reach for.
# ---------------------------------------------------------------------------

# Free-space wave impedance, √(μ₀/ε₀). The two-wire line formula below is
# η₀/π ≈ 119.917 Ω per unit of acosh — the familiar "276·log₁₀(2D/d)" of the
# handbooks is this same constant in base-10 clothing.
ETA0 = 376.730313668


def _conductor_geometry(spec):
    """``(radius, insulation_radius, eps_r)`` from a radius, `WireSpec`, or
    `WIRES` key — the three ways a caller can name a conductor."""
    if isinstance(spec, str):
        spec = wire_from_catalog(spec)
    if isinstance(spec, WireSpec):
        return spec.radius, spec.insulation_radius, spec.insulation_eps_r
    return float(spec), None, None


def two_wire_params(
    spacing: float,
    radius: float,
    radius2: float | None = None,
    *,
    insulation_radius: float | None = None,
    eps_r: float | None = None,
    fill: float | None = None,
) -> tuple[float, float]:
    """``(zdiff, vf)`` of a two-conductor line from its physical dimensions
    (issue #596).

    ``spacing`` is centre-to-centre, ``radius``/``radius2`` are the conductor
    radii (``radius2=None`` → equal conductors); all lengths in metres, to
    match the rest of the package. Use it when you know the *line* — "#14
    wire, six inches apart" — rather than the number off a spool:

        zdiff, vf = two_wire_params(0.1524, 0.000815)   # ≈ 627 Ω, 1.0

    **Bare conductors** are exact, from the general unequal-radius form

        Z = (η₀/2π)·acosh((D² − a₁² − a₂²) / (2·a₁·a₂))

    which collapses to the textbook ``(η₀/π)·acosh(D/d)`` for equal radii
    (evaluated in that direct form when the radii match, which is both exactly
    the identity ``acosh(2x²−1) = 2·acosh(x)`` and better conditioned for
    closely-spaced wires).

    **Insulation** is where the honesty caveats live, because a real balanced
    line is a *partial* dielectric fill — some of the field is in the plastic,
    most is in the air — and no closed form covers every construction. Two
    documented estimators, both reducing the result by ``√ε_eff`` (the
    inductance is unchanged: the jacket is not magnetic), so
    ``vf = 1/√ε_eff``:

    - ``insulation_radius`` + ``eps_r`` — the **coaxial-shell** model: each
      conductor wears a jacket of outer radius ``b``, and the potential
      integral splits into a dielectric part ``(1/εᵣ)·ln(b/a)`` and an air part
      ``ln(D/b)``. Right for jacketed wire and for window line, where the
      conductors are round, jacketed, and separated by mostly air. It uses the
      wide-spacing (``D ≫ b``) logarithmic form for the *correction only* — the
      bare value it corrects stays exact — and it is refused outright when the
      jackets touch (``b₁ + b₂ ≥ D``), where the assumption of air between them
      is simply false.
    - ``fill`` + ``eps_r`` — the **mixing rule** ``ε_eff = 1 + fill·(εᵣ − 1)``
      for the constructions the shell model can't describe: solid-web twinlead,
      or windowed line whose webbing you want to account for empirically.
      ``fill`` is the fraction of the field energy sitting in dielectric, and
      it is a fitted number, not a derived one (≈0.5 for solid twinlead,
      ≈0.15–0.25 for windowed line). Supply it when you have a nameplate ``vf``
      to match; prefer the shell model when you don't.

    Manufacturers' "450 Ω" and "300 Ω" are round numbers over a range of real
    constructions, so expect geometry-derived values to land within a few
    percent of a nameplate, not on it. When you know the nameplate ``vf``,
    it is better data than either estimator here.
    """
    a1 = float(radius)
    a2 = float(radius if radius2 is None else radius2)
    d = float(spacing)
    if a1 <= 0 or a2 <= 0:
        raise ValueError("conductor radii must be positive")
    if d <= a1 + a2:
        raise ValueError(
            f"centre spacing {d} m must exceed the sum of the radii "
            f"({a1 + a2} m) — these conductors overlap"
        )

    if a1 == a2:
        z_bare = (ETA0 / math.pi) * math.acosh(d / (2.0 * a1))
    else:
        z_bare = (ETA0 / (2.0 * math.pi)) * math.acosh(
            (d * d - a1 * a1 - a2 * a2) / (2.0 * a1 * a2)
        )

    eps_eff = 1.0
    if fill is not None:
        if eps_r is None:
            raise ValueError("fill needs eps_r (the insulation's permittivity)")
        if not 0.0 <= fill <= 1.0:
            raise ValueError(f"fill must be a fraction in [0, 1]; got {fill}")
        eps_eff = 1.0 + fill * (float(eps_r) - 1.0)
    elif insulation_radius is not None:
        if eps_r is None:
            raise ValueError("insulation_radius needs eps_r")
        b = float(insulation_radius)
        b1 = b2 = b
        if b1 <= a1 or b2 <= a2:
            raise ValueError(
                f"insulation radius {b} m must exceed the conductor radius"
            )
        if b1 + b2 >= d:
            raise ValueError(
                f"the jackets touch at this spacing ({b1 + b2} m of insulation "
                f"across a {d} m gap): there is no air path between the "
                "conductors, so the coaxial-shell model does not apply. Give "
                "`fill` (with eps_r) for a solid-web line, or pass the "
                "nameplate zdiff/vf directly."
            )
        er = float(eps_r)
        bare_terms = math.log(d / a1) + math.log(d / a2)
        clad_terms = (
            math.log(b1 / a1) / er
            + math.log(d / b1)
            + math.log(b2 / a2) / er
            + math.log(d / b2)
        )
        eps_eff = bare_terms / clad_terms

    return z_bare / math.sqrt(eps_eff), 1.0 / math.sqrt(eps_eff)


def balanced_line_from_geometry(
    a1,
    a2,
    b1,
    b2,
    *,
    spacing,
    length,
    conductor,
    conductor2=None,
    eps_r=None,
    fill=None,
    k1=0.0,
    k2=0.0,
    zcomm=None,
):
    """A `BalancedLine` whose ``zdiff``/``vf`` come from the line's physical
    dimensions instead of a spool label (issue #596).

    ``conductor`` (and ``conductor2`` for an unequal pair) is a radius in
    metres, a `WireSpec`, or a `WIRES` catalog key — so a jacketed catalog
    wire brings its own insulation along::

        balanced_line_from_geometry(
            "t1", "t2", "a1", "a2",
            spacing=0.0254, length=20.0, conductor="18-awg-pvc",
        )

    ``spacing`` is centre-to-centre in metres. See :func:`two_wire_params`
    for the electrical model and, importantly, for what the insulation
    estimators can and cannot claim. ``k1``/``k2``/``zcomm`` pass straight
    through — geometry says nothing about matched loss or the common-mode
    path, which stay explicit.

    A plain function rather than ``BalancedLine.from_geometry`` (momwire#456
    ws2): the class lives in momwire now and has no catalog to resolve
    ``conductor`` against, so the constructor stays where `WIRES` is.
    """
    r1, ins1, er1 = _conductor_geometry(conductor)
    r2, ins2, er2 = (
        (None, None, None) if conductor2 is None else _conductor_geometry(conductor2)
    )
    if ins1 is not None and ins2 is not None and ins1 != ins2:
        raise ValueError(
            "the two conductors declare different insulation radii "
            f"({ins1} vs {ins2} m); the shell model assumes one jacket "
            "thickness — pass `fill` (with eps_r) instead"
        )
    insulation_radius = ins1 if ins1 is not None else ins2
    eps_r = eps_r if eps_r is not None else (er1 if er1 is not None else er2)
    zdiff, vf = two_wire_params(
        spacing,
        r1,
        r2,
        insulation_radius=insulation_radius,
        eps_r=eps_r,
        fill=fill,
    )
    return BalancedLine(
        a1=a1, a2=a2, b1=b1, b2=b2, zdiff=zdiff, length=length,
        vf=vf, k1=k1, k2=k2, zcomm=zcomm,
    )  # fmt: skip


class Wire(NamedTuple):
    """One ``build_wires()`` entry, named (issue #388). A drop-in superset
    of the plain-tuple contract: a ``Wire`` IS a tuple, so indexing,
    unpacking, and the ``t[4]``-style name access keep working, and designs
    may freely mix plain 4/5-tuples and ``Wire`` entries in one list.

    With every field after the endpoints defaulted, keyword construction
    is the recommended brief spelling — ``Wire(a, b)`` is a structural
    wire at the design density, ``Wire(t, s, ex=1 + 0j)`` the feed,
    ``Wire(ti, to, name="trap_b0")`` a named attachment wire — with no
    positional ``None`` placeholders. (Plain tuples stay 4-6 fields;
    short plain tuples are rejected because a bare third element would
    be ambiguous between a count and an excitation.)

    ``n_seg=None`` means "mesh me at the design density" — resolved by
    ``AntennaBuilder.auto_mesh`` as part of the stack (nominal_nsegs
    segments per design_freq quarter-wave); an integer is honored
    verbatim. ``n_seg`` may also be a :class:`GradedSegments` (a wire
    meshed geometrically toward one end) — always built via
    :func:`graded_wire`, never by hand; generic consumers doing
    ``int(w[2])`` arithmetic must treat that case (isinstance-check it)
    or refuse it by name.

    ``spec=None`` means "the design default": engines fall back to
    ``build_wire_material()``. Precedence, defined once: an explicit
    per-wire ``spec`` wins; the web ``wire_radius`` override only moves
    the default. Transforms, array placement, and scale knobs never scale
    a ``spec`` — it describes the physical wire stock the antenna is
    built from, not the geometry.
    """

    p0: tuple
    p1: tuple
    n_seg: int | None = None
    ex: complex | None = None
    name: str | None = None
    spec: WireSpec | None = None


class GradedSegments(NamedTuple):
    """``n_seg`` spelling for a wire meshed geometrically toward one end
    (momwire#674's node-grading recipe, promoted to a first-class
    spelling by the buried-radial default-mesh fix).

    The wire stays ONE ``build_wires()`` entry and ONE polyline edge
    chain: `flat_wires_to_polylines` expands it into interior vertices
    with per-edge counts INSIDE its polyline, so grading can never
    change the junction topology — the defect hand-split wires have on
    coincident bundles, where every shared split point mints a spurious
    KCL row (measured on the buried screen: 8-member junctions at every
    graded vertex).

    ``fracs``: interior vertex positions as fractions of the wire length
    measured from ``p0``, strictly increasing in (0, 1). ``counts``:
    per-sub-edge segment counts, ``p0 → p1`` order, one longer than
    ``fracs``. Build these with :func:`graded_wire` or
    :func:`doubling_graded_wire` rather than by hand.

    A graded wire is structural only — the geometry walk rejects one
    carrying an excitation or a port name (a delta gap inside a graded
    chain would re-mesh the feed model; see the buried-radial builder's
    feed-gap note).

    SCOPE-FROZEN (maintainer decision, 2026-08-28, PR #1024): this
    spelling stays exactly this size. It has TWO consumers: the
    buried-radial vertical's default mesh, and the elevated buried
    counterpoise's radiator (AK#1455, through :func:`doubling_graded_wire`,
    measured first in AK#1454). The second one arrived with its issue and
    its measurement, and needed only a new schedule, not a bigger
    spelling. Extensions each have a recorded unfreeze trigger — card-engine
    expansion via :meth:`subdivide` (a graded design needing NEC
    export), bend-grading (someone chasing the measured hub-bend
    0.1–0.2 Ω class), momwire-side knot multiplicity (a second
    slope-freedom consumer; momwire#449's closure records it) — and
    every unfreeze starts with a named consumer, an issue, and a
    measurement, in that order. Do not grow this spelling ahead of
    that.
    """

    fracs: tuple
    counts: tuple

    def subdivide(self, p0, p1):
        """Expand to explicit ``(q0, q1, n)`` sub-wires — for card-based
        consumers (the .nec exporter) where per-wire uniform segment
        counts are the native spelling anyway."""
        import numpy as _np

        a = _np.asarray(p0, dtype=float)
        b = _np.asarray(p1, dtype=float)
        cuts = [a] + [a + f * (b - a) for f in self.fracs] + [b]
        return [
            (tuple(q0), tuple(q1), int(n))
            for (q0, q1), n in zip(itertools.pairwise(cuts), self.counts, strict=True)
        ]


def graded_wire(
    p0,
    p1,
    *,
    toward,
    h_node=0.0125,
    growth=4.0,
    per_panel=2,
    rest_h=None,
    name=None,
    spec=None,
) -> Wire:
    """A structural wire graded toward one end (``toward`` = ``"p0"`` or
    ``"p1"``): panel boundaries at ``h_node * growth**k`` from the graded
    end (the #674 recipe — its defaults reproduce the measured-converged
    6.25 mm node mesh: boundaries 12.5 mm, 50 mm, … capped at the wire
    length), ``per_panel`` segments per panel. ``rest_h`` (metres), when
    given, meshes the final far panel at that segment length instead —
    pass the design's own segment length so a long wire's far end stays
    at catalog density.
    """
    import math as _math

    length = _math.dist(tuple(p0), tuple(p1))
    if toward not in ("p0", "p1"):
        raise ValueError(f"toward must be 'p0' or 'p1', got {toward!r}")
    if not 0 < h_node < length:
        raise ValueError(f"h_node {h_node} outside (0, wire length {length:.4g})")
    bounds = []
    b = h_node
    while b < length * (1 - 1e-9):
        bounds.append(b)
        b *= growth
    counts = [per_panel] * (len(bounds) + 1)
    if rest_h is not None:
        rest_len = length - (bounds[-1] if bounds else 0.0)
        counts[-1] = max(per_panel, round(rest_len / rest_h))
    if toward == "p1":
        fracs = tuple(1.0 - b / length for b in reversed(bounds))
        counts = list(reversed(counts))
    else:
        fracs = tuple(b / length for b in bounds)
    return Wire(
        tuple(p0),
        tuple(p1),
        n_seg=GradedSegments(fracs=fracs, counts=tuple(int(c) for c in counts)),
        name=name,
        spec=spec,
    )


def doubling_graded_wire(p0, p1, *, h0, max_h, name=None, spec=None) -> Wire:
    """A structural wire graded from ``p0``, with neighbouring segments within
    2x of each other and none longer than ``max_h`` (AK#1455).

    Panel boundaries double from ``2 * h0`` (``2 h0, 4 h0, 8 h0, ...``) up to
    the wire's length. Each panel's segment is ``min(max_h, max(h0, start /
    2))``, where ``start`` is the panel's distance from ``p0``. So the first
    segments are ``h0``, neighbours differ by at most 2x, and the far panels
    sit at ``max_h``. A last panel shorter than its own segment is merged into
    the one before it, so a short tail cannot put a larger step beside it.

    This is the schedule AK#1454 measured on `elevated_buried_counterpoise`'s
    radiator, where both engines came out far-mesh converged. It is not
    `graded_wire`'s recipe: growth 4 with two segments per panel leaves
    metre-scale segments in the middle of a long wire.
    """
    length = math.dist(tuple(p0), tuple(p1))
    if not 0 < h0 < length:
        raise ValueError(f"h0 {h0} outside (0, wire length {length:.4g})")
    if max_h < h0:
        raise ValueError(f"max_h {max_h} is below h0 {h0}")

    def seg(start):
        return min(max_h, max(h0, start / 2.0))

    bounds = []
    b = 2.0 * h0
    while b < length * (1 - 1e-9):
        bounds.append(b)
        b *= 2.0
    while bounds and length - bounds[-1] < seg(bounds[-1]):
        bounds.pop()
    edges = [0.0, *bounds, length]
    counts = tuple(
        max(2, math.ceil((hi - lo) / seg(lo) - 1e-9))
        for lo, hi in itertools.pairwise(edges)
    )
    return Wire(
        tuple(p0),
        tuple(p1),
        n_seg=GradedSegments(fracs=tuple(x / length for x in bounds), counts=counts),
        name=name,
        spec=spec,
    )


def as_wire(t) -> Wire:
    """Normalize one ``build_wires()`` entry — plain 4/5/6-tuple or
    ``Wire`` — to a ``Wire``. This is the single choke point for
    tuple-shape discrimination: consumers should call this instead of
    inspecting ``len(t)``, because a ``Wire``'s defaults make its ``len()``
    always 6, which an arity check misreads."""
    if isinstance(t, Wire):
        return t
    if not 4 <= len(t) <= 6:
        raise ValueError(
            "build_wires() entry must have 4-6 fields "
            f"(p0, p1, n_seg, ex[, name[, spec]]), got {len(t)}"
        )
    return Wire(*t)


# The shortest segment any engine is handed, in metres. Below it a segment is
# not a model of a conductor but a floating-point accident, and the engines do
# not refuse one: measured 2026-11-15 on a 2-segment wire 2.3e-162 m long over
# Sommerfeld ground, OpenNEC ABORTS the process (its segment length comes out
# NaN and trips an assert in its ground integration), PyNEC hangs, and over free
# space both return NaN Z with no word. A wire from z = 1 to the next double
# above 1 does the same with nseg = 2 or 3, its middle knot rounding onto an
# end. The floor is far from anything real: the shortest segment in the catalog
# and the test decks of both repos (720 designs and decks, scanned for this)
# is 3.3 mm, the ELT whip's loading stub; 1 nm is six orders below that and
# three below momwire's own node quantum (1e-6 m, `flat_wires_to_polylines`),
# and nine above the 1e-15 m at which momwire's solvers call an edge zero.
SEGMENT_LENGTH_FLOOR_M = 1e-9


def _is_finite_point(p) -> bool:
    return all(math.isfinite(float(c)) for c in p)


def degenerate_wire_refusal(label, p0, p1, n_seg, radii=()):
    """Why one wire cannot be handed to an engine, or None.

    ``label`` names the wire in the sentence. ``n_seg`` is its segment count,
    a `GradedSegments` (each panel judged on its own count), or None for a
    count still to be resolved (only the coordinates and radii are judged).
    ``radii`` are the radii it carries, each of which must be finite.

    A segment is judged twice, the way the NEC engines build it: its nominal
    length ``|p1 - p0| / n`` with the length taken as the square root of the
    summed squares (so it underflows and overflows where theirs does), and the
    distance between consecutive knots placed at ``p0 + (p1 - p0) * (k / n)``,
    the expression the importer and the NEC geometry use. The second catches a
    wire whose nominal segments are long enough but whose knots floating point
    cannot place apart (a knot rounding onto its neighbour is a zero-length
    segment however long the wire)."""
    for end, p in (("p0", p0), ("p1", p1)):
        if not _is_finite_point(p):
            coords = ", ".join(f"{float(c):g}" for c in p)
            return (
                f"{label}: its end {end} is ({coords}); every coordinate must be "
                "a finite number"
            )
    for r in radii:
        if r is not None and not math.isfinite(float(r)):
            return f"{label}: its radius is {float(r):g}; a radius must be finite"
    if n_seg is None:
        return None
    if isinstance(n_seg, GradedSegments):
        panels = n_seg.subdivide(p0, p1)
    else:
        panels = [(tuple(p0), tuple(p1), max(1, int(n_seg)))]
    floor = SEGMENT_LENGTH_FLOOR_M
    for q0, q1, n in panels:
        a = [float(c) for c in q0]
        d = [float(y) - x for x, y in zip(a, q1, strict=True)]
        nominal = math.sqrt(sum(c * c for c in d)) / n
        segs = f"{n} segment{'s' if n != 1 else ''}"
        if not math.isfinite(nominal):
            return (
                f"{label}: its length over {segs} is not a finite number "
                f"({nominal:g} m a segment); no engine can mesh it"
            )
        if nominal < floor:
            return (
                f"{label}: its {segs} would each be {nominal:.3g} m long, under "
                f"the {floor:g} m a segment needs; no engine can mesh a segment "
                "that short"
            )
        # The knots can collide only where a segment is a few ulps of the
        # coordinates; everywhere else the nominal length is the answer.
        scale = max(abs(c) for c in (*a, *(float(c) for c in q1)))
        if nominal > 1e-9 * scale:
            continue
        import numpy as np

        ks = np.arange(n + 1, dtype=float) / n
        knots = np.asarray(a)[None, :] + np.asarray(d)[None, :] * ks[:, None]
        steps = np.sqrt(np.sum(np.diff(knots, axis=0) ** 2, axis=1))
        k = int(np.argmin(steps))
        if not steps[k] >= floor:
            return (
                f"{label}: segment {k + 1} of {n} comes out {steps[k]:.3g} m long "
                "where its ends are placed, under the "
                f"{floor:g} m a segment needs; at these coordinates floating "
                "point cannot place its ends apart"
            )
    return None


def refuse_degenerate_segments(tups, labels=None) -> None:
    """Refuse, by name, the first ``build_wires()`` entry whose geometry no
    engine can mesh (`degenerate_wire_refusal`): a coordinate or radius that
    is not finite, or a segment under `SEGMENT_LENGTH_FLOOR_M`. ``labels``,
    when given, names each entry; otherwise it is ``wire <i>``, with the
    wire's own name if it has one."""
    for i, t in enumerate(tups):
        w = as_wire(t)
        label = f"wire {i + 1}" + (f" {w.name!r}" if w.name else "")
        radii = ()
        if w.spec is not None:
            radii = (w.spec.radius, w.spec.insulation_radius)
        message = degenerate_wire_refusal(label, w.p0, w.p1, w.n_seg, radii)
        if message is not None:
            if labels is not None:
                # Named only now: a label can cost a lookup (an opened deck's
                # cut wires, `SimulationEngine._wire_labels`).
                message = degenerate_wire_refusal(labels[i], w.p0, w.p1, w.n_seg, radii)
            raise ValueError(message)


# Two wire ends this close are one junction node: `geometry.flat_wires_to_
# polylines`' default grid, the coarsest "same point" any engine path here
# applies before it joins wire ends.
JUNCTION_NODE_M = 1e-6

# How far the ends of a wire in a straight run may stand off the run's line:
# this fraction of its radius, and this fraction of its length (so no piece
# turns more than about a degree). Coordinates rounded in a deck put them there
# (3.4 um on a 10 mm wire for 5-decimal metres), so `JUNCTION_NODE_M` alone is
# too strict. The first must stay well under 1: that is what keeps a contact the
# run hides inside the overlap of the two straight conductors at their joint
# (`_StraightRuns`). The second keeps a curve of short fat pieces from being one.
RUN_STRAIGHT_RADII = 0.1
RUN_STRAIGHT_LENGTHS = 0.01

#: How a NEC deck marks wires that may pass through others without joining
#: them (`WireSpec.passes_through`): this comment card followed by GW tags,
#: ``CM antennaknobs: passes_through 3 4``. Repeated cards add to the list;
#: the importer reads it (`nec_import.passes_through_wires`) and every deck
#: writer AK offers for download writes it back (`passes_through_cards`).
PASSES_THROUGH_CARD = "CM antennaknobs: passes_through"

#: The refusal's clause naming how to declare a crossing intended.
PASSES_THROUGH_WAY_OUT = (
    "mark one of them as passing through: `passes_through=True` on its "
    f"`WireSpec` in a design, or `{PASSES_THROUGH_CARD} <tag>` in a NEC deck"
)

#: The refusal's note on the reference engines, for a wire that crosses
#: another away from its ends. Only what each does with the deck. NEC-5's
#: exception was measured black-box (AK#2438 follow-up, 12-20): a crossing on
#: the middle of a segment of both wires solves as joined there, and razor2p,
#: its twin, agrees to 0.05 ohm; one off either middle solves as unconnected.
REFERENCE_ENGINES_NOTE = (
    "For comparison: licensed NEC-5 solves such a crossing as two unconnected "
    "wires unless it falls on the middle of a segment of both, where NEC-5 "
    "(and momwire's razor2p) solves them as connected; licensed NEC-4.2 "
    "refuses it."
)


def passes_through(t) -> bool:
    """Whether a ``build_wires()`` entry carries `WireSpec.passes_through`."""
    spec = as_wire(t).spec
    return bool(getattr(spec, "passes_through", False))


def passes_through_cards(tups, tags_of=None) -> list[str]:
    """The `PASSES_THROUGH_CARD` cards naming the flagged wires of ``tups`` by
    the GW tags a deck writes for them, so the deck reopens as it was solved.

    ``tags_of[i]`` is the tags wire ``i`` is written as, when a writer cuts a
    wire into several cards (`NEC5Engine`'s graded wires); without it wire
    ``i`` is tag ``i + 1``, the NEC-2 writers' numbering. Twelve tags a card
    keeps each card short, and repeated cards add up."""
    through = [
        tag
        for i, t in enumerate(tups)
        if passes_through(t)
        for tag in (tags_of[i] if tags_of is not None else (i + 1,))
    ]
    return [
        f"{PASSES_THROUGH_CARD} {' '.join(map(str, through[k : k + 12]))}"
        for k in range(0, len(through), 12)
    ]


def _fmt_point(p) -> str:
    return "(" + ", ".join(f"{float(c) + 0.0:.6g}" for c in p) + ") m"


def _fmt_length(m: float) -> str:
    return f"{m * 1e3:.3g} mm" if m < 1.0 else f"{m:.6g} m"


class WireContact(NamedTuple):
    """Two wires that touch where no engine joins them
    (`crossing_wire_contacts`): ``where`` names the contact in a few words,
    ``sentence`` is the whole refusal."""

    i: int
    j: int
    where: str
    sentence: str


def crossing_wire_contacts(tups, labels, default_radius):
    """Every pair of ``build_wires()`` entries that touch where no engine
    joins them, in wire order, as `WireContact`.

    Every engine here joins wires at wire ENDS that meet (`JUNCTION_NODE_M`)
    and nowhere else, so two wires whose conductors touch anywhere else solve
    as two wires passing through each other: an X drawn as two whole wires
    solves as the unjoined crossover, not the joint the drawing shows. NEC-5
    and momwire solve such a model without a word; EZNEC, NEC-4.2 and PyNEC
    refuse it.

    The rule, per pair of wires (straight lines ``p0``-``p1``):

    * the closest approach of the two wire AXES is under the sum of the two
      conductor radii, i.e. the two conductors touch or pass through each
      other. That is nec2++'s own test (`nec_wire::intersect`), so the
      SimNEC export, whose deck PyNEC reads, and every solve agree (nec2++
      also refuses a segment whose middle lies inside the other conductor, at
      a joint too, so PyNEC can refuse a very short first piece); and
    * the wires do not share an end. Two straight wires that share an end
      come closest there (a non-parallel pair meets once), so a shared end
      is the junction and is legal; any other contact counts: a crossing
      between both wires' ends, one wire's end touching the other between
      its ends (a T whose bar was not split), or two ends that touch without
      meeting. Pieces joined end to end in a straight line are one wire for
      this (AK#2494): a taper's second piece may overlap the wire its first
      piece is joined to, as the whole wire would.

    PARALLEL pairs are left alone, as nec2++ leaves them. Collinear pieces of
    one wire (a split, a graded run) meet end to end; an exact duplicate is
    momwire's to serve or refuse (`DuplicateWire`, momwire#1042); and the
    partial overlaps real decks carry (a radial screen's coincident rises,
    momwire#524) are served by every engine today.

    Every pair is yielded, flagged or not; `passes_through` on either wire
    is what lets one stand (`split_crossings`).

    ``labels`` names each entry (indexed only for a pair found). A wire's
    radius is its spec's, else ``default_radius``."""
    for c in touching_pairs(tups, default_radius):
        where, sentence = _contact_words(
            labels[c.i],
            labels[c.j],
            (c.s * c.length_i, (1.0 - c.s) * c.length_i),
            (c.t * c.length_j, (1.0 - c.t) * c.length_j),
            c.point_i,
            c.point_j,
            c.reach,
        )
        yield WireContact(c.i, c.j, where, sentence)


class TouchingPair(NamedTuple):
    """The geometry of one `touching_pairs` contact: wire ``i`` and wire
    ``j`` (``i < j``) come closest at fraction ``s`` along ``i`` (from its
    ``p0``) and ``t`` along ``j``, at ``point_i`` and ``point_j``, closer than
    ``reach``, the sum of their radii."""

    i: int
    j: int
    s: float
    t: float
    point_i: tuple
    point_j: tuple
    length_i: float
    length_j: float
    reach: float


class _StraightRuns:
    """Which wires are joined at one node through straight runs (AK#2494).

    A wire's run from a node X is the chain of wires, each sharing an end with
    the next (`JUNCTION_NODE_M`), that leads from X to the wire's far end
    along the straight line between the two: every end on that line
    (`RUN_STRAIGHT_RADII`, `RUN_STRAIGHT_LENGTHS`), and each wire further out
    than the last. Two wires with runs from one X are two whole straight wires
    that share the end X, so the contact is the junction's own.

    What that leaves refused: a gap in the chain, a bend (once a joint leaves
    the line, a polyline is not one wire), a wire that doubles back over X,
    and a run with no node where the other wire has one.
    """

    def __init__(self, p0, p1, radius):
        import numpy as np

        self.ends = np.concatenate([p0, p1])  # wire k's are k and k + n
        self.points = [tuple(p) for p in self.ends.tolist()]
        self.n = len(p0)
        length = np.sqrt(np.sum((p1 - p0) ** 2, axis=1))
        slack = np.minimum(RUN_STRAIGHT_RADII * radius, RUN_STRAIGHT_LENGTHS * length)
        self.slack = np.maximum(JUNCTION_NODE_M, slack).tolist()
        self._last: tuple = (None, None)  # wire i and its `_starts`
        self._cells: dict[tuple, list[int]] = {}
        for e, p in enumerate(self.points):
            self._cells.setdefault(self._cell(p), []).append(e)

    @staticmethod
    def _cell(p):
        return tuple(math.floor(c / JUNCTION_NODE_M) for c in p)

    def _ends_at(self, p):
        x, y, z = self._cell(p)
        for dx, dy, dz in itertools.product((-1, 0, 1), repeat=3):
            for e in self._cells.get((x + dx, y + dy, z + dz), ()):
                if math.dist(self.points[e], p) <= JUNCTION_NODE_M:
                    yield e

    def _far_near(self, x, k):
        """Wire ``k``'s ends, the one further from ``x`` first."""
        a, b = self.points[k], self.points[k + self.n]
        return (a, b) if math.dist(x, a) > math.dist(x, b) else (b, a)

    def _starts(self, k, among=None):
        """The wire ends (of ``among``, else of all) from which a straight
        line could run out along wire ``k``; whether wires fill that line is
        `_reaches`'s to say."""
        import numpy as np

        x = self.ends if among is None else self.ends[among]
        to_a, to_b = self.ends[k] - x, self.ends[k + self.n] - x
        aa = np.einsum("ij,ij->i", to_a, to_a)
        bb = np.einsum("ij,ij->i", to_b, to_b)
        ab = np.einsum("ij,ij->i", to_a, to_b)
        # The nearer end's distance along, and off, the line to the further.
        far2, near2 = np.maximum(aa, bb), np.minimum(aa, bb)
        length = np.sqrt(far2)
        off2 = near2 - (ab / length) ** 2
        # Their difference carries the rounding of the squares.
        ok = (ab >= -JUNCTION_NODE_M * length) & (
            off2 <= self.slack[k] ** 2 + 1e-14 * far2
        )
        return np.flatnonzero(ok) if among is None else among[ok]

    def _reaches(self, x, k):
        """Whether wire ``k``'s run from the point ``x`` is filled by wires."""
        far, near = self._far_near(x, k)
        length = math.dist(x, far)
        u = [(f - c) / length for f, c in zip(far, x, strict=True)]

        def on_line(p, slack):
            d = [c - o for c, o in zip(p, x, strict=True)]
            along = sum(c * v for c, v in zip(d, u, strict=True))
            off = math.hypot(*(c - along * v for c, v in zip(d, u, strict=True)))
            return along, off <= slack

        along, on = on_line(near, self.slack[k])
        if not on or along < -JUNCTION_NODE_M:
            return False
        seen, todo = {k}, [near]
        while todo:
            q = todo.pop()
            if math.dist(q, x) <= JUNCTION_NODE_M:
                return True
            for e in self._ends_at(q):
                w = e % self.n
                if w in seen:
                    continue
                other = self.points[(e + self.n) % (2 * self.n)]
                here, here_on = on_line(self.points[e], self.slack[w])
                there, there_on = on_line(other, self.slack[w])
                if here_on and there_on and -JUNCTION_NODE_M <= there < here:
                    seen.add(w)
                    todo.append(other)
        return False

    def share_a_joint(self, i, j):
        """Whether wires ``i`` and ``j`` both have a run from one node."""

        def both(x):
            return self._reaches(x, i) and self._reaches(x, j)

        # Usually the node is an end of one of them: no scan of every end.
        if any(both(self.points[e]) for e in (i, i + self.n, j, j + self.n)):
            return True
        if self._last[0] != i:
            self._last = (i, self._starts(i))
        return any(
            both(self.points[e]) for e in self._starts(j, self._last[1]).tolist()
        )


def touching_pairs(tups, default_radius):
    """The pairs `crossing_wire_contacts` judges, as bare geometry
    (`TouchingPair`), in wire order: every non-parallel pair whose conductors
    touch and that does not share an end, its own or that of the straight run
    it continues (`_StraightRuns`). This is the one statement of the
    touching rule; `crossing_wire_contacts` words it, and `wire_grid` (AK#2451)
    cuts wires where it says. A wire's radius is its spec's, else
    ``default_radius``."""
    import numpy as np

    n = len(tups)
    if n < 2:
        return
    wires = [as_wire(t) for t in tups]
    p0 = np.array([[float(c) for c in w.p0] for w in wires])
    p1 = np.array([[float(c) for c in w.p1] for w in wires])
    radius = np.array(
        [
            float(w.spec.radius) if w.spec is not None else float(default_radius)
            for w in wires
        ]
    )
    u = p1 - p0
    uu = np.einsum("ij,ij->i", u, u)
    length = np.sqrt(uu)
    lo = np.minimum(p0, p1) - radius[:, None]
    hi = np.maximum(p0, p1) + radius[:, None]
    runs = None  # built for the first touching pair that shares no end
    for i in range(n - 1):
        j = np.arange(i + 1, n)
        # Axis-aligned boxes grown by each radius first: most pairs are far.
        near = np.all((lo[j] <= hi[i]) & (hi[j] >= lo[i]), axis=1)
        j = j[near]
        if j.size == 0:
            continue
        a = uu[i]
        b = u[j] @ u[i]
        c = uu[j]
        w0 = p0[i] - p0[j]
        d = w0 @ u[i]
        e = np.einsum("ij,ij->i", u[j], w0)
        den = a * c - b * b
        keep = den > 1e-12 * a * c  # parallel pairs are not judged
        if not keep.any():
            continue
        j, b, c, d, e, den = j[keep], b[keep], c[keep], d[keep], e[keep], den[keep]
        # Closest points of two segments, clamped to both (Eberly's rule).
        s = np.clip((b * e - c * d) / den, 0.0, 1.0)
        t = (b * s + e) / c
        s = np.where(t < 0.0, np.clip(-d / a, 0.0, 1.0), s)
        s = np.where(t > 1.0, np.clip((b - d) / a, 0.0, 1.0), s)
        t = np.clip(t, 0.0, 1.0)
        pi = p0[i] + s[:, None] * u[i]
        pj = p0[j] + t[:, None] * u[j]
        gap = np.sqrt(np.sum((pi - pj) ** 2, axis=1))
        touch = gap < radius[i] + radius[j]
        for k in np.flatnonzero(touch):
            jj = int(j[k])
            if any(
                np.sqrt(np.sum((x - y) ** 2)) <= JUNCTION_NODE_M
                for x in (p0[i], p1[i])
                for y in (p0[jj], p1[jj])
            ):
                continue  # a shared end: the junction itself
            if runs is None:
                runs = _StraightRuns(p0, p1, radius)
            if runs.share_a_joint(i, jj):
                continue  # the same, each wire written as several pieces
            yield TouchingPair(
                i,
                jj,
                float(s[k]),
                float(t[k]),
                tuple(float(x) for x in pi[k]),
                tuple(float(x) for x in pj[k]),
                float(length[i]),
                float(length[jj]),
                float(radius[i] + radius[jj]),
            )


def _contact_words(label_i, label_j, along_i, along_j, pi, pj, reach):
    """``(where, sentence)`` for one touching pair. ``along_*`` is the
    closest point's distance from each end of its wire, which says whether it
    is an end."""
    import numpy as np

    def end_of(along):
        if along[0] <= JUNCTION_NODE_M:
            return "p0"
        if along[1] <= JUNCTION_NODE_M:
            return "p1"
        return None

    end_i, end_j = end_of(along_i), end_of(along_j)
    tail = (
        f"; if not, move one off the other so their axes are at least "
        f"{_fmt_length(reach)} apart (the sum of their radii), or, to solve them "
        f"as idealized wires passing through each other, {PASSES_THROUGH_WAY_OUT}"
    )
    if end_i is None and end_j is None:
        where = f"{label_i} and {label_j} cross at {_fmt_point(pi)}"
        return where, (
            f"{where}, between the ends of both, and no engine joins wires there: "
            "they would solve as two wires passing through each other. If they "
            "are meant to be joined, put a junction at the crossing (split both "
            f"wires there so four ends meet){tail}. {REFERENCE_ENGINES_NOTE}"
        )
    if end_i is None or end_j is None:
        stem, stem_end, bar, at = (
            (label_j, end_j, label_i, pi)
            if end_i is None
            else (label_i, end_i, label_j, pj)
        )
        where = f"{stem}'s end {stem_end} touches {bar} at {_fmt_point(at)}"
        return where, (
            f"{where}, between {bar}'s ends, and no engine joins wires there: they "
            "would solve as two wires that touch without meeting. If they are "
            f"meant to be joined, put a junction there (split {bar} at that point "
            f"so the ends meet){tail}. {REFERENCE_ENGINES_NOTE}"
        )
    gap = float(np.sqrt(np.sum((np.asarray(pi) - np.asarray(pj)) ** 2)))
    where = f"{label_i}'s end {end_i} and {label_j}'s end {end_j} are {_fmt_length(gap)} apart"
    return where, (
        f"{where}: their conductors touch, but the ends are not the same point, "
        "and no engine joins wires there. If they are meant to be joined, make "
        f"the two ends the same point{tail}"
    )


def split_crossings(tups, labels, default_radius):
    """``(allowed, refused)``: the `crossing_wire_contacts` pairs where one
    wire passes through (`passes_through`), and the first pair where neither
    does (None when there is none; the search stops there)."""
    flags = [passes_through(t) for t in tups]
    allowed = []
    for contact in crossing_wire_contacts(tups, labels, default_radius):
        if flags[contact.i] or flags[contact.j]:
            allowed.append(contact)
        else:
            return allowed, contact
    return allowed, None


def crossing_wires_refusal(tups, labels, default_radius) -> str | None:
    """The first refused pair's sentence (`split_crossings`), or None."""
    _allowed, refused = split_crossings(tups, labels, default_radius)
    return None if refused is None else refused.sentence


def unjoined_crossings_note(contacts) -> dict | None:
    """The advisory every result of a design with passing-through wires
    carries, naming each pair they pass through; None when there is none."""
    contacts = list(contacts)
    if not contacts:
        return None
    shown = [c.where for c in contacts[:6]]
    more = len(contacts) - len(shown)
    listed = "; ".join(shown) + (f"; and {more} more" if more > 0 else "")
    one = len(contacts) == 1
    return {
        "category": "UnjoinedCrossing",
        "text": (
            f"Solved as {'an idealized crossing' if one else 'idealized crossings'}"
            f" with no junction, as the wires declare (passes_through): "
            f"{listed}. {'The wires pass' if one else 'Each pair passes'} through "
            "each other unjoined, the zero-spacing limit of an insulated "
            "crossover, not a joint."
        ),
    }


def refuse_crossing_wires(tups, labels=None, default_radius=0.0005):
    """Raise `crossing_wires_refusal`'s sentence as a ValueError, if any.
    ``labels`` defaults to ``wire <i>``, with the wire's own name if it has
    one."""
    if labels is None:
        labels = [
            f"wire {i + 1}" + (f" {as_wire(t).name!r}" if as_wire(t).name else "")
            for i, t in enumerate(tups)
        ]
    message = crossing_wires_refusal(tups, labels, default_radius)
    if message is not None:
        raise ValueError(message)


def port_wire(port) -> str:
    """The geometry wire a gap port sits on: its ``wire`` when it names one
    (momwire#1059, AK#1469), else its own ``name``. Read through ``getattr``
    so a momwire without the field (0.54.0) still works."""
    return getattr(port, "wire", None) or port.name


def port_at(port):
    """A gap port's position along its wire, as an arclength fraction from the
    wire's authored ``p0``, or None for the middle (momwire#1059, AK#1469)."""
    return getattr(port, "at", None)


def gap_segment(n_seg, at):
    """The 1-based segment a NEC-2-style delta gap at `at` drives (AK#1469).

    None is the middle segment, ``(n_seg + 1) // 2``, exactly as before.
    Otherwise it is the segment whose centre is nearest the point. A point
    exactly on a knot is equidistant from two centres, and the smaller
    arclength wins, as momwire's own snap does (momwire#623)."""
    if at is None:
        return (n_seg + 1) // 2
    x = float(at) * n_seg
    k = round(x)
    seg = int(k) if abs(x - k) <= 1e-9 * max(n_seg, 1) else math.floor(x) + 1
    return min(max(seg, 1), n_seg)


def gap_knot(n_seg, at):
    """The knot a NEC-5 source at `at` drives (AK#1469).

    None is the centre knot, ``n_seg // 2``, exactly as before. A port AT the
    wire's own end drives that end's knot, 0 or ``n_seg`` (AK#1629): an
    endpoint is a knot, which is `on_site`'s rule too (AK#1605). Clamping it
    inward instead fed a base-fed vertical one segment up its wire. Otherwise
    it is the nearest interior knot. A point exactly at a segment centre is
    equidistant from two knots, and the smaller arclength wins."""
    if at is None:
        return n_seg // 2
    if float(at) in (0.0, 1.0):
        return 0 if float(at) == 0.0 else int(n_seg)
    x = float(at) * n_seg
    lo = math.floor(x)
    k = lo if x - lo <= 0.5 + 1e-9 else lo + 1
    return min(max(int(k), 1), max(n_seg - 1, 1))


def on_site(m, at, family, tol=1e-9):
    """Whether a port at `at` (None is the middle) sits exactly on a site of
    an `m`-segment wire: a segment centre (k - 1/2)/m for the "centre" family,
    an interior knot k/m for the "knot" family (AK#1469).

    An ENDPOINT is a site for both families (AK#1605). The "knot" family
    already said so — 0 and m are knots — and the "centre" family has to
    agree, for a reason that is not about sites at all: the answer here
    decides whether the wire gets SPLIT so the port lands on one
    (`SimulationEngine._split_wire`), and an endpoint cannot be split to. The
    span around it collapses to zero width, which reaches the geometry layer
    as a degenerate edge and raises.

    Nor does it need one. A ground-contact feed is `feed_arclength` 0 or 1,
    which momwire places EXACTLY — `feed_placements()` reports placed ==
    requested — and a NEC-2 engine, which cannot address an arclength, puts it
    on the first or last segment, the same cell EZNEC's own NEC-4.2 writer
    names for the same antenna. Neither is improved by cutting the wire."""
    frac = 0.5 if at is None else float(at)
    if frac in (0.0, 1.0):
        return True
    x = frac * m
    if family == "centre":
        x -= 0.5
    return abs(x - round(x)) <= tol * max(m, 1)


def validate_named_wires_referenced(named_wires, network):
    """Reject named ``build_wires()`` wires that no `PortOnWire` references
    (issue #578).

    The geometry layer registers EVERY named wire as a port edge; a port row
    the network never references is left electrically open, and an open
    series gap CUTS the current path at that wire. The failure is silent and
    masquerades as plausible physics (the solve succeeds with the structure
    partitioned), so it is an init-time error. A wire named purely for
    documentation is almost certainly this bug; a deliberately-open gap
    should be an explicit `Load`/branch on a referenced port.

    Engines call this once the flattened network and the final wire list are
    both known (composite expansion has already namespaced port names).
    """
    # The port types are imported at module scope (from antennaknobs.mw.networks —
    # see the header). Until momwire#456 ws2 phase B they had to be imported
    # here at CALL time, because they lived in `antennaknobs.network`, which
    # imports this module for its compatibility re-exports; the circuit half
    # moving down dissolved that cycle.
    gap_ports = [p for p in network.ports.values() if isinstance(p, PortOnWire)]
    # Keyed by the WIRE a gap sits on, which is the port's own name unless it
    # names another (AK#1469).
    gap_names = {port_wire(p) for p in gap_ports}
    # End and vertex ports both name geometry without cutting a gap, so
    # they share one rule against gap ports (a wire may carry BOTH an end
    # and a vertex port — on different or even the same endpoint, where
    # momwire's own shunt+series conflict rule then applies).
    end_names = {
        p.wire
        for p in network.ports.values()
        if isinstance(p, (PortAtEnd, PortAtVertex))
    }
    both = sorted(gap_names & end_names)
    if both:
        raise ValueError(
            f"wire name(s) {both} are referenced by both a PortOnWire and a "
            "PortAtEnd/PortAtVertex — a gap port cuts a delta gap in the "
            "wire while an end or vertex port must leave it gapless "
            "(issues #579, #898); use separate wires."
        )
    orphaned = sorted(set(named_wires) - {None} - gap_names - end_names)
    if orphaned:
        raise ValueError(
            f"named wire(s) {orphaned} are not referenced by any PortOnWire, "
            "PortAtEnd or PortAtVertex in build_network(); a named wire "
            "becomes a port edge, and an unreferenced port is an OPEN gap "
            "that cuts the wire there (issue #578). Reference each name in "
            "Network.ports, or drop the name."
        )
    # Several gap ports may share one wire (a NEC deck's feed and its loads,
    # AK#1469), with two exceptions.
    by_wire: dict = {}
    for p in gap_ports:
        by_wire.setdefault(port_wire(p), []).append(p)
    for wire, ports in sorted(by_wire.items()):
        if len(ports) < 2:
            continue
        spread = [p.name for p in ports if p.distributed]
        if spread:
            raise ValueError(
                f"wire {wire!r} carries the distributed port {spread[0]!r} and "
                f"{len(ports) - 1} other port(s): a distributed gap spans its "
                "whole wire, so it cannot share it (AK#1469)."
            )
        refuse_coincident_ports(wire, [(p.name, port_at(p)) for p in ports])


def refuse_coincident_ports(wire, ports):
    """Refuse two gap ports at one point of `wire`, given as ``[(port name,
    at)]`` with None for the middle (AK#1469). Engines that split a wire at its
    ports (AK#1511) call it before cutting, since a zero-length piece is the
    same singular network in another form."""
    seen: dict = {}
    for name, at in ports:
        where = 0.5 if at is None else float(at)
        if where in seen:
            raise ValueError(
                f"ports {seen[where]!r} and {name!r} sit at the same point "
                f"of wire {wire!r} (at = {where:g}). Two gaps at one point "
                "give identical admittance columns, so the network is "
                "singular: use one port and attach both branches to it "
                "(AK#1469)."
            )
        seen[where] = name
