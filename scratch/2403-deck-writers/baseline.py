"""AK#2403 stage 1: the measured BASELINE of every deck writer, today.

    PYTHONPATH=src python scratch/2403-deck-writers/baseline.py \
        --out scratch/2403-deck-writers/results.json [--licensed] [--only SUBSTR]

For each SHAPE (a catalog design, an invented network shape, an invented
`.ez` model or an EZNEC-written `.ez` fixture) and each WRITER x DIALECT cell:

* writes / refuses (and the refusal sentence);
* the widest numeric field and the longest card (NEC-5 reads 20 characters
  of a number, AK#2402; NEC-2's Fortran reads 80 columns, AK#1628);
* momwire's own launcher for that dialect (``momwire-nec2c-bs2``,
  ``momwire-nec42-bs2``, ``momwire-nec5-bs2``) on the deck: accepted?, Z;
* AK's own answer for the same design through the SAME launcher on the
  engine route (``NEC2Engine`` / ``NEC42Engine`` / ``NEC5Engine`` with that
  launcher as the binary, so the field solver, basis and mesh are the
  same on both sides), and |dZ|/|Z| between the two;
* with ``--licensed``: the licensed NEC-4.2 (``nec42cl``) on the NEC-4.2
  decks and the licensed NEC-5 on the NEC-5 decks, each against AK's engine
  route through that same binary. Black box: executed, never read.

Every momwire number here is the bs2 basis (B-spline, degree 2), because
each launcher above is the bs2 one. The reference binaries' numbers are
their own formulations.

The writers (see docs/design/deck-writers.md for the surfaces each serves):

  nec2        nec_export.export_nec(dialect="nec2")      /export_nec nec2, CLI
  nec42       nec_export.export_nec(dialect="nec42")     /export_nec nec4, CLI
  nec5        nec5_export.export_nec5(networks=False)    /export_nec nec5
  nec5-net    nec5_export.export_nec5(networks=True)     CLI export --dialect nec5
  ez-<r>      ez_import.EzImport.nec_text, reading r     Files > Source (.ez)
  ssn         simnec_export.export_ssn (width only)      Files > SimNEC

and the ENGINE decks (Files > Deck) are recorded from the comparator runs.
"""

import argparse
import importlib
import json
import math
import os
import re
import signal
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import MappingProxyType

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

from antennaknobs.builder import AntennaBuilder
from antennaknobs.cli import list_builtin_designs
from antennaknobs.engines import nec2 as e2
from antennaknobs.engines import nec5 as e5
from antennaknobs.engines import nec42 as e42
from antennaknobs.engines.nec5 import _network_needs_reducer
from antennaknobs.file_designs import builder_from_text
from antennaknobs.nec5_export import export_nec5
from antennaknobs.nec_export import export_nec
from antennaknobs.network import (
    TL,
    Driven,
    DrivenCurrent,
    Load,
    Network,
    PortOnWire,
    PortVirtual,
    Shunt,
    Wire,
    wire_from_catalog,
)
from antennaknobs.simnec_export import export_ssn
from antennaknobs.station import l_network_tuner, t_network_tuner
from test_ez_import_1958 import (
    DIPOLE,
    engine_block,
    ez_file,
    lnet_block,
    virtual_block,
)

ROOT = Path(__file__).resolve().parents[2]
BIN = Path(sys.executable).parent
LAUNCHER = {
    "nec2": str(BIN / "momwire-nec2c-bs2"),
    "nec42": str(BIN / "momwire-nec42-bs2"),
    "nec5": str(BIN / "momwire-nec5-bs2"),
}
LICENSED = {
    "nec42": os.path.expanduser("~/antennas/nec42-build/nec42cl"),
    "nec5": os.path.expanduser("~/bin/nec5-licensed"),
}
SOMM = ("finite", 13.0, 0.005)
# Cells whose |dZ|/|Z| is above this are "disagree": a NEC printout carries
# Z to five or six figures, so two runs of the same mesh on the same solver
# sit within ~1e-5; a station deck adds its pinned knots' bound.
AGREE = 1e-4
FIELD_MAX = 20
TIMEOUT = 600.0

