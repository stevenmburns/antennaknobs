"""AK#2403 stage 3b: a station deck drives a CURRENT source.

`station_deck` spells a `DrivenCurrent` in each dialect's own way, where it
used to refuse one:

* NEC-5: ``EX 4``, its current source, on the node's knot (a pinned phantom
  knot for a virtual node: EZNEC writes the same card there);
* NEC-4.2: ``EX 6``, its segment current source, on the node's segment;
* NEC-2, which has no current source: the gyrator idiom
  (`nec_export.gyrator_pair`, the one `_gyrator_cards` uses), an ``NT`` of
  Y12 = Y21 = j from a pinned phantom segment of its own carrying ``EX 0``
  of j*I. The impedance NEC-2 prints there is 1/Z of the node it drives.

The gate is stage 3's: the deck, run through momwire's launcher of its
dialect, against AK's reducer on that launcher's own antenna, within the
derived tolerance (`tests/test_deck_networks_2403.py`'s module docstring has
its four parts). For a gyrator the printout's rounding is taken on the
number printed, 1/Z.

A single source cannot tell current drive from voltage drive: Z = V/I
either way. So two current sources drive two coupled dipoles too, where the
port impedances depend on the drive; there the comparator is AK's reducer on
the binary's own Y. The same comparator runs the five EZNEC fixtures that
drive a virtual segment with a current source behind a network.

On nec2c and the licensed binaries that Y is the engine route's
(`NEC2Engine` / `NEC42Engine` / `NEC5Engine`, one deck per port, Y off the
CURRENTS table). On momwire's NEC-2 and NEC-4.2 launchers it is read off
the ANTENNA INPUT PARAMETERS of runs that carry an EX 0 at EVERY real port
(`_aip_y`), because those launchers solve a different structure when a port
segment carries no EX card. On K6STI-RX-Loop, whose ports are end segments
at the loop's corners, an EX card on segment 1 of wire 1 (a corner where two
wires start) moves the current at the other port by 1.8e-3, at 0 V or not;
an EX card on the far port's segment 39 (a corner where two wires end) moves
nothing. Measured on both launchers at momwire 0.108.0 and at 954dd10e
(before momwire#2412). A deck makes every port a network attachment at once,
so only a Y measured with every port carded is the deck's antenna: the
one-card-per-run route Y misses K6STI's deck by 5.4e-4 / 5.5e-4 (nec2 /
nec42) at 0.108.0, and the NEC-4.2 launcher's by the same 5.5e-4 at 0.107.0.

Every card is nonzero. Until momwire 0.108.0 this comparator drove one port
at 1 V and every other port at an explicit 0 V EX 0. momwire#2412 (91f7ad74)
drives an EX 0 of zero volts at 1 V, as nec2c and the licensed NEC-4.2 and
NEC-5 do, so those runs read Y11 + Y12. Run j now drives port j at 1 V and
every other port at 1 mV (`_OFF_PORT_VOLTS`), and Y = I V^-1, with I the
printed port currents. V is within 0.1 % of the identity, so each entry of Y
carries the rounding of one printed current, as the 0 V runs' did, and
`_y_rounding` still describes it. (V = 1 + I, tried first, amplifies the
five-figure rounding of NEC-2's printout about threefold: 20m-10m-GP-WA7ARK
missed by 1.77e-4 against 1.10e-4.) The decks themselves never write a
zero-volt EX.
"""

from __future__ import annotations

import shutil
import warnings
from pathlib import Path
from types import MappingProxyType

import numpy as np
import pytest

