"""A lossy line in an ``.ez`` follows frequency by a law the reader chooses
(AK#1973): its loss ∝ √f (the default), or the whole line held at the model
frequency, as one exported ``.nec`` carries it.

The √f numbers are checked against a line worked out here another way: a
ladder of short R, L, C sections (no tanh, no complex Z0 formula), and the
matched loss a cable table gives.
"""

from __future__ import annotations

import base64
import math
import zlib

import numpy as np
import pytest
from fastapi.testclient import TestClient

from antennaknobs import band_opt, ez_import, network
from antennaknobs.ez_import import LINE_LOSS_ENV, read_ez
from antennaknobs.file_designs import builder_from_file, builder_from_text
from antennaknobs.web import decks, server
from test_ez_import_1958 import (
    DIPOLE,
    F0,
    PAIR,
    _open,
    _z,
    ez_file,
    line_loss_block,
    virtual_block,
)

C0 = 299_792_458.0
NP_DB = 20.0 / math.log(10.0)
LAWS = (None, "sqrt", "held")
# 450 Ω window-line-like: 20 m at VF 0.91, 0.05 dB/m at the loss frequency.
Z0, LENGTH, VF, LOSS = 450.0, 20.0, 0.91, 0.05
VWIRE = (100.0, 0.0, 10.0, 101.0, 0.0, 10.0, 0.0002, 2)


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(LINE_LOSS_ENV, raising=False)
    monkeypatch.delenv(ez_import.ACCEPT_GUESSES_ENV, raising=False)


def _doublet(loss=LOSS, loss_mhz=50.0, freq=F0):
    """A dipole fed through the line from a source on a virtual segment: the
    source sees the line's input impedance, the tuner's load."""
    return ez_file(
        [*DIPOLE, VWIRE],
        freq=freq,
        sources=((2, 25.0, 1.0, 0.0, "I"),),
        lines=((2, 25.0, 1, 50.0, Z0, LENGTH, VF),),
        blocks=[line_loss_block([(loss, loss_mhz)]), virtual_block([1, 2], 2)],
        counts=(0, 0, 0, 2),
    )


def _pair(loss_mhz=50.0, **kw):
    return ez_file(
        PAIR,
        lines=((1, 50.0, 2, 50.0, Z0, LENGTH, VF),),
        blocks=[line_loss_block([(LOSS, loss_mhz)])],
        **kw,
    )


def _stub(loss_mhz=50.0, far=-1):
    return ez_file(
        DIPOLE,
        lines=((1, 75.0, far, 0.0, 50.0, 2.0, 0.8),),
        blocks=[line_loss_block([(LOSS, loss_mhz)])],
    )


def _stub_virtual():
    """The stub hung on the virtual segment the line is driven from."""
    return ez_file(
        [*DIPOLE, VWIRE],
        sources=((2, 25.0, 1.0, 0.0, "I"),),
        lines=(
            (2, 25.0, 1, 50.0, Z0, LENGTH, VF),
            (2, 25.0, -2, 0.0, 50.0, 2.0, 0.8),
        ),
        blocks=[line_loss_block([(0.0, 0.0), (LOSS, 50.0)]), virtual_block([1, 2], 2)],
        counts=(0, 0, 0, 2),
    )


def _two_port(raw, law=None):
    (br,) = [
        b
        for b in read_ez(raw, line_loss=law).deck.network().branches
        if isinstance(b, network.TouchstoneTwoPort)
    ]
    return br


def _ladder_zin(z_load: complex, f_mhz: float, loss_db_m: float, n=20_000) -> complex:
    """The line's input impedance from ``n`` short sections, each half its
    series R + jωL, its shunt jωC, then the other half: C = 1/(Z0·v), and the
    conductors' R = 2αZ0, which loses α nepers a metre. That R slows the wave
    by a part in (α/β)², so L is Z0/v less that part: VF is the velocity the
    file states, loss included."""
    w, v, dx = 2e6 * math.pi * f_mhz, VF * C0, LENGTH / n
    alpha = loss_db_m / NP_DB
    ind = Z0 / v * (1.0 - (alpha * v / w) ** 2)
    zs = complex(2.0 * alpha * Z0, w * ind) * dx
    yp = 1j * w / (Z0 * v) * dx
    z = z_load
    for _ in range(n):
        z = zs / 2 + 1.0 / (yp + 1.0 / (z + zs / 2))
    return z


