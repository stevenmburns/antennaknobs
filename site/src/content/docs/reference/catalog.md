---
title: Design catalog
description: The built-in antenna designs, by family — each one a readable AntennaBuilder you can copy as a starting point.
---

Every built-in design is an [`AntennaBuilder`](/concepts/model/) whose source is
meant to be read and copied. Address them as `family.name` (the same names
`python -m antennaknobs list` prints), and open any in the [live
simulator](https://app.antennaknobs.dev/) to drag its knobs. Many are modelled
after L. B. Cebik (W4RNL)'s articles.

:::caution[Buried-wire designs need a finite ground]
Four designs put conductors *below* the surface —
`verticals.buried_radial_vertical`, `verticals.elevated_buried_counterpoise`,
`specialty.buried_dipole`, and `wire.beverage` (its ground rods). A buried
wire only means anything under a Sommerfeld half-space, which is chosen at
solve time rather than by the design, so solve them with
`--ground finite:<eps_r>,<sigma>` (e.g. `--ground finite:13,0.005`). The app
withholds PyNEC and NEC-2 from buried decks: neither has a medium below the
ground, and both solve a buried wire as though it were in air. A licensed
local NEC-5 (`--engine nec5`) serves buried decks as of v0.61.0. Since the one-rise hub spelling (issue #1108) **both engines run
the buried-radial vertical's default spelling**: N radials to a buried hub
with one rise to the node,
which momwire's crossing serve and NEC-5 both accept. The variants are
narrower: `bundle` (the pre-#1108 default's N coincident rises) is served by
momwire's B-spline lane alone, and `detached` (the stake convention: radials
lying in the dirt, touching nothing) is refused by every engine here — momwire
by name, and the NEC-5 wrapper because a conductor that stops on the interface
above buried wires has no documented ground-card spelling. On the shared
default the two engines agree to a fraction of an ohm in resistance (0.3 Ω
at 40 m over average soil at the shipped mesh, 0.2 Ω at twice it).
A deck's first momwire solve builds its below-interface Sommerfeld tables
(cached on disk thereafter); warm solves run in seconds — the
crossing-junction kernels got their C++ twin in momwire 0.41.0. In the
[web app](https://app.antennaknobs.dev/) these designs declare the
requirement themselves: loading one auto-selects finite ground with the
Sommerfeld method (the panel notes it), so the default
reflection-coefficient method's by-name refusal never lands in your lap.
:::

:::note[The Beverage and its ground rods]
`wire.beverage` is a 1.5 wl, 2.5 m high Beverage for 160 m (245.8 m of #14
at 1.83 MHz) with a 500 Ω terminator, a 9:1 feed transformer, and a 1.8 m,
16 mm ground rod at each end; the beam points toward the terminated end. The
rods cross into the soil, and momwire's `bs2` (the app's default),
`sg` and `razor2p` all serve them. At the defaults, against a licensed NEC-5 at the same mesh:

| 1.83 MHz, defaults | feed Z (Ω) | peak | F/B | RDF |
| --- | --- | --- | --- | --- |
| `razor2p`, average soil (13, 0.005) | 637.0 − j72.9 | −8.88 dBi | 19.9 dB | 11.98 dB |
| NEC-5, average soil | 637.0 − j72.9 | −8.88 dBi | 19.0 dB | 11.98 dB |
| `razor2p`, poor soil (13, 0.002) | 687.7 − j202.5 | −7.75 dBi | 22.0 dB | 12.27 dB |
| NEC-5, poor soil | 687.8 − j202.6 | −7.75 dBi | 21.6 dB | 12.27 dB |

The feed is the antenna side of the transformer. `razor2p` and NEC-5 are
0.01 Ω apart on the 50 Ω side of it. Their F/B differs only because NEC-5's
comes off its 1° grid at 30° elevation and `razor2p`'s off the refined peak
at 29-29.5°; at the same elevation the two agree to 0.01 dB. `bs2` and `sg`
agree with each other to 0.01 Ω and read about 0.3 % from NEC-5:

| feed Z (Ω), same mesh | average soil | poor soil |
| --- | --- | --- |
| NEC-5 | 637.04 − j72.90 | 687.76 − j202.58 |
| `razor2p` | 637.03 − j72.86 | 687.73 − j202.49 |
| `bs2` | 635.27 − j73.84 | 685.51 − j202.20 |
| `sg` | 635.27 − j73.84 | 685.51 − j202.21 |

That 2 Ω at the feed (0.2 Ω on the 50 Ω side) is the known difference
between momwire's B-spline buried formulation and NEC-5's; `razor2p` is
NEC-5's formulation, which is why it lands on it. The low absolute gain is normal for a
Beverage, which is judged by its RDF (the receiving directivity factor, peak
gain over average gain). `rod_radius_m` set to none gives the rods the
wire's own #14 radius, the earlier default, which reads about 40 Ω more
resistive at the feed (677.0 − j97.6 Ω on `razor2p` and NEC-5, average
soil). The `contact` variant
stops the down-leads on the ground plane instead of in rods; there `razor2p`,
`bs2` and NEC-5 agree to within 4 Ω at the feed (532.2 − j0.3 Ω on
`razor2p`, average soil), a matched line. The module
docstring carries the rest: rod depth, the terminator's share of the power,
and the extended kernel on the stepped rod.
:::

## Dipoles

<!-- catalog:begin dipoles -->
| Design | Notes |
| --- | --- |
| `dipoles.dipole_turnstile` | Crossed dipoles fed in phase quadrature (turnstile) |
| `dipoles.folded_invvee` | Folded inverted-vee — the folded dipole's impedance step-up, with drooped arms |
| `dipoles.folded_invvee_balun` | Folded inverted-V fed through a 4:1 balun and real coax — the `Transformer` showcase (issue #301) |
| `dipoles.invvee` | Inverted-vee dipole — the default quickstart example · variants: `classic_edz`, `dipole`, `three_halves` |
| `dipoles.invvee_apex` | Inverted-vee fed at its exact apex — no bridge wire (issue #898) · variants: `classic_edz`, `dipole`, `three_halves` |
| `dipoles.invvee_catenary` | Inverted-vee dipole whose arms hang as real catenaries (issue #698, unit 2) |
| `dipoles.invvee_coax_station` | Inverted-V fed through real coax — the classic "resonant antenna on 50 Ω line" station, modelled from the rig (issue #300) · variants: `classic_edz`, `dipole`, `three_halves` |
| `dipoles.invvee_endport` | Inverted-vee (or flat dipole) fed across a real gap between its arm ends · variants: `classic_edz`, `dipole`, `three_halves` |
| `dipoles.koch_dipole` | Koch fractal dipole (L. B. Cebik, W4RNL -- "fractal antennas") |
| `dipoles.ocf_dipole` | Off-Center-Fed dipole (Windom): a half-wave fed away from the middle (L. B. Cebik, W4RNL) |
| `dipoles.pota_invvee` | POTA wire-gauge tradeoff: a 20 m inverted-V where the wire is a knob · variants: `classic_edz`, `dipole`, `three_halves` |
| `dipoles.short_dipole_loaded` | Center-loaded shortened dipole — the Load-branch showcase for issue #65 |
| `dipoles.two_wire_doublet` | One straight wire fed anywhere along it: the resonant splits, from the centre-fed half wave through the OCF and EFHW to the 1 λ doublet (AK#2037) |
<!-- catalog:end dipoles -->

## Loops

The delta loop is the catalog's teaching showpiece — one loop laid out **four
ways** (`delta_loop`, `delta_loop_flyby`, `delta_loop_reflected`,
`delta_loop_topdown`), all exposing the same knobs (`base`, `length_factor`,
`angle_deg`) and producing byte-identical wires. They differ only in *how you
specify the geometry*, from writing every corner as coordinates to flying the
whole shape with a `Drone` — see
[Many ways to express geometry](/concepts/authoring/).

<!-- catalog:begin loops -->
| Design | Notes |
| --- | --- |
| `loops.bisquare` | Bi-square: a two-wavelength loop worked as a vertical broadside curtain (L. B. Cebik, W4RNL) |
| `loops.delta_loop` | Corner-fed full-wave delta loop; corner coordinates from a closed-form expression for the top corner · variants: `z100`, `z200` |
| `loops.delta_loop_flyby` | The shipped delta loop, laid down as a full **drone flyby** — fly the whole perimeter and let the flight do the work, no coordinates written |
| `loops.delta_loop_reflected` | The shipped delta loop, built as a **reflection hybrid**: the drone is a trig-free *point finder*, an ``ry`` mirror gives the left half for free, and ``build_path`` stitches the corners |
| `loops.delta_loop_slanted` | Delta loop tilted out of the vertical plane by a slant_deg knob · variants: `slant0`, `slant30` |
| `loops.delta_loop_topdown` | The shipped delta loop, built as a **top-down reflection flight**: the same reflection hybrid as ``delta_loop_reflected``, but the flight starts *at the top* — so the top height is right from move one and there is **no z-offset pass** |
| `loops.diamond_loop` | Full-wave diamond (square) loop fed at the bottom corner · variants: `z100`, `z200` |
| `loops.diamond_loop_turnstile` | Two diamond loops crossed and fed in phase quadrature (turnstile) |
| `loops.horizontal_loop` | Horizontal full-wave loop / "loop skywire" (L. B. Cebik, W4RNL) |
| `loops.horizontal_loop_drone` | A horizontal square loop, vertex-fed, authored with the 3D-turtle Drone |
| `loops.inv_delta_loop` | Inverted delta loop — the triangle flipped so the feed edge sits at the top · variants: `z100`, `z200` |
| `loops.quad` | Two-element cubical quad beam (L. B. Cebik, W4RNL) |
| `loops.skyloop_lmatch` | 80 m triangular skyloop run on 17 m, matched to 50 Ω with an L-network — the `Shunt`-branch showcase for issue #65 (Q2, shunt-to-common) · variants: `band_locked` |
| `loops.triangular_skyloop` | Triangular horizontal full-wave loop ("skyloop"), fed at a corner · variants: `band_locked` |
<!-- catalog:end loops -->

## Beams

<!-- catalog:begin beams -->
| Design | Notes |
| --- | --- |
| `beams.hb9cv` | ZL-Special / HB9CV: a 2-element all-driven phased beam (L. B. Cebik, W4RNL) |
| `beams.hexbeam` | Hex beam — a W-folded 2-element beam on a hexagonal spreader footprint · variants: `opt` |
| `beams.moxon` | Moxon rectangle — a 2-element beam with folded-back element tips · variants: `opt`, `original` |
| `beams.moxon_turnstile` | Moxon turnstile: two up-firing Moxons in real quadrature (L. B. Cebik, W4RNL, QST Aug 2001 pp |
| `beams.owa_yagi` | OWA Yagi: 4 elements, whole-band flat 50-ohm feed (NW3Z/WA3FET concept, systematized by L. B. Cebik, W4RNL) |
| `beams.owa_yagi_6el` | 6-element OWA Yagi — Cebik's 2 m band-flat beam, wavelength-scaled (issue #497's first VHF-native design) · variants: `band70cm` |
| `beams.phased_driver_yagi` | 40 m wide-band phased-driver wire Yagi (L. B. Cebik, W4RNL, "Wide-Band 40-Meter Yagis", Part 3) |
| `beams.yagi` | Yagi-Uda parasitic beam (driven element + reflector + directors) |
| `beams.yagi_endport` | Yagi-Uda whose driven element is fed across a real gap between its arm ends |
<!-- catalog:end beams -->

## Verticals

<!-- catalog:begin verticals -->
| Design | Notes |
| --- | --- |
| `verticals.bobtail` | Bobtail curtain: a 3-element vertically-polarised broadside array (L. B. Cebik, W4RNL) |
| `verticals.bruce` | Bruce array: a series-fed vertically-polarised curtain (L. B. Cebik, W4RNL) |
| `verticals.buried_radial_vertical` | Ground-mounted quarter-wave vertical over a BURIED radial screen — the classic 40 m base-fed vertical, modelled with the radials where they actually are: in the dirt (momwire#524 phase 2, the crossing serve) · variants: `bundle`, `detached`, `surface` |
| `verticals.challenger` | KJ6ER's "Challenger" — off-center-fed halfwave vertical with 4:1 unun · variants: `band10`, `band12`, `band17`, `band20`, `band6`, `plus` |
| `verticals.collinear_stub` | Two-section collinear vertical (λ/4 under λ/2) and the stub that co-phases it, against three substitutes that do not · variants: `bl_stub`, `bl_stub_diffonly`, `coax_sleeve`, `lc_trap`, `open_circuit` |
| `verticals.dominator` | KJ6ER's "Dominator" — end-fed halfwave vertical with 49:1 transformer · variants: `band10`, `band12`, `band17`, `plus` |
| `verticals.elevated_buried_counterpoise` | Elevated vertical with elevated radials over a DETACHED buried ground screen — every conductor wholly above or wholly below the soil, nothing at the interface (momwire#553, the buried serve) |
| `verticals.elt_whip` | Parametric rebuild of the ELT whip on a 96-inch rounded ground-plane grid — the heavier of the two classic NEC performance benchmarks (``whip_antenna_8ft_groundplane.nec`` from the W8IO NEC benchmarks page, http://www.w8io.com/nec-benchmarks.htm): 434 deck wires, ~4,400 segments · variants: `coarse`, `hex6`, `sym4` |
| `verticals.four_square` | Four-square phased vertical array -- the diagonal-firing quadrature box (L. B. Cebik, W4RNL) |
| `verticals.half_square` | Half-square: a vertically-polarised wire antenna (L. B. Cebik, W4RNL) |
| `verticals.inverted_l` | Inverted-L: a bent, top-loaded vertical (L. B. Cebik, W4RNL) |
| `verticals.inverted_l_tmatch` | 10 m inverted-L worked on the 12 m band through a T-network tuner — the first design with a pure interior circuit node (series C, shunt L, series C), exercising the MNA network core on the classic "wire antenna + T-match" situation |
| `verticals.jpole` | J-pole: an end-fed half-wave matched by a quarter-wave stub (L. B. Cebik, W4RNL) |
| `verticals.m0agp_invl` | M0AGP's 160 m inverted L, and his "DX gain" comparison with a full-size vertical |
| `verticals.phased_verticals` | Two-element phased vertical array -- the 90-degree cardioid (L. B. Cebik, W4RNL) |
| `verticals.pota_performer` | KJ6ER's "POTA PERformer" — elevated quarter-wave with tuned radials · variants: `band10`, `band12`, `band17`, `band20`, `band6`, `omni`, `single_radial` |
| `verticals.raised_vertical` | Elevated quarter-wave vertical, fed above ground |
| `verticals.rectangle` | Rectangle "magnetic slot" SCV: a flattened 1 wl loop (L. B. Cebik, W4RNL) |
| `verticals.right_angle_delta` | Right-Angle Delta: the coax-friendly SCV delta (L. B. Cebik, W4RNL) |
| `verticals.stub_matched_vertical` | Quarter-wave vertical matched with nothing but cable (issue #648) |
| `verticals.tri_moxon` | Tri-Moxon switched vertical array (L. B. Cebik, W4RNL, 10-10 News #51) · variants: `dir2`, `dir3` |
| `verticals.vertical` | Quarter-wave vertical over ground |
<!-- catalog:end verticals -->

## Wire antennas & curtains

<!-- catalog:begin wire -->
| Design | Notes |
| --- | --- |
| `wire.beverage` | Beverage receiving antenna with a ground rod at each end (AK#1707) · variants: `contact` |
| `wire.doublet_balanced_tuner` | Center-fed doublet on open-wire line into a genuinely balanced tuner — the `FloatingBalun` showcase (issue #589) |
| `wire.doublet_ladder_tuner` | 88 ft doublet + 100 ft of 600 Ω open-wire line + lossy T-network tuner — the "non-resonant wire and a matchbox" station, modelled from the rig (issue #300) · variants: `classic_edz`, `dipole`, `three_halves` |
| `wire.doublet_remote_tuner` | Centre-fed doublet on window line, through a balun into a REMOTE L-NETWORK TUNER — WA7ARK's station on QRZ · variants: `band_loss` |
| `wire.edz` | Extended Double Zepp: 1.25 wl centre-fed doublet + series match (L. B. Cebik, W4RNL) |
| `wire.efhw_autotransformer` | Multiband end-fed half wave (40/20/15/10 m) on a tapped autotransformer, with a harmonic-aligning capacitor in the wire (issue #2062) |
| `wire.efhw_sloper` | End-fed half-wave sloper with a real 49:1 unun — "the POTA antenna, complete" (issue #329) · variants: `band40` |
| `wire.expanded_lazy_h` | Expanded Lazy-H: two stacked EDZs fed through a real phasing harness (L. B. Cebik, W4RNL) |
| `wire.lazy_h` | Lazy-H: two stacked collinear elements fed in phase (L. B. Cebik, W4RNL) |
| `wire.longwire` | Resonant multi-wavelength long-wire (L. B. Cebik, W4RNL) |
| `wire.rhombic` | Terminated rhombic: a traveling-wave directional long-wire (L. B. Cebik, W4RNL, "Long-Wire Antennas" / "The Terminated Vee-Beam and Rhombic") |
| `wire.sterba` | Sterba curtain: a broadside, bidirectional, horizontally-polarised curtain array (E. J. Sterba, Bell Labs, 1930s) |
| `wire.sterba_bl` | Sterba curtain whose interior risers are ideal balanced line, not wire (momwire-only) |
| `wire.sterba_tl` | Sterba curtain, transmission-line sister design of `sterba.py` |
| `wire.terminated_longwire` | Terminated end-fed long-wire: the directional single wire (L. B. Cebik, W4RNL, "Long-Wire Antennas", Part 2) |
| `wire.vbeam` | Resonant V-beam: two long wires splayed into a V (L. B. Cebik, W4RNL) |
| `wire.w8jk` | W8JK flat-top beam: a 2-element all-driven 180-degree array (L. B. Cebik, W4RNL, after John Kraus W8JK) |
| `wire.zepp` | End-fed half-wave "Zepp" with a tuned-stub feeder (L. B. Cebik, W4RNL) |
<!-- catalog:end wire -->

## Broadband

<!-- catalog:begin broadband -->
| Design | Notes |
| --- | --- |
| `broadband.discone` | Discone: a broadband vertical (disc + cone), modelled as a wire cage (L. B. Cebik, W4RNL) |
| `broadband.g5rv` | G5RV doublet with a matched-line section (analysed at length by L. B. Cebik, W4RNL, "The G5RV Antenna") |
| `broadband.lpda` | Log-periodic dipole array (LPDA) (L. B. Cebik, W4RNL; ARRL Antenna Book LPDA chapter) |
| `broadband.t2fd` | T2FD -- Terminated Tilted Folded Dipole (G2BCX; modeled per L. B. Cebik, W4RNL, "broadband wire antennas") |
<!-- catalog:end broadband -->

## Multiband

<!-- catalog:begin multiband -->
| Design | Notes |
| --- | --- |
| `multiband.fandipole` | Fan dipole — parallel dipoles off one feed for several bands · variants: `five_band`, `pair_12_10`, `pair_17_15` |
| `multiband.hexbeam_5band` | Stacked hexbeam: up to 5 concentric hexbeam shapes stacked along z, each sized to its own band's wavelength, sharing one common feed by default (band 0 driven, the rest coupled up the stack — see the feed-mode note below) · variants: `opt`, `opt_coupled`, `opt_physical` |
| `multiband.trap_dipole` | Dual-band trap dipole — Load(parallel=True) showcase for issue #65 |
| `multiband.trap_fan_dipole` | Four-band trapped fan dipole — combines `fandipole` geometry with the `trap_dipole` Load(parallel=True) idiom · variants: `band0_full`, `band0_inner`, `band1_full`, `band1_inner` |
| `multiband.twoband_fan_dipole` | Two-band fan (parallel) dipole — two dipoles bonded at a common feed |
<!-- catalog:end multiband -->

## Arrays

Phased / stacked arrays of the elements above. They solve on dense `bs2` by
default; the `arrayblock` solver pays only on much larger arrays of identical
elements (see [the solver guide](/reference/solver/#basis-functions)):

<!-- catalog:begin arrays -->
| Design | Notes |
| --- | --- |
| `arrays.bowtie16x1` | 16-element linear bowtie array — sixteen identical bowtie elements on a single row (constant height), each fed in phase |
| `arrays.bowtie1x2_bl` | 1x2 stacked bowtie array with a balanced-line corporate feed |
| `arrays.bowtie4x4` | 4x4 broadside bowtie panel — sixteen identical bowtie elements on a regular y-z grid, each fed in phase |
| `arrays.bowtiearray` | 2x2 phased stack of bowtie dipoles |
| `arrays.bowtiearray1x2` | Side-by-side bowtie pair (1x2) |
| `arrays.bowtiearray2x4` | 2x4 phased bowtie curtain — the catalog's largest stack |
| `arrays.delta_looparray` | Side-by-side delta-loop pair (1x2) · variants: `dy3`, `dy35`, `dy45` |
| `arrays.delta_looparray_1x4` | Four delta loops in a broadside row (1x4) |
| `arrays.delta_looparray_1x4_grouped` | 1x4 delta-loop row with per-group knobs (inner/outer pairs tuned separately) |
| `arrays.delta_looparray_2x2` | 2x2 phased stack of delta loops |
| `arrays.delta_looparray_network` | delta_looparray driven by two TLs from a central virtual driver |
| `arrays.folded_invveearray` | 2x2 phased stack of folded inverted-vees |
| `arrays.hentenna_array` | Side-by-side hentenna pair (1x2) |
| `arrays.hourglass_array` | Side-by-side hourglass pair (1x2) |
| `arrays.invveearray` | 2x2 phased stack of inverted-vee dipoles · variants: `old` |
| `arrays.lumped_coupled_pair` | Lumped-coupled dipole pair — the TwoPort-branch showcase for issue #65 |
| `arrays.moxonarray` | 2x2 phased stack of Moxon rectangles |
| `arrays.yagiarray` | 2x2 phased stack of Yagi beams |
<!-- catalog:end arrays -->

## Specialty

<!-- catalog:begin specialty -->
| Design | Notes |
| --- | --- |
| `specialty.bowtie` | Bowtie dipole — triangular fan arms for broadened bandwidth |
| `specialty.buried_dipole` | Wholly-buried horizontal dipole — the underground cousin of the beverage-on-ground, and the simplest thing momwire's buried serve can be asked (momwire#553 phase 0) |
| `specialty.continuous_helix` | Normal-mode helical vertical, continuous winding (L. B. Cebik, W4RNL) |
| `specialty.faceted_helix` | Normal-mode helical vertical, faceted winding (L. B. Cebik, W4RNL) |
| `specialty.hentenna` | Hentenna — the Japanese rectangular loop, fed off-center for vertical polarization · variants: `z100`, `z50` |
| `specialty.hentenna_slant` | Slanted hentenna parameterised by top-rectangle perimeter + two aspect ratios · variants: `z100`, `z50` |
| `specialty.hourglass` | Hourglass loop — a crossed (bowtie-folded) rectangular loop |
| `specialty.hourglass_slant` | Hourglass loop tilted out of the vertical plane |
<!-- catalog:end specialty -->

:::note[Generated from source]
The listings on this page are generated by `scripts/generate_catalog.py` from
the package's design tree — each entry's description is the first sentence of
the design module's docstring, and its variants come from the `*_params`
convention. Do not edit the tables by hand; edit the docstrings and
regenerate. The test suite fails if this page drifts from the code.
:::
