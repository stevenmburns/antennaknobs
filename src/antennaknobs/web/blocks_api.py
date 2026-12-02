"""The "Design with blocks" view's endpoints, under /blocks
(docs/design/block-builder.md, "What the user sees" and "Round trip").

Every endpoint takes a block program, v1 JSON (docs/design/block-json-v1.md),
never anything an editor library serialises: the program is the same
whichever editor made it. The engine's bounds hold here as they do on the
CLI (``compile_program`` checks the tree, ``run`` caps wires and steps), and
the body is capped at the block file's own size.

- ``POST /blocks/check``: the compile errors, each on the block that caused
  it (its ``id`` or JSON pointer).
- ``POST /blocks/render``: the saved file's Python and, per block, the lines
  it wrote.
- ``POST /blocks/solve``: the design solved in free space on momwire's default
  engine, fed where the station's driver says; Z and SWR against 50 ohms, at
  the driver (a station's chain is left off: the rail solves it).
- ``POST /blocks/trace``: the wires with the block that made each, the frames
  each block ran in, and where each named point landed, for the authoring
  3-D view (``block_trace``, whose docstring has the shape).
- ``GET /blocks/designs``: the block files in the user-design folders, and
  whether each still reopens as blocks.
- ``GET /blocks/open?design=user.<name>``: a saved block design's program.
- ``POST /blocks/save``: the program as a ``.py`` with its trailer, in the
  designs folder, where it joins the user designs (Steve, 2026-11-29, Q3).
  It never writes over a file that is not an unedited block file.

Local installs only, like the station rail: the solve has none of the hosted
solve path's guards, and the hosted app has no designs folder to save into
(Steve, 2026-11-29, Q4: hosted sharing of block designs comes later).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from .. import block_codegen as cg
from .. import block_design as bd
from .. import block_trace as bt
from .. import user_designs as ud
from ..block_templates import NAMES, template
from ..wire_catalog import WIRES

router = APIRouter(prefix="/blocks")

Z_REF = 50.0


def _program(body) -> dict:
    if not isinstance(body, dict) or not isinstance(body.get("program"), dict):
        raise HTTPException(status_code=422, detail="post {'program': <block program>}")
    prog = body["program"]
    if len(json.dumps(prog, ensure_ascii=False).encode("utf-8")) > bd.MAX_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"a block program is at most {bd.MAX_FILE_BYTES} bytes",
        )
    return prog


def _errors(exc: Exception) -> list[dict]:
    if isinstance(exc, bd.BlockProgramError):
        return exc.as_dicts()
    if isinstance(exc, bd.BlockError):
        return [exc.as_dict()]
    # A refusal from the pipeline after the blocks (meshing, a degenerate
    # wire, the engine): the design's, not one block's.
    return [{"block_id": "/", "message": f"{type(exc).__name__}: {exc}"}]


def check(body) -> dict:
    tree = _program(body)
    try:
        bd.compile_program(tree)
    except bd.BlockProgramError as exc:
        return {"errors": exc.as_dicts()}
    return {"errors": []}


def render(body) -> dict:
    tree = _program(body)
    try:
        python, spans = cg.generate_with_spans(tree)
    except bd.BlockProgramError as exc:
        return {"errors": exc.as_dicts(), "python": None, "spans": {}}
    return {"errors": [], "python": python, "spans": spans}


def trace(body) -> dict:
    tree = _program(body)
    try:
        return bt.trace(tree)
    except (ValueError, KeyError, TypeError) as exc:
        return {
            "errors": _errors(exc),
            "wires": [],
            "frames": [],
            "points": [],
            "passes": [],
            "blocks": {},
        }


def _swr(z: complex, z0: float = Z_REF) -> float | None:
    g = abs((z - z0) / (z + z0))
    return None if g >= 1 else (1 + g) / (1 - g)


def solve(body) -> dict:
    from ..engines.momwire import MomwireEngine

    tree = _program(body)
    t0 = time.perf_counter()
    try:
        cls = bd.blocks_builder(tree)
        # Z at the driver: a station's chain is the rail's to solve (the
        # Station pane), so the antenna is solved without it.
        builder = getattr(cls, "station_antenna", cls)()
        ran = bd.run(cls.block_program, builder)
        if not any(w.ex is not None for w in ran.wires):
            return {
                "errors": [
                    {
                        "block_id": "/station" if "station" in tree else "/",
                        "message": "nothing feeds the design: give the station a "
                        "driver on a named wire",
                    }
                ]
            }
        z = complex(MomwireEngine(builder, ground="free").impedance()[0])
    except (ValueError, KeyError, TypeError, NotImplementedError) as exc:
        return {"errors": _errors(exc)}
    fed = [i for i, w in enumerate(ran.wires) if w.ex is not None]
    return {
        "errors": [],
        "z_re": z.real,
        "z_im": z.imag,
        "swr": _swr(z),
        "z_ref": Z_REF,
        "freq_mhz": cls.block_program.freq_mhz,
        "wires": len(ran.wires),
        "fed_blocks": sorted({ran.block_of_wire[i] for i in fed}),
        "wire_names": sorted({n for n in ran.wire_names if n is not None}),
        "ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


# --- saved designs ----------------------------------------------------------------

# A saved design's file name, without ``.py``: a user design's name is its
# file name, so the same rule as a block name, and never private (``_``) or
# one of the scaffold's templates.
_FILE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_RESERVED_FILES = {"TEMPLATE", "TERRAIN_TEMPLATE"}


def _check_file(file) -> str:
    if not isinstance(file, str) or not _FILE.fullmatch(file):
        raise HTTPException(
            status_code=422,
            detail="a file name is letters, digits and _, a letter first, at "
            "most 64 characters",
        )
    if file in _RESERVED_FILES:
        raise HTTPException(
            status_code=422, detail=f"{file} is the scaffold's own file"
        )
    return file


def _own_file(path: Path) -> str | None:
    """The file name ``save`` writes ``path`` back under: a file at the top
    of the designs folder. One elsewhere (a subfolder, ``./antenna_designs``)
    opens, and saves under a name of its own."""
    folder = ud.default_user_dir()
    try:
        if path.parent.resolve() == folder.resolve() and _FILE.fullmatch(path.stem):
            return path.stem
    except OSError:
        return None
    return None


def designs() -> dict:
    out = []
    for name, path in ud.iter_design_files():
        state, tree = cg.read_block_file(path)
        if state is None:
            continue
        out.append(
            {
                "design": f"{ud.USER_NS}.{name}",
                "file": _own_file(path),
                "name": tree.get("name") if isinstance(tree, dict) else None,
                "state": state,
            }
        )
    out.sort(key=lambda d: d["design"])
    return {"designs": out, "folder": str(ud.default_user_dir())}


def open_design(design: str) -> dict:
    prefix = f"{ud.USER_NS}."
    path = (
        ud.find_design_file(design[len(prefix) :])
        if design.startswith(prefix)
        else None
    )
    if path is None:
        raise HTTPException(
            status_code=404, detail=f"no user design is named {design!r}"
        )
    state, tree = cg.read_block_file(path)
    if state is None:
        raise HTTPException(
            status_code=422,
            detail=f"{path.name} is Python written by hand, not a block design",
        )
    out = {"design": design, "file": _own_file(path), "state": state, "program": tree}
    if state == "hand_edited":
        # Round trip: the builder says so, and never guesses a parse.
        out["message"] = (
            f"{path.name} was edited by hand after it was saved from blocks, so "
            "its code no longer matches its blocks."
        )
        out["file"] = None
    return out


def save(body) -> dict:
    tree = _program(body)
    file = _check_file(body.get("file"))
    overwrite = body.get("overwrite") is True
    try:
        text = cg.generate(tree)
    except bd.BlockProgramError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.as_dicts()}) from exc
    folder = ud.default_user_dir()
    target = folder / f"{file}.py"
    if target.exists():
        state, _ = cg.read_block_file(target)
        if state != "blocks":
            # Never silently overwritten: a hand-written or hand-edited file
            # is the user's own Python.
            what = "written" if state is None else "edited"
            raise HTTPException(
                status_code=409,
                detail={
                    "taken_by": "python",
                    "message": f"{target.name} is Python {what} by hand; save "
                    "the blocks under another name",
                },
            )
        if not overwrite:
            raise HTTPException(
                status_code=409,
                detail={
                    "taken_by": "blocks",
                    "message": f"{target.name} is already saved from blocks",
                },
            )
    folder.mkdir(parents=True, exist_ok=True)
    # Written beside and swapped in, so a reader never sees half a file.
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f".{file}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        Path(tmp).replace(target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return {"design": f"{ud.USER_NS}.{file}", "file": file, "path": str(target)}


def palette() -> dict:
    return {"templates": list(NAMES), "wire_specs": sorted(WIRES)}


@router.get("/palette")
async def palette_endpoint():
    return palette()


@router.get("/template/{name}")
async def template_endpoint(name: str):
    try:
        return template(name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@router.post("/check")
async def check_endpoint(body: dict):
    return await run_in_threadpool(check, body)


@router.post("/render")
async def render_endpoint(body: dict):
    return await run_in_threadpool(render, body)


@router.post("/trace")
async def trace_endpoint(body: dict):
    return await run_in_threadpool(trace, body)


@router.post("/solve")
async def solve_endpoint(body: dict):
    return await run_in_threadpool(solve, body)


@router.get("/designs")
async def designs_endpoint():
    return await run_in_threadpool(designs)


@router.get("/open")
async def open_endpoint(design: Annotated[str, Query()]):
    return await run_in_threadpool(open_design, design)


@router.post("/save")
async def save_endpoint(body: dict):
    return await run_in_threadpool(save, body)
