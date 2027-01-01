from functools import partial

from . import AntennaBuilder, resolve_variant_params
from . import (
    sweep,
    sweep_swr,
    sweep_gain,
    sweep_patterns,
    pattern,
    pattern3d,
    compare_patterns,
    optimize,
)

# The `ladder` subcommand's Z∞ is the one estimator the density study and
# the workbench share (AK#1781), in zinf.py.
from .zinf import describe as describe_zinf, zinf_estimate
from .engines import (
    OpenNECEngine,
    PyNECEngine,
    MomwireEngine,
    NEC2Engine,
    NEC42Engine,
    NEC5Engine,
    probe_nec2,
    probe_nec42,
    probe_nec5,
)
from .density import default_nsegs
from .serialize import builder_params_source
from .fit import MAX_FREE_PARAMS, LineEmbedding, fit, plot_fit
from .measured import read_measured
from .sweep_csv import CsvOut
from .touchstone import format_s1p
from .vna import DRIVERS, VNAError, capture, list_candidate_ports
from .user_designs import USER_NS, iter_design_files, resolve_user_design

from . import momwire_bases
from .engine_names import RetiredEngineName

import argparse
import contextlib
import math
import logging
import os
import sys
from importlib import import_module
from types import ModuleType

logger = logging.getLogger(__name__)

ENGINE_CLASSES = {
    "momwire": MomwireEngine,
}
if PyNECEngine is not None:
    ENGINE_CLASSES["pynec"] = PyNECEngine
# OpenNEC through pyopennec the same way: on the roster only where the binding
# imports. The engine class itself always imports (it builds decks without the
# binding), so the gate is the module, not the class.
if OpenNECEngine is not None and OpenNECEngine.nec_module() is not None:
    ENGINE_CLASSES["opennec"] = OpenNECEngine
# NEC-5 is licensed, user-supplied software (issue #825): the engine only
# joins the roster when $NEC5_EXE points at a binary, mirroring how an
# uninstalled pynec simply isn't a legal --engines name.
if probe_nec5() is not None:
    ENGINE_CLASSES["nec5"] = NEC5Engine
# NEC-2 the same way, for a different reason (issue #1354): a NEC-2 binary is
# freely available but GPL, so antennaknobs drives a user-supplied one over text
# rather than bundle it. Same probe discipline — the binary must RUN, because
# `$NEC2_EXE` pointing at any executable is not evidence it is a NEC-2.
if probe_nec2() is not None:
    ENGINE_CLASSES["nec2"] = NEC2Engine
# NEC-4.2 as NEC-5 is (AK#1603): licensed, user-supplied, found through
# $NEC42_EXE or [engines] nec42_exe, and on the roster only once it RUNS.
if probe_nec42() is not None:
    ENGINE_CLASSES["nec42"] = NEC42Engine

# The CLI's view of `momwire_bases`, the one roster the app and the density
# table share (AK#1560): roster names that bind nothing map to their class,
# and every name that binds kwargs — a roster name such as `razor2p` or a
# CLI alias such as `bs1` — to (class, kwargs). Derived, never edited
# here; `keep.engine_of` and the tests read them under these names.
MOMWIRE_BASES = {
    name: b.solver for name, b in momwire_bases.BASES.items() if not b.bound
}
MOMWIRE_BASIS_VARIANTS = {
    name: (cls, kwargs)
    for name in momwire_bases.cli_names()
    for _roster, cls, kwargs in [momwire_bases.resolve(name)]
    if kwargs
}
# `momwire[:a|b|...]`, for the --engine help strings.
_MOMWIRE_SPEC_HELP = f"momwire[:{'|'.join(momwire_bases.cli_names())}]"


def resolve_class(s):
    lst = s.split(".")

    """
    Try in order:
    local with explicit Builder
    local with implicit Builder
    library with explicit Builder
    library with implicit Builder
    """

    logger.debug("resolve_class: spec=%r lst=%r", s, lst)

    def try_to_resolve(builder_name, module_name):
        logger.debug(
            "try_to_resolve: builder_name=%r module_name=%r", builder_name, module_name
        )
        try:
            module = import_module(module_name)
            try:
                res = getattr(module, builder_name)
                logger.debug("try_to_resolve: resolved %r", res)
                return None if isinstance(res, ModuleType) else res
            except AttributeError:
                return None
        except ModuleNotFoundError:
            return None

    def try_to_resolve_list(lst):
        if len(lst) > 1:
            if (res := try_to_resolve(lst[-1], ".".join(lst[:-1]))) is not None:
                return res

        return try_to_resolve("Builder", ".".join(lst))

    if (res := try_to_resolve_list(lst)) is not None:
        return res

    if (res := try_to_resolve_list(["antennaknobs", "designs"] + lst)) is not None:
        return res

    # Designs live under a family subpackage (designs/<family>/<name>.py).
    # A bare name like "moxon" can still be resolved by searching each family
    # — the family prefix ("beams.moxon") is accepted by the branch above but
    # not required. Basenames are unique today, but if two families ever
    # define the same name, refuse to guess: report both and make the caller
    # qualify it (the qualified form resolves in the branch above).
    matches = []
    for fam in _design_families():
        cand = ["antennaknobs", "designs", fam] + lst
        if (res := try_to_resolve_list(cand)) is not None:
            matches.append((fam, res))
    if len(matches) > 1:
        qualified = ", ".join(f"{fam}.{'.'.join(lst)}" for fam, _ in matches)
        raise ValueError(
            f"ambiguous design {s!r}: matches {qualified} — qualify it with the family"
        )
    if matches:
        return matches[0][1]

    # User-authored designs (local plugin folder), addressed explicitly as
    # "user.<name>". Kept to its own namespace on purpose: a bare name never
    # resolves to a user file, so a user design can't shadow a built-in. Load
    # errors propagate so someone debugging their own file sees the real cause.
    # A subfolder is a name part: `user.mydesigns.my_dipole` (AK#2064).
    if len(lst) >= 2 and lst[0] == USER_NS:
        if (res := resolve_user_design(".".join(lst[1:]))) is not None:
            return res

    return None


def _design_families():
    """Family subpackage names under antennaknobs.designs (cached)."""
    global _DESIGN_FAMILIES
    if _DESIGN_FAMILIES is None:
        import os

        import antennaknobs.designs as _d

        fams = set()
        for root in list(getattr(_d, "__path__", [])):
            for name in os.listdir(root):
                if name.startswith(("_", ".")):
                    continue
                if os.path.isdir(os.path.join(root, name)):
                    fams.add(name)
        _DESIGN_FAMILIES = sorted(fams)
    return _DESIGN_FAMILIES


_DESIGN_FAMILIES = None


def list_builtin_designs() -> list[str]:
    """Every built-in design as a sorted ``family.name`` dotted path.

    A pure filesystem walk over ``antennaknobs.designs`` — every family
    ``*.py`` defines a ``Builder``, so the listing matches what ``resolve_class``
    can resolve, without importing the modules.
    """
    import os

    import antennaknobs.designs as _d

    names: list[str] = []
    for root in list(getattr(_d, "__path__", [])):
        for fam in os.listdir(root):
            if fam.startswith(("_", ".")):
                continue
            fam_dir = os.path.join(root, fam)
            if not os.path.isdir(fam_dir):
                continue
            for fn in os.listdir(fam_dir):
                if not fn.endswith(".py") or fn.startswith("_"):
                    continue
                names.append(f"{fam}.{fn[:-3]}")
    return sorted(set(names))


def list_variants(cls):
    """Return all variant names for a Builder class. A variant is any class
    attribute whose name ends in '_params' and is a Mapping; the variant name
    is the attribute name with '_params' stripped."""
    from collections.abc import Mapping

    out = []
    for nm in dir(cls):
        if not nm.endswith("_params"):
            continue
        if not isinstance(getattr(cls, nm), Mapping):
            continue
        out.append(nm[: -len("_params")])
    return sorted(out)


def _builder_forms():
    """The --builder forms, naming the list command as the user can type it:
    `.\\antennaknobs-cli.exe list` from the workbench zip (AK#1769)."""
    from .program_name import invoked_command

    return (
        f"builder forms: family.design[:variant] (see `{invoked_command()} "
        "list`), user.<name> (a design in your user folder), or "
        "@path/to/file.nec / @file.ssn / @file.maa / @file.ez (load a file directly)"
    )


# Extensions that mark a --builder value as a FILE name rather than a design
# name. .nec/.ssn/.maa/.ez load with `@`; .py is named so its hint is right.
_FILE_LIKE_SUFFIXES = (".nec", ".ssn", ".maa", ".py", ".ez")


def _unknown_builder_message(nm):
    """The refusal for a --builder value that resolved to nothing.

    The common near-miss is a FILE given where a design name goes (QRZ
    1003328 #166: `--builder user.4n2loopsegs.nec` for `4n2LoopSegs.nec`).
    That is refused, not reinterpreted — a design name and a path are two
    namespaces, and guessing between them would let one shadow the other —
    but the refusal spells the form that works, with the file's real name
    when one is found in the working directory (case-insensitively) or a
    user design matches the stem.
    """
    from pathlib import Path

    head = f"unknown builder {nm!r}"
    name = nm.partition(":")[0]
    cand = name[len(USER_NS) + 1 :] if name.startswith(f"{USER_NS}.") else name
    suffix = Path(cand).suffix.lower()
    stem = Path(cand).stem if suffix in _FILE_LIKE_SUFFIXES else cand

    found = None
    given = Path(cand).expanduser()
    if given.is_file():
        found = given
    else:
        try:
            parent = given.parent if given.parent != Path() else Path.cwd()
            folded = given.name.casefold()
            match = next(
                (p for p in parent.iterdir() if p.name.casefold() == folded),
                None,
            )
        except OSError:
            match = None
        # Keep the spelling the user gave for the folder, fix only the name.
        found = None if match is None else given.with_name(match.name)
        if found is not None and not found.is_file():
            found = None
    user_stem = next(
        (s for s, _ in iter_design_files() if s.casefold() == stem.casefold()),
        None,
    )

    if found is None and suffix not in _FILE_LIKE_SUFFIXES:
        if user_stem is not None and name.startswith(f"{USER_NS}."):
            # User design names are case-sensitive; `user.myloop` for MyLoop.
            return (
                f"{head}: no design is named that; did you mean "
                f"--builder {USER_NS}.{user_stem}? {_builder_forms()}"
            )
        return f"{head}; {_builder_forms()}"

    shown = found if found is not None else Path(cand)
    loadable = shown.suffix.lower() in (".nec", ".ssn", ".maa", ".ez")
    if loadable and found is not None:
        fix = f"to load a file use --builder @{shown}"
    elif loadable:
        # No such file here: name the form, not a path that does not exist.
        fix = f"to load a file use --builder @<path to {shown.name}>"
    elif shown.suffix.lower() == ".py":
        fix = (
            f"a .py design lives in your user folder and is named without the "
            f"extension: --builder {USER_NS}.{stem}"
        )
    else:
        fix = "@ loads .nec and .ssn files; save the model as a .nec deck first"
    if user_stem is not None and not fix.endswith(f"{USER_NS}.{user_stem}"):
        fix += f" (or --builder {USER_NS}.{user_stem}, the user design of that name)"
    return f"{head}: no design is named that; {fix}. {_builder_forms()}"


def get_builder(nm):
    """Resolve a builder spec into a zero-arg factory.

    Spec is "name", "name:variant", or "@path/to/file.nec|.ssn|.maa|.ez|.json". A variant
    binds the named '<variant>_params' class attribute as the builder's
    params; absent or ':default' uses default_params. An "@" spec loads an
    antenna data file directly (see ``file_designs``; a ``.json`` is a block
    program, ``block_design``) — pure data, no trust
    step — and takes no variant suffix, so colons in the path (Windows drive
    letters) pass through untouched.
    """
    if nm.startswith("@") and nm.lower().endswith(".json"):
        # A block program is data run by an interpreter, never exec'd, so it
        # needs no trust step either (docs/design/block-builder.md, G5).
        from .block_design import builder_from_json_file

        return builder_from_json_file(nm[1:])
    if nm.startswith("@"):
        from .file_designs import builder_from_file

        return builder_from_file(nm[1:])
    name, _, variant = nm.partition(":")
    cls = resolve_class(name)
    if cls is None:
        # Fail with a clear message instead of returning None, which every
        # caller would then call as `builder()` -> `TypeError: 'NoneType' object
        # is not callable` (a confusing crash for a simple typo). SystemExit
        # prints just the message to stderr and exits non-zero, no traceback.
        raise SystemExit(_unknown_builder_message(nm))
    if not variant or variant == "default":
        return cls
    attr = f"{variant}_params"
    params = getattr(cls, attr, None)
    if params is None:
        available = ", ".join(list_variants(cls)) or "(none)"
        raise ValueError(
            f"builder {name!r} has no variant {variant!r}; available: {available}"
        )
    # Overlay the variant on default_params so a partial variant (only the
    # keys it changes) resolves to a complete param set; a complete variant
    # reproduces itself. Keep the getattr check above so an unknown variant
    # name stays a hard error rather than silently falling back to default.
    return partial(cls, params=resolve_variant_params(cls, variant))


def _parse_knob_value(default, text):
    """``text`` as the type of the knob's default: an int knob stays an int
    (a segment count), a bool takes true/false, a number a float, anything
    else the string as given."""
    if isinstance(default, bool):
        low = text.strip().lower()
        if low not in ("true", "false", "1", "0"):
            raise SystemExit(f"--set: expected true/false, got {text!r}")
        return low in ("true", "1")
    if isinstance(default, int):
        try:
            return int(text)
        except ValueError:
            raise SystemExit(f"--set: expected an integer, got {text!r}") from None
    if isinstance(default, float):
        try:
            return float(text)
        except ValueError:
            raise SystemExit(f"--set: expected a number, got {text!r}") from None
    return text


def refuse_retired(command, factory, names):
    """Exit naming the first of ``names`` the design says is no knob."""
    from . import param_groups

    cls = type(factory())
    for name in names or ():
        if (why := param_groups.refusal(cls, name)) is not None:
            raise SystemExit(f"{command}: {why}")


def _with_params(factory, assignments):
    """``factory`` with ``NAME=VALUE`` assignments applied to every builder it
    makes (`sweep --set`). An unknown name refuses, naming the knobs there
    are, rather than silently sweeping the design's defaults."""
    if not assignments:
        return factory
    from . import param_groups

    probe = factory()
    known = dict(getattr(probe, "_params", {}))
    values = {}
    for item in assignments:
        name, sep, text = item.partition("=")
        name = name.strip()
        if not sep or not name:
            raise SystemExit(f"--set takes NAME=VALUE, got {item!r}")
        if (why := param_groups.refusal(type(probe), name)) is not None:
            raise SystemExit(f"--set: {why}")
        if name not in known or name == "ui_params":
            knobs = ", ".join(sorted(k for k in known if k != "ui_params"))
            raise SystemExit(f"--set: no knob {name!r} here; knobs: {knobs}")
        values[name] = _parse_knob_value(known[name], text)
        try:
            setattr(probe, name, values[name])
        except ValueError as e:
            raise SystemExit(f"--set: {e}") from None

    def make():
        b = factory()
        for name, v in values.items():
            setattr(b, name, v)
        return b

    return make


def _apply_knob_sweep_hint(args, make, density):
    """A knob sweep with no range of its own starts where the design says
    (AK#1975): the knob's ``ui_params`` ``sweep`` hint gives the range (its
    lo / hi, else the knob's min / max), the point count and log spacing.
    An explicit --range / --center / --fraction, --npoints or --log wins;
    log spacing applies to the impedance chart only (the one --log serves).
    Frequency and the density study keep their own defaults."""
    if density or args.param == "freq":
        return
    if (args.range, args.center, args.fraction) != (None, None, None):
        return
    from .band_opt import _ui_range
    from .knob_sweep import knob_sweep_hint

    antenna = make()
    hint = knob_sweep_hint(antenna, args.param)
    if not hint:
        return
    ui = _ui_range(antenna, args.param)
    lo = hint.get("lo", ui[0] if ui else None)
    hi = hint.get("hi", ui[1] if ui else None)
    if lo is None or hi is None:
        return
    args.range = [lo, hi]
    if args.npoints is None and "points" in hint:
        args.npoints = hint["points"]
    if hint.get("log") and not (args.swr or args.gain or args.patterns):
        args.log = True


