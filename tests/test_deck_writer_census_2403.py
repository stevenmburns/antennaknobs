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
    "ez_import.py": "the .ez reading's internal deck (EzImport.nec_text); no surface",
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
    "_ez_source",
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
    # Stage 3: every download spells a network at its one frequency, and
    # hosted, its measuring solve runs only under the server's solve gate.
    for writer in ("nec_export", "nec4_export", "nec5_export"):
        start = adapter.index(f"    def {writer}(req: dict, cancel=None)")
        end = adapter.find("\n    def ", start + 1)
        body = adapter[start : end if end != -1 else None]
        assert "networks=True" in body
        assert "cancel=cancel" in body and "require_gate=_HOSTED" in body


# --- Files > Source for an .ez is AK's export deck (stage 4) ----------------------


def test_files_source_for_an_ez_is_the_export_deck_never_the_listing():
    """Stage 4: the Source tab shows the export deck of the file's dialect
    through the same adapter writers `/export_nec` calls, labelled as AK's,
    and no route reaches the importer's internal text. The behaviour is
    pinned in tests/test_files_source_ez_2403.py."""
    import antennaknobs.web.server as server
    from antennaknobs import ez_import

    assert ".ez" not in server._SOURCE_LANGUAGE
    assert not hasattr(ez_import, "ez_source_view")
    assert not hasattr(server, "_source_text")
    src = (SRC / "web" / "server.py").read_text(encoding="utf-8")
    (fn,) = [
        n
        for n in ast.parse(src).body
        # Async since stage 3: its measuring solve awaits the solve gate.
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name == "_ez_source"
    ]
    # The names its code uses (its docstring may mention the listing).
    used = {x.id for x in ast.walk(fn) if isinstance(x, ast.Name)} | {
        x.attr for x in ast.walk(fn) if isinstance(x, ast.Attribute)
    }
    assert "_deck_writers" in used and "_gated_deck_write" in used
    assert not used & {"nec_text", "read_ez", "ez_import"}
    assert (
        set(server._DECK_WORDS)
        == set(server._DECK_SUFFIX)
        == {
            "nec2",
            "nec4",
            "nec5",
        }
    )


# --- the CLI -----------------------------------------------------------------------


def test_the_cli_export_command_has_three_dialects(capsys):
    from antennaknobs.cli import cli

    with pytest.raises(SystemExit):
        cli(["export", "--help"])
    out = capsys.readouterr().out
    assert "{nec2,nec4,nec5}" in out
    src = (SRC / "cli.py").read_text(encoding="utf-8")
    # Every dialect of the CLI's export spells networks (one frequency), as
    # the app's downloads do (stage 3).
    assert src.count("networks=True") == 2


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
    from antennaknobs import deck_numbers, nec5_export, nec_export, simnec_export
    from antennaknobs.engines import nec2, nec5

    for mod, name in [
        (nec_export, "export_nec"),
        (nec_export, "export_nec_structure"),
        (nec_export, "_deck_text"),
        (nec_export, "fit_card"),
        (nec5_export, "export_nec5"),
        (nec5_station, "station_deck"),
        (nec5_station, "_full"),
        (nec5, "_num"),  # one line: deck_numbers.field(style="E")
        (deck_numbers, "field"),
        (ez_import, "_fmt"),
        (ez_import, "export_dialect"),
        (maa_import, "_fmt"),
        (simnec_export, "export_ssn"),
        (simnec_import, "_deck_text"),
    ]:
        assert callable(getattr(mod, name)), f"{mod.__name__}.{name}"
    assert callable(nec5.NEC5Engine.deck) and callable(nec2.NEC2Engine.deck)
    assert "nec_text" in ez_import.EzImport.__annotations__
    assert "nec_text" in maa_import.MaaImport.__annotations__


