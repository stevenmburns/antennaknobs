"""Stacked hexbeam: up to 5 concentric hexbeam shapes stacked along z,
each sized to its own band's wavelength, sharing one common feed by default
(band 0 driven, the rest coupled up the stack — see the feed-mode note below).

Each band reuses the single-band hexbeam geometry (driver hex with t0/t1
tip segments, reflector hex, 1-segment T->S feed gap). Per-band sizing
follows the momwire convention: halfdriver = halfdriver_factor * lambda/4.
Bands stack along z at z = base + (n_bands - 1 - i) * z_spacing, so
band 0 (longest wavelength) sits on top and band N-1 sits at base —
the usual physical convention for stacked Yagi/hexbeam towers.

Two feed modes are exposed via daisy_chain:
  * True (default) — single feed: only band 0 is driven externally; the
    lower bands couple up the stack via 50 ohm TL jumpers of length
    z_spacing between successive feeds. Modelled with build_network() (an
    engine-agnostic circuit reduction over the antenna's multiport Y), so
    it works on momwire AND PyNEC — this is the physical "one coax" hexbeam.
  * False — independent per-band feeds: every band driven separately with
    V = 1+0j (inline `ex`, no network). The response carries one entry in
    feeds[] per band so the Smith chart shows each band's own driving-point
    Z — a tuning aid, not the physical feed.

(Prior to the build_network() rewrite this was a PyNEC-only build_tls()
daisy chain; momwire could not model the jumpers. That path is gone.)
"""

import itertools
import math
from types import MappingProxyType

from antennaknobs import AntennaBuilder, C_LIGHT_MHZ_M
from antennaknobs.network import Driven, Network, PortOnWire, TL, Wire

_MAX_BANDS = 5

# The frequency (MHz) each band's hex is sized to and measured at.
_BAND_MHZ = {
    "20 m": 14.300,
    "17 m": 18.1575,
    "15 m": 21.383,
    "12 m": 24.97,
    "10 m": 28.47,
}

# Per-band canonical defaults. Each band carries the
# three shape factors that scale the hexbeam against its wavelength.
# Variants pick a subset (n_bands of these become active) but the tuple
# always has length _MAX_BANDS so variant overlay stays aligned with the
# frontend's preallocated group instances.
_BAND_20M = {
    "band": "20 m",
    "halfdriver_factor": 1.071,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1243,
}
_BAND_17M = {
    "band": "17 m",
    "halfdriver_factor": 1.071,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1243,
}
_BAND_15M = {
    "band": "15 m",
    "halfdriver_factor": 1.071,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1243,
}
_BAND_12M = {
    "band": "12 m",
    "halfdriver_factor": 1.071,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1243,
}
_BAND_10M = {
    "band": "10 m",
    "halfdriver_factor": 1.071,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1243,
}

# Feed-gap half-spacing in meters between T and S knots. Matches the
# single-band hexbeam (designs/hexbeam.py:28).
_FEED_GAP = 0.05


def _band_anchors(halfdriver, tipspacer_factor, t0_factor):
    """Hex anchors for one band at z=0. Lifted from designs/hexbeam.py
    so the 5-band file stays self-contained — if a third user appears,
    factor into a shared helper module."""
    radius = halfdriver / (2 - t0_factor - tipspacer_factor)
    tipspacer = radius * tipspacer_factor
    t0 = radius * t0_factor
    t1 = radius - tipspacer - t0

    sin30 = 0.5
    cos30 = math.sqrt(3) / 2

    def rx(p):
        return -p[0], p[1], p[2]

    def ry(p):
        return p[0], -p[1], p[2]

    A = (radius * cos30, radius * sin30, 0)
    B = (A[0] - t1 * cos30, A[1] + t1 * sin30, 0)
    D = (0, radius, 0)
    C = (D[0] + t0 * cos30, D[1] - t0 * sin30, 0)
    E = rx(A)
    F = ry(E)
    G = ry(D)
    H = ry(C)
    II = ry(B)
    J = ry(A)
    S = (_FEED_GAP * cos30, _FEED_GAP * sin30, 0)
    T = ry(S)

    return {
        "S": S,
        "A": A,
        "B": B,
        "C": C,
        "D": D,
        "E": E,
        "F": F,
        "G": G,
        "H": H,
        "I": II,
        "J": J,
        "T": T,
    }


