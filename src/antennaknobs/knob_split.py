"""The antenna's port Y kept per geometry, so a knob that only changes the
network costs a circuit reduction instead of a build (AK#2280).

`PortYCache` is what the band optimizer's split strategy evaluates through
(`web.optimize_bands`, ``strategy="split"``). It answers the same question as
the stock ``sweep_fn`` -- a request's Z at every band -- from the same engine
and the same reducer, and keeps the antenna's Y between calls.

What makes that safe is the KEY. Every evaluation builds the design's wires
and ports (cheap, no solve) and reads Y back only under the fingerprint of
exactly those (`geometry_key`). A knob that moves a wire therefore misses the
cache and is solved, whatever it was classified as: a wrong classification
can cost a build, never an answer. `classify` decides only which LAYER of the
search a knob belongs to.
"""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from types import SimpleNamespace

import numpy as np

from .auto_match import tuner_holding_match
from .mw.networks import poison_singular_sample
from .network import PortVirtual, as_wire
from .network_grad import STENCILS, DrivenAdjoint, NoDerivative, value_rates
from .station_rail_solve import real_port_index, reducer_over

#: Geometries whose engine and Y are kept. The search works at one geometry at
#: a time and may return to its best; an engine holds its solver's arrays.
MAX_GEOMETRIES = 2

#: The value-rate stencil's step, as a fraction of the knob's range. The
#: five-point rule is exact for an affine map at any step; this keeps its
#: truncation on a smooth one below 1e-10 and its round-off near 1e-13.
STENCIL_U = 1e-3

#: Where `classify` looks across a knob's range, besides its own value: a knob
#: that moves a wire anywhere in the range it may be searched over is geometry.
PROBE_U = (0.0, 0.25, 0.5, 0.75, 1.0)


class GeometryMoved(Exception):
    """A step that was to change only the network changed the wires or ports:
    a knob was taken for a circuit knob and is not one at ``req``."""

    def __init__(self, req):
        super().__init__("a circuit knob moved the wires or ports")
        self.req = req


def geometry_key(builder, network):
    """A fingerprint of everything a build reads from ``builder`` except the
    network's element values: the wires with their counts, radii and
    materials, the real ports, the frequencies and the metre-megahertz product.
    None when it cannot be taken, which is never equal to anything."""
    tls = [] if network is not None else list(builder.build_tls())
    real = (
        None
        if network is None
        else [
            (n, p) for n, p in network.ports.items() if not isinstance(p, PortVirtual)
        ]
    )
    parts = (
        [tuple(as_wire(t)) for t in builder.build_wires()],
        real,
        builder.build_wire_material(),
        tls,
        float(builder.c_light_mhz_m),
        getattr(builder, "freq", None),
        getattr(builder, "design_freq", None),
    )
    try:
        return hashlib.sha256(repr(_plain(parts)).encode()).digest()
    except Exception:  # noqa: BLE001 — a part that will not be read means no key, so no reuse
        return None


def _plain(v):
    """``v`` as nested lists whose repr depends on its VALUES alone (a float's
    repr round-trips). TypeError for any other kind of object: its repr may be
    its address, and an address is reused once the object is gone."""
    if isinstance(v, np.ndarray):
        if v.dtype.hasobject:
            raise TypeError("an array of objects has no value fingerprint")
        return ["array", v.dtype.str, v.shape, v.tobytes()]
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, (list, tuple)):
        return [type(v).__name__, *map(_plain, v)]
    if isinstance(v, dict):
        return ["dict", *([_plain(k), _plain(x)] for k, x in v.items())]
    if hasattr(v, "__dataclass_fields__"):
        return [
            type(v).__qualname__,
            *([f, _plain(getattr(v, f))] for f in v.__dataclass_fields__),
        ]
    if v is None or isinstance(v, (bool, int, float, complex, str, bytes)):
        return v
    raise TypeError(f"{type(v).__name__} has no value fingerprint")


class _Geometry:
    """One geometry's engine and the port Y solved for it so far."""

    def __init__(self, eng):
        self.eng = eng
        self.y: dict[float, np.ndarray] = {}
        self.real = real_port_index(eng)
        self._by_wavelength: dict[float, np.ndarray] = {}

    def solve(self, freqs):
        ys = self.eng.port_y_sweep(freqs)
        for f, y in zip(freqs, ys, strict=True):
            self.y[float(f)] = y

    def y_at(self, wavelength):
        """Y at a self-tuning tuner's own frequency, solved once."""
        wl = float(wavelength)
        if wl not in self._by_wavelength:
            self._by_wavelength[wl] = self.eng._compute_y_matrix(wl)
        return self._by_wavelength[wl]


