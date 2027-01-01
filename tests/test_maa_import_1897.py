"""MMANA-GAL ``.maa`` models open like decks (AK#1897).

Every fixture here is written for this module -- synthetic, minimal models in
MMANA's layout -- and none is a copy of a third-party file. The corpus
(`test_maa_corpus_1897.py`) is where real files are read, from a local
checkout, never vendored.

What the module pins, by layer:

* the reader: positional blocks under any header spelling, cp1251 bytes, CRLF,
  a missing final newline, the Cyrillic centre letter, phase BEFORE volts on
  a source line, load lines by type, the Use-loads switch;
* the mesh rule (`maa_import._auto_mesh`): MMANA's -1 / -2 / -3 / 0 expanded
  from the file's own DM1, DM2, SC, EC, never left as one segment per wire;
* positions: pulses become ports at segment ends, exact on a manual count,
  a centre that is not on the mesh is CUT, never snapped;
* the refusals, each by name;
* the ground and material lines, and the design the file becomes;
* the physics that MMANA's oracle sitting measured and a solve here can
  re-measure: a load on the feed pulse is in series with the source, and
  MMANA's real ground is perfect ground for the impedance.
"""

from __future__ import annotations

import cmath
import math
from itertools import pairwise

import pytest

from antennaknobs import maa_import
from antennaknobs.builder import C_LIGHT_MHZ_M
from antennaknobs.cli import get_builder, make_engine_factory
from antennaknobs.engines import MomwireEngine
from antennaknobs.file_designs import builder_from_text
from antennaknobs.maa_import import MAA_DEFAULT_SOIL, decode_maa, read_maa
from antennaknobs.nec_import import GeometryLimits
from antennaknobs.network import PortAtVertex


def maa(
    wires,
    sources=("w1c,\t0.0,\t1.0",),
    loads=(),
    *,
    title="test dipole",
    freq="14.05",
    loads_on=1,
    seg="400,\t40,\t2.0,\t1",
    ground="0,\t0.0,\t0,\t50.0,\t120,\t60,\t0",
    count=None,
    tail="",
    headers=("***Wires***", "***Source***", "***Load***", "***Segmentation***"),
    gh="***G/H/M/R/AzEl/X***",
    eol="\n",
):
    """An MMANA-GAL model in its own layout, from its parts."""
    lines = [title, "*", freq, headers[0], count or str(len(wires)), *wires]
    lines += [headers[1], f"{len(sources)},\t1", *sources]
    lines += [headers[2], f"{len(loads)},\t{loads_on}", *loads]
    lines += [headers[3], seg, gh, ground]
    text = eol.join(lines) + eol
    return text + tail


# A 20 m dipole, 10.34 m long, 1 mm radius, on the y axis at z = 0.
DIPOLE_WIRE = "0.0,\t-5.17,\t0.0,\t0.0,\t5.17,\t0.0,\t0.001,\t-1"
DIPOLE = maa([DIPOLE_WIRE])


def _z(cls) -> complex:
    return complex(MomwireEngine(cls(), ground=cls.file_ground).impedance()[0])


def _knot_feeds(deck):
    """Each feed's place along the deck, as a point."""
    out = []
    for f in deck.feeds:
        w = deck.wires[f.wire]
        k = f.seg - 1 if f.edge == 1 else f.seg
        t = k / w.n_seg
        out.append(tuple(a + (b - a) * t for a, b in zip(w.p1, w.p2, strict=True)))
    return out


# --- the reader -------------------------------------------------------------


def test_a_dipole_reads_as_an_mmana_deck():
    imp = read_maa(DIPOLE, name="dp.maa")
    d = imp.deck
    assert imp.freq_mhz == 14.05 and imp.ref_z == 50.0
    assert d.dialect == "maa" and not d.extended_kernel_by_dialect
    # Sources sit at a segment END (a pulse), the centre of the wire.
    assert all(f.edge in (1, 2) for f in d.feeds)
    assert _knot_feeds(d) == [pytest.approx((0.0, 0.0, 0.0), abs=1e-12)]
    assert imp.notes[0].startswith("Read as MMANA-GAL (MININEC)")
    assert "(400, 40, 2, 1)" in imp.notes[1]


@pytest.mark.parametrize(
    "headers",
    [
        ("* Провода *", "*** Источ. ***", "*** Нагрузка ***", "*** Автосегм ***"),
        ("***Wires***", "*** Source ***", "***   Load   ***", "**Segmentation**"),
    ],
)
def test_blocks_are_found_by_position_not_by_header_text(headers):
    text = maa([DIPOLE_WIRE], headers=headers, gh="*GH/??/R/AzEl/X*")
    assert read_maa(text).deck.wires == read_maa(DIPOLE).deck.wires


def test_cp1251_crlf_no_final_newline_and_the_cyrillic_centre_letter():
    """MMANA's own library spells a centre ``w1с`` with a Cyrillic с (oracle
    sitting E12: accepted and applied). The bytes are cp1251 and CRLF."""
    text = maa(
        [DIPOLE_WIRE],
        sources=("w1с,\t0.0,\t1.0",),
        title="Диполь 20 м",
        headers=(
            "* Провода *",
            "*** Источ. ***",
            "*** Нагрузка ***",
            "*** Автосегм ***",
        ),
        eol="\r\n",
    ).rstrip("\r\n")
    raw = text.encode("cp1251")
    decoded = decode_maa(raw)
    assert "Диполь" in decoded
    imp = read_maa(decoded)
    assert _knot_feeds(imp.deck) == _knot_feeds(read_maa(DIPOLE).deck)
    assert imp.title == "Диполь 20 м"


def test_the_source_line_is_phase_then_volts():
    """``POS, PHASE, VOLTAGE`` -- the reverse of MMANA's GUI columns."""
    imp = read_maa(maa([DIPOLE_WIRE], sources=("w1c,\t90.0,\t2.0",)))
    v = imp.deck.feeds[0].voltage
    assert v == pytest.approx(cmath.rect(2.0, math.pi / 2))