import antennaknobs.nec5_station as station
import antennaknobs.web.server as server  # noqa: F401 — before the adapter
import antennaknobs.web.adapter as adapter
import antennaknobs.web.cost as cost
from antennaknobs.builder import AntennaBuilder
from antennaknobs.engines import _multiport
from antennaknobs.engines import nec2 as e2
from antennaknobs.engines import nec5 as e5
from antennaknobs.engines import nec42 as e42
from antennaknobs.engines.momwire import C_LIGHT_MHZ_M
from antennaknobs.file_designs import builder_from_file
from antennaknobs.nec5_station import _driven_z, station_deck
from antennaknobs.nec_export import export_nec, gyrator_pair
from antennaknobs.network import (
    TL,
    Driven,
    DrivenCurrent,
    Network,
    PortOnWire,
    PortVirtual,
    Shunt,
    TwoPort,
    Wire,
)
from tests.test_deck_networks_2403 import (
    F_MHZ,
    HALF,
    LAUNCHER,
    MININEC,
    SOMMERFELD,
    _antenna_rounding,
    _antenna_z,
    _builder,
    _cards,
    _export,
    _half,
    _launcher,
    _licensed,
    _on_antenna,
    _printout_rounding,
)
from tests.test_files_source_ez_2403 import _download, _open, _source, client  # noqa: F401

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ez_lonney9_1958"
# The five EZNEC-written fixtures that drive a virtual segment with a current
# source behind a network; stage 3 refused every one of them.
CURRENT_FIXTURES = (
    "20m-10m-GP-WA7ARK",
    "20m-2-Dipoles-1-CF",
    "K6STI-RX-Loop",
    "W6NBC_40m_Vert_2El_OVF",
    "Basic-NEC5-DLoop-Vert-Inv",
)
DIALECTS = ("nec2", "nec42", "nec5")
GYRATOR = "is a gyrator"


def _net(branches, source="rig", virtual=("rig",), current=1.0 + 0j):
    ports = {"feed": PortOnWire("feed")}
    ports.update({p: PortVirtual(p) for p in virtual})
    return Network(
        ports=ports,
        branches=branches,
        sources=[DrivenCurrent(port=source, current=current)],
    )


# Invented: a 14.2 MHz dipole, its one gap carrying the network.
SHAPES = {
    # a current generator, 3 m of 50-ohm line to the feed
    "tl_feed": lambda: _net([TL(a="rig", b="feed", z0=50.0, length=3.0)]),
    # a current source ON the real feed, an open 600-ohm stub across it
    "feed_open_stub": lambda: _net(
        [TL(a="feed", b="far", z0=600.0, length=1.7)],
        source="feed",
        virtual=("far",),
        current=0.5 + 0.25j,
    ),
    # the 12-02 shape driven by current: 3 m of 50 ohm, a shorted stub at
    # the feed
    "virtual_feed": lambda: _net(
        [
            TL(a="rig", b="feed", z0=50.0, length=3.0),
            TL(a="feed", b="far", z0=600.0, length=1.7),
            Shunt(port="far", l=0.0),
        ],
        virtual=("rig", "far"),
    ),
    # a series R + L between a current generator and the feed: one NT
    "series_rlc": lambda: _net([TwoPort("rig", "feed", r=3.0, l=0.4e-6)]),
}

CASES = [
    (shape, dialect, None)
    for shape in SHAPES
    for dialect in DIALECTS
    if shape != "virtual_feed"
] + [
    ("virtual_feed", "nec2", MININEC),
    ("virtual_feed", "nec42", SOMMERFELD),
    ("virtual_feed", "nec5", MININEC),
]


def _printed(dialect, exe, text):
    """Every source's printed impedance, in the printout's order."""
    if dialect == "nec5":
        out = e5.run_deck(exe, text, timeout=600)
        rows = e5.NEC5Engine._parse_input_parameters(out)[0]
    else:
        run = e42.run_deck if dialect == "nec42" else e2.run_deck
        rows = e2.NEC2Engine._parse_input_parameters(run(exe, text, timeout=600))[0]
    return [complex(r[2]) for r in rows]


def _node_z(text, printed):
    """The node impedances the deck answers: a gyrator prints 1/Z (B = 1 S)."""
    return [1.0 / p for p in printed] if GYRATOR in text else list(printed)


def _match(shape, dialect, ground, exe):
    """``(rel, tol, deck)``: stage 3's `_match` for a current-driven shape."""
    b = _builder(SHAPES[shape]())
    z_ant = _antenna_z(dialect, exe, ground)
    text = _export(dialect, b, ground)
    sd = station_deck(
        b, ground=ground, engine=_on_antenna(z_ant), dialect=dialect, title="d"
    )
    assert _cards(text) == _cards(sd.text)
    (printed,) = _printed(dialect, exe, text)
    (z,) = _node_z(text, [printed])
    tol = sd.tolerance + _printout_rounding(printed) + _antenna_rounding(sd, b, z_ant)
    return abs(z - sd.z_composite) / abs(sd.z_composite), tol, text


