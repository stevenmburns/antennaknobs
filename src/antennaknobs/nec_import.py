"""Import a NEC2 card deck (``.nec``) as antennaknobs wire geometry.

The read-side twin of :mod:`antennaknobs.nec_export`: where ``export_nec``
emits a card deck for other NEC tools, ``parse_nec`` consumes one — so a deck
written by xnec2c, 4nec2, EZNEC, or found in an antenna handbook can be loaded
as a data-driven design (see ``read_nec``).

Geometry card semantics (GW/GA/GH/GM/GX/GR/GS) are transcribed from the
``nec2c`` 1.3.1 sources (``geometry.c``: ``wire``/``arc``/``helix``/``move``/
``reflc``) so transforms replicate what a NEC engine would build, including
the quirks: ``GM`` repetitions compound (each copy transforms the previous
copy), ``GX`` doubles the tag increment after every reflection plane, tag 0
never increments, and ``GS`` supports xnec2c's tag-range extension. Only the
*wire* model is translated; patches (SP/SM) and tapered wires (GC) raise.

A NEC deck also carries run configuration that antennaknobs manages itself —
ground (GN/GD), loading (LD), networks and transmission lines (TL/NT), sweep
and output requests (FR/RP/NE/NH/XQ/...). By default those cards are recorded
in ``NecDeck.ignored`` (and FR in ``NecDeck.freq_mhz``) rather than
translated, so a caller can tell the user what the deck asked for that the
app decides differently.

With ``network=True``, the LD/TL/NT cards that antennaknobs' port-network
system can express exactly are translated instead of ignored (issue #385):
lumped LD loads become ``Load`` branches on named 1-segment wires, LD 5 wire
conductivity surfaces as ``NecDeck.conductivity`` (feed it to ``WireSpec``),
TL cards become ``TL`` branches (crossed lines, zero-length = port
separation, end shunts — a conductance as a ``Shunt``, a reactive G+jB as a
fixed 1-port ``Admittance``, issue #423), an NT card becomes its exact
resistive pi when the Y matrix is all-real (``TwoPort`` + ``Shunt``), a
``Transformer`` when that real Y is rank 1 (AK#1681), or a 2-port
``Admittance`` when it carries susceptance, an LD 4 reactive load
(fixed R+jX) becomes a fixed-complex-Z ``Load`` (issue #422), and 4nec2's
LD 7 wire insulation becomes per-wire ``WireSpec`` jackets via
``wire_insulation`` (issue #447). An LD 2 whose fields spell the a′+L′
jacket pair AK's own writers emit (``engines._nec_wire.nec_wire_material``,
issue #1523) inverts back to a jacket the same way, via
``engines._nec_wire.jacket_from_equivalent_radius`` — the conductor radius
comes back exact, surfacing through ``wire_insulation`` alongside a
canonical (not measured) insulation radius/permittivity, and the GW card's
own radius is corrected from a′ back to that conductor radius via
``wire_conductor_radius``. What still cannot be expressed exactly —
distributed RLC proper (LD 3, and an LD 2 that is not that pair), partial-wire
conductivity or insulation ranges — stays in ``ignored`` with a per-card
reason in ``ignored_detail``.
``wire_tuples()`` then emits *named* wires (no legacy
``ex`` markers) and ``network()`` returns the matching ``Network``, ready to
return from ``build_wires`` / ``build_network``.

Two dialects, and which one a deck is in: 4nec2 writes NEC-2 and EZNEC's
export writes NEC-5, and they read the same ``EX``, ``LD``, ``TL`` and ``NT``
cards differently — NEC-2 attaches at a segment CENTRE, NEC-5 at a segment
END (``I4`` picks it, or the sign of the segment field does). A deck declares
NEC-5 by saying so: EZNEC's own stamp line (``CM ! Written by EZNEC/Pro+ v.
7.0 in NEC-5 format.``, AK#1579 — its NEC-2 and NEC-4.2 writers stamp the
same frame with their own word and keep the NEC-2 reading; a word we have
never captured refuses), a bare ``CM NEC-5``
(AK#1476), a ``GN`` card's ``NOFILE`` sentinel, or an ``EX`` in the edge form
NEC-2 has no spelling for. Declared, the whole deck reads NEC-5: sources and
probes at knots, a discrete ``LD`` as ONE knot load rather than a segment
range (AK#1483), ``TL``/``NT`` ends at knots, and ``GN 0`` as Sommerfeld
rather than the reflection-coefficient approximation. The one knot the port
model cannot reach is a LONE wire end — the node's only through path is the
ground contact — so a network end there keeps the segment its card names and
the deck reports it in ``net_ends_demoted``.

Excitation: voltage sources (EX type 0 and 5) drive an antenna in any mode;
4nec2's EX type 6 current source (issue #442) and NEC-5's EX type 4 current
source (issue #1243, the form EZNEC's NEC-5 export writes) drive it in
network mode as a ``DrivenCurrent``; plane-wave excitations and NEC-2's
type 4 (an elementary current source at a point in space) raise. In network
mode a source, load or transmission-line end is a port at its position along
its wire (AK#1469), so the wire keeps the deck's segments — unless it lands on
a wire that is not geometry at all: EZNEC parks a wire ~100 λ away and uses
its segments as circuit nodes to spell a source behind a transformer or a
line, and each such segment imports as a ``PortVirtual`` with the wire itself
dropped (AK#1577). When what that phantom segment drives is an ``NT`` GYRATOR
(zero diagonal, ``Y12 = Y21 = jB``) it is not a source behind a component at
all — it is the only way NEC-2 can spell a CURRENT source, so the phantom node
and the gyrator collapse into a ``DrivenCurrent`` on the real segment
(``_collapse_gyrator_drives``, AK#1595) and all three dialects of one antenna
import to one network. Default mode's
engine feeds a wire tuple at its middle segment, so there
``NecDeck.wire_tuples`` splits a wire whose EX segment is off-centre into
colinear pieces that preserve the deck's exact segment boundaries and put the
feed on its own 1-segment wire.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import pairwise

from . import network as _net
from .design_data import read_data
from .wire_catalog import PASSES_THROUGH_CARD, degenerate_wire_refusal

__all__ = [
    "NEC_C_LIGHT_MHZ_M",
    "NecDeck",
    "NecFeed",
    "NecLoad",
    "NecNT",
    "NecTL",
    "NecWire",
    "SySymbol",
    "classify_sy",
    "parse_nec",
    "read_nec",
    "resolve_sy",
]

_DEG = math.pi / 180.0

# NEC's own metre-megahertz product: a deck's frequency becomes a wavelength
# as ``NEC_C_LIGHT_MHZ_M / f_MHz``, not with the SI c (AK#1607).  MEASURED off
# the engine's own printed output rather than assumed, on two decks that
# discriminate:
#
#   - ``0019_vertical-over-real-ground`` prints ``WAVELENGTH= 4.2829E+01
#     METERS`` at 7 MHz.  299.8/7 = 42.8286 prints that cell; the SI c gives
#     42.8275 and would print ``4.2827E+01``.
#   - ``0010_dipole-in-free-space`` runs at 299.7925 MHz and prints its
#     segment length normalized by wavelength as ``4.54534E-02``.  The
#     physical length is 0.5/11 = 4.545454E-02 m, so the printed figure is
#     that divided by 299.8/299.7925 to every digit; the SI c would print
#     ``4.54545E-02``.
#
# The same constant is nec2c's ``CVEL`` and momwire's
# ``eznec._serve.SPEED_OF_LIGHT_MHZ_M``, measured there the same way.  Solving
# an imported deck at the SI c models a slightly different antenna than the
# one its author wrote down and than every other tool they compare against --
# 2.5e-5 of relative frequency, which is the ENTIRE residual between this
# repo's route and ``momwire.eznec.serve`` on a network-free deck.
#
# NOT the same fact as the ``fr_first_mhz or 299.8`` fallback in the LD 6
# conversion below, which is a FREQUENCY -- the 299.8 MHz a deck with no FR
# card runs at (nec2c's FMHZ starts at CVEL; momwire's
# ``deck._nec2._DEFAULT_FREQUENCY_MHZ``, oracle-verified there).  That default
# is 299.8 BECAUSE this constant is -- it is the frequency whose wavelength is
# exactly 1 m -- so the two share a number and nothing else.
NEC_C_LIGHT_MHZ_M = 299.8

# The advisory category for a solve away from the frequency a deck's reactive
# NT cards were written at (AK#1681; `NecDeck.fixed_frequency_advisory`).
FIXED_FREQUENCY_NT_CATEGORY = "FixedFrequencyNT"

# Cards that configure a NEC *run* rather than the wire list. antennaknobs has
# its own engine settings for these concerns (ground, loading, feedlines,
# sweeps, pattern output), so they are recorded, not translated.
# The cards that end a run's input and execute it (AK#2029): an EX card read
# after one of these starts the next run's excitation set.
_EXECUTE_CARDS = frozenset({"XQ", "RP", "NE", "NH"})

_IGNORED_CARDS = {
    "GN": "ground parameters",
    "GD": "additional ground medium",
    "LD": "loading",
    "TL": "transmission line",
    "NT": "two-port network",
    "RP": "radiation-pattern request",
    "NE": "near-E-field request",
    "NH": "near-H-field request",
    "XQ": "execute request",
    "PT": "current print control",
    "PQ": "charge print control",
    "KH": "interaction limit",
    "CP": "coupling request",
    "PL": "plot request",
    "WG": "NGF write request",
    "ZO": "impedance normalisation (xnec2c)",
    "IS": "insulated-wire sheath",
    "NX": "next structure -- only the first structure in the file was imported",
    # NEC-4's source and end-cap option (AK#1891): NEC-4 caps wire ends as
    # part of its own thin-wire model, which the solvers here do not carry.
    "VC": "NEC-4's source and end-cap option, not modelled",
}

_UNSUPPORTED_CARDS = {
    # SP is refused by FORM, not from this table — see `classify_sp` and the
    # dispatch in the parse loop. It is absent here deliberately.
    "SC": "a NEC-2/NEC-4 surface-patch continuation (SC)",
    "SM": "a multiple-patch surface (SM)",
    "GF": "a numerical Green's function file (GF)",
    # NEC-5's triangle-mesh surface (stl2nec5 / gmsh2nec5 output, #1067).
    # Listed here so the filename field never reaches the SY evaluator.
    "NL": "an NL triangle-mesh surface (NEC-5)",
}


_SP_BY_FORM = {
    "nec5": "a NEC-5 sphere (SP)",
    "patch": "a NEC-2/NEC-4 surface patch (SP)",
}


def classify_sp(fields) -> str:
    """``"nec5"`` for NEC-5's sphere spelling of SP, ``"patch"`` for NEC-2/4's.

    `fields` is the card's fields AS WRITTEN (the tokens after the mnemonic),
    because the literal spelling carries the signal: an integral value is not
    an integer literal.

    The two cards share a mnemonic and nothing else. NEC-2/NEC-4:
    ``SP I1 I2 F1 .. F6`` — two integers (I2 = patch shape 0..3) then real
    coordinates, at most 8 fields. NEC-5 (Users Manual, "SP – Sphere"):
    ``SP ITAG NTH NPH IALT X0 Y0 Z0 RAD TH1 TH2 PH1 PH2`` — FOUR integers, two
    of them patch-edge counts (so >= 1), then eight reals with radius > 0.
    So fields 3 and 4 are integer counts in NEC-5 and real coordinates in
    NEC-2; a decimal point or exponent in either settles it on sight, and when
    both are integer literals the field count and a positive radius do. The
    manual's Example 4 card, ``SP 0 0 .1 .05 .05 0. 0.``, is a patch on sight.

    This importer reads BOTH dialects — 4nec2's NEC-2 and EZNEC's NEC-5 export
    (#456, #1243) — so naming every SP a surface patch was wrong for half the
    decks it sees. Refusing is still right (antennaknobs models wires only);
    only the name changes.

    TWIN of `_classify_sp_fields` in `scripts/nec5_corpus/nec5_corpus.py`,
    where the rule was derived from the NEC-5 Users Manual's SP layout and
    measured against the manual's own examples. #1337 lifted it here and had
    the script import it; #1376 put a copy back in the script, because the
    script's promise to the working group is "one file, standard library
    only" and an import of this package broke that. Two copies are how the
    two drift, so `tests/test_nec_import.py` pins the function bodies equal
    token for token; edit both or fail the suite.
    """
    if len(fields) < 8 or not all(_is_int_literal(t) for t in fields[:4]):
        return "patch"
    try:
        nth, nph, radius = int(fields[1]), int(fields[2]), float(fields[7])
    except ValueError:
        return "patch"
    if nth < 1 or nph < 1 or radius <= 0:
        return "patch"
    return "nec5"


def _is_int_literal(token: str) -> bool:
    return token.lstrip("+-").isdigit()


# EZNEC stamps every deck it writes with the writer that wrote it:
# `! Written by EZNEC/Pro+ v. 7.0 in NEC-5 format.` (AK#1579). That sentence
# is a DECLARATION — the first and strongest of the NEC-5 tells this importer
# already has — so a `CM` carrying it puts the deck on the AK#1476 reading:
# sources, probes, discrete loads and network ends at segment ENDS.
#
# Matched by PHRASE, never by a substring of "NEC-5": prose that mentions the
# dialect is still prose (`CM converted from a NEC-5 deck`). The separator
# between the two halves of the product name is loose because our own AC6LA
# fixture spells it `EZNEC Pro+`; the format word is read from the END of the
# sentence, which is where EZNEC puts it.
_EZNEC_STAMP = re.compile(r"written\s+by\s+eznec\s*/?\s*pro\+", re.IGNORECASE)
_EZNEC_FORMAT = re.compile(r"\bin\s+(\S+)\s+format\s*\.?\s*\Z", re.IGNORECASE)


# The format words we have a capture for. EZNEC drives three engine slots and
# writes a different deck for each (all three captured 2026-09-18):
#
#   NEC-5   — the export this whole rule exists for: sources, probes, discrete
#             loads and network ends at segment ENDS.
#   NEC-2   — what File > Save As writes. An ordinary NEC-2 deck, read
#             natively; a current source becomes a virtual wire carrying an
#             `EX 0` and an `NT` injector, which is AK#1577's idiom already.
#   NEC-4.2 — the External NEC-4.2 slot. NEC-2 geometry and card semantics
#             with NEC-4's `EX 6` segment current source, which is the NEC-2
#             reading here too (issue #442) — `I4` is a print flag in both,
#             not an end.
#
# Only NEC-5 is a DECLARATION; the other two are the reading this importer
# already had. A word we have never seen refuses rather than guessing which.
_EZNEC_NEC5_WRITER = ("NEC-5", "NEC5")
#: The dialects a deck can be read in (`parse_nec`'s ``dialect``).
DIALECTS = ("nec2", "nec4", "nec5")
_DIALECT_WORD = {"nec2": "NEC-2", "nec4": "NEC-4", "nec5": "NEC-5"}
_DIALECT_STAMP_WORD = {"nec4": "NEC-4.2", "nec5": "NEC-5"}
_NO_MARKER = "no NEC-4 or NEC-5 marker found"
_CM_NEC4 = ("NEC-4", "NEC4", "NEC-4.2", "NEC4.2")
# A keyed declaration (AK#1987, after Maury Markowitz's suggestion for
# OpenNEC): a comment whose WHOLE text is ``engine=<v>`` or ``dialect=<v>``
# (``:`` also, any case). Values are compared with case, spaces and hyphens
# dropped; one this table does not name declares nothing.
_KEYED_DECLARATION = re.compile(r"^(engine|dialect)\s*[=:]\s*(\S+)$", re.IGNORECASE)
_KEYED_DIALECT = {
    "nec2": "nec2",
    "4nec2": "nec2",
    "nec2c": "nec2",
    "nec4": "nec4",
    "nec4.1": "nec4",
    "nec4.2": "nec4",
    "nec5": "nec5",
}
_EZNEC_NEC2_WRITERS = ("NEC-2", "NEC2", "NEC-4.2", "NEC4.2")


def _keyed_declaration(text: str, name: str) -> tuple[str, int, str] | None:
    """The deck's keyed dialect declaration (AK#1987), as ``(dialect, line,
    comment text)``, or None.

    Only a comment whose whole text is the declaration counts, as for
    ``CM NEC-5`` (AK#1476). Two declarations that disagree, keyed or
    whole-comment, are refused by name: the deck says two things and nothing
    here can say which is right. An unknown value declares nothing.
    """
    found = None
    whole = None
    for line_no, raw in _logical_lines(text):
        s = raw.strip()
        if s[:2].upper() != "CM":
            continue
        body = s[2:].strip()
        if body.upper() in ("NEC-5", "NEC5"):
            whole = whole or ("nec5", line_no, body)
        elif body.upper() in _CM_NEC4:
            whole = whole or ("nec4", line_no, body)
        m = _KEYED_DECLARATION.match(body)
        if m is None:
            continue
        value = m.group(2).lower().replace("-", "")
        said = _KEYED_DIALECT.get(value)
        if said is None:
            continue
        if found is not None and found[0] != said:
            raise ValueError(
                f"{name}: line {found[1]} declares {_DIALECT_WORD[found[0]]} "
                f"and line {line_no} declares {_DIALECT_WORD[said]}; remove "
                "one, or choose Read as"
            )
        found = found or (said, line_no, body)
    if found is not None and whole is not None and whole[0] != found[0]:
        raise ValueError(
            f"{name}: line {found[1]} declares {_DIALECT_WORD[found[0]]} and "
            f"line {whole[1]} declares {_DIALECT_WORD[whole[0]]}; remove one, "
            "or choose Read as"
        )
    return found


def _eznec_stamp_dialect(text: str, where: str) -> str | None:
    """The dialect EZNEC's writer stamp in this ``CM`` comment names: "nec5"
    for its NEC-5 writer, "nec4" for its External NEC-4.2 slot, "nec2" for
    File > Save As, None for a comment that is not a stamp. Any other format
    word raises (see `_eznec_declares_nec5`)."""
    if not _EZNEC_STAMP.search(text):
        return None
    m = _EZNEC_FORMAT.search(text)
    word = (m.group(1) if m else "").upper()
    if word in ("NEC-4.2", "NEC4.2"):
        return "nec4"
    return "nec5" if _eznec_declares_nec5(text, where) else "nec2"


def _eznec_declares_nec5(text: str, where: str) -> bool:
    """Is this ``CM`` comment EZNEC's writer stamp, and does it declare NEC-5?

    False when the comment is not a stamp at all, and False for the two
    captured writers whose decks read as NEC-2. True for the NEC-5 writer.
    Any OTHER format word raises: a writer we have not seen spells its
    sources and loads its own way, and guessing is what AK#1579 was.
    """
    if not _EZNEC_STAMP.search(text):
        return False
    m = _EZNEC_FORMAT.search(text)
    word = (m.group(1) if m else "").upper()
    if word in _EZNEC_NEC5_WRITER:
        return True
    if word in _EZNEC_NEC2_WRITERS:
        return False
    named = f"in {word} format" if word else "in a format this stamp does not name"
    raise ValueError(
        f"{where}: EZNEC wrote this deck {named}, which this importer has no "
        f"capture for — only EZNEC's NEC-5, NEC-4.2 and NEC-2 writers have "
        f"been captured, and a writer we have not seen spells sources, loads "
        f"and network ends its own way, so reading this deck as any of them "
        f"would place them wrong (AK#1579)"
    )


def _mininec_ground_from_gd(card, nec5_dialect, ground_spec, ground_card):
    """What a deck's last ``GD`` does to its ground, or None when it leaves it
    alone (AK#1655). Returns ``(ground_spec, ground_method, ground_card)``.

    The two dialects share the mnemonic and nothing else.

    * **NEC-5**: a bare ``GD`` IS the ground, EZNEC's "Real, MININEC type":
      perfect-ground currents, the medium (F1 = eps_r, F2 = sigma) on every
      pattern. ``GD -1`` cancels it, which is free space. F3/F4 are the
      complex mu_r (EZNEC writes ``1., 0.``) and are not read here, as GN's
      are not.
    * **NEC-2**: ``GD`` is a second medium beyond a cliff, and only a
      cliff-mode pattern request reads it. After ``GN 1``, with the cliff at
      radius 0 and height 0 (F3 = CLT, F4 = CHT), the second medium is under
      every reflection point: that is the MININEC idiom 4nec2 writes for its
      ``GN 3``. A real cliff, or a GD over a finite or absent GN, is not
      something the app models, and stays a card not applied.

    A medium of all zeros is no medium (momwire#490's vacuum cliff), so it is
    left alone in both dialects: the ground stays what the GN or GE made it.
    """
    where = card.where
    if nec5_dialect:
        if card.i(0) == -1:
            return None, None, None
        eps_r, sigma = card.f(4), card.f(5)
        label = "GD"
    else:
        if ground_spec != "pec" or ground_card != "GN 1":
            return None
        if card.f(6) != 0.0 or card.f(7) != 0.0:
            return None
        eps_r, sigma = card.f(4), card.f(5)
        label = "GN 1 + GD"
    if eps_r == 0.0 and sigma == 0.0:
        return None
    if sigma < 0.0:
        # NEC-5 reads a negative sigma as Im(eps_c) itself, which only the
        # frequency turns into a conductivity. No deck in hand writes one.
        raise ValueError(
            f"{where}: GD carries a negative conductivity ({sigma:g}), NEC-5's "
            "spelling of Im(eps_c) itself; write the conductivity in S/m"
        )
    if eps_r < 1.0:
        raise ValueError(
            f"{where}: GD's relative permittivity is {eps_r:g}; a ground medium "
            "needs eps_r >= 1"
        )
    return ("mininec", eps_r, sigma), "mininec", label


def _knot_of(seg: int, edge: int) -> int:
    """The knot a NEC-5 end field names on a wire: end 1 of 1-based segment
    ``seg`` is knot ``seg - 1``, end 2 is knot ``seg``. ``edge`` 0 has no
    knot — that is NEC-2's centre attachment — and callers check first."""
    return seg - 1 if edge == 1 else seg


# One notion of "same point" for the whole importer. `_junction_cuts` has
# always bucketed at 1e-9 rather than comparing the endpoints, and it must:
# the two expressions that produce a shared node are NOT bitwise equal. Wire 2
# of AK#1583's deck ends at `7.62 + (0.6096 - 7.62) * 33/33` = 0.6096000000000004
# where wire 3 starts at the literal 0.6096.
_NODE_EPS = 1e-9


def _node_key(p) -> tuple:
    return tuple(round(c / _NODE_EPS) for c in p)


def _knot_point(w, k: int) -> tuple:
    """The point after ``k`` of wire ``w``'s ``n_seg`` segments — the same
    expression `wire_tuples`' ``point()`` emits, so a node detected here and a
    piece end emitted there are the same place."""
    t = k / w.n_seg
    return tuple(a + (b - a) * t for a, b in zip(w.p1, w.p2, strict=True))


def _emitted_pieces(n: int, cuts, segs, claims) -> list[tuple[int, int]]:
    """The ``(first knot, last knot)`` pieces `wire_tuples` emits for an
    ``n``-segment wire: cut at every junction boundary (``cuts``), around every
    marked segment (``segs``) so it sits alone, and at every claimed knot
    (``claims``, ``(knot, end)`` pairs).

    Shared with `_vertex_hosting`, which has to know which piece a claim would
    land on BEFORE the emit loop runs — a second copy of this arithmetic would
    be a second answer.

    The last clause is AK#1594's: a knot-0 claim rides the FIRST piece, so it
    collides with the next claimed knot unless something cuts between them. A
    cut at 1 always separates them and always fits, unless the next claimed
    knot IS 1 — a 1-segment piece has one end per side and cannot host both.
    """
    bounds = set(cuts)
    for seg in segs:
        bounds.update((seg - 1, seg))
    bounds.update(k for k, _e in claims)
    bounds -= {0, n}
    if (0, "p0") in claims:
        nxt = min((b for b in bounds if b > 0), default=n)
        if (nxt, "p1") in claims and nxt >= 2:
            bounds.add(1)
    return list(pairwise([0, *sorted(bounds), n]))


@dataclass(frozen=True)
class NecWire:
    """One straight wire after all geometry transforms: NEC's GW columns."""

    tag: int
    n_seg: int
    p1: tuple[float, float, float]
    p2: tuple[float, float, float]
    radius: float


@dataclass(frozen=True)
class NecFeed:
    """A source EX card resolved onto a wire: 1-based segment ``seg`` of
    ``deck.wires[wire]`` is driven with ``voltage`` volts — or, when
    ``current`` is True (4nec2's EX 6, issue #442; NEC-5's EX 4, issue
    #1243), that complex value is the forced current in amps and the feed
    becomes a ``DrivenCurrent`` in ``deck.network()``.

    ``edge`` (issue #824, the NEC-5 edge-source form): 0 is the ordinary
    NEC-2 center gap; 1/2 places the source at that END of ``seg`` — a
    knot source, which ``network()`` renders as a ``PortAtVertex`` (the
    series apex feed, #898) on a wire piece ending at that knot. An EX 4
    feed always carries an edge: NEC-5 has no center source."""

    wire: int
    seg: int
    voltage: complex
    current: bool = False
    edge: int = 0
    # A 4nec2 percentage position ("50%"): the exact place along the wire as a
    # fraction from end 1, which the network path keeps; `seg` is then the
    # segment whose centre is nearest (AK#1496).
    at: float | None = None


@dataclass(frozen=True)
class NecLoad:
    """One translated lumped LD element (``network=True``): an R/L/C in
    series with 1-based segment ``seg`` of ``deck.wires[wire]`` — exactly
    NEC's per-segment ld_card semantics, so a multi-segment LD range appears
    as one ``NecLoad`` per segment. ``parallel`` distinguishes LD type 1
    (parallel RLC, the trap idiom) from type 0/4 (series). Legs the card
    left at zero are ``None`` (omitted), matching ``network.Load``.

    ``z`` carries an LD type 4 reactive load as a fixed complex impedance
    R + jX (issue #422); it is mutually exclusive with r/l/c, and a
    conductance-only type 4 (X = 0) stays a plain ``r`` instead.

    ``edge`` is 0 for NEC-2's load at the centre of ``seg``. On a NEC-5 deck
    it is 1 or 2, the END of ``seg`` the load sits at: NEC-5 addresses a
    discrete load by knot, as it does a source (AK#1483)."""

    wire: int
    seg: int
    r: float | None
    l: float | None  # named to match network.Load's field name
    c: float | None
    parallel: bool
    z: complex | None = None
    edge: int = 0
    at: float | None = None  # a 4nec2 percentage position, as on NecFeed
    # AK#1584: a TL/NT connects at this load's own site. NEC composes the two
    # as a series impedance INSIDE the segment, so the line sees the antenna
    # through the load; our `Load` is a termination on the port, which would
    # sit in PARALLEL with the line instead. Such a load is therefore emitted
    # as a SERIES two-terminal branch between the wire's port and a circuit
    # node that the TL/NT attaches to, not as a `Load` on the port
    # (`_network_parts`). It used to be dropped with a skipped note.
    at_connection: bool = False
    # AK#1958: an element no LD card can spell, carried in place of this
    # card's own values by an importer that wrote the card as a placeholder
    # for its site (an EZNEC trap, Laplace load or stub). It has
    # ``terminate(port)`` and ``series(a, b)``, each returning ``(branches,
    # extra ports)``; `_network_parts` asks it instead of building a `Load`.
    custom: object = None


def _connection_load(ld, a: str, b: str) -> list:
    """One load at a TL/NT connection point as series element(s) between
    nodes ``a`` and ``b``. A fixed complex z goes in as the 2x2 admittance of
    a series element, y = 1/z; a series RLC is one `TwoPort`; a PARALLEL RLC
    is its R, L and C as separate `TwoPort`s between the same two nodes.
    Their admittances add, 1/R + 1/(jwL) + jwC, which is exactly the
    parallel element sitting in series with the path. An absent element
    (NEC's zero) is left out, which for a parallel load is an open."""
    if ld.z is not None:
        y = 1.0 / ld.z
        return [_net.Admittance(ports=(a, b), y=((y, -y), (-y, y)))]
    if not ld.parallel:
        return [_net.TwoPort(a=a, b=b, r=ld.r, l=ld.l, c=ld.c)]
    out = []
    if ld.r is not None:
        out.append(_net.TwoPort(a=a, b=b, r=ld.r))
    if ld.l is not None:
        out.append(_net.TwoPort(a=a, b=b, l=ld.l))
    if ld.c is not None:
        out.append(_net.TwoPort(a=a, b=b, c=ld.c))
    return out


@dataclass(frozen=True)
class NecTL:
    """One translated TL card (``network=True``), resolved onto its two
    segments. ``z0`` is positive — a negative card z0 (NEC's crossed line)
    becomes ``transposed=True``, matching the ``network.TL`` convention.
    ``length`` is resolved: the card's length, or the straight-line distance
    between the segment midpoints when the card says 0 (NEC semantics).
    ``shunt_r_*`` carry conductance-only end admittances as 1/G resistances;
    a reactive end (susceptance ≠ 0, issue #423) is kept as a complex
    ``shunt_y_*`` and stamped as a fixed 1-port ``Admittance`` instead — see
    ``_end_shunt``.

    ``virtual_a`` / ``virtual_b`` mark an end that lands on a virtualized
    remote TL-anchor wire (issue #427): that segment carries no geometry, so
    ``network()`` terminates the line on a ``PortVirtual`` circuit node
    instead of a ``PortOnWire``, and the anchor wire is dropped from
    ``wire_tuples()``. A virtual end's full complex end admittance is kept in
    ``shunt_y_a`` / ``shunt_y_b`` and stamped as a 1-port ``Admittance`` on the
    virtual node (the shorted-stub variant); a zero ``shunt_y`` leaves the node
    an ideal open (the open-stub variant).
    The ``shunt_r_*`` / ``shunt_y_*`` fields are mutually exclusive per end:
    a real end uses ``shunt_r``, a virtual end uses ``shunt_y``.

    ``edge_a`` / ``edge_b`` are 0 for NEC-2's connection at the centre of the
    named segment. On a NEC-5 deck they are 1 or 2, the END of that segment
    the line attaches to: NEC-5 addresses a network connection by knot, as it
    does a source (AK#1579)."""

    wire_a: int
    seg_a: int
    wire_b: int
    seg_b: int
    z0: float
    length: float
    transposed: bool
    shunt_r_a: float | None
    shunt_r_b: float | None
    virtual_a: bool = False
    virtual_b: bool = False
    shunt_y_a: complex | None = None
    shunt_y_b: complex | None = None
    at_a: float | None = None  # 4nec2 percentage positions, as on NecFeed
    at_b: float | None = None
    edge_a: int = 0  # NEC-5 knot ends (AK#1579), as on NecFeed/NecLoad
    edge_b: int = 0


@dataclass(frozen=True)
class NecNT:
    """One translated NT card (``network=True``).

    All-real Y matrix: decomposed into its exact resistive pi — a series
    resistance between the ports (from −Y12) plus a shunt resistance at each
    port (Y11+Y12, Y22+Y12); real Y-parameters are frequency-independent so the
    pi is exact at every frequency. ``series_r`` / ``shunt_r_*`` carry it and
    ``y`` is ``None``.

    Y matrix with susceptance anywhere: no resistive pi exists, so the full 2×2
    complex short-circuit admittance is kept in ``y`` (issue #416) and the
    resistive-pi fields are ``None``. ``network()`` emits it as a general
    ``Admittance`` branch. ``None`` pi legs are absent elements.

    All-real RANK-1 Y (AK#1681): an ideal transformer with a series winding
    resistance, carried as ``xfmr_n`` / ``xfmr_r`` in `network.Transformer`'s
    own terms (a:b turns ratio, resistance referred to side a), plus
    ``shunt_r_b`` for whatever conductance the printed digits leave over
    (``None`` when the ratio prints exactly); ``series_r``, ``shunt_r_a`` and
    ``y`` are ``None`` — see `_rank_one_transformer`.

    ``edge_a`` / ``edge_b`` carry the NEC-5 knot end, as on ``NecTL``
    (AK#1579)."""

    wire_a: int
    seg_a: int
    wire_b: int
    seg_b: int
    series_r: float | None = None
    shunt_r_a: float | None = None
    shunt_r_b: float | None = None
    y: tuple[tuple[complex, complex], tuple[complex, complex]] | None = None
    xfmr_n: float | None = None
    xfmr_r: float | None = None
    at_a: float | None = None  # 4nec2 percentage positions, as on NecFeed
    at_b: float | None = None
    edge_a: int = 0  # NEC-5 knot ends (AK#1579), as on NecFeed/NecLoad
    edge_b: int = 0
    # AK#1958: a two-port no NT card can spell at every frequency (an EZNEC
    # L network or line), carried in place of this card's values by an
    # importer that wrote the card as a placeholder for its two sites. It has
    # ``between(a, b)`` returning ``(branches, extra ports)``; `_network_parts`
    # asks it instead, and `fixed_frequency_nts` does not count the card.
    custom: object = None


@dataclass(frozen=True)
class NecDeck:
    """A parsed NEC deck: final wire list, resolved feeds, and the run
    configuration the deck asked for (kept for reporting, not applied)."""

    wires: tuple[NecWire, ...]
    feeds: tuple[NecFeed, ...]
    freq_mhz: tuple[float, float] | None  # FR card sweep range (lo, hi)
    ground: bool  # deck requested a ground plane (GE flag or GN card)
    comments: tuple[str, ...]  # CM card text
    ignored: tuple[str, ...]  # run-config card mnemonics seen but not applied
    # network=True translation results (all empty in the default mode):
    loads: tuple[NecLoad, ...] = ()
    # The ground the deck MODELS, in the CLI's `--ground` shape (AK#1432):
    # None = free space (GE 0 and no GN, or GN -1), "pec" = a perfect ground
    # (GN 1, or GE 1 with no GN — NEC's default), ("finite", eps_r, sigma)
    # for GN 2 and ("finite-fast", eps_r, sigma) for a NEC-2 deck's GN 0 (a
    # NEC-5 deck's GN 0 is Sommerfeld, so "finite"), the card's own medium
    # either way. ("mininec", eps_r, sigma) is EZNEC's MININEC-type ground
    # (AK#1655): a NEC-5 deck's bare GD, NEC-2's GN 1 + a GD cliff at 0, or
    # 4nec2's GN 3. `ground_method` names the
    # finite model the deck asked for: "sommerfeld" (GN 2), "fast" (GN 0,
    # the reflection-coefficient approximation) or "mininec"; None otherwise.
    # The folder route seeds the app's ground switch from these; the CLI's
    # `@file` route uses them when `--ground` is not given.
    ground_spec: object = None
    ground_method: str | None = None
    # The card(s) the ground came from ("GN 0" / "GN 2" / "GD" / "GN 1 + GD"
    # / "GN 3"), None without one.
    ground_card: str | None = None
    # The deck shows NEC-5's dialect: the GN card's NOFILE sentinel, or an EX
    # source at a segment END (#824). NEC-2 has neither. It decides what GN 0
    # means: NEC-5 has no reflection-coefficient ground, so its GN 0 is the
    # full Sommerfeld solution.
    nec5_dialect: bool = False
    # Which dialect the deck was READ in and why (the app's import note says
    # so, `dialect_note`): "nec2", "nec4" or "nec5"; the reason is the first
    # tell ("EZNEC's stamp on line 1 says NEC-5 format", "the GN card on line
    # 9 ends in NOFILE", ...), "no NEC-4 or NEC-5 marker found", or "chosen by
    # the reader" when parse_nec's `dialect` overrode detection. `dialect_detected`
    # / `dialect_detected_reason` are what detection alone reads, so an
    # override can say what it overrode; `dialect_chosen` is the override.
    dialect: str = "nec2"
    dialect_reason: str = "no NEC-4 or NEC-5 marker found"
    dialect_detected: str | None = "nec2"  # None: detection refuses it
    dialect_detected_reason: str = "no NEC-4 or NEC-5 marker found"
    dialect_chosen: str | None = None
    # A NEC-4 deck's GN tabulated-ground file name, not read (the ground is
    # computed from the card's own medium; the file is NEC-4's cache).
    ground_file: str | None = None
    tls: tuple[NecTL, ...] = ()
    nts: tuple[NecNT, ...] = ()
    conductivity: float | None = None  # whole-structure LD 5, S/m
    # Ranged LD 5 (issue #388): (wire index, S/m) for every wire an LD 5
    # card covers in full. Baked into wire_tuples(specs=True) specs.
    wire_conductivity: tuple[tuple[int, float], ...] = ()
    # LD 7 wire insulation (issue #447, 4nec2 dialect): (wire index,
    # (jacket outer radius m, jacket relative permittivity)) for every
    # wire an LD 7 card covers in full — a whole-structure card covers
    # them all. Baked into wire_tuples(specs=True) specs. An LD 2 a'+L'
    # jacket pair (issue #1591) also lands here, through
    # engines._nec_wire.jacket_from_equivalent_radius: the (radius, eps_r)
    # reported is one member of the electrically-equivalent family that
    # inductance implies, not a measurement of the physical jacket.
    wire_insulation: tuple[tuple[int, tuple[float, float]], ...] = ()
    # A jacket's dielectric loss tangent (AK#2035): (wire index, tan δ) for
    # a wire in wire_insulation whose jacket is lossy. No NEC card carries
    # one, so only the .ez and SimNEC readers set it.
    wire_insulation_loss_tangent: tuple[tuple[int, float], ...] = ()
    # The conductor radius an LD 2 jacket-pair inversion (issue #1591)
    # recovered for a wire whose GW card carries the fattened equivalent
    # radius a' instead: (wire index, true conductor radius m). Overrides
    # that wire's GW radius in wire_tuples(specs=True) specs — every other
    # wire's WireSpec radius is still its GW radius unchanged.
    wire_conductor_radius: tuple[tuple[int, float], ...] = ()
    # The wires the deck's `PASSES_THROUGH_CARD` cards name by GW tag (wire
    # indices): each may pass through other wires without joining them.
    # Baked into wire_tuples(specs=True) specs as `WireSpec.passes_through`,
    # so a wire the importer cuts carries it on every piece.
    wire_passes_through: frozenset[int] = frozenset()
    # (mnemonic, reason) per card instance that network mode still could not
    # translate — skipped_note() prefers these over the generic descriptions.
    ignored_detail: tuple[tuple[str, str], ...] = ()
    network_mode: bool = False  # parsed with network=True
    # Deck asked for NEC's extended thin-wire kernel (EK card, #414). Applied
    # by the PyNEC engine (`extended_thin_wire_kernel=True`) so fat-wire
    # decks compare kernel-for-kernel against nec2c; momwire's kernels are
    # its own formulation, so this is reference fidelity, not a momwire knob.
    # Deck-level: True if any EK card other than `EK -1` (off) appears, in a
    # deck read as NEC-2. A NEC-4 or NEC-5 reading ignores the card
    # (`ek_card_ignored`): NEC-4.2 prints that EK has no effect, and NEC-5
    # has no such card. Those two readings take the extended kernel by
    # default instead (`extended_kernel_by_dialect`, AK#1891).
    extended_kernel: bool = False
    # An EK card a NEC-4 or NEC-5 reading ignored; `dialect_note` says so.
    ek_card_ignored: bool = False
    # Wire indices (into ``wires``) whose geometry was replaced by virtual
    # circuit nodes. They are dropped from wire_tuples() and every port on
    # them is a PortVirtual in network(). Empty unless parsed with
    # network=True and virtualize_anchors=True. Two idioms land here:
    # issue #427's remote TL anchor (a 1-segment wire parked ≫λ away,
    # referenced only as a TL far-end termination) and AK#1577's EZNEC
    # virtual wire, which is the subset named below.
    virtual_anchors: frozenset[int] = frozenset()
    # The AK#1577 subset of ``virtual_anchors``: EZNEC's virtual wire, whose
    # every referenced SEGMENT is one circuit node — so one wire can carry
    # several, and a source on one of them is a drive on that node rather
    # than a feed on geometry (`_virtual_segment_wires`).
    virtual_segment_wires: frozenset[int] = frozenset()
    # The idiom's LD 4 open-circuit pins (AK#1577), as
    # ``(wire index, segment, impedance)``: the card EZNEC writes on every
    # virtual segment it uses, to stop that segment carrying antenna current.
    # Virtualizing the wire is what actually removes the segment, so the pin
    # survives only as what it leaves behind — a 1-port ``Admittance`` of
    # 1/Z on the node, the same ideal open ``_end_shunt`` gives a #427
    # shorted stub. Keeping it matters: a virtual node held by nothing else
    # (EZNEC spells a parallel load as an NT whose far half is all zeros) is
    # a singular row without it.
    virtual_pins: tuple[tuple[int, int, complex], ...] = ()
    # AK#2205: (wire index, knot, cards) for each NEC-5 knot several EX cards
    # drive, read as ONE source of their summed voltage, as NEC-5 reads them.
    summed_knot_sources: tuple[tuple[int, int, int], ...] = ()
    # AK#1579: (wire index, knot) for every NEC-5 network end whose knot is a
    # LONE wire end. NEC-5 connects there; the port model cannot, so the end
    # stays on the segment the card names. Counted rather than routed through
    # `ignored`, for the same reason the symmetry drop below is: the card IS
    # modelled, just not at the node NEC-5 puts it on.
    net_ends_demoted: tuple[tuple[int, int], ...] = ()
    # GX/GR symmetry (issue #946): the cell size in segments while the
    # symmetry is still live at GE (None when a later GW collapsed it, the
    # common case), and how many LD segments NEC discarded because they
    # addressed an image rather than the cell. Reported, not refused — the
    # discard IS the deck's physics under NEC.
    symmetry_cell: int | None = None
    symmetry_dropped_loads: int = 0
    # AK#2029: (run number, card location) for every EX card after the first
    # run's, which the deck solves as further cases of the same structure (a
    # SimNEC fieldSensing deck re-drives its feed and probe in turn). Only
    # the first run's sources are modelled; these are reported, not ports.
    later_run_ex: tuple[tuple[int, str], ...] = ()
    # antennaknobs#1460: False when the deck's GE card is NEGATIVE (`GE -1`),
    # which NEC reads as the ground plane WITHOUT the ground-contact current
    # expansion. Every engine here serves the interpolated (`GE 1`) contact,
    # so a free end standing in the plane is refused wherever an engine
    # applies a ground (`ge_minus_one_contact_refusal`).
    ground_contact_interpolates: bool = True
    # AK#1679: wire indices whose segment count the FILE fixed (SimNEC's
    # `$GW_<tag>.JamSegments(N)`, through `resegmented`). Every attachment on
    # one keeps its exact position, the middle included, so the engines keep
    # the count as written: no parity bump, and a port that is not on a site
    # of that count splits the wire at the port (AK#1511) rather than moving.
    pinned_wires: frozenset[int] = frozenset()
    # The FR card's grid (AK#1682), for the app's sweep: ``("lin", step MHz)``
    # for a linear FR, ``("log", total points)`` for a multiplicative one --
    # the card's own NFRQ, which the log grid hits exactly.
    # None for a single-frequency FR or no FR at all -- ``freq_mhz`` is then a
    # point, not a range, and there is no grid to honour.
    freq_grid: tuple[str, float] | None = None

    def free_plane_ends(self) -> tuple[tuple[int, str], ...]:
        """Every wire end standing in the ground plane (z = 0) that is NOT a
        crossing junction, as ``(wire index, "p1" | "p2")`` (antennaknobs#1460).

        The same definition as momwire's deck reader (momwire#1052,
        `deck/_nec2.py::_crossing_junction_at`), so the two readers agree deck
        for deck. In the plane means |z| within `_NEC_SMIN` of the end's
        segment length (nec2c's `conect` rule). A crossing junction is an
        in-plane node where some wire with an end there continues ABOVE the
        plane and another continues BELOW it, with ends coinciding within the
        larger of the two wires' tolerances. A buried wire that only reaches up
        to the plane is a free end.
        """

        def tol(w):
            return _NEC_SMIN * math.dist(w.p1, w.p2) / max(int(w.n_seg), 1)

        out = []
        for i, w in enumerate(self.wires):
            t = tol(w)
            for name, end in (("p1", w.p1), ("p2", w.p2)):
                if abs(float(end[2])) > t:
                    continue
                above = below = False
                for v in self.wires:
                    tv = max(t, tol(v))
                    for e, other in ((v.p1, v.p2), (v.p2, v.p1)):
                        if all(
                            abs(float(e[k]) - float(end[k])) <= tv for k in range(3)
                        ):
                            z = float(other[2])
                            if z > tv:
                                above = True
                            elif z < -tv:
                                below = True
                if not (above and below):
                    out.append((i, name))
        return tuple(out)

    def wires_reaching_ground(self) -> tuple[int, ...]:
        """The tags of the wires with an end at or below z = 0, in deck order
        (AK#2126). An end in the plane is ground contact; an end below it is a
        buried or crossing run. The reflection-coefficient ground solves
        neither: its image weight is a specular-ray coefficient, with no ray at
        zero clearance and no lower medium to put a wire in.

        In the plane is z within 1e-6 of the wire's own length: momwire's
        `ground_touch_tol`, taken on the wire rather than on the polyline it
        joins, so never looser than the solver's test. A deck this calls clear
        and the solver calls touching keeps its ground and meets the refusal.
        """
        tags = [
            w.tag
            for w in self.wires
            if min(float(w.p1[2]), float(w.p2[2])) <= 1e-6 * math.dist(w.p1, w.p2)
        ]
        return tuple(dict.fromkeys(tags))

    def refined(self, r: int) -> NecDeck:
        """The same deck with every wire's segment count multiplied by ``r``.

        This is the refinement path for an imported deck (U2 of
        docs/plan-buried-scope-closure.md): a Builder refines through its own
        mesh knobs, but a deck's only mesh is its GW counts, so a ladder over a
        deck needs this. Every segment is divided, the source region included.
        A ladder that holds the fed segment fixed converges in the far mesh
        alone, which is how momwire#1027 read a numerical difference as a
        physical one.

        ``r`` must be ODD. An old segment's centre is then the centre of its
        middle piece, and an old knot is still a knot. So a centre gap stays a
        centre gap and a knot source stays a knot source at every rung. An even
        ``r`` would turn a centre feed into a knot feed, which is a change of
        port, not a refinement (antennaknobs#1456).

        References move with the mesh: a centre attachment (feed, lumped load,
        NEC-2 TL/NT end) goes to the middle piece of its old segment, and a
        knot (a knot source, a NEC-5 knot load or TL/NT end) keeps its knot.
        A lumped load stays ONE element. Per-wire
        materials are per-wire and do not move. A virtualized wire (a #427 TL
        anchor, an AK#1577 EZNEC virtual wire) has no mesh to refine and keeps
        its segments, so the nodes its ports name stay where they were.
        """
        if not isinstance(r, int) or r < 1 or r % 2 == 0:
            raise ValueError(
                f"refinement factor must be an odd positive integer, got {r!r}"
            )
        if r == 1:
            return self
        anchors = self.virtual_anchors

        def at(wire: int, seg: int, edge: int) -> int:
            """The refined segment that names the same place: a centre goes to
            its middle piece, a knot (end 1 or end 2 of its segment) to the
            same knot. Every attachment kind goes through here. A NEC-5 TL/NT
            end is a knot like a load (AK#1579); sent to its segment's middle
            piece it moved by up to half an old segment per rung, so the rungs
            of a ladder were different decks."""
            if wire in anchors:
                return seg
            if edge == 1:
                return (seg - 1) * r + 1
            if edge == 2:
                return seg * r
            return (seg - 1) * r + (r + 1) // 2

        def link(t):
            return replace(
                t,
                seg_a=at(t.wire_a, t.seg_a, t.edge_a),
                seg_b=at(t.wire_b, t.seg_b, t.edge_b),
            )

        return replace(
            self,
            wires=tuple(
                w if i in anchors else replace(w, n_seg=w.n_seg * r)
                for i, w in enumerate(self.wires)
            ),
            feeds=tuple(replace(f, seg=at(f.wire, f.seg, f.edge)) for f in self.feeds),
            loads=tuple(
                replace(ld, seg=at(ld.wire, ld.seg, ld.edge)) for ld in self.loads
            ),
            tls=tuple(link(t) for t in self.tls),
            nts=tuple(link(t) for t in self.nts),
            symmetry_cell=None
            if self.symmetry_cell is None
            else self.symmetry_cell * r,
        )

    def resegmented(self, counts: dict[int, int]) -> NecDeck:
        """The same deck with the wires in ``counts`` (wire index -> segment
        count) meshed with exactly those counts and PINNED there (AK#1679,
        SimNEC's ``JamSegments``): recorded in ``pinned_wires``, so no engine
        bumps the count to its parity.

        Unlike `refined`, the new count need not be a multiple of the old one,
        so an attachment cannot keep its segment NUMBER: it keeps its PLACE.
        A centre attachment (feed, load, TL/NT end) is carried as the exact
        position ``at`` its old segment centre had — the field a 4nec2
        percentage uses (AK#1496) — so the network path places it where the
        deck put it and each engine meshes around it as for any positioned
        port: whole when the position is a site of the count, split at the
        port when it is not (AK#1511). A wire whose count does not change is
        pinned the same way. A knot attachment (a NEC-5 end field) must land
        on a knot of the new mesh.

        Refused, by name: a count below 1, a virtualized wire (it has no
        mesh), a knot that falls between new knots, a GX/GR symmetry cell (its
        size is counted in segments), and a count that changes which wires
        connect (a wire another wire joins mid-way must keep a knot there).
        """
        counts = {int(wi): int(n) for wi, n in counts.items()}
        if not counts:
            return self
        for wi, n in counts.items():
            tag = self.wires[wi].tag
            if n < 1:
                raise ValueError(f"wire tag {tag}: segment count must be >= 1, got {n}")
            if wi in self.virtual_anchors:
                raise ValueError(
                    f"wire tag {tag} is a virtual circuit node here, not "
                    "geometry, so it has no segments to set"
                )
        if self.symmetry_cell is not None and any(
            n != self.wires[wi].n_seg for wi, n in counts.items()
        ):
            raise ValueError(
                "the deck's GX/GR symmetry cell is counted in segments; "
                "re-meshing one wire would break it"
            )

        def place(wire, seg, edge, at):
            """(seg, edge, at) of one attachment on the re-meshed wire."""
            if wire not in counts:
                return seg, edge, at
            old, new = self.wires[wire].n_seg, counts[wire]
            if not edge:
                pos = at if at is not None else (seg - 0.5) / old
                return min(new, int(pos * new) + 1), 0, pos
            k = _knot_of(seg, edge) * new / old
            if abs(k - round(k)) > 1e-9:
                raise ValueError(
                    f"wire tag {self.wires[wire].tag}: an attachment at knot "
                    f"{_knot_of(seg, edge)} of {old} falls between the knots "
                    f"of {new} segments"
                )
            k = round(k)
            return (1, 1, None) if k == 0 else (k, 2, None)

        def feed(f):
            seg, edge, at = place(f.wire, f.seg, f.edge, f.at)
            return replace(f, seg=seg, edge=edge, at=at)

        def load(ld):
            seg, edge, at = place(ld.wire, ld.seg, ld.edge, ld.at)
            return replace(ld, seg=seg, edge=edge, at=at)

        def link(t):
            sa, ea, aa = place(t.wire_a, t.seg_a, t.edge_a, t.at_a)
            sb, eb, ab = place(t.wire_b, t.seg_b, t.edge_b, t.at_b)
            return replace(
                t, seg_a=sa, edge_a=ea, at_a=aa, seg_b=sb, edge_b=eb, at_b=ab
            )

        out = replace(
            self,
            wires=tuple(
                replace(w, n_seg=counts[i]) if i in counts else w
                for i, w in enumerate(self.wires)
            ),
            feeds=tuple(feed(f) for f in self.feeds),
            loads=tuple(load(ld) for ld in self.loads),
            tls=tuple(link(t) for t in self.tls),
            nts=tuple(link(t) for t in self.nts),
            pinned_wires=self.pinned_wires | frozenset(counts),
        )
        # The electrical graph must not move: every interior junction of a
        # re-meshed wire lands on one of its new knots, and no new knot
        # meets another wire where no old one did.
        want = {}
        for wi, cuts in self._junction_cuts.items():
            if wi in counts:
                scaled = {k * counts[wi] / self.wires[wi].n_seg for k in cuts}
                want[wi] = frozenset(round(k) for k in scaled)
                if any(abs(k - round(k)) > 1e-9 for k in scaled):
                    want[wi] = None
            else:
                want[wi] = cuts
        if want != out._junction_cuts:
            raise ValueError(
                "re-meshing changes which wires connect: a wire another wire "
                "joins mid-way must keep a knot at that joint"
            )
        return out

    def virtual_anchor_tags(self) -> tuple[int, ...]:
        """The NEC tags of the wires whose geometry was replaced by virtual
        circuit nodes, in wire order — for honest benchmark/UI labeling.
        Both idioms: issue #427's TL anchors and AK#1577's EZNEC virtual
        wires."""
        return tuple(self.wires[i].tag for i in sorted(self.virtual_anchors))

    def dominant_radius(self) -> float:
        """The deck's wire radius, length-weighted where wires differ.

        ``build_wires()`` tuples carry no radius — the engines take one
        radius for the whole antenna via ``build_wire_material()`` — so a
        deck with mixed radii is approximated by the radius that makes up
        the greatest total wire length. Feed this to
        ``WireSpec(radius=...)`` so the import keeps the deck's reactance
        (the engines' 0.5 mm idealization is far off a typical 4-10 mm
        Yagi element).
        """
        length_by_radius: dict[float, float] = {}
        for w in self.wires:
            ln = math.dist(w.p1, w.p2)
            length_by_radius[w.radius] = length_by_radius.get(w.radius, 0.0) + ln
        return max(length_by_radius.items(), key=lambda kv: kv[1])[0]

    @property
    def extended_kernel_by_dialect(self) -> bool:
        """Whether this reading solves with the extended kernel by default
        (AK#1891): NEC-4's single thin-wire model is equivalent to NEC-3's
        extended one, and NEC-5's kernel behaves as EK-on, so a deck read as
        either is solved EK-on unless the user's switch says otherwise. A
        NEC-2 reading keeps the card's word (`extended_kernel`)."""
        return self.dialect in ("nec4", "nec5")

    @property
    def untagged(self) -> bool:
        """Whether nothing in the deck says its dialect, either way (AK#2397):
        detection read it as NEC-2 for want of any marker, and the reader did
        not choose. A keyed ``dialect=nec2`` is a marker, so such a deck is
        not untagged; EZNEC's NEC-2 stamp leaves no reason behind, and
        `nec5_offer` reads the text for it."""
        return (
            self.dialect_chosen is None
            and self.dialect_detected == "nec2"
            and self.dialect_detected_reason == _NO_MARKER
        )

    def dialect_note(self) -> str:
        """One sentence saying which dialect the deck was read in and why,
        e.g. "Read as NEC-5 (sources and loads at segment ends): EZNEC's stamp
        on line 1 says NEC-5 format." The file designs put it first in
        ``ui_params["notes"]``: half a segment is what the two readings put
        between a source and where its author meant it."""
        where = {
            "nec2": "sources and loads at segment centres",
            "nec4": "sources and loads at segment centres",
            "nec5": "sources and loads at segment ends",
        }
        head = f"Read as {_DIALECT_WORD[self.dialect]} ({where[self.dialect]})"
        tail = (
            f" The GN card's ground table file {self.ground_file} is not read; "
            "the ground is computed from the GN card."
            if self.ground_file
            else ""
        )
        if self.ek_card_ignored:
            tail += (
                " NEC-4 ignores EK; the extended kernel is used where the solver serves it."
                if self.dialect == "nec4"
                else " NEC-5 has no EK card; the extended kernel is used where the solver serves it."
            )
        if self.dialect == "nec2" and self.ground_card == "GN 3":
            tail += (
                " Its GN 3 is read as 4nec2's MININEC ground; read the deck as "
                "NEC-4 for NEC-4's GN 3, the Sommerfeld ground."
            )
        if self.dialect_chosen is None:
            return f"{head}: {self.dialect_reason}.{tail}"
        if self.dialect_detected is None:
            return (
                f"{head}, as chosen; detection refuses it "
                f"({self.dialect_detected_reason}).{tail}"
            )
        auto = _DIALECT_WORD[self.dialect_detected]
        return (
            f"{head}, as chosen; detection reads it as {auto} "
            f"({self.dialect_detected_reason}).{tail}"
        )

    def skipped_note(self) -> str | None:
        """One human-readable sentence naming the run configuration the deck
        asked for that the app decides itself: the ``ignored`` cards with
        their descriptions, plus the deck's ground request (which can come
        from the GE flag alone, with no GN card). Deck-backed design stubs
        put this under ``ui_params["notes"]`` so the web UI can tell the
        user why readouts may differ from the deck's published numbers.
        None when the deck carries nothing the app overrides.
        """
        parts = []
        # GN is not listed: the app seeds its ground switch from the deck's
        # GE/GN (AK#1432) and the `@file` route applies it, so calling it "not
        # applied" contradicted the ground panel beside it (AC6LA, 2026-09-13).
        shown = tuple(m for m in self.ignored if m != "GN")
        if shown:
            why: dict[str, list[str]] = {}
            for m, reason in self.ignored_detail:
                if reason not in why.setdefault(m, []):
                    why[m].append(reason)

            def describe(m: str) -> str:
                if m in why:
                    return f"{m} ({'; '.join(why[m])})"
                if m in _IGNORED_CARDS:
                    return f"{m} ({_IGNORED_CARDS[m]})"
                return m

            cards = ", ".join(describe(m) for m in shown)
            parts.append(f"deck cards not applied: {cards}")
        anchors = self.virtual_anchors - self.virtual_segment_wires
        if anchors:
            tags = ", ".join(str(self.wires[i].tag) for i in sorted(anchors))
            n = len(anchors)
            parts.append(
                f"{n} remote TL-anchor wire{'s' if n > 1 else ''} "
                f"(tag{'s' if n > 1 else ''} {tags}) modeled as ideal virtual "
                f"terminations"
            )
        for wi, knot, count in self.summed_knot_sources:
            parts.append(
                f"{count} EX cards on knot {knot} of wire {self.wires[wi].tag} "
                "read as one source of their summed voltage, as NEC-5 reads them"
            )
        if self.virtual_segment_wires:
            # AK#1577: say both halves of what was translated — the wire that
            # stopped being geometry, and the pins that stopped being loads —
            # because both are things the deck says and the solve does not.
            tags = ", ".join(
                str(self.wires[i].tag) for i in sorted(self.virtual_segment_wires)
            )
            n = len(self.virtual_segment_wires)
            # A gyrator drive (AK#1595) leaves no node behind: the phantom and
            # the NT collapse into a forced current on the segment they drive,
            # so the count here would otherwise name nodes the solve never sees.
            net_ports, _b, _s, collapsed = self._network_parts()
            gyr = len(collapsed)
            on_virtual = [
                pname
                for (wi, _seg), pname in self._port_plan.items()
                if wi in self.virtual_segment_wires and pname not in collapsed
            ]
            # AK#1880: a node only a one-port NT's all-zero half lands on is
            # left out of the circuit (`_unheld_virtual_nodes`), so it is not
            # one the solve carries either.
            nodes = sum(1 for p in on_virtual if p in net_ports)
            unheld = len(on_virtual) - nodes
            became = []
            if nodes:
                became.append(f"{nodes} virtual circuit node{'s' if nodes > 1 else ''}")
            if unheld:
                became.append(
                    f"{unheld} unconnected NT end{'s' if unheld > 1 else ''} "
                    "(EZNEC's parallel-connected loads: Y12 = Y22 = 0)"
                )
            if gyr:
                became.append(
                    f"{gyr} NT-gyrator current source{'s' if gyr > 1 else ''} "
                    f"forced on the segment{'s' if gyr > 1 else ''} "
                    f"{'they' if gyr > 1 else 'it'} drive{'' if gyr > 1 else 's'}"
                )
            part = (
                f"{n} EZNEC virtual wire{'s' if n > 1 else ''} "
                f"(tag{'s' if n > 1 else ''} {tags}) imported as "
                + " and ".join(became)
            )
            # A pin on a collapsed node went with it — the forced current is
            # the whole of what that node became — so only the survivors are
            # opens the solve still carries.
            k = sum(
                1
                for (wi, seg, _z) in self.virtual_pins
                if self._port_plan.get((wi, seg)) not in collapsed
            )
            if k:
                part += (
                    f", with {k} LD 4 open-circuit pin{'s' if k > 1 else ''} "
                    "kept as the idiom's ideal open rather than applied as "
                    f"{'loads' if k > 1 else 'a load'}"
                )
            parts.append(part)
        if self.net_ends_demoted:
            n = len(self.net_ends_demoted)
            where = ", ".join(
                f"wire {i + 1} knot {k}" for i, k in self.net_ends_demoted
            )
            parts.append(
                f"{n} NEC-5 network connection{'s' if n > 1 else ''} moved "
                f"from the knot the card names to the centre of that segment "
                f"({where}) — the impedance is for the MOVED connection, so "
                "treat it as approximate. Either two network ports meet at "
                "one junction (which we carry one node gap for), or the node "
                "is a lone conductor end away from ground, which has no "
                "through-current path to host a port in (NEC-5 refuses that "
                "deck too)"
            )
        if self.later_run_ex:
            runs = 1 + len({r for r, _ in self.later_run_ex})
            n = len(self.later_run_ex)
            parts.append(
                f"the deck excites the structure in {runs} runs, and only the "
                f"first run's sources are modelled: the {n} EX card"
                f"{'s' if n > 1 else ''} after its first XQ, RP or NE "
                f"{'are' if n > 1 else 'is'} a later case of the same "
                "structure, not a further source"
            )
        if self.symmetry_dropped_loads:
            n = self.symmetry_dropped_loads
            parts.append(
                f"{n} load segment{'s' if n > 1 else ''} addressed a GX/GR "
                "image rather than the symmetry cell, which NEC discards"
            )
        if not parts:
            return None
        body = "; ".join(parts)
        return (
            body[0].upper() + body[1:] + " — the app's own settings are used instead."
        )

    def fixed_frequency_nts(self) -> tuple[int, ...]:
        """1-based card numbers of the ``NT`` cards that hold at ONE
        frequency only (AK#1681): those with susceptance anywhere.

        An ``NT`` is a constant 2×2 admittance. All-real, that is a resistive
        network or a transformer, and it holds at every frequency. With
        susceptance it is a frequency-dependent circuit — a line, an L
        network, a parallel load — that the deck's writer evaluated at one
        frequency and froze: EZNEC writes every such network this way, at the
        deck's ``FR`` frequency. The pure gyrator (zero diagonal, ``Y12 = jB``)
        is the one reactive shape left out: it is the current-source idiom
        (AK#1595), whose transfer is the fixed ``B`` by construction."""
        out = []
        for k, nt in enumerate(self.nts, 1):
            if nt.y is None or nt.custom is not None:
                # A custom two-port (AK#1958) is evaluated at each frequency.
                continue
            (y11, y12), (_y21, y22) = nt.y
            if not (y11 or y22 or y12.real):
                continue  # the gyrator
            out.append(k)
        return tuple(out)

    def held_lines(self) -> tuple[str, ...]:
        """The lossy lines an importer held at the model frequency because the
        reader chose it (an ``.ez``'s ``line_loss="held"``, AK#1973), by
        label: as tied to one frequency as `fixed_frequency_nts`' cards."""
        return tuple(
            x.custom.label
            for x in (*self.nts, *self.loads)
            if getattr(x.custom, "held", False)
        )

    def nt_frequency_mhz(self) -> float | None:
        """The frequency the deck's fixed-frequency ``NT`` cards and
        `held_lines` hold at: the
        ``FR`` card's, when it names one frequency. None with neither,
        no ``FR`` card, or an ``FR`` sweep (whose networks hold at one of its
        frequencies, and the deck does not say which)."""
        if self.freq_mhz is None or not (
            self.fixed_frequency_nts() or self.held_lines()
        ):
            return None
        lo, hi = self.freq_mhz
        return float(lo) if lo == hi else None

    def fixed_frequency_note(self) -> str | None:
        """The import note for `fixed_frequency_nts` (AK#1681), or None."""
        cards = self.fixed_frequency_nts()
        if not cards:
            return None
        n = len(cards)
        names = ", ".join(f"#{k}" for k in cards)
        f = self.nt_frequency_mhz()
        if f is not None:
            at = f"{f:g} MHz, the deck's FR frequency"
            off = f"away from {f:g} MHz"
        elif self.freq_mhz is not None:
            lo, hi = self.freq_mhz
            at = f"one frequency of the deck's FR sweep ({lo:g}–{hi:g} MHz)"
            off = "at any other frequency"
        else:
            at = "one frequency the deck does not state (it has no FR card)"
            off = "at any other frequency"
        return (
            f"NT card{'s' if n > 1 else ''} {names} "
            f"{'are fixed admittances' if n > 1 else 'is a fixed admittance'} "
            f"(a line, L network or load, evaluated once) written for {at}: "
            f"the solve applies {'them' if n > 1 else 'it'} unchanged at every "
            f"frequency, so impedances and sweeps {off} do not model "
            f"{'those networks' if n > 1 else 'that network'}."
        )

    def fixed_frequency_advisory(self, freqs_mhz) -> dict | None:
        """The solve-response advisory for `fixed_frequency_nts` (AK#1681):
        a note when any of ``freqs_mhz`` is not the frequency the cards hold
        at, None when every one is (or the deck has no such cards). With no
        single stated frequency every solve is suspect, so it always fires.
        `held_lines` get the same note in their own words."""
        cards = self.fixed_frequency_nts()
        lines = self.held_lines()
        if not cards and not lines:
            return None
        f = self.nt_frequency_mhz()
        freqs = [float(x) for x in freqs_mhz]
        if f is not None and all(abs(x - f) <= 1e-9 * f for x in freqs):
            return None
        n = len(cards)
        names = ", ".join(f"#{k}" for k in cards)
        if f is not None:
            where = (
                f"at {freqs[0]:g} MHz"
                if len(freqs) == 1
                else f"over {min(freqs):g}–{max(freqs):g} MHz"
            )
            held = f"{f:g} MHz"
        else:
            where = "here"
            held = "one frequency the deck does not state"
        if not cards:
            many = len(lines) > 1
            return {
                "category": FIXED_FREQUENCY_NT_CATEGORY,
                "text": (
                    f"The file's lossy line{'s' if many else ''} "
                    f"({'; '.join(lines)}) {'are' if many else 'is'} held at "
                    f"{held}, as chosen, and this solve runs {where}, so the "
                    f"result does not model {'them' if many else 'it'} away from "
                    f"{held}. Choose loss ∝ √f to follow frequency (AK#1973)."
                ),
            }
        return {
            "category": FIXED_FREQUENCY_NT_CATEGORY,
            "text": (
                f"The deck's NT card{'s' if n > 1 else ''} {names} "
                f"{'are' if n > 1 else 'is'} fixed admittance"
                f"{'s' if n > 1 else ''} written for {held}, and this solve "
                f"runs {where}: {'they are' if n > 1 else 'it is'} applied "
                "unchanged, so the result does not model "
                f"{'those networks' if n > 1 else 'that network'} away from "
                f"{held} (AK#1681)."
            ),
        }

    @cached_property
    def _net_ends(self) -> tuple[tuple[str, int, int, int], ...]:
        """(port name, wire index, 1-based segment, end) for every TL and NT
        end, in the order the names are minted. One sequence so the four
        plans below agree on which name a connection point carries, whether
        it is a segment (NEC-2) or a knot (NEC-5, AK#1579)."""
        out: list[tuple[str, int, int, int]] = []
        for k, tl in enumerate(self.tls, 1):
            out.append((f"tl{k}a", tl.wire_a, tl.seg_a, tl.edge_a))
            out.append((f"tl{k}b", tl.wire_b, tl.seg_b, tl.edge_b))
        for k, nt in enumerate(self.nts, 1):
            out.append((f"nt{k}a", nt.wire_a, nt.seg_a, nt.edge_a))
            out.append((f"nt{k}b", nt.wire_b, nt.seg_b, nt.edge_b))
        return tuple(out)

    def _knot_end(self, wire: int, seg: int, edge: int) -> bool:
        """Does this attachment address a KNOT that is a place on a wire? A
        virtualized wire has no places — its segment IS the circuit node, so
        the end a NEC-5 card names there is not one (AK#1577)."""
        return bool(edge) and wire not in self.virtual_anchors

    @cached_property
    def _port_plan(self) -> dict[tuple[int, int], str]:
        """(wire index, 1-based local segment) → port name, for every
        segment the network attaches to (network mode). Feeds claim names
        first — a single feed is ``"feed"``, matching the catalog
        convention — and later attachments to an already-claimed segment
        share its port: an LD on the fed segment becomes a ``Load`` and a
        ``Driven`` on one port (the Group-2 termination branch), a TL
        chain's shared element gets one port per segment however many
        lines land there."""
        plan: dict[tuple[int, int], str] = {}
        single = len(self.feeds) == 1
        for k, f in enumerate(self.feeds, 1):
            if f.edge and f.wire not in self.virtual_anchors:
                continue  # knot sources: _vertex_plan (#824) or _site_plan
            # On a virtualized wire the END the EX names is not a place: the
            # segment IS the node, so the source claims it like any other
            # attachment and shares it with the TL/NT ends that land there
            # (AK#1577).
            key = (f.wire, f.seg)
            if key in plan:
                raise ValueError(
                    f"NEC deck drives segment {f.seg} of wire {f.wire + 1} "
                    f"with more than one EX card"
                )
            # AK#1681: a source on EZNEC's virtual wire is the RIG — the far
            # end of the deck's feed system, not the antenna's feedpoint —
            # so it takes the station convention's name (`Driven(port=
            # "rig")`), and "feed" keeps meaning the antenna, as it does in
            # the SimNEC importer.
            stem = "rig" if f.wire in self.virtual_segment_wires else "feed"
            plan[key] = stem if single else f"{stem}{k}"
        for k, ld in enumerate(self.loads, 1):
            if ld.edge:
                continue  # a knot load rides its knot's port (AK#1483)
            plan.setdefault((ld.wire, ld.seg), f"load{k}")
        for pname, wi, seg, edge in self._net_ends:
            if self._knot_end(wi, seg, edge):
                continue  # a knot end: _vertex_plan or _site_plan (AK#1579)
            plan.setdefault((wi, seg), pname)
        return plan

    @cached_property
    def _attachment_positions(self) -> dict[tuple[int, int], float]:
        """(wire index, segment) -> the exact position a 4nec2 percentage gave
        an attachment there, as a fraction of the wire from end 1 (AK#1496).
        Two different positions rounding to one segment would be one port in
        two places, so that is refused by name."""
        out: dict[tuple[int, int], float] = {}

        def put(wire, seg, at):
            if at is None:
                return
            prev = out.get((wire, seg))
            if prev is not None and abs(prev - at) > 1e-12:
                raise ValueError(
                    f"wire {wire + 1}, segment {seg}: two percentage positions "
                    f"({prev * 100:g}% and {at * 100:g}%) fall on one segment; "
                    "give the wire more segments"
                )
            out[(wire, seg)] = at

        for f in self.feeds:
            if not f.edge:
                put(f.wire, f.seg, f.at)
        for ld in self.loads:
            if not ld.edge:
                put(ld.wire, ld.seg, ld.at)
        for tl in (*self.tls, *self.nts):
            put(tl.wire_a, tl.seg_a, tl.at_a)
            put(tl.wire_b, tl.seg_b, tl.at_b)
        return out

    @cached_property
    def _ground_contact_knots(self) -> frozenset[tuple[int, int]]:
        """``(wire index, knot)`` for every wire END standing ALONE in the
        ground plane — momwire's ground-contact feed (AK#1598).

        momwire sorts a NEC-5 knot address three ways, not two
        (``momwire/eznec/_serve.py``, "Three drive spellings"): a node where
        two or more wire ends meet is a junction and takes the series EMF
        ``node_gaps`` spells; a FREE wire end is refused, because a lone
        conductor end has no through-current path for a series EMF to sit in;
        and a wire end standing IN THE GROUND PLANE is neither of those — it is
        *"a delta gap at arclength 0 on the grounded piece"*, an ORDINARY feed,
        the one ``momwire/tests/test_contact_nec5_lane.py`` certifies against
        NEC-5 over five grounds and five densities.

        Only the first spelling was reaching momwire from here. Every NEC-5
        knot source went to ``PortAtVertex`` → ``node_gaps=``, so a base-fed
        vertical — EZNEC's ``EX 4,tag,-1``, the most ordinary ground-mounted
        antenna there is — died on momwire's two-member check with an internal
        ``node_gaps[0]: junction 0 has a single member``. That cost 23 of the
        76 ``EX 4`` decks in momwire's own EZNEC corpus, including the three
        (0019/0043/0044) ``_serve.py`` names as this very idiom. The knots
        named here take the positioned spelling instead (`_site_plan`, at
        arclength 0 or 1): the same delta gap momwire's lane asks for, landing
        the feed exactly where the deck put it, with no snap to disclose.

        Both halves of the condition carry weight and neither implies the
        other. The end must be ALONE — a hub where radials meet the vertical
        is a junction and keeps the series EMF — and it must be IN THE PLANE,
        because a lone end in free space or elevated above the ground is the
        row momwire refuses by design. Measured on one wire with one ``EX 4``
        and no ``LD``: on the plane, free space and elevated all failed
        identically before this, so the old reading was not about ground at
        all, and the elevated two are still refused (`_lone_end_refusal`).
        """
        if not self.network_mode or not self.ground:
            return frozenset()
        return frozenset(
            (i, knot)
            for i, knot in self._lone_wire_ends
            if self._stands_in_the_plane(i, knot)
        )

    def _stands_in_the_plane(self, wire: int, knot: int) -> bool:
        """Is this wire END in the ground plane? The same |z| ≤ tolerance rule
        `free_plane_ends` uses, so the two readings of "in the plane" agree."""
        w = self.wires[wire]
        end = w.p1 if knot == 0 else w.p2
        t = _NEC_SMIN * math.dist(w.p1, w.p2) / max(int(w.n_seg), 1)
        return abs(float(end[2])) <= t

    @cached_property
    def _lone_wire_ends(self) -> frozenset[tuple[int, int]]:
        """``(wire index, knot)`` for every wire END that no OTHER wire end
        touches — the ends with no through-current path, whatever the ground.

        Split out from `_ground_contact_knots` because the two halves refuse
        for different reasons and only one of them is fixable here: a lone end
        IN the plane is momwire's ground-contact feed, and a lone end away from
        it is the row momwire refuses by design (`_lone_end_refusal`)."""
        if not self.network_mode:
            return frozenset()

        def tol(w):
            return _NEC_SMIN * math.dist(w.p1, w.p2) / max(int(w.n_seg), 1)

        # Every authored wire end, keyed so an end is never compared to itself.
        ends = [
            (i, knot, end)
            for i, w in enumerate(self.wires)
            for knot, end in ((0, w.p1), (int(w.n_seg), w.p2))
        ]
        out = set()
        for i, knot, end in ends:
            t = tol(self.wires[i])
            shared = any(
                all(
                    abs(float(o[k]) - float(end[k])) <= max(t, tol(self.wires[j]))
                    for k in range(3)
                )
                for j, jk, o in ends
                if (j, jk) != (i, knot)
            )
            if not shared:
                out.add((i, knot))
        return frozenset(out)

    def _lone_end_refusal(self) -> str | None:
        """Why a knot source on this deck cannot be served, or None (AK#1598).

        The one row momwire genuinely refuses: a series EMF at a lone
        conductor end with no through-current path to sit in, and not standing
        in the ground plane where the ordinary contact gap would serve it.
        Raised here so the deck says what is wrong with IT, instead of letting
        momwire's internal ``node_gaps[0]: junction 0 has a single member``
        surface as the whole diagnosis."""
        for f in self.feeds:
            if not self._knot_end(f.wire, f.seg, f.edge):
                continue
            knot = _knot_of(f.seg, f.edge)
            if (f.wire, knot) not in self._lone_wire_ends:
                continue
            if (f.wire, knot) in self._ground_contact_knots:
                continue
            w = self.wires[f.wire]
            end = w.p1 if knot == 0 else w.p2
            where = "end 1" if knot == 0 else "end 2"
            if not self.ground:
                why = "the deck models free space, so there is no plane for it to stand in"
            else:
                why = f"it stands clear of the ground plane (z = {float(end[2]):g})"
            return (
                f"wire {w.tag} is driven at {where}, a FREE conductor end: no "
                "other wire meets it, so there is no through-current path for "
                f"the source to sit in, and {why}. A source at a wire end is "
                "servable only where that end stands IN the ground plane — "
                "momwire's ground-contact feed. Move the source to an interior "
                "knot or segment, join another wire at that end, or stand the "
                "wire on the plane."
            )
        return None

    @cached_property
    def _vertex_wires(self) -> frozenset[int]:
        """Wires that keep the #824 cut and the PortAtVertex spelling (AK#1469
        part B).

        A knot source at a wire END (knot 0 or n_seg), an EX 4 current source,
        and a knot source on a junction cut all need a wire end to feed, and so
        does a NEC-5 knot load at either place (AK#1483). The
        engines refuse a wire referenced by both a gap port and a vertex port,
        so every attachment on such a wire keeps today's cut spelling. Every
        other wire keeps its authored segments and carries its attachments as
        positioned ports (`_site_plan`).

        A VIRTUALIZED wire is never here, whatever its sources say (AK#1577):
        it has no ends, so a knot source on it is a drive on the node its
        segment became, claimed in `_port_plan` like any other attachment.
        """
        if not self.network_mode:
            return frozenset()
        out = set()
        contact = self._ground_contact_knots

        def needs_a_wire_end(wire: int, seg: int, edge: int) -> bool:
            knot = _knot_of(seg, edge)
            if (wire, knot) in contact:
                # A ground-contact end is served as a delta gap at arclength
                # 0 or 1, not as a series EMF, so it needs no wire end and
                # must not drag its wire into the vertex spelling (AK#1598).
                return False
            return knot in (
                0,
                self.wires[wire].n_seg,
            ) or knot in self._junction_cuts.get(wire, frozenset())

        for f in self.feeds:
            if not self._knot_end(f.wire, f.seg, f.edge):
                # A source on a virtualized wire (AK#1577) drives a circuit
                # NODE: there is no wire end for a vertex port to sit on, and
                # the end the EX names is not a place. `_port_plan` claims it
                # as an ordinary port on its segment's node instead.
                continue
            # A current source normally needs the vertex spelling too, but a
            # ground-contact end carries one perfectly well as a positioned
            # delta gap — that is what EZNEC's `EX 4,tag,-1` on a base-fed
            # vertical IS, and momwire's contact lane drives it exactly so.
            at_contact = (f.wire, _knot_of(f.seg, f.edge)) in contact
            if (f.current and not at_contact) or needs_a_wire_end(
                f.wire, f.seg, f.edge
            ):
                out.add(f.wire)
        for ld in self.loads:
            if self._knot_end(ld.wire, ld.seg, ld.edge) and needs_a_wire_end(
                ld.wire, ld.seg, ld.edge
            ):
                out.add(ld.wire)
        # A NEC-5 network end at a wire END or a junction cut needs the same
        # wire end a knot source does (AK#1579): a line landing on the OCF
        # feedpoint is the shape, and it is a PortAtVertex or it is nothing.
        crowded = self._crowded_net_knots
        for _p, wi, seg, edge in self._net_ends:
            if not self._knot_end(wi, seg, edge):
                continue
            # Two network ends on one TWO-wire node cannot both be vertex
            # ports (AK#1617); they take the positioned spelling, as serve
            # does. Where three or more wire ends meet, a positioned gap
            # cannot name the branch, and momwire carries one node gap per
            # wire end there (momwire#1300, AK#1886).
            knot = _knot_of(seg, edge)
            if (wi, knot) in crowded and self._knot_degree(wi, knot) == 2:
                continue
            if needs_a_wire_end(wi, seg, edge):
                out.add(wi)
        return frozenset(out)

    def _knot_degree(self, wi: int, knot: int) -> int:
        """How many wire ends meet at knot ``knot`` of wire ``wi`` (an
        interior knot of a crossing wire counts twice)."""
        members = self._knot_nodes.get(_node_key(_knot_point(self.wires[wi], knot)), ())
        return sum(1 if k in (0, self.wires[i].n_seg) else 2 for i, k in members)

    @cached_property
    def _crowded_net_knots(self) -> frozenset[tuple[int, int]]:
        """Every ``(wire, knot)`` network end whose PHYSICAL NODE carries more
        than one such end (AK#1617).

        A junction has two spellings — end 2 of one wire's last segment and
        end 1 of the next wire's first — and a deck may use both, as deck 0017
        does. The vertex spelling cannot host that: a `PortAtVertex` is a
        series EMF in the through-current path, momwire carries one per
        junction, and the second raises `junction N already carries a node
        gap`. These knots therefore take the POSITIONED spelling instead,
        which is what `momwire.eznec.serve` uses for every network end — it
        hands the solver plain `feeds` delta gaps at arclengths with
        `node_gaps=None` and no cuts, so two ports at one place are simply two
        entries and cannot collide.

        Not merged into one port: the licensed NEC-5 gives 0012 (both `3,-1`)
        and 0016 (both `2,3`) the identical 114.4700 + 21.0960j, and 0017,
        which mixes the spellings, 195.3400 - 57.4580j. They are different
        circuits, so the two ends stay two ports."""
        if not self.network_mode:
            return frozenset()
        at_place: dict[tuple, list[tuple[int, int]]] = {}
        for _p, wi, seg, edge in self._net_ends:
            if not edge or wi in self.virtual_anchors:
                continue
            knot = _knot_of(seg, edge)
            at_place.setdefault(
                _node_key(_knot_point(self.wires[wi], knot)), []
            ).append((wi, knot))
        return frozenset(
            k for ends in at_place.values() if len(set(ends)) > 1 for k in ends
        )

    @property
    def _knot_folds(self) -> dict[tuple[int, int], tuple[int, int]]:
        return self._knot_fold_plan[0]

    @cached_property
    def _knot_fold_plan(
        self,
    ) -> tuple[dict[tuple[int, int], tuple[int, int]], str | None]:
        """``(folds, refusal)``. ``folds`` maps ``(wire, knot)`` → the
        ``(wire, knot)`` whose port it shares, for every ``EX``/``LD`` knot
        address folded onto another wire's end at the same TWO-wire node
        (AK#1869, the AK side of momwire#1300).

        NEC-5 puts an object on the wire its card names. At a node where
        exactly two wire ends meet that is no choice at all: the two ends carry
        one through-current, so ``LD 4,1,10`` (end 2 of wire 1) and
        ``LD 4,2,-1`` (end 1 of wire 2) are the SAME series gap, and two loads
        named through the two wires add — measured on the licensed NEC-5, 50 Ω
        on one wire plus j100 on the other answers a single 50+j100 load to the
        printed digit. ``momwire.eznec.serve`` does the same: its
        ``_assign_columns`` gives the second address the first's column. Here
        each address used to become its own `PortAtVertex`, i.e. its own node
        gap, and momwire refuses a second gap at one junction.

        So every address at such a node maps to ONE key, and everything that
        lands on it lands on one port, where `Load`\\ s sum in series and a
        `Driven` sees the sum — the same port a single card at that address
        gets. The key is the source's when there is one, so its drive and
        current keep the reference direction its own card gave them; a load
        has no polarity, and with loads only the first card's key wins.

        Refused by name rather than folded — ``refusal`` says why, and
        `network` raises it, as it does `_lone_end_refusal` (the geometry
        still loads):

        - two ``EX`` cards on the two sides of one node — one port carries one
          drive, and the seam's sum of two EMFs has no spelling here.

        Nothing folds at a node where THREE or more wire ends meet. There NEC-5
        puts each object in its own wire's branch, one node gap per wire end,
        which momwire serves since 0.71.0 (momwire#1300); each address keeps
        its own `PortAtVertex` (AK#1886). ``TL``/``NT`` ends there take the
        vertex spelling too (`_vertex_wires`), since a positioned gap cannot
        name the branch: razor2p refuses one ("an ARCLENGTH cannot name which
        of that node's branches").

        ``TL``/``NT`` ends take part in nothing else here (AK#1880).
        At a TWO-wire node they are NOT folded: AK#1617's two positioned ports
        at one junction already are the series circuit NEC-5 solves (0017,
        195.34 - 57.458j, to the printed digit on razor2p), whereas one port
        would put the two ``NT`` shunts in parallel, which is 0016's answer.
        """
        if not self.network_mode:
            return {}, None
        at_node: dict[tuple, list[tuple[str, int, int]]] = {}
        for f in self.feeds:
            if self._knot_end(f.wire, f.seg, f.edge):
                knot = _knot_of(f.seg, f.edge)
                key = _node_key(_knot_point(self.wires[f.wire], knot))
                at_node.setdefault(key, []).append(("EX", f.wire, knot))
        for ld in self.loads:
            if self._knot_end(ld.wire, ld.seg, ld.edge):
                knot = _knot_of(ld.seg, ld.edge)
                key = _node_key(_knot_point(self.wires[ld.wire], knot))
                at_node.setdefault(key, []).append(("LD", ld.wire, knot))
        for _p, wi, seg, edge in self._net_ends:
            if self._knot_end(wi, seg, edge):
                knot = _knot_of(seg, edge)
                key = _node_key(_knot_point(self.wires[wi], knot))
                at_node.setdefault(key, []).append(("NET", wi, knot))

        def where(wi, kn):
            # The card's own NEC-5 spelling: knot 0 is ``tag,-1``, knot k > 0
            # is end 2 of segment k, ``tag,k``.
            return f"{self.wires[wi].tag},{kn if kn else -1}"

        folds: dict[tuple[int, int], tuple[int, int]] = {}
        refusal = None
        for node, items in at_node.items():
            keys = list(dict.fromkeys((wi, kn) for _c, wi, kn in items))
            if len(keys) < 2:
                continue
            members = self._knot_nodes.get(node, ())
            degree = sum(1 if k in (0, self.wires[i].n_seg) else 2 for i, k in members)

            if degree != 2:
                # NEC-5 puts each object in its own wire's branch here, one
                # node gap per wire end (momwire#1300): nothing folds, and
                # each address keeps its own `PortAtVertex` (AK#1886).
                continue
            # Network ends were collected for the refusal above only; at a
            # two-wire node they keep AK#1617's two ports (see the docstring).
            items = [it for it in items if it[0] != "NET"]
            keys = list(dict.fromkeys((wi, kn) for _c, wi, kn in items))
            if len(keys) < 2:
                continue
            driven = list(dict.fromkeys((wi, kn) for c, wi, kn in items if c == "EX"))
            if len(driven) > 1:
                refusal = refusal or (
                    f"EX cards at {' and '.join(where(*k) for k in driven)} "
                    "drive the two sides of one node; one port carries one "
                    "drive, so give the node one EX card"
                )
                continue
            canon = driven[0] if driven else keys[0]
            if any(k[0] not in self._vertex_wires for k in keys):
                continue  # not the node-gap spelling: nothing to collide
            for k in keys:
                if k != canon:
                    folds[k] = canon
        return folds, refusal

    @cached_property
    def _site_plan(self) -> dict[int, dict]:
        """wire index -> the positioned spelling of its attachments (AK#1469
        part B): ``{"pieces": [(first knot, last knot, name or None)],
        "ports": {port name: (piece name, at)}, "knots": {knot: port name}}``.

        The wire is cut only where another wire touches it (`_junction_cuts`).
        An attachment at segment k of an n-segment piece sits at
        ``(k - 1/2) / n``, and an interior voltage knot source at knot k at
        ``k / n``. The exact middle is None, so a wire whose one port sits at
        its middle imports as it always did. A piece carrying one port is named
        after it; a piece carrying several is named ``w<tag>`` (``w<tag>.<i>``
        when junction cuts split the wire). Wires in `_vertex_wires` and
        virtual anchors are absent.
        """
        if not self.network_mode:
            return {}
        single = len(self.feeds) == 1
        claims: dict[int, list[tuple[str, str, int]]] = {}
        for (wi, seg), pname in self._port_plan.items():
            if wi in self.virtual_anchors or wi in self._vertex_wires:
                continue
            claims.setdefault(wi, []).append((pname, "seg", seg))

        def claim_knot(wire, seg, edge, pname, share=True):
            if wire in self._vertex_wires or not self._knot_end(wire, seg, edge):
                # AK#1577: on a virtualized wire the segment IS the node, so
                # there is no knot to claim and no pin to turn into a load.
                return
            knot = _knot_of(seg, edge)
            items = claims.setdefault(wire, [])
            # A NEC-5 knot load (AK#1483) or network end (AK#1579) shares the
            # port of a knot another attachment already claimed.
            if share and any(kind == "knot" and idx == knot for _p, kind, idx in items):
                return
            items.append((pname, "knot", knot))

        for k, f in enumerate(self.feeds, 1):
            claim_knot(
                f.wire, f.seg, f.edge, "feed" if single else f"feed{k}", share=False
            )
        for k, ld in enumerate(self.loads, 1):
            claim_knot(ld.wire, ld.seg, ld.edge, f"load{k}")
        for pname, wi, seg, edge in self._net_ends:
            claim_knot(wi, seg, edge, pname)
        plan: dict[int, dict] = {}
        for wi, items in claims.items():
            n = self.wires[wi].n_seg
            bounds = [0, *sorted(self._junction_cuts.get(wi, frozenset())), n]
            pieces = list(pairwise(bounds))
            placed: dict = {}
            for pname, kind, idx in items:
                pos = (
                    self._attachment_positions.get((wi, idx)) if kind == "seg" else None
                )
                if pos is not None:
                    # A 4nec2 percentage: the exact point, on its junction piece.
                    x = pos * n
                    j = next((j for j, (a, b) in enumerate(pieces) if a < x < b), None)
                    if j is None:
                        raise ValueError(
                            f"wire {wi + 1}: the position {pos * 100:g}% lands "
                            "exactly where another wire joins it"
                        )
                    a, b = pieces[j]
                    at = (x - a) / (b - a)
                    if abs(at - 0.5) < 1e-9 and wi not in self.pinned_wires:
                        # The exact middle imports as it always did — except
                        # on a wire whose count the file fixed (AK#1679),
                        # where the position is what keeps the count exact.
                        at = None
                elif kind == "seg":
                    j = next(j for j, (a, b) in enumerate(pieces) if a < idx <= b)
                    a, b = pieces[j]
                    c, local = b - a, idx - a
                    at = (
                        None
                        if (c % 2 == 1 and 2 * local == c + 1)
                        else (local - 0.5) / c
                    )
                elif (wi, idx) in self._ground_contact_knots or (
                    wi,
                    idx,
                ) in self._crowded_net_knots:
                    # A ground-contact END (AK#1598) is fed AT the contact —
                    # arclength 0 on the first piece for knot 0, 1 on the last
                    # for knot n_seg. That is the point the deck names, and
                    # where momwire's own contact lane and `eznec.serve` both
                    # put it.
                    #
                    # AK#1598 shipped the first cell's CENTRE instead, and
                    # AK#1605 is that being wrong. The argument was that a
                    # segment gap is `E = V/Δ` over "the mesh cell containing
                    # s_f", so the contact and that cell's centre are ONE
                    # drive — true, and true only under
                    # `feed_model="segment"`. The default is `"point"` on both
                    # `BSplineSolver` and `SinusoidalGalerkinSolver`
                    # (momwire#654), where the drive is `E = V·δ(s − s_f)` and
                    # WHERE in the cell the point sits is the answer: measured
                    # on deck 0019, a 10-segment base-fed vertical over
                    # perfect ground, 36.5032 + 2.1899j at the contact against
                    # 36.6245 + 2.8136j at the cell centre — 29 % in X.
                    #
                    # It was also the whole of the AK-route vs `serve`-route
                    # disagreement, since serve fed the contact all along.
                    # momwire#1135 admits the endpoint that AK#1598 could not
                    # spell; without it this line refuses.
                    j = 0 if idx == 0 else len(pieces) - 1
                    at = 0.0 if idx == 0 else 1.0
                else:
                    j = next(j for j, (a, b) in enumerate(pieces) if a < idx < b)
                    a, b = pieces[j]
                    c, local = b - a, idx - a
                    at = (
                        None
                        if 2 * local == c and wi not in self.pinned_wires
                        else local / c
                    )
                placed[pname] = (j, at)
            on_piece: dict[int, list[str]] = {}
            for pname, (j, _at) in placed.items():
                on_piece.setdefault(j, []).append(pname)
            multi = len(pieces) > 1

            def piece_name(j, on_piece=on_piece, multi=multi, wi=wi):
                names = on_piece.get(j)
                if not names:
                    return None
                if len(names) == 1:
                    return names[0]
                return f"w{wi + 1}.{j + 1}" if multi else f"w{wi + 1}"

            plan[wi] = {
                "pieces": [(a, b, piece_name(j)) for j, (a, b) in enumerate(pieces)],
                "ports": {p: (piece_name(j), at) for p, (j, at) in placed.items()},
                "knots": {idx: p for p, kind, idx in items if kind == "knot"},
            }
        return plan

    def _site_port(self, wi: int, pname: str):
        """The PortOnWire for a positioned attachment (`_site_plan`). A port at
        its own piece's middle is written plainly, so it also builds on a
        momwire without the position fields (0.54.0)."""
        piece, at = self._site_plan[wi]["ports"][pname]
        if piece == pname and at is None:
            return _net.PortOnWire(pname)
        return _net.PortOnWire(pname, wire=None if piece == pname else piece, at=at)

    @cached_property
    def _vertex_claims(self) -> dict[tuple[int, int], tuple[str, bool]]:
        """(wire index, local knot 0..n_seg) → (port name, LOADS ONLY) for
        every NEC-5 edge attachment on a `_vertex_wires` wire (issue #824).
        The knot is the shared feed naming sequence with `_port_plan` (a lone
        feed is ``"feed"``).

        The second field is what `_vertex_hosting` needs: True when the only
        cards on that knot are ``LD``s. A load is a two-terminal impedance and
        does not care which way its port points; a source, a ``TL`` or an
        ``NT`` does."""
        plan: dict[tuple[int, int], str] = {}
        passive: dict[tuple[int, int], bool] = {}
        single = len(self.feeds) == 1
        folds = self._knot_folds
        for k, f in enumerate(self.feeds, 1):
            if not f.edge or f.wire not in self._vertex_wires:
                continue
            knot = _knot_of(f.seg, f.edge)
            key = folds.get((f.wire, knot), (f.wire, knot))
            if key in plan:
                raise ValueError(
                    f"NEC deck drives knot {knot} of wire {f.wire + 1} "
                    f"with more than one EX card"
                )
            plan[key] = "feed" if single else f"feed{k}"
            passive[key] = False
        for k, ld in enumerate(self.loads, 1):
            if not ld.edge or ld.wire not in self._vertex_wires:
                continue
            # A load on a source's knot shares its port (AK#1483), and so
            # does one on the other wire's end at a two-wire node (AK#1869).
            key = (ld.wire, _knot_of(ld.seg, ld.edge))
            key = folds.get(key, key)
            plan.setdefault(key, f"load{k}")
            passive.setdefault(key, True)
        # ... and so does a NEC-5 network end on that knot (AK#1579): `TL
        # 3,2,2,-1` and `EX 4,2,-1` name ONE node, which is one port here.
        for pname, wi, seg, edge in self._net_ends:
            if not edge or wi not in self._vertex_wires:
                continue
            key = (wi, _knot_of(seg, edge))
            plan.setdefault(key, pname)
            passive[key] = False
        return {key: (name, passive[key]) for key, name in plan.items()}

    def _vertex_occupancy(self, hosts) -> dict[tuple[int, int, int], tuple]:
        """(host wire, first knot, last knot) → (the claim keys riding that
        piece, whether a gap mark already owns it), for a candidate `hosts`
        assignment. A piece whose total exceeds one is the #824 collision."""
        by_wire: dict[int, list] = {}
        for key, host in hosts.items():
            by_wire.setdefault(host[0], []).append((host[1], host[2], key))
        out: dict[tuple[int, int, int], tuple] = {}
        for wi, items in by_wire.items():
            n = self.wires[wi].n_seg
            segs = {seg for (w, seg) in self._port_plan if w == wi}
            pieces = _emitted_pieces(
                n,
                self._junction_cuts.get(wi, frozenset()),
                segs,
                {(k, e) for k, e, _key in items},
            )
            for a, b in pieces:
                on = [
                    key
                    for k, e, key in items
                    if (e == "p0" and k == a) or (e == "p1" and k == b)
                ]
                out[(wi, a, b)] = (on, b - a == 1 and b in segs)
        return out

    def _vertex_candidates(self, key) -> tuple[list[tuple[int, int, str]], str]:
        """Where else a knot claim could ride, and — when nowhere — why.

        A knot claim is a node gap AT A NODE, so in principle any emitted
        piece whose authored end lands on that node could carry it. Three
        things narrow that down to "another WIRE's end at a two-arm node":

        - momwire resolves a `PortAtVertex` to "the current flowing from the
          node INTO the named wire", so at MOMWIRE's boundary the other arm
          reverses the port's reference direction: measured on an 8+8 apex
          dipole, the impedance is unchanged either way (6.1e-15 relative)
          but a `Driven` source's knot currents come back NEGATED. Since
          AK#1608 the engine signs the vertex block, so that reversal no
          longer reaches THIS boundary and a source claim would in fact
          survive a change of arm. The restriction is kept anyway, and is now
          CONSERVATIVE rather than necessary — widening it wants its own
          measurement, not a free ride on #1608. A pure-``LD`` knot was
          unchanged either way even before that (1.3e-13, assembly-order
          noise), because a two-terminal impedance has no polarity, and it
          remains the only claim allowed to move.
        - at a node of degree >= 3, WHICH arm the gap separates is part of the
          answer, exactly as NEC-5's tag/segment/end addressing says. Only a
          two-arm node has an equivalent alternative.
        - the same wire's OTHER side at an interior knot is also a two-arm
          alternative, and is deliberately not offered: that is AK#1594's
          knot-0-against-knot-1 refusal, pinned on purpose, and widening it is
          a separate decision from this one.
        """
        wi, knot = key
        _pname, passive = self._vertex_claims[key]
        if not passive:
            return [], (
                f"the claim on knot {knot} of wire {wi + 1} is a source or a "
                "TL/NT end, and only a loads-only claim has a measured "
                "equivalent on the other arm of a node"
            )
        if (wi, knot) in self._ground_contact_knots:
            return [], (
                f"knot {knot} of wire {wi + 1} stands in the ground plane, "
                "which is an arm of its own"
            )
        members = self._knot_nodes.get(_node_key(_knot_point(self.wires[wi], knot)), ())
        degree = sum(1 if k in (0, self.wires[i].n_seg) else 2 for i, k in members)
        if degree != 2:
            return [], (
                f"the node at knot {knot} of wire {wi + 1} has degree "
                f"{degree}, and which arm the gap separates is part of the "
                "answer there"
            )
        out: list[tuple[int, int, str]] = []
        blocked: list[str] = []
        for i, k in members:
            if i == wi or k not in (0, self.wires[i].n_seg):
                continue
            if i in self.virtual_anchors:
                blocked.append(f"wire {i + 1} is virtualized and is not emitted")
                continue
            if i in self._site_plan:
                # That wire is emitted with positioned gap ports on its
                # pieces, and the engines refuse one wire named by both a gap
                # port and a vertex port (`wire_catalog`, issues #579, #898).
                # Pulling it into `_vertex_wires` instead would re-spell its
                # OWN attachments, which is a bigger decision than this one.
                blocked.append(
                    f"wire {i + 1} carries positioned gap ports of its own, "
                    "and one wire cannot be named by both a gap port and a "
                    "vertex port"
                )
                continue
            out.append((i, k, "p0" if k == 0 else "p1"))
        if not out:
            return [], (
                blocked[0]
                if blocked
                else (
                    f"the other arm of the node on knot {knot} of wire "
                    f"{wi + 1} is not a wire end this spelling can name"
                )
            )
        return out, ""

    @cached_property
    def _vertex_hosting(self) -> tuple[dict, dict]:
        """``(hosts, notes)``: authored (wire, knot) → (host wire, host knot,
        "p0"|"p1"), plus, for a claim that stayed put on a contested piece,
        why it could not move (AK#1583).

        Today's host — the piece ENDING at the knot, or the wire's FIRST
        piece for knot 0 — is always assigned first, and only a claim whose
        piece is already taken ever looks further. So no deck that imports
        today moves: re-hosting can turn a refusal into an import, never the
        reverse.

        The reporting deck is EZNEC's own instrumentation idiom — a 1e-10 V
        ``EX`` ammeter beside the ``LD`` it reads. On WA7ARK's ground-rod EFHW
        that is ``EX 0,2,33,0`` (the CENTRE of segment 33) and
        ``LD 4,2,33,0`` (KNOT 33, where wire 3 begins): two different points
        that only the piece model put in conflict, because the segment's
        1-segment piece is also the piece ending at the knot. The load rides
        wire 3's ``p0`` instead, which is the same node and leaves wire 2
        carrying only its gap port.
        """
        claims = self._vertex_claims
        hosts = {key: (key[0], key[1], "p0" if key[1] == 0 else "p1") for key in claims}
        notes: dict[tuple[int, int], str] = {}
        if not claims:
            return hosts, notes

        def over(occ):
            return sum(max(0, len(on) + marked - 1) for on, marked in occ.values())

        for _pass in range(len(claims) + 1):
            occ = self._vertex_occupancy(hosts)
            crowd = over(occ)
            if not crowd:
                break
            contested = [
                key for on, marked in occ.values() if len(on) + marked > 1 for key in on
            ]
            move = None
            for key in contested:
                cands, why = self._vertex_candidates(key)
                if not cands:
                    notes.setdefault(key, why)
                    continue
                for cand in cands:
                    if over(self._vertex_occupancy({**hosts, key: cand})) < crowd:
                        move = (key, cand)
                        break
                if move:
                    break
                notes.setdefault(
                    key,
                    f"the other wire end at the node on knot {key[1]} of wire "
                    f"{key[0] + 1} is claimed too",
                )
            if move is None:
                break
            hosts[move[0]] = move[1]
            notes.pop(move[0], None)
        return hosts, notes

    @property
    def _vertex_hosts(self) -> dict[tuple[int, int], tuple[int, int, str]]:
        return self._vertex_hosting[0]

    @cached_property
    def _vertex_plan(self) -> dict[tuple[int, int], tuple[str, str]]:
        """(wire index, local knot 0..n_seg) → (port name, "p0"|"p1") for
        every NEC-5 edge source (issue #824). The end token names which
        authored end of the EMITTED wire piece hosts the claim — usually the
        piece ENDING at the knot ("p1"), with knot 0 the first piece's "p0",
        and since AK#1583 the ``p0`` of another wire's end at the same node
        when the authored host is taken (`_vertex_hosting`).

        The KEY stays the authored (wire, knot) whatever the host, because
        that is how every card that lands on the knot finds its port."""
        return {
            key: (name, self._vertex_hosts[key][2])
            for key, (name, _passive) in self._vertex_claims.items()
        }

    @cached_property
    def _knot_nodes(self) -> dict[tuple, tuple[tuple[int, int], ...]]:
        """node key → every ``(wire index, knot)`` sitting on it, over the
        wires `wire_tuples` emits. The same 1e-9 bucket `_junction_cuts`
        groups by — that is the only notion of coincidence the emitted
        geometry has, and it is not bitwise equality (see `_node_key`)."""
        out: dict[tuple, list[tuple[int, int]]] = {}
        for i, w in enumerate(self.wires):
            if i in self.virtual_anchors:
                continue
            for k in range(w.n_seg + 1):
                out.setdefault(_node_key(_knot_point(w, k)), []).append((i, k))
        return {key: tuple(v) for key, v in out.items()}

    @cached_property
    def _junction_cuts(self) -> dict[int, frozenset[int]]:
        """wire index → interior segment boundaries (1..n_seg−1) where some
        OTHER wire has a segment endpoint.

        NEC connects *segments* whose ends coincide — the grouping into GW
        wires is irrelevant to it — so a deck may run one long wire straight
        through another and rely on the crossing carrying current (the W8IO
        whip's matching straps cross the whip axis mid-wire). antennaknobs'
        engines junction wires at wire ENDS only, so ``wire_tuples()`` must
        shatter wires at these boundaries to reproduce the deck's electrical
        graph. The split is lossless: same segments, same boundaries, and
        the KCL junction at the shared node is exactly NEC's connection.
        """
        owners: dict[tuple, set[int]] = {}
        for i, w in enumerate(self.wires):
            for k in range(w.n_seg + 1):
                owners.setdefault(_node_key(_knot_point(w, k)), set()).add(i)
        cuts: dict[int, frozenset[int]] = {}
        for i, w in enumerate(self.wires):
            shared = {
                k
                for k in range(1, w.n_seg)
                if len(owners[_node_key(_knot_point(w, k))]) > 1
            }
            if shared:
                cuts[i] = frozenset(shared)
        return cuts

    def wire_tuples(self, specs: bool = False):
        """The deck as ``build_wires()`` tuples.

        Default mode: ``(p1, p2, n_seg, ex)`` with the deck's EX voltages as
        legacy ``ex`` markers. Network mode (``network=True``): every segment
        the network attaches to — feeds, loads, TL/NT connections — becomes a
        *named* wire instead, ``(p1, p2, n_seg, None, name)``, and no tuple
        carries ``ex`` (the drive comes from ``network()``'s ``Driven``
        sources).

        ``specs=True`` (issue #388) emits ``Wire`` named tuples instead,
        each carrying a per-wire ``WireSpec`` with the deck wire's OWN
        radius — no ``dominant_radius()`` compromise — its effective
        conductivity (a ranged LD 5 over the whole wire, else the deck's
        whole-structure LD 5), and its LD 7 insulation jacket when the
        deck carries one (issue #447). PyNEC honors both per wire; momwire honors
        both too since momwire#147 (complete in momwire 0.13.0 across all
        four solver bases, the H-matrix family included). With
        ``specs=True`` a ``build_wire_material()`` fallback is unnecessary
        (every wire carries its spec) — though a design may still define
        one for the weight readout of spec-less wires it adds itself.

        Any boundary another wire touches is cut, so the crossing becomes a
        wire-end junction (``_junction_cuts``: NEC connects segment ends
        regardless of wire grouping, and the engines junction wire ends only).
        In network mode that is the only cut on most wires: each attachment is
        a port positioned along its wire (`_site_plan`, AK#1469), and each
        engine chooses a count that puts the port on its grid. A wire with a
        wire-end knot source, an EX 4 current source or a knot source on a
        junction cut keeps the older spelling (`_vertex_wires`). A virtualized
        wire is not emitted at all: its segments are circuit nodes, not wire
        (issue #427, AK#1577). There, and in
        default mode, a marked segment that is not the wire's middle segment is
        isolated on its own 1-segment wire so the delta gap lands exactly where
        the deck put it, and a claimed interior knot cuts the wire. Either way
        the geometry, segmentation and electrical graph are the deck's own.
        """
        if not self.feeds:
            raise ValueError(
                "NEC deck has no voltage-source EX card — nothing drives the antenna"
            )
        # (wire index) → {segment: (ex voltage | None, port name | None)}
        marks: dict[int, dict[int, tuple[complex | None, str | None]]] = {}
        if self.network_mode:
            for (wi, seg), pname in self._port_plan.items():
                marks.setdefault(wi, {})[seg] = (None, pname)
        else:
            for f in self.feeds:
                per = marks.setdefault(f.wire, {})
                if f.seg in per:
                    raise ValueError(
                        f"NEC deck drives segment {f.seg} of wire {f.wire + 1} "
                        f"with more than one EX card"
                    )
                per[f.seg] = (f.voltage, None)

        sigma_by_wire = dict(self.wire_conductivity)
        ins_by_wire = dict(self.wire_insulation)
        tand_by_wire = dict(self.wire_insulation_loss_tangent)
        radius_by_wire = dict(self.wire_conductor_radius)

        def spec_for(i, w):
            """Per-wire spec (issue #388): the deck wire's own radius, with
            its effective conductivity baked in — a ranged LD 5 on this wire
            wins over the whole-structure one — and its LD 7 insulation
            jacket (issue #447), when one covers the wire. Baking is
            required: engines treat an explicit spec as complete (no
            field-level fallback to build_wire_material), so leaving
            conductivity None would turn a copper deck into PEC wire by
            wire. An LD 2 jacket-pair inversion (issue #1591) overrides the
            GW radius itself: that card's wire carries the fattened
            equivalent radius a' on its GW card, not the conductor radius
            WireSpec wants."""
            if not specs:
                return None
            ins = ins_by_wire.get(i)
            return _net.WireSpec(
                radius=radius_by_wire.get(i, w.radius),
                conductivity=sigma_by_wire.get(i, self.conductivity),
                insulation_radius=ins[0] if ins else None,
                insulation_eps_r=ins[1] if ins else None,
                insulation_loss_tangent=tand_by_wire.get(i) if ins else None,
                passes_through=i in self.wire_passes_through,
            )

        tups = []

        def emit(p0, p1, n, ex, pname=None, spec=None):
            if spec is not None:
                tups.append(_net.Wire(p0, p1, n, ex, pname, spec))
            elif pname:
                tups.append((p0, p1, n, ex, pname))
            else:
                tups.append((p0, p1, n, ex))

        for i, w in enumerate(self.wires):
            if i in self.virtual_anchors:
                # Not geometry: a remote TL anchor (issue #427) or EZNEC's
                # virtual wire (AK#1577). Every port on it is a PortVirtual
                # in network(), so emit nothing here.
                continue
            per = marks.get(i, {})
            cutset = self._junction_cuts.get(i, frozenset())
            # Knot sources (issue #824): wire pieces are cut at each claimed
            # interior knot, and the piece whose authored end lands ON the
            # knot carries the port name — network() then hosts a
            # PortAtVertex there. The host is usually the claim's own wire
            # and knot; AK#1583 lets a crowded-out LOAD claim ride another
            # wire's end at the same node instead (`_vertex_hosting`), which
            # is why this reads the hosts and not the authored keys. Empty
            # outside network mode (the parser refuses edge sources without
            # it).
            vper = [
                (hk, he, self._vertex_claims[key][0], key)
                for key, (hw, hk, he) in self._vertex_hosts.items()
                if hw == i
            ]
            n = w.n_seg
            spec = spec_for(i, w)
            site = self._site_plan.get(i)
            if site is not None:
                # AK#1469 part B: the wire keeps its authored segments, cut
                # only where another wire touches it, and each attachment is a
                # port at its position on its piece (`_site_plan`).
                if len(site["pieces"]) == 1:
                    emit(w.p1, w.p2, n, None, site["pieces"][0][2], spec)
                else:
                    for a, b, name in site["pieces"]:
                        # The same expression as `point()` and
                        # `_junction_cuts`, so adjoining pieces meet bitwise.
                        p_a = tuple(
                            x + (y - x) * (a / n)
                            for x, y in zip(w.p1, w.p2, strict=True)
                        )
                        p_b = tuple(
                            x + (y - x) * (b / n)
                            for x, y in zip(w.p1, w.p2, strict=True)
                        )
                        emit(p_a, p_b, b - a, None, name, spec)
                continue
            if not per and not cutset and not vper:
                emit(w.p1, w.p2, n, None, spec=spec)
                continue
            if not cutset and not vper and len(per) == 1 and n % 2 == 1:
                (seg, (ex, pname)) = next(iter(per.items()))
                if seg == (n + 1) // 2:
                    # Marked at the wire's middle segment — the engine's
                    # native attachment position; keep the wire whole.
                    emit(w.p1, w.p2, n, ex, pname, spec)
                    continue

            def point(k, w=w, n=n):
                """Endpoint after ``k`` of the wire's ``n`` segments. The same
                expression for adjoining pieces yields bitwise-equal points,
                which is how wires are recognised as connected."""
                t = k / n
                return tuple(a + (b - a) * t for a, b in zip(w.p1, w.p2, strict=True))

            # Cut at every junction boundary, around every marked segment so
            # it sits alone on a 1-segment piece, and at every claimed knot
            # (#824). `_vertex_hosting` read the same pieces to place the
            # claims, so the two cannot disagree about where they land.
            for a, b in _emitted_pieces(
                n, cutset, set(per), {(k, e) for k, e, _nm, _key in vper}
            ):
                count = b - a
                mark = per.get(b) if count == 1 else None
                # A "p1" claim rides the piece ENDING at its knot, a "p0"
                # claim the piece STARTING there.
                vclaims = [
                    (nm, key)
                    for k, e, nm, key in vper
                    if (e == "p0" and k == a) or (e == "p1" and k == b)
                ]
                if len(vclaims) > 1 or (vclaims and mark is not None):
                    notes = self._vertex_hosting[1]
                    why = list(
                        dict.fromkeys(
                            notes[key] for _nm, key in vclaims if key in notes
                        )
                    )
                    raise ValueError(
                        f"wire {i + 1}: piece between knots {a} and {b} "
                        "is claimed by more than one attachment (a knot "
                        "source needs its own wire end, #824)"
                        + (f" — and {'; and '.join(why)}" if why else "")
                    )
                if mark is not None:
                    ex, pname = mark
                    emit(point(a), point(b), 1, ex, pname, spec)
                else:
                    emit(
                        point(a),
                        point(b),
                        count,
                        None,
                        vclaims[0][0] if vclaims else None,
                        spec,
                    )
        return tups

    def network(self):
        """The deck's translated LD/TL/NT cards as a ``network.Network``,
        with ports on the named wires ``wire_tuples()`` emits and one
        ``Driven`` per EX card — ready to return from ``build_network()``.
        A deck with no translatable cards still gets its ``Driven`` feeds,
        so a network-mode stub can always define ``build_network``. Only
        available when the deck was parsed with ``network=True``."""
        ports, branches, sources, _gyr = self._network_parts()
        return _net.Network(ports=ports, branches=branches, sources=sources)

    def _network_parts(self):
        """``(ports, branches, sources, gyrators)`` — ``network()``'s pieces
        before they are sealed into a ``Network``, which is what lets
        ``skipped_note`` say which of the two an EZNEC virtual wire became
        without sealing a second one. ``gyrators`` maps each collapsed virtual
        node (AK#1595) to the real port its forced current moved to; it is
        empty for every other deck."""
        if not self.network_mode:
            raise ValueError(
                "deck was not parsed for network translation — call "
                "parse_nec/read_nec with network=True"
            )
        refusal = self._lone_end_refusal() or self._knot_fold_plan[1]
        if refusal is not None:
            raise ValueError(refusal)
        plan = self._port_plan
        # A port on a virtualized wire — a #427 TL anchor, or one of the
        # segments of an AK#1577 EZNEC virtual wire — is a pure circuit node
        # (PortVirtual), no geometry; every other port is on a real wire.
        ports = {
            pname: (
                _net.PortVirtual(pname)
                if wi in self.virtual_anchors
                else self._site_port(wi, pname)
                if wi in self._site_plan
                else _net.PortOnWire(pname)
            )
            for (wi, _seg), pname in plan.items()
        }
        # Knot sources (issue #824): the NEC-5 edge form becomes the series
        # apex feed — a PortAtVertex on the wire piece whose authored end
        # sits on the claimed knot (wire name == port name, the PortOnWire
        # convention).
        for (_wi, _knot), (pname, end) in self._vertex_plan.items():
            ports[pname] = _net.PortAtVertex(pname, end=end)
        # Knot sources positioned along their wire (AK#1469 part B).
        for wi, site in self._site_plan.items():
            for pname in site["ports"]:
                if pname not in ports:
                    ports[pname] = self._site_port(wi, pname)

        def knot_port(wire, seg, edge):
            """The port name an attachment carries — its knot's, when it
            names one (AK#1483, AK#1579), so everything landing on one knot
            lands on one port."""
            if not edge:
                return plan[(wire, seg)]
            knot = _knot_of(seg, edge)
            key = self._knot_folds.get((wire, knot), (wire, knot))
            if key in self._vertex_plan:
                return self._vertex_plan[key][0]
            return self._site_plan[wire]["knots"][knot]

        def load_port(ld):
            return knot_port(ld.wire, ld.seg, ld.edge)

        # AK#1584: the loads a line connects at. NEC composes the two as a
        # series impedance INSIDE the segment, so the line reaches the
        # antenna THROUGH the load. Our `Load` is a termination on the port,
        # which would hang in parallel with the line instead — so each of
        # these becomes a two-terminal series branch from the wire's port to
        # a fresh circuit node, and everything that named this site attaches
        # to the node rather than to the wire. `behind` is that redirection.
        #
        # EVERYTHING, sources included — that is what "in series inside the
        # segment" means: the wire's current reaches whatever is attached
        # here only THROUGH the load. Measured rather than assumed, on the
        # one corpus pair that separates the two readings: 0120/0121 are
        # 0000 plus a second `EX` at a knot that already carries a load and
        # a line. Driving the wire directly and redirecting only the line
        # leaves them at 2.01e-01 (WORSE than the 1.29e-01 of dropping the
        # load outright); redirecting the source too puts them at 4.06e-14,
        # and leaves every deck with no source at a load site untouched.
        single = len(self.feeds) == 1

        def feed_site(k, f):
            """The port a feed names, before any load redirects it."""
            if self._knot_end(f.wire, f.seg, f.edge):
                knot = _knot_of(f.seg, f.edge)
                key = self._knot_folds.get((f.wire, knot), (f.wire, knot))
                if key in self._vertex_plan:
                    return self._vertex_plan[key][0]
                return "feed" if single else f"feed{k}"
            return plan[(f.wire, f.seg)]

        fed = {feed_site(k, f) for k, f in enumerate(self.feeds, 1)}

        def is_line(ld):
            # AK#1958: an importer element that is a LINE ending here (a
            # stub), not a load: it hangs across the segment gap like any
            # TL end, in parallel with whatever else attaches.
            return ld.custom is not None and getattr(ld.custom, "line", False)

        # A custom load (AK#1958) on a fed site goes in series with the
        # source, as an LD load does: the source moves behind it.
        behind = {
            load_port(ld): f"{load_port(ld)}#ld"
            for ld in self.loads
            if not is_line(ld)
            and (ld.at_connection or (ld.custom is not None and load_port(ld) in fed))
        }
        for node in behind.values():
            ports[node] = _net.PortVirtual(node)

        def net_port(wire, seg, edge):
            if not self._knot_end(wire, seg, edge):
                name = plan[(wire, seg)]
            else:
                name = knot_port(wire, seg, edge)
            return behind.get(name, name)

        # Several loads at one connection add in series (NEC's "LOADED TWICE -
        # IMPEDANCES ADDED"): wire port -> port#ld1 -> ... -> the node the
        # lines moved to, one link per load, in card order.
        at_conn: dict[str, int] = {}
        for ld in self.loads:
            if ld.at_connection and ld.custom is None:
                at_conn[load_port(ld)] = at_conn.get(load_port(ld), 0) + 1
        connection_chain: dict[str, list] = {}
        for port, n in at_conn.items():
            nodes = [port] + [f"{port}#ld{k}" for k in range(1, n)] + [behind[port]]
            for node in nodes[1:-1]:
                ports[node] = _net.PortVirtual(node)
            connection_chain[port] = list(itertools.pairwise(nodes))

        branches: list = []
        for ld in self.loads:
            port = load_port(ld)
            if ld.custom is not None:
                # AK#1958: the importer's own element for this site. A line
                # (stub) attaches where lines attach, across the gap; a load
                # sits in series with the lines and the source that meet
                # here, as an LD load does, else terminates the gap.
                if is_line(ld):
                    made, extra = ld.custom.terminate(behind.get(port, port))
                elif port in behind:
                    made, extra = ld.custom.series(port, behind[port])
                else:
                    made, extra = ld.custom.terminate(port)
                branches.extend(made)
                ports.update(extra)
                continue
            if ld.at_connection:
                # Series, between the wire and the node the lines moved to;
                # several loads on one site in a chain, one link each, in card
                # order (`_connection_load` builds the link).
                a, b = connection_chain[port].pop(0)
                branches.extend(_connection_load(ld, a, b))
                continue
            branches.append(
                _net.Load(
                    port=port,
                    r=ld.r,
                    l=ld.l,
                    c=ld.c,
                    parallel=ld.parallel,
                    z=ld.z,
                )
            )
        for tl in self.tls:
            a = net_port(tl.wire_a, tl.seg_a, tl.edge_a)
            b = net_port(tl.wire_b, tl.seg_b, tl.edge_b)
            branches.append(
                _net.TL(a=a, b=b, z0=tl.z0, length=tl.length, transposed=tl.transposed)
            )
            if tl.shunt_r_a is not None:
                branches.append(_net.Shunt(port=a, r=tl.shunt_r_a))
            if tl.shunt_r_b is not None:
                branches.append(_net.Shunt(port=b, r=tl.shunt_r_b))
            # Virtual-anchor far-end admittance (issue #427): the full complex
            # end Y as a fixed 1-port Admittance on the virtual node. Absent
            # (None) leaves the node an ideal open — the open-stub variant.
            if tl.shunt_y_a is not None:
                branches.append(_net.Admittance(ports=(a,), y=((tl.shunt_y_a,),)))
            if tl.shunt_y_b is not None:
                branches.append(_net.Admittance(ports=(b,), y=((tl.shunt_y_b,),)))
        for wi, seg, z in self.virtual_pins:
            # AK#1577: what the idiom's LD 4 leaves behind once its segment
            # is a node — an ideal open, and the only branch holding a node
            # the deck's networks reach through an all-zero half.
            pname = plan.get((wi, seg))
            if pname is not None and z:
                branches.append(_net.Admittance(ports=(pname,), y=((1.0 / z,),)))
        for nt in self.nts:
            a = net_port(nt.wire_a, nt.seg_a, nt.edge_a)
            b = net_port(nt.wire_b, nt.seg_b, nt.edge_b)
            if nt.custom is not None:
                made, extra = nt.custom.between(a, b)
                branches.extend(made)
                ports.update(extra)
                continue
            if nt.y is not None:
                # Complex Y (susceptance present): the full 2×2 as one general
                # Admittance branch (issue #416) -- or, when one half is all
                # zero, the one-port it is. EZNEC writes a parallel-connected
                # load as Y11 only; a two-port branch would hold its dead
                # node, which `_unheld_virtual_nodes` must be free to drop
                # (AK#1880, AK#2061: the source on a virtual segment).
                (y11, y12), (y21, y22) = nt.y
                if y12 == y21 == y22 == 0:
                    branches.append(_net.Admittance(ports=(a,), y=((y11,),)))
                elif y11 == y12 == y21 == 0:
                    branches.append(_net.Admittance(ports=(b,), y=((y22,),)))
                else:
                    branches.append(_net.Admittance(ports=(a, b), y=nt.y))
                continue
            if nt.xfmr_n is not None:
                # AK#1681: the rank-1 real Y, as the transformer it is.
                branches.append(_net.Transformer(a=a, b=b, n=nt.xfmr_n, r=nt.xfmr_r))
                if nt.shunt_r_b is not None:
                    # What the printed digits leave over, so the pair is
                    # the card's Y exactly (`_rank_one_transformer`).
                    branches.append(_net.Shunt(port=b, r=nt.shunt_r_b))
                continue
            if nt.series_r is not None:
                branches.append(_net.TwoPort(a=a, b=b, r=nt.series_r))
            if nt.shunt_r_a is not None:
                branches.append(_net.Shunt(port=a, r=nt.shunt_r_a))
            if nt.shunt_r_b is not None:
                branches.append(_net.Shunt(port=b, r=nt.shunt_r_b))

        def feed_port(k, f):
            name = feed_site(k, f)
            return behind.get(name, name)

        sources = [
            _net.DrivenCurrent(port=feed_port(k, f), current=f.voltage)
            if f.current
            else _net.Driven(port=feed_port(k, f), voltage=f.voltage)
            for k, f in enumerate(self.feeds, 1)
        ]
        unheld = _unheld_virtual_nodes(ports, branches, sources)
        ports = {n: p for n, p in ports.items() if n not in unheld}
        return _collapse_gyrator_drives(ports, branches, sources)


def read_nec(
    builder, name: str, *, network: bool = False, virtualize_anchors: bool = True
) -> NecDeck:
    """``read_data`` followed by ``parse_nec`` — load a NEC card deck that
    ships next to ``builder``'s design, with the same folder confinement as
    ``read_json``. ``network=True`` translates the deck's expressible
    LD/TL/NT cards into ``deck.network()`` (see the module docstring);
    ``virtualize_anchors`` forwards to ``parse_nec`` (issue #427, AK#1577)."""
    return parse_nec(
        read_data(builder, name),
        name=name,
        network=network,
        virtualize_anchors=virtualize_anchors,
    )


# nec2c-readable plain number. Deliberately stricter than Python's float()
# (which also takes "nan", "inf" and digit underscores) and excludes Fortran
# D exponents, so anything unusual is routed through evaluation + reformat.
_PLAIN_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\Z")
# A filename field (SOMEX10.NEC, radials.vg): a stem, a dot, an alphabetic
# extension -- never a number, never a 4nec2 expression.
_FILENAME_RE = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z][A-Za-z0-9]{1,4}")


def _format_field(v: float) -> str:
    """Shortest exact decimal for a resolved card field; integral values are
    written without a decimal point so integer-read fields stay clean."""
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(v)


def _close_parens(line: str) -> str:
    """Remove whitespace (and separating commas) inside balanced parentheses,
    so a 4nec2 expression written with spaces stays one field (#1273):
    ``GM 0 0 0 0 0 (dHelix/2 - dCplLoop/2 - clSep)/1000 0 clZ/1000 1``."""
    out, depth = [], 0
    for ch in line:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        elif depth > 0 and ch in " \t,":
            continue
        out.append(ch)
    return "".join(out)


# A card's trailing comment. 4nec2's ``'`` starts one anywhere after the
# mnemonic (#418), and NEC-4 brought in ``!`` for the same thing, which NEC-5
# kept: ``GW 1 9 0 0 0 0 0 1 .001 ! Drive connection`` (AK#2021). Both run to
# the end of the line. A ``!`` in the FIRST column is not read as one: that
# line has no card in front of its comment, and it stays refused as the
# mnemonic it is not. CM/CE text is never cut here (its callers handle it
# first), so EZNEC's ``CM ! Written by ...`` stamp keeps its ``!``.
def _card_code(stripped: str) -> str:
    """``stripped`` (a non-comment card line) with its trailing ``'`` or
    ``!`` comment removed and the right edge trimmed."""
    code = stripped.split("'", 1)[0]
    bang = code.find("!", 1)
    if bang > 0:
        code = code[:bang]
    return code.rstrip()


_NUMBER_TOKEN = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eEdD][+-]?\d+)?$")


def _split_card_fields(line: str) -> list[str]:
    """Card fields, free format. Commas and whitespace separate; an expression
    inside parentheses keeps its spaces (#1273); and on a TAB-delimited 4nec2
    card an expression with spaces around its operators inside one tab field
    (``Fz + 0.24529``) is rejoined: tabs split first, a tab field then splits
    on spaces, and only a bare operator token glues its two neighbours back
    together, so a mixed tab/space deck keeps its plain numbers apart."""
    if "(" in line:
        line = _close_parens(line)
    if "\t" not in line:
        return line.replace(",", " ").split()
    out: list[str] = []
    for field in re.split(r"[\t,]+", line):
        parts = field.split()
        i = 0
        while i < len(parts):
            if parts[i] in ("+", "-", "*", "/", "^") and 0 < i < len(parts) - 1 and out:
                out[-1] = out[-1] + parts[i] + parts[i + 1]
                i += 2
                continue
            # A number followed by a unit symbol in the SAME tab field (`-68 ft`,
            # `60.7 uh`) is the juxtaposed product the SY evaluator already
            # reads (`SY X=135 ft`). Splitting it shifted every later column: a
            # sloper became a wire 68 m underground. Glued, it evaluates as one
            # value; a number followed by anything else (`4.0 #12`) stays apart.
            if (
                i + 1 < len(parts)
                and _NUMBER_TOKEN.match(parts[i])
                and parts[i + 1].lower() in _SY_UNITS
            ):
                out.append(parts[i] + parts[i + 1])
                i += 2
                continue
            out.append(parts[i])
            i += 1
    return out


# A physical line that starts with a number is not a card: NEC cards open with
# a two-letter mnemonic. Some decks wrap a card's trailing fields onto the next
# line (arrl/RHOM.NEC wraps EVERY card, the GW radius included), so such a line
# continues the card before it (#1295).
_CONTINUATION_START = frozenset("0123456789+-.")


def _logical_lines(text: str):
    """``(line number, text)`` per card, with wrapped continuation lines joined.

    A continuation joins only onto a card line: never onto a blank line, a
    ``CM``/``CE`` comment, or a line carrying a ``'`` or ``!`` comment (the joined fields
    would land after the comment and be dropped with it). The card keeps its
    FIRST line's number, so an error still points at the line the user sees the
    mnemonic on. A deck with no wrapped lines passes through unchanged (#1295).
    """
    pending = None
    for line_no, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if (
            pending is not None
            and stripped[:1] in _CONTINUATION_START
            and stripped
            and pending[1].strip()
            and pending[1].strip()[:2].upper() not in ("CM", "CE")
            and "'" not in pending[1]
            and "!" not in pending[1].strip()[1:]
        ):
            pending = (pending[0], pending[1].rstrip() + " " + stripped)
            continue
        if pending is not None:
            yield pending
        pending = (line_no, raw)
    if pending is not None:
        yield pending


def resolve_sy(
    text: str,
    *,
    name: str = "NEC deck",
    sy_overrides: Mapping[str, float] | None = None,
) -> str:
    """Resolve a 4nec2-dialect deck into plain NEC-2 card text (issue #439).

    Evaluates every ``SY`` symbol (#417, #424 grammar) in deck order and
    substitutes each card field that is not already a plain number —
    symbolic expressions, ``#nn`` AWG gauges, Fortran D exponents — with
    its numeric value, so the deck becomes readable by reference engines
    that know nothing of the dialect (vanilla nec2c). Purely lexical: no
    modelling restrictions apply, and cards ``parse_nec`` would refuse
    (SP, GF, plane-wave EX, ...) pass through with their fields resolved.

    Tolerant-tokenizer forms nec2c cannot read (#418) are normalized too:
    ``'`` comment lines and end-of-line comments are dropped, fused
    mnemonics (``GW1,8,...``) are split, and comma separators become
    spaces. ``SY`` cards are consumed, not emitted. Comment cards keep
    their leading position (a ``CE`` is inserted before the first real
    card if the deck never wrote one); glued mid-deck comments
    (``cmRP ...`` commented-out cards) are dropped. Text after ``EN`` is
    dropped. Numbers already plain are kept byte-for-byte.

    Raises ``ValueError`` (with ``name`` and the line number) on a
    malformed card mnemonic or ``SY`` definition. A card *field* that
    fails to evaluate is kept verbatim instead (filename fields on
    GN/WG/GF cards look like expressions but aren't).

    ``sy_overrides`` sets SY symbols by (case-insensitive) name, exactly as
    ``parse_nec``'s does (AK#1705): the deck with a knob moved, as plain
    NEC-2 cards.
    """
    overrides = _lower_overrides(sy_overrides)
    used: dict[str, int] = {}
    syms: dict[str, float] = {}
    out: list[str] = []
    in_comments = True
    wrote_comment = False
    for line_no, raw in _logical_lines(text):
        stripped = raw.strip()
        if not stripped:
            continue
        where = f"{name}, line {line_no}"
        if stripped.startswith("'"):
            continue
        head = stripped[:2].upper()
        if head == "CM":
            if in_comments:
                rest = stripped[2:].strip()
                out.append(f"CM {rest}" if rest else "CM")
                wrote_comment = True
            continue
        if head == "CE":
            if in_comments:
                rest = stripped[2:].strip()
                out.append(f"CE {rest}" if rest else "CE")
                in_comments = False
            continue
        stripped = _card_code(stripped)
        if not stripped:
            continue
        tokens = _split_card_fields(stripped)
        if (
            len(tokens[0]) > 2
            and tokens[0][:2].isalpha()
            and tokens[0][2] in "0123456789.+-"
        ):
            tokens = [tokens[0][:2], tokens[0][2:], *tokens[1:]]
        mnemonic = tokens[0].upper()
        if len(mnemonic) != 2 or not mnemonic.isalpha():
            raise ValueError(
                f"{where}: expected a NEC card mnemonic, got {tokens[0]!r}"
            )
        if mnemonic == "SY":
            _define_sy(stripped[2:], syms, where, overrides, used)
            continue
        if in_comments:
            if wrote_comment:
                out.append("CE")
            in_comments = False
        fields = []
        for tok in tokens[1:]:
            if _PLAIN_NUM_RE.fullmatch(tok):
                fields.append(tok)
                continue
            try:
                fields.append(_format_field(_value(tok, where, syms)))
            except ValueError:
                # Not everything lettered is an expression: GN/WG/GF cards
                # carry *filename* fields ("WG radials-vg"). Keep the token
                # verbatim — the reference engine sees the most faithful
                # text, and a genuinely undefined symbol in a numeric field
                # surfaces as that engine's own card error, not a silent
                # substitution.
                fields.append(tok)
        out.append(" ".join([mnemonic, *fields]))
        if mnemonic == "EN":
            break
    _check_sy_overrides(overrides, used, name)
    return "\n".join(out) + "\n"


def _float(token: str, where: str) -> float:
    try:
        return float(token)
    except ValueError:
        # Old Fortran decks write D exponents ("1.0D+03").
        try:
            return float(token.upper().replace("D", "E"))
        except ValueError:
            raise ValueError(f"{where}: bad number {token!r}") from None


# ---------------------------------------------------------------------------
# SY symbolic variables (4nec2 extension, issue #417)
# ---------------------------------------------------------------------------
# 4nec2's expression language is BASIC-flavored: `^` is power, trig works in
# DEGREES (the corpus is full of `sin(360*x)`), `sqr` is square root, `atn`
# arctangent (returning degrees), `int` truncates. Names are matched
# case-insensitively. Evaluation is a whitelisted ast walk — no eval().
_SY_FUNCS = {
    "sin": lambda x: math.sin(math.radians(x)),
    "cos": lambda x: math.cos(math.radians(x)),
    "tan": lambda x: math.tan(math.radians(x)),
    "atn": lambda x: math.degrees(math.atan(x)),
    "atan": lambda x: math.degrees(math.atan(x)),
    "sqr": math.sqrt,
    "sqrt": math.sqrt,
    "abs": abs,
    "int": lambda x: float(int(x)),
    "log": math.log,
    "exp": math.exp,
}
_SY_CONSTANTS = {
    "pi": math.pi,
    # 4nec2 predefined unit-scale symbols (`SY r = 1.5 * mm`): factors to
    # metres. A deck's own SY definition of the same name wins (the symbol
    # table is consulted before these constants).
    "mm": 1e-3,
    "cm": 1e-2,
    "dm": 0.1,
    "m": 1.0,
    "in": 0.0254,
    "ft": 0.3048,
    # electrical component suffixes (`SY C=36.6pF`, `SY L=0.5uH`)
    "pf": 1e-12,
    "nf": 1e-9,
    "uf": 1e-6,
    "nh": 1e-9,
    "uh": 1e-6,
    "mh": 1e-3,
}


_SY_UNITS = frozenset(
    ("mm", "cm", "dm", "m", "in", "ft", "pf", "nf", "uf", "nh", "uh", "mh")
)
_SY_MAX_LEN = 512
_SY_MAX_TOKENS = 128
_SY_MAX_DEPTH = 32
# number | identifier | operator/paren. Numbers cover 1, 2.5, 3., .5, 1e-3;
# "1..5" tokenizes as two adjacent numbers and fails in the parser.
_SY_TOKEN = re.compile(
    r"\s*(?:"
    r"(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)"
    r"|([A-Za-z_]\w*)"
    r"|([()+\-*/^%])"
    r")"
)

# Binding powers (precedence climbing). 4nec2's expression language follows
# the BASIC convention: ^ is right-associative and binds tighter than unary
# minus (-2^2 = -(2^2) = -4; Excel is the famous outlier). Unary sits
# between * and ^ so -2*3 = (-2)*3 but -2^2 = -(2^2).
_SY_BP = {
    "+": (10, 11),
    "-": (10, 11),
    "*": (20, 21),
    "/": (20, 21),
    "%": (20, 21),
    "^": (40, 39),
}
_SY_UNARY_BP = 30


def _eval_sy_expr(expr: str, syms: dict, where: str) -> float:
    """Evaluate one 4nec2 expression with a dedicated precedence-climbing
    (Pratt) parser (#424) — the grammar is exactly 4nec2's, not Python's:
    no CPython parser in the path, explicit size/depth caps, and a hard
    contract: every failure is a ValueError, every success a finite float.
    """
    text = expr.strip()

    def err(msg: str) -> ValueError:
        return ValueError(f"{where}: SY expression {expr!r}: {msg}")

    # `#14` wire-gauge shorthand inside an expression (`SY D = #12/in`,
    # #1272): substitute the radius before tokenising.
    text = re.sub(r"#(\d+)", lambda m: repr(_awg_radius(int(m.group(1)))), text)
    if not text:
        raise err("empty")
    if len(text) > _SY_MAX_LEN:
        raise err(f"longer than {_SY_MAX_LEN} characters")

    # ---- tokenize -------------------------------------------------------
    tokens: list[tuple[str, object]] = []
    pos = 0
    while pos < len(text):
        m = _SY_TOKEN.match(text, pos)
        if m is None or m.end() == m.start():
            rest = text[pos:].lstrip()
            if not rest:
                break
            raise err(f"unexpected character {rest[0]!r}")
        pos = m.end()
        num, ident, op = m.group(1), m.group(2), m.group(3)
        if num is not None:
            v = float(num)
            if not math.isfinite(v):
                raise err(f"non-finite number literal {num!r}")
            tokens.append(("num", v))
        elif ident is not None:
            tokens.append(("ident", ident.lower()))
        else:
            tokens.append(("op", op))
        if len(tokens) > _SY_MAX_TOKENS:
            raise err(f"more than {_SY_MAX_TOKENS} tokens")
    if not tokens:
        raise err("empty")

    # ---- parse + evaluate in one pass ------------------------------------
    idx = 0

    def peek():
        return tokens[idx] if idx < len(tokens) else (None, None)

    def take():
        nonlocal idx
        t = tokens[idx]
        idx += 1
        return t

    def finite(v: float, what: str) -> float:
        if not math.isfinite(v):
            raise err(f"{what} is not finite")
        return v

    def lookup(name: str) -> float:
        if name in syms:
            return syms[name]
        if name in _SY_CONSTANTS:
            return _SY_CONSTANTS[name]
        raise ValueError(f"{where}: undefined symbol {name!r}")

    def primary(depth: int) -> float:
        kind, val = peek()
        if kind == "num":
            take()
            v = float(val)
            # juxtaposed/glued unit product: `135 ft`, `61ft`, `36.6pF`
            k2, v2 = peek()
            if k2 == "ident" and v2 in _SY_UNITS:
                nxt = tokens[idx + 1] if idx + 1 < len(tokens) else (None, None)
                if nxt != ("op", "("):
                    take()
                    v *= lookup(v2)
            return v
        if kind == "ident":
            take()
            k2, _v2 = peek()
            if k2 == "op" and tokens[idx][1] == "(":
                fn = _SY_FUNCS.get(val)
                if fn is None:
                    raise err(f"unknown function {val!r}")
                take()  # (
                arg = climb(0, depth + 1)
                k3, v3 = peek()
                if (k3, v3) != ("op", ")"):
                    raise err(f"expected ')' after {val}(...)")
                take()
                try:
                    return finite(float(fn(arg)), f"{val}(...)")
                except (ArithmeticError, ValueError) as e:
                    if isinstance(e, ValueError) and str(e).startswith(where):
                        raise
                    raise err(f"{val}({arg:g}) failed: {e}") from None
            return lookup(val)
        if kind == "op" and val == "(":
            take()
            v = climb(0, depth + 1)
            k2, v2 = peek()
            if (k2, v2) != ("op", ")"):
                raise err("unbalanced parenthesis")
            take()
            return v
        if kind == "op" and val in ("-", "+"):
            take()
            v = climb(_SY_UNARY_BP, depth + 1)
            return -v if val == "-" else v
        if kind is None:
            raise err("ends unexpectedly")
        raise err(f"unexpected {val!r}")

    def apply(op: str, a: float, b: float) -> float:
        try:
            if op == "+":
                r = a + b
            elif op == "-":
                r = a - b
            elif op == "*":
                r = a * b
            elif op == "/":
                r = a / b
            elif op == "%":
                r = math.fmod(a, b)
                if b == 0.0:
                    raise ZeroDivisionError("modulo by zero")
            else:
                r = a**b
        except (ArithmeticError, ValueError) as e:
            raise err(f"'{a:g} {op} {b:g}' failed: {e}") from None
        return finite(r, f"'{a:g} {op} {b:g}'")

    def climb(min_bp: int, depth: int) -> float:
        if depth > _SY_MAX_DEPTH:
            raise err(f"nested deeper than {_SY_MAX_DEPTH}")
        lhs = primary(depth)
        while True:
            kind, val = peek()
            if kind != "op" or val not in _SY_BP:
                return lhs
            lbp, rbp = _SY_BP[val]
            if lbp < min_bp:
                return lhs
            take()
            rhs = climb(rbp, depth + 1)
            lhs = apply(val, lhs, rhs)

    result = climb(0, 0)
    if idx != len(tokens):
        raise err(f"unexpected {tokens[idx][1]!r} after a complete expression")
    return finite(float(result), "result")


def _sy_assignments(rest: str, where: str) -> list[tuple[str, str]]:
    """One SY card's ``(name, expr)`` pairs, in card order: the text after the
    mnemonic is ``name=expr[, name=expr...]['comment]``. The one place the
    card is split, so the evaluator (`_define_sy`) and the classifier
    (`classify_sy`, AK#1705) cannot disagree about what a card assigns."""
    body = rest.split("'", 1)[0].strip()  # 4nec2 trailing comment
    if not body:
        raise ValueError(f"{where}: SY card without an assignment")
    # Split on top-level commas only (function args never contain commas in
    # the 4nec2 single-argument vocabulary, but stay paren-aware anyway).
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    parts.append(body[start:])
    out = []
    for part in parts:
        if "=" not in part:
            raise ValueError(f"{where}: SY assignment {part.strip()!r} has no '='")
        name, expr = part.split("=", 1)
        name = name.strip()
        if not name.isidentifier():
            raise ValueError(f"{where}: SY name {name!r} is not a valid symbol")
        out.append((name, expr))
    return out


def _define_sy(
    rest: str,
    syms: dict,
    where: str,
    overrides: Mapping[str, float] | None = None,
    used: dict[str, int] | None = None,
) -> None:
    """Apply one SY card: ``name=expr[, name=expr...]['comment]``.

    A symbol named in ``overrides`` (lower-case keys, AK#1705) takes the
    override's value instead of its expression's; ``used`` counts how many
    assignments each override replaced, so the caller can refuse an override
    that named nothing or a symbol the deck assigns more than once."""
    for name, expr in _sy_assignments(rest, where):
        key = name.lower()
        if overrides is not None and key in overrides:
            syms[key] = float(overrides[key])
            if used is not None:
                used[key] = used.get(key, 0) + 1
            continue
        syms[key] = _eval_sy_expr(expr, syms, where)


def _lower_overrides(overrides: Mapping[str, float] | None) -> dict | None:
    """``overrides`` keyed by lower-case name (4nec2 names are
    case-insensitive), or None when there are none."""
    if not overrides:
        return None
    out: dict[str, float] = {}
    for key, v in overrides.items():
        low = key.lower()
        if low in out:
            raise ValueError(
                f"SY symbol {key!r} is overridden twice (names ignore case)"
            )
        try:
            fv = float(v)
        except (TypeError, ValueError):
            fv = math.nan
        if not math.isfinite(fv):
            raise ValueError(f"SY symbol {key!r} set to {v!r}, not a finite number")
        out[low] = fv
    return out


def _check_sy_overrides(
    overrides: Mapping[str, float] | None, used: dict[str, int], name: str
) -> None:
    """Refuse an override that replaced nothing, or replaced a symbol the deck
    assigns more than once (AK#1705): which assignment it meant is ambiguous,
    so such a symbol is never a knob."""
    for key in overrides or ():
        n = used.get(key, 0)
        if n == 0:
            raise ValueError(f"{name}: the deck defines no SY symbol {key!r}")
        if n > 1:
            raise ValueError(
                f"{name}: SY symbol {key!r} is assigned {n} times in the deck, "
                "so it cannot be set from outside"
            )


# ---------------------------------------------------------------------------
# SY symbols as knobs (AK#1705)
# ---------------------------------------------------------------------------
# The cards a file design re-evaluates on every build: its geometry, and the
# EX/LD/TL/NT/IS cards `build_network()` and the wire specs come from. FR,
# GN/GD, GE and EK are read once, when the design loads (the app's frequency
# dial and ground switch are seeded from them), and RP and the other run
# cards are not applied at all -- so a symbol that reaches only those is not
# a knob: moving it would change nothing the app solves.
_SY_REBUILT_CARDS = frozenset(
    (
        "GW",
        "GA",
        "GH",
        "CW",
        "GM",
        "GX",
        "GR",
        "GS",
        "GC",
        "EX",
        "LD",
        "TL",
        "NT",
        "IS",
    )
)
# Integer fields per card, as the readers take them with `_Card.i` (GM's ITS,
# field 9, is read as a float and rounded, the same thing).
_SY_INT_FIELDS = {
    **dict.fromkeys(("GW", "GA", "GH", "CW", "GX", "GR", "GS", "GC"), (0, 1)),
    "GM": (0, 1, 8),
    **dict.fromkeys(
        ("EX", "LD", "TL", "NT", "IS", "FR", "GN", "GE", "EK", "GD"), (0, 1, 2, 3)
    ),
}
# How a knob spells the 4nec2 unit symbol it was written with.
_SY_UNIT_LABELS = {
    "mm": "mm",
    "cm": "cm",
    "dm": "dm",
    "m": "m",
    "in": "in",
    "ft": "ft",
    "pf": "pF",
    "nf": "nF",
    "uf": "µF",
    "nh": "nH",
    "uh": "µH",
    "mh": "mH",
}


@dataclass(frozen=True)
class SySymbol:
    """One SY symbol as `classify_sy` reads it (AK#1705).

    ``kind`` is one of:

    - ``"knob"`` -- a constant: its right-hand side names no other deck
      symbol (a literal, literal arithmetic such as ``360/16``, or a literal
      times a 4nec2 unit symbol such as ``1.5*mm``), assigned once, and
      reaching a card the design rebuilds (`_SY_REBUILT_CARDS`);
    - ``"derived"`` -- its right-hand side names another deck symbol; it is
      re-evaluated from the knobs;
    - ``"redefined"`` -- assigned more than once, so fixed;
    - ``"unit"`` -- a unit selector: a right-hand side that is only a unit
      symbol (``Inp=mm``), or a constant that sets the ``GS`` scale factor
      (``Scal=1`` / ``Scal=ft``), which is how a 4nec2 deck chooses its units;
    - ``"frequency"`` -- a constant that reaches the ``FR`` card and nothing
      the design rebuilds (the app's frequency dial covers it);
    - ``"inert"`` -- a constant that reaches nothing the design rebuilds
      (unused, or read only by cards the import does not apply).

    For a knob, ``default`` is its value in knob units: the literal before
    the unit symbol when there is one (``unit`` names it, ``unit_factor``
    converts), an ``int`` when the symbol lands directly in integer card
    fields only and its value is whole (``integer``), else the evaluated
    value. A symbol a real field also reads (a length that sets a segment
    count too) is a real knob: its segment count follows it the way a
    fractional symbol's does.
    ``label`` is the SY card's trailing ``'`` comment.

    A ``.ssn``'s dcl constants are classified by the same rules
    (`simnec_import.classify_dcl`, AK#1714): there ``name`` and ``spelling``
    are the script's case-sensitive name, ``label`` the line's ``//``
    comment, and ``param_name`` the design param (``dcl_<name>``).
    """

    name: str  # lower case: 4nec2 names ignore case
    spelling: str  # as the deck first wrote it
    line: int
    expr: str
    label: str | None
    kind: str
    value: float  # the evaluated value, at the symbol's last assignment
    assignments: int
    refs: tuple[str, ...]  # deck symbols its right-hand side names
    reaches: frozenset[str]  # card mnemonics it reaches, through derived ones
    unit: str | None = None
    unit_factor: float | None = None
    default: float | int | None = None
    integer: bool = False
    # The design param, when not ``sy_<name>`` (a .ssn dcl constant).
    param_name: str | None = None
    # A knob that sets a wire's segment count by a route the design's mesh
    # does not own -- a .ssn's ``JamSegments(<expression>)`` -- and so plays
    # the density role (AK#1757).
    segment_count: bool = False
    # The range a .ssn declares for the knob (``<format>`` ``range``), in
    # knob units; None when it declares none (AK#2275).
    declared_range: tuple[float, float] | None = None

    @property
    def param(self) -> str:
        """The design param this knob is published as."""
        return self.param_name or f"sy_{self.name}"

    def symbol_value(self, knob_value) -> float:
        """The value the SY symbol takes when the knob reads ``knob_value``:
        whole for an integer knob, times the unit factor for a unit knob.
        At the knob's default this is bit for bit the deck's own value: a
        unit knob's default is the value shown in its unit, which need not
        multiply back to the value saved (a C saved as
        1.6448725733350855E-10 shows as 164.487257334 pF, 3.0e-12 off), so
        the default stands for ``value`` itself."""
        if self.integer:
            return float(int(round(float(knob_value))))
        if self.unit_factor is not None:
            if float(knob_value) == self.default:
                return float(self.value)
            return float(knob_value) * self.unit_factor
        return float(knob_value)


def _sy_tokens(expr: str) -> list[tuple[str, object]] | None:
    """``expr`` in the evaluator's own tokens (`_SY_TOKEN`, the ``#nn`` gauge
    already a number), or None where the evaluator's tokenizer would fail."""
    text = re.sub(r"#(\d+)", "0", expr.strip())
    tokens: list[tuple[str, object]] = []
    pos = 0
    while pos < len(text):
        m = _SY_TOKEN.match(text, pos)
        if m is None or m.end() == m.start():
            if not text[pos:].strip():
                break
            return None
        pos = m.end()
        num, ident, op = m.group(1), m.group(2), m.group(3)
        if num is not None:
            tokens.append(("num", float(num)))
        elif ident is not None:
            tokens.append(("ident", ident.lower()))
        else:
            tokens.append(("op", op))
    return tokens


def _sy_refs(tokens, known) -> set[str]:
    """The deck symbols a tokenized expression reads. An identifier followed
    by ``(`` is a function call; any other resolves against the deck's
    symbols first and only then against the predefined constants, exactly as
    `_eval_sy_expr`'s lookup does -- so a deck that defines ``mm`` itself
    reads its own."""
    out = set()
    for i, (kind, val) in enumerate(tokens or ()):
        if kind != "ident" or val not in known:
            continue
        if i + 1 < len(tokens) and tokens[i + 1] == ("op", "("):
            continue
        out.add(val)
    return out


def _sy_field_refs(token: str, known) -> set[str]:
    """The deck symbols one card field reads, by the rules `_value` evaluates
    it with: a plain number (Fortran D exponents included) reads none."""
    if len(token) > 1 and token.endswith("%"):
        token = token[:-1]
    if token.startswith("#"):
        m = re.match(r"#(\d+)(.*)\Z", token)
        if m is None or not m.group(2):
            return set()
        token = "0" + m.group(2)
    try:
        _float(token, "")
        return set()
    except ValueError:
        pass
    return _sy_refs(_sy_tokens(token), known)


def _sy_labels(comment: str, n: int) -> list[str | None]:
    """Labels for a card's ``n`` assignments from its trailing comment.

    The comment is the text after the card's first ``'``; a second ``'``
    inside it starts a note on the note (3elYagiGain writes
    ``SY Fr=14.05 '299.7925 ' Enter Desired Frequency in MHz.``), so the
    label is the last non-empty ``'``-separated piece. A card with several
    assignments whose label splits on commas into exactly that many pieces
    labels them one each (``SY cu=5.8e7, fe=1.39e6 'Wire loading for
    Copper, Steel``); otherwise every assignment gets the whole label."""
    pieces = [p.strip() for p in comment.split("'")]
    pieces = [p for p in pieces if p]
    if not pieces:
        return [None] * n
    label = pieces[-1]
    if n > 1:
        parts = [p.strip() for p in label.split(",")]
        if len(parts) == n and all(parts):
            return parts
    return [label] * n


def classify_sy(text: str, *, name: str = "NEC deck") -> tuple[SySymbol, ...]:
    """Every SY symbol in the deck, in definition order, classified as a knob
    or not (AK#1705; `SySymbol` states the rules).

    Reads the deck with the same line handling as `parse_nec` and
    `resolve_sy` -- logical lines, ``'`` comments, fused mnemonics, SY cards
    split by `_sy_assignments`, evaluated by `_eval_sy_expr`, stopping at
    ``EN`` / ``NX`` -- so a symbol this calls a knob is one `parse_nec`'s
    ``sy_overrides`` can set. A deck `parse_nec` refuses may raise here too.
    """
    syms: dict[str, float] = {}
    recs: dict[str, dict] = {}
    direct: dict[str, set[str]] = {}
    int_use: set[str] = set()
    # Symbols a real (non-integer) card field reads: a symbol read by both
    # kinds is a length that also sets a segment count (``lencp*8`` and
    # ``-lencp`` on one GW card) and stays a real-valued knob (AK#2295).
    real_use: set[str] = set()
    gs_scale: set[str] = set()
    for line_no, raw in _logical_lines(text):
        stripped = raw.strip()
        if not stripped or stripped.startswith("'"):
            continue
        if stripped[:2].upper() in ("CM", "CE"):
            continue
        _, _, comment = stripped.partition("'")
        code = _card_code(stripped)
        if not code:
            continue
        where = f"{name}, line {line_no}"
        tokens = _split_card_fields(code)
        if (
            len(tokens[0]) > 2
            and tokens[0][:2].isalpha()
            and tokens[0][2] in "0123456789.+-"
        ):
            tokens = [tokens[0][:2], tokens[0][2:], *tokens[1:]]
        mnemonic = tokens[0].upper()
        if mnemonic in ("EN", "NX"):
            break
        if mnemonic == "SY":
            pairs = _sy_assignments(code[2:], where)
            for (spelling, expr), label in zip(
                pairs, _sy_labels(comment, len(pairs)), strict=True
            ):
                key = spelling.lower()
                toks = _sy_tokens(expr)
                refs = _sy_refs(toks, syms)
                value = _eval_sy_expr(expr, syms, where)
                syms[key] = value
                rec = recs.get(key)
                if rec is None:
                    recs[key] = {
                        "spelling": spelling,
                        "line": line_no,
                        "expr": expr.strip(),
                        "label": label,
                        "count": 1,
                        "refs": set(refs),
                        "tokens": toks,
                        "value": value,
                    }
                else:
                    rec["count"] += 1
                    rec["refs"] |= refs
                    rec["value"] = value
            continue
        int_fields = _SY_INT_FIELDS.get(mnemonic, ())
        for k, tok in enumerate(tokens[1:]):
            for ref in _sy_field_refs(tok, syms):
                direct.setdefault(ref, set()).add(mnemonic)
                if k in int_fields:
                    int_use.add(ref)
                else:
                    real_use.add(ref)
                if mnemonic == "GS" and k == 2:
                    gs_scale.add(ref)

    dependents: dict[str, set[str]] = {}
    for key, rec in recs.items():
        for ref in rec["refs"]:
            dependents.setdefault(ref, set()).add(key)

    def reach(key: str) -> frozenset[str]:
        seen, stack, out = {key}, [key], set()
        while stack:
            k = stack.pop()
            out |= direct.get(k, set())
            for d in dependents.get(k, ()):
                if d not in seen:
                    seen.add(d)
                    stack.append(d)
        return frozenset(out)

    out = []
    for key, rec in recs.items():
        toks = rec["tokens"] or []
        reaches = reach(key)
        unit = factor = default = None
        integer = False
        if rec["count"] > 1:
            kind = "redefined"
        elif rec["refs"]:
            kind = "derived"
        elif (len(toks) == 1 and toks[0][0] == "ident" and toks[0][1] in _SY_UNITS) or (
            key in gs_scale
        ):
            kind = "unit"
        elif not reaches & _SY_REBUILT_CARDS:
            kind = "frequency" if "FR" in reaches else "inert"
        else:
            kind = "knob"
            value = rec["value"]
            shape = [t[0] for t in toks]
            if shape in (["num", "ident"], ["num", "op", "ident"]) and (
                shape == ["num", "ident"] or toks[1] == ("op", "*")
            ):
                u = toks[-1][1]
                if u in _SY_UNITS and float(toks[0][1]) * _SY_CONSTANTS[u] == value:
                    unit, factor = _SY_UNIT_LABELS[u], _SY_CONSTANTS[u]
                    default = float(toks[0][1])
            if default is None:
                integer = (
                    key in int_use and key not in real_use and float(value).is_integer()
                )
                default = int(value) if integer else float(value)
        out.append(
            SySymbol(
                name=key,
                spelling=rec["spelling"],
                line=rec["line"],
                expr=rec["expr"],
                label=rec["label"],
                kind=kind,
                value=rec["value"],
                assignments=rec["count"],
                refs=tuple(sorted(rec["refs"])),
                reaches=reaches,
                unit=unit,
                unit_factor=factor,
                default=default,
                integer=integer,
            )
        )
    return tuple(out)


def _awg_radius(gauge: int) -> float:
    """AWG gauge -> wire radius in metres."""
    return 0.5 * 0.127e-3 * 92.0 ** ((36.0 - gauge) / 39.0)


def _value(token: str, where: str, syms: dict | None) -> float:
    """A card field: a plain number, 4nec2's ``#nn`` AWG wire-gauge
    shorthand (a radius, in metres), or (when the deck defined SY symbols
    or the token contains a letter) a 4nec2 expression."""
    if token.startswith("#"):
        # AWG gauge n -> diameter 0.127 mm * 92^((36-n)/39); field is a
        # radius in metres. 4nec2 writes `#14`-style GW radius fields (#418),
        # and `#12/ft` / `#14/in` when the deck's own unit is feet or inches
        # (the radius then reads in that unit, like `.1in/ft`, #1272): the
        # tail after the gauge is an expression applied to the radius.
        m = re.match(r"#(\d+)(.*)\Z", token)
        if m is None:
            raise ValueError(f"{where}: bad wire gauge {token!r}")
        radius = _awg_radius(int(m.group(1)))
        if m.group(2):
            return _eval_sy_expr(repr(radius) + m.group(2), syms or {}, where)
        return radius
    try:
        return _float(token, where)
    except ValueError:
        if syms is not None and any(c.isalpha() or c in "()*/+-^" for c in token):
            return _eval_sy_expr(token, syms, where)
        raise


class _Card:
    """One card line: mnemonic + zero-padded numeric field access."""

    def __init__(
        self,
        mnemonic: str,
        tokens: list[str],
        where: str,
        syms: dict | None = None,
    ):
        self.mnemonic = mnemonic
        self.where = where
        # 4nec2 lets EX, LD, TL and NT give a segment as a percentage of the
        # wire's length from end 1 ("50%", AK#1496). Such a field is kept
        # here; only `percent()` reads it, and `f()` / `i()` refuse it.
        self.pct: dict[int, float] = {}
        self.vals = []
        for k, token in enumerate(tokens):
            if len(token) > 1 and token.endswith("%"):
                self.pct[k] = _value(token[:-1], where, syms)
                self.vals.append(0.0)
            else:
                self.vals.append(_value(token, where, syms))

    def f(self, k: int) -> float:
        if k in self.pct:
            raise self.error(
                f"field {k + 1} is a percentage ({self.pct[k]:g}%), which 4nec2 "
                "allows only as a position on a wire, in EX, LD, TL and NT"
            )
        return self.vals[k] if k < len(self.vals) else 0.0

    def percent(self, k: int) -> float | None:
        """The percentage in field ``k``, or None when it is a plain number."""
        return self.pct.get(k)

    def i(self, k: int) -> int:
        return int(round(self.f(k)))

    def error(self, msg: str) -> ValueError:
        return ValueError(f"{self.where}: {self.mnemonic} card: {msg}")


class GeometryLimitError(ValueError):
    """A deck is over a `GeometryLimits` bound. Still a ValueError, as it
    always was; the subclass lets the hosted server tell a cap from a
    malformed deck."""


@dataclass(frozen=True)
class GeometryLimits:
    """Upper bounds on the structure a deck may build, checked BEFORE a card
    builds it (the hosted workbench's opened decks, AC6LA, QRZ 1005128 #40).

    ``parse_nec`` has no bounds of its own: a ``GW`` holds its segment count
    as a number, but ``GA`` / ``GH`` / a ``GC`` taper expand into one wire per
    segment, and ``GM`` / ``GR`` / ``GX`` multiply the whole wire list, all in
    Python, before anything downstream could judge the size. With limits, each
    geometry card's growth is projected from its fields (SY-evaluated, so a
    symbol or a knob override is caught the same way) and refused by name
    before the card runs; the deck's totals are checked again at the end.
    ``note`` is appended to the refusal (where the limit comes from, and what
    to do instead)."""

    max_segments: int
    max_wires: int
    note: str = ""

    def check(self, n_wires: float, n_segs: float, where: str) -> None:
        over = []
        if not n_segs <= self.max_segments:
            over.append(f"{_count(n_segs)} segments (the limit is {self.max_segments})")
        if not n_wires <= self.max_wires:
            over.append(f"{_count(n_wires)} wires (the limit is {self.max_wires})")
        if over:
            raise GeometryLimitError(
                f"{where}: this deck builds {' and '.join(over)}"
                + (f"; {self.note}" if self.note else "")
            )

    def admit_card(self, mnemonic: str, card, wires) -> None:
        """Refuse ``card`` if the structure it would build is over a limit.
        Counts are read as floats, so a field of 1e300 (or an infinity an SY
        expression reaches) is compared, never turned into a list length."""
        n_w = len(wires)
        n_s = sum(w[1] for w in wires)
        add_w = add_s = 0.0
        if mnemonic == "GW":
            add_w, add_s = 1.0, card.f(1)
        elif mnemonic in ("GA", "GH", "CW"):
            add_w = add_s = card.f(1)
        elif mnemonic == "GC":
            # The parked zero-radius GW becomes one wire per segment -- as
            # many as NEC-4's GC 2 computes, when that is the form (AK#1297).
            n = float(wires[-1][1]) if wires else 1.0
            if card.i(0) == 2:
                computed = _gc_ix2_count(card, wires)
                if computed == computed:  # not NaN; `_gc` refuses NaN
                    add_s = computed - n
                    n = computed
            add_w = n - 1.0
        elif mnemonic == "GM":
            nrpt = card.f(1)
            if nrpt >= 1.0:
                i1 = _first_wire_with_tag(wires, int(card.f(8) + 0.5), card)
                block = wires[i1:]
                add_w = nrpt * len(block)
                add_s = nrpt * sum(w[1] for w in block)
        elif mnemonic == "GX":
            code = card.i(1)
            flags = sum(1 for d in (code // 100, code // 10, code) if d % 10)
            add_w, add_s = n_w * (2.0**flags - 1.0), n_s * (2.0**flags - 1.0)
        elif mnemonic == "GR":
            nop = card.f(1)
            if nop > 1.0:
                add_w, add_s = n_w * (nop - 1.0), n_s * (nop - 1.0)
        self.check(n_w + add_w, n_s + add_s, f"{card.where}: {mnemonic} card")

    def check_wires(self, wires, where: str) -> None:
        """The totals of a finished wire list (``[tag, n_seg, ...]`` lists or
        :class:`NecWire`)."""
        segs = sum(w.n_seg if isinstance(w, NecWire) else w[1] for w in wires)
        self.check(len(wires), segs, where)


def _count(x: float) -> str:
    return f"{x:.0f}" if x < 1e15 else f"{x:.3g}"


# Internal mutable wire: [tag, n_seg, [x,y,z], [x,y,z], radius].


def _gw(card, wires):
    tag, n_seg = card.i(0), card.i(1)
    if n_seg < 1:
        raise card.error(f"segment count must be >= 1, got {n_seg}")
    radius = card.f(8)
    p1 = [card.f(2), card.f(3), card.f(4)]
    p2 = [card.f(5), card.f(6), card.f(7)]
    # A zero radius is NEC's announcement that a GC continuation follows and
    # carries the taper (#1294). The wire is parked as-is; `_gc` pops it and
    # expands it, and `_no_pending_taper` refuses it if the GC never comes.
    wires.append([tag, n_seg, p1, p2, radius])


def _taper_steps(n_seg, total, rdel, rad1, rad2):
    """Per-segment (length, radius) for a GC-tapered run.

    Both progressions are GEOMETRIC, which is what nec2c produces and what
    this was derived from rather than assumed:

    * lengths -- ``L[i+1] = L[i] * rdel``, scaled so the run still spans the
      GW's own endpoints. On `ch-3/3-1a-nec2.nec` (9 segments over 0.232 m,
      rdel 0.8163265) that predicts L1 = 0.050785 and nec2c prints 0.0508.
    * radii -- geometric from ``rad1`` to ``rad2``. On `YI20_40B.NEC`
      (16 segments, .006 -> .011) the ratio is (11/6)^(1/15) = 1.041237 and
      every one of nec2c's sixteen printed radii matches.
    """
    if rdel == 1.0:
        lengths = [total / n_seg] * n_seg
    else:
        first = total * (1.0 - rdel) / (1.0 - rdel**n_seg)
        lengths = [first * rdel**i for i in range(n_seg)]
    if n_seg == 1 or rad1 == rad2:
        radii = [rad1] * n_seg
    else:
        ratio = (rad2 / rad1) ** (1.0 / (n_seg - 1))
        radii = [rad1 * ratio**i for i in range(n_seg)]
    return lengths, radii


def _wire_span(w) -> float:
    """A parked GW's length, in the expression `_gc` has always used (so an
    IX = 0 taper stays bit-identical)."""
    d = [w[3][k] - w[2][k] for k in range(3)]
    return math.sqrt(sum(c * c for c in d))


def _ratio_for_first(n_seg: int, total: float, first: float) -> float:
    """The segment-length ratio R that makes ``n_seg`` geometric segments
    starting at ``first`` span ``total``: the root of
    ``1 + R + ... + R**(n_seg - 1) = total / first``.

    R = 1 is a root of the cleared form ``first·(1 - R**n) = total·(1 - R)``
    for every deck, so the sum is solved instead: it is strictly increasing
    in R > 0, and bisection runs it to the last bit. The NEC-4.2 manual says
    only "by iteration"; NEC-4.2 prints 1.22536 for Cebik's ``3-1d-nec4``."""
    target = total / first
    if n_seg == 1 or abs(target - n_seg) <= 1e-12 * n_seg:
        return 1.0

    def span(r: float) -> float:
        # Stops once past the target: R**i overflows a float long before a
        # count NEC would build is reached.
        acc, term = 0.0, 1.0
        for _ in range(n_seg):
            acc += term
            if acc > target:
                return math.inf
            term *= r
        return acc

    lo, hi = (1.0, 2.0) if target > n_seg else (0.0, 1.0)
    while span(hi) < target:
        lo, hi = hi, 2.0 * hi
    while True:
        mid = 0.5 * (lo + hi)
        if mid in (lo, hi):
            return mid
        if span(mid) < target:
            lo = mid
        else:
            hi = mid


def _gc_ix2_count(card, wires) -> float:
    """The segment count NEC-4's ``GC 2`` computes for the parked GW (NEC-4.2
    User's Manual, GC): ``R = (L - DEL1) / (L - DEL2)`` and ``N = 1 +
    log(DEL2 / DEL1) / log R``, rounded; equal lengths give ``L / DEL1``
    (what NEC-4.2 prints for that case, where the manual's formula is 0/0).
    A float, so `GeometryLimits` judges a field like 1e-300 before anything
    is built from it. NaN when the fields cannot define a count; `_gc` says
    why."""
    if not wires:
        return math.nan
    total = _wire_span(wires[-1])
    d1, d2 = card.f(5), card.f(6)
    if not (0.0 < d1 < total and 0.0 < d2 < total):
        return math.nan
    if d1 == d2:
        n = total / d1
    else:
        n = 1.0 + math.log(d2 / d1) / math.log((total - d1) / (total - d2))
    # Fortran's NINT: half away from zero (Python's round() is half-even).
    return max(1.0, math.floor(n + 0.5))


def _gc(card, wires, *, nec45=False):
    """Tapered-wire continuation: expand the preceding zero-radius GW into a
    run of 1-segment wires with stepped radii and geometrically progressed
    lengths.

    They keep the GW's tag, so NEC's ``(tag, segment)`` addressing on EX / LD
    / TL still resolves -- `_locate_segment` accumulates across every wire
    carrying the tag, which is the same thing `_gh` relies on.

    NEC-2's GC has one form, ``GC 0 0 RDEL RAD1 RAD2``. NEC-4 and NEC-5
    (``nec45``; both User's Manuals) give I1 a meaning, ``GC IX 0 RDEL RAD1
    RAD2 DEL1 DEL2`` (AK#1297): IX = 0 is NEC-2's form, IX = 1 fixes the
    FIRST segment's length on the GW's own count, and IX = 2 fixes the first
    and last and computes the count, so the GW's NS has no effect. Both solve
    for the ratio, then lay the run out exactly as IX = 0 does. Checked
    segment by segment against NEC-4.2's printout of Cebik's ``3-1a``,
    ``3-1d``, ``3-2a-nec4`` and ``11-11`` (`test_gc_nec4_forms_1297`).
    """
    if not wires or wires[-1][4] > 0.0:
        raise card.error(
            "a GC continuation must follow a GW with zero radius, which is "
            "how NEC announces a tapered wire"
        )
    ix, ns = card.i(0), card.i(1)
    if not nec45 and (ix != 0 or ns != 0):
        if ix in (1, 2) and ns == 0:
            given = (
                "first segment's length"
                if ix == 1
                else "first and last segments' lengths"
            )
            raise card.error(
                f"GC {ix} gives the tapered wire's {given}, which is NEC-4 and "
                "NEC-5's GC (GC IX 0 RDEL RAD1 RAD2 DEL1 DEL2); NEC-2's GC has "
                "only the ratio form (GC 0 0 RDEL RAD1 RAD2) -- read the deck "
                "as NEC-4"
            )
        raise card.error(
            f"only the plain continuation form (GC 0 0 RDEL RAD1 RAD2) is "
            f"translated, got {ix} and {ns} in its integer fields"
        )
    if ix not in (0, 1, 2):
        raise card.error(
            f"IX must be 0 (a length ratio), 1 (the first segment's length) or "
            f"2 (the first and last segments' lengths), got {ix}"
        )
    rdel, rad1, rad2 = card.f(2), card.f(3), card.f(4)
    if ix == 0 and rdel <= 0.0:
        raise card.error(f"segment-length ratio must be > 0, got {rdel}")
    if rad1 <= 0.0 or rad2 <= 0.0:
        raise card.error(f"both taper radii must be > 0, got {rad1} and {rad2}")
    total = _wire_span(wires[-1])
    if total <= 0.0:
        raise card.error("the tapered wire has zero length")
    for k, field in ((5, "DEL1"), (6, "DEL2"))[:ix]:
        if not 0.0 < card.f(k) < total:
            raise card.error(
                f"{field} must be greater than zero and less than the wire's "
                f"length, {total:g} m; got {card.f(k):g}"
            )
    n_seg = int(_gc_ix2_count(card, wires)) if ix == 2 else wires[-1][1]
    if ix:
        rdel = _ratio_for_first(n_seg, total, card.f(5))
    tag, _ns, p1, p2, _zero = wires.pop()
    d = [p2[k] - p1[k] for k in range(3)]
    unit = [c / total for c in d]
    lengths, radii = _taper_steps(n_seg, total, rdel, rad1, rad2)
    at = list(p1)
    for length, radius in zip(lengths, radii, strict=True):
        nxt = [at[k] + unit[k] * length for k in range(3)]
        wires.append([tag, 1, list(at), nxt, radius])
        at = nxt


def _dropped_jacket_losses(comments) -> list[str]:
    """What a deck's `JACKET_LOSS_CARD` comments say was left out: "loss
    tangent 0.05, GW 1-4" from each (AK#1997)."""
    head = "jacket loss dropped:"  # `engines._nec_wire.JACKET_LOSS_CARD`
    return [
        text
        for c in comments
        if str(c).strip().lower().startswith(head)
        and (text := str(c).strip()[len(head) :].strip())
    ]


def passes_through_wires(comments, tags) -> frozenset[int]:
    """The indices of the wires a deck's `PASSES_THROUGH_CARD` cards name.

    ``comments`` are the deck's CM texts, ``tags`` each wire's GW tag in deck
    order. A card is ``CM antennaknobs: passes_through <tag> [<tag> ...]``
    (the words before the tags in any case, tags split on spaces or commas);
    repeated cards add to the list, and every wire carrying a named tag is
    marked (a GW repeated by GM or a GH run shares its tag). A card with no
    tag, a tag that is not a whole number, or one no GW card carries is
    refused by name, since each would otherwise drop silently and the deck
    would be refused for the crossing it meant to allow."""
    head = [w.lower() for w in PASSES_THROUGH_CARD[2:].split()]
    named: list[int] = []
    for text in comments:
        words = str(text).replace(",", " ").split()
        if [w.lower() for w in words[: len(head)]] != head:
            continue
        rest = words[len(head) :]
        if not rest:
            raise ValueError(
                f"`{PASSES_THROUGH_CARD}` names no wire: list the GW tags of the "
                "wires that may pass through others"
            )
        for word in rest:
            try:
                named.append(int(word))
            except ValueError:
                raise ValueError(
                    f"`{PASSES_THROUGH_CARD}`: {word!r} is not a GW tag (a whole "
                    "number)"
                ) from None
    have = set(tags)
    for tag in named:
        if tag not in have:
            raise ValueError(
                f"`{PASSES_THROUGH_CARD}` names GW tag {tag}, which no GW card in "
                "the deck carries"
            )
    wanted = set(named)
    return frozenset(i for i, tag in enumerate(tags) if tag in wanted)


def _snap_nec_connections(wires):
    """Snap wire ends that NEC considers connected onto exact shared
    coordinates, in place.

    NEC engines connect segments whose ends coincide within 1e-3 of a
    segment length — the grouping into GW wires is irrelevant. The exact
    rule in nec2c's ``conect()``: L1 (Manhattan) separation <= SMIN=1e-3
    times the CONNECTING segment's own length, applied per end (so a
    mixed-length pair effectively links under the larger tolerance). We
    match the L1 norm and take the per-pair MINIMUM segment length — the
    conservative intersection: never connects what any NEC build would
    leave open, at the cost of missing pairs in the narrow
    (1e-3*min, 1e-3*max) band.
    antennaknobs' engines junction wire ends on (near-)exact coordinate
    matches instead (``flat_wires_to_polylines`` quantizes at 1e-6 m,
    ``_junction_cuts`` at 1e-9 m), so a deck whose corners sit
    microscopically apart solves as a BROKEN electrical graph: current
    pinned to zero at every unmatched end. That is not a hypothetical —
    GM-rotated copies of 6-significant-digit card coordinates land ~1e-6 m
    off the endpoints they must join (the qantenna delta-loop-15m corners
    sit 1.1 um apart, and every momwire basis solved three broken
    triangles that never resonate while nec2c/nec2++/NEC-5 all connected
    them — momwire#302).

    Two passes, both endpoint moves <= the NEC tolerance (<= 0.1 % of one
    segment — far below solver noise):

      1. cluster wire ENDPOINTS under the per-pair NEC tolerance
         (union-find) and rewrite each cluster to its first member;
      2. snap remaining endpoints onto OTHER wires' interior segment
         boundaries within tolerance, computed with bitwise the same
         ``a + (b - a) * (k / n_seg)`` formula ``_junction_cuts`` and
         ``wire_tuples`` use, so the mid-wire touch is later detected as
         a cut (NEC connects a wire end running into another wire's
         segment boundary the same way).

    Gaps wider than the tolerance are left alone — NEC treats those as
    open, so deliberately gapped geometry is unaffected.
    """

    def l1(a, b):
        return sum(abs(x - y) for x, y in zip(a, b, strict=True))

    end_seg_len = []  # per endpoint (2 per wire): its wire's segment length
    pts = []  # (coordinate tuple) per endpoint, index = 2*wire + (0|1)
    for _tag, n_seg, p1, p2, _rad in wires:
        seg = math.dist(p1, p2) / n_seg
        for p in (p1, p2):
            end_seg_len.append(seg)
            pts.append(tuple(float(c) for c in p))

    max_tol = 1e-3 * max(end_seg_len)
    if max_tol <= 0.0:
        return

    def cell(p):
        return tuple(math.floor(c / max_tol) for c in p)

    def neighborhood(grid, p):
        cx, cy, cz = cell(p)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    yield from grid.get((cx + dx, cy + dy, cz + dz), ())

    # Pass 1: endpoint clusters. Union-find under the per-pair tolerance.
    grid = {}
    for k, p in enumerate(pts):
        grid.setdefault(cell(p), []).append(k)
    parent = list(range(len(pts)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for k, p in enumerate(pts):
        for j in neighborhood(grid, p):
            if j <= k:
                continue
            if l1(p, pts[j]) <= 1e-3 * min(end_seg_len[k], end_seg_len[j]):
                parent[find(j)] = find(k)

    for k in range(len(pts)):
        root = find(k)
        if root != k:
            wi, end = divmod(k, 2)
            wires[wi][2 + end] = list(pts[root])
            pts[k] = pts[root]

    # Pass 2: endpoints onto other wires' interior segment boundaries
    # (recomputed after pass 1 so moved ends shift their boundaries too).
    bgrid = {}
    boundaries = []  # (wire_idx, coordinate tuple)
    for wi, (_tag, n_seg, p1, p2, _rad) in enumerate(wires):
        for k in range(1, n_seg):
            t = k / n_seg
            b = tuple(a + (b_ - a) * t for a, b_ in zip(p1, p2, strict=True))
            bgrid.setdefault(cell(b), []).append(len(boundaries))
            boundaries.append((wi, b))

    for k, p in enumerate(pts):
        wi, end = divmod(k, 2)
        best = None
        for j in neighborhood(bgrid, p):
            bw, b = boundaries[j]
            if bw == wi or b == p:
                continue
            d = l1(p, b)
            seg_b = end_seg_len[2 * bw]
            if d <= 1e-3 * min(end_seg_len[k], seg_b) and (best is None or d < best[0]):
                best = (d, b)
        if best is not None:
            wires[wi][2 + end] = list(best[1])


def _ga(card, wires):
    """Wire arc in the XZ plane (nec2c ``arc``): ``n_seg`` 1-segment chords."""
    tag, n_seg = card.i(0), card.i(1)
    rada, ang1, ang2, radius = card.f(2), card.f(3), card.f(4), card.f(5)
    if n_seg < 1:
        raise card.error(f"segment count must be >= 1, got {n_seg}")
    if radius <= 0.0:
        raise card.error("wire radius must be > 0")
    if abs(ang2 - ang1) >= 360.00001:
        raise card.error("arc angle exceeds 360 degrees")
    ang = ang1 * _DEG
    dang = (ang2 - ang1) * _DEG / n_seg
    x1, z1 = rada * math.cos(ang), rada * math.sin(ang)
    for k in range(1, n_seg + 1):
        # Vertex k at ``start + k * step``, as momwire's reader takes it:
        # accumulating the angle drifts by ulps (AK#2457).
        a = ang + k * dang
        x2, z2 = rada * math.cos(a), rada * math.sin(a)
        wires.append([tag, 1, [x1, 0.0, z1], [x2, 0.0, z2], radius])
        x1, z1 = x2, z2


def _gh_nec45(card, wires):
    """NEC-4 and NEC-5's helix or spiral, ``GH ITG NS TURNS ZLEN HR1 HR2 WR1
    WR2 ISPX`` (both User's Manuals; AK#1296): ``n_seg`` 1-segment chords.

    The manual fixes the fields; the curve between them was measured off
    NEC-4.2's own segmentation table (Cebik's ``4-6``, ``4-6a``, ``4-9a`` and
    ``17-11-nec4``, plus Archimedes, flat and tapered-wire probes), every
    centre, length and radius to the printed digits:

    * the knots subtend equal angles, ``θ_i = 2π·TURNS·i/NS``; a negative
      TURNS winds the other way (left-handed);
    * the curve radius is ``HR1·(HR2/HR1)**(i/NS)`` for a log spiral (ISPX
      0) and ``HR1 + (HR2 - HR1)·i/NS`` for an Archimedes one (ISPX 1);
      HR2 = 0 means HR1;
    * z rises with the RADIUS, ``ZLEN·(r_i - HR1)/(HR2 - HR1)`` -- a cone --
      and with the index, ``ZLEN·i/NS``, when HR1 = HR2;
    * the wire radius steps geometrically from WR1 to WR2 over the segments,
      as a GC taper's does; WR2 = 0 means WR1.
    """
    tag, n_seg = card.i(0), card.i(1)
    turns, zlen = card.f(2), card.f(3)
    hr1, hr2 = card.f(4), card.f(5) or card.f(4)
    wr1, wr2 = card.f(6), card.f(7) or card.f(6)
    ispx = card.f(8)
    if n_seg < 1:
        raise card.error(f"segment count must be >= 1, got {n_seg}")
    if wr1 <= 0.0 or wr2 <= 0.0:
        raise card.error(f"wire radii must be > 0, got {wr1} and {wr2}")
    if ispx not in (0.0, 1.0):
        raise card.error(
            f"ISPX must be 0 (a log spiral) or 1 (an Archimedes spiral), got {ispx:g}"
        )
    if ispx == 0.0 and hr1 != hr2 and (hr1 <= 0.0 or hr2 <= 0.0):
        raise card.error(f"a log spiral needs both radii > 0, got {hr1:g} and {hr2:g}")

    def point(i):
        t = i / n_seg
        if hr1 == hr2:
            r, z = hr1, zlen * t
        else:
            r = hr1 * (hr2 / hr1) ** t if ispx == 0.0 else hr1 + (hr2 - hr1) * t
            z = zlen * (r - hr1) / (hr2 - hr1)
        th = 2.0 * math.pi * turns * t
        return [r * math.cos(th), r * math.sin(th), z]

    _lengths, radii = _taper_steps(n_seg, 1.0, 1.0, wr1, wr2)
    p = point(0)
    for i in range(1, n_seg + 1):
        q = point(i)
        if q == p:
            raise card.error(f"segment {i} of the spiral has zero length")
        wires.append([tag, 1, p, q, radii[i - 1]])
        p = q


def _gh(card, wires, *, nec45=False):
    """Helix/spiral about +Z (nec2c ``helix``): ``n_seg`` 1-segment chords.

    NEC-2's layout, ``GH ITG NS S HL A1 B1 A2 B2 RAD``. NEC-4 and NEC-5 lay
    the card out differently (`_gh_nec45`), and a deck read in either takes
    theirs."""
    if nec45:
        return _gh_nec45(card, wires)
    tag, n_seg = card.i(0), card.i(1)
    s, hl = card.f(2), card.f(3)
    a1, b1, a2, b2 = card.f(4), card.f(5), card.f(6), card.f(7)
    radius = card.f(8)
    if n_seg < 1:
        raise card.error(f"segment count must be >= 1, got {n_seg}")
    if (radius == 0.0 and len(card.vals) >= 9) or _gh_nec45_short_form(
        [card.f(k) for k in range(len(card.vals))]
    ):
        # NEC-4/5's layout puts the wire radii in F5/F6 and ISPX (0 or 1) in
        # F7, NEC-2's RAD: a NEC-4 helix read as NEC-2 has a zero radius
        # (AK#1296; Cebik's NEC-4 tutorial decks). NEC-2 cannot spell it.
        # Eight fields with NEC-4's wire radii in place is that layout with
        # ISPX left blank (AK#2125); seven is a NEC-2 card short of RAD.
        raise card.error(
            "the wire radius (NEC-2's ninth field) is zero; this is NEC-4 and "
            "NEC-5's GH layout (GH ITG NS TURNS ZLEN HR1 HR2 WR1 WR2 ISPX), "
            "where that field is ISPX and the wire radii come before it -- "
            "read the deck as NEC-4"
        )
    if radius <= 0.0:
        raise card.error("wire radius must be > 0")
    if s == 0.0 or hl == 0.0:
        raise card.error("turn spacing and helix length must be nonzero")
    zinc = abs(hl / n_seg)
    if a2 == a1 and b1 == 0.0:
        b1 = a1
    if a2 != a1 and b2 == 0.0:
        b2 = a2

    def point(z):
        if a2 == a1:
            a, b = a1, b1
        else:
            a = a1 + (a2 - a1) * z / abs(hl)
            b = b1 + (b2 - b1) * z / abs(hl)
        x = a * math.cos(2.0 * math.pi * z / s)
        y = b * math.sin(2.0 * math.pi * z / s)
        # hl < 0 winds the helix left-handed (nec2c swaps x and y).
        return [y, x, z] if hl < 0.0 else [x, y, z]

    z1 = 0.0
    for _ in range(n_seg):
        z2 = z1 + zinc
        wires.append([tag, 1, point(z1), point(z2), radius])
        z1 = z2


# ---------------------------------------------------------------------------
# CW: NEC-4 and NEC-5's catenary wire (AK#2021)
# ---------------------------------------------------------------------------
# ``CW ITG NS X1 Y1 Z1 X2 Y2 Z2 RAD ICAT RHM ZM``. The wire hangs between its
# two ends under gravity along -z. With u the horizontal distance from end 1
# (along the ends' separation projected onto the xy plane) and k = 1/a the
# curvature at the vertex,
#
#     z(u) = z1 + (cosh(k(u - u0)) - cosh(k u0)) / k,
#
# k > 0 for a wire that sags below the straight line between its ends and
# k < 0 for one that arches above it. ICAT says which number fixes k:
#
# * 1: the wire passes through the point at horizontal distance RHM from end
#   1 at height ZM (absolute z, metres);
# * 2: at horizontal distance RHM from end 1 it hangs ZM below the straight
#   line between the ends (a negative ZM arches above it);
# * 3: its arc length is RHM (ZM unused); no longer than the straight line,
#   and the wire is that straight line.
#
# Measured, not assumed: every field, the curve and the spacing below were
# read off NEC-5's and NEC-4.2's own segment tables for 20 synthetic decks
# (ICAT 1-3, equal and unequal end heights, a diagonal span, arches, ICAT 3
# shorter than the chord), and the two engines agree with each other and with
# this model to the printed digits.
#
# SPACING: a sag is cut into NS pieces of equal ARC LENGTH, but an arch into
# NS pieces of equal HORIZONTAL step. The second is what both engines do, not
# what the NEC-5 User's Guide says (equal arc length always); Steve's call
# (2026-10-19) is to follow the engines, since a deck is read the way the
# engine that ran it built it.
#
# Everything is written in forms that stay accurate as k -> 0 (a nearly
# straight wire): z and the arc length are products of sinh/cosh terms whose
# arguments are O(1), never differences of two large cosh values.

_CW_KD_MAX = 600.0  # |k|·D bound: sinh overflows past ~710


def _sinhc(x: float) -> float:
    """sinh(x)/x, 1 at 0."""
    return math.sinh(x) / x if x != 0.0 else 1.0


def _cw_shape(k: float, d: float, h: float):
    """``(z(u), s(u))``: height above end 1 and arc length from end 1 of the
    catenary of curvature ``k`` through (0, 0) and (``d``, ``h``)."""
    half = 0.5 * k * d
    # asinh(k h / (2 sinh(k d / 2))), the vertex offset, as an O(1) number.
    c = math.asinh(h / (d * _sinhc(half)))

    def z(u: float) -> float:
        # 2 sinh(k(u - 2 u0)/2) sinh(k u/2) / k
        return u * math.sinh(0.5 * k * u - half + c) * _sinhc(0.5 * k * u)

    def s(u: float) -> float:
        # 2 cosh(k(u - 2 u0)/2) sinh(k u/2) / k
        return u * math.cosh(0.5 * k * u - half + c) * _sinhc(0.5 * k * u)

    return z, s


def _bisect(f, lo: float, hi: float) -> float:
    """The root of ``f`` between ``lo`` and ``hi`` (a sign change)."""
    f_lo = f(lo)
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if mid in (lo, hi):
            break
        f_mid = f(mid)
        if (f_mid > 0.0) == (f_lo > 0.0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _cw_solve_k(g, d: float, signs) -> float | None:
    """The curvature k where ``g(k)`` crosses zero, searched outward from a
    straight wire on each side in ``signs``; None when it never does."""
    for sign in signs:
        prev_k, prev_g = None, None
        for j in range(-400, 1):
            k = sign * (_CW_KD_MAX / d) * 10.0 ** (j / 25.0)
            try:
                gk = g(k)
            except OverflowError:
                continue
            if gk != gk:  # NaN
                continue
            if gk == 0.0:
                return k
            if prev_g is not None and (gk > 0.0) != (prev_g > 0.0):
                return _bisect(g, prev_k, k)
            prev_k, prev_g = k, gk
    return None


def _cw(card, wires):
    """NEC-4 and NEC-5's catenary wire: ``n_seg`` 1-segment chords (see the
    block above for the fields, the curve and the spacing)."""
    tag, n_seg = card.i(0), card.i(1)
    p1 = [card.f(2), card.f(3), card.f(4)]
    p2 = [card.f(5), card.f(6), card.f(7)]
    radius, icat, rhm, zm = card.f(8), card.f(9), card.f(10), card.f(11)
    if n_seg < 1:
        raise card.error(f"segment count must be >= 1, got {n_seg}")
    if radius <= 0.0:
        raise card.error("wire radius must be > 0")
    if icat not in (1.0, 2.0, 3.0):
        raise card.error(
            f"ICAT must be 1 (a point the wire passes through), 2 (the sag "
            f"below the straight line at a distance) or 3 (the wire's "
            f"length), got {icat:g}"
        )
    dx, dy, h = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
    d = math.hypot(dx, dy)
    if d == 0.0:
        raise card.error(
            "the two ends are one above the other, so there is no horizontal "
            "span for the wire to hang across"
        )
    ex, ey = dx / d, dy / d

    if icat == 3.0:
        if rhm <= math.hypot(d, h):
            # No longer than the straight line: both engines build that line.
            wires.append([tag, n_seg, p1, p2, radius])
            return
        signs = (1.0,)

        def g(k):
            return _cw_shape(k, d, h)[1](d) - rhm

    else:
        if rhm == 0.0 or rhm == d:
            raise card.error(
                f"RHM = {rhm:g} puts the point at an end of the wire, which "
                "fixes nothing about its shape"
            )
        drop = zm if icat == 2.0 else p1[2] + h * rhm / d - zm
        if drop == 0.0:
            raise card.error(
                "the point lies on the straight line between the ends, so no "
                "catenary passes through it"
            )
        # Inside the span a sag (k > 0) drops below the line and an arch
        # rises above it; outside the span the two swap, so try both.
        inside = 0.0 < rhm < d
        signs = (
            (math.copysign(1.0, drop),)
            if inside
            else (-math.copysign(1.0, drop), math.copysign(1.0, drop))
        )

        def g(k):
            return h * rhm / d - _cw_shape(k, d, h)[0](rhm) - drop

    k = _cw_solve_k(g, d, signs)
    if k is None:
        raise card.error(
            f"no catenary between these ends fits ICAT {icat:g} with "
            f"RHM = {rhm:g} and ZM = {zm:g}"
        )
    z, s = _cw_shape(k, d, h)
    if k > 0.0:
        total = s(d)
        us = [0.0]
        for i in range(1, n_seg):
            target = total * i / n_seg
            us.append(_bisect(lambda u, t=target: s(u) - t, 0.0, d))
        us.append(d)
    else:
        us = [d * i / n_seg for i in range(n_seg + 1)]

    def point(i: int):
        if i == 0:
            return list(p1)
        if i == n_seg:
            return list(p2)
        u = us[i]
        return [p1[0] + ex * u, p1[1] + ey * u, p1[2] + z(u)]

    p = point(0)
    for i in range(1, n_seg + 1):
        q = point(i)
        wires.append([tag, 1, p, q, radius])
        p = q


def _first_wire_with_tag(wires, tag, card):
    if tag <= 0:
        return 0
    for i, w in enumerate(wires):
        if w[0] == tag:
            return i
    raise card.error(f"no wire has tag {tag}")


def _gm(card, wires):
    """Move / replicate (nec2c ``move``): rotate about X then Y then Z (deg),
    translate, optionally repeat cumulatively with a tag increment."""
    itgi, nrpt = card.i(0), card.i(1)
    rox, roy, roz = card.f(2) * _DEG, card.f(3) * _DEG, card.f(4) * _DEG
    xs, ys, zs = card.f(5), card.f(6), card.f(7)
    its = int(card.f(8) + 0.5)  # nec2c reads ITS as a float and rounds

    sps, cps = math.sin(rox), math.cos(rox)
    sth, cth = math.sin(roy), math.cos(roy)
    sph, cph = math.sin(roz), math.cos(roz)
    m = (
        (cph * cth, cph * sth * sps - sph * cps, cph * sth * cps + sph * sps),
        (sph * cth, sph * sth * sps + cph * cps, sph * sth * cps - cph * sps),
        (-sth, cth * sps, cth * cps),
    )

    def xf(p):
        return [
            p[0] * m[0][0] + p[1] * m[0][1] + p[2] * m[0][2] + xs,
            p[0] * m[1][0] + p[1] * m[1][1] + p[2] * m[1][2] + ys,
            p[0] * m[2][0] + p[1] * m[2][1] + p[2] * m[2][2] + zs,
        ]

    i1 = _first_wire_with_tag(wires, its, card)
    if nrpt == 0:
        # Moved in place, and RENUMBERED in place (AK#2124): NEC's MOVE adds
        # the tag increment to every moved wire's nonzero tag with no copy, so
        # a later card addresses the moved wire by its new tag.
        for w in wires[i1:]:
            w[2], w[3] = xf(w[2]), xf(w[3])
            if w[0] != 0:
                w[0] += itgi
        return
    block = wires[i1:]
    for _ in range(nrpt):
        # Each repetition transforms the *previous* copy, so rotations and
        # translations compound — that is how one loop side GM-replicates
        # into a square, or one bay into a stack.
        block = [
            [tag + itgi if tag != 0 else 0, ns, xf(p1), xf(p2), rad]
            for tag, ns, p1, p2, rad in block
        ]
        wires.extend(block)


def _reflect(card, wires, axis, iti, plane_name):
    new = []
    for tag, ns, p1, p2, rad in wires:
        e1, e2 = p1[axis], p2[axis]
        if abs(e1) + abs(e2) <= 1.0e-5 or e1 * e2 < -1.0e-6:
            raise card.error(
                f"a wire lies in or crosses the {plane_name} symmetry plane"
            )
        q1, q2 = list(p1), list(p2)
        q1[axis], q2[axis] = -e1, -e2
        new.append([tag + iti if tag != 0 else 0, ns, q1, q2, rad])
    wires.extend(new)


def _gx(card, wires):
    """Reflect in the Z=0, then Y=0, then X=0 planes (nec2c ``reflc``). The
    tag increment doubles after each reflection so every image stays unique."""
    iti = card.i(0)
    code = card.i(1)
    ix, iy, iz = (code // 100) % 10, (code // 10) % 10, code % 10
    for axis, flag, plane in ((2, iz, "Z=0"), (1, iy, "Y=0"), (0, ix, "X=0")):
        if flag:
            _reflect(card, wires, axis, iti, plane)
            iti *= 2


def _gr(card, wires):
    """Rotate about Z to form a cylindrical structure of ``nop`` copies."""
    itg, nop = card.i(0), card.i(1)
    if nop < 1:
        raise card.error(f"structure count must be >= 1, got {nop}")
    sam = 2.0 * math.pi / nop
    cs, ss = math.cos(sam), math.sin(sam)
    block = wires[:]
    for _ in range(nop - 1):
        block = [
            [
                tag + itg if tag != 0 else 0,
                ns,
                [p1[0] * cs - p1[1] * ss, p1[0] * ss + p1[1] * cs, p1[2]],
                [p2[0] * cs - p2[1] * ss, p2[0] * ss + p2[1] * cs, p2[2]],
                rad,
            ]
            for tag, ns, p1, p2, rad in block
        ]
        wires.extend(block)


def _gs(card, wires):
    """Scale all dimensions; xnec2c extension: nonzero I1..I2 scales only
    wires whose tag falls in that range."""
    lo, hi, factor = card.i(0), card.i(1), card.f(2)
    if factor <= 0.0:
        raise card.error(f"scale factor must be > 0, got {factor}")
    ranged = lo > 0 and hi >= lo
    for w in wires:
        if ranged and not (lo <= w[0] <= hi):
            continue
        w[2] = [c * factor for c in w[2]]
        w[3] = [c * factor for c in w[3]]
        w[4] *= factor


@dataclass(frozen=True)
class _Pct:
    """A percentage segment field, parked until the geometry is final."""

    value: float


def _percent_position(wires, tag, pct, card, *, legacy=False):
    """4nec2's percentage position (AK#1496): ``pct`` percent of the length of
    the one wire tagged ``tag``, measured from its end 1. Returns (wire index,
    the 1-based segment whose centre is nearest, the position as a fraction).

    The segment is what a path without positioned ports (``legacy``) feeds. A
    position exactly on the boundary between two segments is equally near
    both centres, so that path refuses it rather than choose one (AK#1510).
    The network path feeds the fraction instead: the exact position (a port at
    that point, AK#1469), or None at 0 % or 100 %, where a gap cannot sit, so
    the end segment's centre is used. Its segment takes the lower of two at a
    boundary."""
    if not 0.0 <= pct <= 100.0:
        raise card.error(f"a position of {pct:g}% is off the wire (0% to 100%)")
    if tag == 0:
        raise card.error(
            f"a percentage position ({pct:g}%) needs a wire tag: tag 0 names no wire"
        )
    matches = [i for i, w in enumerate(wires) if w[0] == tag]
    if not matches:
        raise card.error(f"no wire has tag {tag}")
    if len(matches) > 1:
        raise card.error(
            f"tag {tag} names {len(matches)} wires, so {pct:g}% of the wire is "
            "ambiguous; give each wire its own tag"
        )
    i = matches[0]
    n = wires[i][1]
    x = pct / 100.0 * n
    boundary = round(x)
    # The same 1e-9 of a segment within which the ceiling below reads a
    # position as sitting on a boundary.
    if legacy and 0 < boundary < n and abs(x - boundary) <= 1e-9:
        raise card.error(
            f"{pct:g}% of tag {tag} falls exactly on the boundary between "
            f"segments {boundary} and {boundary + 1} of its {n}, so it names no "
            "single segment; parse with network=True, which feeds the exact "
            "position"
        )
    seg = min(n, max(1, math.ceil(x - 1e-9)))
    frac = pct / 100.0
    return i, seg, (frac if 0.0 < frac < 1.0 else None)


def _attach(wires, card, tag_k, seg_k, nec5=False):
    """(wire index, local segment, position or None, end) for a (tag, segment)
    field pair in either spelling: a segment number or a 4nec2 percentage.

    ``nec5`` reads the segment field the way NEC-5 does on a TL/NT card
    (AK#1579): it names a segment END, not a centre — positive is end 2 of
    that segment, negative is end 1, exactly the sign rule ``EX`` takes with
    ``I4 = 0``. Verified against our licensed NEC-5, which both ECHOES the
    sign back in its NETWORK DATA block and moves the answer: on a 10-segment
    dipole a line attached at ``2`` and at ``-3`` solve bit-identically (one
    knot), and ``2`` and ``-2`` do not. ``end`` is 0 in the NEC-2 reading,
    where the field is the segment whose centre carries the connection.
    """
    pct = card.percent(seg_k)
    if pct is None:
        field = card.i(seg_k)
        end = 0 if not nec5 or field == 0 else (1 if field < 0 else 2)
        wi, seg = _locate_segment(
            wires, card.i(tag_k), abs(field) if end else field, card
        )
        return wi, seg, None, end
    return (*_percent_position(wires, card.i(tag_k), pct, card), 0)


def _knot_sharing(wires):
    """``(lone ends, cuts)`` for the parse-time wire list.

    ``lone ends`` is every ``(wire index, knot)`` at a wire END that no other
    wire touches. A NEC-5 network end there names a node whose only through
    path is the ground contact, and neither NODE spelling hosts a port in that
    path: momwire refuses a series ``node_gaps`` entry at a one-member
    junction (*"no through-current path to be in series with"*) and a shunt
    ``junction_ports`` entry at a grounded node (*"a grounded node's voltage
    is pinned by the ground"*, momwire#151), and the NEC-5 multiport route
    cannot address either. Both of those are true and both were measured.

    What they do NOT add up to is "so this cannot be served", which is how
    they read until AK#1598 — the enumeration is short one spelling. An end
    standing IN the plane is served by an ordinary GAP on the cell it stands
    in, no node port at all, and that is momwire's certified ground-contact
    feed; see `NecDeck._ground_contact_knots`. Only a lone end AWAY from the
    plane is genuinely refused. ``cuts`` is ``_junction_cuts``
    computed on the same points, which the collision guard needs before a
    ``NecDeck`` exists (AK#1579).
    """
    eps = 1e-9

    def key(w, k):
        # The same expression `_junction_cuts` uses, so the two agree on
        # which points coincide.
        t = k / w[1]
        return tuple(
            round((a + (b - a) * t) / eps) for a, b in zip(w[2], w[3], strict=True)
        )

    owners: dict[tuple, set[int]] = {}
    for i, w in enumerate(wires):
        for k in range(w[1] + 1):
            owners.setdefault(key(w, k), set()).add(i)
    lone = {
        (i, k)
        for i, w in enumerate(wires)
        for k in (0, w[1])
        if len(owners[key(w, k)]) < 2
    }
    cuts = {
        i: frozenset(k for k in range(1, w[1]) if len(owners[key(w, k)]) > 1)
        for i, w in enumerate(wires)
    }
    return lone, cuts


def _locate_segment(wires, tag, seg, card):
    """Resolve NEC's (tag, segment) addressing to (wire index, 1-based local
    segment): the ``seg``-th segment among wires with that tag, or the
    absolute ``seg``-th segment when ``tag`` is 0."""
    if seg <= 0:
        seg = 1
    acc = 0
    for i, w in enumerate(wires):
        if tag != 0 and w[0] != tag:
            continue
        if acc + w[1] >= seg:
            return i, seg - acc
        acc += w[1]
    if tag != 0 and acc == 0:
        raise card.error(f"no wire has tag {tag}")
    raise card.error(
        f"segment {seg} is out of range — "
        + (f"tag {tag} has" if tag != 0 else "the deck has")
        + f" only {acc} segments"
    )


# How many segments one LD 0/1/4/6 card may load before the importer refuses
# to expand it into per-segment Load branches. NEC's lumped load is per
# segment, so a range IS that many loads, and since AK#1469 part B each one
# is a port positioned on its uncut wire: the cost is a port (one more column
# of the engine's port solve) and a circuit row and a plane per segment, not
# a cut mesh. 8 used to be the limit, from when each loaded segment was cut
# out as its own wire, and it dropped whole capacitively loaded antennas
# (`36ccd`: 12 per wire, AK#1708). Across the nec-wild corpus nothing lies
# between 12 and 1764 (G1OJS's `Chimney`, a capacitor in every segment of a
# wire grid), so the limit keeps loaded elements and refuses meshes.
_LD_EXPAND_MAX = 64


def _seg_mid(w, seg: int, at: float | None = None):
    """Midpoint of 1-based local segment ``seg`` of a parse-time wire
    ``[tag, n_seg, p1, p2, radius]`` — NEC's connection point for a
    zero-length TL's straight-line-distance rule — or the exact point a 4nec2
    percentage position ``at`` names."""
    t = (seg - 0.5) / w[1] if at is None else at
    return [a + (b - a) * t for a, b in zip(w[2], w[3], strict=True)]


def _end_shunt(y: complex, virtual: bool) -> tuple[float | None, complex | None]:
    """Translate one TL end admittance ``y = G + jB`` into a ``(shunt_r,
    shunt_y)`` pair for ``NecTL`` — at most one is non-None:

    - conductance-only (``B == 0``, real end) → ``shunt_r = 1/G`` (a
      frequency-dependent ``Shunt`` in ``network()``);
    - reactive (``B != 0``, issue #423) or any virtual-node termination
      (remote TL anchor, issue #427) → ``shunt_y = y``, a fixed 1-port
      ``Admittance`` carrying the full complex Y, exact at every frequency;
    - a zero end is an open (both ``None``).

    A reactive end is no longer dropped: NEC's constant ``B`` is
    frequency-independent, which is exactly what the fixed ``Admittance``
    primitive (issue #416) expresses.
    """
    if y == 0:
        return None, None
    if y.imag != 0.0 or virtual:
        return None, y
    return 1.0 / y.real, None


# How far from rank 1 an all-real NT's Y may sit and still read as a
# transformer (AK#1681), as |det Y| / (Y11·Y22). EZNEC prints each Y entry to
# five significant figures or more, so each carries a relative rounding error
# up to 5e-5, and det = Y11·Y22 − Y12² inherits up to four of them: 2e-4 of
# Y11·Y22. The bound sits just above that, so a transformer whose ratio does
# not print exactly still reads as one. It decides only the SHAPE: whatever
# the determinant leaves over is kept as a shunt (see below), so the branch
# set reproduces the card's Y exactly either way.
_XFMR_RANK_TOL = 5e-4


def _rank_one_transformer(y11: float, y12: float, y22: float):
    """``(n, r, g_b)`` when a real 2×2 short-circuit Y is an ideal transformer
    with a series winding resistance, None otherwise (AK#1681).

    `network.Transformer(a, b, n, r)` obeys ``v_a − n·v_b = r·i_a`` and
    ``i_b = −n·i_a``, so its admittance is

        Y = (1/r)·[[1, −n], [−n, n²]]

    — rank 1, with ``Y11 = 1/r``, ``Y12 = −n/r`` and ``Y22 = n²/r``. Read
    backwards: ``r = 1/Y11`` and ``n = −Y12/Y11``, and the matrix IS that
    transformer when ``Y11·Y22 = Y12²``. EZNEC writes its transformer this way
    (``NT ... 20,0,-10,0,5,0`` is n = ½ with r = 0.05 Ω on side a, i.e. 1:2
    turns and 0.2 Ω referred to side b).

    ``g_b = Y22 − Y12²/Y11 = det Y / Y11`` is what the printed digits leave
    over: a conductance at port b that makes transformer + shunt equal the
    card exactly. It is zero for an exactly printed ratio and NOT negligible
    otherwise — not relative to Y22, which the small winding resistance makes
    huge, but relative to the node, whose own admittance is set by the load.
    On WA7ARK's 7:1 (``.2040816, -1.428571, 10.``) g_b is 4.4e-6 S, only
    4.4e-7 of Y22, yet dropping it moves the source impedance by 1.3e-4.
    Port b is a choice, not a physical claim: fitting Y22 and Y12 instead
    leaves ``det Y / Y22`` at port a, and that spelling is exact too.

    The resistive pi that fits every real Y also fits this one, but one of its
    legs is ``1/(Y11 + Y12)`` or ``1/(Y22 + Y12)`` — negative whenever |n| ≠ 1
    — so it draws a negative resistor, and a plane cut at that port hangs the
    leg on whatever is downstream and reads it (AK#1681 read −0.201 Ω there).

    ``Y11`` and ``Y22`` must both be positive, and ``Y12`` nonzero: a zero
    ``Y12`` is two unconnected shunts, not a transformer. ``Y12 > 0`` is the
    phase-inverting winding (n < 0), which the Transformer's law covers as
    written.
    """
    if not (y11 > 0.0 and y22 > 0.0 and y12 != 0.0):
        return None
    det = y11 * y22 - y12 * y12
    if abs(det) > _XFMR_RANK_TOL * y11 * y22:
        return None
    return -y12 / y11, 1.0 / y11, det / y11


# A gyrator's whole transfer IS its off-diagonal, and that off-diagonal is
# purely reactive. Below this susceptance the branch forces nothing, so
# reading it as a current source would be reading float noise as a drive.
# EZNEC and 4nec2 both write Y12 = ±j exactly.
_GYRATOR_MIN_B = 1e-12


def _unheld_virtual_nodes(ports, branches, sources) -> frozenset[str]:
    """The virtual circuit nodes that no branch and no source touches
    (AK#1880) -- left out of the network rather than handed to the reducer.

    EZNEC writes a "parallel connected load" as a ONE-port ``NT``: only Y11 is
    set, and port 2 sits on its virtual wire with Y12 = Y22 = 0. That half is
    no element at all, so `NecDeck._network_parts` emits no branch there, and
    the node's KCL row is identically zero: its voltage is undetermined, and
    the reducer is right to call the system singular (``SingularNetworkError``,
    reciprocal condition 0). Nothing else depends on that voltage -- Y12 = 0
    is exactly "port 1 does not see it" -- so leaving the node out is exact,
    not an approximation. It is the circuit the idiom's ``LD 4 ... 1.E+10``
    pin gives when EZNEC writes one: momwire's corpus deck 0017 is Dan's
    ``ezLoadPositionsB.nec`` (QRZ 1003328 #190) with those two pins added, the
    two ``NT`` cards' loads swapped and ``GE 0,-1`` for ``GE 0`` (both free
    space under ``GN -1``), and it always solved, because each pin is a 1e-10
    S branch holding a node nothing reads. Measured on razor2p and bs2:
    Dan's deck with its loads swapped answers 0017 bit for bit, pins or none.

    Only a ``PortVirtual`` is eligible. A port on real geometry is the
    antenna's own, and an open circuit there is a legitimate termination the
    solver's admittance holds."""
    held = {p for br in branches for p in _net._branch_port_refs(br)}
    held |= {s.port for s in sources}
    return frozenset(
        n for n, p in ports.items() if isinstance(p, _net.PortVirtual) and n not in held
    )


def _collapse_gyrator_drives(ports, branches, sources):
    """``(ports, branches, sources, gyrators)`` with NEC-2's gyrator-emulated
    current sources read as the current sources they are (AK#1595).

    NEC-2 has no current-source ``EX`` card, so EZNEC — and 4nec2, see
    ``scripts/bench_nec_corpus.py``'s ``gyrator_reference``, which builds this
    same construction from the other side — spells one as a GYRATOR: an ``NT``
    with Y11 = Y22 = 0 and Y12 = Y21 = jB tying a phantom segment carrying an
    ``EX 0`` voltage source to the real feed segment. Read literally (AK#1577
    makes that phantom segment a ``PortVirtual``) the CIRCUIT is right and the
    READOUT is not: a gyrator inverts impedance, Z_in = 1/(B²·Z_load), so the
    driving point reported where the source sits is the reciprocal of the
    antenna's. Measured on Dan AC6LA's Cardioid, the same antenna EZNEC also
    wrote with ``EX 6``: 0.021584 + 0.011249j against 36.4347 − 18.9882j.

    ``nec_import`` already turns NEC-4's ``EX 6`` and NEC-5's ``EX 4`` into a
    ``DrivenCurrent`` on the real segment. This is the same physical object
    spelled the only way NEC-2 can spell it, so it imports to the same thing
    and all three dialects of one antenna give one network.

    The forced current is ``I = −Y_rv·V``. The reducer stamps ``y`` as a nodal
    admittance block, so ``(y·V)_r`` is the current leaving node r INTO the
    branch and the antenna receives its negative. Sign and scale are EZNEC's
    own to check: Y12 = +j with V = 1.414214j gives 1.414214, which is exactly
    what the NEC-4.2 twin's ``EX 6`` asks for — on both of the Cardioid's
    ports, whose drives differ in phase.

    Detection has to be NARROW, because the same phantom wire legitimately
    spells a source behind a TRANSFORMER or a transmission LINE (AK#1577,
    ``tests/fixtures/eznec_virtual_wire_1577/``) and there the source-side
    impedance is precisely what the user asked for. All of these must hold:

    - zero diagonal, and off-diagonals equal and purely reactive. An EZNEC
      transformer is an all-real Y, which arrives as a ``Transformer``
      (AK#1681) and is not an ``Admittance`` branch at all; a lossy line is lossy, so
      its 2×2 has a nonzero diagonal. Neither survives the first test;
    - exactly one side on a ``PortVirtual``, the other on real geometry, or
      both sides virtual and exactly one of them holding a source. A gyrator
      between two real ports is a component of the model rather than a
      source. The both-virtual shape is EZNEC's current source ON a virtual
      segment (AK#1993): the phantom holds the ``EX``, and the forced current
      lands on the virtual node, as NEC-4's ``EX 6`` there does. A gyrator
      between two virtual nodes with no source, or one on each, drives
      nothing this reading can name, and is left as the circuit it is;
    - that virtual node carries one source, a ``Driven`` with a nonzero EMF —
      the voltage the gyrator converts. Zero is the datum pin, not a drive.

    Other branches on the node must be 1-ports: the idiom's own ``LD 4 …
    1.E+10`` open-circuit pin lands there, and a shunt across an ideal voltage
    source injects nothing into the rest of the circuit, so it collapses with
    the node it was holding up.
    """
    src_at: dict[str, list[int]] = {}
    for i, s in enumerate(sources):
        src_at.setdefault(s.port, []).append(i)
    touch: dict[str, set[int]] = {}
    for i, br in enumerate(branches):
        for p in _net._branch_port_refs(br):
            touch.setdefault(p, set()).add(i)

    gyrators: dict[str, str] = {}
    drop_branches: set[int] = set()
    swap: dict[int, object] = {}
    for i, br in enumerate(branches):
        if not isinstance(br, _net.Admittance) or len(br.ports) != 2:
            continue
        (y11, y12), (y21, y22) = br.y
        if y11 or y22 or y12 != y21:
            continue
        if y12.real or abs(y12.imag) < _GYRATOR_MIN_B:
            continue
        virtual = [p for p in br.ports if isinstance(ports.get(p), _net.PortVirtual)]
        if len(virtual) == 2:
            # A current source ON a virtual segment (AK#1993): both ends are
            # virtual, and the phantom is the one end holding the source.
            virtual = [p for p in virtual if src_at.get(p)]
        if len(virtual) != 1:
            continue
        v = virtual[0]
        real = br.ports[1] if br.ports[0] == v else br.ports[0]
        # The real port must be free: it becomes the driven one, and a second
        # source (or a second gyrator) there would be two drives on one node.
        if src_at.get(real) or real in gyrators.values():
            continue
        held = src_at.get(v, ())
        if len(held) != 1:
            continue
        src = sources[held[0]]
        if not isinstance(src, _net.Driven) or not src.voltage:
            continue
        if any(len(_net._branch_port_refs(branches[j])) != 1 for j in touch[v] - {i}):
            continue
        gyrators[v] = real
        drop_branches |= touch[v]
        swap[held[0]] = _net.DrivenCurrent(port=real, current=-y12 * src.voltage)

    if not gyrators:
        return ports, branches, sources, gyrators
    return (
        {n: p for n, p in ports.items() if n not in gyrators},
        [br for i, br in enumerate(branches) if i not in drop_branches],
        [swap.get(i, s) for i, s in enumerate(sources)],
        gyrators,
    )


def _segment_range(wires, tag, sf, st, card):
    """All (wire index, local segment) pairs an LD card's range covers:
    NEC's tag/range addressing — tag 0 + range 0 is the whole structure,
    tag 0 + a range is absolute segment numbers, a tag with range 0 is
    every segment of that tag, and a tag with a range is local segment
    numbers within the tag."""
    if tag == 0 and sf == 0:
        return [(i, s) for i, w in enumerate(wires) for s in range(1, w[1] + 1)]
    if sf == 0:
        pairs = [
            (i, s)
            for i, w in enumerate(wires)
            if w[0] == tag
            for s in range(1, w[1] + 1)
        ]
        if not pairs:
            raise card.error(f"no wire has tag {tag}")
        return pairs
    st = max(st, sf)
    return [_locate_segment(wires, tag, s, card) for s in range(sf, st + 1)]


def _abs_segment(wires, wi, seg):
    """1-based absolute segment number of local segment ``seg`` on wire
    ``wi`` — NEC numbers segments consecutively in structure order."""
    return sum(w[1] for w in wires[:wi]) + seg


def _from_abs_segment(wires, idx):
    """Inverse of ``_abs_segment``: (wire index, local segment), or None
    when the absolute number falls outside the structure."""
    for i, w in enumerate(wires):
        if idx <= w[1]:
            return (i, idx)
        idx -= w[1]
    return None


def _symmetry_cell_pairs(wires, pairs, cell):
    """Apply NEC's symmetry-cell rule to a card's (wire, segment) pairs
    (issue #946), returning ``(pairs, dropped)``.

    ``GX``/``GR`` declare the structure symmetric, and NEC then builds the
    matrix on one *cell* — the structure as it stood when the card fired.
    Anything that enters the matrix can therefore only be expressed
    cell-wide, and ``LOAD`` finishes by stamping the cell's loading onto
    every copy (NEC-2 Fortran: ``NOP=N/NP`` then
    ``DO 3 I=1,NP ... ZARRAY(L1)=ZT``). Two consequences, both reproduced
    on nec2c and nec5cl:

    * a pair inside the cell applies to the same segment of every copy;
    * a pair outside the cell is *overwritten* by that pass — the card is
      written and then destroyed, so it has no effect at all.

    ``cell`` is the cell size in segments, or None when the structure
    carries no live symmetry (the common case — any ``GW`` after the
    replication collapses it).
    """
    total = sum(w[1] for w in wires)
    if not cell or cell >= total:
        return pairs, 0
    nop = total // cell
    out: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    dropped = 0
    for wi, s in pairs:
        idx = _abs_segment(wires, wi, s)
        if idx > cell:
            dropped += 1
            continue
        for k in range(nop):
            p = _from_abs_segment(wires, idx + k * cell)
            if p is not None and p not in seen:
                seen.add(p)
                out.append(p)
    return out, dropped


def _symmetry_after(mnemonic, card, first_tag, segs_before, cell):
    """The symmetry cell (in segments) after a geometry card, or None for
    no symmetry — the preserve/destroy rules, from the NEC-2 Fortran.

    Only ``GX``/``GR`` create symmetry, and they set the cell to whatever
    the structure was when they fired (``REFLC``: ``NP=N``). It survives a
    congruence of the *whole* structure and dies the moment anything is
    added or transformed selectively:

    * ``GW``/``GA``/``GH`` — ``WIRE``/``HELIX`` unconditionally do
      ``NP=N; IPSYM=0``: the new structure belongs to no copy.
    * ``GM`` — ``MOVE`` returns early, leaving symmetry intact, only for
      ``IF ((NRPT.EQ.0).AND.(IX.EQ.1))``: no replication, and the move
      starting at the first segment.
    * ``GS`` — whole-structure scaling keeps it (measured). The tag-ranged
      form is an xnec2c extension NEC-2 has no field for, and it *is*
      selective, so it drops symmetry rather than claiming a parity we
      cannot check.
    """
    if mnemonic in ("GX", "GR"):
        return segs_before or None
    if mnemonic in ("GW", "GA", "GH", "CW"):
        return None
    if mnemonic == "GM":
        # The block starts at the first segment exactly when the first wire
        # carried ITS before the card ran (``first_tag``). ITS cannot be looked
        # up again afterwards: an in-place GM has renumbered the block by then
        # (AK#2124), so the old tag no longer answers. `_gm` has already
        # refused an ITS no wire carries. As momwire#2001 reads it.
        its = int(card.f(8) + 0.5)
        if card.i(1) == 0 and (its <= 0 or first_tag == its):
            return cell
        return None
    if mnemonic == "GS":
        lo, hi = card.i(0), card.i(1)
        return None if lo > 0 and hi >= lo else cell
    return cell


# Clearance, in wavelengths, beyond which a 1-segment TL-terminated wire is
# treated as an electrically irrelevant remote anchor (issue #427). The
# corpus family parks anchors ~100–500 λ away; NEC's own thin-wire coupling is
# long dead by 10 λ, so a wire this far from everything else is there only to
# give a TL card a far-end segment. Kept conservative so nothing intentional
# (a real end-loaded stub a fraction of a wavelength away) is ever swallowed.
_ANCHOR_CLEARANCE_LAMBDA = 10.0
# The EZNEC virtual wire is electrically negligible in its own right, not
# merely far away (AK#1577): this bounds its end-to-end extent in
# wavelengths. Measured 0.0052 λ on the idiom's own decks.
_VIRTUAL_EXTENT_LAMBDA = 0.05
# At or above this, an LD 4 is not a load but the open-circuit pin the
# EZNEC idiom writes on every virtual segment it uses (AK#1577). EZNEC
# writes 1.E+10 exactly; the margin is for a deck that spells it 1e9.
_VIRTUAL_PIN_OHMS = 1e9

# EZNEC's load probe is a 1e-10 V EX 0; anything up to this many volts reads as
# one (momwire's ``_PROBE_VOLTS``, the same bound).
_PROBE_VOLTS = 1e-9


def _sum_knot_sources(feeds):
    """``(feeds, summed)``: several voltage ``EX`` cards on one NEC-5 knot
    as ONE source there of their summed voltage, and ``(wire, knot, count)``
    for each knot so read (AK#2205).

    NEC-5 reads them that way. Measured on the licensed binary (a 21-segment
    dipole, 14 MHz): 1 V and 0.5 V on one knot carry exactly the current one
    1.5 V source does, whether the two cards name the knot as the same end
    or as the two ends that meet there, and each card's printed row is its
    own voltage over that one current. SimNEC writes this shape: its port
    measurement deck drives two loads at one wire end as two cards on one
    knot. A knot is the same place on one wire only; ends of different wires
    meeting at a junction are separate ports and are left alone, as are
    current sources and segment-centre (NEC-2) duplicates, which the port
    planners still refuse by name."""
    groups: dict[tuple[int, int], list[int]] = {}
    for k, f in enumerate(feeds):
        if f.edge and not f.current and f.at is None:
            groups.setdefault((f.wire, _knot_of(f.seg, f.edge)), []).append(k)
    repeated = {key: ks for key, ks in groups.items() if len(ks) > 1}
    if not repeated:
        return feeds, ()
    out, summed = [], []
    drop = {k for ks in repeated.values() for k in ks[1:]}
    for k, f in enumerate(feeds):
        if k in drop:
            continue
        key = (f.wire, _knot_of(f.seg, f.edge)) if f.edge else None
        if key in repeated:
            ks = repeated[key]
            f = replace(f, voltage=sum((feeds[j].voltage for j in ks), 0j))
            summed.append((key[0], key[1], len(ks)))
        out.append(f)
    return out, tuple(summed)


def _collapse_repeated_load_probes(feeds, ex_types, loads, lines):
    """``feeds`` with EZNEC's repeated load probe at one address kept ONCE
    (momwire#1787).

    EZNEC writes one ``EX 0,tag,node,0,1.E-10,0.`` probe per lumped load, so
    two loads at one node (stacked traps) give two identical probes at one
    address. Licensed NEC-5 solves that as ONE passive probe: the drive row is
    the one-probe deck's to every printed digit. momwire 0.85.0's seam serves
    exactly this shape, and this is the same rule, no wider. A repeated
    address collapses only when EVERY card at it is a probe:

    * an ``EX 0`` voltage source of at most `_PROBE_VOLTS`,
    * at a site an ``LD`` loads, and that no ``TL``/``NT`` end lands on (at a
      connection point NEC-5 answers a probe as a port-voltage constraint,
      not as a passive port),
    * on a MIXED deck: one with a drive that is not an ``EX 0``.

    Anything else at a repeated address is returned untouched. Repeated
    voltage sources on one knot are then read as their sum
    (`_sum_knot_sources`, AK#2205); what neither rule takes meets AK's
    refusals: "more than one EX card" from the port planners (`_port_plan`,
    `_vertex_claims`, `network()`), or two ports at one point from the wire
    builder on the positioned-port path (AK#1469).
    """
    if all(t == 0 for t in ex_types):
        return feeds
    loaded = {(ld.wire, ld.seg, ld.edge) for ld in loads}
    ends = {(ln.wire_a, ln.seg_a, ln.edge_a) for ln in lines} | {
        (ln.wire_b, ln.seg_b, ln.edge_b) for ln in lines
    }

    def is_probe(f, ex_type):
        site = (f.wire, f.seg, f.edge)
        return (
            ex_type == 0
            and not f.current
            and abs(f.voltage) <= _PROBE_VOLTS
            and site in loaded
            and site not in ends
        )

    at: dict[tuple, list[int]] = {}
    for k, f in enumerate(feeds):
        at.setdefault((f.wire, f.seg, f.edge, f.at), []).append(k)
    drop = {
        k
        for ks in at.values()
        if len(ks) > 1 and all(is_probe(feeds[k], ex_types[k]) for k in ks)
        for k in ks[1:]
    }
    if not drop:
        return feeds
    return [f for k, f in enumerate(feeds) if k not in drop]


# Speed of light for the CLEARANCE heuristics above, wavelength = c / f.
# Deliberately SI rather than `NEC_C_LIGHT_MHZ_M` (AK#1607), and the one place
# in this module where the two are allowed to differ: these are geometric
# thresholds ("is this wire parked far enough away to be an anchor"), measured
# as ratios with this constant, and 2.5e-5 is seven orders below the nearest
# margin. Changing it would re-measure every threshold to buy nothing. The
# deck's own constant governs the SOLVE, which is a different question.
_C_MPS = 299_792_458.0


def _remote_wire_tests(wires):
    """``(touches, clearance)`` over ``wires`` — the geometry half shared by
    both virtualization idioms (issue #427, AK#1577).

    ``touches(i)`` is True when wire ``i`` shares a segment boundary with any
    other wire (the same ``key()`` quantisation ``wire_tuples`` uses, so the
    two agree on what "connected" means). ``clearance(i)`` is the nearest
    endpoint-to-endpoint distance from wire ``i`` to any other wire — a lower
    bound on true separation, ample at the ≫10 λ scales both idioms park at.
    ``clearance(i, ignore)`` leaves the wires in ``ignore`` out (AK#1993).

    Closures rather than a precomputed set: the callers test a handful of
    candidate wires, and ``clearance`` is O(n) per call.
    """
    eps = 1e-9

    def key(p):
        return tuple(round(c / eps) for c in p)

    def boundary(w, k):
        t = k / w[1]
        return tuple(a + (b - a) * t for a, b in zip(w[2], w[3], strict=True))

    owners: dict[tuple, set[int]] = {}
    for i, w in enumerate(wires):
        for k in range(w[1] + 1):
            owners.setdefault(key(boundary(w, k)), set()).add(i)

    def touches(i):
        w = wires[i]
        return any(len(owners[key(boundary(w, k))]) > 1 for k in range(w[1] + 1))

    def clearance(i, ignore=frozenset()):
        wi = wires[i]
        pts_i = (wi[2], wi[3])
        best = math.inf
        for j, wj in enumerate(wires):
            if j == i or j in ignore:
                continue
            for pj in (wj[2], wj[3]):
                for pi in pts_i:
                    d = math.dist(pi, pj)
                    if d < best:
                        best = d
        return best

    return touches, clearance


def _load_wires(wires, lds_raw):
    """``(loaded, pinned)``: wire indices an LD card singles out, split by
    whether the card is one of the open-circuit PINS the EZNEC virtual-wire
    idiom writes (AK#1577) or a real element.

    A pin is an ``LD 4`` (fixed R + jX) of at least ``_VIRTUAL_PIN_OHMS`` —
    EZNEC writes ``1.E+10`` on every virtual segment it uses, which is how it
    keeps that segment from carrying antenna current. LD 5 is a material
    conductivity, not an element, and a whole-structure card singles out no
    wire; neither appears in either set.
    """
    loaded: set[int] = set()
    pinned: set[int] = set()
    for card in lds_raw:
        if card.i(0) == 5:
            continue  # LD 5 is a material conductivity, not an element
        tag, sf, st = card.i(1), card.i(2), card.i(3)
        if card.percent(2) is not None or card.percent(3) is not None:
            # A 4nec2 percentage position: its wire, whatever the value.
            loaded.add(
                _attach(wires, card, 1, 2 if card.percent(2) is not None else 3)[0]
            )
            continue
        if tag == 0 and sf == 0:
            continue  # whole-structure load — does not single out a wire
        pin = card.i(0) == 4 and abs(complex(card.f(4), card.f(5))) >= _VIRTUAL_PIN_OHMS
        into = pinned if pin else loaded
        for wi, _ in _segment_range(wires, tag, sf, st, card):
            into.add(wi)
    return loaded, pinned


def _anchor_wires(wires, tls_raw, nts_raw, feeds, lds_raw, freq_mhz):
    """Wire indices that are remote TL-anchor wires (issue #427).

    A wire qualifies (all must hold) when it is a 1-segment wire referenced
    ONLY as a TL endpoint — not driven (EX), not carrying a lumped/distributed
    LD, not an NT endpoint, not sharing a node with any other wire — and sits
    a clearance of more than ``_ANCHOR_CLEARANCE_LAMBDA`` wavelengths (and far
    more than its own extent) from the rest of the structure. Such a wire is a
    NEC modeling artifact: it exists to terminate a ``TL`` card and is designed
    to be electrically irrelevant, so ``network()`` replaces it with a
    ``PortVirtual`` termination and ``wire_tuples()`` drops it.

    Needs a frequency to measure clearance in wavelengths: with no FR card
    (``freq_mhz is None``) nothing is virtualized — the safe default is to
    model the deck exactly as written.
    """
    if freq_mhz is None or len(wires) < 2:
        return set()
    # Largest wavelength in the sweep (lowest frequency) — the most
    # conservative clearance threshold.
    lam = _C_MPS / (min(freq_mhz) * 1e6)

    def loc(card, a, b):
        return _attach(wires, card, a, b)[0]

    tl_refs: set[int] = set()
    for card in tls_raw:
        tl_refs.add(loc(card, 0, 1))
        tl_refs.add(loc(card, 2, 3))
    if not tl_refs:
        return set()

    # Wires the network otherwise uses electrically — never anchors. A pin
    # counts here exactly as any other LD does: a 1-segment anchor carrying
    # one is outside this idiom (AK#1577 reads that shape instead).
    excluded: set[int] = {f.wire for f in feeds}
    for card in nts_raw:
        excluded.add(loc(card, 0, 1))
        excluded.add(loc(card, 2, 3))
    loaded, pinned = _load_wires(wires, lds_raw)
    excluded |= loaded | pinned

    touches, clearance = _remote_wire_tests(wires)

    anchors: set[int] = set()
    for i in tl_refs:
        w = wires[i]
        if w[1] != 1 or i in excluded or touches(i):
            continue
        extent = math.dist(w[2], w[3])
        clr = clearance(i)
        if clr > _ANCHOR_CLEARANCE_LAMBDA * lam and clr > 100.0 * extent:
            anchors.add(i)
    return anchors


def _virtual_segment_wires(
    wires, tls_raw, nts_raw, feeds, lds_raw, freq_mhz, eznec_wires=frozenset()
):
    """Wire indices that are EZNEC's *virtual wire* (AK#1577).

    EZNEC spells a source that sits behind a transformer or a transmission
    line by parking ONE extra wire ~100 λ away and using its segments as
    circuit nodes: the network cards (``NT``/``TL``) and the source address
    those segments, and each segment it uses is pinned open with an
    ``LD 4 … 1.E+10`` so it carries no antenna current. The deck's own
    ``! *Wire #N for virtual segments.`` comment names it, but that is
    corroboration, not the rule — this detector is structural.

    A wire qualifies when all hold:

    - at least one ``TL``/``NT`` end lands on it (it is a circuit anchor, not
      a far-away antenna);
    - an ``NT`` end or an ``EX`` lands on it — the two shapes today's reading
      cannot serve. A wire that only TERMINATES ``TL`` cards is left exactly
      as it is: that deck imports and solves today (Dan's CardTL.ez class),
      and virtualizing it would move a working answer by 0.53 % — measured on
      an open stub into a pinned 3-segment remote wire, the difference
      between an ideal open and the pinned segment's own small admittance.
      Serving the pin's intent there is right, but it is a change to working
      output and belongs to whatever issue asks for it;
    - it has MORE THAN ONE segment. The 1-segment remote shape belongs to
      issue #427's detector, which reads it as a bare TL termination and whose
      negatives pin a *driven* 1-segment remote wire as electrically real.
      The one exception is a driven 1-segment wire at the end of a pure
      GYRATOR ``NT`` (zero diagonal, ``Y12 = Y21 = jB``): that is NEC-2's
      current-source idiom spelled on one phantom segment instead of EZNEC's
      two (AC6LA's SimNEC ``Bydipole1``, AK#1644), and left real its gyrator
      stays a component, so the driving point reads 1/Z of the antenna.
      Behind a ``TL`` or any other two-port, #427's reading stands;
    - no LD other than the idiom's own ≥ ``_VIRTUAL_PIN_OHMS`` pins touches
      it (a real load means a real wire);
    - it shares no node with any other wire, stands more than
      ``_ANCHOR_CLEARANCE_LAMBDA`` wavelengths and 100× its own extent clear
      of the structure (issue #427's thresholds), and is itself electrically
      negligible — extent under ``_VIRTUAL_EXTENT_LAMBDA`` λ. Measured: the
      EZNEC virtual wire is 0.0052 λ end to end and the #427 corpus anchors
      0.0025 λ, while the smallest thing anyone models on purpose at that
      distance (a remote element in a coupling study) is a sizable fraction
      of a wavelength. Without this gate a genuinely remote antenna fed
      through a feedline could be swallowed whole.

    A source ON the wire is a TRIGGER here, where issue #427 excludes a driven
    wire by name: the EX becoming a drive on a virtual node is the whole point
    of the idiom.

    ``eznec_wires`` are the wires EZNEC's own comments name as its circuit
    wires (`_eznec_circuit_wires`, AK#1993). For a current source on a
    virtual segment EZNEC writes TWO of them, the virtual wire and the
    gyrator's phantom wire, about 1 λ apart, so each fails the clearance
    against the other. A named wire's clearance is therefore measured
    against everything EXCEPT the other named wires; it must still clear the
    antenna by the same margin, and pass every other test here. A wire the
    comments do not name gets no exemption, so a real wire 1 λ away stays
    real.
    """
    if freq_mhz is None or len(wires) < 2:
        return set()
    lam = _C_MPS / (min(freq_mhz) * 1e6)

    net_refs: set[int] = set()  # a TL or NT end lands here
    forcing: set[int] = {f.wire for f in feeds}  # ... and today's reading fails
    for card in nts_raw:
        for a, b in ((0, 1), (2, 3)):
            wi = _attach(wires, card, a, b)[0]
            net_refs.add(wi)
            forcing.add(wi)
    for card in tls_raw:
        net_refs.add(_attach(wires, card, 0, 1)[0])
        net_refs.add(_attach(wires, card, 2, 3)[0])
    candidates = net_refs & forcing
    if not candidates:
        return set()

    # A driven 1-segment wire at a pure gyrator's end is the one-segment
    # spelling of the current-source idiom (AK#1644); see the docstring.
    driven = {f.wire for f in feeds}
    gyrator_ends: set[int] = set()
    for card in nts_raw:
        y11 = complex(card.f(4), card.f(5))
        y12 = complex(card.f(6), card.f(7))
        y22 = complex(card.f(8), card.f(9))
        if y11 or y22 or y12.real or abs(y12.imag) < _GYRATOR_MIN_B:
            continue
        ends = {_attach(wires, card, 0, 1)[0], _attach(wires, card, 2, 3)[0]}
        if len(ends) == 2:
            gyrator_ends |= ends

    loaded, _pinned = _load_wires(wires, lds_raw)
    touches, clearance = _remote_wire_tests(wires)

    out: set[int] = set()
    for i in candidates:
        w = wires[i]
        one_segment_idiom = w[1] == 1 and i in driven and i in gyrator_ends
        if (w[1] < 2 and not one_segment_idiom) or i in loaded or touches(i):
            continue
        extent = math.dist(w[2], w[3])
        clr = clearance(i, eznec_wires - {i} if i in eznec_wires else frozenset())
        if (
            clr > _ANCHOR_CLEARANCE_LAMBDA * lam
            and clr > 100.0 * extent
            and extent < _VIRTUAL_EXTENT_LAMBDA * lam
        ):
            out.add(i)
    return out


# EZNEC's own legend for the wires it parks for its circuit elements, as its
# NEC-2 export writes it: ``! *Wire #2 for virtual segments.`` and ``! Wire #3
# for I srcs, shorted/open TL, and/or parallel loads.`` (sitting 2026-10-12).
# Its NEC-5 export words the second one ``! Wire #6 for shorted/open trans.
# lines and/or parallel loads.`` (EZNEC/Pro+ 7.0, a real model, AK#2061).
_EZNEC_CIRCUIT_WIRE = re.compile(
    r"^!\s*\*?\s*wire\s*#\s*(\d+)\s+for\s+(?:virtual\s+segments|"
    r"i\s+srcs,\s*shorted/open\s+tl,\s*and/or\s+parallel\s+loads|"
    r"shorted/open\s+trans\.\s*lines\s+and/or\s+parallel\s+loads)\s*\.?\s*$",
    re.IGNORECASE,
)


def _eznec_circuit_wires(comments, wires) -> frozenset[int]:
    """Indices of the wires EZNEC's comments name as its circuit wires
    (AK#1993), on a deck that carries EZNEC's writer stamp; empty otherwise.

    EZNEC writes each wire's GW tag as its wire number, so ``Wire #N`` is the
    one wire tagged N. A number no wire carries, or more than one does, names
    nothing: the legend and the cards disagree, and the structural reading
    stands alone."""
    if not any(_EZNEC_STAMP.search(c) for c in comments):
        return frozenset()
    out: set[int] = set()
    for c in comments:
        m = _EZNEC_CIRCUIT_WIRE.match(c.strip())
        if m is None:
            continue
        hits = [i for i, w in enumerate(wires) if w[0] == int(m.group(1))]
        if len(hits) == 1:
            out.add(hits[0])
    return frozenset(out)


def _translate_network_cards(
    wires,
    lds_raw,
    tls_raw,
    nts_raw,
    feeds,
    freq_mhz,
    virtualize_anchors,
    fr_first_mhz=None,
    is_raw=(),
    sym_cell=None,
    nec5_dialect=False,
    ground=False,
    eznec_wires=frozenset(),
    virtual_tags=(),
):
    """Turn the collected LD/TL/NT cards into NecLoad/NecTL/NecNT records,
    plus (mnemonic, reason) detail for every card instance that stays
    unmodelled. TL/NT resolve first so loads can refuse to co-locate with a
    connection point — our ``Load`` is the port's termination branch, which
    would sit in *parallel* with a TL/NT attached to the same port, not in
    series inside the segment the way NEC composes them."""
    detail: list[tuple[str, str]] = []
    skipped: set[str] = set()

    def skip(mnemonic: str, reason: str) -> None:
        skipped.add(mnemonic)
        if (mnemonic, reason) not in detail:
            detail.append((mnemonic, reason))

    # Two idioms, one representation (a PortVirtual circuit node): issue
    # #427's remote 1-segment TL anchor and AK#1577's EZNEC virtual wire.
    # `anchors` is the union — every site downstream asks "is this wire
    # geometry?" — while `virtual_segments` stays separate for the parts that
    # differ: which LD cards are the idiom's pins, and what skipped_note()
    # says about the wire.
    anchors = (
        _anchor_wires(wires, tls_raw, nts_raw, feeds, lds_raw, freq_mhz)
        if virtualize_anchors
        else set()
    )
    virtual_segments = (
        _virtual_segment_wires(
            wires, tls_raw, nts_raw, feeds, lds_raw, freq_mhz, eznec_wires
        )
        if virtualize_anchors
        else set()
    )
    # Wires the deck's writer NAMES as its virtual wire (AK#1991: the .ez
    # import, which knows). The detector reads a real load on a wire as a
    # real wire; on a named one, a load is an element at that circuit node.
    named_tags = set(virtual_tags)
    named_virtual = {i for i, w in enumerate(wires) if w[0] in named_tags}
    virtual_segments |= named_virtual
    anchors |= virtual_segments
    # Anchors actually replaced by a virtual end. Every virtual-segment wire
    # is one by construction (a TL/NT end is what detects it), so they go in
    # whole; a #427 anchor is added by the TL that terminates on it.
    virtualized: set[int] = set(virtual_segments)
    # (wire, segment, Z) per LD 4 pin the idiom writes (AK#1577).
    virtual_pins: list[tuple[int, int, complex]] = []

    def knot_at(wi, seg, edge):
        """Where a NEC-5 knot end sits along its wire, as ``_seg_mid`` takes
        it — the connection point a zero-length TL measures from (AK#1579)."""
        return _knot_of(seg, edge) / wires[wi][1] if edge else None

    lone_ends, wire_cuts = _knot_sharing(wires) if nec5_dialect else (set(), {})
    # Knots a SOURCE already needs as a port. The model carries that node
    # either way, so a network end landing on one is kept even at a lone wire
    # end: demoting it would put the source on the knot and the line on the
    # segment beside it, which is one piece with two attachments (#824).
    driven_knots = {
        (f.wire, _knot_of(f.seg, f.edge))
        for f in feeds
        if f.edge and f.wire not in anchors
    }
    demoted: list[tuple[int, int]] = []

    def shares_a_piece_with_a_source(wi, knot):
        """Would a vertex port at ``knot`` land on the same emitted wire piece
        as a knot SOURCE, WITH NO CUT ABLE TO SEPARATE THEM?

        ``wire_tuples`` gives each vertex port the piece ENDING on its knot
        and lets knot 0 ride the FIRST piece. `_emitted_pieces` already cuts
        at every claimed knot, and AK#1594's clause adds a cut at 1 when knot
        0 is claimed — so knot 0 and knot ``m`` ARE separable for every
        ``m >= 2``. The one pairing no cut can fix is knot 0 against a claim
        at knot **1**: a 1-segment piece has one end per side and cannot host
        both.

        This used to return True for EVERY ``m``, which demoted a perfectly
        hostable knot to a segment centre and cost 7-15 % on four corpus decks
        (AK#1608 part 2). Dropping the over-broad half takes 0016, 0018,
        0116 and 0117 to 0.00 % against the licensed NEC-5 under a matched
        basis, and makes the razor lane stop failing outright on 0116."""
        cuts = wire_cuts.get(wi, frozenset())
        return any(
            min(knot, m) == 0
            and max(knot, m) == 1
            and not any(0 < c < max(knot, m) for c in cuts)
            for w, m in driven_knots
            if w == wi and m != knot
        )

    def is_a_ground_contact(wi, knot):
        """Is this knot a wire end STANDING IN THE GROUND PLANE (AK#1608)?

        A lone wire end is not electrically lone when it stands on the
        ground: the plane is the second terminal, and hosting a port there
        is exactly what AK#1598 / AK#1605 and momwire#1052 + #1135
        delivered. Before them no engine here could host it, which is why
        `hosted` demoted every lone end alike — the rule has outlived that.

        Measured on momwire's EZNEC corpus: the bases of ground-mounted
        verticals (`GE 1`, `TL 5,1,N,-1`, z = 0) are what this admits, and
        admitting them makes ten decks agree with `momwire.eznec.serve`
        BITWISE. The corpus supplies both negative controls — 0116/0117's
        elevated ends at z = 4.9911 fail the plane test, and 0016-0018's
        z = 0 dipole in free space fails the ground test.

        Same in-plane rule as `NecDeck.free_plane_ends` (nec2c's `conect`
        tolerance), so the two readers agree about what is in the plane."""
        if not ground:
            return False
        w = wires[wi]
        tol = _NEC_SMIN * math.dist(w[2], w[3]) / max(int(w[1]), 1)
        t = knot / w[1]
        z = w[2][2] + (w[3][2] - w[2][2]) * t
        return abs(z) <= tol

    def hosted(wi, seg, edge):
        """``edge``, or 0 when the knot it names is one the port model cannot
        host a network connection at: a lone wire end (`_knot_sharing`), or a
        knot sharing a piece with a source. A virtualized wire has no ends at
        all, so its segment keeps being the node (AK#1577)."""
        if not edge or wi in anchors:
            return edge
        knot = _knot_of(seg, edge)
        lone = (
            (wi, knot) in lone_ends
            and (wi, knot) not in driven_knots
            and not is_a_ground_contact(wi, knot)
        )
        if not lone and not shares_a_piece_with_a_source(wi, knot):
            return edge
        if (wi, knot) not in demoted:
            demoted.append((wi, knot))
        return 0

    def node_key(wi, knot):
        """Physical identity of a knot, to the same 1e-9 grid `_knot_sharing`
        and `_junction_cuts` use — so all three agree which points coincide."""
        w = wires[wi]
        t = knot / w[1]
        return tuple(
            round((a + (b - a) * t) / 1e-9) for a, b in zip(w[2], w[3], strict=True)
        )

    # Every network end already placed, by PHYSICAL NODE (AK#1608 part 2).
    # Filled as the TL and NT loops run, so a later end can see an earlier one.
    claimed_places: dict[tuple, tuple[int, int]] = {}

    def another_port_already_holds_this_node(wi, knot):
        """Does a network end on a DIFFERENT wire already claim this physical
        node? Our model carries one node gap per junction, so a second port
        there cannot be hosted — momwire says so by name: `junction N already
        carries a node gap`.

        This is NOT a cosmetic collision, and the licensed engine is why we
        can say so. `NT 3,-1` and `NT 2,3` are two spellings of one junction,
        and used CONSISTENTLY they are interchangeable: NEC-5 gives 0012
        (both `3,-1`) and 0016 (both `2,3`) bit-identical answers,
        114.4700 + 21.0960j. Deck 0017 MIXES them — one card each way — and
        NEC-5 returns 195.3400 - 57.4580j, a different circuit. So the
        spelling selects which element the port attaches to, and that matters
        the moment two ports meet at one node.

        Canonicalising the two spellings to one (which this code briefly did)
        therefore models the WRONG antenna: it turns 0017 into 0016 and moves
        it from 12.62 % to 55.37 % against NEC-5. Two ports at one junction
        is a real shape we cannot yet host, so it is demoted and reported,
        not silently merged."""
        place = node_key(wi, knot)
        held = claimed_places.get(place)
        return held is not None and held != (wi, knot)

    tls: list[NecTL] = []
    for card in tls_raw:
        wa, sa, at_a, ea = _attach(wires, card, 0, 1, nec5_dialect)
        wb, sb, at_b, eb = _attach(wires, card, 2, 3, nec5_dialect)
        ea, eb = hosted(wa, sa, ea), hosted(wb, sb, eb)
        va, vb = wa in anchors, wb in anchors
        # End admittances G+jB: a conductance-only end becomes a Shunt(1/G),
        # a reactive one (#423) or a virtual-node termination (#427) a fixed
        # 1-port Admittance. See _end_shunt — susceptance is expressible now,
        # so a reactive end no longer sinks the whole TL.
        shunt_r_a, shunt_y_a = _end_shunt(complex(card.f(6), card.f(7)), va)
        shunt_r_b, shunt_y_b = _end_shunt(complex(card.f(8), card.f(9)), vb)
        z0 = card.f(4)
        if z0 == 0.0:
            raise card.error("characteristic impedance must be nonzero")
        length = card.f(5)
        if length == 0.0:
            # NEC: zero length means the straight-line distance between
            # the connection points — the knots themselves on a NEC-5 deck.
            length = math.dist(
                _seg_mid(
                    wires[wa], sa, at_a if at_a is not None else knot_at(wa, sa, ea)
                ),
                _seg_mid(
                    wires[wb], sb, at_b if at_b is not None else knot_at(wb, sb, eb)
                ),
            )
        tls.append(
            NecTL(
                wire_a=wa,
                seg_a=sa,
                wire_b=wb,
                seg_b=sb,
                z0=abs(z0),
                length=length,
                transposed=z0 < 0.0,
                shunt_r_a=shunt_r_a,
                shunt_r_b=shunt_r_b,
                virtual_a=va,
                virtual_b=vb,
                shunt_y_a=shunt_y_a,
                shunt_y_b=shunt_y_b,
                at_a=at_a,
                at_b=at_b,
                edge_a=ea,
                edge_b=eb,
            )
        )
        if va:
            virtualized.add(wa)
        if vb:
            virtualized.add(wb)

    nts: list[NecNT] = []
    for card in nts_raw:
        wa, sa, at_a, ea = _attach(wires, card, 0, 1, nec5_dialect)
        wb, sb, at_b, eb = _attach(wires, card, 2, 3, nec5_dialect)
        ea, eb = hosted(wa, sa, ea), hosted(wb, sb, eb)
        # NEC's NT card is reciprocal: it gives Y11, Y12, Y22 (real+imag each)
        # and Y21 = Y12.
        y11 = complex(card.f(4), card.f(5))
        y12 = complex(card.f(6), card.f(7))
        y22 = complex(card.f(8), card.f(9))
        # An all-zero Y is NOT a no-op (issue #961). nec2c accepts the card
        # and OPEN-circuits both addressed segments — measured 0.68923 −
        # j4651.8 against a no-card control's 0.10161 + j514.86 on the same
        # deck. Skipping it here left the segments UNCUT, i.e. a shorted gap
        # where NEC has an open: a different antenna, silently. So it falls
        # through like any other real-Y card and lands on the resistive pi
        # below with every leg zero — which is exactly the open, because the
        # ports still get CUT and `network()` emits no branch for a None
        # leg. The cutting is the whole content of the card.
        if card.f(5) or card.f(7) or card.f(9):
            # Susceptance anywhere: no resistive pi. Keep the full complex Y —
            # network() emits it as a general Admittance branch (issue #416).
            nts.append(
                NecNT(
                    wire_a=wa,
                    seg_a=sa,
                    wire_b=wb,
                    seg_b=sb,
                    y=((y11, y12), (y12, y22)),
                    at_a=at_a,
                    at_b=at_b,
                    edge_a=ea,
                    edge_b=eb,
                )
            )
            continue
        # A rank-1 real Y is an ideal transformer with a winding resistance
        # (AK#1681) — EZNEC's transformer. Its resistive pi is exact too, but
        # it spells the transformer with a NEGATIVE shunt leg, which a plane
        # cut at that port reads as part of the load.
        xfmr = _rank_one_transformer(y11.real, y12.real, y22.real)
        if xfmr is not None:
            nts.append(
                NecNT(
                    wire_a=wa,
                    seg_a=sa,
                    wire_b=wb,
                    seg_b=sb,
                    xfmr_n=xfmr[0],
                    xfmr_r=xfmr[1],
                    shunt_r_b=1.0 / xfmr[2] if xfmr[2] else None,
                    at_a=at_a,
                    at_b=at_b,
                    edge_a=ea,
                    edge_b=eb,
                )
            )
            continue
        # All-real Y → exact resistive pi: series −Y12 between the ports,
        # shunts Y11+Y12 / Y22+Y12 at each. Real Y is frequency-independent,
        # so this holds at every frequency.
        ys, ya, yb = -y12.real, y11.real + y12.real, y22.real + y12.real
        nts.append(
            NecNT(
                wire_a=wa,
                seg_a=sa,
                wire_b=wb,
                seg_b=sb,
                series_r=1.0 / ys if ys else None,
                shunt_r_a=1.0 / ya if ya else None,
                shunt_r_b=1.0 / yb if yb else None,
                at_a=at_a,
                at_b=at_b,
                edge_a=ea,
                edge_b=eb,
            )
        )

    # Where the networks connect, keyed the way a load addresses the same
    # place: a NEC-2 card names a segment centre, a NEC-5 card a knot
    # (AK#1579), and the two never collide because a deck is one or the other.
    def site(wi, seg, edge):
        return (wi, _knot_of(seg, edge)) if edge else (wi, "seg", seg)

    connected = {site(t.wire_a, t.seg_a, t.edge_a) for t in (*tls, *nts)}
    connected |= {site(t.wire_b, t.seg_b, t.edge_b) for t in (*tls, *nts)}
    # A demoted end still OCCUPIES the knot NEC-5 put it on, so a knot load
    # there is co-located with it exactly as it was before AK#1579 — without
    # this the load would be kept AND the demoted end marked on its segment,
    # which is the #824 collision on one piece.
    demoted_sites = {(wi, knot) for (wi, knot) in demoted}
    connected |= demoted_sites

    dropped_by_symmetry = 0

    def ld_range(tag, sf, st, card):
        """``_segment_range`` under NEC's symmetry-cell rule (#946). On a
        structure with live ``GX``/``GR`` symmetry a load lands on the cell
        and therefore on every copy, or lands outside the cell and is
        destroyed by the same pass — see ``_symmetry_cell_pairs``."""
        pairs = _segment_range(wires, tag, sf, st, card)
        if sym_cell is None:
            return pairs
        kept, dropped = _symmetry_cell_pairs(wires, pairs, sym_cell)
        # Parity with NEC, but not silently: NEC discards these without a
        # word, and a load the user wrote going missing is worth saying.
        # Counted rather than routed through ``skip`` on purpose — this is
        # not a card we failed to express, it is one we express exactly,
        # so it must not read as a partial network (the same reason remote
        # TL anchors get their own field instead of an ignored entry).
        nonlocal dropped_by_symmetry
        dropped_by_symmetry += dropped
        return kept

    loads: list[NecLoad] = []
    loaded: set[tuple[int, int]] = set()
    conductivity: float | None = None
    wire_conductivity: dict[int, float] = {}
    wire_insulation: dict[int, tuple[float, float]] = {}
    wire_conductor_radius: dict[int, float] = {}
    for card in lds_raw:
        ldtyp = card.i(0)
        tag = card.i(1)
        # 4nec2 percentage positions (AK#1496): each end of the range becomes
        # its nearest segment, and a load at ONE position keeps that exact
        # position on the network path.
        psf, pst = card.percent(2), card.percent(3)
        ld_at = None
        if psf is not None or pst is not None:
            sf, at_f = (
                _percent_position(wires, tag, psf, card)[1:]
                if psf is not None
                else (card.i(2), None)
            )
            st, at_t = (
                _percent_position(wires, tag, pst, card)[1:]
                if pst is not None
                else (card.i(3), None)
            )
            if st <= sf and (pst is None or at_t == at_f):
                st, ld_at = sf, at_f
        else:
            sf, st = card.i(2), card.i(3)
        if ldtyp in (0, 1, 4, 6):
            edge = 0
            if nec5_dialect and sf != 0 and psf is None and pst is None:
                # NEC-5 addresses a discrete load as it does EX: I3 is the
                # segment and I4 its END, so the card is ONE load at a knot,
                # never a segment range (AK#1483). I4 = 0 takes EX's sign rule.
                edge = st if st in (1, 2) else (1 if sf < 0 else 2)
                sf = st = abs(sf)
            pairs = ld_range(tag, sf, st, card)
            if len(pairs) > _LD_EXPAND_MAX:
                skip(
                    "LD",
                    f"range spans {len(pairs)} segments — the importer "
                    f"expands at most {_LD_EXPAND_MAX} into per-segment loads",
                )
                continue
            z = None
            if ldtyp == 4:
                # Type 4: a fixed series impedance R + jX (F1=R, F2=X). A pure
                # resistance stays a plain Load(r=R); a reactive one (X != 0,
                # issue #422) becomes a fixed complex-Z Load.
                r, x = card.f(4), card.f(5)
                if x != 0.0:
                    z, r, le, c = complex(r, x), None, None, None
                else:
                    r, le, c = (r or None), None, None
            elif ldtyp == 6:
                # 4nec2's LC-trap extension (issue #444): F1 is the coil's
                # UNLOADED Q (0 → 100, the documented default), F2/F3 = L/C.
                # 4nec2 converts it internally to a parallel RLC whose loss
                # resistance is evaluated at the initial FR card's frequency:
                # R_p = Q·ωL. Same conversion here, so all engines and the
                # nec2c reference (reference_deck does the text-level twin)
                # solve the physics 4nec2 would hand its own engine.
                le = card.f(5) or None
                c = card.f(6) or None
                if le is None:
                    skip("LD", "type 6 LC-trap without inductance")
                    continue
                q = card.f(4) or 100.0
                omega = 2.0 * math.pi * (fr_first_mhz or 299.8) * 1e6
                r = q * omega * le
            else:
                r = card.f(4) or None
                le = card.f(5) or None
                c = card.f(6) or None
            if ldtyp == 1 and r is None and le is None and c is None:
                # Every branch of the parallel RLC is absent: Y = 0, no Z.
                # Dropping it read as a short; momwire refuses it too.
                raise card.error(
                    f"LD 1 with R = L = C = 0 (tag {tag}, segments {sf} to {st}) "
                    "is a parallel load with every element zero, which has no "
                    "defined impedance, so the deck is refused rather than read "
                    "as a short or an open. Delete the card if no load is meant, "
                    "or give it its element values"
                )
            if r is None and le is None and c is None and z is None:
                continue  # zero-valued load — a no-op
            pin = ldtyp == 4 and abs(complex(card.f(4), card.f(5))) >= _VIRTUAL_PIN_OHMS
            for pair in pairs:
                if pair[0] in virtual_segments and (
                    pin or pair[0] not in named_virtual
                ):
                    # The idiom's own open-circuit pin (AK#1577), not a load
                    # on geometry: the segment it opens is becoming a circuit
                    # node. Kept as the node's residual admittance rather
                    # than reported as a card we could not express.
                    virtual_pins.append(
                        (*pair, z if z is not None else complex(r or 0.0, 0.0))
                    )
                    continue
                here = site(*pair, edge)
                at_connection = here in connected
                if at_connection and here in demoted_sites:
                    # The line that named this site was DEMOTED to its
                    # segment centre (`hosted`), so in our model it no longer
                    # sits on the knot this load is on: there is no single
                    # node to put a series element in front of. Modelling it
                    # anyway would leave the series branch dangling and the
                    # line still attached straight to the wire — a silently
                    # different circuit. Refused until the demotion goes
                    # (AK#1608 part 2); the two defects meet only here.
                    skip(
                        "LD",
                        "load at a TL/NT connection whose end was demoted to "
                        "a segment centre — the line and the load no longer "
                        "share a node",
                    )
                    continue
                # At a TL/NT connection point every load is a series element
                # between the wire's port and the node the lines moved to
                # (AK#1584), a PARALLEL RLC included (built as its R, L and C
                # side by side between the same two nodes), and several loads
                # on one site chain in series, NEC's own rule (AK#1708)
                # (`_connection_load`). Both used to be refused: a parallel
                # RLC, and a second load (EZNEC's unun models, AC6LA
                # 2026-11-04).
                where = (*pair, edge)
                # A second load on one segment ADDS in series (AK#1708): nec2c
                # and the licensed NEC-5 both print "LOADED TWICE - IMPEDANCES
                # ADDED" and answer the single summed load to the digit, in
                # either card order and for a parallel trap beside a series C.
                # Both land on one port, and the network's Loads on one port
                # are one series termination (momwire's reducer; the native
                # NEC writers emit both cards, which NEC adds the same way).
                loaded.add(where)
                loads.append(
                    NecLoad(
                        pair[0],
                        pair[1],
                        r,
                        le,
                        c,
                        ldtyp in (1, 6),
                        z=z,
                        # On a virtual wire the segment IS the node; the end
                        # a NEC-5 card names there is not a place (AK#1577).
                        edge=0 if pair[0] in virtual_segments else edge,
                        at=ld_at if len(pairs) == 1 else None,
                        at_connection=at_connection,
                    )
                )
        elif ldtyp == 2:
            # AK's own writers spell a jacket as the a'+L' pair (issue #1523,
            # engines._nec_wire.nec_wire_material): GW carries the fattened
            # equivalent radius a', and F2 here is the jacket's series
            # inductance L' [H/m] alone (F1 = F3 = 0). A real capture can
            # carry a nonzero F1 too (the wire's own per-length resistance,
            # e.g. EZNEC's own R' at its design frequency) — that is not
            # the jacket's dielectric loss at one frequency, written as a series
            # resistance (`engines._nec_wire`'s docstring, AK#1997), which this
            # reader does not turn back into a loss tangent. It is dropped and
            # named: the wire's own loss is LD 5 / WireSpec conductivity, a
            # separate card, not this one. A nonzero F3 (C')
            # is genuine distributed capacitance the pair never writes, so
            # it is the discriminator that keeps a true distributed-RLC LD 2
            # from being misread as a jacket.
            _r_per_len, l_ins, c_per_len = card.f(4), card.f(5), card.f(6)
            if c_per_len != 0.0 or l_ins <= 0.0:
                # A nonzero C' is genuine distributed capacitance the pair
                # never writes — real LD 3/general-RLC territory, not this
                # shape. l_ins <= 0 is the same tell: the pair always writes
                # a positive L' (a jacket only ever ADDS inductance), so
                # nothing here is worth the range/whole-wire work below.
                skip("LD", "type 2 distributed per-metre loading is not translated")
                continue
            pairs = ld_range(tag, sf, st, card)
            by_wire: dict[int, set[int]] = {}
            for wi, s in pairs:
                by_wire.setdefault(wi, set()).add(s)
            if not all(
                segs == set(range(1, wires[wi][1] + 1)) for wi, segs in by_wire.items()
            ):
                skip(
                    "LD",
                    "type 2 distributed per-metre loading is not translated "
                    "on a partial-wire segment range — per-wire specs cover "
                    "whole wires only",
                )
                continue
            # Momwire is a heavy, compiled optional dependency (accelerator
            # .so); nec_import must stay importable without it, so this is
            # pulled in only for a deck that actually carries a jacket pair
            # to invert.
            from .engines._nec_wire import (  # noqa: PLC0415
                jacket_from_equivalent_radius,
                jacket_resting_at,
            )

            for wi in by_wire:
                inverted = jacket_from_equivalent_radius(wires[wi][4], l_ins)
                if inverted is None:
                    # Defensive only: l_ins > 0 already guarantees a smaller
                    # conductor radius than this wire's own GW radius (see
                    # the module docstring's identity) for any positive GW
                    # radius, so this fires only on a malformed GW radius —
                    # not a case this corpus produces, but not a card to
                    # silently misread either.
                    skip(
                        "LD",
                        "type 2 inductance does not invert to a smaller "
                        "conductor radius on this wire's GW radius — not "
                        "read as a jacket pair",
                    )
                    continue
                p1, p2 = wires[wi][2], wires[wi][3]
                if ground and p1[2] == p2[2]:
                    # A jacketed wire laid alongside the ground: read the
                    # member of the family that rests on it rather than the
                    # canonical one, which may sink into it (AK#2355).
                    resting = jacket_resting_at(wires[wi][4], l_ins, p1[2])
                    if resting is not None:
                        inverted = resting
                radius, insulation_radius, eps_r = inverted
                wire_conductor_radius[wi] = radius
                wire_insulation[wi] = (insulation_radius, eps_r)
            if _r_per_len != 0.0:
                # The jacket IS translated; R' is the part of the card that
                # is not, and this module's contract is that what cannot be
                # expressed is named rather than dropped in silence (module
                # docstring). EZNEC writes it for a lossy dielectric --
                # capture 0219 carries 1.655357 ohm/m from a Loss Tan of
                # 0.01 -- and this reader opens the jacket lossless (AK#1997).
                # Reported per card, once.
                skip(
                    "LD",
                    "a jacket pair's per-metre resistance R' is dielectric "
                    "loss this reader does not carry and was dropped; "
                    "the jacket inductance on this card WAS applied",
                )
        elif ldtyp == 3:
            skip("LD", "type 3 distributed per-metre loading is not translated")
        elif ldtyp == 5:
            if tag == 0 and sf == 0:
                conductivity = card.f(4)
            else:
                # Ranged conductivity (issue #388): whole wires can carry
                # their own WireSpec conductivity, so a range that covers
                # each touched wire in full translates per wire (NEC's
                # last-card-wins per segment becomes last-wins per wire).
                pairs = ld_range(tag, sf, st, card)
                by_wire: dict[int, set[int]] = {}
                for wi, s in pairs:
                    by_wire.setdefault(wi, set()).add(s)
                if all(
                    segs == set(range(1, wires[wi][1] + 1))
                    for wi, segs in by_wire.items()
                ):
                    for wi in by_wire:
                        wire_conductivity[wi] = card.f(4)
                else:
                    skip(
                        "LD",
                        "type 5 conductivity on a partial-wire segment "
                        "range — per-wire specs cover whole wires only",
                    )
        elif ldtyp == 7:
            # 4nec2's insulated-wire extension (issue #447; NEC proper has
            # no such type — nec2c aborts with IMPROPER LOAD TYPE): F1 is
            # the jacket's relative permittivity, F2 its outer radius in
            # metres (either may be an SY expression, e.g. `w1/2`).
            # WireSpec carries exactly this dielectric-jacket model (the
            # lossy-wire arc), so a range that covers each touched wire in
            # full translates per wire like the ranged LD 5 conductivity —
            # last card wins per wire.
            eps_r, b = card.f(4), card.f(5)
            if b <= 0.0 or eps_r <= 1.0:
                continue  # no jacket, or a vacuum one — electrically a no-op
            pairs = ld_range(tag, sf, st, card)
            by_wire = {}
            for wi, s in pairs:
                by_wire.setdefault(wi, set()).add(s)
            if not all(
                segs == set(range(1, wires[wi][1] + 1)) for wi, segs in by_wire.items()
            ):
                skip(
                    "LD",
                    "type 7 insulation on a partial-wire segment "
                    "range — per-wire specs cover whole wires only",
                )
                continue
            for wi in by_wire:
                if b <= wires[wi][4]:
                    # A jacket that doesn't clear the conductor is a deck
                    # bug; the engines would reject the spec outright, so
                    # leave the wire bare and say why.
                    skip(
                        "LD",
                        "type 7 insulation whose outer radius does not "
                        "exceed the wire's conductor radius",
                    )
                    continue
                wire_insulation[wi] = (b, eps_r)
        else:
            skip("LD", f"type {ldtyp} is not recognised")

    for card in is_raw:
        # NEC-4's insulated-sheath card, in the spelling SimNEC's NECSource
        # emits — ``IS 0 tag first last  eps_r sigma b`` (issue #873; format
        # string pinned in the 2026-08-08 execute-grammar doc §16.6): F1 the
        # jacket's relative permittivity, F2 its conductivity, F3 its outer
        # radius in metres. Same per-wire WireSpec jacket as 4nec2's LD 7
        # (#447), same whole-wire constraint, last card wins per wire (and,
        # deck-order aside, an IS beats an LD 7 on the same wire because it
        # translates after the LD loop). momwire's jacket model is a lossless
        # dielectric (King quasi-static L', momwire#131), so a conductive
        # sheath stays unmodelled BY NAME rather than silently dropping F2.
        tag, sf, st = card.i(1), card.i(2), card.i(3)
        eps_r, sigma, b = card.f(4), card.f(5), card.f(6)
        if sigma != 0.0:
            skip(
                "IS",
                "a conductive sheath (F2 != 0) is not modelled — the "
                "jacket loading is a lossless dielectric",
            )
            continue
        if b <= 0.0 or eps_r <= 1.0:
            continue  # no jacket, or a vacuum one — electrically a no-op
        pairs = _segment_range(wires, tag, sf, st, card)
        by_wire = {}
        for wi, s in pairs:
            by_wire.setdefault(wi, set()).add(s)
        if not all(
            segs == set(range(1, wires[wi][1] + 1)) for wi, segs in by_wire.items()
        ):
            skip(
                "IS",
                "insulation on a partial-wire segment range — per-wire "
                "specs cover whole wires only",
            )
            continue
        for wi in by_wire:
            if b <= wires[wi][4]:
                skip(
                    "IS",
                    "insulation whose outer radius does not exceed the "
                    "wire's conductor radius",
                )
                continue
            wire_insulation[wi] = (b, eps_r)

    # A jacket pair's LD 5 is the writer's σ′ = σ·(a/a′)², not the metal's σ
    # (`engines._nec_wire.nec_wire_material`; EZNEC's NEC-5 export says the
    # same, "LD 5 modified for wire insulation"). Once the pair inverts back
    # to the conductor radius a, the conductivity goes back to σ too, or
    # every writer scales it a second time: a jacketed NEC-5 deck read here
    # solved ~8 % from the same deck on the NEC-5 binary (AK#2197).
    for wi, a in wire_conductor_radius.items():
        a_eq = wires[wi][4]
        sigma = wire_conductivity.get(wi, conductivity)
        if sigma is not None and a > 0.0:
            wire_conductivity[wi] = sigma * (a_eq / a) ** 2

    return (
        tuple(loads),
        tuple(tls),
        tuple(nts),
        conductivity,
        tuple(sorted(wire_conductivity.items())),
        tuple(sorted(wire_insulation.items())),
        tuple(sorted(wire_conductor_radius.items())),
        detail,
        skipped,
        frozenset(virtualized),
        frozenset(virtual_segments),
        tuple(virtual_pins),
        dropped_by_symmetry,
        tuple(demoted),
    )


# nec2c's `conect` contact tolerance, momwire's `_SMIN`: an end is AT a point
# when it lies within SMIN of its own segment length (antennaknobs#1460).
_NEC_SMIN = 1.0e-3


def ge_minus_one_contact_refusal(deck, ground):
    """The refusal message for a `GE -1` deck with a FREE wire end in the
    ground plane under an APPLIED ground, else None (antennaknobs#1460).

    `GE -1` declares the plane without the ground-contact current expansion,
    and every engine here serves the interpolated (`GE 1`) contact, so serving
    such an end would be a silently different answer: nec2c prints 39.8+23.3j
    and 57-4012j for the two readings of a grounded quarter-wave (momwire#489).
    A crossing junction is not a contact end (`NecDeck.free_plane_ends`). The
    message is momwire's deck reader's, word for word.

    `ground` is the engine's RESOLVED ground, and None or "free" is free space,
    with no image to disagree about. The engines call this at construction
    (`SimulationEngine._refuse_ge_minus_one_contact`), not the parser: the CLI's
    `--ground` and the app's ground switch apply a ground after parsing.
    """
    if deck is None or ground is None or ground == "free":
        return None
    if deck.ground_contact_interpolates:
        return None
    ends = deck.free_plane_ends()
    if not ends:
        return None
    i, name = ends[0]
    w = deck.wires[i]
    z = float((w.p1 if name == "p1" else w.p2)[2])
    return (
        f"GE -1 declares the ground plane without the "
        f"ground-contact current expansion, and wire "
        f"{w.tag}'s end stands in the plane "
        f"(z = {z:g}); this engine serves "
        f"the interpolated (GE 1) contact only — "
        f"write GE 1, or lift the wire clear of the "
        f"plane"
    )


def _nofile_gn_line(text: str) -> int | None:
    """The line of the first ``GN`` card whose last field is ``NOFILE``, or
    None: read ahead of the card loop, because it decides how an ``EX`` read
    before it addresses its segment."""
    for line_no, raw in _logical_lines(text):
        s = raw.strip()
        if not s or s.startswith("'") or s[:2].upper() in ("CM", "CE"):
            continue
        s = _card_code(s)
        if s[:2].upper() == "EN":
            return None
        # The card loop's own field split: EZNEC writes ``GN 2,0,0,...,NOFILE``
        # with commas, which a whitespace split reads as one field.
        if s[:2].upper() == "GN" and _split_card_fields(s)[-1].upper() == "NOFILE":
            return line_no
    return None


def _literal(token: str) -> float | None:
    """A card field written as a plain number, else None (an SY expression
    or a 4nec2 percentage cannot be judged before the card loop)."""
    try:
        return float(token)
    except ValueError:
        return None


def _gh_nec45_short_form(vals) -> bool:
    """An eight-field ``GH`` that NEC-4/NEC-5's layout reads whole and NEC-2's
    cannot (AK#2125): ISPX left blank (0, a helix), so NEC-2's RAD is blank
    too, while the two wire radii NEC-4 reads in F5/F6 are there -- positive
    and thinner than the helix (a NEC-2 card missing only its RAD carries its
    end radii A2/B2 there, the size of the helix's own). Seven fields is a
    NEC-2 card missing its radius; NEC-4's reading lacks WR2 there too.
    ``vals`` are the literal fields after the mnemonic, None where a field is
    an SY expression (left to the card loop)."""
    if len(vals) != 8 or any(v is None for v in vals[2:8]):
        return False
    hr = max(abs(vals[4]), abs(vals[5]))
    return all(0.0 < w < hr for w in (vals[6], vals[7]))


def _nec4_layout_lean(text: str) -> tuple[int, str, bool] | None:
    """``(line, mnemonic, leans)`` of the first card only NEC-4/NEC-5's layout
    can spell, or None (AK#1296, AK#1297; Steve's option (b), 2026-10-04).
    ``leans`` is False when something in the deck says NEC-5 outright: the
    card still takes the NEC-4/5 layout, but no longer leans NEC-4.

    Read ahead of the card loop, as `_nofile_gn_line` is, because it decides
    how an ``EX`` read before the card addresses its segment. The cards:

    - ``GH`` whose ninth field is a literal zero: NEC-2's RAD, which NEC-2
      cannot spell, and NEC-4's ISPX = 0 (a log spiral or a helix). ISPX = 1
      reads in NEC-2 as a 1 m wire radius, so it is no tell. So is one that
      stops at eight fields with NEC-4's wire radii in place
      (`_gh_nec45_short_form`, AK#2125: EZNEC's NEC-4.2 probe decks);
    - ``GC 1`` / ``GC 2`` with I2 = 0: NEC-4's fixed-length forms; NEC-2's GC
      has no IX.

    Both dialects that spell them, NEC-4 and NEC-5, share the layout, so the
    card leans NEC-4 (the dialect of the decks that carry it) and yields to
    any NEC-5 marker: a whole-comment ``CM NEC-5``, EZNEC's NEC-5 stamp, or
    an ``EX`` in NEC-5's segment-end form (type 4, a negative segment, or
    I4 = 2). Fields are split as the card loop splits them, commas included.
    Only literal numbers are judged; a field written as an SY expression is
    left to the card loop, which refuses a NEC-4 layout read as NEC-2 by
    name."""
    lean: tuple[int, str] | None = None
    nec5 = False
    for line_no, raw in _logical_lines(text):
        s = raw.strip()
        if not s or s.startswith("'"):
            continue
        if s[:2].upper() == "CM":
            body = s[2:].strip()
            try:
                stamp = _eznec_stamp_dialect(body, "")
            except ValueError:
                stamp = None
            if body.upper() in ("NEC-5", "NEC5") or stamp == "nec5":
                nec5 = True
            continue
        if s[:2].upper() == "CE":
            continue
        s = _card_code(s)
        if not s:
            continue
        tokens = _split_card_fields(s)
        if (
            len(tokens[0]) > 2
            and tokens[0][:2].isalpha()
            and tokens[0][2] in "0123456789.+-"
        ):
            tokens = [tokens[0][:2], tokens[0][2:], *tokens[1:]]
        mnemonic = tokens[0].upper()
        if mnemonic == "EN":
            break
        fields = [_literal(t) for t in tokens[1:]]

        def field(k, fields=fields):
            return fields[k] if k < len(fields) else 0.0

        if mnemonic == "EX":
            if field(0) == 4 or (field(2) or 0.0) < 0 or field(3) == 2:
                nec5 = True
        elif lean is None and mnemonic == "GH":
            if (len(fields) >= 9 and fields[8] == 0.0) or _gh_nec45_short_form(fields):
                lean = (line_no, "GH")
        elif lean is None and mnemonic == "GC":
            if field(0) in (1.0, 2.0) and field(1) == 0.0:
                lean = (line_no, "GC")
    return None if lean is None else (*lean, not nec5)


def _gn3_buried_wire(deck: NecDeck) -> int | None:
    """The tag of the first wire below the ground plane of a deck that
    detection reads as NEC-2 for want of a marker and whose ground card is
    ``GN 3``, else None
    (AK#1982). Such a deck's GN 3 can only be NEC-4's: 4nec2's MININEC
    ground is perfect for the currents and holds no buried wire."""
    if deck.dialect_detected != "nec2" or deck.dialect_detected_reason != _NO_MARKER:
        return None
    if deck.ground_card != "GN 3":
        return None
    for w in deck.wires:
        if min(w.p1[2], w.p2[2]) < 0.0:
            return w.tag
    return None


def _eznec_nec2_stamp_line(text: str) -> int | None:
    """The line of EZNEC's writer stamp naming its NEC-2 format
    (``! Written by EZNEC/Pro+ v. 7.0 in NEC-2 format.``), else None."""
    for line_no, raw in _logical_lines(text):
        s = raw.strip()
        if s[:2].upper() != "CM":
            continue
        try:
            if _eznec_stamp_dialect(s[2:].strip(), "") == "nec2":
                return line_no
        except ValueError:
            continue
    return None


def _gn3_eznec_stamp(deck: NecDeck, text: str) -> int | None:
    """The line of EZNEC's NEC-2 stamp on a deck that detection reads as
    NEC-2 for want of a marker and whose ground card is ``GN 3``, else None
    (AK#1993).

    EZNEC writes ``GN 3`` for one ground only, its 'Extended Accuracy' real
    ground, which is NEC-4's Sommerfeld, and writes it so in its NEC-2 export
    as well as its NEC-4.2 one (sitting 2026-10-12: Basic-NEC5-Dipole and
    40m-15m, both exports). Its MININEC-type ground is ``GN 1`` and a ``GD``
    (AK#1655), under a warning comment of its own. So the stamp settles
    which ``GN 3`` the deck means, as a buried wire does (AK#1982). Every
    one of the sitting's 92 exports carries the stamp; a 4nec2 deck carries
    none."""
    if deck.dialect_detected != "nec2" or deck.dialect_detected_reason != _NO_MARKER:
        return None
    if deck.ground_card != "GN 3":
        return None
    return _eznec_nec2_stamp_line(text)


def nec5_offer(deck: NecDeck, text: str, *, name: str = "NEC deck") -> bool:
    """Whether to offer reading ``deck`` as NEC-5 (AK#2397; Steve, 12-18:
    content detection plus a one-line "open as NEC-5?" offer for an untagged
    deck).

    True when the deck is `NecDeck.untagged` (read as NEC-2 only because
    nothing says otherwise) and ``text`` also reads as NEC-5, so taking the
    offer opens a design rather than a refusal. The default reading is
    unchanged: the offer is the reader's to take. A deck with a tell either
    way, or one the reader already chose a dialect for, gets no offer.
    EZNEC's NEC-2 stamp is such a tell, though detection records no reason
    for it (it reads NEC-2 either way), so it is looked for here."""
    if not deck.untagged or _eznec_nec2_stamp_line(text) is not None:
        return False
    try:
        parse_nec(text, name=name, network=True, dialect="nec5")
    except Exception:  # noqa: BLE001 — a probe: a deck that does not read as NEC-5 gets no offer; it opened as NEC-2 already
        return False
    return True


def parse_nec(
    text: str,
    *,
    name: str = "NEC deck",
    network: bool = False,
    virtualize_anchors: bool = True,
    sy_overrides: Mapping[str, float] | None = None,
    limits: GeometryLimits | None = None,
    dialect: str | None = None,
    virtual_wires: Collection[int] = (),
    _gn3_probe: bool = True,
) -> NecDeck:
    """Parse the text of a NEC2 card deck into a :class:`NecDeck`.

    ``network=True`` additionally translates the deck's expressible LD/TL/NT
    cards into ``deck.network()`` branches instead of recording them in
    ``ignored`` — see the module docstring for exactly what translates.

    ``virtualize_anchors`` (network mode only, default on) replaces a wire
    that is a circuit artifact rather than an antenna with ``PortVirtual``
    circuit nodes, and drops it from ``wire_tuples()``. Two idioms:

    - issue #427's remote TL anchor — a 1-segment wire ≫10 λ from everything
      else, referenced only to give a TL card a far-end segment. Its TL end
      becomes an ideal open, or a 1-port ``Admittance`` for a shorted-stub
      far-Y;
    - AK#1577's EZNEC virtual wire — the same parking trick with SEVERAL
      segments, each one a node the deck's ``NT``/``TL`` cards and its ``EX``
      address, pinned open with ``LD 4 … 1.E+10``. That is how EZNEC spells a
      source behind a transformer or a transmission line.

    Set it ``False`` to model such wires as real geometry.

    ``virtual_wires`` names (by tag) wires the deck's WRITER knows are its
    virtual wire -- the ``.ez`` import, which rebuilds EZNEC's (AK#1991).
    They are read as circuit nodes whatever loads they carry: a load there
    is an element at the node, where the detector would read it as a real
    wire. A pin (``LD 4`` of at least 1e9 Ω) stays a pin.

    ``sy_overrides`` (AK#1705) sets SY symbols by case-insensitive name: the
    named symbol takes that value at its definition, and every later symbol
    and card field is evaluated from it, exactly as if the deck's text had
    been edited there. A name the deck does not define, or defines more than
    once, is refused. ``classify_sy`` says which symbols are knobs.

    ``limits`` (opened decks) bounds the structure: each geometry card's growth is
    checked before it runs, the totals after the last (`GeometryLimits`).

    ``dialect`` overrides the detected dialect: ``"nec5"`` reads the deck as
    a declared NEC-5 deck (as a ``CM NEC-5`` would), ``"nec2"`` as NEC-2 even
    when a comment declares NEC-5, ``"nec4"`` as NEC-4.2 (NEC-2's segment
    centres; ``GN 3`` is Sommerfeld, and a ``GN`` ground-table file name is
    accepted and not read) as EZNEC's NEC-4.2 stamp would; None (the
    default) detects it. A deck whose cards only one dialect can spell is
    refused by name under the other: NEC-5's segment-end ``EX`` (a negative
    segment, ``I4 = 2``, ``EX 4``) under ``"nec2"`` and ``"nec4"``, 4nec2's
    percentage position under ``"nec5"``. A ``GN ... NOFILE`` is not refused
    under ``"nec2"`` — NEC-4.2 writes it too.
    Either way the deck records what it was read as and why
    (``dialect``, ``dialect_reason``, ``dialect_detected``,
    ``dialect_note()``).

    A ``GN 3`` deck with no other marker reads as NEC-2, where ``GN 3`` is
    4nec2's MININEC ground, unless a wire runs below the ground: that ground
    cannot hold one, and only NEC-4's ``GN 3`` (Sommerfeld) models the deck
    as written, so detection reads it as NEC-4 and says why (AK#1982,
    G8HUL), or unless EZNEC's NEC-2 stamp says EZNEC wrote it: EZNEC's
    ``GN 3`` is always NEC-4's (AK#1993). A reader's chosen dialect, or a
    keyed ``CM engine=`` declaration, still wins.

    Raises ``ValueError`` (with ``name`` and the line number) on cards that
    are malformed or describe things antennaknobs cannot model — patches,
    tapered wires, plane-wave or current-source excitation.
    """
    if _gn3_probe and dialect is None:
        # AK#1987: a keyed declaration says what the deck is, so it is read
        # as that dialect, as if a reader had chosen it, with the declaration
        # as the reason. It outranks every guess below, the GN 3 one included.
        declared = _keyed_declaration(text, name)
        if declared is not None:
            words = f"a CM {declared[2]} card on line {declared[1]}"
            deck = parse_nec(
                text,
                name=name,
                network=network,
                virtualize_anchors=virtualize_anchors,
                sy_overrides=sy_overrides,
                limits=limits,
                dialect=declared[0],
                virtual_wires=virtual_wires,
                _gn3_probe=False,
            )
            return replace(
                deck,
                dialect_chosen=None,
                dialect_reason=words,
                dialect_detected=declared[0],
                dialect_detected_reason=words,
            )
    if _gn3_probe:
        # AK#1982: settle GN 3's two meanings by the geometry, which only the
        # parsed deck knows (its wires after every SY, GM and GX). NEC-2 and
        # NEC-4 address sources and loads alike, so a second parse as NEC-4
        # changes the ground, the EK reading and the cards NEC-4 spells, and
        # nothing about where a feed lands. A chosen dialect is kept; only
        # what detection would have read changes.
        kw = dict(
            name=name,
            network=network,
            virtualize_anchors=virtualize_anchors,
            sy_overrides=sy_overrides,
            limits=limits,
            virtual_wires=virtual_wires,
        )
        deck = parse_nec(text, **kw, dialect=dialect, _gn3_probe=False)
        # AK#1993: EZNEC's NEC-2 stamp settles it too, by the writer.
        buried = _gn3_buried_wire(deck)
        stamp = None if buried is not None else _gn3_eznec_stamp(deck, text)
        if buried is None and stamp is None:
            return deck
        if buried is not None:
            reason = (
                f"the GN card is type 3 and wire {buried} runs below the ground: "
                "only NEC-4's GN 3 (Sommerfeld) can model a buried wire, where "
                "4nec2's GN 3 is a MININEC ground"
            )
        else:
            reason = (
                f"EZNEC's stamp on line {stamp} says NEC-2 format and the GN "
                "card is type 3: EZNEC writes GN 3 only for NEC-4's GN 3 "
                "(Sommerfeld), where 4nec2's GN 3 is a MININEC ground"
            )
        if dialect is None:
            deck = replace(
                parse_nec(text, **kw, dialect="nec4", _gn3_probe=False),
                dialect_chosen=None,
                dialect_reason=reason,
            )
        return replace(deck, dialect_detected="nec4", dialect_detected_reason=reason)
    wires: list[list] = []
    comments: list[str] = []
    ignored: set[str] = set()
    feeds_raw: list[tuple] = []
    # AK#2029: an EX card after an execute request (XQ, RP, NE, NH) starts the
    # next run's excitation set, which NEC solves as a separate case of the
    # same structure. The app models one case, the first run's, so a later
    # run's EX cards are counted for the import note instead of becoming
    # ports of their own.
    executed = False
    run = 0
    later_run_ex: list[tuple[int, str]] = []
    lds_raw: list[_Card] = []
    is_raw: list[_Card] = []
    tls_raw: list[_Card] = []
    nts_raw: list[_Card] = []
    freq_mhz: tuple[float, float] | None = None
    fr_first_mhz: float | None = None
    freq_grid: tuple[str, float] | None = None
    ground = False
    ground_contact_interpolates = True
    ground_spec, ground_method = None, None
    ground_card = None
    # The last GD card since the last GN (AK#1655), resolved after the loop
    # because what it means is the dialect's, and the dialect is only settled
    # there. A GN resets it in both dialects: NEC-2's GN clears the second
    # medium, and in NEC-5 the last ground card wins.
    gd_card: _Card | None = None
    if dialect not in (None, *DIALECTS):
        raise ValueError(
            f"{name}: dialect must be one of {', '.join(DIALECTS)} or None "
            f"(detect), not {dialect!r}"
        )
    nec5_dialect = False
    # A `CM NEC-5` card declares the deck NEC-5 (AK#1476). It is the only
    # way a deck with no NOFILE and no explicit EX end field can say so.
    # A reader who CHOSE NEC-5 declares it for the deck.
    nec5_declared = dialect == "nec5"
    # NEC-4(.2): NEC-2's segment-CENTRE addressing with NEC-4's own cards --
    # GN 3 is its newer Sommerfeld, and a GN may name a tabulated-ground
    # file, which is a cache and is not read. EZNEC's NEC-4.2 stamp declares
    # it, as does a reader who chose it.
    nec4_declared = dialect == "nec4"
    # The first tell auto-detection reads, ``(dialect, words the app
    # shows)``: recorded whether or not a chosen dialect overrides it, so a
    # note can say what detection would have done.
    tell: tuple[str, str] | None = None
    # A GN card's tabulated-ground file a NEC-4 reading did not read.
    ground_file: str | None = None
    # A GN ending NOFILE rules NEC-2 out but does not say which of NEC-4 and
    # NEC-5 wrote the deck: both do. With no other marker the deck reads as
    # NEC-5 throughout -- sources included, so an EX read before the GN card
    # needs to know it is coming -- and the note says the choice was a
    # default. `weak` is that reason; `tell` is an unambiguous marker.
    nofile_line = None if dialect is not None else _nofile_gn_line(text)
    weak: str | None = None
    # A GH or GC only NEC-4/NEC-5's layout spells leans NEC-4 (AK#1296,
    # AK#1297): it rules NEC-2 out like NOFILE, and unlike NOFILE it names the
    # dialect whose decks carry it, so it outranks NOFILE and yields only to
    # an unambiguous marker. Computed whether or not a reader chose the
    # dialect, so the note can say what detection would have done.
    lean = _nec4_layout_lean(text)
    lean_reason = (
        None
        if lean is None or not lean[2]
        else (
            f"the {lean[1]} card on line {lean[0]} uses NEC-4's layout, which "
            "NEC-5 shares, and nothing else in the deck says which — choose "
            "Read as NEC-5 if it came from a NEC-5 program"
        )
    )
    if dialect is None and lean is not None and lean[2]:
        nec4_declared = True
    # ...or why detection would have refused the deck, when a chosen dialect
    # is what let it read.
    refused: str | None = None
    extended_kernel = False
    ek_card_seen = False
    syms: dict[str, float] = {}  # SY symbol table (#417)
    overrides = _lower_overrides(sy_overrides)
    sy_used: dict[str, int] = {}
    sym_cell: int | None = None  # GX/GR symmetry cell, in segments (#946)

    geometry = {
        "GW": _gw,
        "GC": _gc,
        "GA": _ga,
        "GH": _gh,
        "CW": _cw,
        "GM": _gm,
        "GX": _gx,
        "GR": _gr,
        "GS": _gs,
    }

    for line_no, raw in _logical_lines(text):
        stripped = raw.strip()
        if not stripped:
            continue
        where = f"{name}, line {line_no}"
        # 4nec2 comment convention (#418): a leading ' comments out the
        # whole line (including commented-out cards, `'GW ...`); anywhere
        # else ' starts an end-of-line comment, as NEC-4/NEC-5's ! does after
        # a card's fields (AK#2021, `_card_code`). CM/CE lines are exempt —
        # their free text legitimately contains apostrophes (and EZNEC's
        # stamp a !).
        if stripped.startswith("'"):
            continue
        if stripped[:2].upper() == "CM":
            # NEC identifies cards by the first two columns, so a glued
            # "CMtext..." is a comment too (wild decks write "cmRP ..." to
            # comment out cards). Tolerated after CE as well (#418).
            text = stripped[2:].strip()
            comments.append(text)
            # Either the whole comment is the declaration — a comment that
            # merely mentions NEC-5 ("converted from a NEC-5 deck") is prose,
            # not a dialect (AK#1476) — or it is EZNEC's writer stamp naming
            # the format it wrote (AK#1579), which refuses by name for a
            # writer we have never captured.
            if text.upper() in ("NEC-5", "NEC5"):
                said = ("nec5", f"a CM NEC-5 card on line {line_no}")
            elif text.upper() in _CM_NEC4:
                # NEC-4's declaration, by the same whole-comment rule: what
                # antennaknobs' own NEC-4.2 writer stamps (`nec_export`).
                said = ("nec4", f"a CM {text} card on line {line_no}")
            else:
                try:
                    stamp = _eznec_stamp_dialect(text, where)
                except ValueError:
                    # A writer we have no capture for: detection refuses to
                    # guess, but a reader who chose the dialect has answered
                    # the question the refusal asks.
                    if dialect is None:
                        raise
                    refused = refused or (
                        f"EZNEC's stamp on line {line_no} names a format "
                        "it has no capture for"
                    )
                    stamp = None
                said = (
                    (
                        stamp,
                        f"EZNEC's stamp on line {line_no} says "
                        f"{_DIALECT_STAMP_WORD[stamp]} format",
                    )
                    if stamp in ("nec4", "nec5")
                    else None
                )
            if said is not None:
                tell = tell or said
                if dialect is None and said[0] == "nec5":
                    nec5_declared = True
                elif dialect is None:
                    nec4_declared = True
            continue
        if stripped[:2].upper() == "CE":
            # Like CM, identified by its first two columns: "CEFOR THIS RUN"
            # is the end-of-comments card with its text glued on (#1272).
            continue
        stripped = _card_code(stripped)
        if not stripped:
            continue
        # Cards are free-format in practice: mnemonic, then numbers separated
        # by spaces and/or commas (parentheses and tab fields kept whole).
        tokens = _split_card_fields(stripped)
        # Fused mnemonics (#418): ARRL-era decks glue the mnemonic to the
        # first field ("GW1,8,...", "GE1", "EX5,1,..."). Split when two
        # alphabetic characters run straight into a number.
        if (
            len(tokens[0]) > 2
            and tokens[0][:2].isalpha()
            and tokens[0][2] in "0123456789.+-"
        ):
            tokens = [tokens[0][:2], tokens[0][2:], *tokens[1:]]
        mnemonic = tokens[0].upper()
        if len(mnemonic) != 2 or not mnemonic.isalpha():
            raise ValueError(
                f"{where}: expected a NEC card mnemonic, got {tokens[0]!r}"
            )

        if mnemonic == "EN":
            break
        if mnemonic == "NX":
            # Next-structure terminator (#1275): the first structure is
            # complete at this point (it follows an RP/WG/XQ), so import it
            # and stop, saying so in the skipped note rather than silently
            # dropping the second antenna.
            ignored.add(mnemonic)
            break
        if mnemonic == "SY":
            # 4nec2 symbolic variables (#417): bind name=expr (possibly
            # several per card, possibly with a trailing ' comment) into the
            # symbol table consulted by every later card field.
            _define_sy(stripped[2:], syms, where, overrides, sy_used)
            continue
        if mnemonic == "SP":
            # Refused either way — antennaknobs models wires only — but by the
            # right name. A NEC-2-form patch in a deck read as NEC-5 is a
            # DIALECT error: stock NEC5CL reads those cards as spheres and
            # solves the remaining wires with no box at all (#1337, from the
            # manual's Example 4).
            raise ValueError(
                f"{where}: this deck uses {_SP_BY_FORM[classify_sp(tokens[1:])]}, "
                f"which antennaknobs cannot model"
            )
        if mnemonic in _UNSUPPORTED_CARDS:
            raise ValueError(
                f"{where}: this deck uses {_UNSUPPORTED_CARDS[mnemonic]}, "
                f"which antennaknobs cannot model"
            )
        if mnemonic == "GN":
            # NEC-5's GN names a ground file, and the magic name NOFILE says
            # there is none (NEC-5 Users Manual, GN card). antennaknobs' own
            # NEC-5 decks carry it (NEC5Engine, the corpus tool), so a deck
            # saved from a capture must open again (AC6LA, 2026-09-13). NEC-2
            # has no such field, so it also settles the dialect.
            if (
                nec4_declared
                and len(tokens) > 1
                and (
                    tokens[-1].upper() == "NOFILE" or _FILENAME_RE.fullmatch(tokens[-1])
                )
            ):
                # NEC-4's tabulated Sommerfeld ground is a CACHE of what the
                # GN card's own medium computes (NOFILE: write none), so a
                # NEC-4 reading computes the ground from the card and says
                # it did not read the file.
                if tokens[-1].upper() != "NOFILE":
                    ground_file = tokens[-1]
                tokens = tokens[:-1]
            elif tokens[-1].upper() == "NOFILE":
                tokens = tokens[:-1]
                weak = weak or (
                    f"the GN card on line {line_no} ends in NOFILE, which NEC-4 "
                    "and NEC-5 both write, and nothing else in the deck says "
                    "which — choose Read as NEC-4 if it came from a NEC-4 program"
                )
                if dialect is None:
                    nec5_dialect = True
            # A trailing filename is NEC-4's tabulated Sommerfeld ground
            # (``GN 2 0 0 0 10. 0.01 SOMEX10.NEC``, #1274) -- the same shape
            # as NL's mesh file (#1067). Refuse it by name before the field
            # reaches the SY evaluator, which would call the "." a syntax
            # error in an expression the deck never wrote.
            fname = next((t for t in tokens[1:] if _FILENAME_RE.fullmatch(t)), None)
            if fname is not None:
                raise ValueError(
                    f"{where}: GN card names a Sommerfeld ground file ({fname}): "
                    "NEC-4's tabulated ground is not supported here; use the "
                    "GN card's own eps_r / sigma fields instead, or read the "
                    "deck as NEC-4, which computes the ground from them"
                )
            # The type field decides (#1066): GN -1 is NEC's "nullify the
            # ground parameters and set the free-space condition", the same
            # I1 = -1 convention LD and NT use below. Any other GN asks for
            # a ground plane. Nullification also drops the earlier GN from
            # the skipped note, since nothing of it survives to be skipped.
            card = _Card(mnemonic, tokens[1:], where, syms)
            gd_card = None
            if card.i(0) == -1:
                ground = False
                ground_spec, ground_method, ground_card = None, None, None
                ignored.discard(mnemonic)
            else:
                ground = True
                ignored.add(mnemonic)
                gtype = card.i(0)
                ground_card = f"GN {gtype}"
                if gtype == 1:
                    ground_spec, ground_method = "pec", None
                elif gtype == 3 and nec4_declared:
                    # NEC-4.2's newer Sommerfeld evaluation: the same ground
                    # as GN 2 (EZNEC's NEC-4.2 captures 0231/0232 solve to
                    # identical Z), never 4nec2's MININEC spelling below.
                    ground_spec = ("finite", card.f(4), card.f(5))
                    ground_method = "sommerfeld"
                elif gtype == 3:
                    # 4nec2's MININEC ground (AK#1655), which its own manual
                    # defines as GN 1 plus a GD circular cliff at radius 0 and
                    # height 0, and which 4nec2 hands its engine as exactly
                    # that. The medium sits where GN 0/2 carry theirs.
                    ground_spec = ("mininec", card.f(4), card.f(5))
                    ground_method = "mininec"
                else:
                    # GN 0 (reflection coefficients) and GN 2 (Sommerfeld)
                    # both carry eps_r in F1 and sigma (S/m) in F2; the CLI
                    # spells the two models "finite-fast" and "finite".
                    kind = "finite" if gtype == 2 else "finite-fast"
                    ground_spec = (kind, card.f(4), card.f(5))
                    ground_method = "sommerfeld" if gtype == 2 else "fast"
            continue
        if network and mnemonic in ("LD", "TL", "NT", "IS"):
            # Collected raw and translated after the loop, once the wire
            # list is final (their tag/segment addressing resolves against
            # the transformed geometry, exactly like EX).
            card = _Card(mnemonic, tokens[1:], where, syms)
            if mnemonic == "LD":
                if card.i(0) == -1:
                    lds_raw.clear()  # NEC: nullify all previous loads
                else:
                    lds_raw.append(card)
            elif mnemonic == "IS":
                # NEC-4's insulated-sheath card (issue #873). Kept apart
                # from lds_raw so an LD -1 nullification cannot sweep away
                # insulation, which is a wire property here, not a load.
                is_raw.append(card)
            elif mnemonic == "TL":
                tls_raw.append(card)
            else:
                if card.i(0) == -1:
                    # NEC: an NT with I1 = -1 cancels all previous
                    # network AND transmission-line data.
                    nts_raw.clear()
                    tls_raw.clear()
                else:
                    nts_raw.append(card)
            continue
        if mnemonic == "EK":
            # Extended thin-wire kernel (#414): honored (via PyNEC), not
            # ignored. `EK -1` switches back to the standard kernel; any
            # other form turns it on. NEC scopes EK to subsequent geometry;
            # decks in the wild use it globally, so one deck-level flag.
            card = _Card(mnemonic, tokens[1:], where, syms)
            extended_kernel = card.i(0) != -1
            ek_card_seen = True
            continue
        if mnemonic == "GD":
            # Recorded as not applied until the dialect says otherwise
            # (`_mininec_ground_from_gd`, after the loop).
            gd_card = _Card(mnemonic, tokens[1:], where, syms)
            ignored.add(mnemonic)
            continue
        if mnemonic in _IGNORED_CARDS:
            ignored.add(mnemonic)
            if mnemonic in _EXECUTE_CARDS:
                executed = True
            continue

        card = _Card(mnemonic, tokens[1:], where, syms)

        if mnemonic == "UM":
            # NEC-5's upper medium: the medium the structure sits in (all of
            # space with no ground, the half-space above one with a ground),
            # ``UM 0 0 0 0 EPSR SIG``, a negative SIG giving |SIG| as the
            # imaginary part of EPSR. Every solver here models the structure
            # in air, so air is a no-op and anything else is refused by name
            # rather than solved as though the card were not there.
            eps_r, sigma = card.f(4), card.f(5)
            if not (math.isclose(eps_r, 1.0, abs_tol=1e-9) and abs(sigma) <= 1e-12):
                raise ValueError(
                    f"{where}: an antenna in a lossy or dielectric medium "
                    f"(UM εr={eps_r:g}, σ={sigma:g}) isn't supported; remove "
                    "the card, or set it to 1 0, to model the structure in air"
                )
            continue

        if mnemonic in geometry:
            if limits is not None:
                limits.admit_card(mnemonic, card, wires)
            segs_before = sum(w[1] for w in wires)
            first_tag = wires[0][0] if wires else None
            if mnemonic in ("GC", "GH"):
                # NEC-4 and NEC-5 lay these two cards out differently from
                # NEC-2 (AK#1296, AK#1297). The reading is settled by now for
                # every marker but a later EX's segment-end form, which the
                # look-ahead (`_nec4_layout_lean`) has seen; a NEC-4 layout
                # read as NEC-2 (chosen, or symbolic fields) refuses by name.
                geometry[mnemonic](
                    card,
                    wires,
                    nec45=nec4_declared
                    or nec5_declared
                    or (nofile_line is not None and not nec4_declared)
                    or (dialect is None and lean is not None),
                )
            else:
                geometry[mnemonic](card, wires)
            # GX/GR leave the structure symmetric, which changes how NEC
            # resolves anything entering the matrix (#946).
            sym_cell = _symmetry_after(mnemonic, card, first_tag, segs_before, sym_cell)
        elif mnemonic == "GE":
            # A zero-radius GW is only legal as the announcement of a GC that
            # carries the taper (#1294). If the geometry closes with one still
            # parked, the deck is incomplete rather than tapered -- and the
            # message must not claim a taper we never saw.
            for w in wires:
                if w[4] <= 0.0:
                    raise card.error(
                        f"wire tag {w[0]} has zero radius and no GC "
                        "continuation followed it; a zero radius is only "
                        "meaningful as the announcement of a tapered wire"
                    )
            ground = ground or card.i(0) != 0
            # antennaknobs#1460: keep the SIGN. GE -1 is the plane WITHOUT the
            # ground-contact current expansion (momwire#489).
            ground_contact_interpolates = card.i(0) >= 0
        elif mnemonic == "FR":
            if freq_mhz is None:
                nfrq = max(card.i(1), 1)
                start, step = card.f(4), card.f(5)
                if card.i(0) == 0:  # linear sweep
                    end = start + (nfrq - 1) * step
                else:  # multiplicative sweep
                    end = start * step ** (nfrq - 1) if step > 0 else start
                freq_mhz = (min(start, end), max(start, end))
                # The grid itself (AK#1682): the app sweeps what the deck
                # sweeps, at the deck's spacing.
                if nfrq >= 2 and end != start:
                    if card.i(0) == 0:
                        freq_grid = ("lin", abs(step))
                    elif step > 0 and step != 1.0:
                        # The card's own NFRQ is the exact log-spaced point
                        # count -- no ppd/log10 round trip needed.
                        freq_grid = ("log", nfrq)
                # The raw F1 of the initial FR card, pre min/max
                # normalization — 4nec2 evaluates LD 6 trap loss at
                # exactly this frequency (issue #444).
                fr_first_mhz = start
        elif mnemonic == "EX":
            ex_type = card.i(0)
            if ex_type in (1, 2, 3):
                raise ValueError(
                    f"{where}: EX card asks for plane-wave excitation, which "
                    f"is a scattering run, not a driven antenna"
                )
            if ex_type == 4 and card.i(2) == 0:
                # NEC-2's EX 4 is an ELEMENTARY current source — a point
                # source in space (F1-F3 its position, F4-F5 its
                # orientation, F6 its moment) with I2/I3 blank. It drives
                # nothing on the structure, so it is not a feed. NEC-5
                # reuses the type number for a segment current source
                # (below) and always addresses a segment, so a blank I3 is
                # the NEC-2 meaning.
                raise card.error(
                    "EX type 4 with no segment addressed is NEC-2's "
                    "elementary current source, a point source in space "
                    "rather than a feed on the structure; antennaknobs can "
                    "only drive feeds on wires"
                )
            current = ex_type in (4, 6)
            if current:
                # A current source: 4nec2's type 6 (issue #442, the
                # phased-array idiom — element drive RATIOS in amps) or
                # NEC-5's type 4 (issue #1243, the source EZNEC's NEC-5
                # export writes, F1/F2 in amps). Only the network path can
                # express either: it becomes a DrivenCurrent through the
                # shared MNA reducer. NEC-2 proper has no segment current
                # source (nec2c misparses type 6 as a plane wave), so there
                # is no native path to fall back on.
                flavour = "4nec2's" if ex_type == 6 else "NEC-5's"
                if not network:
                    raise ValueError(
                        f"{where}: EX type {ex_type} is {flavour} current-source "
                        f"excitation, which needs the network path — "
                        f"parse with network=True"
                    )
            elif ex_type not in (0, 5):
                raise ValueError(
                    f"{where}: EX excitation type {ex_type} is not a voltage "
                    f"source; antennaknobs can only drive voltage feeds"
                )
            # NEC-5 edge-source dialect detection (#824, semantics pinned by
            # the NEC-5 Users Manual during #825): NEC-5 places a source at a
            # segment END — I4 = 1/2 picks the end, and with I4 = 0 the SIGN
            # of I3 does (negative → end 1). NEC-2's EX I4 is a print-control
            # field instead (legal values 0/1/10/11), so a negative segment
            # or I4 = 2 can only be the NEC-5 form. I4 = 1 is genuinely
            # ambiguous (legal NEC-2 print flag) and keeps its NEC-2 meaning.
            # Since #898 the port model HAS the wire-end port (PortAtVertex →
            # momwire's series node gap / NEC-5's native knot source), so the
            # form imports faithfully — through the network path, which is
            # where vertex ports live.
            #
            # EX 4 settles the dialect by itself (NEC-2's type 4 was refused
            # above), so it takes NEC-5's full end rule with no ambiguity
            # left: I4 = 1/2 names the end; I4 = 0 defers to the sign of I3,
            # end 1 when negative and end 2 when positive. There is no
            # center reading to fall back on — NEC-5 has no center source.
            edge = 0
            # Read as declared NEC-5: a declaration, a chosen NEC-5, or a
            # NOFILE GN with nothing saying NEC-4 (`nofile_line`).
            declared5 = nec5_declared or (nofile_line is not None and not nec4_declared)
            pct = card.percent(2)
            if pct is not None and (ex_type == 4 or declared5 or card.i(3) == 2):
                raise card.error(
                    "a percentage position is 4nec2's spelling and cannot also "
                    "name a NEC-5 segment end"
                )
            seg_field = 1 if pct is not None else card.i(2)
            if ex_type == 4 or seg_field < 0 or card.i(3) == 2:
                centre = (
                    "nec4" if nec4_declared else "nec2" if dialect == "nec2" else None
                )
                if centre is not None:
                    word = _DIALECT_WORD[centre]
                    raise card.error(
                        f"this is NEC-5's segment-end source form (EX 4, a "
                        f"negative segment number, or I4 = 2), which {word} "
                        f"has no spelling for: the deck cannot be read as "
                        f"{word} -- read it as NEC-5, or let the dialect be "
                        f"detected"
                    )
                tell = tell or (
                    "nec5",
                    f"the EX card on line {line_no} is in NEC-5's segment-end form",
                )
            if ex_type == 4:
                if card.i(3) in (1, 2):
                    edge = card.i(3)
                else:
                    edge = 1 if seg_field < 0 else 2
            elif declared5 or seg_field < 0 or card.i(3) == 2:
                if not network:
                    raise card.error(
                        "this is the NEC-5 edge-source form (a source at a "
                        "segment END — I4 selects the end, or a negative "
                        "segment number selects end 1): it imports as a "
                        "PortAtVertex, which needs the network path — parse "
                        "with network=True (issue #824)"
                    )
                if declared5 and card.i(3) in (1, 2):
                    # A declared NEC-5 deck (AK#1476) takes the manual's full
                    # rule, as EX 4 does: I4 = 1/2 names the end. I4 = 1 is
                    # ambiguous only while the dialect is unknown.
                    edge = card.i(3)
                else:
                    # I4 = 0 defers to the sign of I3 (negative = end 1). In a
                    # declared deck that is Dan's EX 0 1 10 0: end 2 of
                    # segment 10, the centre of a 20-segment wire.
                    edge = 1 if seg_field < 0 else 2
            if edge:
                nec5_dialect = True
            if executed and feeds_raw:
                run += 1
            executed = False
            if run:
                later_run_ex.append((run + 1, where))
                continue
            feeds_raw.append(
                (
                    card.i(1),
                    _Pct(pct) if pct is not None else abs(seg_field),
                    # NEC drives a voltage source written with zero volts at
                    # 1 V (measured 2026-09-14: nec2c 1.3.1 and SimNEC's ae6ty
                    # build print V = 1.0 for `EX 0 1 6 0 0. 0.` and for the
                    # five-field `EX 0 1 6 1 0`). Taken literally the port is
                    # undriven, which is momwire#962's z = [inf, 0].
                    (
                        1 + 0j
                        if not current and complex(card.f(4), card.f(5)) == 0
                        else complex(card.f(4), card.f(5))
                    ),
                    current,
                    edge,
                    where,
                    ex_type,
                )
            )
        else:
            raise ValueError(f"{where}: unrecognised NEC card {mnemonic!r}")

    _check_sy_overrides(overrides, sy_used, name)
    if not wires:
        raise ValueError(f"{name}: deck defines no wires")
    if limits is not None:
        limits.check_wires(wires, name)
    # A coordinate or radius that is not finite is refused here, by wire, as
    # every engine refuses it (`degenerate_wire_refusal`), because the snap
    # below would otherwise fail on it first with no name. Short segments are
    # left to the engine's refusal: a deck may still be opened and read.
    for i, (tag, _n_seg, p1, p2, radius) in enumerate(wires):
        message = degenerate_wire_refusal(
            f"{name}: wire {i + 1} (tag {tag})", p1, p2, None, (radius,)
        )
        if message is not None:
            raise ValueError(message)

    _snap_nec_connections(wires)

    feeds = []
    for tag, seg, voltage, current, edge, where, _ex_type in feeds_raw:
        card = _Card("EX", [], where)
        if isinstance(seg, _Pct):
            idx, local, at = _percent_position(
                wires, tag, seg.value, card, legacy=not network
            )
        else:
            (idx, local), at = _locate_segment(wires, tag, seg, card), None
        feeds.append(NecFeed(idx, local, voltage, current, edge, at=at))

    loads: tuple[NecLoad, ...] = ()
    tls: tuple[NecTL, ...] = ()
    nts: tuple[NecNT, ...] = ()
    conductivity: float | None = None
    wire_conductivity: tuple[tuple[int, float], ...] = ()
    wire_insulation: tuple[tuple[int, tuple[float, float]], ...] = ()
    wire_conductor_radius: tuple[tuple[int, float], ...] = ()
    detail: list[tuple[str, str]] = []
    virtual_anchors: frozenset[int] = frozenset()
    virtual_segment_wires: frozenset[int] = frozenset()
    virtual_pins: tuple[tuple[int, int, complex], ...] = ()
    net_ends_demoted: tuple[tuple[int, int], ...] = ()
    # A declared deck is NEC-5 for every card, its loads included (AK#1476,
    # AK#1483).
    if nec5_declared:
        nec5_dialect = True
    if dialect is None and nofile_line is not None and not nec4_declared:
        nec5_declared = True
        nec5_dialect = True
    if tell is None and lean_reason is not None:
        tell = ("nec4", lean_reason)
    if tell is None and weak is not None:
        tell = ("nec5", weak)
    detected = None if refused else (tell[0] if tell else "nec2")
    read_as = "nec5" if nec5_dialect else "nec4" if nec4_declared else "nec2"
    # The kernel follows the reading (AK#1891): NEC-2 takes the card's word;
    # NEC-4 and NEC-5 ignore an EK card and default to the extended kernel.
    ek_card_ignored = ek_card_seen and read_as != "nec2"
    if read_as != "nec2":
        extended_kernel = False
    if dialect is not None:
        dialect_reason = "chosen by the reader"
    else:
        dialect_reason = tell[1] if tell else _NO_MARKER
    if gd_card is not None:
        resolved = _mininec_ground_from_gd(
            gd_card, nec5_dialect, ground_spec, ground_card
        )
        if resolved is not None:
            ground_spec, ground_method, ground_card = resolved
            ground = ground_spec is not None
            ignored.discard("GD")
    symmetry_dropped = 0
    if network:
        (
            loads,
            tls,
            nts,
            conductivity,
            wire_conductivity,
            wire_insulation,
            wire_conductor_radius,
            detail,
            skipped,
            virtual_anchors,
            virtual_segment_wires,
            virtual_pins,
            symmetry_dropped,
            net_ends_demoted,
        ) = _translate_network_cards(
            wires,
            lds_raw,
            tls_raw,
            nts_raw,
            feeds,
            freq_mhz,
            virtualize_anchors,
            fr_first_mhz,
            is_raw,
            sym_cell,
            nec5_dialect,
            ground,
            _eznec_circuit_wires(comments, wires),
            virtual_wires,
        )
        ignored |= skipped
        # A jacket loss this deck's writer said it left out (AK#1997): the deck
        # opens lossless, and the reader says so, so that a round trip does not
        # look like agreement.
        for dropped in _dropped_jacket_losses(comments):
            ignored.add("LD")
            detail.append(
                (
                    "LD",
                    f"the deck's comments say its jacket loss was dropped ({dropped}): "
                    "the jacket opens lossless",
                )
            )
        if nec5_dialect:
            feeds = _collapse_repeated_load_probes(
                feeds, [raw[6] for raw in feeds_raw], loads, (*tls, *nts)
            )
    summed_knot_sources: tuple[tuple[int, int, int], ...] = ()
    if nec5_dialect:
        feeds, summed_knot_sources = _sum_knot_sources(feeds)

    # NEC-5 has no reflection-coefficient ground: its GN 0, like GN 2, is the
    # full Sommerfeld solution. Reading a NEC-5 deck's GN 0 the NEC-2 way
    # seeded the app with the approximation the deck never asked for (AC6LA,
    # 2026-09-13).
    if nec5_dialect and ground_method == "fast":
        ground_spec = ("finite", *ground_spec[1:])
        ground_method = "sommerfeld"

    return NecDeck(
        wires=tuple(
            NecWire(tag, ns, tuple(p1), tuple(p2), rad)
            for tag, ns, p1, p2, rad in wires
        ),
        feeds=tuple(feeds),
        freq_mhz=freq_mhz,
        freq_grid=freq_grid,
        ground=ground,
        ground_contact_interpolates=ground_contact_interpolates,
        # GE 1 with no GN card is NEC's perfect ground.
        ground_spec=("pec" if ground and ground_spec is None else ground_spec),
        ground_method=ground_method,
        ground_card=ground_card,
        nec5_dialect=nec5_dialect,
        dialect=read_as,
        dialect_reason=dialect_reason,
        dialect_detected=detected,
        dialect_detected_reason=refused or (tell[1] if tell else _NO_MARKER),
        ground_file=ground_file,
        dialect_chosen=dialect,
        comments=tuple(comments),
        ignored=tuple(sorted(ignored)),
        loads=loads,
        tls=tls,
        nts=nts,
        conductivity=conductivity,
        wire_conductivity=wire_conductivity,
        wire_insulation=wire_insulation,
        wire_conductor_radius=wire_conductor_radius,
        wire_passes_through=passes_through_wires(comments, [w[0] for w in wires]),
        ignored_detail=tuple(detail),
        network_mode=network,
        extended_kernel=extended_kernel,
        ek_card_ignored=ek_card_ignored,
        virtual_anchors=virtual_anchors,
        virtual_segment_wires=virtual_segment_wires,
        virtual_pins=virtual_pins,
        summed_knot_sources=summed_knot_sources,
        symmetry_cell=sym_cell,
        symmetry_dropped_loads=symmetry_dropped,
        later_run_ex=tuple(later_run_ex),
        net_ends_demoted=net_ends_demoted,
    )
