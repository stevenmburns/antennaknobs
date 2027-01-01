"""Builders synthesized from antenna data files — the CLI's ``@file`` specs.

``builder_from_file`` turns a NEC card deck (``.nec``), a SimNEC circuit
(``.ssn``), an MMANA-GAL model (``.maa``, `maa_import`, AK#1897) or an EZNEC
model (``.ez``, `ez_import`, AK#1958) into a ready-to-run ``AntennaBuilder``
class, so every CLI
subcommand can consume a file directly wherever a builder spec goes:

    antennaknobs draw --builder @decks/yagi.nec
    antennaknobs sweep --builder @station.ssn
    antennaknobs compare_patterns --builders dipoles.invvee @measured/invvee.nec
    python -m antennaknobs.simnec_export @decks/yagi.nec   # .nec -> .ssn
    antennaknobs export --builder @dip.ssn                 # .ssn -> .nec

The ``@`` sigil keeps the spec grammar unambiguous — a bare ``foo.nec`` would
parse as family ``foo``, design ``nec`` — and an ``@`` spec never takes a
``:variant`` suffix (a deck has no variants), so colons in paths (Windows
drive letters) pass through untouched.

Unlike a ``user.<name>`` design (arbitrary Python, gated by the trust store),
these files are pure data — ``parse_nec`` / ``parse_ssn`` never execute
anything — so an ``@`` spec loads with no allow/screen step.

The synthesized builder is the authoring guide's deck-stub recipe, generated
on the fly: ``build_wires`` returns the deck's wires with per-wire specs,
``build_network`` the deck's (or station ``.ssn``'s) translated network,
``freq`` is seeded from the file (the FR card / the Generator's MHz), the FR
range or an armed Generator sweep seeds ``ui_params["meas_freq_range"]`` and,
with its spacing, ``ui_params["sweep_range"]`` (AK#1682), a ``.ssn``
Generator's Zo seeds ``ui_params["target_z0"]`` (AK#1735), and
whatever the import left behind lands under ``ui_params["notes"]``.

A ``.nec`` deck written in 4nec2's ``SY`` dialect keeps its parametrisation
(AK#1705): every constant ``SY`` symbol (`nec_import.classify_sy`) is
published as a knob ``sy_<name>``, labelled with its spelling (the card's
``'`` comment is the tooltip), and ``build_wires`` / ``build_network``
re-evaluate the deck from the knobs on every build (`_SyKnobs`), so derived
symbols, segment counts written as ``int(...)`` and everything else follow as
the author wrote them. A ``.ssn`` whose NEC cards name ``dcl`` constants
(AK#1714, `simnec_import.classify_dcl`) gets the same treatment: each
constant is a knob ``dcl_<name>`` (``tmp_<name>`` for a ``$name``
temporary), its line's ``//`` comment the tooltip; so is each input parameter
SimNEC saved on the antenna element (a ``<numericParam>`` the script reads but
never assigns, AK#1716), as ``par_<name>``, including one that sets a
``JamSegments`` count; and each parameter the script assigns a constant
(``prm len = 10.2;`` or a plain ``len = 10.2;``, AK#1734), as ``prm_<name>``.
The file's topology is frozen at its own values: a
knob value that changes which wire ends meet, lays one wire on top of
another (AK#1715), or makes the geometry invalid, is refused by name. A file with no such constant is frozen geometry, as
before: port the design to a real ``AntennaBuilder`` when its dimensions
should tune.
"""

from __future__ import annotations

import dataclasses
import functools
import math
import re
from pathlib import Path
from types import MappingProxyType

from .builder import C_LIGHT_MHZ_M, AntennaBuilder
from .deck_pragma_note import env_feature, pragma_notes
from .ez_import import (
    accept_guesses_from_env,
    export_dialect,
    line_loss_from_env,
    lossy_lines,
    read_ez,
)
from .frequency_range import DEFAULT_AMATEUR_BANDS
from .maa_import import decode_maa, read_maa
from .nec_import import _NEC_SMIN, NEC_C_LIGHT_MHZ_M, SySymbol, classify_sy, parse_nec
from .simnec_import import classify_dcl, parse_ssn

__all__ = ["builder_from_file"]

# Seed for a file that names no frequency at all (no FR card, no Generator
# MHz). Arbitrary but common (20 m); the note tells the user to set theirs.
DEFAULT_FREQ_MHZ = 14.0


def _seed_freq(freq_range):
    """(freq, meas_freq_range, note) from a file's (lo, hi) MHz range.

    A single frequency (one FR point, lo == hi) seeds no measurement window. A
    zero-width window pinned both the dial and the design slider to that one
    value (#1487); without one, the adapter's ±1.5 % synthetic band and the
    dial's usual window apply."""
    if freq_range:
        lo, hi = freq_range
        if hi <= lo:
            return float(lo), None, None
        return round(0.5 * (lo + hi), 6), (lo, hi), None
    return (
        DEFAULT_FREQ_MHZ,
        None,
        f"The file names no frequency; measurement freq defaults to "
        f"{DEFAULT_FREQ_MHZ:g} MHz — set it to the design's real band.",
    )


def sweep_range_ui(lo, hi, grid=None, *, source="file") -> dict:
    """The ``ui_params["sweep_range"]`` a file's sweep publishes (AK#1682):
    ``{lo, hi, spacing}`` plus ``step`` (MHz) for a linear grid or ``points``
    (the total count) for a logarithmic one. ``grid`` is the importers'
    ``(spacing, value)`` pair (``NecDeck.freq_grid`` / ``SsnCircuit.sweep_grid``,
    already a point count for "log"); without one the spacing is linear and
    the app picks the density. ``source`` tells the app which rung of its
    range precedence this is -- a file's own range outranks a design's."""
    out: dict = {"lo": float(lo), "hi": float(hi), "spacing": "lin", "source": source}
    if grid is not None:
        spacing, value = grid
        out["spacing"] = spacing
        out["step" if spacing == "lin" else "points"] = (
            float(value) if spacing == "lin" else int(value)
        )
    return out


def _band_table(freqs) -> tuple[tuple, ...]:
    """A design's band table (`ui_params["bands"]`, `BandSpec` fields) from
    the frequencies a file names: each amateur band one of them falls in,
    its tab snapping to that frequency, in frequency order. A frequency in
    no amateur band gets a ±1.5 % span of its own, as the workbench gives an
    off-band design frequency."""
    out: dict[str, tuple] = {}
    for f in sorted(float(f) for f in freqs):
        band = next(
            (b for b in DEFAULT_AMATEUR_BANDS if b.min_mhz <= f <= b.max_mhz), None
        )
        if band is None:
            label = f"{f:g} MHz"
            out.setdefault(label, (label, label, f, 0.985 * f, 1.015 * f))
        else:
            out.setdefault(
                band.key, (band.key, band.label, f, band.min_mhz, band.max_mhz)
            )
    return tuple(out.values())