# --------------------------------------------------------------------------
# Measurement helpers
# --------------------------------------------------------------------------

_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eEdD][+-]?\d+)?$")


def widths(text: str) -> dict:
    """The widest numeric field and the longest card of a deck (comments
    and the SimNEC daemon's directives aside)."""
    wmax, lmax, wide, cards = 0, 0, [], 0
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s[:2] in ("CM", "CE"):
            continue
        toks = s.split()
        if not re.fullmatch(r"[A-Z][A-Z0-9]", toks[0]):
            continue
        cards += 1
        lmax = max(lmax, len(s))
        for t in toks[1:]:
            if _NUM.match(t):
                if len(t) > wmax:
                    wmax = len(t)
                if len(t) > FIELD_MAX and len(wide) < 3:
                    wide.append(t)
    return {"max_field": wmax, "max_card": lmax, "over20": wide, "cards": cards}


def order(text: str) -> str:
    """The card mnemonics in order, runs collapsed (``GW*4 GE LD*2 ...``)."""
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s[:2] in ("CM", "CE"):
            continue
        m = s.split()[0]
        if not re.fullmatch(r"[A-Z][A-Z0-9]", m):
            continue
        if out and out[-1][0] == m:
            out[-1][1] += 1
        else:
            out.append([m, 1])
    return " ".join(m if n == 1 else f"{m}*{n}" for m, n in out)


def zs(rows_text: str, dialect: str, deck: str) -> list[complex]:
    """The impedance per source row of a printout, as AK's engines read it
    (a NEC-2 gyrator phantom's row read as the antenna behind it)."""
    if dialect == "nec5":
        rows = e5.NEC5Engine._parse_input_parameters(rows_text)[0]
        return [z for _, _, z in rows]
    rows = e2.NEC2Engine._parse_input_parameters(rows_text)[0]
    ph = e2._gyrator_phantoms(deck)
    out = []
    for tag, seg, z in rows:
        b = ph.get((tag, seg))
        out.append(z if b is None or z == 0 else 1.0 / (b * b * z))
    return out


def run(exe: str, dialect: str, deck: str) -> dict:
    """One deck through one binary, in a fresh temp dir with a short name
    (the engines' own `run_deck`)."""
    t0 = time.perf_counter()
    try:
        if dialect == "nec5":
            text = e5.run_deck(exe, deck, timeout=TIMEOUT)
        elif dialect == "nec42":
            text = e42.run_deck(exe, deck, timeout=TIMEOUT)
        else:
            text = e2.run_deck(exe, deck, timeout=TIMEOUT)
    except Exception as exc:  # noqa: BLE001 — a failed run is a recorded cell
        return {"accepted": False, "reason": f"{type(exc).__name__}: {exc}"[:400]}
    dt = time.perf_counter() - t0
    try:
        z = zs(text, dialect, deck)
    except Exception as exc:  # noqa: BLE001 — no AIP block is a refusal
        reason = next(
            (
                ln.strip()
                for ln in text.splitlines()
                if "ERROR" in ln.upper() or "REFUS" in ln.upper()
            ),
            f"{type(exc).__name__}: {exc}",
        )
        return {"accepted": False, "reason": reason[:400], "s": round(dt, 2)}
    return {"accepted": True, "z": [[c.real, c.imag] for c in z], "s": round(dt, 2)}


def engine_answer(builder_factory, ground, dialect: str, exe: str) -> dict:
    """AK's answer for the design on the engine route through `exe`, and the
    decks that engine wrote (what Files > Deck shows)."""
    cls = {"nec2": e2.NEC2Engine, "nec42": e42.NEC42Engine, "nec5": e5.NEC5Engine}[
        dialect
    ]
    kw = {"nec2": "nec2_exe", "nec42": "nec42_exe", "nec5": "nec5_exe"}[dialect]
    t0 = time.perf_counter()
    try:
        eng = cls(builder_factory(), ground=ground, **{kw: exe})
        z = [complex(v) for v in eng.impedance()]
    except Exception as exc:  # noqa: BLE001 — a refusal is a recorded cell
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"[:400]}
    decks = [r["deck"] for r in getattr(eng, "io_runs", [])]
    w = [widths(d) for d in decks]
    return {
        "ok": True,
        "z": [[c.real, c.imag] for c in z],
        "route": "reducer" if getattr(eng, "_use_reducer", False) else "single",
        "n_decks": len(decks),
        "deck_max_field": max((x["max_field"] for x in w), default=0),
        "deck_max_card": max((x["max_card"] for x in w), default=0),
        "deck_order": order(decks[0]) if decks else "",
        "s": round(time.perf_counter() - t0, 2),
    }


