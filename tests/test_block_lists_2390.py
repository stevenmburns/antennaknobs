"""AK#2390: lists in mirror blocks.

``mirror_point`` takes lists of names and of points, and ``across`` on
``mirror_point``, ``mirror`` and ``both_sides`` takes a list of planes. The
gate is equivalence with the single-plane, single-point blocks the list
stands for, to the bit: the same wires in the same order, the same solved Z,
and generated Python that runs the same wires as the interpreter.

Every body here is off all three coordinate planes and is not symmetric about
any of them, so a dropped or doubled image changes the wire list, and the
truncation probe proves the comparison would see a list read as its first
plane only.
"""

from __future__ import annotations

import copy
import random
import struct

import numpy as np
import pytest

from antennaknobs import block_codegen as cg
from antennaknobs import block_design as bd
from antennaknobs import block_trace as bt
from antennaknobs.block_design import (
    MAX_NESTING,
    BlockProgramError,
    blocks_builder,
    compile_program,
)
from antennaknobs.cli import get_builder
from antennaknobs.engines.momwire import MomwireEngine
from antennaknobs.transform import Transform

from tests.test_block_equivalence import assert_equivalent

# -- helpers --------------------------------------------------------------------


def design(*body, params=(), station=True):
    tree = {
        "block": "design",
        "name": "lists",
        "freq_mhz": 14.2,
        "params": list(params),
        "body": list(body),
    }
    if station:
        tree["station"] = {"drivers": [{"wire": "feed", "at": "centre"}]}
    return tree


def _f(v):
    return struct.pack("<d", float(v))


def bits(tree):
    """Every wire of ``tree``'s run at its defaults, floats as IEEE bytes
    (0.0 and -0.0 differ), segment counts and feeds included."""
    return [
        (
            tuple(_f(c) for c in w.p0),
            tuple(_f(c) for c in w.p1),
            w.n_seg,
            w.ex,
            w.spec,
        )
        for w in blocks_builder(tree)().build_wires()
    ]


def z(tree):
    return MomwireEngine(blocks_builder(tree)(), ground="free").impedance()[0]


def errors(tree):
    with pytest.raises(BlockProgramError) as info:
        compile_program(tree)
    return info.value.as_dicts()


# The fed wire stays outside every list block (a driver feeds a wire made
# once); the body under test is two parasitic wires, off every plane and
# symmetric about none of them, near enough to the feed to move Z.
FEED = {
    "block": "wire_z",
    "id": "feed",
    "from": 0.9,
    "to": 1.4,
    "x": 0.31,
    "y": 0.17,
    "name": "feed",
}


def body():
    return [
        {"block": "wire", "from": [0.4, 0.7, 1.1], "to": [1.3, 2.9, 1.6]},
        {"block": "wire_z", "from": 0.6, "to": 2.3, "x": 1.7, "y": 0.45},
    ]


def nested(kind, planes, inner):
    """``kind`` across each plane in turn, the first outermost."""
    for p in reversed(planes):
        inner = [{"block": kind, "across": p, "body": inner}]
    return inner


PLANE_LISTS = [
    ["xz", "yz"],
    ["yz", "xz"],
    ["xz", "xy"],
    ["xz", "yz", "xy"],
    ["xy", "xz", "yz"],
]


# -- the Moxon: 12 blocks as single mirror points, 9 with one list ----------------

