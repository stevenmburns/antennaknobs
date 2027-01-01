"""POTA wire-gauge tradeoff: a 20 m inverted-V where the wire is a knob.

The park-activation question, as numbers (issue #318): a half-wave
inverted-V on a 7 m telescoping pole, with the **wire itself** selectable
from the `WIRES` catalog — 28 through 12 AWG, bare or PVC-insulated. Flip the
`wire_type` dropdown and watch three things move at once:

* **weight** — the Info pane reports the total wire run and its grams
  (jacket included). 28 AWG is a tenth the copper of 18 AWG.
* **radiated power** — skin-effect loss (momwire#131 distributed loading;
  PyNEC's native LD 5) shows up as a *wire loss (I²R)* row in the power
  budget and as lost tenths of a dB. Thin wire pays roughly −0.3 dB on
  this antenna; thick wire nearly nothing.
* **SWR bandwidth** — two stacked effects the sweep untangles honestly:
  thicker wire widens the resonance *geometrically* (lower ln(L/a) Q),
  while thinner wire widens it *dissipatively* — bandwidth you pay for
  in watts. The band-locked sweep shows 20 m edge-to-edge.

The PVC variants also land visibly lower in frequency than bare copper
cut to the same length — the insulated-wire velocity factor (a few
percent, King's jacket inductance), i.e. why a cut-to-formula insulated
dipole tunes long. The default `length_factor` is tuned so the stock
22 AWG PVC wire resonates near 14.1 MHz at 7 m over average ground;
switching to bare wire moves resonance UP — retune with the length knob
and note how much shorter the insulated antenna is.

Geometry is the stock `dipoles.invvee` V (same knobs) at 20 m scale.
Both engines model the full wire: momwire's distributed loading, and
PyNEC via NEC cards spelling the same coated-wire pair (the equivalent
radius on GW, LD 2 for the jacket inductance, LD 5 rescaled for the
conductor loss; issue #1523) — engine-switching holds the story steady.
"""

from types import MappingProxyType

from antennaknobs import analyses as an
from antennaknobs.network import WIRES
from antennaknobs.wire_catalog import JACKET_LOSS_KNOB
from antennaknobs.designs.dipoles.invvee import Builder as InvVee

#: The PVC wires, thinnest first, as the ``wire_type`` dropdown spells them: a
#: family over it draws one curve per gauge, each the design with its live
#: knobs and that wire.
PVC_WIRES = tuple(f"{g}-awg-pvc" for g in (28, 22, 18, 16, 14, 12))


class Builder(InvVee):
    default_params = MappingProxyType(
        {
            **InvVee.default_params,
            # 20 m: the bread-and-butter POTA band.
            "design_freq": 14.1,
            "freq": 14.1,
            # Apex on a 7 m telescoping pole (≈0.33λ up on 20 m).
            "base": 7.0,
            # Tuned for the DEFAULT wire below (22 AWG PVC) to resonate
            # near 14.1 MHz at this height over average ground — insulated
            # wire is a few percent electrically longer than bare, so this
            # sits below the bare-wire invvee factor.
            #
            # 0.9440 -> 0.9395 at momwire#874, which gave the jacket its
            # equivalent radius as well as its series inductance. The coated
            # wire is now modelled as electrically slightly SHORTER than the
            # inductance-only reading made it, so the tuned length comes in
            # 0.47 % — a retune of the same knob, not a design change.
            # Measured: at 0.9440 the stock deck read 65.38 + 7.72j; at
            # 0.9395 it reads 64.39 - 0.00j, back inside the 55-75 ohm window.
            "length_factor": 0.9395,
            "wire_type": "22-awg-pvc",
            # The jacket's dielectric loss tangent (AK#1997): 0 is lossless,
            # and a bare wire has no jacket to be lossy.
            "insulation_loss_tangent": 0.0,
            "ui_params": MappingProxyType(
                {
                    **InvVee.default_params["ui_params"],
                    "wire_type": {"enum_options": tuple(sorted(WIRES))},
                    "insulation_loss_tangent": JACKET_LOSS_KNOB,
                    # The story lives inside the band: lock the sweep to the
                    # band being measured so the SWR-bandwidth comparison
                    # reads edge-to-edge on 20 m.
                    "sweep_policy": {"anchor": "meas_freq", "band_locked": True},
                }
            ),
        }
    )

    def build_analyses(self):
        """The wire-gauge story as charts (the site's wire-gauge page), ahead
        of the inverted vee's own analyses, which this design inherits.

        A sweep caps at 6 curves, so these cross the six PVC gauges; a bare
        wire's share of the jacket is the ``wire_type`` dropdown's to show.
        Each is a family over that dropdown (AK#2114), so every gauge
        follows the live knobs the chart does not set itself: raise ``base``
        and all six wires move. Two of them tune each gauge first (``tune=``,
        AK#2115), on its own wire at the live mast: to 50 ohms for the matched
        patterns, and to the lowest worst SWR over the 20 m band edges for the
        band-tuned sweep (1.51 at 28 AWG down to 1.41 at 12 AWG on the 7 m
        mast).

        The band tune's droop is bounded to 30-55 degrees, inside the
        knob's own 0-60, because the worst edge SWR has more than one valley:
        over the whole range 28 AWG at 7 m stalls on a flat dipole (0 degrees,
        SWR 1.84), and a bound of 20 or 25 lets some gauges settle near 23-28 degrees
        at 7-9 m (1.54-1.70 for the 1.40-1.51 they can have). A mast where the
        best droop is shallower than 30 (about 12-14 m) ends at the bound, and
        the curve says so."""
        gauges = an.Cross(step=an.Sweep("wire_type", values=PVC_WIRES))
        group = "Wire gauge"
        return [
            an.Analysis(
                "Z vs length by gauge",
                an.Sweep("length_factor", 0.90, 1.0, points=21),
                cross=gauges,
                references=an.Ref(r=(50,), x=(0,)),
                group=group,
            ),
            an.Analysis(
                "resonant length by gauge",
                an.Sweep("base", 4, 10, points=13),
                cross=gauges,
                hold=an.Hold("resonance", adjust=("length_factor",)),
                views=(an.Rx(), an.Knobs()),
                references=an.Ref(r=(50,)),
                group=group,
            ),
            an.patterns(
                name="patterns by gauge",
                cross=gauges,
                views=(an.Elevation(az=0), an.Azimuth(el=30), an.PatternTable()),
                group=group,
            ),
            an.patterns(
                name="matched patterns by gauge",
                cross=gauges,
                tune=an.Hold("match_z0", adjust=("length_factor", "angle_deg")),
                views=(an.Elevation(az=0), an.Azimuth(el=30), an.PatternTable()),
                group=group,
            ),
            an.Analysis(
                "band-tuned SWR by gauge",
                an.Sweep(an.FREQUENCY, 13.5, 14.9, points=71),
                cross=gauges,
                tune=an.Hold(
                    "swr",
                    adjust=("length_factor", "angle_deg"),
                    bands=(an.Band(14.0), an.Band(14.35)),
                    mean_weight=0,
                    bounds=(an.Knob("angle_deg", 30, 55),),
                ),
                views=(an.Swr(),),
                references=an.Ref(swr=2),
                group=group,
            ),
            *super().build_analyses(),
        ]
