"""Import an MMANA-GAL model (``.maa``) as a NEC deck (AK#1897).

MMANA-GAL is MININEC-based, and a ``.maa`` file is its saved model: wires,
sources, loads, its automatic-segmentation parameters and a ground line, in a
fixed POSITIONAL layout. ``read_maa`` turns one into the same
:class:`~antennaknobs.nec_import.NecDeck` a ``.nec`` deck becomes, so a
``.maa`` opens wherever a deck does (the CLI's ``@file``, the designs folder,
the workbench's Open...).

How the file is read (the field meanings are the MMANA-GAL help plus the
oracle sitting recorded with the census, ``scratch/maa-census/REPORT.md`` §7):

* **Layout.** Title; a bare ``*``; the design frequency (MHz); then the
  Wires, Source, Load, Segmentation and G/H/M/R/AzEl/X blocks, in that order,
  each behind a header line; then an optional ``$$$`` taper-wire table and an
  optional ``###`` comment. The header lines are cosmetic and localised
  (``***Wires***``, ``* Провода *``), so a block is found by its position,
  never by its header's text. Fields split on commas, tabs and spaces.
* **Wires** ``X1 Y1 Z1 X2 Y2 Z2 R SEG``, metres. R is the radius in metres (the
  GUI shows mm); a negative R points into the taper-wire table; R = 0 is
  MMANA's insulator wire and is refused. SEG: -1 tapered automatic (both
  ends), -2 / -3 tapered at the start / end only, 0 regular automatic, > 0 a
  manual segment count.
* **Positions** ``w<wire><b|c|e>[offset]``: wire start, centre or end, and an
  offset in pulses (``c+1`` toward the end, ``e1`` inward). MMANA puts sources
  and loads on PULSES, which straddle the junction between two segments; here
  each becomes a port at that segment end (a knot), which is what NEC-5's
  segment-end sources are, so the deck is built in NEC-5's spelling.
* **Sources** ``POS, phase (deg), volts``: phase BEFORE magnitude.
* **Loads** by type: 0 = ``L uH, C pF, Q`` (C = 0 an inductor, L = 0 a
  capacitor, both a parallel L||C trap); 1 = ``R, jX`` ohms, fixed at every
  frequency; 2 = MMANA's Laplace (S) form, a rational Z(s), spelled as the
  R, L, C circuit it equals (`_foster`) or refused. The load count line's
  second field is the "Use loads" switch: 0 means the file's loads are off,
  and they are not applied.
* **Segmentation** ``DM1, DM2, SC, EC``. MMANA's own mesher is not emulated
  (the 09-23 no-re-mesh-emulation precedent): every automatic wire is
  meshed by `_auto_mesh` from these four numbers, and the note says so. Where
  MMANA's own pulses are measured, an offset is placed on them
  (`_mmana_pulse`) and the wire is cut there.
* **Joints.** MMANA joins wires only where their ends coincide. Wires that
  cross, or an end on another wire's middle, stay unjoined
  (`_keep_apart`, `WireSpec.passes_through`).
* **Stacks.** A six-field wire count line, ``N, nH, nV, dH, dV, place``, is N
  wires to be copied nH x nV times (`_stacked`).
* **Ground** ``G, H, M, R, Az, El, X``: G 0 free, 1 perfect, 2 real; H is
  added to every z; M is the wire material; R the reference impedance for
  SWR; Az/El the F/B rear ranges (pattern readouts, not physics). MMANA's real
  ground is MININEC-type -- perfect ground for the currents, the soil only in
  the pattern -- and the soil is NOT in the file (MMANA keeps it in its own
  settings), so a stated default soil is assumed.

Whatever the file says that cannot be modelled is refused BY NAME, with its
line: an insulator wire, a user-defined or iron material, an offset on an
automatic mesh no MMANA readout determines, a Laplace load with no plain R, L,
C circuit, a source or load at a free wire end, ... Nothing is
snapped: a position that is not on the mesh cuts the wire there.
"""

from __future__ import annotations

import cmath
import math
import re
from dataclasses import dataclass, replace

from .builder import C_LIGHT_MHZ_M
from .deck_numbers import field
from .nec_import import GeometryLimitError, GeometryLimits, NecDeck, parse_nec
from .wire_catalog import PASSES_THROUGH_CARD, Wire, WireSpec, touching_pairs

__all__ = [
    "MAA_DEFAULT_SOIL",
    "MaaImport",
    "decode_maa",
    "read_maa",
]

#: The soil a ``.maa``'s real ground is given (eps_r, sigma S/m). The file
#: does not carry MMANA's soil -- it lives in MMANA's own settings file, per
#: installation -- so the import assumes the app's usual average ground and
#: says so. Under MMANA's MININEC-type ground it shapes the pattern only.
MAA_DEFAULT_SOIL = (13.0, 0.005)

# MMANA's wire material list (the ground line's M), by list position, as the
# oracle sitting read it off MMANA-GAL Basic 3.5. On its 20 m dipole the added
# R is 1.66 / 1.73 / 2.08 / 2.16 ohm (Cu wire, Cu pipe, Al wire, Al pipe), and
# loss goes as 1/sqrt(sigma), so sigma_Cu/sigma_Al is 1.570 (wire) and 1.559
# (pipe), each +-0.035 from the two-decimal printout: the textbook pair 5.8e7
# and 3.72e7 (1.559), not 3.5e7 (1.657). Only the ratio is pinned. "Pipe" reads
# 4 % more loss than "wire" in both metals, unexplained, so both take one value.
_MATERIALS = {
    0: ("lossless (perfect) wire", None),
    1: ("copper wire", 5.8e7),
    2: ("copper pipe", 5.8e7),
    3: ("aluminium wire", 3.72e7),
    4: ("aluminium pipe", 3.72e7),
}
_MATERIALS_REFUSED = {
    5: (
        "iron wire",
        "MMANA's iron is magnetic (its loss is set by a permeability as well as "
        "a conductivity), and a wire here carries a conductivity only",
    ),
    6: (
        "iron pipe",
        "MMANA's iron is magnetic (its loss is set by a permeability as well as "
        "a conductivity), and a wire here carries a conductivity only",
    ),
    7: (
        "user-defined material",
        "MMANA keeps that material's constants in its own settings file, not in "
        "the .maa, so they cannot be read",
    ),
}

_GROUNDS = {0: "free space", 1: "perfect ground", 2: "real ground"}

# Bounds work before any list is built from a field, whatever the caller's
# limits (the CLI passes none).
_HARD_SEGMENT_CAP = 200_000

_SPLIT = re.compile(r"[,\t ]+")
# The centre letter may be the Cyrillic с (U+0441), which MMANA accepts and
# applies (oracle sitting E12; MMANA's own Match\Dipole+L match.maa has it).
_POS = re.compile(r"^[wW](\d+)([bBcCeEсС])([+-]?\d+)?$")

# Positions on one wire closer than this fraction of its length are one point.
_SAME_T = 1e-9


class _Refusal(ValueError):
    pass


def decode_maa(raw: bytes) -> str:
    """A ``.maa`` file's text from its bytes. MMANA writes ASCII or cp1251
    (Cyrillic headers, titles and comments; no file in the corpus is UTF-8),
    so ASCII and UTF-8 are tried first and cp1251 is the fallback -- every
    byte decodes in cp1251 but one, which is replaced."""
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace")


# --------------------------------------------------------------------------
# The file, as read
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Wire:
    p1: tuple[float, float, float]
    p2: tuple[float, float, float]
    radius: float
    seg: int
    line: int


@dataclass(frozen=True)
class _Pos:
    text: str
    wire: int  # 1-based, as written
    anchor: str  # "b" / "c" / "e"
    offset: int


@dataclass(frozen=True)
class _Source:
    pos: _Pos
    phase_deg: float
    volts: float
    line: int


@dataclass(frozen=True)
class _Load:
    pos: _Pos
    kind: int
    values: tuple[float, ...]
    line: int


@dataclass(frozen=True)
class _Taper:
    pointer: float
    kind: int
    sections: tuple[tuple[float, float], ...]  # (length m, radius m); last open
    line: int


@dataclass(frozen=True)
class _MaaFile:
    title: str
    freq_mhz: float
    wires: tuple[_Wire, ...]
    sources: tuple[_Source, ...]
    loads: tuple[_Load, ...]
    loads_on: bool
    dm1: float
    dm2: float
    sc: float
    ec: float
    ground: int
    height: float
    material: int
    ref_z: float
    tapers: tuple[_Taper, ...]
    # Make Stack: (horizontal count, vertical count, spacings in metres), or
    # None. `wires`, `sources` and `loads` are the single antenna's.
    stack: tuple[int, int, float, float] | None = None


