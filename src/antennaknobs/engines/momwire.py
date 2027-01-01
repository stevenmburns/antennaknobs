"""momwire-backed SimulationEngine. Impedance via a momwire solver class
(BSplineSolver by default); far-field/directivity ported from
momwire/web/server.py:_compute_directivity_norm.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import math
import logging
import os
import pickle
import threading
import warnings
import weakref
from collections import OrderedDict
from typing import NamedTuple

import numpy as np
import momwire
from momwire import BSplineSolver, RazorSolver

from .. import mw
from .. import advisory_words, in_medium
from ..engine import (
    FarField,
    SimulationEngine,
    WireCurrents,
    placement_note,
    vertex_only_names,
)
from ..fill_report import FillTally, polyline_names, reads_fill_report
from ..geometry import flat_wires_to_polylines
from ..network import (
    PortAtEnd,
    PortAtVertex,
    PortOnWire,
    PortVirtual,
    GradedSegments,
    as_wire,
    validate_named_wires_referenced,
)
from ..terrain import Terrain, specular_cut
from ..wire_catalog import port_at, port_wire
from ._nec_wire import JACKET_LOSS_CATEGORY, jacket_loss_tangent
from ..builder import C_LIGHT_MHZ_M
from ..auto_match import design_freq_mhz as _design_freq_mhz
from ..auto_match import make_reducer
from ..network_reduce import (
    poison_singular_sample,
    tl_admittance_2x2,
)

_logger = logging.getLogger(__name__)


def _parity_for_solver(solver, solver_kwargs):
    """Where each basis wants a mid-wire attachment to land:
      - BSplineSolver degree=1 → tent basis, even (feed straddles 2 segs)
      - BSplineSolver degree=2 → quadratic → odd
      - SinusoidalSolver → odd
      - SinusoidalGalerkinSolver → odd (same basis, Galerkin testing)
      - RazorSolver → even (also a tent basis, like BSplineSolver degree=1 —
        see below)
      - PulseSolver, HarringtonSolver → odd (a pulse row IS a segment)
    Anything else falls through as "any" (no coercion).

    These are not all requirements of the same strength, and momwire#623
    measured the difference. A family that resolves a feed by snapping to its
    own grid is QUANTISED — the port physically moves half a cell when the
    request lands between two, worth 8-24 % of Z on an asymmetric deck. A
    family that excites the arclength it was given is not: `BSplineSolver`
    never snaps at all, and `SinusoidalGalerkinSolver` under
    `feed_model="point"` (momwire#654's default) carries the remainder in
    `feed_xi` and lands within 1e-9 of the no-snap answer either way.

    So for `SinusoidalSolver`, `RazorSolver` and the d=1 tent the coercion is
    a CORRECTNESS requirement, and for `SinusoidalGalerkinSolver` under the
    default feed model it is a strong PREFERENCE — accuracy at the segment
    centre, and the mesh comparability the note below is about. It goes back
    to being a requirement under `feed_model="segment"`, which the web
    adapter exposes as a knob, so this coerces under both and does not read
    the feed model to decide."""
    name = getattr(solver, "__name__", "")
    if name in ("SinusoidalSolver", "SinusoidalGalerkinSolver"):
        # SinusoidalGalerkinSolver subclasses SinusoidalSolver — same three-term
        # basis, so it inherits the odd-segment rule even though its default
        # point gap could honour any arclength. Load-bearing for the whole
        # point of the class: the basis ×
        # testing instrument (momwire#182) only reads cleanly when the two
        # sinusoidal cells differ in exactly ONE thing (the testing), and a
        # parity fall-through to "any" would have them differ in the mesh too.
        return "odd"
    if name in ("BSplineSolver", "HMatrixSolver", "ArrayBlockSolver"):
        # HMatrixSolver and ArrayBlockSolver are BSplineSolver subclasses (same
        # basis), so they share the degree-driven parity. Getting this right
        # matters for cross-solver comparison: a mismatched parity would build
        # a *different* mesh and silently invalidate any A/B against the dense
        # bs2 path.
        degree = (solver_kwargs or {}).get("degree", 2)
        return "even" if int(degree) == 1 else "odd"
    if name == "RazorSolver":
        # RazorSolver is knot-centred like the tent families: one unit tent
        # per interior knot (momwire's "the interior knots of each wire" —
        # docs/razor-solver.md), the same expansion BSplineSolver(degree=1)
        # uses, just tested by the razor-blade rule instead of Galerkin. Its
        # own feed_arclength doc is explicit about the consequence: "On an
        # even segment count a midpoint feed is already the exact centre
        # knot" — a knot sits exactly at the physical centre only when the
        # segment count is even (N segments, N+1 knots, centre knot index
        # N/2), so an odd count would force the feed to snap off-centre to
        # the nearest knot instead. `nec5_quadrature` (the `razor2p`
        # variant) only changes how ∫A·dl is evaluated, not where the basis
        # or the feed live, so both roster entries share this rule.
        return "even"
    if name in ("PulseSolver", "HarringtonSolver"):
        # A pulse row IS a segment, so the pulse family has no sub-grid position
        # at all: a gap sits at a segment centre (`centre_feeds` True,
        # `knot_feeds` False), and a midpoint feed on an even count would land
        # exactly between two cells. HarringtonSolver, a PulseSolver subclass,
        # is the web roster's "pulse" tab (point-matched pulse expansion).
        return "odd"
    return "any"


def _knot_sites_for_solver(solver, solver_kwargs, feed_break):
    """Whether this solver, a segment-centre ("odd") family, also feeds an
    interior KNOT of a wire's own count exactly, with no split (AK#2397).

    True for the degree-2 B-spline family, and only while ``feed_break``
    (momwire#2407) is in effect. Its delta gap sits at the arclength it is
    given and never snaps (the momwire#623 measurement in
    `_parity_for_solver`), so with feed_break's C0 break at the gap a knot
    port on the whole wire IS the cut momwire's NEC-5 seam makes there, on
    the deck's own segments: the two agree to the printout's digits.

    Without feed_break the gap stays C1, and splitting the wire to centre the
    port on a short piece is the closer of the two to that cut: honouring the
    mesh there moved the issue deck from 1.3 % to 2.2 % off the drop-in, and
    the AK#2124 and AK#1584 route comparisons past their bars. So the old
    split stands until feed_break is on, by request, seed or momwire's own
    default, and then gives way by itself.

    The sinusoidal families stay as they are: a point-matched sinusoid snaps
    to its grid, and `SinusoidalGalerkinSolver` snaps again under
    `feed_model="segment"`, which the web adapter exposes."""
    return (
        bool(feed_break)
        and getattr(solver, "__name__", "")
        in ("BSplineSolver", "HMatrixSolver", "ArrayBlockSolver")
        and _parity_for_solver(solver, solver_kwargs) == "odd"
    )


def _knot_cuts_for_solver(solver, solver_kwargs, deck):
    """Whether this solver spells a port at an interior knot as a cut plus a
    node gap, as momwire's NEC-5 drop-in does (AK#2397 (b), Steve 12-30).

    True for the degree-2 B-spline family on a deck READ as NEC-5 (`deck`
    is the builder's `file_deck_parsed`, None for a catalog design), with
    feed_break on or off. `nec5_dialect` is the reading, not the label: an
    EZNEC .ez model read the NEC-5 way carries ``dialect="ez"``, and its
    cards opened as a .nec read as NEC-5 must stay the same antenna
    (`test_ez_import_1958`). The drop-in serves such a deck on `BSplineSolver`
    by cutting the wire at every node a card addresses and feeding a
    ``node_gaps`` series EMF there, on the deck's own segments
    (`momwire.dropin.nec5._serve.build_mesh`). antennaknobs instead centred
    the port on a short piece of its own (12 segments became 3 + 10 on the
    issue deck, 6.5e-3 of |Z| off), or, with feed_break on, fed a delta gap
    at the knot of the whole wire (`knot_sites`), which matches the cut only
    while feed_break is on. The cut is the drop-in's spelling in both modes.

    HMatrix and ArrayBlock are bs2's accelerated fills and give its answer,
    so they spell it the same way; a family that refuses node gaps keeps its
    old spelling rather than be refused."""
    return (
        bool(getattr(deck, "nec5_dialect", False))
        and getattr(solver, "__name__", "")
        in ("BSplineSolver", "HMatrixSolver", "ArrayBlockSolver")
        and _parity_for_solver(solver, solver_kwargs) == "odd"
        and _node_gaps_refusal(solver) is None
    )


def _is_razor2p(solver, solver_kwargs):
    """Whether this solver is the `razor2p` roster entry: `RazorSolver` bound
    to `nec5_quadrature=True` (`momwire_bases.py`). Matched by `__name__` and
    kwarg, the way `_parity_for_solver` matches, so a stand-in class or a
    reload does not defeat it. Plain `razor` is a different entry."""
    return getattr(solver, "__name__", "") == "RazorSolver" and bool(
        (solver_kwargs or {}).get("nec5_quadrature")
    )


# No module-level speed of light here on purpose (AK#1607): which one this
# engine solves at is a property of the DESIGN, not of the engine, so it is
# read per builder in `_wavelength_for`. A deck-derived design carries NEC's
# constant; an antennaknobs design carries SI.
ETA0 = 376.730313668  # free-space impedance, ohms
# Elements per block of `gain_evaluator`'s (θ, φ, segment) phase array: 4 M
# complex values is 64 MB per temporary, whatever the grid or the design size.
_GAIN_BLOCK = 4_000_000
EPS0 = 8.854_187_817e-12


def _is_pulse(solver) -> bool:
    """Whether ``solver`` is the pulse family (`HarringtonSolver` is a
    `PulseSolver`): one constant current per segment."""
    pulse = getattr(momwire, "PulseSolver", None)
    return isinstance(solver, type) and pulse is not None and issubclass(solver, pulse)


def basis_name(solver, solver_kwargs) -> str:
    """The roster name (`momwire_bases`) of ``solver`` with ``solver_kwargs``:
    an alias first (``bs1`` is bs2 at degree 1), then the roster entry whose
    class it is and whose bound kwargs it carries; else the class's name. A
    bs2 at a degree with no name of its own says its degree."""
    from ..momwire_bases import ALIASES, BASES

    kw = dict(solver_kwargs or {})

    def binds(bound) -> bool:
        return all(kw.get(k) == v for k, v in bound.items())

    for alias, (roster, extra) in ALIASES.items():
        b = BASES[roster]
        if solver is b.solver and binds({**b.bound, **extra}):
            return alias
    for name, b in BASES.items():
        if solver is b.solver and binds(b.bound):
            degree = kw.get("degree")
            if name == "bs2" and degree not in (None, 2):
                return f"bs2 degree {degree}"
            return name
    return getattr(solver, "__name__", str(solver))


def _polyline_knots(polyline, npe_list):
    """Concatenated per-edge knot positions (shared corners deduped).
    Mirrors momwire/web/server.py:_polyline_knots."""
    parts = []
    for i, n_e in enumerate(npe_list):
        seg = np.linspace(polyline[i], polyline[i + 1], n_e + 1)
        parts.append(seg if i == 0 else seg[1:])
    return np.vstack(parts)


def _normalise_ground(ground):
    if ground is None or ground == "free":
        return None
    if ground == "pec":
        return ("pec",)
    if (
        isinstance(ground, tuple)
        and len(ground) == 3
        and ground[0]
        in (
            "finite",
            "finite-fast",
            "mininec",
        )
    ):
        # The variant is preserved: "finite" means the true Sommerfeld/
        # Norton ground (NEC gn 2 — momwire BSplineSolver implements it
        # since 0.6.0), "finite-fast" the reflection-coefficient
        # approximation (NEC gn 0). Solvers without the requested model
        # fall back to their best available one — see the ground-model
        # mapping in __init__. "mininec" is EZNEC's MININEC-type ground
        # (AK#1655): the solve sees only the PEC image, and the medium
        # reaches the far field alone.
        return (ground[0],) + tuple(ground[1:])
    if (
        isinstance(ground, tuple)
        and len(ground) == 2
        and ground[0] == "terrain"
        and isinstance(ground[1], Terrain)
    ):
        # Faceted-terrain far-field ground (issue #534). The impedance
        # solve runs flat Sommerfeld with the crest facet's medium; the
        # far field reflects per-direction off the specular facet.
        return ground
    raise ValueError(f"unrecognised ground spec: {ground!r}")


# --------------------------------------------------------------------------
# Capability reads (momwire#396 / issue #941). momwire itself now carries
# the "which solver serves which axis" knowledge as a `capabilities`
# NamedTuple on every solver class (`from momwire import Capabilities`,
# `solver_cls.capabilities.refusal(*cells)`). This engine used to hand-curate
# that same matrix as `_GROUND_EPS_SOLVERS` / `_WIRE_LOADING_SOLVERS` name
# tuples plus a prose copy of momwire's own EK+enrichment refusal —
# duplicated knowledge that silently drifted whenever momwire wired a new
# solver onto an axis (momwire#395 wiring wire loading onto
# SinusoidalGalerkinSolver is exactly the drift this issue caught). Every
# gate below now reads the registry instead; the warn-and-drop / early-
# refusal BEHAVIOR at each call site is unchanged — only where the "does
# this solver serve X" answer comes from.
# --------------------------------------------------------------------------


def _capability_refusal(solver_cls, *cells):
    """The declared reason `cells` (one cell name, or two naming a
    combination) is refused on `solver_cls`, or None if served — straight
    from momwire's own `Capabilities.refusal()`.

    Read unconditionally. There used to be a `getattr(..., None)` fallback
    here for a momwire pin predating the momwire#396 registry, which warned
    and then reported every capability as SERVED; it was deleted at #966
    once the pin floor passed the release that ships `capabilities` on
    every solver (verified at momwire 0.38.0: all eight exported solver
    classes declare a row). A missing attribute is now an AttributeError
    rather than a permissive shrug — the failure this layer exists to
    prevent is a silent drop, so the dead branch fell open in exactly the
    direction that matters.
    """
    return solver_cls.capabilities.refusal(*cells)


def _solver_supports_ground_eps(solver, cell):
    """Whether `solver` serves the finite-ground `cell` this call site
    actually means: `"refl-coef"` for NEC's gn 0 reflection-coefficient
    approximation, `"sommerfeld"` for the true Norton/Sommerfeld ground —
    the two are independent capability cells, not one "ground_eps" flag."""
    return _capability_refusal(solver, cell) is None


def _solver_supports_wire_loading(solver):
    return _capability_refusal(solver, "wire_loading") is None


def _buried_cell_is_declared(solver_cls):
    """Whether the installed momwire declares a `buried` capability cell.

    Asked as a FIELD test and not by calling `refusal("buried")`, because a
    momwire that predates the cell answers that call `None` — "served" — and
    `None` is the one answer this gate must never accept by default. Measured
    on the pinned momwire 0.46.0: `capabilities._fields` has no `buried`, and
    `refusal("buried")` and `refusal("buried", "crossing_junction")` both come
    back None on `RazorSolver`, which has no buried fill at all.

    That is the whole reason for this function. `_capability_refusal`'s own
    docstring records the same shape of trap from issue #966 — a permissive
    fallback that reported every capability as served — and the rule taken
    from it (issue #1103) is: where the row cannot be asked, SKIP the gate
    and say so, never conclude that the deck is served.

    The second half is the same question about the same pin: choosing WHICH
    buried cell to ask about needs `grounded_crossing_exemption` and
    `ground_touch_tol` (momwire#848), promoted to public names by momwire#855.
    One guard covers both, and the field test comes first so a pin without the
    cell never reaches the `hasattr`.

    It probes the PUBLIC names because those are the ones `_buried_refusal`
    imports. The cell (momwire#853) landed two PRs before the promotion
    (momwire#855), so a pin in between has the cell and the private helpers but
    no public re-export — probing the private spelling would pass that pin and
    then raise ImportError on the deck it just claimed to handle. Ask the
    capability question of the thing you actually depend on.
    """
    if "buried" not in solver_cls.capabilities._fields:
        return False
    import momwire

    return all(
        hasattr(momwire, name)
        for name in ("ground_touch_tol", "grounded_crossing_exemption")
    )


def _buried_refusal(solver_cls, polylines, junctions, ground_z):
    """The declared reason this solver refuses this buried deck, or None.

    None means one of two different things, deliberately collapsed because
    the caller does the same thing with both: the deck is served, or the
    installed momwire is too old to be asked (see
    `_buried_cell_is_declared`). What it never means is "served" on a solver
    that would have refused.

    WHICH cell is a geometry question, and it is momwire's to answer: a
    junction whose shared point lies in the plane, with two or more members
    and at least one reaching above it, is the declared-crossing case and
    carries its own sentence (momwire#850); anything else buried is the base
    `buried` cell. Asked through momwire's own helpers rather than re-derived
    here — a second copy of that test is how a refusal comes to fire on a
    deck it was never about (momwire#848). momwire#855 promoted both to public
    names, and they re-export the very objects the solvers call, so this asks
    the same question the same way by construction rather than by agreement.
    """
    if ground_z is None or not _buried_cell_is_declared(solver_cls):
        return None
    from momwire import ground_touch_tol, grounded_crossing_exemption

    gz = float(ground_z)
    below = [
        i
        for i, pl in enumerate(polylines)
        if float(np.asarray(pl)[:, 2].min()) < gz - ground_touch_tol(pl)
    ]
    if not below:
        return None
    crossing = grounded_crossing_exemption(polylines, gz, junctions or ())
    cells = ("buried", "crossing_junction") if crossing else ("buried",)
    return _capability_refusal(solver_cls, *cells)


def _below_reach_refusal(
    polylines, ground_z, ground_eps, ground_model, freq_mhz, *, solver_factory=None
):
    """The below/below reach refusal this deck would draw, or None.

    antennaknobs#1135: `verticals.buried_radial_vertical` advertises knob
    ranges that include combinations momwire cannot solve, and the user used
    to learn that only when the fill raised — after the mixed-medium set-up,
    tens of seconds in. Asked here instead, at construction, for the same
    reason `_buried_refusal` is.

    ASKED, not re-derived. The bound is momwire's — its cap is in in-medium
    wavelengths and its grazing floor moved 0.1 → 0.05 deg at momwire#935 —
    so a formula written out here would be a second copy that silently stops
    matching, which is the failure mode `_buried_refusal`'s own note names.
    `momwire.below_reach_refusal` returns the fill's sentence verbatim.

    Only the SOMMERFELD model has a below/below family to bound; refl-coef
    never builds that grid. The helper shipped in momwire 0.50.0 and the pin
    is `==`, so there is no resolution path to an install that lacks it (the
    getattr fallback that bridged the 0.49.0 window was deleted with the pin
    bump, as its tripwire required — antennaknobs#1135/#1219).

    ONLY A DECK WITH A WIRE STRICTLY BELOW THE PLANE IS ASKED
    (antennaknobs#1464). momwire's helper keeps every point at or below the
    plane, so a ground-contact end counts as "buried" there. Two contact ends
    at different places then pair at depth sum 0: theta = 0 at any spacing,
    and R1 = their distance. A deck with nothing buried has no below/below
    pair for the fill to bound, and it used to be refused for one.
    `wire.terminated_longwire` (its two terminations) and any two
    ground-mounted verticals under finite ground were refused this way.

    EXACT when the solver can say (antennaknobs#1464). `solver_factory` builds
    the solver the solve would build, and momwire's
    `BSplineSolver.buried_serve_refusal()` runs the fill's own pre-grid
    sequence (scope, crossing labels, serve plan) on its own quadrature nodes
    and returns the fill's sentence. Over VERTICES, a crossing node's vertex
    sits exactly in the plane, so two nodes at different places paired at
    theta = 0 and every multi-node deck was refused on the grazing floor for
    the wrong reason.

    The engine passes `solver_factory` only for a solver class that has the
    method, so a class that cannot answer is never built at construction:
    building one runs its constructor's own refusals early (razor refuses a
    crossing deck in `__init__`, which `test_buried_capability_814` forbids
    the engine from doing at construction).

    The vertex helper is the fallback for a solver without that method
    (sinusoidal-Galerkin, razor, and BSpline before momwire#1055). momwire
    measures its extents on quadrature nodes; the polyline VERTICES passed
    there reach further and lie shallower, so that verdict is conservative
    and can only over-refuse. The gate that matters
    (`test_below_reach_preflight`) sweeps knob corners and checks the two
    verdicts agree, because a conservative bound is only useful if it is not
    conservative enough to refuse a deck the app should offer.
    """
    if ground_z is None or ground_eps is None or ground_model != "sommerfeld":
        return None
    gz = float(ground_z)
    if not any(float(np.asarray(pl, dtype=float)[:, 2].min()) < gz for pl in polylines):
        return None
    solver = solver_factory() if solver_factory is not None else None
    ask = getattr(solver, "buried_serve_refusal", None)
    if ask is not None:
        try:
            return ask()
        except (ValueError, NotImplementedError):
            # The method is meant to RETURN its sentence, but its wire
            # labeling runs before its own try: a ground-contact end beside a
            # buried wire raises there (the detached BRV). That deck keeps
            # refusing where it always did, at the fill's labeling step, so
            # the vertex verdict below stands for it, exactly as before.
            pass
    from momwire import below_reach_refusal

    pts = np.concatenate([np.asarray(pl, dtype=float) for pl in polylines])
    return below_reach_refusal(pts, float(ground_z), ground_eps, float(freq_mhz) * 1e6)


def _solver_accepts_junctions_kwarg(solver_cls):
    """Whether `solver_cls`'s constructor takes a `junctions=` geometry
    hint at all — a constructor-SHAPE fact, not a capability cell (there is
    no "junctions" row in `Capabilities`), so it is checked by class
    identity here rather than through `_capability_refusal`.

    Every basis but RazorSolver declares (or, for the BSpline fast-path
    subclasses, forwards through `**kwargs` to a parent that declares)
    `junctions` as a real parameter, so passing `junctions=None` on a
    junction-free design is a no-op everywhere except RazorSolver, which
    detects junctions from the geometry itself and does not declare the
    parameter at all — not even to accept `None` (momwire's own deck front
    end hits the identical wrinkle: `momwire.deck._solver._NATIVE_LOADING`
    is the same one-class special case, there for the same reason). Passing
    the kwarg anyway would make EVERY razor solve refuse at construction,
    including a plain junction-free dipole, well before any capability the
    registry tracks comes into play."""
    return not issubclass(solver_cls, RazorSolver)


# Why a deck's default extended kernel was not used, keyed by which refusal
# fired. The words live in `advisory_words` (AK#1996); the name stays here
# because `_extended_kernel_default_refusal` documents its causes by it.
_EK_CAUSE_WORDS = advisory_words.EK_CAUSE_WORDS


def _kernel_default_source(builder):
    """Why a design's extended kernel is on by default, as ``(source,
    dialect)`` for `advisory_words.extended_kernel_fallback`, read from the
    class attributes the file loaders set and the callers decide by
    (`cli.deck_extended_kernel_flag`, the web adapter's `by_deck`): a NEC-2
    deck's own EK card, a deck read as NEC-4 or NEC-5, or an EZNEC model's
    engine setting or chosen reading. ``("default", None)`` when the design
    says none of these, which is a caller turning the default on by hand."""
    if getattr(builder, "file_extended_kernel", False):
        return "card", None
    said = getattr(builder, "file_extended_kernel_source", None)
    if said is not None and getattr(builder, "file_extended_kernel_default", False):
        return said
    return "default", None


def _extended_kernel_refusal(solver, solver_kwargs):
    """Why this solver + kwargs pair cannot run the extended kernel, or
    None — read straight from the solver's declared `capabilities` row
    (momwire#396) rather than a curated copy of momwire's own rule.

    Raised HERE, at engine construction, for one reason: the engine can say
    no BEFORE a fill is attempted, so the caller's error path (the portal's
    `NEC ERROR` frame, the web solve's error envelope) reports a named
    refusal instead of a traceback out of the middle of a solve. Same
    exception type/shape as momwire's own refusals — see
    `_require_extended_kernel`, which raises it.
    """
    if (solver_kwargs or {}).get("use_singular_enrichment"):
        return _capability_refusal(solver, "extended_kernel", "singular_enrichment")
    return _capability_refusal(solver, "extended_kernel")


# The exact ring kernel (momwire#1408): the user's spellings and what each
# asks momwire for. None is "not said", which the engine resolves to "auto"
# where the basis serves it (the server owns the default, decision
# 2026-10-02) and to nothing at all where it does not.
EXACT_KERNEL_CHOICES = ("auto", "on", "off")
_EXACT_KERNEL_ASKS = {
    None: None,
    "auto": "auto",
    "on": True,
    "off": False,
    True: True,
    False: False,
}


def exact_kernel_served(solver_cls) -> bool:
    """Whether ``solver_cls`` takes ``exact_kernel="auto"`` (momwire#1408).

    PROBED AS A FEATURE, never as a version, on `_backend_axes`' precedent:
    the submodule pointer and the PyPI pin can declare the same version with
    and without the option. ``EXACT_KERNEL_CHOICES`` is the public capability
    momwire declares; ``_serves_exact_kernel`` is False on the H-matrix and
    array subclasses, which inherit the constructor but refuse the kernel.
    """
    return "auto" in getattr(solver_cls, "EXACT_KERNEL_CHOICES", ()) and bool(
        getattr(solver_cls, "_serves_exact_kernel", False)
    )


def normalize_exact_kernel(value):
    """The user's exact-kernel choice as momwire's value: None (not said),
    "auto", True or False. Raises ValueError on anything else."""
    if isinstance(value, str):
        value = value.strip().lower()
    try:
        return _EXACT_KERNEL_ASKS[value]
    except (KeyError, TypeError):
        raise ValueError(
            f"exact_kernel must be one of {', '.join(EXACT_KERNEL_CHOICES)} "
            f"(got {value!r})"
        ) from None


def exact_kernel_refusal(solver_cls) -> str:
    """The sentence an explicit exact-kernel request meets on a basis (or a
    momwire) that does not serve it."""
    name = getattr(solver_cls, "__name__", str(solver_cls))
    if "auto" not in getattr(BSplineSolver, "EXACT_KERNEL_CHOICES", ()):
        return (
            "the exact ring kernel needs a momwire release with "
            "exact_kernel='auto' (momwire#1408); this momwire has none"
        )
    return (
        f"the exact ring kernel is served by the B-spline basis only "
        f"(momwire#1408); {name} does not serve it"
    )


def _node_gaps_refusal(solver_cls):
    """Why `solver_cls` cannot take `node_gaps=`, or None — straight from
    momwire's own row, same as `_extended_kernel_refusal` (antennaknobs#1264).

    A PortAtVertex design (the apex-fed class) makes the engine pass
    `node_gaps=`, and what happens next depended on how the class declines:

      * `SinusoidalSolver` does not declare the parameter AT ALL, so Python
        raised `TypeError: ... got an unexpected keyword argument
        'node_gaps'` out of the constructor — a bare type error where every
        other refusal in the catalog is a sentence. That is the bug.
      * `HarringtonSolver` also does not declare it, but absorbs it through
        `**kwargs` and raises momwire's own `NotImplementedError` with the
        row's prose, which is already the right behaviour.

    Both rows say `node_gaps=False`, so ASKING THE ROW covers the two
    identically and stops the answer depending on a constructor's signature.
    That is also why the caller enumerates from the rows rather than naming
    Sinusoidal: `RazorSolver` declares `node_gaps` and serves them
    (`junction_ports=False` is a different cell, and a razor deck feeds
    through node ports), so a hand-list written from the symptom would have
    refused a combination that works.
    """
    return _capability_refusal(solver_cls, "node_gaps")


# momwire's refusal of ground contact under the reflection-coefficient
# ground, by its stable opening words, and what an opened deck adds to it.
CONTACT_REFUSAL_MARK = "ground CONTACT under ground_model='refl-coef'"
# A contact deck opens on Sommerfeld (`file_designs._contact_ground`), so it
# meets this refusal only on a ground someone chose, or after a knob lowers a
# wire: the sentence says what the ground is, not how the deck opened.
OPENED_DECK_CONTACT_HINT = (
    "This deck is on the reflection-coefficient ground; switch the ground "
    "to Sommerfeld to solve it as drawn"
)


def gap_ports_of(network):
    """The ``(port_name, wire_name, at)`` triples `flat_wires_to_polylines`
    takes for a network's gap ports (AK#1469), or None without a network."""
    if network is None:
        return None
    return [
        (name, port_wire(port), port_at(port))
        for name, port in network.ports.items()
        if isinstance(port, PortOnWire)
    ]


def whole_wire_names(network, end_and_vertex_ports):
    """The wire names a plane split must leave whole: an end or vertex port
    names one END of its wire, and a distributed port spans all of it."""
    names = {w for _n, w, _e in end_and_vertex_ports}
    if network is not None:
        names |= {
            port_wire(p)
            for p in network.ports.values()
            if isinstance(p, PortOnWire) and p.distributed
        }
    return frozenset(names)


def split_wires_at_plane(tups, ground_z, *, tol=1e-6):
    """Split every straight wire that crosses the ground plane mid-span at
    the point where its line meets the plane (issue #1346, the app's twin
    of momwire#667).

    momwire serves current across the interface only through a declared
    crossing junction — a wire ending IN the plane, sharing that node with
    a wire starting there — and refuses one polyline with points on both
    sides by name, because at its API the piercing point would be its
    guess. For a straight ``build_wires()`` tuple it is not a guess: the
    line meets the plane at one exact point. The new node lies in the
    plane, so `_ends_in_the_plane` then ends both polylines there and
    the walk declares the junction.

    The mesh is momwire's EZNEC seam's (momwire#1281, issue #2126), so a deck
    reads the same here as there. If the plane meets a segment boundary
    (within `tol` metres) the wire is cut there into two runs. Otherwise the
    segment it falls inside becomes TWO, one in each medium, and the whole
    segments either side stay runs of their own: N segments solve as N + 1.
    A segment with current in both media is not a discretisation of the
    crossing junction, and a one-segment wire becomes the two halves.

    Only a plain structural wire is split here. A fed wire (``ex`` set) and a
    graded wire are left as they are — a feed is a statement about ONE wire
    and a graded chain's panels are a mesh statement — and the engine's
    buried refusal then names the crossing as before. A NAMED wire is split
    only by `split_wires_at_plane_with_ports`, which knows its ports. The
    first piece replaces the original in place and the others are appended,
    so every other tuple keeps its index (TL tags and port names resolve by
    it). Over free space, or when nothing crosses, the input comes back
    unchanged and the free-space path stays byte-identical.
    """
    return _split_at_plane(tups, ground_z, tol, None, frozenset())[0]


def split_wires_at_plane_with_ports(
    tups, ground_z, gap_ports, *, keep_whole=frozenset(), tol=1e-6
):
    """`split_wires_at_plane`, and a NAMED wire too when every port on it is a
    gap port in ``gap_ports`` (``(port_name, wire_name, at)``, the shape
    `flat_wires_to_polylines` takes). Returns ``(tups, gap_ports)``.

    This is how an opened deck's source gets through the plane (issue #2126):
    the importer names the driven wire and puts the source on it as a port at
    a fraction ``at`` of its length, so the wire is not "plain". A port keeps
    its absolute place on the wire: it moves to the piece that holds that
    point, with ``at`` re-measured on the piece, and the delta gap lands in the
    same segment as on the unsplit wire. The piece holding a wire's first port
    keeps its name; a piece holding a later one is named ``<name>~<piece>``;
    a piece with no port is unnamed.

    A wire named in ``keep_whole`` stays whole (the names an end port, a
    vertex port or a distributed port needs: a distributed port spans the
    whole wire, and an end port names one end of it), and a fed wire (``ex``)
    or a graded one is left as before."""
    return _split_at_plane(tups, ground_z, tol, gap_ports, frozenset(keep_whole))


def _plane_pieces(n, f, seg_len, tol):
    """The pieces of an ``n``-segment uniform wire whose line meets the plane
    at fraction ``f`` of its length, as ``(first_node, last_node, n_seg, u0,
    u1, starts_at_plane, ends_at_plane)``: ``u0``/``u1`` are the wire
    fractions the piece spans, and the flags mark an end that is the crossing
    point rather than a node of the wire."""
    x = f * n
    k = round(x)
    if abs(x - k) * seg_len <= tol and 0 < k < n:
        return [
            (0, k, k, 0.0, f, False, True),
            (k, n, n - k, f, 1.0, True, False),
        ]
    s = min(max(math.floor(x), 0), n - 1)
    pieces = []
    if s > 0:
        pieces.append((0, s, s, 0.0, s / n, False, False))
    pieces.append((s, s + 1, 1, s / n, f, False, True))
    pieces.append((s, s + 1, 1, f, (s + 1) / n, True, False))
    if s + 1 < n:
        pieces.append((s + 1, n, n - s - 1, (s + 1) / n, 1.0, False, False))
    return pieces


def _split_at_plane(tups, ground_z, tol, gap_ports, keep_whole):
    if ground_z is None:
        return (tups, gap_ports)
    gz = float(ground_z)
    out = list(tups)
    tail = []
    ports = list(gap_ports) if gap_ports is not None else None
    ports_of: dict = {}
    if ports is not None:
        for j, (_pn, wn, _at) in enumerate(ports):
            ports_of.setdefault(wn, []).append(j)
    changed = False
    for i, t in enumerate(out):
        w = as_wire(t)
        if w.ex is not None or isinstance(w.n_seg, GradedSegments):
            continue
        if w.name is not None and (
            ports is None or w.name in keep_whole or w.name not in ports_of
        ):
            continue
        z0, z1 = float(w.p0[2]) - gz, float(w.p1[2]) - gz
        if not ((z0 < -tol and z1 > tol) or (z0 > tol and z1 < -tol)):
            continue
        f = z0 / (z0 - z1)
        p0 = np.asarray(w.p0, dtype=float)
        p1 = np.asarray(w.p1, dtype=float)
        cross = tuple(float(a) for a in p0 + (p1 - p0) * f)
        cross = (cross[0], cross[1], gz)
        n = int(w.n_seg)
        pieces = _plane_pieces(n, f, float(np.linalg.norm(p1 - p0)) / n, tol)

        def node_point(node, w=w, p0=p0, p1=p1, n=n):
            if node == 0:
                return w.p0
            if node == n:
                return w.p1
            return tuple(float(a) for a in p0 + (p1 - p0) * (node / n))

        wires = [
            (
                cross if starts else node_point(a),
                cross if ends else node_point(b),
                cnt,
                u0,
                u1,
            )
            for a, b, cnt, u0, u1, starts, ends in pieces
        ]
        names = [None] * len(wires)
        if w.name is not None:
            first_port = True
            for j in ports_of[w.name]:
                pn, wn, at = ports[j]
                p = 0.5 if at is None else float(at)
                k = len(wires) - 1
                for m, (_f, _l, _c, u0, u1) in enumerate(wires):
                    if p < u1 or m == len(wires) - 1:
                        k = m
                        break
                _f, _l, _c, u0, u1 = wires[k]
                local = (p - u0) / (u1 - u0)
                cut = [m for m, pc in enumerate(pieces) if pc[5] or pc[6]]
                if len(cut) == 2 and pieces[cut[0]][:2] == pieces[cut[1]][:2]:
                    # The segment the plane falls inside is two one-segment
                    # pieces. A port in it drives the half that holds the
                    # SEGMENT's centre, at that half's own centre: the deck
                    # hand-split at the plane, which is how momwire's seam
                    # reads it (momwire#1281).
                    seg = pieces[cut[0]][0]
                    if seg <= p * n < seg + 1:
                        k = cut[0] if (seg + 0.5) / n < f else cut[1]
                        local = 0.5
                if names[k] is None:
                    names[k] = w.name if first_port else f"{w.name}~{k}"
                    first_port = False
                ports[j] = (pn, names[k], local)
        pieces_w = [
            w._replace(p0=a0, p1=a1, n_seg=cnt, name=nm)
            for (a0, a1, cnt, _u0, _u1), nm in zip(wires, names, strict=True)
        ]
        out[i] = pieces_w[0]
        tail.extend(pieces_w[1:])
        changed = True
    if not changed:
        return (tups, gap_ports)
    return (out + tail, ports)


def _ends_in_the_plane(tups, ground_z, *, tol=1e-6):
    """Every ``(tuple_index, "p0"|"p1")`` whose z lies in the ground plane.

    The engine's half of issue #1108. A conductor that reaches the interface
    and continues above it is ONE polyline to the walk — degree 2 at the node
    — and momwire refuses that as a mid-span interface crossing, which is why
    the buried designs spelled their screens as N coincident rises just to
    raise the node's degree. Ending a polyline at the interface instead makes
    the node a declared junction, which is the shape momwire's crossing serve
    asks for (momwire#524 phase 2) and the shape NEC-5 and razor can both
    take.

    The rule is deliberately geometric and lives HERE rather than in the
    walk: `flat_wires_to_polylines` knows nothing about grounds, and this
    engine is where `ground_z` is known. It says nothing about media — which
    side of the interface a wire is on, and whether a junction actually
    crosses it, are momwire's questions, answered there by name.

    Over free space (`ground_z is None`) this is empty and the walk is
    unchanged, which is what keeps every free-space design byte-identical.
    Splitting is also a no-op at a node that is ALREADY a boundary, so a
    plain ground CONTACT end (degree 1) and an ordinary multi-wire ground
    junction (degree >= 3) both walk exactly as they did.

    `tol` is an ABSOLUTE metre tolerance rather than the walk's per-wire
    relative one: this asks "is this endpoint in the plane", which is a
    question about a coordinate and not about a wire's length.
    """
    if ground_z is None:
        return ()
    gz = float(ground_z)
    out = []
    for i, t in enumerate(tups):
        w = as_wire(t)
        if abs(float(w.p0[2]) - gz) <= tol:
            out.append((i, "p0"))
        if abs(float(w.p1[2]) - gz) <= tol:
            out.append((i, "p1"))
    return tuple(out)


def _require_coated_wire_support(polylines, specs, ground_z):
    """Refuse by NAME on a momwire that would answer a SURFACE deck silently
    and differently (momwire#865).

    A FEATURE check, never a version one, and that distinction is the whole
    point. momwire's submodule pointer runs ahead of its PyPI version by
    convention, so a build with the coated-wire pair and one without BOTH
    declare the same version — a version comparison cannot separate them and
    would wave the older build straight through.

    Through is exactly where it must not go. Measured on the surface-radial
    deck with the jacket resting on the soil (h = b):

        momwire 0.47.0 (PyPI)         221.712 - 144.270j    NO warning
        momwire with #872/#874/#875   159.184 -  35.308j    advisory fires

    62 ohm apart in R, 109 in X, in silence. The older build does not refuse
    the deck; it answers it, which is the one failure mode a hosted app must
    not have.

    Narrow trigger: only a JACKETED wire lying within momwire's own
    low-stand-off band (h/a < 20, where the class is sensitive to h at all).
    A jacketed dipole in free space, or one well clear of the ground, is
    unaffected and keeps working on any momwire.
    """
    if ground_z is None:
        return
    for pl, spec in zip(polylines, specs, strict=False):
        if spec is None or not getattr(spec, "insulation_radius", None):
            continue
        pts = np.asarray(pl, dtype=float)
        if pts.shape[0] < 2:
            continue
        h = pts[:, 2] - ground_z
        flat = np.isclose(h[:-1], h[1:])
        if not np.any(flat & (h[:-1] > 0.0)):
            continue
        if float(np.min(h[h > 0.0], initial=np.inf)) >= 20.0 * spec.radius:
            continue
        # STILL A FEATURE PROBE, on the public names since momwire#876. Asking
        # the module for the two names is the only thing that separates a
        # momwire that models the coated wire from one that does not: the
        # submodule pointer runs ahead of the release by convention, so both
        # builds declare the same version and a version compare reads one
        # number in the two cases it exists to tell apart. Promoting the names
        # removed the private reach, not the probe.
        #
        # Both halves are asked for separately so the refusal can say which is
        # missing rather than only that something is.
        missing = [
            n
            for n in ("equivalent_radius", "SURFACE_HEIGHT_CLASS")
            if getattr(momwire, n, None) is None
        ]
        if missing:
            exc = AttributeError(", ".join(missing))
            raise ValueError(
                "this deck has an insulated wire lying within a few radii of "
                "the ground, and the installed momwire does not model a "
                "coated wire as the equivalent-radius PAIR "
                "(momwire#874/#872/#875). It would still SOLVE and answer "
                "221.7 - 144.3j where the correct model gives 159.2 - 35.3j "
                "— a silent 62 ohm error. Checking the momwire VERSION does "
                "not help: the pointer runs ahead of the release, so the "
                "build without this declares the same version. Update the "
                "momwire submodule pointer."
            ) from exc
        return


# ---------------------------------------------------------------------------
# Solver advisories (issue #1144)
# ---------------------------------------------------------------------------
#
# momwire raises `UserWarning` subclasses during a solve, composed from
# measured rows and carrying real numbers about THIS deck. Nothing here caught
# them, so the UI showed none of them and antennaknobs#1143 shipped a static
# note as a stand-in.
#
# Kept BY MODULE, never by a list of classes. Every advisory momwire defines
# lives in a `momwire.*` module and none is exported at package level, so the
# module root is the whole test — and a class momwire adds later is picked up
# with no edit here. A hardcoded tuple would have been wrong on the day it was
# written: the issue names three, and momwire 0.49.0 defines four
# (`SurfaceRadialHeight`, `CoarseCrossingNode`, `RazorFarMeshClass` and
# `AmbiguousSite`).
_ADVISORY_ROOT = "momwire"


def _is_momwire_advisory(category) -> bool:
    mod = getattr(category, "__module__", "") or ""
    return mod.split(".")[0] == _ADVISORY_ROOT


class _AdvisoryRecorder:
    """Collect momwire's advisories across every solver call one request makes.

    DEDUPED on (category, text). The adapter drives several engine methods per
    request and a sweep drives one per frequency, so the same sentence about
    the same deck would otherwise be served many times over — a 30-point sweep
    would ship 30 copies.

    ONE RECORDER PER ENGINE, and the adapter builds an engine per request
    (`_make_momwire_engine`), so the dedupe is scoped to a request and never
    carries a sentence from one user's solve into another's response. Worth
    saying out loud because "deduped" and "cached across requests" would look
    the same from here and only one of them is wanted.

    Deduping looks unnecessary against momwire 0.49.0 and is not. The advisory
    is emitted inside `_build_basis_polynomials`, PAST its module-level
    `_BASIS_POLY_CACHE` hit, so today a repeat solve of one deck emits nothing
    at all (momwire#927). The moment that is fixed, every sweep point emits,
    and this is what stands between the fix and thirty identical lines.

    NON-momwire warnings are RE-EMITTED, not dropped. `catch_warnings(
    record=True)` swallows everything in its scope, so capturing momwire's
    advisories this way would otherwise silently eat numpy's RuntimeWarnings
    and antennaknobs' own — a warnings channel whose construction suppresses
    warnings.
    """

    def __init__(self):
        self._seen: set = set()
        self.items: list = []

    def absorb(self, recorded) -> None:
        for w in recorded:
            if not _is_momwire_advisory(w.category):
                warnings.warn_explicit(
                    w.message, w.category, w.filename, w.lineno, registry=None
                )
                continue
            text = str(w.message)
            key = (w.category.__name__, text)
            if key in self._seen:
                continue
            self._seen.add(key)
            self.items.append({"category": w.category.__name__, "text": text})


def _z_fill_shareable(solver) -> bool:
    """Whether ``solver``'s Z fill may be shared (AK#1723): the B-spline dense
    fill itself, not an override of it. `_compute_Z_operator` is a private
    momwire seam; a solver class that does not inherit it unchanged keeps its
    own fills."""
    return getattr(type(solver), "_compute_Z_operator", None) is getattr(
        BSplineSolver, "_compute_Z_operator", object()
    )


def _offers_far_elements(sim) -> bool:
    """Whether the solver ``sim`` hands out the far-field sum's own point
    sources, `far_elements` (momwire#1664). A live probe of the instance,
    never a version compare."""
    return callable(getattr(sim, "far_elements", None))


def _split_moments(moment):
    """``(dr, i_mid)`` with ``i_mid[:, None] * dr == moment`` to rounding: the
    pattern code's (direction, current) form of a complex moment.

    A source on a straight segment is a complex amplitude times a real vector
    along the segment, so the moment's real and imaginary parts are parallel
    and either one, normalised, is the direction. The larger is taken (the
    smaller can be rounding dust), and ``i_mid`` is the moment projected on
    it: ``dr`` is unit length and ``i_mid`` is I·dl in A·m. Every reader of
    the pair uses the product or ``|i_mid|·|dr|``, which is |I·dl| whatever
    the split. A zero moment splits as zeros."""
    moment = np.asarray(moment, dtype=np.complex128)
    re, im = moment.real, moment.imag
    take_re = np.linalg.norm(re, axis=1) >= np.linalg.norm(im, axis=1)
    u = np.where(take_re[:, None], re, im)
    n = np.linalg.norm(u, axis=1)
    dr = np.divide(u, n[:, None], out=np.zeros_like(u), where=n[:, None] > 0)
    return dr, np.einsum("nc,nc->n", moment, dr)


def _takes_kwarg(solver_cls, name) -> bool:
    """Whether ``solver_cls``'s constructor names keyword ``name``."""
    try:
        return name in inspect.signature(solver_cls.__init__).parameters
    except (TypeError, ValueError):
        return False


def _takes_pair_reuse(solver_cls) -> bool:
    """Whether ``solver_cls`` takes momwire#1809's ``pair_reuse`` hint (the
    B-spline solver from momwire after 0.86.0)."""
    return _takes_kwarg(solver_cls, "pair_reuse")


def pair_reuse_parts(solver_cls) -> tuple[str, ...]:
    """The parts of momwire's one ``pair_reuse`` switch that ``solver_cls``
    carries (momwire#1982): the registry's features with
    ``part_of == "pair_reuse"`` whose keyword the class's constructor takes
    (bs2's ``offset_reuse``, razor2p's ``razor_pair_reuse``). Empty for
    a class whose reuse is the switch itself (the sinusoidal solver), and on
    a momwire whose registry has no parts. A live probe of the installed
    registry and constructor, never a version compare or a list of names."""
    from ..mw import feature_registry

    return tuple(
        f.name
        for f in (feature_registry() or {}).values()
        if getattr(f, "part_of", None) == "pair_reuse"
        and _takes_kwarg(solver_cls, getattr(f, "kwarg", None) or f.name)
    )


def pair_reuse_certified(solver_cls) -> bool:
    """Whether momwire certifies, where this process runs, every part of the
    ``pair_reuse`` switch that ``solver_cls`` carries (`pair_reuse_parts`).
    The switch turns on what the solver supports of it, and a native part
    outside its reach stays off without a word (momwire's ``withheld``), so a
    checkbox there would do nothing (Steve, 11-17: offered only where
    certified, every part included, python or native).

    A class with no parts (the sinusoidal solver) runs the ``pair_reuse``
    feature itself, so it is held to that feature's certification instead.
    A momwire whose registry has no ``pair_reuse`` entry (before momwire
    #1869) has nothing to certify against, and the constructor probe alone
    decides, as it always did."""
    from ..mw import feature_certified, feature_registry

    parts = pair_reuse_parts(solver_cls)
    if not parts:
        if "pair_reuse" not in (feature_registry() or {}):
            return True
        parts = ("pair_reuse",)
    try:
        return all(feature_certified(name) for name in parts)
    except (ImportError, KeyError, ValueError):
        return False


def _pair_reuse_needs_hint(solver_cls) -> bool:
    """Whether ``solver_cls``'s ``pair_reuse`` is fed the front end's edge-pair
    hint (`structure.pair_reuse_hint`): the B-spline family's input (momwire
    #1809). A solver that takes the kwarg but is not of that family finds its
    own congruent classes and reads any truthy value as "on" (the sinusoidal
    solver, momwire#1911; AK#2279), so it needs no hint and gets ``True``.

    A live read of momwire's own class hierarchy and the installed
    constructor, never a version compare or a list of names. momwire exposes
    no capability flag for this (its registry's ``pair_reuse`` row says only
    that the sinusoidal solver "finds its own"), so the hierarchy is the
    signal.

    A B-spline class with its own census (``_reuse_plan``, momwire#2063 stage
    3, 0.98.0) reads no hint either: momwire reads a hint as ``True``, and an
    empty hint (one straight wire) would pass no switch at all, so the
    census, and the parts resolved from it (``offset_reuse``), would never
    run (momwire#2063 step 4)."""
    return (
        _takes_pair_reuse(solver_cls)
        and issubclass(solver_cls, BSplineSolver)
        and getattr(solver_cls, "_reuse_plan", None) is None
    )


# momwire's opt-in features passed straight through as one solver keyword
# (momwire `_features`), each with the server env that seeds an unset
# request. `pair_reuse` is not here: it carries the engine's own hint.
#
# Derived from momwire's registry when it says which features a front end
# should offer and how to describe them (momwire#1869: `offer`, `label`,
# `summary`, `drift`), so a new momwire feature reaches the app with no
# change here. On a momwire whose registry predates those fields this
# hand-kept table is the answer, as it was before.
_FALLBACK_SWITCHES = {
    # The transmitted (below->above) grid blended from frequency anchors, so
    # a sweep over buried radials shares its tables (momwire#1847).
    "transmitted_anchors": "ANTENNAKNOBS_TRANSMITTED_ANCHORS",
    # The point-matched complex tensor on the staged vector kernel
    # (momwire#1849).
    "point_cplx_staged": "ANTENNAKNOBS_POINT_CPLX_STAGED",
    # The near-interface column twin's factored route on grid-shaped columns
    # (momwire#1860 L1): a buried rod under a vertical, the EFHW shape.
    "factored_columns": "ANTENNAKNOBS_FACTORED_COLUMNS",
    # The near-interface height census recalibrated (momwire#1860 L2): a
    # horizontal wire very near ground over a crossing rod.
    "height_sheet_recal": "ANTENNAKNOBS_HEIGHT_SHEET_RECAL",
}


class FeatureInfo(NamedTuple):
    """What momwire's registry says a front end needs about one offered
    feature: the solver keyword, the checkbox text and hover, and its
    declared ``drift``, the largest relative change in input impedance its
    author measured with it on (an upper bound, not a run-time reading), and
    ``default``, whether momwire runs it when nothing asks either way
    (momwire#1951's ``Feature.default``: on wherever it is certified; a
    momwire predating the field has every feature off), and ``corrects``,
    the momwire issue whose measurement shows the OFF route unconverged (0:
    none). For such a feature ``drift`` is the off route's error, which the
    feature removes, so it is a correction rather than an approximation."""

    kwarg: str
    label: str
    summary: str
    drift: float
    default: bool = False
    corrects: int = 0


# The line between a feature that changes only the last digits and one that
# moves the answer (Steve, 11-09): 1e-6 relative, below which a five-figure
# printout reads the same. Tighter bounds (1e-12, 1e-9) are for refactors of
# one computation; a feature that redoes the physics is held to what a user
# can see. At or under it a feature is labelled faster and a server seed may
# turn it on by default; over it, it is labelled approximate and is on only
# when a request asks (`feature_seedable`). Both are offered wherever momwire
# serves them, the hosted app included.
LAST_DIGITS_DRIFT = 1e-6

# A declared drift of 1.0 or more is not a bound: momwire writes 1.0 for a
# feature that changes the answer on purpose, such as `nec2_end_cap`
# (momwire#2033), which swaps in NEC-2's free-end condition to compare with
# NEC-2 engines. It is not a speed option, so it is labelled as changing the
# answer rather than as faster, and like every feature over
# `LAST_DIGITS_DRIFT` no seed turns it on.
CHANGES_ANSWER_DRIFT = 1.0


def _derive_features(registry) -> dict[str, FeatureInfo] | None:
    """The offered features of momwire's ``FEATURES`` registry, or None when
    the registry predates momwire#1869 (no entry carries ``offer``) or
    describes one it offers incompletely: then nothing is half-derived and
    the hand-kept table stands."""
    entries = list(registry.values())
    if not entries or not all(hasattr(f, "offer") for f in entries):
        return None
    out = {}
    for f in entries:
        if not f.offer:
            continue
        kwarg = getattr(f, "kwarg", None)
        label = getattr(f, "label", "") or ""
        summary = getattr(f, "summary", "") or ""
        drift = getattr(f, "drift", None)
        try:
            drift = float(drift)
        except (TypeError, ValueError):
            return None
        if not (kwarg and label.strip() and summary.strip()) or not (
            math.isfinite(drift) and drift >= 0.0
        ):
            return None
        out[f.name] = FeatureInfo(
            kwarg,
            label.strip(),
            summary.strip(),
            drift,
            bool(getattr(f, "default", False)),
            int(getattr(f, "corrects", 0) or 0),
        )
    return out


def _registry_features() -> dict[str, FeatureInfo] | None:
    from ..mw import feature_registry

    return _derive_features(feature_registry() or {})


# None: this momwire's registry is not descriptive, so the adapter keeps its
# own copy of each feature's label (and the fallback table above names them).
FEATURE_INFO: dict[str, FeatureInfo] | None = _registry_features()


def _switches_for(info: dict[str, FeatureInfo] | None) -> dict[str, str]:
    """Each offered feature's server seed: ANTENNAKNOBS_<NAME>."""
    if info is None:
        return dict(_FALLBACK_SWITCHES)
    return {name: "ANTENNAKNOBS_" + name.upper() for name in info}


FEATURE_SWITCHES: dict[str, str] = _switches_for(FEATURE_INFO)


def feature_seedable(name: str) -> bool:
    """Whether the server's ANTENNAKNOBS_<NAME> may turn feature ``name`` on
    for a request that does not say. A feature whose declared drift is over
    `LAST_DIGITS_DRIFT` moves the answer, so it is only ever on when a request
    asks for it (Steve, 11-09: offered everywhere it is served, never on by
    default). The hand-kept table's features are all last-digit ones."""
    info = (FEATURE_INFO or {}).get(name)
    return info is None or info.drift <= LAST_DIGITS_DRIFT


def feature_default(name: str) -> bool:
    """Whether momwire runs offered feature ``name`` when a request says
    nothing (momwire#1951's ``Feature.default``), read from the installed
    registry. The hand-kept table's features are all off, as is every one
    on a momwire predating the field. Only consulted where the feature is
    served, i.e. certified here, which is where momwire's own default
    applies."""
    info = (FEATURE_INFO or {}).get(name)
    return info is not None and info.default


def seed_value(env: str) -> bool | None:
    """What server seed ``env`` says: True for ``1``/``on``, False for any
    other value (``0``, say: the way to turn a default-on feature off for
    the whole server), None when unset or empty (the default stands)."""
    value = os.environ.get(env, "").strip()
    if not value:
        return None
    return value in ("1", "on")


def feature_kwarg(name: str) -> str:
    """The solver keyword of offered feature ``name`` (its own name unless
    the registry says otherwise)."""
    if FEATURE_INFO is not None and name in FEATURE_INFO:
        return FEATURE_INFO[name].kwarg
    return name


def feature_served(solver_cls, name) -> bool:
    """Whether ``solver_cls`` takes momwire feature ``name`` and momwire
    certifies it where this process runs (the feature's reach). Both are
    live probes of the installed momwire, never a version comparison: below
    its reach a native feature refuses, and offering a python one there is
    Steve's call, so neither is offered."""
    if not _takes_kwarg(solver_cls, feature_kwarg(name)):
        return False
    from ..mw import feature_certified

    try:
        return feature_certified(name)
    except (ImportError, KeyError, ValueError):
        return False


def _z_fill_key(solver_cls, kwargs):
    """Digest of everything a solver's Z depends on: its class and the
    constructor kwargs, less the cancel token and every port voltage.

    The voltages are the only kwargs that differ between the port (Y) solver
    and the excited solver of one configuration, and they enter the RHS, never
    the operator; feed positions, junction ids and node-gap sites stay in the
    key. Pickled bytes compare exactly (a NaN per-wire loading entry included,
    where tuple equality would not), and anything that will not pickle
    returns None -- no sharing -- rather than a key that could collide."""
    stripped = {k: v for k, v in kwargs.items() if k != "cancel"}
    hint = kwargs.get("pair_reuse")
    if getattr(hint, "digest", b""):
        # The hint by its content digest (`structure.ReuseHint`): pickling its
        # members cost more than the rest of the key a hundred times over.
        stripped["pair_reuse"] = ("digest", hint.digest)
    stripped["feeds"] = [tuple(f[:-1]) for f in kwargs["feeds"]]
    if kwargs.get("junction_ports"):
        stripped["junction_ports"] = [j for j, _v in kwargs["junction_ports"]]
    if kwargs.get("node_gaps"):
        stripped["node_gaps"] = [(pl, end) for pl, end, _v in kwargs["node_gaps"]]
    try:
        blob = pickle.dumps(
            (solver_cls.__module__, solver_cls.__qualname__, stripped), protocol=5
        )
    except Exception:  # noqa: BLE001 — an unpicklable kwarg means no key, i.e. no sharing
        return None
    return hashlib.sha256(blob).digest()


# One process-wide LRU behind each engine's own held Z (`_share_z_fill`), for
# what the next request can reuse when the antenna did not move, which is
# what a station-chain knob does: it changes the network the reducer
# applies, never the antenna. Two kinds of entry share it:
#
# - ("Z", key): a filled Z operator, keyed exactly as the held Z is
#   (construction digest + live k triple), so a hit is the matrix a fresh
#   fill would produce;
# - ("Y", key): one frequency's swept port admittance (`_swept_y`).
#
# One byte budget bounds both (ANTENNAKNOBS_Z_CACHE_MB, 256 by default; 0
# turns the cache off), least recently used first whichever kind it is, so
# a network of thousands of ports, whose Y grows as their square, cannot
# outgrow it; an entry larger than the whole budget is never kept. Y entries
# are also capped at `_Y_CACHE_ENTRIES`. Entries are read-only; copies go
# out.
_FILL_CACHE: OrderedDict = OrderedDict()
_Z_CACHE_LOCK = threading.Lock()
_FILL_STATE = {"bytes": 0, "y": 0}
# At most this many frequencies' Y are kept (about twenty sweeps).
_Y_CACHE_ENTRIES = 1024


def _z_cache_cap() -> int:
    try:
        mb = float(os.environ.get("ANTENNAKNOBS_Z_CACHE_MB", "256"))
    except ValueError:
        mb = 0.0
    return int(max(mb, 0.0) * 2**20)


def _cache_take(keys):
    with _Z_CACHE_LOCK:
        out = []
        for key in keys:
            v = _FILL_CACHE.get(key)
            if v is not None:
                _FILL_CACHE.move_to_end(key)
            out.append(v)
        return out


def _drop(key) -> None:
    old = _FILL_CACHE.pop(key)
    _FILL_STATE["bytes"] -= old.nbytes
    if key[0] == "Y":
        _FILL_STATE["y"] -= 1


def _cache_put(items) -> None:
    cap = _z_cache_cap()
    with _Z_CACHE_LOCK:
        for key, v in items:
            if v.nbytes > cap:
                continue
            if key in _FILL_CACHE:
                _drop(key)
            _FILL_CACHE[key] = v
            _FILL_STATE["bytes"] += v.nbytes
            if key[0] == "Y":
                _FILL_STATE["y"] += 1
        while _FILL_STATE["bytes"] > cap and _FILL_CACHE:
            _drop(next(iter(_FILL_CACHE)))
        while _FILL_STATE["y"] > _Y_CACHE_ENTRIES:
            _drop(next(k for k in _FILL_CACHE if k[0] == "Y"))


def _z_cache_get(live):
    return _cache_take([("Z", live)])[0]


def _z_cache_put(live, Z) -> None:
    _cache_put([(("Z", live), Z)])


def clear_z_cache() -> None:
    with _Z_CACHE_LOCK:
        _FILL_CACHE.clear()
        _FILL_STATE.update(bytes=0, y=0)


# A swept Y is cached per (construction digest, k), not per sweep, because
# /sweep sizes its chunks by measured time, so a faster repeat chunks
# differently. That is sound because a swept point's Y is that point's own:
# the one feature that shares work across a sweep, transmitted_anchors,
# blends anchors at fixed frequencies (F_REF * 1.1**j), whatever band asked.


def _y_cache_base(solver):
    """The digest a swept Y is keyed on beside its k: the construction kwargs
    less the wavelength the solver was built at, which a sweep overrides per
    point (`impedance_sweep` builds each /sweep chunk's solver at that
    chunk's first frequency). B-spline only, where the swept Y is measured to
    be independent of it, bit for bit (test_y_cache_station_sweep.py pins
    that); any other family is not cached."""
    construct = getattr(solver, "_ak_construct", None)
    if construct is None or not _z_fill_shareable(solver):
        return None
    cls, kwargs = construct
    return _z_fill_key(cls, {k: v for k, v in kwargs.items() if k != "wavelength"})


def _swept_y(solver, k_array):
    """The solver's swept port admittance (`mw.swept_y`) as complex128, each
    frequency served from `_FILL_CACHE` when the same configuration has swept
    it; the rest are solved in one swept call, in their order."""
    k_array = np.asarray(k_array, dtype=float)
    base = _y_cache_base(solver)
    if base is None or _z_cache_cap() == 0:
        return mw.swept_y(solver, k_array)
    keys = [("Y", (base, float(k))) for k in k_array]
    kept = _cache_take(keys)
    missing = [i for i, Y in enumerate(kept) if Y is None]
    if missing:
        solved = mw.swept_y(solver, k_array[missing])
        fresh = []
        for row, i in enumerate(missing):
            frozen = solved[row].copy()
            frozen.flags.writeable = False
            kept[i] = frozen
            fresh.append((keys[i], frozen))
        _cache_put(fresh)
    return np.stack([Y.copy() for Y in kept])


def _z_fill_live(solver):
    """The part of a Z fill's key read at FILL time, not construction: the
    frequency triple momwire's sweeps rebind on the instance (`_set_k`)."""
    return (float(solver.k), float(solver.omega), float(solver.wavelength))


def _captures_advisories(fn):
    """Record momwire's advisories raised inside one engine call.

    Applied to the engine methods that reach the solver rather than to a
    single choke point, because there is no single one: the adapter drives
    impedance, sweeps, patterns, currents and diagnostics separately, and each
    constructs its own solver.
    """

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        rec = getattr(self, "_advisory_recorder", None)
        if rec is None:
            rec = self._advisory_recorder = _AdvisoryRecorder()
        captured: list = []
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                try:
                    return fn(self, *args, **kwargs)
                finally:
                    # Copy, then absorb OUTSIDE the block. `caught` is the very
                    # list `record=True` appends to, so re-emitting a
                    # non-momwire warning while iterating it appends to it —
                    # an infinite loop, which is what the first version did.
                    # Absorbing outside also puts the re-emitted warnings in
                    # front of the CALLER's filters, which is the whole point
                    # of passing them on.
                    captured = list(caught)
        finally:
            rec.absorb(captured)

    return wrapper


# --- the faceted-terrain far-field composers ------------------------------
#
# `terrain_utd_power` is module-level rather than a method because it uses no
# engine state at all — only the moment set, the direction grid and the
# terrain — and because it now has a SECOND caller: the web layer's
# arbitrary-direction cuts path (`web/server.py::_mag2_at_directions`). That
# path used to mirror the specular composer in a second implementation; the
# diffracted field is not something to mirror twice, so it calls this.
#
# Callable on any slice of a grid: measured bit-identical column by column
# against the whole grid on the levee and the 45-degree hillside, which is
# what lets a caller holding an unstructured direction set group it by azimuth
# and evaluate each group here with the azimuth it belongs to.


def terrain_utd_power(
    terrain,
    sec_idx,
    mid,
    dr,
    i_mid,
    k,
    omega,
    theta,
    phi,
    rhat,
    h_hat,
    v_hat,
    M_perp,
    z0,
    h_ref,
    m_below=None,
):
    """|M_perp|² over the (theta, phi) grid for a faceted terrain with
    shadowing, exact tilted-mirror reflections and UTD wedge diffraction
    (issue #1373; the ray geometry lives in ``terrain_utd``).

    Every segment is its own source. That is what makes the sum
    continuous for an antenna of finite size: a 10 m mast below a crest
    20 m up and 20 m away has its shadow boundary smeared from 27° to
    45° across its height, and switching the whole antenna at one
    reference angle leaves a step no single diffraction term can patch.
    Per segment, per azimuth column (the segment's position projected
    onto the cut), per elevation:

    * the direct radiation is kept where the segment's ray clears the
      profile;
    * every specular path (single, and double for concave corners)
      contributes the segment's image across the facet planes in order —
      positions and current direction mirrored, so a vertical mast
      reflecting off a 45° slope has the horizontal image it should —
      with the product of the facets' Fresnel coefficients at the local
      incidence angles, in the composer's h/v basis;
    * every break between facets adds the segment's UTD-diffracted field:
      its moment split into the edge-parallel (soft) and in-plane (hard)
      components, times the heuristic wedge coefficients (Luebbers'
      lossy faces, Holm's reflection-count weighting on the concave
      terms), times ``exp(-jk s')/sqrt(s')`` and the edge's position
      phase, where the incident and diffracted legs are clear.

    Columns are processed in chunks so the (theta, column, segment)
    arrays stay a few hundred megabytes at the largest catalog decks.
    ``h_ref`` is kept in the signature for the caller; the per-segment
    treatment does not use a reference height.

    ``M_perp`` fixes the output shape only — this composer recomputes the
    direct term per segment rather than correcting a reflected wave onto a
    caller's, which is why the buried elements' transmitted moment arrives
    separately as ``m_below`` (issue #1341) and is summed into the total
    field, not into the power. ``mid``/``dr``/``i_mid`` are then the
    above-ground elements alone: a buried segment has no shadow boundary,
    no specular image and no wedge term on this terrain — it is already
    placed through the interface.
    """
    from .. import terrain_utd as utd  # noqa: PLC0415 — keeps terrain_utd import-light

    del h_ref
    psi = np.pi / 2.0 - theta  # elevation per row
    T = theta.shape[0]
    N = mid.shape[0]
    cos_p, sin_p = np.cos(phi), np.sin(phi)
    weighted = i_mid[:, None] * dr  # (N, 3)
    skip = getattr(utd, "_debug_skip", set())
    total = np.zeros_like(M_perp)
    back_idx = terrain.sector_for(np.degrees(phi) + 180.0)
    pairs = sorted({(int(a), int(b)) for a, b in zip(sec_idx, back_idx, strict=True)})
    chunk = max(1, int(1.5e5 // max(T * N, 1)))
    for fi, bi in pairs:
        cut = utd.build_cut(terrain.sectors[fi], terrain.sectors[bi])
        all_cols = np.nonzero((sec_idx == fi) & (back_idx == bi))[0]
        for c0 in range(0, all_cols.size, chunk):
            cols = all_cols[c0 : c0 + chunk]
            C = cols.size
            cp, sp = cos_p[cols], sin_p[cols]
            rh = rhat[:, cols, :]  # (T, C, 3)
            hh = h_hat[:, cols, :]
            vv = v_hat[:, cols, :]
            # each segment's position in this column's cut: x along the
            # azimuth, z above the crest plane
            x_cut = (
                mid[None, :, 0] * cp[:, None] + mid[None, :, 1] * sp[:, None]
            )  # (C, N)
            z_cut = np.broadcast_to(mid[None, :, 2] - z0, (C, N))
            src = np.stack([x_cut, z_cut], axis=-1).reshape(-1, 2)  # (C*N, 2)

            def _tcn(arr_pt, C=C, N=N, T=T):
                # (C*N, T) -> (T, C, N)
                return arr_pt.reshape(C, N, T).transpose(2, 0, 1)

            phase = k * np.einsum("tcx,nx->tcn", rh, mid)
            E_dir = np.exp(1j * phase)
            # 1. direct radiation, shadowed per segment
            vis = _tcn(utd.direct_visible(cut, psi, src=src))
            if "direct" in skip:
                vis = np.zeros_like(vis)
            M = np.einsum("tcn,nx->tcx", E_dir * vis, weighted)
            M -= np.sum(M * rh, axis=-1)[..., None] * rh
            acc = M

            # 2. specular paths, single and double
            refls = [] if "refl" in skip else utd.reflections(cut, psi, src=src)
            for r in refls:
                m_refl = len(r.planes)
                mid_i = np.broadcast_to(mid[None, :, :], (C, N, 3)).copy()
                dr_i = np.broadcast_to(dr[None, :, :], (C, N, 3)).copy()
                for pl in r.planes:
                    n3 = np.stack(
                        [pl.n[0] * cp, pl.n[0] * sp, np.full_like(cp, pl.n[1])],
                        axis=-1,
                    )  # (C, 3)
                    p03 = np.stack(
                        [
                            pl.p0[0] * cp,
                            pl.p0[0] * sp,
                            np.full_like(cp, z0 + pl.p0[1]),
                        ],
                        axis=-1,
                    )
                    dn = np.einsum("cnx,cx->cn", mid_i - p03[:, None, :], n3)
                    mid_i = mid_i - 2.0 * dn[..., None] * n3[:, None, :]
                    ddn = np.einsum("cnx,cx->cn", dr_i, n3)
                    dr_i = dr_i - 2.0 * ddn[..., None] * n3[:, None, :]
                # the PEC image flips the current once per mirror
                w_i = ((-1.0) ** m_refl) * i_mid[None, :, None] * dr_i  # (C, N, 3)
                E = np.exp(1j * k * np.einsum("tcx,cnx->tcn", rh, mid_i)) * _tcn(r.mask)
                comp_h = np.einsum("cnx,tcx->tcn", w_i, hh)  # h-component per segment
                comp_v = np.einsum("cnx,tcx->tcn", w_i, vv)
                rho_h = np.ones((T, C, N), dtype=complex)
                rho_v = np.ones((T, C, N), dtype=complex)
                for pl, cti in zip(r.planes, r.cos_tis, strict=True):
                    cos_ti = _tcn(cti)
                    eps_c = pl.eps_r - 1j * pl.sigma / (omega * EPS0)
                    # eps_c - sin^2 spelled as (eps_c - 1) + cos^2 so that at
                    # eps_c = 1 Q is exactly cos_ti and the image coefficient
                    # is exactly zero (AK#1545)
                    Q = np.sqrt(eps_c - 1.0 + cos_ti * cos_ti)
                    rho_h = rho_h * (cos_ti - Q) / (cos_ti + Q)
                    rho_v = rho_v * (eps_c * cos_ti - Q) / (eps_c * cos_ti + Q)
                # one mirror: reflected_h = -rho_h M_h (PEC sign convention);
                # m mirrors: (-1)^m times the product of the coefficients
                S_v = np.sum(E * rho_v * comp_v, axis=-1)  # (T, C)
                S_h = ((-1.0) ** m_refl) * np.sum(E * rho_h * comp_h, axis=-1)
                acc = acc + S_v[..., None] * vv + S_h[..., None] * hh

            # 3. UTD diffraction at the facet breaks
            diffs = (
                []
                if "diff" in skip
                else utd.diffractions(cut, psi, k=k, omega=omega, src=src)
            )
            h3 = hh[0]  # (C, 3): h_hat does not depend on theta
            for d in diffs:
                dd = d.d.reshape(C, N, 2)
                d3 = np.stack(
                    [
                        dd[..., 0] * cp[:, None],
                        dd[..., 0] * sp[:, None],
                        dd[..., 1],
                    ],
                    axis=-1,
                )  # (C, N, 3)
                v_in = np.cross(d3, h3[:, None, :])  # (C, N, 3)
                E_h = np.einsum("nx,cx->cn", weighted, h3)  # (C, N)
                E_v = np.einsum("nx,cnx->cn", weighted, v_in)
                re3 = np.stack(
                    [
                        d.wedge.p[0] * cp,
                        d.wedge.p[0] * sp,
                        np.full_like(cp, z0 + d.wedge.p[1]),
                    ],
                    axis=-1,
                )
                ph_out = np.exp(1j * k * np.einsum("tcx,cx->tc", rh, re3))  # (T, C)
                gate = _tcn(d.mask)
                S_s = np.sum(_tcn(d.D_soft) * gate * E_h[None, :, :], axis=-1) * ph_out
                S_hd = np.sum(_tcn(d.D_hard) * gate * E_v[None, :, :], axis=-1) * ph_out
                acc = acc + S_s[..., None] * hh + S_hd[..., None] * vv
            total[:, cols, :] = acc
    if m_below is not None:
        total = total + m_below
    return np.sum(total.real**2 + total.imag**2, axis=-1)


def _has_batched_sweep(solver_cls) -> bool:
    """Whether a momwire solver class carries the batched sweep entry points
    `impedance_sweep` relies on. Every served basis but the pulse family does;
    `HarringtonSolver` / `PulseSolver` solve one wavenumber at a time."""
    return hasattr(solver_cls, "compute_impedance_swept") and hasattr(
        solver_cls, "compute_y_matrix_swept"
    )


class MomwireEngine(SimulationEngine):
    supports_far_field = True

    def __init__(
        self,
        builder,
        *,
        solver=BSplineSolver,
        wire_radius=0.0005,
        solver_kwargs=None,
        ground=None,
        ground_z=0.0,
        extended_kernel=False,
        extended_kernel_default=False,
        exact_kernel=None,
        pair_reuse=None,
        features=None,
        cancel=None,
    ):
        """
        features:
          ``{name: bool}`` for momwire's pass-through features
          (`FEATURE_SWITCHES`). An unset or None entry reads the feature's
          ``ANTENNAKNOBS_<NAME>`` (``1`` on, any other value off), and when
          that is unset too takes momwire's own default for it
          (`feature_default`: off, unless momwire#1951 promoted it). A
          served feature is always passed explicitly, ``False`` included; a
          feature the solver does not take, or that momwire does not
          certify here (`feature_served`), is passed nothing.

        pair_reuse:
          Fill each repeated edge-pair block once and copy it (AK#2165 stage
          2, momwire#1809): the engine finds its own mesh's congruent edge
          pairs (`structure.pair_reuse_hint`) once and hands them to the
          solver, which checks each against its geometry before copying. The
          switch is momwire's one umbrella: its parts (bs2's
          ``offset_reuse``) are on with it, which momwire resolves from
          ``pair_reuse`` alone (momwire#1982, #2063 step 4), so none is
          passed. Z moves by a few ulp. None reads ``ANTENNAKNOBS_PAIR_REUSE`` (``1`` on;
          default off). Ignored by a solver that takes neither.

        solver:
          A momwire solver class — BSplineSolver (default), SinusoidalSolver,
          SinusoidalGalerkinSolver, the fast BSpline subclasses
          (HMatrixSolver, ArrayBlockSolver), or RazorSolver.
          Different bases trade speed vs impedance fidelity; on the hentenna
          sinusoidal is typically closer to PyNEC at modest segmentation.
          SinusoidalGalerkinSolver is the same three-term basis as
          SinusoidalSolver tested variationally instead of point-matched
          (momwire#182): it costs more per fill and buys coarse-mesh
          reactance accuracy, and it closes most of the sin↔bs2 gaps this
          repo tracked as basis effects — see momwire
          docs/sinusoidal-galerkin-instrument-report.md.
          RazorSolver is the NEC-5 formulation twin (momwire#309/#432): a
          tent basis tested by NEC-5's own razor-blade (mixed-potential
          path) rule — see momwire/docs/razor-solver.md and this repo's
          `/reference/solver` doc for the measured performance guidance.
          `solver_kwargs={"nec5_quadrature": True}` (the CLI's
          `momwire:razor2p`) is the interactive lane and the only one on
          the CLI roster. The default Gauss-Legendre quadrature — the much
          slower convergence/certification lane — is off the roster since
          momwire#753 (2026-09-02); reach it by constructing
          `RazorSolver(...)` directly.
        solver_kwargs:
          Dict of solver-specific kwargs passed straight to the constructor
          (e.g. `{"degree": 1}` for BSplineSolver, `{"n_qp_const": 16}` for
          SinusoidalSolver, or `{"nec5_quadrature": True}` for RazorSolver).
          None = solver defaults.
        extended_kernel:
          NEC's extended thin-wire kernel — the `EK` card (issue #849,
          momwire >= 0.26.0). False (the default) is the reduced kernel every
          release before this one solved with, and the reduced path passes no
          `extended_kernel` kwarg at all, so an EK-off solve stays bit-identical
          to older pins. True moves the on-axis Green's function to NEC's O(a²)
          tube expansion, which matters exactly where the thin-wire
          approximation is under strain: it is a fraction of a percent at
          Δ/a > 10 and several percent below Δ/a ~ 3.
          `solver_kwargs={"extended_kernel": ...}` is accepted as the same
          knob (a local web instance forwards model_options verbatim) and is
          folded into this option rather than reaching the constructor twice.
          One combination refuses (singular enrichment) — see
          `_extended_kernel_refusal`; the refusal is raised HERE, at engine
          construction, not from inside a fill.
        extended_kernel_default:
          The extended kernel as a DEFAULT rather than a request (AK#1891: a
          deck read as NEC-4 or NEC-5; AK#1893: on the web, a NEC-2 deck's EK
          card). On, unless this basis or this deck
          refuses it — the basis itself, singular enrichment, a buried wire,
          a radius step at a junction — and then the reduced kernel, with an
          "ExtendedKernel" advisory naming the refusal. Ignored when
          `extended_kernel` is on, which still refuses.
        exact_kernel:
          The exact ring kernel on coaxial pairs (momwire#1408): "auto",
          "on" or "off" (True/False accepted). None — not said — is "auto"
          wherever the basis serves it (the B-spline basis on a momwire that
          declares ``EXACT_KERNEL_CHOICES``) and nothing at all elsewhere, so
          an older momwire and every other basis solve exactly as before.
          "auto" engages where some segment is shorter than 3 radii and the
          route serves the kernel (not buried, not enrichment, not the sector
          route); the pairs across a bend keep the kernel ``extended_kernel``
          selects, a ~1e-4 relative step at a = 50 mm (momwire#1413). "on" or
          "auto" asked of a basis that does not serve it is refused HERE, by
          name; "off" is always satisfied. ``solver_kwargs={"exact_kernel":
          ...}`` is folded into this option. What ran is
          ``exact_kernel_ran``.
        ground:
          None or "free"           — no ground (default)
          "pec"                    — PEC plane at z=ground_z (image method)
          ("finite", eps_r, sigma) — far-field uses PEC image + Fresnel
                                     coefficients on the reflected component.
                                     The impedance solve uses momwire's TRUE
                                     Sommerfeld ground (NEC gn 2 style,
                                     ground_model="sommerfeld") on every
                                     momwire solver (momwire >= 0.8.0:
                                     BSpline dense, Sinusoidal field-based,
                                     HMatrix/ArrayBlock fast paths) — the
                                     accurate-at-any-height model.
          ("finite-fast", eps_r, sigma) — the reflection-coefficient model
                                     (NEC gn 0 style, ground_eps) on every
                                     solver that supports it. Matches
                                     "finite" to ~2 ohm above ~0.1λ heights
                                     but diverges hard below (~22 ohm at
                                     0.05λ, >100 ohm at 0.02λ).
          ("mininec", eps_r, sigma) — EZNEC's "Real, MININEC type" ground
                                     (AK#1655): currents and impedance over
                                     the PEC image, exactly as "pec"; only
                                     the far field sees the medium, through
                                     the same Fresnel reflection "finite"
                                     uses. NEC-5's bare GD, NEC-2's GN 1 +
                                     GD with the pattern in cliff mode.
          ("terrain", Terrain)     — faceted-terrain far field (issue #534,
                                     antennaknobs.terrain): per-direction
                                     specular-facet reflection with per-facet
                                     media and height offsets (levee/ridge
                                     QTHs). The impedance solve runs flat
                                     Sommerfeld with the crest medium; the
                                     single-flat-facet terrain reproduces
                                     ("finite", eps_r, sigma) exactly.
        """
        super().__init__(builder)

        # Cooperative-cancellation token (momwire.CancelToken or None). Forwarded
        # into every solver construction so a mid-solve cancel aborts the C++
        # fill / Python checkpoints, and polled between this engine's own phases.
        self._cancel = cancel
        self._solver = solver
        self._solver_kwargs = dict(solver_kwargs) if solver_kwargs else {}
        # The kernel knob has two spellings — the named option and a
        # solver_kwargs entry (a local web instance forwards model_options
        # verbatim, and `_make_solver` splices solver_kwargs LAST, so leaving
        # it in place would let it silently win over a per-call override).
        # Fold them into one flag, validated once.
        self._extended_kernel = bool(
            self._solver_kwargs.pop("extended_kernel", False)
        ) or bool(extended_kernel)
        if self._extended_kernel:
            self._require_extended_kernel()
        # The exact ring kernel (momwire#1408), folded the same way.
        asked_exact = normalize_exact_kernel(
            self._solver_kwargs.pop("exact_kernel", None)
        )
        if exact_kernel is not None:
            asked_exact = normalize_exact_kernel(exact_kernel)
        served = exact_kernel_served(self._solver)
        if asked_exact in (True, "auto") and not served:
            raise NotImplementedError(exact_kernel_refusal(self._solver))
        # momwire's value to pass, or None to pass nothing: off is momwire's
        # own default, so an off solve passes exactly what it did before.
        self._exact_kernel = (
            ("auto" if asked_exact is None else asked_exact or None) if served else None
        )
        # What each constructed solver resolved to (`exact_kernel_ran`).
        self._exact_kernel_seen = set()
        # Repeated edge-pair reuse (AK#2165), folded like the kernels.
        asked_reuse = self._solver_kwargs.pop("pair_reuse", None)
        if pair_reuse is not None:
            asked_reuse = pair_reuse
        if asked_reuse is None:
            asked_reuse = os.environ.get("ANTENNAKNOBS_PAIR_REUSE", "") in ("1", "on")
        self._pair_reuse = bool(asked_reuse) and _takes_pair_reuse(self._solver)
        # Whether the solver finds its own classes and so is handed ``True``
        # rather than the edge-pair hint (AK#2279); decided once, on the
        # class the engine was given.
        self._pair_reuse_hintless = self._pair_reuse and not _pair_reuse_needs_hint(
            self._solver
        )
        self._pair_reuse_hint_cache = None
        # Pass-through features, folded the same way: the request, else the
        # server seed, else momwire's own default for it (AK#2317). Every
        # served one reaches the constructor as an explicit True or False,
        # never as an absence: since momwire#1951 a feature can be on by
        # default, and an unticked box must still turn it off.
        self._feature_kwargs = {}
        for name, env in FEATURE_SWITCHES.items():
            asked = self._solver_kwargs.pop(name, None)
            if (features or {}).get(name) is not None:
                asked = features[name]
            if asked is None:
                seeded = seed_value(env)
                # a seed may always turn a feature off; only a seedable one on
                if seeded is False or (seeded and feature_seedable(name)):
                    asked = seeded
            if asked is None:
                asked = feature_default(name)
            if feature_served(self._solver, name):
                self._feature_kwargs[feature_kwarg(name)] = bool(asked)
        # The sector route is not a registry switch (momwire registers it
        # unoffered) and reaches here only as a True from the request. Since
        # momwire#2152 an absent keyword defers to MOMWIRE_X_ROTATIONAL_SYMMETRY,
        # so an unticked box is passed as False: the server's environment must
        # not choose the route for a request that said no.
        if "rotational_symmetry" not in self._solver_kwargs and _takes_kwarg(
            self._solver, "rotational_symmetry"
        ):
            self._solver_kwargs["rotational_symmetry"] = False
        # Per-instance parity: sinusoidal wants odd, bs2 depends on
        # degree. Set before _coerce_wire_tuples runs.
        self.segment_parity = _parity_for_solver(self._solver, self._solver_kwargs)
        # A solver with a grid parity meshes a positioned port the way its
        # reference engines do (AK#1519): the centre family (odd) gives each
        # port the middle of a short piece of its own, as PyNEC and NEC-2 do;
        # the knot family (even) cuts the wire at every port and feeds the
        # knot the pieces share through a series node gap, as NEC-5 does.
        # Only a wire whose ports are not all sites of its own count is split
        # (`_coerce_wire_tuples`). "any" parity keeps every wire whole.
        self.splits_wire_at_feed = self.segment_parity in ("odd", "even")
        # AK#2397: with feed_break on, the degree-2 B-spline family feeds an
        # interior knot of the wire's own count exactly as momwire's NEC-5 seam
        # cuts there, so a port there is a site and the wire keeps its count.
        # Otherwise a NEC-5 deck's knot source one segment from a junction is
        # re-meshed (12 segments became 3 + 10), which with feed_break on left
        # Z 0.43 % off the drop-in instead of 0.06 %.
        self.knot_sites = _knot_sites_for_solver(
            self._solver,
            self._solver_kwargs,
            self._feature_kwargs.get(feature_kwarg("feed_break"), False),
        )
        # AK#2397 (b): on a deck read as NEC-5 the same family spells a knot
        # port as the drop-in does, a cut plus a node gap, whatever feed_break
        # says; on such a wire this supersedes `knot_sites`.
        self.knot_cuts = _knot_cuts_for_solver(
            self._solver,
            self._solver_kwargs,
            getattr(builder, "file_deck_parsed", None),
        )
        # The plane a knot cut must not leave inside a vertex port's piece:
        # the plane split keeps such a piece whole (`whole_wire_names`), and
        # momwire refuses a polyline through the interface.
        self._cut_plane_z = ground_z if _normalise_ground(ground) is not None else None

        # build_wires() must run before build_tls() — a build_tls design may
        # populate self.tls inside build_wires() (the legacy path, exercised by
        # the tests/fixtures/delta_looparray_with_tls oracle; no catalog design
        # uses build_tls anymore).
        wires = builder.build_wires()
        # The design's own tuples, before any coercion or split: the axis
        # `current_convergence` measures each wire on (AK#2467), kept so a
        # reader needs no second build_wires (a sandbox run on a .py design).
        self._design_tups = tuple(wires)
        # Read before the coercion so a vertex-only wire keeps its count
        # (`_parity_exempt_names`), then meshed: a split port names its piece.
        network = builder.build_network()
        self._vertex_only_names = vertex_only_names(network)
        tups = self._coerce_wire_tuples(wires)
        self._network = self._network_as_meshed(network)
        self._tls = [] if self._network is not None else list(builder.build_tls())

        # Resolve TL endpoint tags into augmented tups: any tag whose ev was
        # nullified gets a passive feed (V=0) so momwire assembles the full
        # multi-port Y matrix. Driven ports keep their original voltages.
        augmented_tags = set()
        if self._tls:
            tups = list(tups)
            for tag1, _seg1, tag2, _seg2, _z0, _length in self._tls:
                for tag in (tag1, tag2):
                    t = tups[tag - 1]
                    if t[3] is None:
                        # Preserve any name/spec fields while nullifying the
                        # feed (as_wire keeps them; only ex changes).
                        tups[tag - 1] = as_wire(t)._replace(ex=0 + 0j)
                        augmented_tags.add(tag)

        # End ports (issue #579): PortAtEnd entries resolve to junction-node
        # ports (momwire#172). Collected before translation so the geometry
        # layer can synthesize the end junctions and leave those wires
        # gapless. Order of appearance in net.ports fixes the engine's
        # end-port ordering everywhere.
        self._end_ports = (
            [
                (name, port.wire, port.end)
                for name, port in self._network.ports.items()
                if isinstance(port, PortAtEnd)
            ]
            if self._network is not None
            else []
        )
        # Vertex ports (issue #898): PortAtVertex entries resolve to series
        # node gaps (momwire#305). Same boundary-forcing translation as end
        # ports — the difference is what the port becomes on the solver: a
        # node gap addresses the polyline MEMBER (wire-end), not the
        # junction's KCL row.
        self._vertex_ports = (
            [
                (name, port.wire, port.end)
                for name, port in self._network.ports.items()
                if isinstance(port, PortAtVertex)
            ]
            if self._network is not None
            else []
        )

        # Hoisted above the walk (issue #1108): the translation now needs to
        # know where the interface is, and this is a pure function of the
        # `ground` argument.
        self._ground = _normalise_ground(ground)
        self._refuse_ge_minus_one_contact(self._ground)
        self._ground_z = ground_z if self._ground is not None else None

        # Issue #1346: a straight wire crossing the plane mid-span becomes
        # two wires meeting IN it, which the boundary-ends rule below then
        # turns into the crossing junction momwire serves. Indices stable.
        # Gap ports (AK#1469): each PortOnWire becomes one feed at its own
        # position on the wire it names, so several ports can share a wire.
        # None (no network) keeps the translator's one-feed-per-named-wire rule.
        gap_ports = gap_ports_of(self._network)
        # The split carries a driven wire's gap ports to the piece that holds
        # them (issue #2126), so it reads them first.
        tups, gap_ports = split_wires_at_plane_with_ports(
            tups,
            self._ground_z,
            gap_ports,
            keep_whole=whole_wire_names(
                self._network, self._end_ports + self._vertex_ports
            ),
        )
        self._named_wires = [as_wire(t).name for t in tups]
        self._fill_tally = FillTally()
        self._fill_authored = self._authored_wire_names(tups)
        translated = flat_wires_to_polylines(
            tups,
            gap_ports=gap_ports,
            end_ports=[(w, e) for _n, w, e in self._end_ports]
            + [(w, e) for _n, w, e in self._vertex_ports],
            boundary_ends=_ends_in_the_plane(tups, self._ground_z),
        )
        self._polylines = translated["polylines"]
        self._edge_segments = translated["edge_segments"]
        self._polyline_specs = translated["polyline_specs"]
        self._feeds = translated["feeds"]
        self._feed_names = translated["feed_names"]
        self._feed_edges = translated["feed_edges"]
        self._junctions = translated["junctions"]
        # A buried deck on a family with no buried fill, refused HERE with the
        # sentence the solver's own row declares (momwire#814). Raised at
        # construction for the reason `_extended_kernel_refusal` is: the
        # engine can say no BEFORE a fill is attempted, so the caller's error
        # path reports a named refusal instead of a bare ValueError out of the
        # middle of momwire. Before this, `MomwireEngine(buried_deck,
        # solver=RazorSolver)` constructed cleanly and failed at solve time
        # with an internal message.
        buried = _buried_refusal(
            self._solver, self._polylines, self._junctions, self._ground_z
        )
        if buried is not None:
            raise ValueError(
                f"{getattr(self._solver, '__name__', self._solver)} cannot "
                f"solve this design's buried geometry: {buried}"
            )
        # Junction index per end port, in self._end_ports order.
        self._end_port_junctions = [
            translated["end_port_junctions"][(w, e)] for _n, w, e in self._end_ports
        ]
        # (polyline_idx, "start"|"end") per vertex port, in order — what
        # momwire's node_gaps= addresses.
        self._vertex_port_members = [
            translated["end_port_members"][(w, e)] for _n, w, e in self._vertex_ports
        ]
        # Vertex-port sign convention (AK#1608), the same congruence #580
        # applies to gap feeds and for the same reason. momwire's node gap
        # reports the current flowing FROM the node INTO the named wire; a
        # branch stamped onto that port is authored in the other convention —
        # the current ALONG the named wire's own p0->p1 direction. The two
        # agree at p0 and are opposite at p1, so sigma = +-1 per vertex port,
        # applied as V_solver = sigma.V_port going in and Y_port =
        # sigma.Y_solver.sigma coming out.
        #
        # The sign is read off the AUTHORED end, not off the polyline member
        # `_vertex_port_members` records. A walker that traverses the piece
        # against the authored direction flips momwire's own sigma a second
        # time, and the two flips cancel: authored p0 is +1 whether it landed
        # on the polyline's "start" or its "end". The two readings genuinely
        # differ — 6 of the 58 vertex ports in momwire's EZNEC corpus sit on a
        # reversed walk (0063/0064 and 0081-0084) — and the member reading
        # would move 0081, whose two driven vertex ports are both authored p0.
        self._vertex_dirs = [
            1.0 if e == "p0" else -1.0 for _n, _w, e in self._vertex_ports
        ]
        # Distributed-port expansion (issue #477): None until _init_network
        # finds a PortOnWire(distributed=True); every other path treats the
        # feed list 1:1.
        self._feed_W = None
        self._exp_feed_pos = None
        # Port sign normalization (issue #580): the polyline walker may
        # traverse a port edge against its authored p0->p1 direction, and a
        # delta-gap feed's sign convention follows the WALK. d_k = +-1 per
        # feed records which; normalizing every port to the authored
        # direction is the diagonal congruence Y_port = D.Y_walk.D with the
        # matching V_walk = D.V_port on applied voltages — both realised by
        # folding d_k into the feed weight matrix W (built sign-only here;
        # rebuilt sign-aware with the distributed-port expansion in
        # _init_network). With W = D, _solver_feeds applies D going in and
        # _contract_y applies D..D coming out, so every consumer (network
        # reducer, legacy build_tls stamps, plain multi-feed excitation)
        # sees the authored convention.
        self._feed_dirs = [int(d) for d in translated["feed_dirs"]]
        if any(d != 1 for d in self._feed_dirs):
            self._build_feed_expansion(set())
        # Wire material (issues #316/#388): a design-declared WireSpec
        # supplies the default conductor radius plus the distributed-loading
        # kwargs; per-wire specs on individual Wire entries override it wire
        # by wire. Precedence for the default radius: an explicit non-default
        # `wire_radius` (the web model-options control) wins over
        # build_wire_material(); the stock 0.0005 acts as "auto" so a spec
        # design's skin-effect loss is computed at its real radius. An
        # explicit per-wire spec beats both — the web override only moves
        # the default.
        self._wire_spec = builder.build_wire_material()
        if wire_radius != 0.0005 and wire_radius is not None:
            default_radius = wire_radius
        elif self._wire_spec is not None:
            default_radius = self._wire_spec.radius
        else:
            default_radius = 0.0005
        specs = self._polyline_specs
        if any(s is not None for s in specs):
            # Per-wire radii (momwire#147, momwire >= 0.13.0 — all four
            # solver bases): one entry per polyline, passed straight
            # through as momwire's wire_radius array. A uniform list is
            # collapsed to the scalar (momwire does the same internally;
            # keeping the engine's readouts scalar preserves the
            # pre-#147 API surface for uniform designs).
            radii = [s.radius if s is not None else default_radius for s in specs]
            if len(set(radii)) == 1:
                self._wire_radius = radii[0]
            else:
                self._wire_radius = radii
        else:
            self._wire_radius = default_radius
        # AK#1891: a deck's default kernel (its dialect's, or on the web a
        # NEC-2 EK card's, AK#1893), resolved once the geometry is known,
        # since two of its refusals are about the deck.
        self._kernel_notes = []
        if extended_kernel_default and not self._extended_kernel:
            why, cause = self._extended_kernel_default_refusal()
            if why is None:
                self._extended_kernel = True
            else:
                # AK#1996: plain words throughout. The solver's own
                # refusal is for developers: kept on the engine and logged,
                # never shown. Debug level: an optimizer builds many engines.
                self._kernel_default_refusal = why
                _logger.debug(
                    "extended kernel default not served by %s (%s): %s",
                    getattr(self._solver, "__name__", self._solver),
                    cause,
                    why,
                )
                source, dialect = _kernel_default_source(builder)
                summary, details = advisory_words.extended_kernel_fallback(
                    cause, source, dialect, self._kernel_fallback_facts(cause)
                )
                self._kernel_notes.append(
                    {"category": "ExtendedKernel", "text": details, "summary": summary}
                )
        # Distributed loading rides only the solvers that model it; warn
        # once (not raise) so a matched-basis sinusoidal comparison of a
        # lossy design still solves — as the ideal wire, stated plainly.
        # `self._ground_z`, not the raw argument: the argument defaults to 0.0
        # even over free space, and a free-space deck has no interface for a
        # jacketed wire to lie near.
        _require_coated_wire_support(
            self._polylines, self._polyline_specs, self._ground_z
        )
        self._loading_kwargs = {}
        spec = self._wire_spec
        if any(s is not None for s in specs):
            # Per-wire loading (issue #388): one entry per polyline, NaN
            # switching the effect off for that wire (momwire's
            # normalize_per_wire convention). A wire without its own spec
            # inherits the design default. Skin loss is evaluated at each
            # wire's own radius since momwire#147 (the solver receives
            # the same per-wire radius array as the kernels).
            eff = [s if s is not None else spec for s in specs]
            nan = float("nan")
            cond = np.array(
                [
                    e.conductivity
                    if e is not None and e.conductivity is not None
                    else nan
                    for e in eff
                ]
            )
            ins_r = np.array(
                [
                    e.insulation_radius
                    if e is not None and e.insulation_radius is not None
                    else nan
                    for e in eff
                ]
            )
            ins_eps = np.array(
                [
                    e.insulation_eps_r
                    if e is not None and e.insulation_radius is not None
                    else nan
                    for e in eff
                ]
            )
            # A jacket's loss tangent (AK#2035, momwire#765): NaN is lossless.
            ins_tand = np.array(
                [
                    e.insulation_loss_tangent
                    if e is not None
                    and e.insulation_radius is not None
                    and e.insulation_loss_tangent
                    else nan
                    for e in eff
                ]
            )
            wants_loading = bool(np.isfinite(cond).any() or np.isfinite(ins_r).any())
            if wants_loading and _solver_supports_wire_loading(self._solver):
                if np.isfinite(cond).any():
                    self._loading_kwargs["wire_conductivity"] = cond
                if np.isfinite(ins_r).any():
                    self._loading_kwargs["insulation_radius"] = ins_r
                    self._loading_kwargs["insulation_eps_r"] = ins_eps
                if np.isfinite(ins_tand).any():
                    self._loading_kwargs["insulation_loss_tangent"] = ins_tand
            elif wants_loading:
                _logger.warning(
                    "%s doesn't model distributed wire loading; solving the "
                    "design's %s wire as ideal (PEC, bare)",
                    getattr(self._solver, "__name__", self._solver),
                    type(builder).__name__,
                )
        elif spec is not None and (
            spec.conductivity is not None or spec.insulation_radius is not None
        ):
            if _solver_supports_wire_loading(self._solver):
                if spec.conductivity is not None:
                    self._loading_kwargs["wire_conductivity"] = spec.conductivity
                if spec.insulation_radius is not None:
                    self._loading_kwargs["insulation_radius"] = spec.insulation_radius
                    self._loading_kwargs["insulation_eps_r"] = spec.insulation_eps_r
                    if spec.insulation_loss_tangent:
                        self._loading_kwargs["insulation_loss_tangent"] = (
                            spec.insulation_loss_tangent
                        )
            else:
                _logger.warning(
                    "%s doesn't model distributed wire loading; solving the "
                    "design's %s wire as ideal (PEC, bare)",
                    getattr(self._solver, "__name__", self._solver),
                    type(builder).__name__,
                )
        # Finite ground constants forwarded to the impedance solve when the
        # solver supports the requested ground model; None otherwise (PEC
        # image). "refl-coef" and "sommerfeld" are independent capability
        # cells, so each branch checks the one it actually asks the solver
        # to run rather than one blanket "ground_eps" flag.
        self._ground_eps = None
        self._ground_model = None
        if (
            self._ground is not None
            and self._ground[0] == "terrain"
            and _solver_supports_ground_eps(self._solver, "sommerfeld")
        ):
            # Terrain: the matrix never sees the facets — near-field ground
            # interaction is crest-local, so the impedance solve runs true
            # Sommerfeld with the crest medium (issue #534).
            self._ground_eps = self._ground[1].crest_medium
            self._ground_model = "sommerfeld"
        elif self._ground is not None and self._ground[0] in ("finite", "finite-fast"):
            # "finite" means true Sommerfeld on EVERY momwire solver since
            # momwire 0.8.0 (sinusoidal grew the model; HMatrix/ArrayBlock
            # solve it on their fast paths — C2-scaled image blocks + one
            # global low-rank remainder — so the old dense-solve cliff that
            # kept them on refl-coef is gone). "finite-fast" is refl-coef
            # everywhere.
            model = "sommerfeld" if self._ground[0] == "finite" else "refl-coef"
            if _solver_supports_ground_eps(self._solver, model):
                self._ground_eps = (float(self._ground[1]), float(self._ground[2]))
                self._ground_model = model

        # The below/below REACH pre-flight (issue #1135), here rather than
        # beside `_buried_refusal` above because it needs the solve-time soil,
        # which is resolved only a few lines up. That ordering is the point of
        # the issue's second scope note: the design's `design_eps_r` sizes the
        # mesh and deliberately does not track the solve (#983), so a
        # pre-flight reading it would pass decks that then refuse.
        reach = _below_reach_refusal(
            self._polylines,
            self._ground_z,
            self._ground_eps,
            self._ground_model,
            self.builder.freq,
            solver_factory=(
                (
                    lambda: self._make_solver(
                        wavelength=self._wavelength_for(self.builder.freq)
                    )
                )
                if hasattr(self._solver, "buried_serve_refusal")
                else None
            ),
        )
        if reach is not None:
            raise ValueError(f"momwire refuses this deck's buried geometry: {reach}")

        # Map TL tags to feed indices for the legacy build_tls() path.
        self._tag_to_feed = {}
        feed_i = 0
        for tag, t in enumerate(tups, start=1):
            ev = t[3]
            if ev is not None:
                self._tag_to_feed[tag] = feed_i
                feed_i += 1
        # 0-based feed indices that are TL passive ports (V=0, floating).
        self._tl_passive_feed_idx = {self._tag_to_feed[t] for t in augmented_tags}

        if self._network is not None:
            self._init_network()

    def _init_network(self):
        """Build the port-index map (real feeds first, virtual ports after)
        and the engine-agnostic NetworkReducer that stamps the branches and
        reduces to driven-port impedance. Validates the name/port contract in
        both directions: every PortOnWire resolves to a translated feed name,
        and every named wire is referenced by a PortOnWire (issue #578 — an
        unreferenced name would be a silent open gap cutting the wire)."""
        net = self._network
        validate_named_wires_referenced(self._named_wires, net)
        # Feeds are named after their PORT since AK#1469.
        feed_name_to_idx = {n: i for i, n in enumerate(self._feed_names) if n}

        port_to_idx = {}
        for name, port in net.ports.items():
            if isinstance(port, PortOnWire):
                if name not in feed_name_to_idx:
                    raise ValueError(
                        f"network port {name!r} is a PortOnWire but no wire in "
                        f"build_wires() carries that name ({port_wire(port)!r}); "
                        f"named wires: {sorted({n for n in self._named_wires if n})}"
                    )
                port_to_idx[name] = feed_name_to_idx[name]

        # End ports follow the gap feeds (matching momwire's solver-side
        # [feeds..., junction_ports...] Y ordering, issue #579), then the
        # virtual ports.
        next_idx = len(self._feeds)
        for name, _wire, _end in self._end_ports:
            port_to_idx[name] = next_idx
            next_idx += 1
        # Vertex ports follow the end ports, matching momwire's
        # [feeds…, junction_ports…, node_gaps…] Y ordering (momwire#305).
        for name, _wire, _end in self._vertex_ports:
            port_to_idx[name] = next_idx
            next_idx += 1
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
            wavelength_for=self._wavelength_for,
            c_light_mhz_m=self._reducer_c_light(),
        )

        # Finite-gap (distributed) ports — issue #477. A distributed port
        # is realised as one delta-gap sub-feed per SEGMENT of its named
        # wire, voltages split by length (constant E over the wire's fixed
        # physical extent), and the antenna Y contracted back to port
        # granularity by congruence: Y_port = Wᵀ·Y_sub·W, with W's column
        # for a port holding the length weights h_i/L (uniform segments →
        # 1/S). The weighted current readout Σ wᵢ·Iᵢ is the bilinear dual
        # of the voltage split, so port power Σ V*·I is preserved and the
        # reducer sees an ordinary port row. Everything downstream —
        # reducer, sweeps, excited state — keeps feed-granularity code
        # untouched; only the solver feed list and the Y contraction know.
        dist_idx = {
            i
            for i, n in enumerate(self._feed_names)
            if n
            and isinstance(net.ports.get(n), PortOnWire)
            and net.ports[n].distributed
        }
        if dist_idx and _is_razor2p(self._solver, self._solver_kwargs):
            # razor2p is NEC-5's twin in what it can do, and licensed NEC-5
            # refuses a distributed port, so this refuses it too with the
            # same sentence (antennaknobs#1410). The expansion below would
            # drive each segment centre, `(i+0.5)L/n`, and snap every
            # sub-feed to a knot: on an odd segment count the middle
            # sub-feed lands half a cell off, and `wire.sterba_tl` put half
            # the drive of 5 of 9 ports on an end knot. Never converted to
            # a point feed; refused.
            from .nec5 import DISTRIBUTED_PORT_REFUSAL

            names = ", ".join(repr(self._feed_names[i]) for i in sorted(dist_idx))
            raise NotImplementedError(
                f"momwire:razor2p cannot solve port {names}: the port is "
                f"{DISTRIBUTED_PORT_REFUSAL}"
            )
        if dist_idx:
            self._build_feed_expansion(dist_idx)

    def _build_feed_expansion(self, dist_idx):
        """Expanded solver-feed positions + the (n_sub × n_feeds) weight
        matrix W for distributed ports. Non-distributed feeds keep a single
        sub-feed with weight 1 (W's column is a unit vector), so the
        contraction is exact for every port kind.

        Every weight in a port's column carries that port's walk-direction
        sign d_k (issue #580): V_solver = W·V applies d_k to the applied
        voltage(s) and Y_port = Wᵀ·Y_sub·W applies d_k to the port's row AND
        column, so a single signed W normalizes both congruence sides to the
        authored p0→p1 convention (all sub-feeds of a distributed port share
        its d_k — they lie on the same walked edge)."""
        pos, cols = [], []
        for k, ((pl, arc, _v), (epl, eidx)) in enumerate(
            zip(self._feeds, self._feed_edges, strict=True)
        ):
            d = float(self._feed_dirs[k])
            if k in dist_idx:
                poly = self._polylines[epl]
                lens = np.linalg.norm(np.diff(poly, axis=0), axis=1)
                arc0 = float(lens[:eidx].sum())
                length = float(lens[eidx])
                n_sub = int(self._edge_segments[epl][eidx])
                for i in range(n_sub):
                    pos.append((epl, arc0 + (i + 0.5) * length / n_sub))
                    cols.append((k, d / n_sub))
            else:
                pos.append((pl, arc))
                cols.append((k, d))
        W = np.zeros((len(pos), len(self._feeds)))
        for row, (k, w) in enumerate(cols):
            W[row, k] = w
        self._exp_feed_pos = pos
        self._feed_W = W

    def _solver_feeds(self, voltages=None):
        """The feed list handed to momwire solvers: per-feed (wire, arc, V),
        expanded to sub-feeds with length-split voltages when distributed
        ports exist. ``voltages`` (per ORIGINAL feed, in feed order)
        defaults to the translated feed voltages."""
        if voltages is None:
            voltages = [v for *_, v in self._feeds]
        if self._feed_W is None:
            return [
                (w, a, complex(v))
                for (w, a, _v), v in zip(self._feeds, voltages, strict=True)
            ]
        v_exp = self._feed_W @ np.asarray(voltages, dtype=np.complex128)
        return [
            (w, a, complex(v))
            for (w, a), v in zip(self._exp_feed_pos, v_exp, strict=True)
        ]

    def _contract_y(self, Y):
        """Contract a solver Y (sub-feed granularity) to port granularity;
        the signed W also normalizes each port's sign convention to the
        authored wire direction (issue #580). Identity when no distributed
        ports exist, every port edge was walked as authored, and no vertex
        port sits at a `p1`.

        End-port rows (issue #579) trail the solver's feed rows and pass
        through unweighted — a junction-node port has no sub-feed expansion
        and no sign to normalize, because a KCL row's outflow convention is
        geometric and shared by both sides. VERTEX-port rows (AK#1608) do
        carry a sign: momwire's node gap measures current from the node into
        the named wire, the branches stamped on it measure current along that
        wire's authored p0->p1 direction, and those are opposite at a `p1`.
        So the tail block is the +-1 diagonal `_vertex_dirs`, not an identity.

        Works on one matrix or a swept (n_k, n, n) stack."""
        signs = [1.0] * len(self._end_port_junctions) + self._vertex_dirs
        if self._feed_W is None and all(s == 1.0 for s in signs):
            return Y
        # No sub-feed expansion and no walk reversal, but a vertex port still
        # needs its sign: stand in the identity the fast path above would
        # otherwise have skipped over.
        W = np.eye(len(self._feeds)) if self._feed_W is None else self._feed_W
        if signs:
            W = np.block(
                [
                    [W, np.zeros((W.shape[0], len(signs)))],
                    [np.zeros((len(signs), W.shape[1])), np.diag(signs)],
                ]
            )
        if Y.ndim == 3:
            return np.einsum("ia,kij,jb->kab", W, Y, W)
        return W.T @ Y @ W

    def _ground_solver_kwargs(self):
        """Extra ground kwargs for solver construction. Only spliced in when
        set (free-space / PEC solves pass no ground_eps)."""
        if self._ground_eps is None:
            return {}
        kw = {"ground_eps": self._ground_eps}
        # Every ground_eps solver accepts ground_model since momwire 0.8.0
        # (refl-coef is the default, so it is only spliced in for
        # sommerfeld to keep refl-coef solves bit-identical to older pins).
        if self._ground_model == "sommerfeld":
            kw["ground_model"] = "sommerfeld"
        return kw

    def _require_node_gaps(self):
        """Raise if this basis cannot take the design's vertex ports.

        Called from BOTH construction sites rather than once at engine
        construction, deliberately: `_vertex_port_members` is a property of
        the resolved design and the plain and network paths build their
        kwargs separately, so a single up-front check would have to duplicate
        the condition that decides whether `node_gaps=` is passed at all —
        and the two would drift. Same exception type and the same prose
        momwire's own constructors use, so an engine-level refusal and an
        upstream one are indistinguishable to a caller's error path (the
        argument `_require_extended_kernel` makes just below).
        """
        reason = _node_gaps_refusal(self._solver)
        if reason is not None:
            raise NotImplementedError(reason)

    def _require_extended_kernel(self):
        """Raise if this basis (or these kwargs) cannot serve the extended
        kernel. Same exception type and the same class of message momwire's own
        constructors use, so an engine-level refusal and an upstream one are
        indistinguishable to a caller's error path."""
        reason = _extended_kernel_refusal(self._solver, self._solver_kwargs)
        if reason is not None:
            raise NotImplementedError(reason)

    def _extended_kernel_default_refusal(self):
        """Why the extended kernel cannot be this engine's DEFAULT, as
        ``(reason, cause)`` with ``cause`` a key of `_EK_CAUSE_WORDS`, or
        ``(None, None)``:
        the basis's own refusal (`_extended_kernel_refusal`), then the two
        that depend on the deck — a wire below the ground plane, and a
        radius step at a junction — each in the solver's own words
        (`Capabilities.refusal`). The request form of the kernel meets the
        same refusals from momwire; a default must not, so it asks first."""
        reason = _extended_kernel_refusal(self._solver, self._solver_kwargs)
        if reason is not None:
            enriched = (self._solver_kwargs or {}).get("use_singular_enrichment")
            return reason, "enrichment" if enriched else "basis"
        if self._ground_z is not None:
            from momwire import ground_touch_tol

            gz = float(self._ground_z)
            if any(
                float(np.asarray(pl)[:, 2].min()) < gz - ground_touch_tol(pl)
                for pl in self._polylines
            ):
                reason = _capability_refusal(self._solver, "buried", "extended_kernel")
                if reason is not None:
                    return reason, "buried"
        radii = self._wire_radius
        if isinstance(radii, (list, tuple)) and any(
            len({radii[w] for w, _end in members}) > 1
            for members in self._junctions or ()
        ):
            reason = _capability_refusal(
                self._solver, "extended_kernel", "stepped_radius_junction"
            )
            if reason is not None:
                return reason, "stepped"
        return None, None

    def _kernel_fallback_facts(self, cause):
        """The deck's own numbers behind a default-kernel refusal, for the
        advisory's details (AK#1996): how deep the deepest wire goes, or
        where wires of different radii meet."""
        if cause == "buried" and self._ground_z is not None:
            lowest = min(float(np.asarray(pl)[:, 2].min()) for pl in self._polylines)
            return {"depth_m": float(self._ground_z) - lowest}
        if cause == "stepped":
            radii = self._wire_radius
            joints = []
            for members in self._junctions or ():
                if len({radii[w] for w, _end in members}) > 1:
                    w, end = members[0]
                    pl = np.asarray(self._polylines[w], dtype=float)
                    joints.append(
                        # + 0.0: a joint at z = -0.0 reads "0", not "-0".
                        tuple(float(v) + 0.0 for v in pl[0 if end == "start" else -1])
                    )
            return {"joints": joints}
        return {}

    def _kernel_solver_kwargs(self, extended_kernel=None):
        """Extra kernel kwargs for solver construction.

        ``extended_kernel`` overrides the engine's own setting for one call —
        the NEC portal needs it because ``EK`` is per EXECUTE GROUP, so one
        deck's two groups can want two different operators out of one engine.
        The reduced path returns an EMPTY dict rather than
        ``extended_kernel=False`` so a kernel-off solve keeps passing exactly
        the kwargs it passed before momwire 0.26.0.
        """
        out = {}
        exact = getattr(self, "_exact_kernel", None)
        if exact is not None:
            out["exact_kernel"] = exact
        ek = self._extended_kernel if extended_kernel is None else bool(extended_kernel)
        if not ek:
            return out
        self._require_extended_kernel()
        out["extended_kernel"] = True
        return out

    @property
    def exact_kernel_ran(self):
        """Whether the exact ring kernel ran (momwire#1408): True when any
        solver this engine built resolved it on, False when solvers were
        built and none did, None when this basis or this momwire has no such
        kernel, or nothing has been built yet. Read from the solver's own
        resolved ``exact_kernel``, so "auto" reports what it became."""
        seen = getattr(self, "_exact_kernel_seen", None)
        if not seen:
            return None
        return True in seen

    @property
    def kernel_ran(self):
        """The kernel the last solves used, in words a readout can print:
        "exact" (ring kernel on coaxial pairs, the extended or reduced one
        across bends and between wires), "extended" or "reduced"."""
        if self.exact_kernel_ran:
            return "exact"
        return "extended" if self._extended_kernel else "reduced"

    def _make_solver(
        self,
        *,
        wavelength,
        end_port_voltages=None,
        vertex_port_voltages=None,
        extended_kernel=None,
        share_z=False,
    ):
        """Solver instance. ``end_port_voltages`` (issue #579): per-end-port
        complex voltages in `self._end_ports` order; None means 0 V on every
        end port (the Y-matrix path enumerates ports, so drive levels are
        irrelevant there). ``vertex_port_voltages`` (issue #898): the same,
        for the series node gaps in `self._vertex_ports` order.
        ``extended_kernel`` overrides the engine's kernel setting for this
        one solver (issue #849 — the portal's per-group ``EK``); None keeps
        it. ``share_z``: see `_share_z_fill`."""
        kw = {}
        if _solver_accepts_junctions_kwarg(self._solver):
            kw["junctions"] = self._junctions or None
        if self._end_port_junctions:
            volts = (
                end_port_voltages
                if end_port_voltages is not None
                else [0j] * len(self._end_port_junctions)
            )
            kw["junction_ports"] = [
                (j, complex(v))
                for j, v in zip(self._end_port_junctions, volts, strict=True)
            ]
        if self._vertex_port_members:
            self._require_node_gaps()
            v_volts = (
                vertex_port_voltages
                if vertex_port_voltages is not None
                else [0j] * len(self._vertex_port_members)
            )
            # The drive side of AK#1608's congruence: an applied voltage is
            # authored in the deck's convention, so it carries the same
            # +-1 `_contract_y` applies to the row and column it comes back
            # on. Without it the excited solve would drive a `p1` port
            # backwards relative to the impedance the same engine reports.
            kw["node_gaps"] = [
                (pl, end, complex(v) * d)
                for (pl, end), v, d in zip(
                    self._vertex_port_members, v_volts, self._vertex_dirs, strict=True
                )
            ]
        solver = self._construct_solver(
            feeds=self._solver_feeds(),
            wavelength=wavelength,
            kw=kw,
            extended_kernel=extended_kernel,
            share_z=share_z,
        )
        self._note_feed_placements(solver)
        return solver

    def _construct_solver(
        self, *, feeds, wavelength, kw, extended_kernel=None, share_z=False
    ):
        """The one place a solver is constructed from this engine's state, so
        every solver of one configuration reaches the same Z fill (AK#1723).

        ``kw`` carries the port kwargs (``junctions`` / ``junction_ports`` /
        ``node_gaps``) the two call sites assemble differently."""
        kwargs = dict(
            wires=self._polylines,
            n_per_edge_per_wire=self._edge_segments,
            feeds=feeds,
            wavelength=wavelength,
            wire_radius=self._wire_radius,
            ground_z=self._ground_z,
            cancel=self._cancel,
            **kw,
            **self._loading_kwargs,
            **self._ground_solver_kwargs(),
            **self._kernel_solver_kwargs(extended_kernel),
            **self._solver_kwargs,
            **self._feature_kwargs,
        )
        if self._pair_reuse_hintless:
            # The solver finds its own classes (AK#2279): no hint to compute,
            # and none to wait for, so a design with no congruent edge pairs
            # still gets the switch.
            kwargs["pair_reuse"] = True
        else:
            hint = self._pair_reuse_hint()
            if hint:
                kwargs["pair_reuse"] = hint
        try:
            solver = self._solver(**kwargs)
        except NotImplementedError as exc:
            hint = self._opened_deck_contact_hint(exc)
            if hint is None:
                raise
            raise NotImplementedError(f"{exc}. {hint}") from exc
        # The construction kwargs, for a key over everything the operator
        # and the port solution depend on (`_z_fill_key`, `_swept_y`).
        solver._ak_construct = (self._solver, kwargs)
        if "exact_kernel" in kwargs:
            self._exact_kernel_seen.add(bool(getattr(solver, "exact_kernel", False)))
        if share_z:
            self._share_z_fill(solver, _z_fill_key(self._solver, kwargs))
        return solver

    def _opened_deck_contact_hint(self, exc):
        """The pointer an opened deck's refl-coef contact refusal carries
        (issue #2126), or None when this is not that refusal.

        momwire refuses a wire that touches the plane under the reflection-
        coefficient ground by its own keyword ("Use ground_model='sommerfeld'"),
        which is not a word the user has met: the ground control calls it
        Sommerfeld. The sentence says where to switch."""
        ground = self._ground
        if (
            ground is None
            or ground[0] != "finite-fast"
            or CONTACT_REFUSAL_MARK not in str(exc)
            or getattr(getattr(self, "builder", None), "file_deck_parsed", None) is None
        ):
            return None
        return OPENED_DECK_CONTACT_HINT

    def _pair_reuse_hint(self):
        """The congruent edge pairs of this engine's mesh, found once per mesh,
        or None when reuse is off or the installed momwire would decline the
        mesh's hint as too small to pay."""
        if not self._pair_reuse:
            return None
        key = pickle.dumps(
            (
                [np.asarray(p, dtype=float).tobytes() for p in self._polylines],
                [tuple(n) for n in self._edge_segments],
            )
        )
        cached = self._pair_reuse_hint_cache
        if cached is None or cached[0] != key:
            from ..mw._private import pair_reuse_min_pairs_per_member
            from ..structure import edges_of_engine, pair_reuse_hint

            # A hint momwire would decline unread comes back empty, and the
            # solver is then built without one (momwire#1854).
            hint = pair_reuse_hint(
                edges_of_engine(self), pair_reuse_min_pairs_per_member()
            )
            cached = self._pair_reuse_hint_cache = (key, hint or None)
        return cached[1]

    def _share_z_fill(self, solver, key):
        """Route ``solver``'s dense Z fill through this engine's one held Z.

        One request drives impedance, currents and input power separately,
        and the network path builds a port solver (for Y) and an excited
        solver (for the currents) per call: four fills of one matrix on
        sy-GndScreen before this. The drive differs between those solvers,
        the operator does not -- Z is a function of the constructor kwargs
        with every port VOLTAGE removed, which is exactly what ``key``
        digests (`_z_fill_key`). Only a hit on that key reuses; anything
        else fills and replaces, so the engine holds at most one Z.

        A copy goes out on every return: both momwire consumers factor Z in
        place (``overwrite=True``), so the held matrix must never be the one
        handed over. The restricted-row fill (``rows=`` / ``compact=``, the
        sector route) and a sweep's ``same_edge_prep`` pass straight through.

        Opt-in per construction site, and only where one request builds
        several solvers of one configuration: the Y solver of
        `_compute_y_matrix` and the network/TL excited solver. The plain
        excited solve fills once and `_solved_cache` serves the rest, so
        holding a copy there would cost one Z of memory for nothing; a sweep
        solver moves its own frequency and must fill per k.

        The solver's live frequency triple is part of every hit, beside the
        construction key: momwire's sweeps rebind ``k`` / ``omega`` /
        ``wavelength`` on the instance (`_set_k`) and fill again, and a
        construction-time key alone would hand each k the first k's Z.

        Behind the engine's held Z sits the process-wide `_FILL_CACHE`, on the
        same key: the next request reuses a Z whose inputs did not move (a
        station-chain knob turn), bounded by ANTENNAKNOBS_Z_CACHE_MB."""
        if key is None or not _z_fill_shareable(solver):
            return
        held = self.__dict__.setdefault("_z_fill_held", [None])
        fill = type(solver)._compute_Z_operator
        # Weak, so the instance attribute below does not make the solver a
        # reference cycle that outlives the request until a gc pass.
        solver_ref = weakref.ref(solver)

        def shared(
            geom, supp_seg, polys, same_edge_prep=None, rows=None, compact=False
        ):
            if same_edge_prep is not None or rows is not None or compact:
                return fill(
                    solver_ref(),
                    geom,
                    supp_seg,
                    polys,
                    same_edge_prep=same_edge_prep,
                    rows=rows,
                    compact=compact,
                )
            sim = solver_ref()
            live = (key, _z_fill_live(sim))
            if held[0] is not None and held[0][0] == live:
                return held[0][1].copy()
            kept = _z_cache_get(live)
            if kept is not None:
                held[0] = (live, kept)
                return kept.copy()
            held[0] = None  # release the old Z before the new fill peaks
            Z = fill(sim, geom, supp_seg, polys)
            frozen = Z.copy()
            frozen.flags.writeable = False
            held[0] = (live, frozen)
            _z_cache_put(live, frozen)
            return Z

        solver._compute_Z_operator = shared

    def _note_feed_placements(self, solver):
        """Record, once per engine, where the solver put each positioned port.

        momwire's `feed_placements()` (momwire#1059) is the solver's own answer,
        so this reports what the fill does rather than re-deriving a grid rule
        (AK#1469). Only ports that name a position are reported. A distributed
        port's sub-feeds are mapped back to their port through W.
        """
        if getattr(self, "_placement_notes", None) is not None:
            return
        notes = []
        report = getattr(solver, "feed_placements", None)
        if report is not None and self._network is not None:
            placements = report()
            weights = self._feed_W
            for k, name in enumerate(self._feed_names):
                port = self._network.ports.get(name)
                at = port_at(port) if isinstance(port, PortOnWire) else None
                if at is None:
                    continue
                row = k if weights is None else int(np.flatnonzero(weights[:, k])[0])
                if row >= len(placements):
                    continue
                offset = float(placements[row].offset)
                if abs(offset) <= 1e-9 * max(
                    1.0, abs(float(placements[row].requested))
                ):
                    continue
                pl, _arc, _v = self._feeds[k]
                seg = np.linalg.norm(
                    np.diff(np.asarray(self._polylines[pl]), axis=0), axis=1
                )
                edge = float(seg[self._feed_edges[k][1]])
                notes.append(
                    placement_note(
                        name,
                        port_wire(port),
                        at,
                        at + offset / edge * self._feed_dirs[k],
                        offset,
                        "site",
                    )
                )
        self._placement_notes = notes

    def _wavelength_for(self, freq_mhz):
        """Metres, at ``freq_mhz`` MHz, in the DESIGN's metre-megahertz
        product (AK#1607).

        SI for an antennaknobs design; an imported deck carries NEC's own
        constant instead, because this is the one engine that hands a
        wavelength straight to the solver as the physical wavelength. The
        deck-writing engines (`pynec`, `nec5`) round-trip theirs back to a
        frequency and let their engine apply its own constant, so they are
        already solving in the dialect and need no equivalent.

        Not a staticmethod any more: it reads the builder. Written as
        ``c*1e6 / (f*1e6)`` rather than the tidier ``c / f`` so that the SI
        path stays BIT-IDENTICAL to the module ``C_LIGHT`` it replaces
        (``299.792458 * 1e6`` is exactly ``299792458.0``; the two spellings
        otherwise differ by an ulp at 4 of 13 sampled frequencies, which is
        a silent perturbation of every catalog number)."""
        return self.builder.c_light_mhz_m * 1e6 / (freq_mhz * 1e6)

    def _reducer_c_light(self):
        """The c the circuit math reads a frequency back from `_wavelength_for`
        with (AK#1685): this design's own, so a deck-derived design's lumped
        parts and line loss sit at the deck's frequency rather than 25 ppm
        below it. None for an SI design, which keeps the reducer's own SI
        expression and so stays BIT-IDENTICAL (``299.792458 / wl`` and
        ``299792458.0 / wl / 1e6`` differ by an ulp at some wavelengths)."""
        c = self.builder.c_light_mhz_m
        return None if c == C_LIGHT_MHZ_M else c

    def _apply_tls(self, Y, wavelength):
        """Y + per-TL stamps at the corresponding feed-index pairs (legacy
        build_tls() path; the network-spec path goes through NetworkReducer)."""
        Y = Y.copy()
        for tag1, _s1, tag2, _s2, z0, length in self._tls:
            a = self._tag_to_feed[tag1]
            b = self._tag_to_feed[tag2]
            y_tl = tl_admittance_2x2(
                z0, length, wavelength, c_light_mhz_m=self._reducer_c_light()
            )
            Y[np.ix_([a, b], [a, b])] += y_tl
        return Y

    def _resolve_feed_voltages(self, Y_total):
        """Return the full per-feed voltage vector V with passive ports'
        voltages set so I_ext=0 there. The driven ports keep their applied V."""
        n = Y_total.shape[0]
        driven = [i for i in range(n) if i not in self._tl_passive_feed_idx]
        passive = sorted(self._tl_passive_feed_idx)
        v_driven = np.array([self._feeds[i][2] for i in driven], dtype=np.complex128)
        V = np.empty(n, dtype=np.complex128)
        V[driven] = v_driven
        if passive:
            Y_pp = Y_total[np.ix_(passive, passive)]
            Y_pd = Y_total[np.ix_(passive, driven)]
            V[passive] = np.linalg.solve(Y_pp, -Y_pd @ v_driven)
        return V, driven

    def _impedance_from_y(self, Y_total):
        """Driving-point Z at each driven port, with passive (TL-only) ports
        floating (I_ext=0). Matches PyNECEngine's per-driven-port semantics
        when all drivers are excited simultaneously."""
        V, driven = self._resolve_feed_voltages(Y_total)
        I = Y_total @ V
        return [complex(V[i] / I[i]) for i in driven]

    def _compute_y_matrix(self, wavelength):
        """Multi-port short-circuit Y at the configured feeds. Builds one
        solver with the full feed list and calls momwire's compute_y_matrix,
        which since the junction-aware-y-matrix PR handles closed-loop /
        tee-junction antennas correctly (one LU + N back-subs per Y).
        Distributed ports solve at sub-feed granularity and contract back
        to one row/column per port (issue #477)."""
        solver = self._make_solver(wavelength=wavelength, share_z=True)
        y = np.asarray(solver.compute_y_matrix(), dtype=np.complex128)
        self._note_fill(solver)
        return self._contract_y(y)

    def _authored_wire_names(self, tups):
        """The design's wires as ``(p0, p1, name, tag)``, in the design's
        order, for the fill report to name what it solved (AK#2327). Every
        wire, named or not: an unnamed solved wire reads by the design's wire
        NUMBERS it holds, so the list's positions must be the design's."""
        deck = getattr(getattr(self, "builder", None), "file_deck_parsed", None)
        deck_wires = getattr(deck, "wires", None)
        tags = (
            [w.tag for w in deck_wires]
            if deck_wires is not None and len(deck_wires) == len(tups)
            else [None] * len(tups)
        )
        wires = [as_wire(t) for t in tups]
        return [(w.p0, w.p1, w.name, tag) for w, tag in zip(wires, tags, strict=True)]

    def _note_fill(self, solver):
        """Add a finished solver to this request's fill report (AK#2327). A
        read of what the solver already recorded: it runs no census. A momwire
        without `fill_report` leaves the report empty."""
        if not reads_fill_report(type(solver)):
            return
        self._fill_tally.note(solver, len(self._polylines), self._fill_wire_facts)

    def _fill_wire_facts(self):
        """Each solved wire's display name and segment count."""
        return (
            polyline_names(self._polylines, self._fill_authored),
            [int(sum(edges)) for edges in self._edge_segments],
        )

    def fill_report(self):
        """This engine's fills as the workbench's payload
        (`antennaknobs.fill_report`), or None when no solver reported."""
        return self._fill_tally.payload(reuse_asked=self._pair_reuse)

    def _solved_excited(self, wavelength):
        """Build the excitation-resolved solver and run compute_impedance
        once per (wavelength, feed-voltage) tuple, caching on the engine
        instance. Lets impedance(), current_distribution(), and far_field()
        share one MoM solve when the live UI tick calls them in sequence.

        Cache lives for this engine instance only; the server constructs a
        fresh MomwireEngine each tick, so nothing leaks across requests.
        """
        sim = self._make_excited_solver(wavelength=wavelength)
        v_key = tuple((complex(v).real, complex(v).imag) for *_, v in sim.feeds)
        jp_key = tuple(
            (int(j), complex(v).real, complex(v).imag)
            for j, v in getattr(sim, "junction_ports", []) or []
        )
        ng_key = tuple(
            (int(w), e, complex(v).real, complex(v).imag)
            for w, e, v in getattr(sim, "node_gaps", []) or []
        )
        key = (float(wavelength), v_key, jp_key, ng_key)
        cached = getattr(self, "_solved_cache", None)
        if cached is not None and cached[0] == key:
            sim, coeffs, z = cached[1]
        elif self._circuit_left_it_undriven(v_key + jp_key + ng_key):
            # The circuit resolved every antenna port to 0 V: an open in it
            # (a 0 pF series C, issue #289) leaves the antenna unexcited.
            # momwire refuses a 0 V solve's Z = V/I by name since
            # momwire#1164, but the CURRENT is well defined, and it is zero.
            # Read it off the drive-independent port solution (one fill, as
            # compute_impedance takes) as coeffs @ V with V = 0, so it has
            # the family's own shape. Z is NaN, as momwire answered it before
            # #1164; the Z this engine reports is the reducer's.
            sol = sim.compute_port_solution()
            coeffs = sol.coeffs @ np.zeros(sol.n_ports, dtype=np.complex128)
            z = np.full(sol.n_ports, complex(np.nan, np.nan))
            z = z[0] if sol.n_ports == 1 else z
            self._solved_cache = (key, (sim, coeffs, z))
            self._note_fill(sim)
        else:
            z, coeffs = sim.compute_impedance()
            self._solved_cache = (key, (sim, coeffs, z))
            self._note_fill(sim)
        # _make_excited_solver reset the power bookkeeping either way, so
        # the wire-loss amendment below is applied exactly once per call.
        self._amend_wire_loss(sim, coeffs, z)
        return sim, coeffs, z

    def _circuit_left_it_undriven(self, drive_key):
        """Whether a network or TL design's circuit put 0 V on every antenna
        port (each `drive_key` entry ends in its voltage's (re, im)): a
        physical open in the circuit, not a missing feed. A PLAIN design with
        no drive is the design's own error, and momwire's refusal
        (momwire#1164) is the right answer to it, so it is not caught here."""
        if self._network is None and not self._tls:
            return False
        return all(entry[-2:] == (0.0, 0.0) for entry in drive_key)

    def _amend_wire_loss(self, sim, coeffs, z):
        """Fold ohmic wire loss (momwire#131 distributed loading) into the
        power bookkeeping (issue #317): a "wire loss (I²R)" budget row and
        the matching efficiency drop. The loss already lives inside P_in
        (the loading raised the driving-point R), so gain = 4π·U/P_in needs
        no change — this keeps the *reported* efficiency and budget rows
        truthful about where those watts went. A lossless jacket is
        reactive and contributes nothing; a lossy one's dielectric watts
        (momwire#765, AK#2035) land in the same row. Lossless designs are
        untouched."""
        self._excited_p_wire = 0.0
        if not self._loading_kwargs:
            return
        p_wire, _per_wire = sim.wire_loss_power(coeffs)
        if p_wire <= 0.0:
            return
        self._excited_p_wire = float(p_wire)
        self._excited_power_budget = list(self._excited_power_budget) + [
            ("wire loss (I²R)", float(p_wire))
        ]
        p_in = self._excited_p_in
        if p_in is None:  # plain path records no port-model power
            p_in = self._p_in_from_excited(sim, z)
        if p_in > 0.0:
            self._excited_efficiency = max(
                0.0, min(1.0, self._excited_efficiency - p_wire / p_in)
            )

    @staticmethod
    def _p_in_from_excited(sim, z):
        """Source input power ½·Σ|V_f|²·Re(Z_f)/|Z_f|² from an excited
        solve's driving-point impedances (the plain-path formula shared by
        `input_power` and the wire-loss amendment)."""
        z_arr = np.atleast_1d(np.asarray(z, dtype=np.complex128))
        volts = np.array([complex(v) for *_, v in sim.feeds], dtype=np.complex128)
        with np.errstate(divide="ignore", invalid="ignore"):
            terms = 0.5 * np.abs(volts) ** 2 * z_arr.real / np.abs(z_arr) ** 2
        return float(np.sum(terms[np.isfinite(terms)]))

    def _raise_if_cancelled(self):
        """Poll the cancel token at an engine-phase boundary (no-op without one).

        Complements the solver-internal checkpoints: catches a cancel that lands
        between this engine's phases (e.g. after impedance() before far_field())
        without waiting for the next solver-internal seam.
        """
        if self._cancel is not None:
            self._cancel.raise_if_cancelled()

    @property
    def advisories(self):
        """momwire's advisories from every solver call this engine has made.

        A list of `{"category", "text"}`, deduped, in first-seen order. Empty
        for a deck that raised none, which is the ordinary case — the channel
        must stay silent on a clean solve or it becomes noise and is ignored.

        ADVISORY, not error: nothing was refused and nothing was remeshed. A
        deck momwire will not solve raises instead, and never reaches here.
        """
        rec = getattr(self, "_advisory_recorder", None)
        items = [self._with_summary(a) for a in rec.items] if rec is not None else []
        # AK's own notes follow momwire's: one per wire split at its ports
        # (AK#1511, AK#1519), then any port a solver placed off its request
        # (AK#1469).
        return (
            items
            + SimulationEngine.advisories.fget(self)
            + list(getattr(self, "_placement_notes", None) or [])
            + list(getattr(self, "_kernel_notes", None) or [])
        )

    def _jacket_loss_note(self):
        """A lossy jacket on a basis with no wire loading (the pulse
        expansion), which solves every wire bare and lossless (AK#1997); None
        on every other basis, whose solve has the loss in it."""
        if _solver_supports_wire_loading(self._solver):
            return None
        specs = [as_wire(t).spec for t in self.builder.build_wires()]
        tands = {
            jacket_loss_tangent(s if s is not None else self._wire_spec) for s in specs
        } - {0.0}
        if not tands:
            return None
        values = ", ".join(f"{t:g}" for t in sorted(tands))
        return {
            "category": JACKET_LOSS_CATEGORY,
            "text": (
                f"The wire insulation has a dielectric loss tangent ({values}), and "
                "this basis models no wire material: every wire is solved as bare, "
                "lossless metal, so the insulation and its loss are both missing "
                "from this answer. The momwire solvers bs2, sinusoidal and razor2p "
                "include them (antennaknobs#1997)."
            ),
        }

    def _with_summary(self, advisory):
        """`advisory` with its plain-words ``summary`` (AK#1981) when momwire's
        sentence is one `advisory_words` reads; unchanged otherwise. momwire
        numbers wires by POLYLINE, so the summary names a joint by where that
        polyline's end sits rather than by an index the deck never shows."""

        def locate(wire, end):
            polylines = getattr(self, "_polylines", None) or ()
            if not 0 <= wire < len(polylines):
                return None
            pl = np.asarray(polylines[wire], dtype=float)
            return tuple(pl[0 if end == "start" else -1])

        text = advisory_words.summary(advisory["category"], advisory["text"], locate)
        return advisory if text is None else {**advisory, "summary": text}

    def _parity_exempt_names(self):
        """Wires whose only attachment is a `PortAtVertex` keep their authored
        segment count on every solver, as on NEC-5: the node gap sits at the
        wire's END, which every count provides (issue #898, AK#1519)."""
        return getattr(self, "_vertex_only_names", frozenset())

    def fed_segments(self):
        """`SimulationEngine.fed_segments`, read from the walked polylines:
        this engine keeps no coerced wire list, so each feed's segment is its
        own edge's length over that edge's count, which is what the fill
        solves. End and vertex ports report their wire's coerced count; a port
        fed at the knot a split shares (AK#1519) reports that piece's last
        segment and the next piece's first."""
        from ..engine import fed_records, gap_site

        site = "knot" if self.segment_parity == "even" else "centre"
        ports = self._network.ports if self._network is not None else {}
        out = []
        for k, (pl, e) in enumerate(self._feed_edges):
            poly = np.asarray(self._polylines[pl])
            length = float(np.linalg.norm(poly[e + 1] - poly[e]))
            n = int(self._edge_segments[pl][e])
            name = self._feed_names[k] if k < len(self._feed_names) else None
            out.append(
                {
                    "port": name,
                    "wire": None,
                    "segments": n,
                    "length_m": length / n,
                    "site": gap_site(ports.get(name), site, n, self.knot_sites),
                }
            )
        for rec in out:
            if rec["site"] == "knot":
                rec["length_after_m"] = rec["length_m"]
        end_names = {name for name, _w, _e in [*self._end_ports, *self._vertex_ports]}
        if end_names:
            coerced = self._coerce_wire_tuples(self.builder.build_wires())
            out += [
                {**r, "wire": None}
                for r in fed_records(
                    coerced,
                    self._network,
                    self.segment_parity,
                    getattr(self, "_tup_authored", None),
                    self.knot_sites,
                )
                if r["port"] in end_names
            ]
        return out

    @_captures_advisories
    def impedance(self):
        self._raise_if_cancelled()
        return self._impedance_at(self._wavelength_for(self.builder.freq))

    def _impedance_at(self, wavelength):
        """One frequency's driving-point impedance(s), as a list of complex —
        the body of `impedance`, factored so the unbatched sweep fallback
        below can call it per frequency."""
        if self._network is not None:
            Y = self._compute_y_matrix(wavelength)
            return self._reducer.driven_impedance(Y, wavelength)
        if self._tls:
            Y = self._compute_y_matrix(wavelength)
            Y_total = self._apply_tls(Y, wavelength)
            return self._impedance_from_y(Y_total)
        _sim, _coeffs, z = self._solved_excited(wavelength)
        # Single-feed path returns a scalar; multi-feed returns an array.
        # Match PyNECEngine's list-of-Z return shape.
        z_arr = np.atleast_1d(z)
        return [complex(zi) for zi in z_arr]

    def _k_array(self, freqs):
        """Wavenumbers at ``freqs`` (MHz): the same arithmetic shape as
        `_wavelength_for`, and for the same bit-identity reason."""
        return 2.0 * np.pi * freqs * 1e6 / (self.builder.c_light_mhz_m * 1e6)

    @_captures_advisories
    def port_y_sweep(self, freqs):
        """(n_freqs, n_real, n_real): the antenna's port admittance at each of
        ``freqs`` (MHz), at port granularity, in the reducer's port order. What
        `impedance_sweep` terminates in the network, so a caller that keeps it
        (AK#2280) re-terminates it exactly as a fresh solve would."""
        freqs = np.asarray(freqs, dtype=float)
        if not _has_batched_sweep(self._solver):
            rows = []
            for freq in freqs:
                self._raise_if_cancelled()
                rows.append(self._compute_y_matrix(self._wavelength_for(freq)))
            return np.stack(rows)
        s = self._make_solver(wavelength=self._wavelength_for(freqs[0]))
        Y = self._contract_y(_swept_y(s, self._k_array(freqs)))
        self._note_fill(s)
        return Y

    def port_y_key(self):
        """A digest of everything the port admittance depends on besides the
        frequency: what this engine hands its solver, and how it contracts the
        answer to ports. None when it cannot be taken. Two engines with one
        key have one Y (AK#2280)."""
        solver = self._make_solver(wavelength=self._wavelength_for(self.builder.freq))
        cls, kwargs = solver._ak_construct
        base = _z_fill_key(cls, {k: v for k, v in kwargs.items() if k != "wavelength"})
        if base is None:
            return None
        signs = [1.0] * len(self._end_port_junctions) + list(self._vertex_dirs)
        W = b"" if self._feed_W is None else self._feed_W.tobytes()
        return (base, tuple(signs), W)

    def _reduce_at(self, y_real, wavelength):
        """One frequency's branch stamp + driven-port reduction.

        Γ-referenced (issue #746) — a sweep is where a design most often walks
        its own port onto a short or an open, which is exactly what the
        ideal-generator stamp cannot survive.
        """
        return self._reducer.driven_impedance(y_real, wavelength)

    @_captures_advisories
    def impedance_sweep(self, freqs):
        freqs = np.asarray(freqs, dtype=float)
        if freqs.ndim != 1 or freqs.size == 0:
            raise ValueError("freqs must be a 1-D non-empty array")
        if not _has_batched_sweep(self._solver):
            # The pulse family (HarringtonSolver, momwire's reference row) has
            # no batched sweep, by design — it is kept as written so its
            # number can be compared against the formulation NEC-2 identifies
            # with. Found by driving the Pulse tab (#1148) in the real app: the
            # sweep died with AttributeError on `compute_impedance_swept` and
            # the readout went blank. Solve each frequency on its own instead;
            # slower, and the same answer the single-frequency path gives.
            rows = []
            for freq in freqs:
                self._raise_if_cancelled()
                rows.append(
                    np.atleast_1d(
                        np.asarray(
                            self._impedance_at(self._wavelength_for(freq)),
                            dtype=np.complex128,
                        )
                    )
                )
            return np.vstack(rows)
        if self._network is not None:
            Y_swept = self.port_y_sweep(freqs)
            zs = np.empty((freqs.size, self._reducer.n_driven), dtype=np.complex128)
            for ki, freq in enumerate(freqs):
                # A lossless line can sit on its pole at ONE sample of a sweep
                # (issue #647); poison that sample rather than the sweep.
                z = poison_singular_sample(
                    self._reduce_at,
                    Y_swept[ki],
                    self._wavelength_for(freq),
                    where=f" at {freq:.6g} MHz",
                )
                zs[ki] = np.nan if z is None else z
            return zs
        s = self._make_solver(wavelength=self._wavelength_for(freqs[0]))
        k_array = self._k_array(freqs)
        if self._tls:
            # Batched Y at every frequency, then per-k TL stamping (βL is
            # frequency-dependent) and driven-port reduction. The Y assembly
            # is amortised across frequencies via the upstream swept solve;
            # the per-k post-processing is O(n_p³) and dwarfed by the solve.
            Y_swept = self._contract_y(
                _swept_y(s, k_array)
            )  # (n_k, n_p, n_p) — contraction applies the issue-#580 port
            # signs (legacy TLs have no distributed ports, so W is at most
            # the diagonal sign matrix; identity when W is None)
            n_driven = sum(
                1 for i in range(Y_swept.shape[1]) if i not in self._tl_passive_feed_idx
            )
            zs = np.empty((freqs.size, n_driven), dtype=np.complex128)
            for ki, freq in enumerate(freqs):
                Y_total = self._apply_tls(Y_swept[ki], self._wavelength_for(freq))
                zs[ki] = self._impedance_from_y(Y_total)
            self._note_fill(s)
            return zs
        zs = s.compute_impedance_swept(k_array)
        self._note_fill(s)
        # Single-feed: (n_k,); multi-feed: (n_k, n_feeds). Normalise to
        # (n_k, n_feeds) to match PyNECEngine.
        zs = np.asarray(zs)
        if zs.ndim == 1:
            zs = zs.reshape(-1, 1)
        return zs

    def _make_excited_solver(self, *, wavelength):
        """Build a solver whose feed voltages match the actual excitation:
        for plain designs, just the build_wires() voltages; for TL or
        Network designs, the per-port voltages after the network reduction
        so basis coefficients reflect the branch-induced port voltages.
        Without this, network-spec designs (where every named feed carries
        a placeholder V=0) would solve with no excitation — every basis
        coefficient is zero and `compute_impedance`'s V/I returns NaN."""
        if self._network is not None:
            # excited_state solves the same MNA system as the impedance
            # path, so resistive loads shape the current through their
            # physical series BC; it also returns the radiation efficiency
            # and the source input power the far field uses to normalise
            # gain.
            Y = self._compute_y_matrix(wavelength)
            (
                V_full,
                self._excited_efficiency,
                self._excited_p_in,
                self._excited_power_budget,
            ) = self._reducer.excited_state(Y, wavelength)
            feeds_resolved = self._solver_feeds(
                [complex(V_full[i]) for i in range(len(self._feeds))]
            )
            # End-port voltages (issue #579) follow the gap feeds in the
            # reducer's port ordering; force them in the excited solver so
            # the current distribution / far field see the branch-induced
            # node drive exactly like the gap ports do.
            n_f = len(self._feeds)
            end_port_voltages = [
                complex(V_full[n_f + k]) for k in range(len(self._end_ports))
            ]
            # Vertex-port voltages follow the end ports in the reducer's
            # port ordering (issue #898).
            n_fe = n_f + len(self._end_ports)
            vertex_port_voltages = [
                complex(V_full[n_fe + k]) for k in range(len(self._vertex_ports))
            ]
        elif self._tls:
            self._excited_efficiency = 1.0
            self._excited_power_budget = []
            Y = self._compute_y_matrix(wavelength)
            Y_total = self._apply_tls(Y, wavelength)
            V, driven = self._resolve_feed_voltages(Y_total)
            # Source input power at the driven ports of the TL-stamped port
            # model; the TLs are lossless so this equals the power entering
            # the wires.
            I_ports = Y_total @ V
            self._excited_p_in = 0.5 * float(
                sum((V[i] * np.conj(I_ports[i])).real for i in driven)
            )
            # Through _solver_feeds so each port's resolved voltage picks up
            # its walk-direction sign (issue #580) exactly like the network
            # path; identity when every feed was walked as authored.
            feeds_resolved = self._solver_feeds([complex(v) for v in V])
        else:
            self._excited_efficiency = 1.0
            self._excited_power_budget = []
            # Plain path: no port model here; input_power() derives P_in from
            # the excited solve's driving-point impedance(s) on demand.
            self._excited_p_in = None
            return self._make_solver(wavelength=wavelength)
        kw = {}
        if _solver_accepts_junctions_kwarg(self._solver):
            kw["junctions"] = self._junctions or None
        if self._end_port_junctions:
            # Legacy build_tls designs have no end ports, so this only
            # fires on the network path where end_port_voltages is set.
            kw["junction_ports"] = [
                (j, v)
                for j, v in zip(
                    self._end_port_junctions, end_port_voltages, strict=True
                )
            ]
        if self._vertex_port_members:
            # Same guard: only the network path declares vertex ports. The
            # resolved voltage comes out of the reducer in the deck's
            # convention, so it goes in through the same +-1 as above
            # (AK#1608).
            self._require_node_gaps()
            kw["node_gaps"] = [
                (pl, end, complex(v) * d)
                for (pl, end), v, d in zip(
                    self._vertex_port_members,
                    vertex_port_voltages,
                    self._vertex_dirs,
                    strict=True,
                )
            ]
        return self._construct_solver(
            feeds=feeds_resolved, wavelength=wavelength, kw=kw, share_z=True
        )

    @_captures_advisories
    def input_power(self):
        """Input power 1/2·Re(Σ V_f·I_f*) in watts over the SOURCE feeds of
        the excited solve — the gain normaliser (gain = 4π·U/P_in). Power
        burned in resistive loads and any ground absorption stay inside
        P_in (that is what makes 4π·U/P_in GAIN rather than directivity).

        Network / TL designs record it while resolving the excitation in
        `_make_excited_solver` (a load port is excited too, but it is not a
        source, so its absorbed power must not be summed — the port model
        separates the two). The plain path derives it from the excited
        driving-point impedance(s): I_f = V_f/Z_f, so each feed contributes
        ½·|V_f|²·Re(Z_f)/|Z_f|².
        """
        wavelength = self._wavelength_for(self.builder.freq)
        sim, _coeffs, z = self._solved_excited(wavelength)
        p_in = getattr(self, "_excited_p_in", None)
        if p_in is not None:
            return float(p_in)
        return self._p_in_from_excited(sim, z)

    @_captures_advisories
    def solver_diag(self):
        """Array Block solver diagnostics from the last solve (issue #613):
        which coupling path engaged (lattice-FFT / per-pair / dense
        H-matrix fallback) and, when the FFT path did not, why not.

        Delegates to `ArrayBlockSolver.solver_diag()` on the cached excited
        solver — the same instance `current_distribution()` reads currents
        from — so this needs no re-solve. Returns None before any solve has
        run, or when the configured model isn't Array Block (no
        `solver_diag` attribute), so the adapter can omit the field."""
        cached = getattr(self, "_solved_cache", None)
        if cached is None:
            return None
        sim = cached[1][0]
        diag = getattr(sim, "solver_diag", None)
        return diag() if diag is not None else None

    @_captures_advisories
    def current_distribution(self):
        self._raise_if_cancelled()
        sim, coeffs, _z = self._solved_excited(self._wavelength_for(self.builder.freq))
        knot_currents = sim.currents_at_knots(coeffs)
        out = []
        for w_idx, polyline in enumerate(self._polylines):
            knots = _polyline_knots(polyline, self._edge_segments[w_idx])
            out.append(
                WireCurrents(
                    knot_positions=np.ascontiguousarray(knots),
                    knot_currents=np.ascontiguousarray(knot_currents[w_idx]),
                )
            )
        return out

    @_captures_advisories
    def solved_currents(self):
        """The solve at the builder's frequency as `current_convergence`
        reads it (AK#2467): the polylines it was built on, their edge counts,
        the feeds by polyline arc length, the basis's roster name, and the
        basis evaluated at any arc length (``currents_at_knots`` with an
        ``s_array``, exact for every family but pulse). The pulse family also
        hands over each polyline's segment currents, its coefficients, since
        its ``currents_at_knots`` reads the staircase as an interpolation.
        Read off the solve this engine already ran at its frequency, as
        `far_sources` reads it: going through `_solved_excited` again would
        rebuild the excitation, a Y fill when Z is not shared (AK#1723).
        Solved here only when nothing is cached."""
        from ..current_convergence import SolvedCurrents

        self._raise_if_cancelled()
        wavelength = self._wavelength_for(self.builder.freq)
        cached = getattr(self, "_solved_cache", None)
        if cached is not None and cached[0][0] == float(wavelength):
            sim, coeffs, _z = cached[1]
        else:
            sim, coeffs, _z = self._solved_excited(wavelength)
        coeffs = np.asarray(coeffs)
        names = self._feed_names
        return SolvedCurrents(
            tups=self._design_tups,
            polylines=[np.asarray(p, dtype=float) for p in self._polylines],
            edge_segments=[[int(n) for n in e] for e in self._edge_segments],
            feeds=[
                (names[k] if k < len(names) else None, int(pl), float(arc))
                for k, (pl, arc, *_v) in enumerate(self._feeds)
            ],
            basis=basis_name(self._solver, self._solver_kwargs),
            evaluate=lambda s_arrays: sim.currents_at_knots(coeffs, s_array=s_arrays),
            segment_currents=(
                self._pulse_segment_currents(sim, coeffs)
                if _is_pulse(self._solver)
                else None
            ),
        )

    def _pulse_segment_currents(self, sim, coeffs):
        """Each polyline's pulse amplitudes: one coefficient per segment, in
        polyline order. Checked against momwire's own knot reading (an
        interior knot the mean of its two pulses, an end its one pulse), so a
        change in its coefficient layout is refused rather than drawn."""
        counts = [int(sum(e)) for e in self._edge_segments]
        if coeffs.size != sum(counts):
            raise ValueError(
                f"pulse basis: {coeffs.size} coefficients for {sum(counts)} "
                "segments; the staircase cannot be read off them"
            )
        bounds = np.concatenate([[0], np.cumsum(counts)])
        out = [coeffs[bounds[k] : bounds[k + 1]] for k in range(len(counts))]
        for seg, knots in zip(out, sim.currents_at_knots(coeffs), strict=True):
            mine = np.concatenate([seg[:1], 0.5 * (seg[:-1] + seg[1:]), seg[-1:]])
            scale = max(float(np.max(np.abs(mine))), 1e-300)
            if not np.allclose(mine, knots, rtol=0, atol=1e-9 * scale):
                raise ValueError(
                    "pulse basis: momwire's knot currents are not the means of "
                    "its coefficients; the staircase cannot be read off them"
                )
        return out

    @_captures_advisories
    def geometry_distribution(self):
        """Per-wire knot positions with zero currents — a cheap geometry-only
        snapshot that skips the (possibly slow) MoM solve.

        Same shape as `current_distribution()` so the web layer can pack it
        with the same helper, but it only reads `_polylines` / `_edge_segments`
        (both built in `__init__`), so it returns in milliseconds even for
        large arrays. The UI uses it to draw a newly-selected antenna's shape
        immediately, then fills in the heatmap/waveforms when the real solve
        lands."""
        out = []
        for w_idx, polyline in enumerate(self._polylines):
            knots = _polyline_knots(polyline, self._edge_segments[w_idx])
            out.append(
                WireCurrents(
                    knot_positions=np.ascontiguousarray(knots),
                    knot_currents=np.zeros(knots.shape[0], dtype=np.complex128),
                )
            )
        return out

    def _segment_dipoles(self, sim, coeffs):
        """Returns (mid, dr, i_mid) — concatenated per-segment midpoints,
        edge vectors, and midpoint currents from the MoM solution."""
        knot_currents = sim.currents_at_knots(coeffs)
        mids, drs, i_mids = [], [], []
        for w_idx, polyline in enumerate(self._polylines):
            knots = _polyline_knots(polyline, self._edge_segments[w_idx])
            cur = knot_currents[w_idx]
            drs.append(knots[1:] - knots[:-1])
            mids.append(0.5 * (knots[1:] + knots[:-1]))
            i_mids.append(0.5 * (cur[1:] + cur[:-1]))
        return (
            np.concatenate(mids, axis=0),
            np.concatenate(drs, axis=0),
            np.concatenate(i_mids, axis=0),
        )

    def _far_sources(self, sim, coeffs):
        """``(mid, dr, i_mid)``: the point sources the far-field sum reads.

        momwire#1664 moved momwire's own far readout, for the families whose
        current curves inside a segment (bs2 and the other degree >= 2
        splines, sinusoidal, Sinusoidal-Galerkin), from one trapezoid element
        per segment to the solved current integrated along it at Gauss
        points, and hands those sources out as `far_elements`. The pattern
        here reads the same sources, or the app and momwire's printout of one
        deck disagree (AK#2460: 3.8 dB at the peak of a nine-segment arc on
        bs2).

        `far_elements` answers in the caller's wires, the numbering
        `currents_at_knots` answers in, and the solver is built on
        `self._polylines`. A family that keeps the trapezoid answers one
        source per segment; `_segment_dipoles` is then used, the same
        trapezoid bit for bit. So is a momwire without `far_elements`.

        Per source, not per segment, is what every consumer wants: the buried
        split (`below_surface_mask`), the transmitted factors and the image
        act on each source's own point, as momwire's `_far_moments` does.
        momwire picks a CLIFF's medium per segment (`segment_mids`); nothing
        here models a cliff, and the faceted terrain is AK's own model, read
        at the sources' points."""
        dipoles = self._segment_dipoles(sim, coeffs)
        if not _offers_far_elements(sim):
            return dipoles
        mid, moment = sim.far_elements(np.asarray(coeffs))
        if mid.shape[0] == dipoles[0].shape[0]:
            return dipoles
        return (np.asarray(mid, dtype=float), *_split_moments(moment))

    def far_sources(self):
        """The solved far-field point sources ``(mid, dr, i_mid)``, or None
        when they are the per-segment trapezoid the knots of
        `current_distribution` already give (AK#2460). The web layer ships
        them beside the wires, so the server's cuts read what `gain_evaluator`
        reads.

        Read off the solve this engine already ran at its frequency, as
        `solved_gain_evaluator` reads it, and None before one: going through
        `_solved_excited` again would rebuild the excitation, a Y fill when Z
        is not shared (AK#1723), and reset the power bookkeeping."""
        cached = getattr(self, "_solved_cache", None)
        wavelength = self._wavelength_for(self.builder.freq)
        if cached is None or cached[0][0] != float(wavelength):
            return None
        sim, coeffs, _z = cached[1]
        if not _offers_far_elements(sim):
            return None
        mid, dr, i_mid = self._far_sources(sim, coeffs)
        n_seg = sum(int(np.sum(e)) for e in self._edge_segments)
        return None if mid.shape[0] == n_seg else (mid, dr, i_mid)

    def _below_plane_medium(self, freq_hz):
        """ε̃ = ε_r − jσ/(ωε₀) of the half-space under the plane — the SAME
        constants the matrix fill was given, so the pattern and the currents
        cannot describe two different soils. A faceted terrain solves flat
        Sommerfeld with its crest medium (issue #534), so that is the one
        used here too.

        None for free space and for a PEC plane: nothing radiates out of a
        perfect conductor, which is also the |k_m| → ∞ limit of the
        transmitted factors."""
        if self._ground is None or self._ground[0] in ("pec", "mininec"):
            # A MININEC ground's currents are a PEC solve's (AK#1655), so
            # nothing below its plane was solved in a medium either.
            return None
        if self._ground[0] == "terrain":
            eps_r, sigma = self._ground[1].crest_medium
        else:
            _, eps_r, sigma = self._ground
        return complex(eps_r) - 1j * float(sigma) / (2.0 * np.pi * freq_hz * EPS0)

    def _evaluate_M_perp(self, mid, dr, i_mid, k, theta, phi, freq_hz, vector=False):
        """|M_perp(θ,φ)|² on the (theta, phi) grids (radians).

        Elements ABOVE the ground plane radiate directly and through the
        geometric image: PEC polarity, then Fresnel coefficients on the
        reflected wave so ρ_h=−1, ρ_v=+1 recovers the PEC limit exactly.

        Elements BELOW it reach the air through the interface instead, as
        the transmitted plane wave of `in_medium.transmitted_m_perp`
        (momwire#570 / issue #1341). That moment is added to the direct
        term and imaged by nothing: the image is built from the above-ground
        elements alone, so every ground branch below — flat Fresnel,
        specular terrain, UTD terrain — acts on an image the buried
        elements never entered.

        Returns a real (n_theta, n_phi) array. ``vector``: the complex
        M_perp itself, (n_theta, n_phi, 3), instead of its squared magnitude
        (AK#1828: a metric's vertical and horizontal gain). The total path
        is untouched by it: every return below sums the same array it always
        did. Not over terrain with diffraction, whose UTD branch returns
        power only."""
        sin_t, cos_t = np.sin(theta), np.cos(theta)
        cos_p, sin_p = np.cos(phi), np.sin(phi)

        rx = sin_t[:, None] * cos_p[None, :]
        ry = sin_t[:, None] * sin_p[None, :]
        rz = np.broadcast_to(cos_t[:, None], rx.shape)
        rhat = np.stack([rx, ry, rz], axis=-1)

        M_below = None
        below = in_medium.below_surface_mask(mid, self._ground_z)
        if np.any(below):
            eps_t = self._below_plane_medium(freq_hz)
            if eps_t is not None:
                M_below = in_medium.transmitted_m_perp(
                    mid[below],
                    dr[below],
                    i_mid[below],
                    k,
                    in_medium.medium_wavenumber(eps_t, k),
                    rhat,
                    self._ground_z,
                )
            above = ~below
            mid, dr, i_mid = mid[above], dr[above], i_mid[above]

        phase = k * np.einsum("ijc,nc->ijn", rhat, mid)
        expp = np.exp(1j * phase)
        weighted = i_mid[:, None] * dr
        M = np.einsum("ijn,nc->ijc", expp, weighted)
        m_dot_r = np.sum(M * rhat, axis=-1)
        M_perp = M - m_dot_r[..., None] * rhat
        if M_below is not None:
            M_perp = M_perp + M_below

        if self._ground is None or mid.shape[0] == 0:
            # Nothing above the plane means nothing to image; the buried
            # elements are already placed through the interface.
            if vector:
                return M_perp
            return np.sum(M_perp.real**2 + M_perp.imag**2, axis=-1)

        # Geometric image — horizontal current flipped, vertical preserved,
        # mirrored across z = ground_z.
        z0 = self._ground_z
        mid_img = mid.copy()
        mid_img[:, 2] = 2 * z0 - mid[:, 2]
        dr_img = dr * np.array([-1.0, -1.0, 1.0])
        weighted_img = i_mid[:, None] * dr_img
        phase_img = k * np.einsum("ijc,nc->ijn", rhat, mid_img)
        expp_img = np.exp(1j * phase_img)
        M_img = np.einsum("ijn,nc->ijc", expp_img, weighted_img)
        m_img_dot_r = np.sum(M_img * rhat, axis=-1)
        M_img_perp = M_img - m_img_dot_r[..., None] * rhat

        if self._ground[0] == "pec":
            M_perp = M_perp + M_img_perp
            if vector:
                return M_perp
            return np.sum(M_perp.real**2 + M_perp.imag**2, axis=-1)

        # ("finite" / "finite-fast" / "mininec", eps_r, sigma) and
        # ("terrain", Terrain): polarisation basis
        # at each ray and Fresnel reflection on the image wave.
        # Vertical (TM, in-plane) and horizontal (TE, out-of-plane)
        # polarisation unit vectors for the reflected ray, written straight
        # from the azimuth/zenith angles rather than from the horizontal
        # projection s = sin(theta). Dividing by s degenerates at the zenith
        # (s -> 0, the plane of incidence is undefined): the old s->1.0 guard
        # collapsed BOTH vectors to zero there, dropping the reflected wave and
        # reading ~3 dB low. The phi-limit h_hat=(-sin phi, cos phi, 0),
        # v_hat=(-cos phi, -sin phi, 0) is exact, unit, orthonormal to rhat,
        # and recovers the PEC limit (rho_h=-1, rho_v=+1) at theta=0.
        cos_p_g = np.broadcast_to(cos_p[None, :], rx.shape)
        sin_p_g = np.broadcast_to(sin_p[None, :], rx.shape)
        cos_t_g = np.broadcast_to(cos_t[:, None], rx.shape)
        sin_t_g = np.broadcast_to(sin_t[:, None], rx.shape)
        h_hat = np.stack([-sin_p_g, cos_p_g, np.zeros_like(rx)], axis=-1)
        v_hat = np.stack([-cos_p_g * cos_t_g, -sin_p_g * cos_t_g, sin_t_g], axis=-1)
        M_img_h = np.sum(M_img_perp * h_hat, axis=-1)
        M_img_v = np.sum(M_img_perp * v_hat, axis=-1)

        omega = 2 * np.pi * freq_hz
        if self._ground[0] == "terrain":
            # Faceted terrain (issue #534): per direction, find the facet
            # the specular point lands on, shift the image plane to the
            # facet surface (an extra 2·k·z_f·cosθ path phase — z_f ≤ 0
            # below the crest, so the reflected wave rides the full
            # effective height), tilt the incidence angle by the facet
            # slope, and evaluate Fresnel with the facet's medium. The
            # image itself stays the z=ground_z mirror built above; the
            # plane shift factors out as a per-direction scalar phase.
            terrain = self._ground[1]
            w = np.abs(i_mid) * np.linalg.norm(dr, axis=1)
            wsum = float(np.sum(w))
            h_ref = (
                float(
                    (np.sum(w * mid[:, 2]) / wsum) if wsum > 0 else np.mean(mid[:, 2])
                )
                - z0
            )
            sec_idx = terrain.sector_for(np.degrees(phi))
            if terrain.diffraction and vector:
                raise NotImplementedError(
                    "polarised gain over terrain with diffraction"
                )
            if terrain.diffraction:
                # Issue #1373: shadowing, the exact tilted-mirror reflection
                # and UTD wedge diffraction at the facet breaks. This is the
                # DEFAULT branch since the #1373 follow-up; the specular path
                # below is #534's, reached by a caller that names
                # diffraction=False, and stays bit-identical for it.
                return terrain_utd_power(
                    terrain,
                    sec_idx,
                    mid,
                    dr,
                    i_mid,
                    k,
                    omega,
                    theta,
                    phi,
                    rhat,
                    h_hat,
                    v_hat,
                    M_perp,
                    z0,
                    h_ref,
                    m_below=M_below,
                )
            z_f = np.empty(rx.shape)
            beta_g = np.empty(rx.shape)
            eps_g = np.empty(rx.shape)
            sig_g = np.empty(rx.shape)
            for i, sector in enumerate(terrain.sectors):
                cols = sec_idx == i
                if not np.any(cols):
                    continue
                zf_t, b_t, e_t, s_t = specular_cut(sector, theta, h_ref)
                z_f[:, cols] = zf_t[:, None]
                beta_g[:, cols] = b_t[:, None]
                eps_g[:, cols] = e_t[:, None]
                sig_g[:, cols] = s_t[:, None]
            pf = np.exp(2j * k * z_f * cos_t_g)
            M_img_h = M_img_h * pf
            M_img_v = M_img_v * pf
            th_loc = np.clip(theta[:, None] - beta_g, 0.0, np.pi / 2)
            # On untilted facets keep the exact same trig route as the flat
            # branch (rz / s·s) so the single-flat-facet terrain reproduces
            # ("finite", eps, sigma) bit-for-bit — issue #534 gate 1.
            cos_ti = np.where(beta_g == 0.0, rz, np.cos(th_loc))
            eps_c = eps_g - 1j * sig_g / (omega * EPS0)
        else:
            _, eps_r, sigma = self._ground
            eps_c = eps_r - 1j * sigma / (omega * EPS0)
            cos_ti = rz
        # (eps_c - 1) + cos^2, not eps_c - sin^2: exact at eps_c = 1 (AK#1545)
        Q = np.sqrt(eps_c - 1.0 + cos_ti * cos_ti)
        rho_h = (cos_ti - Q) / (cos_ti + Q)
        rho_v = (eps_c * cos_ti - Q) / (eps_c * cos_ti + Q)

        # PEC reflection corresponds to ρ_h=−1, ρ_v=+1. The image we built
        # already has the PEC sign convention baked in, so we need the
        # Fresnel-vs-PEC ratio per polarisation:
        #     reflected_h = (−ρ_h) · M_img_h        # PEC was +1·M_img_h
        #     reflected_v = (+ρ_v) · M_img_v        # PEC was +1·M_img_v
        M_refl = (rho_v * M_img_v)[..., None] * v_hat - (rho_h * M_img_h)[
            ..., None
        ] * h_hat
        M_perp = M_perp + M_refl
        if vector:
            return M_perp
        return np.sum(M_perp.real**2 + M_perp.imag**2, axis=-1)

    @_captures_advisories
    def far_field(self, *, n_theta=90, n_phi=360, del_theta=1, del_phi=1):
        assert 90 % n_theta == 0 and 90 == del_theta * n_theta
        assert 360 % n_phi == 0 and 360 == del_phi * n_phi

        # NEC convention: θ from 0 to 90−Δθ, the closed φ ring 0..360.
        theta_deg = np.linspace(0, 90 - del_theta, n_theta)
        phi_deg = np.linspace(0, 360, n_phi + 1)
        gain = self.gain_evaluator()
        dBi = gain(theta_deg, phi_deg)

        rings = dBi.tolist()
        return FarField(
            rings=rings,
            max_gain=float(np.max(dBi)),
            min_gain=float(np.min(dBi)),
            thetas=theta_deg,
            phis=phi_deg,
            in_medium_moment_fraction=gain.moment_below,
        )

    @_captures_advisories
    def gain_evaluator(self):
        """Gain in dBi at arbitrary directions, off one solve (issue #1669).

        Returns a callable ``gain(theta_deg, phi_deg)`` taking two 1-D angle
        arrays (θ from the zenith, φ from +x) and returning the (n_theta,
        n_phi) grid in dBi. The solve, the moment set and the gain normaliser
        are fixed when this is called, so a peak search can make many small
        evaluations without rebuilding any of them.

        θ is not limited to NEC's 0..90−Δθ. Over a ground the lower
        hemisphere is the caller's to exclude (``gain.has_ground``); in free
        space it is as real as the upper one. The callable also carries
        ``moment_below``, the #1341 readout `far_field` reports."""
        self._raise_if_cancelled()

        wavelength = self._wavelength_for(self.builder.freq)
        sim, coeffs, _z = self._solved_excited(wavelength)
        # Gain normaliser from the source input power (same convention as the
        # web solve path): gain = 4π·U/P_in = η₀k²/(8π·P_in)·|M_perp|². Load
        # loss lives inside P_in, so terminated antennas come out as GAIN with
        # no efficiency multiply.
        p_in = self.input_power()
        return self._gain_evaluator_from(
            sim, coeffs, p_in, getattr(self, "_excited_efficiency", 1.0), wavelength
        )

    def solved_gain_evaluator(self):
        """A builder of `gain_evaluator`'s callable off the solve this engine
        ALREADY ran, or None when it ran none at its current frequency
        (AK#1727).

        The live solve reads impedance, currents and input power; the compare
        table then asks for the same design's far-field metrics, and building
        a fresh engine for them filled Z again. What the evaluator needs from
        the solve is the excited solver, its coefficients and the source input
        power, all of which `_solved_excited` left behind; this snapshots them
        without constructing another solver, so it costs no LU and no fill,
        and the returned thunk builds the same evaluator `gain_evaluator` would
        (one shared `_gain_evaluator_from`).

        The snapshot is what outlives the request, so the engine's held Z
        (`_share_z_fill`) is released here: nothing the thunk does reads it,
        and the excited solver's fill wrapper would otherwise keep a full
        n_basis² matrix alive between requests. The engine is not to be
        solved again after this call (it would only refill, never go wrong).
        """
        cached = getattr(self, "_solved_cache", None)
        wavelength = self._wavelength_for(self.builder.freq)
        if cached is None or cached[0][0] != float(wavelength):
            return None
        sim, coeffs, z = cached[1]
        # `input_power`'s answer, read off the state the last `_solved_excited`
        # (at this wavelength, per the key above) left, instead of re-running
        # the excitation that recomputes it.
        p_in = getattr(self, "_excited_p_in", None)
        p_in = float(p_in) if p_in is not None else self._p_in_from_excited(sim, z)
        efficiency = getattr(self, "_excited_efficiency", 1.0)
        held = self.__dict__.get("_z_fill_held")
        if held is not None:
            held[0] = None

        def build():
            return self._gain_evaluator_from(sim, coeffs, p_in, efficiency, wavelength)

        return build

    def _gain_evaluator_from(self, sim, coeffs, p_in, efficiency, wavelength):
        """`gain_evaluator`'s callable from an excited solve's state: the
        solver and coefficients, the source input power and the radiation
        efficiency (read only by the p_in ≤ 0 fallback)."""
        k = 2.0 * np.pi / wavelength
        freq_hz = self.builder.freq * 1e6
        mid, dr, i_mid = self._far_sources(sim, coeffs)

        # Issue #1341: informational, not a caveat — `_evaluate_M_perp`
        # places the currents below the plane through the interface. The
        # share of Σ|I·dl| down there is a property of the antenna, and the
        # one number the readout can report about it for free.
        moment_below = in_medium.moment_fraction(
            dr, i_mid, in_medium.below_surface_mask(mid, self._ground_z)
        )

        if p_in > 0:
            directivity_norm = ETA0 * k * k / (8.0 * np.pi * p_in)
        else:
            # Defensive fallback (a pathological R_in ≤ 0): normalise by the
            # integrated pattern instead. Cell-centred grid over the sphere,
            # upper hemisphere only with ground (the image contribution is
            # already folded into |M_perp|² there).
            n_th_int, n_ph_int = 90, 180
            if self._ground is not None:
                theta_int = (np.arange(n_th_int) + 0.5) * (np.pi / 2 / n_th_int)
                dtheta = np.pi / 2 / n_th_int
            else:
                theta_int = (np.arange(n_th_int) + 0.5) * (np.pi / n_th_int)
                dtheta = np.pi / n_th_int
            phi_int = np.arange(n_ph_int) * (2 * np.pi / n_ph_int)
            dphi = 2 * np.pi / n_ph_int
            mag2_int = self._evaluate_M_perp(
                mid, dr, i_mid, k, theta_int, phi_int, freq_hz
            )
            p_rad = float(np.sum(mag2_int * np.sin(theta_int)[:, None]) * dtheta * dphi)
            if p_rad <= 0:
                raise RuntimeError("computed zero radiated power")
            directivity_norm = 4 * np.pi / p_rad * efficiency

        def gain(theta_deg, phi_deg):
            theta = np.deg2rad(np.atleast_1d(np.asarray(theta_deg, float)))
            phi = np.deg2rad(np.atleast_1d(np.asarray(phi_deg, float)))
            # In row blocks: `_evaluate_M_perp` holds an (n_theta, n_phi,
            # n_segments) complex array, and a whole-sphere grid in free space
            # is twice NEC's hemisphere. Blocking keeps that array near
            # _GAIN_BLOCK elements whatever grid the caller asks for.
            rows = max(1, _GAIN_BLOCK // max(1, phi.size * mid.shape[0]))
            mag2 = np.concatenate(
                [
                    self._evaluate_M_perp(
                        mid, dr, i_mid, k, theta[r : r + rows], phi, freq_hz
                    )
                    for r in range(0, theta.size, rows)
                ]
            )
            # Floor before log so points where M_perp is exactly zero (poles,
            # nulls below quantisation) don't produce −inf.
            return 10.0 * np.log10(np.maximum(directivity_norm * mag2, 1e-30))

        def polarized(theta_deg, phi_deg):
            # AK#1828: the vertical (E_theta) and horizontal (E_phi) parts of
            # `gain`, the same normaliser on the two components of M_perp,
            # which is perpendicular to r and so lies in their plane. Their
            # powers sum to `gain`'s to rounding, never bit for bit: `gain`
            # is the one the pattern table and every total reads.
            theta = np.deg2rad(np.atleast_1d(np.asarray(theta_deg, float)))
            phi = np.deg2rad(np.atleast_1d(np.asarray(phi_deg, float)))
            rows = max(1, _GAIN_BLOCK // max(1, phi.size * mid.shape[0]))
            vec = np.concatenate(
                [
                    self._evaluate_M_perp(
                        mid,
                        dr,
                        i_mid,
                        k,
                        theta[r : r + rows],
                        phi,
                        freq_hz,
                        vector=True,
                    )  # fmt: skip
                    for r in range(0, theta.size, rows)
                ]
            )
            st, ct = np.sin(theta)[:, None], np.cos(theta)[:, None]
            sp, cp = np.sin(phi)[None, :], np.cos(phi)[None, :]
            m_th = vec[..., 0] * ct * cp + vec[..., 1] * ct * sp - vec[..., 2] * st
            m_ph = -vec[..., 0] * sp + vec[..., 1] * cp
            return tuple(
                10.0 * np.log10(np.maximum(directivity_norm * np.abs(m) ** 2, 1e-30))
                for m in (m_th, m_ph)
            )

        gain.has_ground = self._ground is not None
        gain.moment_below = moment_below
        gain.polarized = polarized
        return gain
