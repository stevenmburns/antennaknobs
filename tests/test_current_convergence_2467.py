"""Current convergence: I(s) along each design wire, per mesh and basis
(AK#2467).

The axis is the design's own wires, so the load-bearing claims are about
the mapping: a wire the translator splits (a feed split for parity, a
junction it walks a polyline to, an arc's chords merged with the bar they
continue) is still ONE axis, identical at every rung; and a test that read s
off the solver's polylines instead would fail here. Then the physics on
invented geometry, the convergence itself, the pulse staircase and the two
normalizations, and the analysis around them (spec, text, CSV, run).
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import math
from types import MappingProxyType

import momwire
import numpy as np
import pytest

import antennaknobs.web.server as server
from antennaknobs import AntennaBuilder, WireSpec
from antennaknobs import analyses as an
from antennaknobs import analyses_text as at
from antennaknobs import analysis_run as ar
from antennaknobs import current_convergence as cc
from antennaknobs.engines.momwire import MomwireEngine, basis_name
from antennaknobs.network import Wire
from antennaknobs.sweep_csv import CsvOut
from antennaknobs.web import adapter

sw = ar._sweep_module()

# λ = 20 m: a half-wave dipole is 10 m, a full-wave loop 20 m round.
F = 299.792458 / 20
SPEC = WireSpec(radius=0.001)

BASES = {
    "bs2": (momwire.BSplineSolver, {}),
    "razor2p": (momwire.RazorSolver, {"nec5_quadrature": True}),
    "pulse": (momwire.HarringtonSolver, {}),
}
LADDER = (8, 16, 32, 64)


def _w(p0, p1, ex=None, name=None, n=None):
    return Wire(p0, p1, n, ex, name, SPEC)


class Dipole(AntennaBuilder):
    """A thin centre-fed half-wave dipole in free space, along y."""

    default_params = MappingProxyType(
        {"freq": F, "design_freq": F, "nominal_nsegs": 15}
    )

    def build_wires(self):
        return [_w((0, -5, 0), (0, 5, 0), 1 + 0j, "dip")]


class Loop(AntennaBuilder):
    """A full-wave 12-gon loop, fed in the middle of its first side."""

    default_params = MappingProxyType(
        {"freq": F, "design_freq": F, "nominal_nsegs": 15}
    )

    def build_wires(self):
        r, n = 20 / (2 * math.pi), 12
        pts = [
            (r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n), 5.0)
            for k in range(n)
        ]
        return [
            _w(pts[k], pts[(k + 1) % n], (1 + 0j) if k == 0 else None) for k in range(n)
        ]


# The bar's arc: 8 chords of a half circle of radius 2 m hanging off its +y
# end, as a GA card spells an arc (one tuple per chord).
ARC = [
    (0.0, 4 + 2 * math.sin(math.pi * k / 8), 3 + 2 * math.cos(math.pi * k / 8))
    for k in range(9)
]


class BarArc(AntennaBuilder):
    """A bar fed 2 m from its -y end, a stem off its middle (a junction the
    bar runs straight through) and an arc continuing its +y end."""

    default_params = MappingProxyType(
        {"freq": F, "design_freq": F, "nominal_nsegs": 15}
    )

    def build_wires(self):
        return [
            _w((0, -4, 5), (0, 0, 5), 1 + 0j, "bar"),
            _w((0, 0, 5), (0, 4, 5)),
            _w((0, 0, 5), (0, 0, 2), name="stem"),
            *(_w(ARC[k], ARC[k + 1]) for k in range(8)),
        ]


BAR_LENGTH = 8 + 8 * 2 * 2 * math.sin(math.pi / 16)  # the bar and the 8 chords


class BarArcFlipped(BarArc):
    """The same antenna with the fed tuple authored from the junction out:
    the design wire then runs from the arc's end to the bar's tip, and the
    translator walks the arc and the bar's +y half AGAINST it."""

    def build_wires(self):
        fed, *rest = super().build_wires()
        return [fed._replace(p0=fed.p1, p1=fed.p0), *rest]


def _factory(basis):
    cls, kw = BASES[basis]
    return lambda b: MomwireEngine(b, solver=cls, solver_kwargs=kw)


def _ladder(builder_cls, basis, rungs=LADDER, points=cc.DEFAULT_POINTS):
    read: list = []
    sw._convergence_rows(
        builder_cls(),
        _factory(basis),
        list(rungs),
        currents=read,
        current_points=points,
    )
    bad = [r for r in read if isinstance(r, str)]
    assert not bad, bad
    return cc.CellCurrents(basis, read)


def _rung(builder_cls, basis, n):
    b = builder_cls()
    b.nominal_nsegs = n
    eng = _factory(basis)(b)
    eng.impedance()
    return b, eng, cc.read_rung(eng, b, rung=n, n_achieved=0)


@pytest.fixture(scope="module")
def ladders():
    return {
        (B.__name__, basis): _ladder(B, basis)
        for B in (Dipole, Loop)
        for basis in ("bs2", "razor2p")
    }


# ── the design wires ─────────────────────────────────────────────────────