# --- the √f law, by hand -----------------------------------------------------------


@pytest.mark.parametrize("f_mhz", [7.1, 14.2, 21.2, 28.4])
def test_the_line_input_impedance_is_the_ladders_at_each_band(f_mhz):
    """End to end: the dipole's own impedance, solved with no line, carried
    through the ladder with the loss √f gives at that band."""
    za = _z(_open(ez_file(DIPOLE)), f_mhz)
    want = _ladder_zin(za, f_mhz, LOSS * math.sqrt(f_mhz / 50.0))
    got = _z(_open(_doublet()), f_mhz)
    assert abs(got - want) <= 1e-5 * abs(want), (got, want)
    # And the loss is not a detail: the lossless line answers elsewhere.
    lossless = _ladder_zin(za, f_mhz, 0.0)
    assert abs(lossless - want) > 50 * abs(got - want)


@pytest.mark.parametrize("f_mhz", [3.125, 12.5, 50.0, 200.0])
def test_the_matched_loss_is_the_cable_tables(f_mhz):
    """0.05 dB/m at 50 MHz over 20 m is 1 dB there, so 0.25, 0.5, 1 and 2 dB at
    these four: the power into the line over the power into a load that matches
    it (the impedance its own two-port repeats)."""
    y = _two_port(_pair()).data.y_at(f_mhz * 1e6)
    yc = np.sqrt(y[0, 0] ** 2 - y[0, 1] ** 2)
    yc = yc if yc.real > 0 else -yc
    assert abs(1.0 / yc - Z0) < 0.02 * Z0
    v1 = 1.0
    v2 = -y[1, 0] * v1 / (y[1, 1] + yc)
    i1 = y[0, 0] * v1 + y[0, 1] * v2
    db = 10.0 * math.log10((v1 * i1.conjugate()).real / (abs(v2) ** 2 * yc.real))
    assert db == pytest.approx(math.sqrt(f_mhz / 50.0), rel=1e-6)


# --- the two laws together -----------------------------------------------------------


@pytest.mark.parametrize("loss_mhz", [50.0, F0, 0.0])
@pytest.mark.parametrize("raw_of", [_doublet, _pair, _stub])
def test_the_two_laws_agree_to_the_last_bit_at_the_model_frequency(raw_of, loss_mhz):
    raw = raw_of(loss_mhz=loss_mhz)
    f = read_ez(raw).freq_mhz
    a, b = (read_ez(raw, line_loss=w).deck.network() for w in ("sqrt", "held"))

    def ys(net):
        return [
            x.data.y_at(f * 1e6).tobytes()
            for x in net.branches
            if isinstance(x, network.TouchstoneTwoPort | network.TouchstoneLoad)
        ]

    assert ys(a) and ys(a) == ys(b)
    assert _z(_open(raw, line_loss="held")) == pytest.approx(
        _z(_open(raw, line_loss="sqrt")), rel=1e-12
    )


def test_away_from_it_held_keeps_the_y_and_root_f_moves():
    raw = _pair()
    f0 = read_ez(raw).freq_mhz * 1e6
    follow, held = _two_port(raw).data, _two_port(raw, "held").data
    at0 = held.y_at(f0)
    for f in (7.1e6, 28.4e6, 50e6):
        np.testing.assert_array_equal(held.y_at(f), at0)
        assert np.abs(follow.y_at(f) - at0).max() > 0.01 * np.abs(at0).max()
    # The loss held is the one √f gives AT the model frequency, not the
    # 0.05 dB/m stated at 50 MHz.
    gl = np.arccosh(-at0[0, 0] / at0[0, 1])
    assert abs(gl.real) * NP_DB == pytest.approx(
        LOSS * LENGTH * math.sqrt(F0 / 50.0), rel=1e-3
    )


def test_a_line_with_no_loss_frequency_follows_root_f_from_the_model_frequency():
    for guesses in (False, True):
        imp = read_ez(_pair(loss_mhz=0.0), accept_guesses=guesses)
        assert imp.deck.fixed_frequency_advisory([7.1]) is None
        assert not any("Readings taken on request" in n for n in imp.notes)
    stated = _two_port(_pair(loss_mhz=F0)).data
    unstated = _two_port(_pair(loss_mhz=0.0)).data
    for f in (7.1e6, 28.4e6):
        np.testing.assert_allclose(unstated.y_at(f), stated.y_at(f), rtol=1e-6)