def rel(a, b) -> float | None:
    if not a or not b or len(a) != len(b):
        return None
    za = [complex(*x) for x in a]
    zb = [complex(*x) for x in b]
    return max(abs(x - y) / abs(y) for x, y in zip(za, zb, strict=True))


# --------------------------------------------------------------------------
# Shapes
# --------------------------------------------------------------------------

F = 14.2
HALF = 299.792458 / F / 4 * 0.96  # a resonant-ish half-length


def _builder(wires, network=None, freq=F):
    class B(AntennaBuilder):
        default_params = MappingProxyType({"freq": freq})

        def build_wires(self):
            return list(wires)

        def build_network(self):
            return network

    b = B()
    b.freq = freq
    return b


def _dipole(name="feed", n=21, ex=None, z=10.0, spec=None):
    return Wire((0, -HALF, z), (0, HALF, z), n, ex=ex, name=name, spec=spec)


def _net(branches, sources, virtual=("rig",), real=("feed",)):
    ports = {p: PortOnWire(p) for p in real}
    ports.update({p: PortVirtual(p) for p in virtual})
    return Network(ports=ports, branches=branches, sources=sources)


def invented():
    """Invented network shapes, each a factory -> builder, and its ground."""
    out = {}
    out["inv.plain_dipole"] = (lambda: _builder([_dipole(ex=1 + 0j)]), SOMM)
    out["inv.tl_fed_dipole"] = (
        lambda: _builder(
            [_dipole()],
            _net(
                [TL(a="rig", b="feed", z0=50.0, length=3.0)],
                [Driven(port="rig", voltage=1 + 0j)],
            ),
        ),
        SOMM,
    )
    out["inv.stub_at_feed"] = (
        # A shorted 600-ohm stub hung across the feed: a TL to a virtual node
        # shorted by a Shunt of ~0 ohms.
        lambda: _builder(
            [_dipole()],
            _net(
                [
                    TL(a="feed", b="far", z0=600.0, length=1.7),
                    Shunt(port="far", l=0.0),
                ],
                [Driven(port="feed", voltage=1 + 0j)],
                virtual=("far",),
            ),
        ),
        SOMM,
    )
    out["inv.parallel_load"] = (
        lambda: _builder(
            [_dipole(name="d"), Wire((0, HALF, 10), (0, HALF + 2, 10), 5, name="tip")],
            Network(
                ports={"d": PortOnWire("d"), "tip": PortOnWire("tip")},
                branches=[Load(port="tip", r=5.0, l=2e-6, c=3.3e-11, parallel=True)],
                sources=[Driven(port="d", voltage=1 + 0j)],
            ),
        ),
        SOMM,
    )
    out["inv.series_c_feed"] = (
        # AK#2402's shape: a series capacitor at the source.
        lambda: _builder(
            [_dipole()],
            Network(
                ports={"feed": PortOnWire("feed")},
                branches=[Load(port="feed", c=5.310000009139948e-11)],
                sources=[Driven(port="feed", voltage=1 + 0j)],
            ),
        ),
        SOMM,
    )
    out["inv.virtual_feed_tl_stub"] = (
        # The 12-02 shape in AK's own terms: a virtual generator node, 3 m of
        # 50-ohm line to the dipole, a shorted 600-ohm stub at the feed.
        lambda: _builder(
            [_dipole()],
            _net(
                [
                    TL(a="rig", b="feed", z0=50.0, length=3.0),
                    TL(a="feed", b="far", z0=600.0, length=1.7),
                    Shunt(port="far", l=0.0),
                ],
                [Driven(port="rig", voltage=1 + 0j)],
                virtual=("rig", "far"),
            ),
        ),
        ("mininec", 13.0, 0.005),
    )
    out["inv.l_tuner"] = (
        lambda: _builder(
            [_dipole(n=21)],
            _tuned(l_network_tuner(series_l_uH=1.2, shunt_c_pF=150.0)),
        ),
        SOMM,
    )
    out["inv.t_tuner"] = (
        lambda: _builder(
            [_dipole(n=21)],
            _tuned(t_network_tuner(c1_pF=200.0, c2_pF=250.0, l_uH=1.5)),
        ),
        SOMM,
    )
    out["inv.buried_radial_vertical"] = (
        lambda: _builder(
            [
                Wire((0, 0, 0.0), (0, 0, 5.0), 11, ex=1 + 0j, name="v"),
                *[
                    Wire(
                        (0, 0, 0.0),
                        (
                            5.0 * math.cos(k * math.pi / 2),
                            5.0 * math.sin(k * math.pi / 2),
                            -0.1,
                        ),
                        9,
                    )
                    for k in range(4)
                ],
            ]
        ),
        SOMM,
    )
    out["inv.jacketed_dipole"] = (
        lambda: _builder([_dipole(ex=1 + 0j, spec=wire_from_catalog("12-awg-pvc"))]),
        SOMM,
    )
    out["inv.multi_feed"] = (
        lambda: _builder(
            [
                Wire((0, -HALF, 10), (0, HALF, 10), 21, ex=1 + 0j),
                Wire((5, -HALF, 10), (5, HALF, 10), 21, ex=0 - 1j),
            ]
        ),
        SOMM,
    )
    out["inv.current_source"] = (
        lambda: _builder(
            [_dipole()],
            Network(
                ports={"feed": PortOnWire("feed")},
                branches=[],
                sources=[DrivenCurrent(port="feed", current=1 + 0j)],
            ),
        ),
        SOMM,
    )
    return out


