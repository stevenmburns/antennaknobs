"""The far-field point sources on the wire (AK#2460), in a compact form
(AK#2462).

A solve whose far field integrates along each segment (momwire#1664) has four
Gauss-Legendre sources per mesh segment, and the server's cuts sum them. The
response carries only what the wires it already holds do not: one complex
number per source, its current moment along the segment's direction, in A·m.
Positions and directions follow from the wires' knots and the fixed rule, so
a full-body `/cuts` fallback rebuilds the sources the live solve read.

The wire form is ``{"moment": <base64 of little-endian complex128>}``, with
``"halved": [segment, ...]`` when a basis breaks inside a segment and momwire
integrates it as two halves (``feed_break``). Segments are numbered in order
over all the wires.

The older form, ``{"mid", "dr", "i_re", "i_im"}`` as number lists, is still
read (a response a client held across a server upgrade), and still written
when the sources are not this rule's on these wires.
"""

from __future__ import annotations

import base64
import logging

import numpy as np

_logger = logging.getLogger(__name__)

# momwire's far-element rule (`momwire._element_currents.FAR_GAUSS_T`), the
# 4-point Gauss-Legendre points as fractions of a segment. Held equal to
# momwire's by tests/test_far_sources_compact_2462.py.
GAUSS_T = (
    0.06943184420297371,
    0.33000947820757187,
    0.6699905217924281,
    0.9305681557970262,
)

_DTYPE = "<c16"
# How closely a rebuilt source must match the engine's before the compact form
# is used: positions against the segment length, moments against the largest.
_TOL = 1e-12


def _segments(wires) -> tuple[np.ndarray, np.ndarray]:
    """``(k_lo, chord)``, each (n_seg, 3), over every wire's knots in order."""
    lo, chord = [np.zeros((0, 3))], [np.zeros((0, 3))]
    for w in wires:
        knots = np.asarray(w["knot_positions"], dtype=np.float64).reshape(-1, 3)
        lo.append(knots[:-1])
        chord.append(knots[1:] - knots[:-1])
    return np.concatenate(lo), np.concatenate(chord)


def _rule(k_lo, chord, halved) -> tuple[np.ndarray, np.ndarray]:
    """``(mid, unit)`` of every source, (n_source, 3): the Gauss points of each
    segment (of each half, for a segment in `halved`), in momwire's order and
    by momwire's own arithmetic, and the segment's unit direction there."""
    n_seg = k_lo.shape[0]
    mark = np.zeros(n_seg, dtype=bool)
    mark[halved] = True
    piece_seg = np.repeat(np.arange(n_seg), np.where(mark, 2, 1))
    first = np.r_[True, piece_seg[1:] != piece_seg[:-1]][: piece_seg.size]
    t0 = np.where(first, 0.0, 0.5)
    dt = np.where(mark[piece_seg], 0.5, 1.0)
    tp = t0[:, None] + dt[:, None] * np.array(GAUSS_T)[None, :]
    c = chord[piece_seg]
    mid = (k_lo[piece_seg][:, None, :] + c[:, None, :] * tp[:, :, None]).reshape(-1, 3)
    length = np.linalg.norm(c, axis=1)
    unit = np.divide(
        c, length[:, None], out=np.zeros_like(c), where=length[:, None] > 0
    )
    return mid, np.repeat(unit, len(GAUSS_T), axis=0)


def _find_halved(k_lo, chord, mid) -> list[int] | None:
    """The segments `mid` integrates as two halves, or None when `mid` is not
    this rule's points on these segments."""
    p = len(GAUSS_T)
    whole = np.array(GAUSS_T)
    halves = np.concatenate([0.5 * whole, 0.5 + 0.5 * whole])
    if mid.shape[0] == p * k_lo.shape[0]:
        return []  # `pack` checks every position against the rule
    halved, at = [], 0
    for s, (start, c) in enumerate(zip(k_lo, chord, strict=True)):
        for tp in (whole, halves):
            got = mid[at : at + tp.size]
            if got.shape[0] == tp.size and np.allclose(
                got,
                start + c * tp[:, None],
                rtol=0,
                atol=_TOL * max(1.0, float(np.abs(start).max())),
            ):
                break
        else:
            return None
        if tp.size > p:
            halved.append(s)
        at += tp.size
    return halved if at == mid.shape[0] else None


def pack(wires, sources) -> dict:
    """The response's ``far_sources`` for `MomwireEngine.far_sources`' answer
    ``(mid, dr, i_mid)`` on the packed `wires`."""
    mid, dr, i_mid = sources
    moment = i_mid[:, None] * dr
    k_lo, chord = _segments(wires)
    halved = _find_halved(k_lo, chord, mid)
    if halved is not None:
        r_mid, unit = _rule(k_lo, chord, halved)
        along = np.einsum("nc,nc->n", moment, unit)
        length = np.linalg.norm(chord, axis=1)
        if (
            r_mid.shape == mid.shape
            and np.abs(r_mid - mid).max(initial=0.0) <= _TOL * length.max(initial=1.0)
            and np.abs(along[:, None] * unit - moment).max(initial=0.0)
            <= _TOL * np.abs(moment).max(initial=0.0)
        ):
            out = {"moment": base64.b64encode(along.astype(_DTYPE).tobytes()).decode()}
            if halved:
                out["halved"] = halved
            return out
    _logger.warning(
        "far sources are not the Gauss rule's on these wires; shipping them whole"
    )
    return {
        "mid": mid.tolist(),
        "dr": dr.tolist(),
        "i_re": i_mid.real.tolist(),
        "i_im": i_mid.imag.tolist(),
    }


def unpack(far: dict, wires) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(mid, dr, i_mid)`` from a response's ``far_sources``, either form.
    Client data: anything that does not fit raises ValueError, KeyError or
    TypeError, which `/cuts` answers as a 400."""
    if "moment" not in far:
        return (
            np.asarray(far["mid"], dtype=np.float64).reshape(-1, 3),
            np.asarray(far["dr"], dtype=np.float64).reshape(-1, 3),
            np.asarray(far["i_re"], dtype=np.float64)
            + 1j * np.asarray(far["i_im"], dtype=np.float64),
        )
    k_lo, chord = _segments(wires)
    halved = np.asarray(far.get("halved", []), dtype=np.int64)
    if halved.ndim != 1 or np.any((halved < 0) | (halved >= k_lo.shape[0])):
        raise ValueError("far_sources: halved names a segment the wires lack")
    i_mid = np.frombuffer(
        base64.b64decode(far["moment"], validate=True), dtype=_DTYPE
    ).astype(np.complex128)
    mid, dr = _rule(k_lo, chord, halved)
    if i_mid.shape[0] != mid.shape[0]:
        raise ValueError(
            f"far_sources: {i_mid.shape[0]} moments for {mid.shape[0]} sources"
        )
    return mid, dr, i_mid
