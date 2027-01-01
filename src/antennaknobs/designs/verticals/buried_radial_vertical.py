"""Ground-mounted quarter-wave vertical over a BURIED radial screen — the
classic 40 m base-fed vertical, modelled with the radials where they
actually are: in the dirt (momwire#524 phase 2, the crossing serve).

Every other vertical in this catalog either stands on an idealised ground
plane or lifts its radials into the air, because a wire that CROSSES the
air/soil interface is the hard case: the current is continuous through the
node, but the Green's function is not. momwire's crossing serve solves that
node directly, so this design is the one that models what a real ham
actually builds — a radiator bonded at the feedpoint to radials lying a
spade's depth down.

    z = +height    T          radiator, ~lambda/4, base-fed
                   |
    z = 0          N          THE NODE — the crossing junction
                   |          (rise, `depth` long)
    z = -depth  ---H---       buried hub; `n_radials` radials fan out
                 /   \\        horizontally at `depth`, free at their tips

GEOMETRY CONVENTIONS, and why every one of them is load-bearing. The
crossing serve's scope is narrow, and a deck outside it is REFUSED by name
rather than silently approximated:

  * Every segment is purely horizontal or purely vertical. The radial-to-
    rise transition is a right-angle bend at the hub, never a slant: a
    tilted segment would carry current across the interface at an angle
    the corner regularization has no measured convention for.
  * ONE wire radius across the whole deck (so no per-wire ``spec``, and
    no ``build_wire_material`` override) — the corner's rho_eff =
    sqrt(rho^2 + a^2) regularization is defined for a single radius.
  * Exactly ONE crossing junction, the node at z = 0, with exactly ONE
    above member (the radiator) and ONE below member (the rise) — the
    simplest shape the crossing serve has. A second above member is an
    above-tent x above-tent corner, which is refused.
  * The radial tips stay free — nothing else touches or crosses z = 0.

``n_radials`` GOES DOWN TO 1. It used to floor at 2, and the reason was
never physics: antennaknobs derived momwire's junction list from
wire-endpoint degree, so a single shared rise left the node at degree 2, the
polyline walk threaded straight through it, and momwire received one polyline
crossing the interface mid-span — the refusal. Issue #1109 ends a polyline at
every wire end lying in the ground plane, so the node is a declared junction
at any radial count. The upper bound of 4 is the fan widening's own
adjudicated bank.

THE SCREEN IS ONE RISE TO A BURIED HUB (issue #1108). Radials meet at
(0, 0, -depth), and a single graded rise carries their combined current to
the node. That is a conductor someone actually builds, and it is the spelling
every engine here can take: NEC-5 accepts it (it refuses coincident wires),
razor's tent basis sees one column rather than N identical ones
(momwire#846), and momwire's crossing serve reads the node as a 1-above x
1-below junction.

The pre-#1108 spelling — N COINCIDENT rises, one per radial — survives as the
``bundle`` variant. It is the SAME CONDUCTOR as the hub, spelled with
duplicates: every rise runs from the one hub junction to the one node, so the
N rises are exact copies of the hub's single rise. Converged in quadrature
the two agree to 5.2e-06 ohm (TWO SPELLINGS, below), and a momwire that
carries the duplicate-wire merge (momwire#1042, as narrowed by momwire#1333)
merges the copies and solves the variant as the hub. The pinned momwire
carries #1042 (from 0.72.0), so the variant solves as the hub
(tests/test_bundle_is_the_hub_1042.py). Every number this design
banked before 2026-09-03 was measured on the bundle and is attributed to it
below.

FEED. The house eps-gap idiom, verbatim: a short driven wire at the foot
of the radiator with the radiator stacked on top. That is the physically
right place — a ground-mounted vertical IS fed at its base — and it
survives the crossing scope, because the gap's upper node is degree 2 and
merges into the radiator's polyline instead of becoming a second above-side
junction. Do NOT reach for ``ex=`` on the full-length radiator as a way to
avoid a stub: a whole-wire excitation lands at that wire's MIDPOINT, which
would silently model a mid-element shunt tap (a different, much higher-Z
antenna) rather than a base feed. The gap is a fixed three segments, not the
density's one (AK#1816): see the comment at the feed in `build_wires`. Every
figure below dated before 2026-10-04 was measured on the one-segment gap; the
change moves bs2 by 0.013 ohm at the defaults and at most 0.22 ohm at the knob
corners, the same offset at every density (scratch/1816-brv-gap).

REQUIRES A FINITE GROUND. Buried conductors only exist under a Sommerfeld
half-space, which antennaknobs chooses at SOLVE time, not in the design:
pass ``--ground finite:13,0.005`` (or another eps_r/sigma pair). Under
``free`` or ``pec`` the radials are just wires in the air or shorted to
the image plane, and the answer is meaningless. Expect a long momwire
solve (the mixed-medium fill takes seconds warm, minutes cold); a local
NEC-5 (``--engine nec5``, needs ``$NEC5_EXE``) solves its convention in
under a second.

THREE SPELLINGS, AND WHAT EACH ENGINE DOES WITH THEM. The screen can be
spelled three ways. The hub and the stake are different structures; the
bundle is the hub with its rise written N times:

  * The DEFAULT (connected, hub) convention above: N radials to a buried hub,
    ONE rise to the node, junction-joined to the monopole at z = 0 — the
    crossing junction. **Every engine here takes the geometry.** momwire's
    B-spline serves it (the #524 phase-2 crossing serve), NEC-5 builds the
    same conductor (issue #1108; the graded wires reach it as consecutive GW
    cards, issue #1110), and razor2p constructs it and REFUSES it by name:
    by decision (2026-09-03, momwire#813/#814) razor2p is the above-ground
    twin of licensed NEC-5 and B-spline is the buried and contact engine —
    the underground reference is measurement (Brown-Lewis-Epstein 1937,
    momwire#838), not the binary. On that shared geometry momwire and NEC-5
    agree to a fraction of an ohm — see below.
  * The ``bundle`` variant: the pre-#1108 connected spelling, N coincident
    rises sharing the hub junction and the node. Solved wire for wire, as a
    momwire without #1042 does, only momwire's B-spline crossing serve takes
    it — the NEC-5 binary silently prints garbage for coincident wires
    (measured on this design: 3271-3374j ohm with a 2e+25 % radiated power)
    and razor's tent basis gets N identical columns and a singular matrix
    (momwire#846). A momwire with #1042 merges the duplicate rises (a
    ``DuplicateWire`` advisory) and solves the hub: the merged bundle equals
    the hub to ~2.5e-11 ohm, not bit for bit only because the wire order
    differs. It is kept because every number banked here before 2026-09-03
    belongs to it.
  * The ``detached`` variant: the STAKE convention — the monopole stands
    its end in the ground plane (ground contact) and the N radials lie at
    ``depth``, joined to each other at a common centre point but touching
    neither the surface nor the monopole. No rises, no crossing node. This
    is the momwire#567 anchor-class geometry, and NO engine here serves it
    (antennaknobs#1025, momwire#929). momwire refuses it by name — its
    contact image fiction has no conductor for the spreading soil current
    a buried observer sees (momwire#567), and the refusal points back at
    the connected spelling it does serve. NEC-5 has no documented spelling
    for it either: a deck with buried wires must ride the burial ground
    flag, and under that flag a conductor that stops on the interface has
    no basis function at the node, so the monopole reads open-circuited
    (598.320 - 54434.000j ohm on this deck); the other flag is documented
    as unusable with buried wires. The 90.051 - 70.731j ohm this file once
    quoted as "NEC-5 serving the anchor natively" was a print under the
    transposed ground card (the wrapper's own #1025 defect), and the
    antennaknobs NEC-5 wrapper now refuses the deck rather than repeat it.

Solved wire for wire, the ``bundle`` spelling has exactly one engine
(momwire's B-spline crossing serve; the sinusoidal-Galerkin basis refuses
coincident members by name, momwire#1003); merged by momwire#1042 it is the
hub. The ``detached`` spelling has no engine. The DEFAULT has all of them —
that is what issue #1108 bought — and the spellings were never why the
engines disagreed anyway. Measured on the licensed NEC-5 binary at this
design's default knobs over eps_r 13 / sigma 0.005, with the DOCUMENTED
below-ground card (antennaknobs#1025, 2026-09-05; momwire#931): NEC-5 reads
77.805 + 44.468j ohm with the radials CONNECTED to the base through one
15 cm rise — this design's DEFAULT geometry — against momwire's
78.132 + 46.338j ohm on the same deck (momwire v0.54.0): 0.33 ohm in R at
this mesh. Carried to convergence on both sides (NEC-5 by Richardson
extrapolation over a uniform mesh ladder) they read 78.080 + 45.974j and
78.154 + 46.445j, 0.07 + 0.47j ohm apart
(scratch/956-derivation/DERIVATION-WTERMS.md).

Before momwire#956 momwire read 75.848 + 40.452j here, and this paragraph
called the ~2 + 4j ohm distance the two engines' interface-node models,
because it did not change with radial count or radial length (momwire#931).
It was momwire's crossing kernel carrying a W-family term the field form
does not have. The term accumulates along the buried vertical conductor —
the rise — which is why radial count and length could not move it.
An earlier version still quoted NEC-5 at 49.78 + 20.95j connected and
50.11 + 21.46j detached, "the same answer either way", and built a
32.5 ohm node-model gap on it. Those prints were the transposed ground
card; under the documented one the connected deck moved by 28 ohm and the
detached one stopped being a number. Both engines run the SAME deck, which
is what makes the comparison meaningful — and they agree to a fraction of
an ohm.

The measurement decides whose radial-count law is physical. Brown,
Lewis and Epstein (Proc. IRE, June 1937, Fig. 36; buried radials at
3 MHz) measured base resistance falling from >= 50 ohm at 2 radials to
24 ohm at 113; N6LF (QEX, 2009) measured 137 / 86 / 56 / 43 / 40 ohm
at 4 / 8 / 16 / 32 / 64 surface radials. On BLE's exact geometry, under
the documented card, BOTH engines have the measured shape — steep below
N = 15, flat past 30. The ohm-level placement against the figure (momwire
within 1.4 ohm at every rung, NEC-5 2-4 ohm above it; the validation page
carries the table) was measured before momwire#956 raised momwire's R on
this class by about 2 ohm, and has not been re-measured since. Quote
momwire's number as the connected answer, with NEC-5's beside it as the
independent reading; there is no NEC-5 ``detached`` print to quote at all.

Read QUADRATURE below before quoting the momwire number. The momwire side
of the gap has been quoted at four sizes here as the quadrature, the
spelling and the kernel changed ("~35 ohm" was the bundle at n_qp_pair = 4,
"~30 ohm" the bundle at 8, "32.5 ohm" the hub at 32 against the
transposed-card NEC-5 print, "~2 ohm" the hub before momwire#956); the
figures above are the hub at converged quadrature against the
documented-card print, on the deck BOTH engines run.

QUADRATURE — and the spelling change moved this axis more than it moved
the answer. This deck is momwire#760's class: ONE crossing junction at a
lossy-soil interface. That issue long recorded the class as losing its
convergence RATE — "the cross-edge quadrature error falls only as C/q,
FIRST order in n_qp_pair" — and this file was where that claim was
measured. **It does not survive a converged reference.** Both ladders
below are re-referenced to q=256 (they used to be referenced to q=32,
which the old text itself noted was "still moving ~0.25 ohm at 24->32";
an unconverged reference flattens the tail of a ladder). Fixed mesh, this
design's default knobs, eps_r 13 / sigma 0.005 at 7.1 MHz. The hub ladder
is momwire v0.54.0, re-measured 2026-09-12: momwire#956 shifted every rung
by about 2.3 + 5.9j ohm and left the convergence shape as it was. The
bundle ladder is momwire 9eda56f, from before that fix.

The DEFAULT (hub) spelling — the shipped one, and the ladder to quote:

    n_qp_pair   Z                     from q=256    local slope
        4       78.0832 + 45.6683j    0.6759
        8       78.1189 + 46.1711j    0.1718        1.98
       16       78.1293 + 46.3058j    0.0367        2.23
       32       78.1321 + 46.3377j    0.0048        2.95   <- the default today
       64       78.1325 + 46.3425j    0.0001        5.97
                                      fit q^-3.14

The ``bundle`` variant, the RETIRED spelling (pre-#1108). Kept as the
record it is: every headline figure this file carried before 2026-09-03
was measured on it, and none of them belongs to the default.

    n_qp_pair   Z                     from q=256    local slope
        4       75.8604 + 47.4594j    7.0040               <- shipped before momwire 0.45.0
        8       75.8619 + 43.5763j    3.1209        1.17
       16       75.8562 + 41.5914j    1.1360        1.46
       32       75.8525 + 40.7584j    0.3030        2.08
       64       75.8510 + 40.5007j    0.0453        3.09
                                      fit q^-1.78

THE RATE IS NOT FIRST ORDER, and the bundle is where the claim came from.
Its local slope RISES monotonically, 1.17 at q=4->8 to 3.09 by q=64 —
superalgebraic, not the constant slope an unsubtracted singularity pins.
Sampled only at the bottom of the ladder, which is where q=4/8/16 sits and
all anyone could reach before momwire#762 lifted the accelerator's n_qp<=8
ceiling, a bundle reads as C/q. It is a large quadrature CONSTANT on the
worst spelling, not a lost rate; the remedy is order, and momwire#760
closed on this record.

So the reactive-floor caveat this file used to carry is the BUNDLE's, and
it is quadrature error rather than anything structural. The hub at the
shipped n_qp_pair=8 sits 0.17 ohm from its own converged answer, and at
q=32 it is 0.0048 ohm — on the plateau. The bundle needs ~64 to get there.

**The N coincident rises were most of the quadrature problem.** At the
shipped n_qp_pair = 8 the hub sits 0.172 ohm from its own converged answer
where the bundle sat 3.12 — a factor of 18 — and the old "~2.8 ohm reactive
floor on anything quoted from this design" simply does not apply to the
default any more. The error is still almost purely REACTIVE (R is converged
to 0.02 ohm across both ladders) on a design whose entire purpose is tuning,
so the ladder stays here; it is just no longer the dominant term.

TWO SPELLINGS OF ONE STRUCTURE. Solved wire for wire (momwire without
#1042), the hub and the bundle read 3.29 ohm apart at n_qp_pair = 8, and
0.31 ohm at 32. That gap is the bundle's quadrature error, all of it: carried
to converged quadrature it closes to **5.2e-06 ohm**:

    n_qp_pair   |Z_bundle - Z_hub|
       32       0.31 ohm
      128       1.9e-03 ohm
      256       5.2e-06 ohm

It closes because the decks are one conductor: at the default four radials
the 10-wire bundle's rises are 4 copies of the 7-wire hub's one rise, joined at the same two junctions.
A momwire with #1042 merges the copies before it solves, and the merged
bundle equals the hub to ~2.5e-11 ohm. Any claim about how
different the two spellings are has to be made at converged quadrature, or
it is measuring quadrature.

MESH CONVERGENCE — the default mesh IS the converged rung IN MESH, at
fixed quadrature. Mesh convergence at fixed quadrature converges to the
wrong limit (momwire#760: the two axes interact, so a global density sweep
reports converged while the quadrature axis is still moving); this paragraph bounds the mesh axis and no other.
The crossing node carries a slow, measured convergence class in the node
mesh (momwire#674, first order in the node-adjacent segment length).

On the DEFAULT (hub) spelling, measured 2026-09-03 at n_qp_pair = 8:
doubling the far mesh moves the answer **0.050 ohm** (75.8475 + 40.3334j
against 75.8371 + 40.2843j). The graded node panels are fixed by the recipe,
so sweeping the density only refines the FAR mesh — which is the axis that
sweep actually measures.

The history below belongs to the ``bundle`` spelling and was measured at
n_qp_pair = 4, where the quadrature axis it does not carry is 7.00 ohm
against a converged reference — 162x the largest term in it. The original auto-meshed default put ONE segment
on each 15 cm rise (the density floor: 0.15 m against a 40 m quarter-wave)
and sat 29 ohm of reactance off the converged answer on a FALSE PLATEAU:
global density sweeps to 4x moved it < 0.2 ohm with the node mesh frozen by
the floor, then N=126 jumped 20 ohm in one rung. The graded-mesh default
(the `graded_wire` rise + radiator below) is what retired that, at the
h_node = 6.25 mm rung, where the next grading rung moved it 0.019 ohm and a
doubled far mesh 0.043 ohm.
"""