class _Lines:
    """The file's non-blank lines, numbered, read in order."""

    def __init__(self, text: str, name: str):
        self.name = name
        self.lines = [
            (k, s.strip())
            for k, s in enumerate(text.splitlines(), 1)
            if s.strip() != ""
        ]
        self.i = 0

    def err(self, line: int | None, msg: str) -> ValueError:
        where = f"{self.name} line {line}" if line else self.name
        return ValueError(f"{where}: {msg}")

    def peek(self):
        return self.lines[self.i] if self.i < len(self.lines) else None

    def take(self, what: str):
        if self.i >= len(self.lines):
            raise self.err(None, f"the file ends before its {what}")
        out = self.lines[self.i]
        self.i += 1
        return out

    def header(self, what: str) -> None:
        k, s = self.take(f"{what} header")
        if not s.startswith(("*", "#", "$")):
            raise self.err(
                k,
                f"expected the {what} block's header line (a line starting with "
                f"'*'), found {s[:40]!r} -- a count above it does not match its "
                "lines",
            )

    def fields(self, what: str) -> tuple[int, list[str]]:
        k, s = self.take(what)
        if s.startswith(("*", "#", "$")):
            raise self.err(k, f"expected the {what}, found the header line {s[:40]!r}")
        return k, [f for f in _SPLIT.split(s) if f]


def _num(tok: str, line: int, what: str, lines: _Lines) -> float:
    try:
        v = float(tok)
    except ValueError:
        raise lines.err(line, f"{what} is {tok!r}, not a number") from None
    if not math.isfinite(v):
        raise lines.err(line, f"{what} is {tok!r}, not a finite number")
    return v


def _int(tok: str, line: int, what: str, lines: _Lines) -> int:
    v = _num(tok, line, what, lines)
    if v != int(v):
        raise lines.err(line, f"{what} is {tok!r}, not a whole number")
    return int(v)


def _count(line: int, f: list[str], what: str, lines: _Lines) -> int:
    n = _int(f[0], line, f"the {what} count", lines)
    if n < 0:
        raise lines.err(line, f"the {what} count is {n}")
    return n


def _pos(tok: str, line: int, lines: _Lines) -> _Pos:
    m = _POS.match(tok)
    if m is None:
        raise lines.err(
            line,
            f"position {tok!r} is not MMANA's w<wire><b|c|e>[offset] "
            "(e.g. w1c, w2b, w3e1, w1c-1)",
        )
    anchor = m.group(2)
    anchor = "c" if anchor in ("\u0441", "\u0421") else anchor.lower()
    return _Pos(tok, int(m.group(1)), anchor, int(m.group(3) or 0))


def _parse(text: str, name: str) -> _MaaFile:
    lines = _Lines(text, name)
    if not lines.lines:
        raise lines.err(None, "the file is empty")
    # Title: the line(s) before the first bare '*'. One corpus file omits it.
    title_parts = []
    while True:
        k, s = lines.take("'*' line after the title")
        if s == "*":
            break
        title_parts.append(s)
        if len(title_parts) > 3:
            raise lines.err(
                k,
                "no bare '*' line after the title -- this is not an MMANA-GAL "
                ".maa model",
            )
    title = " ".join(title_parts)
    k, f = lines.fields("design frequency")
    freq = _num(f[0], k, "the design frequency", lines)
    if freq <= 0.0:
        # MMANA silently solves a 0.0 at its compiled-in 14.15 MHz and writes
        # that back (oracle sitting E12); the frequency is the model's, so a
        # file without one is refused rather than given a guess.
        raise lines.err(
            k,
            f"the design frequency is {f[0]} MHz; MMANA would silently use its "
            "built-in 14.15 MHz, and that is not this model's frequency -- set "
            "the model's frequency in MMANA and save it again",
        )

    # Wires.
    lines.header("Wires")
    k, f = lines.fields("wire count line")
    nw = _count(k, f, "wire", lines)
    stack = None
    if len(f) == 6:
        nh = _int(f[1], k, "the stack's horizontal count", lines)
        nv = _int(f[2], k, "the stack's vertical count", lines)
        dh = _num(f[3], k, "the stack's horizontal spacing", lines)
        dv = _num(f[4], k, "the stack's vertical spacing", lines)
        place = _int(f[5], k, "the stack's vertical position", lines)
        if not (1 <= nh <= 8 and 1 <= nv <= 8):
            raise lines.err(
                k,
                f"the wire count line asks for a stack of {nh} x {nv} antennas; "
                "MMANA's Make Stack takes 1 to 8 each way",
            )
        if nh * nv > 1:
            if (nh > 1 and dh <= 0) or (nv > 1 and dv <= 0):
                raise lines.err(
                    k, f"the stack's spacing ({dh:g}, {dv:g}) m is not positive"
                )
            if nv > 1 and place != 0:
                raise lines.err(
                    k,
                    f"the stack's vertical position is {place}; every MMANA file "
                    "seen writes 0 (around the original place), and which of "
                    "MMANA's other two choices (above, below) a code names is "
                    "not settled",
                )
            stack = (nh, nv, dh, dv)
    elif len(f) != 1:
        raise lines.err(
            k,
            f"the wire count line has {len(f)} fields ({', '.join(f)}); MMANA "
            "writes 1 (the count) or 6 (the count and a stack)",
        )
    if nw == 0:
        raise lines.err(k, "the model has no wires")
    wires = []
    for _ in range(nw):
        k, f = lines.fields("wire line")
        if len(f) != 8:
            raise lines.err(
                k,
                f"a wire line has 8 fields (X1 Y1 Z1 X2 Y2 Z2 R SEG), this one "
                f"{len(f)}",
            )
        v = [_num(t, k, "a wire field", lines) for t in f[:7]]
        seg = _int(f[7], k, "the wire's segmentation (SEG)", lines)
        wires.append(_Wire(tuple(v[0:3]), tuple(v[3:6]), v[6], seg, k))

    # Sources: count line `n, flag`. The flag is unidentified (no GUI change
    # moved it in the oracle sitting, and MMANA rewrites it on a plain save),
    # so it is read past.
    lines.header("Source")
    k, f = lines.fields("source count line")
    ns = _count(k, f, "source", lines)
    sources = []
    for _ in range(ns):
        k, f = lines.fields("source line")
        if len(f) != 3:
            raise lines.err(
                k,
                f"a source line has 3 fields (position, phase in degrees, "
                f"volts), this one {len(f)}",
            )
        sources.append(
            _Source(
                _pos(f[0], k, lines),
                _num(f[1], k, "the source's phase", lines),
                _num(f[2], k, "the source's voltage", lines),
                k,
            )
        )

    # Loads: count line `n, use-loads`.
    lines.header("Load")
    k, f = lines.fields("load count line")
    nl = _count(k, f, "load", lines)
    loads_on = True
    if len(f) >= 2:
        flag = _int(f[1], k, "the load switch (Use loads)", lines)
        if flag not in (0, 1):
            raise lines.err(
                k, f"the load switch (Use loads) is {flag}; MMANA writes 0 or 1"
            )
        loads_on = flag == 1
    loads = []
    for _ in range(nl):
        k, f = lines.fields("load line")
        if len(f) < 2:
            raise lines.err(k, "a load line needs a position and a type")
        pos = _pos(f[0], k, lines)
        kind = _int(f[1], k, "the load type", lines)
        want = {0: 5, 1: 4, 2: 12}.get(kind)
        if want is None:
            raise lines.err(
                k,
                f"load type {kind} is not one MMANA writes (0 = L/C/Q, "
                "1 = R+jX, 2 = Laplace)",
            )
        if len(f) != want:
            raise lines.err(
                k, f"a type {kind} load line has {want} fields, this one {len(f)}"
            )
        vals = tuple(_num(t, k, "a load value", lines) for t in f[2:])
        loads.append(_Load(pos, kind, vals, k))

    lines.header("Segmentation")
    k, f = lines.fields("segmentation line (DM1, DM2, SC, EC)")
    if len(f) != 4:
        raise lines.err(
            k,
            f"the segmentation line has 4 fields (DM1, DM2, SC, EC), this one {len(f)}",
        )
    dm1, dm2, sc, ec = (_num(t, k, "a segmentation field", lines) for t in f)
    seg_line = k

    lines.header("G/H/M/R/AzEl/X")
    k, f = lines.fields("ground line (G, H, M, R, Az, El, X)")
    if len(f) != 7:
        raise lines.err(
            k,
            f"the ground line has 7 fields (G, H, M, R, Az, El, X), this one "
            f"{len(f)} -- the line is incomplete",
        )
    g = _int(f[0], k, "the ground type (G)", lines)
    h = _num(f[1], k, "the added height (H)", lines)
    mat = _int(f[2], k, "the wire material (M)", lines)
    ref_z = _num(f[3], k, "the reference impedance (R)", lines)
    x = _num(f[6], k, "the ground line's last field (X)", lines)
    ground_line = k

    tapers = []
    nxt = lines.peek()
    if nxt is not None and nxt[1].startswith("$"):
        lines.take("taper wire set header")
        k, f = lines.fields("taper wire set count")
        nt = _count(k, f, "taper wire set", lines)
        for _ in range(nt):
            k, f = lines.fields("taper wire set row")
            if len(f) < 4 or len(f) % 2:
                raise lines.err(
                    k,
                    "a taper wire set row is the pointer, the type, then "
                    "(length, radius) pairs",
                )
            vals = [_num(t, k, "a taper wire set field", lines) for t in f]
            secs = tuple(zip(vals[2::2], vals[3::2], strict=True))
            tapers.append(_Taper(vals[0], int(vals[1]), secs, k))
    nxt = lines.peek()
    if nxt is not None and not nxt[1].startswith("#"):
        raise lines.err(
            nxt[0],
            f"unexpected line after the ground line: {nxt[1][:40]!r} (only the "
            "taper wire set and the comment follow it)",
        )

    # The fields that are read but cannot be modelled, by name.
    if g not in _GROUNDS:
        raise lines.err(
            ground_line, f"the ground type (G) is {g}; MMANA writes 0, 1 or 2"
        )
    if mat in _MATERIALS_REFUSED:
        what, why = _MATERIALS_REFUSED[mat]
        raise lines.err(
            ground_line, f"the wire material (M = {mat}) is MMANA's {what}: {why}"
        )
    if mat not in _MATERIALS:
        raise lines.err(
            ground_line,
            f"the wire material (M) is {mat}; MMANA's list runs 0 to 7",
        )
    if x != 0.0:
        raise lines.err(
            ground_line,
            f"the ground line's last field (X) is {f[6]}; every MMANA file seen "
            "writes 0, and what a non-zero value means is not settled",
        )
    if not (dm1 > 0 and dm2 > 0 and ec >= 1 and sc >= 1):
        raise lines.err(
            seg_line,
            f"the segmentation line ({dm1:g}, {dm2:g}, {sc:g}, {ec:g}) needs "
            "DM1 > 0, DM2 > 0, SC >= 1 and EC >= 1",
        )
    return _MaaFile(
        title=title,
        freq_mhz=freq,
        wires=tuple(wires),
        sources=tuple(sources),
        loads=tuple(loads),
        loads_on=loads_on,
        dm1=dm1,
        dm2=dm2,
        sc=sc,
        ec=ec,
        ground=g,
        height=h,
        material=mat,
        ref_z=ref_z,
        tapers=tuple(tapers),
        stack=stack,
    )