def _make_builder(
    stem,
    freq,
    meas_range,
    notes,
    wires_fn,
    network_fn,
    *,
    extended_kernel=False,
    extended_kernel_by_dialect=False,
    extended_kernel_source=None,
    ground=None,
    ground_method=None,
    file_deck=None,
    ground_card=None,
    sweep_grid=None,
    knobs=None,
    target_z0=None,
    c_light_mhz_m=NEC_C_LIGHT_MHZ_M,
    seed_card=None,
    bands=(),
    note_lists=(),
):
    ui: dict = {}
    # AK#1735: the reference impedance the file itself names (a `.ssn`
    # Generator's Zo). It seeds the app's SWR reference and the optimizer's
    # Zo field; a `.nec` deck has no such card, so the default applies.
    if target_z0 is not None:
        ui["target_z0"] = float(target_z0)
    # A zero-width range seeds nothing: one FR point, or an .ssn with no armed
    # sweep. It pinned both the measurement dial and the design slider to that
    # one value (#1487 for decks, #1489 for .ssn), so the adapter's ±1.5 %
    # synthetic band applies instead. The guard lives here, where every loader
    # stores its range.
    if meas_range and meas_range[1] > meas_range[0]:
        ui["meas_freq_range"] = tuple(meas_range)
        # The same range with its grid (AK#1682): the app's sweep covers what
        # the file sweeps, at the file's spacing, and the measurement dial
        # travels it.
        ui["sweep_range"] = sweep_range_ui(*meas_range, sweep_grid)
    # AK#1432: the deck says what ground it models, so the folder route seeds
    # the app's switch from it instead of the app's default finite ground
    # (which made NEC-5 refuse a free-space dipole at z = 0). The wires carry
    # the deck's own segment counts, which the app honours regardless of its
    # per-wire N — the flag lets the label say so.
    ui["ground_seed"], medium = ground_seed(ground, ground_method)
    if medium is not None:
        ui["ground_medium"] = medium
        # The card the finite seed came from, when the default label would
        # name the wrong one: a NEC-5 deck's GN 0 is Sommerfeld, which the
        # panel otherwise spells "Sommerfeld (GN 2)" (AC6LA, 2026-09-13).
        if ground_card:
            ui["ground_card"] = ground_card
    if seed_card:
        # A file that is not NEC cards names its ground in its own words
        # (AK#1897: MMANA's "G = 1"), for every seed, free and perfect too.
        ui["ground_card"] = seed_card
    ui["fixed_segment_counts"] = True
    # AK#1891: a deck read as NEC-4 or NEC-5 solves with the extended kernel
    # unless the user's switch says otherwise; the app's per-slot toggle shows
    # it on, and the server applies it to a request that does not say. A
    # NEC-2 deck's own EK card is the same default on the web (AK#1893): the
    # toggle shows it, and turning it off is honoured.
    if extended_kernel_by_dialect or extended_kernel:
        ui["extended_kernel_default"] = True
    note = " ".join(n for n in notes if n)
    if note:
        ui["notes"] = note
        if note_lists:
            # The lists the note writes inline, for the panel to fold
            # (AK#2291); the note stays whole for every other reader.
            ui["note_lists"] = [dict(n) for n in note_lists]
    params = {"freq": freq, "design_freq": freq}
    if knobs is not None:
        params.update(knobs.default_params())
        ui.update(knobs.ui_params())
    if bands:
        # The file's own frequencies as the band table (`_band_table`), so
        # the SWR charts shade the amateur bands they fall in rather than
        # every HF band.
        ui["bands"] = _band_table(f for _label, f in bands)
    if ui:
        params["ui_params"] = MappingProxyType(ui)

    _c_light = c_light_mhz_m

    class Builder(AntennaBuilder):
        label = stem

        default_params = MappingProxyType(params)

        # The deck's own metre-megahertz product, not the SI one (AK#1607).
        # A file design's frequencies come from the file, and the file is a
        # document in NEC's dialect: solving it at the SI c models a
        # slightly different antenna than its author wrote down. Set here
        # rather than in either loader because BOTH of them hand this
        # factory NEC cards -- a `.ssn`'s geometry is the deck embedded in
        # it, the same reason `file_deck` is set for both (AK#1576). A
        # loader for a format that is NOT NEC cards says so through the
        # factory's `c_light_mhz_m`: a `.maa` is MMANA's, not NEC's, and
        # takes the SI value (AK#1897).
        c_light_mhz_m = _c_light

        # The file's own EK card in a NEC-2 reading (NecDeck.extended_kernel),
        # issue #849: the CLI turns the momwire kernel on for it
        # (`cli.make_engine_factory`) so a deck that asks for the extended
        # thin-wire kernel gets it without an extra flag, and a deck that
        # doesn't still honours an explicit `--extended-kernel`.
        file_extended_kernel = extended_kernel
        # The kernel this deck's DIALECT defaults to (AK#1891): True for a
        # NEC-4 or NEC-5 reading. A default, not a request: the user's switch
        # overrides it either way, and a basis that refuses the extended
        # kernel falls back to the reduced one with an advisory instead of
        # refusing the solve.
        file_extended_kernel_default = extended_kernel_by_dialect
        # Why that default is on, as ``(source, dialect)`` for the advisory a
        # solve that cannot take it shows (AK#1996): the deck's reading, or
        # an .ez model's engine setting. None where the loader does not say.
        file_extended_kernel_source = (
            extended_kernel_source if extended_kernel_by_dialect else None
        )
        # The deck's ground in the CLI's `--ground` shape (AK#1432): the
        # `@file` route applies it when `--ground` is not given.
        file_ground = ground
        # The parsed deck the design was built from (U2): the `ladder`
        # command reads its segment counts and fed segments for the report.
        file_deck_parsed = file_deck

        # The file's knobs -- a deck's SY constants (AK#1705), a circuit's
        # dcl constants (AK#1714) and element parameters (AK#1716) -- None
        # for a frozen file. Not `sy_...` / `dcl_...` / `par_...`: those
        # prefixes are the knobs' own.
        file_sy_knobs = knobs

        def build_wires(self):
            if knobs is not None:
                return knobs.deck_for(self).wire_tuples(specs=True)
            return wires_fn()

        def build_network(self):
            if knobs is not None:
                return knobs.network_for(self)
            return network_fn()

    if bands:
        _bands = tuple(bands)

        def operating_bands(self):
            """The frequencies the file itself names (a `.ssn` Generator's MHz
            list), for the workbench's band list (AK#2108)."""
            return list(_bands)

        Builder.operating_bands = operating_bands

    if knobs is not None:
        # The deck re-evaluated at an instance's knob values: `engine`,
        # `ladder` and the advisories read the instance's; class access keeps
        # the deck as imported.
        Builder.file_deck_parsed = _DeckAtParams(file_deck, knobs)

    # The dotted-name machinery (display titles, simnec_export's block name)
    # keys off the class identity; make it the file's, not this factory's.
    Builder.__name__ = Builder.__qualname__ = stem
    return Builder


# The cards a knob can reach that the design reads once, at load, rather
# than on every build (the app's ground switch and kernel flag are seeded
# from them), for the import note.
_LOAD_TIME_CARDS = ("GN", "GD", "GE", "EK")


def _wire_name(deck, i: int) -> str:
    return f"wire {i + 1} (tag {deck.wires[i].tag})"


# Two wires count as lying on one line when neither end of the shorter stands
# off the longer's axis by more than this fraction of the longer's length, and
# as overlapping when the shared stretch is longer than the same measure. The
# case this exists for is exact (a knob at 0 puts one GW card's line on
# another's), so the tolerance only has to absorb the arithmetic of a formula.
_COLLINEAR_RTOL = 1e-9