def test_collinear_tuples_and_a_straight_run_through_a_junction_are_one_wire():
    ws = cc.design_wires(BarArc().build_wires())
    assert [(w.name, w.tuples, w.closed) for w in ws] == [
        ("bar", (0, 1, 3, 4, 5, 6, 7, 8, 9, 10), False),
        ("stem", (2,), False),
    ]
    bar, stem = ws
    assert bar.length == pytest.approx(BAR_LENGTH, rel=1e-12)
    # The stem meets the bar at s = 4 m; the bar meets the stem at its start.
    assert bar.junctions == pytest.approx((4 / BAR_LENGTH,))
    assert stem.junctions == (0.0,)


def test_a_loop_is_one_closed_wire_from_its_first_tuple():
    ws = cc.design_wires(Loop().build_wires())
    (loop,) = ws
    assert loop.closed and loop.tuples == tuple(range(12))
    np.testing.assert_allclose(loop.points[0], loop.points[-1])
    np.testing.assert_allclose(loop.points[0], Loop().build_wires()[0].p0)
    assert loop.junctions == ()


def test_an_x_is_two_wires_and_a_y_three():
    o = (0.0, 0.0, 0.0)
    x = [
        _w((-1, 0, 0), o),
        _w((0, -1, 0), o),
        _w(o, (1, 0, 0)),
        _w(o, (0, 1, 0)),
    ]
    assert [w.tuples for w in cc.design_wires(x)] == [(0, 2), (1, 3)]
    y = [_w(o, (1, 0, 0)), _w(o, (-0.5, 0.8, 0)), _w(o, (-0.5, -0.8, 0))]
    assert [w.tuples for w in cc.design_wires(y)] == [(0,), (1,), (2,)]


def test_a_chain_runs_its_lowest_tuple_p0_to_p1_whatever_the_others_do():
    # Tuple 0 authored -y -> +y, tuple 1 (its continuation) authored backwards.
    ws = cc.design_wires([_w((0, 0, 0), (0, 1, 0)), _w((0, 3, 0), (0, 1, 0))])
    (w,) = ws
    np.testing.assert_allclose(w.points, [[0, 0, 0], [0, 1, 0], [0, 3, 0]])


def test_an_unnamed_chain_reads_by_its_deck_tag_then_its_numbers():
    tups = [_w((0, 0, 0), (0, 1, 0)), _w((0, 1, 0), (0, 2, 0.5))]
    assert cc.design_wires(tups)[0].name == "wires 1–2"
    assert cc.design_wires(tups, tags=[7, 7])[0].name == "tag 7"


# ── gate 1 and gate 6: the axis is the design wire's ─────────────────────


def test_the_axis_is_the_design_wire_and_identical_across_rungs():
    """The bar is solved as several polylines (a feed split for parity, a
    walk that restarts at the stem's junction and merges the arc's chords),
    differently per rung; its axis is one 0..L at both rungs, and the feed
    lands at s = 2 m."""
    got = {}
    for n in (10, 21):
        b, eng, r = _rung(BarArc, "bs2", n)
        assert isinstance(r, cc.RungCurrents)
        solved = eng.solved_currents()
        ps = cc.pieces(r.wires, solved.polylines, solved.edge_segments)
        bar_polylines = {p.polyline for p in ps if p.wire == 0}
        assert len(bar_polylines) >= 2  # the translator split it
        got[n] = (r, ps, eng)
    (r10, _ps10, e10), (r21, _ps21, e21) = got[10], got[21]
    meshed = [sum(map(sum, e._edge_segments)) for e in (e10, e21)]
    assert meshed[0] < meshed[1]
    for r in (r10, r21):
        bar = r.wires[0]
        assert bar.length == pytest.approx(BAR_LENGTH, rel=1e-12)
        assert r.ports[0].wire == 0
        assert r.ports[0].u * bar.length == pytest.approx(2.0, abs=1e-9)
        # The common grid covers the whole bar, both ends included.
        assert r.curves[0].u[0] == 0.0 and r.curves[0].u[-1] == 1.0
    # One axis: same wires, same lengths, same grid.
    assert cc.same_wires(r10.wires, r21.wires) is None
    np.testing.assert_array_equal(
        r10.curves[0].u[r10.curves[0].on_grid], r21.curves[0].u[r21.curves[0].on_grid]
    )
    # ...and the two rungs agree on it (bs2 at 10 and 21 per quarter wave).
    cmp = cc.compare([cc.CellCurrents("bs2", [r10, r21])], normalize="feed")
    assert cmp.errors["bs2"][0][3][0] < 0.02