# The catalog Moxon (designs/beams/moxon.py) as blocks, its knobs as params,
# long and short written out where its build_wires names them.
_L = "(2 * halfdriver / (1 + 2 * aspect_ratio * t0_factor))"
_S = f"(aspect_ratio * {_L})"
MOXON_12 = {
    "block": "design",
    "schema": 1,
    "name": "Moxon",
    "freq_mhz": 28.57,
    "params": [
        {"name": "base", "value": 7.0, "unit": "m"},
        {"name": "halfdriver", "value": 2.4597430629596713, "unit": "m"},
        {"name": "aspect_ratio", "value": 0.3646010186757216},
        {"name": "tipspacer_factor", "value": 0.07729647745945359},
        {"name": "t0_factor", "value": 0.4078045966770739},
    ],
    "body": [
        {"block": "point", "name": "A", "at": [f"{_S} / 2", f"{_L} / 2", "base"]},
        {
            "block": "point",
            "name": "B",
            "at": [f"{_S} / 2 - {_S} * t0_factor", f"{_L} / 2", "base"],
        },
        {
            "block": "point",
            "name": "C",
            "at": [
                f"{_S} / 2 - {_S} * t0_factor - {_S} * tipspacer_factor",
                f"{_L} / 2",
                "base",
            ],
        },
        {"block": "mirror_point", "name": "D", "of": "A", "across": "yz"},
        {"block": "mirror_point", "name": "E", "of": "D", "across": "xz"},
        {"block": "mirror_point", "name": "F", "of": "C", "across": "xz"},
        {"block": "mirror_point", "name": "G", "of": "B", "across": "xz"},
        {"block": "mirror_point", "name": "H", "of": "A", "across": "xz"},
        {"block": "path", "points": ["A", "B"]},
        {"block": "path", "points": ["C", "D", "E", "F"]},
        {"block": "path", "points": ["G", "H"]},
        {"block": "wire", "from": "H", "to": "A", "name": "feed"},
    ],
    "station": {"drivers": [{"wire": "feed", "at": "centre"}]},
}


def moxon_9():
    t = copy.deepcopy(MOXON_12)
    t["body"][4:8] = [
        {
            "block": "mirror_point",
            "id": "EFGH",
            "name": ["E", "F", "G", "H"],
            "of": ["D", "C", "B", "A"],
            "across": "xz",
        }
    ]
    return t


def test_the_moxon_blocks_are_the_catalog_moxon():
    assert len(MOXON_12["body"]) == 12
    assert len(moxon_9()["body"]) == 9
    ours = blocks_builder(MOXON_12)().build_wires()
    theirs = get_builder("beams.moxon")().build_wires()
    assert len(ours) == len(theirs) == 6
    for a, b in zip(ours, theirs, strict=True):
        assert np.allclose([*a.p0, *a.p1], [*b.p0, *b.p1], rtol=0, atol=1e-14)
        assert (a.ex is None) == (b.ex is None)


def test_the_moxon_point_list_is_its_single_blocks_to_the_bit():
    assert bits(moxon_9()) == bits(MOXON_12)
    za, zb = z(moxon_9()), z(MOXON_12)
    assert struct.pack("<dd", za.real, za.imag) == struct.pack("<dd", zb.real, zb.imag)
    # The generated code is the single blocks' code, line for line: only the
    # trailer, which holds the tree, differs.
    assert cg.generate_code(moxon_9()) == cg.generate_code(MOXON_12)


def test_the_moxon_point_list_generates_one_span_over_its_four_lines():
    _, spans = cg.generate_with_spans(moxon_9())
    first, last = spans["EFGH"]
    lines = cg.generate_code(moxon_9()).splitlines()[first : last + 1]
    assert lines == [
        "        E = (D[0], -D[1], D[2])",
        "        F = (C[0], -C[1], C[2])",
        "        G = (B[0], -B[1], B[2])",
        "        H = (A[0], -A[1], A[2])",
    ]


# -- plane lists: equal to the nested single-plane blocks --------------------------


@pytest.mark.parametrize("planes", PLANE_LISTS, ids="-".join)
def test_both_sides_over_a_plane_list_is_the_nested_blocks(planes):
    listed = design(FEED, {"block": "both_sides", "across": planes, "body": body()})
    nest = design(FEED, *nested("both_sides", planes, body()))
    got = bits(listed)
    assert len(got) == 1 + 2 * 2 ** len(planes)
    assert got == bits(nest)
    za, zb = z(listed), z(nest)
    assert struct.pack("<dd", za.real, za.imag) == struct.pack("<dd", zb.real, zb.imag)


