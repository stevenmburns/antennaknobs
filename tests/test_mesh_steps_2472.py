"""Mesh steps on a density ladder (AK#2472, option 3).

A short wire's solved count moves only when a rung crosses a threshold, so a
ladder can plateau and then jump where the short wire changes model (the
delta loop's 0.1 m feed wire: 1 segment through N = 34, 3 from N = 48).
The ladder labels those rungs. The rule is `mesh_steps.mesh_step`, held here
directly; then the counts it reads (the engine's SOLVED counts, after its
parity coercion), the CLI's table and CSV, the web stream, and the two real
gates: the delta loop marks exactly N = 48, and a plain dipole marks
nothing, on the CLI and in the app alike.
"""

from __future__ import annotations

import csv
import json
from types import MappingProxyType

import momwire
import pytest
from fastapi.testclient import TestClient

from antennaknobs import AntennaBuilder, WireSpec
from antennaknobs import analyses as an
from antennaknobs import analysis_run as ar
from antennaknobs.cli import cli
from antennaknobs.engines.momwire import MomwireEngine
from antennaknobs.mesh_steps import (
    NOTE,
    MeshStep,
    WireCount,
    ladder_steps,
    mesh_step,
    solved_wire_segments,
    steps_text,
)
from antennaknobs.network import Wire
from antennaknobs.web import server

DELTA = "loops.delta_loop"
#: One straight wire fed at the vertex between its two arms: a plain dipole
#: (the default split of the doublet is the centre-fed half wave).
DIPOLE = "dipoles.two_wire_doublet"
LADDER = list(ar.density_rungs(an.Sweep(an.DENSITY))[0])


def _w(label: str, n: int, hosts: bool = False) -> WireCount:
    return WireCount(label, n, hosts)


# ── the rule ─────────────────────────────────────────────────────────────


def test_one_segment_to_three_is_a_step():
    got = mesh_step([_w("wire 4", 1, True)], [_w("wire 4", 3, True)])
    assert got == [MeshStep("wire 4", 1, 3)]
    assert steps_text(got) == "wire 4: 1→3"


def test_several_segments_back_to_one_is_a_step_on_any_wire():
    assert mesh_step([_w("w", 2)], [_w("w", 1)]) == [MeshStep("w", 2, 1)]
    assert mesh_step([_w("w", 1)], [_w("w", 2)]) == [MeshStep("w", 1, 2)]


def test_a_parity_flip_on_a_wire_whose_parity_places_an_attachment_is_a_step():
    assert mesh_step([_w("feed", 4, True)], [_w("feed", 5, True)]) == [
        MeshStep("feed", 4, 5)
    ]
    assert mesh_step([_w("feed", 7, True)], [_w("feed", 10, True)]) == [
        MeshStep("feed", 7, 10)
    ]


def test_a_parity_flip_on_an_unattached_wire_is_refinement_not_a_step():
    # A long unfed wire's count follows the density with any parity: it
    # flips at almost every rung, and nothing sits at its middle.
    assert mesh_step([_w("arm", 12)], [_w("arm", 17)]) == []


def test_two_to_four_and_three_to_five_are_refinement():
    assert mesh_step([_w("feed", 2, True)], [_w("feed", 4, True)]) == []
    assert mesh_step([_w("feed", 3, True)], [_w("feed", 5, True)]) == []
    assert mesh_step([_w("w", 1)], [_w("w", 1)]) == []


def test_every_changed_wire_is_named_in_wire_order():
    before = [_w("wire 1", 12), _w("wire 2", 1, True), _w("wire 3", 1), _w("w4", 3)]
    after = [_w("wire 1", 17), _w("wire 2", 3, True), _w("wire 3", 2), _w("w4", 5)]
    got = mesh_step(before, after)
    assert got == [MeshStep("wire 2", 1, 3), MeshStep("wire 3", 1, 2)]
    assert steps_text(got) == "wire 2: 1→3; wire 3: 1→2"


def test_nothing_is_compared_without_both_rungs_or_with_another_wire_list():
    one = [_w("a", 1)]
    assert mesh_step(None, one) == [] and mesh_step(one, None) == []
    assert mesh_step(one, [_w("a", 3), _w("b", 3)]) == []
    assert steps_text([]) == "" and steps_text(None) == ""


def test_the_ladder_holds_each_rung_to_the_last_one_read():
    a, b, c = [_w("f", 1, True)], [_w("f", 1, True)], [_w("f", 3, True)]
    assert ladder_steps([a, b, c]) == [[], [], [MeshStep("f", 1, 3)]]
    # A rung that could not say is None, and the next is held to the one
    # before it, so a step is never lost behind it.
    assert ladder_steps([a, None, c]) == [[], None, [MeshStep("f", 1, 3)]]
    assert ladder_steps([None, a]) == [None, []]


# ── the counts: what each engine SOLVED ──────────────────────────────────

F = 299.792458 / 20
SPEC = WireSpec(radius=0.001)


class GapDipole(AntennaBuilder):
    """Two 5 m arms of 4 and 5 segments, unfed and unnamed, joined by a
    10 cm fed gap wire authored with ONE segment."""

    default_params = MappingProxyType(
        {"freq": F, "design_freq": F, "nominal_nsegs": 15}
    )

    def build_wires(self):
        return [
            Wire((0, -5.05, 5), (0, -0.05, 5), 4, None, None, SPEC),
            Wire((0, -0.05, 5), (0, 0.05, 5), 1, 1 + 0j, None, SPEC),
            Wire((0, 0.05, 5), (0, 5.05, 5), 5, None, None, SPEC),
        ]