import dataclasses
import math
from types import MappingProxyType

from antennaknobs import AntennaBuilder
from antennaknobs.network import Wire, graded_wire


class Builder(AntennaBuilder):
    default_params = MappingProxyType(
        {
            # 40 m: the band the ground-mounted vertical over buried radials
            # is the standard answer on.
            "freq": 7.1,
            "design_freq": 7.1,
            # NOMINAL SOIL — the mesh's stated assumption about the dirt,
            # not the solve's. `auto_mesh` sizes below-interface wires
            # against the IN-MEDIUM quarter-wave, which is shorter than the
            # free-space one by |n| = |sqrt(eps_r - j*sigma/(omega*eps_0))|
            # (~4.26x here); without a declaration a buried wire meshes
            # against lambda_0 and is under-resolved by exactly that factor
            # (issue #983). These are the constants the numbers quoted in
            # the module docstring were measured over. The half-space the
            # solve actually uses still comes from `--ground` and may
            # differ — the mesh deliberately does not track it, so sweeping
            # or fitting soil never remeshes the geometry.
            "design_eps_r": 13.0,
            "design_sigma": 0.005,
            # Radiator height as a fraction of the design quarter-wave.
            "length_factor": 1.0,
            # Radials, and their length relative to the radiator. The textbook
            # screen uses equal-length radials; the DEFAULT is a truncated 0.6
            # (~21 ft on 40 m).
            #
            # The reason that default was chosen has since LAPSED, and the
            # number is left alone here rather than quietly changed. The
            # original comment read: momwire tabulates the below/below
            # remainder to 2 in-medium wavelengths, so full-size opposite
            # radials span 2.13 lambda_m over eps_r 13 soil and refuse by
            # name. **momwire#847 moved that cap from 2 to 4 lambda_m**, and
            # full-size radials now serve over the nominal soil. Measured
            # 2026-09-03 (issue #1131), radial_factor 1.0 / 1.2 / 1.5 all
            # solve over eps_r 13, sigma 0.005.
            #
            # The cap is still real, and it is a SOIL question rather than a
            # length one. Two opposite tips sit 2*radial_factor*length_factor
            # *(lambda_0/4) apart and must stay inside 4*lambda_m, so the deck
            # serves iff radial_factor*length_factor <= 8/|n|. At 7.1 MHz:
            #
            #   eps_r 13, sigma 0.005  |n| 4.26  ->  <= 1.88   full size SERVES
            #   eps_r 20, sigma 0.03   |n| 8.86  ->  <= 0.90   full size REFUSES
            #   eps_r  5, sigma 0.001  |n| 2.37  ->  <= 3.38   full size SERVES
            #
            # (Boundary verified by solving across it: over eps_r 20 soil,
            # 0.85 serves and 0.95 refuses.) So the knob that has to shrink is
            # the one over dense, conductive ground — where 0.6 is still
            # right — and not the one over average dirt. Whether the default
            # should move is a design call, not a docs one; see #1131.
            "n_radials": 4,
            "radial_factor": 0.6,
            # Burial depth, metres. 0.15 m is a spade's depth, the depth the
            # phase-0/phase-2 anchors were measured at. Keep it shallow: the
            # transmitted-field ladder momwire integrates across the interface
            # is priced for a screen near the surface, and a deep screen walks
            # off the measured envelope.
            "depth": 0.15,
            # Junction convention — see "TWO CONVENTIONS, TWO ENGINES" in the
            # module docstring. "connected" rises the radials to a crossing
            # junction at z = 0 (momwire's serve); "detached" is the stake
            # convention, radials lying at depth touching nothing (NEC-5's
            # serve). A bare string with no enum_options renders no knob:
            # the convention is chosen by the variant picker, not a slider.
            "convention": "connected",
            # SURFACE convention only (momwire#865). The radials do not go
            # under the soil at all: they LIE ON it, which momwire serves as
            # the elevated family at an explicit small height. `None` means
            # "the jacket resting on the ground" — h = b, the insulation's
            # OUTER radius — which is where a real insulated wire's conductor
            # actually sits and is exactly momwire#875's jacketed floor.
            "surface_h_m": None,
            # The wire, for the surface convention. The other conventions run
            # the design's bare default; only the surface one needs a jacket,
            # because on the surface the jacket IS the stand-off.
            "wire_type": None,
            # That jacket's dielectric loss tangent (AK#1997), 0 for none. No knob:
            # the other conventions run a bare wire, and a variant cannot show
            # a knob the default hides.
            "insulation_loss_tangent": 0.0,
            "ui_params": MappingProxyType(
                {
                    # Buried conductors exist only under a Sommerfeld
                    # half-space: the web app auto-selects finite ground +
                    # the Sommerfeld method on load (with a notice) instead
                    # of letting the refl-coef default hit the refusal wall.
                    "ground_requirement": "sommerfeld",
                    # Radials spread in x/y around a vertical radiator and a
                    # buried hub — no single 2D projection shows the whole
                    # structure, so iso.
                    "default_view": "iso",
                    "n_radials": {"min": 1, "max": 4, "step": 1},
                    "depth": {"min": 0.05, "max": 0.5, "unit": "m"},
                    "length_factor": {"min": 0.8, "max": 1.2},
                    "radial_factor": {"min": 0.3, "max": 1.5},
                    "insulation_loss_tangent": {"hidden": True},
                }
            ),
        }
    )

    # The stake convention (momwire#567 anchor class): same knobs, no rise
    # wires — the monopole stands its end in the plane, the radials lie at
    # depth. No engine here serves it; see the module docstring.
    detached_params = MappingProxyType({"convention": "detached"})

    # The pre-#1108 connected spelling: N coincident rises, one per radial,
    # all from the one hub junction to the node, so each is an exact copy of
    # the default's single rise. Kept because every number banked on this
    # design before 2026-09-03 was measured on it. Solved wire for wire,
    # NEC-5 refuses it (coincident wires), razor's tent basis is singular on
    # it (momwire#846) and momwire's B-spline crossing serve takes it; a
    # momwire with the duplicate-wire merge (momwire#1042) solves it as the
    # hub.
    bundle_params = MappingProxyType({"convention": "bundle"})

    # The SURFACE convention (momwire#865): radials lying ON the ground, the
    # way most amateurs actually build a screen, rather than plowed under it.
    #
    # momwire refuses a wire IN the plane and always will — a conductor on the
    # interface is not a physical configuration. What a surface radial IS, is
    # the ELEVATED family at the conductor's own centre height, and for an
    # insulated wire lying on soil that height is b, the jacket's outer
    # radius: the jacket rests on the ground and the copper sits a jacket
    # thickness above it.
    #
    # 18 AWG PVC is the default because both of momwire's floors agree there:
    # b/a = 2.05, so h = b sits at h/a = 2.05, just above the BARE bound of 2a.
    #
    # 18/22/28 AWG PVC clear that bare bound (b/a 2.05 / 2.49 / 3.12), but
    # the heavier 16/14/12 AWG PVC entries do not (b/a 1.86 / 1.78 / 1.66):
    # a thick conductor carries a proportionally thinner jacket. Those are
    # served by momwire#875's jacketed relaxation, which is therefore
    # load-bearing for this variant, and the surface-radial tests pin that
    # they still solve.
    # antennaknobs#1144 built the channel this note was standing in for, so
    # the closing sentence — that the app does not surface solver advisories —
    # became false and is replaced by a pointer to the live one.
    #
    # The class figures STAY. A first pass here deleted them as duplicated by
    # momwire's advisory; they are not. The advisory quotes |dR/dh| (about
    # 50 ohm/mm at N = 4, 4 at N >= 16); these are the swing for +-1 mm at the
    # same two densities. Similar-looking, different quantities, and the
    # static one is the question a user actually asks about grass.
    _SURFACE_NOTE = (
        "Radials lying ON the ground. The height IS the model here: the "
        "conductor sits one jacket thickness above the soil, and the answer "
        "is a strong function of that stand-off. A millimetre of grass is "
        "worth about 41 \u03a9 at 4 radials and about 10 \u03a9 at 16 "
        "(momwire#865), so with a sparse screen treat the impedance as "
        "INDICATIVE RATHER THAN PREDICTIVE \u2014 the same wire laid in "
        "deeper grass is a measurably different antenna. At 16 radials and "
        "above the class is quotable. The solver raises its own per-solve "
        "advisory for this, carrying the deck's actual h and h/a; it appears "
        "below (antennaknobs#1144)."
    )

    surface_params = MappingProxyType(
        {
            "convention": "surface",
            "wire_type": "18-awg-pvc",
            "ui_params": MappingProxyType(
                {**default_params["ui_params"], "notes": _SURFACE_NOTE}
            ),
        }
    )

    def build_wires(self):
        eps = 0.05

        height = 0.25 * self.design_wavelength * self.length_factor
        radial = height * self.radial_factor
        depth = self.depth
        n_radials = max(1, round(self.n_radials))
        detached = self.convention == "detached"
        bundle = self.convention == "bundle"
        surface = self.convention == "surface"

        if surface:
            return self._surface_wires(height, radial, n_radials)

        node = (0.0, 0.0, 0.0)
        hub = (0.0, 0.0, -depth)

        tups = []
        for i in range(n_radials):
            theta = 2 * math.pi / n_radials * i
            c, s = math.cos(theta), math.sin(theta)
            # Snap the on-axis components to exact zeros: wires are joined
            # only where endpoint coordinates match, and every radial must
            # land on the SAME hub point for the screen to be one node.
            x = radial * (0.0 if abs(c) < 1e-15 else c)
            y = radial * (0.0 if abs(s) < 1e-15 else s)

            # HUB FIRST, deliberately. The polyline walk starts new walks
            # at boundary nodes in registration order; a tip-first FIRST
            # radial registers its tip as node 0 and gets walked tip->hub
            # while the siblings walk hub->tip — and mesh interpolation is
            # not direction-symmetric in the last bits, so the screen's
            # fourfold mirror breaks and the crossing fill's exact-triple
            # memo loses its ~4x dedup (momwire#688's census measured the
            # miss on this very deck). Hub-first makes every radial leave
            # the hub, so the +/-x and +/-y meshes are exact negations.
            tups.append(Wire(hub, (x, y, -depth)))
            if bundle:
                # The `bundle` variant's per-radial rise, coincident with
                # every other radial's by construction — the pre-#1108
                # default, kept because every number banked before
                # 2026-09-03 was measured on it. The
                # DEFAULT now puts one shared rise below this loop, and the
                # detached variant has no rise at all.
                #
                # The rise is GRADED toward the node (momwire#674's
                # recipe, promoted to the `graded_wire` spelling by this
                # design's default-mesh fix and validated to 1 m depth by
                # the #692 deep-deck ladder): geometric panels toward
                # (0,0,0), node segment 6.25 mm at every depth. A plain
                # auto-meshed rise is pinned to ONE segment by the
                # density floor (0.15 m against a 40 m quarter-wave),
                # which froze the crossing node's convergence class into
                # the default answer — measured 29 Ω of reactance on
                # this design, a false plateau a uniform density sweep
                # cannot escape below ~5× density (and then only via a
                # 20 Ω single-rung jump). The graded spelling stays ONE
                # wire and ONE polyline — hand-split wires on the
                # coincident bundle mint spurious 8-member junctions at
                # every shared split point.
                tups.append(graded_wire(hub, node, toward="p1"))

        if not detached and not bundle:
            # THE HUB SPELLING (issue #1108), and the default connected
            # convention: ONE rise from the buried hub to the node. Graded
            # toward the node on the same momwire#674 recipe the bundle's
            # rises used.
            #
            # A single rise leaves the node at degree 2 — one rise below, the
            # feed gap above — which the polyline walk used to thread THROUGH,
            # handing momwire one polyline crossing the interface mid-span
            # (the refusal). `MomwireEngine` now ends a polyline at every wire
            # end lying in the plane (issue #1109), so the node is a declared
            # junction with no bundle needed, and the screen is a conductor
            # someone actually builds: NEC-5 takes it, and razor's tent basis
            # no longer sees N identical columns (momwire#846).
            tups.append(graded_wire(hub, node, toward="p1"))

        # Driven gap at the radiator foot; the radiator stacks on top of it.
        # In the detached variant the gap's lower end stands in the plane as
        # a legal ground CONTACT end, touching nothing below.
        #
        # THREE SEGMENTS beside the graded panels (AK#1816), a FIXED count.
        # Auto-meshed, the 5 cm wire is one 50 mm segment between the rise's
        # and the radiator's 6.25 mm node segments, an 8:1 step the
        # NEC-2/NEC-4.2 basis handles badly: NEC-4.2 read 3.8 % from NEC-5
        # on the refined deck, and 0.7 % with three 16.7 mm segments (2.7:1).
        # The momwire bases barely notice (bs2 +0.012 ohm, razor2p and
        # NEC-5 +0.03 ohm, scratch/1816-brv-gap). Fixed rather than auto, so
        # the feed model does not step as the density moves (AK#1767); the
        # tent bases still coerce it to their even parity (4 x 12.5 mm). The
        # detached variant has no graded panel beside its gap, so it keeps
        # the auto count its NEC-5 print was banked on.
        gap_segs = None if detached else 3
        tups.append(Wire(node, (0.0, 0.0, eps), n_seg=gap_segs, ex=1 + 0j))
        if not detached and height > 1.0:
            # The radiator's node end is graded too (#674: the above
            # arm's interface-adjacent h is the dominant term of the
            # crossing node's convergence class), with the far panel at
            # the design's own segment length. The detached variant keeps
            # the plain radiator: its mesh is banked against the NEC-5
            # print and its contact node is a different (served-by-NEC-5)
            # convention with no crossing junction to grade for.
            tups.append(
                graded_wire(
                    (0.0, 0.0, eps),
                    (0.0, 0.0, height),
                    toward="p0",
                    rest_h=0.25 * self.design_wavelength / self.nominal_nsegs,
                )
            )
        else:
            tups.append(Wire((0.0, 0.0, eps), (0.0, 0.0, height)))

        return tups

    # ------------------------------------------------------------------
    # The SURFACE convention (momwire#865)
    # ------------------------------------------------------------------

    def _surface_wires(self, height, radial, n_radials):
        """Radials lying ON the ground, jacket resting on the soil.

        The radials and the radiator's foot sit together at `h`, so this is
        one elevated deck with no crossing junction and no rise — the
        interface is never pierced. The JACKET IS THE STAND-OFF, which is why
        `h` defaults to the wire's own `b`.
        """
        spec = self.build_wire_material()
        if spec is None or not spec.insulation_radius:
            raise ValueError(
                "the `surface` convention needs an INSULATED wire_type: the "
                "jacket is what holds the conductor off the soil, and a bare "
                "wire lying in the plane is refused by momwire (momwire#865). "
                f"Got wire_type={self.wire_type!r}."
            )
        h = self.surface_h_m if self.surface_h_m else spec.insulation_radius
        # THE JACKET RIDES THE RADIALS ONLY, and the mast has to say so. A
        # wire with no spec of its own does not stay bare: every engine falls
        # back to `build_wire_material()`, which resolves this variant's
        # jacketed `wire_type`, so a spec-less mast and feed gap were
        # jacketed like the radials on momwire and on every NEC deck. They
        # get the same conductor with the jacket removed. A jacketed mast is
        # not the antenna anyone builds and is worth ~15-30 ohm of spurious
        # reactance, the trap that sent momwire#874's first reading the wrong
        # way.
        bare = dataclasses.replace(
            spec,
            insulation_radius=None,
            insulation_eps_r=None,
            insulation_loss_tangent=None,
        )

        tups = []
        for i in range(n_radials):
            theta = 2 * math.pi / n_radials * i
            c, s = math.cos(theta), math.sin(theta)
            x = radial * (0.0 if abs(c) < 1e-15 else c)
            y = radial * (0.0 if abs(s) < 1e-15 else s)
            # Foot-first, for the same reason the buried conventions are
            # hub-first: every radial must leave the shared node so the
            # screen's mirror symmetry survives the polyline walk.
            tups.append(Wire((0.0, 0.0, h), (x, y, h), spec=spec))

        tups.append(Wire((0.0, 0.0, h), (0.0, 0.0, h + 0.05), ex=1 + 0j, spec=bare))
        tups.append(Wire((0.0, 0.0, h + 0.05), (0.0, 0.0, h + height), spec=bare))
        return tups
