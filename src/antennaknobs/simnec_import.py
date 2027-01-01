"""Import a SimNEC (``.ssn``) circuit as antennaknobs wire geometry.

The read-side twin of :mod:`antennaknobs.simnec_export`: where ``export_ssn``
emits a SimNEC circuit for cross-validation, ``parse_ssn`` consumes one — so an
antenna modeled (or round-tripped) in SimNEC can be loaded as a data-driven
design, the same way ``read_nec`` loads a NEC card deck.

A ``.ssn`` is XML: a ``<CIRCUIT>`` of ``<element>``s. The antenna lives in a
NETWORK element's escape-hatch ``<equ>`` script — SimNEC's NEC-portal daemon
language — with the NEC cards between ``NEC2`` and ``NECEND``:

    P1 w1 gnd;                         // circuit ports (structural, skipped)
    P2 w2 gnd;
    NECUnits meters, meters;
    SommerfeldGround(0.0303, 20);      // (mhos, dielectric) == (sigma, eps_r)
    NECOptions.mhosPerMeter = 0;       // 0 = perfect wires
    NECOptions.segmentsPerWavelength = 120;
    NEC2                               // a trailing // comment is read
    GW 1 ...                           // on the keyword lines and cards
    EX 0 1 6 0 1. 0.
    NECEND

``parse_ssn`` extracts that block, hands the cards to
:func:`antennaknobs.nec_import.parse_nec` (so everything the NEC importer can
model — geometry transforms, EX feeds, lumped LD loads with ``network=True`` —
works identically), and translates the daemon directives back into antennaknobs
terms: the ground call becomes an ``export_nec``-style ground spec, wire
conductivity and SimNEC's re-mesh density surface as fields. ``NECUnits`` is
read and NOT applied: in SimNEC it only sets the units wire dimensions are
DISPLAYED in, and the NEC cards in the block are metres whatever it says
(AK#1625). AC6LA's `NECUnits inches, inches;` Yagi, read as a scale, was solved
as a 1/80-wave stub: 0.19 - j13972 ohms against SimNEC's 13.26 - j7.385.

Segment counts are the deck's GW counts, and a ``$GW_<tag>.JamSegments(N)``
sets that wire's count to exactly N (AK#1679); N may be an expression of the
script's constants and the element's parameters (AK#1716). SimNEC's own re-mesh
(``NECOptions.segmentsPerWavelength`` and its segmentation pass) is not
emulated, and ``SsnCircuit.mesh_note()`` says so.

A card field may be an expression naming constants the script declares above
``NEC2`` (``dcl hgh = 50*0.3048;`` ... ``GW 2 19 -len 0 hgh len 0 hgh rad``,
AK#1714): the import evaluates it with SimNEC's own expression rules (a subset
of its Anvil language, the note above `_AnvilRules`) and hands ``parse_nec``
the value. ``parse_ssn(..., dcl_overrides=)`` sets constants by name, and
`classify_dcl` says which are knobs, so a ``.ssn`` file design publishes them
as ``.nec`` SY constants are published (`file_designs._SyKnobs`). A card that
names something the script never sets as a constant, or saves as an input
parameter (below), is refused by name; an FR card that does is dropped and
reported, since SimNEC's FR is advisory.

A bare name the script reads but never assigns (``len;`` ... ``GW 1 11 0 0 9
0 len 9 0.001``) is a PARAMETER SimNEC added to the element, and the file
saves its value there (``<numericParam>len</numericParam><v>10.2</v>``,
AK#1716). Such an input parameter is a constant to the cards too, and to a
``$GW_<tag>.JamSegments(<expression>)`` count; `classify_dcl` publishes it as
``par_<name>``. ``prm len;`` and ``prm len,hei,fp;`` are Anvil's explicit
form of the same declaration (AK#1734), read the same way; a ``prm file[];``
file parameter and the ``prm num; prm runs; prm logLvl;`` boilerplate are
declarations with nothing to apply.

A parameter the script assigns a constant -- ``prm len = 10.2;``, or a plain
``len = 10.2;`` with no dcl, $ or prm -- at top level, once, is a constant of
the script by the dcl rule, published as ``prm_<name>`` (AK#1734): the script
line sets its value on every run, so that line, not the value the element
saves, is the one used, and a saved value that disagrees is reported
(``SsnCircuit.saved_param_notes``). A parameter assigned anything else (an
output such as ``Trap23 = R2.z;``, a string), more than once, or inside a
``{ }`` block or a brace-less ``if``/``else``/``while``/``for`` body is an output SimNEC computed, never an input: a card that reads
one is refused by name.

The solve frequency comes from the GENERATOR element's ``MHz`` — in SimNEC the
deck's ``FR`` card is advisory; the Generator drives the solve. A list of
frequencies there (``3.6 10.12 18.1 24.9``) solves at the last, SimNEC's
base frequency, and is kept whole in ``freqs``, the markers SimNEC draws. An armed
(``doSweep y``, or ``(y)``: the same sweep as SimNEC reopens it, suspended)
Generator sweep surfaces as ``sweep=(lo, hi)``, with the
frequencies it visits in ``sweep_points``: ``points`` values over from..to for
``lin`` / ``log`` spacing, or the values of its sweep expression for ``expr``
(``14 : 14.35 : 0.025``, AK#1679).

Station circuits (issue #604's element set)
-------------------------------------------
A station ``.ssn`` carries circuit elements between the antenna NETWORK block
and the GENERATOR — SimNEC's cascade, saved right-to-left (LOAD … antenna …
chain … GENERATOR). Those elements land in ``SsnCircuit.chain`` in
generator→antenna order, and ``SsnCircuit.network()`` translates them back
into the app's port-network branches — the inverse of the station exporter's
branch→element mapping, element for element:

    SERIES_TLINE                      -> TL       (Zo / VFnom / ft, and the
                                         k1·sqrt(f) + k2·f dB/100 ft matched-loss
                                         coefficients — the same convention;
                                         Mdl simplified's one /100f @frq point
                                         becomes k1, exact at @frq, AK#1679)
    SERIES_IND / SERIES_CAP           -> TwoPort  (H / F, Q -> ql / qc)
    SERIES_Z                          -> Admittance (2-port, y = 1/(R + jX),
                                         frequency-independent; AK#1679)
    SHUNT_IND / SHUNT_CAP             -> Shunt    (H / F, Q -> ql / qc)
    TRANSFORMER2 (Mdl ideal)          -> Transformer (n = 1/N: SimNEC's N is
                                         the antenna:generator voltage ratio,
                                         validated on 5.1a0 — see export)
    XMATCH (mode auto)                -> station.l_network_tuner(tune_to=...),
                                         the L tuner that tunes itself (AK#1646):
                                         R/X or the generator Zo, MHz (else the
                                         generator's), pass -> mode, the side
                                         "auto" (SimNEC picks it), Qc / Ql

The chain hangs between a virtual generator-side node (``"rig"``, the
``Driven`` source: SimNEC's GENERATOR) and the deck's fed wire (``"feed"``,
the antenna's own terminals), and each block sits on a node of its own named
after its label (AK#1679, AK#1681), so every block SimNEC reports an impedance
at is a measurement plane here too. A lumped load on a wire is SimNEC's
``R<k> (<impedance>) a b;`` component attached by ``NECSource({a,b},
$GW_<tag>, <percent>)`` (the exporter's spelling since AK#1683: SimNEC ignores
LD cards in the block); one with constant values at a segment centre reads as
the LD card it stands for and translates through ``parse_nec`` as usual. An LD
card inside the block is still read, although SimNEC itself ignores it.
Semantics notes, shared
with the exporter: SimNEC quotes component ``Q`` at a frequency (``@MHz``)
while ``ql``/``qc`` are frequency-independent, so the import is exact at the
quoted frequency and Q-model-approximate across a sweep; ``Q = 0`` reads as
the ideal (lossless) component; ``VFnom`` is taken at face value (SimNEC's
"simplified" line model can compute a different effective vf from its
dielectric params — the handoff doc's gotcha 2).

A chain element outside that set is recorded in ``other_elements`` (see
``skipped_note()``), and ``network()`` refuses to build a station around it —
importing the antenna while silently dropping a tuner element would be a
confidently-wrong circuit. Elements outside the generator→antenna span, and
daemon statements the importer does not understand (``ignored_directives``),
are recorded the same way. The exporter's own scaffold (the open LOAD
termination and the 50 Ohm GENERATOR) is recognised and not reported, and so
is SimNEC's own unused 0 Ohm ``NotUsed`` LOAD on the antenna block (AK#1679).
"""

from __future__ import annotations

import base64
import binascii
import functools
import math
import re
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

import numpy as np

from . import network as _net
from .deck_pragma_note import ENV_PREFIX
from .design_data import read_data
from .nec_import import (
    _SY_INT_FIELDS,
    _SY_REBUILT_CARDS,
    GeometryLimits,
    NecDeck,
    SySymbol,
    _split_card_fields,
    parse_nec,
)
from .nec_import import _float as _nec_float

__all__ = ["SsnCircuit", "SsnElement", "classify_dcl", "parse_ssn", "read_ssn"]


# The exporter's scaffold LOAD is a 1e9 Ohm open; treat anything this large as
# "no termination" rather than a circuit element worth reporting.
_OPEN_OHMS = 1e8

M_PER_FT = 0.3048

# Station chain elements network() can translate (issue #604's captured set).
_SHUNT_CHAIN = frozenset({"SHUNT_IND", "SHUNT_CAP"})
_SERIES_CHAIN = frozenset(
    {
        "SERIES_TLINE",
        "SERIES_IND",
        "SERIES_CAP",
        "SERIES_Z",
        "TRANSFORMER2",
        # SimNEC's S block: a two-port from an .s2p, or the S-parameters
        # written on the element (AK#2200).
        "SCATTERING",
    }
)
# SimNEC's LC matching component. A series-position element: its generator
# side and load side are two nodes, like a series element's (AK#1646).
_MATCH_CHAIN = frozenset({"XMATCH"})
_CHAIN_TYPES = _SHUNT_CHAIN | _SERIES_CHAIN | _MATCH_CHAIN

# The chain values `SsnStation.with_values` may set (AK#2222): per element
# type, exactly the numbers the chain reader turns into physics (`_chain_f`).
# Left out on purpose: SimNEC's display-only fields (a line's `~deg` and
# `@MHz`, which the reader never reads, so setting one would change nothing),
# the text fields (`Mdl`, `dir`, `file`, `mode`, `pass`), an S block's `Zref`
# (it names the reference its S-parameters are quoted at, not a component
# value) and its S-parameters themselves. A line's simplified-model loss is
# keyed by its unit (`/100f`, `/100m`), so any `/100` key on a SERIES_TLINE
# counts too.
_ADJUSTABLE = {
    "SERIES_TLINE": frozenset({"mtrs", "ft", "Zo", "VFnom", "k0", "k1", "k2", "@frq"}),
    "SERIES_IND": frozenset({"H", "Q"}),
    "SHUNT_IND": frozenset({"H", "Q"}),
    "SERIES_CAP": frozenset({"F", "Q"}),
    "SHUNT_CAP": frozenset({"F", "Q"}),
    "SERIES_Z": frozenset({"ohms", "johms"}),
    "TRANSFORMER2": frozenset({"N"}),
    "XMATCH": frozenset({"R", "MHz", "Qc", "Ql"}),
}


def _adjustable(el: "SsnElement", key: str) -> bool:
    if key in _ADJUSTABLE.get(el.typ, ()):
        return True
    return el.typ == "SERIES_TLINE" and key.startswith("/100")


# SimNEC reads a `//` comment after either keyword (AC6LA's examples write
# `NEC2  // ====`), so the keyword line is the keyword plus that comment.
_NEC2_LINE = re.compile(r"^NEC2\s*(?://.*)?$")
_NECEND_LINE = re.compile(r"^NECEND\s*(?://.*)?$")
_PORT_DECL = re.compile(r"^P\d+\s+\S", re.IGNORECASE)
# A statement that is one bare name (`len;`): a reference, which makes SimNEC
# add the name to the element as a parameter (SimNEC Manual, "Adding a
# Parameter to the circuit Element"), never an assignment.
_BARE_NAME = re.compile(r"^[A-Za-z_]\w*$")
# An N-block element line (SimNEC's "N Block Syntax"): a designator whose
# first letter is its kind, R (ohms), X (j ohms), L (henries) or C (farads),
# then its value, then two node names, then for L and C an optional Q and its
# frequency. The value is either one field with no spaces or a ( ) group.
_NBLOCK = re.compile(r"^([RXLC])\w*(?=[\s(])\s*(.*)$")
# The same shape for the refusal's wording: an element line names two nodes.
_NBLOCK_LINE = re.compile(r"^[RXLC]\w*(?=[\s(]).*\s\w+\s+\w+\s*$")
_NUM = r"[0-9.]+(?:[eE][-+]?\d+)?[a-zA-Z\u00b5]?"
_Z_EXPR = re.compile(rf"^({_NUM})\s*([+-])\s*j\s*\*?\s*({_NUM})$")
_LC_TERM = re.compile(rf"^([RLC])\(\s*({_NUM})\s*\)$")
# One argument of a ground call, a W7EL insulation or an option: a single
# token, read as a plain number (`_fnum`), as the importer always has.
_ONE_TOKEN = re.compile(r"[^\s,()]+")


class _Located(str):
    """A statement's text, carrying the line it starts on and, once known,
    why it was not read (AK#2204), for the refusal. It compares and hashes
    as its text, so the lists that hold statements are unchanged."""

    __slots__ = ("line", "why")

    def __new__(cls, text: str, line: int | None = None, why: str | None = None):
        s = super().__new__(cls, text)
        s.line, s.why = line, why
        return s


def _located(stmt: str, why: str | None) -> _Located:
    """``stmt`` with ``why`` attached, keeping its line."""
    return _Located(stmt, getattr(stmt, "line", None), why)


def _shown(stmt: str) -> str:
    """A refused statement as the refusal names it: ``line N: <statement>``,
    then why, when that is known (AK#2204)."""
    line, why = getattr(stmt, "line", None), getattr(stmt, "why", None)
    return (f"line {line}: " if line else "") + stmt + (f" ({why})" if why else "")


@dataclass(frozen=True)
class _Form:
    """One statement parsed (AK#2204), the shape `_Script._directive` reads
    instead of matching patterns: an optional declaring ``keyword`` (``dcl``,
    ``prm``, ``String``); an assignment's ``target`` member chain and ``op``;
    the ``value`` (the right side, or the whole statement after any keyword);
    when the value is exactly one call, its ``callee`` member chain, its
    ``inner`` argument text and ``args`` split at top-level commas; and the
    statement's leading word and the ``rest`` when a space follows that word
    (the command forms: ``NECUnits meters``, ``P1 w1 gnd``)."""

    keyword: str = ""
    target: tuple[str, ...] | None = None
    op: str | None = None
    value: str = ""
    callee: tuple[str, ...] | None = None
    inner: str = ""
    args: tuple[str, ...] = ()
    head: str = ""
    rest: str = ""

    def calls(self, *chain: str) -> bool:
        """Whether the statement is a bare call (nothing assigned or
        declared) of the member chain ``chain``, compared without case as
        SimNEC's own names are spelled either way; ``None`` in ``chain``
        matches any one name."""
        if self.callee is None or self.target is not None or self.keyword:
            return False
        return len(self.callee) == len(chain) and all(
            want is None or got.lower() == want.lower()
            for got, want in zip(self.callee, chain, strict=True)
        )


_KEYWORD = re.compile(r"(dcl|prm|String)\s+", re.IGNORECASE)
_CHAIN = re.compile(r"\$?[A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*")
_ASSIGN_OP = re.compile(r"\s*(\*\*=|<<=|>>>?=|[-+*/%^|&]?=)(?!=)")
_COMMAND = re.compile(r"([A-Za-z_]\w*)\s+(\S.*)$", re.DOTALL)


def _chain_names(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split("."))


def _matching(text: str, start: int) -> int | None:
    """The index of the bracket closing the one at ``text[start]``, outside
    strings; None when it is not closed."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack: list[str] = []
    q = False
    for k in range(start, len(text)):
        ch = text[k]
        if ch == '"':
            q = not q
        elif q:
            continue
        elif ch in pairs:
            stack.append(pairs[ch])
        elif ch in ")]}":
            if not stack or stack.pop() != ch:
                return None
            if not stack:
                return k
    return None


def _form(stmt: str) -> _Form:
    """``stmt`` parsed into its `_Form` (AK#2204)."""
    s = stmt.strip()
    command = _COMMAND.match(s)
    head, rest = (command.group(1), command.group(2).strip()) if command else ("", "")
    k = 0
    kw = _KEYWORD.match(s)
    keyword = kw.group(1) if kw else ""
    if kw:
        k = kw.end()
    target = op = None
    m = _CHAIN.match(s, k)
    if m:
        a = _ASSIGN_OP.match(s, m.end())
        if a:
            target, op, k = _chain_names(m.group(0)), a.group(1), a.end()
    value = s[k:].strip()
    callee, inner, args = None, "", ()
    c = _CHAIN.match(value)
    if c:
        open_at = len(value) - len(value[c.end() :].lstrip())
        if value[open_at : open_at + 1] == "(":
            close = _matching(value, open_at)
            if close == len(value) - 1:
                callee = _chain_names(c.group(0))
                inner = value[open_at + 1 : close]
                args = tuple(_top_split(inner))
    return _Form(keyword, target, op, value, callee, inner, args, head, rest)


# Calls that build or change the antenna (AK#2204): a statement calling one,
# wherever in it, is a model statement, never a harmless read-out.
_MODEL_CALLS = frozenset(
    {
        "necsource",
        "necwire",
        "sommerfeldground",
        "perfectground",
        "mininecground",
        "necground",
        "insulation",
        "jamsegments",
        "diameter",
        "include",
    }
)
_CALL_NAME = re.compile(r"(?:(\.)\s*|(?<![\w$.]))([A-Za-z_]\w*)\s*\(")
_STRING = re.compile(r'"[^"]*"')


def _called(stmt: str) -> list[tuple[str, bool]]:
    """Every name ``stmt`` calls, outside its strings, lowercased, with
    whether it is called as a member (``$GW_1.Insulation(``)."""
    text = _STRING.sub('""', stmt)
    return [(m.group(2).lower(), bool(m.group(1))) for m in _CALL_NAME.finditer(text)]


def _changes_model(stmt: str) -> bool:
    """Whether ``stmt`` is one of the statements that change the model when
    applied (a NECSource, an ``.Insulation(...)``, an N-block element line):
    one left unapplied refuses the file (AK#2195) in those words."""
    return _NBLOCK_LINE.match(stmt) is not None or any(
        name == "necsource" or (name == "insulation" and member)
        for name, member in _called(stmt)
    )


@dataclass(frozen=True)
class SsnElement:
    """One circuit element from the station chain: its SimNEC ``<type>``,
    ``<sweeperLabel>``, and top-level params as (name, value) text pairs."""

    typ: str
    label: str | None
    params: tuple[tuple[str, str | None], ...]

    def get(self, key: str, default: str | None = None) -> str | None:
        for n, v in self.params:
            if n == key:
                return v
        return default


# SimNEC writes component values with SI suffixes ("37.52p", "731.9n", "2K":
# AC6LA's C1-L1 circuit, AK#1645). The set is SimNEC's own, from the SimNEC
# Manual's "Setting Parameter Values" table (December 2025): a f p n u m k/K M G
# T P, as SI, so `m` is milli and `M` mega (not SPICE's M = milli). The same
# table's `g` is "AWG in inches", a wire GAUGE, not giga; wire diameters are a
# different path from these element values, and a `g` here is refused.
_SI_SUFFIX = {
    "a": 1e-18,
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "\u00b5": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
    "P": 1e15,
}


def _chain_f(el: SsnElement, key: str, default: float | None = None) -> float:
    """A chain element's numeric parameter; ``default`` for an absent one
    (None = required). A trailing SI suffix scales it (see `_SI_SUFFIX`)."""
    raw = el.get(key)
    where = f"{el.typ} element" + (f" {el.label}" if el.label else "")
    if raw is None:
        if default is None:
            raise ValueError(f"{where}: missing its {key!r} parameter")
        return default
    text = raw.strip()
    scale = 1.0
    if text and text[-1] in _SI_SUFFIX:
        scale, text = _SI_SUFFIX[text[-1]], text[:-1]
    try:
        return float(text) * scale
    except ValueError:
        raise ValueError(f"{where}: bad {key!r} value {raw!r}") from None


def _chain_q(el: SsnElement) -> float | None:
    """SimNEC's component ``Q`` (quoted at ``@MHz``) as ``ql``/``qc``:
    frequency-independent, so exact at the quoted frequency. ``Q = 0`` (or
    absent) is the ideal component -> None, the SimSmith convention the
    exporter also uses."""
    q = _chain_f(el, "Q", default=0.0)
    return q if q > 0.0 else None


def _si_float(token: str) -> float:
    """A number with an optional trailing SI suffix (`_SI_SUFFIX`)."""
    text = token.strip()
    scale = 1.0
    if text and text[-1] in _SI_SUFFIX:
        scale, text = _SI_SUFFIX[text[-1]], text[:-1]
    return float(text) * scale


class _Unread(ValueError):
    """An expression the evaluator does not read (AK#2204): a name with no
    one constant value, a function it does not know, or a form it refuses."""


_ZTOKEN = re.compile(
    r"\s*(?:(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?(?P<sfx>[a-zA-Z\u00b5](?![\w.]))?)"
    r"|(?P<name>\$?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)"
    r"|(?P<op>\|\|\||\*\*|[-+*/^(),]))"
)


def _ztokens(text: str) -> list[tuple[str, object]]:
    """``(kind, value)`` tokens of a SimNEC value expression (AK#2204):
    ``num`` (a float, its SI suffix applied), ``name`` and ``op``. A name of
    the form ``j<digits>`` is SimNEC's ``j`` prefix on a number (``j50``)."""
    out: list[tuple[str, object]] = []
    k = 0
    text = text.strip()
    while k < len(text):
        m = _ZTOKEN.match(text, k)
        if not m or m.end() == k:
            raise _Unread(f"{text!r}: cannot read from {text[k:]!r}")
        k = m.end()
        if m.group("num") is not None:
            out.append(("num", _si_float(m.group("num"))))
        elif m.group("name") is not None:
            name = m.group("name")
            jm = re.fullmatch(r"j(\d+\.?\d*(?:[eE][-+]?\d+)?[a-zA-Z\u00b5]?)", name)
            if jm:
                out += [("op", "j"), ("num", _si_float(jm.group(1)))]
            elif name == "j":
                out.append(("op", "j"))
            else:
                out.append(("name", name))
        else:
            out.append(("op", m.group("op")))
        if not text[k:].strip():
            break
    return out


def _zparse(text: str):
    """A SimNEC value expression as a tree (AK#2204), at the F block's
    precedence: ``|||`` between sum and product, ``**`` / ``^`` right
    associative above the unary ``-``, ``+`` and ``j``. The F-block notes
    give ``|||`` two different places against ``*`` and ``/``, so an
    unparenthesised product beside a ``|||`` is refused as ambiguous."""
    toks = _ztokens(text)
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else ("end", None)

    def take():
        nonlocal pos
        pos += 1
        return toks[pos - 1]

    def expect(op):
        if peek() != ("op", op):
            raise _Unread(f"{text!r}: expected {op!r}")
        take()

    def atom():
        kind, val = take() if pos < len(toks) else ("end", None)
        if kind == "num":
            return ("num", complex(val))
        if kind == "name":
            if peek() == ("op", "("):
                take()
                args = []
                if peek() != ("op", ")"):
                    args.append(sum_())
                    while peek() == ("op", ","):
                        take()
                        args.append(sum_())
                expect(")")
                return ("call", val, tuple(args))
            return ("name", val)
        if (kind, val) == ("op", "("):
            inner = sum_()
            expect(")")
            return ("paren", inner)
        raise _Unread(f"{text!r}: unexpected {val!r}")

    def power():
        base = atom()
        if peek() in (("op", "**"), ("op", "^")):
            take()
            return ("bin", "**", base, unary())
        return base

    def unary():
        if peek() in (("op", "-"), ("op", "+"), ("op", "j")):
            op = take()[1]
            if op == "j" and peek() == ("op", "*"):
                take()  # `j*50`, the spelling the old reader took as j50
            return ("un", op, unary())
        return power()

    def prod():
        left = unary()
        while peek() in (("op", "*"), ("op", "/")):
            op = take()[1]
            left = ("bin", op, left, unary())
        return left

    def par():
        left = prod()
        while peek() == ("op", "|||"):
            take()
            right = prod()
            for side in (left, right):
                if side[0] == "bin" and side[1] in ("*", "/"):
                    raise _Unread(
                        f"{text!r}: a product beside '|||' without parentheses "
                        "is ambiguous (SimNEC's notes give '|||' two precedences)"
                    )
            left = ("bin", "|||", left, right)
        return left

    def sum_():
        left = par()
        while peek() in (("op", "+"), ("op", "-")):
            op = take()[1]
            left = ("bin", op, left, par())
        return left

    tree = sum_()
    if pos != len(toks):
        raise _Unread(f"{text!r}: unexpected {toks[pos][1]!r}")
    return tree


def _znames(tree) -> set[str]:
    """The names a value tree reads."""
    if tree[0] == "name":
        return {tree[1]}
    if tree[0] == "call":
        return set().union(*(_znames(a) for a in tree[2]))
    return set().union(*(_znames(t) for t in tree[1:] if isinstance(t, tuple)))


def _znum(tree, lookup) -> complex:
    """The constant value of ``tree``; ``lookup(name)`` gives a name's tree.
    ``R(x)`` is x ohms and ``X(x)`` j*x; anything that depends on frequency
    (``L``, ``C``, ``jw``) or is unknown raises `_Unread`."""
    kind = tree[0]
    if kind == "num":
        return tree[1]
    if kind == "paren":
        return _znum(tree[1], lookup)
    if kind == "name":
        return _znum(lookup(tree[1]), lookup)
    if kind == "un":
        v = _znum(tree[2], lookup)
        return {"-": -v, "+": v, "j": 1j * v}[tree[1]]
    if kind == "call":
        name, args = tree[1], tree[2]
        if name in ("R", "X") and len(args) == 1:
            v = _znum(args[0], lookup)
            return v if name == "R" else 1j * v
        raise _Unread(f"{name}(...) is not a constant")
    _, op, a, b = tree
    x, y = _znum(a, lookup), _znum(b, lookup)
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op == "/":
        if y == 0:
            raise _Unread("division by zero")
        return x / y
    if op == "**":
        return x**y
    if x + y == 0:
        raise _Unread("'|||' of opposite impedances")
    return x * y / (x + y)


# A function the script declares (AK#2204), `dcl f(a, b) { return <expr>; }`:
# its parameter names and its return expression's tree, or, for any other
# body, why a call to it is not read.
_ZFunc = tuple[tuple[str, ...], tuple] | str


def _zexpand(tree, funcs: Mapping[str, _ZFunc], depth: int = 0):
    """``tree`` with each call of a declared function replaced by its return
    expression, the arguments in place of its parameters (AK#2204): what
    SimNEC computes for the call, as long as the body is one return of an
    expression. A call to any other body raises `_Unread` naming it; so does
    a recursion this deep, which no constant expression needs."""
    if depth > 32:
        raise _Unread("a function calls itself too deeply to be a constant")
    kind = tree[0]
    if kind == "paren":
        return ("paren", _zexpand(tree[1], funcs, depth))
    if kind == "un":
        return ("un", tree[1], _zexpand(tree[2], funcs, depth))
    if kind == "bin":
        return (
            "bin",
            tree[1],
            _zexpand(tree[2], funcs, depth),
            _zexpand(tree[3], funcs, depth),
        )
    if kind != "call":
        return tree
    args = tuple(_zexpand(a, funcs, depth) for a in tree[2])
    func = funcs.get(tree[1])
    if func is None:
        return ("call", tree[1], args)
    if isinstance(func, str):
        raise _Unread(func)
    params, body = func
    if len(args) != len(params):
        raise _Unread(
            f"{tree[1]} takes {len(params)} argument(s), and is called with {len(args)}"
        )
    bound = dict(zip(params, args, strict=True))

    def bind(t):
        if t[0] == "name" and t[1] in bound:
            return ("paren", bound[t[1]])
        if t[0] == "paren":
            return ("paren", bind(t[1]))
        if t[0] == "un":
            return ("un", t[1], bind(t[2]))
        if t[0] == "bin":
            return ("bin", t[1], bind(t[2]), bind(t[3]))
        if t[0] == "call":
            return ("call", t[1], tuple(bind(a) for a in t[2]))
        return t

    return ("paren", _zexpand(bind(body), funcs, depth + 1))


def _top_find(text: str, ops: tuple[str, ...]) -> tuple[int, str] | None:
    """The first top-level (outside brackets and strings) occurrence in
    ``text`` of any of ``ops``, as ``(index, op)``; ``||`` never matches
    inside the parallel operator ``|||``."""
    depth, q, k = 0, False, 0
    while k < len(text):
        ch = text[k]
        if ch == '"':
            q = not q
        elif not q and ch in "([{":
            depth += 1
        elif not q and ch in ")]}":
            depth -= 1
        elif not q and depth == 0:
            if text.startswith("|||", k):
                k += 3
                continue
            for op in ops:
                if text.startswith(op, k):
                    return k, op
        k += 1
    return None


_COMPARE = ("==", "!=", "<=", ">=", "<", ">")


def _zcond(text: str, value) -> bool:
    """Whether the condition ``text`` holds (AK#2204), ``value(expr)`` giving
    a side's constant complex value: ``||`` and ``&&`` (C's precedence), a
    leading ``!``, one comparison, or a value that holds when it is not 0.
    An order on a complex value, or any form beyond these, raises
    `_Unread`."""
    s = text.strip()
    for op in ("||", "&&"):
        hit = _top_find(s, (op,))
        if hit:
            k = hit[0]
            left, right = _zcond(s[:k], value), _zcond(s[k + 2 :], value)
            return (left or right) if op == "||" else (left and right)
    hit = _top_find(s, _COMPARE)
    if s.startswith("!") and not s.startswith("!="):
        if hit:
            raise _Unread(f"{text!r}: '!' beside a comparison is not read")
        return not _zcond(s[1:], value)
    if hit is None:
        if s.startswith("(") and _matching(s, 0) == len(s) - 1:
            return _zcond(s[1:-1], value)
        return value(s) != 0
    k, op = hit
    x, y = value(s[:k]), value(s[k + len(op) :])
    if op == "==":
        return x == y
    if op == "!=":
        return x != y
    if x.imag or y.imag:
        raise _Unread(f"{text!r} orders a complex value")
    a, b = x.real, y.real
    if op == "<=":
        return a <= b
    if op == ">=":
        return a >= b
    return a < b if op == "<" else a > b


def _zlumped(text: str, lookup, parse=_zparse) -> tuple[int, float, float, float]:
    """A load value as LD card values ``(type, F1, F2, F3)`` (AK#2204): type
    0 for R, ``L(henries)`` and ``C(farads)`` joined by ``+`` (each at most
    once), 1 for the same joined by ``|||``, 4 for a constant R + jX (a
    constant real is a type-0 R). Values may be any constant expression, the
    script's own constants included. Anything else raises `_Unread`.
    ``parse`` reads the text into a tree (the script's own functions
    expanded, AK#2204)."""
    tree = parse(text)
    while tree[0] == "paren":
        tree = tree[1]
    if tree[0] == "name":
        return _zlumped_tree(lookup(tree[1]), lookup)
    return _zlumped_tree(tree, lookup)


def _zlumped_tree(tree, lookup):
    try:
        v = _znum(tree, lookup)
    except _Unread:
        v = None
    if v is not None:
        return (0, v.real, 0.0, 0.0) if v.imag == 0 else (4, v.real, v.imag, 0.0)
    op = tree[1] if tree[0] == "bin" and tree[1] in ("+", "|||") else None
    if op is None:
        leaves = [tree]
    else:
        leaves = []

        def flat(t):
            while t[0] == "paren":
                t = t[1]
            if t[0] == "bin" and t[1] == op:
                flat(t[2])
                flat(t[3])
            else:
                leaves.append(t)

        flat(tree)
    legs: dict[str, float] = {}
    for leaf in leaves:
        while leaf[0] == "paren":
            leaf = leaf[1]
        if leaf[0] == "call" and leaf[1] in ("L", "C"):
            if len(leaf[2]) != 1:
                raise _Unread(f"{leaf[1]}(...) with a Q is not an LD card value")
            kind, val = leaf[1], _znum(leaf[2][0], lookup)
        else:
            kind, val = "R", _znum(leaf, lookup)
        if val.imag != 0 or kind in legs:
            raise _Unread("not one R, L and C joined by '+' or '|||'")
        legs[kind] = val.real
    return (
        1 if op == "|||" else 0,
        legs.get("R", 0.0),
        legs.get("L", 0.0),
        legs.get("C", 0.0),
    )


def _top_split(text: str, sep: str = ",") -> list[str]:
    """``text`` split at ``sep`` outside ( ), [ ], { } and strings."""
    out, cur, depth, q = [], [], 0, False
    for ch in text:
        if ch == '"':
            q = not q
        elif not q and ch in "([{":
            depth += 1
        elif not q and ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0 and not q:
            out.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur).strip())
    return out