def test_s_off_the_solver_polylines_would_not_line_up():
    """The adversarial probe: read the bar's current with s taken on the
    post-translator polylines (each polyline's own 0..length), as a version
    that skipped the mapping would, and it is not the design-axis curve; the
    design axis puts the two rungs within 2 %, the polyline axis does not
    even put one rung on itself."""
    b, eng, r = _rung(BarArc, "bs2", 21)
    solved = eng.solved_currents()
    ps = cc.pieces(r.wires, solved.polylines, solved.edge_segments)
    bar = r.wires[0]
    # A polyline restarts at s = 0 inside the bar: its arc is not the bar's s.
    assert any(
        p.wire == 0 and abs(min(p.s0, p.s1) - p.u0 * bar.length) > 1.0 for p in ps
    )
    # The naive reading: the polyline holding the feed, evaluated at the
    # bar's own s, clamped to its length.
    feed_poly = solved.feeds[0][1]
    poly = np.asarray(solved.polylines[feed_poly])
    plen = float(np.sum(np.linalg.norm(np.diff(poly, axis=0), axis=1)))
    g = np.linspace(0, 1, cc.DEFAULT_POINTS)
    s_naive = np.minimum(g * bar.length, plen)
    arrays = [np.zeros(0)] * len(solved.polylines)
    arrays[feed_poly] = s_naive
    naive = np.asarray(solved.evaluate(arrays)[feed_poly])
    mine = r.curves[0].grid
    rel = np.sqrt(np.sum(np.abs(naive - mine) ** 2) / np.sum(np.abs(mine) ** 2))
    assert rel > 0.3


@pytest.mark.parametrize("design", [BarArc, BarArcFlipped])
@pytest.mark.parametrize("basis", ["bs2", "razor2p"])
def test_kirchhoff_holds_at_the_junction_on_the_design_axis(basis, design):
    """The physics the mapping must reproduce, signs included: at the
    stem's junction the bar's current drops by exactly the current the stem
    carries away (both bases enforce KCL there, to rounding), and across the
    arc's joint, where the walk merges two tuples, it does not move at all.
    A curve read with s on the solver's polylines puts the bar's second
    half, which the translator walks as its own polyline from the junction,
    at the wrong s, and both fail. The flipped spelling is walked against
    the design wire, so a reading that dropped the walk's sign fails it."""
    _b, eng, r = _rung(design, basis, 21)
    bar, stem = r.curves
    if design is BarArcFlipped:
        solved = eng.solved_currents()
        ps = cc.pieces(r.wires, solved.polylines, solved.edge_segments)
        assert any(p.sign < 0 for p in ps if p.wire == 0)
    u_j = r.wires[0].junctions[0]
    both = np.flatnonzero(np.abs(bar.u - u_j) < 1e-12)
    assert both.size == 2  # a jump: one sample from each side
    left, right = bar.current[both]
    assert abs(left - right - stem.current[0]) < 1e-9 * abs(left)
    # The fed side carries the current; most of it goes down the stem.
    small, big = sorted((abs(left), abs(right)))
    assert small < 0.1 * big
    w = r.wires[0]
    (k,) = np.flatnonzero(np.linalg.norm(w.points - [0, 4, 5], axis=1) < 1e-9)
    joint = np.flatnonzero(np.abs(bar.u - w.cumulative[k] / w.length) < 1e-9)
    assert joint.size == 1  # continuous: the split left no step


def test_an_edge_on_no_design_wire_is_refused_by_name():
    ws = cc.design_wires([_w((0, 0, 0), (0, 1, 0))])
    with pytest.raises(cc.CurrentsRefused, match="lies on no wire of the design"):
        cc.pieces(ws, [np.array([[0, 0, 0], [0, 0, 1.0]])], [[3]])


def test_a_wire_that_moves_with_the_mesh_is_named():
    a = cc.design_wires([_w((0, 0, 0), (0, 1, 0))])
    b = cc.design_wires([_w((0, 0, 0), (0, 1.5, 0))])
    assert "moves with the mesh" in cc.same_wires(a, b)
    assert "2 wires here" in cc.same_wires(a, a + a)


# ── gate 2: physics on a thin half-wave dipole ───────────────────────────


def test_a_half_wave_dipole_carries_the_sinusoid_and_a_flat_phase(ladders):
    """|I(s)| / |I_feed| against sin(k(h - |z|)) / sin(kh), the thin-wire
    current. The tolerance is 6 % of the feed current: Ω = 2 ln(2h/a) is
    18.4 here, and the true current departs from the sinusoid by a few
    percent at that thickness (measured 4.2 % for bs2 and 4.1 % for razor2p
    at 129 / 128 segments), which is physics, not the mesh. The phase moves
    by about 4° over the middle 80 % (the quadrature current of a finite
    wire); 8° is the bar."""
    k = 2 * math.pi / 20
    for basis in ("bs2", "razor2p"):
        cmp = cc.compare([ladders[("Dipole", basis)]], normalize="feed")
        c = cmp.curves[basis][-1][0]
        z = np.linspace(0, 1, c.grid.size) * 10 - 5
        shape = np.sin(k * (5 - np.abs(z))) / math.sin(k * 5)
        assert np.max(np.abs(np.abs(c.grid) - shape)) < 0.06
        middle = c.grid[np.abs(z) <= 4]
        assert np.ptp(np.degrees(np.angle(middle))) < 8.0
        # Normalized at the feed: exactly 1 there.
        assert cc._current_at(c, 0.5) == pytest.approx(1.0, abs=1e-12)


# ── gate 3: convergence in current ───────────────────────────────────────


