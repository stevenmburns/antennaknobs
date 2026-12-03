"""The one number formatter for every NEC deck field (AK#2403 stage 2, which
closes AK#2402).

The licensed NEC-5 and NEC-4.2 read only the FIRST 20 characters of a numeric
field, and they do it silently: a 21-character capacitor changed an
impedance from -270.6 to -56.5 ohm, and a 22-character
`1.6699999832781032e-05` cut at 20 leaves `1.6699999832781032e-`. So a writer
must not be able to emit a longer field, whatever the value. Before this
module seven writers each spelled numbers their own way (`%.7g`, `%.6E`,
`%.15g`, `repr`, `:g`), and the `repr` and `%.15g` ones could overrun.

`field` is the only way a deck writer turns a real into card text. It
GUARANTEES `len <= FIELD_MAX` (20) for every finite float, by writing the
most precise spelling that fits: it starts at the precision asked for and
steps down one significant figure at a time until the text fits. NaN and
infinity have no NEC spelling and raise ValueError naming the value.

* `sig=7, style="g"` (the default) is the NEC-2 / NEC-4.2 writer's `%.7g`.
* `style="E"` is NEC5Engine's `%.{sig-1}E` (`sig=7` is `%.6E`). Its zero keeps
  its sign (`-0.000000E+00`) as it always did; `style="g"` writes `-0.0` as `0`.
* `sig=None` is "full": `repr`, the shortest text that round-trips, when it
  fits; otherwise `%.{n}g` from 17 figures down.
* `bare=True` drops a leading zero (`.0005`, `-.05`), as EZNEC does.

Integer fields (tags, segment counts, card options) are ints in the cards and
are not routed through here.

NOT covered, on purpose: the SimNEC `.ssn` directive text
(`simnec_export._fmt`, `_conductivity_token`). That is the daemon's own
language, not a NEC deck field, and SimNEC has its own number reader.
"""

from __future__ import annotations

import math

FIELD_MAX = 20  # characters of a number the licensed engines read


def _trim(s: str, bare: bool) -> str:
    if bare and s.startswith(("0.", "-0.")):
        s = s.replace("0.", ".", 1)
    return s


def field(
    x: float, *, sig: int | None = 7, style: str = "g", bare: bool = False
) -> str:
    """``x`` as a NEC free-format real of at most `FIELD_MAX` characters.

    ``sig`` significant figures (``None`` for full precision, see the module
    docstring), stepped down only as far as the 20 characters need."""
    if style not in ("g", "E"):
        raise ValueError(f"unknown number style {style!r}: 'g' or 'E'")
    try:
        v = float(x)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{x!r} is not a number a NEC deck field can carry") from exc
    if not math.isfinite(v):
        raise ValueError(f"{x!r} cannot be written in a NEC deck field: not finite")
    if sig is None:
        if style != "g":
            raise ValueError("full precision is the 'g' style only")
        r = repr(v)
        if len(r) <= FIELD_MAX:
            return "0" if v == 0.0 else _trim(r, bare)
        sig = 17
    if sig < 1:
        raise ValueError(f"sig must be at least 1, not {sig}")
    for n in range(sig, 0, -1):
        s = f"{v:.{n - 1}E}" if style == "E" else f"{v:.{n}g}"
        if style == "g" and s == "-0":
            return "0"
        if len(s) <= FIELD_MAX:
            return _trim(s, bare) if style == "g" else s
    # One figure of the widest finite float is `-2E-308`: unreachable.
    raise ValueError(f"{x!r} does not fit a NEC deck field")  # pragma: no cover