def test_a_model_with_no_title_line_still_reads():
    text = DIPOLE.split("\n", 1)[1]  # starts at the bare '*'
    assert read_maa(text).title == ""


def test_the_comment_and_trailing_tabs_are_read_past():
    text = maa(
        [DIPOLE_WIRE + "\t\t"],
        tail="###Comment###\nanything at all\n*** even this ***\n",
    )
    assert read_maa(text).deck.wires == read_maa(DIPOLE).deck.wires


# --- the mesh -----------------------------------------------------------------


def _f(dm1=400, dm2=40, sc=2.0, ec=1):
    return maa_import._MaaFile(
        "", 14.05, (), (), (), True, dm1, dm2, sc, ec, 0, 0.0, 0, 50.0, ()
    )


def test_tapered_auto_mesh_follows_the_files_own_parameters():
    """Dan's point (AC6LA, QRZ): MMANA's -1 is NOT one segment per wire. The
    ends start at lambda/(DM1*EC), grow by SC, and the middle is lambda/DM2."""
    lam = C_LIGHT_MHZ_M / 14.05
    lens = maa_import._auto_mesh(10.34, lam, -1, _f(800, 80, 2.0, 2), 0.001)
    assert len(lens) > 30
    assert sum(lens) == pytest.approx(10.34)
    assert lens[0] == pytest.approx(lam / (800 * 2))
    assert lens[1] == pytest.approx(2 * lens[0])
    assert max(lens) <= lam / 80 * (1 + 1e-12)
    assert lens == lens[::-1]  # symmetric
    # An even count, so the centre is a segment end (a pulse).
    assert len(lens) % 2 == 0


def test_one_sided_and_regular_auto_meshes():
    lam = C_LIGHT_MHZ_M / 14.05
    start = maa_import._auto_mesh(5.0, lam, -2, _f(), 0.001)
    end = maa_import._auto_mesh(5.0, lam, -3, _f(), 0.001)
    assert start[0] == pytest.approx(lam / 400) and start == end[::-1]
    assert end[-1] == pytest.approx(lam / 400)
    reg = maa_import._auto_mesh(5.0, lam, 0, _f(), 0.001)
    assert len(set(round(x, 12) for x in reg)) == 1
    assert reg[0] <= lam / 40 and len(reg) == math.ceil(5.0 / (lam / 40))


def test_no_segment_is_shorter_than_two_radii():
    lam = C_LIGHT_MHZ_M / 14.05
    lens = maa_import._auto_mesh(10.0, lam, -1, _f(6000, 40, 2.0, 16), 0.01)
    assert min(lens) >= 2 * 0.01 * (1 - 1e-12)


def test_a_manual_count_is_kept_or_rounded_up_to_even():
    """A manual SEG is the segment count; an odd one is rounded up to even,
    as MMANA does (the 10-06 sitting: SEG 7 gave 8)."""
    with pytest.raises(ValueError, match="free wire end"):
        # The source must be off the wire's free end.
        read_maa(maa([DIPOLE_WIRE.replace("\t-1", "\t22")], sources=("w1b,\t0,\t1",)))
    for seg, n in ((22, 22), (21, 22)):
        text = maa([DIPOLE_WIRE.replace("\t-1", f"\t{seg}")], sources=("w1b3,\t0,\t1",))
        imp = read_maa(text)
        assert sum(w.n_seg for w in imp.deck.wires) == n
        assert _knot_feeds(imp.deck) == [
            pytest.approx((0.0, -5.17 + 3 * 10.34 / n, 0.0))
        ]


# --- positions ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("pos", "knot"),
    [("w1b2", 2), ("w1e3", 7), ("w1c", 5), ("w1c+1", 6), ("w1c-2", 3), ("w1e1", 9)],
)
def test_pulse_offsets_on_a_manual_wire(pos, knot):
    """Offsets count pulses: ``b`` inward from the start, ``e`` inward from
    the end, ``c`` toward the end when positive (the help's W3C1 / W2C-2 /
    W5E3)."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t10.0,\t0.0,\t0.001,\t10"
    imp = read_maa(maa([wire], sources=(f"{pos},\t0,\t1",)))
    assert _knot_feeds(imp.deck)[0] == pytest.approx((0.0, float(knot), 0.0))


def test_an_odd_manual_count_is_rounded_up_to_even_as_mmana_does():
    """MMANA rounds an odd SEG up to even (the 10-06 sitting: SEG 7 gave 8
    segments), so ``w1c`` is a pulse and nothing is cut."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t10.0,\t0.0,\t0.001,\t5"
    imp = read_maa(maa([wire]))
    assert _knot_feeds(imp.deck)[0] == pytest.approx((0.0, 5.0, 0.0))
    assert sum(w.n_seg for w in imp.deck.wires) == 6
    assert any("wire 1, 5 -> 6" in n for n in imp.notes)
    assert not any(n.startswith("Cut, not snapped") for n in imp.notes)