def _tuned(box):
    from antennaknobs.network import Instance

    return Network(
        ports={"feed": PortOnWire("feed"), "rig": PortVirtual("rig")},
        branches=[Instance("match", box, rig="rig", out="feed")],
        sources=[Driven(port="rig", voltage=1 + 0j)],
    )


def ez_shapes():
    """Invented `.ez` models (this repo's own test writer) and the seven
    EZNEC-written fixtures (MIT, tests/fixtures/ez_lonney9_1958)."""
    vwire = (100.0, 100.0, 100.0, 100.0, 100.0, 101.0, 0.001, 2)
    nec5 = engine_block(8, "Ext NEC-5")
    raw = {}
    raw["ez.vfeed_tl_stub_mininec"] = ez_file(
        [*DIPOLE, vwire],
        sources=((2, 25.0, 1.0, 0.0, "V"),),
        lines=(
            (2, 25.0, 1, 50.0, 50.0, 3.0, 1.0),
            (1, 50.0, -1, 0.0, 600.0, 1.7, 1.0),
        ),
        blocks=[virtual_block([1, 2], 2), nec5],
        counts=(0, 0, 0, 2),
        ground="R",
        analysis="M",
    )
    raw["ez.series_c_feed"] = ez_file(
        DIPOLE,
        loads=({"wire": 1, "pct": 50.0, "rlc": ("S", 0.0, 0.0, 5.31e-11, 0.0)},),
        load_type="R",
        blocks=[nec5],
    )
    raw["ez.parallel_load"] = ez_file(
        DIPOLE,
        loads=({"wire": 1, "pct": 75.0, "z": (5.0, 300.0), "conn": "P"},),
        blocks=[nec5],
    )
    raw["ez.vfeed_lnet"] = ez_file(
        [*DIPOLE, vwire],
        sources=((2, 25.0, 1.0, 0.0, "V"),),
        blocks=[
            lnet_block([((2, 25.0), (1, 50.0), 0 + 30j, 0 - 200j)]),
            virtual_block([1, 2], 2),
        ],
        counts=(0, 0, 1, 2),
    )
    fx = ROOT / "tests" / "fixtures" / "ez_lonney9_1958"
    for p in sorted(fx.glob("*.ez")):
        raw[f"ezfx.{p.stem}"] = p.read_bytes()
    return raw