def _load_card_values(expr: str) -> tuple[int, float, float, float] | None:
    """An N-block impedance expression as LD card values ``(type, F1, F2,
    F3)``: type 0 series R/L/C, 1 parallel, 4 a fixed R + jX (AK#1683). Only
    the spellings the exporter writes and constant values are read — a bare
    number (ohms), ``L(henries)``, ``C(farads)``, joined all by ``+`` or all
    by ``|||``, or ``R + j*X`` / ``R - j*X``; None for anything else
    (variables, a Q argument), which the caller leaves unapplied."""
    expr = expr.strip()
    m = _Z_EXPR.match(expr)
    if m:
        x = _si_float(m.group(3))
        return 4, _si_float(m.group(1)), -x if m.group(2) == "-" else x, 0.0
    parallel = "|||" in expr
    terms = [t.strip() for t in expr.split("|||" if parallel else " + ")]
    legs: dict[str, float] = {}
    for t in terms:
        m = _LC_TERM.match(t)
        kind, token = (m.group(1), m.group(2)) if m else ("R", t)
        if kind in legs or not re.fullmatch(_NUM, token):
            return None
        legs[kind] = _si_float(token)
    return (
        1 if parallel else 0,
        legs.get("R", 0.0),
        legs.get("L", 0.0),
        legs.get("C", 0.0),
    )


def _shunt_branch(el: SsnElement, node: str):
    if el.typ == "SHUNT_IND":
        return _net.Shunt(port=node, l=_chain_f(el, "H"), ql=_chain_q(el))
    return _net.Shunt(port=node, c=_chain_f(el, "F"), qc=_chain_q(el))


# SimNEC's `/100<unit>` loss key: dB per 100 of the unit, as feet per unit.
_LOSS_PER_100 = {"f": 1.0, "m": 1.0 / M_PER_FT}


def _tline_loss(el: SsnElement) -> tuple[float, float, float]:
    """A SERIES_TLINE's matched loss as ``(k0, k1, k2)``, dB/100 ft at
    ``k0 + k1*sqrt(f_MHz) + k2*f_MHz`` (AK#1679, AK#2200).

    SimNEC's ``Mdl`` picks the loss model (its manual, "The Simplified Model"
    and "The K0K1K2 Model"):

    - ``simplified`` (SimNEC's default) takes ONE loss point, ``/100f`` dB per
      100 ft at ``@frq`` MHz, and scales it with the square root of
      frequency: "SimSmith uses these parameters to compute a 'k1' ... K0 and
      K2 are assumed 0" (SimSmith Primer). So ``k1 = loss / sqrt(@frq)``,
      exact at ``@frq``, and the stored k0/k1/k2 are not what it solves. A
      line given per 100 m (``/100m``) is converted to per 100 ft.
    - ``k0k1k2`` takes the three coefficients as written (the station
      exporter pins this model).
    - No ``Mdl`` at all reads as ``k0k1k2``, as older station exports did.
    - A named line from SimNEC's database (an AC6LA cable such as ``Belden
      8259 (RG-58A/U) AC6LA (50.0 ohm)``) is the K0K1K2 model with that
      cable's coefficients, and SimNEC saves them on the element alongside
      its Zo and VF: those are read (AK#2200), and `_chain_notes` says so. A
      named line saved without them is refused by name.

    The line is solved as AC6LA's Johnson line (momwire's ``TL(k0=...,
    skin=True)``), which is how SimNEC, TLDetails, Zplots and AutoEZ solve a
    K0K1K2 cable: k0 and k1 sit in the conductors' internal impedance
    sqrt(R_dc^2 + [R_hf(1+j)]^2), which lengthens the line as 1/sqrt(f) and
    bends its Zo at low frequency. A station read with it meets SimNEC's
    generator-side trace to 3e-15 (AK#2200)."""
    where = "SERIES_TLINE" + (f" {el.label}" if el.label else "")
    mdl = (el.get("Mdl") or "k0k1k2").strip()
    if mdl.lower() == "simplified":
        keys = [n for n, _v in el.params if n and n.startswith("/100")]
        if len(keys) != 1:
            raise ValueError(
                f"{where}: the simplified line model needs one '/100<unit>' "
                f"loss, found {keys or 'none'}"
            )
        unit = keys[0][4:]
        if unit not in _LOSS_PER_100:
            raise ValueError(
                f"{where}: loss {keys[0]!r} is per 100 {unit!r}; only per 100 "
                "feet ('/100f') or metres ('/100m') are read"
            )
        loss = _chain_f(el, keys[0], default=0.0) / _LOSS_PER_100[unit]
        if loss == 0.0:
            return 0.0, 0.0, 0.0
        frq = _chain_f(el, "@frq", default=0.0)
        if frq <= 0.0:
            raise ValueError(
                f"{where}: a {loss:g} dB/100 ft loss needs the frequency it "
                "is quoted at, and '@frq' is missing or zero"
            )
        return 0.0, loss / frq**0.5, 0.0
    if mdl.lower() != "k0k1k2" and el.get("k1") is None:
        raise ValueError(
            f"{where}: line model {mdl!r} is saved without its k0/k1/k2, so its "
            "loss is unknown here; switch the line to 'k0k1k2' in SimNEC, "
            "which keeps a database line's coefficients"
        )
    return (
        _chain_f(el, "k0", default=0.0),
        _chain_f(el, "k1", default=0.0),
        _chain_f(el, "k2", default=0.0),
    )


# A SERIES_TLINE's length keys: SimNEC saves the length in the unit the line
# was entered in (AK#2200: Jacek's lines carry `mtrs`).
_TLINE_LENGTH = {"ft": M_PER_FT, "mtrs": 1.0}


def _tline_length(el: SsnElement) -> float:
    """A SERIES_TLINE's length in metres, from whichever length key it was
    saved with; one with none of them, or several, is refused by name."""
    where = "SERIES_TLINE" + (f" {el.label}" if el.label else "")
    keys = [k for k in _TLINE_LENGTH if el.get(k) is not None]
    if len(keys) != 1:
        raise ValueError(
            f"{where}: needs its length as one of {', '.join(_TLINE_LENGTH)}; "
            f"found {keys or 'none'}"
        )
    return _chain_f(el, keys[0]) * _TLINE_LENGTH[keys[0]]


def _tline_branch(el: SsnElement, a: str, b: str):
    """A SERIES_TLINE as momwire's `TL` solved as AC6LA's Johnson line
    (``skin=True``, momwire#1855), with its k0, k1 and k2 as saved: k0 the
    conductors' DC resistance, k1 their skin-effect resistance and its equal
    internal reactance, k2 the dielectric. That is the line SimNEC solves, and
    a station read with it meets SimNEC's own trace to 3e-15 (AK#2200)."""
    k0, k1, k2 = _tline_loss(el)
    if k0 < 0.0:
        raise ValueError(
            f"SERIES_TLINE {el.label or ''}: k0 = {k0:g} is a negative loss"
        )
    return _net.TL(
        a=a,
        b=b,
        z0=_chain_f(el, "Zo"),
        length=_tline_length(el),
        vf=_chain_f(el, "VFnom", default=1.0),
        k0=k0,
        k1=k1,
        k2=k2,
        skin=True,
    )


def _complex_param(text: str | None, where: str) -> complex:
    """A SimNEC complex parameter, ``(a+jb)`` / ``(a-jb)`` or a plain number."""
    s = (text or "0").strip().strip("()").replace(" ", "")
    m = re.fullmatch(
        r"([-+]?[0-9.]+(?:[eE][-+]?\d+)?)(?:([-+])j([0-9.]+(?:[eE][-+]?\d+)?))?", s
    )
    if not m:
        raise ValueError(f"{where}: {text!r} is not a complex number")
    im = float(m.group(3)) if m.group(3) else 0.0
    return complex(float(m.group(1)), -im if m.group(2) == "-" else im)


@functools.lru_cache(maxsize=16)
def _parsed_s2p(text: str, path: str):
    """An S block's file, parsed once per text: the network is rebuilt at
    every evaluation of a run, and the parse (and its advisory, when it has
    one) was most of that (AK#2280)."""
    from .touchstone import parse_touchstone  # noqa: PLC0415 — on use

    return parse_touchstone(text, nports=2, name=path)


def _scattering_branch(el: SsnElement, a: str, b: str, files):
    """An S block (SimNEC's SCATTERING element) between the generator-side
    node ``a`` and the antenna-side ``b`` (AK#2200).

    ``dir`` is SimNEC's orientation: ``2 <> 1`` puts port 2 on the left and
    port 1 on the right, and the normal layout has the generator on the right,
    so port 1 faces the generator; ``1 <> 2`` is the reverse (SimNEC Manual,
    "Orienting the S Block"). The subtract modes (``-(1<>2)``) de-embed rather
    than add, and are refused by name.

    The parameters come from the element's ``.s2p`` file when it names one,
    found next to the ``.ssn`` (``files``); otherwise from the S-parameters
    written on the element, at its ``Zref``, which hold at every frequency."""
    where = "SCATTERING" + (f" {el.label}" if el.label else "")
    d = re.sub(r"\s+", "", el.get("dir") or "1<>2")
    if d not in ("1<>2", "2<>1"):
        raise ValueError(
            f"{where}: orientation {el.get('dir')!r} subtracts the block "
            "(de-embedding); only '1 <> 2' and '2 <> 1' are read"
        )
    # Port 1 faces the generator under 2<>1.
    p1, p2 = (a, b) if d == "2<>1" else (b, a)
    src = (el.get("file") or "").strip()
    if src and src != "<none>":
        if files is None:
            raise ValueError(
                f"{where}: takes its S-parameters from {src!r}; read the circuit "
                "with read_ssn / read_ssn_station so the file can be found next "
                "to it"
            )
        path = _sibling_path(src)
        data = _parsed_s2p(files(path), path)
        zref = el.get("Zref")
        if zref is not None and not math.isclose(
            _chain_f(el, "Zref"), data.z0, rel_tol=1e-9
        ):
            raise ValueError(
                f"{where}: the element's Zref {_chain_f(el, 'Zref'):g} ohm is not "
                f"the {data.z0:g} ohm reference {path!r} declares"
            )
        return _net.TouchstoneTwoPort(p1, p2, data)
    z0 = _chain_f(el, "Zref", default=50.0)
    s = np.array(
        [
            [
                _complex_param(el.get(f"s{i}{j}r"), where)
                + 1j * _complex_param(el.get(f"s{i}{j}i"), where)
                for j in (1, 2)
            ]
            for i in (1, 2)
        ]
    )
    eye = np.eye(2)
    y = (eye - s) @ np.linalg.inv(eye + s) / z0
    return _net.Admittance(ports=(p1, p2), y=tuple(map(tuple, y)))


def _sibling_path(src: str) -> str:
    """A file a SimNEC element names, as a path beside the ``.ssn``: SimNEC
    writes Windows paths (``.\\49-1 U 001 S-matrix.s2p``). A relative one is
    taken as written; an absolute one (``C:\\Users\\...``) names a folder on
    the author's machine, so the file of that name next to the circuit is
    used, and `_chain_notes` says so."""
    s = src.strip().replace("\\", "/")
    if _ABSOLUTE.match(s):
        return s.rsplit("/", 1)[-1]
    while s.startswith("./"):
        s = s[2:]
    return s


_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:/|/)")


# A chain value SimNEC binds to another element's parameter: ``=A.Cm_F`` is
# element A's Cm_F (a slider on the NEC-portal block, which a script button
# may tune), and the chain element reads whatever A saves there.
_BOUND = re.compile(r"=\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*")


def _bound_values(chain, elements) -> tuple[tuple[SsnElement, ...], tuple[str, ...]]:
    """``(chain, notes)``: each chain parameter written ``=<label>.<param>``
    (`_BOUND`) read as the value the element labelled ``<label>`` saves for
    ``<param>`` -- one of its ``<p><n>`` parameters or a ``<numericParam>``
    slider -- through further bindings, and a note per value so read. A
    binding to a label no one element carries, to a parameter it does not
    save, or around a loop is left as written, and the value refuses by
    name where it is read."""
    saved: dict[str, dict[str, str | None] | None] = {}
    for el in elements:
        label = el.findtext("sweeperLabel")
        if not label:
            continue
        vals = {p.findtext("n"): p.findtext("v") for p in el.findall("p")}
        vals.update(_numeric_params(el))
        saved[label] = None if label in saved else vals

    def resolve(text):
        seen = set()
        while text is not None:
            m = _BOUND.fullmatch(text)
            if m is None:
                return text
            if m.groups() in seen:
                return None
            seen.add(m.groups())
            vals = saved.get(m.group(1))
            text = vals.get(m.group(2)) if vals else None
        return None

    out, notes = [], []
    for el in chain:
        params = []
        for n, v in el.params:
            got = resolve(v) if v is not None and _BOUND.fullmatch(v) else None
            if got is None:
                params.append((n, v))
                continue
            params.append((n, got))
            where = f"{el.typ} {el.label}" if el.label else el.typ
            notes.append(
                f"{where}'s {n} is {v.strip()[1:].strip()}, read at its saved "
                f"value {got.strip()}"
            )
        out.append(replace(el, params=tuple(params)))
    return tuple(out), tuple(notes)


def _chain_notes(chain) -> tuple[str, ...]:
    """What reading a station chain approximated or redirected, one sentence
    each, for `skipped_note` (AK#2200)."""
    notes = []
    for el in chain:
        where = f"{el.typ} {el.label}" if el.label else el.typ
        if el.typ == "SERIES_TLINE":
            mdl = (el.get("Mdl") or "k0k1k2").strip()
            if mdl.lower() not in ("simplified", "k0k1k2"):
                notes.append(
                    f"{where} is SimNEC's {' '.join(mdl.split())!r} line, read "
                    "from the Zo, velocity factor and k0/k1/k2 saved with it"
                )
        src = (el.get("file") or "").strip()
        if src and src != "<none>" and _ABSOLUTE.match(src.replace("\\", "/")):
            notes.append(
                f"{where} names {src!r}, a folder on the author's machine; the "
                f"file {_sibling_path(src)!r} next to the circuit is read instead"
            )
    return tuple(notes)


# The files SimNEC stored in a .ssn (AK#2215) are read up to this size once
# inflated, all of them together, as `read_data` caps a file beside the
# design: a small upload cannot inflate past it however many it names.
_ARCHIVE_CAP = 4 * 1024 * 1024