def test_the_default_is_root_f_and_a_word_that_is_no_law_is_refused():
    raw = _doublet()
    assert read_ez(raw).line_loss == "sqrt"
    assert _z(_open(raw), 7.1) == _z(_open(raw, line_loss="sqrt"), 7.1)
    with pytest.raises(ValueError, match="line_loss must be one of sqrt, held"):
        read_ez(raw, line_loss="linear")


# --- what is said --------------------------------------------------------------------


def _loss_note(raw, law=None):
    notes = [n for n in read_ez(raw, line_loss=law).notes if n.startswith("Lossy line")]
    assert len(notes) <= 1
    return notes[0] if notes else None


def test_the_note_names_the_law_that_ran_and_the_loss_frequency():
    follow = _loss_note(_pair())
    assert "line 1, 0.05 dB/m at 50 MHz" in follow and "∝ √f" in follow
    held = _loss_note(_pair(), "held")
    assert "line 1, 0.05 dB/m at 50 MHz" in held
    assert "held at the model frequency, 14.2 MHz, as chosen" in held
    for law in LAWS:
        assert "states no loss frequency" in _loss_note(_pair(loss_mhz=0.0), law)
    assert (
        _loss_note(ez_file(PAIR, lines=((1, 50.0, 2, 50.0, 50.0, 6.0, 0.66),))) is None
    )


@pytest.mark.parametrize("raw_of", [_doublet, _pair, _stub, _stub_virtual])
def test_a_held_line_is_flagged_and_not_tuned_away_from_the_model_frequency(raw_of):
    """Every place a line can sit, a stub on a virtual segment included."""
    cls = _open(raw_of(), line_loss="held")
    advise = cls.file_deck_parsed.fixed_frequency_advisory
    assert advise([F0]) is None
    note = advise([7.1])
    assert note["category"] == "FixedFrequencyNT"
    assert "lossy" in note["text"] and "held at 14.2 MHz" in note["text"]
    assert "held at 14.2 MHz" in band_opt.fixed_frequency_refusal(cls, [7.1, F0])
    assert band_opt.fixed_frequency_refusal(_open(raw_of()), [7.1, F0]) is None


def test_the_schematic_hover_names_the_law_and_the_held_frequencys_loss():
    from antennaknobs.schematic import default_elements

    (el,) = default_elements(_two_port(_pair(), "held"), None, 7.1)
    assert "0.05 dB/m at 50 MHz, the line held at its 14.2 MHz values" in el.hint
    assert el.hint.endswith("matched loss at 14.2 MHz")
    (el,) = default_elements(_two_port(_pair()), None, 7.1)
    assert "scaling as √(f/F)" in el.hint and el.hint.endswith("at 7.1 MHz")


# --- Python, the command line, the web ------------------------------------------------


def test_python_and_the_environment_choose_it_and_python_wins(tmp_path, monkeypatch):
    p = tmp_path / "m.ez"
    p.write_bytes(_doublet())

    def law(**kw):
        return builder_from_file(str(p), **kw).file_ez_line_loss

    assert law() == "sqrt" and law(line_loss="held") == "held"
    monkeypatch.setenv(LINE_LOSS_ENV, "held")
    assert law() == "held" and law(line_loss="sqrt") == "sqrt"
    monkeypatch.setenv(LINE_LOSS_ENV, "cubic")
    with pytest.raises(ValueError, match=f"{LINE_LOSS_ENV} must be one of"):
        law()


def test_the_command_lines_sweep_flags_a_held_line(tmp_path, monkeypatch, capsys):
    from antennaknobs.cli import cli

    p = tmp_path / "m.ez"
    p.write_bytes(_doublet())
    args = ["sweep", "--builder", f"@{p}", "--npoints", "2", "--param", "freq"]
    args += ["--range", "7.0", "7.2", "--fn", str(tmp_path / "s.png")]
    cli(args)
    assert "held at" not in capsys.readouterr().err
    monkeypatch.setenv(LINE_LOSS_ENV, "held")
    cli(args)
    assert "held at 14.2 MHz, as chosen" in capsys.readouterr().err


def test_a_file_that_is_not_an_ez_refuses_the_choice():
    with pytest.raises(ValueError, match="line_loss is for an EZNEC .ez"):
        builder_from_text("a.nec", "CE\nEN\n", line_loss="held")


