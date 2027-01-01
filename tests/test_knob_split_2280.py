"""AK#2280: the split optimizer strategy, and the kept port Y under it.

What could go wrong and stay quiet: a Y served for wires it was not solved
for, a knob taken for a circuit knob that moves a wire, and a split answer no
full solve reproduces. Each has a test that plants the fault and asserts the
run notices, beside the ones that hold the sound run to the stock solve.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from types import MappingProxyType

import numpy as np
import pytest
from fastapi.testclient import TestClient

from antennaknobs import AntennaBuilder, band_opt, knob_split
from antennaknobs.cli import cli, get_builder, make_engine_factory
from antennaknobs.network import (
    Driven,
    Network,
    PortOnWire,
    PortVirtual,
    Transformer,
    TwoPort,
    Wire,
)
from antennaknobs.web import optimize_bands as ob
from antennaknobs.web import server
from antennaknobs.web.optimize_bands import BandsRefused, optimize_bands, parse_bands
from antennaknobs.wire_catalog import WireSpec

TRAP = "multiband.trap_dipole"
BANDS = [{"freq": 14.15}, {"freq": 28.4}]


class _Core:
    """A core whose permeability is a knob: opaque to the derivative."""

    def __init__(self, mu):
        self.mu = mu

    def __eq__(self, other):
        return isinstance(other, _Core) and other.mu == self.mu

    def __hash__(self):
        return hash(self.mu)

    def impedance(self, f_mhz):
        return 1j * 0.4 * f_mhz * self.mu


class Plain(AntennaBuilder):
    """A dipole behind a series LC and a transformer, its knobs misnamed on
    purpose: ``wire_m`` is a capacitor and ``tuner_c_pF`` a length."""

    default_params = MappingProxyType(
        {
            "design_freq": 14.0,
            "freq": 14.0,
            "nominal_nsegs": 9,
            "wire_m": 220.0,
            "coil_uH": 1.0,
            "tuner_c_pF": 10.4,
            "core_mu": 200.0,
            # A wire that moves only for a value no probe lands on.
            "snap": 0.1,
        }
    )

    def build_wires(self):
        half = self.tuner_c_pF / 2
        if 0.3 < self.snap < 0.45:
            half *= 1.1
        return [Wire((0.0, -half, 10.0), (0.0, half, 10.0), name="feed")]

    def build_network(self):
        c = self.wire_m * (1.0 + 0.5 * self.snap) * 1e-12
        return Network(
            ports={
                "feed": PortOnWire("feed"),
                "rig": PortVirtual("rig"),
                "m": PortVirtual("m"),
            },
            branches=[
                TwoPort("m", "feed", l=self.coil_uH * 1e-6, c=c),
                Transformer("rig", "m", n=1.0, core=_Core(self.core_mu)),
            ],
            sources=[Driven("rig")],
        )


def _each(builder, **kw):
    """`Plain`'s wires with one field of each changed."""
    return [w._replace(**kw) for w in Plain.build_wires(builder)]


def _ported(builder):
    net = Plain.build_network(builder)
    ports = net.ports | {"feed": PortOnWire("feed", at=0.4)}
    return Network(ports=ports, branches=net.branches, sources=net.sources)


FREE = {
    "wire_m": (60.0, 600.0),
    "coil_uH": (0.1, 4.0),
    "tuner_c_pF": (9.0, 12.0),
    "core_mu": (50.0, 400.0),
    "snap": (0.0, 1.0),
}


def _setup(builder, free, eng="momwire:razor2p"):
    """(base, free, sweep_fn, split) on one engine, each with its builder."""
    f = make_engine_factory(eng, None)
    base = {n: float(getattr(builder, n)) for n in free}
    rows = [{"name": n, "min": a, "max": b} for n, (a, b) in free.items()]
    return (
        base,
        rows,
        band_opt.builder_sweep_fn(type(builder)(), f, 50.0),
        knob_split.builder_split(builder, f, 50.0),
    )


def _classify(split, base, rows):
    lo = np.array([r["min"] for r in rows])
    span = np.array([r["max"] for r in rows]) - lo
    names = [r["name"] for r in rows]
    u0 = (np.array([base[n] for n in names]) - lo) / span

    def req_at(u):
        x = lo + np.asarray(u) * span
        return dict(zip(names, map(float, x), strict=True))

    return split.classify(req_at, names, u0), req_at, u0


