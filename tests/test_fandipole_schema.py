"""Schema-level checks for fandipole's ui_params + variants.

Covers the wiring between Builder.default_params['ui_params'] and the
web adapter's derived ParamSpec/ParamGroupSpec/SweepPolicy: the bands
tuple-of-dicts must surface as a repeating group headed by each row's band, the sweep policy must arrive anchored on measFreq with
band_locked=True, and the three intended variants must be discovered
with the expected n_bands counts.
"""

import antennaknobs.web.examples  # noqa: F401  — registers examples; primes the adapter
from antennaknobs.designs.multiband.fandipole import Builder
from antennaknobs.web.adapter import _derive_schema, _make_example
from antennaknobs.web.examples._base import ParamGroupSpec, ParamSpec


def _schema_by_name():
    schema = _derive_schema(Builder.default_params)
    return {s.name: s for s in schema}


def test_bands_emerges_as_group():
    by_name = _schema_by_name()
    bands = by_name["bands"]
    assert isinstance(bands, ParamGroupSpec)
    assert bands.repeat_count == "n_bands"
    assert bands.max_repeats == 5
    assert bands.label_template == "{band}"
    assert bands.slot == ("band",)


def test_bands_inner_params_are_length_factor_only():
    bands = _schema_by_name()["bands"]
    leaf_names = {p.name for p in bands.params}
    assert leaf_names == {"length_factor"}
    for p in bands.params:
        assert isinstance(p, ParamSpec)


def test_bands_default_overrides_seed_five_bands_in_canonical_order():
    bands = _schema_by_name()["bands"]
    assert len(bands.default_overrides) == 5
    assert [d["band"] for d in bands.default_overrides] == [
        "20 m",
        "17 m",
        "15 m",
        "12 m",
        "10 m",
    ]
    assert [f for _, f in Builder().operating_bands()] == [
        14.300,
        18.1575,
        21.383,
        24.97,
        28.47,
    ]


def test_n_bands_scalar_present_for_repeat_count():
    by_name = _schema_by_name()
    n_bands = by_name["n_bands"]
    assert isinstance(n_bands, ParamSpec)
    assert n_bands.kind == "int"
    assert n_bands.max == 5
    assert n_bands.min == 1


def test_sweep_policy_is_band_locked_on_meas_freq():
    ex = _make_example("fandipole", Builder)
    assert ex.sweep_policy.anchor == "meas_freq"
    assert ex.sweep_policy.band_locked is True


def test_variants_cover_five_band_and_pair_variants():
    ex = _make_example("fandipole", Builder)
    assert set(ex.variants) >= {"default", "five_band", "pair_17_15", "pair_12_10"}
    assert ex.variant_values["pair_17_15"]["n_bands"] == 2
    assert ex.variant_values["pair_12_10"]["n_bands"] == 2
    assert ex.variant_values["five_band"]["n_bands"] == 5


def test_pair_variants_keep_full_bands_tuple_for_clean_overlay():
    # Variants always carry a length-5 bands array so the frontend's
    # wholesale-overlay variant switch stays aligned with the schema's
    # max_repeats-preallocated instances; n_bands selects how many
    # render but the others are available if the user bumps the count.
    ex = _make_example("fandipole", Builder)
    for v in ("pair_17_15", "pair_12_10", "five_band"):
        assert len(ex.variant_values[v]["bands"]) == 5


def test_pair_17_15_first_two_active_bands_are_17m_and_15m():
    ex = _make_example("fandipole", Builder)
    bands = ex.variant_values["pair_17_15"]["bands"]
    assert bands[0]["band"] == "17 m"
    assert bands[1]["band"] == "15 m"


def test_pair_12_10_first_two_active_bands_are_12m_and_10m():
    ex = _make_example("fandipole", Builder)
    bands = ex.variant_values["pair_12_10"]["bands"]
    assert bands[0]["band"] == "12 m"
    assert bands[1]["band"] == "10 m"


def test_bands_cover_each_declared_freq():
    # band_locked sweep only kicks in when measFreq sits inside a
    # configured band. Guard against a future refactor that drops the
    # default HF bands from the fandipole example.
    ex = _make_example("fandipole", Builder)
    for _, f in Builder().operating_bands():
        assert any(b.min_mhz <= f <= b.max_mhz for b in ex.bands), (
            f"freq {f} falls outside every band in ex.bands"
        )
