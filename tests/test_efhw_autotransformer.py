"""Multiband EFHW on a tapped autotransformer (issue #2062): a 40 m half
wave whose harmonics a capacitor in the wire pulls onto 20, 15 and 10 m,
matched by one tapped winding (coupled inductors), with the coax shield as
antenna wire and a common-mode choke.

Every figure below is over average ground in Sommerfeld (εr 13, σ 0.005),
the workbench's default ground.
"""

import dataclasses
import math

import momwire.networks as mw
import numpy as np
import pytest

from antennaknobs.designs.wire.efhw_autotransformer import (
    BANDS,
    TAPS,
    Builder,
    section_uH,
)
from antennaknobs.engines import MomwireEngine
from antennaknobs.network import Autotransformer, Network, Transformer
from antennaknobs.plane import planes_of
from antennaknobs.plane import driven_at
from antennaknobs.station import autotransformer_ratio

GROUND = dict(ground=("finite", 13.0, 0.005), ground_z=0.0)

# Three points across each band the stock tune is for; 10 m's lowest
# 600 kHz, where its SSB and CW live.
BAND_POINTS = {
    "40 m": (7.0, 7.15, 7.3),
    "20 m": (14.0, 14.175, 14.35),
    "15 m": (21.0, 21.225, 21.45),
    "10 m": (28.0, 28.3, 28.6),
}


def _with_params(**overrides):
    return Builder(params={**Builder.default_params, **overrides})


def _z(builder, plane=None):
    """The impedance at ``plane`` (a node the HUD's picker offers), solved
    as the workbench solves a picked plane: the design re-sourced there by
    `plane.driven_at`, the upstream chain cut away."""
    if plane is not None:
        pruned = driven_at(builder.build_network(), plane)
        object.__setattr__(builder, "build_network", lambda: pruned)
    (z,) = MomwireEngine(builder, **GROUND).impedance()
    return complex(z)


def _swr(z, z0=50.0):
    g = abs((z - z0) / (z + z0))
    return (1 + g) / (1 - g)


def _budget(eng):
    eng.current_distribution()
    p_in = eng._excited_p_in
    return {label: w / p_in for label, w in eng._excited_power_budget}


class _IdealBox(Builder):
    """The same wires with the winding replaced by an ideal n:1 transformer."""

    def build_network(self):
        net = super().build_network()
        n = autotransformer_ratio(*section_uH(self.taps, self.al_nH))
        # Network flattens the "box" instance into its Autotransformer branch.
        branches = [b for b in net.branches if not isinstance(b, Autotransformer)]
        branches.append(Transformer(a="tap", b="ant", n=1.0 / n))
        return Network(ports=net.ports, branches=branches, sources=net.sources)


def test_discoverable():
    from antennaknobs.cli import list_builtin_designs

    assert "wire.efhw_autotransformer" in set(list_builtin_designs())


def test_taps_are_the_named_ratios():
    """FT240-43 (A_L 1075 nH/N²): 2:14 is 4.3 / 155 µH, and every tap
    choice's ideal ratio is its turns ratio."""
    lower, upper = section_uH("2:14", 1075.0)
    assert lower == pytest.approx(4.3)
    assert upper == pytest.approx(154.8)
    for taps, (pri, total) in TAPS.items():
        assert autotransformer_ratio(*section_uH(taps, 1075.0)) == pytest.approx(
            total / pri
        )


@pytest.mark.parametrize("band", list(BAND_POINTS))
def test_stock_tune_matches_each_band(band):
    """The stock tune holds every band under 2:1."""
    for f in BAND_POINTS[band]:
        assert _swr(_z(_with_params(freq=f))) < 2.0, (band, f)


def test_the_load_cap_is_what_aligns_the_harmonics():
    """Without the cap in the wire, the harmonics fall off the bands."""
    worst = max(
        _swr(_z(_with_params(freq=f, load_c_pF=0.0)))
        for pts in BAND_POINTS.values()
        for f in pts
    )
    assert worst > 2.5


@pytest.mark.parametrize("taps", ["2:14", "2:16"])
def test_ideal_limit_is_an_ideal_transformer_on_the_same_wire(taps):
    """k → 1 with huge inductances and no loss: the tap sees Z_ant / n², the
    ideal transformer of the same ratio on the same wires."""
    shared = dict(taps=taps, k=1.0, al_nH=1e7, ql=0.0, freq=14.175)
    auto = _with_params(**shared)
    ideal = _IdealBox(params={**Builder.default_params, **shared})
    assert _z(auto) == pytest.approx(_z(ideal), rel=1e-4)


def test_leakage_is_load_bearing_on_10m():
    """At a realistic coupling the winding's leakage moves the 10 m match."""
    z98 = _z(_with_params(freq=28.3))
    z1 = _z(_with_params(freq=28.3, k=1.0))
    assert abs(z98 - z1) > 5.0