def _overlaps(wires) -> dict[tuple[int, int], float]:
    """Pairs of wires that lie along one line and share a stretch of it
    (AK#1715), with the length shared, in metres. Wires that only touch end to
    end share none: that is a contact, which `_topology` already compares."""
    out = {}
    spans = []
    for w in wires:
        d = tuple(b - a for a, b in zip(w.p1, w.p2, strict=True))
        spans.append((d, math.sqrt(sum(c * c for c in d))))
    for i in range(len(wires)):
        for j in range(i + 1, len(wires)):
            # Measure along the longer wire, so the tolerance is one length.
            a, b = (i, j) if spans[i][1] >= spans[j][1] else (j, i)
            d, length = spans[a]
            if length == 0.0 or spans[b][1] == 0.0:
                continue
            tol = _COLLINEAR_RTOL * length
            origin = wires[a].p1
            along = []
            for p in (wires[b].p1, wires[b].p2):
                r = tuple(q - o for q, o in zip(p, origin, strict=True))
                t = sum(x * y for x, y in zip(r, d, strict=True)) / length
                off = math.sqrt(max(sum(x * x for x in r) - t * t, 0.0))
                if off > tol:
                    break
                along.append(t)
            else:
                shared = min(length, max(along)) - max(0.0, min(along))
                if shared > tol:
                    out[(i, j)] = shared
    return out


def _topology(deck) -> dict:
    """What a knob may not change (AK#1705): which wire ends meet which, where
    each end stands against a ground plane, and which wires the feeds,
    loads and TL/NT cards land on. Segment counts may change -- the deck's
    own formulas re-mesh it (``segV=int(hgh)``) -- but a contact that exists
    only on one mesh changes the list, since NEC connects a wire end to
    another wire's interior only at a segment boundary.

    Also which wires lie on top of which (AK#1715): two wires on one line
    sharing a stretch of it meet at no end, so the contacts say nothing, and
    the solve that follows is of two conductors in the same place.

    Contacts are compared EXACTLY: `parse_nec` has already snapped every end
    NEC would connect onto one shared coordinate (`_snap_nec_connections`),
    and interior boundaries use the snap's own formula, bit for bit."""
    wires = deck.wires
    at: dict[tuple, list] = {}
    for i, w in enumerate(wires):
        at.setdefault(w.p1, []).append((i, 1))
        at.setdefault(w.p2, []).append((i, 2))
    contacts = set()
    for ends in at.values():
        for a in ends:
            for b in ends:
                if a < b and a[0] != b[0]:
                    contacts.add((a, b))
    for j, w in enumerate(wires):
        n = int(w.n_seg)
        for k in range(1, n):
            p = tuple(a + (b - a) * (k / n) for a, b in zip(w.p1, w.p2, strict=True))
            for end in at.get(p, ()):
                if end[0] != j:
                    contacts.add((end, (j, 0)))
    plane = None
    if deck.ground:
        plane = {}
        for i, w in enumerate(wires):
            tol = _NEC_SMIN * math.dist(w.p1, w.p2) / max(int(w.n_seg), 1)
            for e, p in ((1, w.p1), (2, w.p2)):
                plane[(i, e)] = 0 if abs(p[2]) <= tol else (1 if p[2] > 0 else -1)
    return {
        "wires": len(wires),
        "contacts": frozenset(contacts),
        "overlaps": _overlaps(wires),
        "plane": plane,
        "feeds": tuple((f.wire, f.edge, f.current) for f in deck.feeds),
        # The wires the loads sit on, as a multiset: which wire each load
        # is on is the topology, their order in the deck is not. A knob
        # moving a SimNEC NECSource load between a segment centre (an LD
        # card, read with the deck) and a knot or a place between sites
        # (added after it) reorders the list without moving any load.
        "loads": tuple(sorted(ld.wire for ld in deck.loads)),
        "lines": tuple((t.wire_a, t.wire_b) for t in (*deck.tls, *deck.nts)),
        "virtual": (deck.virtual_anchors, deck.virtual_segment_wires),
    }


def _topology_change(old: dict, new: dict, deck) -> str | None:
    """The first way ``new`` differs from ``old``, in words, or None."""
    if old["wires"] != new["wires"]:
        return (
            f"the deck would have {new['wires']} wires, where it has "
            f"{old['wires']} at its own values"
        )

    def end_name(end):
        i, e = end
        return f"{_wire_name(deck, i)} " + (
            f"end {e}" if e else "at a segment boundary"
        )

    for verb, diff in (
        ("no longer meets", old["contacts"] - new["contacts"]),
        ("now meets", new["contacts"] - old["contacts"]),
    ):
        if diff:
            a, b = min(diff)
            return f"{end_name(a)} {verb} {end_name(b)}"
    stacked = sorted(set(new["overlaps"]) - set(old["overlaps"]))
    if stacked:
        i, j = stacked[0]
        return (
            f"{_wire_name(deck, i)} would lie on top of {_wire_name(deck, j)}: the "
            f"two run along the same line and share {new['overlaps'][(i, j)]:g} m "
            "of it"
        )
    apart = sorted(set(old["overlaps"]) - set(new["overlaps"]))
    if apart:
        i, j = apart[0]
        return (
            f"{_wire_name(deck, i)} would no longer lie on top of "
            f"{_wire_name(deck, j)}, as it does in the file"
        )
    if old["plane"] != new["plane"]:
        where = {1: "above", 0: "in", -1: "below"}
        for end in sorted(old["plane"]):
            if old["plane"][end] != new["plane"][end]:
                return (
                    f"{end_name(end)} moves from {where[old['plane'][end]]} the "
                    f"ground plane to {where[new['plane'][end]]} it"
                )
    for key, what in (
        ("feeds", "a feed"),
        ("loads", "an LD load"),
        ("lines", "a TL or NT card"),
        ("virtual", "the deck's virtual wires"),
    ):
        if old[key] != new[key]:
            return f"{what} would land on a different wire"
    return None


def _nice_step(x: float) -> float:
    """The power of ten at or below ``x``."""
    return 10.0 ** math.floor(math.log10(x))


# How the knobs of each file dialect speak in the import note.
_SY_DIALECT = MappingProxyType(
    {
        "constant": "SY constant",
        "file": "deck",
        "frequency": "sets only the FR card; the frequency dial covers it",
    }
)
_DCL_DIALECT = MappingProxyType(
    {
        "constant": "dcl constant",
        "file": "file",
        # SimNEC's Generator drives the solve; its FR card is advisory.
        "frequency": (
            "sets only the FR card, which SimNEC treats as advisory; the "
            "frequency dial covers it"
        ),
    }
)
# A .ssn whose knobs are its element's parameters (AK#1716), and one that
# mixes those with dcl constants.
_PAR_DIALECT = MappingProxyType(dict(_DCL_DIALECT, constant="element parameter"))
_SCRIPT_DIALECT = MappingProxyType(dict(_DCL_DIALECT, constant="script constant"))


def _ssn_dialect(symbols):
    """How a circuit's knobs speak in the note: dcl constants, element
    parameters (``par_``, and ``prm_`` for one the script assigns, AK#1734),
    or both."""
    kinds = {
        s.param[:4] in ("par_", "prm_")
        for s in symbols
        if s.kind == "knob" and not _is_station(s)
    }
    if kinds == {True}:
        return _PAR_DIALECT
    return _SCRIPT_DIALECT if kinds == {True, False} else _DCL_DIALECT


