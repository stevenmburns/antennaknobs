"""AK#1900: NEC-2 and NEC-4.2 misread a mesh step near the source, and say so.

The advisory (`source_step`) on every engine and deck of those two dialects:
PyNEC, the NEC-2 and NEC-4.2 console engines, `antennaknobs export` (stderr and
the deck's own CM lines) and the app's downloads. Nothing is re-meshed: every
card of a deck is the one it had. The bars are the measured 4 % of R of
`scratch/1900-stepped-mesh/`, checked here against a solve.

test_source_step_1231.py holds the PyNEC routes (EX, port, line).
"""

from __future__ import annotations

import sys

import pytest

from antennaknobs.builder import AntennaBuilder
from antennaknobs.cli import cli, get_builder
from antennaknobs.engines import MomwireEngine
from antennaknobs.engines.nec2 import NEC2Engine
from antennaknobs.engines.nec42 import NEC42Engine
from antennaknobs.engines.pynec import PyNECEngine
from antennaknobs.nec_export import export_nec
from antennaknobs.nec_import import parse_nec
from antennaknobs.source_step import (
    LONG_SOURCE_BAR,
    SOURCE_STEP_BARS,
    SOURCE_STEP_CATEGORY,
    misread_steps,
    source_step_note,
)
from antennaknobs.wire_catalog import Wire

BURIED = "specialty.buried_dipole"  # the issue's design, 2.4:1
EVEN = "dipoles.invvee"
ARM = 0.25  # m, the arm segments' length
SOIL = ("finite", 13.0, 0.005)


def _wires(left, right, *, gap_segs=1, n=8):
    """A straight wire fed in the middle of its gap. The gap's segments are
    1 m / 4 long; the arms' are `left` and `right` times that."""
    half = ARM * gap_segs / 2
    return [
        Wire((0.0, -half - n * left * ARM, 0.0), (0.0, -half, 0.0), n),
        Wire((0.0, -half, 0.0), (0.0, half, 0.0), gap_segs, 1 + 0j),
        Wire((0.0, half, 0.0), (0.0, half + n * right * ARM, 0.0), n),
    ]