def _check_refine_flags(args, engine_specs, density, make):
    """``sweep``'s two AK#1917 options, checked, and the density preset turned
    into the study's ladder (``args.density_ladder``). Both are off unless
    given."""
    adaptive = getattr(args, "adaptive", None)
    preset = getattr(args, "density_preset", None)
    if adaptive is not None:
        if density:
            raise SystemExit(
                "--adaptive refines a knob sweep; a --param nominal_nsegs "
                "study is a ladder (use --density-preset for a quick look)"
            )
        if args.swr or args.gain or args.patterns:
            raise SystemExit(
                "--adaptive refines the impedance sweep; drop --swr/--gain/--patterns"
            )
        if len(engine_specs) > 1:
            raise SystemExit("--adaptive takes exactly one engine")
        if adaptive < 1:
            raise SystemExit(f"--adaptive BUDGET is a count >= 1, got {adaptive}")
    args.density_ladder = None
    if preset is None:
        return
    if not density:
        raise SystemExit("--density-preset is for a --param nominal_nsegs study")
    if args.range is not None or args.npoints is not None or args.markers:
        raise SystemExit(
            "--density-preset replaces --range / --npoints / --markers; give one"
        )
    from .sweep_refine import density_preset

    if preset > 0:
        n, why = preset, "N given"
    else:
        ns = {spec: engine_density(spec) for spec in engine_specs}
        if len(set(ns.values())) > 1:
            words = ", ".join(
                f"{k} N={v if v is not None else 'design default'}"
                for k, v in ns.items()
            )
            raise SystemExit(
                f"--density-preset: the engines converge at different N ({words}); "
                "give one, --density-preset N"
            )
        n = next(iter(ns.values()))
        why = "engine default"
        if n is None:
            # No engine opinion (a bare `momwire`): the design's own density.
            n, why = int(getattr(make(), args.param)), "design default"
    args.density_ladder = density_preset(n)
    print(
        f"density preset: x1/4..x4 of N={n} ({why}): "
        + ", ".join(str(v) for v in density_preset(n)),
        file=sys.stderr,
    )


def _check_chart_flags(args, *, multi_engine, density=None):
    """The new chart options refuse, by name, where they would draw nothing.
    The twin-axis ones (ranges, callouts, panels) need the rectangular R/X
    impedance chart, so not a Smith chart or an SWR/gain/pattern chart, and
    with several engines they need --panels (the shared-axis chart has no
    separate R and X axes). --only needs the R/X chart too, but not separate
    axes, and refuses a range pin on the quantity it hides. --log also spaces a Smith chart's points, so it
    only refuses beside --swr/--gain/--patterns, which keep linear spacing."""
    twin = [
        flag
        for flag, on in (
            ("--r-range", args.r_range is not None),
            ("--x-range", args.x_range is not None),
            ("--callouts", args.callouts),
            ("--panels", args.panels),
            ("--overlay", args.overlay),
            ("--only", args.only is not None),
        )
        if on
    ]
    other = [
        flag
        for flag, on in (
            ("--swr", args.swr),
            ("--gain", args.gain),
            ("--patterns", args.patterns),
        )
        if on
    ]
    if args.use_smithchart and twin:
        raise SystemExit(
            f"{', '.join(twin)} draw on the twin-axis R/X chart; they do not "
            "apply with --use_smithchart"
        )
    named = twin + (["--log"] if args.log else [])
    if other and named:
        raise SystemExit(
            f"{', '.join(named)} apply to the impedance chart; they do not "
            f"apply with {', '.join(other)}"
        )
    if args.overlay and args.panels:
        raise SystemExit(
            "--overlay and --panels are two layouts for the same engines; "
            "give one: --overlay draws them on one chart, --panels side by side"
        )
    if args.overlay and not multi_engine:
        raise SystemExit(
            "--overlay draws several engines on one chart; give two or more "
            "--engine specs, or drop --overlay"
        )
    # --only draws one quantity, so a pin on the other one would be a flag
    # that silently does nothing: refuse it by name instead.
    hidden = {"r": ("--x-range", args.x_range), "x": ("--r-range", args.r_range)}
    if args.only in hidden and hidden[args.only][1] is not None:
        flag = hidden[args.only][0]
        raise SystemExit(
            f"{flag} pins the {flag[2].upper()} axis, which --only {args.only} "
            f"does not draw; drop {flag}, or --only"
        )
    if density is None:
        density = args.param == "nominal_nsegs"
    # --only also works on the shared-axis multi-engine chart (it drops the
    # other quantity's lines), so it is not a separate-axes flag.
    shared = [f for f in twin if f not in ("--panels", "--overlay", "--only")]
    layout = args.panels or args.overlay
    if multi_engine and not density and not layout and shared:
        raise SystemExit(
            f"{', '.join(shared)} need separate R and X axes; with several "
            "engines add --panels (one twin-axis panel per engine) or "
            "--overlay (all engines on one twin-axis chart)"
        )


def get_builders(nms):
    return (get_builder(nm) for nm in nms)


def emit_params_name(builder_spec):
    """Variable name for a serialised param block emitted from ``builder_spec``.

    A ``name:variant`` spec emits ``<variant>_params`` (so the block drops
    straight back beside the variant it came from); a bare name or ``:default``
    emits ``default_params``. An ``@file`` spec has no variants (and its path
    may contain colons), so it always emits ``default_params``.
    """
    if builder_spec.startswith("@"):
        return "default_params"
    _, _, variant = builder_spec.partition(":")
    if variant and variant != "default":
        return f"{variant}_params"
    return "default_params"


def parse_ground(s):
    """--ground argument:
    free                          -> None
    pec                           -> 'pec'
    finite                        -> default ('finite', 13.0, 0.005)
                                     (Sommerfeld-Norton on PyNEC)
    finite:<eps_r>,<sigma>        -> ('finite', eps_r, sigma)
    finite-fast                   -> default ('finite-fast', 13.0, 0.005)
                                     (reflection-coefficient approximation)
    finite-fast:<eps_r>,<sigma>   -> ('finite-fast', eps_r, sigma)
    mininec                       -> default ('mininec', 13.0, 0.005)
                                     (EZNEC's MININEC type: perfect ground
                                     for the currents and impedance, the
                                     real ground for the pattern alone)
    mininec:<eps_r>,<sigma>       -> ('mininec', eps_r, sigma)
    """
    if s is None or s == "free":
        return None
    if s == "pec":
        return "pec"
    for kind in ("finite-fast", "finite", "mininec"):
        if s == kind:
            return (kind, 13.0, 0.005)
        if s.startswith(kind + ":"):
            try:
                eps_r, sigma = (float(x) for x in s[len(kind) + 1 :].split(","))
            except ValueError as e:
                raise argparse.ArgumentTypeError(f"bad --ground spec {s!r}: {e}") from e
            return (kind, eps_r, sigma)
    raise argparse.ArgumentTypeError(f"unrecognised --ground: {s!r}")


def broadcast_pairs(builders, engines):
    """Numpy-style 1D broadcast of two sequences into a list of pairs.

    Equal lengths zip pairwise; a length-1 sequence broadcasts against the
    other. Any other length mismatch raises.
    """
    nb, ne = len(builders), len(engines)
    if nb == ne:
        return list(zip(builders, engines, strict=True))
    if nb == 1:
        return [(builders[0], e) for e in engines]
    if ne == 1:
        return [(b, engines[0]) for b in builders]
    raise argparse.ArgumentTypeError(
        f"cannot broadcast {nb} builders against {ne} engines; "
        "lengths must match or one side must be 1"
    )


# Engines that are real roster names but join ENGINE_CLASSES only when
# something outside the package is present (AK#1766): the external binaries
# by environment variable or settings.toml, pynec by an optional package.
# "unknown engine 'nec2'" misleads for these — the name is right, the machine
# is missing a piece — so the refusal names the piece instead.
_EXTERNAL_ENGINES = {
    "nec2": (
        "NEC2_EXE",
        "NEC-2",
        "a NEC-2 console binary (nec2c, nec2++, or 4nec2's nec2dxs*.exe)",
    ),
    "nec5": (
        "NEC5_EXE",
        "NEC-5",
        "a licensed NEC-5 console binary (e.g. EZNEC's NEC5CL_x13.exe)",
    ),
    "nec42": (
        "NEC42_EXE",
        "NEC-4.2",
        "your licensed NEC-4.2 console binary (run as `nec42cl deck printout`)",
    ),
}


def _engine_unavailable_message(name):
    """Why engine ``name`` is not on this machine's roster, as one line."""
    available = ", ".join(sorted(ENGINE_CLASSES))
    if name == "pynec":
        return (
            "engine 'pynec' needs the optional pynec-accel package, which is "
            f"not installed (see the README); available: {available}"
        )
    if name == "opennec":
        return (
            "engine 'opennec' needs the optional pyopennec package, which is "
            "not installed (install the release wheel from "
            "https://github.com/stevenmburns/pyopennec/releases; see the README); "
            f"available: {available}"
        )
    if name not in _EXTERNAL_ENGINES:
        optional = sorted(
            n
            for n in ("pynec", "opennec", *_EXTERNAL_ENGINES)
            if n not in ENGINE_CLASSES
        )
        extra = f" (also {', '.join(optional)}, once configured)" if optional else ""
        return f"unknown engine {name!r}; available: {available}{extra}"

    from .engines._external import find_exe
    from .settings_file import ENGINE_KEYS, engine_exe, read_settings, settings_path

    env_var, label, what = _EXTERNAL_ENGINES[name]
    key = ENGINE_KEYS[env_var]
    how = (
        f"set the {env_var} environment variable to its path, or {key} under "
        f"[engines] in {settings_path()}"
    )
    if os.environ.get(env_var):
        source, cand = f"${env_var}", os.environ[env_var]
    else:
        source, cand = f"{key} in settings.toml", engine_exe(env_var)
    if not cand:
        _, err = read_settings()
        why = f" ({err})" if err else ""
        return f"engine {name!r} needs {what}: {how}{why}"
    if find_exe(env_var) is None:
        return f"engine {name!r}: {source} is {cand!r}, which is not an executable file"
    return (
        f"engine {name!r}: {source} is {cand!r}, which did not run as a {label} "
        f"binary (see the '{label} unavailable' warning above)"
    )


def parse_engine_spec(spec):
    """Parse an engine spec into (engine_name, kwargs_to_bind).

    Forms: "pynec", "momwire", and "momwire:<basis>" for every name in
    `momwire_bases` (its roster and the CLI's aliases): `bs1` is
    bs2 with degree=1 bound (issue #821); `razor2p` binds RazorSolver's
    identified quadrature. A spelling momwire#2091 renamed (`bspline`,
    `bspline-d1`, `sinusoidal-galerkin`, `razor-2p`) parses as the name it now
    is; `razor-nec5`, retired, is refused by name, as momwire refuses it.
    Plain `razor`, off the roster since momwire#753, is refused by name with
    `bs1`, as momwire refuses it (momwire#2429).
    """
    name, _, basis = spec.partition(":")
    if name not in ENGINE_CLASSES:
        raise argparse.ArgumentTypeError(_engine_unavailable_message(name))
    if not basis:
        return name, {}
    if name != "momwire":
        raise argparse.ArgumentTypeError(
            f"engine {name!r} does not accept a basis suffix (got {basis!r})"
        )
    try:
        found = momwire_bases.resolve(basis)
    except RetiredEngineName as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    if found is None:
        raise argparse.ArgumentTypeError(
            f"unknown momwire basis {basis!r}; available: "
            f"{', '.join(sorted(momwire_bases.cli_names()))}"
        )
    _roster, solver, solver_kwargs = found
    if solver_kwargs:
        return name, {"solver": solver, "solver_kwargs": solver_kwargs}
    return name, {"solver": solver}


def engine_density(engine_spec):
    """The default segments-per-wire for `--engine <spec>`, or None.

    None means antennaknobs has no opinion and the Builder framework default
    (`AntennaBuilder.FRAMEWORK_PARAMS`, 21) stands.

    A BARE `momwire` resolves to None deliberately, even though it solves on
    the same B-spline class `momwire:bs2` names. `momwire` is the CLI's
    DEFAULT engine, so a density on it would re-mesh every command line that
    names no engine at all — the catalog runs and every published number with
    them. Naming the basis is what asks for the basis's density.
    """
    name, _, basis = engine_spec.partition(":")
    if name != "momwire":
        return default_nsegs(name)
    if not basis:
        return None
    try:
        found = momwire_bases.resolve(basis)
    except RetiredEngineName:
        return None
    if found is None:
        return None
    # A CLI alias is a spelling of its roster name's ENGINE, so it reads that
    # row rather than growing one (#1543); `bs1` reads its degree's.
    roster, _cls, kwargs = found
    return default_nsegs(roster, degree=kwargs.get("degree"))


def _engine_specs(raw):
    """Flatten a `sweep --engine` value into an ordered list of specs
    (#1554): comma-separated within one flag, the flag repeated, or both.
    A plain `--engine foo` (no comma, one occurrence) is a length-1 list
    either way, so a single-engine sweep sees no change in what reaches
    `make_engine_factory`.
    """
    if raw is None:
        return ["momwire"]
    items = raw if isinstance(raw, list) else [raw]
    specs = []
    for item in items:
        specs.extend(s.strip() for s in item.split(",") if s.strip())
    return specs


def _mesh_at(factory, n):
    """Wrap an engine factory so the builder it is handed meshes at `n`
    segments per quarter-wave (#1543).

    Stamped HERE, on the way into the engine, because the density is a
    property of the ENGINE choice while the builder is constructed in a dozen
    places — a sweep or an optimizer builds a fresh one per evaluation, and
    this seam is the only one every such builder passes through.

    A design that names `nominal_nsegs` in its own `default_params` wins: it
    has measured something about its mesh the engine default cannot know.
    `FRAMEWORK_PARAMS` is NOT such a pin — it is the fallback this value
    replaces, and it is not in `default_params`.
    """

    def build(builder, *args, **kwargs):
        if "nominal_nsegs" not in getattr(type(builder), "default_params", {}):
            builder.nominal_nsegs = n
        return factory(builder, *args, **kwargs)

    return build


class _EngineFactory(partial):
    """`partial` over an engine class whose call MERGES a caller's
    ``solver_kwargs`` with the ones the engine spec bound, instead of
    replacing them. A roster name such as ``momwire:razor2p`` binds its
    basis's kwargs (``nec5_quadrature``) as ``solver_kwargs``; plain
    `partial` let ``factory(builder, solver_kwargs=...)`` (``None``, ``{}``
    or an unrelated option) silently drop them, solving a different basis
    under the roster's name. The bound kwargs win on a clash, as in the web
    adapter, where a roster entry's kwargs are applied after the request's
    options: the name means that basis. `.func` / `.keywords` are
    `partial`'s, which the engine-spec tests read."""

    def __call__(self, /, *args, **kw):
        bound = self.keywords.get("solver_kwargs")
        if bound is not None and "solver_kwargs" in kw:
            kw["solver_kwargs"] = {**(kw["solver_kwargs"] or {}), **bound}
        return super().__call__(*args, **kw)


