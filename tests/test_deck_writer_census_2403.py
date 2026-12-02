"""The census of deck writers and of the surfaces that hand deck text out
(AK#2403 stage 1). `docs/design/deck-writers.md` is the inventory; these
tests pin it, so a NEW writer or surface added without updating the doc
fails here rather than becoming a seventh writer nobody counted.

Each test names what moved and where to write it down. Cheap: no solve, no
engine binary, no server process.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "antennaknobs"
DOC = ROOT / "docs" / "design" / "deck-writers.md"
FRONTEND = SRC / "web" / "frontend" / "src"

# A NEC card emitted as text: a mnemonic, a space, then a field (a literal
# number or an interpolation). Error messages that happen to start with a
# mnemonic match too; they are the EXEMPT entries below, by name.
_CARD = re.compile(r'f"(GW|GE|GN|GD|EX|LD|TL|NT|FR|RP|NE|NH) (\{|[0-9-])')

# Module -> what it writes. Every module here is in the doc.
WRITER_MODULES = {
    "nec_export.py": "NEC-2 / NEC-4.2 deck (export_nec, export_nec_structure)",
    "engines/nec5.py": "NEC-5 deck (NEC5Engine.deck)",
    "engines/nec2.py": "the RP card spliced into export_nec's deck (pattern runs)",
    "nec5_station.py": "NEC-5 station deck, networks spelled (station_deck)",
    "ez_import.py": "the .ez listing (EzImport.nec_text), shown as Files > Source",
    "maa_import.py": "the .maa reading's internal deck (MaaImport.nec_text)",
    "simnec_export.py": "the NEC block inside a .ssn (export_ssn)",
    "simnec_import.py": "the .ssn reading's internal deck (_deck_text)",
}
# Card-shaped text that is not a deck: refusal or label strings.
EXEMPT = {
    "engines/opennec.py": "refusal sentences naming a card",
    "mw/networks/_spec.py": "validation messages naming a TL",
    "mw/networks/_reducer.py": "budget labels naming a TL",
    "nec_import.py": "reader messages and the ground word it reports",
}


def _card_modules() -> set[str]:
    out = set()
    for p in SRC.rglob("*.py"):
        if "frontend" in p.parts:
            continue
        if _CARD.search(p.read_text(encoding="utf-8")):
            out.add(p.relative_to(SRC).as_posix())
    return out


def test_every_module_that_emits_nec_cards_is_a_counted_writer():
    found = _card_modules()
    new = found - set(WRITER_MODULES) - set(EXEMPT)
    assert not new, (
        f"{sorted(new)} emit NEC card text but are not in the AK#2403 census: "
        "add them to docs/design/deck-writers.md and WRITER_MODULES here"
    )
    gone = (set(WRITER_MODULES) | set(EXEMPT)) - found
    assert not gone, f"{sorted(gone)} no longer emit card text: update the census"


def test_the_doc_names_every_writer_module_and_surface():
    text = DOC.read_text(encoding="utf-8")
    for mod in WRITER_MODULES:
        assert mod in text, f"{mod} is missing from {DOC.name}"
    for route in SERVED_TEXT_ROUTES | ENGINE_RUN_ROUTES:
        assert f"`{route}`" in text, f"{route} is missing from {DOC.name}"
    for path in FRONTEND_CALLERS:
        assert Path(path).name in text, f"{path} is missing from {DOC.name}"


# --- the server's routes ---------------------------------------------------------

# Routes that WRITE deck text on request and return it.
SERVED_TEXT_ROUTES = {"/export_nec", "/design_source", "/design_ssn"}
# Routes that return what an engine binary was given and printed.
ENGINE_RUN_ROUTES = {"/engine_io"}
_WRITER_SYMBOLS = {
    "nec_export",
    "nec4_export",
    "nec5_export",
    "ssn_export",
    "export_nec",
    "export_nec5",
    "export_ssn",
    "station_deck",
    "nec_text",
    "ez_source_view",
    "_source_text",
}


def _routes():
    tree = ast.parse((SRC / "web" / "server.py").read_text(encoding="utf-8"))
    funcs = {
        n.name: n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    def names(node):
        out = set()
        for x in ast.walk(node):
            if isinstance(x, ast.Name):
                out.add(x.id)
            elif isinstance(x, ast.Attribute):
                out.add(x.attr)
        return out

    def reach(name, seen):
        if name in seen:
            return set()
        seen.add(name)
        own = names(funcs[name])
        out = set(own)
        for c in own & set(funcs):
            out |= reach(c, seen)
        return out

    def returns_runs(node):
        return any(
            isinstance(x, ast.Dict)
            and any(isinstance(k, ast.Constant) and k.value == "runs" for k in x.keys)
            for x in ast.walk(node)
        )

    for n in tree.body:
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for d in n.decorator_list:
            if (
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and d.func.attr in ("get", "post")
                and d.args
                and isinstance(d.args[0], ast.Constant)
            ):
                yield d.args[0].value, reach(n.name, set()), returns_runs(n)


def test_the_routes_that_write_deck_text_are_the_counted_ones():
    writing = {r for r, used, _ in _routes() if used & _WRITER_SYMBOLS}
    assert writing == SERVED_TEXT_ROUTES, (
        "a route now writes deck text (or stopped): "
        f"{sorted(writing ^ SERVED_TEXT_ROUTES)} — update the AK#2403 census"
    )


def test_the_routes_that_return_engine_runs_are_the_counted_ones():
    runs = {r for r, _, has_runs in _routes() if has_runs}
    assert runs == ENGINE_RUN_ROUTES, sorted(runs ^ ENGINE_RUN_ROUTES)


def test_export_nec_offers_exactly_three_dialects_through_the_adapter_writers():
    src = (SRC / "web" / "server.py").read_text(encoding="utf-8")
    assert (
        'writers = {"nec2": ex.nec_export, "nec5": ex.nec5_export, '
        '"nec4": ex.nec4_export}'
    ) in src
    adapter = (SRC / "web" / "adapter.py").read_text(encoding="utf-8")
    # The app's NEC-5 download keeps the reducer refusal: no networks=True.
    start = adapter.index("    def nec5_export(req: dict)")
    end = adapter.find("\n    def ", start + 1)
    assert "networks=" not in adapter[start : end if end != -1 else None]


# --- Files > Source for an .ez is the importer's listing, today -------------------


def test_files_source_for_an_ez_serves_the_importers_listing():
    """Stage 4 swaps this for AK's labelled export deck; until then the
    Source tab shows `EzImport.nec_text` verbatim."""
    import antennaknobs.web.server as server
    from antennaknobs.ez_import import read_ez
    from tests.test_ez_import_1958 import DIPOLE, ez_file

    raw = ez_file(DIPOLE)
    assert server._SOURCE_LANGUAGE[".ez"] == "nec"
    shown = server._source_text("m.ez", raw.decode("latin-1"))
    assert shown == read_ez(raw, name="m.ez").nec_text
    # The other design files are their own text.
    for name in ("m.nec", "m.py", "m.ssn", "m.maa"):
        assert server._source_text(name, "CM x\nEN\n") == "CM x\nEN\n"


# --- the CLI -----------------------------------------------------------------------


def test_the_cli_export_command_has_three_dialects(capsys):
    from antennaknobs.cli import cli

    with pytest.raises(SystemExit):
        cli(["export", "--help"])
    out = capsys.readouterr().out
    assert "{nec2,nec4,nec5}" in out
    src = (SRC / "cli.py").read_text(encoding="utf-8")
    # The CLI's NEC-5 export spells networks (one frequency); the app's
    # download refuses them. Two behaviours behind one dialect name.
    assert "networks=True," in src


# --- the frontend ------------------------------------------------------------------

# Each frontend file that asks the server for deck text, and the routes.
FRONTEND_CALLERS = {
    "components/session/sessionActions.ts": {"/export_nec"},
    "components/session/useEngineFiles.ts": {
        "/design_source",
        "/design_ssn",
        "/engine_io",
    },
}


def test_the_frontend_asks_for_deck_text_in_the_counted_places():
    routes = SERVED_TEXT_ROUTES | ENGINE_RUN_ROUTES
    found: dict[str, set[str]] = {}
    for p in FRONTEND.rglob("*.ts*"):
        rel = p.relative_to(FRONTEND).as_posix()
        if "test" in rel or "fixtures" in rel or "__" in rel:
            continue
        text = p.read_text(encoding="utf-8")
        hit = {r for r in routes if f'"{r}"' in text}
        if hit:
            found[rel] = hit
    assert found == FRONTEND_CALLERS


# --- the writer entry points -------------------------------------------------------


def test_the_writer_entry_points_the_doc_lists_exist():
    from antennaknobs import ez_import, maa_import, nec5_station, simnec_import
    from antennaknobs import nec5_export, nec_export, simnec_export
    from antennaknobs.engines import nec2, nec5

    for mod, name in [
        (nec_export, "export_nec"),
        (nec_export, "export_nec_structure"),
        (nec_export, "_deck_text"),
        (nec_export, "_num"),
        (nec_export, "fit_card"),
        (nec5_export, "export_nec5"),
        (nec5_station, "station_deck"),
        (nec5_station, "_full"),
        (nec5, "_num"),
        (ez_import, "_fmt"),
        (ez_import, "ez_source_view"),
        (maa_import, "_fmt"),
        (simnec_export, "export_ssn"),
        (simnec_import, "_deck_text"),
    ]:
        assert callable(getattr(mod, name)), f"{mod.__name__}.{name}"
    assert callable(nec5.NEC5Engine.deck) and callable(nec2.NEC2Engine.deck)
    assert "nec_text" in ez_import.EzImport.__annotations__
    assert "nec_text" in maa_import.MaaImport.__annotations__
