"""The block program being built, as the session's design (Steve, 2026-11-29).

The "Design with blocks" view's program is the workbench's current design
while it is being built, so every pane (Antenna 3-D, SWR, Smith, the pattern)
solves it through the normal path, its params as the knobs. It is registered
the way an opened deck is (`decks`), and travels the same way:

- A compiled program is the design key ``blocks.<hash12>``: the first 12 hex
  digits of the SHA-256 of its canonical JSON (`block_codegen.canonical_json`,
  the form the saved file's trailer stores). The hash is of the program and
  nothing else, so the same program is the same key in every process, and a
  request that carries it can be checked against the key it names. SHA-256
  and 48 bits are the deck key's choice for the same job: stdlib, and no
  collision in an LRU of a few dozen entries.
- The registry entry is ``blocks_builder(program)``, kept in a small LRU
  (`BlocksStore`); every request for it carries the program again
  (``_blocks``) beside ``geometry``, so a restart or an eviction re-registers
  it on the spot. The server strips ``_blocks`` before any endpoint or cache
  key sees it (``web/server.py``'s request middleware and /ws loop, the seams
  opened decks use).
- On the hosted app a ``blocks.*`` design is a stranger's model,
  held to an opened deck's hosted budgets (`decks`): its program to the
  deck text cap (`program_bytes`), every build to the deck structure caps
  (`capped_builder`), every solve to the deck slot and its watchdog, and a
  new registration to an opens-per-minute limit of its own (``web/server.py``,
  `_ensure_blocks`). The program is JSON the interpreter reads; no Python
  from a request is run. A local install keeps none of those budgets; the
  engine's own bounds (`block_design.compile_program`, ``run``) hold
  everywhere.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict

from .. import block_design as bd
from ..block_codegen import canonical_json

#: A program that does not compile (each error on its block).
BlockProgramError = bd.BlockProgramError

BLOCKS_NS = "blocks"
_PREFIX = f"{BLOCKS_NS}."

#: How many block programs one process holds (each edit that compiles is a
#: new one; the page re-sends the one it is on, so an evicted one comes back).
DEFAULT_MAX_OPEN = 32


class BlocksRefused(ValueError):
    """A ``_blocks`` the server will not register: ``status`` is the HTTP
    status, the message the sentence the page shows."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message = message
        self.status = status


def is_blocks(geometry) -> bool:
    """True for a block program's design key."""
    return isinstance(geometry, str) and geometry.startswith(_PREFIX)


def program_bytes(tree) -> int:
    """The size a program is capped by: its JSON, UTF-8, as the request
    carried it (not the canonical form, which is never larger)."""
    return len(json.dumps(tree, ensure_ascii=False).encode("utf-8"))


def capped_builder(cls, settings):
    """``cls`` with every build checked against the opened-deck structure
    caps (`decks.check_census`, ``settings``'s wires and segments): a knob can
    move a block design's wire count (a repeat's ``count``) and its density
    its segments, so the check is on each build, after meshing and before
    anything fills. A build over the caps raises `decks.DeckError`, which
    admission quotes when it refuses the solve unsized."""
    from .decks import check_census

    name = str(cls.block_program.name)

    class Capped(cls):
        def build_wires(self):
            wires = super().build_wires()
            check_census(wires, settings, f"{name}: ", "a block design")
            return wires

    Capped.__qualname__ = Capped.__name__ = cls.__name__
    return Capped


def blocks_key(tree) -> str:
    """The design key of the block program ``tree``."""
    h = hashlib.sha256(canonical_json(tree).encode("utf-8", "surrogatepass"))
    return f"{_PREFIX}{h.hexdigest()[:12]}"


class BlocksStore:
    """The registered block programs, an LRU by design key. ``register`` turns
    ``(key, builder class)`` into a registered design and ``unregister``
    removes one (the server's hooks, so this module never imports the web
    registry)."""

    def __init__(self, max_open: int, register, unregister) -> None:
        self.max_open = max(1, int(max_open))
        self._register = register
        self._unregister = unregister
        self._trees: OrderedDict[str, dict] = OrderedDict()
        self._lock = threading.Lock()

    def __contains__(self, key: str) -> bool:
        with self._lock:
            return key in self._trees

    def __len__(self) -> int:
        with self._lock:
            return len(self._trees)

    def get(self, key: str) -> dict | None:
        """The program registered as ``key``, touched as recently used."""
        with self._lock:
            hit = self._trees.get(key)
            if hit is not None:
                self._trees.move_to_end(key)
            return hit

    def open(self, tree) -> tuple[str, bool]:
        """Compile and register ``tree``; ``(key, new)``. One already held is
        only touched. A program that does not compile raises
        `block_design.BlockProgramError`; one over the block file's size,
        `BlocksRefused`."""
        if not isinstance(tree, dict):
            raise BlocksRefused("a block program is a JSON object")
        if program_bytes(tree) > bd.MAX_FILE_BYTES:
            raise BlocksRefused(
                f"a block program is at most {bd.MAX_FILE_BYTES} bytes", status=413
            )
        key = blocks_key(tree)
        if self.get(key) is not None:
            return key, False
        cls = bd.blocks_builder(tree)
        self._register(key, cls)
        evicted = []
        with self._lock:
            self._trees[key] = tree
            self._trees.move_to_end(key)
            while len(self._trees) > self.max_open:
                evicted.append(self._trees.popitem(last=False)[0])
        for old in evicted:
            self._unregister(old)
        return key, True