@pytest.mark.parametrize("design", ["Dipole", "Loop"])
@pytest.mark.parametrize("basis", ["bs2", "razor2p"])
def test_the_error_falls_with_n_and_the_reference_reports_zero(ladders, design, basis):
    """Measured (rel L2 against the finest rung, slope of the log-log fit):
    Dipole bs2 -1.35, razor2p -1.49; Loop bs2 -1.56, razor2p -2.86."""
    cell = ladders[(design, basis)]
    cmp = cc.compare([cell])
    errs = [e for _r, _n, e, *_ in cmp.errors[basis]]
    assert errs[-1] == 0.0
    assert all(a > b for a, b in itertools.pairwise(errs))
    slope = cmp.slopes[basis]
    assert slope is not None and slope < -1.0


def test_one_cell_against_another_basis_names_both(ladders):
    cells = [ladders[("Dipole", "razor2p")], ladders[("Dipole", "bs2")]]
    cmp = cc.compare(cells)
    assert cmp.reference == "bs2"  # bs2 by default, wherever it is listed
    assert cmp.errors["bs2"][-1][2] == 0.0
    assert cmp.errors["razor2p"][-1][2] > 0
    assert cc.compare(cells, reference="razor2p").reference == "razor2p"
    with pytest.raises(cc.CurrentsRefused, match="names no cell"):
        cc.compare(cells, reference="sinusoidal")


# ── gate 4: the pulse staircase ──────────────────────────────────────────


def test_pulse_is_drawn_as_its_staircase_not_the_interpolated_reading():
    b, eng, r = _rung(Dipole, "pulse", 8)
    assert r.staircase and r.basis == "pulse"
    sim, coeffs, _z = eng._solved_excited(eng._wavelength_for(b.freq))
    coeffs = np.asarray(coeffs)
    n = coeffs.size
    c = r.curves[0]
    # Every sample is one of the segment currents (the polyline runs with
    # the design wire here, so with sign +1).
    for v in c.current:
        assert np.min(np.abs(coeffs - v)) < 1e-15
    # Each interior knot is sampled twice, its two segments' values.
    knots = np.linspace(0, 1, n + 1)[1:-1]
    for i, u in enumerate(knots):
        at_knot = c.current[np.abs(c.u - u) < 1e-12]
        np.testing.assert_allclose(at_knot, coeffs[i : i + 2], atol=1e-15)
    # Constant across each segment, where momwire's reading interpolates.
    inside = (c.u > knots[0]) & (c.u < knots[1])
    assert np.ptp(np.abs(c.current[inside])) == 0
    s = np.array([0.5 * (knots[0] + knots[1]) * 10])
    (lin,) = sim.currents_at_knots(coeffs, s_array=[s])
    assert abs(lin[0] - coeffs[1]) > 1e-3 * abs(coeffs[1])


def test_the_pulse_csv_carries_the_staircase():
    cell = cc.CellCurrents("pulse", [_rung(Dipole, "pulse", 8)[2]])
    cmp = cc.compare([cell])
    rows = list(csv.DictReader(io.StringIO(_csv_text(cmp, [cell]))))
    u = np.array([float(r["u"]) for r in rows])
    i_re = np.array([float(r["I_re"]) for r in rows])
    # Two rows at a knot, with different currents: a step, not a ramp.
    k = np.flatnonzero(np.diff(u) == 0)
    assert k.size >= 15 and np.all(i_re[k] != i_re[k + 1])


# ── gate 5: the two normalizations ───────────────────────────────────────


def test_source_is_as_solved_and_feed_is_one_at_the_feed(ladders):
    cell = ladders[("Loop", "bs2")]
    r = cell.rungs[-1]
    src = cc.normalized(r, "source")
    feed = cc.normalized(r, "feed")
    assert src is r.curves
    np.testing.assert_allclose(feed[0].current, r.curves[0].current / r.i_feed)
    port = r.ports[0]
    assert cc._current_at(feed[port.wire], port.u) == pytest.approx(1.0, abs=1e-12)
    # As solved: the feed current is 1 V over the feed impedance.
    b = Loop()
    b.nominal_nsegs = 64
    z = _factory("bs2")(b).impedance()[0]
    assert r.i_feed == pytest.approx(1 / z, rel=1e-6)
    assert cc.compare([cell], normalize="feed").normalize == "feed"
    with pytest.raises(ValueError, match="normalize is one of"):
        cc.normalized(r, "peak")


# ── the analysis: spec, text, CSV, run ───────────────────────────────────


def test_the_view_and_the_library_call_round_trip():
    v = an.Currents(normalize="feed", reference="razor2p", db=True, points=64)
    assert an.from_data(an.to_data(v)) == v
    assert eval(an.to_code(v), {"an": an}) == v
    a = an.current_convergence()
    assert a.name == "current convergence" and a.views == (an.Currents(),)
    assert an.to_code(a) == "an.current_convergence()"
    assert an.from_data(an.to_data(a)) == a
    assert at.read(an.to_code(an.current_convergence(views=(v,)))) == (
        an.current_convergence(views=(v,)),
    )
    with pytest.raises(ValueError, match="normalize is one of"):
        an.Currents(normalize="peak")
    with pytest.raises(ValueError, match="points is a whole number"):
        an.Currents(points=1)