@pytest.fixture()
def client(monkeypatch):
    st = server._DECK_SETTINGS
    monkeypatch.setattr(server, "_DECK_OPENS", decks.RateLimiter(0))
    monkeypatch.setattr(server, "_DECK_GATE", decks.DeckGate(st))
    store = decks.DeckStore(st, server._register_deck, server._unregister_deck)
    monkeypatch.setattr(server, "_DECK_STORE", store)
    yield TestClient(server.app)
    for key in list(server.EXAMPLES):
        if decks.is_deck(key):
            del server.EXAMPLES[key]


def _payload(raw, name="m.ez", **kw) -> dict:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    z = base64.urlsafe_b64encode(c.compress(raw) + c.flush()).decode().rstrip("=")
    return {"name": name, "z": z, **kw}


def _deck(client, raw, **kw):
    r = client.post("/deck", json=_payload(raw, **kw))
    assert r.status_code == 200, r.text
    return r.json()


def test_the_page_is_told_the_law_only_when_there_is_a_lossy_line(client):
    assert _deck(client, _doublet())["line_loss"] == "sqrt"
    assert _deck(client, _doublet(), line_loss="held")["line_loss"] == "held"
    assert _deck(client, _doublet(loss=0.0))["line_loss"] is None
    assert _deck(client, ez_file(DIPOLE))["line_loss"] is None


def test_an_old_link_keeps_its_key_and_gets_root_f_whatever_the_server_env(
    client, monkeypatch
):
    monkeypatch.setenv(LINE_LOSS_ENV, "held")
    raw = _doublet()
    old = _deck(client, raw)
    assert old["key"] == decks.deck_key("m.ez", raw.decode("latin-1"))
    assert old["line_loss"] == "sqrt"
    assert _deck(client, raw, line_loss="sqrt")["key"] == old["key"]
    assert _deck(client, raw, line_loss="held")["key"] != old["key"]


def test_a_bad_law_is_refused_and_another_kind_of_file_ignores_it(client):
    r = client.post("/deck", json=_payload(_doublet(), line_loss="linear"))
    assert r.status_code == 422 and "line_loss must be one of" in r.json()["detail"]
    assert decks.payload_line_loss({"name": "a.nec", "line_loss": "held"}) is None


def test_a_request_carrying_the_choice_rebuilds_that_design(client):
    p = _payload(_doublet(), line_loss="held")
    key = client.post("/deck", json=p).json()["key"]
    server._DECK_STORE._decks.clear()
    server.EXAMPLES.pop(key)
    r = client.post("/geometry", json={"geometry": key, "_deck": p})
    assert r.status_code == 200, r.text
    assert server.EXAMPLES[key].builder_cls.file_ez_line_loss == "held"


# --- exports --------------------------------------------------------------------------


@pytest.mark.parametrize("law", ["sqrt", "held"])
@pytest.mark.parametrize("dialect", ["nec2", "nec4", "nec5"])
def test_each_exported_deck_has_the_models_line_at_the_frequency_it_is_for(
    client, dialect, law
):
    """The deck's NT card is the model's two-port at the export frequency,
    off the model frequency too; read back, it says it holds only there."""
    raw = _pair()
    key = _deck(client, raw, line_loss=law)["key"]
    req = server._file_settings_request(server.example_for(key), key)
    req["measurement_freq_mhz"] = 7.1
    r = client.post("/export_nec", json={**req, "dialect": dialect})
    assert r.status_code == 200, r.text
    (card,) = [ln for ln in r.text.splitlines() if ln.startswith("NT")]
    v = [float(x) for x in card.replace(",", " ").split()[5:11]]
    want = _two_port(raw, law).data.y_at(7.1e6)
    got = [complex(*v[0:2]), complex(*v[2:4]), complex(*v[4:6])]
    np.testing.assert_allclose(
        got, [want[0, 0], want[0, 1], want[1, 1]], rtol=1e-4, err_msg=card
    )
    back = builder_from_text("back.nec", r.text).file_deck_parsed
    assert back.fixed_frequency_advisory([21.0]) is not None


@pytest.mark.parametrize("law", ["sqrt", "held"])
def test_simnec_refuses_the_line_by_name(law):
    from antennaknobs.simnec_export import SsnUnsupported, export_ssn

    with pytest.raises(SsnUnsupported, match="no SimNEC element mapping"):
        export_ssn(_open(_doublet(), line_loss=law)())
