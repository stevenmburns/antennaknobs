"""The antennaknobs → momwire private-import boundary (issue #932).

antennaknobs is momwire's biggest consumer, so it is the codebase most able
to quietly grow a dependency on a momwire name that momwire is free to
rename. #932 caught one of those: `web/adapter.py` imported
`array_block._wire_to_element` when `array_block.wire_to_element` — the
public name it is a plain alias of — was right there.

This test pins the whole boundary rather than that one site. It fails on

* a NEW private reach-through (someone adds `from momwire.x import _y`), and
* a STALE allowlist entry (a reach-through that was removed but left listed),

so the allowlist below stays an accurate census of the debt rather than
drifting into a rubber stamp.

Since AK#2219 every entry lives in one module, `antennaknobs.mw._private`,
the layer between antennaknobs and momwire's internals: the rest of
antennaknobs reaches these names through `antennaknobs.mw`, and
`test_every_private_import_is_in_the_momwire_layer` holds that. The
allowlist is then exactly what momwire would need to publish (#2219 phase
2). The two categories below describe why each name was needed in the first
place; the files they name are its callers.

Two categories are deliberately distinguished, because only one is a smell:

* **Compatibility re-exports** (`network.py`, `network_reduce.py`) — names
  that were importable from these modules before the `momwire.networks` move
  (momwire#456 ws2 phase B) and are re-exported so the ~40 design modules and
  ~50 test modules importing through them did not have to churn. Deliberate,
  documented in place, and removable only when momwire promotes public
  equivalents. `tests/test_networks_shim.py` owns their behavioural contract.
* **Incidental reach-throughs** (`builder.py`) — a caller that wanted a
  helper and took the private path to it. These are the ones worth retiring;
  each needs a public momwire name to land first.

The second category is not theoretical: `engines/momwire.py` reached through
`_ground_spec` and `_medium_spec` for the two interface-side geometry answers,
momwire#855 promoted both to public names, and this file's own
`test_allowlist_has_no_stale_entry` is what required the lines to come out
with the switch. That is the loop working as designed — an entry here is a
debt with a named payoff, not a permanent exemption.

Adding a line here is not forbidden — it is a deliberate act that says the
private path is the only one available. If a public equivalent exists, use it.
"""

import ast
import pathlib


SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "antennaknobs"

