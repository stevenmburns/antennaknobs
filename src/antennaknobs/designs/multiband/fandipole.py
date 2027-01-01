"""Fan dipole — parallel dipoles off one feed for several bands."""

import logging
import math
from types import MappingProxyType

from antennaknobs import AntennaBuilder, C_LIGHT_MHZ_M
from antennaknobs.network import Wire

logger = logging.getLogger(__name__)


# Max bands the cone geometry supports — fixes the spoke layout so
# variants with fewer active bands can still share a single bands tuple
# of this length (cleaner variant overlay on the frontend).
_MAX_BANDS = 5


# The frequency (MHz) each band's element is sized to and measured at.
_BAND_MHZ = {
    "20 m": 14.300,
    "17 m": 18.1575,
    "15 m": 21.383,
    "12 m": 24.97,
    "10 m": 28.47,
}

# Canonical per-band defaults. Variants pick a subset (n_bands of these
# slots become the active bands) but always carry a length-5 tuple so
# selectVariant's wholesale overlay of `bands` keeps the frontend's
# preallocated group instances aligned with max_repeats.
_BAND_20M = {"band": "20 m", "length_factor": 0.4892}
_BAND_17M = {"band": "17 m", "length_factor": 0.4994}
_BAND_15M = {"band": "15 m", "length_factor": 0.4984}
_BAND_12M = {"band": "12 m", "length_factor": 0.4971}
_BAND_10M = {"band": "10 m", "length_factor": 0.5004}