# Per-band shape factors after a sequential single-band tune against
# Z = 50 + 0j on PyNEC (free space, no ground). One band at a time with
# n_bands=1 — scripts/tune_hexbeam_5band_band.py. Inter-band coupling
# wasn't modelled in this pass; expect Z to drift a few ohms when all
# five bands coexist. Use as a starting point for full 5-band joint
# tuning.
_BAND_20M_OPT = {
    "band": "20 m",
    "halfdriver_factor": 1.0533,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1448,
}
_BAND_17M_OPT = {
    "band": "17 m",
    "halfdriver_factor": 1.0556,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1431,
}
_BAND_15M_OPT = {
    "band": "15 m",
    "halfdriver_factor": 1.0572,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1417,
}
_BAND_12M_OPT = {
    "band": "12 m",
    "halfdriver_factor": 1.0590,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1403,
}
_BAND_10M_OPT = {
    "band": "10 m",
    "halfdriver_factor": 1.0582,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.1379,
}


# Coupled-mode tune from scripts/tune_hexbeam_5band_coupled.py — bands
# stay present at every objective evaluation so the optimiser sees real
# inter-band coupling. Four passes converged with worst |Z - 50| ≈ 7.7 Ω
# on band 1 (resistance stuck at ~42; reactance went to ~0 everywhere).
# Better starting point than _BAND_*_OPT for the joint solve, but you'd
# need a 3-knob tune (add tipspacer_factor) or relax R to push closer
# to a perfect 50+0j match.
_BAND_20M_COUPLED = {
    "band": "20 m",
    "halfdriver_factor": 1.04834,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.14394,
}
_BAND_17M_COUPLED = {
    "band": "17 m",
    "halfdriver_factor": 1.05036,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.14025,
}
_BAND_15M_COUPLED = {
    "band": "15 m",
    "halfdriver_factor": 1.04961,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.14056,
}
_BAND_12M_COUPLED = {
    "band": "12 m",
    "halfdriver_factor": 1.04908,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.14045,
}
_BAND_10M_COUPLED = {
    "band": "10 m",
    "halfdriver_factor": 1.06693,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.14665,
}


# Physical-feed tune from scripts/tune_hexbeam_5band_physical.py (issue
# #921) — the objective is the one-coax (daisy_chain=True) drive point:
# each evaluation solves the full 5-port Y and reduces the TL jumper
# chain + single Driven source, so the optimiser tunes the Z a builder's
# coax actually sees, not the multi-feed aid. Started from _BAND_*_COUPLED;
# converged in 2 passes to worst |Z - 50| ≈ 0.5 Ω (momwire, base mesh).
_BAND_20M_PHYSICAL = {
    "band": "20 m",
    "halfdriver_factor": 1.06951,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.14969,
}
_BAND_17M_PHYSICAL = {
    "band": "17 m",
    "halfdriver_factor": 1.04649,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.13153,
}
_BAND_15M_PHYSICAL = {
    "band": "15 m",
    "halfdriver_factor": 1.06392,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.16136,
}
_BAND_12M_PHYSICAL = {
    "band": "12 m",
    "halfdriver_factor": 1.06099,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.16279,
}
_BAND_10M_PHYSICAL = {
    "band": "10 m",
    "halfdriver_factor": 1.07225,
    "tipspacer_factor": 0.1312,
    "t0_factor": 0.16442,
}