# (module path relative to src/antennaknobs, momwire module, imported name)
ALLOWED = {
    # Incidental reach-throughs: no public momwire equivalent today.
    ("mw/_private.py", "momwire._ground_refl", "eps_tilde"),
    ("mw/_private.py", "momwire._sommerfeld_below", "lambda_medium"),
    # The transmitted far field (#1341) needs k_m on the SAME branch of √ε̃
    # the fill took; `k_medium` is that branch and momwire exports no public
    # alias of it. Re-deriving it here is the drift this table exists to
    # prevent, so the reach-through is the safer of the two.
    ("mw/_private.py", "momwire._sommerfeld_below", "k_medium"),
    # The coated-wire capability guard (momwire#865). Both are FEATURE
    # probes, not calls: the engine refuses a surface deck when the installed
    # momwire lacks the equivalent-radius pair, because that momwire does not
    # refuse the deck — it answers it, 62 ohm out, in silence.
    #
    # A version check cannot replace them. momwire's pointer runs ahead of its
    # PyPI version by convention, so the build with the pair and the build
    # without BOTH declare the same version; that is the same property that
    # lets an AK pointer bump land without touching the pin triple. So the
    # private path is not merely the easiest one here, it is the only one that
    # answers the question at all.
    #
    # Retiring these wants momwire to promote public names, exactly as
    # momwire#855 did for the two interface-side geometry answers. Filed as
    # the follow-up; until then these are the names the engine depends on.
    # The capability axes (antennaknobs#1006 G2-3, momwire#882). `/capabilities`
    # serves what each backend is MADE OF, and `axes_for` is by design the
    # SINGLE place the derived axes are computed — `ground_model` from
    # `grounds`, `wire_position` from `buried`/`contact`. `_capabilities.py`
    # says so in as many words, and a re-derivation on this side is the exact
    # drift that module refuses to allow. So calling it is right; reaching
    # into a private module to call it is the debt recorded here.
    #
    # A version check is not the alternative, and not theoretically: momwire's
    # pointer runs ahead of its PyPI version, so the build WITH `axes_for` and
    # the build without both declare 0.47.0 — which is the state #1145 left
    # this tree in, measured. The feature probe in `_backend_axes` is the only
    # thing that can tell those apart.
    #
    # Retiring it wants momwire to promote `axes_for` (and `AXIS_VALUES`, which
    # the panel will reach for next) to public names, on momwire#855's
    # precedent. Filed as momwire#884, sibling of momwire#876 rather than an
    # extension of it — #876 is scoped to the coated-wire pair by its title.
    # The couplings table (antennaknobs#1006 G2-4b, momwire#885). Same shape
    # as `axes_for` above and the same reason: the table holds each refusal's
    # OWN prose object and the class that raises it, so a consumer that
    # re-stated either would drift from the refusal it describes. Filtering
    # here rather than reading momwire's table would also re-open the
    # mis-attribution `applies_to` was added to close.
    #
    # Covered by the same follow-up, momwire#884 — promoting `axes_for` and
    # `AXIS_VALUES` to public names should take `COUPLINGS` with it, since a
    # panel that renders the axes needs the constraints on them in the same
    # breath.
    ("mw/_private.py", "momwire._couplings", "COUPLINGS"),
    # The reach check behind each pass-through feature's option
    # (`feature_served`): `_features.certified` is the one place momwire
    # answers whether a feature is certified on this platform, and it exports
    # no public name for it. A hand-kept platform table here is the drift
    # the registry exists to prevent.
    ("mw/_private.py", "momwire", "_features"),
    # The four network helpers that used to be listed here as compatibility
    # re-exports (`_series_rlc_impedance`, `_branch_port_refs`,
    # `_parallel_rlc_admittance`, `_rewrite_branch`) are antennaknobs' own
    # since AK#2219 stage 1 copied the reducer into `antennaknobs.mw.networks`;
    # they are no longer momwire names at all.
}


def _is_private_momwire(module: str, name: str) -> bool:
    """True when the import reaches a private momwire module or private name."""
    if module.split(".")[0] != "momwire":
        return False
    return any(c.startswith("_") for c in module.split(".")) or name.startswith("_")


def _scan() -> set[tuple[str, str, str]]:
    found = set()
    for path in sorted(SRC.rglob("*.py")):
        rel = str(path.relative_to(SRC))
        tree = ast.parse(path.read_text(), str(path))
        for node in ast.walk(tree):
            # `from momwire... import name` — level 0 only; a relative import
            # cannot reach momwire from inside antennaknobs.
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                for alias in node.names:
                    if _is_private_momwire(node.module, alias.name):
                        found.add((rel, node.module, alias.name))
            # `import momwire._private [as x]`
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if _is_private_momwire(alias.name, ""):
                        found.add((rel, alias.name, "<module>"))
    return found


FOUND = _scan()


def _fmt(entries):
    return "\n".join(
        f"  {rel}: from {mod} import {name}" for rel, mod, name in sorted(entries)
    )


def test_no_new_private_momwire_import():
    extra = FOUND - ALLOWED
    assert not extra, (
        "New private momwire reach-through(s):\n"
        + _fmt(extra)
        + "\n\nPrefer a public momwire name if one exists (issue #932 was exactly"
        " this: array_block._wire_to_element is a plain alias of the public"
        " array_block.wire_to_element).\nIf the private path really is the only"
        " one, add the entry to ALLOWED in this file with a one-line reason."
    )