def test_an_off_mesh_centre_is_cut_not_snapped():
    """A regular (SEG 0) mesh with an odd count has no segment end at its
    centre: 10 m at lambda/40 of 14.05 MHz takes 19. The port goes at the
    exact centre, which cuts the wire there, and the note says so."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t10.0,\t0.0,\t0.001,\t0"
    imp = read_maa(maa([wire]))
    assert _knot_feeds(imp.deck)[0] == pytest.approx((0.0, 5.0, 0.0))
    assert sum(w.n_seg for w in imp.deck.wires) == 20
    assert any(n.startswith("Cut, not snapped: w1c") for n in imp.notes)


# MMANA-GAL's pulse spacings on DP20 (10.34 m, 14.05 MHz, 400/40/2/1, SEG -1),
# as read off its currents CSV, millimetre coordinates (AK#1919): the gaps
# between consecutive pulses from one end to the uniform middle.
DP20_GAPS = (0.054, 0.106, 0.214, 0.427)


def test_mmanas_pulses_on_dp20_are_reproduced():
    """25 pulses, every gap to the millimetre of the CSV, each position the
    importer gives ``w1b<k>``, ``w1e<k>`` and ``w1c<k>``."""

    def at(pos):
        return _knot_feeds(read_maa(maa([DIPOLE_WIRE], sources=(f"{pos},0,1",))).deck)[
            0
        ][1]

    y = [at(f"w1b{k}") for k in range(1, 26)]
    mm = [round(v, 3) for v in y]
    gaps = [round(b - a, 3) for a, b in pairwise(mm)]
    assert tuple(gaps[:4]) == DP20_GAPS and tuple(gaps[:-5:-1]) == DP20_GAPS
    assert len(gaps[4:-4]) == 16
    assert sum(gaps[4:-4]) / 16 == pytest.approx(0.5395, abs=1e-4)
    # The end segment the CSV cannot show (a free end has no pulse): lambda/DM1.
    assert y[0] + 5.17 == pytest.approx(C_LIGHT_MHZ_M / 14.05 / 400)
    for k in range(1, 13):
        assert at(f"w1e{k}") == pytest.approx(-at(f"w1b{k}"), abs=1e-9)
        assert at(f"w1c{k}") == pytest.approx(y[12 + k], abs=1e-9)
        assert at(f"w1c-{k}") == pytest.approx(y[12 - k], abs=1e-9)


def test_the_regular_mesh_of_dp20_is_mmanas_20_segments():
    wire = DIPOLE_WIRE.replace("\t-1", "\t0")
    imp = read_maa(maa([wire], sources=("w1b3,0,1",)))
    assert _knot_feeds(imp.deck)[0][1] == pytest.approx(-5.17 + 3 * 0.517)


@pytest.mark.parametrize(("pos", "z"), [("w1b1", 5.052), ("w1e1", 15.448)])
def test_the_first_pulse_is_lambda_over_dm1_with_ec_2_too(pos, z):
    """A 10.5 m vertical at 7.15 MHz, 800/80/2/2, H = 5: MMANA's pulses run
    from z = 5.052 to 15.448. lambda/(DM1*EC), the help's form, is 5.026."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t0.0,\t10.5,\t0.0008,\t-1"
    imp = read_maa(
        maa(
            [wire],
            sources=(f"{pos},0,1",),
            freq="7.15",
            seg="800,\t80,\t2.0,\t2",
            ground="2,\t5.0,\t0,\t50.0,\t120,\t60,\t0",
        )
    )
    assert round(_knot_feeds(imp.deck)[0][2], 3) == z
    assert any("at MMANA's pulse, so it is cut there" in n for n in imp.notes)


@pytest.mark.parametrize(
    ("kw", "wire", "pos", "why"),
    [
        ({"seg": "400,\t40,\t2.0,\t4"}, {}, "w1b1", "only for EC = 1 and EC = 2"),
        ({"seg": "400,\t40,\t2.0,\t2"}, {}, "w1b2", "only the first pulse"),
        ({"seg": "400,\t40,\t2.0,\t2"}, {}, "w1c1", "only the first pulse"),
        ({"seg": "400,\t40,\t1.6,\t1"}, {}, "w1b1", "DM1 = 10 DM2 and SC = 2"),
        ({"seg": "800,\t40,\t2.0,\t1"}, {}, "w1b1", "DM1 = 10 DM2 and SC = 2"),
        ({}, {"5.17": "1.0"}, "w1c1", "too short for the whole taper"),
        ({}, {"5.17": "5.3"}, "w1c1", "rounds that to a whole even count"),
        ({}, {"\t-1": "\t-2"}, "w1b1", "one-ended taper"),
    ],
)
def test_an_offset_no_readout_determines_is_refused(kw, wire, pos, why):
    w = DIPOLE_WIRE
    for a, b in wire.items():
        w = w.replace(a, b)
    with pytest.raises(ValueError, match=f"line 9: source {pos} .* segmented .*{why}"):
        read_maa(maa([w], sources=(f"{pos},0,1",), **kw))


def test_a_cut_leaves_no_segment_shorter_than_two_radii():
    """The same vertical on 29 mm tube: this mesh's first knot is at two radii
    (29.4 mm), 23 mm short of MMANA's pulse, so it goes and the pulse stays."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t0.0,\t10.5,\t0.0147,\t-1"
    imp = read_maa(
        maa([wire], sources=("w1b1,0,1",), freq="7.15", seg="800,\t80,\t2.0,\t2")
    )
    lam = C_LIGHT_MHZ_M / 7.15
    assert _knot_feeds(imp.deck)[0][2] == pytest.approx(lam / 800)
    shortest = min(math.dist(w.p1, w.p2) / w.n_seg for w in imp.deck.wires)
    assert shortest >= 2 * 0.0147 * (1 - 1e-9)


def test_an_offset_in_the_taper_needs_no_count_of_the_middle():
    """10.6 m: how MMANA rounds the middle is open, the end pulses are not."""
    w = DIPOLE_WIRE.replace("5.17", "5.3")
    imp = read_maa(maa([w], sources=("w1b5,0,1",)))
    lam = C_LIGHT_MHZ_M / 14.05
    assert _knot_feeds(imp.deck)[0][1] == pytest.approx(-5.3 + 16 * lam / 400)


def test_an_offset_off_an_auto_meshed_wire_is_refused():
    with pytest.raises(ValueError, match="off wire 1, which MMANA meshes in 26"):
        read_maa(maa([DIPOLE_WIRE], sources=("w1b30,0,1",)))


def test_a_cut_after_another_position_leaves_it_where_it_was():
    """The source at ``w1e`` is read before the load at ``w1c`` cuts wire 1,
    which shifts every later segment's number."""
    wires = [
        "0.0,\t0.0,\t10.0,\t0.0,\t10.0,\t10.0,\t0.001,\t0",
        "0.0,\t10.0,\t10.0,\t10.0,\t10.0,\t10.0,\t0.001,\t-1",
    ]
    imp = read_maa(maa(wires, sources=("w1e,0,1",), loads=("w1c,\t1,\t5.0,\t0.0",)))
    assert _knot_feeds(imp.deck)[0] == pytest.approx((0.0, 10.0, 10.0))


