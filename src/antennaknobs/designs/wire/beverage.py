"""Beverage receiving antenna with a ground rod at each end (AK#1707).

The low, long, terminated wire H. H. Beverage built for transatlantic
reception in the early 1920s (Beverage, Rice and Kellogg, "The Wave Antenna",
Trans. AIEE, 1923), and still the 160 m and 80 m DXer's receiving antenna of
record (J. Devoldere ON4UN, *Low-Band DXing*; W8JI's Beverage pages). A
vertically polarised wave arriving over lossy ground has its wavefront
TILTED forward, so it carries a horizontal electric field along the wire.
A signal arriving from the terminated end induces current that travels
toward the receiver in step with the wave and builds up; one arriving from
the feed end travels toward the far end and is absorbed in the terminating
resistor. **The beam points toward the terminated end** — +x here.

It is the cousin of `terminated_longwire`, which is the same terminated
traveling wave, but ~1 wl up and for transmitting, with its legs touching a
PEC plane. Here the wire is 2.5 m up, the ground is lossy by necessity (over
PEC there is no wave tilt, the image cancels the wire, and the pattern is
gone), and each end is a vertical down-lead to a GROUND ROD: a real conductor
driven into the soil, crossing z = 0. The rods and the soil are part of the
antenna; the `contact` variant replaces them with a perfect connection to the
interface, for comparison.

Geometry, (x, y, z), planar in y = 0:

      +-----------------------------------------+   z = height_m (2.5 m)
      |                                         |
      F  feed, 9:1 to the rig      term_r  ->   T   beam --> +x
    ==|=========================================|==  z = 0, soil below
      |  rod                                rod |
      |  rod_depth                              |

  * run: `length_frac` wl at the design frequency, #14 bare copper. The
    default 1.5 wl at 1.83 MHz is 245.8 m.
  * feed end (x = 0): the feed edge (0.25 m, named "feed") stands on the rod
    at z = 0, and the down-lead rises from it to the run. The source is a
    `Transformer` (impedance ratio `xfmr_ratio`, 9:1 by default) from a
    virtual rig port — the usual Beverage matching transformer.
  * far end (x = L): the down-lead comes down to the termination edge
    ("term", a `term_r` resistor), which stands on the second rod.
  * rods: vertical, `rod_depth` into the soil (1.8 m default; the knob runs
    0.6-3 m, and an 8 ft rod driven full length is 2.4 m), 16 mm (5/8 in)
    copper-clad by default (`rod_radius_m` 0.008).

TERMINATION. The run's characteristic impedance over ground is the textbook
Z0 = 138 log10(4h/d) = 523 ohm for #14 at 2.5 m; `term_r` defaults to
500 ohm. The `contact` variant confirms it: with a perfect connection at
each end the feed reads 532.2 - 0.3j ohm (momwire razor2p over average
soil), a matched line.

THE RODS ARE NOT A PERFECT GROUND, and that is the point of modelling them.
They put the soil's resistance in series with both the feed and the
termination: the feed moves from 532.2 - 0.3j (contact) to 637.0 - 72.9j
ohm (rods), the terminator's share of the input power falls from 51.7 % to
37.2 %, and F/B from 20.4 to 19.9 dB (all razor2p, average soil).

MODELLED NUMBERS, at the defaults (1.5 wl, 2.5 m, 500 ohm, 9:1, 1.8 m rods
of 16 mm), 1.83 MHz, on momwire 0.102.0 (measured 2026-12-07). Soils are
the app's presets (ARRL Table 3.1): average eps_r 13 / sigma 0.005, poor
eps_r 13 / sigma 0.002.
"Feed" is the antenna side of the transformer; RDF is `far_field.rdf_db`
(full-sphere average gain; see there); "term" is the terminator's share of
the input power (momwire's power budget; NEC-5 has no such row here):

                     feed Z (ohm)    peak dBi takeoff F/B dB RDF dB  term
  razor2p,  average  637.0 -  72.9j   -8.88    29.0   19.9   11.98  37.2 %
  NEC-5,    average  637.0 -  72.9j   -8.88    30     19.0   11.98
  razor2p,  poor     687.7 - 202.5j   -7.75    29.5   22.0   12.27  22.9 %
  NEC-5,    poor     687.8 - 202.6j   -7.75    30     21.6   12.27
  bs2,      average  635.3 -  73.8j   -8.89    28.9   20.0   11.99  37.2 %
  SG,       average  635.3 -  73.8j
  bs2,      poor     685.5 - 202.2j   -7.76    29.5   22.2   12.27  22.9 %
  SG,       poor     685.5 - 202.2j
  razor2p, average, contact variant
                     532.2 -   0.3j   -8.26    28.4   20.4   12.09  51.7 %
  razor2p, average, termination removed
                     502.4 - 612.8j   -6.83    34.6    3.1    9.92

With the wire's own #14 rods instead (`rod_radius_m=None`, the default
until the real rod) razor2p reads 677.0 - 97.6j average / 750.9 - 269.8j
poor, F/B 19.1 / 19.5 dB, RDF 11.95 / 12.22 dB, 32.9 % / 18.4 % in the
terminator, and NEC-5 677.0 - 97.6j / 751.0 - 270.0j: the thin rod puts
40-63 ohm more resistance in series at the feed.

ROD DEPTH is worth its knob (razor2p, average): 1.2 m reads 674.5 - 105.3j
ohm, F/B 19.3 dB and 32.9 % in the terminator; 2.4 m reads 617.9 - 53.5j,
19.9 dB and 39.8 %. Deeper rods are a better ground, and the antenna moves
toward the contact variant.

NEC-5 is the licensed binary (`--engine nec5`) at the same mesh; its F/B
and takeoff come off the 1-degree grid, momwire's off the refined peak
(#1669). Here the peak is flat across 29-30 degrees and F/B falls about
0.9 dB per degree of elevation, so the two read 0.4-0.9 dB apart in the
table; on the same 1-degree grid at the same elevation razor2p and NEC-5
agree to 0.01 dB (19.83 / 19.83 at 29 degrees, average soil). On the
impedance the two engines agree to 0.01 ohm on the rig side (NEC-5 reads
70.783 - 8.100j against razor2p's 70.781 - 8.095j over average soil).
Doubling the mesh (`nominal_nsegs` 42) moves the rig-side impedance
0.21 ohm (0.3 %) on both.

The absolute gain is -7.8 to -8.9 dBi and that is not a defect: a Beverage
radiates well under 1 % of what it is given (average gain -21 dB here). On
receive it is judged by RDF, not gain, because gain and average gain carry
the same loss.

ENGINES:

  * momwire razor2p, B-spline (the app's default) and sinusoidal-Galerkin
    all SERVE the rod design over both soils.
  * The 16 mm rods make it a TWO-RADIUS crossing deck with two crossing
    nodes, which momwire serves since 0.101 (momwire#2209: every node's
    above member has one radius). Before that it refused the real rod by
    name, which is why the rods used to be #14.
  * razor2p and NEC-5 agree to 0.1 ohm at the feed. B-spline and
    sinusoidal-Galerkin agree with each other to 0.01 ohm, and both read
    about 0.3 % from NEC-5: 2.0-2.3 ohm at the feed, 0.22-0.25 ohm on the
    rig side (feed Z to 0.001 ohm at the same mesh: NEC-5 637.043 - 72.904j
    average, 687.757 - 202.580j poor; razor2p 637.027 - 72.858j,
    687.726 - 202.494j; B-spline 635.269 - 73.835j, 685.514 - 202.198j;
    SG 635.265 - 73.844j, 685.512 - 202.205j). That gap is the known
    difference between momwire's B-spline buried formulation and NEC-5's,
    not a defect of this deck; razor2p is NEC-5's formulation.
  * The extended kernel: bs2 and razor2p serve it on the wires above the
    ground (the rig Z moves about 0.001 ohm); sinusoidal-Galerkin refuses
    it by name, because each rod meets its #14 edge in a radius step
    (momwire#398).
  * NEC-5 (licensed, local) serves it, above.
  * PyNEC and NEC-2 are REFUSED by name in the app: neither has a medium
    below the ground, and both solve a buried wire as if it were in air
    (PyNEC itself stops with "SEGMENT EXTENDS BELOW GROUND").

The `contact` variant is the comparison case for the NEC-2 family (AK#1707's
decision). momwire (B-spline and razor2p) and NEC-5 agree on it to 0.4 ohm
on the rig side (3.4 ohm at the feed, over average soil). PyNEC solves it
too, but it is a poor reference: NEC-2 joins a wire ending on a Sommerfeld
ground to a perfectly conducting point, which is outside its formulation,
and it reads 978.7 - 358.8j ohm at the feed where the other three read
~532.

MODELLING CONVENTIONS, and why:

  * A REAL ROD: 16 mm (`rod_radius_m` 0.008), the common 5/8 in ground
    rod, under the #14 run and down-leads. A thin rod reads more ground
    resistance than a real one, so the rod's own radius is part of what the
    model is for. `rod_radius_m=None` gives the rods the wire's #14 radius,
    the earlier default; its figures are kept above as the comparison.
  * THE RODS ARE MESHED AT THE DESIGN DENSITY, not graded into the node the
    way `buried_radial_vertical` grades its rise: every number above was
    measured on this mesh. A #14 rod graded to a 12.5 mm node segment
    passed the buried pre-flight on B-spline and razor2p as well, but it has
    not been measured, and the graded 16 mm rod has not been tried. The
    in-medium density comes from `design_eps_r` / `design_sigma` (average
    soil) and never tracks the solve's ground, so a soil sweep never
    remeshes.
  * Every segment is horizontal or vertical, and each crossing node has one
    wire above it (the feed or termination edge): the crossing serve's
    measured shape.

REQUIRES A FINITE (Sommerfeld) GROUND: `--ground finite:13,0.005`. The web
app selects it on load. A razor2p solve at the defaults, in a fresh process
with momwire's Sommerfeld disk cache off, takes about 3 s and peaks at
140 MB resident (momwire 0.102.0, laptop).
"""