TRAP_FREE = {
    "trap_L_uH": (3.0, 7.0),
    "trap_C_pF": (4.0, 9.0),
    "outer_arm_m": (0.9, 1.8),
}


# --- what a knob touches ---------------------------------------------------


def test_a_knob_is_classed_by_what_it_touches_not_by_its_name():
    base, rows, _f, split = _setup(
        Plain(), {k: v for k, v in FREE.items() if k != "snap"}
    )
    kinds, _r, _u = _classify(split, base, rows)
    assert {k: v["kind"] for k, v in kinds.items()} == {
        "wire_m": "circuit",
        "coil_uH": "circuit",
        "core_mu": "circuit",
        "tuner_c_pF": "geometry",
    }


@pytest.mark.parametrize(
    "eng", ["momwire:bs2", "momwire:razor2p", "momwire:sinusoidal"]
)
def test_the_kept_y_answers_as_a_fresh_build_bit_for_bit(eng):
    base, rows, sweep, split = _setup(get_builder(TRAP)(), TRAP_FREE, eng)
    freqs = [14.15, 28.4]
    assert split.sweep(base, freqs)["built"]
    moved = base | {"trap_L_uH": 4.1, "trap_C_pF": 7.7}
    got = split.sweep(moved, freqs)
    assert not got["built"] and split.builds == 1
    assert got["zs"].tobytes() == np.asarray(sweep(moved, freqs)["zs"]).tobytes()


def test_a_moved_wire_is_never_answered_from_the_kept_y():
    base, rows, sweep, split = _setup(get_builder(TRAP)(), TRAP_FREE)
    before = split.sweep(base, [14.15])["zs"]
    for outer in (1.3001, 1.4):
        moved = base | {"outer_arm_m": outer}
        got = split.sweep(moved, [14.15])
        assert got["built"]
        assert np.array_equal(got["zs"], np.asarray(sweep(moved, [14.15])["zs"]))
        assert not np.array_equal(got["zs"], before)
    # Back at the first wires with the network moved as well.
    with pytest.raises(knob_split.GeometryMoved):
        split.sweep(base | {"outer_arm_m": 1.7}, [14.15], may_build=False)


@pytest.mark.parametrize(
    "what", ["radius", "segments", "material", "port", "c", "freq"]
)
def test_everything_a_build_reads_is_in_the_fingerprint(what):
    """Each thing the solved Y depends on, moved alone, changes the key; a
    network value does not."""
    change = {
        "radius": {"build_wires": lambda s: _each(s, spec=WireSpec(radius=2e-3))},
        "segments": {"build_wires": lambda s: _each(s, n_seg=13)},
        "material": {"build_wire_material": lambda _s: ("copper", 5.8e7)},
        "port": {"build_network": _ported},
        "c": {"c_light_mhz_m": 299.8},
        "freq": {},
    }[what]
    b, other = Plain(), type("Other", (Plain,), change)()
    key = knob_split.geometry_key(b, b.build_network())
    b.coil_uH = 2.5
    assert knob_split.geometry_key(b, b.build_network()) == key
    if what == "freq":
        other.freq = 14.2
    assert knob_split.geometry_key(other, other.build_network()) != key


# --- the search ------------------------------------------------------------


def _run(builder, free, eng="momwire:razor2p", bands=BANDS, **kw):
    base, rows, sweep, split = _setup(builder, free, eng)
    return optimize_bands(
        base, rows, parse_bands(bands), sweep_fn=sweep,
        strategy="split", split=split, **kw,
    ), sweep  # fmt: skip


def test_an_object_known_only_by_its_address_has_no_fingerprint():
    """A freed object's address is handed to the next one, so a repr that
    prints it can match an object with another value."""
    from antennaknobs.knob_split import _plain

    assert _plain([1.5, ("a", None), np.array([1.0])])
    for v in (object(), [object()], np.array([object()])):
        with pytest.raises(TypeError, match="value fingerprint"):
            _plain(v)