def _clip_to_declared(meta, sym, declared):
    """Bound ``meta``'s range by the range the ``.ssn`` declares (AK#2275),
    or its script clamps the knob to (AK#2290).

    The declared range is a BOUND, not the window: SimNEC fields carry
    generic validity limits such as ``{-10k,10k}`` that would make absurd
    search windows. So the knob's default window -- its ``meta`` min/max if
    set, else the +/-``DEFAULT_SPAN`` box around its value that
    ``auto_range`` / ``band_opt.free_for`` would use -- is clipped to the
    declared range. When the declared range contains that window it changes
    nothing; when the knob's value sits outside it, the declared range itself
    is the window."""
    from .band_opt import DEFAULT_SPAN

    lo_d, hi_d = declared
    if "min" in meta and "max" in meta:
        lo, hi = meta["min"], meta["max"]
    else:
        v = float(sym.default)
        lo, hi = sorted((v * (1 - DEFAULT_SPAN), v * (1 + DEFAULT_SPAN)))
    if lo_d <= lo and hi <= hi_d:
        return  # the declared range does not cut the default window
    a, b = max(lo, lo_d), min(hi, hi_d)
    if a >= b:
        # A one-sided clamp (AK#2290) bounds one side only: the window keeps
        # its width against the bound it has.
        a = lo_d if math.isfinite(lo_d) else hi_d - (hi - lo)
        b = hi_d if math.isfinite(hi_d) else lo_d + (hi - lo)
    meta.update(min=a, max=b)