def _stacked(f: _MaaFile) -> _MaaFile:
    """``f`` with its stack built: every wire, source and load once per copy,
    copy by copy, in the order bottom row first.

    The vertical axis is z and the vertical count is field 3 (the sitting).
    The horizontal axis is y: MMANA's beams fire along x, and 4X12.MAA (1.4 m
    booms along x, 0.69 m apart) can stand side by side only in y. The stack
    is centred on the antenna's own place, position 0's "around original
    place"."""
    if f.stack is None:
        return f
    nh, nv, dh, dv = f.stack
    nw = len(f.wires)
    wires, sources, loads = [], [], []
    for c in range(nh * nv):
        row, col = divmod(c, nh)
        y = (col - (nh - 1) / 2) * dh
        z = (row - (nv - 1) / 2) * dv

        def moved(p, y=y, z=z):
            return (p[0], p[1] + y, p[2] + z)

        def on_copy(o, c=c):
            return replace(o, pos=replace(o.pos, wire=o.pos.wire + c * nw))

        wires += [replace(w, p1=moved(w.p1), p2=moved(w.p2)) for w in f.wires]
        sources += [on_copy(o) for o in f.sources]
        loads += [on_copy(o) for o in f.loads]
    return replace(f, wires=tuple(wires), sources=tuple(sources), loads=tuple(loads))


# --------------------------------------------------------------------------
# The mesh
# --------------------------------------------------------------------------


def _auto_mesh(length: float, lam: float, seg: int, f: _MaaFile, radius: float):
    """The segment lengths of one automatically meshed wire (SEG <= 0).

    MMANA's mesher is its own and is not emulated. Its parameters are read
    for what they say:

    * SEG = 0, regular: equal segments no longer than lambda / DM2.
    * SEG = -1 / -2 / -3, tapered at both ends / the start / the end: at each
      tapered end the segments start at lambda / (DM1 * EC) and grow by the
      factor SC per segment until they reach lambda / DM2, which is the
      segment length over the rest of the wire. A both-ends wire is meshed
      symmetrically, with an even count in the middle, so its centre is
      always a segment end (a pulse) -- where ``w<n>c`` puts its port.

    The help states the taper in two inconsistent forms (lambda / (DM1 * EC)
    to lambda / (SC * DM2), and lambda / (SC * DM1) to lambda / DM2); this
    takes the finer end of the first and the coarser end of the second.

    No segment is shorter than two radii: below that no thin-wire kernel
    here is valid (NEC's own limit for its extended kernel)."""
    floor = 2.0 * radius
    dmax = max(lam / f.dm2, floor)
    if seg == 0:
        n = math.ceil(length / dmax - 1e-9)
        if n > _HARD_SEGMENT_CAP:
            raise _Refusal(f"would take {n} segments")
        n = max(1, n)
        return [length / n] * n
    dmin = max(lam / (f.dm1 * f.ec), floor)
    run = []
    s = dmin
    while s < dmax * (1 - 1e-12):
        run.append(s)
        if len(run) > _HARD_SEGMENT_CAP:
            raise _Refusal("its taper would take too many segments")
        s *= f.sc
        if f.sc == 1.0:
            break
    ends = 2 if seg == -1 else 1
    while run and ends * sum(run) > length * (1 + 1e-12):
        run.pop()
    middle = length - ends * sum(run)
    n_mid = math.ceil(middle / dmax - 1e-9) if middle > length * 1e-9 else 0
    if n_mid > _HARD_SEGMENT_CAP:
        raise _Refusal(f"would take {n_mid} segments")
    if seg == -1:
        if n_mid % 2:
            n_mid += 1
        if n_mid == 0 and not run:
            n_mid = 2
    elif n_mid == 0 and not run:
        n_mid = 1
    mid = [middle / n_mid] * n_mid if n_mid else []
    if seg == -1:
        return [*run, *mid, *reversed(run)]
    if seg == -2:
        return [*run, *mid]
    return [*mid, *reversed(run)]


# MMANA rounds the count of equal segments to an even number, and two counts
# are measured: 16.184 lambda/DM2 lengths became 16 segments (DP20's middle,
# SEG -1) and 19.384 became 20 (DP20, SEG 0). Past a multiple of two, a
# remainder up to the first rounds down and from the second rounds up; between
# them the turning point is not measured.
_ROUNDS_DOWN = 0.184
_ROUNDS_UP = 1.383


def _even_count(x: float) -> int:
    base = 2 * math.floor(x / 2)
    if base and x - base <= _ROUNDS_DOWN:
        return base
    if x - base >= _ROUNDS_UP:
        return base + 2
    raise _Refusal(
        f"the wire takes {x:.2f} segments of lambda/DM2 and how MMANA rounds that "
        "to a whole even count is not measured"
    )