@pytest.mark.parametrize("planes", PLANE_LISTS, ids="-".join)
def test_mirror_over_a_plane_list_is_the_nested_blocks(planes):
    listed = design(FEED, {"block": "mirror", "across": planes, "body": body()})
    nest = design(FEED, *nested("mirror", planes, body()))
    assert bits(listed) == bits(nest)
    za, zb = z(listed), z(nest)
    assert struct.pack("<dd", za.real, za.imag) == struct.pack("<dd", zb.real, zb.imag)


@pytest.mark.parametrize("planes", PLANE_LISTS, ids="-".join)
def test_a_mirror_point_over_a_plane_list_is_a_chain_of_single_ones(planes):
    pts = [
        {"block": "point", "name": "P", "at": [0.4, 0.7, 1.1]},
        {"block": "point", "name": "Q", "at": [1.3, 2.9, 1.6]},
    ]
    listed = design(
        FEED,
        *pts,
        {
            "block": "mirror_point",
            "name": ["R", "S"],
            "of": ["P", "Q"],
            "across": planes,
        },
        {"block": "wire", "from": "R", "to": "S"},
    )
    chain = []
    for i, p in enumerate(planes):
        last = i == len(planes) - 1
        src = ("P", "Q") if i == 0 else (f"P{i}", f"Q{i}")
        dst = ("R", "S") if last else (f"P{i + 1}", f"Q{i + 1}")
        for a, b in zip(src, dst, strict=True):
            chain.append({"block": "mirror_point", "name": b, "of": a, "across": p})
    single = design(FEED, *pts, *chain, {"block": "wire", "from": "R", "to": "S"})
    assert bits(listed) == bits(single)
    za, zb = z(listed), z(single)
    assert struct.pack("<dd", za.real, za.imag) == struct.pack("<dd", zb.real, zb.imag)


def test_a_plane_list_read_as_its_first_plane_fails_the_gate(monkeypatch):
    # The disabled-path probe: a compiler that keeps only the first plane of
    # a list must fail the nested comparison, for each block kind.
    real = bd._Compiler.planes

    def first_only(self, raw, bid):
        got = real(self, raw, bid)
        return None if got is None else got[:1]

    planes = ["xz", "yz"]
    cases = [
        (
            design(FEED, {"block": "both_sides", "across": planes, "body": body()}),
            design(FEED, *nested("both_sides", planes, body())),
        ),
        (
            design(FEED, {"block": "mirror", "across": planes, "body": body()}),
            design(FEED, *nested("mirror", planes, body())),
        ),
    ]
    for listed, nest in cases:
        assert bits(listed) == bits(nest)
    monkeypatch.setattr(bd._Compiler, "planes", first_only)
    for listed, nest in cases:
        assert bits(listed) != bits(nest)


def test_a_wire_in_a_listed_plane_is_copied_as_the_single_plane_block_copies_it():
    # A wire lying in the xz plane: a single-plane both_sides across xz
    # makes it twice, coincident (shared_seams joins ends, it removes no
    # wire), and so does the list; the list form matches the nested form.
    in_plane = [{"block": "wire", "from": [0.4, 0.0, 1.1], "to": [1.3, 0.0, 1.6]}]
    single = design(
        {"block": "both_sides", "across": "xz", "body": copy.deepcopy(in_plane)},
        station=False,
    )
    ws = blocks_builder(single)().build_wires()
    assert len(ws) == 2
    assert [abs(c) for c in ws[0].p0] == [abs(c) for c in ws[1].p0]
    listed = design(
        {"block": "both_sides", "across": ["xz", "yz"], "body": in_plane},
        station=False,
    )
    assert len(bits(listed)) == 4
    assert bits(listed) == bits(
        design(*nested("both_sides", ["xz", "yz"], in_plane), station=False)
    )


# -- codegen: interpreter == generated Python, the spelling, the round trip -------