class _SyKnobs:
    """A file's constants as the design's knobs: a ``.nec`` deck's constant SY
    symbols (AK#1705), or the dcl constants and element parameters a
    ``.ssn``'s NEC cards read (AK#1714, AK#1716). All are
    `nec_import.SySymbol` records, classified by the same rules
    (`classify_sy`, `simnec_import.classify_dcl`), so one machine serves.

    Every build re-parses the file with the knobs' values as overrides
    (``reparse``: ``parse_nec(..., sy_overrides=)`` for a deck,
    ``parse_ssn(..., dcl_overrides=)`` for a circuit) -- the same parse the
    import ran, with those symbols set at their definition -- so derived
    symbols, ``int(...)`` segment counts and every card field follow exactly
    as they would from a hand-edited file. Parses are cached per knob tuple
    (a drag, the tracker and the optimizer re-visit points; `build_wires` and
    `build_network` both ask).

    A value is refused, naming the knobs that moved and what broke, when the
    file no longer parses at it (a segment count below 1, a feed or load off
    its wire, ...), when a wire collapses to zero length or a non-positive
    radius, or when the topology changes (`_topology`): it is frozen at the
    file's own values. A refused value is never cached, so the next good one
    builds as usual.

    ``reparse`` returns the parsed file, whose ``network()`` is the design's
    network; ``deck_of`` takes its NEC deck out of it (the file itself for a
    deck, ``circuit.deck`` for a ``.ssn``).
    """

    def __init__(
        self,
        stem,
        reparse,
        symbols,
        imported,
        *,
        deck_of=None,
        dialect=_SY_DIALECT,
        switchable=frozenset(),
    ):
        self.stem, self.reparse, self.dialect = stem, reparse, dialect
        # The params of the knobs the import made whole-number, switched to
        # decimals or not (`_read_as_decimal`): the ones the app may switch.
        self.switchable = frozenset(switchable)
        self.deck_of = deck_of or (lambda parsed: parsed)
        self.symbols = tuple(s for s in symbols if s.kind == "knob")
        self.defaults = tuple(s.default for s in self.symbols)
        self._parse = functools.lru_cache(maxsize=16)(self._checked)
        # Through the override path, not a copy of the import: `_for` compares
        # the two and keeps the knobs only when they agree.
        self.parsed = self._parse(self._symbol_values(self.defaults), check=False)
        self.deck = self.deck_of(self.parsed)
        self.topology = _topology(self.deck)
        # A wire the file ALREADY writes degenerate is the file's business.
        default_deck = self.deck_of(imported)
        self._degenerate = {
            i for i, w in enumerate(default_deck.wires) if w.p1 == w.p2 or w.radius <= 0
        }
        self.all_symbols = tuple(symbols)
        self.default_deck = default_deck

    @classmethod
    def _for(cls, stem, reparse, classify, imported, freq, **kw):
        """``(knobs, note)``: ``(None, None)`` when the file has no knob. The
        knobs are dropped, with a note, if the file at their defaults is not
        the file as imported -- never a knob that moves the design before
        anyone touches it.

        ``decimal`` names knobs (by param) the import made whole-number that
        the reader asked for in decimals (AK#2297, `_read_as_decimal`); a
        name that is not one is refused by name, never dropped."""
        dialect = kw.get("dialect", _SY_DIALECT)
        decimal = kw.pop("decimal", ())
        try:
            symbols = classify()
        except ValueError:
            symbols = ()
        symbols, switchable = _read_as_decimal(symbols, decimal, dialect["file"], stem)
        if not any(s.kind == "knob" for s in symbols):
            return None, None
        try:
            knobs = cls(stem, reparse, symbols, imported, switchable=switchable, **kw)
            same = knobs.parsed == imported
        except ValueError:
            same = False
        if not same:
            return None, (
                f"The {dialect['file']}'s {dialect['constant']}s are not offered "
                f"as knobs: re-evaluating it from them does not reproduce the "
                "import exactly."
            )
        return knobs, knobs.note(freq)

    @classmethod
    def for_deck(
        cls,
        path: Path,
        text: str,
        refine: int,
        deck,
        freq,
        limits=None,
        dialect=None,
        decimal=(),
    ):
        """A ``.nec`` deck's SY knobs (AK#1705). ``limits`` bounds every
        re-parse as it bounded the import: a knob that grows the
        structure past them is refused like any other value that breaks it.
        ``dialect`` is the import's: every re-parse reads the deck as it did.
        ``decimal`` is `_for`'s."""

        def reparse(overrides):
            return parse_nec(
                text,
                name=path.name,
                network=True,
                sy_overrides=overrides,
                limits=limits,
                dialect=dialect,
            ).refined(refine)

        return cls._for(
            path.stem,
            reparse,
            lambda: classify_sy(text, name=path.name),
            deck,
            freq,
            decimal=decimal,
        )

    @classmethod
    def for_circuit(cls, path: Path, text: str, circuit, freq, limits=None, decimal=()):
        """A ``.ssn`` circuit's dcl knobs (AK#1714), element-parameter
        knobs (AK#1716), and its station chain's component values
        (`_station_symbols`). A station knob's ``name`` is its
        ``label.param`` key, which no dcl name can spell, so one override
        map carries both and `_ssn_reparse` splits it. ``decimal`` is
        `_for`'s."""
        try:
            symbols = classify_dcl(text, name=path.name)
        except ValueError:
            symbols = ()
        symbols = (*symbols, *_station_symbols(circuit))
        return cls._for(
            path.stem,
            lambda overrides: _ssn_reparse(text, path.name, overrides, limits),
            lambda: symbols,
            circuit,
            freq,
            deck_of=lambda c: c.deck,
            dialect=_ssn_dialect(symbols),
            decimal=decimal,
        )

    # -- values ------------------------------------------------------------

    def _symbol_values(self, values) -> tuple[float, ...]:
        return tuple(
            s.symbol_value(v) for s, v in zip(self.symbols, values, strict=True)
        )

    def parsed_for(self, builder):
        """The file at ``builder``'s knob values, or a ValueError naming the
        knobs that moved and what the value broke."""
        values = []
        for s in self.symbols:
            v = getattr(builder, s.param)
            try:
                fv = float(v)
            except (TypeError, ValueError):
                fv = math.nan
            if not math.isfinite(fv):
                raise ValueError(f"{self.stem}: {s.param} = {v!r} is not a number")
            values.append(fv)
        symvals = self._symbol_values(values)
        try:
            return self._parse(symvals)
        except ValueError as e:
            moved = [
                f"{s.param} = {v:g} (the {self.dialect['file']} has {d:g})"
                for s, v, d, sv, dv in zip(
                    self.symbols,
                    values,
                    self.defaults,
                    symvals,
                    self._symbol_values(self.defaults),
                    strict=True,
                )
                if sv != dv
            ]
            if not moved:
                # The file's own values: what broke is the file's, not a knob's.
                raise ValueError(f"{self.stem}: {e}") from None
            raise ValueError(
                f"{self.stem}: {', '.join(moved)} is refused: {e}"
            ) from None

    def deck_for(self, builder):
        """The NEC deck at ``builder``'s knob values (see `parsed_for`)."""
        return self.deck_of(self.parsed_for(builder))

    def network_for(self, builder):
        """The design's network at ``builder``'s knob values."""
        return self.parsed_for(builder).network()

    def _checked(self, symvals, check=True):
        parsed = self.reparse(
            {s.name: v for s, v in zip(self.symbols, symvals, strict=True)}
        )
        if not check:
            return parsed
        deck = self.deck_of(parsed)
        for i, w in enumerate(deck.wires):
            if i in self._degenerate or i >= len(self.deck.wires):
                continue
            if w.p1 == w.p2:
                raise ValueError(f"{_wire_name(deck, i)} would have zero length")
            if w.radius <= 0:
                raise ValueError(
                    f"{_wire_name(deck, i)} would have radius {w.radius:g}"
                )
        change = _topology_change(self.topology, _topology(deck), deck)
        if change is not None:
            raise ValueError(
                f"{change}; the {self.dialect['file']}'s topology is frozen at "
                "its own values"
            )
        # Surface the translation's own refusals here, by name, rather than
        # from whichever consumer builds first.
        deck.wire_tuples(specs=True)
        parsed.network()
        return parsed

    # -- what the design publishes ----------------------------------------

    def default_params(self) -> dict:
        return {s.param: s.default for s in self.symbols}

    def ui_params(self) -> dict:
        """Per-knob metadata. The adapter's usual ±50 % window applies; a
        zero default, which has no window of its own, spans ± the deck's own
        extent (the largest coordinate it writes), the only length scale a
        zero constant -- a height, an offset -- has to go by.

        The knob shows the SY symbol as the deck spells it (``hgh``,
        ``len``, ...) -- short, and what the deck author and a 4nec2 user
        know it by (AK#1709). The SY card's trailing comment, when it has
        one, goes into `description` instead: the tooltip, not a second
        copy of the label. A ``.ssn``'s dcl constant is the same, with the
        script's spelling and its line's ``//`` comment (AK#1714)."""
        extent = max(
            (abs(c) for w in self.deck.wires for c in (*w.p1, *w.p2)), default=0.0
        )
        span = extent if extent > 0 else 1.0
        ui = {}
        for s in self.symbols:
            meta = {"label": s.spelling}
            if s.label:
                meta["description"] = s.label
            if s.unit:
                meta["unit"] = s.unit
            if s.default == 0 and not s.integer:
                meta.update(min=-span, max=span, step=_nice_step(span / 500.0))
            if s.unit == "%":
                # A knob that is only a NECSource place (percent along its
                # wire): a coordinate, not a magnitude, so its default range
                # is its domain, the wire's whole span. The relative +/-20 %
                # box (AK#2275) is arbitrary for a coordinate and around a
                # mid-wire value can exclude the optima.
                meta.update(min=0.0, max=100.0)
            if s.declared_range is not None:
                _clip_to_declared(meta, s, s.declared_range)
            if s.segment_count:
                # A JamSegments count: the file's density knob, which a
                # convergence analysis sweeps (AK#1757).
                meta["role"] = "density"
            if s.param in self.switchable and not s.segment_count:
                # The import's whole-number guess, which the reader may
                # overrule from the knob's menu (AK#2297). Not on a
                # JamSegments count: SimNEC takes only a whole count there,
                # so decimals would only meet its refusal.
                meta["whole_numbers"] = s.integer
            ui[s.param] = meta
        return ui

    def note(self, freq) -> str:
        station = [s for s in self.symbols if _is_station(s)]
        knobs = [s for s in self.symbols if not _is_station(s)]
        derived = [s for s in self.all_symbols if s.kind == "derived"]
        parts = (
            []
            if not knobs
            else [
                f"{len(knobs)} {self.dialect['constant']}"
                f"{'s are' if len(knobs) != 1 else ' is a'} "
                f"knob{'s' if len(knobs) != 1 else ''} "
                f"({', '.join(s.param for s in knobs)})"
                + (
                    f"; {len(derived)} derived symbol"
                    f"{'s follow' if len(derived) != 1 else ' follows'} them."
                    if derived
                    else "."
                )
            ]
        )
        if station:
            parts.append(
                f"The station chain's {', '.join(s.spelling for s in station)} "
                f"{'are knobs' if len(station) != 1 else 'is a knob'}, read "
                "as if SimNEC had saved the value."
            )
        why = {
            "redefined": "assigned more than once",
            "unit": "a unit selector",
            "frequency": self.dialect["frequency"],
            "inert": "reaches nothing the design is built from",
        }
        fixed = [
            f"{s.spelling} ({why[s.kind]})" for s in self.all_symbols if s.kind in why
        ]
        if fixed:
            parts.append(f"Not knobs: {'; '.join(fixed)}.")
        for s in knobs:
            if "FR" in s.reaches:
                parts.append(
                    f"{s.param} also sets the FR card; the design and measurement "
                    f"frequencies stay at the {self.dialect['file']}'s {freq:g} MHz."
                )
            late = [c for c in _LOAD_TIME_CARDS if c in s.reaches]
            if late:
                parts.append(
                    f"{s.param} also sets the {'/'.join(late)} card, which stays "
                    f"at the {self.dialect['file']}'s value."
                )
        parts.append(
            f"The {self.dialect['file']}'s topology is frozen at its own values: "
            "a knob value that changes which wires meet is refused."
        )
        return " ".join(parts)


def _read_as_decimal(symbols, decimal, file: str, stem: str):
    """``(symbols, switchable)``: ``symbols`` with each knob ``decimal`` names
    (by param) read as a decimal knob, and the params of every knob the
    import made whole-number. A switched knob's value is no longer rounded
    (`SySymbol.symbol_value`), so a segment count it sets follows it as a
    fractional symbol's does; its default is the same number as a float,
    so the file at its defaults is the file as imported. A name that is no
    whole-number knob is refused by name: dropping it would open a design
    the link does not describe."""
    knobs = {s.param: s for s in symbols if s.kind == "knob"}
    for name in decimal:
        s = knobs.get(name)
        if s is None:
            raise ValueError(
                f"{stem}: decimal_knobs asks for {name} in decimals, and this "
                f"{file} has no knob {name!r}"
            )
        if not s.integer:
            raise ValueError(
                f"{stem}: decimal_knobs asks for {name} in decimals, and it "
                "already takes them: only a whole-number knob switches"
            )
    switchable = frozenset(p for p, s in knobs.items() if s.integer)
    if not decimal:
        return tuple(symbols), switchable
    chosen = set(decimal)
    return (
        tuple(
            dataclasses.replace(s, integer=False, default=float(s.default))
            if s.kind == "knob" and s.param in chosen
            else s
            for s in symbols
        ),
        switchable,
    )


