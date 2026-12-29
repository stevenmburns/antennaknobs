"""Bridge antennaknobs's Builder idiom into momwire's web AntennaExample.

Each `designs/<name>.py` exposes a `Builder` class with `default_params`
(a MappingProxyType of physics knobs). We walk that registry, derive a
`ParamSpec` schema from `default_params` (with optional per-design
overrides under the reserved `ui_params` key), and register one
`AntennaExample` per design so the existing momwire web frontend can
drive it without per-design glue.

Reserved keys inside `ui_params`:
  default_view     : "xy" | "yz" | "xz" | "iso"  — initial camera projection
  target_z0        : float — reference impedance for SWR (default 50). The
                     design's value; a request's `z0_ohms` outranks it for
                     that request (AK#1735), see `request_z0`.
  meas_freq_range  : (lo, hi)  — measurement-freq slider span override. Since
                     AK#1682 the dial's travel IS the sweep range, so this is
                     also where the sweep runs (log-spaced, the app's density)
                     unless `sweep_range` says more.
  bands            : tuple[BandSpec] — band tabs (default amateur set, 160m–70cm)
  sweep_range      : {lo, hi, spacing, step | points}
                     — the frequency sweep's range and grid, MHz (AK#1682),
                     which the measurement dial also travels. `spacing` is
                     "lin" (default) or "log"; the density is optional:
                     `step` in MHz for lin, or `points` (the total count
                     across [lo, hi]) for either spacing, and without one
                     the app picks it. A served `points_per_decade` (log,
                     kept for backward compatibility) converts to `points`
                     on the way in: points = round(ppd * log10(hi/lo)) + 1,
                     at least 2 — a band-locked 14.0-14.35 MHz range no
                     longer reads as ~1,500 points/decade for 17 points.
                     Outranks `meas_freq_range` and `sweep_policy`; a
                     session edit from the dial's right-click menu outranks
                     it. File designs (.nec FR card, .ssn Generator sweep)
                     fill it from the file.
  sweep_policy     : (anchor, lo_factor, hi_factor) — the range, relative to
                     the design / measurement frequency, when no absolute one
                     is declared
  multi_feed       : bool — declare multi-feed response shape
  notes            : str — informational note shown under the antenna
                     selector (deck-backed designs fill it from
                     NecDeck.skipped_note() to list the cards the import
                     recorded but did not apply)
  ground_requirement : "sommerfeld" — the design only means anything under
                     that ground model (the buried-wire designs); the
                     frontend auto-selects finite ground + the Sommerfeld
                     method on load and notes it in the ground panel
                     instead of letting the default refl-coef method hit
                     the solver's by-name refusal
  budget_labels    : dict {structural_label: display_label} — display
                     renames for power-budget rows (issue #489). Keys are
                     the STRUCTURAL labels the solver emits ("unun:
                     Transformer pri→ant (mag)", "TL rig→pri"); values
                     are what the UI shows ("unun core (mag)",
                     "feedline"). Exact-match only, unmatched rows pass
                     through unchanged — the mapping can retitle rows but
                     never hide one. Tests keep pinning the structural
                     labels; this is presentation only.
  layout           : dict {columns: int} — pin the knob grid to a fixed
                     column count so per-param `layout` col positions are
                     stable (default: responsive auto-flow packing)
  <param_name>     : dict of {min, max, step, unit, label, description,
                              precision, kind, sweepable, enum_options,
                              layout, hidden}
                     — slider-bounds + metadata overrides for one param.
                     `layout` is {row, col, row_span, col_span} (1-indexed
                     CSS grid lines, all optional) to place this knob
                     explicitly. `hidden: True` suppresses the control
                     entirely (the param stays pinned at its default value
                     through solves) — for a knob that's degenerate with
                     another. `description` is one sentence rendered as the
                     knob's tooltip in place of the default "label · param:
                     name" (AK#1709) — SY-knob decks use it for the SY
                     card's comment while the knob itself shows the short
                     SY spelling. Anything missing falls back to
                     auto-derived defaults.

Everything else in `default_params` becomes a `ParamSpec`. Numeric
defaults become float sliders with auto bounds (±50% around default);
ints become int sliders; bools become checkboxes; complex defaults are
skipped (no UI yet — the request can still override via re/im dict).
"""

from __future__ import annotations

import importlib
import logging
import math
import os
import pathlib
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, NamedTuple

import numpy as np

from antennaknobs.builder import (
    Array1x2Builder,
    Array1x4Builder,
    Array1x4GroupedBuilder,
    Array2x2Builder,
    Array2x4Builder,
    diff_params,
    resolve_variant_params,
)
from antennaknobs.density import default_nsegs, nsegs_by_degree
from antennaknobs.soil_presets import SOIL_PRESETS as _SOIL_PRESETS
from antennaknobs.soil_presets import TERRAIN_WATER as _TERRAIN_WATER
from antennaknobs.network import PortAtEnd, PortAtVertex, PortOnWire, as_wire
from antennaknobs.wire_catalog import port_at, port_wire

try:
    from antennaknobs.engines.pynec import DEFAULT_GROUND, PyNECEngine, takes_fill_reuse
except ImportError:
    PyNECEngine = None
    DEFAULT_GROUND = ("finite", 13.0, 0.005)

    def takes_fill_reuse() -> bool:
        return False


# OpenNEC through pyopennec's porty interface: PyNECEngine's model on a
# port-admittance solve (engines/opennec.py). The class imports whether or not
# pyopennec does; the roster gates on the module, which the server reads per
# request.
try:
    from antennaknobs.engines.opennec import OpenNECEngine
except ImportError:
    OpenNECEngine = None


from antennaknobs.engines.momwire import (
    CHANGES_ANSWER_DRIFT,
    EXACT_KERNEL_CHOICES,
    FEATURE_INFO,
    FEATURE_SWITCHES,
    LAST_DIGITS_DRIFT,
    MomwireEngine,
    _is_razor2p,
    exact_kernel_served,
    feature_seedable,
    feature_served,
    pair_reuse_certified,
    seed_value,
    _ends_in_the_plane,
    _takes_pair_reuse,
    _solver_supports_ground_eps,
    gap_ports_of,
    split_wires_at_plane_with_ports,
    whole_wire_names,
)
from antennaknobs.engines.nec2 import NEC2Engine
from antennaknobs.engines.nec42 import NEC42Engine
from antennaknobs.engines.nec5 import (
    DISTRIBUTED_PORT_REFUSAL,
    NULL_GAIN_DB,
    REFL_COEF_REFUSAL,
    NEC5Engine,
    _network_needs_reducer,
)
from antennaknobs.terrain import (
    BUILTIN_PRESET_NAMES,
    Terrain,
    TerrainField,
    TerrainMarker,
    TerrainPreset,
    cliff_terrain,
    hillside_terrain,
    levee_terrain,
)
import momwire
from momwire import BSplineSolver

from .. import engine_names, momwire_bases
from ..auto_match import tuner_advisories, tuner_holding_match, tuner_rows
from ..fill_report import refused_payload
from ..geometry import flat_wires_to_polylines
from ..knob_sweep import sanitize_sweep_hint
from .examples import REGISTRY, register
from ..frequency_range import sweep_policy as _derive_sweep_policy
from .examples._base import (
    DEFAULT_AMATEUR_BANDS,
    AntennaExample,
    BandSpec,
    ParamGroupSpec,
    ParamSpec,
    ResultFieldSpec,
)

C_LIGHT = 299_792_458.0

_logger = logging.getLogger(__name__)

# Sentinel impedance for an open-circuited feed on the wire protocol. The
# network core reports a true open (e.g. a series matchbox capacitor slider
# at 0 F) as Z = inf (issue #289), but JSON has no Infinity/NaN — json.dumps
# would emit literals the browser's JSON.parse rejects, killing the whole
# solve/sweep response. Clamp to this huge-but-finite value instead: |Γ|
# lands at ~1−1e−7 so the SWR readout shows ∞, the Smith chart pins at the
# open point, and the R/X readout renders it as "∞ (open)" (the frontend
# treats ≥1e8 Ω as open).
Z_OPEN_OHMS = 1.0e9


def _json_safe_z(z: complex) -> complex:
    """Clamp a non-finite impedance to the open-circuit sentinel."""
    z = complex(z)
    if math.isfinite(z.real) and math.isfinite(z.imag):
        return z
    return complex(Z_OPEN_OHMS, 0.0)


DESIGNS_PKG = "antennaknobs.designs"
# Resolve the designs directory from the installed package, never a path relative
# to this file: web/ and src/antennaknobs/ are siblings in a source checkout, but
# once installed from a wheel they are separate top-level packages with no `src/`
# in between. __path__ points at the real location in both layouts.
DESIGNS_DIR = pathlib.Path(importlib.import_module(DESIGNS_PKG).__path__[0])

# Memory budget (MB) for momwire's batched frequency sweeps, injected into
# the B-spline family solvers' `swept_mem_mb` kwarg (momwire >= 0.9). None
# (unset) leaves momwire's default (256 MB) — appropriate for local use;
# the hosted fly.toml sets ANTENNAKNOBS_SWEPT_MEM_MB=64 so two concurrent
# worst-case sweeps stay well inside the 2 GB VM. Read at import, like the
# server's ANTENNAKNOBS_MAX_BASIS caps.
_SWEPT_MEM_MB = (
    int(os.environ["ANTENNAKNOBS_SWEPT_MEM_MB"])
    if os.environ.get("ANTENNAKNOBS_SWEPT_MEM_MB")
    else None
)

# ---------------------------------------------------------------------------
# Backend registry (issue #628)
# ---------------------------------------------------------------------------

# The solver roster is ONE structure: the class the server constructs plus the
# metadata the frontend renders its picker from. Before #628 the two halves
# lived in different languages (this dict here, a hand-kept `BACKEND_ORDER` /
# `BACKEND_LABEL` / `BackendOptsMap` in lib/backends.ts) and the failure mode of
# drift was silent absence — sg landed server-side with both
# repos' CI green and no tab in the UI (#626/#627). Now GET /capabilities serves
# this list and the frontend has no roster of its own, so registering a solver
# here is the whole change.


@dataclass(frozen=True)
class _BackendOption:
    """One generic numeric solver knob the frontend renders from the roster.

    `key` is BOTH the client-side opts key and the snake_case constructor
    kwarg on the wire — one name, so a served knob cannot land under the
    wrong wire key. [min, max] must sit inside the hosted sanitiser's range
    for that kwarg (_HOSTED_MODEL_OPTIONS below); pinned by a test.
    """

    key: str
    label: str
    min: float
    max: float
    step: float
    default: float


@dataclass(frozen=True)
class _BackendSpec:
    name: str
    label: str
    # The momwire solver class, or None for the PyNEC entry — PyNEC rides the
    # separate `solver: "pynec"` request field, never `momwire_model`.
    solver: type | None
    kind: str = "momwire"
    supports_ground: bool = True
    options: tuple[_BackendOption, ...] = ()
    # Bespoke frontend panel for the knobs no generic numeric renderer can
    # carry (degree tabs, checkbox-gated smoothing, the feed-model tablist).
    # A name, not a backend check: the component is selected by this hint.
    panel: str | None = None
    # comboInappropriate policy, as capabilities rather than name lists:
    # `accelerator` = built for arrays (overkill on one element), and
    # `dense_family` = minutes per solve on a benchmark-class mesh.
    accelerator: bool = False
    dense_family: bool = False
    # Constructor kwargs this roster entry BINDS, the shape momwire's own deck
    # roster and antennaknobs' CLI variants already use (class + kwargs). They
    # are applied after the request's model_options and win over them, so a
    # bound lane cannot be flipped into a different one from the wire.
    bound: Mapping[str, object] = field(default_factory=dict)
    # Which of `_OPTION_SPECS` this backend EXPOSES (antennaknobs#1006 G2-6).
    #
    # "ACCEPTS" AND "EXPOSES" ARE DIFFERENT FACTS AND THIS FIELD IS THE
    # SECOND ONE. What a constructor accepts is measurable — construct it and
    # see. What the product offers is a DECISION, and it used to be encoded by
    # the `panel` hint. This field is the decision; the `panel` hint is what it
    # replaces.
    #
    # The distinction is not academic. `BSplineSolver` accepts `feed_model`
    # and its `feed_model` axis holds only "segment-gap", so the panel has
    # never offered or sent it. `SinusoidalSolver` accepts it too and REFUSES
    # the value "point" (momwire#212) — which is the served default — so a
    # roster built from what the class accepts would have sent a point gap to
    # the one solver that raises on it, on every stock request. `RazorSolver`
    # accepts `degree` and `n_qp_source` and has never shown either.
    #
    # GATED AS `exposed ⊆ accepted`, by construction, in
    # tests/test_backend_model_kwargs_1006.py: every exposed kwarg must be
    # constructible on this class, so the product can never offer a knob the
    # engine rejects. The reverse is deliberately NOT gated — requiring
    # accepted ⊆ exposed would assert a product decision as if it were a fact
    # about the class, which is precisely the error that produced the
    # `feed_model` bug above.
    #
    # `inspect.signature` cannot measure the "accepted" half either:
    # `HMatrixSolver` reports NO keyword arguments and takes the full B-spline
    # set through `**kwargs`, and `SinusoidalGalerkinSolver` reports only
    # `feed_model` while plainly accepting `extended_kernel`. Construct it.
    model_kwargs: tuple[str, ...] = ()

    # Interactive default for the client-side segments/wire knob, READ from
    # antennaknobs' one density table rather than written here (#1543). It
    # used to be a field with a per-entry literal, which is how the roster
    # and the CLI came to hold different numbers for the same engine.
    @property
    def default_n_per_wire(self) -> int:
        n = default_nsegs(self.name)
        if n is None:
            # A roster entry with no density is a table this file cannot
            # serve: `defaultOptsFor` would put `undefined` on the knob. Fail
            # at roster-build time, where the missing row is obvious.
            raise KeyError(
                f"backend {self.name!r} has no antennaknobs.density entry; "
                "every roster entry needs one (#1543)"
            )
        return n

    # The per-degree densities for a backend whose DEGREE is its basis, or
    # None. Served so the frontend can follow a degree tab without a table of
    # its own — `lib/backends.ts` carries no engine names (#1006 G2-6).
    @property
    def default_n_per_wire_by_degree(self) -> dict[str, int] | None:
        by_degree = nsegs_by_degree(self.name)
        # Stringified because this is the wire: JSON object keys are strings,
        # and a Python-side int key would arrive as one anyway.
        return None if by_degree is None else {str(d): n for d, n in by_degree.items()}


_N_QP_CONST = _BackendOption(
    key="n_qp_const",
    label="n_qp_const (GL pts)",
    min=2,
    max=32,
    step=1,
    default=8,
)

# The constructor kwargs each family takes, MEASURED by construction (see
# `_BackendSpec.model_kwargs`). Shared tuples because the families genuinely
# share a constructor surface — bs2/hmatrix/arrayblock are one class and
# two accelerated subclasses — so a per-entry literal would be three copies
# that drift apart.
#
# The one asymmetry worth noticing: `n_qp_const` is the sinusoidal family's
# and NOT the b-spline family's, while everything else runs the other way.
# That is not an oversight — the two families quadrature differently, and it
# is exactly the kind of fact the `panel` hint could not express, since it
# named a panel rather than a set of knobs.
# EXPOSED, not accepted — see `_BackendSpec.model_kwargs`. These lists
# reproduce the request payloads the bespoke panels produced, which is what
# makes the renderer swap a refactor rather than a behaviour change.
#
# THE ORDER IS THE WIRE ORDER, and it is the panels' emission order rather
# than alphabetical for exactly one reason: it makes the serialized request
# BYTE-IDENTICAL to the pre-refactor one, so the equivalence fixture can
# compare bytes instead of parsed objects. JSON key order carries no meaning
# to the server — these are constructor kwargs — so this ordering is a
# testing affordance, not a contract, and it can be re-sorted freely once
# that fixture is retired.
#
# `feed_model` is exposed by the GALERKIN member only: the point-matched
# `SinusoidalSolver` refuses the point gap (momwire#212), so exposing it there
# would offer — and default to — a value that raises.
_SIN_KWARGS = ("n_qp_const", "extended_kernel")
_SIN_GALERKIN_KWARGS = ("n_qp_const", "feed_model", "extended_kernel")
_BSPLINE_FAMILY_KWARGS = (
    "degree",
    # EXPOSED as of momwire#891 + Steve's decision. The row used to declare
    # only the segment gap while the constructor defaulted to the POINT gap —
    # so the family had a feed model it could not be asked about, and the
    # composition line said the wrong one. Now the axis is honestly
    # multi-valued and the choice is offered.
    #
    # The request payload therefore GAINS `feed_model` for these three
    # backends. That is a deliberate wire change, and it does not move any
    # number: "point" was already the solver's default, so the stock request
    # now states explicitly what it was getting implicitly.
    "feed_model",
    "n_qp_pair",
    "n_qp_source",
    "feed_smoothing_factor",
    "use_singular_enrichment",
    "enrichment_variant",
    "tikhonov_lambda",
    "auto_tap_ratio_threshold",
    "n_qp_sing",
    "enrichment_min_k",
    "extended_kernel",
)
# `degree` and `n_qp_source` are ACCEPTED here and have never been offered:
# the basis axis is ("tent",), and the razor panel has only ever shown the
# kernel toggle. Exposing either would change the request payload.
_RAZOR_KWARGS = ("extended_kernel",)
# The NEC-4.2 slot's one knob. The other subprocess engines take none.
_NEC42_KWARGS = ("sommerfeld",)


# Each momwire tab's class and binding come from the one roster the CLI reads
# too (AK#1560); this table adds only what the app renders.
_ROSTER = momwire_bases.BASES

_BACKENDS: tuple[_BackendSpec, ...] = (
    _BackendSpec(
        name="sinusoidal",
        model_kwargs=_SIN_KWARGS,
        label="Sinusoidal",
        solver=_ROSTER["sinusoidal"].solver,
        options=(_N_QP_CONST,),
    ),
    # The same three-term basis as "sinusoidal", tested variationally rather
    # than point-matched (momwire#182). Not the interactive default — no C++
    # accelerator and no distributed wire loading, and the fill costs several
    # times the point-matched one — but a first-class backend tab, and the one
    # solver carrying the feed-model choice ("NEC-compatible vs converged",
    # issue #640), which is what its bespoke panel renders.
    _BackendSpec(
        name="sg",
        model_kwargs=_SIN_GALERKIN_KWARGS,
        label="Sin-Galerkin",
        solver=_ROSTER["sg"].solver,
        options=(_N_QP_CONST,),
        panel="sin-galerkin",
        dense_family=True,
    ),
    _BackendSpec(
        name="bs2",
        model_kwargs=_BSPLINE_FAMILY_KWARGS,
        label="B-spline",
        solver=_ROSTER["bs2"].solver,
        panel="bspline",
        dense_family=True,
    ),
    # Hierarchical (H-matrix / ACA) accelerator — same B-spline basis as
    # The pulse basis (#1148). momwire's roster names it `pulse` and binds it
    # to `HarringtonSolver` — point-matched pulse expansion, the textbook
    # method-of-moments formulation, and a first-class capability row rather
    # than a variant of another tab: `basis=('pulse',)`,
    # `testing=('point-matching',)`, all three ground models, centre feeds.
    #
    # It was excluded for no reason anyone recorded — #1006 called it an
    # accident and #1148 measured that nothing about it is unserved. Its own
    # capability row carries what it cannot do (no wire loading, no junction
    # ports, no node gaps, no per-wire radius, no buried fill), so the
    # existing per-design restriction machinery narrows it exactly as it
    # narrows every other tab; nothing here needs to know.
    #
    # No model options: the axes it spans are single-valued, so there is
    # nothing on this panel to choose.
    _BackendSpec(
        name="pulse",
        model_kwargs=(),
        label="Harrington (pulse)",
        solver=_ROSTER["pulse"].solver,
    ),
    # bs2; model_options forward verbatim (degree, aca_eta,
    # aca_leaf_size, aca_tol, solve_tol, …). Only singular enrichment falls
    # back to the dense bs2 solve inside HMatrixSolver
    # (`_hmatrix_unsupported`); every ground model — PEC image, reflection
    # coefficient, Sommerfeld — rides the accelerated path (measured, #830).
    _BackendSpec(
        name="hmatrix",
        model_kwargs=_BSPLINE_FAMILY_KWARGS,
        label="H-matrix (ACA)",
        solver=_ROSTER["hmatrix"].solver,
        panel="bspline",
        accelerator=True,
        dense_family=True,
    ),
    # Element-aware array-block accelerator (sibling of hmatrix) for arrays of
    # identical/few-shape elements: dense per-shape self-blocks + low-rank
    # coupling, block-Jacobi GMRES. Same B-spline basis and model_options as
    # bs2/hmatrix (degree, aca_tol, solve_tol, …); on a single connected
    # structure it degrades to one element and matches the dense bs2 solve.
    # Its density is `antennaknobs.density`'s, like every entry here (#1543).
    _BackendSpec(
        name="arrayblock",
        model_kwargs=_BSPLINE_FAMILY_KWARGS,
        label="Array-block",
        solver=_ROSTER["arrayblock"].solver,
        panel="bspline",
        accelerator=True,
        dense_family=True,
    ),
    # Tent basis tested by NEC-5's razor-blade (mixed-potential) rule rather
    # than point-matched or Galerkin (momwire#309/#432), with the two-point
    # centroid trapezoid momwire#316 identified for the testing-path integral.
    #
    # ONLY THE TWO-POINT LANE IS OFFERED HERE. `RazorSolver`'s other lane takes
    # `n_qp_path` Gauss-Legendre nodes per wing instead, and momwire renamed
    # these `razor` (GL) and `razor2p` so the names describe the rule. Measured
    # on the ByDipole1 ladder, the GL rule's advantage over this one evaporates
    # by N~192 -- the two agree within 3% of each other's self-convergence at
    # N=384, having been 2x apart at N=12 -- while costing ~10x the wall time
    # (momwire#780). A knob that buys nothing on any mesh a person would sit
    # and wait for is not a knob; the GL lane is off the CLI roster too
    # (momwire#753, 2026-09-02) and reached only via the constructor, for
    # convergence work.
    #
    # `bound` rather than a served option for the same reason: `n_qp_path` is
    # IGNORED under this rule (momwire's own docstring says so), so exposing it
    # would render an inert control.
    #
    # Slower-converging than bs2, and honestly so: ~16x the mesh for the
    # same self-convergence on that ladder, which is why the default segment
    # count is higher than bs2's. Even, because a centre-fed deck wants a
    # knot at the feed for this basis.
    _BackendSpec(
        name="razor2p",
        model_kwargs=_RAZOR_KWARGS,
        label="Razor (2-point)",
        solver=_ROSTER["razor2p"].solver,
        dense_family=True,
        bound=dict(_ROSTER["razor2p"].bound),
    ),
    # Optional (needs pynec-accel): served only when HAVE_PYNEC, so the
    # frontend derives availability from roster membership instead of a
    # second flag (#429). `kind` — not the name — is what marks it as the
    # entry that rides `solver: "pynec"`.
    _BackendSpec(
        name="pynec",
        label="PyNEC",
        solver=None,
        kind="pynec",
        panel="pynec",
    ),
    # OpenNEC (a C rewrite of NEC-2 / nec2c) through pyopennec, optional the
    # same way: served only where pyopennec imports, never hosted. NEC-2's
    # cards through PyNEC's own API, so it shares PyNEC's panel.
    _BackendSpec(
        name="opennec",
        label="OpenNEC",
        solver=None,
        kind="opennec",
        panel="pynec",
    ),
    # Licensed, user-supplied binary (issue #825): served only when the
    # machine running the server resolves $NEC5_EXE. The hosted simulator
    # never defines it, so this entry cannot appear hosted (the #824 EULA's
    # no-SaaS term); on a personal machine it is the operator's own
    # licensed use. Same roster-membership availability contract as pynec.
    _BackendSpec(
        name="nec5",
        label="NEC-5",
        solver=None,
        kind="nec5",
        panel="nec5",
    ),
    # A NEC-2 console binary the user supplies (issue #1354), served only when
    # the machine running the server resolves $NEC2_EXE and the binary RUNS.
    # Not licensed like NEC-5 — freely available, and GPL, which is the whole
    # reason it is reached over a subprocess instead of linked: a distributed
    # bundle can offer this and cannot offer pynec. Same physics as the pynec
    # entry, so it shares that panel rather than growing one of its own.
    _BackendSpec(
        name="nec2",
        label="NEC-2",
        solver=None,
        kind="nec2",
        panel="pynec",
    ),
    # A licensed NEC-4.2 binary the user supplies (AK#1603), served only when
    # the machine running the server resolves $NEC42_EXE and the binary RUNS —
    # NEC-5's contract, for NEC-5's reason: the licence is the operator's own
    # use, so the hosted simulator never defines it. NEC-2's cards and NEC-2's
    # panel, plus buried wires.
    _BackendSpec(
        name="nec42",
        label="NEC-4.2",
        solver=None,
        kind="nec42",
        panel="pynec",
        model_kwargs=_NEC42_KWARGS,
    ),
)

_MOMWIRE_MODELS = {b.name: b.solver for b in _BACKENDS if b.kind == "momwire"}
_MOMWIRE_BOUND = {
    b.name: dict(b.bound) for b in _BACKENDS if b.kind == "momwire" and b.bound
}
# Name -> spec, for the one place (`_make_momwire_engine`) that needs to look
# a resolved request's `momwire_model` back up against the roster rather than
# walking `_BACKENDS` linearly.
_BACKENDS_BY_NAME = {b.name: b for b in _BACKENDS}


def design_backend_coverage(design: str) -> dict:
    """Which backends refuse `design`, and each refusal's own sentence (#1286).

    Shape: `{"needs": [...], "refusals": {backend: {capability, reason}}}`.
    A backend absent from `refusals` has no KNOWN capability refusal — which
    is not a promise that it solves. See `_design_capability_needs` for the
    two kinds of refusal and why only one of them is answerable here.

    Computed live, never baked: the 2026-09-08 ladder's own nec5 row moved
    between the run and its write-up (#1280 lifted 21 refusals), so a stored
    table is stale the moment a wrapper grows a route.

    Every backend in `_BACKENDS` is answered, including ones this server does
    not offer — availability (`$NEC5_EXE`, the pynec package) is the roster's
    question, and mixing the two here would make coverage depend on the box,
    which is exactly what this is supposed not to do.

    Resolved through the REGISTRY, not by package path (#1309). The path form
    (`importlib.import_module(f"{DESIGNS_PKG}.{design}")`) can only ever name a
    design shipped inside the package, so every `user.*` design raised
    ModuleNotFoundError into the broad except and got `{"needs": [],
    "refusals": {}}` — no tab greyed, and the user met momwire's refusal at
    solve time instead. That is the experience #1286 exists to remove, on the
    designs a user is most likely to bring. The registry holds the class that
    actually registered, whatever loaded it, so both kinds take ONE derivation.

    A name the registry does not hold is answered empty. That is the whole
    contract now: coverage is a question about a design that has LOADED. A user
    design that is untrusted or broken is absent here for the same reason it is
    absent from the picker, and the trust gate stays the only thing that
    decides whether their file runs — this function never loads anything.
    """
    ex = REGISTRY.get(design)
    cls = getattr(ex, "builder_cls", None) if ex is not None else None
    if cls is None:
        return {"needs": [], "refusals": {}}
    needs = _design_capability_needs(cls)
    refusals = {}
    for spec in _BACKENDS:
        found = _backend_capability_refusal(spec, needs)
        if found is not None:
            refusals[spec.name] = found
    return {"needs": sorted(needs), "refusals": refusals}


def backend_roster(
    *,
    have_pynec: bool,
    have_nec5: bool = False,
    have_nec2: bool = False,
    have_nec42: bool = False,
    have_opennec: bool = False,
) -> list[dict]:
    """The self-describing solver catalog served on GET /capabilities.

    Order is list order; the frontend renders its tabs, generic numeric knobs
    and ground gating straight from this, and selects its bespoke panels
    by the `panel` hint rather than by backend name. Computed per request so
    the PyNEC entry follows pynec_backend.HAVE_PYNEC and the NEC-5 entry
    follows the $NEC5_EXE binary probe.
    """
    availability = {
        "pynec": have_pynec,
        "opennec": have_opennec,
        "nec5": have_nec5,
        "nec2": have_nec2,
        "nec42": have_nec42,
    }
    return [
        {
            "name": b.name,
            "label": b.label,
            "kind": b.kind,
            "supports_ground": b.supports_ground,
            # What this backend's impedance solve RUNS for each finite method
            # the ground panel offers (AK#1854), so a ground tab can say
            # "refl-coef -> PEC image" under a momwire solver without the
            # model before anything solves; and the sentence it REFUSES each
            # other method with (AK#1856: NEC-5 on refl-coef), so the page
            # marks the pair and offers the way out without a round trip.
            # One derivation for both (`_ground_answers`).
            "ground_applied": _ground_answers(b)[0],
            "ground_refusals": _ground_answers(b)[1],
            # Which knobs this backend's constructor takes (#1006 G2-6),
            # measured by construction. The SPECS for them are served once on
            # the capabilities payload rather than repeated per row — thirteen
            # descriptions copied across eight rows is the duplication this
            # unit exists to remove, not a new one to add.
            #
            # `rotational_symmetry` (momwire#1029) is appended HERE rather
            # than living in `b.model_kwargs` itself, because it is the one
            # kwarg whose exposure is a live momwire-capability probe rather
            # than a fact fixed at roster-definition time — the same tuple
            # object must keep meaning "what bs2/hmatrix/arrayblock
            # share" (test_the_families_share_a_list_exactly_where_they_share
            # _a_surface, #1006) even though only bs2's own
            # `solve_strategy` axis ever contains "sector".
            "model_kwargs": list(b.model_kwargs)
            + (["rotational_symmetry"] if _offers_rotational_symmetry(b) else [])
            # momwire#1408: the same live-probe exposure, for the same reason.
            + (["exact_kernel"] if _offers_exact_kernel(b) else [])
            # momwire#1809 / AK#2165: and again, for the fill reuse switch.
            + (["pair_reuse"] if _offers_pair_reuse(b) else [])
            # pynec-accel 1.7.7: PyNEC's own fill reuse, the same live probe.
            + (["fill_reuse"] if _offers_fill_reuse(b) else [])
            # momwire's pass-through features: the same probe, plus their reach.
            + [n for n in FEATURE_SWITCHES if _offers_feature(b, n)],
            # Axis -> the value this preset pins it to (#1006 G2-7).
            "bound_axes": _bound_axes(b),
            "options_schema": [
                {
                    "key": o.key,
                    "label": o.label,
                    "min": o.min,
                    "max": o.max,
                    "step": o.step,
                    "default": o.default,
                }
                for o in b.options
            ],
            "panel": b.panel,
            "default_n_per_wire": b.default_n_per_wire,
            # Degree -> density for a backend whose degree IS its basis; null
            # otherwise (#1543). The client adopts this on a degree-tab change
            # the same way it adopts `default_n_per_wire` on an engine swap.
            "default_n_per_wire_by_degree": b.default_n_per_wire_by_degree,
            "accelerator": b.accelerator,
            "dense_family": b.dense_family,
            "buried": _backend_serves_buried(b),
            # momwire's sentence for a backend that cannot (#1006 review);
            # AK's own measured sentence for AK's own wrappers (#1167).
            "buried_refusal": _backend_buried_refusal(b),
            # Which issue that sentence should cite (#1167). Served rather
            # than hardcoded in the frontend, where it named momwire#553 for
            # every backend including the ones momwire#553 says nothing about.
            "buried_issue": _backend_buried_issue(b),
            "axes": _backend_axes(b),
            # Whether this backend can draw its own exact far-field pattern
            # (an RP-card run) as the pattern charts' dashed overlay, and the
            # grounds it refuses it on. Served so the client gates the overlay
            # on this field, never on a list of backend names: that list was
            # pynec + nec5 and missed NEC-2 and NEC-4.2 when they arrived.
            "exact_pattern": _backend_exact_pattern(b),
            "constraints": _backend_constraints(b),
            # The roster entry's bound kwargs, verbatim (antennaknobs#1006
            # G2-5). `axes` says what the CLASS can be configured to; `bound`
            # says what this PRESET pins, and the two must stay separable or
            # the class/preset distinction the unit exists to make is lost.
            #
            # The rule the panel derives from them: an axis is a CONTROL iff
            # it is multi-valued in `axes` AND not pinned by `bound` AND (on
            # the hosted instance) its kwarg is on the model-options
            # allowlist. `razor2p` binds `nec5_quadrature`, so its quadrature
            # axis is fixed on a LOCAL install too — the preset is the reason,
            # not host policy.
            "bound": dict(b.bound),
        }
        for b in _BACKENDS
        if availability.get(b.kind, True)
    ]


def _backend_constraints(spec):
    """Which axis values this backend cannot combine, with momwire's reason —
    or None when that cannot be asked (antennaknobs#1006 G2-4b).

    The axes are NOT freely combinable, so a panel rendering them as
    independent controls would offer a user a combination momwire refuses.
    momwire#885 measured five such couplings and holds them as data, each
    carrying the prose its own refusal raises.

    FILTERED ON `applies_to`, NEVER ON VALUE REACHABILITY. A coupling belongs
    to the class that raises it. Filtering by "can this backend be configured
    to `value_a`" mis-attributes three of the six rows — it would tell a
    `bs2` user that the extended kernel forbids `near_correction=False`,
    a keyword `BSplineSolver` does not have (measured: TypeError, not a
    refusal). That mis-attribution is exactly why `applies_to` exists.

    Matched EXACTLY, not by subclass. `ArrayBlockSolver` inherits
    `HMatrixSolver`'s buried refusal but carries its own row, because the two
    rows exist precisely to say their solve strategies differ; an
    `issubclass` match would hand it both and undo that.

    Probed as a feature on `_backend_axes`' precedent: the pointer runs ahead
    of the PyPI pin, so momwire reports the same version with and without this
    table — it reported 0.47.0 both before and after the pointer move that
    brought it. None means "cannot be asked" and renders as *not described*,
    the same unknown state an undeclared row already gets.

    The two rows whose `forbids_axis` is a constructor keyword rather than an
    axis are served WITH their marker rather than dropped, so the frontend
    decides what to do about a constraint it cannot draw as a cell — that is a
    presentation choice and it does not belong in this seam.
    """
    if spec.kind != "momwire" or spec.solver is None:
        return None
    from ..mw import couplings

    COUPLINGS = couplings()
    if COUPLINGS is None:  # a momwire predating momwire#885
        return None
    name = spec.solver.__name__
    return [
        {
            "axis": c.axis_a,
            "value": c.value_a,
            "forbids_axis": c.axis_b,
            "forbids_value": c.value_b,
            "forbids_is_axis": c.b_is_axis,
            # Verbatim, and None for a flat refusal: "refused" and "refused
            # when X" are different sentences and collapsing them overstates
            # the first.
            "condition": c.condition,
            "reason": c.reason,
            "issue": c.issue,
        }
        for c in COUPLINGS
        if name in c.applies_to
    ]


