"""Exact derivatives of a reduced network's driven impedance with respect to
its element values, by one adjoint solve (AK#2280).

The reducer solves the MNA system ``A x = b`` and reads Z off ``x`` at one
source. With ``g = dZ/dx`` and ``Aᵀ λ = g``,

    dZ = -λᵀ (dA·x - db)

so a single extra solve of the small network serves every element value. Each
branch's ``dA·x - db`` is formed here from the same stamp the reducer makes
(`mw.networks._reducer.apply_branches`), located through the branch's own
power-budget probes, which carry its index and its unknowns' indices; the
reducer itself is not touched.

Exact in the ELEMENT VALUES. A knob reaches those through the design's own
Python (pF to farads, a turns ratio, a length from a fraction), which has no
derivative to ask for: `value_rates` differences the branch fields at five
points, which is exact to round-off for a map up to fourth degree, and every
unit conversion is linear.

`NoDerivative` names what has none: an opaque element (a ferrite core or a
Touchstone file the knob itself changes), a self-tuning tuner, a knob that
changes the circuit's topology, a trap exactly at resonance. The caller
differences the reduced Z instead, and says so.
"""

from __future__ import annotations

import math
from dataclasses import fields, is_dataclass

import numpy as np

from .mw.networks import (
    TL,
    Admittance,
    Autotransformer,
    BalancedLine,
    FloatingBalun,
    Load,
    NetworkReducer,
    Shunt,
    Through,
    TouchstoneLoad,
    TouchstoneTwoPort,
    Transformer,
    TwoPort,
    load_series_admittance,
)
from .mw.networks._reduce import (
    FEET_PER_M,
    NEPER_PER_DB,
    Z_REF_DEFAULT,
    _tl_line,
    frequency_mhz,
)

#: Five-point first-derivative stencils on equally spaced points: centred, and
#: one-sided for a knob at a bound. Weights over 12 h.
STENCILS = {
    0: ((-2, -1, 1, 2), (1.0, -8.0, 8.0, -1.0)),
    1: ((0, 1, 2, 3, 4), (-25.0, 48.0, -36.0, 16.0, -3.0)),
    -1: ((0, -1, -2, -3, -4), (25.0, -48.0, 36.0, -16.0, 3.0)),
}


class NoDerivative(Exception):
    """This knob has no analytic derivative here; the message says why."""


def _same(a, b) -> bool:
    """Whether two field values are one: the same object, equal, or equal
    field by field. A file's parsed data compares by identity and caches what
    it derives, so only its declared fields say whether two readings agree."""
    if a is b:
        return True
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return np.array_equal(a, b)
    if type(a) is type(b) and is_dataclass(a):
        return all(_same(getattr(a, f.name), getattr(b, f.name)) for f in fields(a))
    try:
        return bool(a == b)
    except Exception:  # noqa: BLE001 — what will not compare is treated as changed
        return False


def _number(v) -> bool:
    return isinstance(v, (int, float, complex, np.number)) and not isinstance(
        v, (bool, np.bool_)
    )


def value_rates(nets, weights, h) -> list[dict]:
    """``[{field: d(field)/dp}]`` per branch, from one knob's networks at the
    stencil points ``nets`` (``weights`` over ``12 h``). Only fields that move
    appear. `NoDerivative` when the networks differ in anything but numbers."""
    first = nets[0]
    for net in nets[1:]:
        if len(net.branches) != len(first.branches) or list(net.ports) != list(
            first.ports
        ):
            raise NoDerivative("the knob changes the network's topology")
        if not _same(list(net.sources), list(first.sources)):
            raise NoDerivative("the knob changes a source")
    out = []
    for group in zip(*(net.branches for net in nets), strict=True):
        b0 = group[0]
        kind = type(b0).__name__
        rates: dict = {}
        if any(type(b) is not type(b0) for b in group):
            raise NoDerivative("the knob changes the network's topology")
        for f in fields(b0):
            vals = [getattr(b, f.name) for b in group]
            if all(_same(vals[0], v) for v in vals[1:]):
                continue
            if all(_number(v) for v in vals):
                d = sum(w * v for w, v in zip(weights, vals, strict=True)) / (12 * h)
                rates[f.name] = d
            elif f.name == "y" and isinstance(b0, Admittance):
                ys = [np.array(v, dtype=np.complex128) for v in vals]
                if any(y.shape != ys[0].shape for y in ys):
                    raise NoDerivative("the knob changes the network's topology")
                rates["y"] = sum(w * y for w, y in zip(weights, ys, strict=True)) / (
                    12 * h
                )
            elif f.name in ("core", "data"):
                raise NoDerivative(f"{kind}.{f.name} has no derivative")
            else:
                raise NoDerivative(f"{kind}.{f.name} is not a continuous value")
        out.append(rates)
    return out