@pytest.mark.parametrize(("shape", "dialect", "ground"), CASES)
def test_a_current_source_deck_gives_aks_answer_on_momwires_launcher(
    shape, dialect, ground
):
    exe = _launcher(dialect)
    if exe is None:
        pytest.skip(f"{LAUNCHER[dialect]} is not installed")
    rel, tol, _text = _match(shape, dialect, ground, exe)
    assert rel <= tol, (shape, dialect, rel, tol)


# --- the spelling, per dialect ----------------------------------------------------


def test_nec5_drives_a_virtual_node_with_ex_4_on_its_pinned_knot():
    text = _export("nec5", _builder(SHAPES["tl_feed"]()), None)
    body = _cards(text)
    (ex,) = [ln for ln in body if ln.startswith("EX ")]
    # wire 2 is the phantom wire; knot 1 (segment 1, end 2) is the generator
    assert ex.split()[:4] == ["EX", "4", "2", "1"]
    assert [float(x) for x in ex.split()[4:]] == [2.0, 1.0, 0.0]
    assert any(ln.split()[:5] == ["LD", "4", "2", "1", "2"] for ln in body)


def test_nec42_drives_a_virtual_node_with_ex_6_on_its_pinned_segment():
    text = _export("nec42", _builder(SHAPES["tl_feed"]()), None)
    body = _cards(text)
    (ex,) = [ln for ln in body if ln.startswith("EX ")]
    assert ex == "EX 6 2 1 0 1 0"
    assert "LD 4 2 1 1 10000000000 0 0" in body


def test_nec42_drives_a_real_feed_with_ex_6_on_that_segment():
    text = _export("nec42", _builder(SHAPES["feed_open_stub"]()), None)
    (ex,) = [ln for ln in _cards(text) if ln.startswith("EX ")]
    assert ex == "EX 6 1 11 0 0.5 0.25"


def test_nec2_drives_a_virtual_node_through_the_shared_gyrator():
    """The gyrator is `gyrator_pair`'s, the one `_gyrator_cards` writes: an NT
    of Y12 = j from a pinned phantom segment of its own, carrying EX 0 of
    j*I, after every network card. The node itself carries no EX."""
    text = _export("nec2", _builder(SHAPES["tl_feed"]()), None)
    body = _cards(text)
    nt, ex = gyrator_pair((2, 2), (2, 1), 1.0, num=station._full)
    assert nt == "NT 2 2 2 1 0. 0. 0. 1. 0. 0."
    assert ex == "EX 0 2 2 0 0 1"
    assert nt in body and ex in body
    assert [ln for ln in body if ln.startswith("EX ")] == [ex]
    # both phantom segments pinned: the generator's node and the gyrator's
    assert "LD 4 2 1 1 10000000000 0 0" in body
    assert "LD 4 2 2 2 10000000000 0 0" in body
    order = [ln.split()[0] for ln in body]
    assert order.index("TL") < body.index(nt) < body.index(ex)
    assert "the impedance printed there is 1/Z of node rig" in " ".join(
        ln[3:] for ln in text.splitlines() if ln.startswith("CM ")
    )


def test_a_current_source_behind_a_network_is_written_in_every_dialect():
    """Stage 3 refused it ("the current source on 'rig' is not written into a
    station deck"); every dialect now writes it."""
    for dialect in DIALECTS:
        for shape in SHAPES:
            ground = SOMMERFELD if dialect == "nec42" else None
            text = _export(dialect, _builder(SHAPES[shape]()), ground)
            assert "EX " in text, (dialect, shape)


def test_a_plain_current_source_export_still_takes_the_gyrator_writer():
    """No network beyond the source: `export_nec`'s own gyrator, unchanged,
    through the same `gyrator_pair`."""
    b = _builder(
        Network(
            ports={"feed": PortOnWire("feed")},
            branches=[],
            sources=[DrivenCurrent(port="feed", current=2.0)],
        )
    )
    body = _cards(export_nec(b, ground="free", include_rp=False))
    assert "NT 2 1 0 11 0. 0. 0. 1. 0. 0." in body
    assert "EX 0 2 1 0 0 2" in body


# --- two current sources: the drive, not only Z, must be the deck's -----------------