def test_current_convergence_is_offered_on_every_design():
    names = [a.name for a in an.offered(Dipole())]
    assert names == ["convergence", "current convergence", "band SWR"]


def test_the_currents_view_is_refused_off_the_density_ladder():
    a = an.Analysis("x", an.Sweep(an.FREQUENCY), views=(an.Currents(),))
    assert "drawn on the density ladder" in ar.cli_gaps(a, Dipole())[0]


def test_basis_names_follow_the_roster():
    assert basis_name(momwire.BSplineSolver, {}) == "bs2"
    assert basis_name(momwire.BSplineSolver, {"degree": 1}) == "bs1"
    assert basis_name(momwire.BSplineSolver, {"degree": 3}) == "bs2 degree 3"
    assert basis_name(momwire.RazorSolver, {"nec5_quadrature": True}) == "razor2p"
    assert basis_name(momwire.HarringtonSolver, {}) == "pulse"


def _csv_text(cmp, cells) -> str:
    buf = io.StringIO()
    CsvOut("-", stdout=buf).write_rows(cc.CSV_HEADER, cc.csv_rows(cmp, cells))
    return buf.getvalue()


def test_the_table_and_the_csv_carry_the_same_numbers(ladders):
    cell = ladders[("Dipole", "bs2")]
    cmp = cc.compare([cell])
    text = "\n".join(cc.table_lines(cmp, [cell]))
    assert "1 dip: L = 10 m; feed (port 0) at s = 5" in text
    assert "order in current: rel L2 ∝ N^-1." in text
    rows = list(csv.DictReader(io.StringIO(_csv_text(cmp, [cell]))))
    assert list(rows[0]) == cc.CSV_HEADER
    for rung, _n, total, per_wire, _pk in cmp.errors["bs2"]:
        mine = [r for r in rows if r["N"] == str(rung)]
        assert {float(r["rel_L2"]) for r in mine} == {total}
        assert {float(r["rel_L2_wire"]) for r in mine} == {per_wire[0]}
        assert f"{total:>10.4g}" in text
    on = [r for r in rows if r["N"] == str(LADDER[0]) and r["on_grid"] == "1"]
    assert len(on) == cc.DEFAULT_POINTS


def test_phase_is_unwrapped_on_the_peak_branch_and_blank_at_a_zero():
    i = np.array([0, 1e-25j, *np.exp(1j * np.linspace(3.0, 3.4, 5)), 0])
    ph = cc.phase_deg(i)
    assert np.isnan(ph[0]) and np.isnan(ph[1]) and np.isnan(ph[-1])
    assert np.all(np.diff(ph[2:-1]) > 0)  # through 180° without a jump
    assert -180 < ph[2 + int(np.argmax(np.abs(i[2:-1])))] <= 180


def test_analyze_runs_the_ladder_across_two_bases(tmp_path, capsys):
    a = an.current_convergence(
        sweep=an.Sweep(an.DENSITY, values=(8, 16, 32)),
        cross=an.Cross(engines=("momwire:razor2p", "momwire:bs2")),
    )

    def factory_for(engine, ground, density):
        assert density
        return _factory(engine.split(":", 1)[1])

    path = tmp_path / "c.csv"
    out = ar.run(
        a,
        Dipole,
        factory_for=factory_for,
        ground_label_for=lambda spec: "free",
        session_engine="momwire:bs2",
        fn=str(tmp_path / "c.png"),
        csv=CsvOut(str(path)),
    )
    cmp = out["currents"]
    assert cmp.reference == "momwire:bs2"
    assert set(cmp.errors) == {"momwire:razor2p", "momwire:bs2"}
    assert (tmp_path / "c.png").exists()
    text = capsys.readouterr().out
    assert "== current convergence: momwire:razor2p (razor2p) ==" in text
    assert "== current convergence: momwire:bs2 (bs2) ==" in text
    rows = list(csv.DictReader(path.open()))
    assert {r["cell"] for r in rows} == {"momwire:razor2p", "momwire:bs2"}
    assert {r["N"] for r in rows} == {"8", "16", "32"}


def test_a_cell_on_an_engine_without_a_basis_is_refused_by_name(capsys):
    class Opaque:
        def __init__(self, b):
            self.builder = b

        def impedance(self):
            return [complex(73, 42)]

    r = cc.read_rung(Opaque(Dipole()), Dipole(), rung=8, n_achieved=17)
    assert isinstance(r, str) and "read off a momwire basis" in r


# ── the web payload ──────────────────────────────────────────────────────


def _invvee(mhz: float) -> dict:
    # Each test its own frequency: the server's caches are process-wide.
    return {
        "geometry": "dipoles.invvee",
        "measurement_freq_mhz": mhz,
        "design_freq_mhz": mhz,
        "momwire_model": "bs2",
    }


@pytest.fixture
def fills(monkeypatch):
    """Count bs2's Z fills (`_compute_Z_operator`), as AK#1723's test does."""
    from momwire.bspline import BSplineSolver

    calls: list[int] = []
    real = BSplineSolver._compute_Z_operator

    def spy(self, *a, **k):
        calls.append(1)
        return real(self, *a, **k)

    monkeypatch.setattr(BSplineSolver, "_compute_Z_operator", spy)
    return calls


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    with TestClient(server.app) as c:
        yield c