def test_power_budget_balances_and_names_every_row():
    """Radiated plus every loss row is the input power; the winding's two
    sections and the choke burn real power, the ideal capacitors none."""
    eng = MomwireEngine(_with_params(freq=14.175), **GROUND)
    fr = _budget(eng)
    assert eng._excited_efficiency + sum(fr.values()) == pytest.approx(1.0, abs=1e-6)
    winding = (
        fr["box: Autotransformer tap→ant (lower)"]
        + fr["box: Autotransformer tap→ant (upper)"]
    )
    assert winding > 0.005
    assert abs(fr["Shunt tap"]) < 1e-9
    assert abs(fr["Load load"]) < 1e-9
    assert fr["Load choke"] > 0.0
    labels = Builder.default_params["ui_params"]["budget_labels"]
    assert set(fr) - {"wire loss (I²R)"} <= set(labels)


def test_the_counterpoise_is_the_return_not_the_coax():
    """With the 4 m counterpoise the shield carries little: no choke and an
    ideal one stay near the stock match. Shrink the counterpoise with the coax
    choked off and the end-fed has no return: the match falls apart (stock
    1.60, no choke 1.60, ideal choke 1.80, 0.5 m counterpoise and ideal choke
    4.05, worst of the band points)."""

    def worst(**o):
        return max(
            _swr(_z(_with_params(freq=f, **o)))
            for pts in BAND_POINTS.values()
            for f in pts
        )

    stock = worst()
    assert abs(worst(choke="none") - stock) < 0.1
    assert worst(choke="ideal") < 2.0
    assert worst(choke="ideal", cp_len_m=0.5) > 3.0


def test_the_hud_offers_rig_tap_and_ant():
    b = Builder()
    assert planes_of(b.build_network()) == ["rig", "tap", "ant"]
    assert set(b.plane_labels()) == {"rig", "tap", "ant"}


def test_the_tap_plane_includes_the_comp_cap():
    """At the tap the comp cap is in parallel with the box, so its
    admittance adds exactly; the rig plane adds the coax on top."""
    f = 28.3
    bare = _z(_with_params(freq=f, comp_c_pF=0.0), "tap")
    with_cap = _z(_with_params(freq=f), "tap")
    y_cap = 2j * math.pi * f * 1e6 * Builder.default_params["comp_c_pF"] * 1e-12
    assert with_cap == pytest.approx(1 / (1 / bare + y_cap), rel=1e-9)
    assert abs(_z(_with_params(freq=f)) - with_cap) > 1.0


def test_the_ant_plane_is_the_bare_wire():
    """Across the feed gap, the box and its comp cap are not in the circuit:
    the high impedance the box has to match."""
    f = 14.175
    z = _z(_with_params(freq=f), "ant")
    assert z == _z(_with_params(freq=f, taps="2:16", comp_c_pF=0.0), "ant")
    assert abs(z) > 1000.0


def test_geometry_is_validated():
    with pytest.raises(ValueError, match="choke_at_m"):
        _with_params(choke_at_m=9.5).build_wires()
    with pytest.raises(ValueError, match="does not reach the ground"):
        _with_params(line_len_m=5.0).build_wires()
    with pytest.raises(ValueError, match="counterpoise"):
        _with_params(cp_len_m=10.0, cp_slope_deg=85.0).build_wires()


def test_analyses_sweep_3_to_30_and_each_band_within_the_hosted_cap():
    from antennaknobs import analyses as an
    from antennaknobs.web.cost import MAX_SWEEP_POINTS

    specs = {a.name: a for a in Builder().build_analyses()}
    assert list(specs) == ["SWR 3-30 MHz"] + [f"SWR {b[0]}" for b in BANDS]
    wide = specs["SWR 3-30 MHz"].sweep
    assert (wide.knob, wide.lo, wide.hi) == (an.FREQUENCY, 3.0, 30.0)
    for a in specs.values():
        assert a.sweep.points <= MAX_SWEEP_POINTS
        assert not an.problems(a, Builder())


# --- the core: mix 43's measured permeability through core= (AK#2090) -------
#
# The tests never touch the network: `fetch_material` reads its cache, and the
# cache holds an INVENTED table shaped like mix 43 (one relaxation near
# 4.4 MHz, μi 800), not Fair-Rite's file, which is never bundled.


def _invented_mix43_csv():
    rows = ["Frequency (Hz),mu-prime,mu-double"]
    for i in range(61):
        f = 10 ** (6 + 2 * i / 60)  # 1 to 100 MHz
        x = f / 4.4e6
        rows.append(f"{f:.6e},{800 / (1 + x * x):.6f},{800 * x / (1 + x * x):.6f}")
    return "\r\n".join(rows) + "\r\n"