class _DeckAtParams:
    """``file_deck_parsed`` for a design with knobs: the deck as imported on
    the class, the deck at the instance's knob values on an instance."""

    def __init__(self, deck, knobs: _SyKnobs):
        self.deck, self.knobs = deck, knobs

    def __get__(self, obj, owner=None):
        return self.deck if obj is None else self.knobs.deck_for(obj)


def _nec_builder(
    path: Path, text: str, refine: int = 1, limits=None, dialect=None, decimal=()
):
    deck = parse_nec(
        text, name=path.name, network=True, limits=limits, dialect=dialect
    ).refined(refine)
    freq, meas_range, freq_note = _seed_freq(deck.freq_mhz)
    knobs, knob_note = _SyKnobs.for_deck(
        path, text, refine, deck, freq, limits, dialect, decimal
    )
    ground, ground_method, contact_card, contact_note = _contact_ground(deck)
    return _make_builder(
        path.stem,
        freq,
        meas_range,
        # Which dialect the deck was read in comes first: the two readings
        # put every source and load half a segment apart.
        [
            deck.dialect_note(),
            contact_note,
            deck.skipped_note(),
            *pragma_notes(text),
            deck.fixed_frequency_note(),
            freq_note,
            knob_note,
        ],
        lambda: deck.wire_tuples(specs=True),
        deck.network,
        extended_kernel=deck.extended_kernel,
        extended_kernel_by_dialect=deck.extended_kernel_by_dialect,
        extended_kernel_source=("dialect", deck.dialect),
        ground=ground,
        ground_method=ground_method,
        ground_card=(
            contact_card
            if contact_card
            else f"NEC-5 {deck.ground_card}"
            if deck.nec5_dialect and deck.ground_card
            # NEC-4.2's GN 3 is Sommerfeld, which the panel would otherwise
            # spell "Sommerfeld (GN 2)".
            else f"NEC-4 {deck.ground_card}"
            if deck.dialect == "nec4" and deck.ground_card == "GN 3"
            else None
        ),
        file_deck=deck,
        sweep_grid=deck.freq_grid,
        knobs=knobs,
    )


def _contact_ground(deck):
    """The ground an opened deck solves on unless the user picks one, as
    ``(ground, ground_method, ground_card, note)`` (AK#2126).

    A `GN 0` read as the reflection-coefficient ground with a wire at or below
    z = 0 opens on the Sommerfeld ground with the card's own soil, because the
    reflection-coefficient ground refuses that geometry by construction (Steve,
    2026-12-18). Only the default moves: the deck still records its GN 0
    (`NecDeck.ground_spec`), and a ground the user or a request names wins over
    this one, the reflection-coefficient ground included, which then refuses.
    Every other deck keeps the ground it asked for, with no card and no note.
    """
    ground = deck.ground_spec
    tags = (
        deck.wires_reaching_ground()
        if isinstance(ground, tuple) and ground[0] == "finite-fast"
        else ()
    )
    if not tags:
        return ground, deck.ground_method, None, None
    shown = ", ".join(str(t) for t in tags[:4]) + (", ..." if len(tags) > 4 else "")
    note = (
        f"The deck's {deck.ground_card} asks for the reflection-coefficient "
        "ground, which cannot solve a wire that touches or goes below the "
        f"ground (tag{'s' if len(tags) > 1 else ''} {shown}), so it opens on "
        "the Sommerfeld ground with the same soil."
    )
    return (
        ("finite", *ground[1:]),
        "sommerfeld",
        f"{deck.ground_card}, a wire reaches the ground",
        note,
    )


def ground_seed(ground, method=None):
    """The ``ui_params`` pair a file design publishes for the app (AK#1432):
    ``(seed, medium)`` with seed one of "free" / "pec" / "sommerfeld" /
    "fast" / "mininec" and medium ``{"eps_r", "sigma"}`` for the seeds with a
    soil, None otherwise. `ground` is the CLI's `--ground` shape."""
    if ground is None:
        return "free", None
    if ground == "pec":
        return "pec", None
    kind, eps_r, sigma = ground
    if kind == "mininec":
        seed = "mininec"
    else:
        seed = "fast" if kind == "finite-fast" else (method or "sommerfeld")
    return seed, {"eps_r": float(eps_r), "sigma": float(sigma)}


def _ground_note(ground) -> str | None:
    """Ground is an app/engine setting, not a design output — so a file that
    models one gets an actionable pointer at the matching ``--ground`` spec."""
    if ground is None:
        return None
    if ground == "pec":
        arg, desc = "pec", "a perfect (PEC)"
    elif ground[0] == "mininec":
        _, eps_r, sigma = ground
        arg = f"mininec:{eps_r:g},{sigma:g}"
        desc = f"a MININEC-type (eps_r {eps_r:g}, sigma {sigma:g} S/m)"
    else:
        _, eps_r, sigma = ground
        arg = f"finite:{eps_r:g},{sigma:g}"
        desc = f"a Sommerfeld (eps_r {eps_r:g}, sigma {sigma:g} S/m)"
    return f"The file models {desc} ground — run with --ground {arg} to match."


def _ssn_circuit(text: str, name: str, dcl_overrides=None, limits=None):
    """The circuit a ``.ssn`` design builds from. The import and every knob
    re-parse (AK#1714) go through here, so the two cannot differ. The wire
    material is `parse_ssn`'s own step (AK#2215), and a file SimNEC stored in
    the ``.ssn`` stands in for the folder this loader does not have."""
    return parse_ssn(
        text, name=name, network=True, dcl_overrides=dcl_overrides, limits=limits
    )


# The station chain values a ``.ssn`` design offers as knobs: the
# component values a station is tuned by -- a line's length, an L, a C, a
# transformer's ratio -- each in a unit a knob reads well in. A cable's own
# model (Zo, VF, loss coefficients), a component's Q and a fixed SERIES_Z
# load are left to `SsnStation.with_values` (AK#2222): a design that wants
# them as knobs says so.
_STATION_KNOBS = {
    ("SERIES_TLINE", "mtrs"): ("m", None),
    ("SERIES_TLINE", "ft"): ("ft", None),
    ("SERIES_IND", "H"): ("µH", 1e-6),
    ("SHUNT_IND", "H"): ("µH", 1e-6),
    ("SERIES_CAP", "F"): ("pF", 1e-12),
    ("SHUNT_CAP", "F"): ("pF", 1e-12),
    ("TRANSFORMER2", "N"): (None, None),
}


def _is_station(symbol) -> bool:
    return "." in symbol.name