def _backend_axes(spec):
    """What this backend is MADE OF — axis -> sorted values — or None when
    that cannot be asked (antennaknobs#1006 G2-3).

    momwire's rows say what a solver SERVES; `axes_for` adds what it IS, which
    is what lets a panel show that `bs2` and `hmatrix` differ in assembly
    alone and `sg` differs from `sinusoidal` in the testing.
    Read THROUGH `axes_for` and never re-derived here: `ground_model` and
    `wire_position` are computed from `grounds` / `buried` / `contact` inside
    momwire, and a second implementation on this side is exactly the drift
    that module refuses to allow.

    PROBED AS A FEATURE, NEVER AS A VERSION, on `_backend_serves_buried`'s
    precedent and for a sharper reason than convention. The submodule pointer
    runs AHEAD of the PyPI pin by design — the pointer is what the tests run
    against, the pin is what users get — so momwire reports 0.47.0 both with
    and without `axes_for`, and a version check reads the same number in the
    two cases it has to tell apart. The hosted app pins 0.47.0 and has no
    `axes_for`; this box's pointer has it at the same version number.

    None means "this momwire cannot describe itself compositionally", which
    the frontend renders as *not described* — the same rendering an undeclared
    row already gets in momwire's generated matrix, so there is one unknown
    state to design for rather than two. Non-momwire backends answer None for
    the honest reason: PyNEC and NEC-5 have no momwire capability row at all,
    and their composition is their own wrapper's business.
    """
    if spec.kind != "momwire" or spec.solver is None:
        return None
    caps = getattr(spec.solver, "capabilities", None)
    if caps is None or "axes" not in getattr(caps, "_fields", ()):
        return None
    # Public since momwire#884, and still a FEATURE probe rather than a version
    # compare: the pointer runs ahead of the release, so a build with
    # `axes_for` and one without declare the same version.
    #
    # `axes_for` is momwire's SINGLE derivation point for the derived axes
    # (`ground_model` from `grounds`, `wire_position` from `buried`/`contact`).
    # Deriving them here instead would be the second source of truth
    # `_capabilities` exists to refuse.
    axes_for = getattr(momwire, "axes_for", None)
    if axes_for is None:  # a momwire predating antennaknobs#1006 G2-1
        return None
    # frozenset is not JSON; sorted lists keep the payload stable so a
    # response fixture does not churn on set iteration order.
    return {axis: sorted(values) for axis, values in axes_for(caps).items()}


def _offers_rotational_symmetry(spec) -> bool:
    """Whether `spec`'s momwire class exposes the sector (block-circulant)
    route (momwire#1029) — the checkbox on the bs2, Sinusoidal and razor2p
    panels.

    Probed exactly the way `_backend_axes` probes every other composition
    fact: through `axes_for`, never a hand-kept backend-name list. A momwire
    predating the route (the submodule pointer today) answers False for
    EVERY backend, with no version compare — `_backend_axes` already returns
    None for it and this follows straight through.

    A solver whose OWN `solve_strategy` axis excludes "sector" answers False
    too, exactly as its own capability row says it must:
    `HMatrixSolver.capabilities.axes["solve_strategy"] == ("aca",)` and
    `ArrayBlockSolver`'s is `("element-block",)`, both declared that way in
    momwire even though the two classes inherit `BSplineSolver.__init__`
    unchanged and would otherwise silently ACCEPT the constructor kwarg —
    `_make_momwire_engine` reads this same function to keep it off their
    wire for exactly that reason. `BSplineSolver` declares
    `("dense", "sector")`, and so does the point-matched `SinusoidalSolver`
    since momwire 0.91.0 (momwire#1912).
    """
    axes = _backend_axes(spec)
    if not axes:
        return False
    return "sector" in axes.get("solve_strategy", ())


def _offers_exact_kernel(spec) -> bool:
    """Whether `spec`'s momwire class serves the exact ring kernel
    (momwire#1408) — the choice on the bs2 tab, absent elsewhere.

    A live probe of the installed momwire (`exact_kernel_served`), on
    `_offers_rotational_symmetry`'s precedent: a momwire predating the
    option (the submodule pointer and the PyPI pin today) answers False for
    every backend, so nothing is offered and nothing is sent. The H-matrix
    and array tabs answer False on a momwire that has it, as their classes
    refuse the kernel."""
    return spec.kind == "momwire" and exact_kernel_served(spec.solver)


def _offers_pair_reuse(spec) -> bool:
    """Whether `spec`'s momwire class takes the fill reuse switch
    (momwire#1809, AK#2165): repeated edge-pair blocks copied, and on a
    momwire that has it each straight wire's own block filled by offset.

    A live probe of the installed momwire's constructor, on
    `_offers_exact_kernel`'s precedent: a momwire predating it (the
    submodule pointer and the PyPI pin until 0.87.0) answers False for
    every backend, so nothing is offered and nothing is sent. The B-spline
    class takes it at every degree, and the point-matched sinusoidal class
    since momwire 0.91.0 (momwire#1911, which finds its own classes, so the
    engine's hint only switches it on); the H-matrix and array subclasses
    do not.

    Since momwire 0.94.0 the switch is one umbrella whose parts each solver
    turns on as it supports them (momwire#1982), razor2p's
    ``razor_pair_reuse`` among them. It is offered only where momwire
    certifies every part the solver carries (`pair_reuse_certified`; Steve,
    11-17): razor2p wherever ``razor_pair_reuse`` reaches, bs2 wherever
    ``offset_reuse`` does, and the sinusoidal tab, which has no part, wherever
    ``pair_reuse`` itself does; the hosted app is all three, and below a
    reach the box is not offered."""
    return (
        spec.kind == "momwire"
        and _takes_pair_reuse(spec.solver)
        and pair_reuse_certified(spec.solver)
    )


def _offers_fill_reuse(spec) -> bool:
    """Whether `spec` is the PyNEC tab and the installed PyNEC's
    ``nec_context`` has ``set_fill_reuse`` (pynec-accel 1.7.7): the fill
    evaluated once per congruence class of segment pairs.

    `_offers_pair_reuse`'s live probe, of PyNEC rather than momwire: a PyNEC
    predating it (1.7.6, what CI installs today) answers False, so nothing
    is offered and nothing is sent. The NEC-2 tab shares PyNEC's panel but
    is a subprocess, so it never offers it. Nor does the OpenNEC tab: porty
    has no fill choice to make."""
    return spec.kind == "pynec" and takes_fill_reuse()


def _offers_feature(spec, name) -> bool:
    """Whether `spec`'s momwire class takes pass-through feature `name`
    (`FEATURE_SWITCHES`) and momwire certifies it on this platform.

    `_offers_pair_reuse`'s live probe plus the feature's reach
    (`feature_served`): the hosted app is level 1, so a reach-1 feature is
    offered there and on no install below it. A momwire predating the
    feature (the submodule pointer and the PyPI pin until the release that
    carries it) answers False for every backend."""
    return spec.kind == "momwire" and feature_served(spec.solver, name)


# Fallback only — see `reword_rotational_symmetry_refusal`, which prefers
# momwire's OWN constant and reaches this literal solely for a momwire whose
# `_rotational_symmetry` submodule has not (yet) been imported into the
# `momwire` namespace, which cannot happen on the path that actually raises
# this refusal (that path imports the module to raise it).
_ROTATIONAL_SYMMETRY_REFUSAL_TAIL = (
    "Drop rotational_symmetry=True to solve this deck densely."
)


class SweepChunk(tuple):  # noqa: SLOT001 — it carries an attribute, so it needs an instance dict
    """One chunk of `momwire_sweep`'s answer: the tuple it has always been,
    carrying that chunk's fill report beside it (AK#2327)."""

    fill_report: dict | None

    def __new__(cls, values, fill_report=None):
        self = super().__new__(cls, values)
        self.fill_report = fill_report
        return self


def fill_refusal_of(exc: BaseException) -> dict:
    """``{"fill_report": ...}`` for a deck `rotational_symmetry=True` refused
    at construction, in the workbench's wording; ``{}`` for any other error
    and on a momwire that cannot report one (AK#2327)."""
    refused = getattr(
        getattr(momwire, "_rotational_symmetry", None),
        "RotationalSymmetryRefused",
        None,
    )
    report = getattr(momwire, "refused_fill_report", None)
    if refused is None or report is None or not isinstance(exc, refused):
        return {}
    sentence = reword_rotational_symmetry_refusal(str(exc))
    return {"fill_report": refused_payload(report(exc), sentence)}


def reword_rotational_symmetry_refusal(message: str) -> str:
    """momwire's own `rotational_symmetry=True` refusal sentence, its TAIL
    swapped for the checkbox's own name — issue #1029's workbench checkbox.

    A tail rewrite BY EXACT MATCH and nothing else. momwire's sentence names
    its own constructor kwarg because that is what ITS caller sets
    (`_rotational_symmetry._WAY_OUT`, read live rather than duplicated here,
    so a reworded upstream sentence is caught by simply no longer matching
    rather than being mangled); the workbench's caller ticks a checkbox with
    its own label, and that label — never a kwarg name — is what a person
    should be told to untick. Every other word of momwire's sentence, which
    names the specific condition that failed, is momwire's own measurement
    and is untouched.
    """
    way_out = (
        getattr(getattr(momwire, "_rotational_symmetry", None), "_WAY_OUT", None)
        or _ROTATIONAL_SYMMETRY_REFUSAL_TAIL
    )
    return message.replace(
        way_out,
        "Untick 'rotational symmetry (radial screens)' to solve this design densely.",
    )


# The buried scope of AK's OWN wrappers — MEASURED, not asserted
# (antennaknobs#1167). One row per wrapper kind: (serves_buried, sentence,
# issue). A wrapper with no row answers None, which is still the honest
# "nobody has asked" — so absence is how "unmeasured" is spelled, and there
# is exactly one way to spell it.
#
# This table exists because the momwire path cannot serve these: `buried` is a
# momwire capability cell carrying momwire's own refusal prose, and AK's
# wrappers have no such cell. What replaces it is a measurement plus the test
# that pins it (tests/test_pynec_buried_scope_1167.py), which is what keeps
# the sentence below from being the docstring assertion it replaced.
_PYNEC_BURIED_REFUSAL = (
    "PyNEC cannot model a conductor below the ground plane. NEC-2's "
    "Sommerfeld-Norton ground is formulated for sources ABOVE the interface "
    "and has no below-interface case — and nec2++ does not refuse such a "
    "deck. It solves it, without warning, as though the wire were still in "
    "air, and returns a plausible-looking number. Measured "
    "(antennaknobs#1167) on this catalog's buried dipole: moving the wire "
    "from 5 cm above the interface to 5 cm below moves PyNEC's impedance by "
    "12%, where momwire's buried fill moves it by a factor of 10. Use a "
    "momwire backend for buried decks."
)

# OpenNEC is NEC-2 again and, measured the same way, behaves as nec2++ does:
# the buried dipole 5 cm above -> 5 cm below moves |Z| by 11 % (PyNEC 12 %),
# and nothing is refused (tests/test_opennec_engine.py pins it).
_OPENNEC_BURIED_REFUSAL = (
    "OpenNEC cannot model a conductor below the ground plane. NEC-2's "
    "Sommerfeld-Norton ground is formulated for sources ABOVE the interface "
    "and has no below-interface case, so antennaknobs refuses such a deck, as "
    "its NEC-2 lane does, rather than let OpenNEC solve it as though the wire "
    "were still in air. Measured on this catalog's buried dipole before the "
    "refusal: moving the wire from 5 cm above the interface to 5 cm below "
    "moved OpenNEC's impedance by 11%, where momwire's buried fill moves it by "
    "a factor of 10. Use a momwire backend for buried decks."
)

_NEC2_BURIED_REFUSAL = (
    "NEC-2 has no below-ground medium in its formulation: its ground is a "
    "boundary condition on the fields above the plane. A buried wire is not "
    "rejected by the binary — it is solved AS IF IN AIR and a number is "
    "printed with no warning — so antennaknobs refuses the deck instead. Use a "
    "momwire backend, whose buried serve is certified, or NEC-5."
)

# What each WRAPPER does with a network no single deck expresses (#1395).
#
# momwire needs no row: the reducer is momwire's own, and a TL network is what
# `build_network()` is for. The three wrappers differ, and the difference is not
# a detail a user can guess from the tab label:
#
#   pynec  SERVES it — PyNECEngine solves it by a multiport-Y reduction outside
#          the field solve, one deck per driven port.
#   nec5   SERVES it — the same route since #1280.
#   nec2   SERVES it — the same route since AK#1678, one structure deck per
#          real port. Only the Download NEC-2 button still refuses: there is no
#          faithful single-deck spelling of a reduction. Until #1678 the engine
#          built every run through that writer and refused with it (#1354).
#
# Before this the coverage grid asked the wrappers only about `buried`, so a TL
# design showed an OFFERED NEC-2 tab and met the refusal after a click — the
# experience #1286 exists to remove, surviving in the one corner it never
# reached.
_NETWORK_NEED = "network_reduction"

_WRAPPER_NETWORK_SCOPE = {
    "pynec": (True, None, None),
    # PyNECEngine's multiport-Y route verbatim: `OpenNECEngine` inherits it.
    "opennec": (True, None, None),
    "nec5": (True, None, None),
    "nec2": (True, None, None),
    # NEC-2's route verbatim (AK#1603): `NEC42Engine` inherits it.
    "nec42": (True, None, None),
}

# The two remaining wrapper rows (#1395), so the table is not half filled. Each
# cell is the engine's OWN refusal, quoted from the site that raises it, and each
# is `True` / `False` / `None` for the reason #1103 gives: None is "cannot be
# asked" and must never be read as "serves", because that is the one answer a
# missing measurement must not silently produce.
#
# `junction_ports` -- a `PortAtEnd`, the junction-node port:
#   pynec  REFUSES by name (engines/pynec.py, issue #579): NT/TL cards attach to
#          segment interiors, and synthesising a stub reintroduces the attachment
#          artefact PortAtEnd exists to remove.
#   nec2   REFUSES -- `export_nec` resolves through a PyNECEngine, so it raises
#          that same sentence. Measured: it is what `wire.sterba_bl` returns.
#   nec5   NOT MEASURED. `engines/nec5.py` never mentions `PortAtEnd`, so it does
#          not refuse one by name -- but nothing shows it SERVES one either, and
#          the catalog's only junction-port design (`wire.sterba_bl`) also carries
#          a distributed port, which NEC-5 refuses for that separate reason. So
#          the cell is None and the tab is not greyed on a guess.
#
# `node_gaps` -- a `PortAtVertex`, the series apex feed:
#   pynec  REFUSES by name (issue #898): NEC-2 has no segment-END source, so the
#          true series apex feed is inexpressible and the honest near-miss is a
#          DIFFERENT model the user must author.
#   nec2   REFUSES -- the same sentence through the writer.
#   nec5   SERVES it natively (#898: an EX at the shared knot).
_PYNEC_JUNCTION_REFUSAL = (
    "PyNEC cannot represent PortAtEnd, a junction-node port: NEC-2's NT and TL "
    "cards attach to segment interiors, and synthesising a stub would reintroduce "
    "the attachment artefact this port exists to remove. Run it on a momwire "
    "backend (antennaknobs#579)."
)
_NEC2_JUNCTION_REFUSAL = (
    "a NEC-2 deck cannot represent PortAtEnd, a junction-node port: NT and TL "
    "cards attach to segment interiors, so there is no card for a current "
    "injected at a shared node. Run it on a momwire backend (antennaknobs#579)."
)
_PYNEC_VERTEX_REFUSAL = (
    "PyNEC cannot represent PortAtVertex, a series apex feed at a junction knot: "
    "NEC-2 has no segment-END source. The honest near-miss -- a short bridge wire "
    "carrying a centre gap -- is a different model, never a silent substitution. "
    "Run it on momwire or NEC-5 (antennaknobs#898)."
)
_NEC2_VERTEX_REFUSAL = (
    "a NEC-2 deck cannot represent PortAtVertex, a series apex feed at a junction "
    "knot: NEC-2 has no segment-END source. Run it on momwire or NEC-5, or author "
    "the short-bridge idiom explicitly (antennaknobs#898)."
)

# OpenNECEngine raises PyNECEngine's refusals; the served sentence names it.
_OPENNEC_JUNCTION_REFUSAL = _PYNEC_JUNCTION_REFUSAL.replace("PyNEC", "OpenNEC", 1)
_OPENNEC_VERTEX_REFUSAL = _PYNEC_VERTEX_REFUSAL.replace("PyNEC", "OpenNEC", 1)

_WRAPPER_PORT_SCOPE = {
    "junction_ports": {
        "pynec": (False, _PYNEC_JUNCTION_REFUSAL, "antennaknobs#579"),
        "opennec": (False, _OPENNEC_JUNCTION_REFUSAL, "antennaknobs#579"),
        "nec2": (False, _NEC2_JUNCTION_REFUSAL, "antennaknobs#579"),
        # NEC-2's writer and NEC-2's sentence: NEC-4.2's deck is that writer's.
        "nec42": (False, _NEC2_JUNCTION_REFUSAL, "antennaknobs#579"),
        "nec5": (None, None, None),  # not measured — see the note above
    },
    "node_gaps": {
        "pynec": (False, _PYNEC_VERTEX_REFUSAL, "antennaknobs#898"),
        "opennec": (False, _OPENNEC_VERTEX_REFUSAL, "antennaknobs#898"),
        "nec2": (False, _NEC2_VERTEX_REFUSAL, "antennaknobs#898"),
        # The same writer again. NEC-4.2's own spelling of a vertex feed is
        # part of its writer, antennaknobs#1803.
        "nec42": (False, _NEC2_VERTEX_REFUSAL, "antennaknobs#1803"),
        "nec5": (True, None, None),
    },
    # `distributed_ports` -- a `PortOnWire(distributed=True)`, the finite-gap port
    # spanning its whole named wire (antennaknobs#1410):
    #   nec5   REFUSES by name, the engine's own sentence, measured on
    #          `wire.sterba_bl` with `require_exe=False`.
    #   razor2p  (momwire row, checked in `_backend_capability_refusal`, not
    #          here) REFUSES with the same sentence: it is NEC-5's twin in what
    #          it can do, and its feed expansion snaps each segment-centre
    #          sub-feed to a knot. Three catalog designs carry a distributed
    #          port: `wire.sterba_bl`, `wire.sterba_tl` and `wire.zepp`.
    #   pynec  NOT MEASURED. Its code reduces a distributed port (engines/pynec.py,
    #          issue #477); `wire.sterba_bl` refuses first on its junction port, and
    #          `wire.sterba_tl` and `wire.zepp` were not run through it for this grid.
    #   nec2   NOT MEASURED, and for PyNEC's reason. Since AK#1678 it reduces a
    #          distributed port with PyNEC's own drive points (every segment at its
    #          weight); the same three designs carry one and none was run here.
    "distributed_ports": {
        "pynec": (None, None, None),
        "opennec": (None, None, None),  # PyNEC's code, PyNEC's "not measured"
        "nec2": (None, None, None),
        "nec42": (None, None, None),
        "nec5": (False, "a port is " + DISTRIBUTED_PORT_REFUSAL, "antennaknobs#1410"),
    },
}

_WRAPPER_BURIED_SCOPE = {
    "pynec": (False, _PYNEC_BURIED_REFUSAL, "antennaknobs#1167"),
    "opennec": (False, _OPENNEC_BURIED_REFUSAL, "antennaknobs#1167"),
    # NEC-5 SERVES buried geometry, measured on the licensed binary
    # (antennaknobs#1025 / #1167), so its row carries no sentence and the
    # frontend renders nothing — the same shape as a momwire that serves.
    #
    # It earns the True by modelling the interface rather than by returning a
    # number: on `specialty.buried_dipole`, whose wire AND excitation are both
    # below the surface, it prints 146.39+44.38j / 138.32+53.89j /
    # 135.64+57.16j at 0.15 / 1 / 2 m down, tracking momwire to 0.15-0.27 % in
    # R. That depth dependence is the evidence — the same wrapper before #1025
    # printed 0.85j at ALL THREE depths, which is what an engine that is not
    # modelling the burial looks like, and is exactly the failure mode PyNEC
    # is marked False for.
    #
    # WHAT THE True DOES NOT SAY. There is no third state here, so read it as
    # "the wrapper models the buried medium", not as "every buried sub-class
    # is equally trustworthy". Measured scope, so nobody re-derives it:
    #
    #   wholly buried, fed below   validated to 0.15-0.27 % against momwire
    #   contact (conductor crosses
    #   the interface)             0.42 % in R on the four-radial screen
    #                              (0.26 % at 2x mesh), momwire v0.54.0;
    #                              the twelve-radial 3.85 % predates
    #                              momwire#956 and is not re-measured
    #   buried wires, fed above    <= 1.7 % across 92 case-study decks
    #                              (median 0.10 %)
    #   conductor TERMINATING on
    #   the plane over buried wires REFUSED by name — no defensible spelling
    #
    # An earlier version of this comment said the opposite about the contact
    # class: that it needed the bonding ground flag and sat ~35 % from
    # momwire, which was read as an interface-node convention difference.
    # That was measured wrong. The 35 % was the FLAG. Keyed on burial the same
    # deck reads 77.805+44.468j against momwire's 78.132+46.338j (v0.54.0).
    # The ~2+4j ohm left before momwire#956 was momwire's crossing kernel, not
    # a convention difference. See antennaknobs#1025 and
    # scratch/956-census/BURIED-CENSUS.md.
    #
    # The refused row is the honest edge: a conductor that stops on the
    # interface above buried wires has no basis function under the flag
    # burial requires (it reads as an open circuit, 598.320-54434.000j on the
    # catalog's detached variant) and the other flag is documented as
    # unusable with buried wires. Refusing beats answering wrong, and the
    # refusal names the way out — continue the conductor below the plane.
    "nec5": (True, None, None),
    # NEC-2 does not serve buried geometry and, unlike PyNEC, does not pretend
    # to: `NEC2Engine` refuses the deck by name. The formulation has no
    # below-ground medium at all, and nec2++ handed a buried wire solves it as
    # if it were in air without warning — so False with a sentence, and the
    # sentence names the engines that do serve it.
    "nec2": (False, _NEC2_BURIED_REFUSAL, "antennaknobs#1354"),
    # NEC-4.2 SERVES buried geometry (AK#1603): GE -1 over its Sommerfeld
    # ground, measured on the catalog's buried dipole with the licensed binary
    # (tests/test_nec42_engine_1603.py runs it where $NEC42_EXE is set). Like
    # NEC-5's True it means "the wrapper models the buried medium", not that
    # every buried sub-class is served: a mid-span crossing and a conductor
    # ending on the plane above buried wires are refused by name
    # (`refuse_nec42_geometry`).
    "nec42": (True, None, None),
}


def _wrapper_buried_row(spec):
    """The measured buried row for one of AK's own wrappers, or None."""
    if spec.kind == "momwire":
        return None
    return _WRAPPER_BURIED_SCOPE.get(spec.kind)


def _backend_serves_buried(spec):
    """Whether this backend serves BURIED geometry: True, False, or None when
    the question cannot be asked (issue #1108, momwire#814).

    Three states and not two, on purpose. The buried designs are the one place
    in the catalog where a backend the roster offers can be structurally unable
    to answer, and the frontend needs to tell "this one cannot" from "nobody
    here knows yet" — a momwire predating the `buried` capability cell answers
    `refusal("buried")` with None, which reads as SERVED and is the one answer
    that must never be inferred (issue #1103's rule, and issue #966's trap in
    the engine before it).

    momwire backends answer from momwire's own capability row. AK's wrappers
    answer from `_WRAPPER_BURIED_SCOPE`, which is a measurement.

    This docstring used to assert that "PyNEC refuses a wire below z = 0
    outright; NEC-5 serves buried decks natively since issue #825's stage".
    Both halves were prose, and measuring them (antennaknobs#1167, #1025) found
    both wrong.

    PyNEC does not refuse a buried wire, it solves it wrongly and silently. The
    one place that wrapper does raise on a buried catalog deck is
    `buried_radial_vertical`, and that refusal is about the graded-mesh
    spelling, not depth — it fires on graded decks above ground too.

    NEC-5 did serve buried GEOMETRY, but not the class whose EXCITATION is also
    below the surface: it printed milliohms there, and printed the same
    milliohms at every depth. The cause was ours — the wrapper had the two
    fields of the GE card transposed — and it is fixed in #1025, which is what
    makes the True above a measurement rather than the same prose restated.

    An unmeasured docstring is exactly how a guess becomes a gate, and this one
    managed it twice in a single sentence.
    """
    if spec.kind != "momwire":
        row = _wrapper_buried_row(spec)
        return None if row is None else row[0]
    if spec.solver is None:
        return None
    caps = getattr(spec.solver, "capabilities", None)
    if caps is None or "buried" not in getattr(caps, "_fields", ()):
        return None
    return bool(caps.buried)


def _backend_buried_refusal(spec):
    """momwire's own sentence for why this backend cannot solve a buried deck.

    The BOOLEAN alone was not enough, which a review found the hard way: with
    the buried capability served but no prose, nothing downstream could gate
    on it without inventing a reason — so nothing gated on it at all, and
    `razor2p` on a buried design solved, raised, and showed the user a
    traceback banner instead of a refusal.

    This is a SINGLE-CELL refusal, not a pairwise coupling: the solver has no
    buried fill at all, whatever else is set. `COUPLINGS` therefore does not
    and should not name it — the couplings answer "which combinations are
    refused", and this is "which decks this solver cannot take". Two different
    questions, and the gate needs both.

    For AK's own wrappers the sentence is AK's, not the engine's, because the
    engine has none to carry — PyNEC does not refuse a buried deck, it answers
    one wrongly. That makes the pinning test the sentence's warrant, which is
    a weaker provenance than momwire's carried prose and is worth knowing when
    reading it.
    """
    if spec.kind != "momwire":
        row = _wrapper_buried_row(spec)
        return None if row is None else row[1]
    if spec.solver is None:
        return None
    caps = getattr(spec.solver, "capabilities", None)
    if caps is None or "buried" not in getattr(caps, "_fields", ()):
        return None
    if caps.buried:
        return None
    refusal = caps.refusal("buried")
    return refusal if isinstance(refusal, str) else None


# The backends whose wrapper serves POST /pattern: an RP-card run of the
# engine's own, the same 46 x 73 (theta 0..90, phi 0..360) dBi-per-source-watt
# grid on all four (pynec_backend.pattern, and _nec2_family_pattern for NEC-2
# and NEC-4.2). `test_exact_pattern_capability.py` holds this set equal to the
# server's external backends, so a new engine cannot serve /pattern without
# the overlay knowing, or the other way round.
_EXACT_PATTERN_KINDS = ("pynec", "opennec", "nec5", "nec2", "nec42")

_EXACT_PATTERN_TERRAIN_REFUSAL = (
    "NEC's RP-card pattern is flat-ground only (no facet model), so the "
    "exact-pattern overlay is unavailable over terrain: the terrain traces come "
    "from the server's facet physics instead."
)


def _backend_exact_pattern(spec) -> dict | None:
    """The `exact_pattern` capability: None for a backend with no exact
    pattern of its own (every momwire basis), else what the overlay needs:
    the engine's label, and the grounds it refuses the overlay on with the
    sentence to show."""
    if spec.kind not in _EXACT_PATTERN_KINDS:
        return None
    return {
        "label": spec.label,
        "ground_refusals": {"terrain": _EXACT_PATTERN_TERRAIN_REFUSAL},
    }


def _backend_buried_issue(spec):
    """Which issue a buried refusal should cite.

    The frontend renders this to the user beside the sentence. It used to be
    a literal `momwire#553` in `capabilityRefusal`, which was right while
    momwire was the only backend that could refuse a deck; pointing a PyNEC
    user at a momwire issue for a PyNEC limitation is the same class of error
    as inventing the reason itself, just quieter.
    """
    if spec.kind != "momwire":
        row = _wrapper_buried_row(spec)
        return None if row is None else row[2]
    return "momwire#553" if _backend_serves_buried(spec) is False else None


# ---------------------------------------------------------------------------
# model_options sanitisation (issue #346)
# ---------------------------------------------------------------------------