from types import MappingProxyType

from antennaknobs import AntennaBuilder
from antennaknobs.network import (
    COPPER_CONDUCTIVITY,
    Driven,
    Load,
    Network,
    PortOnWire,
    PortVirtual,
    Transformer,
    Wire,
    WireSpec,
)

# #14 AWG bare copper: 1.628 mm diameter, 18.5 g/m.
AWG14 = WireSpec(radius=0.814e-3, conductivity=COPPER_CONDUCTIVITY, weight_g_per_m=18.5)

# Length of the feed and termination edges at the bottom of each down-lead.
EDGE_M = 0.25


class Builder(AntennaBuilder):
    default_params = MappingProxyType(
        {
            # 160 m. The traveling-wave pattern holds across 80 m too (the run
            # is then ~3 wl); the default mesh is sized for 1.83 MHz.
            "freq": 1.83,
            "design_freq": 1.83,
            # NOMINAL SOIL for the mesh only (average): the rods are meshed
            # per in-medium quarter-wave off these (issue #983). The solve's
            # soil comes from the ground panel / `--ground` and may differ;
            # the mesh deliberately does not track it.
            "design_eps_r": 13.0,
            "design_sigma": 0.005,
            # Run length in wavelengths at the design frequency (1.5 wl =
            # 245.8 m at 1.83 MHz).
            "length_frac": 1.5,
            # Height of the run, metres.
            "height_m": 2.5,
            # Terminating resistor, ohm: near Z0 = 138 log10(4h/d) = 523.
            "term_r": 500.0,
            # Impedance ratio of the feed transformer (9:1 into 50 ohm).
            "xfmr_ratio": 9.0,
            # Rod length into the soil, metres.
            "rod_depth": 1.8,
            # Rod radius, metres: a real 16 mm (5/8 in) ground rod. None (or
            # 0) gives the rods the wire's own #14 radius, the earlier
            # default (see MODELLING CONVENTIONS in the module docstring).
            "rod_radius_m": 0.008,
            # Rods (True) or a contact on the plane (the `contact` variant).
            "rods": True,
            "ui_params": MappingProxyType(
                {
                    # The rods exist only under a Sommerfeld half-space: the
                    # app selects finite ground + Sommerfeld on load.
                    "ground_requirement": "sommerfeld",
                    # Planar in y = 0: x-z shows the run, the leads and rods.
                    "default_view": "xz",
                    "target_z0": 50.0,
                    "length_frac": {
                        "min": 1.0,
                        "max": 2.0,
                        "step": 0.05,
                        "label": "length (wl)",
                    },
                    "height_m": {"min": 1.0, "max": 4.0, "unit": "m"},
                    "term_r": {"min": 300.0, "max": 900.0, "step": 10.0},
                    "xfmr_ratio": {
                        "min": 1.0,
                        "max": 16.0,
                        "step": 0.5,
                        "label": "transformer Z ratio",
                    },
                    "rod_depth": {"min": 0.6, "max": 3.0, "unit": "m"},
                    # Chosen by the variant picker, not a checkbox.
                    "rods": {"hidden": True},
                }
            ),
        }
    )

    # The comparison case (AK#1707): the same down-leads stop ON the plane,
    # a perfect connection to the interface, the way `terminated_longwire`
    # grounds its legs. No wire is buried, so the NEC-2 family can be asked.
    contact_params = MappingProxyType({"rods": False})

    def build_wire_material(self):
        return AWG14

    def build_wires(self):
        L = self.length_frac * self.design_wavelength
        h = self.height_m
        # Every wire meshes at the design density (the catalog's #521/#522
        # rule, `test_delta_a_lint`), the rods at their in-medium one.
        above = [
            Wire((0.0, 0.0, 0.0), (0.0, 0.0, EDGE_M), name="feed"),
            Wire((0.0, 0.0, EDGE_M), (0.0, 0.0, h)),
            Wire((0.0, 0.0, h), (L, 0.0, h)),
            Wire((L, 0.0, h), (L, 0.0, EDGE_M)),
            Wire((L, 0.0, EDGE_M), (L, 0.0, 0.0), name="term"),
        ]
        if not self.rods:
            return above
        d = self.rod_depth
        rod_spec = None
        if self.rod_radius_m:
            rod_spec = WireSpec(
                radius=self.rod_radius_m, conductivity=COPPER_CONDUCTIVITY
            )
        # Auto-meshed at the in-medium density, NOT graded: see "THE RODS
        # ARE MESHED AT THE DESIGN DENSITY" in the module docstring.
        return [
            Wire((0.0, 0.0, -d), (0.0, 0.0, 0.0), spec=rod_spec),
            *above,
            Wire((L, 0.0, 0.0), (L, 0.0, -d), spec=rod_spec),
        ]

    def build_network(self):
        return Network(
            ports={
                "feed": PortOnWire("feed"),
                "term": PortOnWire("term"),
                "rig": PortVirtual("rig"),
            },
            branches=[
                Load(port="term", r=self.term_r),
                # n is the rig:feed VOLTAGE ratio, so the rig sees
                # Z_feed / xfmr_ratio.
                Transformer(a="rig", b="feed", n=(1.0 / self.xfmr_ratio) ** 0.5),
            ],
            sources=[Driven(port="rig", voltage=1 + 0j)],
        )