class _Pair(AntennaBuilder):
    """Two parallel dipoles 5 m apart, each fed through 3 m of 50 ohm from
    its own generator, driven 1 A and -j A."""

    default_params = MappingProxyType({"freq": F_MHZ})
    drive = (DrivenCurrent, (1.0 + 0j, -1j))

    def build_wires(self):
        return [
            Wire((0, -HALF, 10.0), (0, HALF, 10.0), 21, name="a"),
            Wire((5.0, -HALF, 10.0), (5.0, HALF, 10.0), 21, name="b"),
        ]

    def build_network(self):
        kind, (ia, ib) = self.drive
        key = "current" if kind is DrivenCurrent else "voltage"
        return Network(
            ports={
                "a": PortOnWire("a"),
                "b": PortOnWire("b"),
                "ra": PortVirtual("ra"),
                "rb": PortVirtual("rb"),
            },
            branches=[
                TL(a="ra", b="a", z0=50.0, length=3.0),
                TL(a="rb", b="b", z0=50.0, length=3.0),
            ],
            sources=[kind(port="ra", **{key: ia}), kind(port="rb", **{key: ib})],
        )


class _VoltPair(_Pair):
    """The same numbers as volts: what a writer that dropped the current
    drive would write."""

    drive = (Driven, (1.0 + 0j, -1j))


def _route_engine(dialect, b, ground, exe):
    if dialect == "nec2":
        return e2.NEC2Engine(b, ground=ground, nec2_exe=exe, timeout=600)
    if dialect == "nec42":
        return e42.NEC42Engine(b, ground=ground, nec42_exe=exe, timeout=600)
    return e5.NEC5Engine(b, ground=ground, nec5_exe=exe, timeout=600)


# The voltage of the cards on the ports a run does not drive (module
# docstring): never 0 V, which momwire#2412 drives at 1 V.
_OFF_PORT_VOLTS = 1e-3


def _aip_y(eng, freq):
    """Y at `eng`'s real ports from the ANTENNA INPUT PARAMETERS of n runs,
    each carrying an EX 0 at every real port (module docstring): run j
    drives port j at 1 V and every other port at `_OFF_PORT_VOLTS`, the
    printout's source row at a port gives its current, and Y = I V^-1
    (NEC-2 / NEC-4.2 route engines)."""
    names = eng._real_port_names
    n = len(names)
    v = np.full((n, n), _OFF_PORT_VOLTS) + (1.0 - _OFF_PORT_VOLTS) * np.eye(n)
    cur = np.zeros((n, n), complex)
    for j in range(n):
        sources = [
            (tag, seg, complex(v[i, j] * w))
            for i, name in enumerate(names)
            for tag, seg, w in eng._port_drive[name]
        ]
        text = eng._run(eng.deck(freq, sources=sources))
        per_tag = eng._parse_currents(text)[0]
        offset, total = {}, 0
        for tag in sorted(per_tag):
            offset[tag] = total
            total += len(per_tag[tag])
        rows = e2.NEC2Engine._aip_rows(text.split(e2._AIP_HEADER)[1])
        printed = {(t, s): complex(r[2], r[3]) for t, s, r in rows}
        for i, name in enumerate(names):
            cur[i, j] = sum(
                w * printed[(tag, offset[tag] + seg)]
                for tag, seg, w in eng._port_drive[name]
            )
    return cur @ np.linalg.inv(v)


class _OnY:
    """A measuring engine: `eng`'s reducer on the antenna Y given."""

    def __init__(self, eng, y):
        self._eng, self._y, self._reducer = eng, y, eng._reducer

    def _compute_y_matrix(self, _wl):
        return self._y

    def _wavelength_for(self, freq_mhz):
        return _multiport.wavelength(self._eng, freq_mhz)


def _y_rounding(sd, b, k):
    """How far the comparator Y's five-figure rounding moves source k's
    composite Z, relative: each part of each entry by its half unit, the
    moves summed (first order)."""
    c = float(b.c_light_mhz_m)
    wl = c / sd.freq_mhz
    cl = None if c == C_LIGHT_MHZ_M else c
    y, names = sd.antenna_y, list(sd.antenna_ports)

    def z(yy):
        return complex(np.atleast_1d(_driven_z(sd.network, yy, names, wl, cl))[k])

    z0 = z(y)
    total = 0.0
    for i in range(y.shape[0]):
        for j in range(y.shape[1]):
            for step in (_half(y[i, j].real), 1j * _half(y[i, j].imag)):
                if step:
                    yy = y.copy()
                    yy[i, j] += step
                    total += abs(z(yy) - z0)
    return total / abs(z0)