def _with_archive(text: str, files, name: str):
    """``(files, notes)``: a reader for the files a circuit element names
    that falls back to the copy SimNEC stores in the ``.ssn`` itself
    (``<FILEARCHIVE>``, gzip then base64), and one note per element read
    from that copy (AK#2215). A file beside the ``.ssn`` wins over the
    stored copy, as the one the author can still edit; with no folder
    (``files`` None: the bare-file loader, a hosted upload) the stored copy
    is what makes the circuit whole. A copy that does not decode, or inflates
    past `_ARCHIVE_CAP`, refuses by name."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return files, lambda chain: ()
    stored: dict[str, tuple[str, str]] = {}
    for el in root.findall(".//FILEARCHIVE/element"):
        full = (el.findtext("name") or "").strip()
        base = full.replace("\\", "/").rsplit("/", 1)[-1]
        if base:
            stored.setdefault(base.lower(), (full, el.findtext("compressed") or ""))
    if not stored:
        return files, lambda chain: ()
    read_cache: dict[str, str] = {}
    inflated = [0]

    def from_archive(path: str) -> str | None:
        hit = stored.get(path.replace("\\", "/").rsplit("/", 1)[-1].lower())
        if hit is None:
            return None
        full, blob = hit
        try:
            raw = "".join(blob.split())
            raw = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True)
            inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
            room = _ARCHIVE_CAP - inflated[0]
            data = inflate.decompress(raw, room + 1)
        except (binascii.Error, zlib.error, ValueError) as e:
            raise ValueError(
                f"{name}: the copy of {full!r} stored in the file cannot be read ({e})"
            ) from None
        if len(data) > room or inflate.unconsumed_tail:
            raise ValueError(
                f"{name}: the files stored in it come to over {_ARCHIVE_CAP} bytes "
                f"once {full!r} is inflated"
            )
        inflated[0] += len(data)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("latin-1")

    def read(path: str) -> str:
        if path in read_cache:
            return read_cache[path]
        if files is not None:
            try:
                out = files(path)
            except FileNotFoundError:
                out = from_archive(path)
                if out is None:
                    raise
        else:
            out = from_archive(path)
            if out is None:
                raise ValueError(
                    f"{name}: {path!r} is not stored in the file, and the circuit "
                    "was read without the folder beside it; read it with "
                    "read_ssn / read_ssn_station"
                )
        read_cache[path] = out
        return out

    def stored_note(chain) -> tuple[str, ...]:
        notes = []
        for el in chain:
            src = (el.get("file") or "").strip()
            if not src or src == "<none>":
                continue
            path = _sibling_path(src)
            beside = False
            if files is not None:
                try:
                    read_cache[path] = files(path)
                    beside = True
                except (FileNotFoundError, ValueError):
                    # Not beside it (or not readable there): the element's
                    # own read says which, when the network is built.
                    pass
            if beside or path in read_cache:
                continue
            stored = from_archive(path)
            if stored is not None:
                read_cache[path] = stored
                where = f"{el.typ} {el.label}" if el.label else el.typ
                notes.append(
                    f"{where}'s {path!r} is read from the copy SimNEC stored in "
                    "the .ssn"
                )
        return tuple(notes)

    return read, stored_note


def _series_z(el: SsnElement, a: str, b: str):
    """A SERIES_Z — SimNEC's fixed complex impedance, ``ohms`` + j``johms``,
    in series — as the 2-port ``Admittance`` of a series element,
    y = 1/(R + jX) (AK#1679). Both hold that R + jX at every frequency. A
    ``file`` (measured data) and R = X = 0 (an ideal short,
    with no admittance) are refused by name."""
    where = "SERIES_Z" + (f" {el.label}" if el.label else "")
    src = (el.get("file") or "").strip()
    if src and src != "<none>":
        raise ValueError(
            f"{where}: takes its impedance from the file {src!r}, which is not "
            "imported; give it ohms and johms instead"
        )
    z = complex(_chain_f(el, "ohms", default=0.0), _chain_f(el, "johms", default=0.0))
    if z == 0:
        raise ValueError(
            f"{where}: R = X = 0 is an ideal short with no admittance; delete "
            "the element instead"
        )
    y = 1.0 / z
    return _net.Admittance(ports=(a, b), y=((y, -y), (-y, y)))


def _series_branch(el: SsnElement, a: str, b: str, files=None):
    """The network branch for one series chain element, entered generator-side
    at ``a`` — the inverse of the station exporter's ``_series_elements``."""
    if el.typ == "SERIES_TLINE":
        return _tline_branch(el, a, b)
    if el.typ == "SCATTERING":
        return _scattering_branch(el, a, b, files)
    if el.typ == "SERIES_IND":
        return _net.TwoPort(a=a, b=b, l=_chain_f(el, "H"), ql=_chain_q(el))
    if el.typ == "SERIES_CAP":
        return _net.TwoPort(a=a, b=b, c=_chain_f(el, "F"), qc=_chain_q(el))
    if el.typ == "SERIES_Z":
        return _series_z(el, a, b)
    # TRANSFORMER2 — only the ideal ratio maps onto Transformer, exactly as
    # only the ideal Transformer maps onto TRANSFORMER2 on export.
    mdl = (el.get("Mdl") or "").strip().lower()
    if mdl != "ideal":
        raise ValueError(
            f"TRANSFORMER2 {el.label or ''}: model {el.get('Mdl')!r} is not "
            f"the ideal ratio; only 'Mdl ideal' translates to Transformer"
        )
    # SimNEC's N is the ANTENNA:generator ratio — validated live on 5.1a0
    # (2026-08-07, PR #696 signoff: an n=2 step-up emitted as N=2 read Z/4
    # at the generator), and the exporter emits the reciprocal accordingly.
    # Our Transformer(a, b, n) has v_a = n*v_b entered generator-side, so
    # n = 1/N.
    n = _chain_f(el, "N")
    if n == 0:
        raise ValueError(
            f"TRANSFORMER2 {el.label or ''}: N = 0 has no impedance mapping"
        )
    return _net.Transformer(a=a, b=b, n=1.0 / n)


# The lead of the note's list of directives not read (`SsnCircuit.note_lists`).
DIRECTIVES_NOT_APPLIED = "NEC-portal directives not applied"


@dataclass(frozen=True)
class SsnCircuit:
    """A parsed ``.ssn``: the antenna block's NEC deck plus the circuit-level
    settings SimNEC keeps outside the deck (solve frequency, ground, mesh)."""

    deck: NecDeck
    # GENERATOR MHz — the authoritative solve frequency (the deck's FR card is
    # advisory in SimNEC; it is still exposed as ``deck.freq_mhz``).
    freq_mhz: float | None
    # Armed (doSweep y) Generator frequency sweep, MHz: (lowest, highest)
    # frequency the sweep visits. None = no sweep armed (or one not read —
    # see ``sweep_note``).
    sweep: tuple[float, float] | None
    # Ground translated from the daemon call, in export_ssn's own spec:
    # None (free space), "pec", ("finite", eps_r, sigma), or
    # ("mininec", eps_r, sigma) for MiniNECGround (AK#1655).
    ground: None | str | tuple
    # NECOptions.mhosPerMeter, S/m — feed to WireSpec(conductivity=...).
    # None when absent or 0 (perfect wires).
    conductivity: float | None
    # NECOptions.segmentsPerWavelength — SimNEC's re-mesh density. Not
    # emulated (AK#1679): the engines keep the deck's segment counts, and
    # `mesh_note()` says so.
    seg_per_wl: int | None
    # GENERATOR reference impedance (Zo), ohms.
    gen_zo: float | None
    # The block display name — the script's first // comment.
    name: str | None
    # The station chain: circuit elements between the GENERATOR and the
    # antenna NETWORK block, in generator→antenna order. Translated into
    # port-network branches by network(); empty for an antenna-only file.
    chain: tuple[SsnElement, ...] = ()
    # Circuit element types the import cannot translate (chain elements
    # outside the captured set, extra blocks — anything beyond the antenna,
    # the station chain, and the exporter scaffold).
    other_elements: tuple[str, ...] = ()
    # Daemon statements not understood, verbatim.
    ignored_directives: tuple[str, ...] = ()
    # The ``NECOptions.OSEnv`` assignments, ``(name, value)`` as written;
    # none is applied (`deck_pragma_note.env_feature` reads the momwire ones).
    os_env: tuple[tuple[str, str], ...] = ()
    # The frequencies the armed sweep evaluates, MHz, in SimNEC's order: its
    # lin / log spacing of `points` over from..to, or the values its `expr`
    # names (AK#1679). None with no sweep, or a lin/log sweep with no count.
    sweep_points: tuple[float, ...] | None = None
    # Why an armed sweep was not read, when it was not (AK#1679).
    sweep_note: str | None = None
    # The armed sweep's grid (AK#1682), for the app's sweep: ``("lin", step
    # MHz)`` or ``("log", total points)``, the shape ``NecDeck.freq_grid``
    # uses. An ``expr`` sweep has one only when it is a single ``from:to:step``
    # range; several ranges or listed values have no one spacing, and leave
    # the density to the app.
    sweep_grid: tuple[str, float] | None = None
    # FR cards not read because they name something the script does not set
    # as a constant (AK#1714; SimNEC's FR is advisory), as written, with why.
    dropped_fr: tuple[str, ...] = ()
    # Parameters the script assigns (``prm len = 10.2;``, ``len = 10.2;``,
    # AK#1734) whose value saved on the element disagrees with the script's:
    # the script's is used, as SimNEC's next run would, and these say so.
    saved_param_notes: tuple[str, ...] = ()
    # What reading the chain approximated or redirected (`_chain_notes`).
    chain_notes: tuple[str, ...] = ()
    # Reads a file a chain element names (an S block's .s2p), by its path
    # beside the .ssn; None when the circuit was parsed from bare text.
    files: object = field(default=None, compare=False, repr=False)
    # Every frequency the Generator's MHz lists, MHz, as written: SimNEC's
    # chart markers. ``freq_mhz`` is the last of them (`_gen_mhz`).
    freqs: tuple[float, ...] = ()

    def note_lists(self) -> tuple[dict, ...]:
        """The lists `skipped_note` writes inline, as the panel folds them
        (AK#2291): ``{"lead", "items"}``, the note carrying
        ``<lead>: <item>; <item>; ...`` verbatim."""
        if not self.ignored_directives:
            return ()
        return (
            {
                "lead": DIRECTIVES_NOT_APPLIED,
                "items": [str(s) for s in self.ignored_directives],
            },
        )

    def skipped_note(self) -> str | None:
        """One human-readable sentence naming what the file carries that the
        import leaves behind — untranslated circuit elements and daemon
        directives, plus the deck-level record from ``NecDeck.skipped_note``.
        Same use as the NEC importer's: put it under ``ui_params["notes"]``.
        None when nothing was left behind."""
        parts = []
        if self.other_elements:
            parts.append(
                "SimNEC circuit elements not imported: "
                + ", ".join(self.other_elements)
            )
        if self.ignored_directives:
            parts.append(
                f"{DIRECTIVES_NOT_APPLIED}: " + "; ".join(self.ignored_directives)
            )
        if self.sweep_note:
            parts.append(self.sweep_note)
        for card in self.dropped_fr:
            parts.append(f"FR card not read: {card}")
        parts.extend(self.saved_param_notes)
        parts.extend(self.chain_notes)
        for el in self.chain:
            if el.typ in _MATCH_CHAIN and _chain_f(el, "MHz", default=0.0) <= 0.0:
                # AK#1646: SimNEC retunes an MHz = 0 XMATCH at every
                # frequency; the app's tuner tunes once and holds.
                at = (
                    f"{self.freq_mhz:g} MHz"
                    if self.freq_mhz
                    else "the design frequency"
                )
                parts.append(
                    f"XMATCH {el.label or ''} retunes at every frequency in "
                    f"SimNEC; here the tuner tunes once, at {at}, and holds"
                )
        note = None
        if parts:
            body = "; ".join(parts)
            note = body[0].upper() + body[1:] + "."
        deck_note = self.deck.skipped_note()
        if note and deck_note:
            return f"{note} {deck_note}"
        return note or deck_note

    def mesh_note(self) -> str:
        """Why SimNEC's numbers for this file differ from ours by mesh, and
        how to compare on one mesh (AK#1679). Always given: SimNEC re-meshes
        every wire before it solves (its own segmentation pass, not a density
        formula), and antennaknobs does not emulate that — it solves the GW
        counts as written, and each ``JamSegments(N)`` as exactly N. When
        every wire is jammed SimNEC re-meshes none, and the two solve one mesh
        (AK#2215)."""
        pinned = set(self.deck.pinned_wires)
        if self.deck.wires and pinned >= set(range(len(self.deck.wires))):
            return (
                "Every wire's segment count is held by JamSegments, so SimNEC "
                "solves the file's own mesh, as this import does."
            )
        spw = (
            f" (NECOptions.segmentsPerWavelength = {self.seg_per_wl})"
            if self.seg_per_wl
            else ""
        )
        jammed = (
            f", and the {len(self.deck.pinned_wires)} JamSegments "
            f"wire{'s' if len(self.deck.pinned_wires) != 1 else ''} at "
            "exactly the jammed count"
            if self.deck.pinned_wires
            else ""
        )
        return (
            f"SimNEC re-meshes the wires before it solves{spw}; this import "
            f"solves the file's own segment counts{jammed}, so SimNEC's "
            "numbers differ from these by mesh. For a same-mesh comparison, "
            "import lastConstructedNEC.nec from ~/.SimNEC/<version>/ — the "
            "deck SimNEC actually solved."
        )

    def station_values(self) -> dict[str, float]:
        """The station chain's adjustable numbers, keyed as
        `SsnStation.values` keys them (AK#2222)."""
        return _chain_values(self.chain)

    def with_station_values(self, values) -> "SsnCircuit":
        """A copy with station chain values set, as
        `SsnStation.with_values` sets them; the file design's station knobs
        build through this."""
        chain = _chain_with_values(self.chain, values)
        return self if chain is self.chain else replace(self, chain=chain)

    def network(self, *, rig_port: str = "rig"):
        """The full circuit as a ``network.Network``, ready to return from
        ``build_network()``: the deck's translated branches and feed (via
        ``NecDeck.network()``, so parse with ``network=True``), plus the
        station chain re-hung between a virtual generator-side ``rig_port``
        node — where the ``Driven`` source moves to — and the deck's fed
        wire. An antenna-only file returns the deck network unchanged.

        The measurement planes follow SimNEC's blocks (AK#1679, AK#1681):
        ``rig`` is the GENERATOR, ``feed`` (the deck's fed port) is the
        antenna's own terminals, and every chain block gets a node of its
        own, named after its label, at the block's GENERATOR side — the
        point SimNEC reports under that block, the impedance looking into it
        and everything antenna-ward. A series block runs from its node to
        the next block's; a shunt block hangs on its node, which ideal
        pass-throughs join to its neighbours (`_through`). So a trailing
        shunt (C1 after L1, generator→antenna) sits upstream of ``feed``,
        and ``feed`` reads the antenna alone.

        Raises ``ValueError`` for a chain the app cannot faithfully rebuild:
        an element outside the captured set (see ``other_elements``), a
        non-ideal TRANSFORMER2, an S block whose file cannot be found, or a deck without exactly
        one source to attach the chain to (`_chain_feed`)."""
        return _hang_chain(
            self.deck.network(),
            self.chain,
            rig_port=rig_port,
            gen_zo=self.gen_zo,
            freq_mhz=self.freq_mhz,
            files=self.files,
        )


def _hang_chain(net, chain, *, rig_port, gen_zo, freq_mhz, files):
    """``net`` with the station ``chain`` re-hung between a virtual
    generator-side ``rig_port`` node, where its one source moves to as a
    ``Driven``, and the port that source drove (`_chain_feed`). See
    `SsnCircuit.network`; the same for any antenna's network
    (`SsnStation.network`, AK#2200)."""
    if not chain:
        return net
    bad = sorted({el.typ for el in chain if el.typ not in _CHAIN_TYPES})
    if bad:
        raise ValueError(
            f"station chain carries element(s) with no network "
            f"translation: {', '.join(bad)} — importing the antenna "
            f"while dropping them would misrepresent the circuit"
        )
    src = _chain_feed(net)
    feed_port = src.port
    ports = dict(net.ports)
    branches = list(net.branches)
    if rig_port in ports:
        raise ValueError(
            f"rig_port {rig_port!r} collides with an antenna port name — "
            f"pass a different rig_port"
        )
    ports[rig_port] = _net.PortVirtual(rig_port)

    nodes = _block_nodes(chain, taken=set(ports))
    # `at` is the node the next block attaches to. `pending` is a series
    # block whose antenna side is not wired yet: the next node closes it,
    # so two series blocks in a row meet with no pass-through between.
    at, pending = rig_port, None

    def attach(node):
        nonlocal pending
        if pending is None:
            branches.append(_through(at, node))
            return
        el, a, index = pending
        pending = None
        if el.typ in _MATCH_CHAIN:
            branches.append(_xmatch_tuner(el, a, node, index, gen_zo, freq_mhz))
        else:
            branches.append(_series_branch(el, a, node, files))

    for index, (el, node) in enumerate(zip(chain, nodes, strict=True), 1):
        ports[node] = _net.PortVirtual(node)
        attach(node)
        if el.typ in _SHUNT_CHAIN:
            branches.append(_shunt_branch(el, node))
        else:
            pending = (el, node, index)
        at = node
    attach(feed_port)
    # A current source names amperes, not an EMF, so the generator that
    # replaces one takes `Driven`'s default 1 V.
    emf = src.voltage if isinstance(src, _net.Driven) else 1 + 0j
    return _net.Network(
        ports=ports,
        branches=branches,
        sources=[_net.Driven(port=rig_port, voltage=emf)],
    )


def _chain_feed(net):
    """The one source a station chain replaces: its port is the feed the
    chain's antenna end attaches to (AK#2271).

    Either kind of source marks that feed. A ``DrivenCurrent`` is how
    ``nec_import`` reads EZNEC's NEC-2 current-source idiom -- an ``EX`` on a
    one-segment parked wire, coupled to the real feed segment by a gyrator
    ``NT`` (Y11 = Y22 = 0, Y12 = jB): `nec_import._collapse_gyrator_drives`
    (AK#1595) turns the pair into a current source ON the real segment,
    because the gyrator inverts impedance and the parked port reads
    1/(B²·Z_antenna). It is also how NEC-4's ``EX 6`` and NEC-5's ``EX 4``
    arrive. The generator replaces the deck's source whatever its kind, so
    the chain hangs on the segment the deck drives, and ``feed`` reads the
    antenna the deck alone reads there."""
    kinds = (_net.Driven, _net.DrivenCurrent)
    if len(net.sources) == 1 and isinstance(net.sources[0], kinds):
        return net.sources[0]
    if len(net.sources) == 1:
        raise ValueError(
            "a station chain attaches between the generator and the antenna's "
            "one feed; this antenna's one excitation is a "
            f"{type(net.sources[0]).__name__}, which drives no feed port"
        )
    where = ", ".join(repr(s.port) for s in net.sources) or "none"
    raise ValueError(
        "a station chain attaches between the generator and the antenna's "
        f"one feed; this antenna has {len(net.sources)} sources ({where}). "
        "Keep one EX in the NEC block -- EZNEC's current-source idiom, an EX "
        "on a parked one-segment wire with a gyrator NT (Y11 = Y22 = 0, "
        "Y12 = jB) to the feed segment, counts as one -- or put the EX "
        "directly on the feed segment"
    )


def _xmatch_tuner(el: SsnElement, rig: str, out: str, k: int, gen_zo, freq_mhz):
    """An XMATCH as antennaknobs' own self-tuning L tuner (AK#1646):
    `station.l_network_tuner(tune_to=...)`, from SimNEC's parameters
    (its manual, "The LC Matching Component")."""
    from .station import l_network_tuner

    where = "XMATCH element" + (f" {el.label}" if el.label else "")
    mode = (el.get("mode") or "auto").strip()
    if mode != "auto":
        raise ValueError(
            f"{where}: {mode!r} mode is not translated, only 'auto'. "
            "Replace it with the explicit SERIES_IND / SHUNT_CAP (or "
            "SERIES_CAP / SHUNT_IND) elements it stands for"
        )
    pass_ = (el.get("pass") or "low").strip().lower()
    if pass_ not in ("low", "high"):
        raise ValueError(f"{where}: pass {pass_!r} is not 'low' or 'high'")
    r = _chain_f(el, "R", default=0.0)
    x = _chain_f(el, "X", default=0.0)
    if x != 0.0:
        raise ValueError(
            f"{where}: a complex target (R {r:g}, X {x:g}) is not translated; "
            "SimNEC's manual does not say whether it presents R + jX or its "
            "conjugate"
        )
    if r == 0.0:
        if gen_zo is None:
            raise ValueError(
                f"{where}: matches to the generator's Zo, and this file's "
                "GENERATOR carries none"
            )
        r = gen_zo
    mhz = _chain_f(el, "MHz", default=0.0)
    if mhz <= 0.0:
        # SimNEC's MHz = 0 retunes at every generator frequency; the app's
        # tuner holds its tune (skipped_note says so), so it tunes at the
        # generator's own frequency, where SimNEC's would be at the start.
        mhz = freq_mhz or 0.0
    qc = _chain_f(el, "Qc", default=0.0)
    ql = _chain_f(el, "Ql", default=0.0)
    comp = l_network_tuner(
        tune_to=r,
        tune_at_mhz=mhz if mhz > 0.0 else None,
        mode=pass_,
        # SimNEC picks the side itself, by the same rule as "auto".
        shunt_at="auto",
        qc=qc if qc > 0.0 else None,
        ql=ql if ql > 0.0 else None,
    )
    name = (el.label or f"tuner{k}").replace(".", "_")
    return _net.Instance(name, comp, rig=rig, out=out)


def _block_nodes(chain, taken: set[str]) -> list[str]:
    """One node name per chain block, generator→antenna: its SimNEC label
    (AK#1679), made a usable port name — dots (the network's namespace
    separator) and spaces become ``_`` — or ``<type><index>`` for a block
    with none. A name another port already has gets ``_2``, ``_3``, ... ."""
    out: list[str] = []
    for index, el in enumerate(chain, 1):
        base = re.sub(r"[.\s]+", "_", (el.label or "").strip()).strip("_")
        base = base or f"{el.typ.lower()}{index}"
        name, n = base, 1
        while name in taken:
            n += 1
            name = f"{base}_{n}"
        taken.add(name)
        out.append(name)
    return out


def _through(a: str, b: str):
    """An ideal pass-through between two block nodes (AK#1679): SimNEC draws
    its blocks joined by bare wire, and a shunt block's node must still be a
    node of its own, or a plane on one side would carry the shunt on the
    other. An alias would MERGE the nodes, which is the defect; a `Through`
    is the network's explicit zero-impedance link, and draws as a wire
    (AK#2270)."""
    return _net.Through(a=a, b=b)


def _fnum(token: str, where: str, what: str) -> float:
    try:
        return float(token.rstrip(";"))
    except ValueError:
        raise ValueError(f"{where}: bad {what} value {token!r}") from None


# SimNEC's `Conductivities.<metal>` names (AK#1647), as SimNEC defines them:
# each is 1/resistivity in S/m, from these resistivities in ohm-metres, and
# `perfect` is 0, which `mhosPerMeter` reads as a perfect wire. SimNEC's release
# notes say the table was "set to match EZNEC's", and copper's 5.7471e7 is
# EZNEC's own figure (WA7ARK's EZNEC deck writes `LD 5 ... 5.7471E+7`).
_RESISTIVITY_OHM_M = {
    "silver": 1.59e-8,
    "copper": 1.74e-8,
    "gold": 2.44e-8,
    "aluminum": 4.0e-8,
    "zinc": 6.0e-8,
    "tin": 1.14e-7,
    "chromium": 1.25e-7,
    "lowcarbonsteel": 1.43e-7,
    "lead": 2.2e-7,
    "stainless": 6.9e-7,
}
_CONDUCTIVITY_NAME = re.compile(r"^Conductivities\.(\w+)$", re.IGNORECASE)


def _mhos(token: str, where: str, what: str) -> float:
    """A wire conductivity in S/m: a number, or a SimNEC `Conductivities.<name>`
    (0 = a perfect wire either way)."""
    m = _CONDUCTIVITY_NAME.match(token.rstrip(";"))
    if not m:
        return _fnum(token, where, what)
    name = m.group(1).lower()
    if name == "perfect":
        return 0.0
    if name not in _RESISTIVITY_OHM_M:
        known = ", ".join(["perfect", *_RESISTIVITY_OHM_M])
        raise ValueError(
            f"{where}: {what} names Conductivities.{m.group(1)}, which SimNEC "
            f"does not define (it has {known})"
        )
    return 1.0 / _RESISTIVITY_OHM_M[name]


# ---------------------------------------------------------------------------
# dcl constants in the NEC cards (AK#1714)
# ---------------------------------------------------------------------------
# SimNEC's NEC portal evaluates a card field as an expression in its own
# language (Anvil), so a parametrised block names constants the script
# declares above `NEC2` (AC6LA's 4nec2 conversions: "replace all SY with dcl"):
#
#     dcl hgh = 50*0.3048 ; // Height (50 feet)
#     NEC2
#     GW 2 19 -len 0 hgh len 0 hgh rad
#
# The import evaluates those constants and fields itself, with a parser for
# the subset of Anvil below (the Anvil Programming Manual: Appendix A for the
# operators, Appendix B for the functions and constants), and hands
# `parse_nec` the block with every such field replaced by its value's `repr`
# -- a deck of plain numbers. It never goes through 4nec2's SY evaluator: the
# two languages differ in their trig unit, their suffixes (SimNEC's `5m` is
# 5 mm), the binding of unary minus against `^`, and case (SimNEC names are
# case-sensitive).
#
# Read: numbers with SimNEC's SI suffix (`1.054u`, `30p`, `5m`: `_SI_SUFFIX`),
# `+ - * / %`, `^` and `**` (both power), unary `+ -`, parentheses, the
# constants `Pi`, `mpf`, `fpm`, the functions `Sqrt Abs Int Sin Cos Tan Asin
# Acos Atan` and the two-argument `Max Min`, and names the script sets once as
# constants. Refused by name:
# the `j` operator and complex values, `/_`, `|||`, comparisons and `?:`,
# member access (`G.MHz`), Anvil's `^T` / `^I` / `^*` suffix operators, any
# other function, and a result that is not a finite real (Anvil's numbers
# are complex; a root of a negative has no card value).
#
# Where Anvil's behaviour is a convention rather than something its manual
# pins, it is one field of `ANVIL` -- measured in SimNEC itself -- and the
# evaluator reads it only there.


@dataclass(frozen=True)
class _AnvilRules:
    """The conventions of SimNEC's expression evaluator that the import
    depends on (AK#1714), each MEASURED by running probe circuits through
    SimNEC 5.3 (legacyNEC2C) and reading the deck it constructed:
    scratch/simnec-expr-probe/probe{A,B,D,E,F}.ssn, captured as
    captured-1414{20,34}.nec and captured-1427{22,31,38}.nec.
    tests/test_ssn_dcl_knobs_1714.py pins every
    probe row against SimNEC's printed value (`SIMNEC_MEASURED`)."""

    # Sin/Cos/Tan take, and Asin/Acos/Atan return, radians: SimNEC printed
    # Sin(30) = -0.9880316 and Atan(1) = 0.7853982 (4nec2's SY trig is in
    # degrees).
    trig_unit: str = "radians"
    # Unary minus binds tighter than ^ / **: -2^2 = +4.
    unary_over_power: bool = True
    # `a^b^c` groups left: 2^3^2 = 64. "right" or None (refuse) otherwise.
    power_assoc: str | None = "left"
    # `%` takes the sign of the dividend (fmod, Java's `%`): SimNEC printed
    # -7%3 = -1, 7%-3 = 1, -7.5%2 = -1.5 (probeD_more.ssn,
    # captured-142722.nec). "floor" is the other convention.
    modulus: str = "fmod"
    # Int(x) truncates toward zero: Int(-2.7) = -2.
    int_rounding: str = "trunc"
    # Built-in names are case-sensitive: on probeC_case.ssn (`sin(30)`,
    # `SIN(30)`) SimNEC refused the circuit, "Missing Method Declaration (or
    # inconsistent number of args) (maybe: 'Sin' ...Capitalization)".
    builtins_case_sensitive: bool = True


ANVIL = _AnvilRules()


def _anvil_trig(fn):
    def call(x):
        return fn(math.radians(x) if ANVIL.trig_unit == "degrees" else x)

    return call


def _anvil_arc(fn):
    def call(x):
        r = fn(x)
        return math.degrees(r) if ANVIL.trig_unit == "degrees" else r

    return call


def _anvil_int(x: float) -> float:
    return float(math.trunc(x) if ANVIL.int_rounding == "trunc" else math.floor(x))


_SIM_FUNCS = {
    "Sqrt": math.sqrt,
    "Abs": abs,
    "Int": _anvil_int,
    "Sin": _anvil_trig(math.sin),
    "Cos": _anvil_trig(math.cos),
    "Tan": _anvil_trig(math.tan),
    "Asin": _anvil_arc(math.asin),
    "Acos": _anvil_arc(math.acos),
    "Atan": _anvil_arc(math.atan),
}
# The two-argument functions, spelled as SimNEC's own scripts spell them
# (`Max(<gain>, -50)` in the AK#1714 fixtures). Read for a clamp on a knob,
# `P = Max(Min(P, 90), 10);` (AK#2290).
_SIM_FUNCS2 = {"Max": max, "Min": min}
# Appendix B: Pi; mpf and fpm are metres per foot and feet per metre, whose
# definition is the international foot.
_SIM_CONSTANTS = {"Pi": math.pi, "mpf": 0.3048, "fpm": 1.0 / 0.3048}


def _builtin(table: dict, name: str):
    """``name``'s entry in a built-in table, under `ANVIL`'s case rule."""
    if name in table:
        return table[name]
    if not ANVIL.builtins_case_sensitive:
        for key, value in table.items():
            if key.lower() == name.lower():
                return value
    return None


def _documented_spelling(table: dict, name: str) -> str | None:
    """The built-in ``name`` folds onto, spelled as the manual spells it."""
    return next((k for k in table if k.lower() == name.lower()), None)


# A number, with a trailing SI suffix glued on (`1.054u`, `30p`), a name
# (`len`, `$tmp`), or an operator (`/_` only so that it is refused by name).
_SIM_TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)(?P<suf>[A-Za-zµ]\w*)?"
    r"|(?P<name>\$?[A-Za-z_]\w*)"
    r"|(?P<op>\*\*|/_|[-+*/%^(),])"
    r")"
)
_SIM_ADD = ("+", "-")
_SIM_MUL = ("*", "/", "%")
_SIM_POW = ("**", "^")
# `j50`, `j`: Anvil's "multiply by j" unary operator, i.e. a complex value.
_SIM_IMAGINARY = re.compile(r"^j(?:\d|$)")


