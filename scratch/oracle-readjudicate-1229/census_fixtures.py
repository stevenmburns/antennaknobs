"""Census: committed licensed-NEC-5 printouts over Sommerfeld ground, rerun on
the unpatched x13 build and the patched oracle, against razor2p and bs2.

    OLD=/tmp/n5bin/nec5cl-x13-static NEW=~/antennas/nec5-oracle/nec5cl-oracle \
        python census_fixtures.py LIST.txt OUT.jsonl

LIST.txt holds one committed printout path per line (repo-relative). For each:

1. find the deck it was captured from (same stem, the same folder or a sibling
   `decks/`); a `.ge-1.` printout gets its deck's GE card rewritten to -1;
2. run the deck through OLD and NEW in a fresh directory each;
3. check OLD reproduces the committed printout (the deck and binary are the
   ones that made it), and measure how far NEW moves from it;
4. run momwire's NEC-5 drop-in (razor2p and bs2) on the same deck text.

Measured only from printouts (input/output). Nothing here is regenerated: the
committed fixtures are read, never written.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path.cwd()
OLD = os.environ["OLD"]
NEW = os.environ["NEW"]
NUM = r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[EeDd][-+]?\d+)?"


def find_deck(out: Path):
    name = out.name
    if name.startswith("N5_"):  # nec42_two_radius_crossing_2411: N5_<stem>.out
        name = name[3:]
    parts = name.split(".")
    for k in range(len(parts) - 1, 0, -1):
        stem = ".".join(parts[:k])
        dropped = parts[k:-1]
        for dd in (out.parent, out.parent.parent / "decks"):
            for ext in (".nec", ".NEC", ".nec5.nec"):
                p = dd / (stem + ext)
                if p.is_file() and p != out:
                    return p, ("ge-1" if "ge-1" in dropped else None)
    return None, None


def deck_text(deck: Path, transform):
    t = deck.read_text(errors="replace")
    if transform == "ge-1":
        t = re.sub(r"(?m)^(GE)([ ,]+)[-+]?\d+", r"\1\2-1", t, count=1)
    return t


def run_nec5(exe: str, text: str, timeout=900):
    with tempfile.TemporaryDirectory(prefix="n5c_") as td:
        Path(td, "model.nec").write_text(text, errors="replace")
        env = dict(os.environ, OMP_NUM_THREADS="4")
        t0 = time.perf_counter()
        try:
            subprocess.run(
                [exe],
                input="model.nec\nmodel.out\n\n",
                cwd=td,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None, timeout
        p = Path(td, "model.out")
        return (p.read_text(errors="replace") if p.is_file() else None), (
            time.perf_counter() - t0
        )


def _f(tok):
    try:
        return float(tok.replace("D", "E").replace("d", "e"))
    except ValueError:
        return None


def sections(text: str):
    """Yield (title, lines) for each '- - - TITLE - - -' section."""
    title, buf = None, []
    for line in text.splitlines():
        m = re.match(r"^\s+- - -+\s*(.*?)\s*-+ - -\s*$", line)
        if m and "ANGLES" not in line:
            if title is not None:
                yield title, buf
            title, buf = m.group(1).strip().upper(), []
        else:
            buf.append(line)
    if title is not None:
        yield title, buf


def parse(text: str):
    """Feed-point Z rows, segment currents, and TOTAL gain rows, in order."""
    z, cur, gain = [], [], []
    for title, lines in sections(text):
        if title.startswith("ANTENNA INPUT PARAMETERS"):
            for ln in lines:
                toks = ln.split()
                if len(toks) < 11 or not toks[0].isdigit():
                    continue
                v = [_f(t) for t in toks[-9:]]
                # V(2) I(2) Z(2) Y(2) P
                if v[4] is not None and v[5] is not None:
                    z.append(complex(v[4], v[5]))
                elif v[2] is not None and v[3] is not None:
                    z.append(("I", complex(v[2], v[3])))
        elif title.startswith("WIRE CURRENTS") or title.startswith("CURRENTS AND"):
            for ln in lines:
                toks = ln.split()
                if len(toks) == 10 and toks[0].isdigit():
                    v = [_f(t) for t in toks]
                    if None not in v:
                        cur.append(complex(v[6], v[7]))
        elif title.startswith("RADIATION PATTERNS"):
            for ln in lines:
                toks = ln.split()
                if len(toks) >= 5 and _f(toks[0]) is not None:
                    v = [_f(t) for t in toks[:5]]
                    if None not in v:
                        gain.append(v[4])
    return {"z": z, "cur": cur, "gain": gain}


def zrel(a, b):
    """max |a-b|/|b| over feed rows; None if not comparable."""
    if not a["z"] or len(a["z"]) != len(b["z"]):
        return None
    m = 0.0
    for x, y in zip(a["z"], b["z"], strict=True):
        if isinstance(x, tuple) or isinstance(y, tuple):
            if not (isinstance(x, tuple) and isinstance(y, tuple)):
                return None
            x, y = x[1], y[1]
        if abs(y) == 0:
            continue
        m = max(m, abs(x - y) / abs(y))
    return m


def currel(a, b):
    """max over segments |Ia-Ib| / max|Ib| (normalised to the peak current)."""
    if not a["cur"] or len(a["cur"]) != len(b["cur"]):
        return None
    pk = max(abs(y) for y in b["cur"]) or 1.0
    return max(abs(x - y) for x, y in zip(a["cur"], b["cur"], strict=True)) / pk


def gaindb(a, b):
    """max |dB| on TOTAL gain, rows within 30 dB of the peak."""
    if not a["gain"] or len(a["gain"]) != len(b["gain"]):
        return None
    pk = max(b["gain"])
    d = [abs(x - y) for x, y in zip(a["gain"], b["gain"], strict=True) if y > pk - 30]
    return max(d) if d else None


def momwire_printout(text: str, basis: str):
    from momwire.dropin.nec5._shell import render

    t0 = time.perf_counter()
    try:
        return render(text, basis=basis), time.perf_counter() - t0
    except Exception as e:  # noqa: BLE001 -- a census row, never fatal
        return f"EXC {type(e).__name__}: {e}", time.perf_counter() - t0


def metrics(a, b):
    return {"z": zrel(a, b), "cur": currel(a, b), "gain_db": gaindb(a, b)}


def one(rel_path: str):
    out = ROOT / rel_path
    rec = {"printout": rel_path}
    deck, tr = find_deck(out)
    if deck is None:
        rec["status"] = "no-deck"
        return rec
    rec["deck"] = str(deck.relative_to(ROOT))
    rec["transform"] = tr
    text = deck_text(deck, tr)
    committed = parse(out.read_text(errors="replace"))
    o_txt, rec["old_s"] = run_nec5(OLD, text)
    n_txt, rec["new_s"] = run_nec5(NEW, text)
    if o_txt is None or n_txt is None:
        rec["status"] = "nec5-failed"
        return rec
    old, new = parse(o_txt), parse(n_txt)
    rec["n_feed_rows"] = len(committed["z"])
    rec["n_cur"] = len(committed["cur"])
    rec["n_gain"] = len(committed["gain"])
    rec["old_vs_committed"] = metrics(old, committed)
    rec["new_vs_committed"] = metrics(new, committed)
    rec["new_vs_old"] = metrics(new, old)
    for basis in ("razor2p", "bs2"):
        txt, secs = momwire_printout(text, basis)
        rec[f"{basis}_s"] = secs
        mp = (
            parse(txt)
            if not txt.startswith("EXC")
            else {"z": [], "cur": [], "gain": []}
        )
        if not mp["z"]:
            rec[basis] = {
                "status": "refused-or-failed",
                "head": txt[:300] if txt.startswith("EXC") else None,
            }
            continue
        rec[basis] = {
            "vs_old": metrics(mp, old),
            "vs_new": metrics(mp, new),
        }
    rec["status"] = "ok"
    return rec


def main(list_path, out_path, workers=3):
    paths = [ln.strip() for ln in open(list_path) if ln.strip()]
    with open(out_path, "w") as fh, ProcessPoolExecutor(int(workers)) as ex:
        futs = {ex.submit(one, p): p for p in paths}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                r = f.result()
            except Exception as e:  # noqa: BLE001 -- record and continue
                r = {"printout": futs[f], "status": f"EXC {type(e).__name__}: {e}"}
            fh.write(json.dumps(r) + "\n")
            fh.flush()
            nv = r.get("new_vs_old", {}).get("z")
            print(
                f"[{i}/{len(paths)}] {r['status']:12s} dZ={nv} {r['printout']}",
                flush=True,
            )


if __name__ == "__main__":
    main(*sys.argv[1:])