class Builder(AntennaBuilder):
    default_params = MappingProxyType(
        {
            "design_freq": 14.300,
            "freq": 14.300,
            "base": 7.0,
            "z_spacing": 0.2,
            # Single common feed (band 0 + jumpers up the stack) by default —
            # the physical one-coax hexbeam. False drives every band
            # independently for per-band Z study.
            "daisy_chain": True,
            "n_bands": _MAX_BANDS,
            "bands": (_BAND_20M, _BAND_17M, _BAND_15M, _BAND_12M, _BAND_10M),
            "ui_params": MappingProxyType(
                {
                    "sweep_policy": {
                        "anchor": "meas_freq",
                        "band_locked": True,
                    },
                    "bands": {
                        "label_template": "{band}",
                        "repeat_count": "n_bands",
                        "max_repeats": _MAX_BANDS,
                        "slot": ("band",),
                        "retired": {
                            "freq": "each hex is built for a fixed band. Resize "
                            "it with bands.{i}.halfdriver_factor, and move the "
                            "measurement frequency to measure on a band.",
                        },
                        "halfdriver_factor": {
                            "min": 0.9,
                            "max": 1.2,
                        },
                        "tipspacer_factor": {
                            "min": 0.05,
                            "max": 0.30,
                        },
                        "t0_factor": {
                            "min": 0.05,
                            "max": 0.30,
                        },
                    },
                    "n_bands": {
                        "min": 1,
                        "max": _MAX_BANDS,
                        "step": 1,
                    },
                    "z_spacing": {
                        "min": 0.05,
                        "max": 3.0,
                        "step": 0.01,
                        "precision": 2,
                        "unit": " m",
                    },
                    "daisy_chain": {
                        "label": "Single common feed (daisy-chain)",
                    },
                }
            ),
        }
    )

    # Sequential single-band tune against Z = 50 + 0j on PyNEC.
    # See _BAND_*_OPT comment and scripts/tune_hexbeam_5band_band.py.
    # Tuned variants overlay default_params, differing only in the per-band
    # shape factors (design_freq / freq / base / z_spacing / daisy_chain /
    # n_bands all come from default).
    opt_params = MappingProxyType(
        {
            "bands": (
                _BAND_20M_OPT,
                _BAND_17M_OPT,
                _BAND_15M_OPT,
                _BAND_12M_OPT,
                _BAND_10M_OPT,
            ),
        }
    )

    # Coupled multi-band tune; see _BAND_*_COUPLED comment.
    opt_coupled_params = MappingProxyType(
        {
            "bands": (
                _BAND_20M_COUPLED,
                _BAND_17M_COUPLED,
                _BAND_15M_COUPLED,
                _BAND_12M_COUPLED,
                _BAND_10M_COUPLED,
            ),
        }
    )

    # One-coax physical-feed tune; see _BAND_*_PHYSICAL comment. This is
    # the variant to build: opt/opt_coupled target the multi-feed tuning
    # aid, whose drive point is up to 75 Ω away from the coax's.
    opt_physical_params = MappingProxyType(
        {
            "bands": (
                _BAND_20M_PHYSICAL,
                _BAND_17M_PHYSICAL,
                _BAND_15M_PHYSICAL,
                _BAND_12M_PHYSICAL,
                _BAND_10M_PHYSICAL,
            ),
        }
    )

    def operating_bands(self):
        """Each hex in use, at the frequency it is sized to."""
        return [
            (b["band"], _BAND_MHZ[b["band"]]) for b in self.bands[: int(self.n_bands)]
        ]

    def build_wires(self):
        n_bands = int(self.n_bands)
        if not 1 <= n_bands <= _MAX_BANDS:
            raise ValueError(f"n_bands must be in [1, {_MAX_BANDS}], got {n_bands}")
        active_bands = tuple(self.bands)[:n_bands]

        # Element wires mesh at uniform density via auto_mesh below (issue
        # #521 class): the old scheme gave every band's arms the full
        # nominal count (over-densifying the small high bands) and the tips
        # a nominal//21 count untied to their length.
        # T->S feed gap refines with the mesh (issue #435). |T - S| =
        # 2*_FEED_GAP*sin30 = _FEED_GAP for every band, so one shared count
        # against the design_freq quarter-wave keeps all five feeds equal
        # (1 segment at the default mesh).
        wavelength0 = self.design_wavelength
        n_seg_feed = self.segs_for(_FEED_GAP, 0.25 * wavelength0)

        tups = []
        # build_wires() emits, per band, six edges from the driver hex,
        # one tip edge on the reflector, three reflector edges, one more
        # reflector tip, and finally the 1-segment feed across T->S, named
        # feed{i} so build_network() can reference each band's feedpoint.

        for band_idx, band in enumerate(active_bands):
            wavelength = C_LIGHT_MHZ_M / _BAND_MHZ[band["band"]]
            halfdriver = float(band["halfdriver_factor"]) * wavelength / 4.0
            anchors = _band_anchors(
                halfdriver,
                float(band["tipspacer_factor"]),
                float(band["t0_factor"]),
            )

            # z-stagger: band 0 sits on top.
            zoff = self.base + (n_bands - 1 - band_idx) * self.z_spacing

            def at_z(p):
                return (p[0], p[1], p[2] + zoff)  # noqa: B023 — `at_z` is called on the eleven anchors immediately below and never stored, so `zoff` is this band's throughout.

            S = at_z(anchors["S"])
            A = at_z(anchors["A"])
            B = at_z(anchors["B"])
            C = at_z(anchors["C"])
            D = at_z(anchors["D"])
            E = at_z(anchors["E"])
            F = at_z(anchors["F"])
            G = at_z(anchors["G"])
            H = at_z(anchors["H"])
            II = at_z(anchors["I"])
            J = at_z(anchors["J"])
            T = at_z(anchors["T"])

            def build_path(lst):
                return [Wire(a, b) for a, b in itertools.pairwise(lst)]

            tups.extend(build_path([S, A, B]))
            tups.extend(build_path([C, D]))
            tups.extend(build_path([D, E, F, G]))
            tups.extend(build_path([G, H]))
            tups.extend(build_path([II, J, T]))
            # The feed wire (one per band), named feed{i} so build_network()
            # can reference it. Single-feed mode drives the whole antenna
            # through build_network() (ex=None; source at feed0 + jumpers up
            # the stack); independent-feed mode drives every band inline.
            feed_ex = None if self.daisy_chain else (1 + 0j)
            tups.append(
                Wire(T, S, n_seg=n_seg_feed, name=f"feed{band_idx}", ex=feed_ex)
            )

        # Every band's every edge meshes at the design density
        # (nominal_nsegs per design_freq quarter-wave — one segment
        # length across all five bands). The feed wires keep their
        # explicit shared count (build_tls attaches jumpers to their
        # middle segment via _n_seg_feed).
        return tups

    def build_network(self):
        """Single common feed as an engine-agnostic network (replaces the old
        PyNEC-only build_tls daisy chain). Band 0 is the sole external feed;
        each successive band couples to its upstream neighbour through a 50 ohm
        TL jumper of length z_spacing. Returns None in independent-feed mode
        (daisy_chain=False), where every band is driven inline via `ex` and the
        engine takes the multi-feed path.

        The jumper TLs and floating (passive) band feeds are reduced over the
        antenna's multiport Y by the shared NetworkReducer, so the model runs
        on momwire and PyNEC alike."""
        if not self.daisy_chain:
            return None
        n_bands = int(self.n_bands)
        feed_names = [f"feed{i}" for i in range(n_bands)]
        return Network(
            ports={nm: PortOnWire(nm) for nm in feed_names},
            branches=[
                TL(a=feed_names[i], b=feed_names[i + 1], z0=50.0, length=self.z_spacing)
                for i in range(n_bands - 1)
            ],
            sources=[Driven(port=feed_names[0], voltage=1 + 0j)],
        )