def test_the_solve_response_carries_no_current_along():
    """The payload runs to hundreds of kB on a many-wire design and the app
    re-solves on every knob move: it is kept under the solve_id, never sent."""
    out = server.solve(_invvee(28.47))
    assert "current_along" not in out and "_current_along" not in out
    assert out["solve_id"] in server._CURRENT_ALONG_CACHE
    # A cache hit neither: the cached response was stored without it.
    again = server.solve(_invvee(28.47))
    assert again["cache_hit"] and "current_along" not in again


def test_the_route_answers_from_the_solve_with_no_fill(fills, client):
    """`/current_along` for the solve on screen is a lookup: per design wire
    its samples on s (``sample_arc``) with the basis that produced them, the
    common grid's indices, the junctions and the ports, port 0's current at
    the feed; and nothing filled."""
    req = _invvee(28.41)
    out = server.solve(req)
    assert fills, "the solve itself fills"
    fills.clear()
    r = client.post("/current_along", json={**req, "solve_id": out["solve_id"]})
    assert r.status_code == 200
    got = r.json()
    assert fills == []
    assert got["solve_id"] == out["solve_id"]
    ca = got["current_along"]
    assert ca["basis"] == "bs2" and ca["staircase"] is False
    assert ca["points"] == cc.DEFAULT_POINTS
    assert ca["segments"] == sum(len(w["knot_positions"]) - 1 for w in out["wires"])
    (w,) = ca["wires"]
    s = np.asarray(w["sample_arc"])
    assert s[0] == 0 and s[-1] == pytest.approx(w["length_m"], rel=5e-6)
    assert np.all(np.diff(s) >= 0)
    assert len(w["currents_re"]) == len(w["currents_im"]) == s.size
    assert len(w["grid_index"]) == ca["points"]
    np.testing.assert_allclose(
        s[w["grid_index"]], np.linspace(0, w["length_m"], ca["points"]), rtol=5e-6
    )
    (port,) = ca["ports"]
    assert port["wire"] == 0 and port["s"] == pytest.approx(w["length_m"] / 2)
    i_feed = complex(*ca["i_feed"])
    z = complex(out["z_in_re"], out["z_in_im"])
    assert abs(i_feed * z - 1) < 1e-5  # the current a 1 V source drives
    # Rounded for the chart: six significant digits, no more.
    for v in [*w["currents_re"], *w["currents_im"], *w["sample_arc"]]:
        assert v == float(f"{v:.6g}")


def test_a_miss_solves_again_and_a_moved_body_solves_nothing(fills, client):
    req = _invvee(28.43)
    sid = server.solve(req)["solve_id"]
    kept = server._CURRENT_ALONG_CACHE.pop(sid)
    fills.clear()
    r = client.post("/current_along", json={**req, "solve_id": sid}).json()
    assert r["solve_id"] == sid and fills, "an aged-out payload is solved again"
    assert server._CURRENT_ALONG_CACHE[sid] == kept
    # A body that has moved on since the solve on screen: another antenna's
    # currents must not land under its name, so nothing runs.
    server._CURRENT_ALONG_CACHE.pop(sid)
    fills.clear()
    moved = client.post(
        "/current_along", json={**_invvee(28.44), "solve_id": sid}
    ).json()
    assert moved == {"solve_id": sid, "moved": True}
    assert fills == []


def test_the_payload_cache_holds_a_byte_budget_and_refuses_a_nan(monkeypatch):
    monkeypatch.setattr(
        server, "_CURRENT_ALONG_CACHE", type(server._CURRENT_ALONG_CACHE)()
    )
    monkeypatch.setattr(server, "_CURRENT_ALONG_CACHE_BYTES", 250)
    for k in range(4):
        server._remember_current_along(f"sid-{k}", {"basis": "bs2", "pad": [0.5] * 20})
    # About 100 bytes each: the oldest go, the newest stays whatever its size.
    assert list(server._CURRENT_ALONG_CACHE) == ["sid-2", "sid-3"]
    server._remember_current_along("big", {"pad": [0.5] * 500})
    assert list(server._CURRENT_ALONG_CACHE) == ["big"]
    server._remember_current_along("nan", {"i_feed": [math.nan, 0.0]})
    assert b"not finite numbers" in server._CURRENT_ALONG_CACHE["nan"]


def test_an_engine_without_a_basis_is_refused_without_a_solve(monkeypatch, client):
    name = next(iter(server._BACKEND_NAME.values()))
    backend = next(iter(server._BACKEND_NAME))
    monkeypatch.setattr(server, "_external_backend", lambda _b: backend)
    req = {**_invvee(28.45), "solver": name}
    r = client.post("/current_along", json=req).json()
    assert "read off a momwire basis" in r["current_along"]["refused"]


def test_a_solve_outside_the_server_reads_no_currents(monkeypatch):
    """A sweep point, an optimizer eval: `momwire_solve` without the box open
    computes nothing for the view."""
    calls: list[int] = []
    monkeypatch.setattr(adapter, "_current_along", lambda *a: calls.append(1))
    out = server.example_for("dipoles.invvee").momwire_solve(_invvee(28.46))
    assert out["z_in_re"] > 0 and calls == []


