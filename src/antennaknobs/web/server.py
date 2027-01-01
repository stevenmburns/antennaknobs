"""FastAPI server for the interactive antenna UI.

All geometries live in web.examples — each registered antenna bundles its
momwire solve/sweep and pynec build/solve into one file. Dispatchers here
look the geometry up in EXAMPLES and call its callables; adding or
removing an antenna doesn't touch this file.

The response shape is uniform across geometries — each wire is a sequence of
knots with per-knot complex currents and the feed lives on one of the wires —
so the frontend draws every geometry the same way.

Run:
    OMP_WAIT_POLICY=PASSIVE GOMP_SPINCOUNT=0 OPENBLAS_THREAD_TIMEOUT=1 \\
        uvicorn antennaknobs.web.server:app --reload

(needs uvicorn[standard] — /ws is a WebSocket upgrade. The env prefix parks
the idle workers of BOTH pools — libgomp's and OpenBLAS's — between solves;
see the thread-policy block below. The server works without it, at roughly
15% higher interactive-solve latency for the OMP half and 26-49% for the
OpenBLAS half on the swept-ground path.)
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import functools
import hashlib
import inspect
import json
import logging
from datetime import datetime, timezone
import math
import os
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, contextmanager
from copy import deepcopy
from pathlib import Path

import momwire
import numpy as np
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketState
from threadpoolctl import threadpool_limits

from antennaknobs.analyses import FillMetric
from antennaknobs.fill_report import merge_sweep
from antennaknobs.engines.momwire import terrain_utd_power
from antennaknobs.terrain import Facet, Sector, Terrain, specular_cut
from antennaknobs import in_medium

from . import cost as _cost
from . import cost_bands as _cost_bands
from . import decks as _decks
from . import far_sources
from . import live_blocks as _live_blocks
from . import hosting as _hosting
from . import tracker
from . import (
    nec2_backend,
    nec42_backend,
    nec5_backend,
    opennec_backend,
    pynec_backend,
    user_designs,
)
from .examples import REGISTRY as EXAMPLES
from .examples import UnknownGeometryError, example_for
from .. import param_groups
from ..engines._external import cancel_scope as _engine_cancel_scope
from .lane import STREAM_SEP, LaneRegistry, Superseded, cancel_on_disconnect
from .progress_stream import ProgressStream, ProgressStreamClosed

_logger = logging.getLogger(__name__)
# AK#1428: `ANTENNAKNOBS_LOG_LEVEL` in the launch environment turns on the
# engine run log (INFO one line per run, DEBUG the decks and printouts).
from ..engine_capture import configure_logging_from_env as _configure_logging  # noqa: E402

_configure_logging()


def _physical_cpu_count() -> int:
    """Number of physical cores (not logical / HT siblings).

    A DEFAULT, not a claim that physical is always right — see below. Override
    with OMP_NUM_THREADS / OPENBLAS_NUM_THREADS if your workload disagrees.

    The old rationale here said the quadrature kernels are FP-vector-saturated
    (libmvec AVX2 sin/cos, no spare FU bandwidth) so HT siblings contend rather
    than overlap, citing an ad-hoc KBL-R bench where 4 threads beat 8 by ~15%
    on the swept-ground path. Re-measured on two machines with OpenBLAS's
    spin-wait fixed (issue #1050 — that bench was taken with it on, which
    produces the same "fewer threads is faster" signature for a different
    reason), the picture is that the preference follows the KERNEL PATH, not
    the engine and not the server (issue #1051):

      swept refl-coef   physical wins, +9.4% (laptop) / +8..15% (desktop)
      swept Sommerfeld  a tie
      free space        LOGICAL wins, -12.1% / -1.9%
      pynec (2 decks)   LOGICAL wins, -6% to -15%

    So the FP-saturation argument is real where it applies — it just does not
    apply everywhere this pin does, and pynec pays 10-15% for it.

    We keep the physical-core default anyway, deliberately:

      - the honest margins are single digits, an order of magnitude below the
        20-30% run-to-run spread of a thermally limited laptop, so no automatic
        policy could deliver a benefit a user would actually observe;
      - on a hybrid P/E-core part `psutil.cpu_count(logical=False)` returns
        P-cores + E-cores, whose members differ in throughput. For a
        barrier-synchronised fill gated by its slowest thread, "physical core
        count" is not merely a poor policy input there, it is not a well-defined
        one. Nobody has measured that case.

    Uses psutil for a portable answer (Windows/macOS/Linux). The previous
    /proc/cpuinfo + "assume 2 HT siblings" fallback misfired on chips
    without HT (e.g. Intel N-series E-core SoCs), pinning to half the
    actual core count.
    """
    try:
        import psutil

        n = psutil.cpu_count(logical=False)
        if n:
            return n
    except ImportError:
        pass
    return max(1, os.cpu_count() or 1)


# BLAS/OpenMP thread policy — applied at RUNTIME via threadpoolctl, not env.
#
# This block used to set OPENBLAS_NUM_THREADS / OMP_NUM_THREADS etc. before
# the heavy imports, but that never worked in a served process: importing
# `antennaknobs.web.server` executes `antennaknobs/__init__` first, which
# already pulls in numpy/scipy/PyNEC/libgomp — every pool snapshots the env
# before this module's body runs (issue #377 post-mortem; small solves were
# 5–7× slower than the config intended). threadpoolctl talks to the already-
# loaded pools directly, so it is immune to import order.
#
# The whole stack is OpenBLAS: numpy, scipy, and PyNEC each bundle their own
# copy (numpy.libs / scipy.libs / pynec_accel.libs — inspect with
# threadpoolctl.threadpool_info()); nothing links MKL. A solve has two
# core-hungry phases that run sequentially, so both get the physical-core
# count without oversubscribing:
#   - matrix fill: the per-source OMP parallel-for inside cmset() (libgomp,
#     see PR #21), and
#   - LU factorization: scipy zgesv (momwire) / LAPACKE zgetrf (pynec_accel),
#     both OpenBLAS-backed — the dominant O(N³) phase of large solves.
#
# Physical cores, not 1 and not the logical count:
#   - An older OPENBLAS_NUM_THREADS=1 pin predates PyNEC bundling OpenBLAS
#     (its factorization stayed parallel via MKL back then); with the current
#     stack it would serialize the LU phase of every big solve — the pin vs
#     NPROC is 2.3× on pynec (12.8 → 5.5 s) and 1.6× on bs2 (7.3 →
#     4.6 s) at ~4000 basis on a 4C/8T box (issue #377).
#   - Physical over logical is a DEFAULT, not a measured win everywhere: the
#     preference follows the kernel path (refl-coef prefers physical, free
#     space and pynec prefer logical), and the margins are single digits once
#     OpenBLAS's spin-wait is off. Kept because no automatic policy can beat
#     that spread on real hardware, and because the count is not even
#     well-defined on a hybrid P/E part — see _physical_cpu_count() and
#     issue #1051. Override per-pool with the env vars below.
#
# Operators can still override per-pool via the usual env vars (honored by
# the libraries at load AND respected here). Three knobs remain env-only —
# each library reads its own once at load, before any Python code can run, so
# they must be set in the launch environment (the Dockerfile CMD does; for
# local runs see the docstring). threadpoolctl is no escape hatch for these:
# it expresses thread COUNTS only, never a wait policy or a timeout.
#   - OMP_WAIT_POLICY=PASSIVE + GOMP_SPINCOUNT=0 park idle OMP workers
#     instead of busy-spinning through each solve's Python phases (~13–20%
#     off small-solve latency, hentenna N=21).
#   - OPENBLAS_THREAD_TIMEOUT=1 does the same for OpenBLAS. Its workers
#     otherwise keep spinning after a factorization returns and steal cores
#     from the NEXT solve's OpenMP fill — isolated by pinning BLAS to 1
#     DURING the fill, where raising LU threads 1->8 still made the fill 39%
#     slower. Worth +26%/+49% on swept-ground (N=200/400) and +37%/+39% on
#     Sommerfeld (N=100/200) at the thread count pinned below, and up to 5x
#     on a 15W laptop, where the spinners cost ~250 MHz of clock as well as
#     cores. Across 2 engines, 4 decks and 3 ground models: 22 cells gained,
#     2 were null, none regressed. The nulls are pynec's large decks, where
#     the time is inside the C extension and there is no fill to steal from
#     — the mechanism predicting its own null case (issue #1050).
_NPROC = _physical_cpu_count()
threadpool_limits(
    limits={
        "blas": int(os.environ.get("OPENBLAS_NUM_THREADS", _NPROC)),
        "openmp": int(os.environ.get("OMP_NUM_THREADS", _NPROC)),
    }
)

# Scaffold the user-design folder (TEMPLATE.py + CLAUDE.md on first run) and
# load any existing user designs into the registry at startup. They are also
# refreshed on every GET /examples so edits appear without a restart.
user_designs.ensure_scaffold()
user_designs.refresh()


# Target per-chunk wall time for the adaptive momwire /sweep chunking. The
# chunk size is tuned each iteration so a batch takes roughly this long —
# enough to amortise per-call overhead and benefit from numpy batching,
# small enough that an aborted fetch only wastes ~this much CPU before the
# next disconnect check kicks in.
_CHUNK_TARGET_MS = 500


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return v if v > 0 else default


# The master switch for every hosted-only limit in this file (the solve-size
# caps and request clamps below): enforced only on the shared/hosted instance,
# which sets ANTENNAKNOBS_HOSTED via fly.toml. Local installs are unlocked.
_HOSTED = _env_flag("ANTENNAKNOBS_HOSTED")

app = FastAPI(
    title="momwire interactive",
    # The hosted instance is public with no auth: don't serve the interactive
    # API docs / OpenAPI schema there — they enumerate the exact endpoint and
    # parameter surface an attacker would probe (issue #348). Local installs
    # keep /docs for development.
    docs_url=None if _HOSTED else "/docs",
    redoc_url=None if _HOSTED else "/redoc",
    openapi_url=None if _HOSTED else "/openapi.json",
)


@app.exception_handler(UnknownGeometryError)
async def _unknown_geometry(_request: Request, exc: UnknownGeometryError):
    """Issue #1343: a request naming a design the registry does not hold is a
    client error with the key in it, never a solve of some other design."""
    return JSONResponse(status_code=400, content={"error": str(exc)})


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Opened decks: a visitor's own .nec / .ssn, carried by the link
# ---------------------------------------------------------------------------
#
# See web/decks.py for the design. The server side is: POST /deck parses and
# registers one (under ``deck.<hash12>``), every later request for it carries
# the text again as ``_deck`` so a restart or an LRU eviction re-registers it
# on the spot (`_ensure_deck`, from the middleware below and the /ws loop),
# and every solve of one takes the deck slot under its budget (`_solve_turn`).
_DECK_SETTINGS = _decks.DeckSettings.from_env(_HOSTED)
_DECK_GATE = _decks.DeckGate(_DECK_SETTINGS)
_DECK_OPENS = _decks.RateLimiter(_DECK_SETTINGS.opens_per_min)


def _register_deck(key: str, cls) -> None:
    # Imported here for the adapter <-> examples cycle (see /sweep).
    from . import adapter

    # Deferred hints, as a user design's: the geometry builds on first solve.
    # Labelled by its file's stem (the key is a hash nobody should read).
    ex = adapter._make_example(key, cls, defer_hints=True)
    EXAMPLES[key] = dataclasses.replace(ex, label=str(cls.label))


def _unregister_deck(key: str) -> None:
    EXAMPLES.pop(key, None)


_DECK_STORE = _decks.DeckStore(_DECK_SETTINGS, _register_deck, _unregister_deck)


# The block program being built (web/live_blocks.py, Steve 2026-11-29): the
# "Design with blocks" view's program is the session's design while it is
# built, under ``blocks.<hash12>``, and rides every request as ``_blocks``
# the way an opened deck rides as ``_deck`` -- through the same middleware
# and /ws seam (`_ensure_design`). On the hosted app it is held to
# an opened deck's budgets: the text cap and an opens limit
# (`_ensure_blocks`), the structure caps on every build (here), and the deck
# slot and watchdog on every solve (`_stranger`).
def _register_blocks(key: str, cls) -> None:
    from . import adapter

    if _HOSTED:
        cls = _live_blocks.capped_builder(cls, _DECK_SETTINGS)
        try:
            # Built once at its defaults, so a program over the caps is
            # refused when it registers, as an over-limit deck is when it
            # opens. One that does not run is the solve's to report, as it
            # is on a local install.
            cls().build_wires()
        except (ValueError, KeyError, TypeError):
            pass
    ex = adapter._make_example(key, cls, defer_hints=True)
    EXAMPLES[key] = dataclasses.replace(ex, label=str(cls.block_program.name))


_BLOCKS_STORE = _live_blocks.BlocksStore(
    _env_int("ANTENNAKNOBS_MAX_BLOCK_DESIGNS", _live_blocks.DEFAULT_MAX_OPEN),
    _register_blocks,
    _unregister_deck,
)

# New block programs registered per client per minute, hosted. Not the deck
# opens limit (10): every edit that compiles is a new program, so an author
# registers one per pause in typing, where a deck is opened once. 60 is one
# a second sustained; a registration compiles and builds once (bounded by
# the interpreter's caps) and never solves, so the slot, not this, is what
# bounds compute. 0 = off, the local default.
_BLOCKS_OPENS = _decks.RateLimiter(
    int(_decks._env_float("ANTENNAKNOBS_BLOCKS_OPENS_PER_MIN", 60 if _HOSTED else 0))
)


# The hosted app's size above which Design with blocks stops solving on
# every edit and offers a Solve button (served as `blocks.auto_solve_segments`
# in /capabilities; UX only, the caps above are the guard). bs2 in free space
# on the dev laptop: 441 segments 0.09 s, 1041 0.28 s, 2041 0.94 s (an
# invented curtain, N^3 past ~1000); the hosted box is slower and every edit
# solves twice (the view's Z, and the session's panes), so 1000 keeps an
# edit's answer near a second there. None: every size auto-solves (local).
def _blocks_auto_solve_segments() -> int | None:
    if not _HOSTED:
        return None
    return _env_int("ANTENNAKNOBS_BLOCKS_AUTO_SOLVE_SEGMENTS", 1000)


def _authoring_body_cap(path) -> int | None:
    """The hosted cap on a POST body under /blocks or /station, None
    elsewhere and locally: the largest text a hosted request already carries
    (a design .py, `DeckSettings.max_py_bytes`). A /station body is a program
    under its own 64 KB cap, two chains and their previous Python, all well
    inside it."""
    if not _HOSTED or not isinstance(path, str):
        return None
    if path.startswith(("/blocks/", "/station/")):
        return _DECK_SETTINGS.max_py_bytes
    return None


def _stranger(geometry) -> bool:
    """A design held to the opened-deck solve budgets (the deck slot, the
    watchdog, one-point sweep chunks): an opened deck anywhere, and on the
    hosted app a block program being built. A local block program
    keeps the catalog designs' path, as it always has."""
    return _decks.is_deck(geometry) or (_HOSTED and _live_blocks.is_blocks(geometry))


# The routes whose request is a solve: a busy deck slot answers 503 before
# the request queues anywhere (the turn itself checks again, race-free).
# /engine_io is absent: it usually answers from its cache without a solve.
_DECK_COMPUTE_PATHS = frozenset(
    {
        "/sweep",
        "/param_sweep",
        "/converge",
        "/pattern",
        "/norm_check",
        "/pattern_metrics",
        "/pattern_cell",
        "/optimize",
    }
)


def _link_analyses(payload) -> tuple[tuple[str, tuple] | None, str | None]:
    """The analyses a deck payload carries (AK#2045, ``analyses``: the link's
    ``analyses=``), read by `analyses_text.read_link`, which parses the text
    and NEVER runs it: ``((text, values), None)``, or ``(None, refusal)``
    naming why they were refused, or ``(None, None)`` for none. A refusal
    does not refuse the deck: it opens without them, under the key it would
    have had with no analyses at all."""
    from antennaknobs import analyses_text

    z = _decks.payload_analyses(payload)
    if z is None:
        return None, None
    try:
        text = analyses_text.unpack(z)
        return (text, analyses_text.read(text)), None
    except analyses_text.AnalysesTextError as exc:
        return None, f"the link's analyses were not read: {exc}"


#: How many analyses the page may have built in a tab and send with
#: ``/analyses`` (AK#2045, ``built``): each one a builder's map or held sweep,
#: a few hundred characters of text.
MAX_BUILT = 16


def _built_analyses(req) -> tuple[tuple, list[str]]:
    """The analyses the page built in this tab (AK#2045, ``built``: the map
    and hold builders' analyses, each the ``to_code`` text ``/keep`` wrote
    for it), read by `analyses_text.read`, which parses the text and NEVER
    runs it: ``(values, refusals)``. The texts are bounded together as one
    link's analyses are (`analyses_text.MAX_TEXT_CHARS`), at most
    `MAX_BUILT` of them; one that does not read is left out and named, the
    rest stand. Absent or empty: none. Not a list of strings is a 422."""
    from antennaknobs import analyses_text

    raw = req.get("built")
    if raw is None or raw == []:
        return (), []
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        raise HTTPException(status_code=422, detail="built is a list of analysis texts")
    if len(raw) > MAX_BUILT:
        return (), [f"{len(raw)} built analyses, over the {MAX_BUILT} a tab may hold"]
    total = sum(len(t) for t in raw)
    if total > analyses_text.MAX_TEXT_CHARS:
        return (), [
            f"the built analyses are {total} characters, over the "
            f"{analyses_text.MAX_TEXT_CHARS} limit"
        ]
    values: list = []
    refused: list[str] = []
    for i, text in enumerate(raw):
        try:
            values += list(analyses_text.read(text))
        except analyses_text.AnalysesTextError as exc:
            refused.append(f"built analysis {i + 1} was not read: {exc}")
    return tuple(values), refused


def _ranges_refusal(syntax: list[str], key: str) -> str | None:
    """One sentence naming every link knob range the deck did not take
    (AK#2045): the ones `decks.payload_ranges` refused as written, then the
    ones naming no knob of the deck (`DeckStore.range_refusals`); None for
    none."""
    every = [*syntax, *_DECK_STORE.range_refusals(key)]
    return "; ".join(every) if every else None


def _open_deck(payload, ip: str) -> tuple[str, bool, str | None, str | None]:
    """Decode, rate-limit and register a deck payload; ``(key, new,
    analyses_refusal, ranges_refusal)``. A deck already open costs nothing
    and counts against no limit. ``analyses_refusal`` names why the analyses
    the payload carries were refused (`_link_analyses`), None when there
    were none or they read; ``ranges_refusal`` the knob ranges it did not
    take (`_ranges_refusal`)."""
    name, text = _decks.decode_payload(payload, _DECK_SETTINGS)
    dialect = _decks.payload_dialect(payload)
    guesses = _decks.payload_accept_guesses(payload)
    decimal = _decks.payload_decimal_knobs(payload)
    line_loss = _decks.payload_line_loss(payload)
    analyses, refusal = _link_analyses(payload)
    # AK#2045: the link's knob ranges, read strictly; the ones that read are
    # part of the key, whatever the deck then says of their names.
    ranges, ranges_syntax = _decks.payload_ranges(payload)
    key = _decks.deck_key(
        name,
        text,
        dialect,
        None if analyses is None else analyses[0],
        ranges,
        guesses,
        decimal,
        line_loss,
    )
    if key in _DECK_STORE and key in EXAMPLES:
        _DECK_STORE.get(key)  # touch: recently used
        return key, False, refusal, _ranges_refusal(ranges_syntax, key)
    if not _DECK_OPENS.allow(ip):
        _count_refusal("deck_rate")
        raise _decks.DeckError(
            "Too many new decks opened from your address in the last minute; "
            "try again shortly.",
            status=429,
            deck_status="rate",
        )
    key, new = _DECK_STORE.open(
        name, text, dialect, analyses, ranges, guesses, decimal, line_loss
    )
    return key, new, refusal, _ranges_refusal(ranges_syntax, key)


def _ensure_deck(req: dict, ip: str) -> None:
    """Make an opened-deck request's design resolvable, and take its text
    out of the request (``_deck``). Sync: run it in the threadpool."""
    key = req.get("geometry")
    payload = req.pop("_deck", None)
    if key in _DECK_STORE and key in EXAMPLES:
        _DECK_STORE.get(key)
        return
    if payload is None:
        raise _decks.DeckError(
            "This opened deck is no longer loaded on the server. Open the file "
            "again, or reload the page from its link.",
            status=409,
            deck_status="missing",
        )
    # The page sends the analyses and knob ranges its link carried
    # (`analyses`, `ranges`) beside the deck, so an evicted deck comes back
    # with them, under the same key.
    opened, _, _, _ = _open_deck(payload, ip)
    if opened != key:
        raise _decks.DeckError(
            f"the deck this request carries is not {key}", status=400
        )


def _blocks_program_cap() -> int:
    """The largest block program this server takes: an opened deck's text cap
    on the hosted app, the block file's own size locally."""
    return _DECK_SETTINGS.max_bytes if _HOSTED else _live_blocks.bd.MAX_FILE_BYTES


def _check_blocks_program(tree) -> None:
    """`decks.DeckError` (413) for a program over `_blocks_program_cap`, by
    name, before it is hashed or compiled."""
    cap = _blocks_program_cap()
    if isinstance(tree, dict) and _live_blocks.program_bytes(tree) > cap:
        _count_refusal("deck_cap")
        raise _decks.DeckError(
            f"a block program is at most {cap // 1024} KB here"
            + (f"; {_decks.RUN_LOCALLY}" if _HOSTED else ""),
            status=413,
        )


def _open_blocks(tree, ip: str) -> tuple[str, bool]:
    """Register ``tree`` (`BlocksStore.open`) under the hosted caps and the
    opens limit; a program already held costs nothing and counts against
    nothing. Errors as `BlocksStore.open` raises them."""
    _check_blocks_program(tree)
    if isinstance(tree, dict):
        key = _live_blocks.blocks_key(tree)
        if key in _BLOCKS_STORE and key in EXAMPLES:
            _BLOCKS_STORE.get(key)
            return key, False
    if not _BLOCKS_OPENS.allow(ip):
        _count_refusal("deck_rate")
        raise _decks.DeckError(
            "Too many new block designs from your address in the last minute; "
            "try again shortly.",
            status=429,
            deck_status="rate",
        )
    return _BLOCKS_STORE.open(tree)


def _ensure_blocks(req: dict, ip: str) -> None:
    """Make a block-program request's design resolvable, and take the
    program out of the request (``_blocks``): registered from it when this
    process does not hold the key, refused when its hash is not the key.
    Sync: run it in the threadpool."""
    key = req.get("geometry")
    tree = req.pop("_blocks", None)
    _check_blocks_program(tree)
    if tree is not None and _live_blocks.blocks_key(tree) != key:
        raise _decks.DeckError(
            f"the block program this request carries is not {key}", status=400
        )
    if key in _BLOCKS_STORE and key in EXAMPLES:
        _BLOCKS_STORE.get(key)
        return
    if tree is None:
        raise _decks.DeckError(
            "This block design is no longer loaded on the server; edit it "
            "again in Design with blocks.",
            status=409,
            deck_status="missing",
        )
    try:
        _open_blocks(tree, ip)
    except _live_blocks.BlocksRefused as exc:
        raise _decks.DeckError(exc.message, status=exc.status) from None
    except _live_blocks.BlockProgramError as exc:
        raise _decks.DeckError(
            "the block program has errors: "
            + "; ".join(e["message"] for e in exc.as_dicts())
        ) from None


def _ensure_design(req: dict, ip: str) -> None:
    """The one seam for a design the request itself carries: an opened deck
    (``_deck``) or a block program (``_blocks``). Anything else is left be."""
    geometry = req.get("geometry")
    if _decks.is_deck(geometry):
        _ensure_deck(req, ip)
    elif _live_blocks.is_blocks(geometry):
        _ensure_blocks(req, ip)


def _deck_status_of(exc: BaseException) -> dict:
    """``{"deck_status": ...}`` for an opened-deck refusal, else ``{}``: the
    word a streamed error record carries so the client can tell busy and
    over-budget from a solve that failed."""
    if isinstance(exc, _decks.DeckError):
        return {"deck_status": exc.deck_status}
    return {}


def _deck_refusal(exc: _decks.DeckError) -> JSONResponse:
    content = {"detail": exc.message, "deck_status": exc.deck_status}
    if getattr(exc, "reading", None):
        content["reading"] = exc.reading
    return JSONResponse(status_code=exc.status, content=content)


@app.exception_handler(_decks.DeckError)
async def _deck_error(_request: Request, exc: _decks.DeckError):
    """A deck refusal that escapes an endpoint (busy, over budget) is its own
    status with its own sentence, never a 500."""
    return _deck_refusal(exc)


class _DeckRequestMiddleware:
    """Pure-ASGI gate in front of every POST that names a design the request
    carries: an opened deck, or a block program being built.

    Buffers the body (requests are small), and when its ``geometry`` is a
    ``deck.*`` key: registers the deck from ``_deck`` if this process does
    not hold it, strips ``_deck`` so no endpoint (or cache key) ever sees the
    text, and answers a solve route with 503 at once while another client's
    deck holds the slot. A ``blocks.*`` key is the same with ``_blocks``
    (`_ensure_blocks`); on the hosted app it takes the deck slot too
    (`_stranger`). Every other request passes through untouched; the
    substring test keeps that a ``bytes in`` check.

    On the hosted app a POST under /blocks or /station is read only up to
    `_authoring_body_cap` and refused past it (413) before it is parsed:
    those routes take a stranger's program and chains, where the rest of the
    app takes a handful of numbers."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return
        chunks = []
        cap = _authoring_body_cap(scope.get("path"))
        got = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                # The client left mid-body: nothing to serve.
                return
            chunk = message.get("body", b"")
            got += len(chunk)
            if cap is not None and got > cap:
                _count_refusal("deck_cap")
                refused = JSONResponse(
                    status_code=413,
                    content={
                        "detail": f"a request here is at most {cap // 1024} KB; "
                        f"{_decks.RUN_LOCALLY}",
                        "deck_status": "refused",
                    },
                )
                await refused(scope, receive, send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        if (b'"deck.' in body or b'"blocks.' in body) and scope.get("path") != "/deck":
            replaced = await self._gate(scope, body)
            if isinstance(replaced, JSONResponse):
                await replaced(scope, receive, send)
                return
            if replaced is not None:
                body = replaced
                scope = dict(scope)
                scope["headers"] = [
                    (k, v) for k, v in scope["headers"] if k != b"content-length"
                ] + [(b"content-length", str(len(body)).encode())]

        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _gate(scope, body: bytes):
        try:
            req = json.loads(body)
        except ValueError:
            return None
        if not isinstance(req, dict):
            return None
        geometry = req.get("geometry")
        if not (_decks.is_deck(geometry) or _live_blocks.is_blocks(geometry)):
            # The station rail's routes carry the session's solve request as
            # ``request`` (station_rail_api): its design goes through the
            # same seam, and its ``_blocks`` / ``_deck`` never reach them.
            # Those routes only: elsewhere a nested design is not this
            # seam's. The rail's own turn takes the deck slot (its routes'
            # `_authoring_turn`), so there is no busy check here.
            inner = req.get("request")
            if not isinstance(inner, dict) or not str(scope.get("path")).startswith(
                "/station/"
            ):
                return None
            g = inner.get("geometry")
            if not (_decks.is_deck(g) or _live_blocks.is_blocks(g)):
                return None
            client = scope.get("client")
            headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in scope["headers"]
            }
            ip = _decks.client_ip(headers, client[0] if client else None)
            try:
                await run_in_threadpool(_ensure_design, inner, ip)
            except _decks.DeckError as exc:
                return _deck_refusal(exc)
            return json.dumps(req).encode()
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope["headers"]
        }
        client = scope.get("client")
        ip = _decks.client_ip(headers, client[0] if client else None)
        try:
            await run_in_threadpool(_ensure_design, req, ip)
            if _stranger(geometry) and scope.get("path") in _DECK_COMPUTE_PATHS:
                busy = _DECK_GATE.would_refuse(_lane_key(req)[0])
                if busy is not None:
                    _count_refusal("busy")
                    raise _decks.DeckBusy(busy)
        except _decks.DeckError as exc:
            return _deck_refusal(exc)
        return json.dumps(req).encode()


app.add_middleware(_DeckRequestMiddleware)


# The hosted instance's usage counters and the fleet's session pinning
# (AK#405; web/hosting.py has the design and what is counted). The counters
# are inert off the hosted instance, and the pinning off Fly.
_METRICS = _hosting.UsageCounters(enabled=_HOSTED)
_METRICS_SERVER: list = []


def _count_refusal(reason: str) -> None:
    """One ``ak_refusals_total{reason}``, at the point the server turns a
    request away for capacity or limits (reasons: `hosting.REFUSAL_REASONS`).
    Looks ``_METRICS`` up at call time, so a swapped instance sees it."""
    _METRICS.inc("ak_refusals_total", reason)


_decks.refusal_hook = _count_refusal


_SANDBOX_LOGGED: list = []


def _log_sandbox_status() -> None:
    """One startup line saying whether Open… takes a design .py here and which
    sandbox layer would run it (AK#2149), so a deploy's log answers whether
    the jail starts on that machine."""
    if _SANDBOX_LOGGED:
        return
    _SANDBOX_LOGGED.append(True)
    try:
        info = _open_design_py()
    except Exception as exc:  # noqa: BLE001 — a status line must never stop the server starting
        _logger.warning("design .py sandbox: status unknown (%s)", exc)
        return
    _logger.info(
        "design .py sandbox: layer=%s jail=%s; Open… %s",
        info["layer"], info["jail"],
        "takes a .py" if info["accepted"] else f"refuses a .py ({info['refusal']})",
    )  # fmt: skip


def _start_metrics_endpoint() -> None:
    """Serve the counters on their own port (fly.toml's ``[metrics]``), once,
    at the server's startup and only when hosted."""
    _log_sandbox_status()
    if not _METRICS.enabled or _METRICS_SERVER:
        return
    try:
        _METRICS_SERVER.append(_hosting.serve_metrics(_METRICS))
    except OSError as exc:
        # A taken port costs the counters, never the app.
        logging.getLogger(__name__).warning("metrics endpoint not started: %s", exc)


def _count_live_solve(req: dict) -> None:
    if not _METRICS.enabled:
        return
    # Imported here for the adapter <-> examples cycle (see /sweep).
    from . import adapter

    _METRICS.inc(
        "ak_solves_total",
        _hosting.design_label(req.get("geometry"), EXAMPLES),
        _hosting.engine_label(req, adapter._BACKENDS_BY_NAME),
        _hosting.ground_label(req, adapter._requested_ground_model(req)),
    )


app.add_middleware(_hosting.HostingMiddleware, on_startup=_start_metrics_endpoint)

C_LIGHT = 299_792_458.0  # m/s, matches the momwire solvers' eps*mu derivation to ~1e-9
_EPS0 = 8.854187817e-12  # F/m


def _attach_derived_em_fields(out: dict) -> None:
    """Augment the solve response with frequency-derived EM scalars the
    frontend would otherwise compute from raw physics constants.

    Sets:
      - `k_meas_m_inv`: wavenumber 2π f / c at measurement freq (rad/m)
      - `ground_eps_im`: imaginary part of the complex relative permittivity
        of the ground, -σ / (ω ε₀); 0 when ground is off or σ=0.

    The frontend reads these directly so it doesn't need to carry C_LIGHT
    or ε₀ literals. `lambda_design_m` is already shipped by each example.
    """
    f_hz = float(out["measurement_freq_mhz"]) * 1e6
    omega = 2.0 * np.pi * f_hz
    out["k_meas_m_inv"] = omega / C_LIGHT
    sigma = float(out.get("ground_sigma", 0.0) or 0.0)
    out["ground_eps_im"] = -sigma / (omega * _EPS0) if omega > 0 else 0.0


_ETA0 = 376.730313668  # free-space impedance, ohms


def _attach_gain_norm(out: dict) -> None:
    """Attach `directivity_norm` = η₀k²/(8π·P_in), the O(1) gain normaliser.

    Multiplying this by the frontend's azimuth-cut |M_perp(π/2, φ)|² yields
    absolute GAIN (linear); 10·log10 is dBi. Derivation: the far field of the
    moment sum M = Σ I·dr·e^{jk·r̂·x} is E = (jkη₀/4πr)·e^{−jkr}·M_perp, so the
    radiation intensity is U = r²|E|²/(2η₀) = (η₀k²/32π²)·|M_perp|² and
    gain = 4π·U/P_in = (η₀k²/8π)·|M_perp|²/P_in.

    Normalising by SOURCE input power is what makes this gain rather than
    directivity: power burned in resistive loads (terminated rhombic / T2FD)
    or absorbed by a lossy ground stays inside P_in, so no efficiency multiply
    — this replaces the old pattern-integral norm (4π/∮|M_perp|²dΩ)×efficiency,
    which equals it identically up to the solver's self-consistency gap (the
    NEC "average gain" diagnostic; `_pattern_integral_norm` measures it).

    Falls back to the pattern-integral norm when the response carries no
    usable input power (defensive: a pathological R_in ≤ 0 from a nearly
    lossless, strongly reactive discretisation).
    """
    p_in = float(out.get("input_power_w", 0.0) or 0.0)
    if p_in <= 0.0:
        _compute_directivity_norm(out)
        return
    k = float(out["k_meas_m_inv"])
    out["directivity_norm"] = _ETA0 * k * k / (8.0 * np.pi * p_in)


def _attach_in_medium_fraction(out: dict) -> None:
    """Issue #1341: stamp ``in_medium_moment_fraction``, the share of
    Σ|I·dl| below the ground plane, when any of it is.

    Informational only. `_mag2_at_directions` places those currents through
    the interface (the transmitted far field, momwire#570), so this is a
    property of the antenna the chart can label, not a caveat on the
    pattern. The web ground plane sits at z = 0. Never raises: a response
    the readout cannot digest simply carries no fraction, as it carries no
    cuts."""
    if not bool(out.get("ground", False)) or not out.get("wires"):
        return
    try:
        mid, dr, i_mid = _moment_segments(out)
    except (KeyError, TypeError, ValueError):
        return
    if mid.shape[0] == 0:
        return
    fraction = in_medium.moment_fraction(
        dr, i_mid, in_medium.below_surface_mask(mid, 0.0)
    )
    if fraction > 0.0:
        out["in_medium_moment_fraction"] = fraction


def _adaptive_norm_grid(k: float, lo: np.ndarray, hi: np.ndarray) -> tuple[int, int]:
    """Grid resolution (n_theta, n_phi) for the directivity-norm integral,
    sized to the structure's electrical extent.

    The far-field pattern is band-limited by the source's largest dimension: a
    structure spanning D radiates angular detail up to spherical-harmonic degree
    ~k·D, and the integrand |M_perp|² has twice that bandwidth. We size n_theta
    off the bounding-box diagonal in wavelengths, D_λ, as a constant (the base
    pattern's irreducible complexity) plus a slope in D_λ, then clamp.
    n_phi = 2·n_theta mirrors the 2× azimuthal bandwidth.

    The constant + slope are fit empirically (scripts/
    profile_ws_postproc_serialization.py) to sit safely *above* the aliasing
    floor: sampling just below the floor doesn't merely lose precision, it
    corrupts the scalar by ~1 dB (a 13.8λ loop reads −0.9 dB at n_theta=14 then
    snaps to −0.007 dB at n_theta=20). The bbox diagonal upper-bounds the true
    source diameter, so this errs conservative (a finer grid than strictly
    needed) — safe, and still ~10× cheaper than the old fixed 45×90 on the
    common electrically-small design.
    """
    lam = (2.0 * np.pi / k) if k > 0 else float("inf")
    d_lambda = float(np.linalg.norm(hi - lo)) / lam if np.isfinite(lam) else 0.0
    n_theta = int(np.clip(np.ceil(13.0 + 1.2 * d_lambda), 12, 90))
    return n_theta, 2 * n_theta


def _fine_norm_grid(n_theta_adaptive: int) -> tuple[int, int]:
    """A reference grid comfortably finer than the adaptive pick, for the
    opt-in far-field grid-check overlay. At least 45×90 (the pre-adaptive
    "gold" grid, measured converged to ~0.000 dB on the calibration designs)
    and at least 2× the adaptive n_theta, capped to bound the one-shot cost on
    electrically-huge designs. If the adaptive pick were badly low, doubling it
    crosses the aliasing floor, so the overlay still exposes the shortfall."""
    n_theta = int(np.clip(max(45, 2 * n_theta_adaptive), 45, 120))
    return n_theta, 2 * n_theta


def _moment_segments(out: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Segment midpoints (Nseg,3), segment vectors dr (Nseg,3) and midpoint
    currents (Nseg,) complex — the discrete moment set behind the far-field
    sum M(r̂) = Σ I·dr·e^{jk·r̂·mid}, shared by every pattern normaliser.

    A momwire solve whose far field integrates along each segment ships its
    own point sources as ``far_sources`` (AK#2460, momwire#1664), and those
    are the set: the engine's gain reads the same ones. Otherwise prefers the
    finer-grained sample arrays (knot + segment-midpoint) when the model
    produced them, so non-tent bases get their intra-segment curvature
    integrated. Falls back to knot arrays for any backend that only ships
    knot data (PyNEC).
    """
    far = out.get("far_sources")
    if far:
        return far_sources.unpack(far, out.get("wires") or [])
    mids, drs, i_mids = [], [], []
    for w in out["wires"]:
        if "sample_positions" in w:
            pts = np.asarray(w["sample_positions"], dtype=np.float64)
            cur = np.asarray(
                w["sample_currents_re"], dtype=np.float64
            ) + 1j * np.asarray(w["sample_currents_im"], dtype=np.float64)
        else:
            pts = np.asarray(w["knot_positions"], dtype=np.float64)
            cur = np.asarray(w["knot_currents_re"], dtype=np.float64) + 1j * np.asarray(
                w["knot_currents_im"], dtype=np.float64
            )
        drs.append(pts[1:] - pts[:-1])
        mids.append(0.5 * (pts[1:] + pts[:-1]))
        i_mids.append(0.5 * (cur[1:] + cur[:-1]))
    return (
        np.concatenate(mids, axis=0),
        np.concatenate(drs, axis=0),
        np.concatenate(i_mids, axis=0),
    )


def _terrain_from_packed(d: dict, *, diffraction: bool = False) -> Terrain:
    """Rebuild the faceted terrain from a response's `ground_terrain` field
    (the adapter's _pack_terrain). Validation lives in the terrain
    dataclasses — bad client data raises ValueError/TypeError/KeyError,
    which the /cuts endpoint maps to a 400.

    The packed form carries facets only, NEVER the flag, so a caller has to
    say which field it wants a cut of — there is no default to inherit and no
    way to recover the choice from the wire. `diffraction` defaults to False
    because that is the field a drag draws; the settled request asks for True
    (issue #1373's dwell path) and the response says which it got.
    """
    return Terrain(
        diffraction=diffraction,
        sectors=tuple(
            Sector(
                az0=float(s["az0"]),
                az1=float(s["az1"]),
                facets=tuple(
                    Facet(
                        x1=None if f[0] is None else float(f[0]),
                        z1=float(f[1]),
                        eps_r=float(f[2]),
                        sigma=float(f[3]),
                    )
                    for f in s["facets"]
                ),
            )
            for s in d["sectors"]
        ),
    )


def _terrain_ray_geometry(terrain: Terrain, rhat, mid, dr, i_mid):
    """Per-ray specular-facet data for a faceted terrain: surface height z_f
    at each ray's specular point, facet downward tilt beta, and the facet
    medium (eps_r, sigma), all over rhat's leading shape. Mirrors the
    engine's grid-based branch (engines/momwire.py _evaluate_M_perp) for
    arbitrary direction sets; h_ref is the same current-weighted mean
    segment height (the web ground plane sits at z=0)."""
    w = np.abs(i_mid) * np.linalg.norm(dr, axis=1)
    wsum = float(np.sum(w))
    h_ref = float((np.sum(w * mid[:, 2]) / wsum) if wsum > 0 else np.mean(mid[:, 2]))

    shape = rhat.shape[:-1]
    rxf = rhat[..., 0].ravel()
    ryf = rhat[..., 1].ravel()
    rzf = rhat[..., 2].ravel()
    theta = np.arccos(np.clip(rzf, -1.0, 1.0))
    sec_idx = terrain.sector_for(np.degrees(np.arctan2(ryf, rxf)))
    z_f = np.empty(theta.shape)
    beta = np.empty(theta.shape)
    eps = np.empty(theta.shape)
    sig = np.empty(theta.shape)
    for i, sector in enumerate(terrain.sectors):
        rays = sec_idx == i
        if not np.any(rays):
            continue
        zf_t, b_t, e_t, s_t = specular_cut(sector, theta[rays], h_ref)
        z_f[rays] = zf_t
        beta[rays] = b_t
        eps[rays] = e_t
        sig[rays] = s_t
    return (
        z_f.reshape(shape),
        beta.reshape(shape),
        eps.reshape(shape),
        sig.reshape(shape),
    )


# Below this |sin(elevation)| a direction is treated as ON the horizon by the
# diffracted composer, and left at zero for the caller to floor.
#
# Not a fudge factor — the measured edge of a real failure. Under about this
# elevation the specular point has run past ~6e9 m and `terrain_utd.reflections`
# no longer resolves a reflected path at all, so the composer returns the DIRECT
# wave alone. Over a lossy half-space the grazing field goes to zero (both
# Fresnel coefficients tend to −1 and cancel the direct wave), so direct-only is
# the one answer that is wrong in the worst direction: on a flat terrain it
# reported +1.761 dBi where the specular composer correctly reports −298.
#
# It is not measure-zero either, which is why it needs handling rather than a
# caveat: the elevation cut's great-circle parameter passes through t = 180°
# exactly on every request, and sin(180°) is +1.2e-16 in float — above the
# horizon by arithmetic, so not floored, and a +1.8 dBi spike on the horizon of
# every diffracted elevation cut.
#
# Measured 2026-09-10 on the flat single-facet terrain, sweeping rz by decades:
# the direct-only answer appears at rz <= 1e-9 and the composer agrees with the
# specular path exactly from rz >= 1e-8 up. The threshold sits on the clean side
# of that boundary. It corresponds to an elevation of 5.7e-7 degrees, where the
# field is already 139 dB below the peak — far below the chart's floor, and far
# below anything #744's refinement can ask for (its minimum segment is about a
# pixel and a half of a 380 px polar plot).
_UTD_GRAZING_RZ = 1e-8


def _utd_mag2(
    terrain: Terrain,
    rhat: np.ndarray,
    h_hat: np.ndarray,
    v_hat: np.ndarray,
    M_perp: np.ndarray,
    mid,
    dr,
    i_mid,
    k: float,
    omega: float,
    m_below=None,
) -> np.ndarray:
    """|M_perp|² at arbitrary directions through the DIFFRACTED composer.

    `momwire.terrain_utd_power` is the one implementation of the #1373 physics
    — shadowing, tilted-mirror reflections, UTD wedge diffraction — and it is
    written over a separable (theta, phi) grid, because the profile a ray has
    to clear is a property of its azimuth. What arrives here is the opposite:
    an unstructured direction set, made more unstructured by #744's refinement
    of either polar circle onto an explicit non-uniform angle list.

    So the directions are GROUPED BY AZIMUTH and each group is evaluated as a
    one-column grid. Nothing is interpolated and nothing is evaluated at an
    azimuth it does not belong to; the cost is exactly one call per distinct
    azimuth, which for the two polar cuts is three (the azimuth circle sits at
    one elevation, and the elevation great circle uses one bearing above the
    horizon and the opposite one on the other side of the zenith).

    That this is exact is `tests/test_terrain_utd_slicing_1373.py`, not an
    assumption: the composer chunks columns and derives its sector pairing over
    the whole phi array, so a narrow call takes a different route through it
    than the same column takes inside a wide one.

    Below-horizon directions are skipped rather than evaluated. The caller
    floors them, so their value is never read — and on the elevation cut that
    is half the samples. Directions within float slop OF the horizon are
    skipped for a different and load-bearing reason: see `_UTD_GRAZING_RZ`.

    ``m_below`` is the buried segments' transmitted moment (issue #1341),
    sliced per group and handed to the composer, which sums it into the
    field: this path recomputes its own direct term, so a term folded into
    ``M_perp`` upstream would be dropped here.
    """
    flat = rhat.reshape(-1, 3)
    n = flat.shape[0]
    h_f = h_hat.reshape(-1, 3)
    v_f = v_hat.reshape(-1, 3)
    m_f = M_perp.reshape(-1, 3)
    b_f = None if m_below is None else m_below.reshape(-1, 3)
    rz = flat[:, 2]
    theta_all = np.arccos(np.clip(rz, -1.0, 1.0))
    # Quantised so directions meant to share a bearing DO, whatever float
    # route produced them: the azimuth circle's samples are built from one
    # cos/sin pair, but a refined elevation cut's are not, and two bearings
    # differing in the 15th digit would otherwise buy two composer calls and
    # two independent ray-geometry builds for one physical azimuth.
    phi_all = np.round(np.arctan2(flat[:, 1], flat[:, 0]), 9)
    power = np.zeros(n)
    above = rz > _UTD_GRAZING_RZ
    for ph in np.unique(phi_all[above]):
        sel = above & (phi_all == ph)
        phi = np.array([float(ph)])
        col = np.s_[:, None, :]
        power[sel] = terrain_utd_power(
            terrain,
            terrain.sector_for(np.degrees(phi)),
            mid,
            dr,
            i_mid,
            k,
            omega,
            theta_all[sel],
            phi,
            flat[sel][col],
            h_f[sel][col],
            v_f[sel][col],
            m_f[sel][col],
            # The surface sits at z=0 in a response's frame — the same
            # assumption the PEC image in `_mag2_at_directions` is built on
            # (`mid * [1, 1, -1]`), so the two composers cannot disagree
            # about where the ground is.
            0.0,
            None,  # h_ref: the per-segment treatment has no reference height
            m_below=None if b_f is None else b_f[sel][col],
        )[:, 0]
    return power.reshape(rhat.shape[:-1])


def _mag2_at_directions(
    out: dict,
    rhat: np.ndarray,
    *,
    mid=None,
    dr=None,
    i_mid=None,
    terrain_pec: bool = False,
    diffraction: bool = False,
):
    """|M_perp|² at arbitrary far-field directions — the single server-side
    implementation of the pattern physics (issue #547; the frontend's JS
    copy is being retired against this).

    rhat: (..., 3) unit direction array (any leading shape). With ground on,
    evaluates the PEC image + per-ray Fresnel correction from the response's
    ground constants. Returns a real array of rhat's leading shape. Callers
    that already hold the moment set pass it via mid/dr/i_mid to skip the
    re-extraction.

    terrain_pec (faceted-terrain responses only): evaluate the same facet
    geometry — image, height phase, specular selection — with the media
    forced to a perfect reflector (ρ_h=−1, ρ_v=+1). The reference integral
    for the terrain ground-absorption ledger: the real/PEC power ratio
    cancels the geometric restructuring and isolates media absorption.

    diffraction (faceted-terrain responses only): compose the #1373 field —
    shadowing, tilted mirrors, UTD wedge diffraction — instead of #534's
    specular one, via `_utd_mag2`. Everything below this branch is the
    specular composer; the diffracted one is complete in itself and returns
    directly, since it recomputes the direct term per segment rather than
    correcting a reflected wave onto it.

    `terrain_pec` and `diffraction` are mutually exclusive, and asserted so.
    The PEC ledger's whole point is a ratio against a reference that differs
    ONLY in the media, and the composer has no PEC mode — so a diffracted
    numerator over a specular denominator would silently report the
    geometric restructuring the ratio exists to cancel.
    """
    k = float(out["k_meas_m_inv"])
    ground_on = bool(out.get("ground", False))
    if mid is None:
        mid, dr, i_mid = _moment_segments(out)
    rx, ry, rz = rhat[..., 0], rhat[..., 1], rhat[..., 2]

    # Issue #1341: currents below the plane reach the air through the
    # interface, not through an image of themselves in it. Their transmitted
    # moment (momwire#570) joins the direct term; the image below is built
    # from the above-ground segments alone, and every ground branch after it
    # — flat Fresnel, specular terrain, UTD terrain — acts on that image.
    # The soil is the one the response already carries for the reflection
    # coefficients, which for a faceted terrain is the crest medium the
    # impedance solve ran on.
    M_below = None
    if ground_on:
        below = in_medium.below_surface_mask(mid, 0.0)
        if np.any(below):
            if not terrain_pec:
                eps_t = complex(out["ground_eps_r"], out["ground_eps_im"])
                M_below = in_medium.transmitted_m_perp(
                    mid[below],
                    dr[below],
                    i_mid[below],
                    k,
                    in_medium.medium_wavenumber(eps_t, k),
                    rhat,
                    0.0,
                )
            # The PEC reference keeps no transmitted term: nothing radiates
            # out of a perfect reflector, which is the |k_m| → ∞ limit of the
            # same factors. What it must not do is image those currents
            # instead — that is the contribution the ledger's ratio exists to
            # measure, and it would cancel itself.
            above = ~below
            mid, dr, i_mid = mid[above], dr[above], i_mid[above]

    phase = k * np.einsum("...c,nc->...n", rhat, mid)
    expp = np.exp(1j * phase)
    weighted = i_mid[:, None] * dr  # (Nseg, 3)
    M = np.einsum("...n,nc->...c", expp, weighted)
    m_dot_r = np.sum(M * rhat, axis=-1)
    M_perp = M - m_dot_r[..., None] * rhat
    if M_below is not None:
        M_perp = M_perp + M_below

    # `mid` is the above-ground segments by here, so an empty one means
    # nothing to image and no facet geometry to build one on.
    if ground_on and mid.shape[0]:
        # PEC-image method, then Fresnel-correct the reflected wave per-ray.
        # Image current: horizontal components flipped, vertical preserved.
        # This reproduces PEC reflection when ρ_h=-1, ρ_v=+1, and lets us
        # apply the actual finite-ground coefficients to that same image.
        mid_img = mid * np.array([1.0, 1.0, -1.0])
        dr_img = dr * np.array([-1.0, -1.0, 1.0])
        weighted_img = i_mid[:, None] * dr_img
        phase_img = k * np.einsum("...c,nc->...n", rhat, mid_img)
        expp_img = np.exp(1j * phase_img)
        M_img = np.einsum("...n,nc->...c", expp_img, weighted_img)
        m_img_dot_r = np.sum(M_img * rhat, axis=-1)
        M_img_perp = M_img - m_img_dot_r[..., None] * rhat

        # Polarization basis at each ray: ĥ = ẑ × r̂ (perp to plane of
        # incidence), v̂ = r̂ × ĥ (in plane of incidence, perp to r̂). At the
        # pole (s → 0, e.g. the elevation cut's zenith sample, where float
        # cos(π/2) ≈ 6e-17) the basis degenerates; normal incidence makes
        # ρ_v = −ρ_h so any horizontal orthonormal pair is the correct limit
        # — substitute x̂/ŷ. Guarding only the division would instead shrink
        # ĥ, v̂ to ~0 and silently drop the reflected wave at that sample.
        s = np.sqrt(rx * rx + ry * ry)
        at_pole = s <= 1e-9
        s_safe = np.where(at_pole, 1.0, s)
        h_hat = np.stack(
            [
                np.where(at_pole, 1.0, -ry / s_safe),
                np.where(at_pole, 0.0, rx / s_safe),
                np.zeros_like(rx),
            ],
            axis=-1,
        )
        v_hat = np.stack(
            [
                np.where(at_pole, 0.0, -rx * rz / s_safe),
                np.where(at_pole, 1.0, -ry * rz / s_safe),
                np.where(at_pole, 0.0, s),
            ],
            axis=-1,
        )

        M_img_h = np.sum(M_img_perp * h_hat, axis=-1)
        M_img_v = np.sum(M_img_perp * v_hat, axis=-1)

        terr = out.get("ground_terrain")
        if terr and diffraction:
            assert not terrain_pec, "the PEC ledger has no diffracted reference"
            return _utd_mag2(
                _terrain_from_packed(terr, diffraction=True),
                rhat,
                h_hat,
                v_hat,
                M_perp,
                mid,
                dr,
                i_mid,
                k,
                2.0 * np.pi * float(out["measurement_freq_mhz"]) * 1e6,
                m_below=M_below,
            )
        if terr:
            # Faceted terrain (issue #534): per ray, find the facet the
            # specular point lands on, shift the image plane to the facet
            # surface (an extra 2·k·z_f·cosθ path phase — z_f ≤ 0 below
            # the crest, so the reflected wave rides the full effective
            # height), tilt the incidence angle by the facet slope, and
            # evaluate Fresnel with the facet's medium.
            z_f, beta, eps_g, sig_g = _terrain_ray_geometry(
                _terrain_from_packed(terr), rhat, mid, dr, i_mid
            )
            pf = np.exp(2j * k * z_f * rz)
            M_img_h = M_img_h * pf
            M_img_v = M_img_v * pf
            omega = 2.0 * np.pi * float(out["measurement_freq_mhz"]) * 1e6
            eps_c = eps_g + 1j * (-sig_g / (omega * _EPS0))
            th_loc = np.clip(np.arccos(np.clip(rz, -1.0, 1.0)) - beta, 0.0, np.pi / 2)
            # On untilted facets keep the flat branch's exact trig route
            # (rz / s·s) so a single-flat-facet terrain reproduces the plain
            # finite ground bit-for-bit (mirrors the engine, #534 gate 1).
            cos_ti = np.where(beta == 0.0, rz, np.cos(th_loc))
        else:
            eps_c = out["ground_eps_r"] + 1j * out["ground_eps_im"]
            cos_ti = rz
        if (terr and terrain_pec) or (not terr and _pec_ground(out)):
            # A perfect reflector takes its exact coefficients. Perfect-
            # reflector facets (see docstring) keep their geometry with media
            # losses off. A flat PEC ground ships the 1e10 placeholder, and
            # Fresnel on it is PEC everywhere EXCEPT exact grazing, where
            # cos(theta) = 0 makes rho_v = -1 for any finite eps. The vertical's
            # image then cancels instead of doubling: AC6LA's cardioid over
            # PEC read 6.7 dBi at elevation 1 and -310 dBi at elevation 0, the
            # slider value a user can dial (AK#1630).
            rho_h, rho_v = -1.0, 1.0
        else:
            # (eps_c - 1) + cos^2, not eps_c - sin^2: exact at eps_c = 1 (AK#1545)
            Q = np.sqrt(eps_c - 1.0 + cos_ti * cos_ti)
            rho_h = (cos_ti - Q) / (cos_ti + Q)
            rho_v = (eps_c * cos_ti - Q) / (eps_c * cos_ti + Q)

        # Reflected: ρ_v on the v-pol component, −ρ_h on the h-pol component
        # (the minus sign folds the PEC image's pre-applied horizontal flip
        # back out so ρ_h=−1 recovers the PEC limit exactly).
        M_refl = (rho_v * M_img_v)[..., None] * v_hat - (rho_h * M_img_h)[
            ..., None
        ] * h_hat
        M_perp = M_perp + M_refl

    return np.sum(M_perp.real**2 + M_perp.imag**2, axis=-1)


# The polar-chart cuts are sampled on this many directions around the full
# circle. The frontend draws whatever length the `azimuth`/`elevation`
# arrays carry, so this is free to change server-side.
_CUT_N_DIR = 180

# dBi floor sentinel for below-horizon samples (JSON can't carry -Infinity).
_CUT_FLOOR_DBI = -999.0

# Ceiling on a caller-specified cut parameterisation (issue #744). Adaptive
# refinement sends the base grid plus its extra angles; ~4× the uniform
# resolution is far past what any budget asks for and bounds the per-request
# far-field evaluation the way MAX_SWEEP_POINTS bounds a sweep.
_CUT_MAX_ANGLES = 720


def _cut_angles(raw, default_n: int = _CUT_N_DIR) -> np.ndarray:
    """Sanitised cut parameterisation in RADIANS.

    ``None`` gives the uniform circle the charts have always drawn (sample i
    at t = 2π·i/n). A caller-supplied list (issue #744) is validated, wrapped
    into [0, 360), deduped and SORTED here rather than trusted: the chart
    strokes these in order, so an out-of-order angle would draw a chord
    across the pattern.
    """
    if raw is None:
        return 2.0 * np.pi * np.arange(default_n) / default_n
    if not isinstance(raw, (list, tuple)):
        raise ValueError("cut angles must be a list of numbers")
    if len(raw) > _CUT_MAX_ANGLES:
        raise ValueError(f"cut angle list is over the {_CUT_MAX_ANGLES}-point limit")
    vals = []
    for a in raw:
        if isinstance(a, bool) or not isinstance(a, (int, float)):
            raise ValueError("cut angles must be numbers")
        f = float(a)
        if not math.isfinite(f):
            raise ValueError("cut angles must be finite")
        vals.append(f % 360.0)
    if not vals:
        return 2.0 * np.pi * np.arange(default_n) / default_n
    return np.radians(np.unique(np.asarray(vals, dtype=float)))


def _pattern_cuts(
    out: dict,
    az_elev_deg: float,
    elev_az_deg: float,
    *,
    mid=None,
    dr=None,
    i_mid=None,
    az_angles_deg=None,
    elev_angles_deg=None,
    diffraction: bool = False,
) -> dict | None:
    """The two polar-chart traces (issue #547): the azimuth cut at elevation
    `az_elev_deg` and the great-circle elevation cut through azimuth
    `elev_az_deg`, each a run of absolute-dBi samples.

    Both circles are parameterised as the frontend chart draws them: by
    default sample i sits at t = 2π·i/N_DIR, the azimuth cut running the
    horizon circle at the given elevation and the elevation cut the vertical
    circle whose t ∈ (180°, 360°) half dips below the horizon. With ground
    on, below-horizon samples clamp to _CUT_FLOOR_DBI. Returns None when the
    response can't support cuts (no wires or no positive gain norm).

    Adaptive refinement (issue #744) may replace either circle's uniform
    parameterisation with an explicit angle list. The response then carries
    that list back as ``az_angles_deg`` / ``elev_angles_deg``: with
    non-uniform sampling the chart can no longer DERIVE the angle from the
    index, so the parameterisation has to travel with the data. The fields
    stay ABSENT for the uniform case, which keeps every pre-#744 response
    and client valid — absent means "t = 2π·i/n", the contract that has
    always held.

    Callers that already hold the moment set (the solve_id cache, issue
    #551) pass it via mid/dr/i_mid; `out` then only needs the scalar/ground
    fields and may omit `wires`.
    """
    norm = float(out.get("directivity_norm") or 0.0)
    if norm <= 0.0 or (mid is None and not out.get("wires")):
        return None
    t_az = _cut_angles(az_angles_deg)
    t_el = _cut_angles(elev_angles_deg)

    az = np.radians(az_elev_deg)
    az_rhat = np.stack(
        [
            np.cos(az) * np.cos(t_az),
            np.cos(az) * np.sin(t_az),
            np.full_like(t_az, np.sin(az)),
        ],
        axis=-1,
    )
    el = np.radians(elev_az_deg)
    el_rhat = np.stack(
        [np.cos(el) * np.cos(t_el), np.sin(el) * np.cos(t_el), np.sin(t_el)], axis=-1
    )

    # Concatenated, not stacked: refinement can leave the two cuts with
    # different sample counts, and one evaluation over (n_az + n_el, 3) is
    # the same work as two.
    rhat = np.concatenate([az_rhat, el_rhat], axis=0)
    mag2 = _mag2_at_directions(
        out, rhat, mid=mid, dr=dr, i_mid=i_mid, diffraction=diffraction
    )
    if bool(out.get("ground", False)):
        mag2 = np.where(rhat[..., 2] < 0.0, 0.0, mag2)

    with np.errstate(divide="ignore"):
        dbi = 10.0 * np.log10(np.maximum(norm * mag2, 0.0))
    dbi = np.where(np.isfinite(dbi), dbi, _CUT_FLOOR_DBI)
    cuts = {
        "az_elev_deg": float(az_elev_deg),
        "elev_az_deg": float(elev_az_deg),
        "n_dir": _CUT_N_DIR,
        "floor_dbi": _CUT_FLOOR_DBI,
        "azimuth": [round(float(v), 3) for v in dbi[: len(t_az)]],
        "elevation": [round(float(v), 3) for v in dbi[len(t_az) :]],
        # Which FIELD these samples are of. Absent-means-specular would have
        # worked for the wire, but not for the chart: the label the user reads
        # ("specular while dragging" / "with diffraction") is only honest if it
        # is driven by what the server actually composed, and a drag and a
        # settle land in the same client-side cache keyed by solve and angles.
        "diffraction": bool(diffraction),
    }
    if az_angles_deg is not None:
        cuts["az_angles_deg"] = [round(float(a), 6) for a in np.degrees(t_az)]
    if elev_angles_deg is not None:
        cuts["elev_angles_deg"] = [round(float(a), 6) for a in np.degrees(t_el)]
    return cuts


# Server-side cuts sources (issue #551): solve_id → the pre-extracted data
# _pattern_cuts needs, so /cuts and the ws cuts channel can recompute cut
# traces from a ~100-byte request instead of a re-uploaded solve body
# (~92 B/segment on the wire — 60 KB+ for the dense meshes where cut-dial
# latency is actually felt, times one request per pinned ghost).
#
# The id is ADVISORY, never authoritative: on a miss (server restart,
# eviction) the server answers 404 / ok=false and the client falls back to
# the stateless full-body request. Pins deliberately outlive sessions, so
# ghosts must never silently die with this cache. Assumes a single server
# process (true for uvicorn and the Docker image); a multi-worker deployment
# would need sticky routing or a shared store.
_CUTS_SRC_CACHE: "OrderedDict[str, dict]" = OrderedDict()
# Entries hold the numpy moment set at ~64 B/segment, so even 64 entries of
# a 4k-segment mesh bound the cache near ~16 MB.
_CUTS_SRC_CACHE_MAX = 64

# The scalar/ground fields _pattern_cuts reads besides the moment set.
_CUTS_SRC_FIELDS = (
    "k_meas_m_inv",
    "ground",
    "ground_eps_r",
    "ground_eps_im",
    "ground_terrain",
    "measurement_freq_mhz",
    "directivity_norm",
)


def _remember_cuts_source(solve_id: str, out: dict) -> None:
    """Store (or LRU-refresh) the cuts source for a solve response. Never
    raises — a response the cuts math can't digest simply isn't cached and
    the client's full-body fallback still works."""
    if solve_id in _CUTS_SRC_CACHE:
        _CUTS_SRC_CACHE.move_to_end(solve_id)
        return
    if float(out.get("directivity_norm") or 0.0) <= 0.0 or not out.get("wires"):
        return
    try:
        mid, dr, i_mid = _moment_segments(out)
    except Exception:
        _logger.exception("cuts-source extraction failed; solve_id not cached")
        return
    src = {k: out[k] for k in _CUTS_SRC_FIELDS if k in out}
    src["_mid"], src["_dr"], src["_i_mid"] = mid, dr, i_mid
    _CUTS_SRC_CACHE[solve_id] = src
    while len(_CUTS_SRC_CACHE) > _CUTS_SRC_CACHE_MAX:
        _CUTS_SRC_CACHE.popitem(last=False)


def _cuts_from_source(
    solve_id: str,
    az_elev_deg: float,
    elev_az_deg: float,
    az_angles_deg=None,
    elev_angles_deg=None,
    diffraction: bool = False,
) -> dict | None:
    """Cuts computed from the server-side source for `solve_id`, or None on
    a cache miss (callers map that to 404 / ok=false). Only sources with a
    positive norm are ever cached, so None never means "can't support cuts"
    here.

    The cached source is the moment set — angle-independent by construction
    — so a refinement request for extra angles against a live solve_id costs
    one far-field evaluation and no solve at all. That is why cut refinement
    (issue #744) does NOT take a lane turn the way sweep refinement does:
    there is no solve to serialize, only the existing pattern re-evaluated
    at more directions, on the same no-lane latest-wins channel cut-dial
    drags already use.

    `diffraction` rides the same road for the same reason (issue #1373): the
    cached source is the currents, and which far-field composer runs over them
    is not a property of the cache. So the settled request that asks for the
    diffracted field is a cache HIT — no re-solve, one composer pass — which is
    what makes composing it on settle affordable at all."""
    src = _CUTS_SRC_CACHE.get(solve_id)
    if src is None:
        return None
    _CUTS_SRC_CACHE.move_to_end(solve_id)
    return _pattern_cuts(
        src,
        az_elev_deg,
        elev_az_deg,
        mid=src["_mid"],
        dr=src["_dr"],
        i_mid=src["_i_mid"],
        az_angles_deg=az_angles_deg,
        elev_angles_deg=elev_angles_deg,
        diffraction=diffraction,
    )


def _pattern_integral_norm(out: dict) -> float:
    """The pattern-integral gain norm (4π/∮|M_perp|²dΩ)·efficiency evaluated
    in CLOSED FORM — no angular grid. Because the radiated power is quadratic
    in the currents, the sphere integral collapses to a pair sum over the
    moment set with the classical mutual-radiation-resistance kernel:

        ∮ (I₃ − r̂r̂)·e^{jk·r̂·d} dΩ = 4π[ a(x)·I₃ − b(x)·d̂d̂ ],  x = k|d|
        a(x) = j₀(x) − j₁(x)/x        (→ 2/3 as x → 0)
        b(x) = j₀(x) − 3·j₁(x)/x      (→ 0   as x → 0)

    with spherical Bessels j₀, j₁ — real, smooth, exact. O(N²) pairs, no
    aliasing floor, no grid to size.

    Ground: evaluates the PEC-IMAGE functional regardless of the response's
    ground constants — image segments (x,y,z) → (x,y,−z) with horizontal
    moment components flipped reproduce the reflected wave exactly, and the
    imaged 2N system is mirror-symmetric, so the upper-hemisphere power is
    half its full-sphere power. Valid as a norm only when the response is
    PEC (eps_r at the 1e10 sentinel, where Fresnel differs from the PEC
    limit only within ~1e-5 of grazing); finite-ground responses (real
    εr/σ shipped since the web ground-parity change) must use the grid
    quadrature instead — `_norm_check` already routes them there.

    This is the same discrete functional the old grid integral sampled, so
    the delta against the P_in-based `directivity_norm` isolates the solver
    self-consistency gap (NEC's "average gain" diagnostic), not quadrature.
    """
    k = float(out["k_meas_m_inv"])
    mid, dr, i_mid = _moment_segments(out)
    w = i_mid[:, None] * dr  # complex moment per segment (Nseg, 3)
    x_pts = mid
    half = 1.0
    if bool(out.get("ground", False)):
        x_pts = np.concatenate([mid, mid * np.array([1.0, 1.0, -1.0])], axis=0)
        w = np.concatenate([w, w * np.array([-1.0, -1.0, 1.0])], axis=0)
        half = 0.5

    # Pair sum in row blocks so peak memory stays O(block·N) instead of
    # O(N²·3) — the terminated rhombic over ground is a ~2600-point set.
    n_pts = x_pts.shape[0]
    w_conj = np.conj(w)
    block = max(1, int(2e6) // max(n_pts, 1))
    p_sum = 0.0
    for s in range(0, n_pts, block):
        e = min(s + block, n_pts)
        d = x_pts[s:e, None, :] - x_pts[None, :, :]  # (B, N, 3)
        x = k * np.linalg.norm(d, axis=-1)  # (B, N)
        small = x < 1e-3
        xs = np.where(small, 1.0, x)  # avoid 0-division; small arm uses series
        sin_x, cos_x = np.sin(xs), np.cos(xs)
        j0 = sin_x / xs
        j1_over_x = (sin_x / xs - cos_x) / (xs * xs)
        x2 = x * x
        # 2-term series at small x (the exact forms lose precision to
        # cancellation): a = 2/3 − 2x²/15, b = −x²/15.
        a = np.where(small, 2.0 / 3.0 - 2.0 * x2 / 15.0, j0 - j1_over_x)
        b = np.where(small, -x2 / 15.0, j0 - 3.0 * j1_over_x)

        # w_m*ᵀ [a·I − b·d̂d̂] w_n over the block's pairs. d̂ is undefined
        # at d=0 but b→0 there, so guard the denominator instead of
        # special-casing the diagonal.
        dot_ww = w_conj[s:e] @ w.T  # (B, N)
        d_norm = np.where(small, 1.0, x / k)  # |d| with the same guard
        proj_m = np.einsum("bnc,bc->bn", d, w_conj[s:e]) / d_norm
        proj_n = np.einsum("bnc,nc->bn", d, w) / d_norm
        p_sum += float(np.sum(a * dot_ww.real - b * (proj_m * proj_n).real))
    p_rad = 4.0 * np.pi * half * p_sum
    if p_rad <= 0.0:
        return 0.0
    efficiency = float(out.get("radiation_efficiency", 1.0))
    return 4.0 * np.pi / p_rad * efficiency


def _compute_directivity_norm(
    out: dict,
    n_theta: int | None = None,
    n_phi: int | None = None,
    *,
    _theta_rule: str = "gl",
    terrain_pec: bool = False,
) -> None:
    """Attach `directivity_norm` = 4π / ∫|M_perp|² dΩ to the response.

    Multiplying this by the frontend's azimuth-cut |M_perp(π/2, φ)|² yields
    absolute directivity D(φ) (linear); 10·log10(D) is dBi.

    With ground enabled, integrates only the upper hemisphere and adds the
    Fresnel-reflected contribution from the geometric image so the
    normalization matches what the JS far-field code displays.

    The θ direction uses Gauss–Legendre quadrature in u = cos θ (the sin θ
    Jacobian is absorbed into the weights); φ stays a uniform rectangle rule
    (periodic → spectrally accurate). By default the grid is sized to the
    structure's electrical extent via `_adaptive_norm_grid`; callers may pass an
    explicit `n_theta`/`n_phi` (e.g. the convergence harness).
    """
    k = float(out["k_meas_m_inv"])
    ground_on = bool(out.get("ground", False))
    mid, dr, i_mid = _moment_segments(out)

    if n_theta is None or n_phi is None:
        # Size the grid to the structure's electrical extent. Segment midpoints
        # under-cover the true endpoints by at most half a (sub-λ) segment —
        # negligible for the bounding-box diagonal used to pick the resolution.
        n_theta, n_phi = _adaptive_norm_grid(k, mid.min(axis=0), mid.max(axis=0))

    # θ integration in u = cos θ, with the sin θ Jacobian (du = −sin θ dθ)
    # folded into `w_theta` so the radiated-power sum below needs no extra sin θ
    # factor. Default is Gauss–Legendre (far more accurate per θ-point above the
    # resolution floor); `_theta_rule="uniform"` selects the legacy midpoint-
    # rectangle rule and exists only so the profiling harness can quantify the
    # GL win. With ground, integrate only the upper hemisphere (θ ∈ [0, π/2]).
    half = 0.5 if ground_on else 1.0
    if _theta_rule == "gl":
        gl_x, gl_w = np.polynomial.legendre.leggauss(n_theta)
        # Map the [−1, 1] rule onto u ∈ [0, 1] for a hemisphere, else keep [−1, 1].
        u = 0.5 * (gl_x + 1.0) if ground_on else gl_x
        w_theta = half * gl_w
    elif _theta_rule == "uniform":
        theta = (np.arange(n_theta) + 0.5) * (half * np.pi / n_theta)
        u = np.cos(theta)
        w_theta = np.sin(theta) * (half * np.pi / n_theta)
    else:
        raise ValueError(f"unknown _theta_rule {_theta_rule!r}")
    cos_t = u
    sin_t = np.sqrt(np.clip(1.0 - u * u, 0.0, None))
    phi = np.arange(n_phi) * (2 * np.pi / n_phi)
    cos_p, sin_p = np.cos(phi), np.sin(phi)

    rx = sin_t[:, None] * cos_p[None, :]
    ry = sin_t[:, None] * sin_p[None, :]
    rz = np.broadcast_to(cos_t[:, None], (n_theta, n_phi))
    rhat = np.stack([rx, ry, rz], axis=-1)  # (nθ, nφ, 3)

    mag2 = _mag2_at_directions(
        out, rhat, mid=mid, dr=dr, i_mid=i_mid, terrain_pec=terrain_pec
    )

    # Gauss–Legendre in θ (weight absorbs sin θ) × uniform rectangle in φ.
    dphi = 2 * np.pi / n_phi
    p_rad = float(np.sum(mag2 * w_theta[:, None]) * dphi)
    # Fold in the radiation efficiency (P_radiated / P_input) so a terminated /
    # loaded antenna plots GAIN, not directivity: 4π/p_rad is the directivity
    # normaliser, and multiplying by efficiency drops the peak by the fraction
    # of power burned in resistive loads. Defaults to 1.0 (lossless / no loads,
    # and the PyNEC path which doesn't report it), leaving every other design
    # unchanged.
    efficiency = float(out.get("radiation_efficiency", 1.0))
    out["directivity_norm"] = (4 * np.pi / p_rad * efficiency) if p_rad > 0 else 0.0
    # Record the grid that produced this norm — the far-field grid-check overlay
    # reads it to derive a finer reference grid and to label the comparison.
    out["directivity_norm_grid"] = [int(n_theta), int(n_phi)]


def _wire_record(
    knots: np.ndarray,
    currents: np.ndarray,
    label: str,
    sample_currents: np.ndarray | None = None,
) -> dict:
    """Package one wire's record for the JSON response. `currents` is a
    length-M_w complex array (one per mesh knot) as produced by each
    model's `currents_at_knots(coeffs)` method.

    When `sample_currents` is provided, additional `sample_positions` /
    `sample_currents_re` / `sample_currents_im` arrays are attached at
    knots-and-midpoints interleaved (2*N_seg + 1 entries per wire). This is
    what `_compute_directivity_norm` and the frontend renderers consume to
    resolve intra-segment basis curvature (B-spline d=2, sinusoidal three-
    term) and the B-spline enrichment shape that vanishes at every knot.
    """
    currents = np.asarray(currents, dtype=np.complex128)
    if currents.shape[0] != knots.shape[0]:
        raise ValueError(
            f"_wire_record: currents/knots length mismatch "
            f"({currents.shape[0]} vs {knots.shape[0]})"
        )
    out = {
        "label": label,
        "knot_positions": knots.tolist(),
        "knot_currents_re": currents.real.tolist(),
        "knot_currents_im": currents.imag.tolist(),
    }
    if sample_currents is not None:
        sample_currents = np.asarray(sample_currents, dtype=np.complex128)
        n_seg = knots.shape[0] - 1
        expected = 2 * n_seg + 1
        if sample_currents.shape[0] != expected:
            raise ValueError(
                f"_wire_record: sample_currents length {sample_currents.shape[0]} "
                f"!= expected 2*N_seg+1 = {expected}"
            )
        sample_positions = np.empty((expected, 3), dtype=np.float64)
        sample_positions[0::2] = knots
        sample_positions[1::2] = 0.5 * (knots[:-1] + knots[1:])
        out["sample_positions"] = sample_positions.tolist()
        out["sample_currents_re"] = sample_currents.real.tolist()
        out["sample_currents_im"] = sample_currents.imag.tolist()
    return out


def _sample_arc_for_wire(knots: np.ndarray) -> np.ndarray:
    """Build interleaved (knot_arc, midpoint_arc, knot_arc, ...) array from a
    wire's 3D knot positions. Segment lengths come from successive-knot
    distances along the polyline.
    """
    knots = np.asarray(knots, dtype=np.float64)
    h_seg = np.linalg.norm(knots[1:] - knots[:-1], axis=1)
    arc_at_knot = np.concatenate([[0.0], np.cumsum(h_seg)])
    mid_arc = 0.5 * (arc_at_knot[:-1] + arc_at_knot[1:])
    sample_arc = np.empty(2 * h_seg.shape[0] + 1, dtype=np.float64)
    sample_arc[0::2] = arc_at_knot
    sample_arc[1::2] = mid_arc
    return sample_arc


def _pack_momwire_wires(sim, coeffs, knot_arrays, labels) -> list[dict]:
    """Build wire records for every momwire wire with both knot-level currents
    AND finer-grained mid-segment samples (one extra sample per segment).

    Calls `sim.currents_at_knots(coeffs)` once for the knot values and once
    more with an `s_array` of per-wire interleaved knot-and-midpoint arcs.
    The model's basis is then evaluated exactly at the midpoints — including
    the B-spline enrichment basis Φ_sing, which is zero at the knots but
    non-zero in the interior.
    """
    sample_arcs = [_sample_arc_for_wire(k) for k in knot_arrays]
    knot_currents = sim.currents_at_knots(coeffs)
    sample_currents = sim.currents_at_knots(coeffs, s_array=sample_arcs)
    return [
        _wire_record(
            np.asarray(knot_arrays[i]),
            knot_currents[i],
            labels[i],
            sample_currents=sample_currents[i],
        )
        for i in range(len(knot_arrays))
    ]


# Momwire PEC ground: pass these to the response so the frontend's Fresnel
# far-field code treats the surface as a perfect electric conductor
# (ρ_h → −1, ρ_v → +1 in the eps_r → ∞ limit).
_PEC_GROUND_EPS_R = 1.0e10
_PEC_GROUND_SIGMA = 0.0


def _pec_ground(out: dict) -> bool:
    """Whether a response's ground is the PEC placeholder above rather than a
    real medium: the one test every PEC-only shortcut here takes."""
    return float(out.get("ground_eps_r", _PEC_GROUND_EPS_R)) >= 1e6 and not float(
        out.get("ground_sigma", 0.0) or 0.0
    )


def _polyline_knots(polyline: np.ndarray, npe_list: list[int]) -> np.ndarray:
    """Concatenated per-edge knot positions, with shared corners deduped."""
    parts = []
    for i, n_e in enumerate(npe_list):
        seg = np.linspace(polyline[i], polyline[i + 1], n_e + 1)
        parts.append(seg if i == 0 else seg[1:])
    return np.vstack(parts)


_SOLVE_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_SOLVE_CACHE_MAX = 100

# What an external engine was given and printed for a solve (AK#1428), keyed by
# the same solve_id: {"solver", "runs": [{"deck", "printout", "cached", "note"?}]}.
# Kept OUT of _SOLVE_CACHE on purpose: a printout runs from tens of kB to
# megabytes, every cache hit deep-copies its entry, and only the Files view
# reads these. That view asks about the solve on screen, so a short history is
# enough; a miss re-runs the deck (see /engine_io).
_ENGINE_IO_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_ENGINE_IO_CACHE_MAX = 16
# The solvers that run a binary on a deck, and what the Files view calls each.
# Served, so the frontend names no engine (#1006 G2-6). PyNEC is NEC-2
# in-process: no deck.
_ENGINE_IO_LABELS = {"nec5": "NEC-5", "nec2": "NEC-2", "nec42": "NEC-4.2"}


# The pattern run's deck and printout (AK#1506): the engine's own gain tables,
# which are what a user compares our cuts against. Keyed by the SOLVE, the
# same solve_id as the impedance runs: the pattern dispatch asks one fixed
# 46 x 73 RP grid of every design, so a solve has exactly one pattern deck,
# and the Files view lists it after that solve's impedance runs. A separate
# cache because /pattern runs when the NEC overlay is asked for, not with
# every solve, and a pattern that never ran is not a miss worth re-running.
_PATTERN_IO_CACHE: "OrderedDict[str, list[dict]]" = OrderedDict()
_PATTERN_IO_NOTE = (
    "The pattern run: the RP card the NEC overlay's gain grid comes from "
    "(46 elevations x 73 azimuths), and the gain tables the engine printed."
)


def _remember_pattern_io(solve_id: str, runs: list[dict]) -> None:
    _PATTERN_IO_CACHE[solve_id] = [
        {**r, "kind": "pattern", "note": _PATTERN_IO_NOTE} for r in runs
    ]
    _PATTERN_IO_CACHE.move_to_end(solve_id)
    while len(_PATTERN_IO_CACHE) > _ENGINE_IO_CACHE_MAX:
        _PATTERN_IO_CACHE.popitem(last=False)


def _remember_engine_io(solve_id: str, solver: str, runs: list[dict]) -> None:
    _ENGINE_IO_CACHE[solve_id] = {
        "solver": solver,
        "label": _ENGINE_IO_LABELS.get(solver, solver),
        "runs": runs,
    }
    _ENGINE_IO_CACHE.move_to_end(solve_id)
    while len(_ENGINE_IO_CACHE) > _ENGINE_IO_CACHE_MAX:
        _ENGINE_IO_CACHE.popitem(last=False)


# The "Current along wire" payload of a momwire solve (AK#2467), keyed by the
# same solve_id and held as the JSON bytes it is served as. Kept OUT of the
# solve response and _SOLVE_CACHE: it runs from tens of kB to most of a MB on a
# many-wire design, the hosted app re-solves on every knob move, and only the
# Current along wire view reads it, through /current_along. As many entries as
# _SOLVE_CACHE, so a solve answered from that cache still finds its payload,
# within a byte budget; a miss solves again (see /current_along).
_CURRENT_ALONG_CACHE: "OrderedDict[str, bytes]" = OrderedDict()
_CURRENT_ALONG_CACHE_MAX = _SOLVE_CACHE_MAX
_CURRENT_ALONG_CACHE_BYTES = 64 * 1024 * 1024


def _remember_current_along(solve_id: str, payload: dict) -> None:
    try:
        blob = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
    except ValueError:
        # A NaN current (an undriven solve's Z) has no JSON; the view says so.
        blob = json.dumps(
            {"refused": "the currents of this solve are not finite numbers"}
        ).encode()
    _CURRENT_ALONG_CACHE[solve_id] = blob
    _CURRENT_ALONG_CACHE.move_to_end(solve_id)
    total = sum(len(b) for b in _CURRENT_ALONG_CACHE.values())
    while len(_CURRENT_ALONG_CACHE) > 1 and (
        len(_CURRENT_ALONG_CACHE) > _CURRENT_ALONG_CACHE_MAX
        or total > _CURRENT_ALONG_CACHE_BYTES
    ):
        total -= len(_CURRENT_ALONG_CACHE.popitem(last=False)[1])


# Per-frequency sweep impedance cache (issue #744). /sweep deliberately
# bypasses _SOLVE_CACHE — a sweep point is a Z, not a whole solve response,
# and caching 41 full responses per drag would blow that cache out — so
# until now every sweep re-solved every point from scratch. Adaptive
# refinement makes that expensive in a new way: it re-visits the SAME design
# repeatedly, adding a handful of frequencies each round, and would
# otherwise pay for the whole grid again on each re-dwell.
#
# Keyed by (design, freq): the design half is _canonical_solve_key of the
# request MINUS the freq list, so it inherits the blocklist — refinement
# metadata and cut angles don't shred it, while any genuine physics field
# (including one added next month) invalidates by default. That makes
# server-side invalidation the same object as the client's #692 signature,
# not a parallel hand-maintained list.
#
# ASYMMETRIC on purpose: every sweep WRITES, only a refinement request READS.
#   - Writing from every sweep keeps entries fresh, so what refinement reads
#     was produced by the very base sweep it is refining. A read-through base
#     sweep would instead let a stale entry (a user design edited on disk
#     under an unchanged request key — the same exposure _SOLVE_CACHE has)
#     survive in the PRIMARY curve, with no way to force a re-solve.
#   - Not reading on the base sweep also keeps the endpoint's compute path
#     for a plain sweep exactly what it was, which the #382 lane tests
#     depend on: two sessions issuing the same sweep concurrently must both
#     compute (a cross-session read-through would answer one from cache and
#     the lane's per-session serialization would go untested).
# The acceptance criterion this cache exists for — "refinement requests hit
# the cache on re-dwell" — is satisfied either way, since the refinement
# plan is deterministic in the settled sweep.
#
# Entries are 2–4 floats plus per-feed lists; 4096 of them is well under a
# megabyte, and holds ~50 full sweeps of design history.
_SWEEP_Z_CACHE: "OrderedDict[tuple[str, int], tuple]" = OrderedDict()
_SWEEP_Z_CACHE_MAX = 4096
# issue #763: which session last wrote each design's entries. A base sweep
# may read the cache ONLY back for its own writes (see
# _base_sweep_may_read_cache) — this map is what "its own" means.
_SWEEP_Z_WRITER: dict[str, str] = {}
# Hit/miss counters — observability, and the only honest way to assert "this
# request performed zero engine solves" in a test.
_SWEEP_Z_STATS = {"hits": 0, "misses": 0}

# Which cache entries belong to a USER design (issue #1312). The cache keys
# hash the REQUEST — design name, knobs, ground, backend — and nothing in a
# request changes when a `user.*` design's file, or a data file it reads
# (`read_nec`, `read_json`), changes on disk. `user_designs.refresh()`
# reloads the Builder class, so the geometry preview is rebuilt from the
# new file, while the next solve hashes to the pre-edit key and returns the
# pre-edit currents: a 135-degree mast drawn over a 45-degree heat map.
# Catalog designs cannot hit this; their code is fixed for the process.
#
# So every write for a user geometry is tagged here, and a designs refresh
# evicts exactly those entries — the catalog's stay warm, and the hosted
# instance (no user designs) evicts nothing. Tagging rather than a content
# fingerprint in the key: a fingerprint would have to know every file a
# design might read, and "the user asked for a refresh" already is the
# invalidation signal the key was missing.
_USER_CACHE_KEYS: dict[str, set] = {"solve": set(), "sweep": set()}


def _is_user_geometry(req: dict) -> bool:
    """True when the answer to ``req`` depends on a file in the user's designs
    folder: the design itself, or the terrain it stands on (#1292)."""
    if str(req.get("geometry", "")).startswith(f"{user_designs.USER_NS}."):
        return True
    # Imported here for the adapter <-> examples cycle (see /sweep).
    from . import adapter

    return adapter.is_user_terrain_request(req)


def _evict_user_design_caches() -> dict[str, int]:
    """Drop every cached solve, cuts source, engine printout and sweep point
    written for a user design. Returns the per-cache eviction counts
    (observability, and what the gate asserts). Called on every designs
    refresh."""
    n_solve = n_cuts = n_sweep = n_io = 0
    for key in _USER_CACHE_KEYS["solve"]:
        n_solve += _SOLVE_CACHE.pop(key, None) is not None
        # The cuts source and the engine printouts are keyed by the same
        # solve_id.
        n_cuts += _CUTS_SRC_CACHE.pop(key, None) is not None
        n_io += _ENGINE_IO_CACHE.pop(key, None) is not None
        n_io += _PATTERN_IO_CACHE.pop(key, None) is not None
        _CURRENT_ALONG_CACHE.pop(key, None)
    design_keys = _USER_CACHE_KEYS["sweep"]
    if design_keys:
        for key in [k for k in _SWEEP_Z_CACHE if k[0] in design_keys]:
            del _SWEEP_Z_CACHE[key]
            n_sweep += 1
        for dk in design_keys:
            _SWEEP_Z_WRITER.pop(dk, None)
    _USER_CACHE_KEYS["solve"].clear()
    _USER_CACHE_KEYS["sweep"].clear()
    return {"solve": n_solve, "cuts": n_cuts, "sweep": n_sweep, "engine_io": n_io}


# Frequencies land back from JSON as the exact float the client sent, but
# quantise anyway (same reasoning as _CACHE_FLOAT_QUANT): a re-plan that
# recomputes 28.470000000000002 must still hit.
_SWEEP_FREQ_QUANT = 1e-9


def _sweep_design_key(req: dict) -> str:
    """Cache namespace for a sweep request: everything about the design
    except which frequencies were asked for.

    ``measurement_freq_mhz`` stays IN the key even though the sweep
    overrides the frequency per point. It is a request field, and the house
    rule for this cache key is "extra miss beats wrong hit" — a builder that
    reads the measurement frequency for anything but the excitation would
    otherwise be silently mis-cached.
    """
    return _canonical_solve_key({k: v for k, v in req.items() if k != "freqs_mhz"})


def _base_sweep_may_read_cache(req: dict, design_key: str) -> bool:
    """Issue #763: opt-in read-through for BASE sweeps, so a knob scrub
    A→B→A stops re-solving the ~41 points the cache already holds.

    Three gates, each preserving a documented ``_SWEEP_Z_CACHE`` property:

    * ``reuse_cached_z`` — the client asserts freshness for its own
      session (it knows whether the design changed since it last swept);
    * same-session writer — a session only ever reads back its OWN
      writes, so two sessions issuing the same sweep still both compute
      (the #382 lane contract stays testable);
    * never for user designs — the edited-on-disk exposure stays closed
      server-side, whatever the client asserts.
    """
    if not req.get("reuse_cached_z"):
        return False
    geometry = str(req.get("geometry", ""))
    if geometry.startswith("user.") or geometry.startswith("@"):
        return False
    session, _gen = _lane_key(req)
    if session is None:
        return False
    return _SWEEP_Z_WRITER.get(design_key) == session


def _sweep_z_get(design_key: str, freq: float) -> tuple | None:
    key = (design_key, round(freq / _SWEEP_FREQ_QUANT))
    hit = _SWEEP_Z_CACHE.get(key)
    if hit is None:
        _SWEEP_Z_STATS["misses"] += 1
        return None
    _SWEEP_Z_CACHE.move_to_end(key)
    _SWEEP_Z_STATS["hits"] += 1
    return hit


def _sweep_record(freq: float, value: tuple, solver_name: str) -> dict:
    """One NDJSON sweep line from a cache value. Per-feed fields stay OMITTED
    for single-feed geometries — the frontend allocates its per-feed buffers
    on first sight of them."""
    z_re, z_im, feeds_re, feeds_im = value
    record = {
        "freq_mhz": freq,
        "z_re": z_re,
        "z_im": z_im,
        "solver": solver_name,
    }
    if feeds_re is not None:
        record["feeds_z_re"] = feeds_re
        record["feeds_z_im"] = feeds_im
    return record


def _sweep_z_put(design_key: str, freq: float, value: tuple) -> None:
    _SWEEP_Z_CACHE[(design_key, round(freq / _SWEEP_FREQ_QUANT))] = value
    _SWEEP_Z_CACHE.move_to_end((design_key, round(freq / _SWEEP_FREQ_QUANT)))
    while len(_SWEEP_Z_CACHE) > _SWEEP_Z_CACHE_MAX:
        _SWEEP_Z_CACHE.popitem(last=False)


# --- Live-engine size guard (hosted only) ----------------------------------
# A solve builds a method-of-moments system whose dimension N ≈ the total wire
# segment count (one basis function per segment). The dense solvers — and PyNEC
# — form an N×N complex128 matrix (memory N²·16 bytes), so an unbounded N (a
# hand-edited request cranking "segments / wire", or a big array) can exhaust a
# small box's RAM.
#
# This guard is OFF by default, so the package a user `pip install`s and runs
# locally is unlocked — solve as big as your machine allows. It turns ON only
# when ANTENNAKNOBS_HOSTED is set (truthy), which the shared instance does via
# fly.toml's [env]. So the same wheel is unlocked locally and capped online.
#
# The caps are sized to keep a single solve's matrix under ~800 MB on the 2 GB
# Fly box (basis = √(800·2²⁰/16) ≈ 7000 for a dense N×N). Measured on
# arrays.bowtiearray2x4 (see scripts/measure_solve_memory.py): PyNEC's RSS
# tracks the full dense N×N (~1 GB at basis 8000), while arrayblock's block-
# low-rank uses ~0.6× of that — so it's allowed a proportionally higher cap.
# Caps are about MEMORY, not solve time (PyNEC's ~N³ LU is slow long before it
# is large; that's a responsiveness concern, deliberately not guarded here).
# All env-overridable for self-hosting on bigger boxes. (_HOSTED and the
# _env_* helpers live above the FastAPI construction, which also needs them.)
# Caps live in the shared cost model (web/cost.py, issue #382) so admission
# is one mapping for every job kind; re-exported here because tests and ops
# docs address them as server._MAX_*.
_MAX_BASIS = _cost.MAX_BASIS
_MAX_BASIS_COMPRESSED = _cost.MAX_BASIS_COMPRESSED
_MAX_BASIS_PYNEC = _cost.MAX_BASIS_PYNEC
_COMPRESSED_MODELS = _cost.COMPRESSED_MODELS
_MAX_SWEEP_POINTS = _cost.MAX_SWEEP_POINTS
_MAX_OPT_EVALS = _cost.MAX_OPT_EVALS
_MAX_OPT_SECONDS = _cost.MAX_OPT_SECONDS
_MAX_SWEEP_SECONDS = _cost.MAX_SWEEP_SECONDS
_MAX_MAP_POINTS = _cost.MAX_MAP_POINTS


class _SweepOutOfTime(Exception):
    """A sweep's hosted wall-time budget is spent (`_SweepClock`): raised
    between points of a run whose loop the server does not own (a held
    sweep's `hold.hold_line`)."""


class _SweepClock:
    """The hosted wall-time budget of one sweep (``ANTENNAKNOBS_MAX_SWEEP_SECONDS``).

    Every multi-solve sweep endpoint asks ``spent()`` before it solves a fresh
    point (or chunk), and stops there when it says so: the points already
    streamed stand, and the closing ``{done}`` record says why the run is
    short, ``stopped: "time"`` and ``time_budget_s`` (`label`). The first
    fresh point always runs, so a budget never ends a run with nothing, and a
    point already solving is never cut: the bound is "the next point", as
    `optimize_bands`' ``time_budget_s`` stops at its next fresh solve. Local
    (unhosted) runs are unbounded, catalog designs and opened decks alike."""

    def __init__(self) -> None:
        self.budget_s: float | None = float(_MAX_SWEEP_SECONDS) if _HOSTED else None
        self._t_end = (
            None if self.budget_s is None else time.monotonic() + self.budget_s
        )
        self._fresh = 0
        self.stopped = False

    def spent(self) -> bool:
        """True when the next fresh point must not start (and from then on);
        otherwise counts the point the caller is about to solve."""
        if self.stopped:
            return True
        if self._t_end is not None and self._fresh and time.monotonic() > self._t_end:
            self.stopped = True
            _count_refusal("sweep_budget")
            return True
        self._fresh += 1
        return False

    def label(self, done: dict) -> dict:
        """``done`` with the stop's label when the budget ended the run."""
        if self.stopped:
            done["stopped"] = "time"
            done["time_budget_s"] = self.budget_s
        return done


class SolveTooLargeError(ValueError):
    """A solve request exceeds the hosted live-engine segment-count cap."""


def _admit(req: dict, *, kind: str, use_pynec: bool, points: int = 1):
    """The shared cost-model verdict for this request (issue #382)."""
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    example = EXAMPLES.get(geometry)
    return _cost.admit(
        req,
        kind=kind,
        use_pynec=use_pynec,
        hosted=_HOSTED,
        example=example,
        points=points,
        why_unsized=lambda: _why_unsized(req, example),
    )


def _why_unsized(req: dict, example) -> str | None:
    """Why ``example``'s geometry did not build at ``req`` -- the reason an
    opened deck's fail-closed admission gives. None when it
    builds, or there is nothing to build."""
    cls = getattr(example, "builder_cls", None)
    if cls is None:
        return None
    from .adapter import _build_builder

    try:
        _build_builder(cls, req).build_wires()
    except Exception as exc:  # noqa: BLE001 — the reason IS the answer here: it is quoted in the refusal
        return str(exc) or type(exc).__name__
    return None


def _check_solve_size(req: dict, *, use_pynec: bool) -> None:
    """Reject a solve whose matrix would be too large for the hosted live engine.

    No-op unless running hosted (ANTENNAKNOBS_HOSTED) — local instances are
    unlocked. Thin wrapper over the shared cost model's "refuse" verdict;
    if the size can't be estimated (geometry won't build), the normal solve
    path surfaces the real error.
    """
    adm = _admit(req, kind="live", use_pynec=use_pynec)
    if adm.verdict == "refuse":
        _count_refusal("cost_refused")
        raise SolveTooLargeError(adm.reason)


def _count_optimize_stop(result) -> None:
    """``optimize_budget`` when the hosted time budget ended an /optimize run
    early (`optimize_bands` answers ``stopped: "time"``, hosted only)."""
    if isinstance(result, dict) and result.get("stopped") == "time":
        _count_refusal("optimize_budget")


def _refuse_or_withhold(adm, req: dict) -> None:
    """Map a batch admission verdict to its HTTP error (no-op on "run").

    "refuse" → 413 (too large for the hosted box, as before). "warn" → 403
    unless the request carries ``_approved: true`` — the server-side backstop
    for the frontend's "Solve anyway" gate: a batch of poor-match solves on a
    benchmark mesh no longer relies on the client politely holding it back.
    """
    if adm.verdict == "refuse":
        _count_refusal("cost_refused")
        raise HTTPException(status_code=413, detail=adm.reason)
    if adm.verdict == "warn" and not req.get("_approved"):
        _count_refusal("cost_withheld")
        raise HTTPException(status_code=403, detail=adm.reason)


# Request fields that are pure metadata and never change the physics. Pop
# them before hashing so noisy frontend additions (timestamps, request ids)
# don't shred the hit rate. Anything else in `req` is treated as load-
# bearing — preferring "extra miss" over "wrong hit". The client keys its
# background-analysis effects the same way (frontend/src/lib/
# solveSignature.ts, issue #692) — keep the metadata entries in lockstep.
_CACHE_KEY_BLOCKLIST = frozenset(
    {
        "_request_id",
        "_client_ts",
        # Per-request sequence number for the /ws latest-wins protocol. Pure
        # metadata — echoed back so the client can order/prune responses; must
        # not shred the cache hit rate (a scrub back to an earlier value should
        # still hit even though its _seq is higher).
        "_seq",
        # Solve-lane metadata (issue #382): session identity, batch-request
        # generation, and the "Solve anyway" approval flag. All scheduling,
        # zero physics — a norm-check must hit the live solve's cache entry.
        "_session",
        "_gen",
        "_approved",
        # Adaptive-refinement marker (issue #744): selects the sweep's lane
        # kind and nothing else. It MUST be blocklisted — a refinement
        # request asks for extra frequencies of the same design, so it has
        # to land on the same per-freq cache entries a base sweep would.
        "_refine",
        # Base-sweep read-through opt-in (issue #763): pure cache policy —
        # a refinement request without the flag must land on the same
        # per-freq entries the flagged base sweep wrote.
        "reuse_cached_z",
        # The lane stream a batch runs on (AK#1757 step 5 unit 4): which of
        # the client's concurrent sweeps this is (an analysis chart's curve).
        # Scheduling only, so every curve of one engine and ground hits the
        # same entries.
        "_stream",
        # Polar-cut angles (issue #547): cuts are attached per-request AFTER
        # the cache, so the cached entry is angle-independent by design.
        # Leaving these in the key meant every cut-dial drag silently
        # invalidated cache hits for all subsequent knob scrubs.
        "az_elev_deg",
        "elev_az_deg",
        # An opened deck's text: the geometry key already names it
        # by hash, and the middleware strips it before the endpoint runs.
        "_deck",
        # A block program being built (live_blocks): the same, by its hash.
        "_blocks",
        # The reference impedance (AK#1735): it moves the SWR and the Smith
        # centre, never Z, so a Zo edit must land on the same entry. `solve()`
        # re-stamps the response's `z0_ohms` on a hit from the request.
        "z0_ohms",
    }
)

# Per-session solve lanes (issue #382): every solve-producing compute — the
# live /ws solve, each /sweep chunk, each /converge point, /norm_check,
# /pattern, /pattern_metrics, each /optimize eval — takes a turn on its
# session's lane, so no two ever run concurrently for one client. /optimize
# takes one turn PER EVAL (`_turn_from_thread`), not one for the run: a
# whole-run turn would hold every live solve behind up to _MAX_OPT_EVALS
# solves, where a turn per eval lets a live solve in between two evals.
_LANES = LaneRegistry()

# How often a worker thread waiting on a lane grant re-checks its own run's
# token (`_turn_from_thread`), and how often a granted turn's link between the
# run's token and the lane's is polled. Both only bound how late a stop lands.
_THREAD_TURN_POLL_S = 0.05


@contextmanager
def _turn_from_thread(loop, req: dict, session, kind: str, run_token):
    """A lane turn taken FROM A WORKER THREAD, for the duration of a ``with``.

    /optimize's run is one synchronous call in the threadpool (the optimizer
    calls ``solve_fn`` per eval), so its evals cannot ``async with`` a turn.
    This holds the turn in a coroutine on the server's loop, granted to the
    thread through a future, and released when the block exits.

    The turn is gen-less on purpose: a knob drag (a newer generation) must not
    kill an optimize run that the user started, as it does a sweep. The user's
    Cancel (``LaneRegistry.cancel``) still trips the turn's token, and the
    run's own token (the client went away) is linked into it, so the eval's
    solve — which runs on the yielded token — stops on either. Raises
    ``Superseded`` (cancel while queued) or ``momwire.SolveAborted`` (the run
    stopped while queued) instead of yielding. An opened deck's turn also
    holds the deck slot (`_deck_turn`): `decks.DeckBusy` instead of a grant,
    and an eval its watchdog stopped surfaces as `decks.DeckBudgetExceeded`.
    """
    granted: concurrent.futures.Future = concurrent.futures.Future()
    box: dict = {}

    async def hold() -> None:
        release = box["release"] = asyncio.Event()
        async with (
            _LANES.turn(session, kind, None) as token,
            _deck_turn(req, token) as dog,
        ):
            box["dog"] = dog
            granted.set_result(token)
            # Link the run's token into the turn's while the eval runs.
            while not release.is_set():
                if run_token is not None and run_token.cancelled:
                    token.cancel()
                try:
                    await asyncio.wait_for(release.wait(), _THREAD_TURN_POLL_S)
                except TimeoutError:
                    pass

    fut = asyncio.run_coroutine_threadsafe(hold(), loop)
    try:
        while True:
            done, _ = concurrent.futures.wait(
                [granted, fut],
                timeout=_THREAD_TURN_POLL_S,
                return_when=concurrent.futures.FIRST_COMPLETED,
            )
            if granted in done:
                token = granted.result()
                break
            if fut in done:
                fut.result()  # Superseded (the user's cancel) re-raises here
                raise RuntimeError("lane turn ended before it was granted")
            if run_token is not None and run_token.cancelled:
                raise momwire.SolveAborted()
    except BaseException:
        fut.cancel()
        raise
    try:
        yield token
    except BaseException as exc:
        # The abort is raised HERE, in the thread, so the watchdog's own
        # translation (inside `hold`) never sees it.
        out = _DECK_GATE.translate(box.get("dog"), exc)
        if out is not exc:
            raise out from None
        raise
    finally:
        loop.call_soon_threadsafe(box["release"].set)
        fut.result()


def _lane_kind(req: dict, kind: str) -> str:
    """The lane kind a batch request runs as: ``kind``, or ``kind:<stream>``
    when the request names a ``_stream`` (AK#1757 step 5 unit 4), so the
    client's concurrent sweeps (an analysis chart's curves, one per engine x
    ground cell, and a second chart's) do not supersede one another as
    re-issues of one job. A junk value is ignored: the plain kind, as before
    the field existed."""
    stream = req.get("_stream")
    if isinstance(stream, str) and 0 < len(stream) <= 64 and STREAM_SEP not in stream:
        return f"{kind}{STREAM_SEP}{stream}"
    return kind


def _lane_key(req: dict) -> tuple[str | None, int | None]:
    """(session, generation) for the solve lane, tolerating absent/junk values.

    The session id is minted client-side (one per workbench tab); the
    generation is the client's monotonic solve counter — `_seq` on live /ws
    requests, `_gen` on batch POSTs (same counter, so a knob drag's live
    solve supersedes the batches issued for the previous state).
    """
    session = req.get("_session")
    if not isinstance(session, str) or not session:
        session = None
    gen = req.get("_gen", req.get("_seq"))
    if isinstance(gen, bool) or not isinstance(gen, int):
        gen = None
    return session, gen


@asynccontextmanager
async def _deck_turn(req: dict, token):
    """An opened deck's hold on the deck slot and its solve budget,
    for one solve-shaped turn; yields the budget's watchdog (None for any
    other design, which this leaves untouched). Hosted, a block program
    being built is held to it too (`_stranger`)."""
    if not _stranger(req.get("geometry")):
        yield None
        return
    async with _DECK_GATE.hold(token, _lane_key(req)[0]) as dog:
        yield dog


@contextmanager
def _deck_turn_sync(req: dict, token):
    """`_deck_turn` for a worker thread (a held sweep's solves)."""
    if not _stranger(req.get("geometry")):
        yield None
        return
    with _DECK_GATE.hold_sync(token, _lane_key(req)[0]) as dog:
        yield dog


@asynccontextmanager
async def _solve_turn(req: dict, session, kind: str, gen):
    """THE way a solve-shaped compute takes its turn: the session's lane, and
     for an opened deck the server-wide deck slot and its solve budget too
    . Yields the lane's CancelToken. A budget overrun raises
     `decks.DeckBudgetExceeded` (not the bare abort every caller treats as
     "superseded, send nothing"); a held slot raises `decks.DeckBusy`."""
    async with _LANES.turn(session, kind, gen) as token, _deck_turn(req, token):
        yield token


# Quantisation grid for floats in the cache key. Slider grids in the UI
# are coarser than 1e-6, so this still lets back-and-forth scrubs land on
# identical values; finer than user-perceivable change so two genuinely
# different requests don't collide.
_CACHE_FLOAT_QUANT = 1e-6


def _canonical_solve_key(req: dict) -> str:
    def quantise(x):
        if isinstance(x, float):
            return round(x / _CACHE_FLOAT_QUANT) * _CACHE_FLOAT_QUANT
        if isinstance(x, dict):
            return {
                k: quantise(v) for k, v in x.items() if k not in _CACHE_KEY_BLOCKLIST
            }
        if isinstance(x, (list, tuple)):
            return [quantise(v) for v in x]
        return x

    canon = quantise(req)
    # The RESOLVED backend, not the requested one: a solver the machine
    # can't serve falls back to momwire, and for NEC-5 availability is a
    # runtime $NEC5_EXE probe that can differ between requests — caching
    # under the requested name would serve a momwire fallback as a NEC-5
    # answer (or vice versa) after the environment changes.
    backend = _external_backend(req)
    canon["_resolved_solver"] = "momwire" if backend is None else _BACKEND_NAME[backend]
    # A user design's file can change under an unchanged request (#1312), and
    # this key is the solve_id the client keys by: without the refresh
    # generation a reload re-solved under the OLD solve_id, so the Files view
    # kept the pre-edit deck and circuit beside the new numbers (AK#1626).
    if _is_user_geometry(req):
        canon["_user_designs_generation"] = user_designs.generation()
    blob = json.dumps(canon, sort_keys=True, default=str).encode()
    return hashlib.blake2b(blob, digest_size=16).hexdigest()


def _shed(fn, *args, **kwargs):
    """Threadpool shim for every solve-shaped dispatch: format the error
    while the traceback still exists, then drop the frame chain before the
    exception crosses the thread boundary.

    An exception that propagates through anyio's worker threads is retained
    (traceback, frames, and every array those frames reference) for the
    life of the process — gc.collect() doesn't release it and neither does
    reusing the pool. One failed benchmark-mesh solve pinned 5.9 GiB that
    way in the #382 acceptance pass, after which even a 330 MB sinusoidal
    solve couldn't allocate. Shedding the frames costs the debug traceback
    in the server log; the user-facing message (which needs the traceback
    for the user-design file hint) is pre-formatted here and carried on the
    exception for format_solve_error to find.
    """
    try:
        return fn(*args, **kwargs)
    except BaseException as exc:
        if type(exc).__name__ == "AcceleratorAborted":
            # A native kernel that polls the token but that momwire does not
            # remap to SolveAborted (AK#1712 found the Sommerfeld remainder
            # fill, `sommerfeld_remainder_bspline_Q`, is one) raises its raw
            # C++ type. It IS a cancel: without this, every route's
            # `except SolveAborted` misses it and the abort ships to the
            # client as an error. Matched by name because the type lives on
            # a private extension module.
            raise momwire.SolveAborted() from None
        if not isinstance(exc, momwire.SolveAborted):
            exc._formatted_solve_error = user_designs.format_solve_error(exc)
        exc.__traceback__ = None
        exc.__context__ = None
        exc.__cause__ = None
        raise exc


# The external-engine backends by request name. A dict rather than a chain of
# `is` comparisons because the third entry (#1354) turned the two-way ternary
# that named the resolved solver into the kind of expression a fourth engine
# gets wrong.
def _have_opennec() -> bool:
    """OpenNEC is served where pyopennec imports, hosted or not: the hosted
    image installs the pinned release wheel, and the engine is held to
    PyNEC's caps there (the cost model's PyNEC basis cap, and refused on an
    opened deck, which no wall-time budget can stop mid-solve)."""
    return opennec_backend.HAVE_OPENNEC


_EXTERNAL_BACKENDS = {
    "pynec": (pynec_backend, lambda: pynec_backend.HAVE_PYNEC),
    # pyopennec: PyNEC's contract on another binding, under PyNEC's caps.
    "opennec": (opennec_backend, lambda: _have_opennec()),
    "nec5": (nec5_backend, nec5_backend.have_nec5),
    "nec2": (nec2_backend, nec2_backend.have_nec2),
    # AK#1603: a licensed binary, present only where $NEC42_EXE resolves.
    "nec42": (nec42_backend, nec42_backend.have_nec42),
}
_BACKEND_NAME = {mod: name for name, (mod, _avail) in _EXTERNAL_BACKENDS.items()}


def _external_backend(req: dict):
    """The non-momwire backend module a request selects (pynec / nec5 / nec2),
    or None for the momwire path. Availability is re-checked here per request;
    a requested-but-unavailable engine falls back to momwire — the existing
    pynec contract, which the nec5 entry (a runtime $NEC5_EXE probe, issue
    #825) and the nec2 entry ($NEC2_EXE, issue #1354) inherit."""
    entry = _EXTERNAL_BACKENDS.get(req.get("solver"))
    if entry is None:
        return None
    mod, available = entry
    return mod if available() else None


def _external_call(fn, *args, cancel=None):
    """Run one external-engine call (a backend's solve / pattern / sweep
    point) under the lane's token (AK#1712).

    The token is a start gate for every backend — a turn the user already
    cancelled or a newer request overtook dies here for free — and, for the
    subprocess engines (NEC-5, NEC-2), a kill switch: `run_exe` polls it and
    kills the binary mid-run, surfacing ``momwire.SolveAborted`` like a
    cancelled momwire solve. PyNEC runs in-process with no checkpoint, so an
    in-flight PyNEC call still runs out (its calls are short; admission bounds
    them)."""
    if cancel is not None:
        cancel.raise_if_cancelled()
    with _engine_cancel_scope(cancel):
        return fn(*args)


def _solve_uncached(req: dict, cancel=None) -> dict:
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    backend = _external_backend(req)
    _check_solve_size(req, use_pynec=backend is not None)
    if backend is not None:
        # Start gate for every backend; a subprocess engine is also killed
        # mid-run when the token trips (AK#1712). See _external_call.
        out = _external_call(backend.solve, req, cancel=cancel)
        out["solver"] = _BACKEND_NAME[backend]
    else:
        ex = example_for(geometry)
        # Imported here for the adapter <-> examples cycle (see /sweep).
        from .adapter import capture_current_along, capture_solved_metrics

        with capture_solved_metrics() as kept, capture_current_along() as along:
            out = ex.momwire_solve(req, cancel=cancel)
        out["solver"] = "momwire"
        _keep_solved_metrics(req, kept)
        if along:
            # Popped by the caller, which knows the solve_id it is kept under
            # (`_remember_current_along`).
            out["_current_along"] = along[-1]
    _attach_derived_em_fields(out)
    _attach_gain_norm(out)
    _attach_in_medium_fraction(out)
    return out


# AK#1727: the compare table's metrics off the live row's own solve.
#
# With a comparison on screen, the live row sends /pattern_metrics after every
# settled solve, for the design that solve just described. That request built
# its own engine and filled Z again: two fills per settled change where one
# answers both. So a momwire solve leaves behind a thunk that computes, from its
# own state, exactly what `far_field_metrics` would (`capture_solved_metrics`),
# and /pattern_metrics takes it instead of solving again -- only when all of
# these hold, and otherwise solves as it always did:
#
# - the SAME session (one workbench tab; never shared across sessions);
# - the SAME generation (the solve's `_seq` is the metrics request's `_gen`;
#   a gen-less request -- a pinned row -- never takes one);
# - the SAME request, exactly: every field that reaches the builder or the
#   engine, compared as JSON without the result cache's float quantisation
#   (a 1e-7 knob move is a different antenna here), less only the pure
#   metadata `_CACHE_KEY_BLOCKLIST` names, plus the user-design refresh
#   generation (#1312) because a design's file can change under an unchanged
#   request.
#
# A stale answer for another design is far worse than a slow one (#1723), so a
# miss is always the fresh solve. Bounded: one entry per session, the newest
# _SOLVED_METRICS_MAX sessions, and each entry holds only the excited solver and
# its coefficients -- the snapshot releases the engine's held Z.
_SOLVED_METRICS: "OrderedDict[str, tuple[int, str, object]]" = OrderedDict()
_SOLVED_METRICS_MAX = 8
_SOLVED_METRICS_LOCK = threading.Lock()


def _solved_metrics_key(req: dict) -> str:
    """The exact request signature a solve's metrics are filed under."""

    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k not in _CACHE_KEY_BLOCKLIST}
        if isinstance(x, (list, tuple)):
            return [strip(v) for v in x]
        return x

    canon = strip(req)
    if _is_user_geometry(req):
        canon["_user_designs_generation"] = user_designs.generation()
    return json.dumps(canon, sort_keys=True, default=repr)


def _keep_solved_metrics(req: dict, kept: list) -> None:
    """File a momwire solve's metrics thunk under its session (AK#1727)."""
    session, gen = _lane_key(req)
    if session is None or gen is None:
        return
    with _SOLVED_METRICS_LOCK:
        if not kept:
            # Nothing to reuse: drop the older entry rather than hold it.
            _SOLVED_METRICS.pop(session, None)
            return
        _SOLVED_METRICS[session] = (gen, _solved_metrics_key(req), kept[-1])
        _SOLVED_METRICS.move_to_end(session)
        while len(_SOLVED_METRICS) > _SOLVED_METRICS_MAX:
            _SOLVED_METRICS.popitem(last=False)


def _solved_metrics_for(req: dict):
    """The metrics thunk of the solve this request describes, or None."""
    session, gen = _lane_key(req)
    if session is None or gen is None:
        return None
    with _SOLVED_METRICS_LOCK:
        entry = _SOLVED_METRICS.get(session)
    if entry is None or entry[0] != gen:
        return None
    if entry[1] != _solved_metrics_key(req):
        return None
    return entry[2]


def _track_signature(req: dict) -> tuple:
    """What makes a tracker stale. Anything here changing means the old
    linearisation describes a different surface, so the tracker is rebuilt with
    a fresh root find rather than continued."""
    t = req.get("_track") or {}
    free = t.get("free") or []
    return (
        req.get("geometry"),
        t.get("objective"),
        tuple((f.get("name"), f.get("min"), f.get("max")) for f in free),
        (t.get("drag") or {}).get("name"),
        float(req.get("freq") or 0.0),
        # AK#1735: a match_z0 root is R = Z0, so a new reference is a new root.
        req.get("z0_ohms"),
        # The client bumps this every time the mode is switched ON, which is
        # what makes re-enabling a FRESH ROOT FIND from the current point
        # (rule 4). Without it the server's tracker survives the toggle -- the
        # rest of the signature has not moved -- so a user who switched off to
        # escape a latch was handed the same latched state back.
        t.get("epoch"),
    )


def _track_step(req: dict, box: dict, cancel=None) -> dict:
    """One drag event for the "keep the target while I drag" mode (#1220).

    `req["_track"]` carries:

        objective  "resonance" | "match_z0"  -- `swr` is refused, it is a
                   minimisation and has no root to hold
        free       the optimise-marked knobs, [{name, min, max}]; EXACTLY one
                   for resonance and EXACTLY two for match_z0, else refused
                   by name with the count in the message
        drag       {name, value, span}
        epoch      bumped by the client whenever the mode is switched ON, so
                   re-enabling is a fresh root find (rule 4) rather than a
                   silent continuation of a tracker that was latched
        demote     opt-in; the demote stage is OFF by default (see
                   `Tracker.demote`)

    **`drag.span` is a contract, not a hint.** It is the dragged knob's DISPLAY
    range (its KnobOpt `dispMax - dispMin`, falling back to the schema
    min/max), and it is what the demote stage's rate limit is measured
    against -- a fraction of the knob's TRAVEL, never a tick count, because
    every per-tick quantity in the #1202 study failed to survive a change of
    drag resolution. Omit it and the demote stage stays OFF: it buys one or two
    ticks of early warning, against the risk of firing tens of ticks early when
    mis-scaled, and the holdability latch needs no calibration at all.

    The tracker's own solve at the committed point IS this tick's display
    solve, so it is routed back rather than re-solved -- which is the whole
    cost model (a tick costs one solve; what matters is EXTRA solves).
    """
    t = req.get("_track") or {}
    drag = t.get("drag") or {}
    base = {k: v for k, v in req.items() if not k.startswith("_")}
    sig = _track_signature(req)
    tr = box.get("t")
    fresh = tr is None or box.get("sig") != sig or bool(t.get("restart"))
    try:
        if fresh:
            tr = tracker.Tracker(
                base,
                list(t.get("free") or []),
                str(t.get("objective") or ""),
                solve_fn=lambda r: solve(r, cancel=cancel),
                # Off unless the caller asks. See `Tracker.demote` for the
                # measurement that turned it off by default.
                demote=bool(t.get("demote")),
            )
            st = tr.start(
                str(drag.get("name") or ""),
                float(drag.get("value") or 0.0),
                drag_span=drag.get("span"),
            )
            box["t"], box["sig"] = tr, sig
        else:
            tr.base = base
            tr.solve_fn = lambda r: solve(r, cancel=cancel)
            st = tr.tick(float(drag.get("value") or 0.0))
    except ValueError as exc:
        # The count/objective refusal. Not an error banner: the mode simply
        # cannot be entered, and the message says why.
        box["t"] = None
        out = solve(req, cancel=cancel)
        out["_track"] = {"status": "refused", "message": str(exc), "params": {}}
        return out
    out = tr.last_out()
    if out is None:
        # Only reachable if every solve this tick was served from a previous
        # tick's memo, or preempted. Solve the committed point for the render.
        r = dict(base)
        r.update(st["params"])
        r[str(drag.get("name") or "")] = float(drag.get("value") or 0.0)
        out = solve(r, cancel=cancel)
    else:
        out = deepcopy(out)
    out["_track"] = st
    return out


def _live_band_freqs(raw) -> list[float]:
    """The band frequencies a live solve asks Z at (``band_freqs``, MHz):
    finite and positive, first occurrence kept, at most
    ``optimize_bands.MAX_BANDS``. Anything else is dropped rather than
    refused: a marker that cannot be drawn must never cost the live solve."""
    from .optimize_bands import MAX_BANDS

    out: list[float] = []
    for v in raw if isinstance(raw, list) else ():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        f = float(v)
        if math.isfinite(f) and f > 0.0 and f not in out:
            out.append(f)
    return out[:MAX_BANDS]


def _live_feed_zs(live: dict) -> list[list[float] | None] | None:
    """The live solve's Z at every feed, as `_live_band_zs` reports a band:
    its per-feed table where it has one, else the single input Z; None when
    the response carries neither."""
    feeds = live.get("feeds")
    if feeds:
        return [
            [float(f["z_re"]), float(f["z_im"])]
            if math.isfinite(f["z_re"]) and math.isfinite(f["z_im"])
            else None
            for f in feeds
        ]
    re, im = live.get("z_in_re"), live.get("z_in_im")
    if isinstance(re, (int, float)) and isinstance(im, (int, float)):
        return (
            [[float(re), float(im)]]
            if math.isfinite(re) and math.isfinite(im)
            else [None]
        )
    return None


def _live_band_zs(
    req: dict, freqs: list[float], cancel=None, live: dict | None = None
) -> list[dict]:
    """Z at each of ``freqs`` for the live solve's design, for the Smith
    chart's band markers while a knob turns: ``[{freq_mhz, z0_ohms, feeds:
    [[re, im] | None, ...]}]``, one per frequency, every feed.

    The optimizer's own band evaluation (``_eval_bands``): momwire builds the
    design once at the measurement frequency and reads every band off its
    vectorized ``impedance_sweep`` (1.4-2.1x four full solves, measured
    2026-10-28), so a marker here is the marker a band run draws; an external
    engine solves each band as its frequency sweep does.

    A band at the measurement frequency is the live solve itself (``live``,
    its response): the same build, plane and engine, so its Z is reused
    rather than solved again, and only the other bands are swept (Steve,
    2026-10-28: a quarter of the band work on a four-band design whose
    dial sits on one of its bands)."""
    from .optimize_bands import bands_from_solves

    meas = req.get("measurement_freq_mhz")
    live_zs = _live_feed_zs(live) if live is not None else None
    reuse = (
        live_zs is not None
        and isinstance(meas, (int, float))
        and any(abs(f - float(meas)) <= 1e-9 * max(1.0, f) for f in freqs)
    )
    if reuse:
        swept = [f for f in freqs if abs(f - float(meas)) > 1e-9 * max(1.0, f)]
        out_rest = _live_band_zs(req, swept, cancel=cancel) if swept else []
        by_freq = {b["freq_mhz"]: b for b in out_rest}
        z0 = out_rest[0]["z0_ohms"] if out_rest else float(live.get("z0_ohms") or 50.0)
        return [
            by_freq[f]
            if f in by_freq
            else {"freq_mhz": f, "z0_ohms": z0, "feeds": live_zs}
            for f in freqs
        ]

    backend = _external_backend(req)
    if backend is None:
        ex = example_for(req["geometry"])
        fn = getattr(ex, "momwire_bands", None)
        if fn is not None:
            out = fn(req, freqs, cancel=cancel)
        else:
            out = bands_from_solves(
                [
                    ex.momwire_solve({**req, "measurement_freq_mhz": f}, cancel=cancel)
                    for f in freqs
                ]
            )
    else:
        out = bands_from_solves(
            [
                _external_call(
                    backend.solve, {**req, "measurement_freq_mhz": f}, cancel=cancel
                )
                for f in freqs
            ]
        )
    zs = np.asarray(out["zs"], dtype=complex).reshape(len(freqs), -1)
    z0 = float(out.get("z0_ohms") or 50.0)
    return [
        {
            "freq_mhz": f,
            "z0_ohms": z0,
            "feeds": [
                [float(z.real), float(z.imag)]
                if math.isfinite(z.real) and math.isfinite(z.imag)
                else None
                for z in zs[k]
            ],
        }
        for k, f in enumerate(freqs)
    ]


def solve(req: dict, cancel=None) -> dict:
    key = _canonical_solve_key(req)
    hit = _SOLVE_CACHE.get(key)
    # Cache hits are O(1) and never worth aborting — the token is only consulted
    # on the (expensive) miss path below. A SolveAborted from _solve_uncached
    # propagates before the cache-store line, so an aborted solve is never cached.
    if hit is not None:
        _SOLVE_CACHE.move_to_end(key)
        t0 = time.perf_counter()
        out = deepcopy(hit)
        # Overwrite the cached solve_ms with the actual cost of producing
        # this response (the lookup + deepcopy) — otherwise the frontend's
        # "solve time" indicator shows a stale value from whichever earlier
        # tick first populated this cache entry.
        out["solve_ms"] = (time.perf_counter() - t0) * 1e3
        out["cache_hit"] = True
        # The report still describes the solve that filled this entry, and
        # says so: nothing was filled for this response (AK#2327).
        if "fill_report" in out:
            out["fill_report"]["source"] = "cached"
        # AK#1735: z0_ohms is out of the key, so the entry carries whichever
        # reference first filled it. The request's own (or the design's) is
        # the one this response speaks for.
        if "design_z0_ohms" in out:
            from .adapter import request_z0

            out["z0_ohms"] = request_z0(req, out["design_z0_ohms"])
        # solve_id (issue #551): the canonical key itself — already an opaque
        # 128-bit blake2b digest, so it doubles as the advisory cuts-cache
        # handle the client sends back instead of the full solve body. The
        # hit path re-remembers so an evicted cuts source repopulates from
        # the (larger) solve cache without a re-solve.
        out["solve_id"] = key
        _remember_cuts_source(key, out)
        if key in _CURRENT_ALONG_CACHE:
            _CURRENT_ALONG_CACHE.move_to_end(key)
        _attach_request_cuts(out, req)
        return out
    out = _solve_uncached(req, cancel=cancel)
    # AK#1428: an external engine's deck and printout leave the response here,
    # before it is cached or sent, and wait under the same solve_id for the
    # Files view to ask.
    runs = out.pop("_engine_runs", None)
    along = out.pop("_current_along", None)
    if along is not None:
        _remember_current_along(key, along)
    out["cache_hit"] = False
    out["solve_id"] = key
    if runs is not None:
        solver = str(out.get("solver", ""))
        _remember_engine_io(key, solver, runs)
        # All the response itself says: this solve left a deck and printout
        # behind, and what to call their engine. Cached with it, so a hit says
        # the same.
        out["engine_io_label"] = _ENGINE_IO_LABELS.get(solver, solver)
    _SOLVE_CACHE[key] = deepcopy(out)
    while len(_SOLVE_CACHE) > _SOLVE_CACHE_MAX:
        _SOLVE_CACHE.popitem(last=False)
    if _is_user_geometry(req):
        _USER_CACHE_KEYS["solve"].add(key)  # issue #1312
    _remember_cuts_source(key, out)
    # After the cache store: cuts depend on the request's cut angles, so the
    # cached entry stays angle-independent and every request gets fresh cuts.
    _attach_request_cuts(out, req)
    return out


def _attach_request_cuts(out: dict, req: dict) -> None:
    """Attach the request's polar-chart cuts to a solve response (issue
    #547). Never lets a cuts failure break the solve — the frontend treats
    a missing `cuts` field as "compute unavailable"."""
    try:
        cuts = _pattern_cuts(
            out,
            float(req.get("az_elev_deg", 15.0)),
            float(req.get("elev_az_deg", 0.0)),
        )
    except Exception:
        _logger.exception("pattern cuts failed; solve response ships without them")
        cuts = None
    if cuts is not None:
        out["cuts"] = cuts


@app.post("/sweep")
async def sweep_endpoint(req: dict, request: Request):
    """Stream sweep points as NDJSON, one (freq, Z) per line.

    Streaming so the UI can show partial results as they're computed, and
    so the server can stop mid-sweep when the client disconnects — without
    this the user's slider drags abort the fetch client-side but the server
    keeps grinding through all 41 expensive PyNEC ground solves, starving
    the live /ws solves of CPU.
    """
    try:
        freqs = [float(f) for f in req.get("freqs_mhz", [])]
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=422, detail="freqs_mhz must be a list of numbers"
        ) from None
    if any(not math.isfinite(f) or f <= 0.0 for f in freqs):
        raise HTTPException(
            status_code=422,
            detail="freqs_mhz entries must be positive, finite numbers",
        )
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    sweep_ex = example_for(geometry)
    ext_backend = _external_backend(req)
    use_pynec = ext_backend is not None
    solver_name = req.get("solver") if use_pynec else "momwire"
    # Admission by cost (issue #382), before the stream starts: over-cap
    # matrix or point count → clean 413 (as before); a dense-family batch on
    # a benchmark-class mesh → 403 unless the request carries the client
    # gate's "Solve anyway" approval.
    _refuse_or_withhold(
        _admit(req, kind="sweep", use_pynec=use_pynec, points=len(freqs)), req
    )
    session, lane_gen = _lane_key(req)
    # Adaptive refinement (issue #744) rides this same endpoint — the freq
    # list has always been caller-chosen — but takes its OWN lane kind. If it
    # shared "sweep", lane.SAME_KIND_SUPERSEDES would have the refinement
    # request kill the base sweep whose curve it is refining, regardless of
    # generation. It also sorts below "sweep" so a genuinely new sweep goes
    # first; refinement runs mostly out of the per-freq cache anyway.
    lane_kind = _lane_kind(req, "sweep_refine" if req.get("_refine") else "sweep")
    # (design, freq) impedance cache: refinement reads it (a re-dwell asks
    # for the same deterministic plan it asked for last time), every sweep
    # writes it. See _SWEEP_Z_CACHE for why the read side is asymmetric.
    design_key = _sweep_design_key(req)
    if _is_user_geometry(req):
        _USER_CACHE_KEYS["sweep"].add(design_key)  # issue #1312
    read_cache = bool(req.get("_refine")) or _base_sweep_may_read_cache(req, design_key)
    # Every sweep writes the cache, so record the writing session (checked
    # first, stamped second: another session's scrub must miss THIS time
    # and only start hitting once its own sweep has written).
    _writer_session, _ = _lane_key(req)
    if _writer_session is not None:
        _SWEEP_Z_WRITER[design_key] = _writer_session
        while len(_SWEEP_Z_WRITER) > _SWEEP_Z_CACHE_MAX:
            _SWEEP_Z_WRITER.pop(next(iter(_SWEEP_Z_WRITER)))
    # Validate the client's solver kwargs up front: this endpoint streams, so
    # an error surfacing mid-generator can't become a clean status code.
    # Imported here (like /optimize's optimizer import): adapter ↔ examples
    # resolve their import cycle examples-first, so a module-level import
    # of adapter from server would re-trip it.
    from .adapter import fixed_frequency_advisories, sanitize_model_options

    try:
        sanitize_model_options(req)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    # AK#1681: a deck whose reactive NT cards hold at one frequency is not
    # modelled across the sweep; the closing record says so (the key is
    # present only when there is something to say).
    sweep_advisories = fixed_frequency_advisories(
        getattr(sweep_ex, "builder_cls", None), freqs
    )

    async def gen():
        if not freqs:
            yield json.dumps({"done": True, "solver": solver_name}) + "\n"
            return
        clock = _SweepClock()
        sweep_fill = None

        if use_pynec:
            # Per-point loop with disconnect check; lets us bail before the
            # next ~100 ms PyNEC ground solve when the user moves a slider.
            # Multi-feed geometries take the multifeed sweep so per-feed Z
            # streams alongside the primary z_re / z_im.
            is_multifeed = sweep_ex.multi_feed
            for f in freqs:
                if await request.is_disconnected():
                    return
                cached = _sweep_z_get(design_key, f) if read_cache else None
                superseded_mid_point = False
                if cached is None and clock.spent():
                    break
                if cached is None:
                    try:
                        # One lane turn per point: a queued live solve gets
                        # the lane at the next point boundary. A NEC-5 / NEC-2
                        # point is killed mid-run when the token trips
                        # (AK#1712); PyNEC has no mid-solve abort, so its
                        # point runs out and the post-turn check stops the
                        # stream there. A cache hit takes no turn at all —
                        # there is no engine work to serialize.
                        async with (
                            _solve_turn(req, session, lane_kind, lane_gen) as token,
                            cancel_on_disconnect(request, token),
                        ):
                            if is_multifeed:
                                primary, feeds_z = await run_in_threadpool(
                                    _shed,
                                    _external_call,
                                    ext_backend._sweep_at_multifeed,
                                    req,
                                    f,
                                    cancel=token,
                                )
                                cached = (
                                    float(primary.real),
                                    float(primary.imag),
                                    [float(z_.real) for z_ in feeds_z],
                                    [float(z_.imag) for z_ in feeds_z],
                                )
                            else:
                                z = await run_in_threadpool(
                                    _shed,
                                    _external_call,
                                    ext_backend._sweep_at,
                                    req,
                                    f,
                                    cancel=token,
                                )
                                cached = (float(z.real), float(z.imag), None, None)
                            superseded_mid_point = token.cancelled
                    except (Superseded, momwire.SolveAborted):
                        return
                    except Exception as exc:  # noqa: BLE001 — solver can fail per point
                        yield (
                            json.dumps(
                                {
                                    "error": user_designs.format_solve_error(exc),
                                    "solver": solver_name,
                                    **_deck_status_of(exc),
                                }
                            )
                            + "\n"
                        )
                        return
                    # Store only a point that ran to completion: a superseded
                    # PyNEC point still produced a real Z (no mid-solve
                    # abort), so it is cached like any other.
                    _sweep_z_put(design_key, f, cached)
                yield json.dumps(_sweep_record(f, cached, solver_name)) + "\n"
                if superseded_mid_point:
                    return
        else:
            # momwire's batched sweep is ~10x faster per-call than per-point,
            # but a 5-band fan dipole sweep at n_per_wire=21, 41 freqs takes
            # ~6 s and holds several hundred MB of J tensors — long enough
            # that rapid slider drags would otherwise pile up concurrent
            # computes in the threadpool, exhausting threads or memory and
            # surfacing as a 500 at the Vite proxy.
            #
            # Chunk the sweep so we can check is_disconnected between
            # batches. Per-freq cost has a bowl curve in chunk size:
            # tiny chunks pay per-call overhead, huge chunks thrash memory
            # bandwidth. For the 5-band fan-dipole geometry the sweet spot
            # is chunk_size ≈ 8 (115 ms/freq); for an inverted V it's much
            # larger (single-digit ms/freq, all freqs in one go is fine).
            #
            # Aim each chunk at roughly _CHUNK_TARGET_MS so the cancellation
            # granularity is consistent across geometries. Start with an
            # 8-chunk heuristic, then after each chunk recompute the next
            # size from observed per-freq cost. Converges in ~1 iteration.
            sweep_fn = sweep_ex.momwire_sweep
            # An opened deck's chunk is one turn under its solve budget
            # , so it starts at one point and grows only as fast
            # points allow; a catalog design starts at an eighth.
            chunk_size = 1 if _stranger(geometry) else max(1, len(freqs) // 8)
            start = 0
            points_solved = 0
            while start < len(freqs):
                if await request.is_disconnected():
                    return
                chunk = freqs[start : start + chunk_size]
                # Solve only what the (design, freq) cache doesn't already
                # hold. On a refinement round that is the handful of new
                # frequencies; on a re-dwell of an unchanged design it is
                # nothing at all, and the chunk streams without ever taking
                # a lane turn.
                known = {
                    f: (_sweep_z_get(design_key, f) if read_cache else None)
                    for f in chunk
                }
                pending = [f for f, v in known.items() if v is None]
                if pending and clock.spent():
                    break
                if pending:
                    t0 = time.perf_counter()
                    try:
                        # One lane turn per chunk; the token reaches the
                        # solver's checkpoints, so a knob drag (newer
                        # generation) or a dropped connection (the watcher)
                        # aborts THIS chunk in ~ms instead of after minutes
                        # on a benchmark mesh.
                        async with _solve_turn(
                            req, session, lane_kind, lane_gen
                        ) as token:
                            async with cancel_on_disconnect(request, token):
                                sweep_result = await run_in_threadpool(
                                    _shed, sweep_fn, req, pending, cancel=token
                                )
                    except (Superseded, momwire.SolveAborted):
                        return
                    except Exception as exc:  # noqa: BLE001 — a chunk can fail honestly
                        # e.g. an approved poor-match combo whose dense fill
                        # can't allocate: end the stream with the cause
                        # instead of tearing the NDJSON connection down
                        # mid-line.
                        yield (
                            json.dumps(
                                {
                                    "error": user_designs.format_solve_error(exc),
                                    "solver": solver_name,
                                    **_deck_status_of(exc),
                                }
                            )
                            + "\n"
                        )
                        return
                    # Multi-feed sweeps (bowtie array) return a 4-tuple with
                    # per-feed Z appended. Everything else stays on the
                    # original 2-tuple shape; the legacy z_re / z_im fields
                    # always carry the primary feed for back-compat.
                    sweep_fill = merge_sweep(
                        sweep_fill, getattr(sweep_result, "fill_report", None)
                    )
                    points_solved += len(pending)
                    if len(sweep_result) == 4:
                        z_re, z_im, feeds_re_chunk, feeds_im_chunk = sweep_result
                    else:
                        z_re, z_im = sweep_result
                        feeds_re_chunk = feeds_im_chunk = None
                    for i, f in enumerate(pending):
                        value = (
                            z_re[i],
                            z_im[i],
                            None if feeds_re_chunk is None else feeds_re_chunk[i],
                            None if feeds_im_chunk is None else feeds_im_chunk[i],
                        )
                        known[f] = value
                        _sweep_z_put(design_key, f, value)
                    chunk_ms = (time.perf_counter() - t0) * 1000
                    # Adapt for the next chunk: target _CHUNK_TARGET_MS per
                    # batch. Per-freq cost is a weak function of chunk size
                    # (bowl curve), so this converges quickly. Timed against
                    # the SOLVED points only — cached ones cost nothing and
                    # would otherwise inflate the next chunk without bound.
                    if chunk_ms > 0:
                        per_freq_ms = chunk_ms / len(pending)
                        chunk_size = max(1, round(_CHUNK_TARGET_MS / per_freq_ms))
                for f in chunk:
                    yield json.dumps(_sweep_record(f, known[f], solver_name)) + "\n"
                start += len(chunk)
            if sweep_fill is not None:
                sweep_fill["points_cached"] = start - points_solved

        done = clock.label({"done": True, "solver": solver_name})
        if sweep_fill is not None:
            done["fill_report"] = sweep_fill
        if sweep_advisories:
            done["advisories"] = sweep_advisories
        yield json.dumps(done) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


def _mesh_segments(res: dict) -> int | None:
    """Total segments the engine actually meshed, from a solve result's
    packed wires (one knot more than segments per wire): the same count as
    the CLI density study's ``N_ach`` (``sweep._achieved_n``), so the two
    tools extrapolate Z∞ against the same refinement variable (AK#1781).
    None when the result carries no wires."""
    wires = res.get("wires")
    if not wires:
        return None
    return sum(max(len(w["knot_positions"]) - 1, 0) for w in wires)


def _fed_segment_m(res: dict) -> float | None:
    """Length of the segment the primary feed sits on, as meshed: the
    segment of the fed wire's knots nearest ``feed_position``. A source ON
    a knot (an even-parity basis) touches two segments; the shorter is
    taken, the CLI's ``fed_segments()`` ``length_m`` wherever the two are
    equal, which a centred source's are. The reason a rough Z∞ gives
    (AK#1781, ``zinf.feed_mesh_step``). None when the result lacks any of
    the fields."""
    wires = res.get("wires")
    wi = res.get("feed_wire_index")
    fp = res.get("feed_position")
    if not wires or wi is None or fp is None or not 0 <= wi < len(wires):
        return None
    k = np.asarray(wires[wi]["knot_positions"], dtype=float)
    if k.ndim != 2 or k.shape[0] < 2:
        return None
    a, ab = k[:-1], np.diff(k, axis=0)
    ll = np.einsum("ij,ij->i", ab, ab)
    t = np.clip(
        np.einsum("ij,ij->i", np.asarray(fp, dtype=float) - a, ab)
        / np.where(ll > 0, ll, 1.0),
        0.0,
        1.0,
    )
    dist = np.linalg.norm(a + t[:, None] * ab - np.asarray(fp, dtype=float), axis=1)
    lens = np.sqrt(ll)
    near = dist <= dist.min() + 1e-9 * max(float(lens.max()), 1.0)
    return float(lens[near].min())


def _solve_z_and_metrics(req: dict, metrics: tuple, cancel=None):
    """`_solve_z_only` and every metric of ``metrics`` read off THAT one
    solve (the chart's metric picker): ``(z, feeds_z, mesh, values, whys)``,
    one value or None and one reason or None per metric. A pattern metric
    reads the solve's filed gain (`_solve_z_and_metric`), a fill metric its
    fill report (`_solve_z_and_fill`)."""
    from antennaknobs import metrics as mx
    from antennaknobs.fill_report import fill_metric_value

    from .adapter import capture_solved_metrics

    sink: list = []
    with capture_solved_metrics() as box:
        z, feeds_z, mesh = _solve_z_only(req, cancel=cancel, fill_sink=sink)
    thunk = box[-1] if box else None
    build = getattr(thunk, "gain", None)
    src = None
    values, whys = [], []
    for metric in metrics:
        if isinstance(metric, FillMetric):
            value, why = fill_metric_value(metric.quantity, sink[0] if sink else None)
        elif build is None:
            value, why = (
                None,
                (
                    "a metric is read off a momwire solve in the workbench; on "
                    f"{req.get('solver') or 'this engine'}, `antennaknobs analyze` draws it"
                ),
            )
        else:
            try:
                if src is None:
                    src = mx.EvaluatorSource(build(), thunk.freq)
                value, why = mx.evaluate(metric, src), None
            except (ValueError, NotImplementedError) as e:
                value, why = None, str(e)
        values.append(value)
        whys.append(why)
    return z, feeds_z, mesh, values, whys


def _solve_z_and_fill(req: dict, metric, cancel=None):
    """`_solve_z_only` and the fill metric ``metric`` read off THAT solve's
    fill report (AK#2327): ``(z, feeds_z, mesh, value, why)``, ``value``
    None and ``why`` the reason where the solve cannot say (another engine,
    a momwire with no report, reuse off for the compression)."""
    from antennaknobs.fill_report import fill_metric_value

    sink: list = []
    z, feeds_z, mesh = _solve_z_only(req, cancel=cancel, fill_sink=sink)
    value, why = fill_metric_value(metric.quantity, sink[0] if sink else None)
    return z, feeds_z, mesh, value, why


def _solve_z_only(
    req: dict, cancel=None, fill_sink: list | None = None
) -> tuple[complex, list[complex] | None, dict | None]:
    """Run the geometry-specific solver and return only the input impedance.

    Returns (primary_z, feeds_z, mesh) where feeds_z is the per-feed Z list
    for multi-feed geometries (bowtie 1×2 array) and None for single-feed
    geometries, and mesh is ``{"n_seg", "fed_seg_m"}``: the achieved total
    segment count (``_mesh_segments``) and the fed segment's length
    (``_fed_segment_m``), either None when the result cannot say. Skips
    solve()'s post-processing (derived EM fields, gain norm) — for the
    /converge sweep we only need Z(N).
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    backend = _external_backend(req)
    if backend is not None:
        # Start gate, and a kill switch for a subprocess engine (AK#1712).
        res = _external_call(backend.solve, req, cancel=cancel)
    else:
        ex = example_for(geometry)
        res = ex.momwire_solve(req, cancel=cancel)
    if fill_sink is not None:
        fill_sink.append(res.get("fill_report"))
    primary = complex(res["z_in_re"], res["z_in_im"])
    feeds_list = res.get("feeds")
    feeds_z: list[complex] | None = (
        [complex(f["z_re"], f["z_im"]) for f in feeds_list]
        if feeds_list and len(feeds_list) > 1
        else None
    )
    return (
        primary,
        feeds_z,
        {"n_seg": _mesh_segments(res), "fed_seg_m": _fed_segment_m(res)},
    )


#: What a density rung on an engine with no momwire basis answers for its
#: currents (AK#2467): no solve is added to say so.
_NO_BASIS_CURRENTS = (
    "I(s) is read off a momwire basis at any arc length, and this engine has none"
)


def _solve_z_and_currents(req: dict, cancel=None):
    """`_solve_z_only` and the current along each design wire read off THAT
    solve (AK#2467, the in-app current convergence): momwire leaves the
    payload in the `adapter.capture_current_along` box, so a rung costs its
    one solve and nothing more. Returns ``(z, feeds_z, mesh, payload)``; the
    payload is ``{"refused": why}`` on an engine with no momwire basis, and
    for currents that are not finite numbers (no JSON for them)."""
    from .adapter import capture_current_along

    backend = _external_backend(req)
    if backend is not None:
        z, feeds_z, mesh = _solve_z_only(req, cancel=cancel)
        return (
            z,
            feeds_z,
            mesh,
            {"refused": f"{_BACKEND_NAME[backend]}: {_NO_BASIS_CURRENTS}"},
        )
    with capture_current_along() as box:
        z, feeds_z, mesh = _solve_z_only(req, cancel=cancel)
    payload = box[-1] if box else {"refused": "this solve read no currents"}
    try:
        json.dumps(payload, allow_nan=False)
    except ValueError:
        payload = {"refused": "the currents of this solve are not finite numbers"}
    return z, feeds_z, mesh, payload


def _with_wire_segments(fn, *args, **kwargs):
    """``fn(*args, **kwargs)`` (a point solve: `_solve_z_only` or one of
    its siblings) and the per-wire solved counts of the solve it ran
    (AK#2472, `adapter.capture_wire_segments`), or None when the engine
    could not say: ``(result, counts)``. Opened here, inside the worker
    thread, so the box is the one the solve sees."""
    from .adapter import capture_wire_segments

    with capture_wire_segments() as box:
        got = fn(*args, **kwargs)
    return got, (box[-1] if box else None)


def _mesh_step_record(steps) -> list[dict]:
    """A rung's `mesh_steps.MeshStep` list as a record carries it."""
    return [{"wire": s.wire, "from": s.before, "to": s.after} for s in steps]


def _solve_z_and_metric(req: dict, metric, cancel=None):
    """`_solve_z_only` and the metric ``metric`` read off THAT solve
    (AK#1828): momwire files its solved state (`adapter.
    capture_solved_metrics`), whose gain evaluator is the engine's own
    `gain_evaluator`, bit for bit (AK#1727), so the metric costs no second
    fill. Returns ``(z, feeds_z, mesh, value, why)``: ``why`` names a metric
    that cannot be read here (an external engine's solve files no state; a
    metric the engine cannot read), with ``value`` None."""
    from antennaknobs import metrics as mx

    from .adapter import capture_solved_metrics

    with capture_solved_metrics() as box:
        z, feeds_z, mesh = _solve_z_only(req, cancel=cancel)
    thunk = box[-1] if box else None
    build = getattr(thunk, "gain", None)
    if build is None:
        return (
            z,
            feeds_z,
            mesh,
            None,
            (
                "a metric is read off a momwire solve in the workbench; on "
                f"{req.get('solver') or 'this engine'}, `antennaknobs analyze` draws it"
            ),
        )
    try:
        src = mx.EvaluatorSource(build(), thunk.freq)
        return z, feeds_z, mesh, mx.evaluate(metric, src), None
    except (ValueError, NotImplementedError) as e:
        return z, feeds_z, mesh, None, str(e)


async def _solve_points(
    points,
    request: Request,
    *,
    use_pynec: bool,
    solver_name,
    session,
    kind: str,
    gen,
    metric,
    clock: _SweepClock,
    state: dict,
    currents: bool = False,
    mesh_steps: bool = False,
) -> AsyncIterator[dict]:
    """The point loop shared by ``/param_sweep`` (and ``/converge``) and
    ``/map``: for each ``(tag, req_v)`` of ``points``, one solve of ``req_v``
    on the request's own engine (``_solve_z_only``, or ``_solve_z_and_metric``
    with a ``metric``), one lane turn of ``kind`` at generation ``gen``,
    cancelled on disconnect, yielding the point's record: ``tag`` and ``{z_re,
    z_im, solver, n_seg, fed_seg_m}`` (+ ``feeds_z_*`` on a multi-feed design,
    ``metric`` / ``metric_error`` with a metric), or ``tag`` and ``{error}``
    for a point that failed, after which the loop goes on.

    It ends early, and the caller still closes with ``{done}``, at the time
    budget (``clock``) and after an opened deck's busy / over-budget record
    (the next point would be too). It ends with ``state["dropped"]`` set, and
    the caller sends no ``{done}``, when the client went away or the lane
    dropped the turn: what landed is then not the run.

    With ``currents`` (a density ladder's, AK#2467) each record also carries
    ``current_along``, the payload `/current_along` serves, read off the
    point's own solve (`_solve_z_and_currents`).

    With ``mesh_steps`` (a density ladder's, AK#2472) each record also
    carries ``mesh_step``, the wires whose solved count changed model since
    the last point whose counts were read (`mesh_steps.mesh_step`, the
    CLI's rule), ``[]`` for none and on the first; a point whose engine
    cannot say carries none, and the next is held to the one before it."""
    from antennaknobs.mesh_steps import mesh_step

    last_counts = None
    for tag, req_v in points:
        if await request.is_disconnected():
            state["dropped"] = True
            return
        if clock.spent():
            return
        m_value = m_why = None
        along = None
        counts = None
        try:
            # Reject points past the size cap (a density sweep is exactly
            # where someone pushes N high); surfaced per point below.
            _check_solve_size(req_v, use_pynec=use_pynec)
            if metric is None and currents:
                fn, extra = _solve_z_and_currents, ()
            elif metric is None:
                fn, extra = _solve_z_only, ()
            elif isinstance(metric, tuple):
                fn, extra = _solve_z_and_metrics, (metric,)
            elif isinstance(metric, FillMetric):
                fn, extra = _solve_z_and_fill, (metric,)
            else:
                fn, extra = _solve_z_and_metric, (metric,)
            # The ladder's mesh-step labels (AK#2472) read the per-wire
            # counts off the same solve; any other sweep calls fn as before.
            call = (_with_wire_segments, fn) if mesh_steps else (fn,)
            # One lane turn per point (see /sweep).
            async with _solve_turn(req_v, session, kind, gen) as token:
                async with cancel_on_disconnect(request, token):
                    got = await run_in_threadpool(
                        _shed, *call, req_v, *extra, cancel=token
                    )
            if mesh_steps:
                got, counts = got
            if metric is None and currents:
                z, feeds_z, mesh, along = got
            elif metric is None:
                z, feeds_z, mesh = got
            else:
                z, feeds_z, mesh, m_value, m_why = got
        except (Superseded, momwire.SolveAborted):
            state["dropped"] = True
            return
        except _decks.DeckError as e:
            # Busy or over budget: the next point would be too. One
            # record says so, and the run ends (with its {done}).
            yield {
                **tag,
                "error": e.message,
                "deck_status": e.deck_status,
                "solver": solver_name,
            }
            return
        except Exception as e:  # noqa: BLE001 — one-off solver failures must not abort the whole sweep; the error is noted per point
            yield {
                **tag,
                # Same formatter as every other endpoint: type + message +
                # user-design basename only, never a raw path or traceback
                # (issue #348).
                "error": user_designs.format_solve_error(e),
                "solver": solver_name,
            }
            continue
        record: dict = {
            **tag,
            "z_re": float(z.real),
            "z_im": float(z.imag),
            "solver": solver_name,
        }
        if isinstance(metric, tuple):
            # Every metric the chart can pick (its metric picker), off this
            # one solve, so a pick never solves the sweep again.
            record["metrics"] = m_value
            record["metric_errors"] = m_why
        elif metric is not None:
            if m_why is None:
                record["metric"] = m_value
            else:
                record["metric_error"] = m_why
        # The achieved segment count, the workbench's Z∞ refinement
        # variable and the CLI's N_ach, and the fed segment's length, the
        # reason a rough Z∞ gives (AK#1781).
        for key in ("n_seg", "fed_seg_m"):
            if mesh is not None and mesh.get(key) is not None:
                record[key] = mesh[key]
        # Multi-feed geometries (bowtie 1×2 array) ship per-feed Z so
        # the frontend can plot one trail per port. Single-feed
        # geometries omit the field; the stream shape is unchanged.
        if feeds_z is not None:
            record["feeds_z_re"] = [float(z_.real) for z_ in feeds_z]
            record["feeds_z_im"] = [float(z_.imag) for z_ in feeds_z]
        if along is not None:
            record["current_along"] = along
        if counts is not None:
            record["mesh_step"] = _mesh_step_record(
                [] if last_counts is None else mesh_step(last_counts, counts)
            )
            last_counts = counts
        yield record


def _param_sweep_stream(
    req: dict,
    request: Request,
    param: str,
    values: list,
    *,
    record_key: str,
    advisories: bool,
    metric=None,
    refine: dict | None = None,
    currents: bool = False,
) -> StreamingResponse:
    """The body shared by ``/param_sweep`` and its ``/converge`` alias: one
    solve per value, ``param`` overridden, streamed as NDJSON.

    ``refine`` (AK#1917, `refine_option`): after the given values, rounds of
    `sweep_refine.plan` add points where R or X bends, each record marked
    ``refined: true``, until a round plans nothing, the budget is spent, or
    the sweep clock stops the run. Records then arrive out of x order; the
    client sorts them.

    Each point solves on the request's OWN engine (``_solve_z_only`` resolves
    it, as the optimizer does since #1743), takes one lane turn and cancels
    on disconnect. A point that fails (a degenerate geometry at a tiny N, a
    hosted size refusal) is reported for that value and the sweep goes on.
    ``record_key`` names the swept value in each record: ``"value"`` (with
    ``param`` alongside) on ``/param_sweep``, ``"n_per_wire"`` on the alias,
    whose records keep their old shape. ``metric`` (AK#1828): each record
    also carries ``metric``, that metric read off the point's own solve, or
    ``metric_error`` naming why it could not be. ``currents`` (AK#2467, a
    density ladder): each record also carries ``current_along``.
    """
    from .param_sweep import DENSITY, gap_fed_advisory, request_at

    use_pynec = _external_backend(req) is not None
    solver_name = req.get("solver") if use_pynec else "momwire"
    # Admission by cost (issue #382): point-count refuse (413) and the
    # poor-match warn (403 without approval). The per-point matrix-size
    # refuse stays inside the loop: a density sweep moves est_basis per point.
    # A refined sweep is admitted at the most it may solve: what it was given
    # plus its whole budget, never past sweep_refine.MAX_POINTS.
    admitted = len(values) + (refine["budget"] if refine else 0)
    _refuse_or_withhold(
        _admit(req, kind="converge", use_pynec=use_pynec, points=admitted),
        req,
    )
    session, lane_gen = _lane_key(req)
    converge_kind = _lane_kind(req, "converge")

    def _tag(value) -> dict:
        if record_key == "value":
            return {"param": param, "value": value}
        return {record_key: value}

    async def gen():
        clock = _SweepClock()
        state: dict = {"dropped": False}
        solved: dict = {}
        points = ((_tag(v), request_at(req, param, v)) for v in values)
        async for record in _solve_points(
            points,
            request,
            use_pynec=use_pynec,
            solver_name=solver_name,
            session=session,
            kind=converge_kind,
            gen=lane_gen,
            metric=metric,
            clock=clock,
            state=state,
            currents=currents,
            mesh_steps=param == DENSITY and record_key == "value",
        ):
            if refine is not None:
                _note_solved(solved, record)
            yield json.dumps(record) + "\n"
        if state["dropped"]:
            return
        if refine is not None:
            async for record in _refine_rounds(
                req,
                refine,
                solved,
                values,
                param,
                _tag,
                request,
                clock,
                state,
                use_pynec=use_pynec,
                solver_name=solver_name,
                session=session,
                kind=converge_kind,
                gen=lane_gen,
                metric=metric,
            ):
                yield json.dumps(record) + "\n"
            if state["dropped"]:
                return
        done: dict = clock.label({"done": True, "solver": solver_name})
        if advisories and values:
            # The advisory builds the geometry again; a failure there loses
            # the advisory, never the closing record. A stream without
            # `{done}` reads to the client as one the lane dropped, which it
            # asks for again (AK#1876).
            try:
                note = await run_in_threadpool(
                    gap_fed_advisory, req, param, values, solver_name
                )
            except Exception:
                _logger.warning("gap-fed advisory failed", exc_info=True)
                note = None
            if note is not None:
                done["advisories"] = [note]
        yield json.dumps(done) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


def _note_solved(solved: dict, record: dict) -> None:
    """Keep a solved point's impedance row (every port) for refinement:
    ``{value: [z, ...]}``. A failed point is not kept: refinement judges
    the curve the client draws, and the client skips it."""
    if "value" not in record or "z_re" not in record:
        return
    row = [complex(record["z_re"], record["z_im"])]
    if "feeds_z_re" in record:
        row = [
            complex(r, i)
            for r, i in zip(record["feeds_z_re"], record["feeds_z_im"], strict=True)
        ]
    solved[record["value"]] = row


async def _refine_rounds(
    req, refine, solved, values, param, tag, request, clock, state, **solve_kw
) -> AsyncIterator[dict]:
    """``/param_sweep``'s refinement (AK#1917): rounds of
    `sweep_refine.plan` over the points solved so far, each round's points
    solved as the given ones are and streamed with ``refined: true``. Stops
    when a round plans nothing, the budget or `sweep_refine.MAX_POINTS` is
    reached, the clock stops the run, or the stream is dropped."""
    from .. import sweep_refine
    from .param_sweep import request_at

    added = 0
    tried = set(values)
    while not clock.stopped and not state["dropped"]:
        room = min(
            refine["budget"] - added,
            sweep_refine.MAX_POINTS - len(tried),
            sweep_refine.ROUND_BUDGET,
        )
        if room <= 0 or len(solved) < 3:
            return
        xs = sorted(solved)
        new = sweep_refine.plan(
            xs,
            [solved[x] for x in xs],
            budget=room,
            log=refine["log"],
            integer=refine["integer"],
        )
        new = [v for v in new if v not in tried]
        if not new:
            return
        if refine["integer"]:
            new = [int(v) for v in new]
        tried.update(new)
        added += len(new)
        points = (({**tag(v), "refined": True}, request_at(req, param, v)) for v in new)
        async for record in _solve_points(
            points, request, clock=clock, state=state, **solve_kw
        ):
            _note_solved(solved, record)
            yield record


def refine_option(raw, param: str, values: list) -> dict | None:
    """A ``/param_sweep`` request's ``refine`` (AK#1917), checked: None when
    absent or false (the default: no refinement), else ``{budget, log,
    integer}``. ``true`` takes `sweep_refine.DEFAULT_BUDGET` on a linear
    ladder; an object may give ``budget`` (1..MAX_POINTS) and ``log`` (the
    ladder is geometric: refine at geometric midpoints, as its chart draws
    it). ``integer`` is read off the values (an int knob's arrive coerced to
    ints). A density ladder does not refine (it is a convergence look: the
    preset), and neither does a held sweep (its own stream). Raises
    ValueError (a 422)."""
    from .. import sweep_refine
    from .param_sweep import DENSITY

    if raw is None or raw is False:
        return None
    if param == DENSITY:
        raise ValueError(
            "refine is for a knob sweep; a density ladder is a convergence look"
        )
    if raw is True:
        raw = {}
    if not isinstance(raw, dict) or not set(raw) <= {"budget", "log"}:
        raise ValueError('refine is true, or {"budget": n, "log": bool}')
    budget = raw.get("budget", sweep_refine.DEFAULT_BUDGET)
    if (
        isinstance(budget, bool)
        or not isinstance(budget, int)
        or not 1 <= budget <= sweep_refine.MAX_POINTS
    ):
        raise ValueError(
            f"refine budget is a count 1..{sweep_refine.MAX_POINTS}, got {budget!r}"
        )
    log = raw.get("log", False)
    if not isinstance(log, bool):
        raise ValueError(f"refine log is true or false, got {log!r}")
    if log and any(v <= 0 for v in values):
        raise ValueError("refine log needs every value above zero")
    budget = min(budget, max(0, sweep_refine.MAX_POINTS - len(values)))
    integer = bool(values) and all(isinstance(v, int) for v in values)
    return {"budget": budget, "log": log, "integer": integer}


@app.post("/param_sweep")
async def param_sweep_endpoint(req: dict, request: Request):
    """Stream the feed impedance against one parameter, one record per value.

    The request is a solve request plus ``param`` and ``values``: ``param``
    is ``"n_per_wire"`` (the mesh density, segments per λ/4) or one of the
    design's numeric knobs, and each point is the request with that field
    set to the value, solved on the request's own engine at the request's
    measurement frequency (docs/design/z-vs-param-view.md). Records are
    ``{param, value, z_re, z_im, n_seg, fed_seg_m, solver}`` (``n_seg`` the
    achieved total segment count, ``fed_seg_m`` the fed segment's length,
    + ``feeds_z_re``/``feeds_z_im`` on a multi-feed design), or
    ``{param, value, error, solver}`` for a point that failed; the closing ``{done}`` record carries ``advisories``
    when there is something to say (today the gap-fed density warning).

    An optional ``refine`` (AK#1917, off when absent: `refine_option`) adds
    points after the given values where R or X bends sharply, each record
    marked ``refined: true``, within the budget and the sweep clock.

    An optional ``currents: true`` (AK#2467, the in-app current convergence)
    on the density ladder adds ``current_along`` to each record, the payload
    `/current_along` serves, read off that rung's own solve: the ladder's
    solves are its only solves, and nothing rides the live solve. Not with a
    hold or a metric.

    An unknown parameter or a non-numeric value is a 422 before any solve.
    """
    from antennaknobs import analyses as an

    from .param_sweep import DENSITY, ParamSweepError, sweep_values

    param = req.get("param")
    try:
        values = sweep_values(req, param, req.get("values", []))
    except (ParamSweepError, UnknownGeometryError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    try:
        refine = refine_option(req.get("refine"), param, values)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if refine is not None and req.get("hold") is not None:
        raise HTTPException(
            status_code=422, detail="refine is for a plain knob sweep, not a held one"
        )
    metric = _request_metric(req.get("metric"))
    if req.get("metrics") is not None:
        # The chart's metric picker: every metric it can draw, read off each
        # point's one solve; records carry `metrics` / `metric_errors`.
        if metric is not None or not isinstance(req["metrics"], list):
            raise HTTPException(
                status_code=422, detail="metrics is a list, sent instead of metric"
            )
        metric = tuple(_request_metric(m) for m in req["metrics"]) or None
    for m in metric if isinstance(metric, tuple) else (metric,):
        if isinstance(m, an.FillMetric) and (
            param != DENSITY or req.get("hold") is not None
        ):
            # Each rung's own solve, read where the ladder solves it (AK#2327).
            raise HTTPException(
                status_code=422,
                detail="a fill metric is drawn on the density ladder, with no hold",
            )
    currents = req.get("currents", False)
    if currents not in (True, False):
        raise HTTPException(status_code=422, detail="currents is true or false")
    if currents and (
        param != DENSITY or req.get("hold") is not None or metric is not None
    ):
        # I(s) per rung is a convergence look: each rung's own solve.
        raise HTTPException(
            status_code=422,
            detail="currents are read on the density ladder, with no hold or metric",
        )
    base = {
        k: v
        for k, v in req.items()
        if k
        not in ("param", "values", "metric", "metrics", "hold", "refine", "currents")
    }
    if req.get("hold") is not None:
        return _held_sweep_stream(
            base, request, param, values, req["hold"], metric=metric
        )
    return _param_sweep_stream(
        base,
        request,
        param,
        values,
        record_key="value",
        advisories=True,
        metric=metric,
        refine=refine,
        currents=currents,
    )


class _MapAxisError(ValueError):
    """A ``/map`` axis this endpoint does not take (a 422)."""


def _map_axis(req: dict, axis, name: str) -> tuple[str, list]:
    """A ``/map`` request's ``x`` or ``y``: ``(param, values)``, the values
    coerced as ``/param_sweep`` coerces them (`param_sweep.sweep_values`), or
    `_MapAxisError` naming what is wrong. Knobs only (map note, decision 10):
    the density is a ladder, not a map axis, and a frequency axis solves
    through the vectorized sweep, which a per-point map would not be."""
    from .param_sweep import DENSITY, ParamSweepError, sweep_values

    if not isinstance(axis, dict):
        raise _MapAxisError(f"{name}: {{param, values}}")
    param = axis.get("param")
    if param == DENSITY:
        raise _MapAxisError(
            f"{name}: the density is a ladder, not a map axis; sweep it with "
            "/param_sweep and cross the other knob as a family"
        )
    try:
        values = sweep_values(req, param, axis.get("values", []))
    except (ParamSweepError, UnknownGeometryError) as e:
        raise _MapAxisError(f"{name}: {e}") from None
    if not values:
        raise _MapAxisError(f"{name}: no values")
    return param, values


@app.post("/map")
async def map_endpoint(req: dict, request: Request):
    """Stream a two-knob map (the sweep framework's map, docs/design/
    sweep-framework-map.md): the feed impedance at every node of the grid
    ``x.values`` × ``y.values``, one record per node.

    The request is a solve request plus ``x`` and ``y``, each ``{param,
    values}`` (a design knob and its values, as ``/analyses`` serves them from
    `analysis_run.knob_xs`, the CLI's own), and optionally ``from``, the flat
    index ``j * nx + i`` to resume at. Nodes solve in the CLI's order, y outer
    and x inner (`analysis_run.solve_map`), each the request with both knobs
    set, on the request's own engine, by the very point solve ``/param_sweep``
    runs (`_solve_points`). Records are ``{i, j, z_re, z_im, n_seg,
    fed_seg_m, solver}`` (``i`` the x index, ``j`` the y index; +
    ``feeds_z_*`` on a multi-feed design), or ``{i, j, error, solver}`` for a
    node that failed, then ``{done, solver, points}``, labelled ``stopped:
    "time"`` and ``time_budget_s`` when the hosted budget ended it early.

    Admission is once, at nx·ny (the hosted map cap, the poor-match gate).
    Points carry no generation, so a knob drag's live solve never supersedes
    them (dragging x or y only moves the chart's marker); the client's abort
    (Stop, any other input), Cancel and a re-issued map stop it.

    A bad axis (the density, a non-knob, the same knob twice) or ``from``
    is a 422 before any solve.
    """
    from .param_sweep import request_at

    try:
        px, xs = _map_axis(req, req.get("x"), "x")
        py, ys = _map_axis(req, req.get("y"), "y")
    except _MapAxisError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if px == py:
        raise HTTPException(
            status_code=422, detail=f"x and y are both {px}: a map sweeps two knobs"
        )
    n = len(xs) * len(ys)
    start = req.get("from", 0)
    if isinstance(start, bool) or not isinstance(start, int) or not 0 <= start <= n:
        raise HTTPException(
            status_code=422, detail=f"from: a node index in 0..{n}, got {start!r}"
        )
    metric = _request_metric(req.get("metric"))
    base = {k: v for k, v in req.items() if k not in ("x", "y", "from", "metric")}
    use_pynec = _external_backend(base) is not None
    solver_name = base.get("solver") if use_pynec else "momwire"
    _refuse_or_withhold(_admit(base, kind="map", use_pynec=use_pynec, points=n), base)
    session, _gen = _lane_key(base)
    nx = len(xs)

    def nodes():
        for k in range(start, n):
            j, i = divmod(k, nx)
            yield (
                {"i": i, "j": j},
                request_at(request_at(base, py, ys[j]), px, xs[i]),
            )

    async def gen():
        clock = _SweepClock()
        state: dict = {"dropped": False}
        async for record in _solve_points(
            nodes(),
            request,
            use_pynec=use_pynec,
            solver_name=solver_name,
            session=session,
            kind=_lane_kind(base, "map"),
            # Gen-less (map note, decision 8): see the docstring.
            gen=None,
            metric=metric,
            clock=clock,
            state=state,
        ):
            yield json.dumps(record) + "\n"
        if state["dropped"]:
            return
        done = {"done": True, "solver": solver_name, "points": n}
        yield json.dumps(clock.label(done)) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


def _request_metric(data):
    """A ``/param_sweep`` request's ``metric`` (AK#1828): None when it sends
    none, else the metric its data describes (`analyses.from_data`), a 422
    naming what is wrong with it."""
    from antennaknobs import analyses as an

    from .analyses_offer import SERVED_FUNCTIONS

    if data is None:
        return None
    try:
        # A callable metric's function only as this workbench served it
        # (AK#1828): never resolved from what the page names.
        metric = an.from_data(data, SERVED_FUNCTIONS)
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=422, detail=f"bad metric: {e}") from None
    if not isinstance(metric, (an.PatternMetric, an.FillMetric)):
        raise HTTPException(status_code=422, detail="metric is not a metric")
    return metric


def _held_setup(req: dict, param: str, hold_data) -> tuple:
    """A held sweep's ``(hold, free, defaults)`` on the design ``req`` names,
    or a 422 naming why not (AK#1757 step 6). The hold comes as the data
    ``/analyses`` served (``workbench.hold.spec``) and is resolved HERE, on
    this curve's own design, as ``antennaknobs analyze`` resolves it on each
    cell's builder: its knobs bounded by their ``ui_params`` min/max, and its
    start the design's defaults (its variant's), never the tab's live knobs,
    so a curve is the same whatever the sliders say and a kept study
    reproduces it."""
    from antennaknobs import analyses as an
    from antennaknobs import hold as hd

    from .analyses_offer import builder_for

    try:
        h = an.from_data(hold_data)
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=422, detail=f"hold: {e}") from None
    if not isinstance(h, an.Hold):
        raise HTTPException(status_code=422, detail="hold is an an.Hold, as data")
    if h.objective == "swr":
        raise HTTPException(
            status_code=422,
            detail="hold swr: SWR is a minimisation, not a root; hold resonance "
            "or match_z0",
        )
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    cls = getattr(example_for(geometry), "builder_cls", None)
    if cls is None:
        raise HTTPException(
            status_code=422, detail=f"{geometry!r} has no knobs to hold"
        )
    builder = builder_for(cls, req)
    try:
        free = hd.free_of(h, builder)
    except hd.HoldRefused as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if param in {f["name"] for f in free}:
        raise HTTPException(
            status_code=422,
            detail=f"the hold adjusts {param}, the swept knob; a knob is swept "
            "or held, not both",
        )
    sub = {"geometry": geometry}
    if req.get("variant") is not None:
        sub["variant"] = req["variant"]
    defaults = hd.defaults_of(builder_for(cls, sub), free)
    return h, free, defaults


def _held_sweep_stream(
    req: dict, request: Request, param: str, values: list, hold_data, *, metric=None
) -> StreamingResponse:
    """``/param_sweep`` with a ``hold`` (AK#1757 step 6): at each value the
    hold's knobs are re-solved by the workbench's own optimizer
    (`antennaknobs.hold.hold_line`, the CLI's function), on the request's own
    engine as ``/optimize`` evaluates, and the point's Z is the optimum's.

    Records, NDJSON as ``/param_sweep``'s: ``{param, value, z_re, z_im,
    held, converged: true, method, n_solves, residual, cold, solver}`` for a
    held point, ``{param, value, gap, held, converged: false, method, cold,
    solver}`` for one the optimizer did not converge at (``gap`` its reason;
    ``held`` where the search stopped, never drawn), then ``{done, solver,
    held_points, gaps}``. A refusal before any solve is a 422; one at a solve
    (a multi-feed design) is ``{error}`` and the stream ends.

    With a ``metric`` (AK#1828, a held `MetricPlot`), a held point's record
    also carries ``metric``: that metric read off the solve AT THE OPTIMUM,
    the very solve whose Z the record carries (each solve's state is
    captured, `adapter.capture_solved_metrics`, and the optimum's read once
    the point lands), or ``metric_error`` naming why not (`_solve_z_and_metric`'s
    words). A gap carries no metric: it stays a gap in the metric curve too.

    Like ``/optimize`` it takes no lane turn: a point is several solves, and
    one turn per point would hold the live solve behind a whole optimisation.
    Its own token trips when the client goes away (the chart's Stop, a new
    pick), and every solve carries it, so the run stops at the next solver
    checkpoint. Cost is admitted as a ``/param_sweep`` of the same points."""
    from antennaknobs import hold as hd

    h, free, defaults = _held_setup(req, param, hold_data)
    backend = _external_backend(req)
    use_pynec = backend is not None
    solver_name = _BACKEND_NAME[backend] if backend is not None else "momwire"
    _refuse_or_withhold(
        _admit(req, kind="converge", use_pynec=use_pynec, points=len(values)),
        req,
    )
    try:
        _check_solve_size(req, use_pynec=use_pynec)
    except SolveTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e)) from None
    ex = example_for(req.get("geometry", next(iter(EXAMPLES))))
    token = momwire.CancelToken()
    names = [f["name"] for f in free]
    # A held MetricPlot: each solve's captured state, by the point it solved
    # (the swept value and the held knobs, exactly as the optimizer set them),
    # for the optimum's to be read off once its point lands. Cleared per
    # point: a captured state holds the solve's currents.
    thunks: dict = {}

    def _key(x, held) -> tuple:
        return (float(x), *(float(held[n]) for n in names))

    def solve_fn(r: dict) -> dict:
        # An opened deck's solve holds the deck slot under its budget
        # ; a no-op for every other design.
        with _deck_turn_sync(r, token):
            return _held_solve(r)

    def _held_solve(r: dict) -> dict:
        if backend is None and metric is not None:
            from .adapter import capture_solved_metrics

            with capture_solved_metrics() as box:
                out = ex.momwire_solve(r, cancel=token)
            if box:
                thunks[_key(r[param], r)] = box[-1]
        elif backend is None:
            out = ex.momwire_solve(r, cancel=token)
        else:
            out = _external_call(backend.solve, r, cancel=token)
        feeds = out.get("feeds")
        if feeds and len(feeds) > 1:
            raise hd.HoldRefused(
                f"this design drives {len(feeds)} feeds: a hold drives one "
                "feed's Z to its target (the optimizer's root paths are "
                "single-feed)"
            )
        z0 = h.z0 if h.z0 is not None else float(out.get("z0_ohms") or 50.0)
        return {"z_in_re": out["z_in_re"], "z_in_im": out["z_in_im"], "z0_ohms": z0}

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    # The hosted wall-time budget, checked between points: a held point is
    # one bounded optimisation, and the next one does not start past it.
    clock = _SweepClock()
    tally = {"held": 0, "gaps": 0}

    def record(pt) -> dict:
        rec = {
            "param": param,
            "value": pt.x,
            "held": {k: float(v) for k, v in pt.params.items()},
            "converged": pt.converged,
            "method": pt.method,
            "cold": pt.cold,
            "n_solves": pt.n_solves,
            "solver": solver_name,
        }
        if pt.converged:
            rec.update(z_re=pt.z.real, z_im=pt.z.imag, residual=pt.residual)
            if isinstance(metric, tuple):
                read = [held_metric(pt, m) for m in metric]
                rec["metrics"] = [value for value, _ in read]
                rec["metric_errors"] = [why for _, why in read]
            elif metric is not None:
                value, why = held_metric(pt, metric)
                if why is None:
                    rec["metric"] = value
                else:
                    rec["metric_error"] = why
        else:
            rec["gap"] = pt.reason
        tally["held" if pt.converged else "gaps"] += 1
        thunks.clear()
        return rec

    def on_point(pt) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, record(pt))
        # The next point starts only inside the budget (and the last one has
        # no next point to stop).
        if tally["held"] + tally["gaps"] < len(values) and clock.spent():
            raise _SweepOutOfTime

    def held_metric(pt, metric) -> tuple:
        """``metric`` at the point's optimum, off the solve that gave its Z
        (`hold.held_metric`'s words on an engine that files no state)."""
        from antennaknobs import hold as hd

        thunk = thunks.get(_key(pt.x, pt.params))
        build = getattr(thunk, "gain", None)
        if build is None:
            return None, (
                "a metric is read off a momwire solve in the workbench; on "
                f"{req.get('solver') or 'this engine'}, `antennaknobs analyze` draws it"
            )
        return hd.metric_off(metric, build(), thunk.freq)

    def work() -> list:
        clock.spent()  # the first point always runs
        return hd.hold_line(
            values,
            param,
            free,
            h.objective,
            solve_fn=solve_fn,
            defaults=defaults,
            warm_start=h.warm_start,
            base=req,
            on_point=on_point,
        )

    async def gen():
        async with cancel_on_disconnect(request, token):
            task = asyncio.ensure_future(run_in_threadpool(_shed, work))
            try:
                while True:
                    getter = asyncio.ensure_future(queue.get())
                    done, _ = await asyncio.wait(
                        {getter, task}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if getter in done:
                        yield json.dumps(getter.result()) + "\n"
                        continue
                    getter.cancel()
                    while not queue.empty():
                        yield json.dumps(queue.get_nowait()) + "\n"
                    break
                try:
                    pts = task.result()
                except momwire.SolveAborted:
                    return
                except _SweepOutOfTime:
                    yield (
                        json.dumps(
                            clock.label(
                                {
                                    "done": True,
                                    "solver": solver_name,
                                    "held_points": tally["held"],
                                    "gaps": tally["gaps"],
                                }
                            )
                        )
                        + "\n"
                    )
                    return
                except Exception as e:  # noqa: BLE001 — a refusal at a solve (multi-feed) or a user design's build error ends the stream by name
                    yield (
                        json.dumps({"error": user_designs.format_solve_error(e)}) + "\n"
                    )
                    return
                yield (
                    json.dumps(
                        {
                            "done": True,
                            "solver": solver_name,
                            "held_points": sum(p.converged for p in pts),
                            "gaps": sum(not p.converged for p in pts),
                        }
                    )
                    + "\n"
                )
            finally:
                if not task.done():
                    token.cancel()

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@app.post("/analyses")
async def analyses_endpoint(req: dict):
    """The design's analyses (AK#1757, sweep-framework step 3): what its
    ``build_analyses()`` and the library offer, and how the workbench runs
    each (``web/analyses_offer.py``).

    The request is a solve request (``geometry``, ``variant``, the knobs);
    the builder is made from it as ``/param_sweep`` makes it. Each entry is
    ``{name, summary, code, problems, workbench}``, ``workbench`` being
    ``{runs: true, kind: "knob", param, values, log, note}`` (``param`` and
    ``values`` as ``/param_sweep`` takes them), ``{runs: true, kind:
    "frequency", range, level, points, views, swr, note}`` (what the
    frequency sweep and its SWR / S11 / Smith charts take, step 4), or
    ``{runs: false, why}``. After them, the studies that cross the design
    (step 7), each with ``study: {source, name}`` beside the same fields
    (``study`` is None on the design's own). On an opened deck, the analyses
    its link carried (AK#2045, ``origin: "link"``, `analyses_offer.
    offer_link`) are listed between the generic ones and the studies.
    Nothing solves.
    An unknown geometry or a bad knob value is a 422, as on ``/param_sweep``.
    Served on demand, not in ``/examples``: listing a design's analyses
    builds it.
    """
    from .analyses_offer import builder_for, offer, offer_link, offer_studies

    geometry = req.get("geometry")
    try:
        cls = getattr(example_for(geometry or ""), "builder_cls", None)
    except UnknownGeometryError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if cls is None:
        return {"geometry": geometry, "analyses": []}

    alias = _deck_alias(geometry)
    # AK#2045: the analyses an opened deck's link carried, listed after the
    # generic ones. A catalog design's link carries its own beside the
    # design (``analyses``, packed as a deck's are), which the page sends
    # with this request; a deck's ride the deck, never the request.
    refusal = None
    if _decks.is_deck(geometry):
        link = _DECK_STORE.link_analyses(geometry)
    else:
        try:
            read, refusal = _link_analyses(req)
        except _decks.DeckError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
        link = () if read is None else read[1]
    # The analyses the page's map and hold builders made in this tab.
    built, built_refused = _built_analyses(req)

    def _offer():
        builder = builder_for(cls, req)
        own = offer(builder, req, hosted=_HOSTED)
        taken = {e["name"] for e in own}
        linked = offer_link(builder, req, link, hosted=_HOSTED, deck=alias, taken=taken)
        taken |= {e["name"] for e in linked}
        made = offer_link(
            builder,
            req,
            built,
            hosted=_HOSTED,
            deck=alias,
            taken=taken,
            origin="built",
        )
        return (
            own
            + linked
            + made
            + offer_studies(builder, req, hosted=_HOSTED, deck=alias)
        )

    try:
        analyses = await run_in_threadpool(_offer)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {
        "geometry": geometry,
        "analyses": analyses,
        # Why a catalog design's link analyses, or a built one, were not
        # read (AK#2045), in their words; None for none.
        "analyses_refusal": refusal,
        "built_refusal": "; ".join(built_refused) or None,
    }


def _kept(req: dict):
    """A keep request's ``(analysis, form, origin, notes)`` (``/keep``,
    ``/studies/save``; ``antennaknobs.keep.build``), or a 422 naming what is
    wrong with it."""
    from antennaknobs import keep

    try:
        return keep.build(req, deck_name=_deck_alias)
    except keep.KeepError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


def _deck_alias(key) -> str | None:
    """An opened deck's design as a command line names it, ``@<its file
    name>`` (AK#1906: a kept band run on a deck), or None for any other
    design."""
    hit = _DECK_STORE.get(key) if isinstance(key, str) else None
    return f"@{hit[0]}" if hit else None


@app.post("/keep")
def keep_endpoint(req: dict):
    """What "copy as analysis" and "keep as study" put on the clipboard
    (AK#1757 step 7, unit 4; ``antennaknobs.keep``). In: ``{origin, form,
    name?, notes?}`` and, for a chart (``origin`` "chart"), ``{spec, tab,
    cells?, values?}`` or, for a knob chart's pattern family (AK#1935),
    ``{family: {knob, lo, hi, points, spacing, values?}, tab, cells?}``
    (``spec`` the analysis ``/analyses`` served, as data;
    ``tab`` the tab's solve request; ``cells`` its curves' solve requests,
    whose engines and grounds it drew), for pins (``"sweep pins"`` /
    ``"pattern pins"``) ``{pins: [{req, x?, xs?, label?}]}``, ``req`` the
    solve request the pin was solved with. Out: ``{code, name, problems, study_refusal, expr}``: ``code`` the
    analysis's ``to_code`` text ("analysis") or a whole study file
    ("study"); ``expr`` the bare ``an.to_code`` expression, no imports and
    no comments, which a shared link carries (AK#2045, `analyses_text`:
    the page lists several in one ``analyses=``); ``problems`` ``analyses.problems`` on the tab's design (a
    chart's); ``study_refusal`` why it could not be kept as a study
    (``studies.refusal``), or None. Nothing solves and nothing is written,
    so the hosted instance serves it too."""
    from antennaknobs import analyses as an
    from antennaknobs import keep, studies

    a, form, origin, notes = _kept(req)
    code = keep.render(a, form=form, origin=origin, notes=notes)
    problems: list[str] = []
    tab = req.get("tab")
    geometry = tab.get("geometry") if isinstance(tab, dict) else None
    if isinstance(geometry, str) and geometry:
        from .analyses_offer import builder_for

        try:
            cls = getattr(example_for(geometry), "builder_cls", None)
        except UnknownGeometryError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
        if cls is not None:
            problems = an.problems(a, builder_for(cls, tab))
    return {
        "code": code,
        "name": a.name,
        "problems": problems,
        "study_refusal": studies.refusal(a),
        "expr": an.to_code(a),
    }


@app.post("/studies/save")
def studies_save_endpoint(req: dict):
    """Save as study (AK#1757 step 7, unit 4; design note ruling 4): the
    keep ``/keep`` would copy, written as a study file under the studies
    folder at ``path`` (relative, subfolders allowed: ``feeds/e7``) and
    recorded trusted with edits allowed, so it is in the picker on the next
    ``/analyses`` (the folder is re-read per request). ``/keep``'s body plus
    ``{path, overwrite?}`` in; ``{path, source, name}`` out. Refused: on the
    hosted instance (403, server-side: a shared box writes no one's files);
    a keep that is no study, or a path that is not a plain relative one
    inside the folder (422); a file already there without ``overwrite``
    (409)."""
    if _HOSTED:
        raise HTTPException(
            status_code=403,
            detail="saving a study is disabled on the hosted instance; copy it instead",
        )
    from antennaknobs import keep

    a, _, origin, notes = _kept({**req, "form": "study"})
    try:
        return keep.save(
            a,
            str(req.get("path") or ""),
            origin=origin,
            notes=notes,
            overwrite=req.get("overwrite") is True,
        )
    except keep.StudyExists as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except keep.KeepError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


@app.post("/converge")
async def converge_endpoint(req: dict, request: Request):
    """Stream impedance vs segments/wire as NDJSON, one (n, Z) per line.

    A thin alias of ``/param_sweep`` with ``param = "n_per_wire"``: the
    frontend moved to ``/param_sweep`` (docs/design/z-vs-param-view.md), and
    this keeps a tab still running the old bundle, and any script, working.
    Records keep their old ``n_per_wire`` key, and carry no advisories.
    """
    try:
        n_values = [int(n) for n in req.get("n_values", [])]
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(
            status_code=422, detail="n_values must be a list of integers"
        ) from None
    base = {k: v for k, v in req.items() if k != "n_values"}
    return _param_sweep_stream(
        base,
        request,
        "n_per_wire",
        n_values,
        record_key="n_per_wire",
        advisories=False,
    )


@app.post("/pattern")
async def pattern_endpoint(req: dict, request: Request):
    """NEC's rp_card-computed gain pattern (PyNEC or NEC-5)."""
    pat_backend = _external_backend(req)
    if pat_backend is None:
        return {"available": False}
    # rp_card needs a full NEC solve first, so the hosted matrix-size cap
    # applies here exactly like the /ws solve path.
    try:
        _check_solve_size(req, use_pynec=True)
    except SolveTooLargeError as e:
        return {"available": False, "error": str(e)}
    session, lane_gen = _lane_key(req)
    try:
        # The token reaches the engine (AK#1712): a start gate for PyNEC, and
        # a kill switch for the NEC-5 / NEC-2 binary, tripped by a newer
        # request, the user's cancel, or the client going away.
        async with _solve_turn(req, session, "pattern", lane_gen) as token:
            async with cancel_on_disconnect(request, token):
                out = await run_in_threadpool(
                    _shed, _external_call, pat_backend.pattern, req, cancel=token
                )
    except (Superseded, momwire.SolveAborted):
        return {"available": False}
    # AK#1506: the deck and printout behind the pattern, parked under the
    # solve it belongs to for the Files view. PyNEC runs in-process: none.
    runs = out.pop("_engine_runs", None)
    if runs:
        key = _canonical_solve_key(req)
        _remember_pattern_io(key, runs)
        if _is_user_geometry(req):
            _USER_CACHE_KEYS["solve"].add(key)  # issue #1312: a refresh evicts it
        out["solve_id"] = key
    return out


def _norm_check(req: dict, cancel=None) -> dict:
    """Consistency check for the far-field normalisation, dwell-triggered.

    The live `directivity_norm` comes from the circuit side (η₀k²/8π·P_in);
    here we recompute the same gain norm from the FIELD side — the closed-form
    pattern integral (`_pattern_integral_norm`) × efficiency. The two agree
    exactly for a self-consistent solve, so the dB gap between them is the
    discretisation's power-balance error: NEC's "average gain" diagnostic.
    The norm is a single scalar multiplying the whole pattern, so the frontend
    overlays it as a pure radial dBi shift of the live trace.

    Reuses the settled solve (a cache hit on the dwell request, so no re-solve
    on the common path). Falls back to the fine-grid quadrature when the
    response carries a finite (non-PEC-sentinel) ground — the image identity
    behind the closed form is exact only for a perfect reflector.

    Also derives `radiated_fraction` = P_radiated/P_input, the honest third
    efficiency ledger (`far_field.radiated_fraction`, issue #339). No extra
    integral: gain-per-input-watt averaged over the sphere is exactly
    efficiency · directivity_norm / pattern_norm — the norm-check ratio with
    the structural efficiency folded back out of the field-side norm. Over a
    finite ground the shortfall from 1.0 is structural loss plus real ground
    absorption; over PEC/free space it collapses to ~structural efficiency
    (times the solver's self-consistency gap, <0.05 dB on converged designs).
    Over a faceted terrain the fraction is NOT an efficiency — see the
    method-tag comment below — and the frontend shows the raw Δ instead.
    """
    out = solve(dict(req), cancel=cancel)
    if "directivity_norm" not in out or out["directivity_norm"] <= 0:
        return {"available": False}
    ground_on = bool(out.get("ground", False))
    pec = _pec_ground(out)
    terrain_pec_norm = None
    if not ground_on or pec:
        pattern_norm = _pattern_integral_norm(out)
        method = "closed_form"
    else:
        ref = dict(out)
        # Size the reference grid off THIS design's adaptive pick (2x margin,
        # 45x90 floor — `_fine_norm_grid`'s contract), not the max-size grid:
        # passing the literal floor here used to force 90x180 on every
        # finite-ground check (~750 ms on a 6λ skyloop, ~8x the solve
        # itself). Measured: the adaptive grid already matches 90x180 to
        # <1e-4 dB on the calibration designs, so the doubled pick keeps a
        # genuine safety margin at a fraction of the cost.
        mid, _dr, _i = _moment_segments(out)
        nt_adapt, _ = _adaptive_norm_grid(
            float(out["k_meas_m_inv"]), mid.min(axis=0), mid.max(axis=0)
        )
        n_theta, n_phi = _fine_norm_grid(nt_adapt)
        _compute_directivity_norm(ref, n_theta=n_theta, n_phi=n_phi)
        pattern_norm = ref["directivity_norm"]
        # Over a faceted terrain the P_in-referenced ratio is NOT an
        # efficiency: the far field is composed per facet while the
        # impedance solve saw only the flat crest ground, so the pattern
        # integral has no obligation to match the input power (it can
        # exceed it — the frontend shows that gap as the "ledger Δ"). The
        # honest ground-loss ledger instead references the SAME facet
        # geometry with perfect-reflector media: identical image phases,
        # tilts and specular selection cancel in the ratio, leaving purely
        # the power the ground media absorb from the reflected wave.
        if out.get("ground_terrain"):
            pec_ref = dict(out)
            _compute_directivity_norm(
                pec_ref, n_theta=n_theta, n_phi=n_phi, terrain_pec=True
            )
            terrain_pec_norm = pec_ref["directivity_norm"]
            method = f"grid_terrain_{n_theta}x{n_phi}"
        else:
            method = f"grid_{n_theta}x{n_phi}"
    efficiency = float(out.get("radiation_efficiency", 1.0))
    if terrain_pec_norm is not None:
        # P_real/P_pec (norms are inverse powers; the folded-in structural
        # efficiency cancels in the ratio and is re-applied once).
        radiated = (
            efficiency * terrain_pec_norm / pattern_norm if pattern_norm > 0 else 0.0
        )
    else:
        radiated = (
            efficiency * out["directivity_norm"] / pattern_norm
            if pattern_norm > 0
            else 0.0
        )
    if ground_on and out.get("ground_model_applied") == "mininec":
        # The MININEC-type ground solves the currents (so P_in) over a perfect
        # ground and applies the soil to the pattern alone, so pattern power
        # over input power is no ledger: a near-ground wire whose PEC image
        # cancels it radiates more over soil than P_in accounts for (117 % on
        # UR0GT's 160/80/40 deck, AK#1955). Below 100 % the ratio means no
        # more. `pattern_norm` stays: the renormalised lobe is still the
        # pattern's own shape.
        radiated = None
        method = "no_ledger_mininec"
    return {
        "available": pattern_norm > 0,
        "directivity_norm": out["directivity_norm"],
        "pattern_norm": pattern_norm,
        "method": method,
        "radiation_efficiency": efficiency,
        "radiated_fraction": radiated,
    }


@app.post("/norm_check")
async def norm_check_endpoint(req: dict, request: Request):
    """Field-side vs circuit-side gain-norm consistency check for the
    far-field overlay (dwell-triggered). See `_norm_check`."""
    # The in-process NEC-2 bindings (PyNEC, OpenNEC) admit as PyNEC does.
    use_pynec = _external_backend(req) in (pynec_backend, opennec_backend)
    _refuse_or_withhold(_admit(req, kind="norm_check", use_pynec=use_pynec), req)
    session, lane_gen = _lane_key(req)
    try:
        # The common path is a cache hit on the settled live solve (the lane
        # runs the live turn first, so the cache is warm by our turn); the
        # miss path is a full solve, hence the turn + disconnect watcher.
        async with _solve_turn(req, session, "norm_check", lane_gen) as token:
            async with cancel_on_disconnect(request, token):
                return await run_in_threadpool(_shed, _norm_check, req, cancel=token)
    except (Superseded, momwire.SolveAborted):
        return {"available": False}
    except Exception as exc:  # noqa: BLE001 — the miss path is a full solve
        # An approved poor-match solve can fail honestly (e.g. the whip's
        # B-spline J tensor is a 3 GiB allocation): report it like every
        # other solve endpoint instead of a 500 (found in the #382
        # acceptance pass under ulimit -v).
        return {"available": False, "error": user_designs.format_solve_error(exc)}


# Why a network deck's download is refused over the hosted size cap.
DECK_SOLVE_REFUSAL = (
    "Writing this design's network into the deck measures the antenna with a "
    "momwire bs2 solve at the deck's frequency"
)


def _deck_write_solves(ex, req: dict) -> bool:
    """Whether writing ``req``'s deck runs a solve: a network on the
    reduction route, which the writers spell as a station deck and measure
    (`nec5_station.station_deck`). A design that does not build answers
    False and its writer reports why; hosted, a writer that meets a solve
    without the gate refuses it anyway (`require_gate`)."""
    cls = getattr(ex, "builder_cls", None)
    if cls is None:
        return False
    from antennaknobs.engines.nec5 import _network_needs_reducer

    from .adapter import _build_builder

    try:
        net = _build_builder(cls, req).build_network()
    except Exception:  # noqa: BLE001 — the writer builds it again and names the error
        return False
    return net is not None and _network_needs_reducer(net)


async def _gated_deck_write(req: dict, writer, request: Request | None = None):
    """``writer(req, cancel=token)`` under the gate every hosted solve takes:
    the cost model's admission (hosted, its size cap refuses by name), the
    session's lane and, for an opened deck or a block program, the deck slot
    and its solve budget (`_solve_turn`). The measuring solve carries the
    turn's CancelToken, so the budget's watchdog and a disconnect stop it
    mid-solve. Any caller that writes a network deck on the server goes
    through here (AK#2403)."""
    # The measurement is momwire bs2 whatever tab the user is on, so it is
    # admitted as that, not as the slot's engine.
    probe = {**req, "solver": "momwire", "momwire_model": "bs2"}
    adm = _admit(probe, kind="deck_export", use_pynec=False)
    if adm.verdict == "refuse":
        _count_refusal("cost_refused")
        raise HTTPException(
            status_code=413, detail=f"{DECK_SOLVE_REFUSAL}. {adm.reason}"
        )
    session, _gen = _lane_key(req)
    try:
        # No generation: a download is one click, not a knob's state, so a
        # later live solve does not supersede it.
        async with _solve_turn(req, session, "deck_export", None) as token:
            if request is None:
                return await run_in_threadpool(_shed, writer, req, cancel=token)
            async with cancel_on_disconnect(request, token):
                return await run_in_threadpool(_shed, writer, req, cancel=token)
    except (Superseded, momwire.SolveAborted) as exc:
        raise HTTPException(
            status_code=409, detail="the deck's measuring solve was stopped"
        ) from exc


@app.post("/export_nec")
async def export_nec_endpoint(req: dict, request: Request):
    """Render the current design as a downloadable .nec card deck.

    `dialect` picks the spelling: "nec2" (the default, so an old client that
    sends no field keeps the file it always got), "nec5", or "nec4" (NEC-4.2's
    dialect, AK#1803, for EZNEC Pro/4 and 4nec2 users). All are offered
    ALWAYS, whatever engines this machine has — neither writer needs one, and
    the person who most needs the file is the one without the engine here
    (decision 1 on issue #1389).

    Reuses the same builder construction as the live solve (params, variant,
    frequency, ground), so the deck matches the antenna on screen. 422 for a
    design the chosen dialect cannot express, with the reason as the detail,
    naming the construct and the dialect: a distributed or free-end port, a
    vertex port in NEC-2 / NEC-4.2, and buried, ground-contact and graded
    designs as NEC-2 (that sentence points at the NEC-5 and NEC-4 downloads).
    A network on the reduction route (a line, a virtual node, a two-port, a
    transformer, a tuner) is spelled in the deck at its one frequency, as TL /
    NT cards (AK#2403 stage 3). Writing it measures the antenna with one
    momwire bs2 solve, which takes the solve gate (`_gated_deck_write`):
    hosted, over the size cap it is a 413 by name. Writing a deck runs no
    NEC binary, so every dialect is served with none, on the hosted app too.
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    dialect = req.get("dialect") or "nec2"
    writers = _deck_writers(ex)
    if dialect not in writers:
        raise HTTPException(
            status_code=422,
            detail=f"unknown deck dialect {dialect!r}: nec2, nec4 or nec5",
        )
    writer = writers[dialect]
    if writer is None:
        raise HTTPException(
            status_code=422,
            detail=f"{dialect.upper()} export unavailable for this design.",
        )
    try:
        if await run_in_threadpool(_deck_write_solves, ex, req):
            deck = await _gated_deck_write(req, writer, request)
        else:
            deck = await run_in_threadpool(writer, req)
    except (NotImplementedError, ValueError) as e:
        # ValueError: request validation (bad freq / radius / n_per_wire) —
        # a clean 422 rather than a 500 (issue #347).
        raise HTTPException(status_code=422, detail=str(e)) from e
    suffix = _DECK_SUFFIX[dialect]
    filename = f"{ex.name.replace('.', '_')}{suffix}"
    return Response(
        content=deck,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/engine_io")
async def engine_io_endpoint(req: dict, request: Request):
    """The deck an external engine was given and the printout it returned, for
    the solve the client is showing (AK#1428, the Files view).

    ``solve_id`` names that solve. A solve through NEC-5 or NEC-2 leaves its
    runs in ``_ENGINE_IO_CACHE``, so the usual answer is a lookup and nothing
    runs. On a miss (evicted, a restarted server, or a solve answered from the
    solve cache after its runs aged out) the request body is solved again,
    uncached, on the session's lane, but ONLY when the body still describes
    that solve: its key is the solve_id. The deck is a function of the request
    alone, so that re-run hands the binary the deck the readout came from.

    A body that has moved on answers ``moved`` and runs nothing. In Live mode
    the old readout stays up while a new solve runs, so a Files request built
    in that window describes the NEW state; re-running it printed an N=30 deck
    beside an N=15 readout in the AK#1428 review.

    ``available: false`` when the resolved solver runs no binary: momwire,
    PyNEC, or an engine this machine cannot serve (which falls back to
    momwire). Nothing is shown that could be mistaken for what an engine ran.
    A re-run that fails still answers with its runs and the error, because a
    failed run's printout is usually where the reason is written.
    """
    body = {k: v for k, v in req.items() if k != "solve_id"}
    backend = _external_backend(body)
    solver = "momwire" if backend is None else _BACKEND_NAME[backend]
    if solver not in _ENGINE_IO_LABELS:
        return {"available": False, "solver": solver}
    key = _canonical_solve_key(body)
    asked = req.get("solve_id")
    wanted = asked if isinstance(asked, str) and asked else key
    entry = _ENGINE_IO_CACHE.get(wanted)
    # The pattern run, when the overlay asked for one, follows the solve's own.
    pattern_runs = list(_PATTERN_IO_CACHE.get(wanted, ()))
    if entry is not None:
        _ENGINE_IO_CACHE.move_to_end(wanted)
        return {
            "available": True,
            "solve_id": wanted,
            "rerun": False,
            **entry,
            "runs": list(entry["runs"]) + pattern_runs,
        }
    if wanted != key:
        # The solve on screen is no longer held, and the body no longer
        # describes it: a knob moved while its readout was still up. Running
        # the body, or serving the body's own entry, would print another
        # antenna's deck under this solve's name. Nothing runs; the newer
        # solve brings its own solve_id.
        return {"available": False, "solver": solver, "solve_id": wanted, "moved": True}
    session, lane_gen = _lane_key(body)
    try:
        # The re-run is a whole engine run; its token kills the binary when
        # the user cancels, a newer request overtakes it, or the Files view
        # goes away (AK#1712).
        async with _solve_turn(body, session, "engine_io", lane_gen) as token:
            async with cancel_on_disconnect(request, token):
                out = await run_in_threadpool(
                    _shed, _solve_uncached, body, cancel=token
                )
    except (Superseded, momwire.SolveAborted):
        return {"available": False, "solver": solver, "superseded": True}
    except Exception as exc:  # noqa: BLE001 — a failed run is an answer here; its printout is what the view is for
        return {
            "available": True,
            "solver": solver,
            "solve_id": key,
            "rerun": True,
            "label": _ENGINE_IO_LABELS[solver],
            "runs": list(getattr(exc, "engine_runs", None) or []),
            "error": user_designs.format_solve_error(exc),
        }
    runs = out.pop("_engine_runs", None) or []
    out.pop("_current_along", None)
    solver = str(out.get("solver", solver))
    _remember_engine_io(key, solver, runs)
    if _is_user_geometry(body):
        _USER_CACHE_KEYS["solve"].add(key)  # issue #1312: a refresh evicts it
    return {
        "available": True,
        "solver": solver,
        "solve_id": key,
        "rerun": True,
        "label": _ENGINE_IO_LABELS.get(solver, solver),
        "runs": list(runs) + pattern_runs,
    }


@app.post("/current_along")
async def current_along_endpoint(req: dict, request: Request):
    """The current along each design wire for the solve the client is showing
    (AK#2467, the Current along wire view): the solve request, plus the
    ``solve_id`` of the solve on screen.

    A momwire solve leaves the payload in ``_CURRENT_ALONG_CACHE`` under its
    solve_id, so the usual answer is a lookup and nothing is solved or filled.
    On a miss (evicted, a restarted server, a solve the cache answered after
    its payload aged out) the body is solved again, uncached, on the session's
    lane, but only while it still describes that solve; a body that has moved
    on answers ``moved`` and solves nothing, as /engine_io does, so another
    antenna's currents never land under this solve's name.

    Answers ``{"solve_id", "current_along"}``, the payload being the view's
    data or ``{"refused": why}``; ``{"superseded": true}`` when a newer request
    overtook the re-solve."""
    body = {k: v for k, v in req.items() if k != "solve_id"}
    key = _canonical_solve_key(body)
    asked = req.get("solve_id")
    wanted = asked if isinstance(asked, str) and asked else key

    def answer(solve_id: str, blob: bytes) -> Response:
        head = json.dumps({"solve_id": solve_id})[:-1].encode()
        return Response(
            content=head + b',"current_along":' + blob + b"}",
            media_type="application/json",
        )

    blob = _CURRENT_ALONG_CACHE.get(wanted)
    if blob is not None:
        _CURRENT_ALONG_CACHE.move_to_end(wanted)
        return answer(wanted, blob)
    if wanted != key:
        return {"solve_id": wanted, "moved": True}
    backend = _external_backend(body)
    if backend is not None:
        why = (
            f"{_BACKEND_NAME[backend]}: I(s) is read off a momwire basis at any "
            "arc length, and this engine has none"
        )
        return {"solve_id": key, "current_along": {"refused": why}}
    session, lane_gen = _lane_key(body)
    try:
        async with _solve_turn(body, session, "current_along", lane_gen) as token:
            async with cancel_on_disconnect(request, token):
                out = await run_in_threadpool(
                    _shed, _solve_uncached, body, cancel=token
                )
    except (Superseded, momwire.SolveAborted):
        return {"superseded": True}
    except Exception as exc:  # noqa: BLE001 — a failed re-solve is the view's refusal, as /engine_io answers one
        why = user_designs.format_solve_error(exc)
        return {"solve_id": key, "current_along": {"refused": why}}
    along = out.pop("_current_along", None)
    if along is None:
        return {
            "solve_id": key,
            "current_along": {"refused": "this solve read no currents"},
        }
    _remember_current_along(key, along)
    if _is_user_geometry(body):
        _USER_CACHE_KEYS["solve"].add(key)  # issue #1312: a refresh evicts it
    return answer(key, _CURRENT_ALONG_CACHE[key])


_SOURCE_LANGUAGE = {
    ".py": "python",
    ".nec": "nec",
    ".ssn": "ssn",
    ".maa": "maa",
}

# The deck dialects `/export_nec` writes, as a label spells each, and the
# suffix its download is saved under (distinct names, so the downloads never
# overwrite each other in a browser's download folder).
_DECK_WORDS = {"nec2": "NEC-2", "nec4": "NEC-4.2", "nec5": "NEC-5"}
# The gear menu's item for each ("Download NEC-4 .nec").
_DECK_MENU = {"nec2": "NEC-2", "nec4": "NEC-4", "nec5": "NEC-5"}
_DECK_SUFFIX = {"nec2": ".nec", "nec5": ".nec5.nec", "nec4": ".nec4.nec"}


def _deck_writers(ex) -> dict:
    """The adapter's deck writer for each `/export_nec` dialect (None where
    the design offers none)."""
    writers = {"nec2": ex.nec_export, "nec5": ex.nec5_export, "nec4": ex.nec4_export}
    return writers


def _file_settings_request(ex, geometry: str) -> dict:
    """A request at the design file's own settings: its frequency (the
    builder's default) and the ground it seeds the app with (AK#1432), no
    knob moved. What a deck written for the FILE, not for the screen, is
    written from."""
    req: dict = {"geometry": geometry}
    seed = ex.ground_seed
    if seed and seed != "free":
        req["ground"] = True
        req["ground_model"] = seed
        if ex.ground_medium:
            req["soil"] = dict(ex.ground_medium)
    return req


async def _ez_source(ex, geometry: str, name: str, request=None, session=None) -> dict:
    """Files › Source for an EZNEC ``.ez`` (AK#2403 stage 4): AK's export
    deck in the file's dialect, at the file's frequency and ground, labelled
    as AK's; or that writer's refusal, by name. The ``.ez`` is binary, and the
    importer's internal card text is not a deck (`EzImport.nec_text`), so
    neither is shown. The deck is the one the gear menu's download of that
    dialect writes for these settings: one writer per dialect.

    A network on the reduction route is measured with a solve, which takes
    the solve gate as the download does (`_gated_deck_write`, AK#2403 stage
    3). A gate refusal (over the hosted size cap, a stopped solve, a busy or
    over-budget deck slot) is this tab's ``available: false`` with the same
    reason prefix, never a 500."""
    cls = getattr(ex, "builder_cls", None)
    dialect = getattr(cls, "file_ez_dialect", None) or "nec2"
    reading = getattr(cls, "file_ez_reading", None)
    word = _DECK_WORDS[dialect]
    shown = Path(name).name
    why = (
        f"opened in the {word} reading"
        if reading is not None
        else "the file's engine setting"
    )
    writer = _deck_writers(ex)[dialect]
    req = _file_settings_request(ex, geometry)
    # The tab's session, so a measuring solve takes that session's lane.
    if session is not None:
        req["_session"] = session
    try:
        if writer is None:
            raise NotImplementedError(f"{word} export unavailable for this design.")
        if await run_in_threadpool(_deck_write_solves, ex, req):
            text = await _gated_deck_write(req, writer, request)
        else:
            text = await run_in_threadpool(writer, req)
    except (NotImplementedError, ValueError, HTTPException, _decks.DeckError) as e:
        detail = getattr(e, "detail", None) or getattr(e, "message", None) or e
        return {
            "available": False,
            "geometry": geometry,
            "dialect": dialect,
            "reason": f"AK's {word} deck for {shown} ({why}) cannot be written: "
            f"{detail}",
        }
    return {
        "available": True,
        "geometry": geometry,
        "filename": f"{Path(name).stem}{_DECK_SUFFIX[dialect]}",
        "language": "nec",
        "text": text,
        "dialect": dialect,
        "note": (
            f"AK's {word} deck for {shown} ({why}), at the file's frequency "
            f"and ground: what the gear menu's Download {_DECK_MENU[dialect]} "
            f".nec writes at these settings, meant to run as-is in a {word} "
            "engine. It is not EZNEC's own export; the .ez itself is binary."
        ),
    }


@app.post("/design_source")
async def design_source_endpoint(req: dict, request: Request = None):
    """The file the current design is built from, as text (AK#1428, the Files
    view's Source tab).

    A user design is the file in the designs folder that backs it: a ``.py``
    (a stub beside a deck included, since the stub is the design) or a bare
    ``.nec`` / ``.ssn``. A catalog design is its module's ``.py``, which ships
    in the public package. Resolved through the registry only, never from a
    path the client sends, and read, never executed. ``available: false`` for
    a registered design with no file behind it.

    An ``.ez`` is binary: its Source is AK's labelled export deck for it
    (`_ez_source`, AK#2403 stage 4), with a ``note`` saying what it is, or
    ``available: false`` with the writer's ``reason``.
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    if _decks.is_deck(geometry):
        # An opened deck is its text; there is no file behind it.
        held = _DECK_STORE.get(geometry)
        if held is None:
            return {"available": False, "geometry": geometry}
        name, text = held
        if Path(name).suffix.lower() == ".ez":
            return await _ez_source(ex, geometry, name, request, req.get("_session"))
        return {
            "available": True,
            "geometry": geometry,
            "filename": name,
            "language": _SOURCE_LANGUAGE.get(Path(name).suffix.lower(), "text"),
            "text": text,
        }
    path = None
    if _is_user_geometry({"geometry": geometry}):
        path = _resolve_user_design_path(geometry)
    elif ex.builder_cls is not None:
        try:
            found = inspect.getsourcefile(ex.builder_cls)
        except TypeError:  # a class with no module file behind it
            found = None
        path = Path(found) if found else None
    if path is None or not path.is_file():
        return {"available": False, "geometry": geometry}
    if path.suffix.lower() == ".ez":
        return await _ez_source(ex, geometry, path.name, request, req.get("_session"))
    from antennaknobs.file_designs import read_design_text

    text = await run_in_threadpool(read_design_text, path)
    return {
        "available": True,
        "geometry": geometry,
        "filename": path.name,
        "language": _SOURCE_LANGUAGE.get(path.suffix.lower(), "text"),
        "text": text,
    }


@app.post("/design_ssn")
async def design_ssn_endpoint(req: dict):
    """The current design as a SimNEC ``.ssn`` circuit (AK#1539, the Files
    view's SimNEC tab).

    The same file ``python -m antennaknobs.simnec_export`` writes, built from
    the request the way a solve is — knobs, variant, frequency and ground — so
    what goes to SimNEC is the antenna on screen. That matters most where
    there is no terminal to type the command in: the packaged workbench is the
    whole interface a Windows user has.

    No Generator sweep is armed. The Generator's frequency is the solve
    frequency, and the band the workbench sweeps is not part of a solve
    request; the CLI's ``--sweep`` is where that lives.

    ``available: false`` with a ``reason`` where the exporter refuses — a
    design whose physics SimNEC's differential-only cascade cannot carry — so
    the pane can say which construct is in the way, as the other tabs say why
    they are empty. That is a stated answer, not an error: a 422 here would
    read to the client as a request it got wrong.
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    if ex.ssn_export is None:
        return {
            "available": False,
            "geometry": geometry,
            "reason": "This design has no SimNEC export.",
        }
    try:
        text = await run_in_threadpool(ex.ssn_export, req)
    except NotImplementedError as e:
        # SsnUnsupported names the branch SimNEC cannot represent.
        return {"available": False, "geometry": geometry, "reason": str(e)}
    except ValueError as e:
        # Request validation (bad freq / radius / n_per_wire), and the ports
        # NEC-2 itself has no spelling for — same shape of answer.
        return {"available": False, "geometry": geometry, "reason": str(e)}
    except Exception as e:  # noqa: BLE001 — any other failure is still a stated answer
        # A 500 here leaves the Files pane on "Writing the SimNEC circuit…"
        # for good (AK#2196: PyNEC's below-ground RuntimeError did exactly
        # that). Whatever the exporter raised, the pane says it.
        return {
            "available": False,
            "geometry": geometry,
            "reason": f"The SimNEC circuit could not be written: {e}",
        }
    return {
        "available": True,
        "geometry": geometry,
        "filename": f"{ex.name.replace('.', '_')}.ssn",
        "language": "ssn",
        "text": text,
    }


@app.post("/schematic")
async def schematic_endpoint(req: dict):
    """Render the design's feed network as an SVG circuit schematic (#652).

    Same builder construction as the live solve, so component labels match
    the knobs on screen. No solve happens — this is build_network() plus a
    schemdraw render, cheap enough for the frontend to refetch per knob
    change. JSON (not a raw SVG response) so "this antenna has no feed
    circuit" is an answer rather than an error: the schematic view exists
    for every design and shows an empty state for the ~2/3 without a
    network.
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    if ex.schematic_svg is None:
        return {"available": False}
    try:
        svg = await run_in_threadpool(ex.schematic_svg, req)
    except ValueError as e:
        # Request validation (bad freq / radius) — 422 like every endpoint.
        raise HTTPException(status_code=422, detail=str(e)) from e
    except ImportError as e:
        # schemdraw missing: an install without the schematic extra. The
        # message names the pip command; surfacing it beats a 500.
        return {"available": False, "reason": str(e)}
    if svg is None:
        # build_network() returned None: a plain build_wires antenna.
        return {"available": False}
    return {"available": True, "svg": svg}


# Upload ceilings for the measured overlay (issue #595). A NanoVNA writes
# 101–1001 points (a few tens of kB); nanovna-saver's segmented sweeps reach a
# few thousand. The caps are generous multiples of that — they exist so a
# mis-picked file (a NEC deck, a CSV log, a binary) is refused by size before
# it is parsed, not to constrain real measurements.
_MEASURED_MAX_CHARS = 4_000_000
_MEASURED_MAX_POINTS = 100_000


@app.post("/measured")
async def measured_endpoint(req: dict):
    """Parse an uploaded one-port Touchstone into a measured overlay trace.

    The file is read *in the browser* and posted here as text: parsing happens
    server-side so there is exactly one Touchstone reader (issue #593's), not a
    second one transliterated into TypeScript that could disagree with the CLI
    about the same file.

    Returns the measurement as impedance versus frequency — the same shape the
    solve and ``/sweep`` responses carry — so the chart converts it to Γ at
    whatever reference the chart is showing, and a file calibrated at 75 Ω
    lands correctly on a 50 Ω chart with no special case.

    Nothing is stored: the trace lives in the client's state, so no
    user-uploaded file is retained server-side (this endpoint is also the one
    the hosted instance exposes to arbitrary visitors).
    """
    from antennaknobs.measured import parse_measured

    text = req.get("text") or ""
    name = str(req.get("name") or "measured.s1p")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="empty measurement file")
    if len(text) > _MEASURED_MAX_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"measurement file is too large "
            f"({len(text) // 1024} kB; limit {_MEASURED_MAX_CHARS // 1024} kB)",
        )
    label = Path(name).stem or "measured"
    try:
        trace = await run_in_threadpool(parse_measured, text, label=label)
    except ValueError as e:
        # Bad header, wrong port count, ragged records — the parser's messages
        # already name the problem; surface them verbatim as a 422.
        raise HTTPException(status_code=422, detail=str(e)) from e
    if trace.freqs.size > _MEASURED_MAX_POINTS:
        raise HTTPException(
            status_code=413,
            detail=f"measurement has {trace.freqs.size} points "
            f"(limit {_MEASURED_MAX_POINTS})",
        )
    z = trace.impedance
    return {
        "label": trace.label,
        "z0_file": trace.z0,
        "freqs_mhz": [float(f) for f in trace.freqs],
        "z_re": [float(v) for v in z.real],
        "z_im": [float(v) for v in z.imag],
    }


@app.post("/params_source")
async def params_source_endpoint(req: dict):
    """Serialise the current knob values to a paste-ready Python params block.

    Reuses the same variant + live-knob overlay as the solve path, so the
    emitted ``default_params`` (or ``<variant>_params``) block matches the
    antenna on screen. Knob-values-only by default; pass ``include_ui: true``
    for a wholesale block and ``wrap: "mappingproxy"`` to match catalog style.
    Returns ``{"available": False}`` for a design that can't be serialised.
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    if ex.params_source is None:
        return {"available": False}
    try:
        source = await run_in_threadpool(ex.params_source, req)
    except Exception as exc:  # noqa: BLE001 — a user design's params can be odd
        return {"geometry": geometry, "error": user_designs.format_solve_error(exc)}
    return {"geometry": geometry, "available": True, "source": source}


@app.post("/cuts")
def cuts_endpoint(req: dict):
    """Recompute the two polar-chart cuts at new cut angles (issue #547).

    Two request shapes:

    - ``{solve_id, az_elev_deg, elev_az_deg}`` (issue #551): ~100-byte fast
      path against the server-side cuts-source cache. 404 on an unknown id
      (restart, eviction) — the client then retries with the full body.
    - ``{solve, az_elev_deg, elev_az_deg}``: stateless backstop — the body
      carries the fields of a previously returned solve response under
      ``solve`` (wires + k_meas_m_inv + ground constants + directivity_norm
      — the client already holds all of them).

    Either shape may add ``az_angles_deg`` / ``elev_angles_deg`` (issue
    #744) to sample that cut at an explicit, possibly non-uniform, list of
    angles instead of the uniform circle; the response then echoes the
    parameterisation it used.

    Either shape may also set ``diffraction`` (issue #1373) to compose the
    diffracted field over a faceted terrain instead of the specular one. It is
    the SETTLED request — the app draws specular while a knob moves, because
    the diffracted field costs about a second per pattern — and over any other
    ground it is simply ignored, there being one field. The response always
    says which it composed.

    Returns the same ``cuts`` object the live solve attaches. Sync def →
    FastAPI threadpool, so a big-mesh cut (~100 ms at 4k segments) never
    blocks the event loop.
    """
    az_angles = req.get("az_angles_deg")
    elev_angles = req.get("elev_angles_deg")
    diffraction = bool(req.get("diffraction", False))
    solve_out = req.get("solve")
    if not isinstance(solve_out, dict):
        solve_id = req.get("solve_id")
        if not (isinstance(solve_id, str) and solve_id):
            raise HTTPException(status_code=400, detail="missing solve response body")
        try:
            cuts = _cuts_from_source(
                solve_id,
                float(req.get("az_elev_deg", 15.0)),
                float(req.get("elev_az_deg", 0.0)),
                az_angles_deg=az_angles,
                elev_angles_deg=elev_angles,
                diffraction=diffraction,
            )
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(status_code=400, detail=f"bad cuts request: {e}") from e
        if cuts is None:
            raise HTTPException(status_code=404, detail="unknown solve_id")
        return cuts
    try:
        cuts = _pattern_cuts(
            solve_out,
            float(req.get("az_elev_deg", 15.0)),
            float(req.get("elev_az_deg", 0.0)),
            az_angles_deg=az_angles,
            elev_angles_deg=elev_angles,
            diffraction=diffraction,
        )
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"bad cuts request: {e}") from e
    if cuts is None:
        raise HTTPException(
            status_code=400, detail="solve response cannot support cuts"
        )
    return cuts


@app.post("/pattern_metrics")
async def pattern_metrics_endpoint(req: dict, request: Request):
    """Scalar far-field metrics for the current antenna, for the compare table.

    Reuses the same builder and engine as the live solve, so the metrics
    match the lobe drawn on screen: momwire, or the request's card-deck
    engine (`_engine_metrics`, AK#1894). Returns ``{available, metrics}`` where
    metrics carries peak_gain_dbi / takeoff_deg / azimuth_deg /
    front_to_back_db / az_beamwidth_deg / el_beamwidth_deg / rdf_db (+ the
    freq).
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    if ex.far_field_metrics is None:
        return {"available": False}
    # A full solve on the request's engine (`_engine_metrics`, AK#1894, else
    # momwire); apply the hosted matrix-size cap here like every other
    # solve-forming route.
    external = _external_backend(req) is not None and ex.engine_metrics is not None
    try:
        _check_solve_size(req, use_pynec=external)
    except SolveTooLargeError as e:
        return {"geometry": geometry, "error": str(e)}
    # The generation is the CLIENT's call (AK#1712). The live design's row
    # sends `_gen`, so a knob drag supersedes it like any other batch — it was
    # gen-less once, and a pinned compare table then left one full momwire
    # fill per settled solve grinding after the design had moved on. A pinned
    # row describes a frozen snapshot and sends none: a knob drag must not
    # supersede it. Both serialize with everything else, stop when their
    # client goes away, and stop on the user's cancel (`LaneRegistry.cancel`).
    session, lane_gen = _lane_key(req)
    try:
        async with _solve_turn(req, session, "pattern_metrics", lane_gen) as token:
            async with cancel_on_disconnect(request, token):
                # Looked up INSIDE the turn: the live solve it pairs with runs
                # on this lane too, so it has finished (and filed) by now.
                solved = None if external else _solved_metrics_for(req)
                if external:
                    metrics = await run_in_threadpool(
                        _shed, _engine_metrics, ex, req, token
                    )
                elif solved is not None:
                    # The live solve's own state (AK#1727): no second fill.
                    token.raise_if_cancelled()
                    metrics = await run_in_threadpool(_shed, solved)
                else:
                    metrics = await run_in_threadpool(
                        _shed, ex.far_field_metrics, req, cancel=token
                    )
    except (Superseded, momwire.SolveAborted):
        return {"geometry": geometry, "available": False}
    except Exception as exc:  # noqa: BLE001 — a user design's build_wires can raise
        return {"geometry": geometry, "error": user_designs.format_solve_error(exc)}
    return {"geometry": geometry, "available": True, "metrics": metrics}


def _pattern_cell(req: dict, cancel=None) -> dict:
    """One pattern analysis cell (AK#1757 step 7): the live solve's response
    for this request, cuts attached at its ``az_elev_deg`` / ``elev_az_deg``
    (`solve`, the function ``/ws`` answers with, so the cut traces are the
    live chart's and the pattern pins' own and re-cut through ``/cuts`` the
    same way), plus ``metrics``: the compare table's, from ``/pattern_metrics``'
    two sources in its order, the solve's own state when a momwire solve just
    filed it (AK#1727: no second fill), else ``far_field_metrics``. None when
    the design has no metrics function, as the table then shows none."""
    out = solve(dict(req), cancel=cancel)
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    metrics = _engine_metrics(ex, req, cancel)
    if metrics is None and ex.far_field_metrics is not None:
        solved = _solved_metrics_for(req)
        metrics = (
            solved() if solved is not None else ex.far_field_metrics(req, cancel=cancel)
        )
    out["metrics"] = metrics
    return out


def _engine_metrics(ex, req: dict, cancel=None) -> dict | None:
    """A card-deck engine's pattern metrics for ``req`` (AK#1894), or None
    when the request resolves to momwire (`_external_backend`, so an
    unavailable engine falls back as its solve does) or the design has no
    `engine_metrics`. The CLI reads a cell's table off the engine that solved
    it (`metrics.source_for`); so does the workbench."""
    backend = _external_backend(req)
    if backend is None or ex.engine_metrics is None:
        return None
    return _external_call(ex.engine_metrics, req, _BACKEND_NAME[backend], cancel=cancel)


@app.post("/pattern_cell")
async def pattern_cell_endpoint(req: dict, request: Request):
    """One cell of a pattern analysis (AK#1757 step 7): its solve response
    and its pattern metrics, ``{available, solve, metrics}``, or
    ``{available: False, error}``.

    A new endpoint because neither existing one serves a chart of several
    designs: the live solve is the ``/ws`` socket's size-1, latest-wins
    mailbox, one design per session (the chart's cells would supersede one
    another and the live solve), and ``/pattern_metrics`` returns only the
    scalars. This is the same solve on the session's lane, as a batch turn
    of its own stream (``_stream``, one per chart cell, so the cells do not
    supersede one another), admitted as a sweep of one point is (the hosted
    size cap, the poor-match gate's 403 without ``_approved``)."""
    use_pynec = _external_backend(req) is not None
    _refuse_or_withhold(_admit(req, kind="converge", use_pynec=use_pynec), req)
    session, lane_gen = _lane_key(req)
    try:
        async with _solve_turn(
            req, session, _lane_kind(req, "pattern_cell"), lane_gen
        ) as token:
            async with cancel_on_disconnect(request, token):
                out = await run_in_threadpool(_shed, _pattern_cell, req, cancel=token)
    except (Superseded, momwire.SolveAborted):
        return {"available": False}
    except SolveTooLargeError as e:
        return {"available": False, "error": str(e)}
    except Exception as exc:  # noqa: BLE001 — a user design's build_wires can raise; the chart names the cell's error
        return {"available": False, "error": user_designs.format_solve_error(exc)}
    metrics = out.pop("metrics", None)
    return {"available": True, "solve": out, "metrics": metrics}


@app.post("/geometry")
async def geometry_endpoint(req: dict):
    """Fast geometry-only snapshot of the selected antenna: wire positions +
    feed marker, no MoM solve. The frontend fetches this the instant the user
    picks a new antenna so the shape renders immediately (large arrays take
    tens of seconds to solve); the live /ws solve then supplies currents,
    impedance, and far field. Geometry is solver-independent, so this always
    uses the momwire builder path regardless of the request's `solver`.
    """
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    if ex.momwire_geometry is None:
        return {"available": False}
    try:
        out = await run_in_threadpool(ex.momwire_geometry, req)
    except Exception as exc:  # noqa: BLE001 — a user design's build_wires can raise
        # Geometry builds lazily on selection now, so a broken user design
        # fails here rather than at load. Return the cause (200, not 500) so the
        # frontend can show it in the solve-error banner instead of a blank stage.
        return {"geometry": geometry, "error": user_designs.format_solve_error(exc)}
    out["solver"] = "momwire"
    return out


# ---------------------------------------------------------------------------
# Streamed /optimize (issue #773): one endpoint, two representations, chosen
# by Accept. `text/event-stream` reports the run per eval; anything else (and
# no Accept at all) gets today's single JSON object, unchanged. Validation,
# the hosted caps and the _shed dispatch are shared — the stream changes only
# how a run is *reported*, never what it computes.
# ---------------------------------------------------------------------------

_SSE_MEDIA_TYPE = "text/event-stream"

# Idle gap before the stream writes a comment frame. The write is what
# discovers a silently-vanished client (see _sse_progress_body), and it also
# keeps a proxy from reaping a connection that is merely thinking. Shorter
# than an eval on any mesh worth streaming, so a live run's own progress
# frames usually pre-empt it.
_SSE_KEEPALIVE_S = 5.0

# create_task alone leaves the loop holding a weak reference: a producer whose
# consumer has already been finalised would be collectable mid-run.
_OPT_STREAM_TASKS: set[asyncio.Task] = set()


def _sse_frame(kind: str, data: dict) -> str:
    """One SSE frame, contract C2's wire form.

    The trailing BLANK LINE is load-bearing: an SSE parser emits on "\\n\\n",
    so a terminal frame written without it sits in the client's buffer and is
    never delivered. `default=str` is a fuse, not a converter — every payload
    this endpoint builds is already plain floats/ints/strings, and a stream
    must not die mid-flight over one odd value in a user design's metrics.
    """
    return f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"


def _sse_response(gen) -> StreamingResponse:
    return StreamingResponse(
        gen,
        media_type=_SSE_MEDIA_TYPE,
        # no-store: progress is never replayable. X-Accel-Buffering: a
        # buffering reverse proxy would hold every frame until the run ended,
        # which is precisely what streaming exists to avoid.
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _sse_terminal_only(kind: str, data: dict) -> StreamingResponse:
    """A stream that is nothing but its one terminal event — the SSE form of a
    request rejected before any work started."""

    async def gen():
        yield _sse_frame(kind, data)

    return _sse_response(gen())


async def _next_event(events):
    """`anext` with exhaustion as a value, so the wait below can hold the
    pending pull in a Future without StopAsyncIteration crossing it."""
    try:
        return await events.__anext__()
    except StopAsyncIteration:
        return None


async def _sse_progress_body(
    request: Request, stream: ProgressStream, drive, cancel=None
) -> AsyncIterator[str]:
    """Frame `stream`'s events as SSE for as long as the client is there.

    Starts `drive` (the producer, an argument-free coroutine function) when
    the body starts, and closes the stream on the way out however the body
    ends — terminal event, disconnect, cancellation. Closing is what stops the
    run: the producer's next publish() raises, unwinding the optimiser at its
    next eval instead of computing solves nobody will read.

    The idle tick is not decoration. This loop parks awaiting the next event
    for as long as one MoM solve takes, and Starlette only finalises a
    streaming body at its next send — so without a probe, a browser closed at
    eval 3 would keep burning solves until eval 4 landed. The tick both polls
    the receive channel and writes a comment, so either half alone catches it.

    ``cancel`` (a CancelToken the producer's solves carry) is tripped on the
    same way out, so the eval IN FLIGHT stops at its next solver checkpoint
    too, instead of finishing a minutes-long fill first (AK#1712).
    """
    task = asyncio.create_task(drive())
    _OPT_STREAM_TASKS.add(task)
    task.add_done_callback(_OPT_STREAM_TASKS.discard)
    events = stream.events().__aiter__()
    pending = None
    try:
        while True:
            if pending is None:
                # Carried across ticks rather than re-issued per tick:
                # cancelling an __anext__ tears the iterator's generator down,
                # so the pull must never be the thing that times out.
                pending = asyncio.ensure_future(_next_event(events))
            done, _ = await asyncio.wait({pending}, timeout=_SSE_KEEPALIVE_S)
            if not done:
                if await request.is_disconnected():
                    return
                yield ": keepalive\n\n"
                continue
            event = pending.result()
            pending = None
            if event is None:
                return  # closed without a terminal event: the consumer left
            yield _sse_frame(event.kind, event.data)
    finally:
        if pending is not None:
            pending.cancel()
        stream.close()
        if cancel is not None:
            cancel.cancel()


def _seed_knob_groups(base: dict, names: list[str], ex, *, flat: bool = False) -> None:
    """Give every dotted knob name's group a home on ``base`` (AK#1901): a
    group the request does not carry is copied from the design's variant as
    plain JSON-shaped lists and dicts, the shape a client sends it in.

    ``flat`` (a multi-band run) also seeds a flat knob the request leaves out
    with the variant's value, so the run starts where the design is rather
    than mid-range. The single-band path keeps its mid-range start for such a
    request, exactly as before."""
    heads = {n.split(".", 1)[0] for n in names if "." in n}
    if flat:
        heads |= {n for n in names if n and "." not in n}
    heads = {h for h in heads if h not in base}
    cls = getattr(ex, "builder_cls", None)
    if not heads or cls is None:
        return
    from ..builder import resolve_variant_params

    vp = resolve_variant_params(cls, base.get("variant"))

    def plain(v):
        if isinstance(v, (list, tuple)):
            return [plain(x) for x in v]
        if hasattr(v, "items"):
            return {k: plain(x) for k, x in v.items()}
        return v

    for h in heads:
        if h in vp and h != "ui_params":
            base[h] = plain(vp[h])


class _LaneSplit:
    """A `knob_split.PortYCache` whose every call is a turn on the session's
    lane, as the joint strategy's evaluations are: a split run computes beside
    nothing of the session's, and Cancel stops it at its next call."""

    def __init__(self, split, turn):
        self._split = split
        self._turn = turn

    def sweep(self, *args, **kwargs):
        with self._turn() as token:
            return self._split.sweep(*args, cancel=token, **kwargs)

    def classify(self, *args):
        with self._turn():
            return self._split.classify(*args)

    def gradient(self, *args):
        with self._turn():
            return self._split.gradient(*args)

    def key_at(self, req):
        with self._turn():
            return self._split.key_at(req)

    def holds(self, req, freqs):
        with self._turn():
            return self._split.holds(req, freqs)


def _optimizer_evals(ex, backend, req: dict, session, kind: str, token) -> tuple:
    """The optimizer's ``(solve_fn, sweep_fn)`` on ``req``'s own engine
    (``backend``, None for momwire): what /optimize and /tune evaluate with,
    each eval a turn of ``kind`` on the session's lane. Called on the event
    loop; the two functions run on a worker thread."""
    loop = asyncio.get_running_loop()

    def _eval_solve(r: dict) -> dict:
        with _turn_from_thread(loop, req, session, kind, token) as turn:
            if backend is None:
                return ex.momwire_solve(r, cancel=turn)
            # Start gate + subprocess kill switch under the turn's token, as
            # for a live external solve (AK#1712).
            out = _external_call(backend.solve, r, cancel=turn)
        # An eval's deck/printout are not a Files-view answer: nothing keys
        # them, and holding one per eval would grow with the run.
        out.pop("_engine_runs", None)
        return out

    def _eval_bands(r: dict, freqs: list[float]) -> dict:
        """One multi-band eval (AK#1901): one build solved at every band.
        momwire: the example's one-build sweep. An external engine solves
        each band as its own frequency sweep does, one run per frequency."""
        from .optimize_bands import bands_from_solves

        with _turn_from_thread(loop, req, session, kind, token) as turn:
            if backend is None:
                fn = getattr(ex, "momwire_bands", None)
                if fn is not None:
                    return fn(r, freqs, cancel=turn)
                outs = [
                    ex.momwire_solve({**r, "measurement_freq_mhz": f}, cancel=turn)
                    for f in freqs
                ]
            else:
                outs = [
                    _external_call(
                        backend.solve, {**r, "measurement_freq_mhz": f}, cancel=turn
                    )
                    for f in freqs
                ]
        for o in outs:
            o.pop("_engine_runs", None)
        return bands_from_solves(outs)

    return _eval_solve, _eval_bands


def _tune_setup(req: dict, tune_data) -> tuple:
    """A cell's ``(tune, free, start)`` on the design ``req`` names, or a 422
    naming why not (AK#2115). As `_held_setup`, for the same reasons: the
    `an.Hold` comes as the data ``/analyses`` served and is resolved on this
    curve's own design, its start the design's defaults (its variant's) and
    never the tab's live value of a knob it tunes."""
    from antennaknobs import analyses as an
    from antennaknobs import hold as hd

    from .analyses_offer import builder_for

    try:
        t = an.from_data(tune_data)
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=422, detail=f"tune: {e}") from None
    if not isinstance(t, an.Hold):
        raise HTTPException(status_code=422, detail="tune is an an.Hold, as data")
    geometry = req.get("geometry", next(iter(EXAMPLES)))
    cls = getattr(example_for(geometry), "builder_cls", None)
    if cls is None:
        raise HTTPException(
            status_code=422, detail=f"{geometry!r} has no knobs to tune"
        )
    sub = {"geometry": geometry}
    if req.get("variant") is not None:
        sub["variant"] = req["variant"]
    try:
        why = hd.analysis_refusal(an.patterns(tune=t))
        if why:
            raise hd.HoldRefused(why)
        free = hd.tune_free_of(t, builder_for(cls, req))
        start = hd.tune_start_of(t, builder_for(cls, sub), free)
    except hd.HoldRefused as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return t, free, start


@app.post("/tune")
async def tune_endpoint(req: dict, request: Request):
    """One analysis curve tuned once, before its sweep or pattern runs
    (AK#2115, ``Analysis(tune=an.Hold(...))``).

    The request is the curve's own solve request plus ``tune``, the `an.Hold`
    as ``/analyses`` served it (``workbench.tune.spec``). The run is
    `antennaknobs.hold.tune_cell`, the CLI's, with /optimize's evaluations on
    the request's own engine, from the design's defaults for the tuned knobs
    and the request's values for every other.

    Answers ``{available: true, tuned, set, at_bound, notes, z_re, z_im,
    worst_swr, bands, method, n_solves, solver}``: ``tuned`` the knobs by
    name, ``set`` the request fields that carry them (a group knob whole), to
    lay over the curve's request. A curve the optimizer did not converge on is
    ``{available: false, error}`` with the optimizer's reason and no values,
    so there is nothing to draw it at; ``{available: false}`` alone is a run
    cancelled. The user's Cancel and a client gone away stop it at the next
    checkpoint. A newer knob generation does not, as for /optimize: a curve
    that follows no live knob would be dropped by every one. The page aborts
    the ones whose own inputs moved."""
    from antennaknobs import hold as hd

    from .optimize import DegenerateObjective
    from .optimize_bands import BandsRefused

    base = {k: v for k, v in req.items() if k != "tune"}
    t, free, start = _tune_setup(base, req.get("tune"))
    backend = _external_backend(base)
    use_pynec = backend is not None
    _refuse_or_withhold(_admit(base, kind="converge", use_pynec=use_pynec), base)
    try:
        _check_solve_size(base, use_pynec=use_pynec)
    except SolveTooLargeError as e:
        return {"available": False, "error": str(e)}
    ex = example_for(base.get("geometry", next(iter(EXAMPLES))))
    _seed_knob_groups(base, [f["name"] for f in free], ex, flat=True)
    token = momwire.CancelToken()
    session, _ = _lane_key(base)
    solve_eval, bands_eval = _optimizer_evals(ex, backend, base, session, "tune", token)

    def solve_fn(r: dict) -> dict:
        out = solve_eval(r)
        feeds = out.get("feeds")
        if feeds and len(feeds) > 1:
            raise hd.HoldRefused(
                f"this design drives {len(feeds)} feeds: a tune drives one "
                "feed's Z to its target (tune swr across bands=, each naming "
                "its feed)"
            )
        return out if t.z0 is None else {**out, "z0_ohms": t.z0}

    def sweep_fn(r: dict, freqs: list[float]) -> dict:
        out = bands_eval(r, freqs)
        return out if t.z0 is None else {**out, "z0_ohms": t.z0}

    def work():
        return hd.tune_cell(
            t,
            free,
            start,
            solve_fn=solve_fn,
            sweep_fn=sweep_fn,
            base=base,
            max_evals=_MAX_OPT_EVALS if _HOSTED else None,
            time_budget_s=float(_MAX_OPT_SECONDS) if _HOSTED else None,
        )

    try:
        async with cancel_on_disconnect(request, token):
            r = await run_in_threadpool(_shed, work)
    except (momwire.SolveAborted, Superseded):
        return {"available": False}
    except (hd.HoldRefused, DegenerateObjective, BandsRefused) as e:
        return {"available": False, "error": f"not tuned: {e}"}
    except Exception as e:  # noqa: BLE001 — an engine refusing a candidate, or a user design's build error, refuses the curve by name
        return {
            "available": False,
            "error": f"not tuned: {user_designs.format_solve_error(e)}",
        }
    if r.refused is not None:
        return {"available": False, "error": f"not tuned: {r.refused}"}
    return {
        "available": True,
        "tuned": r.params,
        "set": _tuned_fields(base, r.params),
        "at_bound": list(r.at_bound),
        "notes": hd.tuned_notes(r),
        "z_re": r.z.real if math.isfinite(r.z.real) else None,
        "z_im": r.z.imag if math.isfinite(r.z.imag) else None,
        "worst_swr": r.worst_swr,
        "bands": [{"freq_mhz": b["freq_mhz"], "swr": b["swr"]} for b in r.bands],
        "method": r.method,
        "n_solves": r.n_solves,
        "solver": _BACKEND_NAME[backend] if backend is not None else "momwire",
    }


def _tuned_fields(base: dict, params: dict) -> dict:
    """The top-level request fields that carry ``params`` over ``base``: each
    flat knob, and a group leaf's whole group with the leaf set."""
    from .optimize import _with_knob

    r = dict(base)
    for k, v in params.items():
        _with_knob(r, k, v)
    return {h: r[h] for h in dict.fromkeys(k.split(".", 1)[0] for k in params)}


@app.post("/optimize")
async def optimize_endpoint(req: dict, request: Request):
    """Tune a chosen subset of knobs to optimise an electrical objective.

    The request is a normal solve request plus an `optimize` block:
        optimize = {
          "free": [{"name", "min", "max"}, ...],   # which knobs + their bounds
          "objective": "swr" | "resonance" | "match_z0",
          "max_evals": <int, optional>,
          "bands": [{"freq", "objective", "feed", "z0", "knobs"}, ...],
          "mode": "minimax" | "root" | "sequential",            # with bands
          "tol": <ohm, root/sequential verdict, default 0.5>,   # with bands
          "mean_weight": <0..1, minimax's w, default 0.5>,     # with bands
          "objective_form": "balanced" | "softmax" | "clipped_sum",  # bands
          "target": <a band value's "good enough" floor, optional>,  # bands
          "p_norm": <softmax's p, default 8>,                  # with bands
          "strategy": "joint" | "split", default joint,        # with bands
        }
    Returns the best params found + before/after metrics. The objective is
    evaluated at the request's measurement frequency with no far field, so a
    run is a handful of impedance solves rather than a far-field sweep.

    With ``bands`` (AK#1901) the run is multi-frequency instead
    (`optimize_bands`): each eval is ONE build of the design solved at every
    band's frequency, ``objective`` is not read (each band carries its own),
    and progress frames carry every band's Z and SWR. A ``free`` name may be
    a dotted group leaf (``bands.0.length``) on either path.

    **The run optimises on the request's own engine** (AK#1741): a slot on
    NEC-5, NEC-2 or PyNEC evaluates each point through that engine's solve,
    exactly as the drag tracker already did, and a momwire slot through
    ``momwire_solve`` with its own model. It used to be momwire (B-spline, the
    model default) whatever the slot said, so a NEC-5 slot was handed
    B-spline's resonance and then re-solved on NEC-5 there — ~2.4 ohm of jX
    short on AC6LA's inverted V. The response's ``solver`` names the engine
    the objective was measured on.

    ``strategy`` "split" (AK#2280) solves the knobs that only change the
    network on the kept antenna (`knob_split`), inside a search of the rest;
    the answer then names each knob's kind. Without ``bands`` it is refused.

    With `Accept: text/event-stream` the same run is streamed instead: one
    `progress` event per eval, then exactly one terminal `result` (that same
    JSON object) or `error`. Every other Accept keeps the single-response form.
    """
    from .optimize import OBJECTIVES, DegenerateObjective, optimize as _optimize
    from .optimize_bands import BandsRefused as _BandsRefused

    wants_sse = _SSE_MEDIA_TYPE in (request.headers.get("accept") or "")

    def _reject(payload: dict):
        """One rejection, rendered either way: the JSON path returns exactly
        the payload it always did, the stream turns it into its one terminal
        event. Neither ever emits progress — nothing ran."""
        if not wants_sse:
            return payload
        return _sse_terminal_only("error", {"detail": payload["error"]})

    opt = req.get("optimize") or {}
    free = opt.get("free") or []
    if not free:
        return _reject({"error": "select at least one knob to vary"})
    objective = opt.get("objective", "swr")
    if objective not in OBJECTIVES:
        return _reject({"error": f"unknown objective {objective!r}"})
    # #1176: surrogate seeding, off unless the client asks. Off by default
    # because it is measured neutral-to-negative from a TUNED start and only
    # decisive from a poor one — see the numbers on the issue.
    seed_surrogate = bool(opt.get("seed_surrogate", False))
    max_evals = opt.get("max_evals")
    if max_evals is not None:
        try:
            max_evals = int(max_evals)
        except (TypeError, ValueError):
            return _reject(
                {"error": f"max_evals must be an integer (got {max_evals!r})"}
            )
        if max_evals <= 0:
            max_evals = None
        elif _HOSTED:
            # Hard ceiling regardless of the client value: every eval is a
            # full MoM solve that skips the solve cache, so an unbounded
            # budget is a sustained-CPU lever (issue #346).
            max_evals = min(max_evals, _MAX_OPT_EVALS)

    # AK#1735: the reference a swr / match_z0 run measures against. Checked
    # here so a bad one is refused before any eval, in the same shape as the
    # other refusals; every eval's solve then echoes it as `z0_ohms`.
    if req.get("z0_ohms") is not None:
        from .adapter import request_z0

        try:
            request_z0(req, 50.0)
        except ValueError as exc:
            return _reject({"error": str(exc)})

    geometry = req.get("geometry", next(iter(EXAMPLES)))
    ex = example_for(geometry)
    base = {k: v for k, v in req.items() if k != "optimize"}
    # The slot's engine, resolved once for the whole run (AK#1741). Same
    # resolution as a live solve: a requested-but-unavailable engine falls
    # back to momwire, and the result says which one ran.
    backend = _external_backend(base)
    solver_name = _BACKEND_NAME[backend] if backend is not None else "momwire"
    # Every optimizer eval is a full solve of the base geometry (the free
    # knobs never change n_per_wire), so one hosted size check on the base
    # request covers the whole run.
    try:
        _check_solve_size(base, use_pynec=backend is not None)
    except SolveTooLargeError as e:
        return _reject({"geometry": geometry, "error": str(e)})

    bands_spec = opt.get("bands")
    bands = None
    strategy = opt.get("strategy") or "joint"
    if strategy != "joint" and bands_spec is None:
        return _reject({"error": "strategy is a multi-band option; give bands"})
    if bands_spec is not None:
        from .adapter import fixed_frequency_advisories
        from .optimize_bands import (
            DEFAULT_MEAN_WEIGHT,
            MODES,
            BandsRefused,
            parse_bands,
        )

        try:
            bands = parse_bands(bands_spec)
        except BandsRefused as exc:
            return _reject({"error": str(exc)})
        mode = opt.get("mode", "minimax")
        if mode not in MODES:
            return _reject({"error": f"unknown mode {mode!r}"})
        tol = opt.get("tol", 0.5)
        try:
            tol = float(tol)
            if not (math.isfinite(tol) and tol > 0):
                raise ValueError
        except (TypeError, ValueError):
            return _reject({"error": f"tol must be a positive number (got {tol!r})"})
        mean_weight = opt.get("mean_weight", DEFAULT_MEAN_WEIGHT)
        try:
            mean_weight = float(mean_weight)
            if not 0.0 <= mean_weight <= 1.0:
                raise ValueError
        except (TypeError, ValueError):
            return _reject(
                {"error": f"mean_weight must be within 0..1 (got {mean_weight!r})"}
            )
        # AK#1681's fixed-frequency NT cards: a deck whose reactive cards hold
        # at one frequency is not modelled at the others, and an optimizer
        # tuning against that model would tune a wrong answer silently.
        fixed = fixed_frequency_advisories(
            getattr(ex, "builder_cls", None), [b.freq_mhz for b in bands]
        )
        if fixed:
            return _reject(
                {
                    "error": "these bands cannot be solved on this design: "
                    + fixed[0]["text"]
                }
            )

    # A leaf the design no longer has is refused with what to use instead.
    cls = getattr(ex, "builder_cls", None)
    for name in [f.get("name") for f in free] + [
        k for b in (bands or []) for k in b.knobs
    ]:
        if (why := param_groups.refusal(cls, name)) is not None:
            return _reject({"error": why})
    # A dotted free knob (`bands.0.length`, AK#1901) is a group leaf. The
    # client sends its groups whole, but one it left out is seeded from the
    # design's variant so the leaf has a group to land in.
    _seed_knob_groups(
        base,
        [f.get("name", "") for f in free] + [k for b in (bands or []) for k in b.knobs],
        ex,
        flat=bands is not None,
    )
    if bands is not None:
        from .optimize import _get_knob

        # A knob the design does not have would be written onto the request
        # and never read: every band would sit still and the run would
        # report the start. Refused by name instead (the single-band path
        # keeps its old behaviour).
        unknown = [
            f.get("name")
            for f in free
            if _get_knob(base, str(f.get("name", ""))) is None
        ]
        if unknown:
            return _reject(
                {
                    "error": f"unknown knob{'s' if len(unknown) > 1 else ''} "
                    f"{', '.join(map(repr, unknown))}: not a param of this design"
                }
            )

    # The run's own token (AK#1712). The client going away trips it — the SSE
    # body on its way out, the watcher on the plain-JSON path — and each
    # eval's lane turn links it into the turn's token, so a stopped run
    # abandons the eval in flight too.
    token = momwire.CancelToken()
    # Each eval takes a turn on the session's lane (`_turn_from_thread`), so
    # an optimize run never computes beside the session's live solve, its
    # sweeps, or a second optimize run: two runs interleave eval by eval.
    session, _ = _lane_key(req)

    _eval_solve, _eval_bands = _optimizer_evals(
        ex, backend, req, session, "optimize", token
    )

    def _run(on_progress):
        # THE dispatch, shared by both representations so _shed can never be
        # on one path and not the other: it formats the error while the
        # traceback exists and drops the frame chain before the exception
        # crosses the thread boundary (issue #382's multi-GiB retention).
        if bands is not None:
            from .optimize_bands import optimize_bands

            split = {}
            if strategy != "joint":
                make = None if backend is not None else ex.momwire_split
                split = {
                    "strategy": strategy,
                    "split": None
                    if make is None
                    else _LaneSplit(
                        make(),
                        functools.partial(
                            _turn_from_thread,
                            asyncio.get_running_loop(),
                            req,
                            session,
                            "optimize",
                            token,
                        ),
                    ),
                }
            return run_in_threadpool(
                _shed,
                optimize_bands,
                base,
                free,
                bands,
                sweep_fn=_eval_bands,
                mode=mode,
                max_evals=max_evals,
                tol=tol,
                mean_weight=mean_weight,
                on_progress=on_progress,
                time_budget_s=float(_MAX_OPT_SECONDS) if _HOSTED else None,
                # AK#2275: refused by name in optimize_bands when malformed.
                **{
                    k: opt[k]
                    for k in ("objective_form", "target", "p_norm")
                    if opt.get(k) is not None
                },
                **split,
            )
        return run_in_threadpool(
            _shed,
            _optimize,
            base,
            free,
            objective,
            solve_fn=_eval_solve,
            max_evals=max_evals,
            seed_surrogate=seed_surrogate,
            on_progress=on_progress,
        )

    if not wants_sse:
        try:
            async with cancel_on_disconnect(request, token):
                result = await _run(None)
        except (momwire.SolveAborted, Superseded):
            return {"geometry": geometry, "error": "cancelled"}
        except (DegenerateObjective, _BandsRefused) as exc:
            # AK#1664: refused by name, in the user's words, not as a traceback.
            return {"geometry": geometry, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 — a user design's build_wires can raise
            return {"geometry": geometry, "error": user_designs.format_solve_error(exc)}
        _count_optimize_stop(result)
        result["geometry"] = geometry
        result["solver"] = solver_name
        return result

    stream = ProgressStream()

    async def _drive() -> None:
        try:
            # sealed() is the guarantee that the consumer can never be left
            # awaiting a producer that already died: a body that returns or
            # raises without a terminal event gets one anyway.
            with stream.sealed():
                try:
                    result = await _run(stream.publish)
                except ProgressStreamClosed:
                    # The consumer left and publish() aborted the run. Not an
                    # error — and not reportable, there is nobody to report to.
                    raise
                except (DegenerateObjective, _BandsRefused) as exc:
                    stream.fail(str(exc))
                    return
                except (momwire.SolveAborted, Superseded):
                    # The user's Cancel reached an eval's lane turn.
                    stream.fail("cancelled")
                    return
                except Exception as exc:  # noqa: BLE001 — user design build_wires
                    stream.fail(user_designs.format_solve_error(exc))
                    return
                _count_optimize_stop(result)
                result["geometry"] = geometry
                result["solver"] = solver_name
                stream.finish(result)
        except ProgressStreamClosed:
            pass

    return _sse_response(_sse_progress_body(request, stream, _drive, cancel=token))


@app.get("/healthz")
def healthz():
    return {"ok": True}


# Crash reports from visitors' browsers (AK#1851): one scrubbed log line each,
# hosted only. See web/hosting.py for exactly what the line carries.
_CLIENT_ERRORS = _hosting.ClientErrorSink()


@app.post("/client-error")
async def client_error_endpoint(request: Request):
    """Log a browser crash report as one ``client-error:`` line: its message,
    React component stack and app version, bounded and with any URL query
    cut out. 404 on a local workbench, which reports nowhere; 413 over the
    size cap, 429 over the per-client or fleet-wide rate; else 204."""
    if not _HOSTED:
        raise HTTPException(status_code=404)
    body = await request.body()
    if len(body) > _hosting.BODY_MAX:
        return Response(status_code=413)
    try:
        payload = json.loads(body)
    except ValueError:
        return Response(status_code=400)
    ip = _decks.client_ip(
        {k.lower(): v for k, v in request.headers.items()},
        request.client.host if request.client else None,
    )
    if not _CLIENT_ERRORS.report(payload, ip):
        return Response(status_code=429)
    return Response(status_code=204)


def _sweep_policy_json(p) -> dict:
    return {
        "anchor": p.anchor,
        "lo_factor": p.lo_factor,
        "hi_factor": p.hi_factor,
        "band_locked": p.band_locked,
    }


def _serialize_schema_item(item) -> dict:
    # Discriminate by attribute: ParamGroupSpec has `params`, ParamSpec
    # doesn't. Recurses so groups-in-groups serialize cleanly (the
    # frontend only renders one level today but the wire format is
    # already general).
    if hasattr(item, "params"):
        return {
            "kind": "group",
            "name": item.name,
            "label_template": item.label_template,
            "repeat_count": item.repeat_count,
            "max_repeats": item.max_repeats,
            "params": [_serialize_schema_item(p) for p in item.params],
            "default_overrides": list(item.default_overrides),
            "slot": list(item.slot),
            "retired": dict(item.retired),
        }
    return {
        "name": item.name,
        "label": item.label,
        "default": item.default,
        "kind": item.kind,
        "min": item.min,
        "max": item.max,
        "step": item.step,
        "precision": item.precision,
        "unit": item.unit,
        "visible_when": item.visible_when,
        "enum_options": (
            list(item.enum_options) if item.enum_options is not None else None
        ),
        "range_from_enum_option": item.range_from_enum_option,
        "on_change_set": item.on_change_set,
        "linked_to_design_freq": item.linked_to_design_freq,
        "layout": item.layout,
        "description": item.description,
        "auto_range": item.auto_range,
        "role": item.role,
        "sweep": item.sweep,
        "whole_numbers": item.whole_numbers,
    }


def _example_entry(name: str, ex) -> dict:
    """One design's /examples record: what the frontend's catalog holds per
    design. Shared by /examples and POST /deck (opened decks), so an opened
    deck is described exactly as a catalog design is."""
    from .adapter import design_backend_coverage

    return {
        "name": ex.name,
        "label": ex.label,
        # A user design the block builder saved and nobody has edited since:
        # the picker tags it "blocks" and opens it in Design with blocks
        # (Steve, 2026-11-29, Q3). Only such a file loads as a blocks
        # builder (user_designs.load_user_file).
        "blocks": getattr(getattr(ex, "builder_cls", None), "block_program", None)
        is not None,
        "multi_feed": ex.multi_feed,
        "param_schema": [_serialize_schema_item(p) for p in ex.param_schema],
        "result_schema": [
            (
                {
                    "kind": "group",
                    "name": r.name,
                    "label_template": r.label_template,
                    "fields": [
                        {
                            "field": f.field,
                            "label": f.label,
                            "precision": f.precision,
                            "unit": f.unit,
                        }
                        for f in r.fields
                    ],
                }
                if hasattr(r, "fields")
                else {
                    "field": r.field,
                    "label": r.label,
                    "precision": r.precision,
                    "unit": r.unit,
                }
            )
            for r in ex.result_schema
        ],
        "bands": [
            {
                "key": b.key,
                "label": b.label,
                "freq_mhz": b.freq_mhz,
                "min_mhz": b.min_mhz,
                "max_mhz": b.max_mhz,
            }
            for b in ex.bands
        ],
        "meas_freq_range_mhz": (
            list(ex.meas_freq_range_mhz) if ex.meas_freq_range_mhz is not None else None
        ),
        "default_view": ex.default_view,
        "default_freq": ex.default_freq,
        "default_design_freq": ex.default_design_freq,
        "default_backend": ex.default_backend,
        "requires_backends": (
            list(ex.requires_backends) if ex.requires_backends is not None else None
        ),
        "backend_restriction": ex.backend_restriction,
        # Which backends refuse THIS design and momwire's own sentence
        # for each (#1286). Rides here rather than in a per-design
        # endpoint because the whole catalog costs 0.06 s cold and
        # nothing warm, and because the mark belongs on the LIST — the
        # point is to learn a solver refuses before picking its tab.
        # Known capability refusals only; absence is not a promise
        # that a solve succeeds. See `design_backend_coverage`.
        "backend_coverage": design_backend_coverage(name),
        # What each engine COSTS on this design, as a band (AK#1265): baked
        # from one ladder run on a reference machine (`cost_bands.json`, whose
        # header names the box and date), not measured here. None for a design
        # the ladder did not measure; an engine absent from `bands` has none.
        # Coverage above, not this, says whether an engine can serve it.
        "backend_cost": _cost_bands.design_backend_cost(name),
        "has_stepped_radius_junction": ex.has_stepped_radius_junction,
        "has_buried_wire": ex.has_buried_wire,
        "converged_feed_suggested": ex.converged_feed_suggested,
        "ground_requirement": ex.ground_requirement,
        "ground_seed": ex.ground_seed,
        "ground_medium": ex.ground_medium,
        "ground_card": ex.ground_card,
        "fixed_segment_counts": ex.fixed_segment_counts,
        "extended_kernel_default": ex.extended_kernel_default,
        "has_design_freq": ex.has_design_freq,
        "variants": list(ex.variants),
        "variant_values": dict(ex.variant_values),
        "sweep_policy": _sweep_policy_json(ex.sweep_policy),
        # The absolute range + grid (AK#1682): a file's own sweep, or
        # a design's ui_params["sweep_range"]. The frontend's range
        # precedence ranks it above sweep_policy.
        "sweep_range": ex.sweep_range,
        # Per-variant hint overrides; only variants that differ from
        # the design-level values appear here. `sweep_policy` falls
        # back to the top-level field; `params` carries explicit
        # per-param presentation hints (slider min/max/step, precision,
        # unit, label) the frontend overlays on param_schema for the
        # active variant.
        "variant_ui": {
            v: {
                **(
                    {"sweep_policy": _sweep_policy_json(h["sweep_policy"])}
                    if "sweep_policy" in h
                    else {}
                ),
                **({"params": h["params"]} if "params" in h else {}),
            }
            for v, h in ex.variant_ui.items()
        },
        "notes": ex.notes,
        "note_lists": [dict(n) for n in ex.note_lists],
        "layout": ex.layout,
    }


@app.get("/examples")
def examples_endpoint():
    """Serve the registered antenna examples + their parameter schemas.

    The frontend reads this on mount to populate the geometry dropdown
    and render the parameter sliders generically. Each example reports
    its `multi_feed` flag (affects the response handling for arrays of
    feeds) plus a result_schema that may mix scalar ResultFieldSpec
    rows with ResultGroupSpec repeat groups.

    Reloads user designs first (live edits without a restart) and returns
    any that failed to load under `errors`, so the UI can show them.
    """
    load_errors = user_designs.refresh()
    # The refresh is the invalidation signal the cache keys lack (#1312):
    # a user design's file may have changed under an unchanged request.
    _evict_user_design_caches()

    # Opened decks belong to the browser that opened them: they
    # reach the catalog through POST /deck's own record, never this list.
    out = [
        _example_entry(name, ex)
        # A snapshot: a deck may register from another thread meanwhile.
        for name, ex in list(EXAMPLES.items())
        if not (_decks.is_deck(name) or _live_blocks.is_blocks(name))
    ]
    out.sort(key=lambda e: e["label"])
    return {"examples": out, "errors": load_errors}


def _deck_dialect(ex, key: str | None = None) -> dict | None:
    """What an opened deck was read as (`NecDeck.dialect`): ``{read_as,
    reason, detected, chosen, offer}``, the dialect control's state. None for
    a deck with no NEC cards behind it. ``offer`` is the reading the page
    offers in one line (AK#2397): "nec5" for an untagged deck that also reads
    as NEC-5 (`DeckStore.nec5_offer`), else None."""
    deck = getattr(ex.builder_cls, "file_deck_parsed", None)
    if deck is None:
        return None
    offer = key is not None and _DECK_STORE.nec5_offer(key)
    return {
        "read_as": deck.dialect,
        "reason": deck.dialect_reason,
        "detected": deck.dialect_detected,
        "chosen": deck.dialect_chosen,
        "offer": "nec5" if offer else None,
    }


@app.post("/deck")
async def deck_open_endpoint(req: dict, request: Request):
    """Open a NEC deck the user brings: ``{name, z}`` (``z`` the
    file's text, deflate-raw compressed and base64url'd, as the link carries
    it) or ``{name, text}``, and optionally ``dialect`` ("nec2" / "nec4" / "nec5";
    absent or "auto" detects it). Answers ``{key, example, dialect, limits}``
    -- the design
    key every later request names it by (``deck.<hash12>``) and its catalog
    record, the one /examples would serve -- or the refusal by name: 413 over
    the text limit, 422 for a deck that does not import or is over the
    structure limits, 429 past the opens-per-minute limit.

    ``analyses`` (optional, AK#2045) is the link's ``analyses=``: analyses
    as `analyses_text.pack` writes them, read with `analyses_text.read_link`
    (parsed, never run) and listed by ``POST /analyses`` after the generic
    ones, ``origin: "link"``. They are part of the key. The answer then also
    says ``analyses`` (how many were read, 0 for none) and
    ``analyses_refusal``: None, or the sentence naming why they were refused
    -- a refusal is NOT the deck's: it opens (200) without them, under the
    key it has with no analyses.

    ``ranges`` (optional, AK#2045) is the link's knob ranges,
    ``<knob>:<min>:<max>`` comma-separated (`decks.payload_ranges`): they
    become those knobs' min/max (`decks.with_ranges`), so a hold on a deck's
    SY knob has a range to search, and are part of the key. One that does
    not read, or names no knob of the deck, is left out and named in
    ``ranges_refusal`` (None for none); the deck opens either way.

    ``decimal_knobs`` (optional, AK#2297) is a list of knob names the import
    made whole-number, to read as decimals instead (the knob menu's Whole
    numbers box; the link's ``decimal=``). Part of the key; a name that is
    no whole-number knob of the deck refuses the open, by name (422).

    ``line_loss`` (optional, AK#1973) is the law an ``.ez``'s lossy lines
    follow: "sqrt" (the default; loss ∝ √f) or "held" (at the model
    frequency; the link's ``line_loss=held``). Part of the key when it is not
    the default. The answer's ``line_loss`` is the law that ran, None for a
    design with no such line, so the page offers the choice only where there
    is one."""
    ip = _decks.client_ip(
        {k.lower(): v for k, v in request.headers.items()},
        request.client.host if request.client else None,
    )
    try:
        key, _new, analyses_refusal, ranges_refusal = await run_in_threadpool(
            _open_deck, req, ip
        )
        entry = await run_in_threadpool(_example_entry, key, EXAMPLES[key])
    except _decks.DeckError as exc:
        _METRICS.inc(
            "ak_deck_opens_total",
            _hosting.dialect_label(
                req.get("dialect") if isinstance(req, dict) else None
            ),
            "busy" if exc.status in (429, 503) else "refused",
        )
        return _deck_refusal(exc)
    if _HOSTED:
        # PyNEC cannot be stopped mid-solve, so the solve budget cannot hold
        # it: the hosted server solves an opened deck on the others. Said on
        # the record, so the tab is greyed before anyone picks it.
        refusals = dict(entry["backend_coverage"].get("refusals") or {})
        for engine, reason in _cost.UNCANCELLABLE_DECK_REFUSALS.items():
            refusals[engine] = {"capability": "cancellable", "reason": reason}
        entry["backend_coverage"] = {**entry["backend_coverage"], "refusals": refusals}
    lim = _DECK_SETTINGS
    read = _deck_dialect(EXAMPLES[key], key)
    _METRICS.inc(
        "ak_deck_opens_total",
        _hosting.dialect_label(read["read_as"] if read else "ssn"),
        "ok",
    )
    return {
        "key": key,
        "example": entry,
        "dialect": read,
        "line_loss": getattr(EXAMPLES[key].builder_cls, "file_ez_line_loss", None),
        # AK#2045: how many analyses the link's ``analyses`` gave the deck
        # (POST /analyses lists them, origin "link"), and why they were
        # refused, if they were (the deck opens either way).
        "analyses": len(_DECK_STORE.link_analyses(key)),
        "analyses_refusal": analyses_refusal,
        # AK#2045: the link's knob ranges the deck did not take, by name
        # (the ones it took are its knobs' min/max in `example`).
        "ranges_refusal": ranges_refusal,
        "limits": {
            "max_bytes": lim.max_bytes,
            "max_segments": lim.max_segments,
            "max_wires": lim.max_wires,
            "budget_s": lim.budget_s,
        },
    }


def _open_design_py() -> dict:
    from antennaknobs.design_sandbox import sandbox_status

    why = _DECK_SETTINGS.py_refusal()
    return {"accepted": why is None, "refusal": why, **sandbox_status()}


@app.get("/capabilities")
def capabilities_endpoint():
    """Backend feature availability the frontend reads once on mount.

    Kept separate from /examples (the design catalog, re-fetched on every
    trust action) since capabilities are server-static. `have_pynec`: PyNEC
    is an optional backend (needs the pynec-accel package), and when it's
    absent the UI must not offer it — otherwise the /ws solve silently falls
    back to momwire (#429). `terrain_presets`: the self-describing terrain
    preset catalog (issue #560) the frontend renders its knob panel from, so
    a Python-only preset needs no TypeScript. `backends`: the same treatment
    for the solver roster (issue #628) — labels, order, ground support, knob
    schemas and panel hints, so registering a solver in the adapter's
    `_BACKENDS` makes it appear in the UI with no TypeScript either. New
    capability flags (mesh-size caps, version) belong here too.

    Both rosters are computed per request, not at import: HAVE_PYNEC is
    monkeypatched in tests and the PyNEC roster entry must follow it.
    `have_pynec` stays for compatibility — the roster's membership is what
    the current frontend gates on.

    `versions`/`version_label`: the running antennaknobs and momwire
    versions, read from installed package metadata — the same call
    (`importlib.metadata.version`) the frozen workbench's console banner
    already prints, so the page and the startup line can never disagree. A
    Windows user once ran a stale bundle because copying only the .exe over
    an old folder silently keeps the old `_internal` beside it; the console
    line was the only tell, so the label is served here too rather than
    built in the frontend (which must name no engine — issue #1517).

    `accelerator`: which momwire C++ build this process loaded (`avx2`,
    `sse2`, `legacy`, or a newer variant) and whether any loaded at all, read
    from momwire's public `accelerator_variant` / `accelerated` per request. It is the only way to tell from outside
    which build a hosted machine is running, e.g. that an AVX-512 machine
    picked the AVX-512 build (momwire#1370).
    """
    from importlib.metadata import version as pkg_version

    import momwire

    from . import settings as ui_settings
    from .adapter import (
        axis_value_labels,
        backend_aliases,
        backend_roster,
        composition_axes,
        default_slots,
        model_option_specs,
        soil_presets_schema,
        soil_ranges_schema,
        terrain_presets_schema,
    )

    have = {
        "have_pynec": pynec_backend.HAVE_PYNEC,
        "have_opennec": _have_opennec(),
        "have_nec5": nec5_backend.have_nec5(),
        "have_nec2": nec2_backend.have_nec2(),
        "have_nec42": nec42_backend.have_nec42(),
    }
    # The startup settings file (AK#1492), read per request so an edit applies
    # at the next page load. Its slots are applied to the served seeds here, so
    # the frontend seeds slots exactly as before; its switches and ground ride
    # in `ui_defaults`, with any problems as sentences.
    ui_cat = ui_settings.catalog(**have)
    ui_defaults = ui_settings.load(ui_cat, hosted=_HOSTED)
    ak_version = pkg_version("antennaknobs")
    mw_version = pkg_version("momwire")
    return {
        "have_pynec": have["have_pynec"],
        # Served as one string so the frontend names no engine (#1006 G2-6):
        # it renders this, never "momwire" itself.
        "versions": {"antennaknobs": ak_version, "momwire": mw_version},
        "version_label": f"v{ak_version} · momwire v{mw_version}",
        "accelerator": {
            "variant": momwire.accelerator_variant,
            "loaded": momwire.accelerated,
        },
        "backends": backend_roster(**have),
        "model_option_specs": model_option_specs(),
        "backend_aliases": backend_aliases(),
        "composition_axes": composition_axes(),
        "axis_value_labels": axis_value_labels(),
        # The stock A/B/C seeds, then any slot the file adds (D, E: AK#1801).
        "default_slots": ui_settings.overlay_slots(
            default_slots(), ui_defaults["slots"], next(iter(ui_cat.backends), None)
        ),
        "ui_defaults": ui_defaults,
        # "Save as study" writes a file (AK#1757 step 7 unit 4): a local
        # workbench only; /studies/save refuses it hosted either way.
        "can_save_studies": not _HOSTED,
        # Whether a design folder can gain a file (AK#2096): the ⟳ rescan reads
        # the SERVER's ~/.antennaknobs/designs, which no hosted user can reach.
        "user_designs": not _HOSTED,
        # Design with blocks: whether Save writes the designs folder
        # (else the page offers the .py as a download and a share link), the
        # size above which an edit waits for Solve instead of solving (null:
        # every size solves on each edit), and the program cap a share link
        # is held to.
        "blocks": {
            "save": not _HOSTED,
            "auto_solve_segments": _blocks_auto_solve_segments(),
            "max_program_bytes": _blocks_program_cap(),
        },
        # The page reports its crashes to /client-error (AK#1851) only where
        # this says so: the hosted instance. A local workbench reports nowhere.
        "client_error_reports": _HOSTED,
        # Whether Open… takes a design .py here, and which sandbox layer would
        # run it (AK#2149): the hosted app opens one only inside the jail.
        "open_design_py": _open_design_py(),
        "terrain_presets": terrain_presets_schema(),
        "soil_presets": soil_presets_schema(),
        "soil_ranges": soil_ranges_schema(),
    }


@app.post("/settings")
def settings_save_endpoint(req: dict):
    """Write the Settings menu's current switches, ground and slots as the
    startup settings file (AK#1492). Local-only: refused on the hosted
    instance. A body that does not validate writes nothing and comes back as
    422 with its problems."""
    if _HOSTED:
        raise HTTPException(
            status_code=403,
            detail="saving startup settings is disabled on the hosted instance",
        )
    from . import settings as ui_settings

    cat = ui_settings.catalog(
        have_pynec=pynec_backend.HAVE_PYNEC,
        have_opennec=_have_opennec(),
        have_nec5=nec5_backend.have_nec5(),
        have_nec2=nec2_backend.have_nec2(),
        have_nec42=nec42_backend.have_nec42(),
    )
    try:
        return ui_settings.save(req, cat)
    except ui_settings.SettingsError as exc:
        raise HTTPException(status_code=422, detail={"problems": exc.problems}) from exc


def _resolve_user_design_path(stem: str):
    """A ``user.<stem>`` or ``<stem>`` name → the backing user-design file, or
    None. Trusting is a local, single-user action; the shared hosted instance
    never runs user code, so the endpoints below refuse when hosted."""
    from antennaknobs.user_designs import USER_NS, find_design_file

    stem = stem or ""
    if stem.startswith(f"{USER_NS}."):
        stem = stem[len(USER_NS) + 1 :]
    return find_design_file(stem)


@app.post("/trust")
def trust_endpoint(req: dict):
    """Trust a user design so it will load. `mode` is "pinned" (this exact
    version, the default) or "always" (this file + future edits, for a design
    the user authored). Local-only: refused on the hosted instance."""
    if _HOSTED:
        raise HTTPException(
            status_code=403,
            detail="trusting user designs is disabled on the hosted instance",
        )
    from antennaknobs import design_trust

    stem = req.get("stem", "")
    path = _resolve_user_design_path(stem)
    if path is None:
        raise HTTPException(status_code=404, detail=f"no such user design: {stem!r}")
    mode = "always" if req.get("allow_edits") else "pinned"
    design_trust.trust(path, mode=mode)
    # Register it now so the caller can re-fetch /examples and see it live.
    user_designs.refresh()
    _evict_user_design_caches()
    from antennaknobs.user_designs import _user_name

    return {"ok": True, "stem": _user_name(path), "mode": mode}


@app.post("/untrust")
def untrust_endpoint(req: dict):
    """Revoke trust for a user design so it stops loading. Local-only."""
    if _HOSTED:
        raise HTTPException(
            status_code=403,
            detail="trusting user designs is disabled on the hosted instance",
        )
    from antennaknobs import design_trust

    stem = req.get("stem", "")
    path = _resolve_user_design_path(stem)
    if path is None:
        raise HTTPException(status_code=404, detail=f"no such user design: {stem!r}")
    removed = design_trust.untrust(path)
    user_designs.refresh()
    _evict_user_design_caches()
    from antennaknobs.user_designs import _user_name

    return {"ok": True, "stem": _user_name(path), "removed": removed}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    # Latest-wins mailbox. A dedicated reader task drains the socket into a
    # size-1 mailbox (overwriting any unsolved request), while the solver loop
    # below pulls the newest request whenever it's free. This squashes
    # superseded knob changes *server-side*: the client sends every change
    # eagerly with a monotonic `_seq`, and only the freshest queued request is
    # ever solved. Results known to be superseded (a newer request already sat
    # in the mailbox before we could send) are skipped — the doomed payload
    # never travels. The client renders monotonically by `_seq`, so a higher
    # `_seq` response implicitly acknowledges every lower one.
    await ws.accept()
    # On Fly, the machine this channel reached, so the page pins its HTTP
    # requests to the same one (AK#405). Nothing is sent off Fly.
    hello = _hosting.machine_hello()
    if hello is not None:
        await ws.send_text(hello)
    # The client's address, for the opened-deck rate limit.
    ws_ip = _decks.client_ip(
        {k.lower(): v for k, v in ws.headers.items()},
        ws.client.host if ws.client else None,
    )
    mailbox: list[dict] = []  # size-1: newest unsolved request only
    newer = asyncio.Event()  # set when the mailbox is (re)filled
    closed = asyncio.Event()  # set when the socket disconnects
    # Cuts sidecar (issue #551): tiny `{_kind:"cuts", solve_id, angles}`
    # messages ride this same socket (warm ws was ~2× cheaper than HTTP
    # through the tunnel) and are answered from the server-side cuts-source
    # cache. Latest-wins PER SOLVE — keyed by solve_id — because one cut-dial
    # change legitimately needs cuts for the live trace AND every pinned
    # ghost; a single-slot mailbox would let the last-sent ghost starve the
    # others. Newer angles for the same solve overwrite the queued entry.
    cuts_box: dict[str, dict] = {}
    cuts_newer = asyncio.Event()
    # Two tasks send on this socket (solver loop + cuts worker); ws.send_text
    # isn't safe to interleave, so every send takes this lock.
    send_lock = asyncio.Lock()
    # In-flight solve's cancel token, shared between the reader and the solver
    # loop (both coroutines on this event loop, so no lock needed — the token's
    # flag is the only thing the threadpool worker touches). The reader trips it
    # to preempt a solve the moment a newer request lands or the socket closes.
    current: dict = {"token": None}
    # Per-CONNECTION tracker state (#1220). A tracker is a linearisation about
    # one point and one design, so it must never be shared between sessions --
    # sharing would answer one user's drag with another user's tangent. Living
    # here, beside the mailbox, it also dies with the socket.
    tracker_box: dict = {"t": None, "sig": None}
    # Solves this connection has actually paid for (#1007), stamped on every
    # response so the readout can say how much work happened. Counted SERVER
    # side deliberately: latest-wins skips the send for a solve that was
    # superseded while it ran, so the client sees fewer responses than there
    # were solves -- a client-side tick would undercount exactly when the user
    # is dragging fastest, which is the same trap the progress stream sets.
    solve_count = {"n": 0}
    # Counted once per connection, at its first solve (AK#405's sessions).
    session_counted = False

    async def reader() -> None:
        # Starlette requires a single reader on the socket, so *all*
        # receive_text calls happen here; the solver loop never reads.
        try:
            while True:
                req = json.loads(await ws.receive_text())
                if req.get("_kind") == "cuts":
                    # Cuts request: route to the sidecar. Deliberately does
                    # NOT touch the solve mailbox, the cancel token, or the
                    # session lane — a cut-dial drag must never preempt a
                    # running solve.
                    sid = req.get("solve_id")
                    if isinstance(sid, str) and sid:
                        # Latest-wins per solve — EXCEPT that a refinement
                        # request (issue #744) gets its own slot. It asks
                        # for a different thing (the same dial angles at
                        # more sample directions), so squashing it against
                        # a dial drag would lose it every time the user is
                        # still moving.
                        refined = (
                            req.get("az_angles_deg") is not None
                            or req.get("elev_angles_deg") is not None
                        )
                        # The diffracted field is its own slot for exactly the
                        # refinement argument above, one step further on: the
                        # settled request asks for a DIFFERENT FIELD at the same
                        # solve and the same angles (issue #1373), so a shared
                        # slot would lose it to every dial drag — and losing it
                        # is invisible, because the specular reply that wins is
                        # a perfectly valid trace.
                        diff = bool(req.get("diffraction", False))
                        cuts_box[f"{sid}|{int(refined)}|{int(diff)}"] = req
                        cuts_newer.set()
                    continue
                if req.get("_kind") == "cancel":
                    # The user's "Cancel solve" (AK#1712). It used to be
                    # client-side only — nothing reached the server, so a
                    # cold Sommerfeld fill ran on for many minutes after the
                    # button. Drop the unsolved request, trip the live
                    # solve's token, and stop every other compute this
                    # session holds or has queued (sweep, pattern, metrics,
                    # Files re-run), whatever its kind or generation.
                    mailbox.clear()
                    token = current["token"]
                    if token is not None:
                        token.cancel()
                    _LANES.cancel(*_lane_key(req))
                    continue
                mailbox[:] = [req]  # overwrite → squash anything unsolved
                token = current["token"]
                if token is not None:
                    token.cancel()  # preempt the now-superseded in-flight solve
                # Newer user state also preempts the session's OLDER batch
                # work (a running sweep chunk, queued converge points) right
                # now — the solver loop won't admit this request's turn until
                # the lane frees, and waiting for that would leave a stale
                # benchmark-mesh chunk grinding for minutes (issue #382).
                _LANES.advance(*_lane_key(req))
                newer.set()
        except WebSocketDisconnect:
            pass
        finally:
            closed.set()
            token = current["token"]
            if token is not None:
                token.cancel()  # disconnect: free the threadpool worker promptly
            newer.set()  # wake the solver so it can observe `closed` and exit
            cuts_newer.set()  # same for the cuts worker

    async def cuts_worker() -> None:
        # Drains the per-solve cuts box in arrival order. Each computation is
        # small (~1 ms typical, ~100 ms at 4k segments) but still runs in the
        # threadpool so a big-mesh cut never blocks the event loop — and by
        # extension the reader's latest-wins squashing.
        while True:
            await cuts_newer.wait()
            cuts_newer.clear()
            while cuts_box:
                if closed.is_set():
                    return
                slot = next(iter(cuts_box))
                creq = cuts_box.pop(slot)
                sid = creq["solve_id"]
                az_angles = creq.get("az_angles_deg")
                elev_angles = creq.get("elev_angles_deg")
                diffraction = bool(creq.get("diffraction", False))
                resp: dict = {
                    "_kind": "cuts",
                    "solve_id": sid,
                    "az_elev_deg": creq.get("az_elev_deg"),
                    "elev_az_deg": creq.get("elev_az_deg"),
                    # Echoed so the client can tell a refinement reply from a
                    # plain dial reply for the same solve and angles.
                    "refined": slot.split("|")[1] == "1",
                    # Echoed for the same reason, and OUT HERE rather than only
                    # inside `cuts`: on a miss there is no `cuts` object to read
                    # it from, and a settled request that comes back ok:false
                    # has to be distinguishable from a drag's.
                    "diffraction": diffraction,
                }
                try:
                    cuts = await run_in_threadpool(
                        _cuts_from_source,
                        sid,
                        float(creq.get("az_elev_deg", 15.0)),
                        float(creq.get("elev_az_deg", 0.0)),
                        az_angles,
                        elev_angles,
                        diffraction,
                    )
                except Exception:  # junk angles must not kill the socket; logged below, which BLE001 permits
                    _logger.exception("ws cuts request failed")
                    cuts = None
                # Unknown id (restart/eviction) or junk request → ok:false;
                # the client falls back to the stateless POST /cuts.
                resp["ok"] = cuts is not None
                if cuts is not None:
                    resp["cuts"] = cuts
                if slot in cuts_box:
                    # Newer angles for this solve arrived while we computed —
                    # skip the doomed send; the fresh response supersedes it.
                    continue
                if closed.is_set() or ws.client_state != WebSocketState.CONNECTED:
                    return
                try:
                    async with send_lock:
                        await ws.send_text(json.dumps(resp))
                except (WebSocketDisconnect, RuntimeError):
                    return
            if closed.is_set():
                return

    reader_task = asyncio.create_task(reader())
    cuts_task = asyncio.create_task(cuts_worker())
    try:
        while True:
            await newer.wait()
            newer.clear()
            if closed.is_set() and not mailbox:
                return
            if not mailbox:
                continue
            req = mailbox.pop()
            session, lane_gen = _lane_key(req)
            if not session_counted:
                session_counted = True
                _METRICS.inc(
                    "ak_sessions_total",
                    _hosting.session_kind(req.get("geometry"), EXAMPLES),
                )
            try:
                if _decks.is_deck(req.get("geometry")) or _live_blocks.is_blocks(
                    req.get("geometry")
                ):
                    # An opened deck or a block program being built:
                    # registered from the request's own `_deck` / `_blocks`
                    # if this process does not hold it, and taken out of the
                    # request before anything keys it.
                    await run_in_threadpool(_ensure_design, req, ws_ip)
                # The lane turn (issue #382) serializes this solve against the
                # session's batch work — and outranks it, so at most one chunk
                # stands between a knob drag and its heatmap. Entering with
                # this request's generation cancels any older running batch
                # chunk at its next solver checkpoint.
                async with _solve_turn(req, session, "live", lane_gen) as token:
                    if closed.is_set():
                        return
                    if mailbox:
                        # Superseded while we waited for the lane: solving this
                        # request would be wasted work — loop for the newer one.
                        continue
                    # Publish the token BEFORE dispatch: a reader that fires in
                    # the gap cancels a not-yet-started solve, which then raises
                    # SolveAborted at its first checkpoint — no lost-wakeup
                    # window. (While we *waited* for the lane there was no token
                    # to trip; the mailbox check above covers that stretch.)
                    current["token"] = token
                    try:
                        if req.get("_track"):
                            result = await run_in_threadpool(
                                _shed,
                                _track_step,
                                req,
                                tracker_box,
                                cancel=token,
                            )
                        else:
                            # Any ordinary solve means the user moved something
                            # the tracker was not holding for them, so the next
                            # tracking tick starts from a fresh root find rather
                            # than a tangent taken about a point that has moved.
                            tracker_box["sig"] = None
                            # The band markers' frequencies ride beside the
                            # solve, never in it: the live solve (and its
                            # cache key) is the one it always was.
                            bands = _live_band_freqs(req.pop("band_freqs", None))
                            result = await run_in_threadpool(
                                _shed, solve, req, cancel=token
                            )
                            if bands and "error" not in result:
                                try:
                                    result["band_zs"] = await run_in_threadpool(
                                        _shed,
                                        _live_band_zs,
                                        req,
                                        bands,
                                        cancel=token,
                                        live=result,
                                    )
                                except (Superseded, momwire.SolveAborted):
                                    raise
                                except Exception as exc:  # noqa: BLE001 — the live solve stands; its markers say why they are missing
                                    result["band_error"] = (
                                        user_designs.format_solve_error(exc)
                                    )
                    finally:
                        current["token"] = None
            except (Superseded, momwire.SolveAborted):
                # Superseded (or disconnected) mid-solve or mid-wait: a newer
                # request already overtook this one. Send nothing — the
                # superseding response will carry a higher _seq and the client
                # renders monotonically. This catch MUST precede the generic
                # handler, which would otherwise ship the abort to the client
                # as a solve-error banner.
                continue
            except Exception as exc:  # noqa: BLE001 — a user design's build_wires can raise
                # A solve that raises must not tear down the socket (that drops
                # every subsequent slider-driven solve). Send the cause so the
                # frontend shows it in the solve-error banner, then keep serving.
                result = {
                    "geometry": req.get("geometry"),
                    "error": user_designs.format_solve_error(exc),
                }
                if isinstance(exc, _decks.DeckError):
                    # busy / budget / missing / refused: the client words it.
                    result["deck_status"] = exc.deck_status
                # A deck the sector route refused has no solve to report on:
                # the Fill view reads the refusal from here (AK#2327).
                from .adapter import fill_refusal_of

                result.update(fill_refusal_of(exc))
            # Echo the sequence number on EVERY response, error path included —
            # the client keys ordering, RTT accounting, and solving-state off it,
            # and a stuck request would leave `solving` true forever if any path
            # dropped the echo. The stamp lands on the (deep)copied result solve()
            # returns, never on a cached entry.
            result["_seq"] = req.get("_seq")
            if not result.get("cache_hit"):
                solve_count["n"] += 1
                if "error" not in result:
                    _count_live_solve(req)
            result["_solves"] = solve_count["n"]
            # Superseded while we solved? A newer request is already queued, so
            # skip this send entirely — its response will carry a higher `_seq`
            # and the client renders monotonically. Saves the full doomed payload
            # (wires + interleaved sample-current arrays) on the wire.
            if mailbox:
                continue
            # The client can disconnect *during* the solve (rapid slider drag
            # tears down the React effect's WS and opens a fresh one before our
            # threadpool finishes). When that happens send_text races with the
            # closed socket and uvicorn logs a noisy "socket.send() raised
            # exception". Skip the send when we've already been disconnected, and
            # treat any error during send as a disconnect.
            if closed.is_set() or ws.client_state != WebSocketState.CONNECTED:
                return
            try:
                async with send_lock:
                    await ws.send_text(json.dumps(result))
            except (WebSocketDisconnect, RuntimeError):
                return
    finally:
        reader_task.cancel()
        cuts_task.cancel()


class _RevalidateHTMLStaticFiles(StaticFiles):
    """StaticFiles that forces revalidation on every ``.html`` response.

    Plain StaticFiles sends ETag/Last-Modified and no Cache-Control at all;
    browsers apply heuristic freshness to that and can show a cached
    index.html without ever asking the server (#1565) — invisible until a
    launch reuses an origin, which the fixed port 8000 (#1540) made routine.
    ETag/Last-Modified stay untouched (set by the base FileResponse before we
    see it), so a revalidation that matches still short-circuits to a cheap
    304. Hashed assets (js/css under assets/) are untouched — their filename
    changes when their content does, so caching them hard is correct.
    """

    def file_response(
        self,
        full_path: str,
        stat_result: os.stat_result,
        scope: dict,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if str(full_path).endswith(".html"):
            response.headers["Cache-Control"] = "no-cache"
        return response


def _mount_frontend(app: FastAPI, directory: Path) -> None:
    """Serve a built React frontend (web/static, produced by `npm run build`
    in web/frontend) at "/". Mounted LAST so every API route and FastAPI's
    own /docs + /openapi.json (local only — disabled when hosted, see the
    FastAPI construction) — all registered above — take precedence; the
    mount only catches "/", the SPA's assets, and other unclaimed GETs.
    html=True serves index.html for the root.

    Gated on the directory existing: a source checkout / editable install
    without a frontend build (the dev workflow, where Vite serves the SPA on
    :5173 and proxies here) simply runs API-only, while a wheel install —
    which ships the built bundle as package data — serves the whole app from
    this one process.

    A function (rather than inline module-level code) so a test can mount a
    throwaway bundle onto its own FastAPI instance without a built
    src/antennaknobs/web/static.
    """
    if not directory.is_dir():
        return
    # One line of staleness signal (#733): the mount is unconditional, so a
    # source checkout serves whatever bundle was last built — which can trail
    # frontend/src by days with no other symptom than "my change isn't
    # showing up". The build time in the log gives that failure a timestamp.
    index = directory / "index.html"
    if index.is_file():
        built = datetime.fromtimestamp(index.stat().st_mtime, tz=timezone.utc)
        logging.getLogger(__name__).info(
            "serving frontend bundle built %s (%s)",
            built.strftime("%Y-%m-%d %H:%M UTC"),
            directory,
        )
    app.mount(
        "/", _RevalidateHTMLStaticFiles(directory=directory, html=True), name="frontend"
    )


# --- Design with blocks and the station rail, local and hosted ----
#
# Both routers are mounted on every server. On the hosted app a route under
# /blocks or /station answers only when it is in _HOSTED_AUTHORING, which
# names the guard it runs under; every other one is refused there
# (`_authoring_route_gate`), so a route added later stays off the hosted app
# until someone decides otherwise. tests/test_hosted_blocks.py holds the
# census: every route is in _HOSTED_AUTHORING or _LOCAL_AUTHORING, and no
# route is unaccounted for. The hosted guards are the opened decks' (`decks`):
# the text cap (`_blocks_program_cap`, and `_authoring_body_cap` on the whole
# body), the structure caps on every build, the deck slot and its watchdog on
# every solve, and an opens-per-minute limit on new programs.
_HOSTED_AUTHORING: dict[tuple[str, str], str] = {
    ("GET", "/blocks/palette"): "static",
    ("GET", "/blocks/template/{name}"): "static: a built-in template",
    ("POST", "/blocks/check"): "program cap; compiles only",
    ("POST", "/blocks/render"): "program cap; compiles and builds, never fills",
    ("POST", "/blocks/trace"): "program cap; runs the interpreter, never fills",
    ("POST", "/blocks/design"): "program cap; opens per minute; structure caps",
    ("POST", "/blocks/solve"): "program cap; structure caps; deck slot + watchdog",
    ("GET", "/station/palette"): "static",
    ("POST", "/station/render"): "chain cap; admission; lane + watchdog (+ slot)",
    ("POST", "/station/gallery"): "chain cap; admission; lane + watchdog (+ slot)",
    ("POST", "/station/read"): "text cap; parsed, never run",
}
#: The routes the hosted app refuses: each reads or writes the server's
#: designs folder, which no hosted visitor has.
_LOCAL_AUTHORING: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/blocks/designs"),
        ("GET", "/blocks/open"),
        ("POST", "/blocks/save"),
    }
)
_HOSTED_REFUSED_ROUTE = (
    "This runs on a local install of antennaknobs: the hosted app keeps no "
    "files. Download the .py or copy a share link instead."
)

# A station on the hosted app is a handful of parts (the rail's worked
# examples run to three); the gallery solves one card per place, each a
# reduction over the chain, so its cost grows with the square of this.
_HOSTED_CHAIN_ITEMS = 32


async def _authoring_route_gate(request: Request) -> None:
    """Refuse, on the hosted app, every /blocks and /station route that is not
    in `_HOSTED_AUTHORING` (403, by name)."""
    if not _HOSTED:
        return
    route = request.scope.get("route")
    key = (request.method, getattr(route, "path", request.url.path))
    if key not in _HOSTED_AUTHORING:
        raise HTTPException(status_code=403, detail=_HOSTED_REFUSED_ROUTE)


@asynccontextmanager
async def _authoring_turn(req: dict, kind: str):
    """A /blocks or /station solve's turn; yields its CancelToken. Local: none
    (None), as these routes always ran. Hosted: the session's lane, and the
    deck slot with its watchdog for a stranger's design (`_stranger`); a
    catalog design takes the watchdog alone, on the lane's token, since its
    other solves on the hosted app have no global slot either. An abort the
    watchdog caused is `decks.DeckBudgetExceeded`; any other stop (the
    session's cancel) is a 409, never a 500."""
    if not _HOSTED:
        yield None
        return
    session, _gen = _lane_key(req)
    stranger = _stranger(req.get("geometry"))
    what = "block design" if _live_blocks.is_blocks(req.get("geometry")) else "design"
    try:
        async with _LANES.turn(session, kind, None) as token:
            if stranger:
                async with _DECK_GATE.hold(token, session) as dog:
                    try:
                        yield token
                    except BaseException as exc:
                        out = _DECK_GATE.translate(dog, exc, what)
                        if out is not exc:
                            raise out from None
                        raise
                return
            dog = _decks._Watchdog(token, _DECK_SETTINGS.budget_s)
            try:
                yield token
            except BaseException as exc:
                out = _DECK_GATE.translate(dog, exc, what)
                if out is not exc:
                    raise out from None
                raise
            finally:
                dog.stop()
    except (Superseded, momwire.SolveAborted):
        raise HTTPException(status_code=409, detail="the solve was stopped") from None


class _AuthoringPolicy:
    """What /blocks and /station ask of the server
    (``request.app.state.authoring``): the program cap, the hosted checks,
    and the turn a solve runs in. Every answer reads ``_HOSTED`` at call
    time, as the rest of this module does."""

    @staticmethod
    def program_cap() -> int:
        return _blocks_program_cap()

    @staticmethod
    def check_wires(wires, name: str) -> None:
        """The deck structure caps on a block design's meshed wires
        (hosted); `decks.DeckError` over them."""
        if _HOSTED:
            _decks.check_census(wires, _DECK_SETTINGS, f"{name}: ", "a block design")

    @staticmethod
    def check_station(body) -> None:
        """A /station body's hosted checks: the file read is under the deck
        text cap, every chain under `_HOSTED_CHAIN_ITEMS`, and the antenna
        admitted by the cost model as a live momwire solve (the rail solves
        on momwire whatever the slot's solver). Sync: it builds the design."""
        if not _HOSTED or not isinstance(body, dict):
            return
        text = body.get("text")
        cap = _DECK_SETTINGS.max_bytes
        if isinstance(text, str) and len(text.encode("utf-8", "surrogatepass")) > cap:
            _count_refusal("deck_cap")
            raise HTTPException(
                status_code=413,
                detail=f"a station file is at most {cap // 1024} KB here",
            )
        rails = body.get("rails")
        chains = [body.get("chain"), *(rails if isinstance(rails, list) else [])]
        for chain in chains:
            items = chain.get("items") if isinstance(chain, dict) else None
            if isinstance(items, list) and len(items) > _HOSTED_CHAIN_ITEMS:
                _count_refusal("deck_cap")
                raise HTTPException(
                    status_code=413,
                    detail=f"a station is at most {_HOSTED_CHAIN_ITEMS} parts here; "
                    f"{_decks.RUN_LOCALLY}",
                )
        inner = body.get("request")
        if isinstance(inner, dict) and "geometry" in inner:
            rail = {k: v for k, v in inner.items() if k != "solver"}
            try:
                _check_solve_size(rail, use_pynec=False)
            except SolveTooLargeError as exc:
                raise HTTPException(status_code=413, detail=str(exc)) from None

    @staticmethod
    async def run(req: dict, kind: str, fn, *args, **kwargs):
        """``fn(*args, cancel=<token>, **kwargs)`` in the threadpool, in
        ``req``'s `_authoring_turn`."""
        async with _authoring_turn(req, kind) as token:
            if token is None:
                return await run_in_threadpool(fn, *args, cancel=None, **kwargs)
            return await run_in_threadpool(_shed, fn, *args, cancel=token, **kwargs)


app.state.authoring = _AuthoringPolicy()

# Included before the frontend mount, which answers every path.
from .station_rail_api import router as _station_rail_router  # noqa: E402
from .blocks_api import router as _blocks_router  # noqa: E402

_AUTHORING_GATE = [Depends(_authoring_route_gate)]
app.include_router(_station_rail_router, dependencies=_AUTHORING_GATE)
app.include_router(_blocks_router, dependencies=_AUTHORING_GATE)


def _blocks_design(req, ip: str) -> dict:
    tree = req.get("program") if isinstance(req, dict) else None
    try:
        key, _new = _open_blocks(tree, ip)
    except _live_blocks.BlocksRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from None
    except _live_blocks.BlockProgramError as exc:
        return {"errors": exc.as_dicts(), "key": None, "example": None}
    return {"errors": [], "key": key, "example": _example_entry(key, EXAMPLES[key])}


async def blocks_design_endpoint(req: dict, request: Request):
    """Register the block program being built as a design: ``{program}`` in,
    ``{errors, key, example}`` out -- its ``blocks.<hash12>`` key and the
    catalog record /examples would serve for it, or the compile errors (and
    no key). Every later request for it names the key and carries the
    program as ``_blocks`` (live_blocks's docstring). Hosted, under the
    program cap, the opens limit and the structure caps (`_open_blocks`)."""
    headers = {k.lower(): v for k, v in request.headers.items()}
    ip = _decks.client_ip(headers, request.client.host if request.client else None)
    return await run_in_threadpool(_blocks_design, req, ip)


app.add_api_route(
    "/blocks/design",
    blocks_design_endpoint,
    methods=["POST"],
    dependencies=_AUTHORING_GATE,
)

_FRONTEND_DIR = Path(__file__).resolve().parent / "static"
_mount_frontend(app, _FRONTEND_DIR)