def _list_programs():
    pts = [
        {"block": "point", "name": "P", "at": [0.4, 0.7, 1.1]},
        {"block": "point", "name": "Q", "at": [1.3, 2.9, 1.6]},
    ]
    return {
        "moxon": moxon_9(),
        "points-planes": design(
            FEED,
            *pts,
            {
                "block": "mirror_point",
                "name": ["R", "S"],
                "of": ["P", "Q"],
                "across": ["yz", "xy"],
            },
            {"block": "wire", "from": "R", "to": "S"},
        ),
        "one-entry-lists": design(
            FEED,
            *pts,
            {"block": "mirror_point", "name": ["R"], "of": ["P"], "across": ["xz"]},
            {"block": "mirror", "across": ["xy"], "body": body()},
            {"block": "wire", "from": "P", "to": "R"},
        ),
        **{
            f"both-{'-'.join(p)}": design(
                FEED, {"block": "both_sides", "across": p, "body": body()}
            )
            for p in PLANE_LISTS
        },
        **{
            f"mirror-{'-'.join(p)}": design(
                FEED, {"block": "mirror", "across": p, "body": body()}
            )
            for p in PLANE_LISTS
        },
        # Deep enough that the mirror's one-line ``with`` passes 88
        # characters and wraps.
        "deep-mirror": design(
            FEED,
            {
                "block": "move",
                "by": [0, 0, 0.5],
                "body": [
                    {
                        "block": "rotate",
                        "axis": "z",
                        "deg": 10,
                        "body": [
                            {
                                "block": "mirror",
                                "across": ["xz", "yz", "xy"],
                                "body": body(),
                            }
                        ],
                    }
                ],
            },
        ),
    }


@pytest.mark.parametrize("name", list(_list_programs()))
def test_list_forms_run_the_same_as_their_python(name):
    assert assert_equivalent(_list_programs()[name], random.Random(name)) > 0


@pytest.mark.parametrize("name", list(_list_programs()))
def test_list_forms_round_trip_through_the_trailer(name, tmp_path):
    tree = _list_programs()[name]
    saved = cg.generate(tree)
    assert cg.reopen(saved) == tree
    f = tmp_path / "d.py"
    f.write_text(saved, encoding="utf-8")
    assert cg.read_block_file(f) == ("blocks", tree)


def test_one_entry_lists_generate_the_single_forms_code():
    single = design(
        FEED,
        {"block": "point", "name": "P", "at": [0.4, 0.7, 1.1]},
        {"block": "point", "name": "Q", "at": [1.3, 2.9, 1.6]},
        {"block": "mirror_point", "name": "R", "of": "P", "across": "xz"},
        {"block": "mirror", "across": "xy", "body": body()},
        {"block": "wire", "from": "P", "to": "R"},
    )
    assert cg.generate_code(_list_programs()["one-entry-lists"]) == cg.generate_code(
        single
    )


def test_the_list_forms_spelling():
    code = cg.generate_code(_list_programs()["both-xz-yz"])
    assert (
        "        with st.shared_seams():\n"
        "            for side in (Transform(), Transform.mirrorXZ()):\n"
        "                with st.push_pop_tr(side), st.shared_seams():\n"
        "                    for side in (Transform(), Transform.mirrorYZ()):\n"
        "                        with st.push_pop_tr(side):\n"
        "                            st.emit(Wire("
    ) in code
    code = cg.generate_code(_list_programs()["mirror-xz-yz"])
    assert (
        "        with st.push_pop_tr(Transform.mirrorXZ()), "
        "st.push_pop_tr(Transform.mirrorYZ()):\n"
    ) in code
    code = cg.generate_code(_list_programs()["deep-mirror"])
    assert (
        "                with (\n"
        "                    st.push_pop_tr(Transform.mirrorXZ()),\n"
        "                    st.push_pop_tr(Transform.mirrorYZ()),\n"
        "                    st.push_pop_tr(Transform.mirrorXY()),\n"
        "                ):\n"
    ) in code
    assert max(len(line) for line in code.splitlines()[:-1]) <= 88
    code = cg.generate_code(_list_programs()["points-planes"])
    assert (
        "        R = (-P[0], P[1], -P[2])\n        S = (-Q[0], Q[1], -Q[2])\n" in code
    )