def _run_and_match(b, dialect, ground, exe, *, on_launcher):
    """``(rel, tol, sd, z)`` per source: the deck on `exe` against AK's reducer
    on `exe`'s antenna. On momwire's NEC-2 / NEC-4.2 launchers that antenna
    is the every-port-carded AIP Y (`_aip_y`), elsewhere the route engine's
    own (module docstring)."""
    eng = _route_engine(dialect, b, ground, exe)
    if on_launcher and dialect != "nec5":
        # The station writer measures the BARE antenna at every real port,
        # loads included (`nec5_station._solver_y`): the engine's twin that
        # stamps no load as an LD card (AK#2133), as the writer would take.
        eng = eng._bare_ports()
        eng = _OnY(eng, _aip_y(eng, float(b.freq)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sd = station_deck(b, ground=ground, engine=eng, dialect=dialect)
    c = float(b.c_light_mhz_m)
    want = np.atleast_1d(
        _driven_z(
            sd.network,
            sd.antenna_y,
            list(sd.antenna_ports),
            c / sd.freq_mhz,
            None if c == C_LIGHT_MHZ_M else c,
        )
    )
    printed = _printed(dialect, exe, sd.text)
    got = _node_z(sd.text, printed)
    assert len(got) == len(want)
    rel = [abs(g - w) / abs(w) for g, w in zip(got, want, strict=True)]
    tol = [
        sd.tolerance + _printout_rounding(p) + _y_rounding(sd, b, k)
        for k, p in enumerate(printed)
    ]
    return rel, tol, sd, got


@pytest.mark.parametrize("dialect", DIALECTS)
def test_two_current_sources_hold_their_drive_on_momwires_launcher(dialect):
    exe = _launcher(dialect)
    if exe is None:
        pytest.skip(f"{LAUNCHER[dialect]} is not installed")
    rel, tol, sd, got = _run_and_match(
        _Pair(), dialect, SOMMERFELD, exe, on_launcher=True
    )
    assert all(r <= t for r, t in zip(rel, tol, strict=True)), (rel, tol)
    # The same numbers as volts, on the same antenna, give other port
    # impedances by far more than the tolerance: the match above is the
    # current drive's, which a single source could not show.
    names = list(sd.antenna_ports)
    volts = np.atleast_1d(
        _driven_z(
            _VoltPair().build_network(), sd.antenna_y, names, 299.792458 / F_MHZ, None
        )
    )
    miss = [abs(g - v) / abs(g) for g, v in zip(got, volts, strict=True)]
    assert min(miss) > 1000 * max(tol), (miss, tol)


# --- the five EZNEC fixtures --------------------------------------------------------


def _fixture(name):
    return builder_from_file(FIXTURES / f"{name}.ez")


# Per PR, the fastest fixture (two ports, 2 to 3 s a dialect); the other four
# take 3 to 14 s on a launcher (the loops' meshes, and one run per port), over
# the per-PR ceiling under load, so they run on main.
_PER_PR_FIXTURES = {"20m-2-Dipoles-1-CF"}


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize(
    "name",
    [
        pytest.param(n, marks=pytest.mark.antenna_computation_check)
        if n not in _PER_PR_FIXTURES
        else n
        for n in CURRENT_FIXTURES
    ],
)
def test_an_eznec_current_source_fixture_runs_and_matches_on_the_launcher(
    name, dialect
):
    exe = _launcher(dialect)
    if exe is None:
        pytest.skip(f"{LAUNCHER[dialect]} is not installed")
    cls = _fixture(name)
    rel, tol, sd, _got = _run_and_match(
        cls(), dialect, cls.file_ground, exe, on_launcher=True
    )
    assert all(r <= t for r, t in zip(rel, tol, strict=True)), (name, rel, tol)
    assert {"nec5": "EX 4 ", "nec42": "EX 6 ", "nec2": GYRATOR}[dialect] in sd.text


@pytest.mark.parametrize("reading", ["nec2", "nec4", "nec5"])
@pytest.mark.parametrize("name", CURRENT_FIXTURES)
def test_files_source_shows_each_current_source_fixtures_deck(client, name, reading):  # noqa: F811
    """Files › Source shows the deck (stage 3 showed the refusal), and it is
    the download's text."""
    raw = (FIXTURES / f"{name}.ez").read_bytes()
    key = _open(client, raw, f"{name}.ez", reading)
    src = _source(client, key)
    assert src["available"] is True, src.get("reason")
    assert src["dialect"] == reading
    assert src["text"] == _download(client, key, reading)
    card = {"nec5": "\nEX 4 ", "nec4": "\nEX 6 ", "nec2": GYRATOR}[reading]
    assert card in src["text"]


# --- the gate ------------------------------------------------------------------------


def test_a_hosted_current_source_download_takes_the_solve_gate(client, monkeypatch):  # noqa: F811
    """A current-source network deck is measured like any network deck: on
    the hosted server its download goes through `_gated_deck_write`, and the
    measuring solve carries the turn's token."""
    monkeypatch.setattr(server, "_HOSTED", True)
    monkeypatch.setattr(adapter, "_HOSTED", True)
    gated, solves = [], []
    real_gate = server._gated_deck_write
    real_engine = station._measuring_engine

    async def gate(req, writer, request=None):
        gated.append(req.get("geometry"))
        return await real_gate(req, writer, request)

    def spy(builder, ground, cancel, require_gate):
        engine = real_engine(builder, ground, cancel, require_gate)
        solves.append(cancel)
        return engine

    monkeypatch.setattr(server, "_gated_deck_write", gate)
    monkeypatch.setattr(station, "_measuring_engine", spy)
    raw = (FIXTURES / "K6STI-RX-Loop.ez").read_bytes()
    key = _open(client, raw, "K6STI-RX-Loop.ez")
    text = _download(client, key, "nec2")
    assert GYRATOR in text
    assert gated == [key]
    assert len(solves) == 1 and solves[0] is not None
    # over the size cap: refused, never solved
    monkeypatch.setattr(cost, "MAX_BASIS", 5)
    ex = server.example_for(key)
    req = server._file_settings_request(ex, key)
    r = client.post("/export_nec", json={**req, "dialect": "nec2"})
    assert r.status_code == 413, r.text
    assert len(solves) == 1


# --- the licensed binaries and nec2c (local; skip on CI) -----------------------------


def _local(dialect):
    if dialect == "nec2":
        return shutil.which("nec2c")
    return _licensed(dialect)


@pytest.mark.parametrize(("shape", "dialect", "ground"), CASES)
def test_the_shipped_current_source_deck_on_nec2c_and_the_licensed_binaries(
    shape, dialect, ground
):
    exe = _local(dialect)
    if exe is None:
        pytest.skip(f"no nec2c / licensed {dialect} binary")
    rel, tol, _text = _match(shape, dialect, ground, exe)
    assert rel <= tol, (shape, dialect, rel, tol)


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("name", [*CURRENT_FIXTURES, "pair", *SHAPES])
def test_the_shipped_deck_matches_the_engine_route_on_the_same_binary(name, dialect):
    """The deck against AK's engine route (`NEC2Engine` / `NEC42Engine` /
    `NEC5Engine`, one deck per port) on nec2c and the licensed binaries,
    whose CURRENTS tables agree with their gap currents. The shipped deck's
    cards are the ones run (only its comments carry the measuring engine)."""
    exe = _local(dialect)
    if exe is None:
        pytest.skip(f"no nec2c / licensed {dialect} binary")
    if name == "pair":
        b, shipped_b, ground = _Pair(), _Pair(), SOMMERFELD
    elif name in SHAPES:
        b, shipped_b = _builder(SHAPES[name]()), _builder(SHAPES[name]())
        ground = SOMMERFELD
    else:
        cls = _fixture(name)
        b, shipped_b, ground = cls(), cls(), cls.file_ground
    rel, tol, sd, _got = _run_and_match(b, dialect, ground, exe, on_launcher=False)
    assert all(r <= t for r, t in zip(rel, tol, strict=True)), (name, rel, tol)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        shipped = station_deck(shipped_b, ground=ground, dialect=dialect)
    assert _cards(shipped.text) == _cards(sd.text)