def _station_symbols(circuit) -> tuple[SySymbol, ...]:
    """The station chain's knob values (`_STATION_KNOBS`) as knob records,
    generator first. ``name`` is the `SsnCircuit.with_station_values` key;
    the design param is ``stn_<label>_<param>``. An element whose label is
    shared or missing has no key (`SsnStation.values`), and so no knob."""
    types = {el.label: el.typ for el in circuit.chain if el.label}
    out, seen = [], set()
    for key, value in circuit.station_values().items():
        label, _, param = key.rpartition(".")
        spec = _STATION_KNOBS.get((types.get(label), param))
        if spec is None or value == 0:
            continue
        unit, factor = spec
        param_name = "stn_" + re.sub(r"\W", "_", f"{label}_{param}")
        if param_name in seen:
            continue
        seen.add(param_name)
        shown = value / factor if factor else value
        out.append(
            SySymbol(
                name=key,
                spelling=f"{label} length" if types[label] == "SERIES_TLINE" else label,
                line=0,
                expr=repr(value),
                label=f"{types[label]} {label} in the station chain ({param})",
                kind="knob",
                value=value,
                assignments=1,
                refs=(),
                reaches=frozenset(),
                unit=unit,
                unit_factor=factor,
                default=float(f"{shown:.12g}"),
                param_name=param_name,
            )
        )
    return tuple(out)


def _ssn_reparse(text: str, name: str, overrides, limits=None):
    """`_ssn_circuit` at a knob map that may hold station keys as well as
    dcl names (`_SyKnobs.for_circuit`)."""
    station = {k: v for k, v in overrides.items() if "." in k}
    dcl = {k: v for k, v in overrides.items() if "." not in k}
    return _ssn_circuit(text, name, dcl or None, limits).with_station_values(station)


def _ssn_builder(
    path: Path, text: str, refine: int = 1, limits=None, dialect=None, decimal=()
):
    if dialect is not None:
        raise ValueError(
            f"{path.name}: the NEC dialect is chosen for a .nec deck; a SimNEC "
            "circuit's NEC cards are read as SimNEC writes them"
        )
    if refine != 1:
        raise SystemExit(
            f"{path.name}: a SimNEC circuit has no refinement path; "
            "export it to .nec and refine the deck"
        )
    circuit = _ssn_circuit(text, path.name, limits=limits)
    deck = circuit.deck
    # The Generator's MHz is the authoritative solve frequency; the deck's FR
    # is advisory. Either can seed the measurement range (an armed sweep wins).
    if circuit.freq_mhz is not None:
        freq, freq_note = round(circuit.freq_mhz, 6), None
    else:
        freq, _, freq_note = _seed_freq(deck.freq_mhz)
    meas_range = circuit.sweep or deck.freq_mhz
    sweep_grid = circuit.sweep_grid if circuit.sweep else deck.freq_grid
    knobs, knob_note = _SyKnobs.for_circuit(path, text, circuit, freq, limits, decimal)
    # SimNEC solves a Generator MHz list at its last value and marks every
    # one on its charts: the design opens at that last one (`freq`), and
    # offers each as a band.
    bands = (
        tuple((f"{f:g} MHz", f) for f in circuit.freqs)
        if len(circuit.freqs) > 1
        else ()
    )
    bands_note = (
        f"The Generator lists {len(bands)} frequencies "
        f"({', '.join(f'{f:g}' for f in circuit.freqs)} MHz): the design "
        f"opens at the last, {circuit.freqs[-1]:g} MHz, as SimNEC solves it, "
        "and offers each as a band."
        if bands
        else None
    )
    return _make_builder(
        path.stem,
        freq,
        meas_range,
        [
            circuit.skipped_note(),
            circuit.mesh_note(),
            _ground_note(circuit.ground),
            *pragma_notes(also=_os_env_features(circuit.os_env)),
            freq_note,
            bands_note,
            knob_note,
        ],
        lambda: deck.wire_tuples(specs=True),
        circuit.network,
        extended_kernel=deck.extended_kernel,
        ground=circuit.ground,
        ground_method="sommerfeld",
        # AK#1576: `_nec_builder` sets this; a re-imported `.ssn` is exactly
        # as much a parsed file deck as the `.nec` it came from, and leaving
        # it unset here was the one place the two loaders disagreed about
        # that fact. `file_deck_parsed` is a general "this design came from
        # parsing a file" signal other code reads (`_refuse_ge_minus_one_contact`
        # applies the GE -1 ground-contact refusal only when it is set, and
        # `ladder` reads its segment counts for `.nec` decks) — a `.ssn`
        # round trip of a GE -1 deck used to lose that refusal on the second
        # hop purely because this loader forgot to carry the fact forward.
        file_deck=deck,
        sweep_grid=sweep_grid,
        knobs=knobs,
        target_z0=_generator_zo(circuit.gen_zo),
        bands=bands,
        note_lists=circuit.note_lists(),
    )


def _os_env_features(os_env) -> list[tuple[str, str]]:
    """``(feature, how asked)`` for each ``OSEnv`` line that sets a momwire
    feature's variable on (`deck_pragma_note.env_feature`)."""
    out = []
    for name, value in os_env:
        feature = env_feature(name, value)
        if feature is not None:
            out.append((feature, f'NECOptions.OSEnv("{name}", {value})'))
    return out


def _generator_zo(zo):
    """The Generator's Zo as a design reference impedance, or None when the
    file carries none or one that is not a positive, finite number (the
    parser already maps an unreadable Zo to None)."""
    if zo is None or not math.isfinite(zo) or zo <= 0.0:
        return None
    return float(zo)


def _maa_builder(path: Path, text: str, refine: int = 1, limits=None, dialect=None):
    """An MMANA-GAL ``.maa`` model (AK#1897, `maa_import.read_maa`): read
    into a NEC deck in NEC-5's segment-end spelling (MMANA's sources and
    loads sit on pulses, between segments), solved at the file's design
    frequency, with MMANA's reference impedance as the design's Zo."""
    if dialect is not None:
        raise ValueError(
            f"{path.name}: the NEC dialect is chosen for a .nec deck; an MMANA "
            ".maa model is read as MMANA writes it"
        )
    if refine != 1:
        raise SystemExit(
            f"{path.name}: an MMANA model has no refinement path; its mesh "
            "comes from its own segmentation line (DM1, DM2, SC, EC) -- raise "
            "DM1/DM2 in MMANA, or export it to .nec and refine the deck"
        )
    imp = read_maa(text, name=path.name, limits=limits)
    deck = imp.deck
    freq = round(imp.freq_mhz, 6)
    return _make_builder(
        path.stem,
        freq,
        None,
        list(imp.notes),
        lambda: deck.wire_tuples(specs=True),
        deck.network,
        ground=imp.ground,
        ground_method="mininec" if isinstance(imp.ground, tuple) else None,
        seed_card=imp.ground_word,
        file_deck=deck,
        target_z0=imp.ref_z,
        c_light_mhz_m=C_LIGHT_MHZ_M,
    )