def _mmana_pulse(
    length: float, lam: float, seg: int, f: _MaaFile, anchor: str, offset: int
) -> float:
    """Where MMANA's own mesh puts pulse ``offset`` from ``anchor``, as a
    distance from the wire's start. Raises `_Refusal` for a mesh no MMANA
    readout determines.

    Measured in MMANA-GAL Basic 3.5 (AK#1919), from pulse coordinates:

    * DP20 (10.34 m, 14.05 MHz, 400/40/2/1, SEG -1): pulse spacings 0.054,
      0.106, 0.214, 0.427, then 0.5395 m, symmetric. The first is the gap
      between pulses 1 and 2, not the end segment: only lambda/DM1 times 1, 1,
      2, 4, 8 at each end and 16 equal segments between add up to 10.34 m, and
      that layout gives each printed figure to the millimetre.
    * A 10.5 m wire at 7.15 MHz with 800/80/2 and EC = 2, one end joined: the
      first and last pulses are 0.052 m in, lambda/DM1, so EC does not divide
      the end segment. Its second pulse was not recorded.
    * SEG 0: 20 equal segments on DP20.

    So both of MMANA's defaults (DM1 = 10 DM2, SC = 2) are determined at the
    wire's ends, and the middle where `_even_count` is."""
    dmax = lam / f.dm2
    if seg == 0:
        n = _even_count(length / dmax)
        knots = [length * k / n for k in range(n + 1)]
    elif seg != -1:
        raise _Refusal("MMANA's one-ended taper is not measured")
    elif not (math.isclose(f.dm1, 10 * f.dm2) and f.sc == 2.0):
        raise _Refusal(
            "MMANA's taper is measured only for DM1 = 10 DM2 and SC = 2, its defaults"
        )
    elif f.ec not in (1, 2):
        raise _Refusal("MMANA's taper is measured only for EC = 1 and EC = 2")
    else:
        d = lam / f.dm1
        middle = (length - 32 * d) / dmax
        if middle < 2:
            raise _Refusal(
                "the wire is too short for the whole taper at both ends, and how "
                "MMANA shortens it is not measured"
            )
        if anchor != "c" and offset == 1:
            return d if anchor == "b" else length - d
        if f.ec != 1:
            raise _Refusal("with EC = 2 only the first pulse from each end is measured")
        run = [0.0, d, 2 * d, 4 * d, 8 * d, 16 * d]
        if anchor != "c" and 0 < offset < len(run):
            return run[offset] if anchor == "b" else length - run[offset]
        n = _even_count(middle)
        step = (length - 32 * d) / n
        knots = [
            *run,
            *(16 * d + step * k for k in range(1, n)),
            *(length - x for x in reversed(run)),
        ]
    n = len(knots) - 1
    k = {"b": offset, "e": n - offset, "c": n // 2 + offset}[anchor]
    if not 0 <= k <= n:
        raise IndexError(n)
    return knots[k]


# --------------------------------------------------------------------------
# The Laplace (S) load
# --------------------------------------------------------------------------


def _foster(values: tuple[float, ...]) -> list[tuple[int, float, float, float]]:
    """A type-2 load as ``LD`` elements in series: ``[(LD type, R, L, C)]``.

    The ten numbers are interleaved, ``A0, B0, A1, B1, ..., A4, B4``, and
    Z(s) = sum(Ak s^k) / sum(Bk s^k) in ohms, henries and farads. Foster's
    first form splits Z into partial fractions, and each that is one R, L or C
    or one parallel RLC is an ``LD 0`` or ``LD 1`` card, exact at every
    frequency. Raises `_Refusal` for a Z(s) these cannot spell with positive
    elements."""
    import numpy as np  # lazy: only a type-2 load needs it

    num = np.array(values[0::2], dtype=float)
    den = np.array(values[1::2], dtype=float)
    if not den.any():
        raise _Refusal("its denominator is zero")
    if not num.any():
        return []
    # s = w * p, with w the polynomials' own scale, so the roots are near 1.
    power = np.arange(5)
    deg_n, deg_d = (int(np.flatnonzero(v)[-1]) for v in (num, den))
    low_n, low_d = (int(np.flatnonzero(v)[0]) for v in (num, den))
    top, low = (den, (low_d, deg_d)) if deg_d > low_d else (num, (low_n, deg_n))
    w = (
        abs(top[low[0]] / top[low[1]]) ** (1.0 / (low[1] - low[0]))
        if low[1] > low[0]
        else 1.0
    )
    num, den = num * w**power, den * w**power
    z0 = np.abs(num).max() / np.abs(den).max()
    num, den = num[: deg_n + 1][::-1] / z0, den[: deg_d + 1][::-1]
    if deg_n > deg_d + 1 or low_d > low_n + 1:
        raise _Refusal("it grows faster than an inductor or a capacitor can")
    quotient, rest = np.polydiv(num, den)
    tiny = 1e-9
    r_total = float(quotient[-1]) if deg_n >= deg_d else 0.0
    l_total = float(quotient[0]) if deg_n == deg_d + 1 else 0.0
    c_inv = 0.0
    parts: list[tuple[int, float, float, float]] = []  # (1, R, L, C), p units
    poles = np.roots(den)
    slope = np.polyder(den)
    for i, p in enumerate(poles):
        if any(abs(p - q) < 1e-6 * max(abs(p), 1e-3) for q in np.delete(poles, i)):
            raise _Refusal("it has a repeated pole")
        if p.imag < 0:
            continue  # the conjugate of one taken below
        res = complex(np.polyval(rest, p) / np.polyval(slope, p))
        if abs(res) <= tiny:
            continue
        if p == 0:
            c_inv = res.real
        elif p.imag == 0:
            a = -p.real
            if a <= 0:
                raise _Refusal("it has a growing (unstable) pole")
            if res.real > 0:  # R || C
                parts.append((1, res.real / a, 0.0, 1 / res.real))
            else:  # R || L = R - R a / (p + a)
                r = -res.real / a
                r_total -= r
                parts.append((1, r, r / a, 0.0))
        else:
            # (alpha p + beta) / (p^2 + gamma p + w0^2): a parallel RLC when
            # beta = 0.
            alpha = 2 * res.real
            beta = -2 * (res * p.conjugate()).real
            gamma, w02 = -2 * p.real, abs(p) ** 2
            if abs(gamma) < tiny:
                gamma = 0.0
            if gamma < 0 or alpha <= 0 or abs(beta) > tiny * alpha:
                raise _Refusal(
                    "a resonance in it is not one parallel R, L and C (a lossy "
                    "coil in a trap is such a case)"
                )
            c = 1 / alpha
            parts.append((1, 1 / (gamma * c) if gamma else 0.0, 1 / (w02 * c), c))
    if min(r_total, l_total, c_inv) < -tiny:
        raise _Refusal("it needs a negative R, L or C")
    r_total, l_total, c_inv = (
        x if x > tiny else 0.0 for x in (r_total, l_total, c_inv)
    )
    if r_total or l_total or c_inv:
        parts.insert(0, (0, r_total, l_total, 1 / c_inv if c_inv else 0.0))
    return [(kind, r * z0, ind * z0 / w, c / (z0 * w)) for kind, r, ind, c in parts]


@dataclass
class _Piece:
    """One MMANA wire after its taper sections and mesh: knot fractions
    along the WHOLE wire (0 .. 1) and each segment's radius."""

    knots: list[float]
    radii: list[float]
    manual: int | None  # the manual count, when SEG > 0


def _sections(w: _Wire, length: float, tapers: dict, line_err):
    """``[(t0, t1, radius)]``: the wire's radius sections along it, as
    fractions. A plain wire is one section; a negative R points into the
    taper wire set (``$$$`` rows ``pointer, type, L0, R0, L1, R1, ...,
    99999.9, Rlast``). Type 0 (``<>``) is symmetric about the centre with L0
    the WHOLE centre section and each later L a section on each side; type 1
    (``->``) runs from the wire's start. Types 2 and 3 are refused: what
    their ``*`` changes is not settled."""
    if w.radius > 0:
        return [(0.0, 1.0, w.radius)]
    if w.radius == 0:
        raise line_err(
            w.line,
            "this wire has radius 0, MMANA's insulator wire (it joins wires "
            "without electrical contact), which nothing here models",
        )
    row = tapers.get(w.radius)
    if row is None:
        raise line_err(
            w.line,
            f"this wire's radius {w.radius:g} points into the taper wire set, "
            "which has no row for it",
        )
    secs = list(row.sections)
    if row.kind not in (0, 1):
        raise line_err(
            row.line,
            f"taper wire set type {row.kind} (MMANA's starred <>* / ->* forms) "
            "is not read here: what the star changes is not yet settled",
        )
    if any(r <= 0 for _, r in secs) or any(ln <= 0 for ln, _ in secs):
        raise line_err(
            row.line, "a taper wire set section has a non-positive length or radius"
        )
    if row.kind == 1:
        out, at = [], 0.0
        for ln, r in secs:
            t1 = min(1.0, at + ln / length)
            if t1 > at:
                out.append((at, t1, r))
            at = t1
            if at >= 1.0:
                break
        if at < 1.0:
            out[-1] = (out[-1][0], 1.0, out[-1][2])
        return out
    # Type 0: symmetric. The centre section first, then outward.
    half = 0.5
    bounds = []  # (half-width fraction reached, radius)
    reach = min(half, 0.5 * secs[0][0] / length)
    bounds.append((reach, secs[0][1]))
    for ln, r in secs[1:]:
        if reach >= half:
            break
        reach = min(half, reach + ln / length)
        bounds.append((reach, r))
    if bounds[-1][0] < half:
        bounds[-1] = (half, bounds[-1][1])
    out = []
    inner = 0.0
    right = []
    for reach, r in bounds:
        right.append((0.5 + inner, 0.5 + reach, r))
        inner = reach
    left = [(1.0 - b, 1.0 - a, r) for a, b, r in reversed(right)]
    # The centre section spans both sides as one.
    centre = (left[-1][0], right[0][1], right[0][2])
    out = [*left[:-1], centre, *right[1:]]
    return [s for s in out if s[1] - s[0] > _SAME_T]


def _mesh_wire(w: _Wire, f: _MaaFile, lam: float, tapers: dict, line_err) -> _Piece:
    length = math.dist(w.p1, w.p2)
    if length <= 0.0:
        raise line_err(w.line, "this wire has zero length")
    if w.seg < -3:
        raise line_err(
            w.line,
            f"SEG is {w.seg}; MMANA writes -1, -2 or -3 (tapered), 0 (regular) "
            "or a manual segment count",
        )
    secs = _sections(w, length, tapers, line_err)
    if w.seg > 0:
        if len(secs) > 1:
            raise line_err(
                w.line,
                f"a manual segment count ({w.seg}) on a stepped-radius taper "
                "wire: how MMANA shares it among the sections is not settled",
            )
        if w.seg > _HARD_SEGMENT_CAP:
            raise line_err(w.line, f"SEG asks for {w.seg} segments")
        # MMANA rounds an odd count UP to even, so every wire has a pulse at
        # its centre (measured, MMANA-GAL Basic 3.5, 2026-10-06: SEG 7 gave 8
        # segments in the currents CSV; AK#1919). SEG counts segments.
        n = w.seg + (w.seg % 2)
        return _Piece([k / n for k in range(n + 1)], [secs[0][2]] * n, n)
    knots, radii = [0.0], []
    for t0, t1, r in secs:
        try:
            lens = _auto_mesh((t1 - t0) * length, lam, w.seg, f, r)
        except _Refusal as e:
            raise line_err(w.line, f"this wire {e}") from None
        span = sum(lens)
        at = t0
        for k, ln in enumerate(lens):
            at = t1 if k == len(lens) - 1 else at + (t1 - t0) * ln / span
            knots.append(at)
            radii.append(r)
    return _Piece(knots, radii, None)


# --------------------------------------------------------------------------
# The import
# --------------------------------------------------------------------------


def _keep_apart(
    wires, pieces, nodes, ends, degree, held, tapers, on_ground, line_err
) -> list[tuple[int, int]]:
    """The pairs of MMANA wires that touch without sharing an end
    (`touching_pairs`, which counts a straight run of wires as one: MMANA joins
    that run to the other wire), each left with no point where both have a
    segment end.

    Where a mesh put one there, one wire's knot is replaced by two, a third of
    a segment either side, so the touching point falls inside a segment. A
    crossing at the middle of a segment of both gets a knot on one: NEC-5 and
    razor2p join that one. No wire moves, with one exception: a free end on a
    knot that holds a source or load backs off it by 0.2 % of a segment, twice
    the reach within which NEC joins ends."""
    radii = [
        w.radius if w.radius > 0 else max(r for _, r in tapers[w.radius].sections)
        for w in wires
    ]
    tups = [
        Wire(
            nodes[ends[(i, 0)]], nodes[ends[(i, 1)]], 1, spec=WireSpec(radius=radii[i])
        )
        for i in range(len(wires))
    ]
    pairs = list(touching_pairs(tups, 0.0))

    def along(i, t):
        return [a + (b - a) * t for a, b in zip(wires[i].p1, wires[i].p2, strict=True)]

    def knot_at(i, t):
        """The knot of wire ``i`` nearest ``t`` and its shorter segment, m."""
        ks = pieces[i].knots
        k = min(range(len(ks)), key=lambda k: abs(ks[k] - t))
        sides = [ks[m + 1] - ks[m] for m in (k - 1, k) if 0 <= m < len(ks) - 1]
        return k, min(sides) * math.dist(wires[i].p1, wires[i].p2)

    def open_knot(i, k):
        ks = pieces[i].knots
        return 0 < k < len(ks) - 1 and ks[k] not in held.get(i, ())

    def straddle(i, k):
        pc = pieces[i]
        t = pc.knots[k]
        w = min(t - pc.knots[k - 1], pc.knots[k + 1] - t) / 3
        pc.knots[k : k + 1] = [t - w, t + w]
        pc.radii.insert(k, pc.radii[k - 1])

    def at_middle(i, t):
        ks = pieces[i].knots
        k = next(k for k in range(1, len(ks)) if ks[k] >= t or k == len(ks) - 1)
        return k, abs(t - (ks[k - 1] + ks[k]) / 2) <= 0.01 * (ks[k] - ks[k - 1])

    backed_off: set[tuple[int, int]] = set()
    for _ in range(4):
        settled = True
        for c in pairs:
            i, j = c.i, c.j
            if (i, j) in backed_off:
                continue
            (ki, si), (kj, sj) = knot_at(i, c.s), knot_at(j, c.t)
            a, b = along(i, pieces[i].knots[ki]), along(j, pieces[j].knots[kj])
            if math.dist(a, b) > 0.01 * min(si, sj):
                (_, mid_i), (mj, mid_j) = at_middle(i, c.s), at_middle(j, c.t)
                if mid_i and mid_j:
                    pieces[j].knots.insert(mj, c.t)
                    pieces[j].radii.insert(mj, pieces[j].radii[mj - 1])
                    settled = False
                continue
            end_i = ki in (0, len(pieces[i].radii))
            end_j = kj in (0, len(pieces[j].radii))
            if end_i and end_j:
                continue  # two ends with a real gap, or the file's own node
            if open_knot(j, kj):
                straddle(j, kj)
                settled = False
                continue
            if open_knot(i, ki):
                straddle(i, ki)
                settled = False
                continue
            # Both are fixed: a port on each wire, or a port and an end.
            for w, k, end in ((i, ki, end_i), (j, kj, end_j)):
                e = 0 if k == 0 else 1
                node = ends[(w, e)] if end else None
                if end and degree[node] == 1 and not on_ground(w, e):
                    length = math.dist(wires[w].p1, wires[w].p2)
                    back = 2e-3 * max(si, sj) / length
                    p = tuple(along(w, back if e == 0 else 1 - back))
                    nodes[node] = p
                    wires[w] = replace(wires[w], **{("p1", "p2")[e]: p})
                    backed_off.add((i, j))
                    break
            else:
                raise line_err(
                    wires[i].line,
                    f"wires {i + 1} and {j + 1} touch at a point where both must "
                    "have a segment end (a source, a load or a joined wire end on "
                    "each). MMANA keeps the two unjoined there; a deck here would "
                    "join them. Move one a few radii off the other",
                )
            settled = False
        if settled:
            return [(c.i, c.j) for c in pairs]
    raise line_err(None, "wires that touch without joining could not be meshed apart")


@dataclass(frozen=True)
class MaaImport:
    """A ``.maa`` read as a deck: the `NecDeck` the file designs build from,
    the frequency and reference impedance it names, its ground in the CLI's
    ``--ground`` shape, the notes the app shows, and the NEC-5 card text the
    deck was parsed from (`nec_text`, kept for reading and tests)."""

    deck: NecDeck
    freq_mhz: float
    ref_z: float | None
    ground: object
    notes: tuple[str, ...]
    nec_text: str
    title: str
    # The ground as the file spells it, for the app's ground panel.
    ground_word: str = ""


def _fmt(v: float) -> str:
    """A real at full precision, at most 20 characters
    (`deck_numbers.field`, AK#2403)."""
    return field(v, sig=None)


def read_maa(
    text: str, *, name: str = "MMANA model", limits: GeometryLimits | None = None
) -> MaaImport:
    """Read the text of an MMANA-GAL ``.maa`` model (see the module
    docstring) into a `MaaImport`. Raises ``ValueError`` naming the file, the
    line and the field for anything malformed or anything the file asks for
    that cannot be modelled. ``limits`` bounds the structure, in MMANA's own
    wires and the expanded mesh's segments, before the deck is built."""
    f = _parse(text, name)

    def line_err(line, msg):
        return ValueError(f"{name} line {line}: {msg}" if line else f"{name}: {msg}")

    n_single = len(f.wires)
    for what, objects in (
        ("source", f.sources),
        ("load", f.loads if f.loads_on else ()),
    ):
        for o in objects:
            # Before the stack is built: a wire number past the single
            # antenna's must not land on the next copy.
            if not 1 <= o.pos.wire <= n_single:
                raise line_err(
                    o.line,
                    f"{what} {o.pos.text} names wire {o.pos.wire}; the model has "
                    f"{n_single} wires",
                )
    f = _stacked(f)

    lam = C_LIGHT_MHZ_M / f.freq_mhz
    h = f.height
    tapers = {t.pointer: t for t in f.tapers}
    if limits is not None and len(f.wires) > limits.max_wires:
        raise GeometryLimitError(
            f"{name}: this model has {len(f.wires)} wires (the limit is "
            f"{limits.max_wires})" + (f"; {limits.note}" if limits.note else ""),
        )

    # Geometry: H is added to every z (the help's "add height"). MMANA's own
    # 20 m dipole (DP20, G = 0, H = 20) lies at z = 0 in the file and solves
    # over perfect ground as a dipole 20 m up, so H is geometry.
    wires = [
        replace(
            w,
            p1=(w.p1[0], w.p1[1], w.p1[2] + h),
            p2=(w.p2[0], w.p2[1], w.p2[2] + h),
        )
        for w in f.wires
    ]
    grounded = f.ground != 0
    # Ends closer than this are one point; a z this close to 0 is on the
    # ground (H added to a file's z = -H need not cancel to the last bit).
    extent = max((abs(c) for w in wires for c in (*w.p1, *w.p2)), default=1.0) or 1.0
    tol = 1e-6 * extent
    if grounded:

        def flat(p):
            return (p[0], p[1], 0.0) if abs(p[2]) <= tol else p

        wires = [replace(w, p1=flat(w.p1), p2=flat(w.p2)) for w in wires]
        for w in wires:
            if min(w.p1[2], w.p2[2]) < 0.0:
                raise line_err(
                    w.line,
                    "this wire goes below the ground (z + H < 0); MMANA's "
                    "ground models nothing buried",
                )

    pieces = [_mesh_wire(w, f, lam, tapers, line_err) for w in wires]
    total = sum(len(p.radii) for p in pieces)
    if limits is not None and total > limits.max_segments:
        raise GeometryLimitError(
            f"{name}: this model meshes to {total} segments (the limit is "
            f"{limits.max_segments})" + (f"; {limits.note}" if limits.note else ""),
        )

    # Shared ends: one coordinate per junction (MMANA joins wires where their
    # ends coincide), matched to `tol`, well inside any real gap.
    nodes: list[tuple[float, float, float]] = []
    ends: dict[tuple[int, int], int] = {}
    for i, w in enumerate(wires):
        for e, p in ((0, w.p1), (1, w.p2)):
            for k, q in enumerate(nodes):
                if math.dist(p, q) <= tol:
                    ends[(i, e)] = k
                    break
            else:
                ends[(i, e)] = len(nodes)
                nodes.append(p)
    degree: dict[int, int] = {}
    for k in ends.values():
        degree[k] = degree.get(k, 0) + 1
    # Two wires in one line that overlap, an end of one inside the other: no
    # engine here is asked what MMANA does with them. Refused, by name.
    for i, w in enumerate(wires):
        for j, v in enumerate(wires):
            if i == j:
                continue
            d = [b - a for a, b in zip(v.p1, v.p2, strict=True)]
            ln2 = sum(c * c for c in d)
            for e, p in ((0, w.p1), (1, w.p2)):
                t = sum((p[k] - v.p1[k]) * d[k] for k in range(3)) / ln2
                if not (1e-9 < t < 1 - 1e-9):
                    continue
                q = tuple(v.p1[k] + t * d[k] for k in range(3))
                if math.dist(p, q) > tol:
                    continue
                u = [b - a for a, b in zip(w.p1, w.p2, strict=True)]
                uu = sum(c * c for c in u)
                uv = sum(x * y for x, y in zip(u, d, strict=True))
                if uu * ln2 - uv * uv <= 1e-12 * uu * ln2:
                    raise line_err(
                        w.line,
                        f"wire {i + 1}'s {'start' if e == 0 else 'end'} lies on "
                        f"wire {j + 1} between its ends and the two run along one "
                        f"line, overlapping -- end one where the other starts",
                    )

    def on_ground(i, e):
        return grounded and nodes[ends[(i, e)]][2] == 0.0

    notes: list[str] = []
    cut_notes: list[str] = []

    def resolve(pos: _Pos, line: int, what: str) -> tuple[int, float]:
        """``(wire index, fraction along it)`` for a position, cutting an
        automatic wire where its mesh has no segment end there."""
        i = pos.wire - 1
        pc = pieces[i]
        n = len(pc.radii)
        if pc.manual is not None:
            knot = {"b": pos.offset, "e": n - pos.offset, "c": n // 2 + pos.offset}[
                pos.anchor
            ]
            if not 0 <= knot <= n:
                raise line_err(
                    line,
                    f"{what} {pos.text} is off wire {pos.wire}, which has {n} segments",
                )
            t = pc.knots[knot]
        elif not pos.offset:
            t = {"b": 0.0, "c": 0.5, "e": 1.0}[pos.anchor]
        else:
            length = math.dist(wires[i].p1, wires[i].p2)
            try:
                if wires[i].radius < 0:
                    raise _Refusal(
                        "how MMANA meshes a stepped-radius wire is not measured"
                    )
                t = (
                    _mmana_pulse(length, lam, wires[i].seg, f, pos.anchor, pos.offset)
                    / length
                )
            except IndexError as e:
                raise line_err(
                    line,
                    f"{what} {pos.text} is off wire {pos.wire}, which MMANA "
                    f"meshes in {e.args[0]} segments",
                ) from None
            except _Refusal as e:
                raise line_err(
                    line,
                    f"{what} {pos.text} is {abs(pos.offset)} pulse"
                    f"{'s' if abs(pos.offset) != 1 else ''} from the wire's "
                    f"{_ANCHOR_WORD[pos.anchor]} on an automatically segmented wire "
                    f"(SEG {wires[i].seg}), and {e}. Give the wire a manual "
                    "segment count in MMANA to place it",
                ) from None
        if 0.0 < t < 1.0:
            t = hold(i, t, pos)
            return i, t
        e = int(t)
        node = ends[(i, e)]
        if degree[node] < 2 and not on_ground(i, e):
            raw_z = (f.wires[i].p1 if e == 0 else f.wires[i].p2)[2]
            if grounded and raw_z == 0.0 and h != 0.0:
                why = (
                    f" It is at z = 0 in the file, but the added height "
                    f"H = {h:g} m lifts it off the ground, in MMANA too, which "
                    "then solves an end-fed wire"
                )
            elif not grounded and raw_z == 0.0:
                why = (
                    " It is at z = 0, where MMANA puts a pulse over a "
                    "ground; what it does there in free space (G = 0) is "
                    "not settled"
                )
            else:
                why = ""
            raise line_err(
                line,
                f"{what} {pos.text} is at a free wire end (wire {pos.wire}'s "
                f"{'start' if e == 0 else 'end'} joins no other wire and "
                "is not on the ground), where MININEC has no pulse." + why,
            )
        if on_ground(i, e) and h != 0.0:
            raise line_err(
                line,
                f"{what} {pos.text} is where wire {pos.wire} meets the "
                f"ground at z + H = 0, with the added height H = {h:g} m; "
                "whether MMANA puts a pulse there (z = 0 in the file, or "
                "z + H = 0) is not settled",
            )
        return i, t

    # The interior knots a source or load sits on, per wire.
    held: dict[int, set[float]] = {}

    def hold(i: int, t: float, pos: _Pos) -> float:
        """The knot of wire ``i`` at ``t``, cut there if the mesh has none.
        Never snapped: an old knot that would leave a segment shorter than
        two radii beside the cut goes instead, unless it holds a port."""
        pc = pieces[i]
        mine = held.setdefault(i, set())
        k = min(range(len(pc.knots)), key=lambda k: abs(pc.knots[k] - t))
        if abs(pc.knots[k] - t) <= _SAME_T:
            mine.add(pc.knots[k])
            return pc.knots[k]
        k = next(k for k, x in enumerate(pc.knots) if x > t)
        pc.knots.insert(k, t)
        pc.radii.insert(k, pc.radii[k - 1])
        mine.add(t)
        floor = 2 * pc.radii[k] / math.dist(wires[i].p1, wires[i].p2)
        for near in (k + 1, k - 1):
            if (
                0 < near < len(pc.knots) - 1
                and abs(pc.knots[near] - t) < floor * (1 - 1e-9)
                and pc.knots[near] not in mine
                and pc.radii[near - 1] == pc.radii[near]
            ):
                del pc.knots[near], pc.radii[near]
        where = (
            "at its centre"
            if pos.anchor == "c" and not pos.offset
            else "at MMANA's pulse"
        )
        cut_notes.append(
            f"{pos.text}: wire {pos.wire} has no segment end {where}, so it is "
            "cut there"
        )
        return t

    # Sources.
    if not f.sources:
        raise line_err(None, "the model has no source")
    feeds = []
    for s in f.sources:
        if s.volts == 0.0:
            raise line_err(
                s.line,
                f"the source at {s.pos.text} has zero volts, which drives nothing",
            )
        at = resolve(s.pos, s.line, "source")
        feeds.append((at, cmath.rect(s.volts, math.radians(s.phase_deg)), s))
    seen = {}
    for at, _v, s in feeds:
        if at in seen:
            raise line_err(
                s.line,
                f"two sources ({seen[at]} and {s.pos.text}) are on one pulse",
            )
        seen[at] = s.pos.text

    # Loads.
    ld_cards = []  # (at, card mnemonic fields)
    q_notes = []
    s_notes = []
    omega0 = 2.0 * math.pi * f.freq_mhz * 1e6
    if f.loads and not f.loads_on:
        notes.append(
            f"The file's {len(f.loads)} load{'s are' if len(f.loads) != 1 else ' is'} "
            "switched off (MMANA's Use loads is unticked), so "
            f"{'they are' if len(f.loads) != 1 else 'it is'} not applied."
        )
    for ld in f.loads if f.loads_on else ():
        if ld.kind == 2:
            try:
                elements = _foster(ld.values)
            except _Refusal as e:
                raise line_err(
                    ld.line,
                    f"the load at {ld.pos.text} is MMANA's Laplace (S) form, and "
                    f"{e}, so no series of R, L, C and parallel RLC loads spells it",
                ) from None
            at = resolve(ld.pos, ld.line, "load")
            for typ, r, ind, c in elements:
                ld_cards.append((at, typ, r, ind, c, ld.pos.text))
            if elements:
                s_notes.append(
                    f"{ld.pos.text} ("
                    + " + ".join(_element_word(*el) for el in elements)
                    + ")"
                )
            continue
        at = resolve(ld.pos, ld.line, "load")
        if ld.kind == 1:
            r, x = ld.values
            if r < 0:
                raise line_err(
                    ld.line, f"the load at {ld.pos.text} has a negative resistance"
                )
            if r == 0 and x == 0:
                continue
            ld_cards.append((at, 4, r, x, 0.0, ld.pos.text))
            continue
        l_uh, c_pf, q = ld.values
        if l_uh < 0 or c_pf < 0 or q < 0:
            raise line_err(
                ld.line,
                f"the load at {ld.pos.text} has a negative L, C or Q",
            )
        lh, cf = l_uh * 1e-6, c_pf * 1e-12
        if lh == 0 and cf == 0:
            notes.append(
                f"The load at {ld.pos.text} has L = 0 and C = 0 (no R, L or C "
                "element at all), so it is not applied: the wire is solved as "
                "unbroken there, a short. Give it its values if a load was meant."
            )
            continue
        if lh and cf:
            # A parallel L||C trap. Q is the coil's: 4nec2's LD 6 reading,
            # a parallel loss R = Q * w0 * L at the file's frequency.
            rp = q * omega0 * lh if q else 0.0
            ld_cards.append((at, 1, rp, lh, cf, ld.pos.text))
            if q:
                q_notes.append(f"{ld.pos.text} (trap, {rp:.4g} ohm in parallel)")
        elif lh:
            rs = omega0 * lh / q if q else 0.0
            ld_cards.append((at, 0, rs, lh, 0.0, ld.pos.text))
            if q:
                q_notes.append(f"{ld.pos.text} (coil, {rs:.4g} ohm in series)")
        else:
            rs = 1.0 / (omega0 * cf * q) if q else 0.0
            ld_cards.append((at, 0, rs, 0.0, cf, ld.pos.text))
            if q:
                q_notes.append(f"{ld.pos.text} (capacitor, {rs:.4g} ohm in series)")

    # Objects on DIFFERENT wires' ends at one junction of three or more wire
    # ends are a series gap in each of those wires, which is what MMANA's
    # position names; `addr` writes each on its own wire's end, and the deck
    # route gives each its own node gap (momwire#1300, AK#1886).

    # Wires that touch away from a shared end. MMANA leaves them unjoined and
    # says nothing (measured: a cross and a T carry 1e-9 A on the unfed wire,
    # where the same cross drawn as four wires moves Z from 64 to 41 ohm). A
    # deck joins two wires wherever a segment end of each is on one point, so
    # no such point may have both.
    touching = _keep_apart(
        wires, pieces, nodes, ends, degree, held, tapers, on_ground, line_err
    )

    def indexed(at):
        i, t = at
        return i, pieces[i].knots.index(t)

    feeds = [(indexed(at), v, s) for at, v, s in feeds]
    ld_cards = [(indexed(at), *rest) for at, *rest in ld_cards]

    # Panels: one GW per run of equal segments of one radius, so every knot
    # a port lands on is a segment end of some GW. `seg_card` maps a wire's
    # 1-based segment to its (tag, segment) on the panels.
    gw_lines = []
    seg_card: dict[tuple[int, int], tuple[int, int]] = {}
    tag = 0

    def pt(i, t):
        if t == 0.0:
            return nodes[ends[(i, 0)]]
        if t == 1.0:
            return nodes[ends[(i, 1)]]
        w = wires[i]
        return tuple(a + (b - a) * t for a, b in zip(w.p1, w.p2, strict=True))

    for i, pc in enumerate(pieces):
        ks = pc.knots
        n = len(pc.radii)
        start = 0
        while start < n:
            stop = start + 1
            seg_len = ks[start + 1] - ks[start]
            while (
                stop < n
                and pc.radii[stop] == pc.radii[start]
                and abs((ks[stop + 1] - ks[stop]) - seg_len) <= 1e-9 * seg_len
            ):
                stop += 1
            tag += 1
            a, b = pt(i, ks[start]), pt(i, ks[stop])
            gw_lines.append(
                f"GW {tag} {stop - start} "
                + " ".join(_fmt(c) for c in (*a, *b))
                + f" {_fmt(pc.radii[start])}"
            )
            for k in range(start + 1, stop + 1):
                seg_card[(i, k)] = (tag, k - start)
            start = stop

    # Which side of its knot each port is spelled from: the end of the
    # segment BEFORE it (NEC-5's I4 = 2), or the start of the one after
    # (I4 = 1). The port model hosts one port per wire piece end, so two
    # ports on the two ends of one segment must not both ride that segment:
    # a port on knot 0 can only be spelled from segment 1, and the knot after
    # a knot spelled that way is spelled from its own segment after, too.
    claimed: dict[int, set[int]] = {}
    for at, *_ in [*feeds, *ld_cards]:
        claimed.setdefault(at[0], set()).add(at[1])
    side: dict[tuple[int, int], int] = {}
    for i, ks in claimed.items():
        n = len(pieces[i].radii)
        after = False
        prev = None
        for k in sorted(ks):
            after = k == 0 or (after and prev == k - 1 and k < n)
            side[(i, k)] = 1 if after else 2
            prev = k

    def addr(at):
        i, k = at
        if side[at] == 1:
            return (*seg_card[(i, k + 1)], 1)
        return (*seg_card[(i, k)], 2)

    cards = [f"CM {f.title}" if f.title else "CM MMANA-GAL model", "CM NEC-5", "CE"]
    cards += gw_lines
    cards.append(f"GE {1 if grounded else 0}")
    soil = None
    if f.ground == 1:
        cards.append("GN 1")
    elif f.ground == 2:
        soil = MAA_DEFAULT_SOIL
        cards.append(f"GD 0 0 0 0 {_fmt(soil[0])} {_fmt(soil[1])}")
    sigma = _MATERIALS[f.material][1]
    if sigma is not None:
        cards.append(f"LD 5 0 0 0 {_fmt(sigma)}")
    for at, typ, a, b, c, _pos_text in ld_cards:
        t, seg, end = addr(at)
        cards.append(f"LD {typ} {t} {seg} {end} {_fmt(a)} {_fmt(b)} {_fmt(c)}")
    for at, v, _s in feeds:
        t, seg, end = addr(at)
        cards.append(f"EX 0 {t} {seg} {end} {_fmt(v.real)} {_fmt(v.imag)}")
    cards.append(f"FR 0 1 0 0 {_fmt(f.freq_mhz)} 0")
    cards.append("EN")
    # Every card inside NEC's 80 columns (AK#2179): a card that fits keeps
    # its exact digits, and the text parsed here is the deck AK shows.
    from .nec_export import fit_card  # lazy: it loads the engines

    def deck_text(through=()):
        marks = [
            f"{PASSES_THROUGH_CARD} {' '.join(map(str, through[k : k + 12]))}"
            for k in range(0, len(through), 12)
        ]
        return "\n".join(fit_card(c) for c in [*cards[:2], *marks, *cards[2:]]) + "\n"

    # One wire of each touching pair passes through the other: the later one,
    # unless the pair has one already. Every panel of it carries the mark.
    through_wires: set[int] = set()
    for i, j in touching:
        if i not in through_wires and j not in through_wires:
            through_wires.add(j)
    nec_text = deck_text(
        sorted({t for (i, _k), (t, _s) in seg_card.items() if i in through_wires})
    )

    deck_limits = None
    if limits is not None:
        # MMANA's wires were bounded above; the panels are this import's own
        # spelling of their mesh, bounded by the segment total.
        deck_limits = GeometryLimits(
            max_segments=limits.max_segments,
            max_wires=max(limits.max_segments, limits.max_wires),
            note=limits.note,
        )
    try:
        deck = parse_nec(
            nec_text, name=name, network=True, limits=deck_limits, dialect="nec5"
        )
        # Built once here, so a model the port model cannot host is refused
        # when it opens, not at its first solve.
        deck.wire_tuples(specs=True)
        deck.network()
    except ValueError as e:
        raise ValueError(
            f"{name}: this model's sources and loads cannot be placed here: {e}"
        ) from None
    # Read as MMANA: NEC-5's knot addressing, but not NEC-5's kernel default.
    deck = replace(
        deck,
        dialect="maa",
        dialect_reason="an MMANA-GAL .maa model",
        dialect_detected="maa",
        dialect_detected_reason="an MMANA-GAL .maa model",
        dialect_chosen=None,
    )

    # The notes, the dialect first.
    seg_word = {
        -1: "tapered at both ends",
        -2: "tapered at the start",
        -3: "tapered at the end",
        0: "regular",
    }
    auto = sorted({w.seg for w in wires if w.seg <= 0})
    n_auto = sum(1 for w in wires if w.seg <= 0)
    manual = len(wires) - n_auto
    parts = []
    if auto:
        parts.append(
            f"{n_auto} wire{'s' if n_auto != 1 else ''} MMANA meshes itself "
            f"({', '.join(seg_word[s] for s in auto)}) "
            f"{'are' if n_auto != 1 else 'is'} meshed here from the file's own "
            f"DM1, DM2, SC, EC ({f.dm1:g}, {f.dm2:g}, {f.sc:g}, {f.ec:g}) at "
            f"{f.freq_mhz:g} MHz: segments of {_len_word(lam / (f.dm1 * f.ec))} "
            f"(lambda/(DM1*EC)) at a tapered end, growing x{f.sc:g} per segment "
            f"to at most {_len_word(lam / f.dm2)} (lambda/DM2), and never "
            "shorter than two radii"
        )
    if manual:
        parts.append(
            f"{manual} wire{'s keep their' if manual != 1 else ' keeps its'} "
            "manual segment count"
        )
    mesh = (
        "MMANA's automatic segmentation is not emulated: "
        + "; ".join(parts)
        + f". {len(wires)} MMANA wire{'s' if len(wires) != 1 else ''}, "
        f"{sum(len(p.radii) for p in pieces)} segments."
    )
    head = (
        "Read as MMANA-GAL (MININEC): sources and loads sit at pulses, between "
        "two segments, so each is a port at a segment end here. MMANA's own "
        "numbers come from MININEC on its own mesh, so expect this solve's Z "
        "to differ from MMANA's by a few percent."
    )
    out = [head, mesh]
    odd = [(k + 1, w.seg) for k, w in enumerate(wires) if w.seg > 0 and w.seg % 2]
    if odd:
        out.append(
            "An odd segment count is rounded up to even, as MMANA does, so the "
            "wire has a pulse at its centre: "
            + "; ".join(f"wire {k}, {n} -> {n + 1}" for k, n in odd)
            + "."
        )
    if cut_notes:
        out.append("Cut, not snapped: " + "; ".join(cut_notes) + ".")
    if f.stack is not None:
        nh, nv, dh, dv = f.stack
        out.append(
            f"A stack (MMANA's Make Stack): {nh * nv} copies of the file's "
            f"{n_single} wires, {nh} across"
            + (f" ({dh:g} m apart along y)" if nh > 1 else "")
            + f" by {nv} up"
            + (f" ({dv:g} m apart)" if nv > 1 else "")
            + ", centred on the original place, every copy with its own sources "
            "and loads. MMANA drives each copy with 1/N of the voltage, which "
            "scales the currents and changes no impedance or pattern."
        )
    if touching:
        shown = ", ".join(f"{i + 1} and {j + 1}" for i, j in touching[:6])
        more = len(touching) - 6
        out.append(
            f"Wires that touch without sharing an end: {shown}"
            + (f" and {more} more pairs" if more > 0 else "")
            + ". MMANA joins wires only at shared ends, so they are solved "
            "unjoined, as in MMANA; split both at the touching point if a joint "
            "was meant. Use the default bs2 engine here: the sinusoidal bases are "
            "not reliable where wires cross."
        )
    if f.ground == 0:
        gnote = "Free space (G = 0)."
    elif f.ground == 1:
        gnote = "Perfect ground (G = 1)."
    else:
        gnote = (
            "Real ground (G = 2) is MMANA's MININEC type: perfect ground for the "
            "currents, the soil in the pattern only. The .maa does not carry "
            "MMANA's soil (MMANA keeps it in its own settings), so "
            f"eps_r {soil[0]:g}, sigma {soil[1]:g} S/m is assumed; set yours in "
            "the ground panel."
        )
    if h:
        gnote += f" The added height H = {h:g} m is added to every z."
    out.append(gnote)
    mname, msig = _MATERIALS[f.material]
    out.append(
        f"Wire material (M = {f.material}): {mname}"
        + (f", sigma {msig:g} S/m." if msig else ".")
    )
    if q_notes:
        out.append(
            "A load's Q is taken as its coil's (a capacitor's when it has no "
            "coil) and becomes a loss resistance held at the file's "
            f"{f.freq_mhz:g} MHz: " + "; ".join(q_notes) + "."
        )
    if s_notes:
        out.append(
            "A Laplace load is spelled as the R, L and C circuit it is equal to "
            "at every frequency, in series: " + "; ".join(s_notes) + "."
        )
    out.extend(notes)
    return MaaImport(
        deck=deck,
        freq_mhz=f.freq_mhz,
        ref_z=f.ref_z if f.ref_z > 0 else None,
        ground=(
            None
            if f.ground == 0
            else "pec"
            if f.ground == 1
            else ("mininec", soil[0], soil[1])
        ),
        notes=tuple(out),
        nec_text=nec_text,
        title=f.title,
        ground_word=(
            f"MMANA G = {f.ground}" + (", soil assumed" if f.ground == 2 else "")
        ),
    )


_ANCHOR_WORD = {"b": "start", "c": "centre", "e": "end"}


def _element_word(typ: int, r: float, ind: float, c: float) -> str:
    parts = [
        f"{v * scale:.4g} {unit}"
        for v, scale, unit in ((r, 1, "ohm"), (ind, 1e6, "uH"), (c, 1e12, "pF"))
        if v
    ]
    return (" || " if typ == 1 else " + ").join(parts)


def _len_word(m: float) -> str:
    if m >= 1.0:
        return f"{m:.3g} m"
    if m >= 0.01:
        return f"{m * 100:.3g} cm"
    return f"{m * 1000:.3g} mm"