def test_allowlist_has_no_stale_entry():
    stale = ALLOWED - FOUND
    assert not stale, (
        "ALLOWED lists import(s) that no longer exist:\n"
        + _fmt(stale)
        + "\n\nDelete them — the allowlist is a census, not a rubber stamp."
    )


def test_the_scanner_actually_finds_things():
    """A scanner that silently matched nothing would make both tests above
    pass vacuously once ALLOWED were emptied. Pin that it sees the real tree."""
    assert FOUND, "scanner found no private momwire imports at all — is SRC right?"
    assert SRC.is_dir() and (SRC / "network.py").exists()


def test_the_adapter_never_imports_the_private_wire_to_element():
    """The specific regression #932 fixed, pinned directly. The adapter no
    longer calls `wire_to_element` at all since its array recommendation was
    dropped (momwire#2484); this keeps the private spelling from coming back
    if a caller returns."""
    import momwire.array_block as ab

    assert ab.wire_to_element is ab._wire_to_element, (
        "momwire changed the alias; re-check what the adapter should import"
    )
    adapter = (SRC / "web" / "adapter.py").read_text()
    assert "import _wire_to_element" not in adapter


def test_the_engine_uses_the_public_interface_geometry_names():
    """The retirement momwire#855 unblocked, pinned the way #932's was.

    `is`, not `==`: these must be the very objects the solvers call. Two
    implementations that merely agree today is exactly how the two copies of
    the exemption test momwire#848 merged got away with disagreeing for as
    long as they did — so a momwire that reimplemented the public name as a
    wrapper should fail here and be looked at, not pass quietly.
    """
    import momwire
    from momwire import _ground_spec, _medium_spec

    assert momwire.ground_touch_tol is _ground_spec.ground_touch_tol
    assert (
        momwire.grounded_crossing_exemption is _medium_spec.grounded_crossing_exemption
    )

    engine = (SRC / "engines" / "momwire.py").read_text()
    assert "from momwire import ground_touch_tol, grounded_crossing_exemption" in engine
    assert "import _ground_spec" not in engine
    assert "import _medium_spec" not in engine


def test_the_capability_and_coated_wire_names_are_public_now():
    """The retirement momwire#884/#876 unblocked, pinned the way #855's was.

    `is`, not `==`, for the same reason: these must be the very objects momwire
    calls, because two implementations that merely agree today is how the two
    copies of the exemption test momwire#848 merged got away with disagreeing.

    THE FEATURE PROBES STAY, and that is the point of the unit rather than an
    exception to it. momwire's submodule pointer runs ahead of its PyPI release
    by convention, so a build WITH these names and a build WITHOUT them declare
    the SAME version — measured, and it is what antennaknobs#1145 left the tree
    in. A version compare reads one number in the two cases it exists to tell
    apart. Promoting the names removed the need to reach into a PRIVATE module;
    it did not remove the need to ask.
    """
    import momwire
    from momwire import _capabilities, _surface_height, _wire_loading

    assert momwire.axes_for is _capabilities.axes_for
    assert momwire.AXIS_VALUES is _capabilities.AXIS_VALUES
    assert momwire.equivalent_radius is _wire_loading.equivalent_radius
    assert momwire.SURFACE_HEIGHT_CLASS is _surface_height.SURFACE_HEIGHT_CLASS

    engine = (SRC / "engines" / "momwire.py").read_text()
    adapter = (SRC / "web" / "adapter.py").read_text()
    assert "momwire._surface_height" not in engine
    assert "momwire._wire_loading" not in engine
    assert "momwire._capabilities" not in adapter
    # Still asked of the module, not inferred from a version.
    assert "getattr(momwire, n, None)" in engine
    assert 'getattr(momwire, "axes_for", None)' in adapter
    for f in (engine, adapter):
        assert "__version__" not in f
        assert "metadata.version" not in f