# --- each element's value derivatives ---------------------------------------


def _d_line(z0, length, wavelength, vf, k0, k1, k2, skin, c_light, d):
    """``(gl, zc, dgl, dzc)``: `_tl_line`'s propagation and characteristic
    impedance with their derivatives along ``d`` (field name -> rate)."""
    gl, zc = _tl_line(z0, length, wavelength, vf, k1, k2, c_light, skin, k0)
    f_mhz = frequency_mhz(wavelength, c_light)
    per_m = NEPER_PER_DB * FEET_PER_M / 100.0
    beta = 2.0 * np.pi / (vf * wavelength)
    dbeta = -beta / vf * d.get("vf", 0.0)
    dz0, dlen = d.get("z0", 0.0), d.get("length", 0.0)
    dk0, dk1, dk2 = d.get("k0", 0.0), d.get("k1", 0.0), d.get("k2", 0.0)
    root_f = math.sqrt(f_mhz)
    if not skin:
        alpha = (k0 + k1 * root_f + k2 * f_mhz) * per_m
        dalpha = (dk0 + dk1 * root_f + dk2 * f_mhz) * per_m
        dgl = (dalpha + 1j * dbeta) * length + (alpha + 1j * beta) * dlen
        ratio = alpha / beta
        dratio = (dalpha - ratio * dbeta) / beta
        dzc = dz0 * (1.0 - 1j * ratio) - 1j * z0 * dratio
        return gl, zc, dgl, dzc
    a0, a1, a2 = 2 * k0 * per_m, 2 * k1 * root_f * per_m, 2 * k2 * f_mhz * per_m
    x, r, g = a0 / beta, a1 / beta, a2 / beta
    dx = (2 * dk0 * per_m - x * dbeta) / beta
    dr = (2 * dk1 * root_f * per_m - r * dbeta) / beta
    dg = (2 * dk2 * f_mhz * per_m - g * dbeta) / beta
    s = np.sqrt(x * x + (r * (1.0 + 1j)) ** 2)
    if s == 0:
        if dx or dr:
            raise NoDerivative("a skin-effect line's loss starts from exactly zero")
        ds = 0j
    else:
        # ((1 + j) r)² = 2j r²
        ds = (x * dx + 2j * r * dr) / s
    p, q = 1.0 - 1j * s, 1.0 - 1j * g
    dp, dq = -1j * ds, -1j * dg
    root = np.sqrt(p * q)
    droot = (dp * q + p * dq) / (2.0 * root)
    dgl = 1j * (dbeta * root * length + beta * droot * length + beta * root * dlen)
    zn = np.sqrt(p / q)
    dzn = (dp / q - p * dq / (q * q)) / (2.0 * zn)
    return gl, zc, dgl, dz0 * zn + z0 * dzn


def _d_abcd(gl, zc, dgl, dzc):
    sh, ch = np.sinh(gl), np.cosh(gl)
    da = sh * dgl
    db = dzc * sh + zc * ch * dgl
    dc = ch * dgl / zc - sh * dzc / (zc * zc)
    return da, db, dc, da


def _d_series_z(br, omega, d):
    """d of `_series_rlc_impedance` along ``d``, every present C non-zero."""
    dz = complex(d.get("r", 0.0))
    if br.l is not None:
        dl = d.get("l", 0.0)
        dz += 1j * omega * dl
        if br.ql is not None:
            dz += omega * dl / br.ql - omega * br.l * d.get("ql", 0.0) / br.ql**2
    if br.c is not None:
        dc = d.get("c", 0.0)
        dz += -dc / (1j * omega * br.c**2)
        if br.qc is not None:
            dz += -dc / (omega * br.c**2 * br.qc)
            dz += -d.get("qc", 0.0) / (omega * br.c * br.qc**2)
    return dz


def _d_open_c_y(br, omega, d):
    """The series branch's admittance slope at C = 0, where its impedance is
    an open: y -> dC·jω (times 1/(1 - j/Qc) with a lossy capacitor)."""
    dc = d.get("c", 0.0)
    return 1j * omega * dc / (1.0 if br.qc is None else 1.0 + 1j / br.qc)


def _d_parallel_y(br, omega, d):
    """d of `_parallel_rlc_admittance` along ``d``."""
    dy = 0j
    if br.r is not None:
        dy += -d.get("r", 0.0) / br.r**2
    if br.l is not None:
        k = 1j if br.ql is None else 1j + 1.0 / br.ql
        y = 1.0 / (omega * br.l * k)
        dy += -y * d.get("l", 0.0) / br.l
        if br.ql is not None:
            dy += y * d.get("ql", 0.0) / (br.ql**2 * k)
    if br.c is not None:
        k = -1j if br.qc is None else -1j + 1.0 / br.qc
        dy += omega * d.get("c", 0.0) / k
        if br.qc is not None:
            dy += omega * br.c * d.get("qc", 0.0) / (br.qc**2 * k * k)
    return dy