def test_an_offset_from_the_centre_of_an_odd_manual_wire_counts_on_the_even_mesh():
    """SEG 5 is meshed as 6, so ``w1c1`` is one pulse past the centre: the
    knot at 4/6 of the wire."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t10.0,\t0.0,\t0.001,\t5"
    imp = read_maa(maa([wire], sources=("w1c1,\t0,\t1",)))
    assert _knot_feeds(imp.deck)[0] == pytest.approx((0.0, 40.0 / 6.0, 0.0))


def test_an_offset_from_an_off_mesh_centre_is_refused():
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t10.0,\t0.0,\t0.001,\t0"
    with pytest.raises(ValueError, match="automatically segmented|odd segment count"):
        read_maa(maa([wire], sources=("w1c1,\t0,\t1",)))


def test_a_source_at_a_junction_is_a_series_gap_at_that_wire_end():
    """An inverted L fed where its two wires meet: ``w2b`` is the pulse at
    wire 2's start, which is a junction, so it exists."""
    wires = [
        "0.0,\t0.0,\t10.0,\t0.0,\t-5.0,\t10.0,\t0.001,\t-1",
        "0.0,\t0.0,\t10.0,\t0.0,\t5.0,\t10.0,\t0.001,\t-1",
    ]
    imp = read_maa(maa(wires, sources=("w2b,\t0,\t1",)))
    assert _knot_feeds(imp.deck)[0] == pytest.approx((0.0, 0.0, 10.0))


def test_objects_on_two_wires_at_a_three_wire_junction_get_a_gap_each():
    """A T: a source at wire 1's end and a 50 + j30 load at wire 2's start,
    where a third wire also meets them. Each is a series gap in its own
    wire's branch (momwire#1300, AK#1886), so the deck carries two vertex
    ports. Licensed NEC-5 on the emitted deck (numbers only, 2026-10-25):
    114.42 - 30.599j. This route lands 3.2e-4 away; it sits the same distance
    from momwire's seam on the two-wire version of the model, so the gap is
    the mesh's, not the junction's."""
    wires = [
        "0.0,\t-5.0,\t10.0,\t0.0,\t0.0,\t10.0,\t0.001,\t-1",
        "0.0,\t0.0,\t10.0,\t0.0,\t5.0,\t10.0,\t0.001,\t-1",
        "0.0,\t0.0,\t10.0,\t1.5,\t0.0,\t10.0,\t0.001,\t-1",
    ]
    text = maa(wires, sources=("w1e,\t0,\t1",), loads=("w2b,\t1,\t50.0,\t30.0",))
    ports = read_maa(text).deck.network().ports
    assert ports == {
        "feed": PortAtVertex("feed", end="p1"),
        "load1": PortAtVertex("load1", end="p0"),
    }
    cls = builder_from_text("t.maa", text)
    z = complex(
        make_engine_factory("momwire:razor2p", cls.file_ground)(cls()).impedance()[0]
    )
    nec5 = 114.42 - 30.599j
    assert abs(z - nec5) / abs(nec5) < 5e-4, z


def test_a_source_at_a_free_end_is_refused():
    with pytest.raises(ValueError, match="free wire end.*MININEC has no pulse"):
        read_maa(maa([DIPOLE_WIRE], sources=("w1e,\t0,\t1",)))


def test_a_ground_fed_vertical():
    """A monopole standing on perfect ground, fed at its base: the pulse at a
    z = 0 end exists (the help's rule), and it is a port on the ground."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t0.0,\t5.3,\t0.001,\t-1"
    g1 = "1,\t0.0,\t0,\t50.0,\t120,\t60,\t0"
    imp = read_maa(maa([wire], sources=("w1b,\t0,\t1",), ground=g1))
    assert imp.ground == "pec"
    assert _knot_feeds(imp.deck)[0] == pytest.approx((0.0, 0.0, 0.0))


def test_a_ground_end_lifted_by_the_added_height_is_refused():
    """E2 is open: whether MMANA's z = 0 pulse rule reads z or z + H."""
    wire = "0.0,\t0.0,\t0.0,\t0.0,\t0.0,\t5.3,\t0.001,\t-1"
    g = "1,\t2.0,\t0,\t50.0,\t120,\t60,\t0"
    with pytest.raises(ValueError, match="H = 2 m lifts it off the ground"):
        read_maa(maa([wire], sources=("w1b,\t0,\t1",), ground=g))


# --- loads --------------------------------------------------------------------


def _load_model(*loads, on=1):
    return maa([DIPOLE_WIRE.replace("\t-1", "\t20")], loads=loads, loads_on=on)


def test_load_types_and_units():
    w0 = 2 * math.pi * 14.05e6
    imp = read_maa(
        _load_model(
            "w1b5,\t0,\t2.5,\t0.0,\t200.0",  # coil, 2.5 uH, Q 200
            "w1b7,\t0,\t0.0,\t100.0,\t0.0",  # capacitor, 100 pF
            "w1e5,\t0,\t1.0,\t128.3,\t300.0",  # parallel L||C trap, Q 300
            "w1e7,\t1,\t5.0,\t-40.0",  # R + jX, fixed
        )
    )
    by_seg = sorted(imp.deck.loads, key=lambda ld: (ld.wire, ld.seg))
    coil, cap, trap, rx = (
        next(ld for ld in by_seg if ld.l == pytest.approx(2.5e-6) and not ld.parallel),
        next(ld for ld in by_seg if ld.c == pytest.approx(100e-12) and not ld.parallel),
        next(ld for ld in by_seg if ld.parallel),
        next(ld for ld in by_seg if ld.z is not None),
    )
    assert coil.r == pytest.approx(w0 * 2.5e-6 / 200)
    assert cap.r is None and cap.l is None
    assert trap.l == pytest.approx(1e-6) and trap.c == pytest.approx(128.3e-12)
    assert trap.r == pytest.approx(300 * w0 * 1e-6)
    assert rx.z == 5.0 - 40.0j
    assert any("held at the file's 14.05 MHz" in n for n in imp.notes)