def test_the_couplings_entry_is_not_retired_by_this_round():
    """momwire#953 promoted the capability axes and the coated-wire pair; it did
    NOT promote `COUPLINGS`, which is momwire#885. The census comment for that
    entry names #884 as its follow-up, so it reads as retired by the same round
    and is not — the import is still there, and removing the entry would stop
    counting a debt that still exists.
    """
    assert ("mw/_private.py", "momwire._couplings", "COUPLINGS") in ALLOWED
    assert (
        "from momwire._couplings import COUPLINGS"
        in (SRC / "mw" / "_private.py").read_text()
    )


def test_every_private_import_is_in_the_momwire_layer():
    """AK#2219: `antennaknobs.mw._private` is the one module allowed a
    private momwire name. Everything else reaches momwire's internals
    through the layer, so the layer's import list IS the census of what
    momwire would need to publish (#2219 phase 2)."""
    outside = sorted(e for e in FOUND if e[0] != "mw/_private.py")
    assert not outside, "private momwire imports outside the layer:\n" + _fmt(outside)


def _relative_import_escapes_layer(path, level):
    """Whether a `level`-dot relative import in `path` lands outside the
    layer package `SRC / "mw"`."""
    layer = SRC / "mw"
    base = path.parent
    for _ in range(level - 1):
        base = base.parent
    return base != layer and layer not in base.parents


def test_the_momwire_layer_imports_nothing_else_from_antennaknobs():
    """momwire's CI imports the layer without antennaknobs' web or engine
    dependencies, so the layer may import momwire, numpy, scipy and its own
    modules, and no other part of antennaknobs."""
    bad = []
    layer = SRC / "mw"
    for path in sorted(layer.rglob("*.py")):
        tree = ast.parse(path.read_text(), str(path))
        rel = path.relative_to(SRC)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                # A relative import is resolved against the importing
                # module's package: `mw/networks/_spec.py`'s `..` is `mw`,
                # which is inside the layer; `mw/_private.py`'s `..` is
                # antennaknobs itself, which is not.
                if node.level:
                    escapes = _relative_import_escapes_layer(path, node.level)
                else:
                    escapes = (node.module or "").split(".")[0] == "antennaknobs"
                if escapes:
                    bad.append(
                        f"{rel}: from {'.' * node.level}{node.module or ''} import ..."
                    )
            elif isinstance(node, ast.Import):
                bad += [
                    f"{rel}: import {a.name}"
                    for a in node.names
                    if a.name.split(".")[0] == "antennaknobs"
                ]
    assert not bad, "the momwire layer reaches into antennaknobs:\n" + "\n".join(bad)


def test_the_network_copy_imports_nothing_from_momwire():
    """AK#2219 stage 1: `antennaknobs.mw.networks` is antennaknobs' own copy
    of momwire's general reducer. It stands on numpy and scipy alone, so a
    momwire release can neither move its numbers nor break its imports; the
    A/B against momwire's reducer is `tests/test_mw_networks_ab_2219.py`."""
    found = []
    for path in sorted((SRC / "mw" / "networks").glob("*.py")):
        tree = ast.parse(path.read_text(), str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                mods = [node.module or ""]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            else:
                continue
            found += [f"{path.name}: {m}" for m in mods if m.split(".")[0] == "momwire"]
    assert len(list((SRC / "mw" / "networks").glob("*.py"))) == 4
    assert not found, "the network copy imports momwire:\n" + "\n".join(found)


def test_the_layer_boundary_scanner_sees_an_escape():
    """The relative-import resolution above must flag `..` from the layer's
    top level (it is antennaknobs) and pass `..` from inside `mw/networks/`
    (it is the layer). Pinned on synthetic paths so the rule cannot pass by
    resolving nothing."""
    layer = SRC / "mw"
    escapes = _relative_import_escapes_layer
    assert escapes(layer / "_private.py", 2)
    assert not escapes(layer / "_private.py", 1)
    assert not escapes(layer / "networks" / "_spec.py", 2)
    assert escapes(layer / "networks" / "_spec.py", 3)