@pytest.fixture
def mix43(tmp_path, monkeypatch):
    """The cache holds the invented mix 43; any fetch is a test failure."""
    monkeypatch.setenv("ANTENNAKNOBS_USER_DIR", str(tmp_path))
    (tmp_path / "ferrite").mkdir()
    (tmp_path / "ferrite" / "43.csv").write_text(
        _invented_mix43_csv(), encoding="latin-1"
    )

    def no_network(*a, **k):
        raise AssertionError("the design fetched the mix with a cache present")

    monkeypatch.setattr("urllib.request.urlopen", no_network)
    from antennaknobs.ferrite import fetch_material

    return fetch_material("43")


def _box_branch(builder):
    (box,) = [
        b for b in builder.build_network().branches if isinstance(b, Autotransformer)
    ]
    return box


def test_the_stock_box_is_the_fixed_model():
    """The default answer does not move: no core, one Q, A_L sizing."""
    box = _box_branch(Builder())
    assert Builder.default_params["core"] == "fixed"
    assert box.core is None and box.mu_ref is None
    assert box.ql == Builder.default_params["ql"]


def test_core_43_winds_the_box_on_the_mix_data(mix43):
    """``core="43"``: both sections on the fetched mix, holding their A_L
    henries at its low-frequency permeability, and ``ql`` not applied."""
    box = _box_branch(_with_params(core="43"))
    lower, upper = section_uH("2:14", 1075.0)
    assert box.core.name == "43"
    assert box.core.source == mix43.source
    assert box.mu_ref == float(mix43.mu_prime[0])
    assert (box.l_lower, box.l_upper) == (lower * 1e-6, upper * 1e-6)
    assert box.ql is None
    assert box.permeability_scale(28.3) == mix43.at(28.3) / box.mu_ref


def _momwire_tap_z(builder, z_ant, **box):
    """The tap impedance momwire's OWN reducer gives for the design's box and
    comp cap, terminated in the bare-wire ``z_ant`` (the ant plane, the load
    cap and choke in place). The box is the only path between the two
    planes, so this is the design's tap plane, exactly."""
    f = builder.freq
    lower, upper = section_uH(builder.taps, builder.al_nH)
    net = mw.Network(
        ports={"ant": mw.PortOnWire("ant"), "tap": mw.PortVirtual("tap")},
        branches=[
            mw.Autotransformer(
                "tap",
                "ant",
                l_lower=lower * 1e-6,
                l_upper=upper * 1e-6,
                k=builder.k,
                **box,
            ),  # fmt: skip
            mw.Shunt("tap", c=builder.comp_c_pF * 1e-12),
        ],
        sources=[mw.Driven("tap")],
    )
    c = builder.c_light_mhz_m
    red = mw.NetworkReducer(net, {"ant": 0, "tap": 1}, 2, c_light_mhz_m=c)
    (z,) = red.driven_impedance(np.array([[1.0 / z_ant]]), c / f)
    return complex(z)


# momwire#1736 (0.106.0) gave its Autotransformer a core, probed live.
_needs_mw_core = pytest.mark.skipif(
    "core" not in {f.name for f in dataclasses.fields(mw.Autotransformer)},
    reason="the installed momwire's Autotransformer takes no core",
)


@_needs_mw_core
@pytest.mark.parametrize("f", [7.15, 28.3])
def test_the_cored_box_answers_as_momwires_autotransformer(mix43, f):
    """The design's tap plane on mix 43 is momwire's cored Autotransformer,
    same core and mu_ref, on the same wire. The red control: momwire's
    fixed-Q box (the stock model) misses it, by more on 10 m, where μ has
    moved furthest from μi."""
    b = _with_params(core="43", freq=f)
    z_ant = _z(_with_params(core="43", freq=f), "ant")
    z_tap = _z(b, "tap")
    cored = _momwire_tap_z(b, z_ant, core=mix43, mu_ref=float(mix43.mu_prime[0]))
    assert z_tap == pytest.approx(cored, rel=1e-9)
    fixed = _momwire_tap_z(b, z_ant, ql=b.ql)
    assert abs(z_tap - fixed) > 5.0, (z_tap, fixed)
    # The stock box IS that fixed model, so the comparison can tell them apart.
    assert _z(_with_params(freq=f), "tap") == pytest.approx(fixed, rel=1e-9)


def test_the_mix_burns_more_on_10m_than_the_fixed_q(mix43):
    """The budget balances on the cored box, and the mix's μ″ puts more of
    the power into the winding at 28.3 MHz than the flat ``ql`` does."""

    def winding(**o):
        eng = MomwireEngine(_with_params(freq=28.3, **o), **GROUND)
        fr = _budget(eng)
        assert eng._excited_efficiency + sum(fr.values()) == pytest.approx(
            1.0, abs=1e-6
        )
        return (
            fr["box: Autotransformer tap→ant (lower)"]
            + fr["box: Autotransformer tap→ant (upper)"]
        )

    assert winding(core="43") > 2 * winding()


def test_an_unknown_core_is_refused():
    with pytest.raises(ValueError, match="core 'air' is not one of"):
        _with_params(core="air").build_network()