def test_split_matches_the_joint_answer_on_far_fewer_builds():
    base, rows, sweep, _s = _setup(get_builder(TRAP)(), TRAP_FREE)
    joint = optimize_bands(base, rows, parse_bands(BANDS), sweep_fn=sweep)
    res, _f = _run(get_builder(TRAP)(), TRAP_FREE)
    assert res["objective_after"] <= joint["objective_after"] * 1.001
    assert res["n_solves"] < 0.6 * joint["n_solves"]
    assert {k: v["kind"] for k, v in res["knob_kinds"].items()} == {
        "trap_L_uH": "circuit",
        "trap_C_pF": "circuit",
        "outer_arm_m": "geometry",
    }
    # The reported answer is the stock solve's own.
    zs = np.asarray(sweep(res["params"], [14.15, 28.4])["zs"])[:, 0]
    for z, b in zip(zs, res["bands_after"], strict=True):
        assert complex(b["z_re"], b["z_im"]) == pytest.approx(z, rel=1e-9)
    # The default names no strategy: nothing of its answer's shape moved.
    assert not {"strategy", "knob_kinds", "n_circuit", "notes"} & set(joint)


def test_circuit_knobs_alone_take_one_build_and_the_check():
    res, _f = _run(get_builder(TRAP)(), {k: TRAP_FREE[k] for k in list(TRAP_FREE)[:2]})
    assert res["n_solves"] == 2 and res["n_circuit"] > 10
    assert res["converged"]


def test_geometry_knobs_alone_run_the_joint_search_point_for_point():
    free = {"outer_arm_m": (0.9, 1.8), "length_factor": (0.9, 1.1)}
    base, rows, sweep, _s = _setup(get_builder(TRAP)(), free)
    joint = optimize_bands(base, rows, parse_bands(BANDS), sweep_fn=sweep)
    res, _f = _run(get_builder(TRAP)(), free)
    assert res["params"] == joint["params"]
    assert res["n_solves"] == joint["n_solves"]
    assert "no circuit knobs" in res["notes"][0]


def test_an_engine_that_keeps_no_y_runs_the_joint_search_and_says_so():
    base, rows, sweep, _s = _setup(get_builder(TRAP)(), TRAP_FREE)
    res = optimize_bands(
        base, rows, parse_bands(BANDS), sweep_fn=sweep, strategy="split", max_evals=8
    )
    assert "does not keep its port Y" in res["notes"][0]
    assert res["method"].startswith("slsqp")


PLAIN_BANDS = [{"freq": 13.9}, {"freq": 14.3}]


def test_a_knob_that_moves_a_wire_between_the_probes_is_caught_in_the_run():
    """``snap`` is a circuit knob at every probe and moves the wire between
    two of them, where this start puts it."""
    b = Plain()
    b.snap = 0.2
    free = {"snap": (0.0, 1.0), "coil_uH": FREE["coil_uH"]}
    res, sweep = _run(b, free, bands=PLAIN_BANDS)
    if not res["notes"]:
        pytest.fail("the search never met the moved wire: the test proves nothing")
    assert res["knob_kinds"]["snap"]["kind"] == "geometry"
    assert res["knob_kinds"]["coil_uH"]["kind"] == "circuit"
    assert "snap moved the wires" in res["notes"][0]
    zs = np.asarray(sweep(res["params"], [13.9, 14.3])["zs"])[:, 0]
    for z, r in zip(zs, res["bands_after"], strict=True):
        assert complex(r["z_re"], r["z_im"]) == pytest.approx(z, rel=1e-9)


def test_a_blind_fingerprint_is_caught_by_the_solvers_own_inputs(monkeypatch):
    """The design's fingerprint stuck at one value: what the engine hands its
    solver still tells the wire knob apart."""
    monkeypatch.setattr(knob_split, "geometry_key", lambda *_a: b"same")
    base, rows, _f, split = _setup(get_builder(TRAP)(), TRAP_FREE)
    kinds, _r, _u = _classify(split, base, rows)
    assert kinds["outer_arm_m"]["kind"] == "geometry"
    assert kinds["trap_L_uH"]["kind"] == "circuit"