def test_switched_off_loads_are_not_applied_and_the_note_says_so():
    """The load count line's second field is MMANA's Use loads (sitting E5):
    10 corpus files carry loads switched off. A switched-off load on a wire
    the model does not have is not resolved either (40CQ's w13c)."""
    imp = read_maa(_load_model("w13c,\t0,\t55.49,\t0.0,\t0.0", on=0))
    assert imp.deck.loads == ()
    assert any("switched off" in n for n in imp.notes)
    with pytest.raises(ValueError, match="names wire 13; the model has 1 wires"):
        read_maa(_load_model("w13c,\t0,\t55.49,\t0.0,\t0.0", on=1))


def _s_load(num, den):
    """A type-2 load line at ``w1b5``: the coefficients interleaved."""
    num, den = [*num, *[0.0] * (5 - len(num))], [*den, *[0.0] * (5 - len(den))]
    pairs = (f"{a!r},{b!r}" for a, b in zip(num, den, strict=True))
    return "w1b5,\t2,\t" + ",".join(pairs)


def _load_z(deck, w):
    """The series sum of a deck's loads at ``w`` rad/s."""
    total = 0j
    for ld in deck.loads:
        legs = [
            x
            for x in (
                ld.r,
                None if ld.l is None else 1j * w * ld.l,
                None if ld.c is None else 1 / (1j * w * ld.c),
            )
            if x is not None
        ]
        total += 1 / sum(1 / x for x in legs) if ld.parallel else sum(legs)
    return total


@pytest.mark.parametrize(
    ("num", "den", "count"),
    [
        # L1 || C1 || (L2 + C2), L1 1.5 uH, C1 30 pF, L2 1 uH, C2 50 pF: the
        # shape of a two-band trap, two resonances in series.
        ((0, 1.5e-6, 0, 7.5e-23), (1, 0, 1.7e-16, 0, 2.25e-33), 2),
        # A series R, L, C (the help's own example): one card.
        ((1, 5 * 20e-12, 2e-6 * 20e-12), (0, 20e-12), 1),
        # 100 ohm || 1 uH, and 300 ohm || 40 pF.
        ((0, 1e-6), (1, 1e-8), 1),
        ((300.0,), (1, 300 * 40e-12), 1),
        # A lossy tank: 5 kohm || 2 uH || 60 pF.
        ((0, 2e-6), (1, 2e-6 / 5e3, 1.2e-16), 1),
        ((75.0,), (1,), 1),
    ],
)
def test_a_laplace_load_is_the_circuit_it_equals(num, den, count):
    """Exact at every frequency, not only the file's."""
    imp = read_maa(_load_model(_s_load(num, den)))
    assert len(imp.deck.loads) == count
    for mhz in (1.8, 7.0, 14.05, 29.0, 145.0):
        w = 2 * math.pi * mhz * 1e6
        s = 1j * w
        want = sum(a * s**k for k, a in enumerate(num)) / sum(
            b * s**k for k, b in enumerate(den)
        )
        assert _load_z(imp.deck, w) == pytest.approx(want, rel=1e-8)
    assert any("Laplace load is spelled as" in n for n in imp.notes)


def test_a_laplace_load_solves_as_its_plain_twin():
    twin = _load_model("w1b5,\t0,\t1.5,\t30.0,\t0.0")
    s = _load_model(_s_load((0, 1.5e-6), (1, 0, 1.5e-6 * 30e-12)))
    assert _z(builder_from_text("s.maa", s)) == pytest.approx(
        _z(builder_from_text("t.maa", twin)), rel=1e-9
    )


@pytest.mark.parametrize(
    ("num", "den", "why"),
    [
        # (10 ohm + 2 uH) || 50 pF: the coil's loss is inside the trap.
        ((10.0, 2e-6), (1, 10 * 50e-12, 1e-16), "not one parallel R, L and C"),
        ((-50.0,), (1,), "negative R, L or C"),
        ((0, 0, 1e-15), (1,), "grows faster"),
        ((1.0,), (0,), "denominator is zero"),
        ((1.0,), (1, 2e-8, 1e-16), "repeated pole"),
    ],
)
def test_a_laplace_load_with_no_plain_circuit_is_refused(num, den, why):
    with pytest.raises(ValueError, match=rf"Laplace \(S\) form.*{why}"):
        read_maa(_load_model(_s_load(num, den)))


# --- refusals by name ---------------------------------------------------------


@pytest.mark.parametrize(
    ("kw", "match"),
    [
        ({"count": "1,\t9,\t2,\t10.0,\t10.0,\t0"}, "Make Stack takes 1 to 8"),
        ({"count": "1,\t1,\t2,\t10.0,\t10.0,\t1"}, "vertical position is 1"),
        ({"count": "1,\t2,\t1,\t0.0,\t0.0,\t0"}, "spacing .* not positive"),
        ({"freq": "0.0"}, "built-in 14.15 MHz"),
        ({"ground": "0,\t0.0,\t7,\t50.0,\t120,\t60,\t0"}, "user-defined material"),
        ({"ground": "0,\t0.0,\t5,\t50.0,\t120,\t60,\t0"}, "iron wire"),
        ({"ground": "0,\t0.0,\t0,\t50.0,\t120,\t60,\t3"}, r"last field \(X\)"),
        ({"ground": "2,\t12.2,\t1,"}, "the line is incomplete"),
        ({"ground": "3,\t0.0,\t0,\t50.0,\t120,\t60,\t0"}, "ground type"),
        ({"sources": ()}, "has no source"),
        ({"sources": ("w1c,\t0,\t0.0",)}, "zero volts"),
    ],
)
def test_refused_by_name(kw, match):
    with pytest.raises(ValueError, match=match):
        read_maa(maa([DIPOLE_WIRE], **kw), name="m.maa")