def test_the_payload_spends_fewer_points_per_wire_on_a_big_design():
    class Many(AntennaBuilder):
        default_params = MappingProxyType(
            {"freq": F, "design_freq": F, "nominal_nsegs": 4}
        )

        def build_wires(self):
            return [
                _w((0, -5, 0), (0, 5, 0), (1 + 0j) if k == 0 else None, n=3)
                if k == 0
                else _w((k * 0.5, -1, 0), (k * 0.5, 1, 0), n=3)
                for k in range(40)
            ]

    b = Many()
    eng = MomwireEngine(b)
    eng.impedance()
    ca = adapter._current_along(eng, b)
    assert ca["points"] == adapter._CURRENT_ALONG_BUDGET // 40
    assert len(ca["wires"]) == 40


def test_the_payload_says_why_when_it_cannot_read_the_currents(monkeypatch):
    b = Dipole()
    eng = MomwireEngine(b)
    eng.impedance()

    def refuse(*a, **k):
        raise cc.CurrentsRefused("solved wire 1, edge 1 lies on no wire of the design")

    monkeypatch.setattr(cc, "capture", refuse)
    assert adapter._current_along(eng, b) == {
        "refused": "solved wire 1, edge 1 lies on no wire of the design"
    }


def test_an_unexpected_failure_is_the_views_refusal_not_the_solves(monkeypatch, client):
    """The view is optional: a bug placing the currents refuses it and the
    solve still answers."""

    def boom(*a, **k):
        raise IndexError("an index the mapping did not expect")

    monkeypatch.setattr(adapter, "_current_along", boom)
    req = _invvee(28.31)
    out = server.solve(req)
    assert out["z_in_re"] > 0
    r = client.post("/current_along", json={**req, "solve_id": out["solve_id"]})
    assert r.json()["current_along"] == {
        "refused": "the currents could not be placed: IndexError"
    }


def test_a_failed_re_solve_is_the_routes_refusal(monkeypatch):
    """On a miss the route solves again; a solve that raises answers the
    view's refusal, never a server error."""
    from fastapi.testclient import TestClient

    body = {
        "geometry": "dipoles.invvee",
        "measurement_freq_mhz": 28.29,
        "design_freq_mhz": 28.29,
        "momwire_model": "bs2",
    }

    def boom(*a, **k):
        raise RuntimeError("the solver fell over")

    monkeypatch.setattr(server, "_solve_uncached", boom)
    r = TestClient(server.app).post("/current_along", json=body)
    assert r.status_code == 200
    got = r.json()["current_along"]
    assert "refused" in got and "fell over" in got["refused"]


# ── the in-app current convergence: the density ladder's own solves ──────


def _density_stream(client, req: dict, values: list, **extra) -> list[dict]:
    r = client.post(
        "/param_sweep",
        json={**req, "param": "n_per_wire", "values": values, **extra},
    )
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


def test_the_ladder_reads_each_rungs_currents_off_its_own_solve(fills, client):
    """`/param_sweep` with ``currents`` on the density ladder: each rung's
    record carries the payload `/current_along` serves, read off that
    rung's one solve; the ladder fills once per rung, as it does without
    the currents."""
    req = _invvee(28.52)
    fills.clear()
    plain = _density_stream(client, req, [5, 9, 15])
    n_plain = len(fills)
    fills.clear()
    recs = _density_stream(client, _invvee(28.53), [5, 9, 15], currents=True)
    rungs = [r for r in recs if "value" in r]
    assert recs[-1].get("done") is True and "current_along" not in plain[0]
    assert len(fills) == n_plain == len(rungs) == 3
    for r in rungs:
        ca = r["current_along"]
        assert ca["basis"] == "bs2" and ca["segments"] == r["n_seg"]
        (w,) = ca["wires"]
        assert len(w["grid_index"]) == ca["points"]
    segs = [r["current_along"]["segments"] for r in rungs]
    assert segs == sorted(segs) and len(set(segs)) == 3


def test_a_ladder_on_an_engine_without_a_basis_says_so_without_a_solve_more(
    monkeypatch,
):
    backend = next(iter(server._BACKEND_NAME))
    monkeypatch.setattr(server, "_external_backend", lambda _r: backend)
    calls: list[int] = []

    def z_only(req, cancel=None):
        calls.append(1)
        return 50 + 0j, None, {"n_seg": 21, "fed_seg_m": 0.1}

    monkeypatch.setattr(server, "_solve_z_only", z_only)
    z, _f, mesh, payload = server._solve_z_and_currents(_invvee(28.54))
    assert calls == [1] and z == 50
    assert "read off a momwire basis" in payload["refused"]
    assert payload["refused"].startswith(server._BACKEND_NAME[backend])