def test_a_random_set_of_list_forms_run_the_same_as_their_nested_twins():
    rng = random.Random(2390)
    for _ in range(12):
        kind = rng.choice(["both_sides", "mirror"])
        planes = rng.sample(["xz", "yz", "xy"], rng.randint(1, 3))
        inner = body()
        if rng.random() < 0.5:
            inner = [
                {
                    "block": "rotate",
                    "axis": rng.choice("xyz"),
                    "deg": rng.uniform(5, 80),
                    "body": inner,
                }
            ]
        listed = design(
            FEED, {"block": kind, "across": planes, "body": copy.deepcopy(inner)}
        )
        nest = design(FEED, *nested(kind, planes, inner))
        assert bits(listed) == bits(nest), (kind, planes)
        assert_equivalent(listed, rng)


# -- nesting: a list costs what its nested blocks cost ---------------------------------


def test_a_plane_list_counts_against_the_nesting_cap_per_plane():
    leaf = [{"block": "wire_z", "from": 0, "to": 1, "x": 0.3, "y": 0.2}]
    # 3 planes of both_sides is 9; three moves more is 12, the cap.
    at_cap = leaf
    at_cap = [{"block": "both_sides", "across": ["xz", "yz", "xy"], "body": at_cap}]
    for _ in range(3):
        at_cap = [{"block": "move", "by": [0, 0, 0.1], "body": at_cap}]
    tree = design(*at_cap, station=False)
    compile(cg.generate(tree), "<generated>", "exec")
    over = design({"block": "move", "by": [0, 0, 0], "body": at_cap}, station=False)
    assert any("nest at most" in e["message"] for e in errors(over))
    # A mirror over 3 planes is 3: four of them, 12, still compile.
    deep = leaf
    for _ in range(MAX_NESTING // 3):
        deep = [{"block": "mirror", "across": ["xz", "yz", "xy"], "body": deep}]
    tree = design(*deep, station=False)
    compile(cg.generate(tree), "<generated>", "exec")
    over = design({"block": "mirror", "across": "xz", "body": deep}, station=False)
    assert any("nest at most" in e["message"] for e in errors(over))


# -- errors: they name the block and the entry -------------------------------------


def _pts(*names):
    return [
        {"block": "point", "name": n, "at": [0.1 * i, 0.2, 0.3]}
        for i, n in enumerate(names, 1)
    ]


def _mp(name, of, across="xz"):
    return {
        "block": "mirror_point",
        "id": "mp",
        "name": name,
        "of": of,
        "across": across,
    }


@pytest.mark.parametrize(
    ("block", "message"),
    [
        (_mp(["E", "F", "G", "H"], ["A", "B", "C"]), "4 names but 3 points"),
        (_mp([], []), "name: a list of at least one point name"),
        (_mp(["E", "F"], "A"), "name and of: both one point, or both lists of points"),
        (_mp(["E", "E"], ["A", "B"]), "'E' is named twice in this block"),
        (_mp(["E", "B"], ["A", "C"]), "'B' is already the name of block /body/1"),
        (_mp(["E", "F"], ["A", "Q"]), "F: no point is named 'Q' here"),
        (_mp(["E", "F"], ["A", 3]), "F: of: the name of a point"),
        (_mp(["E", "3x"], ["A", "B"]), "'3x' is not a point name"),
        (_mp("E", "A", ["xz", "xz"]), "across: 'xz' is listed twice"),
        (_mp("E", "A", ["xz", "zz"]), "across: 'zz' is not a plane (yz, xz, xy)"),
        (_mp("E", "A", []), "across: one of yz, xz, xy, or a list of at least one"),
        (_mp("E", "A", "zz"), "across: one of yz, xz, xy"),
    ],
)
def test_a_mirror_point_list_error_names_the_block_and_the_entry(block, message):
    errs = errors(design(*_pts("A", "B", "C"), block, station=False))
    assert {"block_id": "mp", "message": message} in [
        {"block_id": e["block_id"], "message": e["message"][: len(message)]}
        for e in errs
    ], errs


@pytest.mark.parametrize("kind", ["mirror", "both_sides"])
@pytest.mark.parametrize(
    ("across", "message"),
    [
        (["xz", "yz", "xz"], "across: 'xz' is listed twice"),
        (["xz", "ab"], "across: 'ab' is not a plane (yz, xz, xy)"),
        ([], "across: one of yz, xz, xy, or a list of at least one"),
        ([["xz"]], "across: ['xz'] is not a plane (yz, xz, xy)"),
    ],
)
def test_a_plane_list_error_names_the_block_and_the_entry(kind, across, message):
    tree = design(
        {"block": kind, "id": "b", "across": across, "body": body()}, station=False
    )
    assert {"block_id": "b", "message": message} in errors(tree)


def test_a_list_entry_cannot_mirror_another_entry_of_the_same_block():
    # Every of is read before any name is made (block-json-v1.md, Lists).
    errs = errors(design(*_pts("A"), _mp(["E", "F"], ["A", "E"]), station=False))
    assert {"block_id": "mp", "message": "F: no point is named 'E' here"} in errs


# -- the trace -------------------------------------------------------------------------


def test_the_trace_reports_each_point_of_a_list_against_its_block():
    t = bt.trace(moxon_9())
    by_name = {p["name"]: p for p in t["points"]}
    assert [p["name"] for p in t["points"]] == list("ABCDEFGH")
    assert {n: by_name[n]["block"] for n in "EFGH"} == dict.fromkeys("EFGH", "EFGH")
    assert all(p["used"] for p in t["points"])
    a = by_name["A"]["copies"][0]["world"]
    assert by_name["H"]["copies"][0]["world"] == [a[0], -a[1], a[2]]
    assert t["blocks"]["EFGH"] == {"kind": "mirror_point", "parent": None}


def test_the_trace_reports_each_side_of_a_plane_list_against_its_block():
    tree = design(
        FEED,
        {"block": "both_sides", "id": "quad", "across": ["xz", "yz"], "body": body()},
    )
    t = bt.trace(tree)
    assert t["passes"] == [
        {"block": "quad", "var": "side", "values": [0, 1, 2, 3], "planes": ["xz", "yz"]}
    ]
    frames = [f for f in t["frames"] if f["block"] == "quad"]
    assert [f["pass"] for f in frames] == [{"quad": n} for n in range(4)]
    for f in frames:
        n = f["pass"]["quad"]
        # Bit 1 is the first plane (xz: y -> -y), bit 0 the second (yz).
        sx, sy = (-1 if n & 1 else 1), (-1 if n & 2 else 1)
        assert np.array_equal(np.array(f["matrix"]), np.diag([sx, sy, 1, 1]))
    inside = [w for w in t["wires"] if w["block"] != "feed"]
    assert [w["pass"] for w in inside] == [
        {"quad": n} for n in range(4) for _ in range(2)
    ]
    # The same wires, in order, as the nested blocks' trace.
    nest = bt.trace(design(FEED, *nested("both_sides", ["xz", "yz"], body())))
    assert [(w["p0"], w["p1"]) for w in t["wires"]] == [
        (w["p0"], w["p1"]) for w in nest["wires"]
    ]
    # A single-plane both_sides carries no planes: its row is unchanged.
    one = bt.trace(
        design(
            FEED, {"block": "both_sides", "id": "two", "across": "xz", "body": body()}
        )
    )
    assert one["passes"] == [{"block": "two", "var": "side", "values": [0, 1]}]


def test_the_trace_frames_of_a_mirror_list_are_the_composed_mirror():
    tree = design(
        FEED, {"block": "mirror", "id": "m", "across": ["xz", "xy"], "body": body()}
    )
    (f,) = [f for f in bt.trace(tree)["frames"] if f["block"] == "m"]
    want = Transform.mirrorXZ().A @ Transform.mirrorXY().A
    assert np.array_equal(np.array(f["matrix"]), want)