# --------------------------------------------------------------------------
# Cells
# --------------------------------------------------------------------------


def write_cells(factory, ground, name):
    """{writer: {"text" | "refused"}} for one builder."""
    cells = {}

    def attempt(key, fn):
        try:
            cells[key] = {"text": fn()}
        except Exception as exc:  # noqa: BLE001 — a refusal is a recorded cell
            cells[key] = {"refused": f"{type(exc).__name__}: {exc}"[:600]}

    g2 = ground
    attempt("nec2", lambda: export_nec(factory(), ground=g2, include_rp=False))
    attempt(
        "nec42",
        lambda: export_nec(factory(), ground=g2, include_rp=False, dialect="nec42"),
    )
    g5 = None if ground in (None, "free") else ground
    attempt(
        "nec5",
        lambda: export_nec5(
            factory(), ground=g5, design=name, rung="default", ground_name="g"
        ),
    )
    attempt(
        "nec5-net",
        lambda: export_nec5(
            factory(),
            ground=g5,
            design=name,
            rung="default",
            ground_name="g",
            networks=True,
        ),
    )
    attempt("ssn", lambda: export_ssn(factory(), ground=g2))
    return cells


DIALECT_OF = {"nec2": "nec2", "nec42": "nec42", "nec5": "nec5", "nec5-net": "nec5"}


def measure_shape(name, factory, ground, *, solve: bool, licensed: bool, ez=None):
    rec = {"shape": name, "ground": repr(ground), "cells": {}, "engine": {}}
    try:
        b = factory()
        net = b.build_network()
        rec["reducer"] = bool(net is not None and _network_needs_reducer(net))
    except Exception as exc:  # noqa: BLE001
        rec["error"] = f"{type(exc).__name__}: {exc}"[:400]
        return rec
    cells = write_cells(factory, ground, name)
    if ez is not None:
        for reading, text in ez.items():
            cells[f"ez-{reading}"] = text
            if "text" in text:
                # The listing carries no XQ / RP, so no engine runs it as
                # written. "+xq" is the same text with an XQ 0 before EN:
                # what ELSE an engine would make of it.
                lines = text["text"].rstrip("\n").split("\n")
                assert lines[-1] == "EN", lines[-1]
                xq = "\n".join([*lines[:-1], "XQ 0", "EN"]) + "\n"
                cells[f"ez-{reading}+xq"] = {"text": xq}
    for key, c in cells.items():
        out = {}
        if "refused" in c:
            out["writes"] = False
            out["reason"] = c["refused"]
        else:
            out["writes"] = True
            out.update(widths(c["text"]))
            out["order"] = order(c["text"])
        rec["cells"][key] = out
    if not solve:
        return rec
    # Comparators: AK's engine route through each launcher.
    for dialect in ("nec2", "nec42", "nec5"):
        g = (
            ground
            if dialect != "nec5"
            else (None if ground in (None, "free") else ground)
        )
        rec["engine"][dialect] = engine_answer(factory, g, dialect, LAUNCHER[dialect])
        if licensed and dialect in LICENSED:
            rec["engine"][dialect + "-licensed"] = engine_answer(
                factory, g, dialect, LICENSED[dialect]
            )
    for key, c in cells.items():
        if "text" not in c:
            continue
        dialect = {"ez-nec2": "nec2", "ez-nec4": "nec42", "ez-nec5": "nec5"}.get(
            key.removesuffix("+xq")
        ) or DIALECT_OF.get(key)
        if dialect is None:
            continue
        r = run(LAUNCHER[dialect], dialect, c["text"])
        ref = rec["engine"].get(dialect, {})
        r["rel_vs_ak"] = rel(r.get("z"), ref.get("z")) if r.get("accepted") else None
        rec["cells"][key]["launcher"] = r
        if licensed and dialect in LICENSED:
            lr = run(LICENSED[dialect], dialect, c["text"])
            lref = rec["engine"].get(dialect + "-licensed", {})
            lr["rel_vs_ak"] = (
                rel(lr.get("z"), lref.get("z")) if lr.get("accepted") else None
            )
            rec["cells"][key]["licensed"] = lr
    return rec