def test_a_stale_y_cannot_reach_the_answer(monkeypatch):
    """Both guards blinded, so a wire knob IS searched on a stale Y: the
    answer's full solve disagrees and the joint search replaces the run."""
    monkeypatch.setattr(knob_split, "geometry_key", lambda *_a: b"same")
    monkeypatch.setattr(
        knob_split.PortYCache,
        "classify",
        lambda _s, _r, names, _u: {n: {"kind": "circuit", "why": ""} for n in names},
    )
    res, sweep = _run(get_builder(TRAP)(), TRAP_FREE)
    assert "did not reproduce a full solve" in res["notes"][-1]
    base, rows, _f, _s = _setup(get_builder(TRAP)(), TRAP_FREE)
    joint = optimize_bands(base, rows, parse_bands(BANDS), sweep_fn=sweep)
    assert res["params"] == joint["params"]


def test_a_knob_with_no_derivative_is_differenced_and_named():
    b = Plain()
    free = {k: FREE[k] for k in ("core_mu", "coil_uH", "wire_m")}
    res, _f = _run(b, free, bands=PLAIN_BANDS)
    assert res["n_solves"] == 2
    assert any(n.startswith("core_mu: gradient by central") for n in res["notes"])
    assert not any(n.startswith("coil_uH") for n in res["notes"])


@pytest.mark.parametrize(
    "kw",
    [
        {},
        {"mean_weight": 0.0},
        {"target": 1.5},
        {"objective_form": "softmax"},
        {"objective_form": "softmax", "target": 1.5},
        {"objective_form": "clipped_sum", "target": 1.5},
        {"objective": "resonance"},
        {"objective": "match_z0"},
    ],
)
def test_the_objectives_slope_is_its_difference(kw, monkeypatch):
    """Every fold and objective: the exact gradient SLSQP is given against
    central differences of the same quantities, at points far from the
    optimum, where no band sits in a smoothing's corner."""
    kw = dict(kw)
    obj = kw.pop("objective", "swr")
    seen = []
    real = ob.minimize

    def spy(fun, x0, **opts):
        jac = opts.get("jac")
        if jac is not None:
            fs = [(fun, jac)]
            cons = opts.get("constraints") or ()
            cons = cons if isinstance(cons, (list, tuple)) else (cons,)
            fs += [(c["fun"], c["jac"]) for c in cons if "jac" in c]
            for f, df in fs:
                x = np.array(x0, float)
                x[:2] = 0.31, 0.62
                h = 1e-5
                want = []
                for j in range(len(x)):
                    e = np.zeros(len(x))
                    e[j] = h
                    want.append((np.asarray(f(x + e)) - np.asarray(f(x - e))) / (2 * h))
                want = np.array(want).T
                got = np.asarray(df(x))
                seen.append(np.max(np.abs(want)))
                np.testing.assert_allclose(
                    got.reshape(want.shape), want, atol=1e-4 * seen[-1] + 1e-7
                )
        return real(fun, x0, **opts)

    monkeypatch.setattr(ob, "minimize", spy)
    monkeypatch.setattr(ob, "_SCREEN", (1, 0))
    _run(
        get_builder(TRAP)(),
        {"trap_L_uH": (3.0, 7.0), "trap_C_pF": (4.0, 9.0)},
        bands=[{"freq": b["freq"], "objective": obj} for b in BANDS],
        **kw,
    )
    assert seen and max(seen) > 1e-3


# --- budgets, refusals, the older scipy ------------------------------------


def test_the_budget_counts_builds():
    res, _f = _run(get_builder(TRAP)(), TRAP_FREE, max_evals=6)
    # The budget's six and the answer's check.
    assert res["n_solves"] <= 7
    assert res["n_circuit"] > 20
    assert res["objective_after"] <= res["objective_before"]


def test_the_time_budget_answers_with_the_best_point_so_far():
    res, _f = _run(get_builder(TRAP)(), TRAP_FREE, time_budget_s=1e-3)
    assert res["stopped"] == "time" and not res["converged"]
    assert res["objective_after"] <= res["objective_before"]


def test_without_cobyqa_powell_runs_and_is_named(monkeypatch):
    import scipy

    monkeypatch.setattr(scipy, "__version__", "1.13.1")
    res, _f = _run(get_builder(TRAP)(), TRAP_FREE, max_evals=25)
    assert "Powell" in res["method"]
    monkeypatch.setattr(scipy, "__version__", "1.14.0")
    res, _f = _run(get_builder(TRAP)(), TRAP_FREE, max_evals=5)
    assert "COBYQA" in res["method"]


