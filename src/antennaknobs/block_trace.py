"""A block program's trace, for the authoring 3-D view of "Design with
blocks" (docs/design/block-builder.md, Decisions, "The authoring view", Steve
2026-11-29).

:func:`trace` runs the program with the real interpreter
(:class:`~antennaknobs.block_design._Interpreter`, a subclass that only
listens) and says, besides the wires, which block made each wire, the
frames each block ran in, and where each named point landed. The unit is a
BLOCK, keyed as errors are (its ``id``, else its JSON pointer), where the
TransformStack prototype (branch ``geometry-proto``) keyed a Python line.

A *pass* is where in the program's repeats and both_sides a thing ran: an
object mapping each enclosing ``repeat`` block to its loop value and each
enclosing ``both_sides`` block to its side (0 as drawn, 1 mirrored), the
way the prototype recorded the loop variables of the loops a line is
inside. A both_sides over k planes has sides 0 .. 2**k - 1 in the order
they run; its ``passes`` row then carries ``planes``, and bit k-1-j of a
side says it is mirrored across ``planes[j]``. The answer::

    {
      "errors": [],
      "wires": [{"p0", "p1", "ex": bool, "block", "pass"}],
      "frames": [{"block", "pass", "matrix": 4x4 rows}],
      "points": [{"name", "block", "used": bool,
                  "copies": [{"world", "uses": [{"block", "pass"}]}]}],
      "passes": [{"block", "var", "values": [...], "planes"?: [...]}],
      "blocks": {id: {"kind", "parent": id | None}},
    }

``wires`` are the interpreter's own, before ``auto_mesh``, seams joined, in
emit order: ``run(prog, builder).wires`` exactly. A block's ``frames`` are
the frames its body runs in (move, rotate, mirror: after its transform;
both_sides: once per side; repeat: once per pass, after its ``each``), or
for any other block the frame it runs in; one per time it ran. A point's
``copies`` are its distinct world positions over the wires that use it, in
the frames they were drawn in (the prototype's rule: a point is read in the
frame of the block that uses it, Q2 amended 2026-11-29); a point no wire
uses has ``used: false`` and one copy where it was made (none if its block
never ran). The run is the interpreter's, so its caps (wires, steps, repeat
counts) bound the trace too.
"""

from __future__ import annotations

import numpy as np

from . import block_design as bd
from .transform import SEAM_TOL

_BODY_FRAMES = frozenset({"move", "rotate", "mirror", "both_sides", "repeat"})
_POINTS = frozenset({"point", "mirror_point"})


def _blocks(stmts, parent, stmts_out, parents_out):
    """Every compiled block, by key, and the block whose body holds it."""
    for s in stmts:
        stmts_out[s.block_id] = s
        parents_out[s.block_id] = parent
        _blocks(s.body, s.block_id, stmts_out, parents_out)


def _f3(v):
    return [float(c) for c in v[:3]]


def _matrix(a):
    return [[float(c) for c in row] for row in a]


class _Tracer(bd._Interpreter):
    def __init__(self, prog, builder):
        super().__init__(prog, builder)
        self.stmts = {}
        self.parents = {}
        _blocks(prog.body, None, self.stmts, self.parents)
        self.passes = []  # (block, value), outermost first
        self.emits = []  # per emitted wire: (block, pass)
        self.frames = []
        self.uses = {}  # point name -> [(world, block, pass)]
        self.made = {}  # point name -> world where it was first made
        self.values = {}  # pass block -> its values, in the order seen

    def _pass(self):
        return dict(self.passes)

    def _trace(self, kind, st):
        super()._trace(kind, st)
        if kind == "emit":
            self.emits.append((self.current, self._pass()))

    def _frame(self, bid):
        self.frames.append(
            {"block": bid, "pass": self._pass(), "matrix": _matrix(self.st.stack[-1].A)}
        )

    def _enter_pass(self, bid, value):
        self.passes.append((bid, value))
        seen = self.values.setdefault(bid, [])
        if value not in seen:
            seen.append(value)

    def _leave_pass(self):
        self.passes.pop()

    def step(self, bid):
        super().step(bid)
        s = self.stmts.get(bid)
        if s is not None and s.kind not in _BODY_FRAMES:
            self._frame(bid)

    def _world(self, local):
        return self.st.stack[-1].A @ np.array([*map(float, local), 1.0])

    def _made(self, s, env):
        names = s.args["name"]
        for name in (names,) if isinstance(names, str) else names:
            if name not in self.made:
                self.made[name] = self._world(env.get(name))

    def r_point(self, s, env):
        super().r_point(s, env)
        self._made(s, env)

    def r_mirror_point(self, s, env):
        super().r_mirror_point(s, env)
        self._made(s, env)

    def end(self, ref, env, bid):
        v = super().end(ref, env, bid)
        if ref[0] == "point":
            self.uses.setdefault(ref[1], []).append((self._world(v), bid, self._pass()))
        return v


def _copies(uses):
    """The distinct world positions in ``uses``, each with every use there."""
    out = []
    scale = max([1.0, *(abs(float(c)) for w, _, _ in uses for c in w[:3])])
    tol = SEAM_TOL * scale
    for world, block, pas in uses:
        use = {"block": block, "pass": pas}
        for c in out:
            if np.max(np.abs(c["_w"] - world[:3])) <= tol:
                if use not in c["uses"]:
                    c["uses"].append(use)
                break
        else:
            out.append({"_w": world[:3], "world": _f3(world), "uses": [use]})
    for c in out:
        del c["_w"]
    return out


def trace(tree) -> dict:
    """The trace of ``tree`` (a block program) at its knobs' defaults; raises
    what :func:`~antennaknobs.block_design.run` raises."""
    cls = bd.blocks_builder(tree)
    prog = cls.block_program
    it = _Tracer(prog, cls())
    it.body(prog.body, bd._Env())
    ran = bd._finish(prog, it)
    wires = [
        {
            "p0": _f3(w.p0),
            "p1": _f3(w.p1),
            "ex": w.ex is not None,
            "block": block,
            "pass": pas,
        }
        # strict: a wire the tracer did not see is a broken trace, not a
        # wire with no block.
        for w, (block, pas) in zip(ran.wires, it.emits, strict=True)
    ]
    points = []
    for bid, s in it.stmts.items():
        if s.kind not in _POINTS:
            continue
        # A mirror point block may make several points: each is reported,
        # in the block's order, against the one block.
        names = s.args["name"]
        for name in (names,) if isinstance(names, str) else names:
            uses = it.uses.get(name, [])
            if uses:
                copies = _copies(uses)
            elif name in it.made:
                copies = [{"world": _f3(it.made[name]), "uses": []}]
            else:
                copies = []
            points.append(
                {"name": name, "block": bid, "used": bool(uses), "copies": copies}
            )
    passes = []
    for bid, values in it.values.items():
        s = it.stmts[bid]
        var = s.args["var"] if s.kind == "repeat" else "side"
        row = {"block": bid, "var": var, "values": values}
        if s.kind == "both_sides" and len(s.args["across"]) > 1:
            # A side over several planes: bit k-1-j of its value says
            # whether it is mirrored across planes[j] (block_design's
            # _Interpreter, the pass hooks).
            row["planes"] = list(s.args["across"])
        passes.append(row)
    return {
        "errors": [],
        "wires": wires,
        "frames": it.frames,
        "points": points,
        "passes": passes,
        "blocks": {
            bid: {"kind": s.kind, "parent": it.parents[bid]}
            for bid, s in it.stmts.items()
        },
    }
