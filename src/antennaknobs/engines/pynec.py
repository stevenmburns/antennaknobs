import copy
import logging
import os
import re
import warnings

import numpy as np

try:
    import PyNEC as nec
except ImportError:  # pynec-accel is optional (GPL; installed separately)
    nec = None

# Exact round-conductor internal impedance — a public momwire export since
# 0.11.0 (momwire#133).
from momwire import wire_internal_impedance

from ..engine import FarField, SimulationEngine, WireCurrents, refuse_graded_wires
from ..network import as_wire
from ..network import (
    Admittance,
    BalancedLine,
    Driven,
    DrivenCurrent,
    FloatingBalun,
    Load,
    PortAtEnd,
    PortAtVertex,
    PortOnWire,
    PortVirtual,
    Shunt,
    TL,
    Through,
    TouchstoneLoad,
    TouchstoneTwoPort,
    Transformer,
    TwoPort,
    _series_rlc_impedance,
    load_impedance,
    validate_named_wires_referenced,
)
from ..wire_catalog import (
    gap_segment,
    port_at,
    port_wire,
)
from ..auto_match import design_freq_mhz as _design_freq_mhz
from ..auto_match import make_reducer
from ..network_reduce import C_LIGHT, poison_singular_sample
from . import _multiport
from ._nec_wire import effective_default_radius, nec_wire_material

_logger = logging.getLogger(__name__)

WIRE_RADIUS = 0.0005
COPPER_CONDUCTIVITY = 5.8e7

# Conductivity (S/m) of the wire-loss ld_card, or None for PERFECT conductors.
# Default None = PEC, matching momwire's lossless-wire model. This is what makes
# PyNEC a clean cross-engine reference: with copper loss off, PyNEC and momwire's
# sinusoidal basis (the same NEC2 basis family) agree on impedance to ~0.1 Ω
# and on gain/efficiency to ~0.1 dB. Set to COPPER_CONDUCTIVITY to model real
# copper loss instead (a few tenths of a dB on a resonant antenna; more on a
# high-current structure), at the cost of that clean agreement.
WIRE_CONDUCTIVITY = None


DEFAULT_GROUND = (
    "finite",
    13.0,
    0.005,
)  # (kind, dielectric, conductivity) — ARRL Table 3.1 "average"


def _pynec_somm_fixed():
    """True when the installed pynec-accel carries the nec2++ Sommerfeld
    interpolation fix (stevenmburns/necpp#5, released in pynec-accel 1.7.6):
    the INTRP cell cache no longer extrapolates stale coefficients across
    grid-region crossings, which was the whole gn 2 near-ground defect
    (issue #448). On fixed installs the risk-class warning below is noise;
    on older installs it still protects the user."""
    try:
        from importlib.metadata import version

        m = re.match(r"(\d+)\.(\d+)\.(\d+)", version("pynec-accel"))
        return m is not None and tuple(int(g) for g in m.groups()) >= (1, 7, 6)
    except Exception:  # noqa: BLE001 — unknown provenance (source build, upstream PyNEC) keeps the warning — the conservative answer
        # Unknown provenance (source build, upstream PyNEC): keep warning.
        return False