@pytest.mark.parametrize(
    "extra",
    [
        {"param": "base", "values": [6.5, 7.0]},
        {"currents": "yes"},
        {"metric": an.to_data(an.FILL_TIME)},
    ],
)
def test_currents_ride_only_a_plain_density_density_stream(client, extra):
    body = {**_invvee(28.55), "param": "n_per_wire", "values": [5, 9]}
    body.update({"currents": True, **extra})
    r = client.post("/param_sweep", json=body)
    assert r.status_code == 422, r.text
    assert "currents" in r.json()["detail"]


# ── the app's chart: offered, and the CLI's numbers (AK#2467 part 2) ─────


def _workbench(design: str, a: an.Analysis) -> dict:
    from antennaknobs.web import analyses_offer as ao
    from antennaknobs.web.examples import example_for

    req = {"geometry": design, "variant": "default"}
    b = ao.builder_for(example_for(design).builder_cls, req)
    return ao.workbench(a, b, req)


def test_the_workbench_offers_the_currents_view_on_the_density_ladder():
    w = _workbench("dipoles.invvee", an.current_convergence())
    assert w["runs"] is True and w["kind"] == "knob", w
    assert w["views"] == ["Currents"]
    assert w["values"] == list(ar.density_rungs(an.Sweep(an.DENSITY))[0])


def test_the_workbench_refuses_the_currents_view_off_the_ladder_as_the_cli_does():
    alone = an.Analysis("x", an.Sweep("base", lo=6.5, hi=7.5), views=(an.Currents(),))
    w = _workbench("dipoles.invvee", alone)
    assert w["runs"] is False
    assert ar._CURRENTS_OFF_DENSITY in w["why"]
    beside = an.Analysis(
        "y", an.Sweep("base", lo=6.5, hi=7.5), views=(an.Rx(), an.Currents())
    )
    assert _workbench("dipoles.invvee", beside)["views"] == ["Rx"]


def _generator():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "scripts"
    spec = importlib.util.spec_from_file_location(
        "gen_current_convergence_fixture",
        path / "gen_current_convergence_fixture.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _app_rel_l2(rungs: list[dict]) -> list[tuple[int, float]]:
    """The app's arithmetic (lib/currentAlong.ts relL2) over streamed rungs:
    each against the finest, on the served common grid (``grid_index``), by
    the trapezoid in s."""

    def on_grid(p):
        out = []
        for w in p["wires"]:
            v = np.array(w["currents_re"]) + 1j * np.array(w["currents_im"])
            out.append(
                (
                    np.linspace(0, 1, len(w["grid_index"])) * w["length_m"],
                    v[w["grid_index"]],
                )
            )
        return out

    def trap(y, x):
        return float(np.sum(0.5 * (y[1:] + y[:-1]) * np.diff(x)))

    ref = on_grid(rungs[-1]["current_along"])
    den = sum(trap(np.abs(v) ** 2, s) for s, v in ref)
    out = []
    for r in rungs:
        mine = on_grid(r["current_along"])
        num = sum(
            trap(np.abs(a - b) ** 2, s)
            for (s, a), (_s, b) in zip(mine, ref, strict=True)
        )
        out.append((r["current_along"]["segments"], math.sqrt(num / den)))
    return out


#: The served payload's six significant digits, against the CLI's doubles.
_SIG6 = 1e-4
#: That rounding is an absolute error on a rel L2, whatever its size: up to
#: 1.3e-7 on the 0.111.0 ladder and 1.7e-7 on 0.112.0's, where it passes
#: 1e-4 of the smallest rung (1.2e-3). Unrounded, the two agree to 1e-13.
_SIG6_FLOOR = 5e-7


def test_the_fixture_is_the_cli_today_and_the_app_reads_the_cli_numbers():
    """The frontend fixture's CLI numbers are a fresh `analyze` run's, and
    the app's arithmetic over a fresh `/param_sweep` stream of the same
    design, cell and ladder reads them: every rung's rel L2 and the slope."""
    gen = _generator()
    doc = json.loads(gen.OUT.read_text())
    fresh = gen.cli()
    assert doc["ladder"] == gen.ladder()
    assert [r["N"] for r in doc["cli"]["rows"]] == doc["ladder"]
    for want, got in zip(doc["cli"]["rows"], fresh["rows"], strict=True):
        assert want["N_ach"] == got["N_ach"]
        assert want["rel_L2"] == pytest.approx(got["rel_L2"], rel=1e-9, abs=1e-15)
        assert want["mesh_step"] == got["mesh_step"]
    assert doc["cli"]["slope"] == pytest.approx(fresh["slope"], rel=1e-9)
    for rungs in (doc["rungs"], gen.stream(doc["ladder"])):
        # Each rung's mesh step (AK#2472), the app's as the CLI prints it.
        assert [
            "; ".join(f"{s['wire']}: {s['from']}→{s['to']}" for s in r["mesh_step"])
            for r in rungs
        ] == [row["mesh_step"] for row in fresh["rows"]]
        app = _app_rel_l2(rungs)
        for (n_ach, e), row in zip(app, fresh["rows"], strict=True):
            assert n_ach == row["N_ach"]
            assert e == pytest.approx(row["rel_L2"], rel=_SIG6, abs=_SIG6_FLOOR)
        slope = cc.order([(0, n, e) for n, e in app])
        assert slope == pytest.approx(fresh["slope"], abs=1e-3)