def _ez_builder(
    path: Path,
    text: str,
    refine: int = 1,
    limits=None,
    dialect=None,
    accept_guesses: bool | None = None,
    line_loss: str | None = None,
):
    """An EZNEC ``.ez`` model (AK#1958, `ez_import.read_ez`): binary, so
    ``text`` carries its bytes one character per byte (latin-1, see
    `read_design_text`). Read into a NEC deck in the spelling of the engine
    EZNEC was set to -- or the ``dialect`` chosen, as for a ``.nec`` -- and
    solved at the file's frequency. The readings the format leaves undefined
    are taken only when ``accept_guesses`` asks, or, when it is None, when
    ``ANTENNAKNOBS_EZ_ACCEPT_GUESSES`` does (the web app's Open… passes the
    page's choice, AK#2173). ``line_loss`` is the law its lossy lines follow
    (AK#1973, `ez_import.LINE_LOSS_LAWS`), or, when it is None,
    ``ANTENNAKNOBS_EZ_LINE_LOSS``'s, else the default."""
    if refine != 1:
        raise SystemExit(
            f"{path.name}: an EZNEC model has no refinement path; set its "
            "segment counts in EZNEC, or export it to .nec and refine the deck"
        )
    try:
        raw = text.encode("latin-1")
    except UnicodeEncodeError:
        raise ValueError(
            f"{path.name}: the file's bytes did not arrive intact (an .ez is "
            "binary; it must be read as bytes, not as text)"
        ) from None
    imp = read_ez(
        raw,
        name=path.name,
        limits=limits,
        accept_guesses=(
            accept_guesses_from_env() if accept_guesses is None else accept_guesses
        ),
        reading=dialect,
        line_loss=line_loss_from_env() if line_loss is None else line_loss,
    )
    deck = imp.deck
    cls = _make_builder(
        path.stem,
        round(imp.freq_mhz, 6),
        None,
        list(imp.notes),
        lambda: deck.wire_tuples(specs=True),
        deck.network,
        extended_kernel_by_dialect=imp.extended_kernel,
        extended_kernel_source=imp.extended_kernel_source,
        ground=imp.ground,
        ground_method=imp.ground_method,
        seed_card=imp.ground_word,
        file_deck=deck,
        c_light_mhz_m=imp.c_light_mhz_m,
    )
    # The deck dialect the file is written out in (AK#2403 stage 4): the
    # reading chosen for it, or EZNEC's engine setting when none was (then
    # `file_ez_reading` is None). Files › Source shows AK's export deck in
    # that dialect; the .ez itself is binary.
    cls.file_ez_reading = dialect
    cls.file_ez_dialect = export_dialect(imp.model, dialect)
    # The law its lossy lines follow (AK#1973), None for a file with none:
    # the workbench shows the choice only when there is something to choose.
    cls.file_ez_line_loss = imp.line_loss if lossy_lines(imp.model) else None
    return cls


# extension -> loader
_LOADERS = {
    ".nec": _nec_builder,
    ".ssn": _ssn_builder,
    ".maa": _maa_builder,
    ".ez": _ez_builder,
}


def read_design_text(path: Path) -> str:
    """A design file's text. A ``.maa`` is ASCII or cp1251 (MMANA's Cyrillic
    headers and comments, `maa_import.decode_maa`); old ``.nec`` decks in the
    wild carry cp1252/latin-1 comment text, and geometry cards are ASCII, so
    a stray comment byte is replaced rather than refused."""
    if path.suffix.lower() == ".maa":
        return decode_maa(path.read_bytes())
    if path.suffix.lower() == ".ez":
        # Binary: one character per byte, so the loader gets the bytes back.
        return path.read_bytes().decode("latin-1")
    return path.read_text(encoding="utf-8", errors="replace")


# The loaders whose files have knobs to read as decimals (AK#2297).
_KNOB_LOADERS = (_nec_builder, _ssn_builder)


def _decimal_kw(loader, path: Path, decimal_knobs) -> dict:
    """The loader's ``decimal`` argument: the names, sorted and once each, or
    nothing for none. A file with no knobs refuses any name."""
    names = tuple(sorted(set(decimal_knobs or ())))
    if not names:
        return {}
    if loader not in _KNOB_LOADERS:
        raise ValueError(
            f"{path.stem}: decimal_knobs asks for {', '.join(names)} in "
            f"decimals, and a {path.suffix.lower()} file has no knobs"
        )
    return {"decimal": names}


def _line_loss_kw(loader, path: Path, line_loss) -> dict:
    """The loader's ``line_loss`` argument, or nothing when none was asked
    for. Only an ``.ez`` has lines with EZNEC's loss; any other file refuses
    it."""
    if line_loss is None:
        return {}
    if loader is not _ez_builder:
        raise ValueError(
            f"{path.name}: line_loss is for an EZNEC .ez model's lossy lines; "
            f"a {path.suffix.lower()} file says its own"
        )
    return {"line_loss": line_loss}


def builder_from_file(
    spec: str,
    refine: int = 1,
    dialect: str | None = None,
    decimal_knobs=(),
    line_loss: str | None = None,
):
    """The builder class for an ``@``-spec path (the leading ``@`` already
    stripped): dispatch on the extension, parse once, and synthesize the
    design. Raises ``SystemExit`` with a clear message for a missing file or
    an unsupported extension (matching ``get_builder``'s unknown-builder
    behavior); parse errors propagate as ``ValueError`` so the real cause —
    file, line, card — reaches the user. ``dialect`` ("nec2" / "nec5", None to
    detect) overrides a ``.nec`` deck's detected dialect (`parse_nec`).
    ``decimal_knobs`` names knobs the import made whole-number to read as
    decimals instead (AK#2297, `_read_as_decimal`). ``line_loss`` ("sqrt" /
    "held", an ``.ez`` only) is the law its lossy lines follow (AK#1973);
    None takes ``ANTENNAKNOBS_EZ_LINE_LOSS``'s, else "sqrt"."""
    path = Path(spec).expanduser()
    loader = _LOADERS.get(path.suffix.lower())
    if loader is None:
        raise SystemExit(
            f"@{spec}: unsupported design-file extension "
            f"{path.suffix.lower() or '(none)'!r} — an @ spec loads "
            f"{' / '.join(sorted(_LOADERS))} antenna files"
        )
    if not path.is_file():
        raise SystemExit(f"@{spec}: no such file")
    text = read_design_text(path)
    return loader(
        path,
        text,
        refine=refine,
        dialect=dialect,
        **_decimal_kw(loader, path, decimal_knobs),
        **_line_loss_kw(loader, path, line_loss),
    )


def builder_from_text(
    name: str,
    text: str,
    *,
    limits=None,
    dialect=None,
    accept_guesses=None,
    decimal_knobs=(),
    line_loss=None,
):
    """The builder class for a design file's TEXT, named ``name``:
    the hosted workbench's opened decks, which never touch the disk.

    The same loader `builder_from_file` dispatches to, on the same text, so a
    deck opened this way is the design ``@path`` imports. ``name`` is only a
    file name -- its extension picks the loader and its stem labels the design;
    no path in it is ever read. ``limits`` (`nec_import.GeometryLimits`)
    bounds the import and every knob re-parse; ``dialect`` is
    `builder_from_file`'s. ``accept_guesses`` (an ``.ez`` only; None: the
    environment's) takes the readings the ``.ez`` format leaves undefined.
    ``decimal_knobs`` and ``line_loss`` are `builder_from_file`'s."""
    path = Path(Path(name).name)
    loader = _LOADERS.get(path.suffix.lower())
    if loader is None:
        raise ValueError(
            f"{path.name}: unsupported design-file extension "
            f"{path.suffix.lower() or '(none)'!r} -- opens "
            f"{' / '.join(sorted(_LOADERS))} antenna files"
        )
    decimal = _decimal_kw(loader, path, decimal_knobs)
    law = _line_loss_kw(loader, path, line_loss)
    if loader is _ez_builder:
        return loader(
            path,
            text,
            limits=limits,
            dialect=dialect,
            accept_guesses=accept_guesses,
            **law,
        )
    return loader(path, text, limits=limits, dialect=dialect, **decimal)