@pytest.mark.parametrize(
    "kw, words",
    [
        ({"strategy": "nested"}, "unknown strategy"),
        ({"strategy": "split", "mode": "root"}, "minimax form"),
        ({"strategy": "split", "mode": "sequential"}, "minimax form"),
    ],
)
def test_refusals_are_by_name(kw, words):
    base, rows, sweep, _s = _setup(get_builder(TRAP)(), TRAP_FREE)
    with pytest.raises(BandsRefused, match=words):
        optimize_bands(base, rows, parse_bands(BANDS), sweep_fn=sweep, **kw)


# --- the workbench and the command line ------------------------------------


def _body(**opt):
    p = server.EXAMPLES[TRAP].builder_cls.default_params
    free = [{"name": n, "min": a, "max": b} for n, (a, b) in TRAP_FREE.items()]
    return {
        "geometry": TRAP,
        **{k: v for k, v in p.items() if k != "ui_params"},
        "momwire_model": "razor2p",
        "optimize": {"free": free, "bands": BANDS, "strategy": "split"} | opt,
    }


def test_the_workbench_streams_a_split_run():
    r = TestClient(server.app).post(
        "/optimize", json=_body(), headers={"Accept": "text/event-stream"}
    )
    frames = [f for f in r.text.split("\n\n") if f.strip()]
    out = json.loads(frames[-1].split("data: ", 1)[1])
    assert frames[-1].startswith("event: result"), out
    assert out["strategy"] == "split" and out["n_circuit"] > 20
    assert out["knob_kinds"]["outer_arm_m"]["kind"] == "geometry"
    assert out["worst_swr_after"] < out["worst_swr_before"]
    shown = [f for f in frames if f.startswith("event: progress")]
    # Every build is shown, and the reductions between them are thinned.
    assert out["n_solves"] - 2 <= len(shown) < out["n_solves"] + out["n_circuit"]


@pytest.mark.parametrize(
    "opt, words",
    [
        ({"bands": None}, "strategy is a multi-band option"),
        ({"strategy": "nested"}, "unknown strategy"),
        ({"mode": "root"}, "minimax form"),
    ],
)
def test_the_workbench_refuses_by_name(opt, words):
    out = TestClient(server.app).post("/optimize", json=_body(**opt)).json()
    assert words in out.get("error", ""), out


def test_every_call_of_a_workbench_split_is_a_turn_that_can_be_stopped():
    """A call outside the session's lane would compute beside its live solve
    and outlive Cancel."""
    log = []

    class Spy:
        def __getattr__(self, name):
            def call(*_a, **kw):
                log.append((name, kw.get("cancel")))
                return name

            return call

    @contextmanager
    def turn():
        log.append("turn")
        yield "token"

    lane = server._LaneSplit(Spy(), turn)
    lane.sweep({}, [1.0], may_build=False)
    lane.classify(None, [], [])
    lane.gradient(None, [], [], [])
    lane.key_at({})
    lane.holds({}, [1.0])
    assert log == [
        "turn", ("sweep", "token"), "turn", ("classify", None), "turn",
        ("gradient", None), "turn", ("key_at", None), "turn", ("holds", None),
    ]  # fmt: skip
    public = {n for n in vars(knob_split.PortYCache) if not n.startswith("_")}
    assert public == {"sweep", "classify", "gradient", "key_at", "holds"}


def test_the_command_line_reports_the_split(capsys):
    argv = [
        "optimize",
        "--builder",
        TRAP,
        "--engine",
        "momwire:razor2p",
        "--ground",
        "free",
    ]
    bounds = [f"--bound={n}={a}:{b}" for n, (a, b) in TRAP_FREE.items()]
    cli([*argv, "--bands", "14.15,28.4", "--params", *TRAP_FREE, *bounds,
         "--strategy", "split", "--max-evals", "6"])  # fmt: skip
    out = capsys.readouterr().out
    assert "circuit knobs (solved on the kept antenna): trap_L_uH, trap_C_pF" in out
    assert "geometry knobs (each step a build): outer_arm_m" in out
    assert "evaluations took no build" in out
    with pytest.raises(SystemExit, match="--strategy is a multi-band option"):
        cli([*argv, "--params", "trap_L_uH", "--strategy", "split"])