def _somm_low_wire_risk(tups, wavelength):
    """Geometry classes where nec2++'s gn 2 Sommerfeld was unreliable before
    the pynec-accel 1.7.6 interpolation fix (issue #448): near-ground
    conductor that is not a plain grounded vertical. True when either

      (a) some wire endpoint sits in (0, 0.1λ) on a connected component
          with no z = 0 point (low radial fields at small height, hanging
          open ends of half-squares / bobtails / slopers), or
      (b) some wire runs horizontally (> 0.05λ horizontal extent) with
          both endpoints below 0.1λ (beverages and other low runs, which
          break even when their ends ARE grounded).

    Ground-connected verticals — including ones split into several wires
    with interior joints below 0.1λ — are exempt via the connectivity
    analysis in (a); they are the empirically clean class. Calibrated on
    the wild corpus (2026-07-20): the union covers 19/19 decks where
    PyNEC's gn 2 broke against an agreeing nec2c+momwire pair.
    """
    lo, hi = 1e-6 * wavelength, 0.1 * wavelength

    # (b) low horizontal run
    for tup in tups:
        p1, p2 = tup[0], tup[1]
        horiz = float(np.hypot(p2[0] - p1[0], p2[1] - p1[1]))
        if horiz > 0.05 * wavelength and max(float(p1[2]), float(p2[2])) < hi:
            return True

    # (a) near-ground endpoint on an ungrounded component: union-find over
    # (rounded) endpoint coordinates.
    pts: dict = {}

    def pid(pt):
        key = (round(float(pt[0]), 6), round(float(pt[1]), 6), round(float(pt[2]), 6))
        return pts.setdefault(key, len(pts))

    edges = [(pid(t[0]), pid(t[1])) for t in tups]
    parent = list(range(len(pts)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    grounded = {find(i) for key, i in pts.items() if key[2] <= lo}
    return any(lo < key[2] < hi and find(i) not in grounded for key, i in pts.items())


# The card-emission calls the constructor makes. With PyNEC absent the engine
# builds against `_DeckOnlyContext`, which accepts exactly these as no-ops so
# the Python-side geometry, port and feed resolution still happens — that is
# what `nec_export` (Download .nec) reads. Anything else is a solve, and a
# solve without PyNEC raises the ImportError the missing module would have.
# AC6LA hit the 500 this replaces on the QRZ Windows thread (AK#1387).
_DECK_ONLY_CALLS = frozenset(
    {
        "get_geometry",
        "wire",
        "set_intersection_check",
        "geometry_complete",
        "set_extended_thin_wire_kernel",
        "ld_card",
        "ex_card",
        "gn_card",
        "tl_card",
        "nt_card",
    }
)

PYNEC_MISSING = (
    "PyNEC is not installed: this engine can write a NEC-2 deck but not solve "
    "one. Install the optional engine with `pip install pynec-accel` (GPL, "
    "kept out of every antennaknobs extra and out of the Windows bundle on "
    "purpose), or solve with momwire."
)


class _DeckOnlyContext:
    """Stands in for `PyNEC.nec_context()` when PyNEC is absent — or, with
    ``missing`` naming the other package, for `pyopennec.nec_context()` when
    that one is (`engines/opennec.py`)."""

    def __init__(self, missing=PYNEC_MISSING):
        self._missing = missing

    def get_geometry(self):
        return self

    def __getattr__(self, name):
        if name in _DECK_ONLY_CALLS:
            return lambda *args, **kwargs: None
        raise ImportError(self._missing)


def _new_context():
    return nec.nec_context() if nec is not None else _DeckOnlyContext()


# The server env that seeds an unset `fill_reuse` request, as
# ANTENNAKNOBS_PAIR_REUSE does for momwire's (AK#2165). Read by the engine, so
# the CLI and the web app follow it alike; PyNEC's own PYNEC_FILL_REUSE is
# never consulted, because the engine always tells a context which it wants.
FILL_REUSE_ENV = "ANTENNAKNOBS_PYNEC_FILL_REUSE"


def module_takes_fill_reuse(module) -> bool:
    """Whether NEC binding ``module``'s ``nec_context`` has ``set_fill_reuse``:
    a live probe of the class, never a version or a name comparison. False
    for None (the package is absent)."""
    return module is not None and callable(
        getattr(getattr(module, "nec_context", None), "set_fill_reuse", None)
    )


def takes_fill_reuse() -> bool:
    """Whether the installed PyNEC's ``nec_context`` has ``set_fill_reuse``
    (pynec-accel 1.7.7): the fill evaluated once per congruence class of
    segment pairs. A live probe of the class, never a version comparison;
    False when PyNEC is absent."""
    return module_takes_fill_reuse(nec)


# NEC reports a null direction as -999.99 dB; a gain shift must leave it one.
_NULL_GAIN_DB = -999.99


def _shift_gain(g, shift_db):
    return g if g <= _NULL_GAIN_DB else g + shift_db


# antennaknobs#1231: NEC-2 under-reads R when the source segment is much
# shorter than a segment joined to it (the table on `PyNECEngine`). The note
# fires past this neighbour : source length ratio. Over the catalog in free
# space, PyNEC against momwire on R, the median absolute difference is 0.8 %
# up to 1.3:1 (72 designs), 2.7 % from there to 2:1 (4), 3.0 % from 2:1 to 3:1
# (13) and 7.7 % past 3:1 (14, more of them low than high). The bar is
# 3:1: below it the median does not rise (2.7 % to 3.0 %), past it 9 of
# the 14 differ by more than 5 %. At 2:1 the note fired on 27 of 97
# catalog designs.
SOURCE_STEP_RATIO = 3.0
SOURCE_STEP_CATEGORY = "SourceSegmentStep"


def _worst_source_step(tups, sources):
    """The largest neighbour : source segment-length ratio over ``sources``
    (1-based ``(tag, segment)`` into ``tups``), as ``(ratio, tag, source_m,
    neighbour_m)``, or None when no source has a neighbour.

    A neighbour is any other segment with an end on one of the source
    segment's two ends: the next segment of its own wire, or a segment of a
    wire joined there."""
    if not sources:
        return None
    p0 = np.array([t[0] for t in tups], dtype=float)
    d = np.array([t[1] for t in tups], dtype=float) - p0
    n = np.array([int(t[2]) for t in tups])
    length2 = np.einsum("ij,ij->i", d, d)
    seg_len = np.sqrt(length2) / n
    worst = None
    for tag, seg in sources:
        i = tag - 1
        own = float(seg_len[i])
        for end in (seg - 1, seg):
            point = p0[i] + d[i] * (end / n[i])
            # The knot of every wire nearest this end of the source segment.
            k = np.rint(np.einsum("ij,ij->i", point - p0, d) / length2 * n)
            k = np.clip(k, 0, n).astype(int)
            gap = np.linalg.norm(p0 + d * (k / n)[:, None] - point, axis=1)
            for j in np.flatnonzero(gap <= 1e-3 * own):
                # Segments k and k + 1 (1-based) share knot k.
                for other in (int(k[j]), int(k[j]) + 1):
                    if not 1 <= other <= n[j] or (j == i and other == seg):
                        continue
                    ratio = float(seg_len[j]) / own
                    if worst is None or ratio > worst[0]:
                        worst = (ratio, tag, own, float(seg_len[j]))
    return worst


class PyNECEngine(SimulationEngine):
    """nec2++ through PyNEC.

    KNOWN ACCURACY LIMIT — a short SOURCE segment (issue #1130). nec2++
    under-reads the input resistance when the source segment is much shorter
    than the segments next to it, and neither momwire nor NEC-5 shares the
    sensitivity. The visible symptom is a radiated fraction ABOVE 1: gain is
    normalised by the engine's own input power, so a low R inflates the whole
    pattern by exactly the R ratio (measured pointwise, 1.09717 +- 0.00028
    against momwire while the R ratio is 1.09589 — the pattern SHAPE is
    correct, it is the normalising power that is wrong).

    It is the length STEP at the feed, not the absolute length. Measured on
    `verticals.raised_vertical` over PEC, varying only the gap while its
    neighbours stay at 0.2464 m (`scratch/1130-study/`):

        neighbour : source     nec2++ R vs momwire
            4.93 : 1                -8.75 %      <- the shipped deck
            3.51 : 1                -5.43 %
            2.72 : 1                -3.48 %
            2.21 : 1                -2.24 %
            1.87 : 1                -1.40 %
            1.51 : 1                -0.60 %
            1.20 : 1                +0.02 %

    so the error crosses 1 % at roughly a 1.7 : 1 step. Nine 5.6 mm segments
    in the same 5 cm gap agree to +1.06 %, which is what rules out "short
    segment" as the cause — the source simply has to be comparable to its
    neighbours. On a plain centre-fed dipole all three engines agree to
    0.12 % and every radiated fraction is ~1.00.

    A source segment more than `SOURCE_STEP_RATIO` times shorter than a
    neighbour adds a note to `advisories` (AK#1231).

    NOT CLAMPED, deliberately. The above-unity fraction is the only place
    this shows up as an obvious defect; clamping it would leave a deck
    reporting an 8.75 %-low R with no signal at all. Mesh the feed gap, or
    give it a length comparable to its neighbours, and the engines agree.
    """

    supports_far_field = True
    # The name this engine's own errors carry. A subclass driving another
    # binding of the same NEC-2 card API (`OpenNECEngine`) says its own.
    engine_label = "PyNEC"
    # The card dialect a refusal names: NEC-2's, unless a deck writer
    # resolves another dialect's deck through this class (`nec_export`).
    card_dialect = "NEC-2"
    # nec2++'s pre-1.7.6 Sommerfeld defect (#448) is nec2++'s own; an engine
    # on another NEC-2 implementation turns the warning off.
    warns_somm_low_wires = True
    # NEC's source placement uses (n_seg+1)//2, which lands on the centre
    # segment for odd n_seg. Even counts get bumped up so the feed sits
    # at a true wire midpoint instead of off-centre.
    segment_parity = "odd"
    splits_wire_at_feed = True

    def __init__(
        self,
        builder,
        *,
        ground=DEFAULT_GROUND,
        native_nt=False,
        check_intersections=True,
        extended_thin_wire_kernel=False,
        _export_current_sources=False,
        wire_radius=None,
        fill_reuse=None,
    ):
        """
        ground:
          None or "free"                 — no gn_card (free space)
          "pec"                          — perfectly conducting ground
          ("finite", eps_r, sigma)       — Sommerfeld-Norton finite ground
                                           (default, matches the historical
                                           hard-coded eps_r=13, sigma=0.005).
                                           CAVEAT (#448): before pynec-accel
                                           1.7.6, nec2++'s gn 2 was unreliable
                                           for conductors within 0.1λ of the
                                           plane that don't touch it — on
                                           older installs the engine warns
                                           and momwire/nec2c should be
                                           trusted there. Fixed by the INTRP
                                           cell-cache repair in 1.7.6
                                           (stevenmburns/necpp#5).
          ("mininec", eps_r, sigma)      — EZNEC's MININEC-type ground
                                           (AK#1655): gn_card 1 for the
                                           currents and impedance, and the
                                           medium as a gd_card circular cliff
                                           at radius 0 that only the pattern
                                           reads (rp_card mode 3).
          ("finite-fast", eps_r, sigma)  — finite ground via NEC's reflection-
                                           coefficient approximation. Much
                                           cheaper than Sommerfeld and within
                                           ~0.1 dB / a few Ω of it for wires
                                           ≳0.2λ above ground, but impedance
                                           drifts by 10+ Ω below ~0.1λ.

        native_nt: emit TwoPort branches as native NEC2 nt_cards baked into one
          context and solved simultaneously with the MoM currents, instead of
          the default shared-NetworkReducer stamp. This is a correctness ORACLE
          for the reducer's TwoPort composition (analogous to build_tls() ->
          native tl_card for TL): it reproduces both the far field and the
          driving-point impedance the reducer composes. (Impedance is read
          from NEC's network-corrected ANTENNA INPUT PARAMETERS; the historic
          "reducer vs native impedance gap" was this engine dividing V by the
          wire-only structure current — see
          docs/plan-network-impedance-readout.md, issue #283.) Only valid for
          all-real-port, TL-free networks that contain a TwoPort (validated
          at construction).

        check_intersections: when False, disable nec2++'s fatal wire/segment
          intersection validator before geometry_complete(). nec2++ rejects a
          deck whose wires pass within a radius-sum of one another (a
          mid-segment crossing, or a segment midpoint landing on a neighbouring
          wire) — a check the NEC-2 kernel and nec2c do not perform, so real
          decks with closely-spaced / touching / crossing wires (car-body
          grids, collinear feed stubs, dense airframe meshes) raise on geometry
          NEC-2 solves fine (antennaknobs issue #409). Default True keeps the
          validator on; passing False matches nec2c/momwire permissiveness.
          Requires pynec-accel >=1.7.5 (the wrapped set_intersection_check
          knob); older wheels silently keep the check on with a warning.

        extended_thin_wire_kernel: apply NEC's EK card (the extended
          thin-wire kernel) to the whole structure. Matters for fat wires —
          radius comparable to segment length (a/h ≳ 0.01) — where the
          standard thin-wire kernel's reactance drifts by ohms; NEC decks
          carrying an EK card (`NecDeck.extended_kernel`) should set this so
          the comparison against nec2c is kernel-for-kernel (issue #414,
          found via the momwire#156 `1MHz_tower` analysis, where near-
          resonant loads amplified the kernel difference ~10×).

        wire_radius: the web slot's "wire radius (m)" field (QRZ #170). A
          value other than 0.0005 (the field's untouched "auto" value) is the
          default conductor radius, beating the design's
          ``build_wire_material()`` radius; a wire's own spec beats both.
          Same precedence as MomwireEngine.

        fill_reuse: evaluate the MoM fill once per congruence class of
          segment pairs (pynec-accel 1.7.7, ``set_fill_reuse``) instead of
          once per pair. Measured over the catalog, Z moves by <= 3e-9
          relative; a design with repeated pairs fills faster (the W8IO ELT
          whip 12.7 -> 9.1 s) and one without runs slightly slower, which is
          why it is off by default. None reads ``ANTENNAKNOBS_PYNEC_FILL_REUSE``
          (``1`` or ``on``). Every context this engine makes is told the
          resolved choice explicitly, off included, so PyNEC's own
          ``PYNEC_FILL_REUSE`` in the environment cannot turn it on. On a
          PyNEC without the method it is ignored.
        """
        super().__init__(builder)
        if fill_reuse is None:
            fill_reuse = os.environ.get(FILL_REUSE_ENV, "") in ("1", "on")
        self._fill_reuse = bool(fill_reuse)
        self._check_intersections = check_intersections
        self._extended_thin_wire_kernel = extended_thin_wire_kernel
        self.tups = self._coerce_wire_tuples(builder.build_wires())
        if getattr(self, "_crossing_notes", None):
            # A wire that passes through another (`WireSpec.passes_through`)
            # is solved as drawn on every engine, so nec2++'s own crossing
            # validator steps aside for a design that has such a pair, as
            # AK's refusal does; a design with none keeps it.
            self._check_intersections = False
        refuse_graded_wires(self.tups, self.engine_label)
        self._network = self._network_as_meshed(builder.build_network())
        # End ports are momwire-only (issue #579): NEC-2 has no junction-node
        # port — NT/TL cards attach to segment interiors, and synthesizing a
        # stub would reintroduce the exact attachment artifact PortAtEnd
        # exists to eliminate (#576). Hard error, by design decision; such
        # designs declare the parity break in design_trust.
        if self._network is not None and any(
            isinstance(p, PortAtEnd) for p in self._network.ports.values()
        ):
            raise ValueError(
                "this design uses PortAtEnd (a junction-node port), which "
                f"{self.card_dialect} cannot represent — run it on the momwire "
                "engine (issue #579)"
            )
        # Vertex ports refuse by NAME for the same class of reason (issue
        # #898): NEC-2 has no segment-END source, so the true series apex
        # feed is inexpressible. The honest near-miss — a short bridge wire
        # carrying a centre gap — is a DIFFERENT model the user must author
        # explicitly, never a silent substitution.
        if self._network is not None and any(
            isinstance(p, PortAtVertex) for p in self._network.ports.values()
        ):
            raise ValueError(
                "this design uses PortAtVertex (a series apex feed at a "
                f"junction knot), which {self.card_dialect} cannot represent "
                "— run it on the momwire or NEC-5 engine, or author the "
                f"short-bridge idiom explicitly if a {self.card_dialect} "
                "approximation is wanted (issue #898)"
            )
        # Wire material (issue #316): radius + conductor loss from the
        # design's WireSpec. The spec's conductivity is emitted as a global
        # ld_card type 5 (NEC's native wire-loss model — the momwire#131
        # cross-engine oracle); the module-level WIRE_CONDUCTIVITY constant
        # below stays as the manual all-designs override for oracle runs.
        # A spec's insulation jacket is momwire's coated-wire pair spelled in
        # NEC cards (issue #1523): the equivalent radius on the wire card, the
        # jacket's inductance L' as ld_card type 2 (distributed series L per
        # metre), and the type 5 conductivity rescaled for the larger radius.
        # NEC stacks LD cards on a segment in series, so type 2 composes with
        # the type 5 conductor loss. `_nec_wire` has the derivation.
        self._wire_spec = builder.build_wire_material()
        # QRZ #170: the web slot's `wire_radius` moves the DEFAULT radius
        # with MomwireEngine's precedence (`effective_default_radius`); a
        # wire's own spec still wins, and the material cards are computed at
        # the radius the GW cards carry.
        self._wire_radius = effective_default_radius(wire_radius, self._wire_spec)
        # build_tls() is only consulted when there's no Network spec; with a
        # Network, the engine drives ex_card/tl_card calls off the spec instead.
        self.tls = [] if self._network is not None else builder.build_tls()
        self.ground = ground
        self._refuse_ge_minus_one_contact(self.ground)
        # One warning per instance for the gn 2 near-ground defect (#448).
        self._somm_lowz_warned = False
        self.excitation_pairs = None
        # Fraction of input power radiated; set by current_distribution() when
        # the design carries resistive loads (e.g. a terminated rhombic). The
        # web far-field normaliser reads it to plot GAIN, matching momwire and
        # NEC's own get_gain so engine-switching keeps the pattern meaning
        # the same thing. 1.0 = no resistive loss.
        self._excited_efficiency = 1.0
        self._excited_power_budget = []
        # Source input power 1/2·Re(Σ V·I*) in watts from the same solve; the
        # web gain normaliser is η₀k²/(8π·P_in). None until a solve runs.
        self._excited_p_in = None
        # Oracle switch: when True, TwoPort branches are emitted as native
        # NEC2 `nt_card`s baked into one context and solved simultaneously with
        # the MoM currents — the gold-standard reference for how a lumped
        # 2-port loads the driving point and shapes the far field, analogous to
        # the legacy `build_tls()` → native `tl_card` oracle for TL. Only valid
        # for all-real-port, TL-free networks (nt_card needs real segments);
        # validated in __init__. Default False routes TwoPort through the
        # shared NetworkReducer stamp like every other branch.
        self._native_nt = native_nt
        if native_nt:
            self._validate_native_nt()
        # Loads alone are handled natively (ld_card) and accurately by NEC, so
        # only divert to the multiport-Y + NetworkReducer path for what NEC
        # *can't* do natively: transmission lines (TL), virtual drivers, and
        # lumped 2-ports (TwoPort, unless native_nt emits nt_card). Those skip
        # the baked NEC context entirely — impedance uses per-port solves and
        # far-field/current build an excitation-resolved context on demand.
        # Load-only, native-nt, and plain designs keep the native path.
        # AK#1597, WRITER ONLY. A DrivenCurrent has no native NEC excitation,
        # so it normally forces the reducer — but a NEC-2 DECK can express one,
        # as the phantom-wire + EX 0 + NT gyrator idiom EZNEC and 4nec2 both
        # write. With this set the native path runs and records the current
        # sources for `nec_export` to spell, instead of refusing them.
        #
        # It makes this engine UNSOLVABLE by construction (`_refuse_export_only`
        # below): the baked context carries no excitation for those ports, so a
        # solve would silently answer for an undriven antenna. Never set it on
        # an engine anything intends to solve.
        self._export_current_sources = bool(_export_current_sources)
        self.current_sources = []
        self._use_reducer = self._network is not None and self._network_uses_reducer()
        if self._use_reducer:
            self._init_network()
        else:
            self._build_geometry()

    @property
    def advisories(self):
        """The mesh notes of `SimulationEngine.advisories`, then the
        short-source-segment note (AK#1231)."""
        note = self._source_step_note()
        return super().advisories + ([] if note is None else [note])

    def _source_segments(self):
        """Every ``(tag, segment)`` this engine puts a voltage on."""
        if not self._use_reducer:
            return [(tag, seg) for tag, seg, _v in self.excitation_pairs or ()]
        tag_of = {t[4]: tag for tag, t in enumerate(self.tups, start=1) if len(t) >= 5}
        return [
            (tag_of[self._port_wire_of[name]], seg)
            for name in self._real_port_names
            for seg, _w in self._port_drive_points[name]
        ]

    def _source_step_note(self):
        worst = _worst_source_step(self.tups, self._source_segments())
        if worst is None or worst[0] <= SOURCE_STEP_RATIO * (1 + 1e-6):
            return None
        ratio, tag, source_m, neighbour_m = worst
        t = self.tups[tag - 1]
        name = t[4] if len(t) >= 5 else None
        where = f"wire {name!r}" if name else f"GW tag {tag}"
        return {
            "category": SOURCE_STEP_CATEGORY,
            "text": (
                f"The source segment on {where} is {source_m * 1000:.3g} mm long "
                f"and the segment next to it is {neighbour_m * 1000:.3g} mm, a "
                f"{ratio:.1f}:1 step. NEC-2 can under-read the input resistance at "
                "such a step, and then reads gain high to match (measured on "
                "one vertical over perfect ground: 2 % low at 2.2:1, 9 % at "
                "4.9:1). momwire and NEC-5 do not share this. Make the source segment "
                "comparable in length to its neighbours, or mesh the feed gap "
                "into several segments with the source on the middle one. "
                "Nothing was refused or remeshed (antennaknobs#1231)."
            ),
        }

    @staticmethod
    def nec_module():
        """The NEC binding this engine solves through — the module whose
        ``nec_context`` every context comes from — or None when it is not
        installed. Read at call time, so a monkeypatched module is seen."""
        return nec

    def _make_context(self):
        """A fresh context from `nec_module`, or the deck-only stand-in when
        the module is absent. Every context the engine makes comes from here,
        which is the one seam a subclass on another binding overrides."""
        return _new_context()

    def __del__(self):
        # Release the nec_context handle if construction got that far.
        c = getattr(self, "c", None)
        if c is not None:
            del self.c

    def rp_mode(self) -> int:
        """The rp_card mode for a pattern over this engine's ground: the
        circular cliff over the MININEC-type ground, else normal (AK#1655)."""
        from ..nec_export import rp_mode

        return rp_mode(self.ground)

    def _ge_flag(self):
        """NEC GE-card ground-plane flag: 1 when a ground card will be
        emitted AND some wire endpoint touches z=0, so NEC interpolates the
        touching segments' currents onto their images (a real ground
        connection — e.g. a terminated long-wire's legs). 0 otherwise; with
        flag 0 a z=0 wire end is a free end, silently insulated from the
        ground plane."""
        if self.ground in (None, "free"):
            return 0
        touches = any(t[0][2] == 0.0 or t[1][2] == 0.0 for t in self.tups)
        return 1 if touches else 0

    def _apply_intersection_policy(self, geo):
        """Turn off nec2++'s wire/segment intersection validator when the
        caller asked for it (check_intersections=False). Guarded with getattr
        so an older pynec-accel wheel (pre-1.7.5, without the wrapped knob)
        degrades to a warning + the default strict behaviour instead of an
        AttributeError."""
        if self._check_intersections:
            return
        setter = getattr(geo, "set_intersection_check", None)
        if setter is None:
            _logger.warning(
                "check_intersections=False requested but this PyNEC build has "
                "no set_intersection_check (needs pynec-accel >=1.7.5); the "
                "nec2++ intersection validator stays on."
            )
            return
        setter(False)

    def _apply_fill_reuse(self, c):
        """Tell a fresh context whether to reuse fill pairs: 1 or 0, never
        -1 (which would defer to ``PYNEC_FILL_REUSE``). Called on EVERY
        context the engine makes, before any card. A PyNEC without the
        method, or the deck-only stand-in, is left alone."""
        if isinstance(c, _DeckOnlyContext):
            return
        setter = getattr(c, "set_fill_reuse", None)
        if setter is not None:
            setter(1 if self._fill_reuse else 0)

    def _apply_extended_kernel(self, c):
        """Emit NEC's EK card (extended thin-wire kernel) when requested.
        Standard PyNEC API; call after geometry_complete like the other
        program-control cards."""
        if self._extended_thin_wire_kernel:
            c.set_extended_thin_wire_kernel(True)

    def _build_geometry(self):
        self.c = self._make_context()
        self._apply_fill_reuse(self.c)
        geo = self.c.get_geometry()
        self._apply_intersection_policy(geo)

        # Walk build_wires(): emit `geo.wire` cards, collect ex_card pairs from
        # any tuple with a non-None `ev`, and remember (tag, mid_seg) for every
        # named edge so the network path can resolve PortOnWire later.
        self.excitation_pairs = []
        self._feed_name_to_loc = {}
        for idx, t in enumerate(self.tups, start=1):
            p0, p1, n_seg, ev = t[0], t[1], t[2], t[3]
            name = t[4] if len(t) >= 5 else None
            geo.wire(
                idx,
                n_seg,
                p0[0], p0[1], p0[2],
                p1[0], p1[1], p1[2],
                self._gw_radius_for(t),
                1.0,
                1.0,
            )  # fmt: skip
            mid_seg = (n_seg + 1) // 2
            if name is not None:
                self._feed_name_to_loc[name] = (idx, mid_seg, p0, p1, n_seg)
            # In the network path the spec drives ex_card emission; ignore ev's
            # (they're typically placeholders to keep a segment marked at the
            # feed edge for the geometry translator).
            if ev is not None and self._network is None:
                self.excitation_pairs.append((idx, mid_seg, ev))

        self._network_port_loc = {}

        self.c.geometry_complete(self._ge_flag())
        self._apply_extended_kernel(self.c)

        if self._network is not None:
            # Only Load-only networks reach here; TL/virtual-driver
            # networks take the NetworkReducer path and never build this
            # context.
            self._resolve_network_ports()
            self._emit_network_cards()
        else:
            for idx1, seg1, idx2, seg2, impedance, length in self.tls:
                self.c.tl_card(idx1, seg1, idx2, seg2, impedance, length, 0, 0, 0, 0)

        self._emit_wire_material_cards(self.c)
        self._apply_ground_card()

        for tag, sub_index, voltage in self.excitation_pairs:
            self.c.ex_card(0, tag, sub_index, 0, voltage.real, voltage.imag, 0, 0, 0, 0)

    def _radius_for(self, t):
        """The conductor's radius for one build_wires() entry: its own spec's
        radius when it carries one (issue #388 — NEC takes a radius per GW
        card natively), else the whole-antenna default. The GW card carries
        `_gw_radius_for`, which is larger on a jacketed wire."""
        spec = as_wire(t).spec
        return spec.radius if spec is not None else self._wire_radius

    # Whether a jacket is written as momwire's coated-wire pair (issue #1523).
    # False is the inductance-only spelling, the bare radius plus LD 2, for the
    # two places that want it: the SimNEC portal, whose deck drops the LD cards,
    # and the test that pins how far the two spellings differ.
    _jacket_pair = True
    # Set by a writer that carries a jacket's loss tangent in its own spelling
    # (SimNEC's W7EL directive, AK#2035); every other NEC path refuses it.
    _lossy_jacket_elsewhere = False

    def _material(self, radius, spec):
        sigma = spec.conductivity if spec is not None else WIRE_CONDUCTIVITY
        return nec_wire_material(
            radius,
            sigma,
            spec,
            pair=self._jacket_pair,
            lossy_jacket_elsewhere=self._lossy_jacket_elsewhere,
        )

    def _material_for(self, t):
        """One build_wires() entry's GW radius, LD 5 conductivity and LD 2
        inductance, from its effective spec (its own, else the design
        default). `_nec_wire` says why a jacket moves all three."""
        spec = as_wire(t).spec
        eff = spec if spec is not None else self._wire_spec
        return self._material(self._radius_for(t), eff)

    def _design_material(self):
        """The design default's material, for the global all-segments cards."""
        return self._material(self._wire_radius, self._wire_spec)

    def _gw_radius_for(self, t):
        """The GW card's radius: the conductor's, or a jacketed wire's
        equivalent radius."""
        return self._material_for(t).radius

    def _emit_wire_material_cards(self, c):
        """LD cards for the design's wire material: conductor loss as type
        5, insulation as type 2 (distributed series R/L/C per metre — only
        the H/m slot is used). NEC connects multiple loads on a segment in
        series, so the two stack — which is exactly why the per-wire and
        global paths are exclusive: a global card plus a per-tag card would
        double the loss on that wire. On a jacketed wire the type 5
        conductivity is rescaled for the equivalent GW radius (issue #1523).

        With no per-wire specs (issue #388), one global all-segments card
        per effect, exactly as before. When any wire carries its own spec,
        every wire gets per-tag cards from its effective spec (its own, or
        the design default for spec-less wires)."""
        if any(as_wire(t).spec is not None for t in self.tups):
            for tag, t in enumerate(self.tups, start=1):
                mat = self._material_for(t)
                if mat.conductivity is not None:
                    c.ld_card(5, tag, 0, 0, mat.conductivity, 0.0, 0.0)
                if mat.inductance is not None:
                    c.ld_card(2, tag, 0, 0, 0.0, mat.inductance, 0.0)
            return
        mat = self._design_material()
        if mat.conductivity is not None:
            c.ld_card(5, 0, 0, 0, mat.conductivity, 0.0, 0.0)
        if mat.inductance is not None:
            c.ld_card(2, 0, 0, 0, 0.0, mat.inductance, 0.0)

    def _resolve_network_ports(self):
        """Resolve every PortOnWire to its (tag, sub_seg) for native ld_card /
        ex_card emission. Only reached for Load-only networks; TL and
        virtual-driver networks take the NetworkReducer path instead."""
        for name, port in self._network.ports.items():
            if isinstance(port, PortOnWire):
                wire = port_wire(port)
                if wire not in self._feed_name_to_loc:
                    raise ValueError(
                        f"network port {name!r} is a PortOnWire but no wire in "
                        f"build_wires() carries that name ({wire!r}); named wires: "
                        f"{sorted(self._feed_name_to_loc)}"
                    )
                # The segment `at` names on the port's own wire (AK#1469); the
                # middle segment when it names none, as before.
                tag, _mid_seg, _p0, _p1, n_seg = self._feed_name_to_loc[wire]
                self._network_port_loc[name] = (tag, gap_segment(n_seg, port_at(port)))

    def _emit_network_cards(self):
        """Emit a natively-representable network as NEC2 ld_cards / nt_cards +
        ex_cards. Called after geometry_complete(). (TL/virtual-driver networks
        never reach here — they go through the multiport-Y NetworkReducer path.)

        Load branches become ld_cards (type 0 = series RLC, type 1 = parallel
        RLC) on a single segment; a zero R/L/C means that element is absent,
        matching the Load dataclass's optional fields.

        TwoPort branches become nt_cards (only when the caller opted into the
        native-nt oracle; otherwise TwoPort takes the reducer path and never
        reaches here). NEC's nt_card takes the 2×2 short-circuit admittance
        directly: for a lumped series Z, Y11=Y22=1/Z and Y12=Y21=−1/Z.
        """
        net = self._network
        for br in net.branches:
            if isinstance(br, Load):
                self._emit_load_card(br)
            elif isinstance(br, TwoPort):
                self._emit_twoport_card(br)
            else:
                raise NotImplementedError(
                    f"{type(br).__name__} reached PyNEC's native network path; "
                    "only Load (ld_card) and native-nt TwoPort (nt_card) are "
                    "handled natively — TL/virtual-driver networks use the "
                    "NetworkReducer path"
                )
        for src in net.sources:
            if isinstance(src, DrivenCurrent) and self._export_current_sources:
                # Recorded for `nec_export`'s gyrator cards, NOT turned into an
                # ex_card: NEC's EX drives volts, and the whole point of the
                # idiom is that the current is forced regardless of load.
                tag, seg = self._network_port_loc[src.port]
                self.current_sources.append((tag, seg, complex(src.current)))
                continue
            if not isinstance(src, Driven):
                raise NotImplementedError(f"unknown source type: {src!r}")
            tag, seg = self._network_port_loc[src.port]
            v = complex(src.voltage)
            self.excitation_pairs.append((tag, seg, v))

    def _emit_load_card(self, br):
        """Series/parallel RLC on a single segment -> ld_card (type 0/1); a
        fixed R+jX impedance -> ld_card type 4 (issue #422)."""
        port = self._network.ports[br.port]
        if not isinstance(port, PortOnWire):
            raise ValueError(
                f"Load on virtual port {br.port!r}: a Load is a series "
                "impedance on an antenna segment, which only PortOnWire has"
            )
        tag, seg = self._network_port_loc[br.port]
        self._load_card(self.c, tag, seg, br)

    @staticmethod
    def _load_card(ctx, tag, seg, br):
        """`br`'s ld_card on segment `seg` of wire `tag`, on context `ctx`:
        the native path's (`_emit_load_card`) and, for the plain loads the
        multiport route stamps natively (AK#2133), every real-geometry
        context's."""
        if br.z is not None:
            # Type 4: fixed series impedance, F1 = R (ohms), F2 = X (ohms).
            z = complex(br.z)
            if z == 0:
                return
            ctx.ld_card(4, tag, seg, seg, z.real, z.imag, 0.0)
            return
        r = float(br.r) if br.r is not None else 0.0
        l = float(br.l) if br.l is not None else 0.0
        c = float(br.c) if br.c is not None else 0.0
        if r == 0.0 and l == 0.0 and c == 0.0:
            return
        ldtyp = 1 if br.parallel else 0
        ctx.ld_card(ldtyp, tag, seg, seg, r, l, c)

    def _emit_twoport_card(self, br):
        """Lumped series R+jωL+1/(jωC) between two real segments -> nt_card.

        NEC's nt_card takes the network's 2×2 short-circuit admittance in
        siemens: (Y11r, Y11i, Y12r, Y12i, Y22r, Y22i). A series impedance Z
        has Y11=Y22=1/Z, Y12=Y21=−1/Z. The admittance is frequency dependent,
        so it is stamped against the design frequency here; sweeps that need
        per-frequency nt_cards should use the reducer path (this native oracle
        is a single-frequency reference)."""
        for name in (br.a, br.b):
            if not isinstance(self._network.ports[name], PortOnWire):
                raise ValueError(
                    f"native nt_card TwoPort port {name!r} is virtual; nt_card "
                    "attaches to real segments only"
                )
        omega = 2.0 * np.pi * self.builder.freq * 1e6
        z = _series_rlc_impedance(br.r, br.l, br.c, omega)
        if abs(z) < 1e-15:
            raise ValueError(
                f"TwoPort {br.a!r}-{br.b!r} series impedance ≈ 0 (series-LC "
                "short); nt_card admittance is singular"
            )
        y = 1.0 / z
        tag_a, seg_a = self._network_port_loc[br.a]
        tag_b, seg_b = self._network_port_loc[br.b]
        self.c.nt_card(
            tag_a,
            seg_a,
            tag_b,
            seg_b,
            y.real,
            y.imag,
            -y.real,
            -y.imag,
            y.real,
            y.imag,
        )

    def _apply_ground_card(self, c=None):
        c = c if c is not None else self.c
        g = self.ground
        if g is None or g == "free":
            return  # no gn_card -> free space
        if g == "pec":
            c.gn_card(1, 0, 0, 0, 0, 0, 0, 0)
            return
        if isinstance(g, tuple) and len(g) == 3 and g[0] == "mininec":
            # EZNEC's MININEC-type ground (AK#1655), NEC-2's spelling of it:
            # the perfect ground for the currents, then the medium as a
            # circular cliff at radius 0 and height 0, which only a cliff-mode
            # rp_card reads (`nec_export.rp_mode`).
            _, eps_r, sigma = g
            c.gn_card(1, 0, 0, 0, 0, 0, 0, 0)
            c.gd_card(float(eps_r), float(sigma), 0.0, 0.0)
            return
        if isinstance(g, tuple) and len(g) == 3 and g[0] in ("finite", "finite-fast"):
            _, eps_r, sigma = g
            # gn_card's first parameter (IPERF): 2 = Sommerfeld-Norton,
            # 0 = reflection-coefficient approximation.
            c.gn_card(2 if g[0] == "finite" else 0, 0, eps_r, sigma, 0, 0, 0, 0)
            return
        raise ValueError(f"unrecognised ground spec: {g!r}")

    # ----- network-spec path: multiport Y + shared NetworkReducer -----
    #
    # NEC2's tl_card can't represent a virtual driver behind a line (it needs
    # both endpoints on real segments, and a synthesised dummy stub injects a
    # huge parasitic reactance that the line fails to transform away). So for
    # `build_network()` designs we don't emit tl_cards at all: we extract the
    # antenna's multiport short-circuit Y at the real ports and hand it to the
    # engine-agnostic NetworkReducer (the EZNEC approach — transmission lines
    # as a circuit post-process on the field solution). Shared with momwire.

    def _network_uses_reducer(self):
        """True iff the network needs the Y-matrix reduction path — i.e. it
        has a transmission line (TL or BalancedLine), a virtual driver, or a
        lumped 2-port (TwoPort) that isn't being emitted as a native nt_card.
        Load-only (and native-nt) networks are handled natively by NEC's
        ld_card / nt_card."""
        return bool(self._reducer_reasons())

    def _reducer_reasons(self) -> frozenset:
        """WHICH features force the Y-matrix reduction path, as short slugs —
        ``_network_uses_reducer`` is just whether this is non-empty.

        Split out for `nec_export` (AK#1597). "Can a NEC-2 deck express this
        network?" is not one question: a network whose ONLY reducer reason is
        ``{"current-source"}`` HAS a faithful single-deck NEC-2 spelling (the
        phantom-wire + ``EX 0`` + ``NT`` gyrator idiom EZNEC and 4nec2 both
        write), while a ``TL`` or a ``PortVirtual`` genuinely does not. Asking
        for the reasons lets the writer tell those apart instead of refusing
        the union.

        Slugs: ``transmission-line``, ``virtual-port``, ``distributed-port``,
        ``no-native-card``, ``finite-q``, ``current-source``, ``two-port``.
        """
        net = self._network
        if net is None:
            return frozenset()
        why = set()
        # TL and the differential BalancedLine (issue #575) are both pure
        # NetworkReducer stamps on the antenna Y — no native NEC card is
        # involved on either engine, so nec2++ serves as an independent MoM
        # oracle for momwire's sinusoidal-basis Y here just as it does for TL.
        if any(isinstance(b, (TL, BalancedLine)) for b in net.branches):
            why.add("transmission-line")
        if any(isinstance(p, PortVirtual) for p in net.ports.values()):
            why.add("virtual-port")
        # A distributed (finite-gap) port spans every segment of its named
        # wire (issue #477); there is no native single-EX equivalent, so it
        # always reduces (the Y contraction lives on that path).
        if any(isinstance(p, PortOnWire) and p.distributed for p in net.ports.values()):
            why.add("distributed-port")
        # A Shunt to common has no native NEC card (there's no 1-port
        # shunt-to-common primitive); always reduce it. Same for the ideal
        # Transformer (issue #301) and its floating-secondary sibling the
        # FloatingBalun (issue #589): no NEC card expresses the ideal ratio,
        # nor the zero-impedance Through link (AK#2270),
        # and the fixed complex-Y Admittance (issue #416) — a general 1-/2-port
        # Y with no native 1-port card — always takes the reducer stamp too, as
        # does a frequency-dependent admittance (a Touchstone block, or an
        # imported element evaluated per frequency, AK#1958).
        if any(
            isinstance(
                b,
                (
                    Shunt,
                    Transformer,
                    Through,
                    Admittance,
                    FloatingBalun,
                    TouchstoneLoad,
                    TouchstoneTwoPort,
                ),
            )
            for b in net.branches
        ):
            why.add("no-native-card")
        # A finite-Q Load (issue #298) needs R = ωL/Q re-derived at every
        # frequency; ld_card takes fixed R/L/C baked into one context, which
        # would freeze the loss resistance at the first frequency of a sweep.
        if any(
            isinstance(b, Load) and (b.ql is not None or b.qc is not None)
            for b in net.branches
        ):
            why.add("finite-q")
        # A current source (DrivenCurrent, issue #442) has no native NEC
        # excitation — nec2++ EX cards drive voltages only — so any network
        # with a non-voltage source takes the reducer path.
        if any(not isinstance(s, Driven) for s in net.sources):
            # The writer's exemption (AK#1597): a deck CAN spell these.
            if not getattr(self, "_export_current_sources", False):
                why.add("current-source")
        # TwoPort goes native only when the oracle switch is on; otherwise it
        # is a shared-reducer stamp (the general path both engines agree on).
        if any(isinstance(b, TwoPort) for b in net.branches) and not self._native_nt:
            why.add("two-port")
        return frozenset(why)

    def _validate_native_nt(self):
        """native_nt emits real nt_cards into one baked context, which needs
        every branch to have a native NEC card (ld_card / nt_card) and every
        referenced port to be a real segment. Reject TL, virtual ports, and
        TwoPorts touching a virtual port up front so the oracle can't silently
        fall through to the reducer and stop being an independent reference."""
        net = self._network
        if net is None:
            raise ValueError("native_nt=True requires a build_network() design")
        if not any(isinstance(b, TwoPort) for b in net.branches):
            raise ValueError("native_nt=True but the network has no TwoPort branch")
        if any(isinstance(b, (Shunt, Transformer, Through)) for b in net.branches):
            raise ValueError(
                "native_nt=True cannot emit a Shunt, Transformer or Through "
                "natively (no 1-port shunt-to-common NEC card; no card for an "
                "ideal transformer ratio or a zero-impedance link); run the "
                "default reducer path instead"
            )
        if any(isinstance(b, TL) for b in net.branches):
            raise ValueError(
                "native_nt=True cannot emit a TL natively (NEC's tl_card needs "
                "a real segment on both ends and a virtual driver has none); "
                "run the default reducer path instead"
            )
        if any(isinstance(b, BalancedLine) for b in net.branches):
            raise ValueError(
                "native_nt=True cannot emit a BalancedLine natively (NEC-2 has "
                "no coupled-line card; the differential stamp is a reducer-only "
                "admittance block); run the default reducer path instead"
            )
        if any(isinstance(p, PortVirtual) for p in net.ports.values()):
            raise ValueError(
                "native_nt=True requires every port to be a real edge; "
                "nt_card attaches to real segments, not virtual nodes"
            )
        if any(
            (isinstance(b, (Load, TwoPort)) and (b.ql is not None or b.qc is not None))
            for b in net.branches
        ):
            raise ValueError(
                "native_nt=True cannot bake finite-Q components (issue #298): "
                "R = ωL/Q changes with frequency but ld_card/nt_card values "
                "are fixed in the context; run the default reducer path instead"
            )

    def _init_network(self, native_loads=True):
        """Build the port-index map (real PortOnWire ports first, virtual
        ports after) and the NetworkReducer. Validates the name/port contract
        in both directions: every PortOnWire names an edge in build_wires(),
        and every named wire is referenced by a PortOnWire (issue #578 — an
        unreferenced name would be a silent open gap cutting the wire)."""
        net = self._network
        named = {t[4] for t in self.tups if len(t) >= 5 and t[4] is not None}
        validate_named_wires_referenced(named, net)
        # AK#2133: a plain Load nothing else touches is an ld_card in every
        # real-geometry context (`_make_real_context`), as on the native
        # path, and its port is no real port: the reducer sees the network
        # without it, and Y has one column fewer per such port.
        full = net
        net, self._native_loads = _multiport.split_native_loads(
            net, enabled=native_loads
        )
        # What the reducer stamps: NEC-2 and NEC-4.2 build their own reducer
        # over it, on this engine's port bookkeeping (`NEC2Engine._init_route`).
        self._reducer_network = net
        self._real_port_names = [
            n for n, p in net.ports.items() if isinstance(p, PortOnWire)
        ]
        # A gap port may name another wire than itself (AK#1469).
        self._port_wire_of = {
            n: port_wire(full.ports[n])
            for n in [*self._real_port_names, *(n for n, _b in self._native_loads)]
        }
        for name in self._port_wire_of:
            if self._port_wire_of[name] not in named:
                raise ValueError(
                    f"network port {name!r} is a PortOnWire but no wire in "
                    f"build_wires() carries that name ({self._port_wire_of[name]!r}); "
                    f"named wires: {sorted(named)}"
                )
        port_to_idx = {n: i for i, n in enumerate(self._real_port_names)}
        next_idx = len(self._real_port_names)
        for name, port in net.ports.items():
            if isinstance(port, PortVirtual):
                port_to_idx[name] = next_idx
                next_idx += 1
        # A self-tuning tuner (AK#1646, #1661) is tuned here, from this engine's
        # own port admittance; a plain network gets a plain reducer.
        self._reducer = make_reducer(
            net,
            port_to_idx,
            next_idx,
            y_at=self._compute_y_matrix,
            design_freq_mhz=_design_freq_mhz(self.builder),
            # in the design's c, as the card-deck engines' (AK#2226, AK#2323)
            wavelength_for=lambda f: _multiport.wavelength(self, f),
            c_light_mhz_m=_multiport.reducer_c_light(self),
        )

        # Per-port drive points (issue #477): a delta-gap port drives its
        # wire's middle segment with the full port voltage; a distributed
        # (finite-gap) port drives EVERY segment of its named wire with the
        # length-split voltage V/S (constant field over the wire's fixed
        # physical extent) and reads the weighted current Σ wᵢIᵢ — the
        # bilinear dual, so the port row of Y is the congruence-contracted
        # sub-feed block and port power is preserved. Mirrors
        # MomwireEngine's expansion so cross-engine rows mean the same
        # thing. Weights per (1-based sub-segment): [(seg, w)].
        name_to_tup = {t[4]: t for t in self.tups if len(t) >= 5 and t[4] is not None}
        self._port_drive_points = {}
        for name in self._real_port_names:
            port = net.ports[name]
            n_seg = int(name_to_tup[self._port_wire_of[name]][2])
            if port.distributed:
                self._port_drive_points[name] = [
                    (s, 1.0 / n_seg) for s in range(1, n_seg + 1)
                ]
            else:
                self._port_drive_points[name] = [
                    (gap_segment(n_seg, port_at(port)), 1.0)
                ]
        # The natively stamped loads as (tag, segment, Load): the gap segment
        # the port names, the one its ld_card sits on (the native path's).
        tag_of = {t[4]: tag for tag, t in enumerate(self.tups, start=1) if len(t) >= 5}
        self._native_load_loc = []
        for name, br in self._native_loads:
            wire = self._port_wire_of[name]
            n_seg = int(name_to_tup[wire][2])
            seg = gap_segment(n_seg, port_at(full.ports[name]))
            self._native_load_loc.append((tag_of[wire], seg, br))

    def _bare_ports(self):
        """This engine, or, when it stamps plain loads as ld_cards (AK#2133),
        a twin that stamps none: every PortOnWire a real port and every load
        the reducer's (`NEC5Engine._bare_ports`)."""
        if not (self._use_reducer and self._native_loads):
            return self
        twin = copy.copy(self)
        twin._init_network(native_loads=False)
        return twin

    def _make_real_context(self):
        """A fresh nec_context with only the real build_wires() geometry, wire
        conductivity, and ground — no virtual stubs, no tl_cards. Returns
        (context, {edge_name: (tag, mid_seg)})."""
        c = self._make_context()
        self._apply_fill_reuse(c)
        geo = c.get_geometry()
        self._apply_intersection_policy(geo)
        loc = {}
        for idx, t in enumerate(self.tups, start=1):
            p0, p1, n_seg = t[0], t[1], t[2]
            name = t[4] if len(t) >= 5 else None
            geo.wire(
                idx,
                n_seg,
                p0[0],
                p0[1],
                p0[2],
                p1[0],
                p1[1],
                p1[2],
                self._gw_radius_for(t),
                1.0,
                1.0,
            )
            if name is not None:
                loc[name] = (idx, (n_seg + 1) // 2)
        c.geometry_complete(self._ge_flag())
        self._apply_extended_kernel(c)
        for tag, seg, br in getattr(self, "_native_load_loc", ()):
            self._load_card(c, tag, seg, br)
        self._emit_wire_material_cards(c)
        self._apply_ground_card(c)
        return c, loc

    @staticmethod
    def _port_current(sc, tag, seg):
        """Complex current in sub-segment `seg` (1-based) of wire `tag`."""
        matches = [k for k, t in enumerate(sc.get_current_segment_tag()) if t == tag]
        return sc.get_current()[matches[seg - 1]]

    def _radiation_efficiency(self, sc, wavelength):
        """Return ``(efficiency, p_in, budget)``: the fraction of source
        input power radiated rather than burned in the network (1.0 when it
        is lossless), the source input power 1/2·Re(Σ V·I*) itself in watts
        (the gain normaliser 4π·U/P_in), and the per-branch power budget
        [(label, watts)] (issue #299).

        This mirrors MomwireEngine so the web UI normalises the far-field
        cut identically on either engine. The efficiency matches NEC's own
        get_gain overlay to a tenth of a dB. (With WIRE_CONDUCTIVITY left at
        None there is no global copper-loss ld_card — wires are PEC on both
        engines — so over ground the remaining rp-vs-cut gap is purely NEC's
        Sommerfeld ground versus the PEC-image approximation, measured within
        ~0.5 dB.)

        `sc` is the already-solved structure-currents object; `wavelength`
        sets the load reactances. Reactive loads (a loading coil) burn
        nothing and leave efficiency at 1.0.
        """
        # TL/virtual-driver networks reduce through the shared
        # reducer; reuse its port-level efficiency and input power, then
        # fold in the wire loss (inside NEC's solve, invisible to the
        # port-level reducer bookkeeping).
        if self._network is not None and self._use_reducer:
            Y = self._compute_y_matrix(wavelength)
            _v, efficiency, p_in, budget = self._reducer.excited_state(Y, wavelength)
            # AK#2133: the loads stamped as ld_cards are inside NEC's solve
            # too, so the reducer cannot see them either. Each keeps its row,
            # under the reducer's own label, read from its segment current.
            omega = 2.0 * np.pi * _multiport.frequency(self, wavelength) * 1e6
            for tag, seg, br in self._native_load_loc:
                cur = self._port_current(sc, tag, seg)
                w = _multiport.lumped_load_power(br, omega, cur)
                budget = list(budget) + [(f"Load {br.port}", w)]
                if p_in > 0.0:
                    efficiency = max(0.0, min(1.0, efficiency - w / p_in))
            p_wire = self._wire_loss_from_currents(
                sc, wavelength, _multiport.reducer_c_light(self)
            )
            if p_wire > 0.0 and p_in > 0.0:
                budget = list(budget) + [("wire loss (I²R)", p_wire)]
                efficiency = max(0.0, min(1.0, efficiency - p_wire / p_in))
            return efficiency, p_in, budget
        # Native path: source input power from NEC's ANTENNA INPUT
        # PARAMETERS (index 0 — `sc` always comes from the single-frequency
        # solve here). NEC's per-source power uses the network-corrected
        # gap current, so a native_nt / tl_card design normalises gain by
        # the power the source actually delivers, not just the wire share.
        p_in = 0.0
        if self.excitation_pairs:
            p_in = float(sum(self._input_parameters_at(0).get_power()))
        loads = (
            [b for b in self._network.branches if isinstance(b, Load)]
            if self._network is not None
            else []
        )
        omega = 2.0 * np.pi * C_LIGHT / wavelength
        p_diss = 0.0
        budget = []
        for br in loads:
            tag, seg = self._network_port_loc[br.port]
            cur = self._port_current(sc, tag, seg)
            w = 0.5 * load_impedance(br, omega).real * abs(cur) ** 2
            budget.append((f"Load {br.port}", w))
            p_diss += w
        p_wire = self._wire_loss_from_currents(sc, wavelength)
        if p_wire > 0.0:
            budget.append(("wire loss (I²R)", p_wire))
            p_diss += p_wire
        if not budget or p_in <= 0.0:
            return 1.0, p_in, []
        return max(0.0, min(1.0, 1.0 - p_diss / p_in)), p_in, budget

    def _wire_loss_from_currents(self, sc, wavelength, c_light_mhz_m=None):
        """Ohmic wire loss ½·Σ|I_seg|²·R'·l_seg in watts, integrated from
        the excited structure currents (issue #317). NEC solves the global
        LD 5 loading internally but exposes no structure-dissipation
        readout, so re-integrate it from the same segment currents the
        loss card shaped. R' is the exact solid-round-conductor internal
        resistance — the same law NEC's zint (Kelvin ber/bei) implements —
        so this tracks NEC's own accounting to well under a percent.

        `c_light_mhz_m` is the c `wavelength` was made with (AK#2323: the
        multiport route's is the design's); None is SI, the expression an SI
        design has always used."""
        sigma = (
            self._wire_spec.conductivity
            if self._wire_spec is not None
            else WIRE_CONDUCTIVITY
        )
        if sigma is None:
            return 0.0
        omega = (
            2.0 * np.pi * C_LIGHT / wavelength
            if c_light_mhz_m is None
            else 2.0 * np.pi * c_light_mhz_m * 1e6 / wavelength
        )
        r_per_m = float(
            np.real(wire_internal_impedance(omega, self._wire_radius, sigma))
        )
        all_tags = np.asarray(sc.get_current_segment_tag())
        all_cur = np.asarray(sc.get_current())
        p = 0.0
        for tag_idx, t in enumerate(self.tups, start=1):
            p0, p1, n_seg = np.asarray(t[0], float), np.asarray(t[1], float), t[2]
            seg_len = float(np.linalg.norm(p1 - p0)) / n_seg
            cur = all_cur[all_tags == tag_idx]
            p += 0.5 * r_per_m * seg_len * float(np.sum(np.abs(cur) ** 2))
        return p

    def _compute_y_matrix(self, wavelength):
        """Multiport short-circuit Y at the real ports, via one NEC solve per
        port: drive that port's gap at 1 V (the other named ports stay
        continuous = shorted) and read the resulting current at every port —
        column j of Y. The geometry's interaction matrix is refactored once
        per solve; small antennas make the N solves cheap.

        Sign convention (issue #580): each named wire is its own GW card
        emitted in its authored p0→p1 direction, and NEC's EX drive and
        current readout follow the segment (= card) direction — so this Y is
        natively in the authored-direction port convention that
        MomwireEngine normalizes to via its walk-direction signs."""
        freq = _multiport.frequency(self, wavelength)
        names = self._real_port_names
        n = len(names)
        Y = np.zeros((n, n), dtype=np.complex128)
        for j, drv in enumerate(names):
            c, loc = self._make_real_context()
            tag = loc[self._port_wire_of[drv]][0]
            for seg, w in self._port_drive_points[drv]:
                c.ex_card(0, tag, seg, 0, w, 0.0, 0, 0, 0, 0)
            c.fr_card(0, 1, freq, 0)
            c.xq_card(0)
            sc = c.get_structure_currents(0)
            for i, name in enumerate(names):
                tag_i = loc[self._port_wire_of[name]][0]
                Y[i, j] = sum(
                    w * self._port_current(sc, tag_i, seg)
                    for seg, w in self._port_drive_points[name]
                )
            del c
        return Y

    def _excited_real_context(self, wavelength, Y=None):
        """Fresh real-geometry context driven at the network-resolved real-
        port voltages (each real port a delta-gap at its resolved V), so
        far-field / current readouts reflect the network. fr_card is left to
        the caller. `Y` saves the N port solves when the caller has it."""
        if Y is None:
            Y = self._compute_y_matrix(wavelength)
        V = self._reducer.resolve_voltages(self._reducer.apply_branches(Y, wavelength))
        c, loc = self._make_real_context()
        for i, name in enumerate(self._real_port_names):
            tag = loc[self._port_wire_of[name]][0]
            v = complex(V[i])
            for seg, w in self._port_drive_points[name]:
                c.ex_card(0, tag, seg, 0, (w * v).real, (w * v).imag, 0, 0, 0, 0)
        return c

    def _warn_if_somm_low_wires(self, wavelength):
        """nec2++'s Sommerfeld (gn 2) solve was unreliable for conductors
        that run NEAR the ground plane (issue #448) before pynec-accel
        1.7.6; warn users of older installs.

        Root cause (fixed by stevenmburns/necpp#5, shipped in pynec-accel
        1.7.6): the INTRP interpolation cache extrapolated stale cell
        coefficients across grid-region crossings, corrupting exactly the
        source–observer pairs that straddle the r = 0.2λ near-field-grid
        boundary. Measured before the fix (momwire's golden-capture
        controls, 2026-07-06, and the wild-corpus triage, 2026-07-20): on
        identical geometry PyNEC's gn 2 agreed with nec2c/nec2dxs/momwire
        to well under 1% for structure 0.1λ and higher, and for plain
        ground-connected verticals (the z = 0 junction NEC handles
        specially) — but low radial fields, low-hanging open ends
        (half-squares, bobtails, slopers), and long low horizontal runs
        (beverages) hit the erratic regime: gn 0 results on the same deck
        stayed faithful while gn 2 landed ~7–8× off in the real part
        (e.g. 9.5 − 70.9j vs the three-way-agreed 32.1 − 3.5j on a
        300 MHz monopole with radials at 0.002λ). The risk predicate —
        a near-ground endpoint on a component not connected to z = 0, OR
        any low horizontal run — covered all 19 wild-corpus decks where
        PyNEC broke against an agreeing nec2c+momwire pair, and exempts
        plain grounded verticals. With 1.7.6 installed the whole class
        re-scores clean (dΓ ≤ 0.0035 on the 19-deck calibration set) and
        no warning fires. Warns once per engine instance.
        """
        if not self.warns_somm_low_wires:
            return
        if self._somm_lowz_warned or not (
            isinstance(self.ground, tuple) and self.ground[0] == "finite"
        ):
            return
        if _pynec_somm_fixed():
            return
        if _somm_low_wire_risk(self.tups, wavelength):
            self._somm_lowz_warned = True
            warnings.warn(
                "This PyNEC/nec2++ build's Sommerfeld ground (gn 2) is "
                "unreliable for conductors running within 0.1 wavelength "
                "of the ground plane (low radials, low open ends, low "
                "horizontal runs — antennaknobs #448): results in this "
                "configuration are erratic even when they look plausible. "
                "Upgrade to pynec-accel >= 1.7.6 for the fix, or use a "
                "momwire engine (or nec2c) as the reference here, or the "
                "'finite-fast' reflection-coefficient ground for "
                "comparisons.",
                RuntimeWarning,
                stacklevel=3,
            )

    def _refuse_export_only(self):
        """An engine built with ``_export_current_sources`` carries no
        excitation for its current-driven ports (AK#1597) — NEC's EX drives
        volts, and the forced current lives in gyrator CARDS the writer emits,
        not in this context. Solving it would answer for an undriven antenna
        and look perfectly healthy doing it, so the answer is refused rather
        than returned."""
        if self._export_current_sources:
            raise NotImplementedError(
                f"this {self.engine_label}Engine was built for `nec_export` only "
                "(_export_current_sources): its baked context has no "
                "excitation for the DrivenCurrent ports, so any result would "
                "be for an undriven antenna. Build it without that flag to "
                "solve — the reducer path serves current sources."
            )

    def _count_runs(self, freqs=0, patterns=0):
        """Record ``freqs`` frequency runs and ``patterns`` RP runs just made
        on ``self.c``; return the result indices the first of them got.

        PyNEC numbers results per context, across every run made on it: each
        frequency an XQ solves adds one input-parameter and one structure-
        current set, and each RP one pattern. A reader that indexed from 0
        read the FIRST run's rows on an engine solved twice (AK#2342: a second
        sweep answered with the first sweep's impedances). The count is kept,
        not probed (a binding need not answer past the end), and restarts on a
        new context: every context ``self.c`` names starts with no run
        (`_excited_real_context` leaves FR to its caller), and every run on it
        that this engine reads back is made here. (The web pattern endpoint
        excites a fresh engine's context itself and reads its own index 0.)
        """
        ctx, n_freq, n_rp = self.__dict__.get("_run_counts", (None, 0, 0))
        if ctx is not self.c:
            n_freq = n_rp = 0
        self._run_counts = (self.c, n_freq + freqs, n_rp + patterns)
        return n_freq, n_rp

    def _set_freq_and_execute(self):
        self._refuse_export_only()
        self._warn_if_somm_low_wires(C_LIGHT / (self.builder.freq * 1e6))
        self.c.fr_card(0, 1, self.builder.freq, 0)
        self.c.xq_card(0)
        self._last_run = self._count_runs(freqs=1)[0]

    def _input_parameters_at(self, freq_index):
        """NEC's ANTENNA INPUT PARAMETERS block for one frequency: one row
        per voltage source, in ex_card order (aligned with
        `excitation_pairs`; verified by tag below).

        NEC corrects the source-segment current for any network (nt_card /
        tl_card) attached to the same segment — nec2c's network.c adds the
        network-port current to the wire current before forming V/I — so
        these rows are true driving-point quantities. The raw structure
        current at the segment is only the wire share of the gap current;
        dividing V by it misreported Z (and source power) whenever a branch
        terminated on the driven segment. See
        docs/plan-network-impedance-readout.md (issue #283)."""
        ipt = self.c.get_input_parameters(freq_index)
        tags = [int(t) for t in ipt.get_tag()]
        expected = [tag for tag, _seg, _v in self.excitation_pairs]
        if tags != expected:
            raise RuntimeError(
                f"ANTENNA INPUT PARAMETERS rows (tags {tags}) don't line up "
                f"with the emitted ex_cards (tags {expected})"
            )
        return ipt

    def _impedances_at(self, freq_index, sum_currents=False):
        zs = [complex(z) for z in self._input_parameters_at(freq_index).get_impedance()]

        if sum_currents:
            zs = [1 / sum(1 / z for z in zs)]

        return zs

    def impedance(self, sum_currents=False):
        if self._use_reducer:
            wl = _multiport.wavelength(self, self.builder.freq)
            self._warn_if_somm_low_wires(wl)
            return self._reducer.driven_impedance(self._compute_y_matrix(wl), wl)
        self._set_freq_and_execute()
        return self._impedances_at(self._last_run, sum_currents=sum_currents)

    def impedance_sweep(self, freqs, sum_currents=False):
        freqs = np.asarray(freqs, dtype=float)
        if freqs.ndim != 1 or freqs.size == 0:
            raise ValueError("freqs must be a 1-D non-empty array")
        # Shortest wavelength in the sweep flags the most wires — check once.
        self._warn_if_somm_low_wires(C_LIGHT / (float(freqs.max()) * 1e6))
        if self._use_reducer:
            zs = np.empty((freqs.size, self._reducer.n_driven), dtype=np.complex128)
            for k, f in enumerate(freqs):
                wl = _multiport.wavelength(self, f)
                # One singular sample must not cost the sweep (issue #647).
                z = poison_singular_sample(
                    self._reducer.driven_impedance,
                    self._compute_y_matrix(wl),
                    wl,
                    where=f" at {f:.6g} MHz",
                )
                zs[k] = np.nan if z is None else z
            return zs
        if freqs.size == 1:
            del_freq = 0.0
        else:
            steps = np.diff(freqs)
            del_freq = float(steps[0])
            if not np.allclose(steps, del_freq):
                raise ValueError(
                    "PyNECEngine.impedance_sweep requires evenly spaced freqs"
                )
        self.c.fr_card(0, freqs.size, float(freqs[0]), del_freq)
        self.c.xq_card(0)
        base = self._count_runs(freqs=freqs.size)[0]
        return np.array(
            [
                self._impedances_at(base + i, sum_currents=sum_currents)
                for i in range(freqs.size)
            ]
        )

    def current_distribution(self):
        """Per-tuple knot positions + complex currents. Each build_wires()
        tuple becomes one wire entry with n_seg+1 knot positions; interior
        knots are the average of the two adjacent NEC segment-centre
        currents. Boundary knots are zeroed at genuine free ends (open-wire
        BC) but carry the adjacent segment-centre current at junctions, where
        the current is physically continuous through the shared endpoint, and
        at an end on the ground plane, which `_ge_flag` bonds to it (issue
        #1638: a vertical's base read 0 A)."""
        wl = (
            _multiport.wavelength(self, self.builder.freq)
            if self._use_reducer
            else C_LIGHT / (self.builder.freq * 1e6)
        )
        if self._use_reducer:
            self.c = self._excited_real_context(wl)
        self._set_freq_and_execute()
        sc = self.c.get_structure_currents(self._last_run)
        (
            self._excited_efficiency,
            self._excited_p_in,
            self._excited_power_budget,
        ) = self._radiation_efficiency(sc, wl)
        return self._knot_currents(list(sc.get_current_segment_tag()), sc.get_current())

    def _knot_currents(self, all_tags, all_cur):
        """`current_distribution`'s wires from NEC's segment-centre currents
        ``all_cur``, ``all_tags`` naming each one's GW tag in segment order.

        A wire end shared with another tuple is a junction (current
        continuous through it); an unshared end is a free end (I -> 0).
        Without this, a 1-segment feed stub — both ends junctions — would
        render zero current along its whole length even though it sits at a
        current maximum, opening a visible gap at the feed."""

        def _key(p):
            return tuple(np.round(np.asarray(p, dtype=float), 6))

        endpoint_count: dict = {}
        for t in self.tups:
            for p in (t[0], t[1]):
                endpoint_count[_key(p)] = endpoint_count.get(_key(p), 0) + 1
        bonded = self.ground not in (None, "free")

        def _joined(p):
            return endpoint_count.get(_key(p), 0) >= 2 or (
                bonded and float(p[2]) == 0.0
            )

        out = []
        for tag_idx, t in enumerate(self.tups, start=1):
            p0, p1, n_seg = t[0], t[1], t[2]
            seg_idxs = [i for i, t in enumerate(all_tags) if t == tag_idx]
            cur_per_seg = np.array([all_cur[i] for i in seg_idxs], dtype=np.complex128)
            knots = np.linspace(p0, p1, n_seg + 1)
            knot_cur = np.zeros(n_seg + 1, dtype=np.complex128)
            if n_seg >= 2:
                knot_cur[1:-1] = 0.5 * (cur_per_seg[:-1] + cur_per_seg[1:])
            if cur_per_seg.shape[0] >= 1:
                if _joined(p0):
                    knot_cur[0] = cur_per_seg[0]
                if _joined(p1):
                    knot_cur[-1] = cur_per_seg[-1]
            out.append(
                WireCurrents(
                    knot_positions=knots,
                    knot_currents=knot_cur,
                )
            )
        return self._authored_currents(out)

    def far_field(self, *, n_theta=90, n_phi=360, del_theta=1, del_phi=1):
        p_source = None
        if self._use_reducer:
            self.c, p_source = self._excited_for_pattern(
                _multiport.wavelength(self, self.builder.freq)
            )
        self._set_freq_and_execute()
        ff = self._collect_pattern(
            n_theta=n_theta, n_phi=n_phi, del_theta=del_theta, del_phi=del_phi
        )
        shift_db = self._source_gain_shift_db(p_source)
        if shift_db == 0.0:
            return ff
        return FarField(
            rings=[[_shift_gain(g, shift_db) for g in ring] for ring in ff.rings],
            max_gain=_shift_gain(ff.max_gain, shift_db),
            min_gain=_shift_gain(ff.min_gain, shift_db),
            thetas=ff.thetas,
            phis=ff.phis,
        )

    def _excited_for_pattern(self, wavelength):
        """``(context, p_source)`` on the multiport-Y route: the excited real
        context, and the power the network's SOURCES deliver, from one Y."""
        Y = self._compute_y_matrix(wavelength)
        p_source = float(self._reducer.excited_state(Y, wavelength)[2])
        return self._excited_real_context(wavelength, Y), p_source

    def _source_gain_shift_db(self, p_source):
        """10·log10(P_structure / P_source), the shift turning NEC's gain per
        STRUCTURE watt into gain per SOURCE watt (AK#1637); 0.0 on the native
        route (`p_source` None), where NEC's input power already is that.

        NEC normalises gain by the power into the structure, the sum over its
        EX cards. On the multiport-Y route the network sits between the
        sources and those cards, and a lossy one burns its share first, so the
        unscaled pattern is high by the network's loss (1.64 dB on
        `dipoles.invvee_coax_station`). `self.c` must already be solved."""
        if p_source is None:
            return 0.0
        p_struct = float(sum(self.c.get_input_parameters(0).get_power()))
        if p_source <= 0.0 or p_struct <= 0.0:
            raise ValueError(
                f"cannot normalise the pattern per source watt: structure "
                f"input {p_struct} W, source power {p_source} W"
            )
        return 10.0 * np.log10(p_struct / p_source)

    def _collect_pattern(self, *, n_theta, n_phi, del_theta, del_phi):
        assert 90 % n_theta == 0 and 90 == del_theta * n_theta
        assert 360 % n_phi == 0 and 360 == del_phi * n_phi

        self.c.rp_card(
            self.rp_mode(),
            n_theta,
            n_phi + 1,
            0,
            5,
            0,
            0,
            0,
            0,
            del_theta,
            del_phi,
            0,
            0,
        )

        thetas = np.linspace(0, 90 - del_theta, n_theta)
        phis = np.linspace(0, 360, n_phi + 1)
        rp = self._count_runs(patterns=1)[1]

        rings = [
            [
                self.c.get_gain(rp, theta_index, phi_index)
                for phi_index, _ in enumerate(phis)
            ]
            for theta_index, _ in enumerate(thetas)
        ]

        return FarField(
            rings=rings,
            max_gain=self.c.get_gain_max(rp),
            min_gain=self.c.get_gain_min(rp),
            thetas=thetas,
            phis=phis,
        )