def _d_magnetizing_y(br, omega, d):
    """d of 1/`magnetizing_impedance` along ``d``; 0 with a core, whose own
    values are opaque (`value_rates` refuses a core that moves)."""
    if br.core is not None or br.lmag is None:
        return 0j
    k = 1j if br.qlmag is None else 1j + 1.0 / br.qlmag
    y = 1.0 / (omega * br.lmag * k)
    dy = -y * d.get("lmag", 0.0) / br.lmag
    if br.qlmag is not None:
        dy += y * d.get("qlmag", 0.0) / (br.qlmag**2 * k)
    return dy


class DrivenAdjoint:
    """One reduction of ``red``'s network over ``Y`` with its adjoint at the
    ``feed``-th source: ``z``, and `dz` for any set of value rates."""

    def __init__(self, red, Y, wavelength, feed=0):
        if not isinstance(red, NetworkReducer):
            raise NoDerivative("a self-tuning tuner retunes as the knobs move")
        self.red, self.wavelength = red, wavelength
        system = red.apply_branches(Y, wavelength, z_ref=Z_REF_DEFAULT)
        self.system = system
        self.z = red.impedance_from_y(system)[feed]
        if not np.isfinite(self.z):
            raise NoDerivative("the driven port is open here")
        v, j = system.solve()
        self.v, self.j = v, j
        self.n = system.n_nodes
        k = red.driven_port_idx[feed]
        col, e, kind, _z_chain = system.terminations[k]
        g = np.zeros(self.n + len(j), dtype=np.complex128)
        # Z = E/j - z_ref for a voltage source, v/I + z_chain for a forced
        # current, whose load chain reaches Z outside the solution (`dz`).
        if kind == "v":
            g[self.n + col] = -e / j[col] ** 2
            self._forced = None
        else:
            g[k] = 1.0 / j[col]
            g[self.n + col] = -v[k] / j[col] ** 2
            self._forced = k
        lam = self._solve_transposed(g)
        self.lv, self.lj = lam[: self.n], lam[self.n :]
        f_mhz = frequency_mhz(wavelength, red.c_light_mhz_m)
        self.omega = 2.0 * np.pi * f_mhz * 1e6
        self._probes: dict[int, dict] = {}
        for p in system.probes:
            _path, index, sub = p.key
            self._probes.setdefault(index, {})[sub] = p[2]

    def _solve_transposed(self, g):
        from scipy.linalg.lapack import zgesvx

        A = self.system.A
        A = A.toarray() if self.system.sparse else A
        # The expert driver, as the forward solve: an MNA matrix mixes
        # siemens with unit rows and needs its equilibration.
        out = zgesvx(np.asarray(A).T, g.reshape(-1, 1))
        return np.asarray(out[7]).reshape(-1)

    def dz(self, rates) -> complex:
        """dZ along ``rates`` (`value_rates`)."""
        total = 0j
        for i, (br, d) in enumerate(zip(self.red.network.branches, rates, strict=True)):
            if d:
                total += self._branch(i, br, d)
        return complex(total)

    # Each term below is -λᵀ(dA·x - db) over the rows the branch stamps.
    def _group1(self, nodes, dy):
        return -complex(self.lv[nodes] @ (np.asarray(dy) @ self.v[nodes]))

    def _line(self, leg, z0, br, d):
        i1, i2, _pa, pb = leg
        k0, skin = getattr(br, "k0", 0.0), getattr(br, "skin", False)
        gl, zc, dgl, dzc = _d_line(
            z0, br.length, self.wavelength, br.vf, k0, br.k1, br.k2, skin,
            self.red.c_light_mhz_m, d,
        )  # fmt: skip
        da, db, dc, dd = _d_abcd(gl, zc, dgl, dzc)
        vb = sum(w * self.v[node] for node, w in pb)
        j2 = self.j[i2]
        return self.lj[i1] * (da * vb + db * j2) + self.lj[i2] * (dc * vb + dd * j2)

    def _branch(self, index, br, d) -> complex:
        w, v, j, lj, lv = self.omega, self.v, self.j, self.lj, self.lv
        at = self._probes.get(index, {})
        if isinstance(br, TL):
            return self._line(at[""][0], br.z0, br, d)
        if isinstance(br, BalancedLine):
            legs = at[""]
            total = 0j
            for leg, name in zip(legs, ("zdiff", "zcomm"), strict=False):
                own = {k: x for k, x in d.items() if k not in ("zdiff", "zcomm")}
                own["z0"] = d.get(name, 0.0)
                total += self._line(leg, getattr(br, name), br, own)
            return total
        if isinstance(br, (TwoPort, Shunt)) and not getattr(br, "parallel", False):
            i = at[""]
            el = self.system.elements[i]
            if br.c is not None and br.c == 0:
                va = 0j if el.a is None else v[el.a]
                vb = 0j if el.b is None else v[el.b]
                return -lj[i] * _d_open_c_y(br, w, d) * (vb - va)
            return -lj[i] * _d_series_z(br, w, d) * j[i]
        if isinstance(br, Shunt):
            return self._group1(at[""][0], [[_d_parallel_y(br, w, d)]])
        if isinstance(br, Load):
            return self._load(at["load"], br, d)
        if isinstance(br, Transformer):
            i = at[""]
            el = self.system.elements[i]
            dn = d.get("n", 0.0)
            # KCL at b carries -n·j; the row is v_a - n·v_b - r·j = 0.
            out = lv[el.b] * dn * j[i]
            out += lj[i] * (dn * v[el.b] + d.get("r", 0.0) * j[i])
            dy = _d_magnetizing_y(br, w, d)
            return out + (self._group1(at["mag"][0], [[dy]]) if dy else 0j)
        if isinstance(br, FloatingBalun):
            i = at[""]
            el = self.system.elements[i]
            dn = d.get("n", 0.0)
            # KCL at the primary carries -n·j; the row is
            # v_a - v_b - n·v_p - r·j = 0.
            out = lv[el.c] * dn * j[i]
            out += lj[i] * (dn * v[el.c] + d.get("r", 0.0) * j[i])
            dy = _d_magnetizing_y(br, w, d)
            return out + (self._group1(at["mag"][0], [[dy]]) if dy else 0j)
        if isinstance(br, Autotransformer):
            return self._autotransformer(at, br, d)
        if isinstance(br, Admittance):
            return self._group1(at[""][0], d["y"])
        if isinstance(br, (Through, TouchstoneLoad, TouchstoneTwoPort)):
            raise NoDerivative(f"{type(br).__name__} has no value to vary")
        raise NoDerivative(f"{type(br).__name__} has no derivative")

    def _load(self, payload, br, d):
        node, _z = payload
        col, e, kind, _zc = self.system.terminations[node]
        chain = [
            p[2][1]
            for p in self.system.probes
            if p[1] == "termination_share" and p[2][0] == node
        ]
        if br.parallel and kind == "v" and len(chain) == 1:
            # A lone parallel load is stamped as y' = y/(1 + z_ref·y), finite
            # through its resonance: y'·v_k + j = y'·E.
            y = load_series_admittance(br, self.omega)
            zr = self.system.z_ref_at.get(node, 0j)
            dy = _d_parallel_y(br, self.omega, d) / (1.0 + zr * y) ** 2
            return -self.lj[col] * dy * (self.v[node] - e)
        if not all(np.isfinite(z) for z in chain):
            raise NoDerivative("a trap in a load chain is at resonance")
        if br.z is not None:
            dz = complex(d.get("z", 0.0))
        elif br.parallel:
            y = load_series_admittance(br, self.omega)
            dz = -_d_parallel_y(br, self.omega, d) / (y * y)
        elif br.c is not None and br.c == 0:
            raise NoDerivative("a series load's capacitor is exactly 0 F")
        else:
            dz = _d_series_z(br, self.omega, d)
        if kind == "i":
            # j is forced, so the chain reaches Z only as its own drop.
            return dz if node == self._forced else 0j
        return -self.lj[col] * dz * self.j[col]

    def _autotransformer(self, at, br, d):
        w = self.omega
        i1, i2 = at["lower"][0], at["upper"][0]
        s = br.permeability_scale(w / (2.0 * np.pi) / 1e6)
        la, lb, k = br.l_lower, br.l_upper, br.k
        da, db, dk = d.get("l_lower", 0.0), d.get("l_upper", 0.0), d.get("k", 0.0)
        root = math.sqrt(la * lb)
        dm = dk * root + k * (da * lb + la * db) / (2.0 * root)
        if s is None:
            q = 0.0 if not br.ql else 1.0 / br.ql
            dq = 0.0 if not br.ql else -d.get("ql", 0.0) / br.ql**2
            dz1 = w * (da * (q + 1j) + la * dq)
            dz2 = w * (db * (q + 1j) + lb * dq)
            dzm = 1j * w * dm
        else:
            ds = -s * d.get("mu_ref", 0.0) / br.mu_ref
            dz1 = 1j * w * (da * s + la * ds)
            dz2 = 1j * w * (db * s + lb * ds)
            dzm = 1j * w * (dm * s + k * root * ds)
        j1, j2 = self.j[i1], self.j[i2]
        return -(
            self.lj[i1] * (dz1 * j1 + dzm * j2) + self.lj[i2] * (dzm * j1 + dz2 * j2)
        )