def _note(left, right, gap_segs=1):
    source = [(2, (gap_segs + 1) // 2)]
    return source_step_note(_wires(left, right, gap_segs=gap_segs), source, "NEC-2")


def _notes(engine):
    return [a for a in engine.advisories if a["category"] == SOURCE_STEP_CATEGORY]


def _comments(deck):
    return " ".join(ln[3:] for ln in deck.splitlines() if ln.startswith("CM "))


def _cards(deck):
    return [ln for ln in deck.splitlines() if not ln.startswith("CM")]


# ── the rule ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("away", [0, 1, 2])
def test_each_distance_has_its_own_bar(away):
    bar, gap_segs = SOURCE_STEP_BARS[away], 2 * away + 1
    assert _note(bar, bar, gap_segs) is None
    note = _note(1.02 * bar, 1.02 * bar, gap_segs)
    assert f"{1.02 * bar:.1f}:1" in note["text"]
    # A side that does not step halves what the source sees.
    assert _note(1.02 * bar, 1.0, gap_segs) is None
    assert _note(2.04 * bar - 1, 1.0, gap_segs) is not None


def test_a_long_source_reads_high_and_only_with_both_sides_short():
    r = 0.98 * LONG_SOURCE_BAR
    text = _note(r, r)["text"]
    assert "too high" in text and "give wire 2 more segments" in text
    assert _note(1.02 * LONG_SOURCE_BAR, 1.02 * LONG_SOURCE_BAR) is None
    assert _note(0.05, 1.0) is None


def test_the_note_names_the_wires_the_ratio_the_engine_and_the_remedy():
    text = source_step_note(_wires(3.0, 3.0), [(2, 1)], "NEC-4.2")["text"]
    assert "on wire 2, is 250 mm long" in text
    assert "on wires 1 and 3, are 750 mm, a 3.0:1 step" in text
    assert "NEC-4.2 reads the input resistance too low" in text
    assert "give wires 1 and 3 more segments" in text
    # Evening out is not a sure cure (15 of 26 catalog designs), so the note
    # names the engines that need none and asks for a check.
    assert "Solve it on one of those, or" in text and "answer settles" in text
    assert "Nothing was refused or remeshed" in text
    # Only the side that steps is asked for more.
    assert "give wire 1 more segments" in _note(4.0, 1.0)["text"]


def test_every_source_past_the_bar_is_named_the_worst_first():
    a = _wires(3.0, 3.0)
    b = [
        Wire((5.0, *w.p0[1:]), (5.0, *w.p1[1:]), w.n_seg, w.ex)
        for w in _wires(4.0, 4.0)
    ]
    assert [s.source for s in misread_steps([*a, *b], [(2, 1), (5, 1)])] == [
        (5, 1),
        (2, 1),
    ]
    text = source_step_note([*a, *b], [(2, 1), (5, 1)], "NEC-2")["text"]
    assert "on wire 5, is" in text and "The same goes for the source on wire 2." in text


@pytest.mark.parametrize(
    ("left", "right", "gap_segs", "low"),
    [
        (2.1, 2.1, 1, True),
        (3.2, 1.0, 1, True),
        (5.6, 5.6, 3, True),
        (0.2, 0.2, 1, False),
    ],
)
def test_past_the_bar_nec2_is_off_by_what_the_note_says(left, right, gap_segs, low):
    """ "about 4 % or more", against momwire bs2 on the same wires, beyond what
    the two differ by with no step. The arms are as long in each case."""
    pytest.importorskip("PyNEC")

    def off(left, right):
        gap = 0.25 / (1 if gap_segs == 1 else 5)
        half = gap * gap_segs / 2

        class D(AntennaBuilder):
            default_params = {"freq": 14.2, "design_freq": 14.2}

            def build_wires(self):
                out = [Wire((0, -half, 0), (0, half, 0), gap_segs, 1 + 0j)]
                for sign, r in ((-1, left), (1, right)):
                    # Four segments at the stepped length when it is short,
                    # the whole arm when it is long.
                    y = half + 4 * r * gap if r < 1 else 5.07
                    n = 4 if r < 1 else round((5.07 - half) / (r * gap))
                    out.append(Wire((0, sign * half, 0), (0, sign * y, 0), n))
                    if r < 1:
                        n = round((5.07 - y) / gap)
                        out.append(Wire((0, sign * y, 0), (0, sign * 5.07, 0), n))
                return out

        b = D()
        nec = PyNECEngine(b, ground="free")
        r_nec = complex(nec.impedance()[0]).real
        r_mw = complex(MomwireEngine(b, ground="free").impedance()[0]).real
        return r_nec / r_mw - 1, _notes(nec)

    even, none = off(1.0, 1.0)
    stepped, notes = off(left, right)
    assert none == [] and len(notes) == 1
    assert ("resistance too low" in notes[0]["text"]) is low
    assert (even - stepped if low else stepped - even) > 0.03


# ── the engines ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("make", "design", "ground", "name"),
    [
        (lambda b, g: NEC2Engine(b, ground=g, nec2_exe=sys.executable),
         "dipoles.pota_invvee", SOIL, "NEC-2"),
        (lambda b, g: NEC42Engine(b, ground=g, nec42_exe=sys.executable),
         BURIED, SOIL, "NEC-4.2"),
        # A network on the multiport-Y route: every port is a source.
        (lambda b, g: NEC2Engine(b, ground=g, nec2_exe=sys.executable),
         "multiband.hexbeam_5band", "free", "NEC-2"),
    ],
)  # fmt: skip
def test_the_console_engines_note_it(make, design, ground, name):
    (note,) = _notes(make(get_builder(design)(), ground))
    assert f"{name} reads the input resistance too low" in note["text"]


def test_an_even_mesh_draws_nothing():
    b = get_builder(EVEN)()
    assert _notes(NEC2Engine(b, ground="free", nec2_exe=sys.executable)) == []
    assert _notes(NEC42Engine(b, ground="free", nec42_exe=sys.executable)) == []


# ── the decks ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("dialect", "design", "name"),
    [("nec2", "dipoles.pota_invvee", "NEC-2"), ("nec4", BURIED, "NEC-4.2")],
)
def test_export_says_it_on_stderr_and_in_the_deck(
    dialect, design, name, tmp_path, capsys
):
    out = tmp_path / "d.nec"
    cli(["export", "--builder", design, "--dialect", dialect, "--out", str(out)])
    err = capsys.readouterr().err
    assert err.count("advisory:") == 1
    said = err.split("advisory: ")[1].strip()
    assert f"{name} reads the input resistance too low" in said
    assert said in _comments(out.read_text())


@pytest.mark.parametrize(
    ("dialect", "design"),
    [
        ("nec2", "dipoles.pota_invvee"),
        ("nec42", BURIED),
        ("nec2", "multiband.hexbeam_5band"),
    ],
)
def test_the_note_moves_no_card_and_reads_back(dialect, design):
    """Never a re-mesh of the export (Steve, 2026-12-18)."""
    b = get_builder(design)()
    kw = dict(dialect=dialect, ground=SOIL, networks=True)
    plain, noted = export_nec(b, **kw), export_nec(b, mesh_note=True, **kw)
    assert _cards(noted) == _cards(plain)
    assert "Advisory" in _comments(noted) and "Advisory" not in _comments(plain)
    assert all(len(ln) <= 80 for ln in noted.splitlines() if "CM" in ln[:2])
    assert parse_nec(noted).dialect == parse_nec(plain).dialect


def test_an_even_deck_is_unchanged():
    b = get_builder(EVEN)()
    assert export_nec(b, mesh_note=True) == export_nec(b)


@pytest.mark.parametrize(("dialect", "name"), [("nec2", "NEC-2"), ("nec4", "NEC-4.2")])
def test_the_apps_download_carries_it(dialect, name):
    from fastapi.testclient import TestClient

    from antennaknobs.web import server

    r = TestClient(server.app).post(
        "/export_nec", json={"geometry": "dipoles.pota_invvee", "dialect": dialect}
    )
    assert r.status_code == 200, r.text
    assert f"{name} reads the input resistance too low" in _comments(r.text)