def test_a_stack_of_one_is_no_stack():
    text = maa([DIPOLE_WIRE], count="1,\t1,\t1,\t0.0,\t0.0,\t0")
    assert read_maa(text).deck.wires == read_maa(DIPOLE).deck.wires


def test_an_insulator_wire_is_refused():
    with pytest.raises(ValueError, match="insulator wire"):
        read_maa(maa([DIPOLE_WIRE.replace("0.001", "0.0")]))


def test_a_stack_is_built_as_its_copies():
    """2 across (y) by 2 up (z), around the original place, each copy with its
    own source and load."""
    text = maa(
        ["0.0,\t-2.0,\t0.0,\t0.0,\t2.0,\t0.0,\t0.001,\t8"],
        count="1,\t2,\t2,\t9.0,\t6.0,\t0",
        loads=("w1b2,\t1,\t5.0,\t0.0",),
        ground="1,\t20.0,\t0,\t50.0,\t120,\t60,\t0",
    )
    imp = read_maa(text)
    assert _knot_feeds(imp.deck) == [
        pytest.approx((0.0, y, z)) for z in (17.0, 23.0) for y in (-4.5, 4.5)
    ]
    assert len(imp.deck.loads) == 4
    assert any("4 copies of the file's 1 wires, 2 across (9 m" in n for n in imp.notes)


def test_a_stack_solves_as_the_same_antennas_written_out():
    g = "1,\t10.0,\t0,\t50.0,\t120,\t60,\t0"
    row = "0.0,\t-5.17,\t{z},\t0.0,\t5.17,\t{z},\t0.001,\t-1"
    stack = maa([row.format(z=0.0)], count="1,\t1,\t2,\t7.0,\t7.0,\t0", ground=g)
    plain = maa(
        [row.format(z=-3.5), row.format(z=3.5)],
        sources=("w1c,0,1", "w2c,0,1"),
        ground=g,
    )
    za, zb = (
        MomwireEngine(c(), ground=c.file_ground).impedance()
        for c in (builder_from_text("a.maa", stack), builder_from_text("b.maa", plain))
    )
    assert len(za) == 2 and list(za) == pytest.approx(list(zb), rel=1e-12)


def test_a_stacks_load_off_the_single_antenna_is_not_on_the_next_copy():
    text = maa(
        [DIPOLE_WIRE],
        count="1,\t1,\t2,\t7.0,\t7.0,\t0",
        loads=("w2c,\t1,\t5.0,\t0.0",),
    )
    with pytest.raises(ValueError, match="names wire 2; the model has 1 wires"):
        read_maa(text)


# --- wires that touch without joining ----------------------------------------

# The sitting's pair (AK#1919): 10 m wires at 14.05 MHz, wire 1 fed at its
# centre. MMANA reads 64.48 - j49.92 with wire 2 touching (1.4e-9 A on it) and
# 41.46 - j49.62 with the cross drawn as four wires that share an end.
FED = "0.0,\t-5.0,\t0.0,\t0.0,\t5.0,\t0.0,\t0.001,\t-1"
CROSS = "-5.0,\t0.0,\t0.0,\t5.0,\t0.0,\t0.0,\t0.001,\t-1"
TEE = "0.0,\t0.0,\t0.0,\t5.0,\t0.0,\t0.0,\t0.001,\t-1"


@pytest.mark.parametrize("other", [CROSS, TEE])
def test_wires_that_touch_are_not_joined(other):
    """Each touches wire 1 on the very knot its source sits on, where a deck
    joins whatever else has a segment end."""
    text = maa([FED, other])
    cls = builder_from_text("t.maa", text)
    eng = MomwireEngine(cls(), ground=None)
    z = complex(eng.impedance()[0])
    assert z == pytest.approx(_z(builder_from_text("o.maa", maa([FED]))), rel=1e-6)
    assert abs(z - (64.48 - 49.92j)) < 0.5
    assert [a["category"] for a in eng.advisories] == ["UnjoinedCrossing"]
    assert any("without sharing an end: 1 and 2" in n for n in read_maa(text).notes)


def test_a_free_end_on_a_fed_knot_backs_off_a_hair():
    """Manual counts, so both wires' segments are 0.5 m: the end moves by 0.2 %
    of one, past NEC's 0.1 % joining reach, and nothing else moves."""
    wires = [w.replace("\t-1", n) for w, n in ((FED, "\t20"), (TEE, "\t10"))]
    d = read_maa(maa(wires)).deck
    ends = sorted(p[0] for w in d.wires for p in (w.p1, w.p2) if p[0] > 0)
    assert ends == [pytest.approx(1e-3), 5.0]


def test_the_unfed_wire_of_a_cross_carries_no_current():
    """MMANA: 1.23e-2 A on the fed wire, 1.4e-9 A on the other."""
    cls = builder_from_text("t.maa", maa([FED, CROSS]))
    peaks = {0: 0.0, 1: 0.0}
    for wire in MomwireEngine(cls(), ground=None).current_distribution():
        pts, cur = wire.knot_positions, wire.knot_currents
        along_y = max(abs(p[1]) for p in pts) > max(abs(p[0]) for p in pts)
        key = 0 if along_y else 1
        peaks[key] = max(peaks[key], max(abs(c) for c in cur))
    assert peaks[0] == pytest.approx(1.23e-2, rel=0.01)
    assert peaks[1] < 1e-8


def test_the_same_cross_drawn_as_four_wires_is_joined():
    halves = [
        "0.0,\t-5.0,\t0.0,\t0.0,\t0.0,\t0.0,\t0.001,\t-1",
        "0.0,\t0.0,\t0.0,\t0.0,\t5.0,\t0.0,\t0.001,\t-1",
        "-5.0,\t0.0,\t0.0,\t0.0,\t0.0,\t0.0,\t0.001,\t-1",
        TEE,
    ]
    z = _z(builder_from_text("j.maa", maa(halves, sources=("w1e,0,1",))))
    assert abs(z - (41.46 - 49.62j)) < 1.0