@pytest.mark.parametrize(
    ("solver", "kw", "gap"),
    [
        # Odd parity keeps a 1; even parity coerces the fed wire to 2.
        (momwire.BSplineSolver, {}, 1),
        (momwire.RazorSolver, {"nec5_quadrature": True}, 2),
    ],
)
def test_the_counts_are_the_engines_solved_counts_after_coercion(solver, kw, gap):
    b = GapDipole()
    eng = MomwireEngine(b, solver=solver, solver_kwargs=kw)
    eng.impedance()
    got = solved_wire_segments(eng, b)
    assert got == [
        WireCount("wire 1", 4, False),
        WireCount("wire 2", gap, True),
        WireCount("wire 3", 5, False),
    ]
    # They are what the engine meshed: the density study's N achieved.
    assert sum(c.n for c in got) == sum(int(sum(e)) for e in eng._edge_segments)


def test_an_engine_without_the_coercion_seam_cannot_say():
    class Opaque:
        pass

    assert solved_wire_segments(Opaque(), GapDipole()) is None


# ── the real case: the delta loop's feed wire, and a plain dipole ────────


def _analyze(monkeypatch, capsys, tmp_path, design, analysis, csv_name=None):
    got: list = []
    inner = ar.run

    def wrapped(*args, **kwargs):
        out = inner(*args, **kwargs)
        got.append(out)
        return out

    monkeypatch.setattr(ar, "run", wrapped)
    argv = ["analyze", "--builder", design, "--engine", "momwire:bs2"]
    argv += ["--analysis", analysis, "--fn", str(tmp_path / "a.png")]
    if csv_name is not None:
        argv += ["--csv", str(tmp_path / csv_name)]
    cli(argv)
    (out,) = got
    return out, capsys.readouterr().out


def _marked(steps) -> dict[int, str]:
    return {n: steps_text(s) for n, s in zip(LADDER, steps, strict=True) if s}


def test_the_cli_marks_the_delta_loops_feed_wire_at_n48_only(
    monkeypatch, capsys, tmp_path
):
    out, text = _analyze(monkeypatch, capsys, tmp_path, DELTA, "convergence")
    (steps,) = out["mesh_steps"].values()
    assert _marked(steps) == {48: "wire 4: 1→3"}
    rows = [ln for ln in text.splitlines() if ln.strip().startswith(("34 ", "48 "))]
    assert rows[0].rstrip().endswith("0.0005")  # an unmarked row is as it was
    assert rows[1].rstrip().endswith("  wire 4: 1→3")
    assert "  mesh step" in text and NOTE in text


def test_the_currents_table_and_csv_name_the_step(monkeypatch, capsys, tmp_path):
    out, text = _analyze(
        monkeypatch, capsys, tmp_path, DELTA, "current convergence", "c.csv"
    )
    line48 = next(ln for ln in text.splitlines() if ln.startswith("    48 "))
    assert line48.endswith("  wire 4: 1→3")
    by_n: dict[str, set] = {}
    with (tmp_path / "c.csv").open() as f:
        for row in csv.DictReader(f):
            by_n.setdefault(row["N"], set()).add(row["mesh_step"])
    assert by_n == {str(n): {"wire 4: 1→3" if n == 48 else ""} for n in LADDER}, by_n


def test_the_cli_marks_nothing_on_a_plain_dipole(monkeypatch, capsys, tmp_path):
    out, text = _analyze(monkeypatch, capsys, tmp_path, DIPOLE, "convergence")
    (steps,) = out["mesh_steps"].values()
    assert len(steps) == len(LADDER) and not any(steps)
    assert NOTE not in text


@pytest.fixture(scope="module")
def client():
    with TestClient(server.app) as c:
        yield c


def _ladder(client, design: str, **extra) -> list[dict]:
    r = client.post(
        "/param_sweep",
        json={
            "geometry": design,
            "momwire_model": "bs2",
            "ground": True,
            "ground_model": "sommerfeld",
            "param": "n_per_wire",
            "values": LADDER,
            **extra,
        },
    )
    assert r.status_code == 200, r.text
    recs = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    assert recs[-1].get("done") is True
    return [x for x in recs if "value" in x]


@pytest.mark.parametrize("currents", [False, True])
def test_the_app_marks_the_delta_loop_at_n48_only_as_the_cli_does(client, currents):
    rungs = _ladder(client, DELTA, **({"currents": True} if currents else {}))
    assert [r["value"] for r in rungs] == LADDER
    marked = {r["value"]: r["mesh_step"] for r in rungs if r["mesh_step"]}
    assert marked == {48: [{"wire": "wire 4", "from": 1, "to": 3}]}
    assert all(r["mesh_step"] == [] for r in rungs if r["value"] != 48)


def test_the_app_marks_nothing_on_a_plain_dipole(client):
    rungs = _ladder(client, DIPOLE)
    assert len(rungs) == len(LADDER)
    assert all(r["mesh_step"] == [] for r in rungs)


def test_a_knob_sweep_carries_no_mesh_step(client):
    r = client.post(
        "/param_sweep",
        json={"geometry": DIPOLE, "param": "long_ft", "values": [17.0, 17.2]},
    )
    assert r.status_code == 200, r.text
    recs = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    assert any("value" in x for x in recs)
    assert not any("mesh_step" in x for x in recs)


def test_sweep_param_nominal_nsegs_prints_the_same_column(capsys, tmp_path):
    cli(
        ["sweep", "--builder", DELTA, "--param", "nominal_nsegs",
         "--engine", "momwire:bs2", "--fn", str(tmp_path / "s.png")]
    )  # fmt: skip
    text = capsys.readouterr().out
    marked = [ln for ln in text.splitlines() if ln.rstrip().endswith("→3")]
    assert len(marked) == 1 and marked[0].split()[0] == "48"
    assert marked[0].rstrip().endswith("  wire 4: 1→3") and NOTE in text