# --- stage 2: no numeric field longer than 20 characters, from any writer -------------
# The licensed NEC-5 and NEC-4.2 read the first 20 characters of a field and
# say nothing (AK#2402). `deck_numbers.field` is the one formatter; this walks
# every deck every writer emits for the catalog, the `.ez` fixtures and the
# network shapes and measures the widest field.

_NUMBER = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eEdD][+-]?\d+)?$")
GROUND = ("finite", 13.0, 0.005)
# The design whose station deck once held a 21-character field (stage 1).
HOLE = "cat.wire.efhw_autotransformer"
# Every STRIDE-th catalog design (plus HOLE, and every invented shape).
STRIDE = {"nec5-networks": 8, "engine-nec2": 4, "engine-nec42": 4, "engine-nec5": 4}


def _wide_fields(text: str) -> list[str]:
    out = []
    for ln in text.splitlines():
        toks = ln.split()
        if (
            not toks
            or toks[0][:2] in ("CM", "CE")
            or not re.fullmatch(r"[A-Z][A-Z0-9]", toks[0])
        ):
            continue
        out += [t for t in toks[1:] if _NUMBER.match(t) and len(t) > 20]
    return out


def _invented_builders():
    """The stage-1 network shapes, in this file's own words (invented)."""
    from types import MappingProxyType

    from antennaknobs.builder import AntennaBuilder
    from antennaknobs.network import (
        TL,
        Driven,
        Load,
        Network,
        PortOnWire,
        PortVirtual,
        Shunt,
        Wire,
    )
    from antennaknobs.station import l_network_tuner, t_network_tuner

    half = 299.792458 / 14.2 / 4 * 0.96

    def make(wires, network=None):
        class B(AntennaBuilder):
            default_params = MappingProxyType({"freq": 14.2})

            def build_wires(self):
                return list(wires)

            def build_network(self):
                return network

        b = B()
        b.freq = 14.2
        return b

    def dipole(**kw):
        return Wire((0, -half, 10.0), (0, half, 10.0), 21, name="feed", **kw)

    def tuned(box):
        from antennaknobs.network import Instance

        return Network(
            ports={"feed": PortOnWire("feed"), "rig": PortVirtual("rig")},
            branches=[Instance("match", box, rig="rig", out="feed")],
            sources=[Driven(port="rig", voltage=1 + 0j)],
        )

    feed = {"feed": PortOnWire("feed")}
    return {
        "plain": make([dipole(ex=1 + 0j)]),
        # The AK#2402 shape: a series capacitor of 21 characters at repr.
        "series_c": make(
            [dipole()],
            Network(
                ports=feed,
                branches=[Load(port="feed", c=5.310000009139948e-11)],
                sources=[Driven(port="feed", voltage=1 + 0j)],
            ),
        ),
        "tl_stub": make(
            [dipole()],
            Network(
                ports={**feed, "rig": PortVirtual("rig"), "far": PortVirtual("far")},
                branches=[
                    TL(a="rig", b="feed", z0=50.0, length=3.0),
                    TL(a="feed", b="far", z0=600.0, length=1.7),
                    Shunt(port="far", l=0.0),
                ],
                sources=[Driven(port="rig", voltage=1 + 0j)],
            ),
        ),
        "l_tuner": make([dipole()], tuned(l_network_tuner(1.2, 150.0))),
        "t_tuner": make([dipole()], tuned(t_network_tuner(200.0, 250.0, 1.5))),
    }


def _catalog_builders():
    import importlib

    from antennaknobs.cli import list_builtin_designs

    return {
        f"cat.{d}": importlib.import_module(f"antennaknobs.designs.{d}").Builder
        for d in list_builtin_designs()
    }


