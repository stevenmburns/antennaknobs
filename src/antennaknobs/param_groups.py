"""The rows of a repeating knob group, checked against what the design has.

A group knob is a tuple of rows, one per element (``bands``). Two optional
keys of its ``ui_params`` entry say what a row's leaves are:

``slot``
    Leaves that say what the row IS and are no knob: the band an element is
    built for. A row that leaves one out takes the slot's own.
``retired``
    ``{leaf: sentence}``, leaves the design no longer has. A row that names
    one is refused with the sentence, where ``{i}`` is the row.

A group that declares neither is not checked here at all.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any


def group_config(cls: type, name: str) -> Mapping | None:
    """``ui_params[name]`` of a group that declares ``slot`` or ``retired``,
    else None."""
    ui = (getattr(cls, "default_params", None) or {}).get("ui_params")
    cfg = ui.get(name) if isinstance(ui, Mapping) else None
    if isinstance(cfg, Mapping) and ("slot" in cfg or "retired" in cfg):
        return cfg
    return None


def refusal(cls: type, dotted: Any) -> str | None:
    """Why ``dotted`` (``bands.0.freq``) names no knob of the design: its
    retired leaf's own sentence, or that the leaf is the slot's. None for a
    path this module has nothing to say about."""
    if not isinstance(dotted, str) or dotted.count(".") != 2:
        return None
    group, index, leaf = dotted.split(".")
    cfg = group_config(cls, group)
    if cfg is None:
        return None
    hint = (cfg.get("retired") or {}).get(leaf)
    if hint is not None:
        return f"{dotted} is no longer a knob of this design: " + hint.replace(
            "{i}", index
        )
    if leaf in (cfg.get("slot") or ()):
        return f"{dotted} says what the element is for and is not a knob"
    return None


def checked_rows(cls: type, name: str, rows: Any, current: Any) -> Any:
    """``rows`` for the group ``name`` with every slot leaf in place, filled
    from ``current`` (the variant's rows, or the builder's) where a row leaves
    it out, and ``current``'s own rows after the last one given. ValueError by name for a retired or unknown leaf, a missing one, a
    value that is no finite number, a slot value no row of the design has, or
    more rows than the design has. A group that declares no policy is returned
    as it is.
    """
    cfg = group_config(cls, name)
    if cfg is None:
        return rows
    default = cls.default_params[name]
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        raise ValueError(f"{name} is a group knob: give its rows, not {rows!r}")
    if len(rows) > len(default):
        raise ValueError(
            f"{name} has {len(rows)} rows; this design has at most {len(default)}"
        )
    slot = tuple(cfg.get("slot") or ())
    held = current if isinstance(current, (tuple, list)) else default
    if len(held) < len(default):
        held = (*held, *default[len(held) :])
    out = []
    for i, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"{name}.{i} is a row of knobs, not {row!r}")
        leaves = default[i]
        for leaf, v in row.items():
            path = f"{name}.{i}.{leaf}"
            if leaf in slot:
                known = list(dict.fromkeys(r[leaf] for r in default))
                if v not in known:
                    raise ValueError(
                        f"{path} is {v!r}; this design has {', '.join(known)}"
                    )
                continue
            if leaf in leaves:
                if not _finite(v):
                    raise ValueError(f"{path} takes a number, not {v!r}")
                continue
            raise ValueError(
                refusal(cls, path)
                or f"this design has no knob {path!r}; a row of {name} has "
                + ", ".join(k for k in leaves if k not in slot)
            )
        full = {**{k: held[i][k] for k in slot if k in held[i]}, **row}
        missing = [k for k in leaves if k not in full]
        if missing:
            raise ValueError(f"{name}.{i} has no {', '.join(missing)}")
        out.append(full)
    return (*out, *held[len(out) :])


def _finite(v: Any) -> bool:
    return (
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    ) or _numpy_finite(v)


def _numpy_finite(v: Any) -> bool:
    # An optimizer writes numpy scalars; they are numbers without being float.
    item = getattr(v, "item", None)
    if item is None or getattr(v, "ndim", 1) != 0:
        return False
    return isinstance(x := item(), (int, float)) and math.isfinite(x)