def test_an_off_centre_crossing_couples_and_stays_unjoined():
    """No symmetry hides a joint here. Licensed NEC-5 on the emitted deck
    (numbers only, 2027-01-01): 104.31 - 48.123j."""
    wires = [FED, "-2.0,\t1.3,\t0.0,\t8.0,\t2.7,\t0.0,\t0.001,\t-1"]
    cls = builder_from_text("x.maa", maa(wires))
    z = complex(make_engine_factory("momwire:razor2p", None)(cls()).impedance()[0])
    assert abs(z - (104.31 - 48.123j)) < 0.05
    assert abs(_z(cls) - (104.31 - 48.123j)) < 6.0


def test_no_segment_end_is_shared_at_a_touching_point():
    """The crossing falls inside a segment of the unfed wire, whose mesh is
    otherwise its own; no wire moves."""
    imp = read_maa(maa([FED, CROSS]))
    near = [
        abs(w.p1[0] + (w.p2[0] - w.p1[0]) * k / w.n_seg)
        for w in imp.deck.wires
        if w.p1[0] != w.p2[0]
        for k in range(w.n_seg + 1)
    ]
    assert min(near) > 0.05
    assert "CM antennaknobs: passes_through" in imp.nec_text


def test_two_ports_on_one_touching_point_are_refused():
    with pytest.raises(ValueError, match="wires 1 and 2 touch at a point where both"):
        read_maa(maa([FED, CROSS], sources=("w1c,0,1", "w2c,0,1")))


def test_wires_overlapping_along_one_line_are_refused():
    over = "0.0,\t2.0,\t0.0,\t0.0,\t9.0,\t0.0,\t0.001,\t-1"
    with pytest.raises(ValueError, match="run along one line, overlapping"):
        read_maa(maa([FED, over]))


def test_a_nec_deck_named_maa_is_refused():
    with pytest.raises(ValueError, match="not an MMANA-GAL .maa model"):
        read_maa("CM a NEC deck\nCE\nGW 1 11 0 0 0 0 0 1 .001\nEX 0 1 6 0 1 0\nEN\n")


# --- tapers -------------------------------------------------------------------


def test_a_symmetric_taper_steps_the_radius_from_the_centre():
    """Type 0 (``<>``): L0 is the whole centre section, each later L one
    section on each side, the last radius to the ends."""
    wire = "0.0,\t-5.0,\t0.0,\t0.0,\t5.0,\t0.0,\t-0.001,\t-1"
    tail = "$$$Taper wire set$$$\n1\n-0.001,\t0,\t2.0,\t0.015,\t2.0,\t0.0125,\t99999.9,\t0.01\n"
    imp = read_maa(maa([wire], tail=tail))
    radius_at = {}
    for w in imp.deck.wires:
        for y in (w.p1[1], w.p2[1]):
            radius_at.setdefault(round(y, 9), set()).add(w.radius)
    mid = [w for w in imp.deck.wires if abs(w.p1[1]) < 1 and abs(w.p2[1]) <= 1 + 1e-9]
    assert {w.radius for w in mid} == {0.015}
    assert radius_at[1.0] == {0.015, 0.0125} and radius_at[-3.0] == {0.0125, 0.01}


def test_starred_taper_types_are_refused():
    wire = "0.0,\t-5.0,\t0.0,\t0.0,\t5.0,\t0.0,\t-0.001,\t-1"
    tail = "$$$Taper wire set$$$\n1\n-0.001,\t2,\t2.0,\t0.015,\t99999.9,\t0.01\n"
    with pytest.raises(ValueError, match="taper wire set type 2"):
        read_maa(maa([wire], tail=tail))


# --- the ground, the material, the design ------------------------------------


def test_ground_line_maps_to_the_apps_grounds_and_adds_h():
    real = maa([DIPOLE_WIRE], ground="2,\t20.0,\t1,\t75.0,\t120,\t60,\t0")
    imp = read_maa(real)
    assert imp.ground == ("mininec", *MAA_DEFAULT_SOIL)
    assert imp.ref_z == 75.0
    assert {w.p1[2] for w in imp.deck.wires} == {20.0}
    assert imp.deck.conductivity == pytest.approx(5.8e7)
    assert any("eps_r 13, sigma 0.005 S/m is assumed" in n for n in imp.notes)
    cls = builder_from_text("real.maa", real)
    ui = cls.default_params["ui_params"]
    assert ui["ground_seed"] == "mininec" and ui["ground_card"].startswith(
        "MMANA G = 2"
    )
    assert ui["target_z0"] == 75.0
    assert cls.c_light_mhz_m == C_LIGHT_MHZ_M  # SI: MMANA is not NEC
    assert not ui.get("extended_kernel_default")


def test_the_design_refuses_a_dialect_and_a_refinement():
    with pytest.raises(ValueError, match="read as MMANA writes it"):
        builder_from_text("d.maa", DIPOLE, dialect="nec5")


def test_limits_count_mmana_wires_and_the_meshed_segments():
    with pytest.raises(ValueError, match=r"segments \(the limit is 20\); go local"):
        builder_from_text("d.maa", DIPOLE, limits=GeometryLimits(20, 200, "go local"))
    many = maa([DIPOLE_WIRE.replace("0.0,\t-5.17", f"{k}.0,\t-5.17") for k in range(3)])
    with pytest.raises(ValueError, match=r"3 wires \(the limit is 2\)"):
        read_maa(many, limits=GeometryLimits(3000, 2))


def test_at_file_loads_cp1251_bytes(tmp_path):
    p = tmp_path / "ДП20.MAA"
    p.write_bytes(
        maa(
            [DIPOLE_WIRE],
            headers=(
                "* Провода *",
                "*** Источ. ***",
                "*** Нагрузка ***",
                "*** Автосегм ***",
            ),
        ).encode("cp1251")
    )
    cls = get_builder(f"@{p}")
    b = cls()
    assert b.freq == 14.05
    assert b.build_wires() and b.build_network().sources


# --- physics the oracle sitting measured --------------------------------------