def _writer_decks(key: str):
    """{design: deck text} for one writer, every design it can write."""
    from antennaknobs.engines import nec2 as e2
    from antennaknobs.engines import nec5 as e5
    from antennaknobs.engines import nec42 as e42
    from antennaknobs.nec5_export import export_nec5
    from antennaknobs.nec_export import export_nec

    rp = (31, 73, 2.903225806451613, 4.9999999999)
    out = {}
    for i, (name, fac) in enumerate(
        {**_catalog_builders(), **_invented_builders()}.items()
    ):

        def build(f=fac):
            return f() if isinstance(f, type) else f

        writers = {
            "nec2": lambda: export_nec(build(), ground=GROUND, include_rp=False),
            "nec42": lambda: export_nec(
                build(), ground=GROUND, include_rp=False, dialect="nec42"
            ),
            "nec5": lambda name=name: export_nec5(
                build(), ground=GROUND, design=name, rung="d", ground_name="g"
            ),
            "nec5-networks": lambda name=name: export_nec5(
                build(),
                ground=GROUND,
                design=name,
                rung="d",
                ground_name="g",
                networks=True,
            ),
            "engine-nec2": lambda: e2.NEC2Engine(
                build(), ground=GROUND, nec2_exe="/bin/true"
            ).deck(14.2, rp=rp),
            "engine-nec42": lambda: e42.NEC42Engine(
                build(), ground=GROUND, nec42_exe="/bin/true"
            ).deck(14.2, rp=rp),
            "engine-nec5": lambda: e5.NEC5Engine(
                build(), ground=GROUND, require_exe=False
            ).deck([14.2], rp=rp),
        }
        # An engine deck and a station deck cost a model build: every STRIDE-th design and
        # every invented shape (the exporters run on all of them).
        if (
            key in STRIDE
            and name.startswith("cat.")
            and i % STRIDE[key]
            and name != HOLE
        ):
            continue
        try:
            out[name] = writers[key]()
        except Exception:  # noqa: BLE001 - any refusal writes no deck
            pass
    return out


@pytest.mark.parametrize(
    ("key", "at_least"),
    [
        ("nec2", 60),
        ("nec42", 60),
        ("nec5", 60),
        ("nec5-networks", 12),
        ("engine-nec2", 15),
        ("engine-nec42", 15),
        ("engine-nec5", 15),
    ],
)
def test_no_deck_writer_emits_a_numeric_field_over_20_characters(key, at_least):
    decks = _writer_decks(key)
    assert len(decks) >= at_least, len(decks)  # the census measured something
    wide = {n: w[:3] for n, t in decks.items() if (w := _wide_fields(t))}
    assert not wide, wide


def test_no_ez_or_maa_listing_has_a_numeric_field_over_20_characters():
    """The `.ez` fixtures under tests/ (EZNEC-written, one of which carries
    `1.6699999832781032e-05`, 22 characters at repr), invented ones with the
    other long shapes, and an invented `.maa` whose coordinate spells 21."""
    from antennaknobs.ez_import import read_ez
    from antennaknobs.maa_import import read_maa
    from tests.test_ez_import_1958 import DIPOLE, ez_file
    from tests.test_maa_import_1897 import maa

    raws = {p.name: p.read_bytes() for p in sorted(ROOT.glob("tests/**/*.ez"))}
    assert len(raws) >= 7
    raws["series_c"] = ez_file(
        DIPOLE,
        loads=({"wire": 1, "pct": 50.0, "rlc": ("S", 0.0, 0.0, 5.31e-11, 0.0)},),
        load_type="R",
    )
    wide = {}
    for name, raw in raws.items():
        for reading in ("nec2", "nec4", "nec5"):
            text = read_ez(raw, name=name, reading=reading).nec_text
            if w := _wide_fields(text):
                wide[f"{name}:{reading}"] = w[:3]
    ugly = maa(["-0.000123456789012345,\t-5.17,\t3.0,\t0.0,\t5.17,\t3.0,\t0.001,\t-1"])
    text = read_maa(ugly).nec_text
    assert "-0.000123456789012345" not in text  # the reading did see the 21
    wide["maa"] = _wide_fields(text)
    assert not {k: v for k, v in wide.items() if v}, wide