class Builder(AntennaBuilder):
    # Each band's element is a half-wave dipole sized to its own band's
    # frequency: length = length_factor × (c / _BAND_MHZ[band]). The factor
    # ≈ 0.5 (slight end-effect shortening on the higher bands). The
    # cone-spoke layout is fixed at _MAX_BANDS spokes; n_bands controls
    # how many of `bands` get realised, so the same Builder backs the
    # 5-band, 17/15 pair, and 12/10 pair variants.
    default_params = MappingProxyType(
        {
            "freq": _BAND_MHZ["10 m"],
            # Geometry is sized per band from `bands`; design_freq only
            # anchors auto_mesh's density scale (nominal_nsegs per
            # quarter-wave), so it is hidden from the UI.
            "design_freq": _BAND_MHZ["10 m"],
            "base": 7.0,
            "angle_deg": 26.5651,
            "n_bands": _MAX_BANDS,
            "bands": (_BAND_20M, _BAND_17M, _BAND_15M, _BAND_12M, _BAND_10M),
            "ui_params": MappingProxyType(
                {
                    "sweep_policy": {
                        "anchor": "meas_freq",
                        "band_locked": True,
                    },
                    # Group config: tuple-of-dicts in default_params
                    # becomes a ParamGroupSpec in the schema. The dict
                    # under the same key gives the adapter the group's
                    # label_template, repeat_count name, max_repeats,
                    # which leaves are the slot's own or retired
                    # (param_groups), plus per-leaf override hints
                    # (precision, range, step).
                    "bands": {
                        "label_template": "{band}",
                        "repeat_count": "n_bands",
                        "max_repeats": _MAX_BANDS,
                        "slot": ("band",),
                        "retired": {
                            "freq": "each element is built for a fixed band. "
                            "Resize it with bands.{i}.length_factor, and move "
                            "the measurement frequency to measure on a band.",
                        },
                        "length_factor": {
                            "min": 0.40,
                            "max": 0.55,
                            "step": 0.0001,
                            "precision": 4,
                        },
                    },
                    "n_bands": {
                        "min": 1,
                        "max": _MAX_BANDS,
                        "step": 1,
                    },
                    "design_freq": {"hidden": True},
                }
            ),
        }
    )

    # Explicit alias so the variant selector lists the 5-band
    # configuration even if the user is already on a pair variant.
    five_band_params = default_params

    # 17m/15m pair — the two active bands first, remaining slots padded
    # with the other bands so bumping n_bands back up reveals a sensible
    # 5-band fall-back instead of empty placeholders.
    # Pair variants overlay default_params (base / angle_deg come from default);
    # each drops n_bands to 2 and reorders the band tuple to lead with its pair.
    pair_17_15_params = MappingProxyType(
        {
            "freq": _BAND_MHZ["15 m"],
            "n_bands": 2,
            "bands": (_BAND_17M, _BAND_15M, _BAND_20M, _BAND_12M, _BAND_10M),
        }
    )

    # 12m/10m pair.
    pair_12_10_params = MappingProxyType(
        {
            "freq": _BAND_MHZ["10 m"],
            "n_bands": 2,
            "bands": (_BAND_12M, _BAND_10M, _BAND_20M, _BAND_17M, _BAND_15M),
        }
    )

    def operating_bands(self):
        """Each element in use, at the frequency it is sized to."""
        return [
            (b["band"], _BAND_MHZ[b["band"]]) for b in self.bands[: int(self.n_bands)]
        ]

    def build_wires(self):
        eps = 0.01

        radius = 0.12
        t0 = radius * math.sqrt(2)

        n_bands = int(self.n_bands)
        if not 1 <= n_bands <= _MAX_BANDS:
            raise ValueError(f"n_bands must be in [1, {_MAX_BANDS}], got {n_bands}")
        active_bands = tuple(self.bands)[:n_bands]

        # Spoke layout uses the geometric max so individual spokes
        # always sit at the same azimuth across variants. (Re-laying
        # out per-n_bands would rotate the antenna under the user
        # whenever they toggled n_bands.)
        # Two bands are the exception: on that layout they would take the
        # first two spokes, 72 degrees apart and both above the feed, so the
        # feed would not sit level. A pair instead takes 0 and 180 degrees,
        # one each side of the feed at its height.
        n = _MAX_BANDS
        if n_bands == 2:
            lst = [(1.0, 0.0), (-1.0, 0.0)]
        else:
            lst = [
                (math.cos(math.radians(i)), math.sin(math.radians(i)))
                for i in range(360 // (2 * n), 360, 360 // n)
            ][:n_bands]

        def ry(p):
            return p[0], -p[1], p[2]

        # Zc, Zs are the cos/sin of the droop angle — the unit fan-spoke
        # direction (0, Zc, -Zs) from the cone apex outward.
        theta = math.radians(self.angle_deg)
        Zc = math.cos(theta)
        Zs = math.sin(theta)

        S = (0, eps, 0)
        T = ry(S)

        C = (S[0], S[1] + t0 * Zc, S[2] - t0 * Zs)

        A = [
            (C[0] + radius * x, C[1] + radius * y * Zs, C[2] + radius * y * Zc)
            for (x, y) in lst
        ]

        def dist(p0, p1):
            return math.sqrt(sum((x0 - x1) ** 2 for x0, x1 in zip(p0, p1, strict=True)))

        logger.debug("t0: %s dist: %s", t0, dist(S, C))
        logger.debug("t0: %s dists from C: %s", t0, [dist(C, a) for a in A])
        logger.debug("radius: %s dists from S: %s", radius, [dist(S, a) for a in A])

        # Per-band physical length = length_factor × (c / band frequency).
        lengths = [
            float(b["length_factor"]) * (C_LIGHT_MHZ_M / _BAND_MHZ[b["band"]])
            for b in active_bands
        ]

        ls = [(q / 2 - dist(S, a)) for (q, a) in zip(lengths, A, strict=True)]

        B = [
            (AA[0], AA[1] + q * Zc, AA[2] - q * Zs) for q, AA in zip(ls, A, strict=True)
        ]

        Ay = [ry(p) for p in A]
        By = [ry(p) for p in B]

        for i in range(n_bands):
            wire_length = dist(S, A[i]) + dist(A[i], B[i])
            logger.debug(
                "%d length %s %s %s",
                i,
                wire_length,
                lengths[i] / 2,
                (wire_length - lengths[i] / 2) / lengths[i],
            )

        # Every wire meshes at the design density (auto_mesh: nominal_nsegs
        # per design_freq quarter-wave). The short risers (S→A / T→Ay,
        # ~0.2 m) and the feed thereby stay proportional to their length —
        # a full nominal count on them drives fine-mesh segment length
        # toward the wire radius (the reduced-kernel Δ/a floor, issue #484).
        tups = []
        for i in range(n_bands):
            tups.append(Wire(S, A[i]))
            tups.append(Wire(A[i], B[i]))
            tups.append(Wire(T, Ay[i]))
            tups.append(Wire(Ay[i], By[i]))
        tups.append(Wire(T, S, ex=1 + 0j))

        return [
            w._replace(
                p0=(w.p0[0], w.p0[1], w.p0[2] + self.base),
                p1=(w.p1[0], w.p1[1], w.p1[2] + self.base),
            )
            for w in tups
        ]