def _sim_tokens(text: str, what: str) -> list[tuple[str, object]]:
    toks: list[tuple[str, object]] = []
    pos = 0
    while pos < len(text):
        m = _SIM_TOKEN.match(text, pos)
        if m is None or m.end() == pos:
            if not text[pos:].strip():
                break
            raise ValueError(
                f"{what}: {text[pos:].strip()!r} is SimNEC syntax this import "
                "does not read"
            )
        pos = m.end()
        if m.group("num") is not None:
            num, suf = m.group("num"), m.group("suf")
            if suf is None:
                toks.append(("num", float(num)))
            elif suf in _SI_SUFFIX:
                toks.append(("num", _si_float(num + suf)))
            elif suf == "g":
                raise ValueError(
                    f"{what}: {num + suf!r} is a SimNEC wire gauge (AWG), "
                    "which this import does not read"
                )
            else:
                raise ValueError(f"{what}: {num + suf!r} has no SI suffix SimNEC reads")
        elif m.group("name") is not None:
            name = m.group("name")
            if _SIM_IMAGINARY.match(name):
                raise ValueError(
                    f"{what}: {name!r} is a complex value (SimNEC's j operator), "
                    "which a card field here cannot hold"
                )
            toks.append(("name", name))
        elif m.group("op") == "/_":
            raise ValueError(f"{what}: SimNEC's rotate operator '/_' is not read here")
        else:
            toks.append(("op", m.group("op")))
    return toks


def _sim_parse(text: str, what: str):
    """One SimNEC expression as a tree: ``("num", value)``, ``("name", n)``,
    ``("const", name)``, ``("call", name, arg)``, ``("call2", name, a, b)``
    (`_SIM_FUNCS2`), ``("neg", x)`` or
    ``("bin", op, a, b)``, grouped by Anvil's precedence under `ANVIL`.
    Anything outside the subset is a ValueError that names the construct."""
    toks = _sim_tokens(text, what)
    i = 0

    def peek():
        return toks[i] if i < len(toks) else (None, None)

    def take():
        nonlocal i
        i += 1
        return toks[i - 1]

    def at_op(ops) -> bool:
        kind, val = peek()
        return kind == "op" and val in ops

    def primary():
        kind, val = peek()
        if kind == "num":
            take()
            return ("num", val)
        if kind == "name":
            take()
            if peek() == ("op", "("):
                funcs = {**_SIM_FUNCS, **_SIM_FUNCS2}
                spelled = _documented_spelling(funcs, val)
                if spelled is not None and _builtin(funcs, val) is None:
                    # SimNEC's own refusal: "(maybe: 'Sin' ...Capitalization)".
                    raise ValueError(
                        f"{what}: SimNEC has no function {val}(...); its names "
                        f"are case-sensitive (did you mean {spelled!r}?)"
                    )
                if _builtin(funcs, val) is None:
                    raise ValueError(
                        f"{what}: the function {val}(...) is not read here "
                        f"(this import reads {', '.join(funcs)})"
                    )
                take()
                arg = additive()
                if _builtin(_SIM_FUNCS2, val) is not None:
                    if peek() != ("op", ","):
                        raise ValueError(f"{what}: {val}(...) takes two arguments")
                    take()
                    arg2 = additive()
                    if peek() != ("op", ")"):
                        raise ValueError(f"{what}: {val}(...) takes two arguments")
                    take()
                    return ("call2", val, arg, arg2)
                if peek() != ("op", ")"):
                    raise ValueError(f"{what}: expected ')' after {val}(...")
                take()
                return ("call", val, arg)
            if _builtin(_SIM_CONSTANTS, val) is not None:
                return ("const", val)
            return ("name", val)
        if (kind, val) == ("op", "("):
            take()
            inner = additive()
            if peek() != ("op", ")"):
                raise ValueError(f"{what}: unbalanced parenthesis")
            take()
            return inner
        if kind is None:
            raise ValueError(f"{what}: ends unexpectedly")
        raise ValueError(f"{what}: unexpected {val!r}")

    def signed(sub):
        if at_op(("-", "+")):
            op = take()[1]
            x = signed(sub)
            return ("neg", x) if op == "-" else x
        return sub()

    def exponent(op):
        # What follows a power operator. `^*`, `^T`, `^I` are Anvil suffix
        # operators (conjugate, transpose, identity). `^-1` is its matrix
        # inverse, but on a scalar it is the power: SimNEC printed 2^-1 = 0.5
        # (probeE_negexp.ssn, captured-142731.nec).
        kind, val = peek()
        if op == "^" and (
            (kind, val) == ("op", "*") or (kind == "name" and val in ("T", "I"))
        ):
            raise ValueError(
                f"{what}: '^{val}' is an Anvil suffix operator, not read here"
            )
        return signed(primary) if ANVIL.unary_over_power else primary()

    def power():
        base = signed(primary) if ANVIL.unary_over_power else primary()
        operands = [base]
        while at_op(_SIM_POW):
            operands.append(exponent(take()[1]))
        if len(operands) > 2 and ANVIL.power_assoc is None:
            raise ValueError(f"{what}: a chained power is ambiguous; parenthesise it")
        if ANVIL.power_assoc == "left":
            tree = operands[0]
            for x in operands[1:]:
                tree = ("bin", "^", tree, x)
            return tree
        tree = operands[-1]
        for x in reversed(operands[:-1]):
            tree = ("bin", "^", x, tree)
        return tree

    def unary():
        return power() if ANVIL.unary_over_power else signed(power)

    def binary(sub, ops):
        lhs = sub()
        while at_op(ops):
            op = take()[1]
            lhs = ("bin", op, lhs, sub())
        return lhs

    def mul():
        return binary(unary, _SIM_MUL)

    def additive():
        return binary(mul, _SIM_ADD)

    tree = additive()
    if i != len(toks):
        raise ValueError(f"{what}: unexpected {toks[i][1]!r}")
    return tree


def _sim_names(tree) -> list[str]:
    """The script names ``tree`` reads, in order."""
    kind = tree[0]
    if kind == "name":
        return [tree[1]]
    if kind == "call":
        return _sim_names(tree[2])
    if kind == "neg":
        return _sim_names(tree[1])
    if kind in ("bin", "call2"):
        return _sim_names(tree[2]) + _sim_names(tree[3])
    return []


def _sim_field(field: str, what: str):
    """One NEC card field as a SimNEC expression tree.

    SimNEC's card reader ends a field at a ``+`` or ``-`` that directly
    follows a NUMBER outside parentheses; after a name the sign stays in the
    field. Measured on SimNEC 5.3 (scratch/simnec-expr-probe/probeG*.ssn,
    each a GW field): ``a-b`` and ``a-2`` read as one field (10, as
    captured-152608.nec / captured-152635.nec show), while ``12-b``, ``12-2``
    and ``8+b`` are refused with "expected an end of line" -- the card's
    fields overflow. So are ``gap/2+dy`` and ``12-dz``, while ``(gap/2+dy)
    (12-dz)`` and the sums moved into a ``dcl`` load
    (scratch/dan-1714-examples/invvee3*.ssn). On a card with a field to
    spare the split would read silently as two fields, so the field is
    refused here rather than read as one. An exponent's sign (``1e-3``) is
    part of the number."""
    depth, after_number = 0, False
    for kind, val in _sim_tokens(field, what):
        if (kind, val) == ("op", "("):
            depth += 1
        elif (kind, val) == ("op", ")"):
            depth -= 1
        elif kind == "op" and val in _SIM_ADD and after_number and depth == 0:
            raise ValueError(
                f"{what}: SimNEC ends a card field at the {val!r} after a "
                f"number in {field!r}; write ({field}) or move the sum into "
                "a dcl"
            )
        after_number = kind == "num"
    return _sim_parse(field, what)


def _sim_eval(tree, env: Mapping[str, float], what: str) -> float:
    """``tree``'s value with the script's constants ``env``: a finite real,
    or a ValueError naming ``what``."""

    def ev(t) -> float:
        kind = t[0]
        if kind == "num":
            return t[1]
        if kind == "name":
            return env[t[1]]
        if kind == "const":
            return _builtin(_SIM_CONSTANTS, t[1])
        if kind == "neg":
            return -ev(t[1])
        if kind == "call2":
            return float(_builtin(_SIM_FUNCS2, t[1])(ev(t[2]), ev(t[3])))
        if kind == "call":
            arg = ev(t[2])
            try:
                return _builtin(_SIM_FUNCS, t[1])(arg)
            except (ArithmeticError, ValueError) as e:
                raise ValueError(f"{what}: {t[1]}({arg:g}) failed: {e}") from None
        op, a, b = t[1], ev(t[2]), ev(t[3])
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
                if b == 0.0:
                    raise ZeroDivisionError("modulo by zero")
                r = math.fmod(a, b) if ANVIL.modulus == "fmod" else a % b
            else:
                r = a**b
        except (ArithmeticError, ValueError) as e:
            raise ValueError(f"{what}: '{a:g} {op} {b:g}' failed: {e}") from None
        if isinstance(r, complex):
            raise ValueError(f"{what}: '{a:g} {op} {b:g}' is not a real number")
        return r

    value = float(ev(tree))
    if not math.isfinite(value):
        raise ValueError(f"{what}: evaluates to {value}")
    return value


@dataclass(frozen=True)
class _Assign:
    """One assignment the script makes (AK#1714). ``expr`` is None for one
    that is not ``name = expr`` (an ``x++``, a ``+=``, a bare ``dcl x``).
    ``constant`` marks the constant forms: a top-level (outside any ``{ }``)
    ``dcl name = expr``, ``$name = expr``, ``prm name = expr`` or plain
    ``name = expr`` statement of its own. ``form`` says which: ``"dcl"``,
    ``"tmp"``, ``"prm"`` or ``"plain"`` (AK#1734), ``""`` for any other."""

    name: str
    expr: str | None
    comment: str
    line: int
    constant: bool
    stmt: str
    declares: bool = False
    form: str = ""


_NAME = r"\$?[A-Za-z_]\w*"
_DCL_ASSIGN = re.compile(rf"^dcl\s+({_NAME})\s*=(?!=)\s*(.*)$", re.DOTALL)
_DCL_BARE = re.compile(rf"^dcl\s+({_NAME})\s*$")
_TMP_ASSIGN = re.compile(r"^(\$[A-Za-z_]\w*)\s*=(?!=)\s*(.*)$", re.DOTALL)
# `prm name = expr` (AK#1734): Anvil's explicit passive declaration of an
# element parameter, assigned. And the implicit form, a plain `name = expr`
# with no dcl, $ or prm: the name is a parameter of the element all the same
# (the Anvil manual, "Passive Declaration"), and the script sets it.
_PRM_ASSIGN = re.compile(r"^prm\s+([A-Za-z_]\w*)\s*=(?!=)\s*(.*)$", re.DOTALL)
_PLAIN_ASSIGN = re.compile(r"^([A-Za-z_]\w*)\s*=(?!=)\s*(.*)$", re.DOTALL)
# `prm a;`, `prm a,b,c;`, `prm file[];` (AK#1734): declarations, no
# assignment. Each plain name is an input parameter, as a bare `a;` is; a
# `name[]` is a file parameter, not numeric, and not read here.
_PRM_DECL = re.compile(
    r"^prm\s+([A-Za-z_]\w*(?:\[\])?(?:\s*,\s*[A-Za-z_]\w*(?:\[\])?)*)$"
)
# Any other assignment inside a statement: `if (c) $x = 1`, `x += 2`,
# `$i++`, `for($i=0` -- the name is assigned, so not a constant.
_ANY_ASSIGN = re.compile(
    rf"(?<![\w$.])({_NAME})\s*(?:\*\*|<<|>>>?|[-+*/%^|&])?=(?!=)"
    rf"|(?:\+\+|--)\s*({_NAME})|(?<![\w$.])({_NAME})\s*(?:\+\+|--)"
)


def _assignments(stmt: str, depth: int, comment: str, line: int) -> list[_Assign]:
    """The assignments one directive statement makes."""
    for pat, form in (
        (_DCL_ASSIGN, "dcl"),
        (_TMP_ASSIGN, "tmp"),
        (_PRM_ASSIGN, "prm"),
        (_PLAIN_ASSIGN, "plain"),
    ):
        m = pat.match(stmt)
        if m and form in ("prm", "plain") and _ANY_ASSIGN.search(m.group(2)):
            # `a = b = 3` assigns b too: not a constant form, read below.
            break
        if m:
            return [
                _Assign(
                    m.group(1),
                    m.group(2).strip(),
                    comment,
                    line,
                    depth == 0,
                    stmt,
                    form=form,
                )
            ]
    m = _DCL_BARE.match(stmt)
    if m:
        return [_Assign(m.group(1), None, comment, line, False, stmt, declares=True)]
    return [
        _Assign(next(g for g in m.groups() if g), None, comment, line, False, stmt)
        for m in _ANY_ASSIGN.finditer(stmt)
    ]


# `Button Name()` before its `{`: a button whose body SimNEC runs only when
# it is clicked (AK#2215). `_structure` makes it a node `_Script` never runs.
_BUTTON = re.compile(r"Button\s+([A-Za-z_]\w*)\s*\(\s*\)$")
# A button as `_Script` records it, unread (AK#2215).
_BUTTON_UNREAD = re.compile(r"Button\s+[A-Za-z_]\w*\(\) \{ … \}$")
# `pl ...`: SimNEC's print-line statement, a display (AK#2215).
_PRINT_LINE = re.compile(r"pl(?![\w$.(=\[])")

# The script's control flow (AK#2204). A header keyword and its ( ) group:
# `if`, `while`, `for`, `switch`, and SimNEC's `at(phase)`, which runs its
# body only in the phases it names (the SimNEC Manual's "at" section).
_HEAD_KW = re.compile(r"(if|while|for|switch|at)\s*\(")
_ELSE = re.compile(r"else(?![\w$])\s*")
# `finalize { }`, as a bundled SimNEC insulation example writes one: a block
# run at some point of SimNEC's evaluation, not once per solve as written.
_PHASE_BLOCK = re.compile(r"finalize$")
# `dcl f(a, b)` before a `{`: a function (the F-block notes).
_FUNC = re.compile(
    r"dcl\s+(\$?[A-Za-z_]\w*)\s*\(\s*(\$?[A-Za-z_]\w*(?:\s*,\s*\$?[A-Za-z_]\w*)*)?\s*\)$"
)
# A `switch` body's labels: `case "x":`, `default:`.
_LABEL = re.compile(r'(?:case\s+(?:"[^"]*"|[^:"]+?)|default)\s*:(?!:)')
_RETURN = re.compile(r"return(?![\w$])\s*(.*)$", re.DOTALL)


@dataclass(frozen=True)
class _Head:
    """A control header at the start of a statement: its ``kind`` (``if``,
    ``while``, ``for``, ``switch``, ``at``, ``else``, ``do``, or ``block``
    for ``finalize``), its ``cond`` text, the header as written, and the
    ``rest`` of the statement: a brace-less body on the same statement."""

    kind: str
    cond: str | None
    text: str
    rest: str


def _header(text: str) -> _Head | None:
    m = _HEAD_KW.match(text)
    if m:
        close = _matching(text, m.end() - 1)
        if close is None:
            return None
        return _Head(
            m.group(1),
            text[m.end() : close].strip(),
            text[: close + 1],
            text[close + 1 :].strip(),
        )
    m = _ELSE.match(text)
    if m:
        return _Head("else", None, "else", text[m.end() :].strip())
    if text == "do":
        return _Head("do", None, "do", "")
    if _PHASE_BLOCK.match(text):
        return _Head("block", None, text, "")
    return None


def _opens_block(so_far: str) -> bool:
    """Whether a ``{`` after the statement text ``so_far`` opens a block:
    at a statement's start, or after a header with nothing following it (an
    ``else if (c)`` included), a function's ``dcl f(a)``, a ``Button Name()``,
    or a statement ending in a ``( … )`` group, a call that takes a block
    (``InCircuitWith(G.MHz = f) { … }``, AK#2215)."""
    if not so_far or _FUNC.match(so_far) or _BUTTON.match(so_far):
        return True
    if _ends_in_group(so_far):
        # `NelderMead (...) {`, `InCircuitWith(G.MHz = f) {`: a call that
        # takes a block (AK#2215).
        return True
    head = _header(so_far)
    while head is not None and head.rest:
        head = _header(head.rest)
    return head is not None