def test_a_load_on_the_feed_pulse_is_in_series_with_the_source():
    """MMANA, 40CQ (sitting E12): 120.8 + j0.029 without the load, 120.6 +
    j2594 with 55.49 uH on the feed pulse -- the load adds j*w*L in series.
    Here: the same difference, exactly."""
    plain = builder_from_text("d.maa", DIPOLE)
    loaded = builder_from_text(
        "d.maa", maa([DIPOLE_WIRE], loads=("w1c,\t0,\t55.49,\t0.0,\t0.0",))
    )
    dz = _z(loaded) - _z(plain)
    assert dz.real == pytest.approx(0.0, abs=1e-6)
    assert dz.imag == pytest.approx(2 * math.pi * 14.05e6 * 55.49e-6, rel=1e-9)


def test_real_ground_is_perfect_ground_for_the_impedance():
    """MMANA's real ground is MININEC-type (sitting E7: DP20 reads 76.95 -
    j9.966 over Perfect and over Real with any soil)."""
    g1 = maa([DIPOLE_WIRE], ground="1,\t20.0,\t0,\t50.0,\t120,\t60,\t0")
    g2 = maa([DIPOLE_WIRE], ground="2,\t20.0,\t0,\t50.0,\t120,\t60,\t0")
    z1 = _z(builder_from_text("g1.maa", g1))
    z2 = _z(builder_from_text("g2.maa", g2))
    assert z2 == pytest.approx(z1, rel=1e-9)


def test_wire_loss_keeps_mmanas_copper_to_aluminium_ratio():
    """DP20's added R in MMANA: 1.66 (Cu wire) and 2.08 (Al wire), 1.73 and
    2.16 for pipe. Ours is smaller (0.89 on copper) and in the same ratio for
    both shapes: MMANA's loss model differs by a factor, not its metals."""

    def added(m):
        g = f"0,\t0.0,\t{m},\t50.0,\t120,\t60,\t0"
        lossy = _z(builder_from_text("l.maa", maa([DIPOLE_WIRE], ground=g)))
        return (lossy - _z(builder_from_text("d.maa", DIPOLE))).real

    cu, al = added(1), added(3)
    assert cu == pytest.approx(0.886, abs=0.005)
    assert 1.66 / cu == pytest.approx(2.08 / al, rel=0.01)
    assert 1.73 / added(2) == pytest.approx(2.16 / added(4), rel=0.01)


def test_the_dipole_lands_near_mmanas_own_number():
    """MMANA-GAL's DP20 (sitting E7), free space: 71.51 - j1.877. This
    fixture is the same geometry written here; MININEC on MMANA's mesh and
    MoM on this one differ by the expected gap, which is pinned loosely
    (measured 2026-10-05: 71.87 - j1.15)."""
    z = _z(builder_from_text("d.maa", DIPOLE))
    assert z.real == pytest.approx(71.51, rel=0.02)
    assert z.imag == pytest.approx(-1.877, abs=1.5)


# --- the workbench: Open..., the link, the designs folder --------------------


def test_an_opened_deck_payload_takes_a_maa():
    from antennaknobs.web import decks

    st = decks.DeckSettings(hosted=True)
    name, text = decks.decode_payload({"name": "dp.maa", "text": DIPOLE}, st)
    assert (name, text) == ("dp.maa", DIPOLE)


def test_a_maa_opens_solves_and_shows_its_source_through_the_routes(monkeypatch):
    import base64
    import json
    import zlib

    from fastapi.testclient import TestClient

    from antennaknobs.web import decks, server

    st = server._DECK_SETTINGS
    monkeypatch.setattr(server, "_DECK_OPENS", decks.RateLimiter(st.opens_per_min))
    monkeypatch.setattr(server, "_DECK_GATE", decks.DeckGate(st))
    store = decks.DeckStore(st, server._register_deck, server._unregister_deck)
    monkeypatch.setattr(server, "_DECK_STORE", store)
    # The browser decodes cp1251 and carries UTF-8 text in the link.
    text = maa([DIPOLE_WIRE], title="Диполь", sources=("w1с,\t0.0,\t1.0",))
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    z = base64.urlsafe_b64encode(c.compress(text.encode()) + c.flush()).decode()
    client = TestClient(server.app)
    try:
        r = client.post("/deck", json={"name": "dp.maa", "z": z.rstrip("=")})
        assert r.status_code == 200, r.text
        key = r.json()["key"]
        assert "Read as MMANA-GAL" in r.json()["example"]["notes"]
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"geometry": key, "_session": "s", "_seq": 1}))
            out = json.loads(ws.receive_text())
        assert "error" not in out, out
        assert out["z_in_re"] == pytest.approx(71.51, rel=0.02)
        src = client.post("/design_source", json={"geometry": key}).json()
        assert src["text"] == text and src["language"] == "maa"
        # A stack position no file uses is refused by name, with its line.
        bad = client.post(
            "/deck",
            json={
                "name": "stack.maa",
                "text": maa([DIPOLE_WIRE], count="1,\t2,\t2,\t10.0,\t10.0,\t2"),
            },
        )
        assert (
            bad.status_code == 422 and "vertical position is 2" in bad.json()["detail"]
        )
    finally:
        for k in list(server.EXAMPLES):
            if decks.is_deck(k):
                del server.EXAMPLES[k]


def test_a_maa_in_the_designs_folder_is_a_design(tmp_path, monkeypatch):
    import antennaknobs.web.examples  # noqa: F401 — bootstraps the adapter + REGISTRY
    from antennaknobs import user_designs
    from antennaknobs.web.examples import REGISTRY

    monkeypatch.setenv("ANTENNAKNOBS_USER_DIR", str(tmp_path))
    (tmp_path / "dp20.maa").write_bytes(
        maa([DIPOLE_WIRE], title="Диполь").encode("cp1251")
    )
    try:
        assert [s for s, _ in user_designs.iter_design_files()] == ["dp20"]
        cls = user_designs.resolve_user_design("dp20")
        assert cls().freq == 14.05
    finally:
        for key in [k for k in REGISTRY if k.startswith("user.")]:
            del REGISTRY[key]