def make_engine_factory(
    engine_spec,
    ground_spec,
    *,
    extended_kernel=None,
    deck_extended_kernel=False,
    nominal_nsegs=None,
    nec42_sommerfeld=None,
    exact_kernel=None,
):
    """Bind an engine spec (+ optional ground) into a builder->engine factory.

    ``extended_kernel`` is the user's switch (CLI ``--extended-kernel`` /
    ``--no-extended-kernel``): True or False decides, None defers to the
    design. ``deck_extended_kernel`` is what a ``@file.nec`` deck asks for
    (`deck_extended_kernel_flag`): True for a NEC-2 deck's own ``EK`` card
    (issue #849), a request the basis may refuse; `EK_BY_DIALECT` for a deck
    read as NEC-4 or NEC-5 (AK#1891), a default the engine falls back from,
    with an advisory, where the basis or the deck refuses it. Only momwire
    consumes the kernel this way: an explicit ``--extended-kernel`` on any
    other engine is a clear user error (PyNEC's own extended-kernel support,
    issue #414, is a separate, unexposed constructor kwarg — not driven by
    this flag); a deck's request on a non-momwire engine is left alone,
    matching the pre-#849 status quo for that engine.

    ``exact_kernel`` (CLI ``--exact-kernel auto|on|off``, momwire#1408) is
    the exact ring kernel on coaxial pairs. None leaves it to the engine,
    which runs "auto" on the B-spline basis where momwire serves it and
    nothing elsewhere. "on" or "auto" on any other engine is refused here,
    as ``--extended-kernel`` is; "on"/"auto" on a momwire basis that does
    not serve it is refused by `MomwireEngine`, by name; "off" is always
    satisfied.

    ``nec42_sommerfeld`` (CLI ``--nec42-sommerfeld``, 2 or 3) is the NEC-4.2
    engine's Sommerfeld ground card. None takes ``[engines] nec42_sommerfeld``
    from the settings file, then 2. It binds only the ``nec42`` engine and is
    ignored for the others, so one flag can ride along a multi-engine crossing.

    ``nominal_nsegs`` is the mesh density the builder should run at (#1543).
    ``None`` leaves the builder alone AND leaves the return value a bare class
    or ``partial``, which is what the engine-spec tests read — the density is
    a CLI-layer decision (`engine_density`, `--nominal-nsegs`), so calling
    this function with an engine name alone still means "just bind the
    engine".
    """
    name, kwargs = parse_engine_spec(engine_spec)
    cls = ENGINE_CLASSES[name]
    # An UNSET ground binds the engine alone (the engine-spec tests read a
    # bare class here). The CLI never leaves it unset: `resolve_ground`
    # hands every engine the same value, because the engines' own defaults
    # disagree — PyNEC and NEC-2 assume a finite ground, momwire and NEC-5
    # free space — and a multi-engine sweep that let each engine pick was
    # comparing two physics without saying so (AK#1563).
    if ground_spec is not _GROUND_UNSET:
        kwargs["ground"] = ground_spec
    if extended_kernel and name != "momwire":
        raise argparse.ArgumentTypeError(
            f"--extended-kernel only applies to the momwire engine "
            f"(got {name!r}, issue #849, momwire >= 0.26.0)"
        )
    if exact_kernel is not None:
        from .engines.momwire import normalize_exact_kernel

        try:
            exact = normalize_exact_kernel(exact_kernel)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from None
        if exact is not False and name != "momwire":
            raise argparse.ArgumentTypeError(
                f"--exact-kernel {exact_kernel} only applies to the momwire "
                f"engine's B-spline basis (got {name!r}, momwire#1408)"
            )
        if name == "momwire" and exact is not None:
            kwargs["exact_kernel"] = exact
    # A deck's request on another engine is left alone, as before #849:
    # PyNEC's own EK support (#414) isn't wired to a deck or this flag.
    if name == "momwire":
        if extended_kernel is None:
            deck = deck_extended_kernel
            if deck is EK_BY_DIALECT:
                kwargs["extended_kernel_default"] = True
            elif deck:
                kwargs["extended_kernel"] = True
        elif extended_kernel:
            kwargs["extended_kernel"] = True
    if name == "nec42":
        if nec42_sommerfeld is None:
            from .settings_file import nec42_sommerfeld as file_sommerfeld

            try:
                nec42_sommerfeld = file_sommerfeld()
            except ValueError as exc:
                raise argparse.ArgumentTypeError(str(exc)) from None
        if nec42_sommerfeld is not None:
            kwargs["sommerfeld"] = int(nec42_sommerfeld)
    factory = cls if not kwargs else _EngineFactory(cls, **kwargs)
    return factory if nominal_nsegs is None else _mesh_at(factory, int(nominal_nsegs))


_GROUND_UNSET = object()


def file_ground_default(ground, builder):
    """AK#1432: with no --ground, a file design's own ground (its GE/GN
    cards, `file_designs._make_builder`'s `file_ground`) is the default —
    the deck says what it models. Free space is passed as "free", which
    every engine reads as no ground; a bare None would mean "the engine's
    default" to NEC-2 and PyNEC (finite), the very confusion this closes.
    Catalog designs carry no `file_ground` and keep the engine's default;
    an explicit --ground always wins."""
    if ground is not _GROUND_UNSET:
        return ground
    cls = builder if isinstance(builder, type) else type(builder)
    fg = getattr(cls, "file_ground", _GROUND_UNSET)
    if fg is _GROUND_UNSET:
        return _GROUND_UNSET
    return "free" if fg is None else fg


# The CLI's one ground when nothing else names it (AK#1563): ONE value for
# every engine, stated in the output. Sommerfeld over average soil since
# AK#1856, the same ground as the workbench's default slot X, so a CLI run and
# the workbench answer alike out of the box. It was free space, when the app
# started with the ground off; the catalog run (2026-10-02) put free space and
# refl-coef double digits off on the low antennas and verticals people model.
# A deck that carries GE/GN cards still wins through `file_ground_default`,
# and `--ground free` is one flag away.
CLI_DEFAULT_GROUND = ("finite", 13.0, 0.005)


def resolve_ground(ground_arg, builder=None):
    """The ground every engine of a CLI run receives: an explicit --ground
    parsed, else a file design's own ground, else `CLI_DEFAULT_GROUND`.
    Never `_GROUND_UNSET` — an engine's own default is not a CLI notion."""
    ground = ground_arg if ground_arg is _GROUND_UNSET else parse_ground(ground_arg)
    if builder is not None:
        ground = file_ground_default(ground, builder)  # AK#1432
    if ground is _GROUND_UNSET:
        ground = CLI_DEFAULT_GROUND
    return ground


def format_ground(ground):
    """One line naming a ground spec, for a table header or a log."""
    if ground is None or ground == "free":
        return "free space"
    if ground == "pec":
        return "pec"
    if isinstance(ground, tuple) and ground:
        kind = ground[0]
        if kind == "finite":
            return f"finite {ground[1]:g}/{ground[2]:g} (Sommerfeld-Norton)"
        if kind == "finite-fast":
            return f"finite-fast {ground[1]:g}/{ground[2]:g} (reflection-coefficient)"
        if kind == "mininec":
            return (
                f"mininec {ground[1]:g}/{ground[2]:g} "
                "(perfect-ground currents, real-ground pattern)"
            )
        return kind
    return str(ground)


def _solve_for_budget(eng) -> None:
    """Run whichever solve stamps the duck-typed power-budget attributes.

    momwire and PyNEC stamp ``_excited_power_budget`` / ``_excited_p_in`` /
    ``_excited_efficiency`` as a side effect of ``current_distribution()``, off
    the in-process solve they already have. The SUBPROCESS engines — NEC-2 and
    NEC-5 — stamp them only in ``solve_snapshot``, which reads the POWER BUDGET
    block out of the one printout it parses. So ``current_distribution()`` alone
    left every reader here with None, and ``--power`` printed no table on
    ``--engine nec2`` / ``--engine nec5`` where a PyNEC run printed one (found
    while documenting `NEC2Engine.solve_snapshot`, issue #1354).

    ONE process either way: the snapshot REPLACES the `current_distribution()`
    call rather than following it, and only the two engines that have the method
    take that branch — so the momwire and PyNEC output cannot move. Verified
    byte-identical before and after on both.

    What this fixes and what it does not. The `pattern` command's TOTALS table
    now prints on the subprocess engines. The `--power` SCHEMATIC annotation does
    NOT change, and cannot be fixed this way: it matches watts to per-BRANCH
    block labels, and a NEC-2 or NEC-5 printout carries "Radiated" / "Wire loss"
    (and one NETWORK LOSS total), never a figure per branch. Nothing matches, so
    the SVG is byte-identical — measured, not assumed. The call is still made
    here, because after it the duck-typed attributes are CORRECT rather than
    absent, and the next reader of them is not owed the same surprise.
    """
    snapshot = getattr(eng, "solve_snapshot", None)
    if snapshot is not None:
        snapshot()
    else:
        eng.current_distribution()


def _fixed_segment_counts(builder) -> bool:
    """True for a file design, whose wires carry the file's own segment
    counts so that no density re-meshes it (`file_designs._make_builder`)."""
    if builder is None:
        return False
    cls = builder if isinstance(builder, type) else getattr(builder, "func", builder)
    cls = cls if isinstance(cls, type) else type(cls)
    ui = getattr(cls, "default_params", {}).get("ui_params") or {}
    return bool(ui.get("fixed_segment_counts"))


# What a deck read as NEC-4 or NEC-5 asks of the kernel (AK#1891): the
# extended one as a DEFAULT, which the engine falls back from where the basis
# or the deck refuses it. Truthy, so it reads as "the deck asks for EK".
EK_BY_DIALECT = "dialect"


def deck_extended_kernel_flag(builder_cls):
    """What `builder_cls`'s deck asks of the kernel: True for an `@file.nec`
    / `@file.ssn` deck read as NEC-2 that carries an EK card (issue #849,
    `file_designs._make_builder`'s `file_extended_kernel`), `EK_BY_DIALECT`
    for a deck read as NEC-4 or NEC-5 (`file_extended_kernel_default`),
    False for every ordinary catalog/user design (neither attribute exists
    on those classes)."""
    if getattr(builder_cls, "file_extended_kernel", False):
        return True
    if getattr(builder_cls, "file_extended_kernel_default", False):
        return EK_BY_DIALECT
    return False


# The advisory categories a command echoes to stderr: where a port landed
# (AK#1510), and a deck's default kernel the engine fell back from (AK#1891).
# A design solved with its crossings unjoined says so too.
_ECHOED = (
    "FeedPlacement",
    "ExtendedKernel",
    "UnjoinedCrossing",
    "SourceSegmentStep",
)
# momwire's deck-specific advisories echo their plain-words summary (AK#1981):
# before it, the engine captured them and a command printed nothing at all.
# RazorFarMeshClass is left out because it fires on every razor2p solve.
# ExtendedKernelAboveGround takes the place of the "ExtendedKernel" fallback
# note on a buried deck solved with B-spline (momwire 0.78) or razor2p
# (momwire 0.82).
_ECHOED_SUMMARY = (
    "CoarseCrossingNode",
    "SurfaceRadialHeight",
    "ExtendedKernelAboveGround",
)


def _echo_fixed_frequency_nt(builder, make, args, npoints):
    """AK#1681's note on stderr for a frequency sweep of a deck whose NT cards
    were written for one frequency (an EZNEC/AutoEZ export): the web app
    attaches it to every solve response, and the CLI printed nothing, so a
    sweep of such a deck read as a normal sweep while the networks were
    wrong away from their frequency. The frequencies are the ones the sweep
    solves: the design's own span when `--swr` is given none, else
    `gen_xs`'s, which every sweep path uses."""
    if args.param != "freq":
        return
    deck = getattr(builder, "file_deck_parsed", None)
    advise = getattr(deck, "fixed_frequency_advisory", None)
    cards = getattr(deck, "fixed_frequency_nts", None)
    held = getattr(deck, "held_lines", tuple)  # an .ez's held lines (AK#1973)
    # Nothing to say without the cards, so nothing is computed: the sweep's
    # own `design_range` read stays the only one (AK#1757's gate counts it).
    if advise is None or cards is None or not (cards() or held()):
        return
    antenna = make()
    if args.swr and (args.range, args.center, args.fraction) == (None, None, None):
        from .frequency_range import builder_range

        xs = builder_range(antenna).grid(args.npoints)
    else:
        from .sweep import gen_xs

        xs = gen_xs(
            antenna.freq, args.range, args.center, args.fraction, npoints, log=args.log
        )
    note = advise(list(xs))
    if note is not None:
        print(f"advisory: {note['text']}", file=sys.stderr)


class _FeedPlacementEcho:
    """Prints each distinct FeedPlacement advisory of the engines a command
    builds to stderr, once (AK#1510), so stdout stays the command's own output.

    A grid engine knows where its ports sit once it is built. The momwire
    engine learns it from its first solver, so one of those is read after it
    has solved (at the next engine the command builds, or when the command
    ends) and released once read: an optimizer's many engines are never all
    held at once."""

    def __init__(self):
        self._pending = []
        self._seen = set()

    def watch(self, factory):
        def build(*args, **kwargs):
            eng = factory(*args, **kwargs)
            self._pending.append(eng)
            self.flush()
            return eng

        return build

    def flush(self, final=False):
        waiting = []
        for eng in self._pending:
            unsolved = (
                isinstance(eng, MomwireEngine)
                and getattr(eng, "_placement_notes", None) is None
            )
            if unsolved and not final:
                waiting.append(eng)
                continue
            for note in getattr(eng, "advisories", None) or ():
                text = note.get("text")
                if note.get("category") in _ECHOED_SUMMARY:
                    text = note.get("summary")
                    if text is None:
                        continue
                elif note.get("category") in _ECHOED:
                    text = note.get("summary") or text
                else:
                    continue
                if text not in self._seen:
                    self._seen.add(text)
                    print(f"advisory: {text}", file=sys.stderr)
            # What ran (momwire#1408): said once a run, only when the exact
            # ring kernel engaged, since that is the case a user did not ask
            # for by name when "auto" resolved it on.
            if getattr(eng, "exact_kernel_ran", None) and _EXACT_RAN not in self._seen:
                self._seen.add(_EXACT_RAN)
                print(f"note: {_EXACT_RAN}", file=sys.stderr)
        self._pending = waiting


_EXACT_RAN = (
    "the exact ring kernel ran on coaxial wire runs (by default where a "
    "segment is shorter than 3 radii; --exact-kernel off solves without it, "
    "momwire#1408)"
)


def _tolerant_console() -> None:
    """The tables print Ω, Δ and Γ, and a Windows stdout that is a pipe or a
    file is cp1252, which has none of them: the run computed everything and
    then died on the first row (#1566's Windows canary, gate 8). A real
    Windows console is not the problem — Python writes it as UTF-16 — so this
    fires only where the stream's own encoding cannot take the characters: a
    redirected stream becomes UTF-8, the right bytes for a file; a terminal
    that somehow cannot keeps its encoding and prints ? for what it lacks."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            "ΩΔΓ".encode(stream.encoding or "ascii")
        except (UnicodeEncodeError, LookupError):
            if stream.isatty():
                reconfigure(errors="replace")
            else:
                reconfigure(encoding="utf-8", errors="replace")


@contextlib.contextmanager
def csv_output(path):
    """``--csv PATH``'s sink (``sweep_csv.CsvOut``), or None when not given.
    ``-`` is stdout, which the command's printed tables would corrupt: for the
    run they go to stderr, and the CSV to the stdout of the moment it began."""
    if path is None:
        yield None
    elif path == "-":
        out = CsvOut("-", sys.stdout)
        with contextlib.redirect_stdout(sys.stderr):
            yield out
    else:
        yield CsvOut(path)


def _version_line() -> str:
    """``antennaknobs X (momwire Y)``: the versions a report should quote,
    from installed package metadata as the workbench's banner reads them."""
    from importlib.metadata import PackageNotFoundError, version

    def of(pkg):
        try:
            return version(pkg)
        except PackageNotFoundError:
            return "unknown"

    return f"antennaknobs {of('antennaknobs')} (momwire {of('momwire')})"


