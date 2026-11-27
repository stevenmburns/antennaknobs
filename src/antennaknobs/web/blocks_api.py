"""The "Design with blocks" view's endpoints, under /blocks (prototype,
blocks-ui-proto; docs/design/block-builder.md, "What the user sees").

Every endpoint takes a block program, v1 JSON (docs/design/block-json-v1.md)
with the prototype's ``station`` and wire ``name`` fields, and never anything
an editor library serialises: the program is the same whichever editor made
it. The engine's bounds hold here as they do on the CLI (``compile_program``
checks the tree, ``run`` caps wires and steps), and the body is capped at the
block file's own size.

- ``POST /blocks/check``: the compile errors, each on the block that caused
  it (its ``id`` or JSON pointer).
- ``POST /blocks/render``: the saved file's Python and, per block, the lines
  it wrote.
- ``POST /blocks/solve``: the design solved in free space on momwire's default
  engine, fed where the station's driver says; Z and SWR against 50 ohms.

Local installs only, like the station rail: the solve has none of the hosted
solve path's guards.
"""

from __future__ import annotations

import json
import time

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool

from .. import block_codegen as cg
from .. import block_design as bd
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


def _swr(z: complex, z0: float = Z_REF) -> float | None:
    g = abs((z - z0) / (z + z0))
    return None if g >= 1 else (1 + g) / (1 - g)


def solve(body) -> dict:
    from ..engines.momwire import MomwireEngine

    tree = _program(body)
    t0 = time.perf_counter()
    try:
        cls = bd.blocks_builder(tree)
        builder = cls()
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


@router.post("/solve")
async def solve_endpoint(body: dict):
    return await run_in_threadpool(solve, body)