def catalog_sample(designs, segments):
    """The catalog designs solved: every one at or under SOLVE_SEGMENTS
    segments (as the NEC-5 writer meshes it). Every design is WRITTEN."""
    return {d for d in designs if 0 < segments.get(d, -1) <= SOLVE_SEGMENTS}


SOLVE_SEGMENTS = 800


def _segments(b) -> int:
    """Segments as the NEC-5 writer meshes the design (its GW cards)."""
    try:
        text = e5.NEC5Engine(b, ground=None, require_exe=False).deck([b.freq])
    except Exception:  # noqa: BLE001 — NEC-5 refuses it: count PyNEC's mesh
        try:
            from antennaknobs.engines.pynec import PyNECEngine

            return sum(int(t[2]) for t in PyNECEngine(b, ground=None).tups)
        except Exception:  # noqa: BLE001
            return -1
    return sum(int(ln.split()[2]) for ln in text.splitlines() if ln.startswith("GW "))


class _Timeout(Exception):
    pass


def _alarm(_s, _f):
    raise _Timeout()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default=None)
    ap.add_argument("--licensed", action="store_true")
    ap.add_argument("--no-solve", action="store_true")
    a = ap.parse_args(argv)

    os.environ.setdefault(
        "MOMWIRE_PORTAL_RUNTIME_DIR", tempfile.mkdtemp(prefix="mwrt-", dir="/tmp")
    )
    print("runtime dir", os.environ["MOMWIRE_PORTAL_RUNTIME_DIR"], flush=True)
    results = []
    designs = list_builtin_designs()
    jobs, segs = [], {}
    for d in designs:
        cls = importlib.import_module(f"antennaknobs.designs.{d}").Builder
        segs[d] = _segments(cls())
        jobs.append((f"cat.{d}", cls, SOMM, None))
    sample = catalog_sample(designs, segs)
    for k, (fac, g) in invented().items():
        jobs.append((k, fac, g, None))
    from antennaknobs.ez_import import read_ez

    for k, raw in ez_shapes().items():
        texts = {}
        for reading in ("nec2", "nec4", "nec5"):
            try:
                texts[reading] = {
                    "text": read_ez(raw, name=f"{k}.ez", reading=reading).nec_text
                }
            except Exception as exc:  # noqa: BLE001
                texts[reading] = {"refused": f"{type(exc).__name__}: {exc}"[:600]}
        try:
            cls = builder_from_text(f"{k}.ez", raw.decode("latin-1"))
            g = cls.file_ground
            fac = cls
        except Exception as exc:  # noqa: BLE001
            results.append({"shape": k, "error": f"open: {exc}"[:400]})
            continue
        jobs.append((k, fac, g, texts))

    for name, fac, ground, ez in jobs:
        if a.only and a.only not in name:
            continue
        try:
            nseg = _segments(fac())
        except Exception:  # noqa: BLE001
            nseg = -1
        is_cat = name.startswith("cat.")
        solve = (
            (not a.no_solve)
            and 0 < nseg <= SOLVE_SEGMENTS
            and (not is_cat or name[4:] in sample)
        )
        t0 = time.perf_counter()
        signal.signal(signal.SIGALRM, _alarm)
        signal.alarm(3600)
        try:
            rec = measure_shape(
                name, fac, ground, solve=solve, licensed=a.licensed, ez=ez
            )
        except _Timeout:
            rec = {"shape": name, "error": "timed out (3600 s)"}
        except Exception as exc:  # noqa: BLE001
            rec = {"shape": name, "error": traceback.format_exc()[-600:]}
            del exc
        finally:
            signal.alarm(0)
        rec["solved"] = solve
        rec["segments"] = nseg
        rec["s"] = round(time.perf_counter() - t0, 1)
        results.append(rec)
        print(
            f"{name:45s} seg={nseg:5d} solve={solve!s:5s} {rec['s']:7.1f}s", flush=True
        )
        Path(a.out).write_text(json.dumps(results, indent=1))
    Path(a.out).write_text(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