def cli(arguments=None):
    # AK#1428: `ANTENNAKNOBS_LOG_LEVEL` turns on the engine run log here too.
    from .engine_capture import configure_logging_from_env

    configure_logging_from_env()
    _tolerant_console()
    placements = _FeedPlacementEcho()

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase log verbosity: -v for INFO, -vv for DEBUG "
        "(e.g. design-resolution and sweep tracing).",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=_version_line(),
        help="Print the antennaknobs and momwire versions and exit.",
    )

    subparsers = parser.add_subparsers(dest="command")

    def add_common(p, use_builders=False):
        p.add_argument(
            "--fn",
            type=str,
            default=None,
            help="Plot goes to the file, or displayed on screen if None.",
        )
        if use_builders:
            p.add_argument(
                "--builders",
                type=str,
                nargs="+",
                default=["dipoles.invvee:dipole", "dipoles.invvee"],
                help="Use this list of antenna builders. Each spec is "
                '"family.design[:variant]", "user.<name>", or "@file.nec" / '
                '"@file.ssn" / "@file.maa" / "@file.ez" to load a card deck / '
                "SimNEC circuit / MMANA-GAL model / EZNEC model directly.",
            )
        else:
            which = p.add_mutually_exclusive_group()
            which.add_argument(
                "--builder",
                type=str,
                default="dipoles.invvee:dipole",
                help='Use this antenna builder: "family.design[:variant]", '
                '"user.<name>", or "@file.nec" / "@file.ssn" / "@file.maa" / '
                '"@file.ez" to load a card deck / SimNEC circuit / MMANA-GAL '
                "model / EZNEC model directly, or @file.json for a block program.",
            )
            which.add_argument(
                "--blocks",
                metavar="FILE.json",
                default=None,
                help="Run this block program (docs/design/block-json-v1.md) as "
                "the design: the same as --builder @FILE.json.",
            )

    def add_engine_args(p, plural=False, allow_multi=False):
        if plural:
            p.add_argument(
                "--engines",
                type=str,
                nargs="+",
                default=["momwire"],
                help="One or more simulation backends. Each spec is "
                f'"{_MOMWIRE_SPEC_HELP}", '
                '"pynec", "opennec", "nec5", "nec2", or "nec42". sinusoidal is NEC-2\'s own formulation; '
                "sg is the same basis tested variationally "
                "and with the point-gap feed model. bs2 is the B-spline "
                "at degree 2, the default, and bs1 the same at degree=1 "
                "(tent basis). razor2p is a tent basis "
                "tested by NEC-5's own razor-blade rule (razor-blade "
                "testing) with its identified quadrature bound; plain razor (converged Gauss-Legendre "
                "quadrature) is off the roster (momwire#753) — construct "
                "RazorSolver(...) directly for that lane. See "
                "docs/reference/solver for the measured guidance. "
                "nec5 drives a licensed LOCAL NEC-5 binary and joins the "
                "roster only when $NEC5_EXE points at one — the real "
                "engine, not momwire:razor2p, which is momwire's "
                "independently written formulation twin. nec2 does the same "
                "for a NEC-2 console binary through $NEC2_EXE (nec2c, "
                "nec2++, or 4nec2's nec2dxs*.exe): the same physics as "
                "pynec, reached without linking to a GPL library. "
                "nec42 drives a licensed LOCAL NEC-4.2 binary through "
                "$NEC42_EXE, NEC-2's cards plus buried wires. "
                "Cross-products with --builders.",
            )
        elif allow_multi:
            p.add_argument(
                "--engine",
                type=str,
                action="append",
                default=None,
                help="Simulation backend(s) (default: momwire). A "
                "comma-separated list, or --engine repeated, crosses the "
                "sweep with one trajectory/line per engine (#1554) — a "
                "single spec behaves exactly as --engine always has. Each "
                f"spec is {_MOMWIRE_SPEC_HELP}, pynec, opennec, nec5, "
                "nec2, or nec42 — see the plain --engine's help for what each basis "
                "is. --swr/--gain/--patterns and a --param nominal_nsegs "
                "convergence study each still take exactly one engine.",
            )
        else:
            p.add_argument(
                "--engine",
                type=str,
                default="momwire",
                help=f"Simulation backend: {_MOMWIRE_SPEC_HELP} | "
                "pynec | opennec | nec5 | nec2 | nec42 (default: momwire). sinusoidal is "
                "NEC-2's own "
                "formulation; sg is the same basis tested "
                "variationally and with the point-gap feed model. "
                "bs2 is the B-spline at degree 2, the default, and bs1 "
                "the same at degree=1 (tent basis). "
                "razor2p is a tent basis tested by NEC-5's own "
                "razor-blade rule with its identified quadrature bound; "
                "plain razor (converged Gauss-Legendre "
                "quadrature) is off the roster (momwire#753) — construct "
                "RazorSolver(...) directly for that lane. See "
                "docs/reference/solver for the measured guidance. "
                "pynec needs the optional pynec-accel package and opennec "
                "the optional pyopennec one (OpenNEC, NEC-2 again); nec5 drives "
                "a licensed LOCAL NEC-5 binary and joins the roster only "
                "when $NEC5_EXE points at one — the real engine, not "
                "momwire:razor2p, momwire's independently written "
                "formulation twin. nec2 drives a NEC-2 console binary "
                "through $NEC2_EXE (nec2c, nec2++, 4nec2's nec2dxs*.exe) — "
                "the same physics as pynec without linking to a GPL "
                "library, which is why the frozen workbench can offer it. "
                "nec42 drives a licensed LOCAL NEC-4.2 binary through "
                "$NEC42_EXE — NEC-2's cards, with buried wires served over "
                "the Sommerfeld ground; "
                "momwire is always available.",
            )
        p.add_argument(
            "--ground",
            default=_GROUND_UNSET,
            help="Ground model: free | pec | finite[:<eps_r>,<sigma>] "
            "(Sommerfeld-Norton, both engines) | finite-fast[:<eps_r>,<sigma>] "
            "(reflection-coefficient approximation) | mininec[:<eps_r>,<sigma>] "
            "(EZNEC's MININEC type: perfect ground for the currents and "
            "impedance, the real ground for the pattern). Default: a file design's "
            "own GE/GN ground, else finite (Sommerfeld over average soil, the "
            "workbench's default ground, AK#1856) — ONE value handed to every "
            "engine named, never an engine's own default (AK#1563).",
        )
        p.add_argument(
            "--extended-kernel",
            dest="extended_kernel",
            default=None,
            action=argparse.BooleanOptionalAction,
            help="Apply NEC's extended thin-wire kernel (the EK card) on the "
            "momwire engine (issue #849, needs momwire >= 0.26.0), or with "
            "--no-extended-kernel solve with the reduced one. Every "
            "momwire basis but pulse serves it; "
            "combining it with model_options "
            "use_singular_enrichment also refuses (momwire#271). Matters for "
            "fat wires (radius comparable to segment length). Without "
            'either flag a "@file.nec" deck decides: a NEC-2 deck\'s own EK '
            "card turns the kernel on, and a deck read as NEC-4 or NEC-5 "
            "solves with it by default (AK#1891), falling back to the reduced "
            "kernel with an advisory where the basis or the deck refuses it. "
            "Only applies to the momwire engine.",
        )
        p.add_argument(
            "--exact-kernel",
            dest="exact_kernel",
            default=None,
            choices=("auto", "on", "off"),
            help="The exact ring kernel on coaxial pairs (momwire#1408), on "
            "the momwire engine's B-spline basis: the same line at the same "
            "radius takes the exact tube kernel at every separation, while "
            "bends and other wires keep the kernel --extended-kernel selects "
            "(across a bend that is a small step, ~1e-4 relative at 50 mm "
            "radius, momwire#1413). Default auto: on wherever some segment is "
            "shorter than 3 radii and the route serves it (not buried wires, "
            "singular enrichment or the sector route), off elsewhere. Needs a "
            "momwire that serves it; on other engines and bases only off is "
            "accepted.",
        )
        p.add_argument(
            "--nec42-sommerfeld",
            dest="nec42_sommerfeld",
            type=int,
            choices=(2, 3),
            default=None,
            help="NEC-4.2's Sommerfeld ground card for the nec42 engine: 2 "
            "(GN 2, the default) or 3 (GN 3, its newer Sommerfeld "
            "evaluation, which can differ from GN 2 by around an ohm on "
            "buried designs). Overrides [engines] nec42_sommerfeld in "
            "settings.toml. Ignored by the other engines.",
        )
        p.add_argument(
            "--nominal-nsegs",
            dest="nominal_nsegs",
            type=int,
            default=None,
            help="Mesh density in segments per quarter-wave at the design "
            "frequency, overriding the engine's own default (issue #1543). "
            "Naming a basis picks that basis's converged density — "
            "momwire:razor2p and nec5 at 40, momwire:bs2 at 15 (20 at "
            "degree 1), pynec/nec2/nec42 at 21 — and a bare --engine momwire keeps "
            "the framework default of 21. A card deck carries its own GW "
            "segment counts, so neither the default nor this flag changes "
            "one.",
        )

    def add_pattern_common(p):
        p.add_argument(
            "--elevation_angle",
            default=15,
            type=float,
            help="Elevation angle for azimuth plot.",
        )
        p.add_argument(
            "--azimuth_f",
            default=0,
            type=int,
            help="Azimuth angle (front) for the elevation plot.",
        )
        p.add_argument(
            "--azimuth_r",
            default=180,
            type=int,
            help="Azimuth angle (rear) for the elevation plot.",
        )

    # (engine spec, N, file mesh) already announced this run, so a command that
    # builds many engines from one spec says it once.
    announced_density = set()

    def density_from_args(args, engine_spec, builder=None):
        """The density `engine_spec` runs at, announced once per (spec, N).

        The line goes to STDERR beside the engine name (#1543) so that a
        number quoted from a run carries the N that produced it, and so that
        stdout stays the command's own output — the same split the
        feed-placement advisories use.

        A file design meshes at its own segment counts whatever the density
        says (`ui_params["fixed_segment_counts"]`), so for one the line says
        that instead: "N=40 (engine default)" on a deck read as though the
        engine had thrown the deck's segmentation away (AK#1769).
        """
        n = getattr(args, "nominal_nsegs", None)
        why = "--nominal-nsegs"
        if n is None:
            n = engine_density(engine_spec)
            why = "engine default"
        fixed = _fixed_segment_counts(builder)
        if n is None or (engine_spec, n, fixed) in announced_density:
            return n
        announced_density.add((engine_spec, n, fixed))
        if fixed:
            unused = (
                "; --nominal-nsegs does not re-mesh a file" if why[0] == "-" else ""
            )
            print(
                f"engine {engine_spec}: the file's own segment counts{unused}",
                file=sys.stderr,
            )
        else:
            print(f"engine {engine_spec}: N={n} segments/wire ({why})", file=sys.stderr)
        return n

    def engine_factory_from_args(args, deck_extended_kernel=False, builder=None):
        ground = resolve_ground(args.ground, builder)  # AK#1432, AK#1563
        return placements.watch(
            make_engine_factory(
                args.engine,
                ground,
                extended_kernel=args.extended_kernel,
                exact_kernel=getattr(args, "exact_kernel", None),
                nec42_sommerfeld=getattr(args, "nec42_sommerfeld", None),
                deck_extended_kernel=deck_extended_kernel,
                nominal_nsegs=density_from_args(args, args.engine, builder),
            )
        )

    def engine_factories_from_args(
        args, deck_extended_kernel=False, builder=None, mesh_density=True
    ):
        """One engine factory per `--engine` spec (#1554), keyed by spec in
        the order given — `sweep`'s multi-engine path, where `args.engine`
        is `_engine_specs`' comma/repeated-flag list rather than the plain
        string `engine_factory_from_args` above reads.

        `mesh_density=False` stands the #1543 density wrapper down: a
        `--param nominal_nsegs` convergence study sets `nominal_nsegs`
        itself, rung by rung, and the wrapper would otherwise reset it to
        the engine's own default on every single solve, fighting the sweep
        it is supposed to be running.
        """
        ground = resolve_ground(args.ground, builder)  # AK#1432, AK#1563
        out = {}
        for spec in _engine_specs(args.engine):
            density = density_from_args(args, spec, builder) if mesh_density else None
            out[spec] = placements.watch(
                make_engine_factory(
                    spec,
                    ground,
                    extended_kernel=args.extended_kernel,
                    exact_kernel=getattr(args, "exact_kernel", None),
                    nec42_sommerfeld=getattr(args, "nec42_sommerfeld", None),
                    deck_extended_kernel=deck_extended_kernel,
                    nominal_nsegs=density,
                )
            )
        return out

    p = subparsers.add_parser("draw", help="Draw antenna")
    add_common(p)

    def f(args):
        builder = get_builder(args.builder)
        AntennaBuilder.draw(builder().build_wires(), fn=args.fn)

    p.set_defaults(func=f)

    p = subparsers.add_parser("sweep", help="Sweep antenna")
    add_common(p)
    add_engine_args(p, allow_multi=True)
    add_pattern_common(p)
    p.add_argument(
        "--param",
        type=str,
        default="freq",
        help="Variable to sweep. `nominal_nsegs` is a convergence study "
        "(#1554): int rungs, the app's own ladder [8, 12, 17, 24, 34, 48, "
        "68] by default, geometric spacing with --range/--npoints, one cold "
        "solve per rung per --engine, a table on stdout, and the extrapolated "
        "Z∞ per engine (observed order p when the ladder is asymptotic, the "
        "workbench's same estimator) on the chart and in the table.",
    )
    p.add_argument(
        "--range", nargs=2, default=None, type=float, help="Range for sweep."
    )
    p.add_argument(
        "--center", default=None, type=float, help="Center if range not given."
    )
    p.add_argument(
        "--fraction", default=None, type=float, help="Fraction around center for range."
    )
    p.add_argument(
        "--npoints",
        default=None,
        type=int,
        help="Points in the range (21 for a frequency sweep; a --param "
        "nominal_nsegs study takes the app's seven-rung ladder unless "
        "--range or --npoints says otherwise, #1554).",
    )
    p.add_argument(
        "--gain",
        default=False,
        action="store_true",
        help="Plot gain instead of impedance.",
    )
    p.add_argument(
        "--use_smithchart",
        default=False,
        action="store_true",
        help="Plot impedance using a smithchart.",
    )
    p.add_argument(
        "--swr",
        default=False,
        action="store_true",
        help="Plot SWR + reflection magnitude against the swept --param "
        "(default freq, which uses the engine's fast vectorized sweep).",
    )
    p.add_argument("--z0", default=50, type=float, help="Reference impedance.")
    p.add_argument(
        "--csv",
        default=None,
        metavar="PATH",
        help="Also write the sweep's numbers as CSV: one row per swept point, "
        "the swept parameter then R_ohm and X_ohm per curve (a column group "
        "per engine when several; per port on a multi-port design), plus SWR "
        "at --z0 with --swr, and a nominal_nsegs study's table columns "
        "(N_ach, dGamma). Full precision; --markers points are not written. "
        "`-` writes to stdout and sends the printed tables to stderr. Works "
        "with or without --fn; not with --gain or --patterns.",
    )
    p.add_argument(
        "--measured",
        default=None,
        help="Overlay a measured one-port Touchstone (.s1p, e.g. a NanoVNA "
        "sweep) on the chart, renormalized to --z0. Frequency sweeps only.",
    )
    p.add_argument(
        "--markers",
        default=[],
        nargs="+",
        type=float,
        help="Add markers at these values.",
    )

    p.add_argument(
        "--patterns",
        default=False,
        action="store_true",
        help="Compare patterns generated for each swept value.",
    )
    p.add_argument(
        "--set",
        dest="set_params",
        metavar="NAME=VALUE",
        nargs="+",
        default=[],
        help="Set design knobs before sweeping, e.g. --set freq=14 "
        "design_freq=14. Only the design's own knobs are accepted.",
    )
    p.add_argument(
        "--log",
        default=False,
        action="store_true",
        help="Space the --param points geometrically and draw a log x axis; "
        "an integer knob's points are rounded to ints (duplicates dropped). "
        "A nominal_nsegs study is always log-spaced.",
    )
    p.add_argument(
        "--adaptive",
        nargs="?",
        const=40,
        default=None,
        type=int,
        metavar="BUDGET",
        help="After the uniform --param grid, add up to BUDGET points (40 "
        "when bare) where R or X bends sharply: in rounds of at most 12, at "
        "the midpoints of the intervals whose drawn R or X polyline is off "
        "by more than 1%% of the autoscaled chart (the chord deviation the "
        "workbench's frequency refinement uses), never past 201 points in "
        "all (AK#1917). Off by default. A knob sweep on one engine; the "
        "table, chart and CSV hold every point.",
    )
    p.add_argument(
        "--density-preset",
        dest="density_preset",
        nargs="?",
        const=0,
        default=None,
        type=int,
        metavar="N",
        help="A --param nominal_nsegs study at x1/4, x1/2, x1, x2 and x4 of "
        "the converged N: the engine's own default density (the N the stderr "
        "line names), or N when given (AK#1917). Off by default; replaces "
        "--range / --npoints / --markers.",
    )
    p.add_argument(
        "--r-range",
        dest="r_range",
        nargs=2,
        type=float,
        default=None,
        metavar=("LO", "HI"),
        help="Pin the R (left) axis of a twin-axis impedance chart.",
    )
    p.add_argument(
        "--x-range",
        dest="x_range",
        nargs=2,
        type=float,
        default=None,
        metavar=("LO", "HI"),
        help="Pin the X (right) axis of a twin-axis impedance chart.",
    )
    p.add_argument(
        "--callouts",
        nargs="?",
        const="ends",
        default=None,
        choices=("ends", "markers", "all"),
        help="Label R and X with their values: ends (the default when the "
        "flag is bare) at the first and last points, markers also at every "
        "--markers point, all at every point. A nominal_nsegs study whose "
        "--markers are the whole ladder treats them as ordinary rungs.",
    )
    p.add_argument(
        "--panels",
        default=False,
        action="store_true",
        help="With several --engine specs: one twin-axis R/X panel per "
        "engine, side by side, instead of one chart coloured by engine. A "
        "nominal_nsegs study draws panels unless --overlay is given.",
    )
    p.add_argument(
        "--overlay",
        default=False,
        action="store_true",
        help="With several --engine specs: every engine on ONE twin-axis "
        "chart, R (solid) on the left axis and X (dashed) on the right, each "
        "axis shared by all engines so the curves compare directly; one "
        "colour and marker per engine.",
    )
    p.add_argument(
        "--only",
        default=None,
        choices=("r", "x"),
        help="Draw just one quantity of the R/X impedance chart on a single y "
        "axis (no twin): r for resistance, x for reactance. Works with one "
        "engine, --panels and --overlay; callouts label only that quantity, "
        "and the other quantity's --r-range / --x-range refuses.",
    )

    def run_sweep(args, csv):
        builder = get_builder(args.builder)
        # --set applies to the instances the sweep solves; `builder` itself
        # stays the resolved class/partial, whose attributes (a deck's EK
        # flag, its ground) the engine setup reads.
        refuse_retired("sweep", builder, [args.param])
        make = _with_params(builder, args.set_params)
        from .analyses import density_knob

        # `nominal_nsegs`, or the knob a design declares for the density role
        # (a SimNEC JamSegments count, AK#1757): the same convergence study.
        is_density_study = args.param == "nominal_nsegs" or args.param == (
            density_knob(builder())
        )
        _check_chart_flags(
            args,
            multi_engine=len(_engine_specs(args.engine)) > 1,
            density=is_density_study,
        )
        engine_specs = _engine_specs(args.engine)
        _apply_knob_sweep_hint(args, make, is_density_study)
        # None means "not given": the density study reads that (its ladder);
        # every frequency-sweep path keeps its 21.
        npoints = args.npoints if (args.npoints is not None or is_density_study) else 21

        # Usage errors named in decisions 2 and 6 (#1554): a --param
        # nominal_nsegs convergence study owns the density knob and is a
        # mesh-refinement notion, not a frequency-sweep one, so the flags
        # that assume the latter refuse by name rather than silently
        # fighting the sweep or producing a chart that answers the wrong
        # question.
        if is_density_study and args.nominal_nsegs is not None:
            raise SystemExit(
                "--nominal-nsegs conflicts with --param nominal_nsegs: the "
                "sweep sets the density itself, rung by rung"
            )
        if is_density_study and args.swr:
            raise SystemExit(
                "--swr is a frequency-sweep notion; it does not apply to a "
                "--param nominal_nsegs convergence study"
            )
        if is_density_study and args.gain:
            raise SystemExit(
                "--gain is a frequency-sweep notion; it does not apply to a "
                "--param nominal_nsegs convergence study"
            )
        if is_density_study and args.patterns:
            # Also closes a real crash: sweep_patterns expects one callable
            # engine, and a density study's `engine` below is a {spec:
            # factory} dict even with a single --engine, so it could not
            # take this branch anyway.
            raise SystemExit(
                "--patterns is a pattern-sweep notion; it does not apply to "
                "a --param nominal_nsegs convergence study"
            )
        _check_refine_flags(args, engine_specs, is_density_study, make)
        if len(engine_specs) > 1 and (args.swr or args.gain or args.patterns):
            raise SystemExit(
                "--swr/--gain/--patterns take exactly one engine; drop "
                "--engine to a single spec, or use the plain impedance "
                "sweep for a multi-engine chart"
            )

        if args.csv is not None and (args.patterns or args.gain):
            raise SystemExit(
                "--csv writes impedance rows; drop --patterns/--gain (a "
                "gain or pattern sweep has no R/X to write)"
            )

        measured = read_measured(args.measured, z0=args.z0) if args.measured else None
        if measured is not None and (args.patterns or args.gain):
            # Measured S11 has nothing to say about a pattern or gain chart.
            raise SystemExit(
                "--measured overlays an impedance/SWR chart; drop --patterns/--gain"
            )
        if is_density_study and measured is not None:
            raise SystemExit(
                "--measured is frequency data; it does not apply to a "
                "--param nominal_nsegs convergence study"
            )

        engines = engine_factories_from_args(
            args,
            deck_extended_kernel_flag(builder),
            builder=builder,
            mesh_density=not is_density_study,
        )
        # A density study always keeps its engines keyed by spec (even a
        # single one) so the table/chart can name them; every other sweep
        # keeps the pre-#1554 single-factory shape when only one engine was
        # asked for, which is what pins the byte-identical single-engine
        # output.
        engine = (
            engines
            if is_density_study or len(engines) > 1
            else next(iter(engines.values()))
        )
        _echo_fixed_frequency_nt(builder, make, args, npoints)
        if args.patterns:
            sweep_patterns(
                make(),
                args.param,
                rng=args.range,
                npoints=npoints,
                center=args.center,
                fraction=args.fraction,
                fn=args.fn,
                elevation_angle=args.elevation_angle,
                azimuth_f=args.azimuth_f,
                azimuth_r=args.azimuth_r,
                engine=engine,
            )
        elif args.swr:
            antenna = make()
            xs = None
            if args.param == "freq" and (args.range, args.center, args.fraction) == (
                None,
                None,
                None,
            ):
                # No span given: the design's own (a deck's FR card or
                # Generator sweep, its declared range, its band policy), the
                # rule `analyze` and the workbench read. --npoints alone keeps
                # that span and replaces its density; --center / --fraction
                # are the relative window they always were.
                from .frequency_range import builder_range

                xs = builder_range(antenna).grid(args.npoints)
            sweep_swr(
                antenna,
                args.param,
                z0=args.z0,
                rng=args.range,
                npoints=npoints,
                center=args.center,
                fraction=args.fraction,
                fn=args.fn,
                engine=engine,
                measured=measured,
                xs=xs,
                csv=csv,
            )
        elif args.gain:
            sweep_gain(
                make(),
                args.param,
                rng=args.range,
                npoints=npoints,
                center=args.center,
                fraction=args.fraction,
                fn=args.fn,
                engine=engine,
            )
        else:
            sweep(
                make(),
                args.param,
                rng=args.range,
                npoints=npoints,
                center=args.center,
                fraction=args.fraction,
                use_smithchart=args.use_smithchart,
                fn=args.fn,
                z0=args.z0,
                markers=args.markers,
                engine=engine,
                ground_label=format_ground(resolve_ground(args.ground, builder)),
                measured=measured,
                log=args.log,
                r_range=args.r_range,
                x_range=args.x_range,
                callouts=args.callouts,
                panels=args.panels,
                overlay=args.overlay,
                only=args.only,
                csv=csv,
                adaptive=args.adaptive,
                density_ladder=args.density_ladder,
            )

    def f(args):
        with csv_output(args.csv) as csv:
            run_sweep(args, csv)

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "band-loss",
        help="Per-band power budget of a station whose tuner retunes on every "
        "band, and the knob value that makes the worst band least bad",
    )
    add_common(p)
    add_engine_args(p)
    p.add_argument(
        "--freqs",
        default=None,
        help="Comma-separated band frequencies in MHz. Default: the design's "
        "own band_freqs (wire.doublet_remote_tuner: WA7ARK's 3.6-28.5 MHz table).",
    )
    p.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KNOB=VALUE",
        help="Set a knob before solving (repeatable), e.g. --set balun_ratio=1:4. "
        "Applied after the design's own band_loss_params "
        "(wire.doublet_remote_tuner: tuner_mode=auto).",
    )
    p.add_argument(
        "--search",
        default=None,
        metavar="KNOB=LO:HI:STEP",
        help="Search KNOB over [LO, HI] for the value whose WORST band delivers "
        "the most to the antenna: a grid every STEP, then a bounded "
        "refinement (band_loss.search). Prints the table at the start "
        "value and at the best one.",
    )
    p.add_argument(
        "--each",
        default=None,
        metavar="KNOB=V1,V2,...",
        help="Run once per value of KNOB (a discrete knob, e.g. "
        "balun_ratio=1:1,1:4), and with --search name the best of them.",
    )

    def f(args):
        import warnings

        from . import band_loss
        from .auto_match import TunerAdvisory

        builder_cls = get_builder(args.builder)

        def coerce(builder, item, flag):
            k, sep, v = item.partition("=")
            if not sep or k not in builder._params or k == "ui_params":
                raise SystemExit(
                    f"band-loss: {flag} {item!r}: not KNOB=VALUE of a knob"
                )
            try:
                return k, band_loss.parse_knob_value(builder._params[k], v)
            except ValueError as e:
                raise SystemExit(f"band-loss: {flag} {item!r}: {e}") from None

        def fresh():
            builder = builder_cls()
            # The design's own band-loss knobs first (a station with a
            # manual tuner puts it in its auto mode), then the user's --set.
            for k, v in (getattr(builder_cls, "band_loss_params", None) or {}).items():
                setattr(builder, k, v)
            for item in args.set:
                k, v = coerce(builder, item, "--set")
                setattr(builder, k, v)
            return builder

        if args.freqs:
            freqs = [float(x) for x in args.freqs.split(",") if x.strip()]
        else:
            freqs = list(getattr(builder_cls, "band_freqs", None) or ())
        if not freqs:
            raise SystemExit("band-loss: this design names no band_freqs; give --freqs")
        search = None
        if args.search is not None:
            knob, sep, rng = args.search.partition("=")
            try:
                lo, hi, step = (float(x) for x in rng.split(":"))
            except ValueError:
                raise SystemExit(
                    f"band-loss: --search {args.search!r} is not KNOB=LO:HI:STEP"
                ) from None
            if not sep or knob not in builder_cls()._params:
                raise SystemExit(f"band-loss: --search names no knob: {args.search!r}")
            search = (knob, lo, hi, step)
        each = [None]
        if args.each is not None:
            k, sep, vals = args.each.partition("=")
            each = [
                coerce(builder_cls(), f"{k}={v}", "--each") for v in vals.split(",")
            ]
        factory = engine_factory_from_args(
            args, deck_extended_kernel_flag(builder_cls), builder=builder_cls
        )
        ground = format_ground(resolve_ground(args.ground, builder_cls))
        print(f"band-loss {args.builder}: {len(freqs)} bands; ground: {ground}")
        if args.set:
            print(f"  set: {', '.join(args.set)}")
        results = []
        # A band the tuner cannot match is printed under each table it is in
        # (`band_loss.out_of_reach`: why, and the SWR the rig sees); the
        # advisory per band per search point would bury the tables.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", TunerAdvisory)
            for kv in each:
                builder = fresh()
                tag = ""
                if kv is not None:
                    setattr(builder, *kv)
                    tag = f" [{kv[0]} = {kv[1]}]"
                if search is None:
                    print(f"--{tag} --")
                    for line in band_loss.format_table(
                        band_loss.band_losses(builder, factory, freqs)
                    ):
                        print(line)
                    continue
                knob, lo, hi, step = search
                start = getattr(builder, knob)
                print(f"-- at {knob} = {start:g} (as set){tag} --")
                before = band_loss.band_losses(builder, factory, freqs)
                for line in band_loss.format_table(before):
                    print(line)
                res = band_loss.search(builder, factory, freqs, knob, lo, hi, step=step)
                print(
                    f"-- best {knob} = {res.best:.4g} over [{lo:g}, {hi:g}]{tag} "
                    f"({len(res.tried)} points"
                    + (
                        f", the antenna's Y reused {res.reused}×"
                        if res.reused_y
                        else ""
                    )
                    + ") --"
                )
                for line in band_loss.format_table(res.bands):
                    print(line)
                w0, w1 = band_loss.worst(before), res.worst
                print(
                    f"worst band{tag}: {100 * w0.antenna_fraction:.2f}% at "
                    f"{knob} = {start:g} ({w0.f_mhz:g} MHz) -> "
                    f"{100 * w1.antenna_fraction:.2f}% at {knob} = {res.best:.4g} "
                    f"({w1.f_mhz:g} MHz)"
                )
                results.append((kv, res, w0))
        if len(results) > 1:
            kv, res, w0 = max(results, key=lambda r: r[1].worst.antenna_fraction)
            print(
                f"best of {args.each}: {kv[0]} = {kv[1]}, {search[0]} = "
                f"{res.best:.4g}: {100 * res.worst.antenna_fraction:.2f}% reaches "
                f"the antenna on its worst band ({res.worst.f_mhz:g} MHz)"
            )

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "analyze",
        help="List or run a design's analyses (sweep framework, step 1)",
    )
    add_common(p)
    add_engine_args(p)
    p.add_argument(
        "--list",
        dest="list_analyses",
        default=False,
        action="store_true",
        help="List the design's analyses, one line each, with the reason any "
        "of them cannot run here (UNAVAILABLE on this design, over the "
        "curve cap, or not in the CLI yet).",
    )
    p.add_argument(
        "--analysis",
        default=None,
        help="The analysis to run, by the name --list shows.",
    )
    p.add_argument(
        "--list-studies",
        default=False,
        action="store_true",
        help="List the studies (analyses over several designs, from a "
        "build_studies() in a .py in the catalog's studies/ directory or in "
        "~/.antennaknobs/studies/), with the reason any cannot run. With "
        "--builder, the studies that design's tab lists: those crossing it, "
        "and its Builder's own build_studies() method (this design against "
        "its references), which is listed only there.",
    )
    p.add_argument(
        "--study",
        default=None,
        help="The study to run, by the name --list-studies shows "
        "(source:name), its source when that holds one study, or its bare "
        "name when only one study has it.",
    )
    p.add_argument(
        "--code",
        default=False,
        action="store_true",
        help="With --analysis or --study: print its Python instead of running it.",
    )
    p.add_argument(
        "--apply",
        default=False,
        action="store_true",
        help="With --study naming a kept optimize run (an.Optimize): load its "
        "stored result without searching, print the knobs and each band's "
        "reading there, and compare them with what was stored.",
    )
    p.add_argument(
        "--override-engine",
        default=None,
        metavar="ENGINE",
        help="With --study naming a kept optimize run (an.Optimize): run it "
        "(or --apply it) on this engine instead of the one it was kept with, "
        "to compare the stored result on another engine. A kept run's own "
        "engine otherwise wins over --engine.",
    )
    p.add_argument("--z0", default=50, type=float, help="Reference impedance.")
    p.add_argument(
        "--csv",
        default=None,
        metavar="PATH",
        help="With --analysis: also write the swept numbers as CSV, one row "
        "per swept point and a column group per curve (engine / ground / "
        "design cell): R_ohm and X_ohm, plus SWR on a frequency sweep, and "
        "N_ach and dGamma on a density study. A pattern (sweep=None) writes its "
        "cuts instead: cut, angle_deg, and a gain_dBi column per cell, one block "
        "of rows per cut; a pattern of only an.PatternTable writes the table, a "
        "row per cell with its metric columns. A Currents view (current "
        "convergence, AK#2467) writes I(s) instead, one row per sample of each "
        "wire at each rung: s_m, I_re, I_im, |I|, phase and the error columns "
        "(beside the impedance CSV, as <stem>-currents.csv, when the analysis "
        "also draws impedance). Full precision. `-` writes to "
        "stdout and sends the printed tables to stderr. A two-sweep map has no "
        "such form and refuses.",
    )

    # None, not the shared default: `--list-studies --builder X` filters to
    # the studies crossing X, and only an explicit --builder may do that.
    p.set_defaults(builder=None)

    def run_analyze(args, csv):
        from . import analyses as an
        from . import analysis_run, studies

        given = [
            flag
            for flag, on in (
                ("--list", args.list_analyses),
                ("--analysis", args.analysis is not None),
                ("--list-studies", args.list_studies),
                ("--study", args.study is not None),
            )
            if on
        ]
        if len(given) > 1:
            raise SystemExit(f"analyze: give one of {' / '.join(given)}")
        if args.list_studies:
            for line in analysis_run.study_lines(args.builder, get_builder):
                print(line)
            return
        if args.study is not None:
            # A method study is its design's (AK#1757 step 7): found with
            # --builder, or when the full name's source is that design.
            spec = args.builder
            if spec is None and studies.SEP in args.study:
                spec = args.study.partition(studies.SEP)[0]
            try:
                found = studies.pool(spec, get_builder(spec)()) if spec else None
            except (SystemExit, ValueError):
                found = None  # a module or user-file source, not a design
            study = studies.find(args.study, found)
            analysis = study.analysis
            # A study has no design of its own (AK#1757 step 7): its cells
            # are all design cells, and the run is hosted by the design the
            # --builder names when the study crosses it (as the workbench
            # hosts it on that tab), else by its first design.
            host = (
                args.builder
                if args.builder is not None and study.includes(args.builder)
                else study.designs[0]
            )
            builder = get_builder(host)
        else:
            builder = get_builder(args.builder or "dipoles.invvee:dipole")
        if args.list_analyses:
            for line in analysis_run.list_lines(builder()):
                print(line)
            return
        if args.study is None:
            if args.analysis is None:
                raise SystemExit(
                    "analyze: give --list, --analysis NAME, --list-studies or "
                    "--study NAME"
                )
            analysis = analysis_run.find(builder(), args.analysis)
        if args.code:
            # With the imports a callable metric's function needs (AK#1828).
            print(an.code_with_imports(analysis))
            return
        if args.apply and not an.is_optimize(analysis):
            raise SystemExit(
                "analyze: --apply loads a kept optimize run's stored result; "
                f"{analysis.name!r} is an analysis, not an an.Optimize"
            )
        if args.override_engine is not None and not an.is_optimize(analysis):
            raise SystemExit(
                "analyze: --override-engine re-runs a kept optimize run on "
                f"another engine; {analysis.name!r} is an analysis, not an "
                "an.Optimize (give it --engine)"
            )

        def seam(design):
            """``design``'s builder factory, engine factory and ground label:
            the session's design, or one a design cross names, each with its
            own file ground and deck flags."""
            deck_ek = deck_extended_kernel_flag(design)

            def ground_for(spec):
                # An analysis's own ground wins; None is the session's
                # --ground, itself defaulting to a file design's own
                # (AK#1432, AK#1563).
                return resolve_ground(args.ground if spec is None else spec, design)

            def factory_for(engine_spec, ground_spec, density):
                if density and args.nominal_nsegs is not None:
                    raise SystemExit(
                        "--nominal-nsegs conflicts with a density analysis: the "
                        "sweep sets the density itself, rung by rung"
                    )
                # The seam `sweep` builds its engines through: a density study
                # stands the #1543 density wrapper down, since it moves the
                # density knob itself; any other sweep runs at the engine's own.
                return placements.watch(
                    make_engine_factory(
                        engine_spec,
                        ground_for(ground_spec),
                        extended_kernel=args.extended_kernel,
                        exact_kernel=getattr(args, "exact_kernel", None),
                        nec42_sommerfeld=getattr(args, "nec42_sommerfeld", None),
                        deck_extended_kernel=deck_ek,
                        nominal_nsegs=(
                            None
                            if density
                            else density_from_args(args, engine_spec, design)
                        ),
                    )
                )

            return (
                design,
                factory_for,
                lambda spec: format_ground(ground_for(spec)),
            )

        if an.is_optimize(analysis):
            run_optimize_study(analysis, args, seam)
            return
        _, factory_for, ground_label_for = seam(builder)
        analysis_run.run(
            analysis,
            builder,
            factory_for=factory_for,
            ground_label_for=ground_label_for,
            session_engine=args.engine,
            z0=args.z0,
            fn=args.fn,
            design_seam=lambda name: seam(get_builder(name)),
            csv=csv,
        )

    def run_optimize_study(o, args, seam):
        """``analyze --study`` on a kept multi-band run (AK#1906): search
        again from its start, or with ``--apply`` load its stored result, and
        compare either with what was stored."""
        from . import analysis_run, band_opt
        from . import optimize_study as ost
        from .web.optimize import DegenerateObjective
        from .web.optimize_bands import BandsRefused

        if args.csv is not None:
            raise SystemExit(
                "analyze: --csv writes a swept analysis's points; a kept "
                "optimize run prints its per-band table"
            )
        _, factory_for, _ = seam(get_builder(o.design))
        # The kept run's engine wins over --engine, so a re-run repeats it;
        # --override-engine is the explicit way to compare it on another
        # (#1921).
        engine = args.override_engine or o.engine or args.engine
        factory = factory_for(engine, o.ground, False)
        b = ost.prepared(o, get_builder)
        print(f"study {o.name!r}: {analysis_run.optimize_summary(o)}")
        if args.override_engine is not None:
            print(
                f"# engine {engine}, overriding the kept run's "
                f"{o.engine or 'session default'}: the stored columns are "
                "from that engine"
            )
        if args.apply:
            try:
                got = ost.apply(o, b, factory)
            except ValueError as e:
                raise SystemExit(f"analyze --apply: {e}") from None
            lines = ost.apply_lines(o, got)
            lines += ost.compare_lines(o, got["params"], got["bands"])
        else:
            units = {k.name: u for k in o.knobs if (u := band_opt.ui_unit(b, k.name))}
            try:
                res = ost.run(o, b, factory, knob_units=units)
            except (BandsRefused, DegenerateObjective) as e:
                raise SystemExit(f"analyze --study: {e}") from None
            lines = band_opt.report_lines(res)
            lines += ost.compare_lines(o, res["params"], res["bands_after"])
        for line in lines:
            print(line)

    def f(args):
        if args.csv is not None and (
            args.list_analyses or args.list_studies or args.code
        ):
            raise SystemExit(
                "analyze: --csv needs a run, not --list, --list-studies or --code"
            )
        with csv_output(args.csv) as csv:
            run_analyze(args, csv)

    p.set_defaults(func=f)

    p = subparsers.add_parser("optimize", help="Optimize antenna")
    add_common(p)
    add_engine_args(p)
    p.add_argument(
        "--params",
        nargs="+",
        default=None,
        type=str,
        help="Use these optimization params.",
    )
    p.add_argument("--z0", default=50, type=float, help="Use this reference impedance.")
    p.add_argument(
        "--set",
        dest="set_params",
        metavar="NAME=VALUE",
        nargs="+",
        default=[],
        help="Set design knobs before optimizing, held fixed while --params "
        "vary, e.g. --set tuner_c_side=balun. Only the design's own knobs "
        "are accepted.",
    )
    p.add_argument(
        "--resonance",
        default=False,
        action="store_true",
        help="Optimize to resonance instead of matching an impedance.",
    )
    p.add_argument(
        "--opt_gain",
        default=False,
        action="store_true",
        help="Also try to optimize gain.",
    )
    p.add_argument(
        "--bands",
        default=None,
        metavar="SPEC",
        help="Optimize across several frequencies at once (AK#1901). "
        "Comma-separated bands, each FREQ[:OBJECTIVE][:feed=N][:z0=OHM]"
        "[:knobs=A+B]: OBJECTIVE is swr (the default), res (X = 0) or z0 "
        "(Z = Z0); feed is the port the band is read at (default 0); knobs "
        "are the band's own knobs for --mode sequential. E.g. "
        "--bands 24.97,28.57 --params bands.0.length bands.1.length. "
        "A SPEC starting with '[' is JSON: a list of "
        '{"freq", "objective", "feed", "z0", "knobs"}. Each evaluation is '
        "one build of the design solved at every band. --params defaults to "
        "the bands' knobs; a group leaf is spelled bands.<i>.<leaf>.",
    )
    p.add_argument(
        "--mode",
        default="minimax",
        choices=("minimax", "root", "sequential"),
        help="With --bands: minimax (the default: minimise J = (1 - w) "
        "worst band + w mean over the bands), root (Newton, opt-in: needs as "
        "many equations as knobs, res = 1 and z0 = 2 per band, and reports "
        "whether a root exists in the box), or sequential (each band by its "
        "own knobs, in passes).",
    )
    p.add_argument(
        "--strategy",
        default=None,
        choices=("joint", "split"),
        help="With --bands, minimax form: how the knobs are searched "
        "(AK#2280). joint (the default) moves them all together, one build "
        "per evaluation. split finds which knobs only change the network (a "
        "tuner's L and C, a trap, a line length) and solves those on the kept "
        "antenna at every geometry tried, so only the other knobs cost "
        "builds. momwire engines; elsewhere the joint search runs and the "
        "report says so.",
    )
    p.add_argument(
        "--max-evals",
        dest="max_evals",
        default=None,
        type=int,
        help="With --bands: the budget in distinct points solved (default 60 "
        "per knob plus 40, at most 400).",
    )
    p.add_argument(
        "--tol",
        default=0.5,
        type=float,
        help="With --bands: sequential mode stops when every band's residual "
        "(|X|, or |Z - Z0|) is under this many ohms (default 0.5).",
    )
    p.add_argument(
        "--bound",
        action="append",
        default=[],
        metavar="NAME=LO:HI",
        help="With --bands: a knob's search range (repeatable), in the knob's "
        "own unit (the run header names it: an opened deck's capacitor is in "
        "pF). Without one a knob searches its ui_params min/max, else +/-20 %% "
        "of its value. A range that excludes the knob's value is refused.",
    )
    p.add_argument(
        "--mean-weight",
        dest="mean_weight",
        default=None,
        type=float,
        help="With --bands, minimax form: the tradeoff w in J = (1 - w) * "
        "worst band + w * mean of the bands (0 = pure worst band; default "
        "0.5, which keeps the easy bands from being made as bad as the "
        "hardest one).",
    )
    p.add_argument(
        "--objective-form",
        dest="objective_form",
        default=None,
        choices=("balanced", "softmax", "clipped_sum"),
        help="With --bands, minimax form: how the bands' values fold into one "
        "number (AK#2275). balanced (the default) is J = (1 - w) worst + w "
        "mean; softmax is the p-norm (sum v^p)^(1/p) (--p-norm, default 8), a "
        "smooth worst case; clipped_sum is sum max(v, T) and needs --target.",
    )
    p.add_argument(
        "--target",
        dest="target",
        default=None,
        type=float,
        help="With --bands, minimax form: a 'good enough' floor T. Each band's "
        "value becomes max(v, T) before the fold, so a band already under T "
        "stops counting (e.g. --target 1.2 for SWR).",
    )
    p.add_argument(
        "--p-norm",
        dest="p_norm",
        default=None,
        type=float,
        help="With --objective-form softmax: the norm's p (default 8).",
    )
    p.add_argument(
        "--passes",
        default=8,
        type=int,
        help="With --bands: at most this many sequential passes (default 8).",
    )
    p.add_argument(
        "--keep",
        default=None,
        metavar="PATH",
        help="With --bands: keep the run as a study file at PATH under the "
        "studies folder (~/.antennaknobs/studies/, e.g. ur0gt/160-80-40), "
        "trusted as the workbench's kept studies are: its start, knobs, "
        "ranges, bands and result as an an.Optimize, which `analyze --study` "
        "runs again and compares with this answer (AK#1906).",
    )
    p.add_argument(
        "--keep-name",
        dest="keep_name",
        default=None,
        metavar="NAME",
        help="With --keep: the study's name (default: the design and the bands).",
    )

    def keep_bands(args, start, free, bands, res):
        """``optimize --bands --keep``: the run as a study file (AK#1906)."""
        from . import keep
        from . import optimize_study as ost

        mhz = "/".join(f"{bd.freq_mhz:g}" for bd in bands)
        design = args.builder
        if design.startswith("@"):
            design = os.path.basename(design[1:])
        name = args.keep_name or f"{design} across {mhz} MHz"
        try:
            o = ost.from_run(
                name,
                start=start,
                free=free,
                bands=bands,
                res=res,
                mode=args.mode,
                mean_weight=args.mean_weight,
                tol=args.tol,
                max_evals=args.max_evals,
                z0=args.z0,
                engine=args.engine,
                # Unset is the design's own ground (a deck's GN card, else the
                # CLI default), which `analyze` resolves the same way.
                ground=None if args.ground is _GROUND_UNSET else args.ground,
            )
            saved = keep.save(o, args.keep, origin="optimize")
        except (TypeError, ValueError) as e:
            raise SystemExit(f"optimize --keep: {e}") from None
        print(f"# kept as the study {saved['name']!r} in {saved['path']}")

    def print_optimized(spec, b, names):
        """The run's knobs, for the user to keep. A Python design gets the
        params block to paste over its own; a file design (``@file``) has no
        params block, so it gets each optimized knob's value, in its unit,
        to set in the file."""
        from . import band_opt

        units = {nm: u for nm in names if (u := band_opt.ui_unit(b, nm))}
        if str(spec).startswith("@"):
            print(
                "# A file design has no params block to paste into. Set these "
                "in the file:"
            )
            for nm in names:
                u = f" {units[nm]}" if nm in units else ""
                print(f"#   {nm} = {float(band_opt._get_path(b, nm)):.6g}{u}")
            return
        print("# Optimized knobs — paste over the design's params block:")
        print(
            builder_params_source(b, name=emit_params_name(spec), default_precision=6)
        )

    def run_bands(args, builder, engine, fresh):
        from . import band_opt
        from .web.optimize import DegenerateObjective
        from .web.optimize_bands import BandsRefused, optimize_bands, parse_bands

        b = builder()
        try:
            bands = parse_bands(args.bands)
        except BandsRefused as e:
            raise SystemExit(f"optimize --bands: {e}") from None
        names = list(args.params or [])
        if not names:
            names = list(dict.fromkeys(k for bd in bands for k in bd.knobs))
        if not names:
            raise SystemExit(
                "optimize --bands: name the knobs to vary (--params, or knobs= "
                "on the bands)"
            )
        why = band_opt.fixed_frequency_refusal(b, [bd.freq_mhz for bd in bands])
        if why is not None:
            raise SystemExit(f"optimize --bands: {why}")
        try:
            bounds = band_opt.parse_bounds(args.bound)
        except ValueError as e:
            raise SystemExit(f"optimize --bound: {e}") from None
        free = band_opt.free_for(b, names, bounds=bounds)
        base = {f["name"]: float(band_opt._get_path(b, f["name"])) for f in free}
        if args.keep is not None:
            from . import optimize_study as ost

            # Before the run moves the knobs: the start it is kept with.
            try:
                start = ost.start_state(args.builder, b, fresh())
            except ValueError as e:
                raise SystemExit(f"optimize --keep: {e}") from None
        units = {nm: u for nm in names if (u := band_opt.ui_unit(b, nm))}
        split = {}
        if args.strategy == "split":
            from .knob_split import builder_split

            split = {
                "strategy": "split",
                "split": builder_split(b, engine, args.z0),
            }
        for fr in free:
            u = f" {units[fr['name']]}" if fr["name"] in units else ""
            print(
                f"# knob {fr['name']} = {base[fr['name']]:.6g}{u}, "
                f"range {fr['min']:.6g}..{fr['max']:.6g}{u}"
            )
        try:
            res = optimize_bands(
                base,
                free,
                bands,
                sweep_fn=band_opt.builder_sweep_fn(b, engine, args.z0),
                mode=args.mode,
                max_evals=args.max_evals,
                tol=args.tol,
                max_passes=args.passes,
                knob_units=units,
                **(
                    {}
                    if args.mean_weight is None
                    else {"mean_weight": args.mean_weight}
                ),
                **{
                    k: v
                    for k in ("objective_form", "target", "p_norm")
                    if (v := getattr(args, k)) is not None
                },
                **split,
            )
        except (BandsRefused, DegenerateObjective) as e:
            raise SystemExit(f"optimize --bands: {e}") from None
        for line in band_opt.report_lines(res):
            print(line)
        if args.keep is not None:
            keep_bands(args, start, free, bands, res)
        band_opt.apply(b, res["params"])
        print()
        print_optimized(args.builder, b, [f["name"] for f in free])

    def f(args):
        if args.keep is not None and args.bands is None:
            raise SystemExit("optimize: --keep keeps a multi-band run; give --bands")
        if args.strategy is not None and args.bands is None:
            raise SystemExit(
                "optimize: --strategy is a multi-band option; give --bands"
            )
        fresh = get_builder(args.builder)
        # --set knobs are part of the start: a kept study records them, as
        # the design's defaults (`fresh`) do not have them.
        builder = _with_params(fresh, args.set_params)
        engine = engine_factory_from_args(
            args, deck_extended_kernel_flag(fresh), builder=fresh
        )
        if args.bands is not None:
            run_bands(args, builder, engine, fresh)
            return
        refuse_retired("optimize", fresh, args.params)
        opt_builder = optimize(
            builder(),
            args.params,
            z0=args.z0,
            opt_gain=args.opt_gain,
            resonance=args.resonance,
            engine=engine,
        )
        print()
        print_optimized(args.builder, opt_builder, list(args.params or ()))
        compare_patterns([engine(builder()), engine(opt_builder)], fn=args.fn)

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "params", help="Print a design's knob values as paste-ready Python"
    )
    p.add_argument(
        "--builder",
        type=str,
        default="dipoles.invvee:dipole",
        help="Antenna builder (name, name:variant, or @file.nec/@file.ssn) to dump.",
    )
    p.add_argument(
        "--name",
        type=str,
        default=None,
        help="Variable name for the emitted block "
        "(default: <variant>_params, or default_params).",
    )
    p.add_argument(
        "--no-ui",
        dest="no_ui",
        default=False,
        action="store_true",
        help="Omit the ui_params block (knob values only).",
    )
    p.add_argument(
        "--wrap",
        choices=["dict", "mappingproxy"],
        default="dict",
        help="Wrap the block in MappingProxyType to match the catalog style.",
    )

    def f(args):
        builder = get_builder(args.builder)
        name = args.name or emit_params_name(args.builder)
        # For a real variant, emit only its deltas from default_params — the
        # minimal <variant>_params overlay (see resolve_variant_params). A bare
        # design / :default emits the full block, since it *is* the baseline.
        design, _, variant = args.builder.partition(":")
        base = None
        if variant and variant != "default":
            cls = resolve_class(design)
            if cls is not None and hasattr(
                getattr(cls, f"{variant}_params", None), "keys"
            ):
                base = dict(cls.default_params)
        print(
            builder_params_source(
                builder(),
                name=name,
                include_ui=not args.no_ui,
                wrap=args.wrap,
                base=base,
            )
        )

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "fit",
        help="Calibrate design params against a measured .s1p sweep",
        description="Fit selected design parameters so the model reproduces a "
        "measured VNA sweep. Fit the things a tape measure can't give you — "
        "site ground constants, as-built length after sag, feedline electrical "
        "length, stray feedpoint reactance — and read the residual to see how "
        "much of the measurement the model can actually account for.",
    )
    add_common(p)
    add_engine_args(p)
    p.add_argument(
        "--measured",
        required=True,
        help="Measured one-port Touchstone (.s1p) to fit against.",
    )
    p.add_argument(
        "--params",
        nargs="+",
        required=True,
        help=f"Free parameters as dotted paths (at most {MAX_FREE_PARAMS}), e.g. "
        "length_factor terrain.facets.0.eps_r",
    )
    p.add_argument("--z0", default=50, type=float, help="Reference impedance.")
    p.add_argument(
        "--npoints",
        default=21,
        type=int,
        help="Frequencies compared per iteration, subsampled from the "
        "measured grid (default 21).",
    )
    p.add_argument(
        "--range",
        nargs=2,
        default=None,
        type=float,
        help="Restrict the fit to this band (MHz) of the measurement.",
    )
    p.add_argument(
        "--bounds",
        nargs="+",
        default=None,
        type=float,
        help="Bounds as 'lo hi' per free parameter, in --params order.",
    )
    p.add_argument(
        "--fractions",
        nargs="+",
        default=None,
        type=float,
        help="Multiplicative window per free parameter when --bounds is "
        "absent (one value, or one per parameter; default 0.10 = +/-10%%).",
    )
    p.add_argument(
        "--plane",
        default="feedpoint",
        choices=("feedpoint", "station"),
        help="Where the VNA was calibrated. 'station' needs --line.",
    )
    p.add_argument(
        "--line",
        default=None,
        help="Feedline between the model port and a --plane station "
        "measurement, as '<cable>:<length_m>' (e.g. RG-213:30.5).",
    )
    p.add_argument(
        "--no_plot",
        default=False,
        action="store_true",
        help="Print the fit report without drawing the comparison plot.",
    )

    def f(args):
        refuse_retired("fit", get_builder(args.builder), args.params)
        pairs = None
        if args.bounds is not None:
            if len(args.bounds) != 2 * len(args.params):
                raise SystemExit(
                    f"--bounds takes 'lo hi' per free parameter: "
                    f"{2 * len(args.params)} numbers for {len(args.params)} params"
                )
            pairs = list(zip(args.bounds[0::2], args.bounds[1::2], strict=True))
        line = None
        if args.plane == "station":
            if not args.line:
                raise SystemExit(
                    "--plane station needs --line '<cable>:<length_m>' — the line "
                    "between the antenna and where the VNA was calibrated. (If the "
                    "design already models its feedline in build_network(), its port "
                    "IS the station plane: use --plane feedpoint.)"
                )
            line = LineEmbedding.parse(args.line)
        elif args.line:
            raise SystemExit("--line only applies with --plane station")

        builder_cls = get_builder(args.builder)
        builder = builder_cls()
        try:
            result = fit(
                builder,
                read_measured(args.measured),
                args.params,
                z0=args.z0,
                engine=engine_factory_from_args(
                    args, deck_extended_kernel_flag(builder_cls), builder=builder_cls
                ),
                bounds=pairs,
                fractions=args.fractions,
                npoints=args.npoints,
                band=args.range,
                line=line,
            )
        except (ValueError, KeyError) as e:
            # Bad free-parameter list, disjoint bands, malformed bounds: the
            # messages already name the problem, and a traceback would only
            # bury it (same convention as the unknown-builder path).
            raise SystemExit(str(e)) from e
        print(result.report())
        print()
        print("# Calibrated knobs — paste into the design as a variant:")
        print(
            builder_params_source(
                result.builder,
                name="measured_params",
                base=type(result.builder).default_params,
                include_ui=False,
                default_precision=6,
            )
        )
        if not args.no_plot:
            plot_fit(result, fn=args.fn)

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "capture",
        help="Capture a sweep from an attached VNA into a .s1p file",
        description="Sweep a USB-attached analyzer (NanoVNA) and write the "
        "result as a one-port Touchstone. Feed the file to `sweep --measured` "
        "to overlay it on a model, or to `fit` to calibrate against it. "
        "Capture is CLI-only and local: the web server never opens a serial "
        "port.",
    )
    p.add_argument(
        "--out",
        default=None,
        help="Write the .s1p here (default: stdout, so it can be piped).",
    )
    p.add_argument("--start", type=float, default=None, help="Sweep start (MHz).")
    p.add_argument("--stop", type=float, default=None, help="Sweep stop (MHz).")
    p.add_argument(
        "--points", type=int, default=101, help="Sweep points (default 101)."
    )
    p.add_argument(
        "--port",
        default=None,
        help="Serial device (e.g. /dev/ttyACM0). Default: the only analyzer found.",
    )
    p.add_argument(
        "--driver",
        default="nanovna",
        help=f"Analyzer protocol: {' | '.join(sorted(DRIVERS))} (default nanovna).",
    )
    p.add_argument("--z0", default=50, type=float, help="Calibration reference (Ω).")
    p.add_argument(
        "--list",
        dest="list_devices",
        default=False,
        action="store_true",
        help="List attached analyzers and exit, without sweeping.",
    )

    def f(args):
        if args.list_devices:
            found = list_candidate_ports()
            if not found:
                print("no analyzer found (see `capture --help` for what to check)")
            for device, desc in found:
                print(f"{device}\t{desc}")
            return
        if args.start is None or args.stop is None:
            raise SystemExit("capture needs --start and --stop in MHz")
        try:
            trace = capture(
                args.start,
                args.stop,
                points=args.points,
                port=args.port,
                driver=args.driver,
                z0=args.z0,
            )
        except VNAError as e:
            # Missing device, busy port, unreadable reply: a plain message, not
            # a traceback — none of these are bugs in antennaknobs.
            raise SystemExit(str(e)) from e
        text = format_s1p(
            trace.freqs * 1e6,
            trace.gamma,
            z0=trace.z0,
            comments=(
                f"captured by antennaknobs from a {args.driver}",
                f"{trace.freqs[0]:g}-{trace.freqs[-1]:g} MHz, {trace.freqs.size} points",
            ),
        )
        if args.out:
            # The header comment interpolates --driver verbatim; pin the
            # encoding rather than trust the platform default (issue #772).
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(text)
            print(
                f"wrote {args.out}: {trace.freqs.size} points, "
                f"{trace.freqs[0]:g}-{trace.freqs[-1]:g} MHz"
            )
        else:
            print(text, end="")

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "structure",
        help="Find the design's mirror planes and repeated wires, and the fill they could share",
        description="Read-only analysis of a design's meshed wires (AK#2165): its "
        "straight edges, the planes that mirror the whole structure onto itself, "
        "and the edge pairs that share a relative pose (and so a block of the "
        "fill, momwire#1809), in free space and over ground. --pairs adds the "
        "segment-level counts (about 1.5 s at 300 segments, quadratic in segments). The mesh is the momwire engine's own.",
    )
    add_common(p)
    p.add_argument(
        "--set",
        dest="set_params",
        metavar="NAME=VALUE",
        nargs="+",
        default=[],
        help="Set design knobs first, e.g. --set a=11.5.",
    )
    p.add_argument(
        "--pairs",
        default=False,
        action="store_true",
        help="Also count distinct segment pairs under the mirrors and under any repeat.",
    )

    def f(args):
        from .structure import analyze, report

        builder = _with_params(get_builder(args.builder), args.set_params)()
        print(report(analyze(builder, pairs=args.pairs)))

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "schematic",
        help="Draw the design's feed network as a circuit schematic",
        description="Render a design's build_network() — feedline, tuner, "
        "balun, and the port the source sits on — as an SVG schematic. The "
        "circuit half of a design is otherwise visible only as power-budget "
        "rows, so an element that burns nothing appears nowhere.",
    )
    add_common(p)
    add_engine_args(p)
    p.add_argument("--out", default=None, help="Write the SVG here (default: stdout).")
    p.add_argument(
        "--power",
        default=False,
        action="store_true",
        help="Solve first and annotate each block with the watts it burns.",
    )

    def f(args):
        from .schematic import lower, render_svg

        builder_cls = get_builder(args.builder)
        builder = builder_cls()
        net = builder.build_network() if hasattr(builder, "build_network") else None
        if net is None:
            raise SystemExit(
                f"{args.builder} has no build_network() — it is an antenna with "
                "no feed circuit, so there is no schematic to draw"
            )
        budget = p_in = None
        if args.power:
            eng = engine_factory_from_args(
                args, deck_extended_kernel_flag(builder_cls), builder=builder_cls
            )(builder)
            _solve_for_budget(eng)
            budget = getattr(eng, "_excited_power_budget", None)
            # With p_in the annotation reads as the budget table's percent
            # instead of the canonical drive's meaningless milliwatts.
            p_in = getattr(eng, "_excited_p_in", None)
        freq = getattr(builder, "freq", None)
        svg = render_svg(
            lower(
                net,
                title=args.builder,
                budget=budget,
                p_in=p_in,
                # The design's own frequency: a lossy line's matched loss
                # is labelled there (AK#2144).
                freq_mhz=float(freq) if freq else None,
            ),
            args.out,
        )
        if args.out:
            print(f"wrote {args.out}")
        else:
            print(svg, end="")

    p.set_defaults(func=f)

    p = subparsers.add_parser("pattern", help="Display far field of antenna")
    add_common(p)
    add_engine_args(p)
    p.add_argument(
        "--wireframe", default=False, action="store_true", help="Draw wireframe."
    )
    p.add_argument(
        "--elevation_angle",
        default=15,
        type=float,
        help="Elevation angle for azimuth plot.",
    )

    def f(args):
        builder = get_builder(args.builder)
        engine = engine_factory_from_args(
            args, deck_extended_kernel_flag(builder), builder=builder
        )
        eng = engine(builder())
        if args.wireframe:
            pattern3d(eng, fn=args.fn)
        else:
            pattern(eng, elevation_angle=args.elevation_angle, fn=args.fn)
        # Power budget (issue #299): where the source watts went, from the
        # excited solve the pattern just ran. Only printed when the design
        # has a network with something to report.
        #
        # A pattern run does NOT stamp the budget on the subprocess engines —
        # `far_field` parses the RADIATION PATTERNS block and nothing else — so
        # they need the one run that does (issue #1354). Guarded on "nothing is
        # stamped" and on the method existing, so momwire and PyNEC, whose
        # pattern solve already stamped them, cannot reach it and cannot pay for
        # it. On NEC-2 / NEC-5 it is one extra process, only when `--power`
        # asked for a table that would otherwise be silently absent.
        snapshot = getattr(eng, "solve_snapshot", None)
        if snapshot is not None and getattr(eng, "_excited_power_budget", None) is None:
            snapshot()
        budget = getattr(eng, "_excited_power_budget", None)
        p_in = getattr(eng, "_excited_p_in", None)
        if budget and p_in:
            print(f"input power: {p_in * 1e3:.4g} mW")
            p_network = 0.0
            for label, w in budget:
                w = max(0.0, w)
                p_network += w
                print(f"  {label}: {w * 1e3:.4g} mW ({w / p_in:.1%})")
            p_ant = p_in - p_network
            # "accepted", not "radiated": this is the structural remainder
            # that reaches the wires — over a real ground the far field gets
            # less (see far_field.radiated_fraction, the third ledger).
            print(f"  antenna (accepted): {p_ant * 1e3:.4g} mW ({p_ant / p_in:.1%})")

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "compare_patterns", help="Display far field of multiple antennas"
    )
    add_common(p, use_builders=True)
    add_engine_args(p, plural=True)
    add_pattern_common(p)

    def f(args):
        ground = (
            args.ground if args.ground is _GROUND_UNSET else parse_ground(args.ground)
        )
        pairs = broadcast_pairs(args.builders, args.engines)
        multi_engine = len(set(args.engines)) > 1
        multi_builder = len(set(args.builders)) > 1
        instances = []
        labels = []
        for bname, espec in pairs:
            builder_cls = get_builder(bname)
            eng = make_engine_factory(
                espec,
                file_ground_default(ground, builder_cls),  # AK#1432
                extended_kernel=args.extended_kernel,
                exact_kernel=getattr(args, "exact_kernel", None),
                nec42_sommerfeld=getattr(args, "nec42_sommerfeld", None),
                deck_extended_kernel=deck_extended_kernel_flag(builder_cls),
                # Per SPEC, not per command: a cross-engine comparison whose
                # engines meshed alike would be comparing meshes as much as
                # formulations (#1543).
                nominal_nsegs=density_from_args(args, espec, builder_cls),
            )
            instances.append(placements.watch(eng)(builder_cls()))
            if multi_engine and multi_builder:
                labels.append(f"{bname}/{espec}")
            elif multi_engine:
                labels.append(espec)
            else:
                labels.append(bname)
        compare_patterns(
            instances,
            elevation_angle=args.elevation_angle,
            fn=args.fn,
            builder_names=labels,
            azimuth_f=args.azimuth_f,
            azimuth_r=args.azimuth_r,
        )

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "compare_wires",
        help="Check that two builders produce the same wires (order, direction, "
        "segmentation and how a run is split into pieces ignored); exits 0 when "
        "they match, 1 when they differ, 2 on a usage error",
    )
    _builder_spec_help = (
        '"family.design[:variant]", "user.<name>", or "@file.nec" / "@file.ssn" '
        '/ "@file.maa" / "@file.ez"'
    )
    p.add_argument("left", help=f"The first builder: {_builder_spec_help}.")
    p.add_argument("right", help="The second builder, same forms as LEFT.")
    for flag, side in (
        ("--set", "both builders"),
        ("--set-left", "LEFT only"),
        ("--set-right", "RIGHT only"),
    ):
        p.add_argument(
            flag,
            dest=flag[2:].replace("-", "_"),
            metavar="NAME=VALUE",
            nargs="+",
            default=[],
            help=f"Set design knobs on {side}, e.g. {flag} a=11 method=nec.",
        )
    p.add_argument(
        "--tol",
        type=float,
        default=1e-6,
        help="Points closer than this many metres are the same point (default 1e-6).",
    )

    def f(args):
        from .wire_compare import compare_wires, format_diff

        def wires(spec, extra):
            make = _with_params(get_builder(spec), [*args.set, *extra])
            return make().build_wires()

        # Exit 1 means "they differ", so a refusal to build (an unknown
        # design, a bad --set) must not exit 1 too: it prints and exits 2.
        try:
            left = wires(args.left, args.set_left)
            right = wires(args.right, args.set_right)
        except SystemExit as e:
            if isinstance(e.code, str):
                print(e.code, file=sys.stderr)
            raise SystemExit(2) from None
        names = (args.left, args.right)
        if args.left == args.right:
            names = (f"{args.left} (left)", f"{args.right} (right)")
        diff = compare_wires(left, right, args.tol)
        print("\n".join(format_diff(diff, names)))
        if not diff.same:
            raise SystemExit(1)

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "ladder",
        help="Refine an imported .nec deck by odd factors and print each engine's impedance ladder",
        description="Refinement ladder for an imported card deck (U2 of "
        "docs/plan-buried-scope-closure.md). A catalog design refines through "
        "its own mesh knobs; a deck's only mesh is its GW counts, so this "
        "multiplies every wire's segment count by each odd factor in --refine "
        "(the source region included), re-solves every engine, and prints the "
        "impedance per rung, the step between rungs, and the extrapolated Z∞ "
        "(observed order when the ladder is asymptotic, first order otherwise; "
        "needs three factors). Odd factors keep a centre gap a "
        "centre gap and a knot source a knot source (antennaknobs#1456).",
    )
    p.add_argument(
        "--builder",
        required=True,
        help="The deck to refine, as @path/to/file.nec.",
    )
    p.add_argument(
        "--refine",
        type=int,
        nargs="+",
        default=[1, 3, 9],
        help="Odd refinement factors, ascending (default: 1 3 9).",
    )
    add_engine_args(p, plural=True)

    def f(args):
        from .file_designs import builder_from_file

        spec = args.builder
        if not (spec.startswith("@") and spec.lower().endswith(".nec")):
            raise SystemExit(
                f"ladder refines a .nec card deck: pass --builder @file.nec, got {spec!r}"
            )
        factors = list(args.refine)
        if any(r < 1 or r % 2 == 0 for r in factors) or factors != sorted(set(factors)):
            raise SystemExit(
                f"--refine takes distinct odd positive factors in ascending order, got {factors}"
            )
        ground = (
            args.ground if args.ground is _GROUND_UNSET else parse_ground(args.ground)
        )
        for espec in args.engines:
            print(f"\n{spec[1:]}  engine {espec}")
            print(
                f"  {'r':>3} {'segs':>6} {'fed seg (mm)':>14} {'Z (ohm)':>24} {'step':>22} {'|step| ratio':>13}"
            )
            rows = []
            for r in factors:
                builder_cls = builder_from_file(spec[1:], refine=r)
                deck = builder_cls.file_deck_parsed
                # No density here, and no `--nominal-nsegs` either (#1543):
                # a deck's only mesh is its GW counts, which `refine` scales.
                # `nominal_nsegs` drives `auto_mesh`, and `auto_mesh` resolves
                # UNSET counts, so on a deck it is inert — announcing an N
                # that changes nothing would be the misleading half of a
                # number that carries its mesh.
                eng = make_engine_factory(
                    espec,
                    file_ground_default(ground, builder_cls),
                    extended_kernel=args.extended_kernel,
                    exact_kernel=getattr(args, "exact_kernel", None),
                    nec42_sommerfeld=getattr(args, "nec42_sommerfeld", None),
                    deck_extended_kernel=deck_extended_kernel_flag(builder_cls),
                )
                z = complex(placements.watch(eng)(builder_cls()).impedance()[0])
                segs = sum(
                    w.n_seg
                    for i, w in enumerate(deck.wires)
                    if i not in deck.virtual_anchors
                )
                # Segment length at each fed wire. A feed on a VIRTUALIZED
                # wire is skipped like its segments are above (AK#1577): it
                # drives a circuit node, and the remote geometry the deck
                # parked it on is not in the mesh this column reports.
                fed = sorted(
                    {
                        round(
                            1e3
                            * math.dist(deck.wires[fd.wire].p1, deck.wires[fd.wire].p2)
                            / deck.wires[fd.wire].n_seg,
                            3,
                        )
                        for fd in deck.feeds
                        if fd.wire not in deck.virtual_anchors
                    }
                )
                step = z - rows[-1][1] if rows else None
                ratio = (
                    abs(rows[-1][2]) / abs(step)
                    if step is not None and rows[-1][2] is not None and abs(step) > 0
                    else None
                )
                rows.append((r, z, step))
                print(
                    f"  {r:>3} {segs:>6} {', '.join(f'{x:g}' for x in fed):>14} "
                    f"{z.real:>11.4f}{z.imag:+12.4f}j "
                    f"{'' if step is None else f'{step.real:+10.4f}{step.imag:+10.4f}j':>22} "
                    f"{'' if ratio is None else f'{ratio:.2f}':>13}"
                )
            # x is the refinement factor: segment length scales as 1/r.
            estimate = zinf_estimate([r for r, _, _ in rows], [z for _, z, _ in rows])
            print(f"  {describe_zinf(estimate, digits=4)}")

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "export",
        help="Export antenna to a .nec card deck (NEC-2 by default, NEC-4 or NEC-5 "
        "with --dialect)",
    )
    p.add_argument(
        "--dialect",
        choices=("nec2", "nec4", "nec5"),
        default="nec2",
        help="Card dialect: nec2 (default); nec4, NEC-4.2's cards (NOFILE "
        "Sommerfeld, buried wires under GE -1, graded meshes, EX 6; AK#1803); or "
        "nec5, NEC5Engine's own deck with knot-placed sources and in-medium "
        "meshing, so a deck that leaves this repo is written from the model and "
        "never by hand (issue #1328).",
    )
    p.add_argument(
        "--builder",
        type=str,
        default="dipoles.invvee:dipole",
        help="Antenna builder to export (name, name:variant, or "
        "@file.nec/@file.ssn — so '@dip.ssn' converts a SimNEC circuit "
        "to a card deck).",
    )
    p.add_argument(
        "--ground",
        default=_GROUND_UNSET,
        help="Ground model: free | pec | finite | finite:<eps_r>,<sigma> "
        "(default: finite, matching PyNECEngine).",
    )
    p.add_argument(
        "--nec42-sommerfeld",
        dest="nec42_sommerfeld",
        type=int,
        choices=(2, 3),
        default=None,
        help="The Sommerfeld card of a --dialect nec4 deck: 2 (GN 2, the "
        "default) or 3 (GN 3). Overrides [engines] nec42_sommerfeld in "
        "settings.toml. A NEC-2 or NEC-5 deck has no GN 3.",
    )
    p.add_argument("--out", default=None, help="Write the deck here (default: stdout).")
    p.add_argument(
        "--freq",
        default=None,
        type=float,
        help="Frequency in MHz for the FR card (default: the builder's freq).",
    )
    p.add_argument(
        "--no-pattern",
        dest="include_rp",
        action="store_false",
        default=True,
        help="Omit the RP far-field card (impedance only, via XQ).",
    )

    def f(args):
        builder = get_builder(args.builder)
        built = builder()
        if args.dialect == "nec5":
            if args.nec42_sommerfeld == 3:
                raise SystemExit(
                    "antennaknobs export: --nec42-sommerfeld 3 applies to "
                    "--dialect nec4 only; NEC-5's deck has no GN 3"
                )
            if not args.include_rp:
                raise SystemExit(
                    "antennaknobs export: --no-pattern applies to the nec2 dialect "
                    "only; the nec5 writer has no RP switch"
                )
            from .nec5_export import export_nec5

            ground = args.ground if args.ground is not _GROUND_UNSET else "finite"
            deck = export_nec5(
                built,
                ground=parse_ground(ground),
                freq=args.freq,
                design=args.builder,
                rung="default",
                ground_name=ground,
                note="written by `antennaknobs export --dialect nec5`",
                # One frequency is all this command writes, so a network on
                # the reduction route is written as one station deck at it
                # rather than refused.
                networks=True,
            )
            # The writers mesh through these engines, so their notes are the
            # deck's (AK#1510).
            meshed = partial(NEC5Engine, ground=parse_ground(ground), require_exe=False)
        else:
            from .nec_export import deck_engine_cls, export_nec

            dialect = "nec42" if args.dialect == "nec4" else "nec2"
            kwargs = {"include_rp": args.include_rp}
            if args.ground is not _GROUND_UNSET:
                kwargs["ground"] = parse_ground(args.ground)
            if args.freq is not None:
                kwargs["freq"] = args.freq
            if dialect == "nec42":
                sommerfeld = args.nec42_sommerfeld
                if sommerfeld is None:
                    from .settings_file import nec42_sommerfeld as file_sommerfeld

                    try:
                        sommerfeld = file_sommerfeld()
                    except ValueError as exc:
                        raise SystemExit(f"antennaknobs export: {exc}") from None
                if sommerfeld is not None:
                    kwargs["sommerfeld"] = sommerfeld
            elif args.nec42_sommerfeld == 3:
                raise SystemExit(
                    "antennaknobs export: --nec42-sommerfeld 3 applies to "
                    "--dialect nec4 only; a NEC-2 deck has only GN 2"
                )
            # One frequency, as for nec5: a network is spelled, not refused.
            deck = export_nec(
                built, dialect=dialect, networks=True, mesh_note=True, **kwargs
            )
            meshed = partial(
                deck_engine_cls(dialect) if dialect == "nec42" else PyNECEngine,
                **{k: kwargs[k] for k in ("ground",) if k in kwargs},
            )
        placements.watch(meshed)(built)
        if args.out:
            # NEC decks are ASCII by spec, but pin the encoding rather than
            # trust the platform default (issue #772).
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(deck)
            print(f"wrote {args.out}")
        else:
            print(deck, end="")

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "list", help="List available antenna designs (built-in and user)"
    )
    p.add_argument(
        "filter",
        nargs="?",
        default=None,
        help="Case-insensitive substring; only matching design names are shown.",
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--builtin-only", action="store_true", help="Only the built-in designs."
    )
    group.add_argument(
        "--user-only", action="store_true", help="Only the user-authored designs."
    )

    def f(args):
        from itertools import groupby

        q = args.filter.lower() if args.filter else None

        def keep(name):
            return q is None or q in name.lower()

        sections: list[tuple[str, list[str]]] = []
        if not args.user_only:
            names = [n for n in list_builtin_designs() if keep(n)]
            for fam, grp in groupby(names, key=lambda n: n.split(".")[0]):
                sections.append((fam, list(grp)))
        if not args.builtin_only:
            users = [f"{USER_NS}.{stem}" for stem, _ in iter_design_files()]
            users = sorted(u for u in users if keep(u))
            if users:
                sections.append((USER_NS, users))

        if not sections:
            where = f" matching {args.filter!r}" if q else ""
            print(f"no designs{where}")
            return

        for i, (fam, members) in enumerate(sections):
            if i:
                print()
            print(f"{fam}")
            for name in members:
                print(f"  {name}")

    p.set_defaults(func=f)

    def _resolve_design_path(name_or_path):
        """A `<name|path>` from an allow/disallow command → the design or
        study file Path, or None if it can't be found. Accepts a filesystem
        path, a `user.<name>` design name, a bare `<name>`, or a study file's
        name under the studies folder (`feeds/e7`, AK#1757 step 7). A bare
        name that is both a design and a study is refused: allowing runs
        code, so it never guesses which."""
        from pathlib import Path

        from .studies import find_study_file
        from .user_designs import USER_NS, find_design_file

        p = Path(name_or_path)
        if p.suffix == ".py" and p.is_file():
            return p
        stem = name_or_path
        if stem.startswith(f"{USER_NS}."):
            return find_design_file(stem[len(USER_NS) + 1 :])
        design = find_design_file(stem)
        study = find_study_file(stem)
        if design is not None and study is not None:
            raise SystemExit(
                f"{stem!r} is both a user design ({design}) and a study file "
                f"({study}); give user.{stem} for the design, or the study "
                "file's path"
            )
        return design or study

    p = subparsers.add_parser(
        "screen",
        help="Show what a design file does that's unusual, without running it "
        "(an advisory to inform whether to allow it).",
    )
    p.add_argument(
        "path",
        help="Path to a design .py file — e.g. one someone sent you.",
    )

    def f(args):
        from pathlib import Path

        from .design_screen import screen_file
        from .program_name import invoked_command

        path = Path(args.path)
        if not path.is_file():
            print(f"no such file: {path}")
            raise SystemExit(2)
        report = screen_file(path)
        if not report.blocked:
            print(
                f"{path.name}: nothing unusual — only antennaknobs + the math "
                f"standard library, no code execution or file/network access."
            )
            return
        print(report.summary())
        print(
            "\nThat doesn't mean it's malicious, but review it before you allow "
            f"it. To let it run: `{invoked_command()} allow <name>` (add --edits "
            "if it's your own file)."
        )
        raise SystemExit(1)

    p.set_defaults(func=f)

    p = subparsers.add_parser(
        "allow",
        help="Allow a user design to run (it runs code on your machine).",
    )
    p.add_argument(
        "name",
        help="A design name (user.<name> or <name>), a study file's name under "
        "the studies folder (feeds/e7), or a .py path.",
    )
    p.add_argument(
        "--edits",
        action="store_true",
        help="Allow this file AND your future edits to it (for a design you "
        "author). Without this, only the current version is allowed, and any "
        "later change asks again.",
    )

    def f(args):
        from . import design_screen, design_trust

        path = _resolve_design_path(args.name)
        if path is None:
            print(f"no such design: {args.name}")
            raise SystemExit(2)
        # Show the advisory so the decision is informed.
        report = design_screen.screen_file(path)
        print(report.summary())
        design_trust.trust(path, mode="always" if args.edits else "pinned")
        scope = "and your future edits" if args.edits else "(this version)"
        print(f"\nallowed {path.name} {scope}.")

    p.set_defaults(func=f)

    p = subparsers.add_parser("disallow", help="Stop allowing a user design to run.")
    p.add_argument(
        "name",
        help="A design name (user.<name> or <name>), a study file's name under "
        "the studies folder (feeds/e7), or a .py path.",
    )

    def f(args):
        from . import design_trust

        path = _resolve_design_path(args.name)
        if path is None:
            print(f"no such design: {args.name}")
            raise SystemExit(2)
        print(
            f"no longer allowing {path.name}."
            if design_trust.untrust(path)
            else f"{path.name} was not allowed."
        )

    p.set_defaults(func=f)

    args = parser.parse_args(args=arguments)
    if getattr(args, "blocks", None) is not None:
        # Every command reads its design from args.builder; --blocks is
        # spelled through the @ form so they all take it unchanged.
        args.builder = f"@{args.blocks}"
    if args.command is None:
        # `-v` alone (AK#1769) parsed as verbosity with no command, and then
        # `args.func` did not exist: a traceback for a user checking the
        # version. Name what is missing and how to get the version instead.
        parser.error("name a command (--help lists them; --version prints the version)")
    level = logging.WARNING - 10 * min(args.verbose, 2)
    logging.basicConfig(level=level, format="%(name)s: %(message)s")

    from .design_trust import DesignNotTrustedError

    try:
        args.func(args)
        placements.flush(final=True)
    except argparse.ArgumentTypeError as exc:
        # AK#1766: engine specs (and --ground, the builder/engine broadcast,
        # --extended-kernel on a non-momwire engine) are validated after
        # parsing, when the subcommand builds its engines — outside argparse's
        # own `type=` handling, which is what turns this error into a usage
        # line. Do that conversion here, for every subcommand at once: one
        # `prog command: error: ...` line and exit 2, never a traceback.
        parser.exit(2, f"{parser.prog} {args.command}: error: {exc}\n")
    except DesignNotTrustedError as exc:
        # A design the user hasn't allowed yet: show the clean guidance, not a
        # traceback.
        print(str(exc))
        raise SystemExit(1) from None
    except NotImplementedError as exc:
        # A momwire engine refusing a request it cannot honour — e.g.
        # --extended-kernel on sg (momwire#246) — raises
        # this at engine construction (MomwireEngine._require_extended_kernel,
        # issue #849) with a message that already names the problem; print
        # it instead of a traceback, same convention as the other clean
        # user-facing errors above.
        print(str(exc))
        raise SystemExit(1) from None