def _ends_in_group(text: str) -> bool:
    """Whether ``text`` ends in a top-level ``( … )`` group."""
    if not text.endswith(")"):
        return False
    depth = 0
    for k in range(len(text) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(text[k], 0)
        if depth == 0:
            return True
    return False


@dataclass
class _Node:
    """One piece of the script's structure (AK#2204): a ``stmt``; an ``if``
    (``cond``, ``body``, ``other`` the else branch or None); a ``loop``
    (``for``, ``while``, ``do``); a ``block`` (``guarded`` for one whose
    body runs only sometimes: a phase, a ``switch``; plain ``{ }`` is not);
    a ``func`` (``text`` its name, ``params``); or a ``button`` (``text`` its
    name), whose body is never run (AK#2215). ``text`` is a statement's
    text, or a header as written."""

    kind: str
    text: str
    line: int
    comment: str = ""
    cond: str | None = None
    body: list[_Node] = field(default_factory=list)
    other: list[_Node] | None = None
    guarded: bool = False
    params: tuple[str, ...] = ()


def _structure(units: list[tuple[str, int, str]]) -> list[_Node]:
    """The script's statements (``(text, line, comment)``, braces as their
    own units) as a tree of `_Node` (AK#2204). A header's body is the next
    statement or ``{ }`` block, or the rest of its own statement
    (``if (c) $x = 1``); an ``else`` belongs to the ``if`` before it. A stray
    ``}`` closes nothing, and the end of the script closes what is open."""
    pos = 0

    def peek() -> tuple[str, int, str] | None:
        return units[pos] if pos < len(units) else None

    def seq(closing: bool) -> list[_Node]:
        nonlocal pos
        out: list[_Node] = []
        while pos < len(units):
            if units[pos][0] == "}":
                pos += 1
                if closing:
                    return out
                continue
            out.append(one(None))
        return out

    def body_of(rest: str, line: int, comment: str) -> list[_Node]:
        if rest:
            nodes = [one((rest, line, comment))]
        elif peek() is None or peek()[0] == "}":
            return []
        else:
            nodes = [one(None)]
        # A `{ }` body is the header's own, not a block inside it.
        if nodes[0].kind == "block" and nodes[0].text == "{":
            return nodes[0].body
        return nodes

    def one(unit: tuple[str, int, str] | None) -> _Node:
        nonlocal pos
        if unit is None:
            unit = units[pos]
            pos += 1
        text, line, comment = unit
        if text == "{":
            return _Node("block", "{", line, comment, body=seq(True))
        func = _FUNC.match(text)
        if func and peek() is not None and peek()[0] == "{":
            pos += 1
            params = tuple(p.strip() for p in (func.group(2) or "").split(","))
            return _Node(
                "func",
                func.group(1),
                line,
                comment,
                body=seq(True),
                params=tuple(p for p in params if p),
            )
        button = _BUTTON.match(text)
        if button and peek() is not None and peek()[0] == "{":
            pos += 1
            return _Node("button", button.group(1), line, comment, body=seq(True))
        if (
            _ends_in_group(text)
            and _header(text) is None
            and peek() is not None
            and peek()[0] == "{"
        ):
            pos += 1
            return _Node("block", text, line, comment, body=seq(True), guarded=True)
        label = _LABEL.match(text)
        if label:
            rest = text[label.end() :].strip()
            if rest:
                return one((rest, line, comment))
            return _Node("block", "", line, comment)
        head = _header(text)
        if head is None:
            return _Node("stmt", text, line, comment)
        body = body_of(head.rest, line, comment)
        if head.kind == "if":
            other = None
            nxt = peek()
            else_head = _header(nxt[0]) if nxt is not None else None
            if else_head is not None and else_head.kind == "else":
                pos += 1
                other = body_of(else_head.rest, nxt[1], nxt[2])
            return _Node(
                "if", head.text, line, comment, cond=head.cond, body=body, other=other
            )
        if head.kind == "do":
            nxt = peek()
            until = _header(nxt[0]) if nxt is not None else None
            text = "do"
            if until is not None and until.kind == "while" and not until.rest:
                pos += 1
                text = f"do ... {until.text}"
            return _Node("loop", text, line, comment, body=body)
        if head.kind in ("for", "while"):
            return _Node("loop", head.text, line, comment, body=body)
        # `switch`, `at(...)`, `finalize`, an `else` with no `if`.
        return _Node("block", head.text, line, comment, body=body, guarded=True)

    return seq(False)


def _flatten(nodes: list[_Node], funcs: bool = False):
    """Every node of the tree, depth first; a function's body only when
    ``funcs``."""
    for n in nodes:
        yield n
        if n.kind not in ("func", "button") or funcs:
            yield from _flatten(n.body, funcs)
            yield from _flatten(n.other or [], funcs)


def _card_mnemonic(fields: list[str]) -> tuple[str, list[str]]:
    """``(mnemonic, value fields)``, a fused ``GW1`` split as `parse_nec`
    splits it."""
    head = fields[0]
    if len(head) > 2 and head[:2].isalpha() and head[2] in "0123456789.+-":
        return head[:2].upper(), [head[2:], *fields[1:]]
    return head.upper(), fields[1:]


def _plain_number(field: str) -> bool:
    try:
        _nec_float(field, "")
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class _DclConstant:
    """A script constant the cards read (AK#1714), in script order -- or an
    input parameter of the element (AK#1716, ``param``), whose ``expr`` is
    its saved value and ``stmt`` its bare ``name;`` statement, if any."""

    name: str  # as the script spells it (case-sensitive)
    expr: str
    tree: tuple
    comment: str
    line: int
    stmt: str
    param: bool = False
    # The `_Assign.form` of the constant's statement: "dcl", "tmp", "prm" or
    # "plain" (AK#1734); "" for an input parameter.
    form: str = ""
    # An input parameter the script clamps in place (`_Script.clamp`,
    # AK#2290): the clamp's tree, which reads the parameter's input value,
    # and its statement. The knob is the input; what the script reads after
    # the clamp is its value.
    clamp: tuple | None = None
    clamp_stmt: str = ""


@dataclass(frozen=True)
class _DclCards:
    """The block's cards, with the dcl constants they read (AK#1714).

    ``cards`` holds, per card, either the card as written (a comment, or a
    card of plain numbers) or ``(mnemonic, fields)`` with each field a plain
    string or an expression tree; `render` evaluates the constants in script
    order and writes the trees' values in."""

    cards: tuple
    constants: tuple[_DclConstant, ...]
    # FR cards not read (SimNEC's FR is advisory), with why.
    dropped: tuple[str, ...]
    # `$GW_<tag>.JamSegments(<expression>)` (AK#1716): (tag, expression
    # tree, the statement as written).
    jams: tuple[tuple[int, tuple, str], ...] = ()
    # The constants and input parameters a NECSource load or source reads,
    # each with its roles there (`_Script.load_roles`): (name, roles).
    loads: tuple[tuple[str, frozenset[str]], ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.constants)

    def values(self, where: str, overrides: Mapping[str, float] | None = None):
        """Each constant's value, in script order; an overridden one takes
        the override in place of its expression, at its definition, so the
        constants that read it follow."""
        env: dict[str, float] = {}
        for c in self.constants:
            if overrides and c.name in overrides:
                v = float(overrides[c.name])
            else:
                v = _sim_eval(c.tree, env, _constant_what(where, c))
            if c.clamp is not None:
                v = _sim_eval(c.clamp, {c.name: v}, f"{where}: {c.clamp_stmt!r}")
            env[c.name] = v
        return env

    def jam_counts(
        self, where: str, overrides: Mapping[str, float] | None = None
    ) -> dict[int, tuple[int, str]]:
        """Each expression JamSegments as ``tag -> (count, statement)``, the
        shape `_Script.jam` holds (AK#1716). The count must be a whole number
        of 1 or more: a literal ``JamSegments(0)`` is SimNEC's "auto-segment
        as usual" (the NECPortal manual), but a count a knob reaches 0 at, or
        a fraction, is refused by name rather than read as that switch or
        rounded."""
        if not self.jams:
            return {}
        env = self.values(where, overrides)
        out: dict[int, tuple[int, str]] = {}
        for tag, tree, stmt in self.jams:
            v = _sim_eval(tree, env, f"{where}: {stmt!r}")
            if not (v >= 1 and v.is_integer()):
                named = ", ".join(
                    f"{n} = {env[n]:g}" for n in dict.fromkeys(_sim_names(tree))
                )
                raise ValueError(
                    f"{where}: {stmt!r} asks for {v:g} segments"
                    + (f" ({named})" if named else "")
                    + "; JamSegments takes a whole count of 1 or more"
                )
            out[tag] = (int(v), stmt)
        return out

    def render(self, where: str, overrides: Mapping[str, float] | None = None):
        """The cards `parse_nec` reads: every expression field replaced by
        its value -- ``repr``, so the deck reads back the very double -- or,
        in an integer field (`_SY_INT_FIELDS`) holding a whole value, the
        integer."""
        env = self.values(where, overrides)
        out = []
        for card in self.cards:
            if isinstance(card, str):
                out.append(card)
                continue
            mnemonic, fields = card
            ints = _SY_INT_FIELDS.get(mnemonic, ())
            parts = [mnemonic]
            for k, f in enumerate(fields):
                if isinstance(f, str):
                    parts.append(f)
                    continue
                v = _sim_eval(f, env, f"{where}: {mnemonic} card field {k + 1}")
                parts.append(str(int(v)) if k in ints and v.is_integer() else repr(v))
            out.append(" ".join(parts))
        return out


def _saved_param_notes(script: _Script, dcl: _DclCards, where: str) -> tuple[str, ...]:
    """Each parameter the script assigns (AK#1734) whose value saved on the
    element is not the value the script gives it at the file's own
    constants. SimNEC runs the assignment before it reads the cards, so the
    script's value is the one solved, and the saved one is what an earlier
    run left; a mismatch means the file was edited since, and is reported
    rather than resolved silently."""
    passive = [c for c in dcl.constants if c.form in ("prm", "plain")]
    if not passive:
        return ()
    values = dcl.values(where)
    out = []
    for c in passive:
        if c.name not in script.params:
            continue
        raw = (script.params[c.name] or "").strip()
        try:
            tree = _sim_parse(raw, "")
            saved = None if _sim_names(tree) else _sim_eval(tree, {}, "")
        except ValueError:
            saved = None
        if saved != values[c.name]:
            out.append(
                f"element parameter {c.name}'s saved value {raw or '(empty)'} is "
                f"not used: the script sets it ({c.stmt!r} is "
                f"{values[c.name]!r})"
            )
    return tuple(out)


def _constant_what(where: str, c: _DclConstant) -> str:
    """Where a constant's own value is, for its refusals."""
    if c.param:
        return f"{where}: the element's parameter {c.name} = {c.expr!r}"
    return f"{where}: {c.stmt!r}"


def _dcl_cards(script: _Script, where: str) -> _DclCards:
    """The block's cards and the script constants they read (AK#1714).

    Every card field that is not a plain number is parsed as a SimNEC
    expression (see the note above `_AnvilRules`), whether or not the block
    names a constant: a bare `500m` is 0.5, as SimNEC reads it
    (probeF_literal.ssn, captured-142738.nec), never 4nec2's 500 metres, and
    a suffix SimNEC does not have (`mm`, `ft`, `in`, the gauge `g`) is
    refused by name. A card of plain numbers passes as written. The one
    exception is a block that carries SY cards of its own (4nec2's dialect):
    it goes to `parse_nec` as written. An FR card that names anything but a
    constant is dropped and reported: SimNEC's FR is advisory (the
    Generator's MHz drives its solve), and AC6LA's own 3-el Yagi names a
    `freq` whose dcl is commented out. Any other card naming something the
    script never sets as a constant is refused by name; so is a constant read
    before its definition, or one written in syntax outside the subset read
    here."""
    cards = list(script.cards)
    unchanged = _DclCards(tuple(cards), (), ())
    split = []
    for card in cards:
        if card[:2].upper() in ("CM", "CE"):
            split.append(None)
            continue
        mnemonic, fields = _card_mnemonic(_split_card_fields(card))
        if mnemonic == "SY":
            return unchanged
        split.append((mnemonic, fields))
    assigned: dict[str, list[_Assign]] = {}
    for a in script.assigns:
        assigned.setdefault(a.name, []).append(a)

    def constant(name: str) -> _Assign | None:
        if script.clamp(name) is not None:
            # An input, clamped in place: `_param_constant` (AK#2290).
            return None
        hits = [a for a in assigned.get(name, ()) if not a.declares]
        if len(hits) == 1 and hits[0].constant and hits[0].expr:
            if hits[0].form in ("prm", "plain") and (
                not _readable(hits[0].expr)
                or name in _sim_names(_sim_parse(hits[0].expr, ""))
            ):
                # `Trap23 = R2.z;`: a parameter the script sets from what is
                # no constant (a member, a string) -- an output (AK#1734).
                # So is one it sets from itself and anything more than
                # constants (`P = Max(P, Q);`): no clamp on an input.
                return None
            return hits[0]
        return None

    def known(name: str) -> bool:
        return constant(name) is not None or script.input_param(name)

    def why_not(name: str) -> str:
        hits = [a for a in assigned.get(name, ()) if not a.declares]
        # A name the script sets by `prm` or plain assignment, and never
        # declares with dcl, is a parameter of the element whether or not
        # the element saved it (AK#1734).
        passive = (
            len(hits) == 1
            and hits[0].form in ("prm", "plain")
            and not any(a.form == "dcl" or a.declares for a in assigned[name])
        )
        if (name in script.params or passive) and not name.startswith("$") and hits:
            return (
                f"a parameter of the element that the script assigns "
                f"({hits[0].stmt!r}), so an output SimNEC computes, not an input"
            )
        if not assigned.get(name):
            how = f"{name} = ...;" if name.startswith("$") else f"dcl {name} = ...;"
            spelled = _documented_spelling(_SIM_CONSTANTS, name)
            hint = (
                f"; SimNEC's names are case-sensitive (did you mean {spelled!r}?)"
                if spelled
                else ""
            )
            param = "" if name.startswith("$") else " or saves as an element parameter"
            return (
                f"which the script never defines (as `{how}` above NEC2){param}{hint}"
            )
        if len(hits) > 1:
            return (
                f"which the script assigns {len(hits)} times, so it is not a constant"
            )
        return (
            "which the script does not set as a constant (a `dcl`, `$`, `prm` "
            "or plain `name = value` assignment of its own, outside any { } "
            "block)"
        )

    out: list = []
    dropped: list[str] = []
    todo: list[str] = []
    for card, entry in zip(cards, split, strict=True):
        if entry is None:
            out.append(card)
            continue
        mnemonic, fields = entry
        parsed = [
            f
            if _plain_number(f)
            else _sim_field(f, f"{where}: {mnemonic} card {card!r}")
            for f in fields
        ]
        if all(isinstance(f, str) for f in parsed):
            out.append(card)
            continue
        names = [n for f in parsed if not isinstance(f, str) for n in _sim_names(f)]
        bad = [n for n in dict.fromkeys(names) if not known(n)]
        if bad and mnemonic == "FR":
            dropped.append(
                f"{card} (names {', '.join(bad)}, not a constant of the script; "
                "SimNEC's FR is advisory, and the Generator's MHz drives the solve)"
            )
            continue
        if bad:
            raise ValueError(
                f"{where}: the {mnemonic} card {card!r} names {bad[0]!r}, "
                f"{why_not(bad[0])}"
            )
        out.append((mnemonic, tuple(parsed)))
        todo.extend(names)

    # A JamSegments count may be an expression too (AK#1716).
    jams = []
    for tag, (arg, stmt) in script.jam_exprs.items():
        tree = _sim_parse(arg, f"{where}: {stmt!r}")
        names = _sim_names(tree)
        bad = [n for n in dict.fromkeys(names) if not known(n)]
        if bad:
            raise ValueError(f"{where}: {stmt!r} names {bad[0]!r}, {why_not(bad[0])}")
        jams.append((tag, tree, stmt))
        todo.extend(names)

    # The constants the cards read, and the ones those read, in script order.
    # An input parameter is set before the script runs, so any constant may
    # read it; the parameters come first, in the element's order.
    order = {id(a): k for k, a in enumerate(script.assigns)}

    def load_value(name: str, seen: frozenset[str] = frozenset()) -> float | None:
        """The value a constant a NECSource reads takes by the cards' rules,
        through what it reads, or None. One with none stays outside the
        constants -- read by the load alone, as before, and no knob --
        rather than refuse a file the load itself reads."""
        a = constant(name)
        try:
            if a is None:
                if not script.input_param(name):
                    return None
                return script.clamped(
                    name,
                    _sim_eval(_param_constant(script, name, where).tree, {}, ""),
                    where,
                )
            if name in seen:
                return None
            tree = _sim_parse(a.expr, "")
            env = {}
            for ref in _sim_names(tree):
                ra = constant(ref)
                if ra is not None and order[id(ra)] >= order[id(a)]:
                    return None
                env[ref] = load_value(ref, seen | {name})
                if env[ref] is None:
                    return None
            return _sim_eval(tree, env, "")
        except ValueError:
            return None

    # A slider or a constant a NECSource load or source reads is a constant
    # to it, as to a card (`_Script.load_params`, ``load_roles``).
    loads = sorted(
        n
        for n in {*script.load_params, *script.load_roles}
        if load_value(n) is not None
    )
    todo.extend(loads)

    param_order = {n: k for k, n in enumerate(script.params)}
    need: dict[str, _DclConstant] = {}
    while todo:
        n = todo.pop()
        if n in need:
            continue
        a = constant(n)
        if a is None:
            need[n] = _param_constant(script, n, where)
            continue
        tree = _sim_parse(a.expr, f"{where}: {a.stmt!r}")
        for ref in _sim_names(tree):
            if script.input_param(ref) and constant(ref) is None:
                clamp = script.clamp(ref)
                if clamp is not None and order[id(clamp)] >= order[id(a)]:
                    # SimNEC would read the input unclamped here, and the
                    # knob carries one value (AK#2290).
                    raise ValueError(
                        f"{where}: {a.stmt!r} reads {ref!r} before the script "
                        f"clamps it ({clamp.stmt!r})"
                    )
                todo.append(ref)
                continue
            ra = constant(ref)
            if ra is None:
                raise ValueError(f"{where}: {a.stmt!r} reads {ref!r}, {why_not(ref)}")
            if order[id(ra)] >= order[id(a)]:
                raise ValueError(
                    f"{where}: {a.stmt!r} reads {ref!r} before the script defines it"
                )
            todo.append(ref)
        need[n] = _DclConstant(n, a.expr, tree, a.comment, a.line, a.stmt, form=a.form)
    constants = tuple(
        sorted(
            need.values(),
            key=lambda c: (
                (0, param_order[c.name])
                if c.param
                else (1, order[id(constant(c.name))])
            ),
        )
    )
    return _DclCards(
        tuple(out),
        constants,
        tuple(dropped),
        tuple(jams),
        tuple(
            (n, frozenset(script.load_roles.get(n, {"other"})))
            for n in loads
            if n in need
        ),
    )


def _clamp_bounds(tree, name: str) -> tuple[float, float] | None:
    """The range a clamp's ``tree`` maps ``name`` into, read statically
    (AK#2290): ``name`` itself under nested ``Max`` / ``Min`` with constant
    other arguments, either side infinite when one is open. None for any
    other shape -- arithmetic on ``name`` included -- and for a clamp that
    bounds nothing."""

    def walk(t) -> tuple[float, float] | None:
        if t == ("name", name):
            return -math.inf, math.inf
        if t[0] != "call2":
            return None
        fn = _builtin(_SIM_FUNCS2, t[1])
        for inner, other in ((t[2], t[3]), (t[3], t[2])):
            if _sim_names(other):
                continue
            rng = walk(inner)
            if rng is None:
                return None
            try:
                c = _sim_eval(other, {}, "")
            except ValueError:
                return None
            return fn(rng[0], c), fn(rng[1], c)
        return None

    rng = walk(tree)
    if rng is None or rng == (-math.inf, math.inf) or not rng[0] < rng[1]:
        return None
    return rng


def _param_constant(script: _Script, name: str, where: str) -> _DclConstant:
    """An input parameter of the element (`_Script.input_param`) as the
    constant it is to the cards (AK#1716): its saved ``<v>``, read by the
    same number rules as a card field, naming nothing. Its tooltip is the
    `//` comment on its bare ``name;`` statement, when it has one."""
    raw = (script.params.get(name) or "").strip()
    what = f"{where}: the element's parameter {name} = {raw!r}"
    if not raw:
        raise ValueError(f"{what} carries no value")
    tree = _sim_parse(raw, what)
    if _sim_names(tree):
        raise ValueError(f"{what} is not a number")
    clamp = script.clamp(name)
    if clamp is None:
        comment, line, stmt = script.bare.get(name, ("", 0, name))
        return _DclConstant(name, raw, tree, comment, line, stmt, param=True)
    comment, line, stmt = script.bare.get(name, (clamp.comment, clamp.line, clamp.stmt))
    return _DclConstant(
        name,
        raw,
        tree,
        comment,
        line,
        stmt,
        param=True,
        clamp=_sim_parse(clamp.expr or "", f"{where}: {clamp.stmt!r}"),
        clamp_stmt=clamp.stmt,
    )


def _classify(
    dcl: _DclCards,
    where: str,
    ranges: Mapping[str, tuple[float, float]] | None = None,
) -> tuple[SySymbol, ...]:
    """The constants as `SySymbol` records, classified by `classify_sy`'s
    rules for a deck's SY symbols (AK#1705): a knob is a constant whose
    expression names no other constant and that reaches a card the design
    rebuilds (`_SY_REBUILT_CARDS`); one that names another is derived; one
    that reaches only FR is a frequency constant; one that sets the GS scale
    is a unit selector; the rest are inert. An integer knob is one that lands
    directly in integer card fields only, with a whole value, or is named in
    a JamSegments count, which is the GW card's count by another route
    (AK#1716). One a real field also reads stays real (AK#2295)."""
    values = dcl.values(where)
    direct: dict[str, set[str]] = {}
    int_use: set[str] = set()
    real_use: set[str] = set()
    gs_scale: set[str] = set()
    for card in dcl.cards:
        if isinstance(card, str):
            continue
        mnemonic, fields = card
        ints = _SY_INT_FIELDS.get(mnemonic, ())
        for k, f in enumerate(fields):
            if isinstance(f, str):
                continue
            for n in _sim_names(f):
                direct.setdefault(n, set()).add(mnemonic)
                if k in ints:
                    int_use.add(n)
                else:
                    real_use.add(n)
                if mnemonic == "GS" and k == 2:
                    gs_scale.add(n)
    # Names a JamSegments count reads directly: a knob that reaches one sets a
    # wire's segment count, which is the density role (AK#1757).
    jam_names: set[str] = set()
    for _tag, tree, _stmt in dcl.jams:
        for n in _sim_names(tree):
            direct.setdefault(n, set()).add("GW")
            int_use.add(n)
            jam_names.add(n)
    # A slider or constant a NECSource reads sets a load's value or place:
    # the LD role.
    load_roles = dict(dcl.loads)
    for n in load_roles:
        direct.setdefault(n, set()).add("LD")
    dependents: dict[str, set[str]] = {}
    for c in dcl.constants:
        for ref in _sim_names(c.tree):
            dependents.setdefault(ref, set()).add(c.name)

    def closure(name: str) -> set[str]:
        """``name`` and every constant derived from it, transitively."""
        seen, stack = {name}, [name]
        while stack:
            for d in dependents.get(stack.pop(), ()):
                if d not in seen:
                    seen.add(d)
                    stack.append(d)
        return seen

    def reach(name: str) -> frozenset[str]:
        out: set[str] = set()
        for k in closure(name):
            out |= direct.get(k, set())
        return frozenset(out)

    out = []
    for c in dcl.constants:
        refs = tuple(sorted(set(_sim_names(c.tree))))
        reaches = reach(c.name)
        value = values[c.name]
        integer, default = False, None
        if refs:
            kind = "derived"
        elif c.name in gs_scale:
            kind = "unit"
        elif not reaches & _SY_REBUILT_CARDS:
            kind = "frequency" if "FR" in reaches else "inert"
        else:
            kind = "knob"
            integer = (
                c.name in int_use and c.name not in real_use and value.is_integer()
            )
            default = int(value) if integer else value
        unit = factor = None
        if kind == "knob" and not integer:
            unit, factor, default = _load_unit(
                load_roles.get(c.name), direct.get(c.name), closure(c.name), c, value
            ) or (None, None, default)
        segment_count = kind == "knob" and bool(closure(c.name) & jam_names)
        declared = (ranges or {}).get(c.name) if kind == "knob" and c.param else None
        bounds = _clamp_bounds(c.clamp, c.name) if kind == "knob" and c.clamp else None
        if bounds is not None:
            # A clamp bounds the knob's window as a declared range does
            # (AK#2290): a value past it builds as the bound.
            lo, hi = declared or (-math.inf, math.inf)
            lo, hi = max(lo, bounds[0]), min(hi, bounds[1])
            declared = (lo, hi) if lo < hi else declared
        if declared is not None and factor:
            # The file declares it in SI; the knob reads in its unit.
            declared = (declared[0] / factor, declared[1] / factor)
        out.append(
            SySymbol(
                name=c.name,
                spelling=c.name,
                line=c.line,
                expr=c.expr,
                label=c.comment or None,
                kind=kind,
                value=value,
                assignments=0 if c.param else 1,
                refs=refs,
                reaches=reaches,
                unit=unit,
                unit_factor=factor,
                default=default,
                integer=integer,
                param_name=_param_name(c),
                segment_count=segment_count,
                declared_range=declared,
            )
        )
    return tuple(out)


# A load knob's unit by its one role in the load (`_Script.load_roles`):
# the units the station chain's L and C read in (`file_designs._STATION_KNOBS`).
_LOAD_UNITS = {
    "C": ("pF", 1e-12),
    "L": ("µH", 1e-6),
    "R": ("Ω", None),
    "%": ("%", None),
}


def _load_unit(roles, direct, closure, c: _DclConstant, value: float):
    """``(unit, factor, default)`` for a knob a NECSource reads in one role
    only (`_LOAD_UNITS`), or None. Only when that is all it does: a name in
    two roles, also on a card, or read by another constant keeps SI and no
    unit -- one value, so one unit, or none. The default is the value shown
    in the unit to 12 significant digits, as a station knob's is; at it the
    knob stands for the value saved (`SySymbol.symbol_value`)."""
    if not roles or len(roles) != 1 or direct != {"LD"} or closure != {c.name}:
        return None
    spec = _LOAD_UNITS.get(next(iter(roles)))
    if spec is None:
        return None
    unit, factor = spec
    if factor is None:
        return unit, None, value
    return unit, factor, float(f"{value / factor:.12g}")


def _param_name(c: _DclConstant) -> str:
    """The design param a constant is published as: `_element_param` for an
    input parameter, `_assigned_param` for a parameter the script assigns
    (``prm name = ...`` or a plain ``name = ...``, AK#1734), `_dcl_param`
    for a ``dcl`` or ``$`` constant."""
    if c.param:
        return _element_param(c.name)
    if c.form in ("prm", "plain"):
        return _assigned_param(c.name)
    return _dcl_param(c.name)


def _assigned_param(spelling: str) -> str:
    """The design param a parameter the script assigns a constant is
    published as (AK#1734): ``prm_<name>``, for ``prm name = 10.2;`` and for
    the plain ``name = 10.2;`` alike -- the explicit and the implicit form of
    one thing, a parameter of the element (Anvil's "Passive Declaration")
    whose value a script line sets. Not ``par_``: that knob stands for the
    value saved on the element, which the script overwrites on every run, so
    a hand edit of it moves nothing; this one stands for the script line.
    Not ``dcl_``: there is no dcl line to find."""
    return f"prm_{spelling}"


def _readable(expr: str) -> bool:
    """Whether ``expr`` is an expression this import can evaluate (the
    `_sim_parse` subset), names aside."""
    try:
        _sim_parse(expr, "")
    except ValueError:
        return False
    return True


def _dcl_param(spelling: str) -> str:
    """The design param a dcl constant is published as (AK#1714):
    ``dcl_<name>`` for ``dcl name``, ``tmp_<name>`` for a ``$name``
    temporary. SimNEC names are case-sensitive, and so is the param."""
    if spelling.startswith("$"):
        return f"tmp_{spelling[1:]}"
    return f"dcl_{spelling}"


def _element_param(spelling: str) -> str:
    """The design param an element parameter is published as (AK#1716):
    ``par_<name>``, SimNEC's own word for it ("Adding a Parameter to the
    circuit Element"). Not ``dcl_``: the two are different mechanisms in the
    file -- a ``dcl`` line the author edits, against a value SimNEC keeps on
    the element and shows in its parameter list -- and settings.toml stores
    a knob by this name, so it says which one the saved value sets."""
    return f"par_{spelling}"


# A script line that ends in one of these continues on the next line
# (AK#2204): the statement is not finished.
_CONTINUES = ("+", "-", "*", "/", "^", "|", "=", ",", "(", "&", "<", ">", "!", "?", ":")


# Calls that only draw or report (AK#2204): SimNEC's element picture and
# its output lines. Nothing they do reaches the antenna.
_DISPLAY_CALLS = frozenset({"BodyGraphic", "errorOutln", "outln", "out", "println"})
# The declaring keywords, spelled as SimNEC spells them (it is case-sensitive).
_DECLARE = frozenset({"dcl", "prm", "String"})


def _harmless_unapplied(stmt: str, model_funcs: frozenset[str] = frozenset()) -> bool:
    """Whether a statement the import leaves unapplied leaves the model alone
    (AK#2204), so the file may open without it: block structure and control
    headers, declarations and bare references, an assignment to a plain name
    that calls nothing that builds the antenna (a result read-out, a label,
    an unused constant), and the display calls. A call to one of the
    script's own functions in ``model_funcs`` (one whose body builds the
    antenna) is a model call too. Anything else left unread may change the
    antenna, and refuses the file by name."""
    s = stmt.strip()
    model = any(
        name in _MODEL_CALLS or name in model_funcs for name, _member in _called(s)
    )
    form = _form(s)
    if s in ("{", "}") or _header(s) is not None or form.keyword in _DECLARE:
        return not model
    if _BARE_NAME.match(s) or _BUTTON_UNREAD.match(s):
        return True
    if _PRINT_LINE.match(s):
        return not model
    if form.callee is not None and form.target is None and not form.keyword:
        if len(form.callee) == 1 and form.callee[0] in _DISPLAY_CALLS:
            return True
    if form.op is not None and form.target is not None and len(form.target) == 1:
        # `$x = ...`, and `$x += ...`: a plain name changes, and what reads
        # it then finds no one value and is refused by name itself.
        return not model
    return _STEP.fullmatch(s) is not None


# `$i++`, `--n`: a loop counter's step, which changes only that name.
_STEP = re.compile(r"(?:\+\+|--)\s*\$?[A-Za-z_]\w*|\$?[A-Za-z_]\w*\s*(?:\+\+|--)")


def _nblock_element(stmt: str) -> tuple[str, str, str] | None:
    """An N-block element line as ``(node, node, impedance expression)``
    (AK#2204), or None when ``stmt`` is not one: ``R`` takes its value as
    ohms (any expression, `R1 (1000 ||| L(2u)) a b`), ``X`` as j ohms, ``L``
    as henries and ``C`` as farads. An L or C with a Q is returned with the
    Q in its call, which the load reader refuses by name."""
    m = _NBLOCK.match(stmt)
    if not m or "=" in stmt.replace("==", ""):
        return None
    kind, rest = m.group(1), m.group(2).strip()
    if rest.startswith("("):
        depth = 0
        for k, ch in enumerate(rest):
            depth += {"(": 1, ")": -1}.get(ch, 0)
            if depth == 0:
                break
        else:
            return None
        value, tail = rest[1:k].strip(), rest[k + 1 :].split()
        inner = _top_split(value) if kind in "LC" else [value]
        if len(inner) > 1:
            value, tail = inner[0], [*tail, *inner[1:]]
    else:
        fields = rest.split()
        if not fields:
            return None
        value, tail = fields[0], fields[1:]
    if len(tail) < 2 or not all(re.fullmatch(r"\w+", n) for n in tail[:2]):
        return None
    extra = tail[2:]
    if kind in "RX" and extra:
        return None
    if kind == "R":
        expr = value
    else:
        expr = f"{kind}({', '.join([value, *extra])})"
    return tail[0], tail[1], expr


def _script_units(text: str, where: str):
    """The NEC-portal script as ``(kind, text, line, comment)`` units, in order
    (AK#2204): ``"card"`` for each card line of a ``NEC2 … NECEND`` block,
    ``"name"`` for a line that is only a ``//`` comment (the first names the
    block), and ``"stmt"`` for each statement, with the ``//`` comment of the
    line it ends on.

    A statement ends at a ``;`` outside parentheses, strings and comments,
    or at the end of a line that leaves it complete: a control header on a
    line of its own (``if (c)``, ``else``) stays its own statement, as the
    exporter writes them. It runs on across lines while a parenthesis is
    open, or when its line ends on an operator or a comma, as a statement
    split by hand does. ``//`` and ``/* … */`` are comments wherever they
    are, never inside a string; a ``/* */`` may span lines.

    A brace that opens or closes a block is a unit of its own, ``"{"`` or
    ``"}"``, with the line it is on: one at the start of a statement, or after
    a block header (`_opens_block`: ``if (c)``, ``else``, ``for (...)``,
    ``dcl f(a)``, ...). Any other brace is part of an expression
    (``{n1, n2}``, ``SelectOneOf {a, b} x``) and stays in its statement."""
    in_cards = False
    in_block = False  # inside /* */
    cur: list[str] = []  # the statement so far, comments removed
    start = 0
    depth = 0  # ( ) and [ ] nesting of the statement so far
    braces = 0  # expression { } nesting of the statement so far
    comment = ""

    def flush():
        nonlocal cur, depth, braces
        stmt = " ".join("".join(cur).split())
        cur, depth, braces = [], 0, 0
        return stmt

    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if in_cards:
            if _NECEND_LINE.match(line):
                in_cards = False
                continue
            if not line:
                continue
            if line[:2].upper() not in ("CM", "CE"):
                # SimNEC reads `//` as a comment inside the block too.
                line = line.split("//", 1)[0].rstrip()
            if line and line.split()[0].upper() != "EN":
                # A stray EN inside the block would make parse_nec stop
                # before the appended GS (units) / GE (ground) cards; the
                # importer supplies its own EN.
                yield "card", line, line_no, ""
            continue
        if not in_block and not cur and _NEC2_LINE.match(line):
            in_cards = True
            continue
        if not in_block and not cur and line.startswith("//"):
            yield "name", line[2:].strip(), line_no, ""
            continue
        comment = ""
        k, n = 0, len(raw)
        while k < n:
            ch = raw[k]
            if in_block:
                end = raw.find("*/", k)
                if end < 0:
                    k = n
                    break
                in_block, k = False, end + 2
                cur.append(" ")
                continue
            if raw.startswith("//", k):
                comment = raw[k + 2 :].strip()
                break
            if raw.startswith("/*", k):
                in_block, k = True, k + 2
                continue
            if ch == '"':
                end = raw.find('"', k + 1)
                if end < 0:
                    raise ValueError(f"{where}: line {line_no}: a string is not closed")
                if not "".join(cur).strip():
                    start = line_no
                cur.append(raw[k : end + 1])
                k = end + 1
                continue
            if ch in "{}" and depth == 0:
                so_far = " ".join("".join(cur).split())
                if (ch == "{" and _opens_block(so_far)) or (ch == "}" and not braces):
                    note = _comment_of(raw, k)
                    if so_far:
                        yield "stmt", flush(), start, note
                    cur = []
                    yield "stmt", ch, line_no, note
                    k += 1
                    continue
                braces += 1 if ch == "{" else -1
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth = max(0, depth - 1)
            if ch == ";" and depth == 0:
                stmt = flush()
                if stmt:
                    yield "stmt", stmt, start, _comment_of(raw, k)
                k += 1
                continue
            if not ch.isspace() and not "".join(cur).strip():
                start = line_no
            cur.append(ch)
            k += 1
        if in_block:
            continue
        so_far = "".join(cur).strip()
        if not so_far:
            cur = []
        elif depth == 0 and not so_far.endswith(_CONTINUES):
            yield "stmt", flush(), start, comment
        else:
            cur.append(" ")
    if in_cards:
        raise ValueError(f"{where}: NEC2 block is missing its NECEND")
    if in_block:
        raise ValueError(f"{where}: a /* comment is not closed")
    stmt = flush()
    if stmt:
        yield "stmt", stmt, start, comment


def _comment_of(raw: str, k: int) -> str:
    """The ``//`` comment after position ``k`` of ``raw``, outside strings."""
    q = False
    for j in range(k, len(raw) - 1):
        if raw[j] == '"':
            q = not q
        elif not q and raw.startswith("//", j):
            return raw[j + 2 :].strip()
    return ""


class _Script:
    """The NEC-portal ``<equ>`` script pulled apart: NEC cards, translated
    directives, the block name, and whatever was not understood. ``params``
    are the element's saved parameters (`_numeric_params`), which a
    directive may name (AK#1716)."""

    def __init__(
        self,
        text: str,
        where: str,
        params: Mapping[str, str | None] | None = None,
        overrides: Mapping[str, float] | None = None,
    ):
        self.params: Mapping[str, str | None] = params or {}
        self.cards: list[str] = []
        self.ground: None | str | tuple = None
        self.conductivity: float | None = None
        self.seg_per_wl: int | None = None
        # `NECUnits`, as written: SimNEC's DISPLAY units, never a scale on the
        # cards (AK#1625). Kept for what the file said, not for the geometry.
        self.display_units: tuple[str, ...] = ()
        self.name: str | None = None
        self.ignored: list[str] = []
        # `NECOptions.OSEnv("NAME", value)`: the (name, value) pairs as
        # written, quotes stripped. SimNEC hands them to the engine's
        # environment; here they are not applied (they stay in `ignored`) and
        # are kept only so the import can say which momwire feature one asks
        # for (`deck_pragma_note`).
        self.os_env: list[tuple[str, str]] = []
        # `$GW_<tag>.JamSegments(N)`: GW tag -> (segment count, the statement
        # as written) (AK#1679).
        self.jam: dict[int, tuple[int, str]] = {}
        # `$GW_<tag>.JamSegments(<expression>)`: GW tag -> (the expression,
        # the statement), evaluated by `_dcl_cards` (AK#1716). A tag's later
        # JamSegments replaces its earlier one, in either form.
        self.jam_exprs: dict[int, tuple[str, str]] = {}
        # Statements that are one bare name (`len;`), or a `prm` declaration
        # naming it (`prm len,hei;`, AK#1734), by name: (the line's `//`
        # comment, line number, the statement) of the first (AK#1716).
        self.bare: dict[str, tuple[str, int, str]] = {}
        # `NECOptions.segmentsPerWavelength = <name>`: the name, resolved
        # once the whole script is read (`_resolve_seg_per_wl`).
        self._seg_per_wl_name: str | None = None
        # Lumped loads on GW wires (AK#1683): the `R` components by their
        # node pair, and the NECSource statements attaching them.
        self._r_components: dict[tuple[str, str], tuple[str, str]] = {}
        self._load_sources: list[tuple[str, str, str, str, str]] = []
        # NECOptions.Insulation("W7EL", ...): (radial thickness m, eps_r, loss tangent).
        self.insulation: tuple[float, float, float] | None = None
        # `$GW_<tag>.Insulation(...)` (AK#2195): the same triple per tag,
        # over the circuit default for that wire.
        self.wire_insulation: dict[int, tuple[float, float, float] | None] = {}
        # Loads written inline (AK#2195): (expression, tag, percent, stmt).
        self._inline_loads: list[tuple[str, str, str, str]] = []
        # `.Insulation(...)` calls, (wire or NECOptions, argument texts, stmt),
        # read after the whole script (`_apply_insulation`, AK#2204).
        self._insulation_calls: list[tuple[str, list[str], str]] = []
        # The line of each wire's `.Insulation(...)`, for its refusal.
        self.insulation_lines: dict[int, int | None] = {}
        # Port declarations (`P2 w2 gnd`): each port's node pair, so a
        # NECSource on a port's nodes reads as the feed (AK#2195).
        self.port_nodes: set[frozenset[str]] = set()
        # Feeds and loads at a knot (a wire end included), which no NEC-2
        # card spells: (tag, segment, end) and (values, tag, segment, end),
        # placed on the deck once it is read (AK#2195).
        self.knot_feeds: list[tuple[int, int, int]] = []
        self.knot_loads: list[tuple[tuple, int, int, int]] = []
        # Feeds and loads between sites, at the percentage the script gives:
        # (tag, percent) and (values, tag, percent), placed with the knots.
        self.placed_feeds: list[tuple[int, float]] = []
        self.placed_loads: list[tuple[tuple, int, float]] = []
        # Every NECSource load's kind, in script order: "card" (a segment
        # centre, an LD card read with the deck), "knot" or "placed". The
        # deck's loads are put back in this order (`_place_at_knots`), so a
        # knob that moves a load between kinds never renumbers the loads.
        self.load_kinds: list[str] = []
        # Input parameters (sliders, AK#1716) a NECSource load or source
        # reads, for its value or its place: knobs, as the cards' are.
        self.load_params: set[str] = set()
        # Every name an applied NECSource reads, by the role it plays there
        # (`_apply_loads`): "C", "L" or "R" as the one argument of that
        # component, "%" as the place, "other" anywhere else.
        self.load_roles: dict[str, set[str]] = {}
        # Every assignment the script makes, in order (AK#1714): what
        # `_DclCards` reads the cards' names from.
        self.assigns: list[_Assign] = []
        # The script's own functions (AK#2204): name -> (parameters, return
        # tree), or why a call to it is not read (`_zexpand`).
        self.funcs: dict[str, _ZFunc] = {}
        # Lowercased names of the functions whose body calls something that
        # builds the antenna: a call to one is never a harmless read-out.
        self.model_funcs: frozenset[str] = frozenset()
        self._overrides: Mapping[str, float] = overrides or {}
        stmts: list[tuple[str, int, str]] = []
        for kind, stmt, line_no, comment in _script_units(text, where):
            if kind == "card":
                self.cards.append(stmt)
            elif kind == "name":
                if self.name is None:
                    self.name = stmt or None
            else:
                stmts.append((stmt, line_no, comment))
        tree = _structure(stmts)
        # How often the script's text assigns each name, every branch and
        # loop counted, functions' own bodies not: a condition reads only a
        # name assigned once in the whole script (`_condition`).
        self._written: dict[str, int] = {}
        for n in _flatten(tree):
            if n.kind != "func":
                for a in _assignments(n.text, 1, "", n.line):
                    self._written[a.name] = self._written.get(a.name, 0) + 1
        self.model_funcs = self._model_funcs(tree)
        self._run(tree, "run", True, None, where)
        self._apply_loads(where)
        self._resolve_seg_per_wl(where)

    def input_param(self, name: str) -> bool:
        """Whether ``name`` is an INPUT parameter of the element (AK#1716):
        saved on it as a ``<numericParam>``, and never assigned by the script
        -- not a `$` temporary (SimNEC Manual, "Variables and Basic
        Parameters": a `$` name is a temporary, never a parameter), not
        declared, not set anywhere. A parameter the script assigns
        (`Trap23 = R2.z;`, `SegCnt = ...` in an `at(...) { }` block) is an
        OUTPUT SimNEC computes and saves, and its saved value is a result."""
        return (
            not name.startswith("$")
            and name in self.params
            and (
                not any(a.name == name for a in self.assigns)
                or self.clamp(name) is not None
            )
        )

    def clamp(self, name: str) -> _Assign | None:
        """The statement that clamps the input parameter ``name`` in place
        (AK#2290), ``P = Max(Min(P, 90), 10);``, or None: the script's one
        assignment of a saved parameter, top level, reading only the
        parameter itself, constants and functions. SimNEC runs it on the
        slider's value before anything after it reads ``P``, so the slider
        is still the input, and the clamp a function of it. Reading any
        other name, the parameter is an output (`input_param`)."""
        if name.startswith("$") or name not in self.params:
            return None
        hits = [a for a in self.assigns if a.name == name]
        if len(hits) != 1:
            return None
        a = hits[0]
        if not (a.constant and a.expr and a.form in ("prm", "plain")):
            return None
        try:
            names = set(_sim_names(_sim_parse(a.expr, "")))
        except ValueError:
            return None
        return a if names == {name} else None

    def clamped(self, name: str, value: float, where: str) -> float:
        """The input parameter ``name``'s ``value`` as the script reads it
        after its `clamp`, if it has one."""
        a = self.clamp(name)
        if a is None:
            return value
        what = f"{where}: {a.stmt!r}"
        return _sim_eval(_sim_parse(a.expr or "", what), {name: value}, what)

    def _run(
        self, nodes: list[_Node], mode: str, const: bool, why: str | None, where: str
    ) -> None:
        """Read ``nodes`` (AK#2204). In ``"run"`` a statement is applied, as
        SimNEC runs it once per solve; ``const`` says whether an assignment
        there sets a constant (top level, or the taken branch of an ``if``
        whose condition is a constant, but not inside a plain ``{ }``). In
        ``"guard"`` -- a branch of a condition this import cannot evaluate, a
        loop body, a phase or ``switch`` block -- nothing is applied: each
        statement is left unread, ``why`` naming the construct, and refuses
        the file unless it is one that leaves the model alone. A branch not
        taken is not read at all."""
        for n in nodes:
            if n.kind == "stmt":
                self._statement(n, mode, const, why, where)
                continue
            if n.kind == "func":
                if mode == "run":
                    self.funcs[n.text] = self._function(n)
                continue
            if n.kind == "button":
                # SimNEC runs a button's body only when it is clicked (a tune,
                # a report), never in a solve; what a click changed is saved
                # in the file's own values (AK#2215).
                self.ignored.append(
                    _Located(
                        f"Button {n.text}() {{ … }}",
                        n.line,
                        "SimNEC runs a button only when it is clicked",
                    )
                )
                continue
            self.assigns.extend(_assignments(n.text, 1, n.comment, n.line))
            if n.kind == "if":
                taken = self._condition(n.cond or "") if mode == "run" else None
                if taken is None:
                    inside = why or (
                        f"inside {n.text}, whose condition this import cannot "
                        "evaluate to a constant"
                    )
                    self._run(n.body, "guard", False, inside, where)
                    self._run(n.other or [], "guard", False, inside, where)
                else:
                    self._run(
                        n.body if taken else n.other or [], mode, const, why, where
                    )
            elif n.kind == "loop":
                self._run(
                    n.body,
                    "guard",
                    False,
                    why or f"inside the loop {n.text}, which this import does not run",
                    where,
                )
            elif n.guarded:
                what = (
                    "which runs only in some of SimNEC's phases"
                    if n.text.startswith("at")
                    else "which this import does not evaluate"
                )
                self._run(
                    n.body, "guard", False, why or f"inside {n.text}, {what}", where
                )
            else:
                self._run(n.body, mode, False, why, where)

    def _statement(
        self, n: _Node, mode: str, const: bool, why: str | None, where: str
    ) -> None:
        stmt = _Located(n.text, n.line, why)
        constant = mode == "run" and const
        self.assigns.extend(_assignments(stmt, 0 if constant else 1, n.comment, n.line))
        if _BARE_NAME.match(stmt):
            self.bare.setdefault(stmt, (n.comment, n.line, stmt))
        m = _PRM_DECL.match(stmt)
        if m:
            for decl in m.group(1).split(","):
                decl = decl.strip()
                if not decl.endswith("[]"):
                    self.bare.setdefault(decl, (n.comment, n.line, stmt))
        if mode == "run":
            self._directive(stmt, where)
        else:
            self.ignored.append(stmt)

    def _function(self, n: _Node) -> _ZFunc:
        """A declared function as `_zexpand` calls it (AK#2204)."""
        body = [b for b in n.body if not (b.kind == "block" and not b.body)]
        ret = _RETURN.match(body[0].text) if len(body) == 1 else None
        if body and body[0].kind == "stmt" and ret and ret.group(1).strip():
            try:
                return n.params, _zparse(ret.group(1))
            except _Unread as e:
                return f"the function {n.text} returns what is not read here ({e})"
        return (
            f"the function {n.text} is not one `return <expression>;`, the only "
            "body this import evaluates"
        )

    @staticmethod
    def _model_funcs(tree: list[_Node]) -> frozenset[str]:
        """The functions (lowercased) whose bodies call something that builds
        the antenna, directly or through another of the script's functions."""
        bodies = {
            n.text.lower(): [b.text for b in _flatten(n.body, funcs=True)]
            for n in _flatten(tree)
            if n.kind == "func"
        }
        found: set[str] = set()
        grew = True
        while grew:
            grew = False
            for name, texts in bodies.items():
                if name not in found and any(
                    called in _MODEL_CALLS or called in found
                    for t in texts
                    for called, _member in _called(t)
                ):
                    found.add(name)
                    grew = True
        return frozenset(found)

    def _zparse(self, text: str):
        """``text`` as a value tree, the script's functions expanded."""
        return _zexpand(_zparse(text), self.funcs)

    def _condition(self, cond: str) -> bool | None:
        """The value of an ``if`` condition, or None when it is not a
        constant (AK#2204). It may read numbers, the script's functions,
        ``NECOptions.Engine`` and names assigned once in the whole script,
        by an assignment already run as a constant -- a knob among them at
        its override. ``NECOptions.Engine`` reads 2: where a script branches
        on SimNEC's engine, the reading follows its NEC-2 engine, the one
        whose cards the NEC2 block is. So the exporter's W7EL insulation
        under ``if (NECOptions.Engine == 2)`` is applied, and its NEC-5
        ``JamSegments`` for a 1-segment fed wire (AK#2091) is not: these
        engines take the NEC2 block's segment-centre feed. Anything else
        (``G.MHz``, an element parameter, a name set twice) is no
        constant."""
        busy: set[str] = set()

        def lookup(name: str):
            if name.lower() == "necoptions.engine":
                return ("num", 2 + 0j)
            hits = [a for a in self.assigns if a.name == name]
            if (
                self._written.get(name) != 1
                or len(hits) != 1
                or not hits[0].constant
                or not hits[0].expr
            ):
                raise _Unread(f"{name} is not a constant here")
            if name in self._overrides:
                return ("num", complex(float(self._overrides[name])))
            if name in busy:
                raise _Unread(f"{name} is defined in terms of itself")
            busy.add(name)
            try:
                return ("num", _znum(self._zparse(hits[0].expr), lookup))
            finally:
                busy.discard(name)

        try:
            return _zcond(cond, lambda e: _znum(self._zparse(e), lookup))
        except _Unread:
            return None

    def _resolve_seg_per_wl(self, where: str) -> None:
        """A `segmentsPerWavelength` naming an input parameter takes its saved
        value (AC6LA's Synth examples: `= segsWL`, a parameter of 10). It
        only feeds `mesh_note`: SimNEC's re-mesh is not emulated."""
        name = self._seg_per_wl_name
        if name is None:
            return
        what = "NECOptions.segmentsPerWavelength"
        if not self.input_param(name):
            raise ValueError(f"{where}: bad {what} value {name!r}")
        self.seg_per_wl = int(
            self.clamped(
                name, _fnum(self.params[name] or "", where, f"{what} ({name})"), where
            )
        )

    def _apply_loads(self, where: str) -> None:
        """Each NECSource load (an `R` component on a `$GW_<tag>` wire,
        AK#1683) as the LD card it stands for, appended to the cards. SimNEC
        places the load at the percentage itself: on a segment centre or a
        knot of the GW count it is that site's card (`segment`), and between
        sites the percentage is the place. A value or a place may name a
        constant or a slider (an input parameter, AK#1716), which is then a
        knob. One whose value or wire cannot be read is left unapplied (and
        so reported), as is an `R` component no NECSource attaches."""
        counts: dict[int, list[int]] = {}
        for card in self.cards:
            parts = re.split(r"[\s,]+", card.strip())
            if parts[0].upper() == "GW" and len(parts) > 2:
                try:
                    counts.setdefault(int(parts[1]), []).append(int(parts[2]))
                except ValueError:
                    continue

        def segment(
            tag: int, pct_text: str, exact: bool = False
        ) -> tuple[int, int, float | None] | None:
            """Where ``pct_text`` % of ``$GW_<tag>`` falls, as ``(segment,
            end, None)``: end 0 for a segment's centre (NEC-2's own
            attachment), or end 1 / 2 of that segment for a knot, a wire end
            included (AK#2195; the knot form NEC-5 decks use). Anywhere else
            is ``(0, 0, pct)``: SimNEC places a NECSource at the percentage
            itself, so it is carried as that exact place along the wire (the
            4nec2 percentage form, AK#1496), and each engine puts it there or
            on its nearest site and says so (`feed_placements`). None when
            the wire or the percentage cannot be read."""
            n = counts.get(tag, [])
            try:
                pct = _si_float(pct_text)
            except ValueError:
                return None
            if len(n) != 1:
                return None
            # A percentage is written to so many decimals: 95.45 for the
            # centre of segment 11 of 11 (95.4545...) is that centre, not a
            # place beside it. Within half its last digit is the place
            # (AK#2195); further off, the percentage is the place.
            digits = pct_text.split(".", 1)[1] if "." in pct_text else ""
            decimals = len(digits) if digits.isdigit() and not exact else 0
            # A whole number is exact: 40 means 40, not "about 40".
            tol = (
                max(1e-6, 0.5 * 10.0 ** (-decimals) / 100.0 * n[0])
                if decimals
                else 1e-6
            )
            x = pct / 100.0 * n[0]
            knot = round(x)
            if 0 <= knot <= n[0] and math.isclose(x, knot, abs_tol=tol):
                return (1, 1, None) if knot == 0 else (knot, 2, None)
            seg = round(x + 0.5)
            if 1 <= seg <= n[0] and math.isclose(x + 0.5, seg, abs_tol=tol):
                return seg, 0, None
            if not 0.0 < pct < 100.0:
                # 0 % and 100 % are knots, taken above; past them is off the
                # wire, which no engine can place.
                raise ValueError(
                    f"{where}: {pct_text}% of $GW_{tag} is off the wire; a "
                    "place along it is from 0% to 100%"
                )
            return 0, 0, pct

        # A value may name a constant the script sets once, as AC6LA's files
        # do (`dcl R_4 = 0+j50;` then `R4 (R_4) r4a r4b;`), and a wire may be
        # a variable holding one (`$w = $GW_3;`): read as their one value
        # (AK#2195, AK#2204). A name set more than once, or only inside a
        # block or a condition, has no one value, and what uses it refuses.
        sets: dict[str, list[str | None]] = {}
        for a in self.assigns:
            if self.clamp(a.name) is a:
                # An input clamped in place reads as its input (`param_value`).
                continue
            sets.setdefault(a.name, []).append(a.expr if a.constant else None)
        consts = {k: v[0].strip() for k, v in sets.items() if len(v) == 1 and v[0]}

        def cyclic(name: str, seen: frozenset[str] = frozenset()) -> bool:
            if name in seen:
                return True
            try:
                refs = _znames(self._zparse(consts[name]))
            except _Unread:
                return False
            return any(cyclic(r, seen | {name}) for r in refs if r in consts)

        def param_value(name: str) -> float:
            """An input parameter's value (a SimNEC slider, AK#1716): its knob
            override, else its saved ``<v>`` read as `_param_constant` reads
            it for the cards, so a knob at its default is the saved value to
            the bit. Recorded in ``load_params``: a load reads it, which
            makes it a knob (`_dcl_cards`)."""
            self.load_params.add(name)
            if name in self._overrides:
                return self.clamped(name, float(self._overrides[name]), where)
            raw = (self.params.get(name) or "").strip()
            what = f"{where}: the element's parameter {name} = {raw!r}"
            try:
                tree = _sim_parse(raw, what)
                if not raw or _sim_names(tree):
                    raise ValueError(what)
                value = _sim_eval(tree, {}, what)
            except ValueError:
                raise _Unread(f"{name}'s saved value {raw!r} is not a number") from None
            return self.clamped(name, value, where)

        def lookup(name: str):
            if name not in consts:
                if self.input_param(name):
                    return ("num", complex(param_value(name)))
                raise _Unread(f"{name} has no one constant value")
            if name in self._overrides:
                # A constant a load reads is a knob (`_dcl_cards`), set at
                # its definition, as the cards' constants are.
                return ("num", complex(float(self._overrides[name])))
            if cyclic(name):
                raise _Unread(f"{name} is defined in terms of itself")
            return self._zparse(consts[name])

        def written(text: str) -> str | None:
            """The number ``text`` is as WRITTEN: itself when it is a number,
            or the number a bare name stands for -- a constant set to one
            (``dcl P = 24.6;``, through names set to names) or a slider's
            saved value. None for anything computed. A place given by name is
            then read to the written number's own decimals, as if inline.
            A knob set to the value as written reads as written, so a knob
            at its default is the place imported; set elsewhere it is that
            value's own shortest spelling."""
            name = text.strip()
            for _ in range(8):
                if re.fullmatch(_NUM, name):
                    return name
                if self.input_param(name):
                    param_value(name)
                    if self.clamp(name) is not None:
                        return None  # computed by its clamp (AK#2290)
                    saved = (self.params.get(name) or "").strip()
                elif name in consts and name in self._overrides:
                    saved = consts[name]
                elif name in consts:
                    name = consts[name]
                    continue
                else:
                    return None
                if not re.fullmatch(_NUM, saved):
                    # Computed: exact, at any knob value.
                    return None
                if name not in self._overrides:
                    return saved
                v = float(self._overrides[name])
                if v == _si_float(saved):
                    return saved
                return str(int(v)) if v.is_integer() else repr(v)
            return None

        def roles(tree, seen: frozenset[str] = frozenset()) -> None:
            """Record in ``load_roles`` the role each name in ``tree`` plays
            (`_Script.load_roles`), through the constants it names."""
            kind = tree[0]
            if kind == "paren":
                roles(tree[1], seen)
            elif kind == "name":
                role(tree[1], "other", seen)
            elif kind == "call":
                arg = tree[2][0] if len(tree[2]) == 1 else None
                while arg is not None and arg[0] == "paren":
                    arg = arg[1]
                if tree[1] in ("C", "L", "R") and arg is not None and arg[0] == "name":
                    role(arg[1], tree[1], seen)
                else:
                    for a in tree[2]:
                        roles(a, seen)
            elif kind == "un":
                roles(tree[2], seen)
            elif kind == "bin":
                roles(tree[2], seen)
                roles(tree[3], seen)

        def role(name: str, what: str, seen: frozenset[str]) -> None:
            self.load_roles.setdefault(name, set()).add(what)
            if name in consts and name not in seen:
                try:
                    tree = self._zparse(consts[name])
                except _Unread:
                    return
                roles(tree, seen | {name})

        def read_roles(expr: str | None, pct_text: str) -> None:
            """The roles an applied load's value ``expr`` (None for a feed)
            and its place ``pct_text`` give the names they read."""
            if expr is not None:
                roles(self._zparse(expr))
            if re.fullmatch(r"\$?[A-Za-z_]\w*", pct_text.strip()):
                role(pct_text.strip(), "%", frozenset())
            elif not re.fullmatch(_NUM, pct_text.strip()):
                roles(self._zparse(pct_text))

        def number(text: str) -> float:
            v = _znum(self._zparse(text), lookup)
            if v.imag:
                raise _Unread(f"{text!r} is complex")
            return v.real

        def wire_tag(ref: str) -> int | None:
            for _ in range(8):
                m = re.fullmatch(r"\$GW_(\d+)", ref.strip())
                if m:
                    return int(m.group(1))
                if ref.strip() not in consts:
                    return None
                ref = consts[ref.strip()]
            return None

        self._apply_insulation(where, number, wire_tag)

        def values_of(expr: str):
            """The LD values of ``expr``, or None and why not."""
            try:
                return _zlumped(expr, lookup, self._zparse), None
            except _Unread as e:
                return None, str(e)

        def place(ref: str, pct_text: str):
            """``(tag, (segment, end, pct), why)``: the place (`segment`), or
            None and why."""
            tag = wire_tag(ref)
            if tag is None:
                return None, None, f"{ref.strip()} names no one GW wire"
            as_written = written(pct_text)
            if as_written is not None:
                at = segment(tag, as_written)
            else:
                try:
                    pct = number(pct_text)
                except _Unread as e:
                    return tag, None, str(e)
                # A computed place is exact, as a whole number is.
                at = segment(
                    tag,
                    repr(pct) if pct != int(pct) else str(int(pct)),
                    exact=True,
                )
            return tag, at, None if at else f"$GW_{tag} is not one GW card's wire"

        def add_load(values, tag, at) -> None:
            seg, end, pct = at
            if pct is not None:
                # Between sites: no NEC-2 card spells it; placed on the deck
                # after it is read, at the percentage (`_place_at_knots`).
                self.placed_loads.append((values, tag, pct))
                self.load_kinds.append("placed")
                return
            if end:
                # A knot has no NEC-2 card spelling: placed on the deck after
                # it is read (`_place_at_knots`).
                self.knot_loads.append((values, tag, seg, end))
                self.load_kinds.append("knot")
                return
            ldtyp, f1, f2, f3 = values
            self.cards.append(f"LD {ldtyp} {tag} {seg} {seg} {f1!r} {f2!r} {f3!r}")
            self.load_kinds.append("card")

        has_ex = any(c.split()[:1] == ["EX"] for c in self.cards)
        used: set[tuple[str, str]] = set()
        for a, b, ref, pct_text, stmt in self._load_sources:
            key = (a, b) if (a, b) in self._r_components else (b, a)
            comp = self._r_components.get(key)
            if comp is None and frozenset((a, b)) in self.port_nodes and not has_ex:
                # A port's own nodes on a wire: the feed, as SimNEC reads it
                # with no EX card in the block (AK#2195).
                tag, at, why = place(ref, pct_text)
                if at is None:
                    self.ignored.append(_located(stmt, why))
                    continue
                seg, end, pct = at
                if pct is not None:
                    self.placed_feeds.append((tag, pct))
                elif end:
                    self.knot_feeds.append((tag, seg, end))
                else:
                    self.cards.append(f"EX 0 {tag} {seg} 0 1 0")
                read_roles(None, pct_text)
                has_ex = True
                continue
            values, why = (
                values_of(comp[0])
                if comp
                else (None, f"no element line joins nodes {a} and {b}")
            )
            tag, at, why = place(ref, pct_text) if values else (None, None, why)
            if values is None or at is None:
                self.ignored.append(_located(stmt, why))
                continue
            used.add(key)
            add_load(values, tag, at)
            read_roles(comp[0], pct_text)
        for expr, ref, pct_text, stmt in self._inline_loads:
            values, why = values_of(expr)
            tag, at, why = place(ref, pct_text) if values else (None, None, why)
            if values is None or at is None:
                self.ignored.append(_located(stmt, why))
                continue
            add_load(values, tag, at)
            read_roles(expr, pct_text)
        for key, (_expr, stmt) in self._r_components.items():
            if key not in used:
                self.ignored.append(stmt)

    def _apply_insulation(self, where: str, number, wire_tag) -> None:
        """Each ``.Insulation(t, er, tand)`` call, its values and its wire
        read now that the whole script is in (AK#2195, AK#2204): on
        ``NECOptions`` the circuit's jacket, on a wire that wire's. One whose
        values or wire cannot be read is left unread, and so refused."""
        for ref, args, stmt in self._insulation_calls:
            circuit = ref.lower() == "necoptions"
            tag = None if circuit else wire_tag(ref)
            try:
                if len(args) != 3:
                    raise _Unread(
                        "it takes 3 values: thickness, permittivity, loss tangent"
                    )
                if tag is None and not circuit:
                    raise _Unread(f"{ref} names no one GW wire")
                thick, eps_r, tand = (number(a) for a in args)
            except _Unread as e:
                self.ignored.append(_located(stmt, str(e)))
                continue
            if not 0.0 <= tand < 1.0:
                raise ValueError(
                    f"{where}: {stmt!r} gives the insulation a loss tangent of "
                    f"{tand:g}; it must be at least 0 and below 1"
                )
            jacket = (thick, eps_r, tand) if thick > 0.0 else None
            if not circuit:
                self.insulation_lines[tag] = getattr(stmt, "line", None)
            if circuit:
                self.insulation = jacket
            else:
                self.wire_insulation[tag] = jacket

    def _directive(self, stmt: str, where: str) -> None:
        """Apply one statement the script runs, read from its parsed form
        (`_form`, AK#2204), or leave it in ``ignored``."""
        if _BARE_NAME.match(stmt) and stmt in self.params:
            # `Cm_F;` declares a slider the element saves (AK#1716): what reads
            # it -- a card, a NECSource, a station value bound to it
            # (`=A.Cm_F`) -- reads the saved value. Nothing to apply.
            return
        if _PORT_DECL.match(stmt):
            # Port declaration (P1 w1 gnd): circuit structure, and the node
            # pair a source NECSource names (AK#2195).
            parts = stmt.split()
            if len(parts) >= 3:
                self.port_nodes.add(frozenset(parts[1:3]))
            return
        if _PRM_DECL.match(stmt):
            # `prm len;`, `prm file[];`, `prm num; prm runs; prm logLvl;`
            # (AK#1734): a declaration, nothing to apply. A parameter the
            # cards read is read from the element's saved value.
            return
        f = _form(stmt)
        if f.calls(None, "JamSegments") and re.fullmatch(
            r"\$GW_\d+", f.callee[0], re.IGNORECASE
        ):
            # SimNEC names each NEC2-block GW wire `$GW_<tag>`, and
            # JamSegments fixes that wire's count (the NECPortal manual,
            # "Suggesting Wire Segmentation"), applied exactly (AK#1679). A
            # tag's later JamSegments replaces its earlier one, either form.
            tag = int(f.callee[0][4:])
            if len(f.args) == 1 and re.fullmatch(r"\d+", f.args[0]):
                self.jam[tag] = (int(f.args[0]), stmt)
                self.jam_exprs.pop(tag, None)
                return
            # An expression for the count (`JamSegments(segs)`, AC6LA's
            # DipoleVarLenSegs.ssn, AK#1716): evaluated with the script's
            # constants and the element's parameters by `_dcl_cards`, and
            # reported as not applied when it is not (a block of SY cards).
            self.jam_exprs[tag] = (f.inner.strip(), stmt)
            self.jam.pop(tag, None)
            self.ignored.append(stmt)
            return
        if f.calls("NECOptions", "OSEnv") and len(f.args) == 2:
            name = f.args[0].strip().strip('"')
            if name.startswith(ENV_PREFIX):
                # A momwire feature's variable (`MOMWIRE_X_<NAME>`) is a
                # speed or numerics switch of the engine, never part of the
                # model, so the file opens without it; the import says what
                # it asked for and applies nothing (`deck_pragma_note`). Any
                # other variable stays unread, and refuses as before.
                self.os_env.append((name, f.args[1].strip()))
                return
        if f.calls(None, "Insulation"):
            if f.args[0].startswith('"'):
                # SimNEC's W7EL (EZNEC) insulation, `NECOptions.Insulation(
                # "W7EL", t, er, tand)`, the circuit default, as the exporter
                # writes it (AK#1683); any other named correction is unread.
                if (
                    f.calls("NECOptions", "Insulation")
                    and f.args[0].upper() == '"W7EL"'
                    and len(f.args) == 4
                    and all(_ONE_TOKEN.fullmatch(x) for x in f.args[1:])
                ):
                    thick = _fnum(f.args[1], where, "Insulation thickness")
                    eps_r = _fnum(f.args[2], where, "Insulation permittivity")
                    tand = _fnum(f.args[3], where, "Insulation loss tangent")
                    if not 0.0 <= tand < 1.0:
                        raise ValueError(
                            f"{where}: {stmt!r} gives the insulation a loss "
                            f"tangent of {tand:g}; it must be at least 0 and "
                            "below 1"
                        )
                    # The jacket's dielectric loss (AK#2035), momwire#765.
                    self.insulation = (thick, eps_r, tand) if thick > 0.0 else None
                    return
            elif re.fullmatch(r"\$?[A-Za-z_]\w*", f.callee[0]):
                # `$GW_<tag>.Insulation(t, er, tand)`, or a variable holding
                # the wire, is SimNEC's per-wire (K6OIK) jacket;
                # `NECOptions.Insulation(t, er, tand)` the circuit-wide one
                # (AK#2195). Read once the whole script is in
                # (`_apply_insulation`), so its values may be constants.
                self._insulation_calls.append((f.callee[0], list(f.args), stmt))
                return
        if f.calls("errorOutln"):
            # An error line the script prints, as the exporter's engine
            # guards write it: nothing to apply.
            return
        if (
            f.callee is not None
            and [c.lower() for c in f.callee] == ["necsource"]
            and (
                (f.target is None and not f.keyword)
                or (
                    f.keyword.lower() in ("", "dcl")
                    and f.op == "="
                    and f.target is not None
                    and len(f.target) == 1
                )
            )
        ):
            # A NECSource call (AK#1683, AK#2195, AK#2204), optionally
            # assigned: a node pair `{a, b}` or a load's impedance (SimNEC's
            # shorthand for an `R` component on two nodes), the wire, and
            # the place along it as a percentage of its length.
            args = f.args
            if len(args) == 3 and args[0].startswith("{") and args[0].endswith("}"):
                nodes = _top_split(args[0][1:-1])
                if len(nodes) == 2 and all(re.fullmatch(r"\w+", n) for n in nodes):
                    self._load_sources.append((*nodes, args[1], args[2], stmt))
                    return
            elif len(args) == 3:
                self._inline_loads.append((args[0], args[1], args[2], stmt))
                return
            self.ignored.append(stmt)
            return
        element = _nblock_element(stmt)
        if element is not None:
            # Elements on the same two nodes are in parallel (AK#2204).
            n1, n2, expr = element
            key = (n1, n2) if (n2, n1) not in self._r_components else (n2, n1)
            if key in self._r_components:
                prev, prev_stmt = self._r_components[key]
                expr = f"({prev}) ||| ({expr})"
                stmt = _Located(
                    f"{prev_stmt}; {stmt}", getattr(prev_stmt, "line", None)
                )
            self._r_components[key] = (expr, stmt)
            return
        if f.calls("PerfectGround") and f.args == ("",):
            self.ground = "pec"
            return
        for call, kind in (
            ("SommerfeldGround", "finite"),
            ("MiniNECGround", "mininec"),
        ):
            if (
                f.calls(call)
                and len(f.args) == 2
                and all(_ONE_TOKEN.fullmatch(x) for x in f.args)
            ):
                # SommerfeldGround(mhos, dielectric) == (sigma, eps_r) — the
                # reverse of the ("finite", eps_r, sigma) spec, as on export.
                # SimNEC's own MININEC ground (its NECPortal manual,
                # "NECGrounds") takes the same order: perfect-ground
                # currents, the soil for the pattern alone, EZNEC's MININEC
                # type (AK#1655).
                sigma = _fnum(f.args[0], where, call)
                eps_r = _fnum(f.args[1], where, call)
                self.ground = (kind, eps_r, sigma)
                return
        if f.head.lower() == "necunits" and not f.keyword:
            units = [u for u in f.rest.split(",") if u.strip()]
            if not 1 <= len(units) <= 2:
                raise ValueError(f"{where}: bad NECUnits directive {stmt!r}")
            self.display_units = tuple(u.strip() for u in units)
            return
        if (
            f.target is not None
            and len(f.target) == 2
            and f.target[0].lower() == "necoptions"
            and f.op == "="
            and not f.keyword
            and f.value
            and len(f.value.split()) == 1
        ):
            option, value = f.target[1], f.value
            key = option.lower()
            if key == "mhospermeter":
                mhos = _mhos(value, where, f"NECOptions.{option}")
                self.conductivity = mhos if mhos > 0.0 else None
                return
            if key == "segmentsperwavelength":
                if _BARE_NAME.match(value.rstrip(";")):
                    self._seg_per_wl_name = value.rstrip(";")
                    return
                self.seg_per_wl = int(_fnum(value, where, f"NECOptions.{option}"))
                return
            if key == "fieldstep":
                # SimNEC's far-field step in degrees ("the step used when
                # computing and displaying the far field", 2 by default): a
                # display resolution, not part of the model. Our far field
                # has its own grid and refines the peak (AK#1669), so no
                # solved number depends on it and it is not a directive we
                # failed to apply. Still parsed, so a malformed one refuses.
                _fnum(value, where, f"NECOptions.{option}")
                return
        self.ignored.append(stmt)


def _place_at_knots(deck: NecDeck, script, where: str) -> NecDeck:
    """The deck with the script's knot feeds and loads on it (AK#2195): a
    source or load at a wire end, or between two segments, exactly where the
    script puts it, in the form a NEC-5 deck's end field gives
    (``NecFeed.edge`` / ``NecLoad.edge``). ``network()`` serves it as a
    vertex port; an engine with no knot port refuses it by name.

    A feed or load on no site of its wire (`_Script.placed_feeds`,
    ``placed_loads``) is carried at its percentage as a fraction from end 1,
    the form a 4nec2 percentage takes (``at``, AK#1496), on the segment
    whose centre is nearest: ``network()`` serves it as a positioned port.

    Two loads at one knot sit in series there, as two LD cards on one place
    do in NEC (checked against the licensed NEC-5 on a deck with two parallel
    RLC loads at one wire end: 0.1 ohm). A tag that names no single wire
    leaves its statement unread, and so refused."""
    if not (
        script.knot_feeds
        or script.knot_loads
        or script.placed_feeds
        or script.placed_loads
    ):
        return deck
    from .nec_import import NecFeed, NecLoad  # noqa: PLC0415 — only for these

    index: dict[int, list[int]] = {}
    for i, w in enumerate(deck.wires):
        index.setdefault(w.tag, []).append(i)

    def wire(tag: int) -> int:
        hits = index.get(tag, [])
        if len(hits) != 1:
            raise ValueError(
                f"{where}: $GW_{tag} names {len(hits)} wires after the block's "
                "transforms, so a place along it names no one wire"
            )
        return hits[0]

    def nearest(wi: int, pct: float) -> int:
        # `nec_import._percent_position`'s segment: the one whose centre is
        # nearest, strictly inside the wire, as `segment` places these.
        n = deck.wires[wi].n_seg
        return min(n, max(1, math.ceil(pct / 100.0 * n - 1e-9)))

    def leg(v: float) -> float | None:
        return v if v else None

    def load(values, wi, seg, edge=0, at=None):
        ldtyp, f1, f2, f3 = values
        if ldtyp == 4:
            return NecLoad(
                wi, seg, None, None, None, False, z=complex(f1, f2), edge=edge, at=at
            )
        return NecLoad(wi, seg, leg(f1), leg(f2), leg(f3), ldtyp == 1, edge=edge, at=at)

    feeds = list(deck.feeds)
    for tag, seg, end in script.knot_feeds:
        feeds.append(NecFeed(wire(tag), seg, 1 + 0j, edge=end))
    for tag, pct in script.placed_feeds:
        wi = wire(tag)
        feeds.append(NecFeed(wi, nearest(wi, pct), 1 + 0j, at=pct / 100.0))
    # The deck's own LD cards come first; the NECSource loads follow in
    # script order whatever their kind. Each NECSource LD card is one load
    # (one segment), appended after the NEC block's cards, so they are the
    # deck's last `n_card` loads, already in script order.
    n_card = script.load_kinds.count("card")
    block = list(deck.loads[: len(deck.loads) - n_card])
    cards = iter(deck.loads[len(deck.loads) - n_card :])
    knots = iter(script.knot_loads)
    placed = iter(script.placed_loads)
    loads = block
    for kind in script.load_kinds:
        if kind == "card":
            loads.append(next(cards))
        elif kind == "knot":
            values, tag, seg, end = next(knots)
            loads.append(load(values, wire(tag), seg, edge=end))
        else:
            values, tag, pct = next(placed)
            wi = wire(tag)
            loads.append(load(values, wi, nearest(wi, pct), at=pct / 100.0))
    return replace(deck, feeds=tuple(feeds), loads=tuple(loads))


def _jam_segments(
    deck: NecDeck, jam: dict[int, tuple[int, str]], where: str
) -> tuple[NecDeck, list[str]]:
    """The deck with each ``$GW_<tag>.JamSegments(N)`` applied (AK#1679), and
    the statements that could not be, for the not-applied note.

    SimNEC re-meshes every wire by its own density before it solves;
    ``JamSegments(N)`` is how a file fixes one wire at N segments instead.
    Here the file's N is the count, exactly: it replaces the GW count, and the
    wire is PINNED there (`NecDeck.resegmented`), so no engine's parity rule
    moves it — the even-count rule is for counts the app chooses, not ones the
    file sets. Each attachment keeps the place the GW count gave it. One that
    is then not on a site of N (a centre feed on an odd count, on a knot
    engine) is fed where it is by splitting the wire at the feed (AK#1511),
    never snapped to a neighbouring site.

    ``JamSegments(0)`` is SimNEC's "auto-segment as usual", which here means
    the GW count stands, unpinned. A tag no GW card declares, or one several
    wires carry after the deck's transforms, names no one wire: that
    statement is returned unapplied rather than guessed at."""
    counts: dict[int, int] = {}
    unapplied: list[str] = []
    for tag, (n, stmt) in jam.items():
        hits = [i for i, w in enumerate(deck.wires) if w.tag == tag]
        if len(hits) != 1:
            unapplied.append(stmt)
        elif n > 0:
            counts[hits[0]] = n
    try:
        return deck.resegmented(counts), unapplied
    except ValueError as e:
        raise ValueError(f"{where}: JamSegments: {e}") from None


def _is_unused_termination(label: str | None, params: dict) -> bool:
    """SimNEC's own terminating LOAD on a NEC-portal circuit: labelled
    ``NotUsed``, 0 + j0 ohm, no file. The antenna block's P1 port it closes
    carries nothing the NEC cards use, so every SimNEC circuit has one and
    reporting it as "not imported" on every file was noise (AK#1679). Only
    that exact element qualifies; any other LOAD is still reported."""
    if (label or "").strip() != "NotUsed":
        return False
    try:
        z = complex(float(params.get("ohms") or 0), float(params.get("johms") or 0))
    except ValueError:
        return False
    return z == 0 and (params.get("file") or "<none>").strip() == "<none>"


def _params(el) -> dict[str, str | None]:
    """An element's top-level ``<p><n>name</n><v>value</v></p>`` params."""
    return {p.findtext("n"): p.findtext("v") for p in el.findall("p")}


def _numeric_params(el) -> dict[str, str | None]:
    """The parameters SimNEC added to an element from its script (AK#1716),
    saved as ``<p><numericParam>len</numericParam><v>10.2</v></p>``: name
    (case-sensitive) -> the saved value text, in the element's order."""
    return {
        p.findtext("numericParam"): p.findtext("v")
        for p in el.findall("p")
        if p.find("numericParam") is not None
    }


def parse_declared_range(text: str | None) -> tuple[float, float] | None:
    """SimNEC's per-field range, ``{lo,hi}`` with SI suffixes (``{-10k,10k}``,
    ``{1p,500p}``), optionally led by a number (``0 {.005,50k}``, which is
    read as its braces). None for an empty, unparseable or non-increasing
    one: a malformed range is no range, never an error."""
    if not text:
        return None
    m = re.search(r"\{([^{},]+),([^{},]+)\}", text)
    if m is None:
        return None
    try:
        lo, hi = _sweep_number(m.group(1)), _sweep_number(m.group(2))
    except ValueError:
        return None
    if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
        return None
    return lo, hi


def _declared_ranges(el) -> dict[str, tuple[float, float]]:
    """Each element parameter's declared range (``<format>`` ``range``), by
    name, for those that declare one (AK#2275)."""
    out = {}
    for p in el.findall("p"):
        name = p.findtext("numericParam")
        if name is None:
            continue
        for q in p.findall("format/p"):
            if q.findtext("n") == "range":
                rng = parse_declared_range(q.findtext("v"))
                if rng is not None:
                    out[name] = rng
    return out


# The most points a sweep may ask for. SimNEC prunes a sweep that is too
# dense; a 0.0001 MHz step over 1-30 MHz is an unreadable sweep here, not a
# reason to allocate hundreds of thousands of floats.
_SWEEP_MAX_POINTS = 100_000


def _sweep_number(token: str) -> float:
    text = token.strip()
    scale = 1.0
    if text and text[-1] in _SI_SUFFIX:
        scale, text = _SI_SUFFIX[text[-1]], text[:-1]
    return float(text) * scale


def _sweep_range(item: str) -> list[float]:
    """The values of one ``from:to:step`` (or ``from:to:logStep s``) triple."""
    parts = item.split(":")
    if len(parts) != 3:
        raise ValueError(f"{item!r} is not from:to:step")
    lo, hi = _sweep_number(parts[0]), _sweep_number(parts[1])
    log = parts[2].lower().startswith("logstep")
    step = _sweep_number(parts[2][7:] if log else parts[2])
    if not 0.0 < lo <= hi or step <= 0.0:
        raise ValueError(f"{item!r} is not an increasing positive range")
    if log:
        # SimNEC: the start and finish, and between them every value whose
        # log10 is a whole multiple of the step.
        k0 = math.floor(math.log10(lo) / step + 1e-9) + 1
        k1 = math.ceil(math.log10(hi) / step - 1e-9) - 1
        if k1 - k0 > _SWEEP_MAX_POINTS:
            raise ValueError(f"{item!r} asks for more than {_SWEEP_MAX_POINTS} points")
        inner = (10.0 ** (k * step) for k in range(k0, k1 + 1))
        return [lo, *(v for v in inner if lo < v < hi), hi]
    count = math.floor((hi - lo) / step + 1e-9) + 1
    if count > _SWEEP_MAX_POINTS:
        raise ValueError(f"{item!r} asks for {count} points")
    return [lo + i * step for i in range(count)]


def _expr_items(expr: str) -> list[str]:
    """A sweep expression's items, one token each: ``{}`` dropped, spaces
    around ``:`` closed up, and ``logStep s`` fused to ``logSteps``. Inside
    ``{ }`` a comma separates items too: ``{3, 30}`` is two single values,
    which SimNEC plots as dots (AK#2215)."""
    text = re.sub(
        r"\{([^{}]*)\}", lambda m: " " + m.group(1).replace(",", " ") + " ", expr
    )
    text = text.replace("{", " ").replace("}", " ")
    text = re.sub(r"\s*:\s*", ":", text)
    text = re.sub(r"(?i)logstep\s+", "logStep", text)
    return text.split()


def _sweep_expr(expr: str) -> tuple[float, ...]:
    """The values a SimNEC sweep expression names (AK#1679), in its order.

    The grammar is the SimNEC Manual's "Sweep Expressions": whitespace-
    separated items, each a single value or a colon triple ``from:to:step``,
    where the step may be ``logStep s`` for steps whose log10 values are whole
    multiples of ``s``. A range may be wrapped in ``{}``, which only changes
    how SimNEC plots it, and single values listed in ``{a, b}`` are plotted as
    dots (AK#2215). Raises ``ValueError`` for anything else, ``Vary``
    included: its span comes from a SimNEC preference the file does not
    carry."""
    out: list[float] = []
    for item in _expr_items(expr):
        if ":" in item:
            out.extend(_sweep_range(item))
        else:
            out.append(_sweep_number(item))
        if len(out) > _SWEEP_MAX_POINTS:
            raise ValueError(f"it asks for more than {_SWEEP_MAX_POINTS} points")
    if not out:
        raise ValueError("it names no frequencies")
    return tuple(out)


def _expr_grid(expr: str, pts: tuple[float, ...]) -> tuple[str, float] | None:
    """The grid of a sweep expression that is exactly one ``from:to:step``
    range (AK#1682): ``("lin", step)`` or, for ``logStep s``, ``("log", n)``
    where ``n`` is the actual count of values that range produced (``pts``,
    from ``_sweep_expr`` -- the same list, not recomputed). None for anything
    else -- several items have no one spacing."""
    items = _expr_items(expr)
    if len(items) != 1 or items[0].count(":") != 2:
        return None
    step = items[0].split(":")[2]
    if step.lower().startswith("logstep"):
        return "log", len(pts)
    return "lin", _sweep_number(step)


def _gen_mhz(p, where: str) -> tuple[float | None, tuple[float, ...]]:
    """``(freq_mhz, freqs)`` from the Generator's ``MHz``. SimNEC takes a
    space-separated list there (``3.6 10.12 18.1 24.9``): each value is a
    marker on its charts and an entry of ``GetParamValueArray(G.MHz)`` for a
    script to loop over, and the circuit solves at the LAST one, its base
    frequency. ``freqs`` is the list as written, one value or several; empty
    with no MHz."""
    raw = (p.get("MHz") or "").strip()
    if not raw:
        return None, ()
    try:
        freqs = tuple(float(v) for v in raw.split())
    except ValueError:
        raise ValueError(f"{where}: bad GENERATOR MHz {p['MHz']!r}") from None
    return freqs[-1], freqs


def _gen_sweep(gen):
    """``(sweep, points, grid, note)`` for the Generator's frequency sweep.

    SimNEC stores it in a ``<sweepParam>`` under the MHz param, and only
    ``doSweep`` = y (or ``(y)``, the same sweep as SimNEC reopens it) is live.
    Its ``log`` field picks the spacing: ``lin`` and
    ``log`` space ``points`` values over ``from``..``to``; ``expr`` ignores
    those two and evaluates the ``expr`` text instead (AK#1679: AC6LA's
    ``14 : 14.35 : 0.025`` was read as the stale 1-30 MHz ``from``/``to``).
    ``sweep`` is the (lowest, highest) frequency visited, ``points`` the
    frequencies themselves (None for a lin/log sweep with no usable count),
    ``grid`` the spacing as ``SsnCircuit.sweep_grid`` records it (AK#1682),
    and ``note`` says why an armed sweep was not read, for the user."""
    for p in gen.findall("p"):
        if p.findtext("n") != "MHz":
            continue
        for sp in p.findall("sweepParam"):
            q = {e.findtext("n"): e.findtext("v") for e in sp.findall("p")}
            # "(y)" is an ENABLED sweep that SimNEC opens suspended, so that
            # opening a file does not start a sweep: a file saved with "y"
            # reopens as "(y)" and shows "No Sweep Parameters Enabled" until
            # the entry is clicked, which turns it back to "y" and draws the
            # sweep. The UI toggles only between "y" and "n", so "(y)" is
            # always the author's live sweep, never a choice to switch it off
            # (Steve, SimNEC 5.x, on AC6LA's snDipoleVarLenSegs.ssn,
            # 2026-09-25). "n" is the only off state.
            if (q.get("doSweep") or "").strip() not in ("y", "(y)"):
                continue
            mode = (q.get("log") or "lin").strip().lower()
            if mode == "expr":
                expr = (q.get("expr") or "").strip()
                try:
                    pts = _sweep_expr(expr)
                except ValueError as e:
                    return (
                        None,
                        None,
                        None,
                        f"the Generator's sweep expression {expr!r} was not read ({e})",
                    )
                grid = _expr_grid(expr, pts) if max(pts) > min(pts) else None
                return (min(pts), max(pts)), pts, grid, None
            if mode not in ("lin", "log"):
                return (
                    None,
                    None,
                    None,
                    f"the Generator's sweep spacing {q.get('log')!r} is not "
                    "lin, log or expr",
                )
            try:
                lo, hi = float(q["from"]), float(q["to"])
            except (KeyError, TypeError, ValueError):
                return None, None, None, "the Generator's sweep range was not read"
            lo, hi = min(lo, hi), max(lo, hi)
            try:
                n = int(float(q.get("points") or "nan"))
            except ValueError:
                n = 0
            pts = grid = None
            if 2 <= n <= _SWEEP_MAX_POINTS and 0.0 < lo < hi:
                if mode == "log":
                    r = (hi / lo) ** (1.0 / (n - 1))
                    pts = tuple(lo * r**i for i in range(n))
                    # n is already the exact point count SimNEC asked for.
                    grid = ("log", n)
                else:
                    pts = tuple(lo + (hi - lo) * i / (n - 1) for i in range(n))
                    grid = ("lin", (hi - lo) / (n - 1))
            return (lo, hi), pts, grid, None
    return None, None, None, None


# The call-style portal dialect: a NETWORK script that BUILDS the antenna by
# calling SimNEC, instead of carrying NEC cards for it (AK#1538). These two
# calls are the tell. Neither appears in a card block — antennaknobs' own
# export writes GW and EX cards — so seeing one in a file with no NEC2 line
# says the antenna is there and is written the other way, which is a different
# thing to tell the reader than "no antenna here".
_CALL_STYLE = re.compile(r"\bNEC(?:Wire|Source)\s*\(")

# The one spelling the importer reads, named in both refusals. SimNEC's NEC
# portal accepts it and antennaknobs' own .ssn export writes it, so it is both
# a format and a way to get one.
_THE_SPELLING = (
    "NEC cards between a NEC2 line and a NECEND line, inside a NETWORK "
    "element's <equ> script"
)


def _no_block_message(*, scripted: bool) -> str:
    """Why this circuit has no deck to read, and what to do about it."""
    if not scripted:
        return (
            f"no NEC-portal antenna block. antennaknobs reads {_THE_SPELLING} "
            f"— the spelling SimNEC's NEC portal accepts and antennaknobs' own "
            f"'python -m antennaknobs.simnec_export' writes. This circuit has "
            f"no such script."
        )
    return (
        f"this circuit's antenna is a SimNEC script — NECWire/NECSource calls "
        f"that SimNEC evaluates itself — and the saved file keeps no cards "
        f"from it. antennaknobs does not evaluate SimNEC's scripting language; "
        f"it reads {_THE_SPELLING}. Two ways to get there: write this "
        f"antenna's cards into a NEC2 ... NECEND block in the NETWORK script, "
        f"or export a design from antennaknobs to .ssn "
        f"('python -m antennaknobs.simnec_export') and edit that. Reading the "
        f"deck SimNEC itself generates from the script would be the faithful "
        f"third way, and is not available yet."
    )


def _nec_block(text: str, name: str):
    """``(elements, infos, nec_pos)``: the circuit's elements, each as
    ``(type, params, element)``, and the index of the one NETWORK element
    whose script holds the NEC2 block. Refuses a file with none or several."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        # A .ssn is SimNEC's saved circuit, an XML document. Text that does
        # not even start as XML is not a malformed circuit but some other
        # file saved under the name: AC6LA's was an N-block script copied
        # from a post (QRZ 1003328 #157), which parsed as "invalid token,
        # line 1, column 0". Say what the file is not, not where XML broke.
        if not text.lstrip().startswith("<"):
            raise ValueError(
                f"{name}: not a .ssn file (a .ssn is a circuit saved by "
                "SimNEC, an XML document)"
            ) from None
        raise ValueError(f"{name}: not well-formed .ssn XML ({e})") from None

    elements = root.findall(".//CIRCUIT/element")
    if not elements:
        raise ValueError(f"{name}: no <CIRCUIT> elements — is this a .ssn file?")
    infos = [((el.findtext("type") or "?").strip(), _params(el), el) for el in elements]

    nec_positions = [
        i
        for i, (typ, params, _) in enumerate(infos)
        if typ == "NETWORK"
        and "equ" in params
        and any(
            _NEC2_LINE.match(line.strip())
            for line in (params["equ"] or "").splitlines()
        )
    ]
    if not nec_positions:
        scripted = [
            i
            for i, (typ, params, _) in enumerate(infos)
            if typ == "NETWORK" and _CALL_STYLE.search(params.get("equ") or "")
        ]
        raise ValueError(f"{name}: {_no_block_message(scripted=bool(scripted))}")
    if len(nec_positions) > 1:
        raise ValueError(
            f"{name}: {len(nec_positions)} NEC-portal blocks — antennaknobs "
            f"imports a single-antenna circuit"
        )
    return elements, infos, nec_positions[0]


def _deck_text(
    script: _Script,
    dcl: _DclCards,
    where: str,
    overrides: Mapping[str, float] | None = None,
) -> str:
    """The NEC deck ``parse_nec`` reads for the block, the constants at
    ``overrides`` (AK#1714)."""
    deck_lines = dcl.render(where, overrides)
    if script.ground is not None:
        deck_lines.append("GE 1")  # so deck.ground reflects the ground call
    deck_lines.append("EN")
    return "\n".join(deck_lines) + "\n"


def classify_dcl(text: str, *, name: str = "SimNEC circuit") -> tuple[SySymbol, ...]:
    """The dcl / ``$`` constants and element parameters a ``.ssn``'s NEC
    cards and JamSegments counts read (AK#1714, AK#1716), as `SySymbol`
    records classified by `classify_sy`'s rules (see `_classify`): ``name``
    and ``spelling`` are the script's case-sensitive name, ``label`` its
    line's ``//`` comment, and ``param`` ``dcl_<name>`` (``tmp_<name>`` for
    ``$name``, ``par_<name>`` for an element parameter). Empty for a file
    whose cards name none."""
    _, infos, nec_pos = _nec_block(text, name)
    script = _Script(
        infos[nec_pos][1]["equ"] or "", name, _numeric_params(infos[nec_pos][2])
    )
    return _classify(
        _dcl_cards(script, name), name, _declared_ranges(infos[nec_pos][2])
    )


def parse_ssn(
    text: str,
    *,
    name: str = "SimNEC circuit",
    network: bool = False,
    virtualize_anchors: bool = True,
    dcl_overrides: Mapping[str, float] | None = None,
    limits: GeometryLimits | None = None,
    files=None,
) -> SsnCircuit:
    """Parse the text of a SimNEC ``.ssn`` file into an :class:`SsnCircuit`.

    ``network`` and ``virtualize_anchors`` forward to :func:`parse_nec` for the
    embedded NEC cards — ``network=True`` makes ``circuit.deck.wire_tuples(specs=True)``
    and ``circuit.network()`` ready to return from ``build_wires`` /
    ``build_network``, with the deck's lumped LD loads and the file's station
    chain (see the module note) translated.

    Raises ``ValueError`` (prefixed with ``name``) on malformed XML, on a file
    with no NEC-portal antenna block or more than one, and on anything
    ``parse_nec`` refuses in the embedded cards.
    """
    elements, infos, nec_pos = _nec_block(text, name)
    files, stored_note = _with_archive(text, files, name)
    gen_pos = next(
        (i for i, (typ, _, _) in enumerate(infos) if typ == "GENERATOR"), None
    )
    generator = elements[gen_pos] if gen_pos is not None else None

    # The station chain is whatever sits between the antenna block and the
    # Generator (SimNEC saves the cascade right-to-left: LOAD … antenna …
    # chain … GENERATOR, so that document span reads antenna→generator).
    if gen_pos is not None:
        lo, hi = sorted((nec_pos, gen_pos))
        span = range(lo + 1, hi)
    else:
        span = range(0)

    chain_doc: list[SsnElement] = []
    other: list[str] = []
    for i, (typ, params, el) in enumerate(infos):
        if i == nec_pos or i == gen_pos:
            continue
        if typ == "NETWORK" and "equ" in params:
            other.append("NETWORK (non-NEC script)")
            continue
        if typ == "LOAD":
            try:
                is_open = float(params.get("ohms") or 0) >= _OPEN_OHMS
            except ValueError:
                is_open = False
            if is_open:
                continue  # the exporter's scaffold open termination
            if i not in span and _is_unused_termination(
                el.findtext("sweeperLabel"), params
            ):
                continue  # SimNEC's own "NotUsed" 0 ohm termination
        if i in span:
            chain_doc.append(
                SsnElement(
                    typ=typ,
                    label=el.findtext("sweeperLabel"),
                    params=tuple(
                        (p.findtext("n"), p.findtext("v")) for p in el.findall("p")
                    ),
                )
            )
            if typ not in _CHAIN_TYPES:
                # In the cascade but not translatable: report it, and
                # network() will refuse to build a station around it.
                other.append(typ)
            continue
        other.append(typ)
    # Orient the chain generator→antenna, whichever way the file ran.
    if gen_pos is not None and nec_pos < gen_pos:
        chain_doc.reverse()
    chain, bound_notes = _bound_values(tuple(chain_doc), elements)

    script = _Script(
        infos[nec_pos][1]["equ"] or "",
        name,
        _numeric_params(infos[nec_pos][2]),
        overrides=dcl_overrides,
    )
    dcl = _dcl_cards(script, name)
    # Read into the cards now, so no longer "not applied": a constant's
    # statement, a parameter's bare `name;`, an expression JamSegments.
    for stmt in (*(c.stmt for c in dcl.constants), *(j[2] for j in dcl.jams)):
        if stmt in script.ignored:
            script.ignored.remove(stmt)
    for key, value in (dcl_overrides or {}).items():
        if key not in dcl.names:
            raise ValueError(
                f"{name}: the NEC cards read no dcl constant or element "
                f"parameter {key!r} (names are case-sensitive)"
            )
        try:
            fv = float(value)
        except (TypeError, ValueError):
            fv = math.nan
        if not math.isfinite(fv):
            raise ValueError(f"{name}: {key} set to {value!r}, not a finite number")

    deck = parse_nec(
        _deck_text(script, dcl, name, dcl_overrides),
        name=f"{name} NEC block",
        network=network,
        virtualize_anchors=virtualize_anchors,
        limits=limits,
    )
    deck = _place_at_knots(deck, script, name)
    jam = {**script.jam, **dcl.jam_counts(name, dcl_overrides)}
    deck, unapplied = _jam_segments(deck, jam, name)
    if limits is not None:
        # JamSegments re-counts wires after the cards are read.
        limits.check_wires(deck.wires, name)
    script.ignored.extend(unapplied)
    tags = {w.tag for w in deck.wires}
    for tag in sorted(set(script.wire_insulation) - tags):
        # A jacket on a wire no GW card declares names no wire (AK#2195).
        script.ignored.append(
            _Located(
                f"$GW_{tag}.Insulation(...)",
                script.insulation_lines.get(tag),
                "no GW card declares that wire",
            )
        )
        del script.wire_insulation[tag]
    dropped = [
        s for s in script.ignored if not _harmless_unapplied(s, script.model_funcs)
    ]
    if dropped:
        # A statement left unread may change the antenna, and solving without
        # it is a confidently wrong answer, so the file is refused by name
        # (AK#2195). Since AK#2204 that is the rule for every statement but
        # the few kinds known to leave the model alone (`_harmless_unapplied`).
        # Each is named with the line it starts on (AK#2204).
        changes = [s for s in dropped if _changes_model(s)]
        raise ValueError(
            f"{name}: {'these statements' if len(dropped) > 1 else 'this statement'} "
            f"{'change' if changes and len(dropped) > 1 else 'changes' if changes else 'may change'} "
            "the model and could not be read, so the file is not opened "
            "without them: " + "; ".join(_shown(s) for s in dropped)
        )
    if script.insulation is not None or script.wire_insulation:
        # The circuit's default insulation covers every wire (AK#1683), and a
        # `$GW_<tag>.Insulation(...)` replaces it on that wire (AK#2195): a
        # jacket of that radial thickness over the GW conductor radius.
        # The per-wire form is SimNEC's K6OIK correction; on SimNEC's NEC-5
        # engine it writes the same a′ and L′ these engines use (AK#1523).
        jackets: list[tuple[int, tuple[float, float, float]]] = []
        for i, w in enumerate(deck.wires):
            jacket = script.wire_insulation.get(w.tag, script.insulation)
            if jacket is not None:
                jackets.append((i, jacket))
        deck = replace(
            deck,
            wire_insulation=tuple(
                (i, (deck.wires[i].radius + thick, eps_r))
                for i, (thick, eps_r, _t) in jackets
            ),
            wire_insulation_loss_tangent=tuple(
                (i, tand) for i, (_th, _e, tand) in jackets if tand
            ),
        )

    if script.conductivity is not None and deck.conductivity is None:
        # NECOptions.mhosPerMeter is the wire material: baked into the deck so
        # wire_tuples(specs=True) carries it per wire, as a deck LD 5 would. A
        # deck writing its own LD 5 keeps it; the two are never both applied.
        # Done here, not by each caller (AK#2215): a design reading the
        # circuit with read_ssn otherwise solved PEC wire.
        deck = replace(deck, conductivity=script.conductivity)

    freq_mhz = None
    gen_freqs: tuple[float, ...] = ()
    sweep = sweep_points = sweep_grid = sweep_note = None
    gen_zo = None
    if generator is not None:
        p = _params(generator)
        freq_mhz, gen_freqs = _gen_mhz(p, name)
        try:
            gen_zo = float(p["Zo"]) if p.get("Zo") else None
        except ValueError:
            gen_zo = None
        sweep, sweep_points, sweep_grid, sweep_note = _gen_sweep(generator)

    return SsnCircuit(
        deck=deck,
        freq_mhz=freq_mhz,
        sweep=sweep,
        ground=script.ground,
        conductivity=script.conductivity,
        seg_per_wl=script.seg_per_wl,
        gen_zo=gen_zo,
        name=script.name,
        chain=chain,
        other_elements=tuple(other),
        ignored_directives=tuple(str(s) for s in script.ignored),
        os_env=tuple(script.os_env),
        sweep_points=sweep_points,
        sweep_note=sweep_note,
        sweep_grid=sweep_grid,
        dropped_fr=dcl.dropped,
        saved_param_notes=_saved_param_notes(script, dcl, name),
        chain_notes=bound_notes + _chain_notes(chain) + stored_note(chain),
        files=files,
        freqs=gen_freqs,
    )


def read_ssn(
    builder, name: str, *, network: bool = False, virtualize_anchors: bool = True
) -> SsnCircuit:
    """``read_data`` followed by ``parse_ssn`` — load a SimNEC circuit that
    ships next to ``builder``'s design, with the same folder confinement as
    ``read_json`` / ``read_nec``."""
    return parse_ssn(
        read_data(builder, name),
        name=name,
        network=network,
        virtualize_anchors=virtualize_anchors,
        files=_beside(builder, name),
    )


def _beside(builder, name: str):
    """Reads a file a circuit element names, by its path relative to the
    ``.ssn`` ``name``, inside ``builder``'s design folder (`read_data`)."""
    folder = name.replace("\\", "/").rsplit("/", 1)[0] if "/" in name else ""

    def read(path: str) -> str:
        return read_data(builder, f"{folder}/{path}" if folder else path)

    return read


def _label_counts(chain) -> dict[str, int]:
    counts: dict[str, int] = {}
    for el in chain:
        if el.label:
            counts[el.label] = counts.get(el.label, 0) + 1
    return counts


def _chain_values(chain) -> dict[str, float]:
    """`SsnStation.values` on a bare chain."""
    counts = _label_counts(chain)
    out = {}
    for el in chain:
        if not el.label or counts[el.label] > 1:
            continue
        for name, raw in el.params:
            if name and raw is not None and _adjustable(el, name):
                out[f"{el.label}.{name}"] = _chain_f(el, name)
    return out


def _chain_with_values(chain, values):
    """`SsnStation.with_values` on a bare chain: the edited chain, or
    ``chain`` itself when nothing changes."""
    counts = _label_counts(chain)
    edits: dict[str, dict[str, str]] = {}
    for key, value in dict(values).items():
        label, dot, param = str(key).rpartition(".")
        if not dot or not label or not param:
            raise ValueError(
                f"station value {key!r}: keys are '<label>.<param>', "
                "for example 'T2.mtrs'"
            )
        n = counts.get(label, 0)
        if n != 1:
            known = ", ".join(sorted(k for k, c in counts.items() if c == 1))
            raise ValueError(
                f"station value {key!r}: "
                + (
                    f"no chain element is labelled {label!r} (labels: {known or 'none'})"
                    if n == 0
                    else f"{n} chain elements are labelled {label!r}; "
                    "give each its own label in SimNEC"
                )
            )
        el = next(e for e in chain if e.label == label)
        if el.get(param) is None:
            carried = sorted(
                nm
                for nm, v in el.params
                if nm and v is not None and _adjustable(el, nm)
            )
            raise ValueError(
                f"station value {key!r}: {el.typ} {label} carries no "
                f"{param!r}; its adjustable values are {', '.join(carried) or 'none'}"
            )
        if not _adjustable(el, param):
            raise ValueError(
                f"station value {key!r}: {param!r} is not a value the "
                f"{el.typ} reader uses, so setting it would change nothing"
            )
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError(
                f"station value {key!r}: {value!r} is not a number"
            ) from None
        if not math.isfinite(v):
            raise ValueError(f"station value {key!r}: {v!r} is not finite")
        if math.isclose(v, _chain_f(el, param), rel_tol=1e-11, abs_tol=0.0):
            # The value the file already has: left as saved, so a knob at its
            # default builds the file exactly as imported. A file design's
            # station knob arrives exactly at the saved value at its default
            # (`SySymbol.symbol_value`), so it needs no tolerance; a Python
            # design calling `with_values` itself does: its default is
            # whatever it wrote, often a knob's shown 12 significant digits
            # (`_station_symbols`), up to 5e-12 off a value saved to full
            # precision (1.6448725733350855E-10 shows as 164.487257334 pF,
            # 3.0e-12 away). 1e-11 covers that, and no real knob turn is
            # that small.
            continue
        edits.setdefault(label, {})[param] = repr(v)
    if not edits:
        return chain
    chain = tuple(
        replace(
            el,
            params=tuple((nm, edits[el.label].get(nm, raw)) for nm, raw in el.params),
        )
        if el.label in edits
        else el
        for el in chain
    )
    return chain


@dataclass(frozen=True)
class SsnStation:
    """A SimNEC station chain on its own (AK#2200): the elements between the
    GENERATOR and the circuit's antenna end, to hang on an antenna that comes
    from elsewhere -- a ``.nec``, an ``.ez``, or a native builder.

    A common workflow models the antenna in EZNEC or AutoEZ, writes its
    feed-point impedance to a table, and builds the feed system in SimNEC
    with a ``LOAD`` reading that table as the antenna. ``antenna`` is that
    end: the ``LOAD`` element, or None when the file's antenna is a NEC-portal
    block (which `network` replaces just the same)."""

    chain: tuple[SsnElement, ...]
    freq_mhz: float | None
    gen_zo: float | None
    sweep: tuple[float, float] | None
    sweep_points: tuple[float, ...] | None
    antenna: SsnElement | None
    other_elements: tuple[str, ...] = ()
    chain_notes: tuple[str, ...] = ()
    files: object = field(default=None, compare=False, repr=False)
    # Every frequency the Generator's MHz lists (`SsnCircuit.freqs`).
    freqs: tuple[float, ...] = ()

    def network(self, antenna, *, rig_port: str = "rig"):
        """``antenna`` (a ``network.Network`` with one source, such
        as ``deck.network()`` or a builder's own) with this chain between a
        virtual ``rig_port``, the GENERATOR, and the port the source drove,
        which keeps its name as the antenna's own terminals. Every chain block
        gets a node named after its label, as in `SsnCircuit.network`."""
        return _hang_chain(
            antenna,
            self.chain,
            rig_port=rig_port,
            gen_zo=self.gen_zo,
            freq_mhz=self.freq_mhz,
            files=self.files,
        )

    def values(self) -> dict[str, float]:
        """The chain's adjustable numbers, keyed ``"<label>.<param>"`` in the
        chain's order, generator first: ``{"T2.mtrs": 12.0, "S1.F": 1e-10}``.
        Each is in SimNEC's own unit for that parameter (metres or feet as
        the line was saved, henries, farads, ohms) with any SI suffix
        applied. These are the keys `with_values` takes (AK#2222). An element
        with no label, or one whose label another element shares, has no key
        here: name it in SimNEC to adjust it."""
        return _chain_values(self.chain)

    def with_values(self, values) -> "SsnStation":
        """A copy of this station with chain values set, keyed as in
        `values`: ``station.with_values({"T2.mtrs": self.coax_m})`` makes a
        design knob of a coax run (AK#2222). The chain reads each one exactly
        as if SimNEC had saved it, so `network` is the network of the edited
        file. The station itself is unchanged.

        Refused by name, before anything is built: a key that is not
        ``label.param``; a label that no element, or more than one, carries;
        a parameter the element does not carry (a line saved in ``ft`` has no
        ``mtrs`` to set: set ``ft``) or that is not a value the chain reads
        (see `values`); and a value that is not a finite number."""
        chain = _chain_with_values(self.chain, values)
        return self if chain is self.chain else replace(self, chain=chain)

    def antenna_table(self):
        """The antenna-end LOAD's impedance table as a 1-port
        `~antennaknobs.touchstone.Touchstone` (Z data, linear in R and X
        between points, refused outside them), or None when the LOAD names no
        file. Lets a solved antenna be checked against the impedance the
        station was built on, or terminate the chain in its place
        (``TouchstoneLoad(port, table)``)."""
        if self.antenna is None:
            return None
        src = (self.antenna.get("file") or "").strip()
        if not src or src == "<none>":
            return None
        if self.files is None:
            raise ValueError(
                f"the antenna LOAD reads {src!r}; read the circuit with "
                "read_ssn_station so the file can be found next to it"
            )
        path = _sibling_path(src)
        return parse_generic_table(self.files(path), name=path)

    def skipped_note(self) -> str | None:
        """What the chain read approximated, and the elements outside it."""
        parts = list(self.chain_notes)
        if self.other_elements:
            parts.insert(
                0,
                "SimNEC circuit elements not imported: "
                + ", ".join(self.other_elements),
            )
        if not parts:
            return None
        body = "; ".join(parts)
        return body[0].upper() + body[1:] + "."


def parse_ssn_station(text: str, *, name: str = "SimNEC circuit", files=None):
    """The station chain of a SimNEC ``.ssn`` as an :class:`SsnStation`
    (AK#2200). The antenna end is the circuit's NEC-portal block when it has
    one, else its one ``LOAD`` (SimNEC's unused 0-ohm and the exporter's open
    terminations aside); the chain is every element between it and the
    GENERATOR, generator first. ``files`` reads a file an element names by its
    path beside the circuit (`read_ssn_station` supplies it); a file SimNEC
    stored in the ``.ssn`` itself is the fallback (AK#2215)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"{name}: not well-formed .ssn XML ({e})") from None
    files, stored_note = _with_archive(text, files, name)
    elements = root.findall(".//CIRCUIT/element")
    infos = [((el.findtext("type") or "?").strip(), _params(el), el) for el in elements]
    gens = [i for i, (typ, _, _) in enumerate(infos) if typ == "GENERATOR"]
    if len(gens) != 1:
        raise ValueError(f"{name}: a station has one GENERATOR; found {len(gens)}")
    gen_pos = gens[0]
    blocks = [
        i
        for i, (typ, params, _) in enumerate(infos)
        if typ == "NETWORK"
        and any(
            _NEC2_LINE.match(line.strip())
            for line in (params.get("equ") or "").splitlines()
        )
    ]
    loads = [
        i
        for i, (typ, params, el) in enumerate(infos)
        if typ == "LOAD"
        and not _is_open_load(params)
        and not _is_unused_termination(el.findtext("sweeperLabel"), params)
    ]
    ends = blocks or loads
    if len(ends) != 1:
        raise ValueError(
            f"{name}: the antenna end is a NEC-portal block or one LOAD; found "
            f"{len(blocks)} block(s) and {len(loads)} LOAD(s)"
        )
    end = ends[0]
    lo, hi = sorted((end, gen_pos))
    chain_doc, other = [], []
    for i, (typ, _params_, el) in enumerate(infos):
        if i in (end, gen_pos):
            continue
        if lo < i < hi:
            chain_doc.append(_element(el))
            if typ not in _CHAIN_TYPES:
                other.append(typ)
        elif not (typ == "LOAD" and i not in loads):
            other.append(typ)
    if end < gen_pos:
        chain_doc.reverse()
    chain, bound_notes = _bound_values(tuple(chain_doc), elements)
    p = _params(elements[gen_pos])
    freq_mhz, freqs = _gen_mhz(p, name)
    try:
        gen_zo = float(p["Zo"]) if p.get("Zo") else None
    except ValueError:
        gen_zo = None
    sweep, sweep_points, _grid, _note = _gen_sweep(elements[gen_pos])
    return SsnStation(
        chain=chain,
        freq_mhz=freq_mhz,
        gen_zo=gen_zo,
        sweep=sweep,
        sweep_points=sweep_points,
        antenna=None if blocks else _element(elements[end]),
        other_elements=tuple(other),
        chain_notes=bound_notes + _chain_notes(chain) + stored_note(chain),
        files=files,
        freqs=freqs,
    )


def read_ssn_station(builder, name: str) -> SsnStation:
    """``read_data`` followed by `parse_ssn_station`, with the files the
    chain names (an S block's ``.s2p``, the antenna LOAD's table) read from
    beside the ``.ssn``, inside ``builder``'s design folder (AK#2200)."""
    return parse_ssn_station(
        read_data(builder, name), name=name, files=_beside(builder, name)
    )


def _element(el) -> SsnElement:
    return SsnElement(
        typ=(el.findtext("type") or "?").strip(),
        label=el.findtext("sweeperLabel"),
        params=tuple((p.findtext("n"), p.findtext("v")) for p in el.findall("p")),
    )


def _is_open_load(params) -> bool:
    try:
        return float(params.get("ohms") or 0) >= _OPEN_OHMS
    except ValueError:
        return False


def parse_generic_table(text: str, *, name: str = "impedance table"):
    """A SimSmith "Generic" impedance file as a 1-port Z
    `~antennaknobs.touchstone.Touchstone` (AK#2200). Its first line is
    ``Generic #index #scale #real #imag``: the 1-based columns of the index
    (a frequency, multiplied by ``#scale`` to give Hz) and of R and X. Lines
    starting ``!`` or ``#`` are comments; values are separated by commas or
    white space (SimNEC Manual, "SimSmith Generic Format")."""
    from .touchstone import Touchstone  # noqa: PLC0415 — on use

    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith(("!", "#"))]
    head = re.split(r"[\s,]+", lines[0]) if lines else []
    if not head or head[0] != "Generic" or len(head) < 5:
        raise ValueError(
            f"{name}: not a SimSmith Generic table (its first line is "
            "'Generic #index #scale #real #imag')"
        )
    try:
        col_f, col_r, col_x = (int(head[i]) - 1 for i in (1, 3, 4))
        scale = float(head[2])
    except ValueError:
        raise ValueError(f"{name}: bad Generic header {lines[0]!r}") from None
    rows = []
    for ln in lines[1:]:
        cells = re.split(r"[\s,]+", ln)
        try:
            rows.append(
                (
                    float(cells[col_f]) * scale,
                    complex(float(cells[col_r]), float(cells[col_x])),
                )
            )
        except (ValueError, IndexError):
            raise ValueError(f"{name}: unreadable row {ln!r}") from None
    if len(rows) < 2:
        raise ValueError(f"{name}: needs at least two rows")
    rows.sort()
    f = np.array([r[0] for r in rows])
    if np.any(np.diff(f) <= 0):
        raise ValueError(f"{name}: a frequency appears twice")
    z = np.array([r[1] for r in rows], dtype=complex).reshape(-1, 1, 1)
    return Touchstone(freqs=f, params=z, ptype="Z", z0=50.0, name=name)
