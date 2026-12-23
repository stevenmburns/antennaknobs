"""Base types for the antenna-example registry.

An `AntennaExample` bundles everything the web layer needs to serve one
geometry: parameter schema, momwire solve/sweep, and pynec build/solve. Any
callable left as None signals the backend doesn't support that operation
for this geometry.

Keeping these as plain callables (rather than a class hierarchy) means
each example module is a flat file of functions plus one EXAMPLE = ...
assignment at the bottom — easy to read, easy to delete.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Tuple, Union

# The band table and the sweep policy live with the rule that reads them
# (`frequency_range.design_range`), which the CLI imports without this
# registry; re-exported here, where the examples have always found them.
from ...frequency_range import (
    DEFAULT_AMATEUR_BANDS,
    DEFAULT_SWEEP_POLICY,
    BandSpec,
    SweepPolicy,
)

# A pynec "build" returns the dict-of-context-plus-derived-geom that both
# solve() and pattern() consume — see web/pynec_backend.py for the shape.
PynecBuildFn = Callable[[dict], dict]

# momwire solve / pynec solve: take a request dict, return the response dict
# the frontend renders.
SolveFn = Callable[[dict], dict]

# momwire sweep: take a request dict + frequency list. Single-feed geometries
# return (re, im) — two parallel lists of input impedance. Multi-feed
# geometries (bowtie 1×2) return (primary_re, primary_im, feeds_re,
# feeds_im) where feeds_* is (n_freqs × n_feeds). The sweep endpoint
# detects the tuple length to know which shape it got.
SweepResult = Union[
    Tuple[list[float], list[float]],
    Tuple[list[float], list[float], list[list[float]], list[list[float]]],
]
SweepFn = Callable[[dict, list[float]], SweepResult]

# pynec pattern excitation: drive the NEC context using the build dict's
# feed metadata. Single-feed default lives in web.pynec_backend.pattern();
# multi-feed examples (bowtie) supply their own (e.g. two ex_card calls).
PynecPatternExciteFn = Callable[[dict, float], None]  # (build, freq_mhz)


@dataclass(frozen=True)
class ParamSpec:
    """One UI-exposed parameter for a geometry.

    Served from `GET /examples` so the frontend can render parameter
    controls generically — one ParamForm component reads the schema and
    builds the matching <input> elements without per-antenna JSX.

    `visible_when` makes a parameter conditional on another's value:
    e.g. yagi's director_spacing_wavelengths slider only appears when
    n_directors > 0. The dict is shaped {name, op, value}; ops include
    "eq", "ne", "gt", "ge", "lt", "le".

    `kind` switches the input type:
      - "float": continuous slider (use min/max/step)
      - "int": integer slider (use min/max/step=1)
      - "bool": checkbox
      - "enum": <select> dropdown; supply `enum_options`
    Bowtie's phase_lr_deg uses a signed range — kind="float" with min<0.

    For "enum" params, `enum_options` is a tuple of free-form dicts. Each
    dict must have at least {"value", "label"}; antennas can attach
    arbitrary extra keys to drive related controls. Fan_dipole's per-band
    `band_id` carries {"value": "20m", "label": "20m", "freq_min": 14.0,
    "freq_max": 14.35, "freq_default": 14.175} so a sibling freq slider
    can read its bounds + default off the active band.

    `range_from_enum_option` lets a slider's min/max/step come from the
    currently-selected enum value of a sibling param. Shape:
    {"param": <enum_param_name>, "min_key": <key>, "max_key": <key>}.

    `on_change_set` is a side-effect rule: when this enum changes value,
    write a sibling param using a key from the new enum option. Shape:
    {"set": <sibling_name>, "from_enum_key": <key>}. Fan_dipole's
    band_id uses {"set": "freq", "from_enum_key": "freq_default"} so
    flipping the band pulldown snaps the freq slider to that band's
    centre.

    `linked_to_design_freq` means this param's value also drives the
    global designFreq state on the frontend. Fan_dipole uses it on
    `bands[0].freq` so the first band's frequency stays the antenna's
    design frequency without a separate global slider.

    `link_meas_freq_to_param` is the flat-schema sibling of
    ParamGroupSpec.link_meas_freq_to_param: when this scalar slider
    moves, push the current value of the named sibling param into the
    global measFreq state (gated by the frontend's linkMeas toggle).
    Used by multi-band antennas with parallel `length_NN` / `freq_NN`
    params so dragging length_20 jumps the measurement-freq slider to
    the 20m band's freq. A self-reference (param links to itself, e.g.
    freq_20 → freq_20) is the natural way to mark "this slider's own
    value is a measurement-frequency anchor".
    """

    name: str
    label: str
    default: Any
    kind: str = "float"  # float | int | bool | enum
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    precision: int = 3  # decimal places shown in the value readout
    unit: Optional[str] = None  # rendered next to the value: "°", "m", "λ", etc.
    visible_when: Optional[dict] = None  # {"name": ..., "op": ..., "value": ...}
    enum_options: Optional[tuple[dict, ...]] = None
    range_from_enum_option: Optional[dict] = None
    on_change_set: Optional[dict] = None
    linked_to_design_freq: bool = False
    link_meas_freq_to_param: Optional[str] = None
    sweepable: bool = False
    # Optional explicit placement in the param grid, opting this knob out
    # of the default auto-flow packing. Shape: {"row", "col", "row_span",
    # "col_span"} — all optional ints, 1-indexed (CSS grid lines). The
    # frontend maps them straight onto grid-row / grid-column so a design
    # can lay its knobs out in a deliberate row/column arrangement. Pairs
    # with AntennaExample.layout["columns"], which fixes the grid's column
    # count so these positions are stable rather than width-dependent.
    # Authored under ui_params[<param>]["layout"]; None keeps auto-flow.
    layout: Optional[dict] = None
    # One sentence, rendered as the control's native `title` tooltip in place
    # of the default "label · param: name" (AK#1709) — SY knobs use it to
    # carry the deck's own comment ("Height tower") while the knob itself
    # shows the short SY spelling ("hgh"). Optional and generic — most knobs
    # carry none — so adding it here never touches an existing spec.
    description: Optional[str] = None
    # True when min/max are the adapter's own window round the default (the
    # design's ui_params declares no min AND max): the slider's travel, not a
    # range the design chose. The workbench then defaults the knob's Optimize
    # range to +/-20 % of its value, as `optimize` on the command line does
    # (band_opt.DEFAULT_SPAN), rather than to the whole window.
    auto_range: bool = False
    # What the knob MEANS (`analyses.ROLES`), from ui_params[<param>]["role"]:
    # "density" marks the mesh-density knob an imported deck declares. The
    # frontend leaves it out of a pattern family's knob list (a family over
    # density is refused, `analyze`'s `density_moved`).
    role: Optional[str] = None
    # How the knob's sweep starts (AK#1975), from ui_params[<param>]["sweep"]
    # after `knob_sweep.sanitize_sweep_hint`: any of lo / hi / points / log.
    # None: the generic default (the slider's range, 11 linear points).
    sweep: Optional[dict] = None
    # An imported file's knob whose whole-number reading the reader may
    # switch (AK#2297): True while it takes whole numbers, False once
    # switched to decimals. None for every other knob -- a design's own int
    # param is whole by the design's choice, not by an import's guess.
    whole_numbers: Optional[bool] = None


@dataclass(frozen=True)
class ParamGroupSpec:
    """A repeating section of params, count-controlled by another param.

    Used for multi-band / multi-element antennas where each band (or
    element) carries its own set of knobs. Fan_dipole is the first user
    (one group per band: band_id + freq + length_factor). The pattern
    generalises: a trapped multi-bander would have a group with
    {band_id, trap_freq, trap_q}; a multi-band Yagi would have a group
    with {driver_factor, reflector_factor, n_directors, ...} possibly
    containing its own nested director sub-group.

    The schema currently allows nested groups (params is a union type)
    but the frontend only renders one level of nesting in the first
    cut. Adding deeper nesting is a frontend-only change.

    `label_template` is the heading shown above each instance with
    {i} substituted to the 0-indexed instance number, e.g. "band {i}".

    `repeat_count` names a scalar param (kind="int") elsewhere in the
    same schema whose value determines how many instances render.
    `max_repeats` is the absolute cap used for state pre-allocation —
    matching the count param's `max`.
    """

    name: str  # key under which the frontend stores per-instance values
    label_template: str  # e.g. "band {i}" — {i} is the 0-indexed instance
    repeat_count: str  # name of the scalar param that controls how many
    max_repeats: int
    params: tuple[Any, ...]  # tuple[Union[ParamSpec, ParamGroupSpec], ...]
    # Optional per-instance default overrides. Index i applies to
    # instance i; each dict maps {param_name: default_value} and beats
    # the ParamSpec.default for that one instance. Used by fan_dipole
    # so the 5 max bands seed to (20m, 10m, 17m, 12m, 15m) instead of
    # all defaulting to the same band. Tuple length doesn't need to
    # match max_repeats; missing indices fall back to the ParamSpec
    # default.
    default_overrides: tuple[dict, ...] = ()
    # When set, names a param inside `params` (e.g. "freq") whose
    # current per-instance value drives the global measFreq state
    # *every time any leaf in the touched instance changes*. UX
    # rationale: tuning any knob of band i (length factor, t0 factor,
    # ...) signals the user is focused on band i, so the live
    # simulation should track that band's freq. Distinct from
    # ParamSpec.linked_to_design_freq, which is a steady-state link
    # to a single fixed instance (always band 0). This is a
    # per-interaction "follow the user's focus" link, fan_dipole and
    # hexbeam_5band both use "freq".
    # Gated by the frontend's linkMeas toggle.
    link_meas_freq_to_param: Optional[str] = None


@dataclass(frozen=True)
class ResultFieldSpec:
    """One field from the solve response to surface in the result panel.

    The frontend's ResultPanel reads the field by name off the response,
    formats it with `precision`, appends `unit`, and renders one row
    labelled `label`. Scalar number fields only — multi-feed tables
    stay hardcoded for now.
    """

    field: str  # response key, e.g. "arm_len_m"
    label: str
    precision: int = 3
    unit: Optional[str] = None  # rendered after the value: " m", "°", " Ω", ...


@dataclass(frozen=True)
class ResultGroupSpec:
    """A repeating result row, one instance per element of a top-level
    array field on the solve response.

    The number of instances comes from the length of the first inner
    field's array. Each instance renders one row per inner ResultFieldSpec.

    `label_template` supports three substitutions:
      - `{i}`         → 0-based index
      - `{i1}`        → 1-based index
      - `{name:.Nf}`  → result[name][i] formatted as a fixed-N-decimal
                        float; lets the label pull values from sibling
                        arrays (e.g. "band {i1} ({band_freqs_mhz:.2f} MHz)").

    Fan_dipole is the first user: one group over `band_lengths_m`,
    label_template references `band_freqs_mhz` to show the per-band freq
    inline with the per-band length.
    """

    name: str
    label_template: str
    fields: tuple[ResultFieldSpec, ...]


@dataclass(frozen=True)
class AntennaExample:
    name: str
    label: str
    momwire_solve: SolveFn
    momwire_sweep: SweepFn
    # The Builder class this example was made from — the one thing that
    # answers "what does this design do" for a catalog design and a user
    # design in the SAME way. `design_backend_coverage` reads it (#1309):
    # deriving the class from the name instead only ever worked for designs
    # inside the package, because a `user.*` design has no package path.
    #
    # Defaulted (and therefore declared below the required fields) so an
    # example built by hand still constructs; every example `_make_example`
    # produces carries it. A None here means coverage answers empty rather
    # than guessing.
    builder_cls: Optional[type] = None
    # AK#1901: ONE build of the request's design solved at every frequency
    # handed to it, `(req, freqs_mhz, cancel=None) -> {"zs": (n_freqs,
    # n_feeds), "z0_ohms", "tuner", "solve_ms"}` -- what a multi-band
    # /optimize evaluation is. None (a hand-built example) makes the endpoint
    # solve each band through `momwire_solve` instead.
    momwire_bands: Optional[Callable[..., dict]] = None
    # Geometry-only snapshot (wires, feed marker; no solve, no currents) for a
    # fast antenna-shape preview while the real solve runs. Optional so an
    # example without one degrades to "no preview".
    momwire_geometry: Optional[SolveFn] = None
    # Cheap geometry-only count of the wire segments (≈ MoM basis functions /
    # matrix dimension N) a solve request would build, used to reject solves
    # that would allocate an N×N matrix too large/slow for the live engine. None
    # if the geometry can't be built (the real solve surfaces that error). Takes
    # the same req dict as momwire_solve.
    count_basis: Optional[Callable[[dict], Optional[int]]] = None
    # Recommended default solver backend for this design (e.g. "sinusoidal"
    # for a benchmark-class mesh, where every dense solver takes minutes). None lets the
    # UI keep its own default. Surfaced in the /examples schema; the frontend
    # seeds the active slot's backend from it on antenna selection.
    default_backend: Optional[str] = None
    # Backend allowlist when the design is restricted to specific solver
    # backends; None = no restriction. Today: designs with PortAtEnd
    # junction ports report ("bs2",) — only the dense B-spline solver
    # implements junction ports (momwire#172), and NEC-2 has no equivalent
    # card at all (PyNECEngine rejects such designs at construction, issue
    # #579). Derived from the network spec by the adapter, not declared.
    # The frontend disables the other backend tabs for such designs (with a
    # tooltip) and coerces a disallowed active selection on switch; the
    # solvers' hard errors remain the enforcement.
    requires_backends: Optional[tuple[str, ...]] = None
    # The same restriction with its reason attached (antennaknobs#1006 G2-5),
    # so the withhold gate and the disabled-tab tooltip read one SERVED
    # sentence instead of the frontend keeping a hardcoded one per cause.
    # `requires_backends` stays for now: it is what today's frontend reads,
    # and the two collapse to one in the panel PR rather than in a listing
    # change nothing consumes yet.
    backend_restriction: Optional[dict] = None
    # Whether any junction joins wires of DIFFERENT radii. momwire refuses
    # `extended_kernel=True` on such a deck (momwire#398 D2), so the panel
    # notes it on the kernel control before the user solves. Design-dependent
    # and therefore LIVE — re-read on every design change exactly as
    # `requires_backends` is, never checked once at selection.
    has_stepped_radius_junction: bool = False
    # Any conductor below z = 0 (measured from the built geometry, not
    # declared). The design-side input to momwire's buried + extended-kernel
    # refusal (momwire#553). Agrees with `ground_requirement == "sommerfeld"`
    # on today's catalog and is NOT the same fact — that one is a hand-declared
    # statement about the ground model, this is geometry.
    has_buried_wire: bool = False
    # Near-open high-Q feed (antennaknobs#478): the design benefits from the
    # sinusoidal-Galerkin solver's converged (point-gap) feed model, which
    # collapses the cross-basis residual by 2-3 orders on this class
    # (momwire#213). Declared statically in the design's ui_params — it is an
    # empirical classification, not derivable from geometry. The frontend uses
    # it to recommend "Converged" in the Sin-Galerkin feed-model control.
    converged_feed_suggested: bool = False
    # Ground model this design REQUIRES to mean anything, or None for the
    # ordinary no-requirement case. Today's only value: "sommerfeld" —
    # declared statically in the design's ui_params by the buried-wire
    # designs, whose conductors below z = 0 exist only under a Sommerfeld
    # half-space (the web default refl-coef method refuses them by name,
    # a wall the user shouldn't have to hit to discover the requirement).
    # The frontend auto-selects finite ground + the Sommerfeld method when
    # such a design loads and shows a small notice in the ground panel.
    ground_requirement: Optional[str] = None
    # AK#1432 — file designs: the ground the deck itself models, "free" /
    # "pec" / "sommerfeld" / "fast" (the GN finite model), with the GN
    # card's medium as {"eps_r", "sigma"} for the finite two. The frontend
    # seeds the ground switch, type, method and soil from it on selection —
    # a statement of what the file says, distinct from `ground_requirement`
    # (what the physics needs). None for catalog designs.
    ground_seed: Optional[str] = None
    ground_medium: Optional[dict] = None
    # The card a finite seed came from, when the panel's default label would
    # name the wrong one: "NEC-5 GN 0" for a NEC-5 deck, whose GN 0 is
    # Sommerfeld. None otherwise.
    ground_card: Optional[str] = None
    # AK#1432 — the design's wires carry their own segment counts (every
    # deck's GW does), which the solvers honour whatever the slot's N says;
    # the slot label reads "deck's own" instead of a number that does nothing.
    fixed_segment_counts: bool = False
    # AK#1891 — a deck read as NEC-4 or NEC-5 solves with the extended kernel
    # unless the user's switch says otherwise. The frontend's per-slot EK
    # toggle shows this as its default; the server applies it to a request
    # that does not say (`adapter._make_momwire_engine`).
    extended_kernel_default: bool = False
    pynec_build: Optional[PynecBuildFn] = None
    pynec_solve: Optional[SolveFn] = None
    #: OpenNEC twins: the pynec pair's contracts on pyopennec (the PyNEC
    #: engine on another binding). The pattern reuses `pynec_pattern_excite`.
    opennec_build: Optional[PynecBuildFn] = None
    opennec_solve: Optional[SolveFn] = None
    #: NEC-5 twins (issue #825): same request/response contracts as the
    #: pynec pair, backed by the user's licensed binary via $NEC5_EXE.
    nec5_solve: Optional[SolveFn] = None
    nec5_pattern: Optional[SolveFn] = None
    #: NEC-2 twins (issue #1354): the same contracts again, backed by a NEC-2
    #: console binary via $NEC2_EXE. Same physics as the pynec pair reached
    #: over a subprocess instead of a linked GPL library, which is what lets a
    #: distributed bundle offer it.
    nec2_solve: Optional[SolveFn] = None
    nec2_pattern: Optional[SolveFn] = None
    #: NEC-4.2 twins (AK#1603): the same contracts, backed by the user's
    #: licensed NEC-4.2 binary via $NEC42_EXE.
    nec42_solve: Optional[SolveFn] = None
    nec42_pattern: Optional[SolveFn] = None
    #: Render the geometry as a NEC-5 card deck (str) for the current request
    #: (issue #1389). Offered ALWAYS, whatever engines are installed — the
    #: writer needs none — and it serves the buried / ground-contact / graded
    #: designs the NEC-2 writer refuses.
    nec5_export: Optional[Callable[[dict], str]] = None
    # Render the geometry as a NEC2 .nec card deck (str) for the current
    # request (params/variant/freq/ground). None when the design has no
    # faithful native-NEC representation (TL/virtual-driver networks).
    nec_export: Optional[Callable[[dict], str]] = None
    #: The same deck in the NEC-4.2 dialect (AK#1803): NOFILE Sommerfeld cards,
    #: buried wires under GE -1, graded meshes as chained GW cards, EX 6
    #: current sources. Offered always; the writer needs no binary.
    nec4_export: Optional[Callable[[dict], str]] = None
    # Render the design as a SimNEC .ssn circuit (str) for the current request
    # (AK#1539), so the workbench can hand the antenna to SimNEC without a
    # terminal. Needs no PyNEC and no engine. Raises SsnUnsupported (a
    # NotImplementedError) for a design SimNEC cannot faithfully represent —
    # common-mode constructs, non-ladder topologies — which the endpoint
    # reports as a stated reason.
    ssn_export: Optional[Callable[[dict], str]] = None
    # Render the design's build_network() — feedline, tuner, balun, and the
    # port the source sits on — as an SVG circuit schematic for the current
    # request (issue #652). The callable returns None when the design has no
    # network (a plain build_wires antenna — only knowable by building the
    # builder, since the base class defines build_network() returning None):
    # the /schematic endpoint then answers "no feed circuit" instead of
    # drawing an empty picture.
    schematic_svg: Optional[Callable[[dict], Optional[str]]] = None
    # The builder a solve-forming request describes (the request's knobs,
    # measurement and design frequency), built the way every solve builds it.
    # The station rail (web/station_rail_api.py) puts its chain on it. None
    # for an example made without the adapter's closures.
    solve_builder: Optional[Callable[[dict], Any]] = None
    # Serialise the request's current knob values back to a paste-ready
    # Python `default_params = {...}` (or named-variant) block, so the UI can
    # offer a "Copy Python" action that drops straight into a design file.
    # None when the design can't be serialised.
    params_source: Optional[Callable[[dict], str]] = None
    # Compute scalar far-field metrics (peak gain, takeoff, F/B, beamwidths)
    # for the request's antenna, so the UI can show a side-by-side table when
    # comparing pinned patterns, on the momwire engine. None when the design
    # can't be evaluated.
    far_field_metrics: Optional[Callable[[dict], dict]] = None
    # The same metrics on a card-deck engine, `(req, solver)` with solver one
    # of "pynec" / "opennec" / "nec5" / "nec2" / "nec42" (AK#1894): a cell solved on that
    # engine reads its table off that engine, as the CLI does. None falls
    # back to `far_field_metrics`.
    engine_metrics: Optional[Callable[[dict, str], dict]] = None
    # When set, pattern() calls this to excite the NEC context (e.g.
    # multi-source drive for bowtie's 1×2 array). When None, pattern()
    # uses the default single-feed excitation reading b["feed_seg"] /
    # b["feed_tag"] / b["n_per_wire"] from the build dict.
    pynec_pattern_excite: Optional[PynecPatternExciteFn] = None
    # Sweep returns the multi-feed 4-tuple instead of the single-feed
    # 2-tuple. Sweep endpoint uses this to dispatch the two response
    # streaming shapes.
    multi_feed: bool = False
    # Mixed sequence of ParamSpec (scalar) and ParamGroupSpec (repeat).
    # The Any erases the union; runtime discrimination is by presence of
    # `params` (groups have it, scalars don't).
    param_schema: tuple[Any, ...] = field(default_factory=tuple)
    # Mixed sequence of ResultFieldSpec (scalar row) and ResultGroupSpec
    # (repeat group). Runtime discrimination on presence of `fields`.
    result_schema: tuple[Any, ...] = field(default_factory=tuple)
    # Design-frequency band tabs offered by the UI. Defaults to the HF
    # amateur set; multi-band examples (fan_dipole) set this to () to
    # suppress the row.
    bands: tuple[BandSpec, ...] = DEFAULT_AMATEUR_BANDS
    # Optional override for the measurement-freq slider span. When None,
    # the UI uses a generic ±20%/+25% window around the design freq.
    # Multi-band examples that span the whole HF range set this to e.g.
    # (13.5, 30.2) so the slider can reach every band.
    meas_freq_range_mhz: Optional[tuple[float, float]] = None
    # Sweep range + anchor for the live freq sweep. Defaults to
    # design-freq-anchored ±20%/+25%; multi-band examples override
    # to meas-freq-anchored ±5% so the trace stays on the band the
    # user is tuning.
    sweep_policy: SweepPolicy = DEFAULT_SWEEP_POLICY
    # An absolute sweep range (AK#1682), which is also the measurement dial's
    # travel: {"lo", "hi", "spacing": "lin" | "log", "source": "file" |
    # "design"} plus an optional density -- "step" (MHz, lin) or "points"
    # (the total count, either spacing). A file design's range ("file")
    # outranks a design's own ui_params["sweep_range"] ("design"), and both
    # outrank `meas_freq_range_mhz` and `sweep_policy`. None when neither
    # declares one.
    sweep_range: Optional[dict] = None
    # Initial camera projection the wire-render canvas picks when the
    # user first selects this example. "xy" = top-down (beam-in-xy
    # antennas like yagi/moxon/hexbeam); "yz" = side (antennas whose
    # arms run along y and droop in z, like inverted_v / fan_dipole;
    # also the vertical-loop hentenna); "iso" = isometric, for antennas
    # that don't fit cleanly into one 2D plane (verticals with radials,
    # helices, turnstiles). The user can still override via the
    # projection buttons; this just sets the starting view.
    # None for a deferred (user) design with no override: the real view is
    # auto-detected and arrives with the first geometry/solve response, so the
    # frontend holds the current camera until then instead of snapping to a
    # provisional value.
    default_view: Optional[str] = None
    # The frequency this antenna is naturally designed for, in MHz.
    # Used by the frontend to snap the band selector + design-freq /
    # meas-freq sliders to the right starting value when the example
    # first loads, without exposing it as a redundant schema slider.
    # None means "no preferred freq" — frontend falls back to bands[0]
    # or its built-in default.
    default_freq: Optional[float] = None
    # The design's STOCK design_freq, when it has one. Almost always equal
    # to default_freq; they differ for off-band designs (a 10 m antenna
    # deliberately worked on 12 m, e.g. inverted_l_tmatch), where the
    # design-switch snap must park designFreq here and only the measurement
    # dial on default_freq — snapping both to default_freq would
    # silently RESIZE the geometry and destroy the design's premise.
    default_design_freq: Optional[float] = None
    # True when the Builder has a `design_freq` parameter that scales
    # geometry (design_freq-sized designs). The frontend uses this to show
    # or hide the design-freq band-tab row: hand-tuned absolute
    # designs (top-level designs/) ignore design_freq, so the row
    # would just be a noop slider for them.
    has_design_freq: bool = False
    # Alternate seed dicts available on the Builder — class-level
    # attributes named `<variant>_params` (e.g. `default`, `opt`,
    # `original`, `z50`, `z100`). The bare name is what the frontend
    # sends back in the `variant` field of solve / sweep requests.
    # `default` is always first when present so the UI lists it as
    # the canonical starting point. Single-variant Builders ship
    # ('default',) — the frontend can suppress the selector then.
    variants: tuple[str, ...] = ("default",)
    # Per-variant param values, keyed by variant name → {param_name:
    # value}. The frontend uses this to reset schema sliders + design
    # freq when the user picks a different variant. Complex-valued
    # params are encoded as {"re": ..., "im": ...}; ui_params is
    # stripped. Single-variant designs ship {} since there's nothing
    # to switch between.
    variant_values: dict = field(default_factory=dict)
    # Per-variant UI-hint overrides, keyed by variant name → {hint_name:
    # value}. Today the only hint is `sweep_policy` (a SweepPolicy), emitted
    # only for variants whose derived policy differs from the design-level
    # `sweep_policy` above; the frontend falls back to that top-level value
    # for any variant absent here. Kept as an open map so more ui hints can
    # move per-variant later without another /examples contract change.
    variant_ui: dict = field(default_factory=dict)
    # Optional informational note rendered under the antenna selector —
    # e.g. a deck-backed design listing the NEC cards the import recorded
    # but did not apply (NecDeck.skipped_note()). Purely informational,
    # never a warning; None (the norm) renders nothing. Authored under the
    # reserved ui_params["notes"] key.
    notes: Optional[str] = None
    # Lists written into ``notes`` as ``<lead>: <a>; <b>; ...`` (AK#2291),
    # each ``{"lead", "items"}``, so the panel can fold a long one into one
    # line without parsing the prose. The note itself is unchanged. Authored
    # under ui_params["note_lists"].
    note_lists: tuple = ()
    # Optional grid-level layout config for the top-level knob rail.
    # Recognised key today: {"columns": int} — pins the param grid to a
    # fixed column count so per-ParamSpec.layout col positions land
    # predictably (the default auto-flow grid varies its column count with
    # the rail width). None keeps the responsive auto-fill packing.
    # Authored under the reserved ui_params["layout"] key.
    layout: Optional[dict] = None