class PortYCache:
    """A design's Z at a list of bands, its antenna solved once per geometry.

    ``builder_for(req)`` is the design at a request's knobs, ``engine_for(req,
    builder, cancel)`` its engine, ``z0_for(req)`` the reference the objective
    reads. ``builds`` counts antenna solves and ``reductions`` the evaluations
    served from a kept Y."""

    def __init__(
        self,
        builder_for: Callable[[dict], object],
        engine_for: Callable[..., object],
        z0_for: Callable[[dict], float],
    ):
        self._builder_for = builder_for
        self._engine_for = engine_for
        self._z0_for = z0_for
        self._kept: OrderedDict[bytes, _Geometry] = OrderedDict()
        self.builds = 0
        self.reductions = 0

    # --- what a knob touches ----------------------------------------------

    def _read(self, req):
        builder = self._builder_for(req)
        net = builder.build_network()
        return builder, net, geometry_key(builder, net)

    def classify(self, req_at: Callable, names: Sequence[str], u0) -> dict[str, dict]:
        """``{name: {"kind": "circuit" | "geometry", "why": ...}}``, measured
        at ``u0`` (the knobs as fractions of their ranges; ``req_at(u)`` is the
        request there) by moving one knob at a time across its range.

        ``circuit`` needs the wires and ports identical at every probe, and the
        key the engine hands its SOLVER identical at the range's two ends: the
        design's own fingerprint is checked against what is actually solved.
        Anything else, a probe the design refuses included, is ``geometry``."""
        u0 = np.asarray(u0, float)
        builder, net, key = self._read(req_at(u0))
        why = None
        if net is None:
            why = "the design has no network"
        elif key is None:
            why = "the design's geometry cannot be fingerprinted"
        else:
            eng = self._engine_for(req_at(u0), builder, None)
            if not hasattr(eng, "port_y_sweep"):
                why = f"{type(eng).__name__} does not keep its port Y"
            else:
                solver_key = eng.port_y_key()
                if solver_key is None:
                    why = "the solver's inputs cannot be fingerprinted"
        if why is not None:
            return {nm: {"kind": "geometry", "why": why} for nm in names}

        out = {}
        for j, nm in enumerate(names):
            out[nm] = {"kind": "circuit", "why": "changes only the network"}
            for v in PROBE_U:
                u = u0.copy()
                u[j] = v
                try:
                    b, _n, k = self._read(req_at(u))
                    moved = k is None or k != key
                    if not moved and v in (0.0, 1.0):
                        e = self._engine_for(req_at(u), b, None)
                        moved = e.port_y_key() != solver_key
                except Exception as exc:  # noqa: BLE001 — a value the design refuses is not a circuit step
                    out[nm] = {
                        "kind": "geometry",
                        "why": f"the design refuses part of its range ({exc})",
                    }
                    break
                if moved:
                    out[nm] = {"kind": "geometry", "why": "moves the wires or ports"}
                    break
        return out

    def key_at(self, req):
        """`geometry_key` of the design at ``req``."""
        return self._read(req)[2]

    def holds(self, req, freqs) -> bool:
        """Whether ``req``'s geometry is kept, solved at every ``freqs``."""
        geo = self._kept.get(self.key_at(req))
        return geo is not None and all(float(f) in geo.y for f in freqs)

    # --- evaluation -------------------------------------------------------

    def _reducer(self, geo: _Geometry, net):
        n_real = next(iter(geo.y.values())).shape[0]
        return reducer_over(geo.eng, net, geo.real, n_real, geo.y_at)

    def sweep(
        self,
        req: dict,
        freqs: Sequence[float],
        *,
        before_build: Callable[[], None] | None = None,
        may_build: bool = True,
        cancel=None,
    ) -> dict:
        """The stock ``sweep_fn``'s answer, plus ``built``: whether the antenna
        was solved for it. ``before_build`` runs first when it must be, and may
        raise to refuse; with ``may_build`` False it is `GeometryMoved`."""
        t0 = time.perf_counter()
        builder, net, key = self._read(req)
        freqs = [float(f) for f in freqs]
        geo = None if key is None else self._kept.get(key)
        built = geo is None or any(f not in geo.y for f in freqs)
        if built:
            if not may_build:
                raise GeometryMoved(req)
            if before_build is not None:
                before_build()
            if geo is None:
                eng = self._engine_for(req, builder, cancel)
            else:
                eng = geo.eng
                eng._cancel = cancel
            self.builds += 1
            if net is None or key is None or not hasattr(eng, "port_y_sweep"):
                return self._answer(req, eng, eng.impedance_sweep(freqs), freqs, t0)
            geo = geo or _Geometry(eng)
            geo.solve([f for f in freqs if f not in geo.y])
            self._kept[key] = geo
            while len(self._kept) > MAX_GEOMETRIES:
                self._kept.popitem(last=False)
        else:
            self.reductions += 1
        self._kept.move_to_end(key)
        red = self._reducer(geo, net)
        zs = np.empty((len(freqs), red.n_driven), dtype=np.complex128)
        for k, f in enumerate(freqs):
            z = poison_singular_sample(
                red.driven_impedance,
                geo.y[f],
                geo.eng._wavelength_for(f),
                where=f" at {f:.6g} MHz",
            )
            zs[k] = np.nan if z is None else z
        shim = SimpleNamespace(_reducer=red, builder=builder)
        return self._answer(req, shim, zs, freqs, t0, built=built)

    def _answer(self, req, eng, zs, freqs, t0, *, built=True):
        return {
            "zs": np.asarray(zs, dtype=np.complex128),
            "z0_ohms": float(self._z0_for(req)),
            "tuner": [tuner_holding_match(eng, f) for f in freqs],
            "solve_ms": (time.perf_counter() - t0) * 1e3,
            "built": built,
        }

    def gradient(
        self,
        req_at: Callable,
        u,
        cols: Sequence[int],
        reads: Sequence[tuple[float, int]],
    ):
        """``(dZ, missing)``: dZ/du at ``u`` for the circuit knobs ``cols``
        (the unit cube's axes) at each ``(freq, feed)`` of ``reads``, as a
        ``(len(reads), len(cols))`` array, one adjoint solve per read.
        ``missing`` is ``{col: why}`` for a knob with no analytic derivative
        (`network_grad.NoDerivative`), whose column is NaN.

        `GeometryMoved` when a stencil point's wires or ports differ: that knob
        is not a circuit knob here."""
        u = np.asarray(u, float)
        _b, net, key = self._read(req_at(u))
        geo = None if key is None else self._kept.get(key)
        if geo is None or any(float(f) not in geo.y for f, _feed in reads):
            raise GeometryMoved(req_at(u))
        out = np.full((len(reads), len(cols)), complex(np.nan, np.nan))
        missing: dict[int, str] = {}
        red = self._reducer(geo, net)
        try:
            adj = [
                DrivenAdjoint(red, geo.y[float(f)], geo.eng._wavelength_for(f), feed)
                for f, feed in reads
            ]
        except (NoDerivative, ValueError) as exc:
            return out, {c: str(exc) for c in cols}
        h = STENCIL_U
        for jj, c in enumerate(cols):
            side = 1 if u[c] < 2 * h else -1 if u[c] > 1.0 - 2 * h else 0
            steps, weights = STENCILS[side]
            nets = []
            for s in steps:
                up = u.copy()
                up[c] = u[c] + s * h
                _b2, n2, k2 = self._read(req_at(up))
                if k2 != key:
                    raise GeometryMoved(req_at(up))
                nets.append(geo.eng._network_as_meshed(n2))
            try:
                rates = value_rates(nets, weights, h)
                for i, a in enumerate(adj):
                    out[i, jj] = a.dz(rates)
            except NoDerivative as exc:
                out[:, jj] = complex(np.nan, np.nan)
                missing[c] = str(exc)
        return out, missing


def builder_split(builder, factory: Callable, z0: float) -> PortYCache:
    """The command line's `PortYCache`: each request's knobs set on
    ``builder`` (as `band_opt.builder_sweep_fn` sets them), ``factory`` its
    engine."""
    from .opt import _set_path

    def builder_for(req):
        # A copy per request: an engine keeps its builder, and the next
        # request must not move the knobs of one that is still in the cache.
        b = object.__new__(type(builder))
        b.__dict__.update(builder.__dict__)
        b.__dict__["_params"] = dict(builder._params)
        for k, v in req.items():
            _set_path(b, k, v)
        return b

    return PortYCache(
        builder_for, lambda _req, b, _cancel: factory(b), lambda _req: float(z0)
    )