# Mirrors server.py's _HOSTED master switch: the whitelist below only applies
# on the shared instance; a local install forwards model_options verbatim.
_HOSTED = os.environ.get("ANTENNAKNOBS_HOSTED", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


def _int_in(lo: int, hi: int):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
            raise ValueError("must be an integer")
        n = int(v)
        if not lo <= n <= hi:
            raise ValueError(f"must be in [{lo}, {hi}]")
        return n

    return check


def _float_in(lo: float, hi: float, *, allow_none: bool = False):
    def check(v):
        if v is None and allow_none:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("must be a number")
        f = float(v)
        if not (math.isfinite(f) and lo <= f <= hi):
            raise ValueError(f"must be a finite number in [{lo}, {hi}]")
        return f

    return check


def _bool_opt(v):
    if not isinstance(v, bool):
        raise ValueError("must be a boolean")
    return v


def _enum_opt(*allowed: str):
    def check(v):
        if v not in allowed:
            raise ValueError(f"must be one of {sorted(allowed)}")
        return v

    return check


# The solver kwargs the frontend's gear menus actually send (App.tsx
# modelOptionsForRequest), each with a sane range. When hosted, model_options
# is filtered to THESE keys — anything else (ACA leaf sizes, GMRES/solve
# tolerances, the server-owned swept_mem_mb, arbitrary constructor kwargs) is
# dropped, so a hand-crafted request can't amplify per-solve CPU beyond what
# the segment-count cap models.
# Keys whose null means "let the solver decide" rather than "use null". Only
# n_qp_pair today: momwire#863 made its default depend on whether the deck has
# wire below the interface, which is a question this layer cannot answer and
# must not pretend to.
_AUTO_WHEN_NULL: frozenset[str]  # derived from _OPTION_SPECS below


class _OptionSpec(NamedTuple):
    """One solver knob, described once — for the sanitiser AND the schema.

    Before antennaknobs#1006 G2-6 this was a dict of opaque closures, and
    everything a UI needed to RENDER a knob (its type, its range, its enum
    values, whether null means auto) existed only as free variables captured
    inside them. The frontend therefore hand-wrote all of it a second time,
    which is why `BackendConfigModal` had a bespoke panel per engine at all.

    Reading the closures back with `__closure__` was the obvious shortcut and
    is deliberately NOT what happens: it is introspection archaeology that
    breaks silently the first time a sanitiser is rewritten. Instead the spec
    is the source and `_sanitiser_for` DERIVES the check, so the two cannot
    disagree — there is nothing to keep in sync.

    `label`/`step` are UI copy. They live here rather than in the frontend
    because a generic renderer cannot invent them, and a per-engine table of
    them in the client is exactly the thing G2-6 removes.
    """

    kind: str  # "int" | "float" | "bool" | "enum"
    lo: float | None = None
    hi: float | None = None
    values: tuple[str, ...] = ()
    allow_none: bool = False
    # Null means "let the solver decide", not "send null". Carried as DATA
    # because antennaknobs#1064 is what happens when a caller decides instead:
    # a literal here is sent unconditionally and silently overrides momwire's
    # own per-deck default for every hosted solve. momwire#863 made that
    # default depend on whether the deck has wire below the interface — a
    # question this layer cannot answer and must not pretend to.
    auto_when_null: bool = False
    label: str = ""
    step: float = 1
    default: object = None
    # RENDER bounds, which are NOT the sanitiser's. `lo`/`hi` are what the
    # hosted endpoint ACCEPTS and are deliberately loose; these are what the
    # control OFFERS. `feed_smoothing_factor` is the case that forced the
    # split — the panel has always offered 0.5..10 step 0.5 while the
    # sanitiser accepts 0..100, and a renderer fed the sanitiser bounds would
    # widen that knob tenfold and change its step.
    #
    # None means "same as the sanitiser bound". Gated as a SUBSET of it
    # (test_option_specs_1006), because the one shape that must be impossible
    # is a control offering a value the server will reject: the user would see
    # an available knob and a failed solve.
    render_lo: float | None = None
    render_hi: float | None = None
    render_step: float | None = None
    # Caption for the checkbox that turns a nullable knob on (or to auto),
    # when it has one. Not derivable from `label`: the gates read
    # "n_qp_pair: auto" and "feed source smoothing" against labels of
    # "n_qp_pair (GL pts/axis)" and "α (bump width / h_feed)".
    #
    # The POLARITY is not stored because it falls out: `auto_when_null` means
    # checked-when-null ("auto"), `allow_none` alone means checked-when-set.
    gate_label: str | None = None
    # The value a gate switches the knob ON to. Not derivable and not the
    # spec default: `n_qp_pair`'s default IS null (auto), and unticking auto
    # has always pinned 8; `feed_smoothing_factor` switches on to 3 against a
    # render range starting at 0.5. Both are the panel's long-standing
    # choices, so they are recorded rather than re-invented.
    gate_on_value: float | None = None
    # When set, `shown_when` is satisfied only if that option EQUALS this,
    # rather than merely being truthy. Two knobs need it: `tikhonov_lambda`
    # appears only for the tikhonov variant and `auto_tap_ratio_threshold`
    # only for the auto one — a truthiness gate would show both for every
    # variant, which is two extra controls on the commonest setting.
    #
    # Gates CHAIN: these name `enrichment_variant`, which is itself gated on
    # `use_singular_enrichment`, so a renderer that resolves the gate
    # transitively gets the old panel's nesting for free and neither this
    # table nor the client needs a chain syntax.
    shown_when_value: str | None = None
    # Rendered only while this other option is TRUTHY — pure UI gating, not a
    # refusal. Truthy, not "is True": `n_qp_source` is shown only while
    # `feed_smoothing_factor` is a non-null number, so a gate naming a
    # boolean is the common case and not the rule.
    #
    # A genuine cross-axis refusal (the extended kernel vs singular
    # enrichment) is momwire's to state and reaches the client through the
    # served `constraints`, never through a field here: a refusal invented in
    # this table would be the retyped-prose failure momwire#888 is about.
    shown_when: str | None = None
    # One sentence, rendered as the control's native `title` tooltip — the
    # only text a knob carries beyond its own `label`; the site documents
    # knobs separately. Optional and generic — most knobs carry none
    # — so adding it here never touches an existing spec.
    description: str | None = None


def _sanitiser_for(name: str, spec: _OptionSpec):
    """The hosted validator for one spec — the ONLY place a check is built.

    Messages are preserved verbatim from the closures this replaced, because
    they are asserted character for character by the baseline fixture
    (tests/data/hosted_option_sanitiser_baseline.json).
    """
    if spec.kind == "bool":
        return _bool_opt
    if spec.kind == "enum":
        return _enum_opt(*spec.values)
    if spec.kind == "int":
        return _int_in(int(spec.lo), int(spec.hi))
    if spec.kind == "float":
        return _float_in(spec.lo, spec.hi, allow_none=spec.allow_none)
    raise AssertionError(f"{name}: unknown option kind {spec.kind!r}")


# The Sommerfeld choices as the menu words them; index + 2 is the GN card type.
_SOMMERFELD_CHOICES = ("GN 2", "GN 3")

# The pass-through features' checkboxes for a momwire whose registry does
# not describe them (before momwire#1869), offered on a tab only where its
# solver takes one and momwire certifies it here (`_offers_feature`). Each
# only removes work, so each is on the hosted allowlist. Off by default: the
# server's ANTENNAKNOBS_<NAME> seeds an unset request in the engine, and an
# explicit off here wins over it.
_FALLBACK_FEATURE_SPECS: dict[str, _OptionSpec] = {
    "transmitted_anchors": _OptionSpec(
        "bool",
        label="share buried tables across a sweep (faster)",
        default=False,
        description=(
            "Over buried wires, build the table that carries fields up "
            "through the ground once for a band and blend it at each "
            "frequency, instead of rebuilding it at every point. Results "
            "change only in the last digits."
        ),
    ),
    # momwire#1849: the sinusoidal tab.
    "point_cplx_staged": _OptionSpec(
        "bool",
        label="vectorised buried fill (faster)",
        default=False,
        description=(
            "Fill the entries between buried wires with the vectorised "
            "kernel the Galerkin solver uses, several times faster on a "
            "large radial screen. Results change only in the last digits."
        ),
    ),
    # momwire#1860 L1: the B-spline and razor2p tabs.
    "factored_columns": _OptionSpec(
        "bool",
        label="factored rod columns (faster)",
        default=False,
        description=(
            "Where a buried rod crosses the ground under a vertical (an "
            "EFHW with a ground rod), fill the rod's column of entries by "
            "shared factors instead of one by one. Results change only in "
            "the last digits."
        ),
    ),
    # momwire#1860 L2: the B-spline and razor2p tabs.
    "height_sheet_recal": _OptionSpec(
        "bool",
        label="shared near-ground tables (faster)",
        default=False,
        description=(
            "Build one table for a wire just above the ground (a low "
            "counterpoise over a ground rod) and read it from both parts of "
            "the fill, instead of computing those entries twice. Results "
            "change only in the last digits."
        ),
    ),
}


def _last_digits(name: str) -> bool:
    """Whether registry-described feature ``name`` changes only the last
    digits (its declared drift at or under `LAST_DIGITS_DRIFT`)."""
    info = (FEATURE_INFO or {}).get(name)
    return info is not None and info.drift <= LAST_DIGITS_DRIFT


def _feature_specs() -> dict[str, _OptionSpec]:
    """The pass-through features' checkboxes, from momwire's registry
    (`FEATURE_INFO`) when it describes them, else the hand-kept specs. A
    feature that moves the answer says so in its label as well as its hover,
    with the bound its author measured. Each box's default is momwire's own
    (`FeatureInfo.default`, momwire#1951), so a feature momwire runs by default
    shows ticked and unticking it sends an explicit off (AK#2317). One that
    changes the answer on purpose (`CHANGES_ANSWER_DRIFT`) is not a speed
    option and says that instead."""
    if FEATURE_INFO is None:
        return dict(_FALLBACK_FEATURE_SPECS)
    out = {}
    for name, info in FEATURE_INFO.items():
        if _last_digits(name):
            tag, note = " (faster)", "Results change only in the last digits."
        elif info.corrects:
            # momwire measured the route it replaces as unconverged: off is
            # the less accurate answer, so the box must not read "approximate"
            tag = " (more accurate)"
            # The advice follows the box's served default: a promoted
            # correction is ticked already, an opt-in one is not.
            advice = (
                "leave it on unless you are comparing with that route."
                if info.default
                else "tick it for the more accurate answer, unless you are "
                "comparing with that route."
            )
            note = (
                f"The older route this replaces is off by up to {info.drift:.0e} "
                f"relative; {advice}"
            )
        elif info.drift >= CHANGES_ANSWER_DRIFT:
            marked = "changes the answer" in info.label.lower()
            tag = "" if marked else " (changes the answer)"
            note = (
                "This changes the answer on purpose and is not a speed "
                "option: leave it off for the solver's own answer."
            )
        else:
            tag = " (faster, approximate)"
            note = (
                f"Results move by up to {info.drift:.0e} relative: compare "
                "against a solve with this off before trusting them."
            )
        out[name] = _OptionSpec(
            "bool",
            label=info.label + tag,
            default=info.default,
            description=f"{info.summary} {note}",
        )
    return out


_OPTION_SPECS: dict[str, _OptionSpec] = {
    "degree": _OptionSpec("int", 1, 3, label="degree", default=2),
    "n_qp_const": _OptionSpec(
        "int",
        1,
        64,
        label="n_qp_const (GL pts)",
        default=8,
        render_lo=2,
        render_hi=32,
    ),
    # Capped at 32, and the bound is now a COST choice rather than a crash
    # guard. It used to be 8 because momwire's accelerated pair kernels carried
    # a fixed n_qp^2 <= 64 scratch buffer and raised RuntimeError above that
    # (_accel_bspline.cpp, six sites); momwire#769 routes past the ceiling to
    # numpy instead of raising and momwire#762 tiled the qr loop away entirely,
    # both released in momwire 0.46.0. Raising this ahead of that pin
    # re-introduces the crash of #1055 on the hosted deployment.
    #
    # Why 32 and not higher. The figures this comment used to carry (8 sitting
    # 3.12 ohm from converged, 32 closing it to 0.30) were measured on
    # `buried_radial_vertical`'s **bundle** variant, the coincident-rise
    # spelling antennaknobs#1108 retired; the shipped hub is 0.17 ohm at 8 and
    # 0.0047 at 32 — a factor of 18 apart, so the old text overstated the knob
    # by that much. It also called the class "C/q, first order", which
    # momwire#760 closed as wrong: the error is superalgebraic (hub q^-3.11,
    # bundle q^-1.78), a large constant rather than a lost rate. Raising the
    # order is cheap on these decks (momwire#778), 32 is on the plateau for
    # every spelling that ships, and 64 is what the retired bundle would want.
    # Hosted is a public endpoint, so SOME bound stays: this is a raise, not a
    # removal. Since momwire#863 the usual case is that this key is ABSENT.
    "n_qp_pair": _OptionSpec(
        "int",
        1,
        32,
        auto_when_null=True,
        label="n_qp_pair (GL pts/axis)",
        default=None,
        render_lo=2,
        gate_label="n_qp_pair: auto",
        gate_on_value=8,
    ),
    "n_qp_source": _OptionSpec(
        "int",
        1,
        64,
        label="n_qp_source",
        default=16,
        render_lo=4,
        # The gate that widened `shown_when` past booleans: this knob is only
        # meaningful while the smoothed source is on, and that switch is a
        # nullable float rather than a flag.
        shown_when="feed_smoothing_factor",
    ),
    "n_qp_sing": _OptionSpec(
        "int",
        1,
        128,
        label="n_qp_sing (GL pts/axis)",
        default=32,
        render_lo=8,
        render_hi=64,
        shown_when="use_singular_enrichment",
    ),
    "feed_smoothing_factor": _OptionSpec(
        "float",
        0.0,
        100.0,
        allow_none=True,
        label="\u03b1 (bump width / h_feed)",
        step=0.1,
        default=None,
        # The panel has always offered a far narrower range than the
        # sanitiser accepts; 3 is what the gate switches on to.
        render_lo=0.5,
        render_hi=10.0,
        render_step=0.5,
        gate_label="feed source smoothing",
        gate_on_value=3,
    ),
    # Gap-source model on the solvers that offer it (momwire#192/#216):
    # "segment" is NEC's segment-wide gap, "point" the zero-width (converged)
    # gap. The UI words this "NEC-compatible vs converged" (issue #640). The
    # point-matched SinusoidalSolver refuses "point" with its own instructive
    # error (momwire#212), so no per-solver filtering is needed here.
    "feed_model": _OptionSpec(
        "enum", values=("segment", "point"), label="feed model", default="point"
    ),
    "use_singular_enrichment": _OptionSpec(
        # The panel's own caption, character for character — the equivalence
        # fixture compares captions, and "singular enrichment" would be a
        # quietly renamed control rather than the same one.
        "bool",
        label="K\u22653 junction singular enrichment",
        default=False,
    ),
    "enrichment_variant": _OptionSpec(
        "enum",
        values=("raw", "stable", "tikhonov", "auto"),
        label="variant:",
        default="raw",
        shown_when="use_singular_enrichment",
    ),
    "tikhonov_lambda": _OptionSpec(
        "float",
        0.0,
        1e3,
        label="tikhonov_lambda (\u03bb)",
        step=0.01,
        default=0.1,
        render_hi=10.0,
        render_step=0.05,
        # Gated on the VARIANT, which is itself gated on the enrichment
        # flag — the chain resolves transitively in the renderer, so neither
        # this table nor the client needs a chain syntax.
        shown_when="enrichment_variant",
        shown_when_value="tikhonov",
    ),
    "auto_tap_ratio_threshold": _OptionSpec(
        "float",
        0.0,
        1.0,
        label="auto_tap_ratio_threshold",
        step=0.05,
        default=0.3,
        shown_when="enrichment_variant",
        shown_when_value="auto",
    ),
    "enrichment_min_k": _OptionSpec(
        "int",
        2,
        64,
        label="enrichment_min_k",
        default=3,
        render_hi=6,
        shown_when="use_singular_enrichment",
    ),
    # NEC's extended thin-wire kernel (the EK card, issue #849, momwire >=
    # 0.26.0). A physics selection like feed_model, not a compute-
    # amplification lever, so it belongs on the hosted allowlist.
    # `_make_momwire_engine` pulls it back out and passes it as the named
    # `extended_kernel=` constructor kwarg rather than leaving it here —
    # MomwireEngine folds either spelling the same way (issue #849's
    # engine-side note), but the named kwarg keeps the adapter's intent
    # explicit and is what unit 1 documented at this call site.
    "extended_kernel": _OptionSpec("bool", label="extended kernel (EK)", default=False),
    # The exact ring kernel on coaxial pairs (momwire#1408), offered on the
    # bs2 tab only and only where the installed momwire serves it
    # (`_offers_exact_kernel`). "auto" is the server's default: on where some
    # segment is shorter than 3 radii. A physics selection like the EK card,
    # so it is on the hosted allowlist.
    "exact_kernel": _OptionSpec(
        "enum",
        values=EXACT_KERNEL_CHOICES,
        label="exact ring kernel",
        default="auto",
        description=(
            "The exact tube kernel on wires that share a line and a radius, "
            "at every separation; bends and other wires keep the kernel "
            "above (a step of ~1e-4 relative across a bend at 50 mm radius, "
            "momwire#1413). auto turns it on where some segment is shorter "
            "than 3 radii, where the thin-wire kernels stop converging."
        ),
    ),
    # Fill reuse (momwire#1809, AK#2165): offered on the bs2, sinusoidal
    # and (momwire 0.94.0, momwire#1982) razor2p tabs only where the
    # installed momwire takes it and certifies the part it turns on there
    # (`_offers_pair_reuse`). It only
    # ever removes work, never adds any, so it is on the hosted allowlist.
    # Off by default: the server's ANTENNAKNOBS_PAIR_REUSE seeds an unset
    # request in the engine, and an explicit off here wins over it.
    "pair_reuse": _OptionSpec(
        "bool",
        label="reuse repeated geometry (faster fill)",
        default=False,
        description=(
            "Fill each repeated pair of straight wires once and copy it (a "
            "Yagi's directors, mirrored halves), and fill an evenly meshed "
            "straight wire's own entries once per segment spacing. The "
            "solver checks every repeat against its own geometry first. "
            "Results change only in the last digits."
        ),
    ),
    # PyNEC's fill reuse (pynec-accel 1.7.7, `set_fill_reuse`): offered on
    # the PyNEC tab only where the installed PyNEC has the method
    # (`_offers_fill_reuse`). Like `pair_reuse` it only ever removes fill
    # evaluations, so it is on the hosted allowlist. Off by default: the
    # server's ANTENNAKNOBS_PYNEC_FILL_REUSE seeds an unset request in the
    # engine, and an explicit off here wins over it.
    "fill_reuse": _OptionSpec(
        "bool",
        label="reuse repeated geometry (faster fill)",
        default=False,
        description=(
            "Evaluate each class of congruent segment pairs once (a Yagi's "
            "directors, a mirrored half) instead of every pair. Faster on "
            "designs with repeated geometry, slightly slower on small ones "
            "without. Results change only in the last digits."
        ),
    ),
    # momwire's pass-through features (`FEATURE_SWITCHES`): described by
    # momwire's registry where it can (`_feature_specs`), else the hand-kept
    # `_FALLBACK_FEATURE_SPECS` below. Kept at this place in the order so the
    # served list reads as it always did.
    **_feature_specs(),
    # The sector (block-circulant) solve route for a rotationally symmetric
    # radial screen (momwire#1029): a checkbox offered only where momwire's
    # roster declares the route (`_offers_rotational_symmetry`, never a
    # hand-kept backend list) and silently absent otherwise. Advertised since
    # Steve lifted the #1567 hold (2026-11-23): advanced/faster-solves.md.
    "rotational_symmetry": _OptionSpec(
        "bool",
        label="rotational symmetry (radial screens)",
        default=False,
        description=(
            "Solve a rotationally symmetric radial screen as one repeated "
            "sector instead of the whole structure. Refused, with a "
            "reason, on a design that is not built that way."
        ),
    ),
    # NEC-4.2's Sommerfeld ground card (`NEC42Engine(sommerfeld=)`): the values
    # are the card names because the generic enum renderer prints them as the
    # menu's own words, and `_nec42_sommerfeld` reads them back to the engine's
    # 2 / 3. The default here is the SEED, not a constant: `[engines]
    # nec42_sommerfeld` moves it (`model_option_specs`), which is how the
    # settings file reaches the slot's menu, its chip and its request at once.
    "sommerfeld": _OptionSpec(
        "enum",
        values=_SOMMERFELD_CHOICES,
        label="Sommerfeld ground",
        default=_SOMMERFELD_CHOICES[0],
        description=(
            "GN 3 is NEC-4.2's newer Sommerfeld evaluation; it can differ "
            "from GN 2 by around an ohm on buried designs."
        ),
    ),
}


# Derived, never written twice. Same name and same shape as the dict of
# closures this replaced, so every existing call site is untouched.
def _hosted_options(specs: dict[str, _OptionSpec]) -> dict:
    """The hosted allowlist: every spec's sanitiser. An approximate feature
    is on it too (Steve, 11-09: testable on the hosted app); what keeps it
    from changing an answer nobody asked to change is that it is never on by
    default (`feature_seedable`)."""
    return {k: _sanitiser_for(k, spec) for k, spec in specs.items()}


_HOSTED_MODEL_OPTIONS = _hosted_options(_OPTION_SPECS)


def sanitize_model_options(req: dict) -> dict | None:
    """Validated solver kwargs from the request's ``model_options``.

    Everywhere: a non-dict value raises a clean ValueError instead of a
    TypeError deep inside a solver constructor. When hosted, additionally
    filters to the whitelisted keys above (unknown keys are dropped, not
    forwarded) and validates each value's type/range. Local instances keep
    verbatim forwarding — solver experiments stay unlocked.
    """
    raw = req.get("model_options")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("model_options must be an object of solver keyword arguments")
    # "auto": drop the key entirely rather than forwarding a null or
    # substituting a number. Dropped on BOTH paths, including the verbatim
    # local one, because a literal `None` reaching a momwire older than #863
    # is a TypeError in the constructor, and because choosing a value here is
    # exactly the override antennaknobs#1064 is about — the rule is geometric
    # and it is momwire's to apply, not ours.
    raw = {k: v for k, v in raw.items() if not (v is None and k in _AUTO_WHEN_NULL)}
    if not _HOSTED:
        return dict(raw) or None
    out = {}
    for k, v in raw.items():
        check = _HOSTED_MODEL_OPTIONS.get(k)
        if check is None:
            continue
        try:
            out[k] = check(v)
        except ValueError as e:
            raise ValueError(f"model_options.{k} {e}") from None
    return out or None


def _positive_finite(name: str, value) -> float:
    """Validate a client-supplied physics scalar: a number, finite, > 0.

    Client JSON reaches the solvers unvalidated and stdlib json.loads accepts
    NaN/Infinity literals, so this is the physics boundary's input check
    (issue #347): a zero frequency divides C_LIGHT by zero, a zero wire
    radius makes the MoM log-kernel singular, and non-finite values poison
    the matrices with an opaque solver error.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number (got {value!r})") from None
    if not math.isfinite(v) or v <= 0.0:
        raise ValueError(f"{name} must be a positive, finite number (got {value!r})")
    return v


# ---------------------------------------------------------------------------
# Schema derivation
# ---------------------------------------------------------------------------


def _strip_ui(params: dict) -> dict:
    """Return a copy of the params dict with the reserved `ui_params` key
    removed — what gets passed into Builder construction."""
    return {k: v for k, v in params.items() if k != "ui_params"}


def _nice_step(raw: float) -> float:
    """Snap a raw step to the 1-2-5 series (… 0.001, 0.002, 0.005, 0.01 …)
    so auto-derived sliders advance in familiar increments instead of odd
    grids like 0.003 or 0.0007. Picks the nearest 1/2/5·10ⁿ using the
    conventional log-spaced thresholds (1.5, 3, 7)."""
    if raw <= 0.0:
        return raw
    exp = math.floor(math.log10(raw))
    mant = raw / 10.0**exp  # in [1, 10)
    nice = 1.0 if mant < 1.5 else 2.0 if mant < 3.0 else 5.0 if mant < 7.0 else 10.0
    return nice * 10.0**exp


def _precision_for_step(step: float) -> int:
    """Decimal places to display a value stepped by `step`, with one digit
    of headroom so an off-grid default still reads meaningfully. Capped at
    6 to keep labels sane for very small factors."""
    if step <= 0.0:
        return 3
    return min(6, max(0, -math.floor(math.log10(step))) + 1)


def _is_degree_param(name: str) -> bool:
    """True for the standardized angle params (keys carry a `_deg` token,
    e.g. `angle_deg`, `slant_deg`, `angle_deg_itop`, `gap_angle_deg`)."""
    return name.endswith("_deg") or "_deg_" in name


def _display_label(name: str) -> str:
    """Default knob label for a param key. Angle params drop the redundant
    `_deg` token (the degree unit is shown on the slider instead), so
    `angle_deg_itop` reads as `angle_itop` and the panel stays compact. The
    underlying param *name* is unchanged — the frontend surfaces it via the
    knob tooltip so the displayed and program names never silently diverge."""
    if _is_degree_param(name):
        return name.replace("_deg_", "_").removesuffix("_deg")
    return name


def _auto_paramspec(name: str, default: Any, override: dict | None) -> ParamSpec | None:
    """Build a ParamSpec from a default value plus optional UI overrides.

    Returns None when the value type has no UI representation (complex,
    string-non-enum, etc.) and no override was supplied — the param is
    still settable via the API, it just doesn't appear in the UI.
    """
    override = dict(override or {})
    label = override.pop("label", _display_label(name))
    unit = override.pop("unit", None)
    description = override.pop("description", None)
    # Optional explicit grid placement for this knob (row/col/spans). Only a
    # dict is meaningful; anything else is ignored so a typo can't crash the
    # registry. Passed verbatim to ParamSpec.layout for every kind.
    layout_raw = override.pop("layout", None)
    layout = dict(layout_raw) if isinstance(layout_raw, dict) else None
    # Precision (decimal places shown on the slider label) defaults to None
    # here so the numeric branch can derive it from the resolved step. Any
    # non-numeric path falls back to 3, matching the historical default.
    explicit_precision = override.pop("precision", None)
    precision = 3 if explicit_precision is None else int(explicit_precision)
    sweepable = bool(override.pop("sweepable", name == "freq"))
    role_raw = override.pop("role", None)
    role = role_raw if isinstance(role_raw, str) else None
    # A knob's sweep hint (AK#1975), checked against its range below.
    sweep_raw = override.pop("sweep", None)
    whole_raw = override.pop("whole_numbers", None)
    whole_numbers = whole_raw if isinstance(whole_raw, bool) else None

    if isinstance(default, bool):
        kind = override.pop("kind", "bool")
        return ParamSpec(
            name=name,
            label=label,
            default=default,
            kind=kind,
            unit=unit,
            precision=precision,
            layout=layout,
            description=description,
        )

    if isinstance(default, (int, float)) and not isinstance(default, bool):
        is_int = isinstance(default, int) and override.get("kind") != "float"
        kind = override.pop("kind", "int" if is_int else "float")
        d = float(default)
        # A range the design chose is both ends; anything less leaves the
        # window below the slider's travel only (`ParamSpec.auto_range`), the
        # same test `band_opt._ui_range` makes on the command line.
        auto_range = not ("min" in override and "max" in override)
        # Auto bounds: a generous ±50% window. The step gives 0.1%
        # *relative* resolution (window / 1000) so any scaling factor,
        # fraction, length, or angle is fine-tunable by hand regardless of
        # its magnitude — a flat absolute step would be too coarse for
        # sub-unity fractions and needlessly fine for large values. Snapped
        # to the 1-2-5 series for clean slider stops. For an int
        # default of 0 the multiplicative window collapses, so fall back to
        # a small absolute range.
        if d == 0.0:
            lo, hi, step = -1.0, 1.0, 0.1
        else:
            lo = d * 0.5 if d > 0 else d * 1.5
            hi = d * 1.5 if d > 0 else d * 0.5
            step = _nice_step(max((hi - lo) / 1000.0, 1e-9))
        if kind == "int":
            lo = float(int(round(lo)))
            hi = float(int(round(hi)))
            step = 1.0
        # Phase params (phase_lr, phase_tb, ...) are degrees, converted
        # to a phasor by the array builders via exp(j π · phase / 180).
        # ±180° covers the full unit circle; signed range puts the
        # zero-phase reference at slider centre with positive = lead,
        # negative = lag. The auto-derived (-1, 1) fallback for
        # default=0 would otherwise give a useless 2° span.
        if name.startswith("phase_"):
            lo, hi, step = -180.0, 180.0, 1.0
            unit = unit or "°"
        # `design_freq` is the geometry-sizing frequency for
        # geometry-from-design_freq designs (wavelength = c / design_freq, then
        # dimensions are wavelength × factors). Wire it into the
        # global designFreq state on the frontend so the slider
        # actually retunes the geometry AND the meas-freq slider
        # follows when linkMeas is on. Top-level designs don't have a
        # design_freq param — their geometry is hand-tuned in absolute
        # meters and the measurement freq slider (at the top of the
        # UI) is the only thing that needs to move per solve.
        if name == "design_freq":
            unit = unit or "MHz"
            override["linked_to_design_freq"] = True  # keep around
        # Angle params read in degrees; show the ° unit on the slider so the
        # label can drop the redundant `_deg` token (see _display_label), and
        # default to a 0.5° step (finer than the auto 1-2-5 step is overkill,
        # coarser loses the half-degree tuning hams expect). A design's
        # ui_params `step` still overrides; int-typed angles keep whole steps.
        if _is_degree_param(name):
            unit = unit or "°"
            if kind != "int":
                step = 0.5
        final_step = float(override.pop("step", step))
        # Derive display precision from the resolved step (matching its
        # decimals plus one digit of headroom), unless the design pinned a
        # precision or this is an int / phase param fixed to whole units.
        if explicit_precision is not None:
            resolved_precision = int(explicit_precision)
        elif kind == "int" or name.startswith("phase_"):
            resolved_precision = 0
        else:
            resolved_precision = _precision_for_step(final_step)
        spec_kwargs = dict(
            name=name,
            label=label,
            default=int(d) if kind == "int" else d,
            kind=kind,
            min=float(override.pop("min", lo)),
            max=float(override.pop("max", hi)),
            step=final_step,
            precision=resolved_precision,
            unit=unit,
            sweepable=sweepable,
            layout=layout,
            description=description,
            auto_range=auto_range,
            role=role,
            whole_numbers=whole_numbers,
        )
        spec_kwargs["sweep"] = sanitize_sweep_hint(
            sweep_raw, spec_kwargs["min"], spec_kwargs["max"]
        )
        if "linked_to_design_freq" in override:
            spec_kwargs["linked_to_design_freq"] = bool(
                override.pop("linked_to_design_freq")
            )
        if "link_meas_freq_to_param" in override:
            spec_kwargs["link_meas_freq_to_param"] = str(
                override.pop("link_meas_freq_to_param")
            )
        return ParamSpec(**spec_kwargs)

    if isinstance(default, str):
        opts = override.pop("enum_options", None)
        if opts is None:
            return None
        # The frontend renders SchemaEnumOption dicts ({value, label}, plus
        # free-form extras). Designs with no per-option metadata may pass
        # bare strings (e.g. the CABLES keys) — normalise those here;
        # un-normalised strings render as empty <option>s.
        return ParamSpec(
            name=name,
            label=label,
            default=default,
            kind="enum",
            enum_options=tuple(
                o if isinstance(o, dict) else {"value": str(o), "label": str(o)}
                for o in opts
            ),
            precision=precision,
            unit=unit,
            layout=layout,
            description=description,
        )

    # complex, None, or anything exotic — skip the auto-UI; the request
    # body can still override via {"re": ..., "im": ...}.
    return None


def _group_spec_from_default(
    name: str,
    default_value: tuple | list,
    ui_override: dict,
    all_default_params: dict,
) -> ParamGroupSpec | None:
    """Build a ParamGroupSpec from a tuple/list-of-dicts default value.

    The default value's length seeds default_overrides for the group's
    instances; the inner ParamSpecs come from auto-deriving each key of
    the first instance dict (with optional per-leaf overrides supplied
    under the same ui_override dict, keyed by leaf name).

    `ui_override` is the dict stored under `ui_params[<group_name>]`.
    Recognised keys: label_template, repeat_count, max_repeats,
    link_meas_freq_to_param, plus any leaf-name → override-dict pairs.
    Falls back to sensible defaults when missing.
    """
    if not default_value or not all(isinstance(d, dict) for d in default_value):
        return None
    template = default_value[0]
    if not template:
        return None

    repeat_count = ui_override.get("repeat_count")
    if repeat_count is None:
        # Heuristic: prefer n_<name> (n_bands for bands), then n_<singular>.
        for cand in (f"n_{name}", f"n_{name.rstrip('s')}"):
            if cand in all_default_params:
                repeat_count = cand
                break
    if not isinstance(repeat_count, str):
        # No count param → can't render a repeating group.
        return None

    max_repeats = int(ui_override.get("max_repeats", len(default_value)))
    label_template = str(ui_override.get("label_template", f"{name} {{i}}"))
    link = ui_override.get("link_meas_freq_to_param")

    inner_params: list[ParamSpec] = []
    for leaf_name, leaf_default in template.items():
        leaf_override = ui_override.get(leaf_name)
        if leaf_override is None or not isinstance(leaf_override, dict):
            leaf_override = {}
        spec = _auto_paramspec(leaf_name, leaf_default, dict(leaf_override))
        if spec is not None:
            inner_params.append(spec)
    if not inner_params:
        return None

    default_overrides = tuple(dict(d) for d in default_value)

    return ParamGroupSpec(
        name=name,
        label_template=label_template,
        repeat_count=repeat_count,
        max_repeats=max_repeats,
        params=tuple(inner_params),
        default_overrides=default_overrides,
        link_meas_freq_to_param=str(link) if isinstance(link, str) else None,
    )


def _budget_rows(eng, builder):
    """Package the engine's power budget for the UI, applying the design's
    optional ``ui_params["budget_labels"]`` display renames (issue #489).
    Structural labels stay authoritative everywhere else (tests pin them);
    this rename happens only at the presentation boundary. Tiny negative
    float noise from reactive stamps is clamped to 0.

    Each row carries the instance ``path`` its branch came from ("" for
    top-level rows) so the UI can group and indent a composite's rows
    under its instance name. The path is recovered from the structural
    label's "<path>: " prefix — matched against the network's actual
    instance paths (``branch_paths``), never guessed from the colon alone —
    and rows resolved to a path drop that prefix from the display label
    (the group header already names the instance). Renames are keyed on
    the full structural label and win verbatim."""
    # The solve path builds the Builder with the reserved ui_params key
    # STRIPPED from its params (_build_builder), so the instance attribute
    # usually doesn't exist — fall back to the design class's declared
    # defaults. (The old `builder.ui_params` attribute read silently
    # returned nothing in the server path and the renames never applied.)
    ui = getattr(builder, "ui_params", None)
    if ui is None:
        ui = (getattr(type(builder), "default_params", None) or {}).get("ui_params")
    relabel = dict((ui or {}).get("budget_labels") or {})
    net = getattr(eng, "_network", None)
    instance_paths = sorted(
        {p[:-1] for p in (getattr(net, "branch_paths", None) or []) if p},
        key=len,
        reverse=True,  # longest first: "sta.tuner" must beat "sta"
    )
    rows = []
    for label, w in getattr(eng, "_excited_power_budget", None) or []:
        path = next((p for p in instance_paths if label.startswith(p + ": ")), "")
        if label in relabel:
            display = relabel[label]
        elif path:
            display = label[len(path) + 2 :]
        else:
            display = label
        # `key` keeps the raw structural label alongside the display rename:
        # the schematic fold-in (issue #652) matches blocks by "<path>: ..."
        # prefixes, which the relabelled/stripped display label no longer
        # carries. The frontend echoes (key, watts) back to /schematic.
        rows.append(
            {"label": display, "watts": max(0.0, float(w)), "path": path, "key": label}
        )
    return rows


def _req_budget(req):
    """The solve's power budget, read back out of a /schematic request.

    The schematic endpoint deliberately never solves — it stays cheap enough
    to refetch per knob change — so the frontend passes the budget it already
    holds from the latest solve: structural ``(key, watts)`` pairs (the `key`
    field `_budget_rows` carries) plus that solve's ``input_power_w``.
    Malformed entries are dropped rather than erroring: the budget is an
    annotation, and a drawing without watts beats a 422 for the whole panel.
    """
    out = []
    for row in req.get("budget") or ():
        if (
            isinstance(row, (list, tuple))
            and len(row) == 2
            and isinstance(row[0], str)
            and isinstance(row[1], (int, float))
            and math.isfinite(row[1])
        ):
            out.append((row[0], float(row[1])))
    p_in = req.get("input_power_w")
    ok = isinstance(p_in, (int, float)) and math.isfinite(p_in) and p_in > 0
    return out or None, (float(p_in) if ok else None)


def _apply_plane(builder, req):
    """Move the solve to the request's measurement plane (issue #652 c).

    Returns ``(plane, planes)`` for the response — the plane actually solved
    at (the natural source port when none was asked for) and every pickable
    one. Asking for a non-natural plane shadows the built builder's
    ``build_network`` with the pruned, re-sourced network from
    `plane.driven_at`: engines read the network exactly once, so the
    instance attribute is a sufficient seam. ``(None, None)`` when there is
    nothing to pick — no network, or a multi-feed drive with no single plane
    to move. An unknown plane raises ValueError like any bad request field.
    """
    from antennaknobs.plane import driven_at, planes_of

    build = getattr(builder, "build_network", None)
    net = build() if callable(build) else None
    if net is None or len(net.sources) != 1:
        return None, None
    natural = net.sources[0].port
    planes = planes_of(net)
    plane = req.get("plane")
    if not plane or plane == natural:
        return natural, planes
    if plane not in planes:
        raise ValueError(
            f"unknown measurement plane {plane!r}; this design offers {planes}"
        )
    pruned = driven_at(net, plane)
    # object.__setattr__, NOT plain assignment: Builder.__setattr__ files
    # every write into _params, where a normal read never finds it (the
    # class method wins the lookup) — the shadow would be silently absorbed
    # and every plane would quietly solve at the natural port.
    object.__setattr__(builder, "build_network", lambda: pruned)
    return plane, planes


def _plane_labels(builder, planes) -> dict[str, str]:
    """Display names for the measurement-plane picker, from the builder's
    optional ``plane_labels()`` → {plane: label}, kept to the planes this
    solve offers. A design without the method (nearly all) serves none and
    the picker shows the port names."""
    labels = getattr(builder, "plane_labels", None)
    if not callable(labels) or not planes:
        return {}
    got = dict(labels() or {})
    return {p: str(got[p]) for p in planes if p in got}


def _operating_bands(builder) -> list[dict]:
    """The bands a multiband design is built to work on (AK#2108), as
    ``[{"label", "freq_mhz"}]``: the workbench fills the band list with them
    and shows each band's Z on the Smith chart.

    Declared by a builder method, ``operating_bands()`` → ``[(label,
    freq_mhz), ...]``, read at the knobs this solve was built with, so a
    knob that changes how many bands the design has (``n_bands``) changes the
    list. Designs without the method serve nothing. At most
    ``optimize_bands.MAX_BANDS``; a frequency that is not finite and positive,
    or a label that is not text, is the design's bug and refuses by name."""
    from .optimize_bands import MAX_BANDS

    bands = getattr(builder, "operating_bands", None)
    if not callable(bands):
        return []
    out: list[dict] = []
    for item in bands() or ():
        label, freq = item
        f = float(freq)
        if not isinstance(label, str) or not math.isfinite(f) or f <= 0.0:
            raise ValueError(
                f"{type(builder).__name__}.operating_bands(): {item!r} is not "
                "(label, freq_mhz) with a positive frequency"
            )
        if all(b["freq_mhz"] != f for b in out):
            out.append({"label": label, "freq_mhz": f})
    return out[:MAX_BANDS]


def _smith_target(builder, plane) -> str | None:
    """The Smith chart circle a design asks to highlight at ``plane``: "r"
    (the constant-resistance circle through Z0, r = 1) or "g" (the
    constant-conductance circle through it, g = 1), else None.

    Declared by a builder method, ``smith_targets()`` → {plane: "r" | "g"},
    not a static ui_param: the circle can depend on a knob (which side of an
    L network the shunt part sits on decides whether the remaining part
    moves the point along a circle of constant R or constant G), so it is
    computed at the knobs this solve was built with and served beside
    ``plane``. Designs without the method serve nothing.
    """
    targets = getattr(builder, "smith_targets", None)
    if not callable(targets) or plane is None:
        return None
    kind = dict(targets() or {}).get(plane)
    if kind is None:
        return None
    if kind not in ("r", "g"):
        raise ValueError(
            f"{type(builder).__name__}.smith_targets(): plane {plane!r} names "
            f"{kind!r}; a Smith target is 'r' (R = Z0) or 'g' (G = 1/Z0)"
        )
    return kind


def _derive_schema(default_params: dict) -> tuple:
    ui = dict(default_params.get("ui_params") or {})
    specs: list[ParamSpec] = []
    for key, default in default_params.items():
        if key == "ui_params":
            continue
        # `freq` is measurement frequency only — driven by the dedicated
        # meas-freq slider at the top of the UI, never by a schema
        # slider. The Builder's default_params['freq'] value is still
        # used as the initial measurement freq when the example loads;
        # the adapter just doesn't expose a redundant slider for it.
        #
        # `design_freq` is the geometry-sizing frequency for
        # design_freq-sized designs, driven by the "design freq" band-tab
        # row + slider in the UI (which sends design_freq_mhz on the
        # request). Skipping it here too prevents the auto-derived
        # schema slider from duplicating that control.
        if key in ("freq", "design_freq"):
            continue
        # `hidden`: the design pins this param at its default and suppresses its
        # control. The value still flows through every solve (it's in
        # default_params, which _build_builder seeds from), so this is a
        # display-only override — used to drop a knob that's degenerate with
        # another (e.g. a `_frac` that only ever multiplies `length_factor`).
        # Checked before the group/scalar branches so it applies to any kind.
        override_raw = ui.get(key)
        if isinstance(override_raw, dict) and override_raw.get("hidden"):
            continue
        # Repeating-group default: tuple/list of dicts → ParamGroupSpec.
        # The ui_params override (if any) carries the group-level
        # config (label_template, repeat_count, max_repeats,
        # link_meas_freq_to_param) plus per-leaf override dicts.
        if (
            isinstance(default, (tuple, list))
            and default
            and all(isinstance(x, dict) for x in default)
        ):
            group_override = ui.get(key)
            if not isinstance(group_override, dict):
                group_override = {}
            group_spec = _group_spec_from_default(
                key, default, group_override, default_params
            )
            if group_spec is not None:
                specs.append(group_spec)
            continue
        override = ui.get(key)
        if override is not None and not isinstance(override, dict):
            # Reserved scalar (e.g. `target_z0`) — not a per-param spec.
            continue
        spec = _auto_paramspec(key, default, override)
        if spec is not None:
            specs.append(spec)
    return tuple(specs)


# ---------------------------------------------------------------------------
# Builder construction from a request dict
# ---------------------------------------------------------------------------


def _rehydrate_param(default_value: Any, raw: Any) -> Any:
    if isinstance(default_value, complex) and isinstance(raw, dict):
        return complex(float(raw.get("re", 0.0)), float(raw.get("im", 0.0)))
    if isinstance(default_value, bool):
        return bool(raw)
    if isinstance(default_value, int) and not isinstance(default_value, bool):
        return int(raw)
    if isinstance(default_value, float):
        return float(raw)
    return raw


def _build_builder(cls, req: dict):
    """Construct a Builder from default_params overlaid with request fields.

    The momwire frontend assembles its solve request by Object.assign'ing
    every live slider value as a *top-level* key on the request dict
    (App.tsx:buildRequest), so we read each Builder param off the request
    directly. A nested `params` dict is also accepted as a fallback for
    other clients.
    """
    # Seed from the named variant (e.g. `opt_params`, `z50_params`).
    # Unrecognised / absent → fall back to default_params.
    base = _strip_ui(_variant_params(cls, req.get("variant")))
    nested = req.get("params") or {}
    for k in list(base.keys()):
        if k in req:
            base[k] = _rehydrate_param(base[k], req[k])
        elif k in nested:
            base[k] = _rehydrate_param(base[k], nested[k])
    # The defaults are all finite, so this only fires on a client-sent value —
    # stdlib json accepts NaN/Infinity literals and a non-finite knob would
    # otherwise surface as an opaque solver error (issue #347).
    for k, v in base.items():
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError(f"parameter {k!r} must be finite (got {v!r})")
        if isinstance(v, complex) and not (
            math.isfinite(v.real) and math.isfinite(v.imag)
        ):
            raise ValueError(f"parameter {k!r} must be finite (got {v!r})")
    builder = cls(params=base)
    # n_per_wire drives the per-Builder nominal_nsegs (the convergence
    # sweep at /converge overrides this value per N). Each generator
    # decides which per-edge segment counts scale with it and which stay
    # fixed (feed gaps). See AntennaBuilder.FRAMEWORK_PARAMS.
    n_per_wire = req.get("n_per_wire")
    if n_per_wire is not None:
        try:
            n = int(n_per_wire)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(
                f"n_per_wire must be an integer (got {n_per_wire!r})"
            ) from None
        if n < 1:
            raise ValueError(f"n_per_wire must be >= 1 (got {n})")
        builder.nominal_nsegs = n
    return builder


def _requested_ground_model(req: dict):
    """The frontend's ground model when ground is on, else None. With no
    `ground_model`, the legacy boolean `ground_fast` asks for "fast"
    (reflection-coefficient), and otherwise the request gets the built-in
    ground's method (`settings.GROUND_BUILTIN`, Sommerfeld since AK#1856) —
    one default for the stock slot X, a bare request and the CLI, read from
    the one table rather than restated here."""
    if not req.get("ground", False):
        return None
    model = req.get("ground_model")
    if model is None:
        from .settings import GROUND_BUILTIN

        model = "fast" if req.get("ground_fast") else GROUND_BUILTIN["method"]
    return model


# Fixed terrain media (v1 of the web exposure, issue #534's QTH numbers):
# the panel shows them read-only; editable media are a possible follow-up.
# _TERRAIN_WATER (80 / 0.001, ARRL Antenna Book 25th ed., Table 3.1, #1175)
# is `soil_presets.TERRAIN_WATER`, the fresh-water preset's own row.
_TERRAIN_LAND = (13.0, 0.005)


# --- Soil constants for the finite ground models (issue #1173) -----------
#
# Until #1173 every finite-ground solve in the app used DEFAULT_GROUND's
# eps_r=10 / sigma=0.002 and the user had no handle on it, even though the
# soil decides both the answer (Z_in moves several ohms of reactance across
# the ladder below) and the cost profile of a Sommerfeld sweep.
#
# Clamp ranges. eps_r's floor is 1 = vacuum, which is what the Fresnel maths
# needs (nec_import refuses eps_r <= 1 for the same reason); sigma spans
# [1e-4, 5] S/m, log-scaled in the UI because that is four and a half
# decades.
#
# The ceiling is 81, not the 80 the issue suggested: sea water is eps_r 81,
# so a ceiling of 80 would have let the served "salt water" preset be
# silently clamped to 80.0 by the very endpoint that serves it. Measured,
# not reasoned — the preset round-trip test below is what caught it, and it
# is why `test_every_preset_survives_its_own_clamp` exists.
SOIL_EPS_R_RANGE = (1.0, 81.0)
SOIL_SIGMA_RANGE = (1e-4, 5.0)

# The named ladder (ARRL Table 3.1) lives in `antennaknobs.soil_presets`, so
# the command line can word a soil the way this catalog serves it without
# importing the web adapter (AK#1867's labels). `_SOIL_PRESETS` is that table.


def soil_presets_schema() -> list[dict]:
    """The named soil catalog served on GET /capabilities (issue #1173),
    the same self-describing shape as `terrain_presets_schema` — a
    Python-only preset needs no TypeScript. Carries the clamp ranges too,
    so the panel's two knobs get their bounds from the server that
    enforces them rather than from a second copy in TypeScript."""
    return [
        {
            "name": name,
            "label": label,
            "eps_r": eps_r,
            "sigma": sigma,
            "tooltip": f"{tooltip} \u03b5r {_num_or_int(eps_r)}, \u03c3 {sigma} S/m.",
        }
        for name, label, eps_r, sigma, tooltip in _SOIL_PRESETS
    ]


def _num_or_int(v: float) -> str:
    """3.0 -> "3" for a tooltip; 20.5 stays "20.5"."""
    return str(int(v)) if float(v).is_integer() else str(v)


def soil_ranges_schema() -> dict:
    """Clamp bounds + defaults for the two soil knobs, served alongside the
    presets so the UI slider bounds and the server clamp are one fact."""
    return {
        "eps_r": {
            "min": SOIL_EPS_R_RANGE[0],
            "max": SOIL_EPS_R_RANGE[1],
            "default": float(DEFAULT_GROUND[1]),
        },
        "sigma": {
            "min": SOIL_SIGMA_RANGE[0],
            "max": SOIL_SIGMA_RANGE[1],
            "default": float(DEFAULT_GROUND[2]),
            "log": True,
        },
    }


def _soil_from_request(req: Mapping) -> tuple[float, float]:
    """The (eps_r, sigma) the request asks for, clamped, defaulting to
    DEFAULT_GROUND's 13 / 0.005 (ARRL "average") so a request that predates #1173 — or any
    client that never sends the field — solves exactly what it did before.

    Client input is untrusted: same clamp-and-fall-back discipline as
    `_terrain_num`, because a NaN or a string here would otherwise reach
    NEC's GN card and momwire's Sommerfeld grid.
    """
    soil = req.get("soil")
    if not isinstance(soil, Mapping):
        return float(DEFAULT_GROUND[1]), float(DEFAULT_GROUND[2])
    return (
        _terrain_num(soil, "eps_r", float(DEFAULT_GROUND[1]), *SOIL_EPS_R_RANGE),
        _terrain_num(soil, "sigma", float(DEFAULT_GROUND[2]), *SOIL_SIGMA_RANGE),
    )


def _terrain_num(t: Mapping, key: str, default: float, lo: float, hi: float) -> float:
    """One clamped, finite terrain parameter — client input is untrusted."""
    try:
        v = float(t.get(key, default))
    except (TypeError, ValueError):
        v = default
    if not math.isfinite(v):
        v = default
    return min(max(v, lo), hi)


# --- Terrain preset registry (issue #560) --------------------------------
#
# One descriptor per preset is the single source of truth for three things
# that used to be spelled out three times (once per preset, in Python AND in
# App.tsx): the server-side clamp + constructor mapping, the response
# chart-orientation marker, and the self-describing field schema the frontend
# renders its knob panel from (served on GET /capabilities). Adding a preset
# is now one entry here — no TypeScript, no rebuild beyond the asset build.


_TERRAIN_MEDIA_NOTE = "media: water εr=80 σ=0.001 · land/crest εr=13 σ=0.005"


def _build_levee(v: Mapping[str, float]) -> Terrain:
    return levee_terrain(
        crest_width=v["crest_width_m"],
        slope_deg=v["slope_deg"],
        drop_water=v["drop_water_m"],
        drop_land=v["drop_land_m"],
        water=_TERRAIN_WATER,
        land=_TERRAIN_LAND,
        water_azimuth=v["water_azimuth_deg"],
    )


def _build_cliff(v: Mapping[str, float]) -> Terrain:
    return cliff_terrain(
        edge=v["edge_m"],
        drop=v["drop_m"],
        inner=_TERRAIN_LAND,
        outer=_TERRAIN_WATER,
        azimuth=v["azimuth_deg"],
        arc=v["arc_deg"],
    )


def _build_hillside(v: Mapping[str, float]) -> Terrain:
    return hillside_terrain(
        flat_width=v["flat_width_m"],
        up_slope_deg=v["up_slope_deg"],
        down_slope_deg=v["down_slope_deg"],
        medium=_TERRAIN_LAND,
        downhill_azimuth=v["downhill_azimuth_deg"],
    )


_TERRAIN_PRESETS: tuple[TerrainPreset, ...] = (
    TerrainPreset(
        name="levee",
        label="levee",
        tooltip=(
            "A raised crest with two sloped sides: water drop_water below on "
            "the water bearing, land drop_land below opposite. Crest and slopes "
            "are earth; water starts at the toe."
        ),
        media_note=_TERRAIN_MEDIA_NOTE,
        fields=(
            TerrainField("crest_width_m", "crest width", 3.0, 0.1, 1e3, 0.5, "m"),
            TerrainField("slope_deg", "slope", 20.0, 1.0, 89.0, 1.0, "°"),
            TerrainField("drop_water_m", "drop to water", 10.7, 0.01, 1e3, 0.5, "m"),
            TerrainField("drop_land_m", "drop to land", 7.6, 0.01, 1e3, 0.5, "m"),
            TerrainField(
                "water_azimuth_deg", "water bearing", 0.0, -360.0, 360.0, 5.0, "°"
            ),
        ),
        build=_build_levee,
        marker=TerrainMarker("water_azimuth_deg", "water", "land"),
    ),
    TerrainPreset(
        name="cliff",
        label="cliff",
        tooltip=(
            "Flat earth out to the cliff edge, then a sheer drop to water. "
            "arc < 360° restricts the cliff to a sector facing the bearing."
        ),
        media_note=_TERRAIN_MEDIA_NOTE,
        fields=(
            TerrainField("edge_m", "cliff edge", 10.0, 0.1, 1e4, 1.0, "m"),
            TerrainField("drop_m", "drop", 10.0, 0.01, 1e3, 0.5, "m"),
            TerrainField("azimuth_deg", "bearing", 0.0, -360.0, 360.0, 5.0, "°"),
            TerrainField("arc_deg", "arc", 360.0, 1.0, 360.0, 15.0, "°"),
        ),
        build=_build_cliff,
        marker=TerrainMarker(
            "azimuth_deg", "cliff", "flat", hide_when_ge=("arc_deg", 360.0)
        ),
    ),
    TerrainPreset(
        name="hillside",
        label="hillside",
        tooltip=(
            "A flat bench on a hillside: ground rises at the uphill slope on "
            "one side, falls at the downhill slope on the other (facing the "
            "downhill bearing). No bottom needed — the slope itself is the "
            "reflector, so effective height grows as the elevation drops. Below "
            "the uphill slope angle the model can't see the hill's shadowing."
        ),
        media_note="media: earth εr=13 σ=0.005",
        fields=(
            TerrainField("flat_width_m", "flat width", 20.0, 0.1, 1e3, 1.0, "m"),
            TerrainField("up_slope_deg", "uphill slope", 15.0, 1.0, 89.0, 1.0, "°"),
            TerrainField("down_slope_deg", "downhill slope", 10.0, 1.0, 89.0, 1.0, "°"),
            TerrainField(
                "downhill_azimuth_deg", "downhill bearing", 0.0, -360.0, 360.0, 5.0, "°"
            ),
        ),
        build=_build_hillside,
        marker=TerrainMarker("downhill_azimuth_deg", "downhill", "uphill"),
    ),
)
_DEFAULT_TERRAIN_PRESET = _TERRAIN_PRESETS[0]  # levee
assert tuple(p.name for p in _TERRAIN_PRESETS) == BUILTIN_PRESET_NAMES

# Presets a user keeps as files in the designs folder (issue #1292), by name.
# `user_designs.refresh()` replaces the whole table on every reload, so a file
# that was deleted or has stopped loading leaves the list with it. Listed after
# the built-ins, in name order; a name here is never a built-in's (the loader
# refuses the file).
_USER_TERRAIN_PRESETS: dict[str, TerrainPreset] = {}


def set_user_terrain_presets(presets: Mapping[str, TerrainPreset]) -> None:
    """Replace the user presets with ``presets`` (name -> preset)."""
    builtin = set(BUILTIN_PRESET_NAMES) & set(presets)
    if builtin:
        raise ValueError(
            f"{sorted(builtin)[0]!r} is a built-in terrain and cannot be replaced"
        )
    global _USER_TERRAIN_PRESETS
    _USER_TERRAIN_PRESETS = dict(sorted(presets.items()))


def _terrain_presets() -> tuple[TerrainPreset, ...]:
    return (*_TERRAIN_PRESETS, *_USER_TERRAIN_PRESETS.values())


def is_user_terrain_request(req: dict) -> bool:
    """True when the request's ground is a terrain a user file defines, so the
    answer can change when that file does."""
    if _requested_ground_model(req) != "terrain":
        return False
    t = req.get("terrain")
    return isinstance(t, Mapping) and t.get("preset") in _USER_TERRAIN_PRESETS


def _clamped_terrain(req: dict) -> tuple[TerrainPreset, dict[str, float]]:
    """Resolve the request's `terrain` block to (preset, clamped values).
    Unknown or missing preset falls back to levee; every field is clamped to
    the descriptor's range so a hand-crafted request can't build a degenerate
    Terrain."""
    t = req.get("terrain") or {}
    if not isinstance(t, Mapping):
        t = {}
    preset = _DEFAULT_TERRAIN_PRESET
    for p in _terrain_presets():
        if p.name == t.get("preset"):
            preset = p
    values = {
        f.key: _terrain_num(t, f.key, f.default, f.min, f.max) for f in preset.fields
    }
    return preset, values


def _terrain_from_request(req: dict) -> Terrain:
    """Build the faceted-terrain ground from the request's `terrain` preset
    params (ground_model="terrain"). The preset registry maps the clamped
    field values straight onto the antennaknobs.terrain constructors; media
    are fixed at the QTH constants (water 80/0.001 outward of the cliff/water-
    side toe; land 13/0.005 for crest, slopes and the land plain)."""
    preset, values = _clamped_terrain(req)
    # SPECULAR, explicitly. `Terrain.diffraction` defaults to True since the
    # #1373 follow-up, and the web path is the one caller that cannot simply
    # take the default: the diffracted field costs 0.47-1.03 s for a 45x72 grid
    # against 0.017 s, paid per direction, so taking it here would put a second
    # of latency on every knob drag. The dwell path (specular while dragging,
    # the diffracted pattern composed once on settle, with a label while the two
    # differ) is the follow-on PR, and THIS LINE is the seam it moves.
    terrain = preset.build(values)
    if not isinstance(terrain, Terrain):
        # Only a user preset can get here; the built-ins call the constructors.
        raise TypeError(
            f"terrain {preset.name!r}: build must return a Terrain (from "
            f"antennaknobs.terrain), and it returned {type(terrain).__name__}"
        )
    return replace(terrain, diffraction=False)


def _terrain_marker(req: dict) -> dict | None:
    """Chart-orientation hint for the response's terrain: the preset's
    characteristic bearing plus labels for its two sides, drawn on the
    polar charts so "which way is the water/downhill" reads off the chart
    instead of being inferred from lobes (which can legitimately peak
    toward the other side — e.g. a hillside's uphill mid-angle lobes).
    None when the terrain is azimuth-symmetric (full-circle cliff)."""
    preset, values = _clamped_terrain(req)
    m = preset.marker
    if m is None:
        return None
    if m.hide_when_ge is not None:
        key, threshold = m.hide_when_ge
        if values[key] >= threshold:
            return None
    return {
        "bearing_deg": values[m.bearing_key],
        "label": m.label,
        "opposite": m.opposite,
    }


def terrain_presets_schema() -> list[dict]:
    """The self-describing preset catalog served on GET /capabilities: each
    preset's radio label + tooltip, its ordered field schema (key, label,
    unit, default, min/max/step), and the read-only media note. The frontend
    renders its whole terrain knob panel from this — a Python-only preset
    needs no TypeScript."""
    return [
        {
            "name": p.name,
            "label": p.label,
            "tooltip": p.tooltip,
            "media_note": p.media_note,
            "fields": [
                {
                    "key": f.key,
                    "label": f.label,
                    "unit": f.unit,
                    "default": f.default,
                    "min": f.min,
                    "max": f.max,
                    "step": f.step,
                }
                for f in p.fields
            ],
        }
        for p in _terrain_presets()
    ]


def _pack_terrain(t: Terrain) -> dict:
    """JSON-safe terrain description shipped on the solve response. The
    server's cut physics (server._mag2_at_directions) rebuilds the Terrain
    from this to run the per-direction specular-facet reflection — the
    response must be self-contained because /cuts is stateless."""
    return {
        "sectors": [
            {
                "az0": float(s.az0),
                "az1": float(s.az1),
                "facets": [
                    [
                        f.x1 if f.x1 is None else float(f.x1),
                        float(f.z1),
                        float(f.eps_r),
                        float(f.sigma),
                    ]
                    for f in s.facets
                ],
            }
            for s in t.sectors
        ]
    }


def _ground_for_engine(req: dict):
    """Map the frontend's ground knobs to MomwireEngine's ground spec —
    same three-way model as `_pynec_ground_spec`, one shared selector
    describing the GROUND; each engine approximates it as best it can.
    "pec" → the PEC image; "sommerfeld" → ("finite", ...), which momwire
    solves as the TRUE Sommerfeld ground on every solver (momwire >=
    0.8.0: bs2 dense, sinusoidal field-based, hmatrix/arrayblock fast
    paths); "fast" → ("finite-fast", ...), the reflection-coefficient
    model everywhere; "mininec" → ("mininec", ...), EZNEC's MININEC-type
    ground, the PEC image for the solve and the soil for the far field alone
    (AK#1655). All three carry the request's soil (issue #1173,
    `_soil_from_request`). The response ships the engine's actual
    eps/sigma so the frontend far-field Fresnel uses the real constants
    either way; `ground_model_applied` reports what the impedance solve
    really used."""
    model = _requested_ground_model(req)
    if model is None:
        return None
    if model == "pec":
        return "pec"
    if model == "fast":
        return ("finite-fast",) + _soil_from_request(req)
    if model == "mininec":
        return ("mininec",) + _soil_from_request(req)
    if model == "terrain":
        # Faceted terrain (issue #534): impedance solves flat Sommerfeld on
        # the crest medium; the far field applies per-direction specular-
        # facet reflection (engine far_field and server cuts alike).
        return ("terrain", _terrain_from_request(req))
    return ("finite",) + _soil_from_request(req)


def _pynec_ground_applied(ground) -> str:
    """What PyNEC's impedance solve actually used, from the engine's ground
    spec — the PyNEC counterpart of the momwire path's ground_model_applied:
    "sommerfeld" / "refl-coef" for the finite specs, "mininec" for the
    MININEC-type ground (AK#1655), "pec-image", or "free". PyNEC honours every requested model directly, so unlike momwire
    this never differs from the request; it ships anyway so the frontend
    readout has one authoritative source across engines."""
    if isinstance(ground, tuple):
        if ground[0] == "mininec":
            return "mininec"
        return "refl-coef" if ground[0] == "finite-fast" else "sommerfeld"
    return "pec-image" if ground == "pec" else "free"


# The finite methods the ground panel offers, as the request spells them.
_GROUND_METHODS = ("fast", "sommerfeld", "mininec")


def _ground_answers(b: _BackendSpec) -> tuple[dict[str, str], dict[str, str]]:
    """``(applied, refusals)`` for backend `b`, over the finite methods the
    ground panel offers: what the impedance solve runs for each method it
    serves, in `ground_model_applied`'s words (AK#1854), and the sentence it
    refuses each other method with (AK#1856). Read off the SAME rules the
    solve applies, never a second table: a momwire solver runs a finite
    method only where its capability cell serves it and the PEC image
    otherwise (`MomwireEngine`'s ground selection), and refuses none; an
    external lane maps the request through its own ground spec, labels what
    comes back with its own `ground_applied`, and a spec that raises
    NotImplementedError is that lane's refusal of the method, in its words.
    A method lands in exactly one of the two maps.
    tests/test_ground_applied_1854.py holds each entry equal to what a solve
    reports or refuses."""
    if b.solver is not None:
        cells = {"fast": "refl-coef", "sommerfeld": "sommerfeld"}
        out = {
            method: cell if _solver_supports_ground_eps(b.solver, cell) else "pec-image"
            for method, cell in cells.items()
        }
        out["mininec"] = "mininec"
        return out, {}
    lane = {
        "pynec": (_pynec_ground_spec, _pynec_ground_applied),
        "opennec": (_opennec_ground_spec, _pynec_ground_applied),
        "nec2": (_pynec_ground_spec, _pynec_ground_applied),
        "nec42": (_pynec_ground_spec, _pynec_ground_applied),
        "nec5": (_nec5_ground_spec, _nec5_ground_applied),
    }.get(b.kind)
    if lane is None:
        return {}, {}
    spec, applied = lane
    served: dict[str, str] = {}
    refused: dict[str, str] = {}
    for method in _GROUND_METHODS:
        try:
            ground = spec({"ground": True, "ground_model": method})
        except NotImplementedError as e:
            refused[method] = str(e)
            continue
        served[method] = applied(ground)
    return served, refused


def _pynec_ground_spec(req: dict):
    """Map the frontend's ground knobs to PyNECEngine's ground spec, matching
    the UI labels. `ground_model` picks the model when ground is on:
    "sommerfeld" (default) — Sommerfeld-Norton finite ground; "fast" — the
    same finite ground via NEC's reflection-coefficient approximation;
    "mininec" — EZNEC's MININEC-type ground, perfect for the currents and
    the soil for the pattern (AK#1655); "pec" — perfectly conducting ground.
    Ground off is free space. Every finite model carries the request's soil (issue #1173,
    `_soil_from_request`), which defaults to DEFAULT_GROUND's 13 / 0.005."""
    model = _requested_ground_model(req)
    if model is None:
        return "free"
    if model == "pec":
        return "pec"
    if model == "fast":
        return ("finite-fast",) + _soil_from_request(req)
    if model == "mininec":
        return ("mininec",) + _soil_from_request(req)
    if model == "terrain":
        # PyNEC terrain hybrid (issue #553): NEC-2 has no facet model, but
        # the #534 recipe never lets the facets touch the current solve —
        # impedance/currents run over flat Sommerfeld at the CREST medium,
        # which NEC solves natively (GN 2). The facets enter afterward in
        # the server's far-field composition, fed by the `ground_terrain`
        # field pynec_solve attaches to the response.
        return ("finite",) + _terrain_from_request(req).crest_medium
    return ("finite",) + _soil_from_request(req)


_OPENNEC_MININEC_REFUSAL = (
    "OpenNEC does not offer the MININEC-type ground: the soil enters NEC-2 only "
    "through a cliff-mode RP (the GD card), and pyopennec's porty far field "
    "reads the solve's own perfect ground, so the pattern it would draw is not "
    "the one asked for. Use the PyNEC, NEC-2 or momwire engine for that ground."
)


def _opennec_ground_spec(req: dict):
    """PyNEC's ground spec, except the MININEC-type ground, which OpenNEC
    refuses by name (`OpenNECEngine.gain_grid_dbi` refuses its pattern). Raised
    here so the roster serves the refusal from this same function
    (`_ground_answers`) and a request that still sends it is refused as served."""
    if _requested_ground_model(req) == "mininec":
        raise NotImplementedError(_OPENNEC_MININEC_REFUSAL)
    return _pynec_ground_spec(req)


def _nec5_ground_spec(req: dict):
    """Map the frontend's ground knobs to NEC5Engine's ground spec. NEC-5
    has no reflection-coefficient model (its IPERF 0 IS full Sommerfeld), so
    a "fast" request, or the legacy `ground_fast` that means it, refuses with
    the engine's own sentence (AK#1856) rather than being served by the
    Sommerfeld solve: that upgrade put a curve on different physics beside
    the engines that honour the request. Raised here, before any engine or
    binary, so the roster can serve the refusal from this same function
    (`_ground_answers`) and a deck export refuses as the solve does. Terrain
    rides the crest-medium hybrid exactly like the PyNEC path."""
    model = _requested_ground_model(req)
    if model is None:
        return None
    if model == "pec":
        return "pec"
    if model == "fast":
        raise NotImplementedError(REFL_COEF_REFUSAL)
    if model == "terrain":
        return ("finite",) + _terrain_from_request(req).crest_medium
    if model == "mininec":
        # A bare GD after GE 1: NEC-5's own spelling of it (AK#1655).
        return ("mininec",) + _soil_from_request(req)
    return ("finite",) + _soil_from_request(req)


def _nec5_ground_applied(ground) -> str:
    if isinstance(ground, tuple) and ground and ground[0] == "finite":
        return "sommerfeld"
    if isinstance(ground, tuple) and ground and ground[0] == "mininec":
        return "mininec"
    if ground == "pec" or (isinstance(ground, tuple) and ground[0] == "pec"):
        return "pec-image"
    return "free"


def _slot_wire_radius(req: dict) -> float:
    """The slot's "wire radius (m)" field, validated. 0.0005 is the field's
    untouched value and every engine reads it as "auto" (the design's own
    radius); QRZ #170 made NEC-5, NEC-2 and PyNEC honour it as momwire does."""
    return _positive_finite("wire_radius", req.get("wire_radius", 0.0005))


def _make_nec5_engine(req: dict, builder):
    return NEC5Engine(
        builder, ground=_nec5_ground_spec(req), wire_radius=_slot_wire_radius(req)
    )


def _wire_material_results(builder) -> dict:
    """Wire length + weight response fields (issue #318) for designs that
    declare a wire material: total conductor run from build_wires(), weight
    from the catalog's grams/meter (jacket included). Per-wire specs
    (issue #388) sum wire by wire — a wire's own spec wins, spec-less wires
    fall back to the design default. {} when the design declares no
    material anywhere — the fields (and their Info-pane rows) only exist
    for designs with a wire material."""
    default = builder.build_wire_material()
    tups = list(builder.build_wires())
    specs = [as_wire(t).spec for t in tups]
    if default is None and not any(s is not None for s in specs):
        return {}
    length = weight = 0.0
    for t, s in zip(tups, specs, strict=True):
        p0 = np.asarray(t[0], dtype=float)
        p1 = np.asarray(t[1], dtype=float)
        ln = float(np.linalg.norm(p1 - p0))
        length += ln
        eff = s if s is not None else default
        if eff is not None:
            weight += ln * eff.weight_g_per_m
    return {
        "wire_length_m": length,
        "wire_weight_g": weight,
    }


def _rig_report_results(builder) -> dict:
    """Rigging tension/sag readout (issue #698 unit 3), surfaced under "rig"
    in the same solve responses that carry `_wire_material_results`. {} for
    every design without a `rig_report()` (nearly all of them) — the
    per-design method, not a registry flag, is the discovery mechanism, same
    idiom as `build_wire_material()` for `_wire_material_results`.

    A mid-scrub rig can be geometrically infeasible (e.g. the
    `dipoles.invvee_catenary` anchored-rope model with a rope too short to
    reach its anchor) independently of whether the antenna solve itself
    succeeded or failed — the readout is garnish on top of a solve that
    already stands on its own, so a `rig_report()` failure must never fail
    the response.
    Debug-logged and omitted rather than surfaced as an "error" key: the
    solve response already carries no other per-field error slots, and the
    solve's own success/failure is the signal that matters to the caller.
    """
    rig_report = getattr(builder, "rig_report", None)
    if not callable(rig_report):
        return {}
    try:
        return {"rig": rig_report()}
    except Exception:
        _logger.debug(
            "rig_report() failed for %r", type(builder).__name__, exc_info=True
        )
        return {}


# Every key a readout row may carry, and nothing else (issue #712). The row
# contract is deliberately tiny: `label` (display text), `value` (a number the
# frontend formats, a short string it prints verbatim, or None -> em-dash),
# `unit` (appended after the value), `group` (small heading rows cluster
# under; None = ungrouped, rendered first).
_READOUT_KEYS = frozenset({"label", "value", "unit", "group"})


def _readout_row(raw, owner: str) -> dict | None:
    """Validate one `readout_rows()` row, returning the normalised row (all
    four keys present) or None if it is malformed.

    Validation is server-side and per-row on purpose: these rows come from
    arbitrary design code — catalog designs AND whatever is in
    ~/.antennaknobs/designs — and the whole point of the contract is that a
    design author writes Python and gets a readout with no TypeScript. The
    other half of that bargain is that their typo cannot reach the client:
    one bad row is dropped, its siblings still render, and the browser never
    has to defend itself against a value it cannot display.
    """

    def bad(why: str) -> None:
        _logger.debug("dropping readout row from %s: %s (%r)", owner, why, raw)
        return None

    if not isinstance(raw, Mapping):
        return bad("not a mapping")
    extra = set(raw) - _READOUT_KEYS
    if extra:
        return bad(f"unknown key(s) {sorted(extra)}")
    label = raw.get("label")
    if not isinstance(label, str) or not label:
        return bad("label must be a non-empty string")
    value = raw.get("value")
    if isinstance(value, bool):
        # bool is an int subclass; a True/False readout is a design bug, not
        # a number to plot next to a tension.
        return bad("value must not be a bool")
    if isinstance(value, (int, float)):
        value = float(value)
        if not math.isfinite(value):
            # NaN/Infinity are not JSON, and the browser's JSON.parse
            # rejects them outright (same trap as the measured-open clamp).
            return bad("value is not finite")
    elif not (value is None or isinstance(value, str)):
        return bad(
            f"value must be a number, string or None, got {type(value).__name__}"
        )
    unit = raw.get("unit")
    if not (unit is None or isinstance(unit, str)):
        return bad("unit must be a string or None")
    group = raw.get("group")
    if not (group is None or isinstance(group, str)):
        return bad("group must be a string or None")
    return {"label": label, "value": value, "unit": unit, "group": group}


def _readout_rows_results(builder, eng=None) -> dict:
    """Generic workbench readout rows (issue #712), surfaced under "readouts"
    beside `_wire_material_results` / `_rig_report_results`. {} for every
    design that defines no `readout_rows()` — the duck-typed per-design
    method is the discovery mechanism, the same idiom `rig_report()` and
    `build_wire_material()` use, so a user design in ~/.antennaknobs/designs
    gets a readout the moment it grows the method, with no registry entry and
    no frontend change.

    This is the generic successor to `_rig_report_results`'s bespoke "rig"
    key (which stays, unchanged, for compatibility): the rows are
    self-describing, so every future construction feature that wants numbers
    on screen is Python-only.

    Same omit-on-error contract as `_rig_report_results` — the readout is
    garnish on a solve that already stands on its own, so a producer that
    raises (a mid-scrub infeasible rig) is debug-logged and omitted, never
    surfaced as an error field and never allowed to fail the response. Rows
    are additionally validated one by one: a malformed row is dropped while
    its valid siblings survive, so one design-author typo cannot blank the
    whole panel.
    """
    # What a self-tuning tuner tuned to (AK#1646, #1661): the ENGINE's rows, since
    # the engine is what tuned it, after the design's own.
    tuned = tuner_rows(eng) if eng is not None else []
    readout_rows = getattr(builder, "readout_rows", None)
    if not callable(readout_rows):
        return {"readouts": tuned} if tuned else {}
    owner = type(builder).__name__
    try:
        raw_rows = readout_rows()
        if not isinstance(raw_rows, (list, tuple)):
            _logger.debug(
                "readout_rows() for %r returned %s, not a list",
                owner,
                type(raw_rows).__name__,
            )
            return {}
        rows = [r for r in (_readout_row(raw, owner) for raw in raw_rows) if r]
    except Exception:
        _logger.debug("readout_rows() failed for %r", owner, exc_info=True)
        return {}
    rows += tuned
    return {"readouts": rows} if rows else {}


# AK#1727: the far-field metrics of a solve that just ran, handed to whoever
# asked for them. The compare table asks for a design's metrics right after the
# live row solved it, and a second engine for them filled Z a second time. A
# caller that wants the solve's metrics opens `capture_solved_metrics()` around
# `momwire_solve`; the solve then leaves a zero-argument callable in the box
# that computes, on demand, exactly what `far_field_metrics` would for the same
# request, off the solve's own state. A ContextVar rather than a parameter
# because `momwire_solve`'s signature is shared with every hand-built example
# (the tests' fakes take `(req, cancel=None)`), and the capture is the server's
# business, not theirs. Without the box open, nothing is kept.
_SOLVED_METRICS_SINK: ContextVar[list | None] = ContextVar(
    "_SOLVED_METRICS_SINK", default=None
)


@contextmanager
def capture_solved_metrics() -> Iterator[list]:
    """Collect the metrics thunk of each `momwire_solve` run inside the block
    (a list; normally one entry). See `_SOLVED_METRICS_SINK`."""
    box: list = []
    token = _SOLVED_METRICS_SINK.set(box)
    try:
        yield box
    finally:
        _SOLVED_METRICS_SINK.reset(token)


def _solved_thunk(build, meas_freq: float):
    """A solve's captured metrics thunk (`_SOLVED_METRICS_SINK`): called, the
    compare table's metrics; its ``gain`` builds the evaluator itself and
    ``freq`` is the frequency it was solved at, which a metric plot reads
    (AK#1828, ``/param_sweep`` with ``metric``)."""

    def thunk():
        return _metrics_from_gain(build(), meas_freq)

    thunk.gain = build
    thunk.freq = meas_freq
    return thunk


def _metrics_from_gain(gain, meas_freq: float) -> dict:
    """`far_field_metrics`' answer from a gain evaluator: the one place both
    the fresh path and a solve's captured state (AK#1727) produce it."""
    from antennaknobs.far_field import refined_pattern_metrics, ring_lobes

    metrics = refined_pattern_metrics(gain)
    # Every azimuth sharing the peak, for the 3-D max readout (AK#2094).
    metrics.update(ring_lobes(gain, metrics))
    metrics["measurement_freq_mhz"] = meas_freq
    return metrics


def _make_momwire_engine(req: dict, builder, cancel=None):
    # "bs2" is the default and the fallback for unknown/retired model
    # names (a stale client may still send "triangular"). A deprecated
    # spelling (`razor-2p`, momwire#2091) is read as the name it now is, so
    # it solves the same basis with the same binding.
    model = request_model(req)
    solver_cls = _MOMWIRE_MODELS.get(model, BSplineSolver)
    wire_radius = _slot_wire_radius(req)
    ground = _ground_for_engine(req)
    solver_kwargs = sanitize_model_options(req)
    # A roster entry's bound kwargs are applied AFTER the request's options and
    # win over them: `razor2p` must stay the two-point lane whatever a client
    # sends, or the name on the tab stops describing what ran.
    if model in _MOMWIRE_BOUND:
        solver_kwargs = dict(solver_kwargs or {})
        solver_kwargs.update(_MOMWIRE_BOUND[model])
    # Extended thin-wire kernel (issue #849): pulled out of model_options and
    # passed as the named constructor kwarg instead, so it reaches the engine
    # the same way whether hosted (filtered through _HOSTED_MODEL_OPTIONS
    # above) or local (model_options forwarded verbatim, sanitize_model_options
    # skips the whitelist). MomwireEngine folds either spelling identically,
    # but the named kwarg is the explicit, testable path.
    asked = None
    if solver_kwargs and "extended_kernel" in solver_kwargs:
        solver_kwargs = dict(solver_kwargs)
        asked = bool(solver_kwargs.pop("extended_kernel"))
    # AK#1891: a deck read as NEC-4 or NEC-5 solves with the extended kernel
    # by default. A request that does not say gets it, and so does one that
    # says on: the slot's toggle shows the default on, so "on" there is the
    # default, which falls back to the reduced kernel with an advisory where
    # the basis or the deck refuses it. Only an explicit off turns it off.
    # A NEC-2 deck's EK card is the same default here (AK#1893), where the
    # CLI takes it as a request (`cli.deck_extended_kernel_flag`): the slot's
    # toggle is the only way a web user can say otherwise, so it must be able
    # to turn the card's kernel off.
    by_deck = bool(
        getattr(builder, "file_extended_kernel_default", False)
        or getattr(builder, "file_extended_kernel", False)
    )
    extended_kernel = bool(asked) and not by_deck
    extended_kernel_default = by_deck and asked is not False
    # Rotational symmetry (momwire#1029 sector route), gated the same way on
    # BOTH paths — hosted (already whitelisted through _OPTION_SPECS above)
    # and local (model_options forwarded verbatim, sanitize_model_options
    # skips the whitelist). Popped and reinserted only when THIS resolved
    # backend's own `solve_strategy` axis declares "sector"
    # (`_offers_rotational_symmetry`, never a hand-kept name list), so:
    #   * an older momwire (the pointer today) never sees the kwarg at all —
    #     it is simply absent from `solver_kwargs`, never a literal None or
    #     False reaching a constructor that predates the parameter;
    #   * a backend whose class inherits BSplineSolver's constructor
    #     unchanged but declares a DIFFERENT solve_strategy (HMatrixSolver's
    #     ACA lane, ArrayBlockSolver's element-block lane) cannot be handed
    #     the flag through a hand-crafted LOCAL request either, even though
    #     the constructor would otherwise accept it silently.
    if solver_kwargs and "rotational_symmetry" in solver_kwargs:
        solver_kwargs = dict(solver_kwargs)
        wants_sector = bool(solver_kwargs.pop("rotational_symmetry"))
        backend_spec = _BACKENDS_BY_NAME.get(model)
        if (
            wants_sector
            and backend_spec is not None
            and _offers_rotational_symmetry(backend_spec)
        ):
            solver_kwargs["rotational_symmetry"] = True
    # The exact ring kernel (momwire#1408): pulled out and passed named, like
    # the extended kernel. MomwireEngine refuses "on"/"auto" by name where the
    # basis does not serve it, so a hand-made local request to another tab is
    # told no rather than silently ignored; absent, the engine runs "auto"
    # where it is served (the server owns the default).
    exact_kernel = None
    if solver_kwargs and "exact_kernel" in solver_kwargs:
        solver_kwargs = dict(solver_kwargs)
        exact_kernel = solver_kwargs.pop("exact_kernel")
    # Fill reuse (AK#2165): pulled out and passed named. On a backend that
    # does not offer it the request's value is dropped, as for the sector
    # route, so a hand-made local request to another tab changes nothing.
    pair_reuse = None
    if solver_kwargs and "pair_reuse" in solver_kwargs:
        solver_kwargs = dict(solver_kwargs)
        asked_reuse = solver_kwargs.pop("pair_reuse")
        backend_spec = _BACKENDS_BY_NAME.get(model)
        if backend_spec is not None and _offers_pair_reuse(backend_spec):
            pair_reuse = bool(asked_reuse)
    # momwire's pass-through features, the same way: dropped on a tab that
    # does not offer one, passed named where it does.
    features = {}
    for name in FEATURE_SWITCHES:
        if solver_kwargs and name in solver_kwargs:
            solver_kwargs = dict(solver_kwargs)
            asked = solver_kwargs.pop(name)
            backend_spec = _BACKENDS_BY_NAME.get(model)
            if backend_spec is not None and _offers_feature(backend_spec, name):
                features[name] = bool(asked)
    if _SWEPT_MEM_MB is not None and issubclass(solver_cls, BSplineSolver):
        # Deployment-owned memory policy (momwire >= 0.9): cap the batched
        # frequency sweep's transient memory per solve. Server-side value
        # OVERRIDES any client-sent model_options entry — on the shared
        # hosted instance the budget bounds concurrent sweeps the same way
        # the ANTENNAKNOBS_MAX_BASIS caps bound single solves. Sinusoidal
        # has no batched sweep path and no such kwarg, so it is skipped
        # (HMatrix/ArrayBlock are BSplineSolver subclasses and inherit it).
        solver_kwargs = dict(solver_kwargs or {})
        solver_kwargs["swept_mem_mb"] = _SWEPT_MEM_MB
    return MomwireEngine(
        builder,
        solver=solver_cls,
        wire_radius=wire_radius,
        solver_kwargs=solver_kwargs,
        ground=ground,
        extended_kernel=extended_kernel,
        extended_kernel_default=extended_kernel_default,
        exact_kernel=exact_kernel,
        pair_reuse=pair_reuse,
        features=features,
        cancel=cancel,
    )


def _make_pynec_engine(
    req: dict, builder, *, kind="pynec", engine_cls=None, ground_spec=None
):
    # PyNEC's fill reuse (pynec-accel 1.7.7), `pair_reuse`'s shape: passed
    # named where the installed PyNEC offers it, dropped otherwise. Absent,
    # the engine reads ANTENNAKNOBS_PYNEC_FILL_REUSE; an explicit off wins.
    # `kind` / `engine_cls` select the OpenNEC lane, which is this one on
    # another binding (`_make_opennec_engine`).
    fill_reuse = None
    opts = sanitize_model_options(req) or {}
    if "fill_reuse" in opts and _offers_fill_reuse(_BACKENDS_BY_NAME[kind]):
        fill_reuse = bool(opts["fill_reuse"])
    return (engine_cls or PyNECEngine)(
        builder,
        ground=(ground_spec or _pynec_ground_spec)(req),
        wire_radius=_slot_wire_radius(req),
        fill_reuse=fill_reuse,
    )


def _make_opennec_engine(req: dict, builder):
    """The PyNEC lane's engine on pyopennec's porty: same ground and radius
    (no fill-reuse option there, `_offers_fill_reuse`)."""
    return _make_pynec_engine(
        req,
        builder,
        kind="opennec",
        engine_cls=OpenNECEngine,
        ground_spec=_opennec_ground_spec,
    )


# ---------------------------------------------------------------------------
# Response packing
# ---------------------------------------------------------------------------


# Frontend Fresnel reflection treats this as the real part of the
# complex permittivity. For PEC the reflection coefficient ρ_h → −1 as
# eps_r → ∞; 1e10 is large enough to be numerically indistinguishable
# while staying away from float overflow. Matches momwire/web/server.py.
_PEC_GROUND_EPS_R = 1.0e10
_PEC_GROUND_SIGMA = 0.0


# --- AK's own solve advisory: the soil constants do not disperse (#1175) ---
#
# The #1144 channel carries `category` + `text` and says nothing about who
# raised it, so AK can put its own note on the same wire. This is the first
# one, and it is AK's rather than momwire's because the fact is about the
# APP's soil table, not about the solver: momwire is given two numbers and
# uses them correctly.
#
# WHY 14 MHz, and why the buried class only. Measured in #1175 against
# K6STI's Hagn/Messier frequency-dependent tables (GC 1.0), on this catalog's
# 48-radial screen, comparing the served single-valued "average" soil to the
# frequency-dependent value at each band:
#
#     1.8 MHz   5.9 %        14.2 MHz  17.7 %
#     7.1 MHz  10.4 %        28.5 MHz  31.9 %
#
# and on an ELEVATED deck (inv-vee, apex 7 m) the same comparison is 9.1 % at
# 7.1 MHz falling to 1.3 % at 28.5 — the opposite trend, because an antenna at
# fixed height gets electrically higher as frequency rises while a
# ground-mounted screen never does. So the advisory is gated on the geometry
# being buried AND the measurement frequency being where it matters; firing it
# on every deck would be the noise that #1144's ranking exists to prevent.
#
# Gated on `has_buried_wire` (a measurement of the geometry, z < 0) rather
# than on "ground-mounted" more loosely: buried is the class #1175 actually
# measured, and a contact-at-z=0 vertical is a different case nobody has
# quantified yet.
SOIL_DISPERSION_CATEGORY = "SoilConstantsSingleValued"
SOIL_DISPERSION_MHZ = 14.0
_SOIL_DISPERSION_TEXT = (
    "the soil constants are single-valued, and real soil disperses with "
    "frequency: in K6STI's Hagn/Messier tables (GC 1.0) pastoral \u03b5r falls "
    "33 \u2192 15 between 1.8 and 28.5 MHz while \u03c3 roughly doubles. This "
    "deck has conductors below the interface, where that matters most \u2014 "
    "measured on this catalog's 48-radial screen (antennaknobs#1175), the "
    'fixed "average" soil sits 17.7 % from the frequency-dependent value at '
    "14.2 MHz and 31.9 % at 28.5 MHz, against 5.9 % at 1.8 MHz. At "
    "{freq:.4g} MHz treat the impedance as INDICATIVE RATHER THAN PREDICTIVE. "
    "An elevated antenna is not affected the same way (1\u20133 % on the same "
    "comparison), because it gets electrically higher as frequency rises and a "
    "ground-mounted screen does not. Advisory only \u2014 nothing was refused "
    "and the solve used exactly the constants you set. See antennaknobs#1188."
)


def _soil_dispersion_advisory(req: Mapping, buried: bool, meas_freq: float):
    """AK's single-valued-soil note, or None (issue #1175, #1188).

    Silent unless all three hold: the deck has a buried conductor, the solve
    is over a FINITE ground (the note is meaningless over PEC or free space,
    where there are no soil constants), and the measurement frequency is at or
    above the band where #1175 measured the error passing ~15 %.
    """
    if not buried or not req.get("ground", False):
        return None
    if _ground_for_engine(req)[0] not in ("finite", "finite-fast"):
        return None
    if not (float(meas_freq) >= SOIL_DISPERSION_MHZ):
        return None
    return {
        "category": SOIL_DISPERSION_CATEGORY,
        "text": _SOIL_DISPERSION_TEXT.format(freq=float(meas_freq)),
    }


def _solver_advisories(eng) -> list:
    """The solver advisories one solve raised, for the response (issue #1144).

    Served on EVERY backend's response, `[]` where the engine has none, so the
    field's presence is not itself a signal the client has to branch on. PyNEC
    and NEC-5 are AK's own wrappers and raise no advisories of this kind; a
    missing key would make "this backend cannot say" and "this deck raised
    none" the same absence, which is the distinction #1103 exists to keep.

    ADVISORY, never error. Nothing was refused and nothing was remeshed — a
    deck momwire declines raises instead, and the request never gets here.
    """
    return list(getattr(eng, "advisories", ()) or ())


def fixed_frequency_advisories(builder, freqs_mhz) -> list:
    """AK#1681: ``[advisory]`` when `builder` is a NEC file design whose
    reactive ``NT`` cards were written for one frequency and ``freqs_mhz``
    leaves it, ``[]`` otherwise — catalog designs carry no parsed deck.
    `builder` may be the instance or the class (the sweep endpoint holds only
    the class)."""
    deck = getattr(builder, "file_deck_parsed", None)
    advise = getattr(deck, "fixed_frequency_advisory", None)
    if advise is None:
        return []
    note = advise(freqs_mhz)
    return [] if note is None else [note]


def _advisories_for(eng, req: Mapping, buried: bool, meas_freq: float) -> list:
    """The solver's advisories plus AK's own, in one list for the response.

    AK's go LAST: the solver knows things about this specific deck that AK
    does not, and #1144's ranking shows deck-conditional notes first.
    """
    out = _solver_advisories(eng)
    ak = _soil_dispersion_advisory(req, buried, meas_freq)
    if ak is not None:
        out.append(ak)
    out.extend(fixed_frequency_advisories(getattr(eng, "builder", None), [meas_freq]))
    # A self-tuning tuner that found no match (AK#1646, #1661): bypassed, and said.
    out.extend(tuner_advisories(eng))
    return out


def _momwire_ground_fields(eng, req: dict) -> dict:
    """Ground-describing response fields for a momwire solve.

    Ships the eps_r/sigma of the ground the engine actually solved over,
    exactly like the PyNEC branch: the server's far-field cut applies the
    PEC image + Fresnel with these, so finite grounds get their real
    constants while ground_model="pec" and free space keep the PEC
    placeholders (ρ→−1). A faceted terrain ships its crest medium there
    (what the impedance solve used) plus the packed facet model under
    `ground_terrain` for the per-direction cut physics.

    `ground_model_applied` is what the impedance solve actually used, for
    honest UI wording: "sommerfeld" (any momwire solver + "finite", momwire
    >= 0.8.0), "refl-coef" ("finite-fast"), "mininec" (the PEC image for the
    solve, the soil for the far field; AK#1655), "pec-image", "free" — or
    "terrain" (crest-medium Sommerfeld impedance + faceted far field)."""
    g = eng._ground
    if isinstance(g, tuple) and g[0] == "terrain":
        eps_r, sigma = g[1].crest_medium
        gt = _pack_terrain(g[1])
        marker = _terrain_marker(req)
        if marker:
            gt["marker"] = marker
        return {
            "ground_eps_r": eps_r,
            "ground_sigma": sigma,
            "ground_model_applied": "terrain",
            "ground_terrain": gt,
        }
    if isinstance(g, tuple) and len(g) == 3:
        eps_r, sigma = g[1], g[2]
    else:
        eps_r, sigma = _PEC_GROUND_EPS_R, _PEC_GROUND_SIGMA
    if g is None:
        applied = "free"
    elif g[0] == "mininec":
        # `_ground_model` is None here as it is for "pec": the solve saw only
        # the image. The label says which ground the pattern is over.
        applied = "mininec"
    else:
        applied = eng._ground_model or "pec-image"
    return {
        "ground_eps_r": eps_r,
        "ground_sigma": sigma,
        "ground_model_applied": applied,
    }


def _pack_wires(currents) -> list[dict]:
    return [
        {
            "label": f"wire{idx}",
            "knot_positions": w.knot_positions.tolist(),
            "knot_currents_re": w.knot_currents.real.tolist(),
            "knot_currents_im": w.knot_currents.imag.tolist(),
        }
        for idx, w in enumerate(currents)
    ]


# The "Current along wire" payload (AK#2467) is kept out of the solve
# response and served on request (`/current_along`). A caller that wants it
# opens `capture_current_along()` around `momwire_solve`, which then leaves
# the payload in the box, as `capture_solved_metrics` does its thunk; without
# the box open nothing is computed, so a sweep or optimizer solve pays
# nothing for it.
_CURRENT_ALONG_SINK: ContextVar[list | None] = ContextVar(
    "_CURRENT_ALONG_SINK", default=None
)


@contextmanager
def capture_current_along() -> Iterator[list]:
    """Collect the `current_along` payload of each `momwire_solve` run
    inside the block (normally one). See `_CURRENT_ALONG_SINK`."""
    box: list = []
    token = _CURRENT_ALONG_SINK.set(box)
    try:
        yield box
    finally:
        _CURRENT_ALONG_SINK.reset(token)


# Each design wire's solved segment count (AK#2472, `mesh_steps.
# solved_wire_segments`), for a density ladder's mesh-step labels. Like the
# currents, it is computed only for a caller that opened the box
# (`capture_wire_segments`), and never rides the response.
_WIRE_SEGMENTS_SINK: ContextVar[list | None] = ContextVar(
    "_WIRE_SEGMENTS_SINK", default=None
)


@contextmanager
def capture_wire_segments() -> Iterator[list]:
    """Collect each solve's per-wire solved counts inside the block
    (normally one solve): a list of `mesh_steps.WireCount`, or None for an
    engine that cannot say. See `_WIRE_SEGMENTS_SINK`."""
    box: list = []
    token = _WIRE_SEGMENTS_SINK.set(box)
    try:
        yield box
    finally:
        _WIRE_SEGMENTS_SINK.reset(token)


def _note_wire_segments(eng, builder) -> None:
    """Leave ``eng``'s per-wire solved counts in an open
    `capture_wire_segments` box. A label only: whatever goes wrong reading
    them is None there, never the solve's failure."""
    box = _WIRE_SEGMENTS_SINK.get()
    if box is None:
        return
    from antennaknobs.mesh_steps import solved_wire_segments

    try:
        box.append(solved_wire_segments(eng, builder))
    except Exception:
        _logger.warning("wire segments failed", exc_info=True)
        box.append(None)


#: Significant digits of the payload's floats: past what a chart can draw,
#: and the error it reads (a part in 10^5 at the finest) is the CLI's job,
#: which keeps full precision.
_CURRENT_ALONG_DIGITS = 6


def _sig(values) -> list[float]:
    return [float(f"{v:.{_CURRENT_ALONG_DIGITS}g}") for v in np.asarray(values).ravel()]


#: The most samples the "Current along wire" payload carries over all
#: wires' common grids (AK#2467): 256 per wire up to 16 wires, fewer per wire
#: past that, never under `_CURRENT_ALONG_MIN_POINTS`. Each rung's own knots
#: ride on top, as many as it has segments.
_CURRENT_ALONG_BUDGET = 4096
_CURRENT_ALONG_MIN_POINTS = 17


def _current_along(eng, builder) -> dict:
    """The solve's current along each DESIGN wire, as the "Current along
    wire" panel draws it (AK#2467; `current_convergence`): per wire its
    number, name, length, whether it is a loop, its junctions on s
    (``junctions_s``), and the samples, ``sample_arc`` (s in metres from the
    wire's start) with ``currents_re`` / ``currents_im`` in the wire's own
    direction and ``grid_index``, the sample each point of the common grid
    (``points`` uniform in s, ends included) reads; the ports on s, port 0
    first; port 0's current ``i_feed`` (None without a gap feed); the basis
    by its roster name, the segments solved, and ``staircase`` for the pulse
    basis, whose samples step at every knot. ``{"refused": why}`` when the
    currents cannot be put on the design's axis."""
    from antennaknobs import current_convergence as cc

    n_wires = max(1, len(cc.design_wires(eng._design_tups)))
    points = max(
        _CURRENT_ALONG_MIN_POINTS,
        min(cc.DEFAULT_POINTS, _CURRENT_ALONG_BUDGET // n_wires),
    )
    segments = sum(int(sum(e)) for e in eng._edge_segments)
    r = cc.read_rung(eng, builder, rung=0, n_achieved=segments, points=points)
    if isinstance(r, str):
        return {"refused": r}
    return {
        "basis": r.basis,
        "segments": segments,
        "staircase": r.staircase,
        "points": points,
        "wires": [
            {
                "number": w.number,
                "name": w.name,
                "length_m": w.length,
                "closed": w.closed,
                "junctions_s": _sig([u * w.length for u in w.junctions]),
                "sample_arc": _sig(c.u * w.length),
                "currents_re": _sig(c.current.real),
                "currents_im": _sig(c.current.imag),
                "grid_index": c.on_grid.tolist(),
            }
            for w, c in zip(r.wires, r.curves, strict=True)
        ],
        "ports": [
            {
                "name": p.name,
                "wire": p.wire,
                "s": _sig([p.u * r.wires[p.wire].length])[0],
            }
            for p in r.ports
        ],
        "i_feed": None if r.i_feed is None else _sig([r.i_feed.real, r.i_feed.imag]),
    }


def _pack_far_sources(sources) -> dict:
    """The far-field point sources `MomwireEngine.far_sources` answered, in
    the response (AK#2460). The full-body `/cuts` fallback re-sends the whole
    response, so the sources ride with it and a cut off a lost solve id reads
    what the live one read."""
    mid, dr, i_mid = sources
    return {
        "mid": mid.tolist(),
        "dr": dr.tolist(),
        "i_re": i_mid.real.tolist(),
        "i_im": i_mid.imag.tolist(),
    }


def _branch_ports(branch) -> tuple[str, ...]:
    """The port names a network branch joins: a two-port's ``a`` and ``b``,
    an admittance block's ``ports``. A one-port (``port``) joins nothing."""
    ports = getattr(branch, "ports", None)
    if isinstance(ports, (tuple, list)):
        return tuple(p for p in ports if isinstance(p, str))
    return tuple(
        p for p in (getattr(branch, "a", None), getattr(branch, "b", None)) if p
    )


def _driven_port_name(network) -> str | None:
    """The port the feed marker belongs at: the first source's port when it
    is on a wire, else the nearest wire port the network reaches from it
    through its multi-port branches (lines, transformers, admittance
    blocks). A deck that drives a virtual rig port through its coax and
    transformer is fed where the transformer meets the wire; without this
    the marker fell back to the first named wire, or with only vertex ports
    to the first wire's first knot -- the far end of an end-fed's radiator.
    None when no source; the source's own name when nothing is reached."""
    if network is None or not network.sources:
        return None
    start = network.sources[0].port
    physical = (PortOnWire, PortAtVertex, PortAtEnd)
    seen, frontier = {start}, [start]
    while frontier:
        nxt = []
        for name in frontier:
            if isinstance(network.ports.get(name), physical):
                return name
            for br in network.branches:
                joined = _branch_ports(br)
                if name in joined:
                    nxt += [p for p in joined if p not in seen]
                    seen.update(joined)
        frontier = nxt
    return start


def _primary_feed(engine):
    """(polyline_idx, arclength) of the driven feed, or None.

    MomwireEngine exposes `_feeds = [(polyline_idx, arclength, voltage)]`
    post-translator. For network-spec designs the geometry translator
    registers a feed for every named edge — including non-driven ports
    like trap stubs — so `_feeds[0]` is whichever named tuple appears
    first in `build_wires()`, not necessarily the driven feed. Look up
    the driven port's `_feeds` entry by index when a Network is present.
    """
    feeds = getattr(engine, "_feeds", None) or []
    feed_names = getattr(engine, "_feed_names", None) or []
    if not feeds:
        return None
    feed_idx = 0
    network = getattr(engine, "_network", None)
    if network is not None and network.sources:
        # The primary feed is the first Driven source's port, or for a
        # virtual one the wire port the network reaches from it
        # (`_driven_port_name`); a vertex port has no `_feeds` entry and
        # falls back to feeds[0] here (`_driven_vertex_knot` places it).
        driven_name = _driven_port_name(network)
        if driven_name in feed_names:
            feed_idx = feed_names.index(driven_name)
    pl_idx, arclen, _v = feeds[feed_idx]
    return int(pl_idx), float(arclen)


def _interp_polyline(knots, cum, arclen):
    """3D point at `arclen` along a polyline (knots + cumulative arclength)."""
    arclen = min(max(arclen, 0.0), float(cum[-1]))
    seg = int(np.searchsorted(cum, arclen, side="right")) - 1
    seg = min(max(seg, 0), len(knots) - 2)
    span = cum[seg + 1] - cum[seg]
    t = 0.0 if span <= 0 else (arclen - cum[seg]) / span
    return (knots[seg] + t * (knots[seg + 1] - knots[seg])).tolist()


def _feed_indices(engine, currents) -> tuple[int, int]:
    """Pick a (wire, knot) for the feed marker — the knot nearest the feed.

    Kept for the feed_knot_index the frontend uses to read feed current and
    split the current envelope. The visible marker dot uses `_feed_position`
    instead (exact, not snapped to a knot).
    """
    vertex = _driven_vertex_knot(engine, currents)
    if vertex is not None:
        return vertex
    pf = _primary_feed(engine)
    if pf is None:
        return 0, 0
    pl_idx, arclen = pf
    if pl_idx >= len(currents):
        return 0, 0
    knots = currents[pl_idx].knot_positions
    if knots.shape[0] < 2:
        return pl_idx, 0
    # Cumulative arclength along the polyline.
    deltas = np.linalg.norm(np.diff(knots, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(deltas)])
    j = int(np.argmin(np.abs(cum - arclen)))
    return pl_idx, j


def _position_at(currents, pl_idx, arclen):
    """Exact 3D point at `arclen` along polyline `pl_idx` of `currents`, or
    None. Shared by the primary-feed marker and the per-feed-port markers."""
    if pl_idx >= len(currents):
        return None
    knots = currents[pl_idx].knot_positions
    if knots.shape[0] < 2:
        return knots[0].tolist() if knots.shape[0] else None
    deltas = np.linalg.norm(np.diff(knots, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(deltas)])
    return _interp_polyline(knots, cum, arclen)


def _feed_position(engine, currents):
    """Exact 3D feed point for the primary feed — the physical location the
    solver actually feeds, independent of where segment knots fall. Avoids
    the half-segment marker shift from snapping to the nearest knot, which
    lands on an endpoint when the feed edge has no interior knot (e.g. a
    1-segment driven stub under odd-parity bases like sinusoidal/Bspline=2).
    """
    vertex = _vertex_feed_position(engine, currents)
    if vertex is not None:
        return vertex
    pf = _primary_feed(engine)
    if pf is None:
        return None
    return _position_at(currents, pf[0], pf[1])


def _vertex_port_knot(engine, currents, name):
    """``(polyline, knot)`` of the series node gap port `name` drives, or None
    when `name` is not a vertex port. A vertex port sits at a polyline END
    (momwire#305): an authored `PortAtVertex`, or a port the knot-family
    solvers feed at the knot a split wire's pieces share (AK#1519)."""
    vports = getattr(engine, "_vertex_ports", None) or []
    members = getattr(engine, "_vertex_port_members", None) or []
    for (port, _wire, _end), (pl_idx, end) in zip(vports, members, strict=True):
        if port == name and pl_idx < len(currents):
            n = currents[pl_idx].knot_positions.shape[0]
            if n:
                return pl_idx, (n - 1 if end == "end" else 0)
    return None


def _driven_vertex_knot(engine, currents):
    """`_vertex_port_knot` for the primary (first driven) source, or None."""
    network = getattr(engine, "_network", None)
    if network is None or not network.sources:
        return None
    return _vertex_port_knot(engine, currents, _driven_port_name(network))


def _vertex_feed_position(engine, currents):
    """The knot a `PortAtVertex` source drives, or None when the primary
    source is not a vertex port. A vertex port is a series node gap at a
    polyline END (momwire#305), with no `_feeds` arclength, so the momwire
    lane used to draw no marker for it (AC6LA, 2026-09-13)."""
    hit = _driven_vertex_knot(engine, currents)
    if hit is None:
        return None
    pl_idx, k = hit
    return currents[pl_idx].knot_positions[k].tolist()


def _declared_feed_ports(cls) -> list[str]:
    """Physical feed-port names a design declares in
    ``ui_params["feed_ports"]`` — the explicit, robust way to mark a multi-feed
    antenna whose drive is routed through ``build_network()`` (e.g. a lazy-H
    whose two element centres are fed in phase through a harness from one
    source). Topology is deliberately NOT inferred: a log-periodic feeds ~10
    chained elements from a single point, so "PortOnWire reachable from a
    source" would wrongly report ten feeds (issues #570 / #571). Empty when a
    design declares nothing — callers then keep the single-primary behaviour.
    """
    try:
        ui = dict(cls.default_params).get("ui_params", {})
        ports = ui.get("feed_ports")
        if isinstance(ports, (list, tuple)):
            return [str(p) for p in ports]
    except Exception:  # noqa: BLE001
        pass
    return []


def _source_drives(sources) -> list[tuple[complex, str]]:
    """The drive of each NEC5Engine source, in feed order, from the
    `(wire_index, ex_type, value, knot)` tuples `_sources` carries (issue
    #1342: the tuple grew a fourth field and one unpack did not follow), with
    its unit: `EX 4` is NEC-5's current source, in amps, and every other type
    is a voltage (AK#1657)."""
    return [(complex(entry[2]), "A" if entry[1] == 4 else "V") for entry in sources]


def _source_values(sources) -> list[complex]:
    """`_source_drives` without the units."""
    return [v for v, _ in _source_drives(sources)]


def _network_drive_values(eng) -> list[complex]:
    """Each network source's own drive, in source order, which is the order a
    network design reports its impedances in: a `Driven`'s volts, a
    `DrivenCurrent`'s amps. Empty for a design with no network.

    Read off the SOURCES, never off the engine's feed list. A network design
    answers one impedance per source, while momwire's `_feeds` holds every
    network PORT, loads included, each with a zero placeholder, because the
    network resolves the drive. AC6LA's `Cardioidmodnec5.nec` has two sources
    and four ports (feed1, load1, feed2, load2), and pairing the two raised
    `zip() argument 2 is longer than argument 1` on every built-in solver.
    """
    return [v for v, _ in _network_drives(eng)]


def _network_drives(eng) -> list[tuple[complex, str]]:
    """`_network_drive_values` with each drive's unit: a `DrivenCurrent`'s
    amps, a `Driven`'s volts (AK#1657)."""
    net = getattr(eng, "_network", None)
    if net is None:
        builder = getattr(eng, "builder", None)
        net = builder.build_network() if builder is not None else None
    if net is None:
        return []
    return [
        (complex(s.current), "A")
        if hasattr(s, "current")
        else (complex(s.voltage), "V")
        for s in net.sources
    ]


def _pack_feeds(zs, drives) -> list[dict]:
    """The response's per-feed rows: each impedance with its drive and the
    drive's unit, "V" or "A" (AK#1657), so the readout can print "1.414 A"
    where it used to print a bare phase after a bare index. A feed the lane
    has no drive for is padded with the canonical 1 V and NO unit, so the
    readout shows its phase alone rather than claim a unit it was not told.
    """
    drives = list(drives)
    drives += [(complex(1.0, 0.0), None)] * (len(zs) - len(drives))
    return [
        {
            "z_re": float(z.real),
            "z_im": float(z.imag),
            "v_re": float(complex(v).real),
            "v_im": float(complex(v).imag),
            "drive_unit": unit,
        }
        for z, (v, unit) in zip(zs, drives, strict=True)
    ]


class _SolveSeams(NamedTuple):
    """Everything that differs between the engine lanes in ONE web solve.

    `pynec_solve` and `nec5_solve` were ~90-line bodies that agreed line for
    line except in five places, and the cost of that was not the duplication —
    it was #1342, where the NEC-5 copy unpacked `_sources` as 3-tuples after
    the engine grew a fourth field, and every multi-feed design on that lane
    broke while the PyNEC copy stayed right. A field added to the response, or
    a bug fixed, had to be applied twice to be applied at all.

    So the body is one function and the differences are these five callables.
    Each is a genuine difference, not a knob:

    * `make_engine` — the engine, with the lane's own ground-spec mapping.
    * `run` — PyNEC answers `impedance()` then `current_distribution()` (and
      the SECOND call is what stamps the `_excited_*` attributes, so the order
      is load-bearing); NEC-5 answers both from ONE subprocess run through
      `solve_snapshot`, because a web solve must not spawn two.
    * `ground_constants` — the eps_r/sigma shipped for the frontend's Fresnel
      cut. The two rules genuinely differ: PyNEC ships the constants of any
      tuple ground, NEC-5 only of a `finite` one. The difference is
      unreachable today (NEC-5 refuses `finite-fast`) and is preserved anyway,
      because a shared body must not quietly change a lane it is only moving.
    * `ground_applied` — the label each lane puts on the ground it solved.
    * `feed_drives` — the per-feed drive value and its unit ("V" / "A"):
      PyNEC's `excitation_pairs` 3-tuples, NEC-5's `_sources` 4-tuples. THE
      #1342 SEAM. The unit comes from the same branch as the value, so the
      readout can never label one lane's volts as another's amps (AK#1657).
    """

    make_engine: Callable
    run: Callable
    ground_constants: Callable
    ground_applied: Callable
    feed_drives: Callable


def _pynec_ground_constants(eng):
    """Any tuple ground ships its own constants; PEC and free space ship the
    placeholders (rho -> -1)."""
    if isinstance(eng.ground, tuple):
        return eng.ground[1], eng.ground[2]
    return _PEC_GROUND_EPS_R, _PEC_GROUND_SIGMA


def _nec5_ground_constants(eng):
    """`finite` and `mininec` — NEC-5's IPERF 0 is full Sommerfeld and it has
    no reflection-coefficient option, so `finite-fast` never reaches a solve.
    The MININEC-type ground (AK#1655) ships its soil: the currents are PEC's,
    and the soil is what the pattern reflects off."""
    if isinstance(eng.ground, tuple) and eng.ground[0] in ("finite", "mininec"):
        return eng.ground[1], eng.ground[2]
    return _PEC_GROUND_EPS_R, _PEC_GROUND_SIGMA


_PYNEC_SEAMS = _SolveSeams(
    make_engine=_make_pynec_engine,
    # impedance() first, then current_distribution() — which is what sets
    # `_excited_efficiency` / `_excited_p_in`, read further down the body.
    run=lambda eng: (eng.impedance(), eng.current_distribution()),
    ground_constants=_pynec_ground_constants,
    ground_applied=_pynec_ground_applied,
    # The multiport route stamps no excitation pairs, so its drives come from
    # the network's own sources rather than a padded 1 V.
    feed_drives=lambda eng: (
        [(v, "V") for _t, _s, v in (eng.excitation_pairs or [])] or _network_drives(eng)
    ),
)


# OpenNEC: the PyNEC seams with the engine swapped. OpenNECEngine keeps
# PyNECEngine's model and readings, so PyNEC's run, ground constants and drives.
_OPENNEC_SEAMS = _PYNEC_SEAMS._replace(make_engine=_make_opennec_engine)


# The catalog export writes two mesh rungs and two grounds and names them in the
# deck's header. The download reuses those words so that a download at a catalog
# point is byte-equal to the file the corpus tool's zip ships (#1389); off the
# grid it says what is true instead of pretending to be a rung.
_CATALOG_RUNGS = {1: "default", 2: "refined"}


def _catalog_rung(cls, builder) -> str:
    """The header's word for this mesh density."""
    base = (getattr(cls, "default_params", None) or {}).get("nominal_nsegs")
    if base is None:
        base = getattr(type(builder), "nominal_nsegs", None)
    n = getattr(builder, "nominal_nsegs", None)
    if not base or not n:
        return "default"
    if n % base == 0 and (word := _CATALOG_RUNGS.get(n // base)):
        return word
    return f"{n}-per-wire"


def _catalog_ground_name(ground) -> str:
    """The header's word for this ground."""
    if ground is None or ground == "free":
        return "free"
    if ground == "pec":
        return "pec"
    if isinstance(ground, tuple) and len(ground) == 3:
        if (ground[1], ground[2]) == (13.0, 0.005) and ground[0] == "finite":
            return "somm13"  # the catalog's own soil, so the words match
        return f"{ground[0]}-{ground[1]:g}-{ground[2]:g}"
    return "free"


def _make_nec2_engine(req: dict, builder):
    """A NEC-2 binary over the SAME ground spec PyNEC gets: this is NEC-2, so
    every ground PyNEC's mapping produces is one it can express."""
    return NEC2Engine(
        builder, ground=_pynec_ground_spec(req), wire_radius=_slot_wire_radius(req)
    )


_NEC2_SEAMS = _SolveSeams(
    make_engine=_make_nec2_engine,
    # One subprocess for impedances, currents AND the power budget. Unlike
    # PyNEC's pair of calls this cannot be two runs: each is a process launch.
    run=lambda eng: eng.solve_snapshot()[:2],
    # PyNEC's rule, because the dialect is PyNEC's: a NEC-2 expresses every
    # ground the mapping produces, `finite-fast` included.
    ground_constants=_pynec_ground_constants,
    ground_applied=_pynec_ground_applied,
    # From the printout's own VOLTAGE columns, stamped by `solve_snapshot`:
    # this engine has no resolved-feed list to read (`export_nec` builds and
    # discards the PyNECEngine that resolves them), and the report is what the
    # binary was actually driven with. On the multiport-Y route (AK#1678) the
    # snapshot stamps the network's own sources instead, since its decks are
    # driven at the resolved port voltages, which nobody authored.
    feed_drives=lambda eng: list(
        zip(
            getattr(eng, "_excited_feed_values", None) or [],
            getattr(eng, "_excited_feed_units", None) or [],
            strict=True,
        )
    ),
)


def _nec42_sommerfeld(req: dict) -> int:
    """The GN card type (2 or 3) this request's NEC-4.2 slot asks for.

    The slot's `model_options["sommerfeld"]` wins, then `[engines]
    nec42_sommerfeld`, then 2. Validated here rather than left to the hosted
    sanitiser, which a local install skips: a value that is not one of the two
    menu words must refuse by name, not fall through to GN 2 and report a
    number for a ground nobody chose.
    """
    opts = sanitize_model_options(req) or {}
    word = opts.get("sommerfeld")
    if word is None:
        from antennaknobs.settings_file import nec42_sommerfeld

        return nec42_sommerfeld() or 2
    if word not in _SOMMERFELD_CHOICES:
        raise ValueError(
            f"model_options.sommerfeld must be one of {list(_SOMMERFELD_CHOICES)}"
        )
    return _SOMMERFELD_CHOICES.index(word) + 2


def _make_nec42_engine(req: dict, builder):
    """A NEC-4.2 binary over PyNEC's ground spec, as NEC-2 gets it: the
    dialect is NEC-2's (AK#1603). The MININEC-type ground refuses in the
    engine, by name. The GN card type is the slot's own option
    (`_nec42_sommerfeld`)."""
    return NEC42Engine(
        builder,
        ground=_pynec_ground_spec(req),
        wire_radius=_slot_wire_radius(req),
        sommerfeld=_nec42_sommerfeld(req),
    )


# NEC-2's seams with NEC-4.2's factory: the solve body, the budget and the
# feed drives are the inherited `NEC2Engine` surface.
_NEC42_SEAMS = _NEC2_SEAMS._replace(make_engine=_make_nec42_engine)


_NEC5_SEAMS = _SolveSeams(
    make_engine=_make_nec5_engine,
    # One subprocess run for impedances, currents and the power budget. The
    # budget is dropped here and re-read off the engine by `_budget_rows`,
    # which is where every lane gets it.
    run=lambda eng: eng.solve_snapshot()[:2],
    ground_constants=_nec5_ground_constants,
    ground_applied=_nec5_ground_applied,
    # The multiport route (#1280) carries no `_sources`; see the PyNEC seam.
    feed_drives=lambda eng: _source_drives(eng._sources) or _network_drives(eng),
)


# The card-deck engine lanes by request `solver` name, for the pattern metrics
# a cell's own engine reads (`engine_metrics`, AK#1894).
_SEAMS_BY_SOLVER = {
    "pynec": _PYNEC_SEAMS,
    "opennec": _OPENNEC_SEAMS,
    "nec5": _NEC5_SEAMS,
    "nec2": _NEC2_SEAMS,
    "nec42": _NEC42_SEAMS,
}


def _feed_positions(engine, currents, multi_feed=False):
    """One marker per feed (issue #571), each ``{"name", "position": [x,y,z]}``.

    Gated by the resolved ``multi_feed`` flag so markers and the flag always
    agree — a design that overrides ``multi_feed=False`` (e.g. a common-feed
    antenna modelled with several driven gaps) shows a single marker.

    When multi-feed:
    * ``build_network()`` designs → the explicitly declared ``feed_ports``
      (topology is not trusted — see ``_declared_feed_ports``);
    * inline-``ex`` designs → every driven ``_feeds`` entry.

    Otherwise a single primary-feed marker, so single-feed designs and
    ``multi_feed=False`` overrides are unchanged."""
    if multi_feed:
        feeds = getattr(engine, "_feeds", None) or []
        feed_names = getattr(engine, "_feed_names", None) or []
        builder = getattr(engine, "builder", None)
        net = None
        if builder is not None and hasattr(builder, "build_network"):
            try:
                net = builder.build_network()
            except Exception:  # noqa: BLE001
                net = None
        out = []
        if net is not None:
            name_to_idx = {n: i for i, n in enumerate(feed_names) if n}
            for nm in _declared_feed_ports(type(builder)):
                idx = name_to_idx.get(nm)
                if idx is not None and idx < len(feeds):
                    pos = _position_at(currents, feeds[idx][0], feeds[idx][1])
                    if pos is not None:
                        out.append({"name": nm, "position": pos})
                elif (hit := _vertex_port_knot(engine, currents, nm)) is not None:
                    knot = currents[hit[0]].knot_positions[hit[1]]
                    out.append({"name": nm, "position": knot.tolist()})
        elif len(feeds) > 1:
            for i, feed in enumerate(feeds):
                pos = _position_at(currents, feed[0], feed[1])
                if pos is not None:
                    nm = (
                        feed_names[i]
                        if i < len(feed_names) and feed_names[i]
                        else f"feed {i}"
                    )
                    out.append({"name": nm, "position": pos})
        if out:
            return out
    pos = _feed_position(engine, currents)
    return [{"name": "feed", "position": pos}] if pos is not None else []


def _pynec_driven(builder):
    """(port name, wire name, at, network) for the driven port on the engine
    lanes, or all None but the network for a legacy `ev` design.

    A gap port may name another wire and a position on it (AK#1469), so the
    build_wires() tuple that carries it is found by its WIRE. Every other port
    is found by its own name, at the middle, as before.

    The port is `_driven_port_name`'s, as on the momwire lane: a source on a
    virtual rig port reaches the antenna through its coax, so the marker
    belongs at the first wire port the network reaches. Reading the source's
    own port named a wire that does not exist, and the marker fell to the
    first wire's first knot, a dipole's tip (AC6LA's 14 MHz dipole on 10 m
    of RG-8X, on NEC-5)."""
    net = builder.build_network() if hasattr(builder, "build_network") else None
    if net is None or not net.sources:
        return None, None, None, net
    port_name = _driven_port_name(net)
    port = net.ports.get(port_name)
    if isinstance(port, PortOnWire):
        return port_name, port_wire(port), port_at(port), net
    return port_name, port_name, None, net


def _pynec_feed_indices(builder, currents) -> tuple[int, int]:
    """PyNECEngine returns one WireCurrents per build_wires() tuple in
    the same order, so the feed wire index is the position of the tuple
    that carries the driven port. Place the marker on the knot nearest the
    port's position, the centre knot when it names none: close enough to
    NEC's per-segment feed for a UI dot.

    Network-spec designs route excitation through build_network() rather
    than the per-tuple `ev` field. Network-spec named tuples include
    non-driven ports (trap stubs, TL endpoints), so we look up the driven
    port's wire and pick the tuple that matches.
    """
    tuples = list(builder.build_wires())
    driven_name, driven_wire, at, _net = _pynec_driven(builder)
    for i, t in enumerate(tuples):
        ev = t[3]
        name = t[4] if len(t) >= 5 else None
        # Network-spec path: only the named tuple carrying the Driven port.
        # Legacy path (no network): first `ev` is the feed.
        if driven_name is not None:
            if name != driven_wire:
                continue
        elif ev is None:
            continue
        if i >= len(currents):
            return 0, 0
        k = currents[i].knot_positions.shape[0]
        if at is None:
            return i, k // 2
        return i, min(max(int(round(at * (k - 1))), 0), max(k - 1, 0))
    return 0, 0


def _pynec_feed_position(builder, currents):
    """Exact 3D feed point on the engine lanes (PyNEC, NEC-2, NEC-5).

    A `PortAtVertex` source sits on its knot: the named piece's authored end.
    A gap port sits at its position along its wire (AK#1469), and at the fed
    wire's physical MIDDLE when it names none. NEC-2 feeds the middle
    segment's centre on an odd count and NEC-5 the centre knot on an even
    count, and both ARE that point. Reading the middle segment's centre
    instead put an even-count (NEC-5) marker half a segment off, and a
    vertex source's marker on the middle of its piece (AC6LA, 2026-09-13).
    Mirrors `_pynec_feed_indices`' driven-tuple selection.
    """
    tuples = list(builder.build_wires())
    driven_name, driven_wire, at, net = _pynec_driven(builder)
    for i, t in enumerate(tuples):
        ev = t[3]
        name = t[4] if len(t) >= 5 else None
        if driven_name is not None:
            if name != driven_wire:
                continue
        elif ev is None:
            continue
        if i >= len(currents):
            return None
        knots = currents[i].knot_positions
        if knots.shape[0] == 0:
            return None
        port = net.ports.get(driven_name) if driven_name is not None else None
        if isinstance(port, PortAtVertex):
            return (knots[0] if port.end == "p0" else knots[-1]).tolist()
        if at is None:
            return (0.5 * (knots[0] + knots[-1])).tolist()
        return (knots[0] + at * (knots[-1] - knots[0])).tolist()
    return None


def _pynec_feed_positions(builder, currents, multi_feed=False):
    """PyNEC analogue of `_feed_positions` (issue #571), gated by multi_feed:
    build_network() designs → declared feed ports (matched to their
    build_wires() tuple by wire); inline-`ex` designs → each `ev`-driven tuple.
    Each marker sits at its port's position, the wire's centre when it names
    none. Falls back to the single primary."""
    out = []
    if multi_feed:
        tuples = list(builder.build_wires())
        net = builder.build_network() if hasattr(builder, "build_network") else None

        def point(i, at=None):
            knots = currents[i].knot_positions
            if not knots.shape[0]:
                return None
            if at is None:
                return (0.5 * (knots[0] + knots[-1])).tolist()
            return (knots[0] + at * (knots[-1] - knots[0])).tolist()

        if net is not None:
            by_name = {t[4]: i for i, t in enumerate(tuples) if len(t) >= 5 and t[4]}
            for nm in _declared_feed_ports(type(builder)):
                port = net.ports.get(nm)
                wire, at = (
                    (port_wire(port), port_at(port))
                    if isinstance(port, PortOnWire)
                    else (nm, None)
                )
                i = by_name.get(wire)
                if i is not None and i < len(currents) and point(i, at) is not None:
                    out.append({"name": nm, "position": point(i, at)})
        else:
            for i, t in enumerate(tuples):
                if (t[3] if len(t) > 3 else None) is None or i >= len(currents):
                    continue
                if point(i) is not None:
                    nm = t[4] if len(t) >= 5 and t[4] else f"feed {len(out)}"
                    out.append({"name": nm, "position": point(i)})
    if out:
        return out
    pos = _pynec_feed_position(builder, currents)
    return [{"name": "feed", "position": pos}] if pos is not None else []


# ---------------------------------------------------------------------------
# Example factory
# ---------------------------------------------------------------------------


def _discover_variants(cls) -> tuple[str, ...]:
    """Names of every class-level `<name>_params` attribute (the variant
    convention used across the design library — e.g. `default_params`,
    `opt_params`, `z50_params`). The
    returned list is suitable for a UI selector; the bare names (no
    `_params` suffix) are what the frontend sends back in the request.

    `default` is always first if present, so the UI lists it as the
    canonical starting point regardless of class attribute order.
    """
    suffix = "_params"
    found: list[str] = []
    for attr in dir(cls):
        if not attr.endswith(suffix) or attr.startswith("_"):
            continue
        v = getattr(cls, attr, None)
        # MappingProxyType / dict only — skip e.g. a method that happens
        # to end in _params.
        if not hasattr(v, "keys"):
            continue
        name = attr[: -len(suffix)]
        if name:
            found.append(name)
    # `default` first, rest in stable (alphabetical) order.
    found.sort(key=lambda n: (n != "default", n))
    return tuple(found)


def _serialize_param_values(params: dict) -> dict:
    """JSON-encode a params dict for shipping to the frontend.

    Complex values become {"re": ..., "im": ...} (matches the same
    shape `_rehydrate_param` accepts on the way back). Bool/int/float
    pass through. Anything exotic (None, strings that aren't enum
    options, etc.) passes through too — the frontend just ignores
    keys it doesn't have sliders for.
    """
    out: dict = {}
    for k, v in params.items():
        if isinstance(v, complex):
            out[k] = {"re": float(v.real), "im": float(v.imag)}
        else:
            out[k] = v
    return out


def _variant_params(cls, variant: str | None) -> dict:
    """Return the seed params dict for the named variant, overlaid on
    `default_params` (see `resolve_variant_params`). A variant need only
    list the keys it overrides — including nested `ui_params` hints, which
    deep-merge — and missing keys come from `default_params`. Falls back to
    `default_params` when variant is None, "default", or doesn't resolve to
    an attribute (stale frontend, unknown name)."""
    return resolve_variant_params(cls, variant)


def _ui_medium(default_params: dict):
    """`ui_params["ground_medium"]` as {"eps_r": float, "sigma": float}, or
    None when absent or malformed (a file design's GN medium, AK#1432)."""
    ui = default_params.get("ui_params") or {}
    m = ui.get("ground_medium")
    if not isinstance(m, dict):
        return None
    try:
        return {"eps_r": float(m["eps_r"]), "sigma": float(m["sigma"])}
    except (KeyError, TypeError, ValueError):
        return None


def _ui_sweep_range(default_params: dict) -> dict | None:
    """`ui_params["sweep_range"]` normalised (AK#1682), or None when absent
    or malformed: `frequency_range.normalise_sweep_range` in its wire shape,
    {"lo", "hi", "spacing", "source"} plus whichever ONE density survives
    ("step" on a lin range, else "points"). `source` is "file" for a file
    design's own range and "design" otherwise."""
    from ..frequency_range import normalise_sweep_range

    ui = default_params.get("ui_params") or {}
    r = normalise_sweep_range(ui.get("sweep_range"))
    return None if r is None else r.as_spec()


def _served_sweep_range(default_params: dict) -> dict | None:
    """What /examples serves as `sweep_range`: the range the design states
    outright (`frequency_range.declared`: its own sweep_range, else its
    meas_freq_range), so the frontend ranks a session edit above it and its
    band policy below it, and never re-derives the design's own rungs."""
    from ..frequency_range import declared

    r = declared(default_params)
    return None if r is None else r.as_spec()


def request_z0(req: dict, design_z0: float) -> float:
    """The reference impedance a request is measured against (AK#1735).

    The request's `z0_ohms` when it carries one, else the design's own
    `target_z0` hint. It is a reference, not physics: it moves the SWR, the
    Smith chart's centre and what a `match_z0` objective drives toward, never
    the impedance. Every response echoes the value used here as `z0_ohms`, and
    the design's own as `design_z0_ohms`, so the client can tell an override
    from the design's value. An override that is not a positive, finite number
    is refused by name rather than falling back silently.
    """
    raw = req.get("z0_ohms")
    if raw is None:
        return float(design_z0)
    if isinstance(raw, bool):
        raise ValueError(f"z0_ohms must be a number (got {raw!r})")
    return _positive_finite("z0_ohms", raw)


def _note_lists(default_params: dict, notes) -> tuple:
    """The ``ui_params["note_lists"]`` entries whose list the note carries
    as written (AK#2291): ``{"lead", "items"}``. One the note does not
    contain verbatim is not served, so the panel never folds text it cannot
    find, and shows the note whole instead."""
    raw = _ui_scalar(default_params, "note_lists", ())
    if not notes or not isinstance(raw, (list, tuple)):
        return ()
    out = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        lead, items = entry.get("lead"), [str(i) for i in entry.get("items") or ()]
        if lead and items and f"{lead}: {'; '.join(items)}" in str(notes):
            out.append({"lead": str(lead), "items": items})
    return tuple(out)


def _ui_scalar(default_params: dict, key: str, default):
    ui = default_params.get("ui_params") or {}
    if key in ui and not isinstance(ui[key], dict):
        return ui[key]
    return default


_ARRAY_BASES = (
    Array1x2Builder,
    Array2x2Builder,
    Array1x4Builder,
    Array1x4GroupedBuilder,
    Array2x4Builder,
)


def _auto_target_z0(cls) -> float:
    """Default reference impedance for the SWR readout.

    Array designs scale 50 Ω by the element count (1×2 → 100, 2×2 → 200,
    2×4 → 400, ...) — the convention that each branch in the splitter
    sees 50 Ω after the chain of impedance transformers, so the
    combined driving point lands at N × 50.

    Everything else defaults to 50 Ω. Designs that violate either
    convention (turnstiles with per-port 50 Ω matching, designs tuned
    to 75 Ω, etc.) override via `ui_params["target_z0"]`.
    """
    if not issubclass(cls, _ARRAY_BASES):
        return 50.0
    try:
        b = cls()
        n_feeds = sum(1 for t in b.build_wires() if as_wire(t).ex is not None)
    except Exception:  # noqa: BLE001 — a design that will not construct gets the 50 ohm default; the real solve reports the failure
        return 50.0
    return 50.0 * max(1, n_feeds)


def _auto_multi_feed(cls) -> bool:
    """Detect whether the design has more than one feed.

    Two conventions, two signals (issue #570):

    * Inline-``ex`` designs: >1 wire carries an ``ex`` excitation in
      ``build_wires()`` — each is an independently driven feed.
    * ``build_network()`` designs: excitation comes from ``Driven`` sources,
      not the ``ex`` field, so the inline count is always 0. A network design
      is multi-feed when it has **>1 source** (=> >1 driving-point impedance in
      the per-feed table) or it explicitly declares **>1 physical feed port**
      via ``ui_params["feed_ports"]`` (a harness/split feed driven in phase
      from one source — one driving-point impedance but two feedpoints on the
      structure). Reachability over the branch graph is deliberately NOT used:
      it cannot tell a harness-split lazy-H from a log-periodic's chained
      feeder (see ``_declared_feed_ports``).

    When multi_feed is True the response shape switches to include a `feeds`
    array (per-port Z + V) and the frontend renders the per-feed table.
    Designs can still force the flag via ``ui_params["multi_feed"]``.
    """
    try:
        b = cls()
        net = b.build_network() if hasattr(b, "build_network") else None
        if net is not None:
            return len(net.sources) > 1 or len(_declared_feed_ports(cls)) > 1
        n_feeds = sum(1 for t in b.build_wires() if as_wire(t).ex is not None)
    except Exception:  # noqa: BLE001
        return False
    return n_feeds > 1


def _auto_default_view(cls) -> str:
    """Pick a default view from the spans of the antenna's wires.

    Rule: if the wires' spans don't fit cleanly into a 2D plane — the
    smallest span is at least 1/5 of the largest (min/max >= 0.2) —
    default to `iso`. That covers helices, turnstiles, quads and other
    genuinely 3D shapes where any single 2D projection hides geometry.

    Otherwise fall back to the 2D rule: if x_span is small (the antenna
    lies in the y-z plane — typical for dipoles, V's, loops, fan/bowtie
    variants), default to `yz`. Otherwise return the plane of the two
    largest spans (xy / yz / xz). The 0.5 m threshold catches feed-gap
    micro-offsets like fan_dipole's 0.22 m without flipping to xy.

    Hand-overridden via ui_params['default_view']; designs whose axis
    layout doesn't match this rule supply the explicit value.
    """
    try:
        b = cls()
        pts = []
        for t in b.build_wires():
            w = as_wire(t)
            pts.append(w.p0)
            pts.append(w.p1)
        a = np.asarray(pts, dtype=float)
    except Exception:  # noqa: BLE001 — the derived view is a hint, not a contract; 'xy' is the safe default
        return "xy"
    sx = float(a[:, 0].max() - a[:, 0].min())
    sy = float(a[:, 1].max() - a[:, 1].min())
    sz = float(a[:, 2].max() - a[:, 2].min())
    ordered_spans = sorted([sx, sy, sz])
    if ordered_spans[2] > 0 and ordered_spans[0] / ordered_spans[2] >= 0.2:
        return "iso"
    if sx < 0.5:
        return "yz"
    spans = sorted([("x", sx), ("y", sy), ("z", sz)], key=lambda t: t[1], reverse=True)
    return "".join(sorted(s[0] for s in spans[:2]))


# Above this estimated b-spline basis count, a dense (or compressed) b-spline
# solve is minutes-per-knob-drag and the UI recommends the sinusoidal solver
# instead. Dense at 3,000 bases is a ~140 MB Z and ~10 s on a 4-core dev box —
# already past interactive; the whip benchmark sits at ~12,700.
_SINUSOIDAL_RECOMMEND_MIN_BASIS = 3000

# Backends that implement junction-node ports, in preference order — the
# allowlist a `PortAtEnd` design is restricted to. `bs2` stays FIRST
# because `_required_backends()[0]` becomes the design's default backend and
# the dense mixed-potential solver is the reference implementation for these
# ports. `sg` joined in momwire#182 M5b: it holds the node's
# lumped charge outside the reaction integral and reproduces the B-spline port
# network entrywise to 3.4e-5 / 3.9e-6, which is what "widening this tuple"
# was waiting for. Caveat carried by the solver's own hard error, not by this
# list: its junction ports run in free space and over a PEC ground
# (momwire#191 removed the node-charge PEC image) but refuse FINITE grounds —
# the reflection-coefficient and Sommerfeld images of a point charge are not
# point charges — and reject mixed per-wire radii.
#
# `hmatrix` and `arrayblock` joined in #1152, MEASURED rather than inferred.
# They were excluded on a docstring that said they "raise
# NotImplementedError"; momwire declares both as serving `junction_ports`, and
# on `wire.sterba_bl` (16 `PortAtEnd` ports) both solve and land beside the
# dense parent:
#
#     bs2              672.969912318 + 386.605011472j   (reference)
#     sg  672.892988555 + 386.842431879j   rel 3.2e-4
#     hmatrix              672.965974382 + 386.610573299j   rel 8.8e-6
#     arrayblock           673.035994564 + 386.591938736j   rel 8.7e-5
#
# THE ALREADY-ALLOWED MEMBER IS THE LOOSEST. `sg` sits at
# 3.2e-4, an order beyond either accelerator, so the bar this list actually
# applies today admits both — refusing them while allowing it was the
# inconsistency, not a standard they failed.
#
# The residual is ACA/GMRES tolerance and nothing structural, which was
# checked rather than assumed: tightening `aca_tol`/`solve_tol` walks it
# monotonically to machine precision (hmatrix 8.8e-6 -> 2.1e-11 -> 2.9e-13,
# arrayblock 8.7e-5 -> 4.7e-10 -> 1.4e-13), so the port columns are being
# assembled right and only the iterative closure differs. On an easy deck the
# same three agree to 3.1e-14 — the deviation here is the deck's size and
# conditioning showing through the approximation, not the ports.
_JUNCTION_PORT_BACKENDS = ("bs2", "sg", "hmatrix", "arrayblock")

# Backends that implement the SERIES vertex port (`PortAtVertex`, issue
# #898 / momwire#305's node gaps) — a wider list than the junction-port
# one: the iterative HMatrix/ArrayBlock solvers serve node gaps through
# the same dense port columns (Y) and, since momwire 0.28.1, drive them
# on the accelerated impedance route too; node gaps also run over EVERY
# ground model on both dense families (they ride the ordinary span — no
# node-charge machinery, so none of the junction-port ground caveats).
# `bs2` stays first for the same default-backend reason as above.
# `nec5` serves the port NATIVELY (EX at the shared knot, #898 piece 3);
# its tab exists only when the serving box resolves $NEC5_EXE, and an
# allowlist entry for an absent backend is simply not a tab — so listing
# it here enables the tab exactly where the engine exists.
_VERTEX_PORT_BACKENDS = (
    "bs2",
    "sg",
    "hmatrix",
    "arrayblock",
    "nec5",
)

# Backends whose row SERVES node gaps and which are deliberately not offered
# above (antennaknobs#1264). This exists so the gap between "what momwire can
# do" and "what this app offers" is a NAMED, countable set rather than a
# silent difference between two tuples — `test_node_gaps_refusal_1264.py`
# requires `serving - allowlist` to equal exactly this, in both directions, so
# a backend cannot fall out of the tab list unremarked and cannot sit here
# after its row changes.
#
# `razor2p`: `RazorSolver` has served `node_gaps` since momwire#603 and
# solves `dipoles.invvee_apex` through this engine today (54.07 - 15.18j
# against sinusoidal-Galerkin's 54.52 - 12.18j — R within 0.8 %, X within its
# own first-order-in-the-mesh advisory). It is withheld only because nobody
# has driven the razor node-gap path across the catalog, and turning on a tab
# is a product call rather than a lint fix. Widening this is one line plus
# that verification.
_VERTEX_PORT_WITHHELD = ("razor2p",)


# Backend restriction copy, server-side (antennaknobs#1006 G2-5). It lived in
# the frontend as `RESTRICTED_BACKEND_REASON`, whose own comment said to
# broaden it "if _required_backends ever grows another cause" — G2-5 is that
# cause, and a reason served beside the restriction is what lets the gate stop
# carrying one hardcoded sentence for every cause. momwire's own prose is used
# for the axis COUPLINGS; this cause is antennaknobs' own restriction, so the
# sentence is antennaknobs'.
# ONE REASON PER CAUSE, and there are two — which is the bug retiring the
# frontend constant fixes rather than merely tidies. `RESTRICTED_BACKEND_REASON`
# says "only the B-spline and sinusoidal-Galerkin solvers implement them", and
# that is already FALSE for a vertex-port design: `dipoles.invvee_apex` allows
# five backends including NEC-5. The frontend comment asked for broadening "if
# _required_backends ever grows another cause"; it grew one at issue #898 and
# the copy did not follow.
_RESTRICTION_REASONS = {
    "junction_ports": (
        "This design attaches network elements at conductor ends "
        "(junction-node ports) — the dense and accelerated momwire solvers "
        "serve them, but the point-matched sinusoidal and razor solvers do "
        "not, and NEC-2 has no equivalent card."
    ),
    # THIRD SPELLING OF THIS SENTENCE, and the second one that was false
    # (antennaknobs#1264). The comment above records the frontend constant
    # being wrong for a vertex-port design; its replacement then said the
    # point-matched sinusoidal AND RAZOR solvers do not serve one. Razor has
    # served `node_gaps` since momwire#603 and solves `dipoles.invvee_apex`
    # today, so naming it was a capability claim that momwire's own row
    # contradicts. It now names only what the rows refuse — the point-matched
    # sinusoidal basis and the pulse/Harrington reference row — and says
    # plainly that razor's absence from the tab list is OUR conservatism
    # rather than a refusal, so the sentence stops asserting something a
    # reader could check and find false.
    #
    # `test_node_gaps_refusal_1264.py` checks this text against the rows by
    # solver family, which is the thing pinning the text never did.
    "vertex_ports": (
        "This design attaches a network element in the middle of a conductor "
        "(a series vertex port) — the dense and accelerated momwire solvers "
        "serve it, and NEC-5 serves it natively. The point-matched sinusoidal "
        "and pulse bases refuse it. The razor solver does serve it, but is "
        "not offered here yet."
    ),
}


def _backend_restriction(required) -> dict | None:
    """The restriction with the reason for ITS cause, or None.

    Keyed off the allowlist identity rather than off a re-derivation: the two
    causes ARE the two tuples, so `is` on them cannot disagree with what
    `_required_backends` returned. A third cause that forgets a reason here
    gets a None reason rather than the wrong one — the gate then falls back to
    its generic copy, which is a worse message but not a false one.
    """
    if required is None:
        return None
    if required is _JUNCTION_PORT_BACKENDS:
        reason = _RESTRICTION_REASONS["junction_ports"]
    elif required is _VERTEX_PORT_BACKENDS:
        reason = _RESTRICTION_REASONS["vertex_ports"]
    else:
        reason = None
    return {"backends": list(required), "reason": reason}


def _design_radii(eng) -> dict | None:
    """The radii the design sets for itself, for the slot's "wire radius"
    field to show beside its "auto" value (AK#2035).

    The field's 0.0005 means "auto": a wire with its own spec keeps its own
    radius whatever the field says, and a spec-less wire takes the design's
    `build_wire_material()` radius at auto (the field overrides that one). So
    `{"min", "max"}` spans the radii the design itself names, `every_wire`
    says the field has no wire left to move, and None means the design names
    no radius (the field IS the radius). A file opened from disk names every
    wire's radius, which is where the 0.0005 on show read as wrong."""
    specs = list(getattr(eng, "_polyline_specs", None) or ())
    stock = getattr(eng, "_wire_spec", None)
    own = [s.radius for s in specs if s is not None]
    every = bool(specs) and len(own) == len(specs)
    if stock is not None and not every:
        own.append(stock.radius)
    if not own:
        return None
    return {"min": float(min(own)), "max": float(max(own)), "every_wire": every}


def _has_stepped_radius_junction(cls, params=None) -> bool:
    """Whether any junction in this design joins wires of DIFFERENT radii.

    momwire refuses `extended_kernel=True` on such a deck
    (`_EK_STEPPED_RADIUS_JUNCTION_REFUSAL`, momwire#398 D2), so the panel warns
    before the user solves rather than letting the solve raise. Asked of the
    DESIGN because that is what the refusal is about; the backend and the
    kernel setting are the other two thirds of the condition and live on the
    other side.

    Computed the way momwire computes it: distinct radii among a junction's
    members, EXACT float equality — per-wire radii only ever differ when the
    caller asked them to, never from solver-side rounding. This reimplements
    the QUESTION, not the rule; the refusal stays momwire's.

    Cheap enough to ask per design: `flat_wires_to_polylines` is a pure
    function over the built wires, no solver and no engine. Measured 27 ms on
    `verticals.elt_whip` — 4067 wires, the catalog's largest and its only
    stepped-junction design — and sub-millisecond on everything else.

    Radius precedence mirrors `MomwireEngine`: an explicit per-wire `spec`
    beats the design's `build_wire_material()`, which beats the 0.5 mm
    idealisation. The web's `wire_radius` override only moves the DEFAULT, so
    it cannot create or remove a step — a design with one radius everywhere
    stays uniform whatever the user sets.
    """
    try:
        builder = _build_builder(cls, params or {})
        tups = builder.build_wires()
        translated = flat_wires_to_polylines(tups)
        junctions = translated.get("junctions") or []
        if not junctions:
            return False
        specs = translated["polyline_specs"]
        stock = builder.build_wire_material()
        default = stock.radius if stock is not None else 0.0005
        radii = [s.radius if s is not None else default for s in specs]
        return any(len({radii[w] for w, _end in jw}) > 1 for jw in junctions)
    except Exception:  # noqa: BLE001 — a design that will not build has its
        # real error surfaced through the normal solve path, exactly as
        # `_required_backends` does; a hint must never be the thing that
        # breaks a listing.
        return False


def _has_buried_wire(cls, params=None) -> bool:
    """Whether any conductor in this design sits BELOW the interface (z < 0).

    The design-side third of momwire's buried refusal: `HMatrixSolver` and
    `ArrayBlockSolver` refuse `extended_kernel=True` on a deck with a buried
    wire (momwire#553), and the ACA/element-block panels need to say so before
    the solve rather than after it raises.

    Distinct from `ground_requirement == "sommerfeld"`, which is the nearest
    existing field and NOT the same fact: that one is a statement about which
    ground MODEL the design needs to mean anything, declared by hand in
    `ui_params`. This is a measurement of the geometry. They agree on today's
    catalog, and relying on that agreement would be reading a hand-written
    hint as if it were geometry — the failure `_has_stepped_radius_junction`
    was written to avoid.

    STRICTLY below. A wire lying exactly on the interface is the `contact`
    case, which is a different axis value with different refusals; treating
    z == 0 as buried would grey out the extended kernel on every ground-plane
    design in the catalog.
    """
    try:
        builder = _build_builder(cls, params or {})
        translated = flat_wires_to_polylines(builder.build_wires())
        return any(z < 0.0 for poly in translated["polylines"] for (_x, _y, z) in poly)
    except Exception:  # noqa: BLE001 — same contract as the stepped-junction
        # helper above: a design that will not build surfaces its real error
        # on the solve path, and a hint never breaks a listing.
        return False


# The capability fields a design can REQUIRE. Each is answered against a
# backend's own `solver.capabilities`, so the sentence a refused tab shows is
# momwire's (`capabilities.refusal(field)`) rather than a paraphrase — the
# thing antennaknobs#1264 caught the frontend's own constant getting wrong.
#
# Deliberately NOT the full `capabilities._fields` list: this is the set a
# DESIGN can be measured for. `grounds`, `extended_kernel` and `contact` are
# properties of the request or the knob panel, not of the geometry, and
# `refusals` / `axes` are metadata about the capability object itself.
_COVERAGE_FIELDS = ("junction_ports", "node_gaps", "per_wire_radius", "buried")

# The one need that is a COMBINATION rather than a field (momwire#1000): a
# junction in the ground plane joining an above-ground wire to a buried one —
# the connected radial screen, the bonded-base vertical. A solver can serve
# `buried` and still refuse that node: `sg` did between
# momwire#980 D2 and D3, which is the gap this need was built for; with D3
# landed every momwire buried lane serves it and the row reads empty, and
# the need stays live for the next such gap. Asked as the solver's own combo
# row, `capabilities.refusal("buried", "crossing_junction")`, which is the
# same call `MomwireEngine.__init__` makes before a fill is attempted — so the
# tab greys for the sentence the engine would raise, rather than after it.
_CROSSING_NEED = "crossing_junction"


@lru_cache(maxsize=None)
def _design_capability_needs(cls) -> frozenset:
    """Which `_COVERAGE_FIELDS` this design actually exercises.

    MEASURED from the built geometry and network, never declared per design,
    for the same reason `_has_stepped_radius_junction` is: a hand-written hint
    drifts from what the design does, and this one feeds a refusal the user
    reads.

    Verified against the authoritative probe rather than argued: constructing
    each solver (`_make_solver`, which raises the engine's own refusal and
    fills nothing) over all 103 designs x 7 momwire backends agrees with this
    derivation in every cell — see `test_design_coverage_1286.py`, which is
    the gate and takes ~13 s. This function takes 0.1 s for the whole catalog,
    which is why the derivation exists at all rather than the probe running in
    the request.

    NOT a promise that a solve succeeds. It answers the CAPABILITY question,
    which is a property of (design, backend); a numerical domain limit found
    during the fill is not, and depends on the ground and mesh the user picks
    (`wire.terminated_longwire` refused at the 2026-09-08 ladder's settings
    and serves at the defaults). Callers must present this as known refusals,
    never as a guarantee.
    """
    needs: set[str] = set()
    try:
        builder = _build_builder(cls, {})
    except Exception:  # noqa: BLE001 — same contract as the hint helpers above: a design that will not build surfaces its real error on the solve path
        return frozenset()
    try:
        net = builder.build_network()
    except Exception:  # noqa: BLE001 — a design that cannot build a network simply has no ports to classify
        net = None
    if net is not None:
        ports = list(net.ports.values())
        if any(isinstance(p, PortAtEnd) for p in ports):
            needs.add("junction_ports")
        if any(isinstance(p, PortAtVertex) for p in ports):
            needs.add("node_gaps")
        # A finite-gap port spanning its whole wire (antennaknobs#1410): NEC-5
        # refuses it by name, and without this need its tab stayed offered.
        if any(isinstance(p, PortOnWire) and p.distributed for p in ports):
            needs.add("distributed_ports")
        # A network no single card deck expresses: a transmission line, a
        # transformer, a virtual driver, a finite-Q load, a distributed port
        # (antennaknobs#1395). Asked with `_network_needs_reducer`, the engines'
        # OWN predicate, rather than a second list of branch types here — a
        # copy would drift, and the drift would grey a tab that solves or offer
        # one that does not.
        if _network_needs_reducer(net):
            needs.add(_NETWORK_NEED)
    try:
        tups = builder.build_wires()
        # The interface at z = 0, which is where every catalog design puts it
        # (`MomwireEngine`'s default `ground_z`) and the same assumption the
        # `buried` test below already makes. Ending polylines in the plane is
        # what makes a node there a DECLARED junction — the engine's own
        # translation (issue #1108) — and without it the crossing question
        # cannot be asked of the geometry at all.
        # Issue #1346 / #2126, as the engine does: a driven wire's gap ports go
        # with the piece that holds them, and a wire an end or vertex port names
        # stays whole.
        gap_ports = gap_ports_of(net)
        tups, gap_ports = split_wires_at_plane_with_ports(
            tups,
            0.0,
            gap_ports,
            keep_whole=whole_wire_names(
                net,
                [
                    (name, port.wire, port.end)
                    for name, port in (net.ports.items() if net is not None else ())
                    if isinstance(port, (PortAtEnd, PortAtVertex))
                ],
            ),
        )
        translated = flat_wires_to_polylines(
            tups, boundary_ends=_ends_in_the_plane(tups, 0.0), gap_ports=gap_ports
        )
        if any(z < 0.0 for poly in translated["polylines"] for (_x, _y, z) in poly):
            needs.add("buried")
            # momwire's own predicate for the declared-crossing case, the one
            # `MomwireEngine._buried_refusal` asks (momwire#850/#855): a
            # junction whose shared point lies in the plane with a member
            # reaching above it. Re-deriving it here is how a refusal comes
            # to fire on a deck it was never about (momwire#848).
            if momwire.grounded_crossing_exemption(
                translated["polylines"], 0.0, translated["junctions"]
            ):
                needs.add(_CROSSING_NEED)
        stock = builder.build_wire_material()
        default = stock.radius if stock is not None else 0.0005
        radii = {
            (s.radius if s is not None else default)
            for s in translated["polyline_specs"]
        }
        # A non-scalar radius is what `HarringtonSolver` refuses (momwire#147);
        # ONE distinct value is a scalar however many wires carry it.
        if len(radii) > 1:
            needs.add("per_wire_radius")
    except Exception:  # noqa: BLE001 — geometry that will not translate is left unclassified rather than reported wrongly
        pass
    return frozenset(needs)


def _backend_capability_refusal(spec, needs) -> dict | None:
    """momwire's own refusal for this (backend, design), or None if served.

    Returns the FIRST unmet capability rather than all of them: the tab needs
    a sentence, and a design needing two things a backend lacks is not twice
    refused. `_COVERAGE_FIELDS` order is the tie-break, so the answer is
    stable across runs.
    """
    caps = getattr(getattr(spec, "solver", None), "capabilities", None)
    if caps is None:
        # Wrapper backends (PyNEC, NEC-5, NEC-2) carry no momwire capability
        # object, so their rows are per-kind tables rather than a capabilities
        # cell. Buried first, then the network kind: a backend that cannot take
        # the deck's GEOMETRY should say that rather than a narrower reason that
        # is also true — the same order `designRefusal` uses on the client.
        if "buried" in needs:
            reason = _backend_buried_refusal(spec)
            if reason:
                return {"capability": "buried", "reason": reason}
        # Then the port kinds, in `_COVERAGE_FIELDS` order so the answer is
        # stable across runs, and the network last: a port the engine has no card
        # for is a more basic refusal than a network it cannot reduce.
        for cap in ("junction_ports", "node_gaps", "distributed_ports"):
            if cap not in needs:
                continue
            row = _WRAPPER_PORT_SCOPE[cap].get(spec.kind)
            if row is not None and row[0] is False:
                return {"capability": cap, "reason": row[1]}
        if _NETWORK_NEED in needs:
            row = _WRAPPER_NETWORK_SCOPE.get(spec.kind)
            if row is not None and row[0] is False:
                return {"capability": _NETWORK_NEED, "reason": row[1]}
        return None
    for cap_field in _COVERAGE_FIELDS:
        if cap_field not in needs or cap_field not in getattr(caps, "_fields", ()):
            continue
        if getattr(caps, cap_field):
            continue
        reason = caps.refusal(cap_field)
        if isinstance(reason, str) and reason:
            return {"capability": cap_field, "reason": reason}
        # A capability that refuses without prose would put an empty tooltip
        # on the tab. Name the field rather than inventing a sentence.
        return {"capability": cap_field, "reason": None}
    if "distributed_ports" in needs and _is_razor2p(
        getattr(spec, "solver", None), getattr(spec, "bound", None)
    ):
        # razor2p refuses a distributed port with NEC-5's sentence, which is
        # not a momwire capability cell, so it is asked here after the cells
        # (a junction-port design keeps its junction sentence first).
        return {
            "capability": "distributed_ports",
            "reason": "a port is " + DISTRIBUTED_PORT_REFUSAL,
        }
    if _CROSSING_NEED in needs:
        # The combination row, in momwire's canonical "a+b" spelling, so the
        # `capability` a client sees names both halves and the provenance
        # gate can ask `refusal(*capability.split("+"))` and get this string.
        reason = caps.refusal("buried", _CROSSING_NEED)
        if isinstance(reason, str) and reason:
            return {"capability": f"buried+{_CROSSING_NEED}", "reason": reason}
    return None


@lru_cache(maxsize=None)
def _required_backends(cls) -> tuple[str, ...] | None:
    """Backend allowlist a design is restricted to, or None (no restriction).

    Today's only restriction: a design whose network has any `PortAtEnd`
    resolves to junction-node ports, which the dense B-spline and
    sinusoidal-Galerkin solvers and the two accelerators implement
    (momwire#172 / momwire#182 / #1152) — the POINT-MATCHED sinusoidal and
    razor solvers refuse them, and NEC-2 has no equivalent card at all, so
    `PyNECEngine` rejects the design at construction, issue #579. DERIVED
    from the flattened network spec rather than declared per design, so the
    capability cannot drift from what the design actually does. The frontend
    disables the other backend tabs (with an explanatory tooltip) and coerces
    an active disallowed selection to the first allowed entry on design
    switch; the solvers' hard errors remain the enforcement. Any failure to
    build the network falls back to None — the design's real error surfaces
    through the normal solve path. A future momwire release that widens
    junction-port support only needs to widen `_JUNCTION_PORT_BACKENDS`."""
    try:
        net = _build_builder(cls, {}).build_network()
    except Exception:  # noqa: BLE001 — capability probe at registry build — a design that cannot build a network simply has no junction ports
        return None
    if net is None:
        return None
    has_end = any(isinstance(p, PortAtEnd) for p in net.ports.values())
    has_vertex = any(isinstance(p, PortAtVertex) for p in net.ports.values())
    if has_end:
        # A design carrying BOTH port kinds is bound by the narrower
        # junction-port list (the vertex list is a superset of it).
        return _JUNCTION_PORT_BACKENDS
    if has_vertex:
        return _VERTEX_PORT_BACKENDS
    return None


@lru_cache(maxsize=None)
def _recommended_backend(cls) -> str | None:
    """Recommend a default solver for the design, or None to let the UI keep
    its own default (the dense B-spline path).

    Returns "sinusoidal" for benchmark-class meshes — thousands of explicit
    segments in one connected structure (e.g. verticals.elt_whip: 4,392
    segments in 4,067 junction-split pieces ⇒ ~12,700 b-spline bases) —
    where every b-spline-family solver takes minutes per solve and a few
    concurrent requests (live solve + sweep + norm-check) can exhaust a
    development machine's memory, while the sinusoidal solver answers in
    seconds. The frontend withholds the solve and warns when the selected
    solver conflicts with this recommendation (`comboInappropriate`).

    Grid arrays are no longer recommended "arrayblock" (Steve, 2026-12-23).
    Measured on momwire 0.110.0 (momwire#2484), dense bs2 beat it on all 12
    catalog designs the old rule picked, 1.3-3.4x faster over Sommerfeld
    ground and without its ACA/GMRES noise (up to 6e-5 in Z): bowtie4x4
    1.71 s against 0.52 s. arrayblock pays only once its lattice FFT engages
    on a large array of identical same-height elements (about 2,500+
    unknowns in free space), which no catalog design is; it stays a tab a
    user can pick.

    Detection is geometry-only (no solve) and any failure falls back to None.

    Memoised per design class: it already runs only once per design at registry
    build (the result is baked into the immutable `AntennaExample`, which the
    /examples endpoint and the frontend read at runtime — a slider change never
    re-runs it), but `lru_cache` makes that a hard guarantee regardless of
    call site.
    """
    try:
        builder = _build_builder(cls, {})
        # B-spline basis estimate without meshing: explicit segments plus
        # degree (2) boundary bases per wire piece — the junction-split
        # inflation exactly (issue momwire#138: those extra bases are the
        # physics of junction current discontinuities, not overhead).
        # Designs that defer segmentation to the app (nseg None) raise on
        # int() and get no recommendation.
        wires = builder.build_wires()
        est_basis = sum(int(w[2]) for w in wires) + 2 * len(wires)
    except Exception:  # noqa: BLE001 — the recommendation is geometry-only and advisory; any failure means 'no recommendation'
        return None
    return "sinusoidal" if est_basis > _SINUSOIDAL_RECOMMEND_MIN_BASIS else None


# Presentation fields a variant's explicit ui_params may move per-variant
# (forwarded through variant_ui["params"] and overlaid on the base schema by
# the frontend). Values/defaults are variant_values' job, never listed here.
# `hidden` only HIDES a base-visible knob for that variant (the value still
# flows through solves via variant_values); it cannot unhide a knob hidden at
# the design level — those never enter param_schema at all.
_VARIANT_SPEC_KEYS = ("min", "max", "step", "precision", "unit", "label", "hidden")


def _make_example(name: str, cls, *, defer_hints: bool = False) -> AntennaExample:
    dp = dict(cls.default_params)
    ui = dict(dp.get("ui_params") or {})

    # UI hints that need the built geometry — multi_feed, default_view, the
    # array target_z0, and the recommended array-block backend — are derived
    # by running the builder. They're computed once and memoised in `hints()`.
    #
    # Built-in designs prime them eagerly at registration (defer_hints=False)
    # so /examples and the array-block seed are correct up front. User designs
    # defer them (defer_hints=True): a slow or hanging build_wires never runs at
    # startup or on a page refresh — only when that design is actually selected
    # and solved, where the builder runs anyway and the closures fold the hints
    # into the solve/geometry response. A design can pin any hint statically in
    # ui_params to override the derived value.
    view_override = _ui_scalar(dp, "default_view", None)
    z0_override = _ui_scalar(dp, "target_z0", None)
    multi_feed_override = _ui_scalar(dp, "multi_feed", None)
    notes = _ui_scalar(dp, "notes", None)

    _hints: dict[str, Any] = {}

    def hints() -> dict[str, Any]:
        if not _hints:
            _hints["default_view"] = (
                str(view_override)
                if view_override is not None
                else _auto_default_view(cls)
            )
            _hints["target_z0"] = float(
                z0_override if z0_override is not None else _auto_target_z0(cls)
            )
            _hints["multi_feed"] = bool(
                multi_feed_override
                if multi_feed_override is not None
                else _auto_multi_feed(cls)
            )
            # A backend restriction trumps the fit-based recommendation: the
            # recommender's geometry heuristics (array detection, mesh size)
            # don't know about solver capabilities, and recommending a
            # backend the design cannot run would seed a guaranteed failure.
            required = _required_backends(cls)
            _hints["requires_backends"] = required
            _hints["backend_restriction"] = _backend_restriction(required)
            _hints["has_stepped_radius_junction"] = _has_stepped_radius_junction(cls)
            _hints["has_buried_wire"] = _has_buried_wire(cls)
            _hints["default_backend"] = (
                required[0] if required else _recommended_backend(cls)
            )
        return _hints

    # Grid-level layout config (reserved ui_params["layout"]). A dict today
    # carrying {"columns": int}; ignore non-dicts so a stray value can't
    # break registration. None keeps the responsive auto-flow grid.
    layout_raw = ui.get("layout")
    grid_layout = dict(layout_raw) if isinstance(layout_raw, dict) else None

    meas_range = (
        ui.get("meas_freq_range")
        if not isinstance(ui.get("meas_freq_range"), dict)
        else None
    )
    bands_override = ui.get("bands") if not isinstance(ui.get("bands"), dict) else None
    sweep_policy = _derive_sweep_policy(ui)

    # Band tabs default to the HF amateur set in canonical order. The
    # frontend snaps to whichever band contains the design's native
    # `freq` (looked up from the param schema's freq default) — see
    # the useEffect on currentExample in App.tsx. Designs can still
    # override via ui_params['bands'].
    if bands_override is not None:
        bands = tuple(BandSpec(*b) for b in bands_override)
    else:
        bands = DEFAULT_AMATEUR_BANDS

    param_schema = _derive_schema(dp)
    has_design_freq = "design_freq" in dp

    # A native freq outside every band tab would strand the frontend's
    # design-switch snap on its bands[0] fallback — 160 m for the default
    # HF set — framing a 406 MHz whip for a 95 m wavelength and dragging
    # measFreq along with it (issue #390). Synthesize a band covering the
    # native freq instead: the window comes from ui_params
    # ["meas_freq_range"] when it brackets the freq (deck imports seed it
    # from the FR card), else ±1.5%. Fixed-geometry designs (no
    # design_freq param) get JUST the synthetic band — the tabs can't
    # retune them, so the HF list is dead weight; retunable designs keep
    # their list with the synthetic band appended. An explicit bands=()
    # override still suppresses the row entirely.
    native_freq = float(dp["freq"]) if "freq" in dp else None
    if (
        bands
        and native_freq is not None
        and not any(b.min_mhz <= native_freq <= b.max_mhz for b in bands)
    ):
        if meas_range and float(meas_range[0]) <= native_freq <= float(meas_range[1]):
            lo, hi = float(meas_range[0]), float(meas_range[1])
        else:
            lo, hi = 0.985 * native_freq, 1.015 * native_freq
        label = f"{native_freq:g} MHz"
        synth = BandSpec(label, label, native_freq, lo, hi)
        bands = (synth,) if not has_design_freq else (*bands, synth)

    variants = _discover_variants(cls)

    # Wire-material designs (issue #318): a `wire_type` param means the
    # solve responses carry wire_length_m / wire_weight_g (see
    # _wire_material_results) — surface them as Info-pane result rows.
    # The weight row is the POTA question in one number: how many grams
    # of wire buy how much bandwidth and how many tenths of a dB.
    result_schema: tuple = ()
    if "wire_type" in dp:
        result_schema = (
            ResultFieldSpec(
                field="wire_length_m", label="wire length", precision=1, unit=" m"
            ),
            ResultFieldSpec(
                field="wire_weight_g", label="wire weight", precision=1, unit=" g"
            ),
        )

    # Per-variant UI hints. A variant's `ui_params` deep-merges over the
    # default's (resolve_variant_params), so a variant can flip a single nested
    # hint (e.g. sweep_policy.band_locked) without restating the subtree. We
    # emit only the variants whose derived hints differ from the design-level
    # (default) value; the frontend falls back to the top-level field otherwise.
    # Extensible per-variant map so more hints can move per-variant later
    # without another /examples contract change.
    #
    # Besides sweep_policy, per-param presentation hints (slider min/max/step,
    # precision, unit, label) forward under "params" — EXPLICIT hints only,
    # diffed against the default's ui_params. Deliberately NOT a diff of
    # re-derived schemas: the auto-derivation windows track each variant's
    # *values* (a flat variant's angle_deg=0 would auto-window to a useless
    # -1..1), so only hints a variant actually authors move with it. First
    # user: dipoles.invvee, whose long-wire variants carry their own
    # length_factor slider ranges.
    variant_ui: dict[str, dict[str, Any]] = {}
    for v in variants:
        if v == "default":
            continue
        v_ui = dict(resolve_variant_params(cls, v).get("ui_params") or {})
        hints_v: dict[str, Any] = {}
        v_sweep = _derive_sweep_policy(v_ui)
        if v_sweep != sweep_policy:
            hints_v["sweep_policy"] = v_sweep
        p_over: dict[str, dict[str, Any]] = {}
        for pname, hint in v_ui.items():
            if not isinstance(hint, Mapping):
                continue
            base_hint = ui.get(pname)
            base_hint = base_hint if isinstance(base_hint, Mapping) else {}
            diff = {
                k: hint[k]
                for k in _VARIANT_SPEC_KEYS
                if k in hint and hint[k] != base_hint.get(k)
            }
            if diff:
                p_over[pname] = diff
        if p_over:
            hints_v["params"] = p_over
        if hints_v:
            variant_ui[v] = hints_v

    def _design_freq_default(req: dict) -> float:
        # The active variant's `freq` is the right fallback when the
        # request hasn't supplied design_freq_mhz yet — different
        # variants of one design can target different bands (e.g.
        # hexbeam's opt vs default).
        vp = _variant_params(cls, req.get("variant"))
        return float(vp.get("freq", 14.0))

    def _req_freqs(req: dict) -> tuple[float, float]:
        # One validated (design_freq, meas_freq) pair for every solve-forming
        # closure below — the request values are client JSON and must be
        # positive and finite before they reach a wavelength division or the
        # MoM kernel (issue #347).
        design_freq = _positive_finite(
            "design_freq_mhz", req.get("design_freq_mhz", _design_freq_default(req))
        )
        meas_freq = _positive_finite(
            "measurement_freq_mhz", req.get("measurement_freq_mhz", design_freq)
        )
        return design_freq, meas_freq

    def _solve_builder(req: dict):
        """The builder a solve-forming request describes: the request's knobs
        (`_build_builder`), its measurement frequency as `freq`, and, for a
        design_freq-sized design, its design frequency, so dragging the
        design-freq slider retunes the antenna. Top-level designs don't carry
        the parameter, so the attribute write would be silently absorbed into
        _params and never read: hence the has_design_freq guard. EVERY
        solve-forming closure builds through this, the size probe included
        (AK#2156): a probe built at the defaults counted a different mesh
        than the solve built, and for a sandboxed .py design paid a second
        sandbox run per solve whenever the dial left the default."""
        design_freq, meas_freq = _req_freqs(req)
        builder = _build_builder(cls, req)
        builder.freq = meas_freq
        if has_design_freq:
            builder.design_freq = design_freq
        return builder

    def count_basis(req: dict):
        """Total wire segments (≈ MoM basis functions, the N×N matrix dim) the
        request would build. Geometry-only (cheap) — runs build_wires but no
        solve. Returns None if the geometry can't be built; the real solve then
        surfaces the underlying error instead of a spurious size rejection."""
        try:
            builder = _solve_builder(req)
            return sum(int(w[2]) for w in builder.build_wires())
        except Exception:  # noqa: BLE001 — size probe only — returning None lets the real solve surface the underlying error instead of a spurious size rejection
            return None

    def momwire_solve(req: dict, cancel=None) -> dict:
        z0 = request_z0(req, hints()["target_z0"])
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        plane, planes = _apply_plane(builder, req)
        eng = _make_momwire_engine(req, builder, cancel=cancel)
        t0 = time.perf_counter()
        zs = [_json_safe_z(z) for z in eng.impedance()]
        currents = eng.current_distribution()
        solve_ms = (time.perf_counter() - t0) * 1e3
        feed_wire_idx, feed_knot_idx = _feed_indices(eng, currents)
        z_primary = zs[0] if zs else complex(0.0, 0.0)
        out = {
            "geometry": name,
            # Solver advisories from this solve (#1144), plus AK's own
            # single-valued-soil note on a buried deck (#1175). Advisory only:
            # the UI must render them as notes, not failures.
            "advisories": _advisories_for(
                eng, req, hints()["has_buried_wire"], meas_freq
            ),
            # AK#1664: a self-tuning tuner measured at its tune frequency, where
            # a match objective cannot move. None otherwise.
            "tuner_holds_match": tuner_holding_match(eng),
            "wires": _pack_wires(currents),
            "feed_wire_index": feed_wire_idx,
            "feed_knot_index": feed_knot_idx,
            "feed_position": _feed_position(eng, currents),
            "feed_positions": _feed_positions(eng, currents, hints()["multi_feed"]),
            "z_in_re": float(z_primary.real),
            "z_in_im": float(z_primary.imag),
            "design_freq_mhz": design_freq,
            "measurement_freq_mhz": meas_freq,
            "lambda_design_m": C_LIGHT / (design_freq * 1e6),
            "solve_ms": solve_ms,
            # The kernel that RAN (momwire#1408): "exact", "extended" or
            # "reduced", read off the solver after "auto" resolved.
            "kernel": eng.kernel_ran,
            "ground": bool(req.get("ground", False)),
            "height_m": 0.0,
            # Ground constants + applied-model label (+ the packed terrain
            # when the spec is faceted) — see _momwire_ground_fields.
            **_momwire_ground_fields(eng, req),
            "z0_ohms": z0,
            "design_z0_ohms": hints()["target_z0"],
            # Geometry-derived UI hints, folded into the response so user
            # designs (which defer them) get correct values the moment they're
            # selected, without running the builder at registration.
            "multi_feed": hints()["multi_feed"],
            "default_view": hints()["default_view"],
            # Fraction of input power actually radiated (1.0 unless the design
            # has resistive loads, e.g. a terminated rhombic / T2FD);
            # current_distribution() above populated it on the engine.
            "radiation_efficiency": float(getattr(eng, "_excited_efficiency", 1.0)),
            # Per-branch network dissipation from the MNA solve (issue
            # #299), with the design's optional display renames applied
            # (ui_params["budget_labels"], issue #489).
            "power_budget": _budget_rows(eng, builder),
            # Source input power in watts: the server's gain normaliser is
            # η₀k²/(8π·P_in), which is what makes the plot GAIN (load and
            # ground losses live inside P_in, so no efficiency multiply).
            "input_power_w": float(eng.input_power()),
            **_wire_material_results(builder),
            **_rig_report_results(builder),
            # Generic self-describing readout rows (issue #712): the same
            # duck-typed discovery, rendered by one frontend component.
            **_readout_rows_results(builder, eng),
        }
        if planes is not None:
            # Measurement plane (issue #652 c): which port this solve is
            # referenced to, and which the picker may offer.
            out["plane"] = plane
            out["planes"] = planes
            labels = _plane_labels(builder, planes)
            if labels:
                out["plane_labels"] = labels
            # The circle the design highlights at this plane, if any.
            target = _smith_target(builder, plane)
            if target is not None:
                out["smith_target"] = target
        # The design's own bands, for the band list and the Smith chart.
        operating = _operating_bands(builder)
        if operating:
            out["operating_bands"] = operating
        # Array Block coupling-path diagnostics (issue #613): absent for
        # every other engine/model (eng.solver_diag() only returns a dict
        # for an ArrayBlockSolver-backed solve).
        solver_diag = eng.solver_diag()
        if solver_diag is not None:
            out["solver_diag"] = solver_diag
        if hints()["multi_feed"] and len(zs) > 1:
            # Pull per-feed drive voltages off the engine so the frontend
            # can render each feed's phase indicator. MomwireEngine stores
            # _feeds = [(polyline_idx, arclength, voltage)]; fall back to
            # 1+0j (the canonical unit drive) when missing.
            # A network design's drives are its sources'; a legacy `Wire.ex`
            # design's are its feeds, one per impedance.
            drives = _network_drives(eng) or [
                (f[2], "V") for f in (getattr(eng, "_feeds", None) or [])
            ]
            out["feeds"] = _pack_feeds(zs, drives)
        # I(s) along each design wire (AK#2467), off the solve above, for a
        # caller that opened `capture_current_along`; before the snapshot
        # below, which releases the held Z. Never in the response: it runs to
        # hundreds of kB on a many-wire design. An optional view: whatever
        # goes wrong placing the currents is its refusal, never the solve's
        # failure.
        _note_wire_segments(eng, builder)
        along = _CURRENT_ALONG_SINK.get()
        if along is not None:
            try:
                along.append(_current_along(eng, builder))
            except Exception as exc:
                _logger.warning("current_along failed", exc_info=True)
                along.append(
                    {
                        "refused": "the currents could not be placed: "
                        f"{type(exc).__name__}"
                    }
                )
        # What the fill did (AK#2327): read after every solver this request
        # built has finished, and absent on a momwire that cannot say.
        fill_report = eng.fill_report()
        if fill_report is not None:
            out["fill_report"] = fill_report
        # The sources the server's cuts sum (AK#2460), when they are not the
        # trapezoid the wires' knots give. Before the snapshot below, which
        # releases the held Z; this reads only the cached solve.
        far = eng.far_sources()
        if far is not None:
            out["far_sources"] = _pack_far_sources(far)
        sink = _SOLVED_METRICS_SINK.get()
        if sink is not None:
            # Last: the snapshot releases the engine's held Z (AK#1727).
            build = eng.solved_gain_evaluator()
            if build is not None:
                thunk = _solved_thunk(build, meas_freq)
                sink.append(thunk)
        return out

    def momwire_geometry(req: dict) -> dict:
        # Geometry-only snapshot: build the engine (cheap — geometry is
        # resolved in the constructor) and read its wire knot positions
        # without solving. The frontend draws this immediately on antenna
        # selection so a large design's shape shows up right away instead of
        # waiting tens of seconds for the MoM solve. Mirrors momwire_solve's
        # builder setup but returns zero currents and omits impedance / far
        # field (the live solve fills those in).
        z0 = request_z0(req, hints()["target_z0"])
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        # THE PREVIEW MUST NOT CARRY A SOLVER'S REFUSAL.
        #
        # momwire#814 moved the buried refusal into engine CONSTRUCTION, so
        # building with the request's `momwire_model` makes a refused
        # solver+design combination fail here — in the drawing, before any
        # solve is decided. A user switching to a buried design with an
        # accelerated backend selected then saw the raw engine error and no
        # gate at all, because the client's preview-error path never releases
        # the gate that would have withheld the solve and shown momwire's own
        # sentence. This endpoint's docstring already promised the preview is
        # solver-independent; it was not.
        #
        # NOT "always use the default model", which was the obvious fix and is
        # wrong: measured across the roster, `geometry_distribution()` IS
        # model-dependent for `razor2p` — on arrays.bowtiearray1x2 its feed
        # KNOT INDEX is 1 where every other model gives 0, because the
        # two-point lane snaps the feed to a different grid. Drawing the feed
        # marker in the wrong place on every razor preview would trade a rare
        # blank canvas for a permanent quiet lie.
        #
        # So: honour the request, and fall back only when the engine refuses
        # it. If the fallback fails too, the ORIGINAL error is re-raised —
        # a deck that genuinely cannot build has nothing to draw, and that
        # error is about the DESIGN, which the user did choose.
        try:
            eng = _make_momwire_engine(req, builder)
        except Exception as refusal:  # noqa: BLE001 — the refusal's TYPE is
            # the solver's business and varies (ValueError today,
            # NotImplementedError elsewhere); narrowing here would silently
            # stop routing around whichever one a future refusal raises. The
            # original is re-raised when the fallback fails too, so nothing is
            # swallowed — only deferred.
            fallback = {k: v for k, v in req.items() if k != "momwire_model"}
            try:
                eng = _make_momwire_engine(fallback, builder)
            except Exception:  # noqa: BLE001 — a deck that cannot build on
                # the default model either has nothing to draw; surface the
                # ORIGINAL error, which is about the design the user chose.
                raise refusal from None
        geom = eng.geometry_distribution()
        feed_wire_idx, feed_knot_idx = _feed_indices(eng, geom)
        return {
            "geometry": name,
            "wires": _pack_wires(geom),
            "feed_wire_index": feed_wire_idx,
            "feed_knot_index": feed_knot_idx,
            "feed_position": _feed_position(eng, geom),
            "feed_positions": _feed_positions(eng, geom, hints()["multi_feed"]),
            "design_freq_mhz": design_freq,
            "measurement_freq_mhz": meas_freq,
            "lambda_design_m": C_LIGHT / (design_freq * 1e6),
            "ground": bool(req.get("ground", False)),
            "z0_ohms": z0,
            "design_z0_ohms": hints()["target_z0"],
            # Carry the geometry-derived hints on the fast preview too: it's the
            # first request fired on selection, so a deferred user design gets
            # its multi_feed / default_view here, before the live solve lands.
            # default_backend lets the frontend seed the array-block solver from
            # the preview and then fire the first solve — no /examples-descriptor
            # dependency, so this stays correct if a design's hints go lazy.
            "multi_feed": hints()["multi_feed"],
            "default_view": hints()["default_view"],
            "default_backend": hints()["default_backend"],
            "design_radii": _design_radii(eng),
            "preview": True,
        }

    def pynec_build(req: dict, make_engine=None) -> dict:
        # web.pynec_backend.pattern() expects this to return a build
        # dict with at least:
        #   context      — a nec_context with geometry built, ground
        #                  card applied, and excitation cards in place
        #   feed_seg     — 1-indexed segment number of the source
        #                  (only consulted by the default _run_solve()
        #                  excite path; ours supplies pynec_pattern_excite
        #                  so it's only present for parity)
        #   feed_tag     — NEC wire tag carrying the feed
        #   n_per_wire   — historical, _run_solve threads it through
        #                  but doesn't actually use it
        #   ground       — bool (informational; gn_card already on the
        #                  context)
        #   ground_fast  — bool (same)
        #   z_offset     — antenna height above ground, surfaced in
        #                  the pattern response
        #   _engine      — keep the PyNECEngine alive so the
        #                  underlying nec_context isn't released
        #                  before rp_card runs
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        # The pattern must be the same solve the impedance readout shows —
        # a picked plane (issue #652 c) moves both together.
        _apply_plane(builder, req)
        eng = (make_engine or _make_pynec_engine)(req, builder)
        # Find the first excited wire to fill the feed_seg / feed_tag
        # parity fields. PyNECEngine.excitation_pairs is (tag, sub_seg,
        # voltage); take the first.
        feed_tag, feed_seg, _v = (eng.excitation_pairs or [(1, 1, 0)])[0]
        # The multiport-Y route builds no context of its own: its readings
        # each drive a fresh one at the network-resolved port voltages, and
        # this one has to as well (AK#1637 — the trace raised AttributeError
        # there). Its gain is then rescaled per SOURCE watt, as `far_field`'s.
        p_source = None
        if eng._use_reducer:
            eng.c, p_source = eng._excited_for_pattern(C_LIGHT / (meas_freq * 1e6))
        return {
            "context": eng.c,
            "source_gain_shift_db": lambda: eng._source_gain_shift_db(p_source),
            "rp_mode": eng.rp_mode(),
            "feed_seg": int(feed_seg),
            "feed_tag": int(feed_tag),
            "n_per_wire": 1,
            "ground": bool(req.get("ground", False)),
            "ground_fast": bool(req.get("ground_fast", False)),
            "z_offset": 0.0,
            "_engine": eng,
        }

    def pynec_pattern_excite(b: dict, freq_mhz: float) -> None:
        # PyNECEngine already applied the gn_card and ex_card during
        # _build_geometry, so the pattern endpoint only needs to set
        # the frequency and execute. Reusing _run_solve() would add a
        # second ex_card on top of the one already in place.
        c = b["context"]
        c.fr_card(0, 1, float(freq_mhz), 0)
        c.xq_card(0)

    def _engine_solve(req: dict, seams: _SolveSeams) -> dict:
        """ONE web solve body for every card-deck engine lane (#1354).

        `pynec_solve` and `nec5_solve` were two ~90-line copies of this that
        agreed line for line except in the five places `_SolveSeams` names. The
        duplication was not the cost; #1342 was — the NEC-5 copy unpacked
        `_sources` as 3-tuples after the engine grew a fourth field, so every
        multi-feed design broke on that lane while the PyNEC copy stayed right.

        The response shape is identical to `momwire_solve`'s so the frontend
        renders any engine's result unchanged; `server.solve()`'s outer wrapper
        stamps the `solver` field.
        """
        z0 = request_z0(req, hints()["target_z0"])
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        plane, planes = _apply_plane(builder, req)
        eng = seams.make_engine(req, builder)
        t0 = time.perf_counter()
        try:
            zs_raw, currents = seams.run(eng)
        except Exception as exc:
            # AK#1428: a run that failed still printed something, and the
            # printout is usually the only place the reason is spelt out. The
            # Files view's /engine_io re-run reads the runs off the exception.
            runs = getattr(eng, "io_runs", None)
            if runs:
                exc.engine_runs = list(runs)
            raise
        zs = [_json_safe_z(z) for z in zs_raw]
        solve_ms = (time.perf_counter() - t0) * 1e3
        feed_wire_idx, feed_knot_idx = _pynec_feed_indices(builder, currents)
        z_primary = zs[0] if zs else complex(0.0, 0.0)
        ground_eps_r, ground_sigma = seams.ground_constants(eng)
        out = {
            "geometry": name,
            # Solver advisories from this solve (#1144), plus AK's own
            # single-valued-soil note on a buried deck (#1175). Advisory only:
            # the UI must render them as notes, not failures.
            "advisories": _advisories_for(
                eng, req, hints()["has_buried_wire"], meas_freq
            ),
            # AK#1664: a self-tuning tuner measured at its tune frequency, where
            # a match objective cannot move. None otherwise.
            "tuner_holds_match": tuner_holding_match(eng),
            "wires": _pack_wires(currents),
            "feed_wire_index": feed_wire_idx,
            "feed_knot_index": feed_knot_idx,
            "feed_position": _pynec_feed_position(builder, currents),
            "feed_positions": _pynec_feed_positions(
                builder, currents, hints()["multi_feed"]
            ),
            "z_in_re": float(z_primary.real),
            "z_in_im": float(z_primary.imag),
            "design_freq_mhz": design_freq,
            "measurement_freq_mhz": meas_freq,
            "lambda_design_m": C_LIGHT / (design_freq * 1e6),
            "solve_ms": solve_ms,
            "ground": bool(req.get("ground", False)),
            "height_m": 0.0,
            # The eps_r/sigma of the ground the engine actually solved over:
            # the frontend's far-field cut applies PEC image + Fresnel with
            # these, so finite grounds get their real constants (tracks NEC's
            # rp_card pattern to ~0.2 dB) while ground_model="pec" and free
            # space keep the PEC placeholders (rho -> -1). Which grounds count
            # as finite is the lane's own rule — see `_SolveSeams`.
            "ground_eps_r": ground_eps_r,
            "ground_sigma": ground_sigma,
            "ground_model_applied": seams.ground_applied(eng.ground),
            "z0_ohms": z0,
            "design_z0_ohms": hints()["target_z0"],
            "multi_feed": hints()["multi_feed"],
            "default_view": hints()["default_view"],
            # Same fields as the momwire path, so switching engines in the UI
            # keeps the far-field plot meaning GAIN.
            "radiation_efficiency": float(getattr(eng, "_excited_efficiency", 1.0)),
            "power_budget": _budget_rows(eng, builder),
            "input_power_w": float(getattr(eng, "_excited_p_in", None) or 0.0),
            **_wire_material_results(builder),
            **_rig_report_results(builder),
            # Generic self-describing readout rows (issue #712): the same
            # duck-typed discovery, rendered by one frontend component.
            **_readout_rows_results(builder, eng),
        }
        if planes is not None:
            # Same plane fields as the momwire path (issue #652 c).
            out["plane"] = plane
            out["planes"] = planes
            labels = _plane_labels(builder, planes)
            if labels:
                out["plane_labels"] = labels
            target = _smith_target(builder, plane)
            if target is not None:
                out["smith_target"] = target
        operating = _operating_bands(builder)
        if operating:
            out["operating_bands"] = operating
        if _requested_ground_model(req) == "terrain":
            # Terrain hybrid (issue #553): the engine solved over the
            # crest-medium Sommerfeld spec (so ground_eps_r/sigma above are
            # already the crest constants); re-stamp the applied label and
            # attach the facet model so the server's cut physics applies the
            # per-facet reflection — the same response contract as momwire.
            out["ground_model_applied"] = "terrain"
            gt = _pack_terrain(_terrain_from_request(req))
            marker = _terrain_marker(req)
            if marker:
                gt["marker"] = marker
            out["ground_terrain"] = gt
        if hints()["multi_feed"] and len(zs) > 1:
            # Per-feed drive values so phase comes through. Where the engines
            # keep them differs, which is the seam #1342 was hiding in.
            drives = seams.feed_drives(eng)
            out["feeds"] = _pack_feeds(zs, drives)
        # AK#1428: the texts behind this answer — each run's deck and printout —
        # for the Files view. `server.solve` pops them before the response is
        # cached or sent. PyNEC runs in-process and has no deck, so no key.
        runs = getattr(eng, "io_runs", None)
        if runs is not None:
            out["_engine_runs"] = list(runs)
        _note_wire_segments(eng, builder)
        return out

    def pynec_solve(req: dict) -> dict:
        return _engine_solve(req, _PYNEC_SEAMS)

    def opennec_build(req: dict) -> dict:
        # `pynec_build`'s dict without a context: the OpenNEC pattern is read
        # off the engine's own cached solve (`opennec_backend.pattern`).
        builder = _solve_builder(req)
        _apply_plane(builder, req)
        return {
            "_engine": _make_opennec_engine(req, builder),
            "ground": bool(req.get("ground", False)),
            "ground_fast": bool(req.get("ground_fast", False)),
            "z_offset": 0.0,
        }

    def opennec_solve(req: dict) -> dict:
        return _engine_solve(req, _OPENNEC_SEAMS)

    def nec5_solve(req: dict) -> dict:
        return _engine_solve(req, _NEC5_SEAMS)

    def nec2_solve(req: dict) -> dict:
        return _engine_solve(req, _NEC2_SEAMS)

    def nec42_solve(req: dict) -> dict:
        return _engine_solve(req, _NEC42_SEAMS)

    def nec5_pattern(req: dict) -> dict:
        # Same response contract as pynec_backend.pattern (46 thetas
        # 0..90 x 73 phis 0..360, gains in dBi), from one RP deck run.
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        _apply_plane(builder, req)
        eng = _make_nec5_engine(req, builder)
        n_theta, n_phi = 46, 73
        del_theta = 90.0 / (n_theta - 1)
        del_phi = 360.0 / (n_phi - 1)
        t0 = time.perf_counter()
        sources, p_source = eng._excitation(meas_freq)
        text = eng._run(
            eng.deck(
                [meas_freq],
                rp=(n_theta, n_phi - 1, del_theta, del_phi),
                sources=sources,
            )
        )
        gains_by_angle = eng._parse_radiation_patterns(text)
        # Per SOURCE watt, as `NEC5Engine.far_field` reports (AK#1637).
        shift_db = 10.0 * np.log10(eng._to_source_gain(text, p_source))
        pattern_ms = (time.perf_counter() - t0) * 1e3
        thetas = [ti * del_theta for ti in range(n_theta)]
        phis = [pi * del_phi for pi in range(n_phi)]
        gains = [
            [
                g if g <= NULL_GAIN_DB else g + shift_db
                for g in (gains_by_angle[(round(th, 2), round(ph, 2))] for ph in phis)
            ]
            for th in thetas
        ]
        return {
            "available": True,
            "geometry": name,
            "ground": bool(req.get("ground", False)),
            "ground_fast": bool(req.get("ground_fast", False)),
            "height_m": 0.0,
            "measurement_freq_mhz": meas_freq,
            "theta_deg": thetas,
            "phi_deg": phis,
            "gain_dbi": gains,
            "pattern_ms": pattern_ms,
            # AK#1506: the deck and printout, for the Files view. `/pattern`
            # pops them before the response is sent.
            "_engine_runs": list(getattr(eng, "io_runs", None) or []),
        }

    def nec2_pattern(req: dict) -> dict:
        return _nec2_family_pattern(req, _make_nec2_engine)

    def nec42_pattern(req: dict) -> dict:
        # NEC-2's body with NEC-4.2's engine (AK#1603): the RP card and the
        # RADIATION PATTERNS block are NEC-2's, verified on nec42cl printouts.
        return _nec2_family_pattern(req, _make_nec42_engine)

    def _nec2_family_pattern(req: dict, make_engine) -> dict:
        """The same response contract as `pynec_backend.pattern` (46 thetas
        0..90 x 73 phis 0..360, gains in dBi), from one RP deck run, on a
        `NEC2Engine` or its NEC-4.2 subclass (`make_engine`).

        A near-twin of `nec5_pattern`, and DELIBERATELY not shared with it yet.
        The solve bodies were unified because their equality could be gated —
        13 payloads dumped from both trees and diffed, the NEC-5 ones replayed
        from captured printouts. There is no captured NEC-5 printout for a
        46x73 RP (the fixtures hold a 3x5), so a shared pattern body could not
        be shown to leave the NEC-5 lane's payload untouched, and refactoring it
        ungated is the mistake this series exists to avoid. Capture that
        fixture on a licensed box and the two collapse into one body under the
        same gate.
        """
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        _apply_plane(builder, req)
        eng = make_engine(req, builder)
        n_theta, n_phi = 46, 73
        del_theta = 90.0 / (n_theta - 1)
        del_phi = 360.0 / (n_phi - 1)
        t0 = time.perf_counter()
        # The multiport-Y route (AK#1678) drives every real port at its
        # network-resolved voltage and reports gain per SOURCE watt, as
        # `NEC2Engine.far_field` does; the single-deck route gets (None, None)
        # and the deck and gains it always had.
        sources, p_source = eng._excitation(meas_freq)
        text = eng._run(
            eng.deck(
                meas_freq,
                rp=(n_theta, n_phi - 1, del_theta, del_phi),
                sources=sources,
            )
        )
        gains_by_angle = eng._parse_radiation_patterns(text)
        if p_source is not None:
            shift_db = 10.0 * np.log10(eng._to_source_gain(text, p_source))
            gains_by_angle = {
                k: g if g <= NULL_GAIN_DB else g + shift_db
                for k, g in gains_by_angle.items()
            }
        pattern_ms = (time.perf_counter() - t0) * 1e3
        thetas = [ti * del_theta for ti in range(n_theta)]
        phis = [pi * del_phi for pi in range(n_phi)]
        # The 360-degree column is the 0-degree one: NEC-2's RP computes NPH
        # points from PHIS in steps of DPH, so 72 steps of 5 degrees reach 355
        # and 360 is never sampled. The response duplicates the seam (the
        # frontend's polar plot closes on it), and asking the engine for one
        # more column to get a row it already has would be a wasted degree of
        # a 46x73 grid. `NEC2Engine.far_field` folds the seam the same way.
        gains = [
            [gains_by_angle[(round(th, 2), round(ph % 360.0, 2))] for ph in phis]
            for th in thetas
        ]
        return {
            "available": True,
            "geometry": name,
            "ground": bool(req.get("ground", False)),
            "ground_fast": bool(req.get("ground_fast", False)),
            "height_m": 0.0,
            "measurement_freq_mhz": meas_freq,
            "theta_deg": thetas,
            "phi_deg": phis,
            "gain_dbi": gains,
            "pattern_ms": pattern_ms,
            # AK#1506: the deck and printout, for the Files view. `/pattern`
            # pops them before the response is sent.
            "_engine_runs": list(getattr(eng, "io_runs", None) or []),
        }

    def params_source(req: dict) -> str:
        # Overlay the request's live knob values onto the chosen variant's
        # params (which still carry ui_params and the design's real nesting —
        # bands tuples etc.), then serialise. Knob-values-only by default
        # (include_ui), matching the manual "copy the printed values" workflow
        # this replaces; pass include_ui=true to emit a wholesale block.
        from antennaknobs.serialize import _precision_map
        from antennaknobs.serialize import params_source as _emit

        variant = req.get("variant")
        base = dict(_variant_params(cls, variant))  # retains ui_params
        ui = base.get("ui_params")
        nested = req.get("params") or {}
        for k in list(base.keys()):
            if k == "ui_params":
                continue
            if k in req:
                base[k] = _rehydrate_param(base[k], req[k])
            elif k in nested:
                base[k] = _rehydrate_param(base[k], nested[k])
        # A variant is stored as an *overlay* on default_params (only the keys it
        # changes — see resolve_variant_params), so emit its block that way too:
        # trim to just the deltas from default_params. This matches the minimal
        # hand-authored form and keeps a copied variant paste-ready as a
        # <variant>_params overlay. default_params itself is the baseline, so it
        # is always emitted in full. A stale / unknown variant name (one with no
        # <variant>_params attribute) resolves to default_params, where a delta
        # would be an empty, misleading block — so fall back to the full block.
        v_attr = (
            getattr(cls, f"{variant}_params", None)
            if variant and variant != "default"
            else None
        )
        if v_attr is not None and hasattr(v_attr, "keys"):
            name = f"{variant}_params"
            emit = diff_params(dict(_variant_params(cls, "default")), base)
        else:
            name = (
                f"{variant}_params"
                if variant and variant != "default"
                else "default_params"
            )
            emit = base
        return _emit(
            emit,
            name=name,
            precision=_precision_map(ui),
            include_ui=bool(req.get("include_ui", False)),
            wrap="mappingproxy" if req.get("wrap") == "mappingproxy" else "dict",
        )

    def far_field_metrics(req: dict, cancel=None) -> dict:
        # Scalar metrics for the pattern-compare table and the 3-D max readout.
        # Uses the same builder setup as momwire_solve and the momwire engine
        # (so the numbers match the lobe on screen), then searches the pattern
        # for its peak: horizon included, the lower hemisphere in free space,
        # refined off the 1° grid (issue #1669). The live row usually gets
        # these off its solve instead (AK#1727, `capture_solved_metrics`),
        # which must stay the same builder setup as this.
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        _apply_plane(builder, req)
        eng = _make_momwire_engine(req, builder, cancel=cancel)
        return _metrics_from_gain(eng.gain_evaluator(), meas_freq)

    def engine_metrics(req: dict, solver: str) -> dict:
        # The same metrics on a card-deck engine (AK#1894), read as the CLI
        # reads a pattern cell (`analysis_run._run_patterns`): the engine's
        # `metrics.source_for` -- its 1-degree far-field grid, or NEC-5's RP
        # runs -- through `metrics.table_values`, so a cell's table comes from
        # the engine that solved it. Same builder setup as `_engine_solve`.
        from antennaknobs import metrics as mx
        from antennaknobs.far_field import ring_lobes

        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        _apply_plane(builder, req)
        eng = _SEAMS_BY_SOLVER[solver].make_engine(req, builder)
        source = mx.source_for(eng)
        metrics = mx.table_values(source)
        if metrics.get("takeoff_deg") is not None:
            # Every azimuth sharing the peak (AK#2094), off the same source.
            metrics.update(ring_lobes(source.gain, metrics))
        metrics["measurement_freq_mhz"] = meas_freq
        return metrics

    def nec_export(req: dict, cancel=None) -> str:
        # Same builder construction as pynec_solve, then serialise to a NEC2
        # card deck. Ground/freq mirror what the live solve uses so the
        # downloaded deck matches the antenna the user is viewing.
        from antennaknobs.nec_export import export_nec as _export_nec

        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        ground = _ground_for_engine(req) or "free"
        if isinstance(ground, tuple) and ground[0] == "terrain":
            # A NEC deck can't carry the facet model (and the GD card is
            # silently ignored under RP 0 anyway — see
            # scripts/bench_levee_bracket.py): export the crest medium as
            # the flat finite ground the impedance solve uses.
            ground = ("finite",) + ground[1].crest_medium
        # QRZ #170: the slot's radius too, so the deck is the antenna solved.
        # A network is spelled in the deck at this one frequency (AK#2403).
        return _export_nec(
            builder,
            ground=ground,
            freq=meas_freq,
            wire_radius=_slot_wire_radius(req),
            networks=True,
            # A network's deck measures the antenna with a solve: hosted, it
            # runs only under the server's solve gate, whose token this is
            # (`server._gated_deck_write`); without one it is refused.
            cancel=cancel,
            require_gate=_HOSTED,
        )

    def nec4_export(req: dict, cancel=None) -> str:
        # The NEC-4 twin of `nec_export` (AK#1803): the same builder and ground
        # construction, written in `export_nec`'s NEC-4.2 dialect, which serves
        # the buried and graded designs the NEC-2 deck refuses. Writing a deck
        # runs no NEC-4.2, so no binary is looked for, and the item is offered
        # on the hosted app as everywhere else.
        from antennaknobs.nec_export import export_nec as _export_nec

        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        # The NEC-4.2 slot's own ground (`_make_nec42_engine`), so the file is
        # the deck that slot would run; terrain is its crest medium there too.
        return _export_nec(
            builder,
            ground=_pynec_ground_spec(req),
            freq=meas_freq,
            wire_radius=_slot_wire_radius(req),
            dialect="nec42",
            sommerfeld=_nec42_sommerfeld(req),
            networks=True,
            cancel=cancel,
            require_gate=_HOSTED,
        )

    def ssn_export(req: dict) -> str:
        # The design as a SimNEC circuit (AK#1539), so the round trip to SimNEC
        # needs no terminal — which on the packaged workbench means it is
        # possible at all. Same builder construction as `nec_export` above, so
        # the circuit carries the antenna on screen at its frequency and
        # ground, not the design's defaults.
        #
        # No sweep is armed: the Generator's frequency is the solve frequency,
        # and the band the workbench sweeps is not part of a solve request. The
        # CLI's --sweep is where that lives.
        #
        # Needs no PyNEC: the writer builds a PyNECEngine for its geometry and
        # network reduction and never runs it, and that class imports the
        # library optionally (the bundle ships none, by the #1354 licence
        # argument). Raises SsnUnsupported — a NotImplementedError — for a
        # design SimNEC's cascade cannot represent; the endpoint turns that
        # into a stated reason rather than an error.
        from antennaknobs.simnec_export import export_ssn as _export_ssn

        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        ground = _ground_for_engine(req) or "free"
        if isinstance(ground, tuple) and ground[0] == "terrain":
            # As in nec_export: SimNEC's NEC block cannot carry the facet
            # model, so the crest medium the impedance solve used goes in.
            ground = ("finite",) + ground[1].crest_medium
        return _export_ssn(
            builder,
            freq_mhz=meas_freq,
            ground=ground,
            wire_radius=_slot_wire_radius(req),
        )

    def nec5_export(req: dict, cancel=None) -> str:
        # The NEC-5 twin of `nec_export` (#1389). Same builder construction, so
        # the deck matches the antenna on screen, and the SAME writer the corpus
        # tool's `catalog-nec5/` is built with — a download of a design at a
        # catalog rung and ground is byte-equal to the file that zip ships for
        # it, which is the gate on this feature.
        #
        # No NEC-5 binary is needed and none is looked for: `require_exe=False`
        # is the writer mode (#1376). Offering this only when $NEC5_EXE resolves
        # would withhold the file from exactly the person who needs it — the one
        # without the engine on this machine (decision 1 on #1389).
        from antennaknobs.nec5_export import export_nec5 as _export_nec5

        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        ground = _nec5_ground_spec(req)
        # QRZ #170: the slot's radius reaches the deck as it reaches the solve.
        # At the field's untouched 0.0005 ("auto") nothing moves and no note is
        # written, so the #1389 byte-equality with the catalog file holds; an
        # override says so in the header, since the file is then no catalog's.
        wire_radius = _slot_wire_radius(req)
        return _export_nec5(
            builder,
            ground=ground,
            freq=meas_freq,
            design=name,
            rung=_catalog_rung(cls, builder),
            ground_name=_catalog_ground_name(ground),
            note=(
                ""
                if wire_radius == 0.0005
                else f"wire radius {wire_radius:g} m (the solver slot's override)"
            ),
            wire_radius=wire_radius,
            networks=True,
            cancel=cancel,
            require_gate=_HOSTED,
        )

    def schematic_svg(req: dict) -> str | None:
        # Same builder construction as the live solve, so the schematic's
        # component labels (lengths, C/L values, turns ratios) match the
        # knobs on screen. No solve happens — build_network() plus the
        # schemdraw render is milliseconds, cheap enough to refetch on
        # every knob change like the geometry preview. None (not a raise)
        # for a plain build_wires antenna: "no feed circuit" is an answer,
        # not an error, and it can only be told by building the builder —
        # the base class defines build_network() returning None, so the
        # override cannot be detected statically on cls.
        from antennaknobs.schematic import lower, render_svg

        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        net = builder.build_network()
        if net is None:
            return None
        # Budget fold-in (issue #652): still no solve here — the frontend
        # echoes the latest solve's structural (key, watts) rows and input
        # power, and each block gets its burn drawn where it happens.
        budget, p_in = _req_budget(req)
        # A picked plane (issue #652 c) draws as a marker on the FULL chain
        # with the disconnected upstream dimmed — lower() quietly ignores a
        # name the chain doesn't visit, so no validation needed here.
        plane = req.get("plane")
        plane = plane if isinstance(plane, str) else None
        # "currentColor": the frontend inlines the SVG, so strokes/text
        # inherit the app theme's CSS colour (see render_svg's docstring).
        # An imported deck's fixed NT cards hold at its FR frequency, which
        # labels an L network's C and L the way EZNEC shows them (AK#1890).
        nt_freq = getattr(
            getattr(builder, "file_deck_parsed", None), "nt_frequency_mhz", None
        )
        return render_svg(
            lower(
                net,
                title=name,
                budget=budget,
                p_in=p_in,
                plane=plane,
                nt_freq_mhz=nt_freq() if callable(nt_freq) else None,
                freq_mhz=meas_freq,
            ),
            color="currentColor",
        )

    def momwire_sweep(req: dict, freqs_mhz: list[float], cancel=None):
        builder = _build_builder(cls, req)
        # Built at the request's own measurement frequency, as the live
        # solve and `momwire_bands` are, the same whichever chunk of the
        # sweep this is: impedance_sweep overrides k per point, but a design
        # that reads freq for anything else (a self-tuning tuner that tunes
        # at ``freq``) would otherwise be rebuilt per CHUNK at that chunk's
        # first frequency, retuning at each and drawing a curve that depends
        # on the chunking. Geometry is fixed across the sweep; honour the
        # request's design_freq so the sweep sees the same antenna the live
        # solve sees.
        design_freq, meas_freq = _req_freqs(req)
        builder.freq = meas_freq
        if has_design_freq:
            builder.design_freq = design_freq
        # A sweep at a picked plane sweeps THAT plane's impedance — the
        # curve the measured overlay lands on (issue #652 c).
        _apply_plane(builder, req)
        eng = _make_momwire_engine(req, builder, cancel=cancel)
        zs = np.asarray(eng.impedance_sweep(list(freqs_mhz)))
        fill_report = eng.fill_report()
        # Open-circuited points sweep through as inf; clamp for JSON.
        zs = np.where(np.isfinite(zs), zs, complex(Z_OPEN_OHMS, 0.0))
        # MomwireEngine.impedance_sweep returns (n_freqs, n_feeds).
        primary = zs[:, 0]
        re = primary.real.tolist()
        im = primary.imag.tolist()
        if hints()["multi_feed"] and zs.shape[1] > 1:
            feeds_re = zs.real.tolist()  # (n_freqs, n_feeds) list of lists
            feeds_im = zs.imag.tolist()
            return SweepChunk((re, im, feeds_re, feeds_im), fill_report)
        return SweepChunk((re, im), fill_report)

    def momwire_bands(req: dict, freqs_mhz: list[float], cancel=None) -> dict:
        """AK#1901: one multi-band /optimize evaluation -- ONE build of the
        request's design solved at every frequency in ``freqs_mhz``.

        The build is at the request's own measurement frequency (as the live
        solve's), the same whichever bands are asked for, so every band of
        every evaluation sees one geometry and one mesh, and a band's own
        ``freq`` param is never moved to evaluate another band. Each band is
        then a point of the engine's vectorized ``impedance_sweep`` (the
        frequency sweep's own path). ``zs`` is (n_freqs, n_feeds) at every
        port, whatever the design's multi-feed hint says: a band may be read
        at any feed."""
        z0 = request_z0(req, hints()["target_z0"])
        design_freq, meas_freq = _req_freqs(req)
        builder = _solve_builder(req)
        _apply_plane(builder, req)
        eng = _make_momwire_engine(req, builder, cancel=cancel)
        t0 = time.perf_counter()
        zs = np.asarray(eng.impedance_sweep(list(freqs_mhz)), dtype=np.complex128)
        solve_ms = (time.perf_counter() - t0) * 1e3
        if zs.ndim == 1:
            zs = zs.reshape(len(freqs_mhz), -1)
        return {
            "zs": zs,
            "z0_ohms": z0,
            "tuner": [tuner_holding_match(eng, float(f)) for f in freqs_mhz],
            "solve_ms": solve_ms,
        }

    # Static fields served by /examples. Built-ins prime hints() now (eager,
    # unchanged behaviour); user designs ship provisional values — overrides if
    # declared, else neutral defaults — and the real values arrive with the
    # first solve/geometry response (see the closures above).
    if defer_hints:
        field_multi_feed = (
            bool(multi_feed_override) if multi_feed_override is not None else False
        )
        # No view override and hints deferred → leave it None rather than
        # guessing "xy". The frontend keeps the current camera until the first
        # geometry/solve response carries the real auto-detected view, instead
        # of snapping to a wrong "xy" and then flipping when the preview lands.
        field_default_view = str(view_override) if view_override is not None else None
        field_default_backend = None
        # Provisional None for deferred (user) designs: every backend tab
        # stays enabled, and a PortAtEnd user design surfaces the solver's
        # hard error through the normal solve-error banner instead.
        field_requires_backends = None
        field_backend_restriction = None
        # Deferred (user) designs: False rather than None, on
        # `requires_backends`' precedent — an unmeasured design gets every
        # control enabled and the solver's own error if it is wrong. The
        # panel treats False as "no note", which is the same non-claim.
        field_has_stepped_radius_junction = False
        field_has_buried_wire = False
    else:
        h = hints()
        field_multi_feed = h["multi_feed"]
        field_default_view = h["default_view"]
        field_default_backend = h["default_backend"]
        field_requires_backends = h["requires_backends"]
        field_backend_restriction = h["backend_restriction"]
        field_has_stepped_radius_junction = h["has_stepped_radius_junction"]
        field_has_buried_wire = h["has_buried_wire"]

    return AntennaExample(
        name=name,
        label=name.replace("_", " "),
        builder_cls=cls,
        momwire_solve=momwire_solve,
        momwire_sweep=momwire_sweep,
        momwire_bands=momwire_bands,
        momwire_geometry=momwire_geometry,
        count_basis=count_basis,
        default_backend=field_default_backend,
        requires_backends=field_requires_backends,
        backend_restriction=field_backend_restriction,
        has_stepped_radius_junction=field_has_stepped_radius_junction,
        has_buried_wire=field_has_buried_wire,
        # Static ui_params pin, never derived — safe to read eagerly even for
        # deferred (user) designs, unlike the geometry hints above.
        converged_feed_suggested=bool(
            _ui_scalar(dp, "converged_feed_suggested", False)
        ),
        # Same static-pin contract: the buried-wire designs declare
        # "sommerfeld" so the frontend never seeds them onto the refl-coef
        # wall (see AntennaExample.ground_requirement).
        ground_requirement=(
            str(gr) if (gr := _ui_scalar(dp, "ground_requirement", None)) else None
        ),
        # AK#1432: what a file design's deck says about ground, and that its
        # wires carry their own counts. `ground_medium` is a dict, which
        # `_ui_scalar` deliberately skips, so it is read directly.
        ground_seed=(str(gs) if (gs := _ui_scalar(dp, "ground_seed", None)) else None),
        ground_medium=_ui_medium(dp),
        ground_card=(str(gc) if (gc := _ui_scalar(dp, "ground_card", None)) else None),
        fixed_segment_counts=bool(_ui_scalar(dp, "fixed_segment_counts", False)),
        extended_kernel_default=bool(_ui_scalar(dp, "extended_kernel_default", False)),
        pynec_solve=pynec_solve,
        pynec_build=pynec_build,
        pynec_pattern_excite=pynec_pattern_excite,
        opennec_solve=opennec_solve,
        opennec_build=opennec_build,
        nec5_solve=nec5_solve,
        nec5_pattern=nec5_pattern,
        nec2_solve=nec2_solve,
        nec2_pattern=nec2_pattern,
        nec42_solve=nec42_solve,
        nec42_pattern=nec42_pattern,
        nec5_export=nec5_export,
        nec_export=nec_export,
        nec4_export=nec4_export,
        ssn_export=ssn_export,
        schematic_svg=schematic_svg,
        solve_builder=_solve_builder,
        params_source=params_source,
        far_field_metrics=far_field_metrics,
        engine_metrics=engine_metrics,
        multi_feed=field_multi_feed,
        param_schema=param_schema,
        result_schema=result_schema,
        bands=bands,
        meas_freq_range_mhz=tuple(meas_range) if meas_range else None,
        sweep_policy=sweep_policy,
        sweep_range=_served_sweep_range(dp),
        default_view=field_default_view,
        default_freq=float(dp["freq"]) if "freq" in dp else None,
        default_design_freq=(float(dp["design_freq"]) if has_design_freq else None),
        has_design_freq=has_design_freq,
        variants=variants,
        variant_values={
            v: _serialize_param_values(_strip_ui(_variant_params(cls, v)))
            for v in variants
        },
        variant_ui=variant_ui,
        notes=str(notes) if notes else None,
        note_lists=_note_lists(dp, notes),
        layout=grid_layout,
    )


# ---------------------------------------------------------------------------
# Registration entrypoint
# ---------------------------------------------------------------------------


def list_designs() -> list[str]:
    """Discover every Builder file under designs/.

    Every design lives in a family subpackage (`dipoles/`, `loops/`,
    `arrays/`, …) and registers under the dotted path the user sees in
    the UI (`dipoles.invvee`) — the same convention as the Python import
    path, minus the leading `antennaknobs.designs.`. The dotted name
    is what `register_all` feeds back to importlib too. Any bare top-level
    `*.py` (none today) would register under its stem.
    """
    names: list[str] = []
    for p in sorted(DESIGNS_DIR.glob("*.py")):
        if p.stem.startswith("_"):
            continue
        names.append(p.stem)
    for sub in sorted(d for d in DESIGNS_DIR.iterdir() if d.is_dir()):
        if sub.name.startswith("_") or sub.name == "__pycache__":
            continue
        for p in sorted(sub.glob("*.py")):
            if p.stem.startswith("_"):
                continue
            names.append(f"{sub.name}.{p.stem}")
    return names


def register_all() -> list[str]:
    """Walk designs/ and register one AntennaExample per Builder class.

    Returns the list of design names that registered successfully. Any
    individual failure is swallowed and logged (a single broken design
    must not take down the whole web UI).
    """
    registered: list[str] = []
    for name in list_designs():
        try:
            mod = importlib.import_module(f"{DESIGNS_PKG}.{name}")
        except Exception as exc:  # noqa: BLE001 — registry walk: one broken design must not take down the whole web UI
            print(f"[adapter] skip {name}: import error: {exc!r}")
            continue
        cls = getattr(mod, "Builder", None)
        if cls is None:
            continue
        try:
            cls()  # smoke-test that default_params constructs cleanly
            register(_make_example(name, cls))
            registered.append(name)
        except Exception as exc:  # noqa: BLE001 — same walk — a design whose default_params will not construct is skipped and logged
            print(f"[adapter] skip {name}: {exc!r}")
    return registered


# Derived from the specs rather than restated: `auto_when_null` is the fact,
# and this set is a view of it. A second literal here is how the two drift.
_AUTO_WHEN_NULL = frozenset(
    k for k, spec in _OPTION_SPECS.items() if spec.auto_when_null
)


# Retired backend names a saved session or an old client may still carry,
# mapped to what they mean now (#1006 G2-6). Served rather than hand-held in
# the frontend, which had `name === "triangular" ? "bs2" : name` inline —
# the last engine-name branch in that file.
#
# `_make_momwire_engine` already tolerates a retired name on the SOLVE path by
# falling back to bs2; this is the same fact said once, on the way out, so
# the picker resolves the old name to the right TAB rather than silently
# solving something the UI is not showing.
#
# The spellings momwire#2091 renamed (`bspline` -> `bs2`, `razor-2p` ->
# `razor2p`, `sinusoidal-galerkin` -> `sg`) ride the same table, derived from
# the one alias table (`engine_names`), so a slot saved under an old name
# opens on the same tab and a stale client's request solves the same basis.
_BACKEND_ALIASES = {
    "triangular": "bs2",
    **{
        old: new
        for old, new in engine_names.DEPRECATED_NAMES.items()
        if new in _MOMWIRE_MODELS
    },
}


def backend_aliases() -> dict[str, str]:
    """Retired backend names -> the name that supersedes each."""
    return dict(_BACKEND_ALIASES)


def request_model(req: Mapping, default: str = "bs2") -> object:
    """The request's ``momwire_model`` (``default`` when it names none),
    with a deprecated or retired backend name read as the name it now is."""
    model = req.get("momwire_model", default)
    if isinstance(model, str):
        return _BACKEND_ALIASES.get(model, model)
    return model


# The stock A/B/C solver slots, served so the frontend names no engine.
#
# These are PRODUCT choices with measured reasons, which is why they are a
# table rather than something derived from the roster: "the first dense
# backend" would be an accident, and the N values below are census results.
_DEFAULT_SLOTS = (
    # A is the default working solver: B-spline d=2 — most accurate per
    # unknown, converged at a small odd N (interior knot at the feed), and its
    # impedance solve honours finite grounds. N=15 per the basis-convergence
    # census (docs/status/2026-07-20): within 2% of the basis-agreed limit on
    # 50/66 scorable designs, patterns within 0.05 dB of the fine-mesh
    # reference, ~35% faster ticks. Odd parity keeps the feed's interior knot.
    {"slot": "A", "backend": "bs2", "n_per_wire": 15, "model": {}},
    # B is the cross-check basis: d=1 needs a larger N to reach the same
    # answer, which is what makes agreement with A a second opinion rather
    # than the same solve twice. N=20 trades tightness for speed.
    {"slot": "B", "backend": "bs2", "n_per_wire": 20, "model": {"degree": 1}},
    {"slot": "C", "backend": "pynec", "n_per_wire": None, "model": {}},
)


def default_slots() -> list[dict]:
    """The stock A/B/C seeds. A seed naming a backend this server does not
    serve is the frontend's to fall back on — the same tolerance a parked
    terrain preset gets (#560, #429)."""
    return [dict(s) for s in _DEFAULT_SLOTS]


# The axes a tab's COMPOSITION LINE states, in reading order (#1006 G2-7).
#
# Six of the seven. `charge_support` is omitted because it is a FUNCTION OF
# BASIS today — bspline-1/bspline-2 imply "spline", sinusoidal-3term/tent
# imply "basis-implied" — so a segment for it restates the basis segment in
# other words. Measured, not assumed, and pinned by
# test_composition_line_1006.py::test_charge_support_is_still_a_function_of_basis:
# if it ever varies independently, that test fails and this list should gain
# it rather than the line quietly staying wrong.
#
# The DERIVED axes (`ground_model`, `wire_position`) are absent for the reason
# they are never controls either: they describe the deck a solver can be
# pointed at, not how the solver is built. A line about the engine that
# changed when you switched design would be describing the wrong thing.
_COMPOSITION_AXES = (
    "basis",
    "testing",
    "kernel",
    "quadrature",
    "solve_strategy",
    "feed_model",
)


# Which AXIS VALUE each bound kwarg pins its axis to (#1006 G2-7).
#
# `bound` is keyed by constructor kwarg (`nec5_quadrature: True`); a
# composition line needs the axis VALUE ("nec5") to look up its phrase. That
# translation is engine vocabulary and is resolved here, not in the client —
# the frontend briefly did it and the no-engine-name grep caught it, because
# "nec5" is BOTH a backend name and a quadrature value and the ambiguity is
# exactly the sort a client should not be adjudicating.
_BOUND_AXIS_VALUES = {
    ("nec5_quadrature", True): ("quadrature", "nec5"),
    ("nec5_quadrature", False): ("quadrature", "converged"),
    ("extended_kernel", True): ("kernel", "extended"),
    ("extended_kernel", False): ("kernel", "reduced"),
}


def _bound_axes(spec) -> dict[str, str]:
    """Axis -> the value this preset pins it to. Empty when nothing is bound."""
    out = {}
    for kwarg, value in (spec.bound or {}).items():
        hit = _BOUND_AXIS_VALUES.get((kwarg, value))
        if hit is not None:
            out[hit[0]] = hit[1]
    return out


def composition_axes() -> list[str]:
    """The axes a composition line states, in reading order."""
    return list(_COMPOSITION_AXES)


# Axis value -> the phrase a composition line uses for it (#1006 G2-7).
#
# momwire's axis values are its own vocabulary ("bspline-2", "refl-coef");
# a line a user reads needs English. That mapping is UI COPY ABOUT ENGINES,
# so it lives here rather than in the client, on the same argument as
# `gate_label` and the served slot seeds — and the frontend's no-engine-name
# grep test is what keeps it here.
#
# Phrasing rules, so additions stay consistent:
#   * lower case except proper names (Galerkin, NEC), because the segments
#     read as a sentence rather than as labels;
#   * say the QUANTITY where the raw value is a bare number ("degree 2", not
#     "2"), since a lone digit in a list of words reads as noise;
#   * name what the thing IS, not what it is called internally ("two-point
#     quadrature", not "nec5").
_AXIS_VALUE_LABELS = {
    "basis": {
        "bspline-1": "degree 1",
        "bspline-2": "degree 2",
        # momwire#883. Terse like its siblings ON PURPOSE: a segment here is
        # one clause of a sentence the user reads ("spline basis, degree 3,
        # Galerkin, ..."), and the phrasing rules above keep it readable.
        # Degree 3 got its tab on 2026-09-10 (antennaknobs#1254, Steve's
        # call) once momwire#999 put its same-edge moments on the C++ path —
        # the 5-10x numpy-path cost that kept it off the tabs is gone.
        "bspline-3": "degree 3",
        "sinusoidal-3term": "3-term sinusoidal",
        "tent": "tent",
        "pulse": "pulse expansion",
    },
    "testing": {
        "galerkin": "Galerkin",
        "point-matching": "point-matched",
        "path": "path-tested",
    },
    "kernel": {"extended": "extended kernel", "reduced": "reduced kernel"},
    "quadrature": {
        "converged": "converged quadrature",
        "nec5": "two-point quadrature",
    },
    "solve_strategy": {
        "dense": "dense",
        "aca": "ACA",
        "element-block": "element-block",
        # momwire#1029 (issue #1567): terse like its siblings,
        # never "rotational symmetry" — that phrase is the CHECKBOX's label,
        # which already exists once; the composition line names the AXIS
        # VALUE, the same register "dense"/"ACA" are in.
        "sector": "sector",
    },
    "feed_model": {
        "segment-gap": "segment gap",
        "point-gap": "point gap",
        "node-port": "node port",
    },
    "charge_support": {
        "spline": "spline charge",
        "basis-implied": "basis-implied charge",
        "dual-cell": "dual-cell charge",
    },
}


def axis_value_labels() -> dict[str, dict[str, str]]:
    """Axis value -> the phrase a composition line uses."""
    return {a: dict(v) for a, v in _AXIS_VALUE_LABELS.items()}


# The server env that seeds each speed switch's unset request. The frontend
# sends every option it shows, so an unset request never reaches the engine
# from the app; the seed only takes effect there if the served default
# carries it. An explicit off in a request still wins.
_SEED_ENVS = {
    "pair_reuse": "ANTENNAKNOBS_PAIR_REUSE",
    "fill_reuse": "ANTENNAKNOBS_PYNEC_FILL_REUSE",
    **FEATURE_SWITCHES,
}


def _seeded_default(key: str, default):
    """The served default of option ``key``: its server seed when set (``1``
    or ``on`` ticks it, any other value unticks it, so a seed can turn off
    a feature momwire runs by default), else ``default``."""
    env = _SEED_ENVS.get(key) or FEATURE_SWITCHES.get(key)
    seeded = None if env is None else seed_value(env)
    # A seed never turns ON a feature over the drift line, but may always
    # turn one off: a default-on correction (momwire's `corrects`) included.
    if seeded and key in FEATURE_SWITCHES and not feature_seedable(key):
        return default
    return default if seeded is None else seeded


def model_option_specs() -> dict[str, dict]:
    """Every solver knob, described once, for a generic renderer (#1006 G2-6).

    Served flat and keyed by kwarg — a backend's `model_kwargs` names which of
    these apply to it. That split is deliberate: the DESCRIPTION of `degree`
    (an integer in [1, 3], captioned "degree") is the same fact for every
    backend that takes it, and copying it into each roster row would be the
    per-engine duplication G2-6 is removing, re-created one level down.

    `shown_when` is UI gating only. A genuine refusal — the extended kernel
    against singular enrichment — is momwire's to state and travels in the
    served `constraints` (momwire#888); nothing here may encode one.
    """
    out = {}
    for key, spec in _OPTION_SPECS.items():
        row = {
            "kind": spec.kind,
            "label": spec.label,
            "default": _seeded_default(key, spec.default),
            "auto_when_null": spec.auto_when_null,
            "shown_when": spec.shown_when,
            "gate_label": spec.gate_label,
            "gate_on_value": spec.gate_on_value,
            "shown_when_value": spec.shown_when_value,
            "description": spec.description,
        }
        if spec.kind in ("int", "float"):
            # The RENDER bounds, falling back to the sanitiser's. What the
            # control offers, never what the endpoint merely tolerates —
            # `feed_smoothing_factor` differs by 10x, and a renderer given the
            # looser pair would widen the knob and change its step.
            row["min"] = spec.lo if spec.render_lo is None else spec.render_lo
            row["max"] = spec.hi if spec.render_hi is None else spec.render_hi
            row["step"] = spec.step if spec.render_step is None else spec.render_step
            row["allow_none"] = spec.allow_none
            # Served too, so a client can tell "the server would take this"
            # from "the control offers this" — the sweep UI and the API docs
            # both want the wider pair.
            row["accepts_min"] = spec.lo
            row["accepts_max"] = spec.hi
        if spec.kind == "enum":
            row["values"] = list(spec.values)
        if key == "sommerfeld":
            row["default"] = _seeded_sommerfeld_word()
        out[key] = row
    return out


def _seeded_sommerfeld_word() -> str:
    """The menu word `[engines] nec42_sommerfeld` seeds. A bad value in the
    file is reported by the settings loader (`web.settings`) and by the solve
    (`_nec42_sommerfeld`); the menu stays on the stock word rather than break
    /capabilities."""
    from antennaknobs.settings_file import nec42_sommerfeld

    try:
        n = nec42_sommerfeld()
    except ValueError:
        n = None
    return _SOMMERFELD_CHOICES[(n or 2) - 2]
