"""AK#2403 stage 2: byte-identity of every deck surface before / after the
one number formatter (`deck_numbers.field`).

    PYTHONPATH=src python scratch/2403-deck-writers/byte_identity.py snap OUT.json
    python scratch/2403-deck-writers/byte_identity.py cmp BEFORE.json AFTER.json

`snap` writes, for every catalog design and every stage-1 invented network
shape, the text of: the NEC-2 and NEC-4.2 engine decks (with and without an
RP pattern card), the NEC-5 engine deck (same), the exporters (nec2 / nec42 /
nec5 / nec5 with networks), and the three `/export_nec` downloads through the
real route (TestClient). A refusal is recorded as its sentence. `cmp` lists
every key whose text differs and, for each, whether the change is confined to
fields that were over 20 characters before (the only change allowed).
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get("AK_SRC", str(HERE.parents[1] / "src")))
sys.path.insert(0, str(HERE.parents[1] / "tests"))
sys.path.insert(0, str(HERE))

import antennaknobs  # noqa: E402  (before `baseline`, which prepends its own src)

print("antennaknobs from", antennaknobs.__file__)

RP = (19, 37, 5.0, 10.0)
RP_FRAC = (31, 73, 2.903225806451613, 4.9999999999)
GROUND = ("finite", 13.0, 0.005)
_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eEdD][+-]?\d+)?$")


def shapes():
    from antennaknobs.cli import list_builtin_designs

    out = {}
    for d in list_builtin_designs():
        cls = importlib.import_module(f"antennaknobs.designs.{d}").Builder
        out[f"cat.{d}"] = (cls, GROUND)
    import baseline

    for k, (fac, g) in baseline.invented().items():
        out[k] = (fac, g)
    return out


def snap(out_path: str) -> None:
    import baseline
    from fastapi.testclient import TestClient

    from antennaknobs.engines import nec2 as e2
    from antennaknobs.engines import nec5 as e5
    from antennaknobs.engines import nec42 as e42
    from antennaknobs.nec5_export import export_nec5
    from antennaknobs.nec_export import export_nec
    from antennaknobs.web.server import app

    client = TestClient(app)
    res: dict[str, str] = {}

    def attempt(key, fn):
        try:
            res[key] = fn()
        except Exception as exc:  # noqa: BLE001 - a refusal is a recorded cell
            res[key] = f"REFUSED {type(exc).__name__}: {exc}"[:300]

    for name, (fac, g) in shapes().items():
        g5 = None if g in (None, "free") else g
        attempt(
            f"{name}|export|nec2", lambda: export_nec(fac(), ground=g, include_rp=False)
        )
        attempt(
            f"{name}|export|nec42",
            lambda: export_nec(fac(), ground=g, include_rp=False, dialect="nec42"),
        )
        attempt(
            f"{name}|export|nec5",
            lambda: export_nec5(
                fac(), ground=g5, design=name, rung="d", ground_name="g"
            ),
        )
        attempt(
            f"{name}|export|nec5net",
            lambda: export_nec5(
                fac(), ground=g5, design=name, rung="d", ground_name="g", networks=True
            ),
        )
        for rpname, rp in (("xq", None), ("rp", RP), ("rpfrac", RP_FRAC)):
            attempt(
                f"{name}|engine|nec2|{rpname}",
                lambda: e2.NEC2Engine(fac(), ground=g, nec2_exe="/bin/true").deck(
                    14.2, rp=rp
                ),
            )
            attempt(
                f"{name}|engine|nec42|{rpname}",
                lambda: e42.NEC42Engine(fac(), ground=g, nec42_exe="/bin/true").deck(
                    14.2, rp=rp
                ),
            )
            attempt(
                f"{name}|engine|nec5|{rpname}",
                lambda: e5.NEC5Engine(fac(), ground=g5, require_exe=False).deck(
                    [14.2], rp=rp
                ),
            )
        if name.startswith("cat."):
            for dia in ("nec2", "nec4", "nec5"):
                r = client.post(
                    "/export_nec", json={"geometry": name[4:], "dialect": dia}
                )
                res[f"{name}|download|{dia}"] = (
                    r.text if r.status_code == 200 else f"HTTP {r.status_code}"
                )
    from antennaknobs.ez_import import read_ez

    for k, raw in baseline.ez_shapes().items():
        for reading in ("nec2", "nec4", "nec5"):
            attempt(
                f"{k}|ez|{reading}",
                lambda: read_ez(raw, name=f"{k}.ez", reading=reading).nec_text,
            )
    Path(out_path).write_text(json.dumps(res, indent=0))
    ok = sum(1 for v in res.values() if not v.startswith(("REFUSED", "HTTP")))
    print(f"{len(res)} cells, {ok} wrote text")


def over20(text: str) -> int:
    n = 0
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s[:2] in ("CM", "CE"):
            continue
        n += sum(1 for t in s.split()[1:] if _NUM.match(t) and len(t) > 20)
    return n


def _wide(line: str) -> bool:
    return over20(line) > 0


def cmp(a_path: str, b_path: str) -> int:
    """Identical cells by surface, and every differing LINE must carry a
    field over 20 characters in the BEFORE text (the only allowed change)."""
    a = json.loads(Path(a_path).read_text())
    b = json.loads(Path(b_path).read_text())
    assert a.keys() == b.keys(), "different cell sets"
    per: dict[str, list[int]] = {}
    bad = []
    for k, before in a.items():
        surface = "|".join(k.split("|")[1:3])
        row = per.setdefault(surface, [0, 0, 0])  # cells, wrote text, identical
        row[0] += 1
        row[1] += not before.startswith(("REFUSED", "HTTP"))
        if before == b[k]:
            row[2] += 1
            continue
        la, lb = before.splitlines(), b[k].splitlines()
        if len(la) != len(lb) or any(
            x != y and not _wide(x) for x, y in zip(la, lb, strict=True)
        ):
            bad.append(k)
        print("DIFF", k, f"(>20-char fields before: {over20(before)})")
    print("surface            cells  wrote  identical")
    for s, (n, w, i) in sorted(per.items()):
        print(f"{s:18s} {n:5d} {w:6d} {i:10d}")
    tot = [sum(r[i] for r in per.values()) for i in range(3)]
    print(f"TOTAL              {tot[0]:5d} {tot[1]:6d} {tot[2]:10d}")
    for k in bad:
        print("UNEXPECTED (a changed line had no >20-char field before)", k)
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1] == "snap":
        snap(sys.argv[2])
    else:
        raise SystemExit(cmp(sys.argv[2], sys.argv[3]))
