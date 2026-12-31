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
from antennaknobs.designs.dipoles.invvee import Builder as InvVee

#: Each PVC gauge tuned for the 20 m band edges at the stock 7 m mast:
#: (length_factor, angle_deg) minimising the worse of the SWRs at 14.0 and
#: 14.35 MHz, from
#:
#:     python -m antennaknobs optimize --builder dipoles.pota_invvee \
#:         --bands 14.0,14.35 --mean-weight 0 --params length_factor angle_deg \
#:         --set wire_type=<g>-awg-pvc --bound angle_deg=30:55
#:
#: Worst edge SWR 1.51 / 1.47 / 1.45 / 1.44 / 1.42 / 1.41, 28 down to 12 AWG.
#: The bound matters for 28 AWG: over the full 0-60 degree range the search
#: stalls at a flat dipole (0 degrees, SWR 1.84). These are numbers, not a
#: hold, so they go stale when the model moves; re-run the command then.
BAND_TUNED = {
    28: (0.935495, 43.329257),
    22: (0.940759, 42.251065),
    18: (0.946908, 42.35786),
    16: (0.950292, 42.544276),
    14: (0.951101, 42.595828),
    12: (0.953517, 42.803891),
}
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
            "ui_params": MappingProxyType(
                {
                    **InvVee.default_params["ui_params"],
                    "wire_type": {"enum_options": tuple(sorted(WIRES))},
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
        The first three are a family over that dropdown (AK#2114), so every
        gauge follows the live knobs the chart does not sweep itself: raise
        ``base`` and all six wires' Z and patterns move. The band-tuned one
        is states instead, since each gauge is cut to its own length and
        droop, tuned at the stock mast. There is no pattern at a held
        resonance: a pattern refuses a hold, so the patterns are the stock
        length, where the wires differ by their loss alone."""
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
            an.Analysis(
                "band-tuned SWR by gauge",
                an.Sweep(an.FREQUENCY, 13.5, 14.9, points=71),
                cross=an.Cross(
                    states=tuple(
                        an.State(
                            f"{g} AWG PVC",
                            wire_type=f"{g}-awg-pvc",
                            length_factor=lf,
                            angle_deg=angle,
                        )
                        for g, (lf, angle) in BAND_TUNED.items()
                    )
                ),
                views=(an.Swr(),),
                references=an.Ref(swr=2),
                group=group,
            ),
            *super().build_analyses(),
        ]
