"""AK#896: run momwire over the public NEC corpus, in the corpus tool's own
report format so its `compare` can join the two engines.

    python scratch/896-census/census_momwire.py --src ~/nec5-timing/nec5 \
        --report ~/nec5-timing/check-momwire.jsonl

ONE DECK PER SUBPROCESS, and that is not ceremony. The first version of this
script called `run_deck` in-process, bounded only by a segment cap, on the
reasoning that a dense 4,000^2 complex matrix is about 256 MB. Run for real, it
reached **8.9 GB RSS** two minutes in and was still climbing when it was killed,
on a stretch of the corpus whose decks are all under the cap.

Whether that was one deck or an accumulation across many was never established
— and that is the point. In one process the two are indistinguishable from the
outside, so there is no bound to be had: the segment count is not the number of
unknowns, an `FR` sweep multiplies the work behind it, and a shared heap hides
which deck is responsible. A cap on deck SIZE bounds neither solve TIME nor
MEMORY. (Measured separately afterwards, `Bowtie.nec` — 5,328 segments across 29
frequencies — runs past 200 s at 1.9 GB on its own, so the slow tail is real
whatever the 8.9 GB was.)

So each deck now runs in a child process with a real wall timeout and an
address-space rlimit, exactly as the NEC-5 side runs its binary. A runaway deck
dies as a `crash` row with its exit code, and the census keeps going. The cost
is a 0.49 s interpreter start per deck (measured) — about 25 minutes over the
corpus, which is the price of being unable to bound an in-process solve.

Then, with the NEC-5 side's report from the same tree:

    python scripts/nec5_corpus/nec5_corpus.py compare \
        ~/nec5-timing/check-base.jsonl ~/nec5-timing/check-momwire.jsonl \
        --ignore-env --tol 1e-4

WHY THIS IS A SEPARATE SCRIPT. `nec5_corpus.py` is a single-file, stdlib-only,
frozen-and-signed release artifact (#1376); importing momwire into it would end
that. So this writes the SAME JSONL schema instead — a `{"_meta": ...}` header
line then one `{file, status, exit_code, wall_s, error, z}` object per deck —
and `compare` joins the two sides unmodified.

WHICH READER (AK#1515). momwire's NEC-5 one, `momwire.dropin.nec5`, because the
translated decks are NEC-5 decks. Until 2027-01-01 this script ran them through
`momwire.portal.run_deck`, which reads NEC-2: its EX card has no end selector,
so `EX 0 tag k 2`, the knot at the end of segment k and the way `translate`
spells a centre feed, drove the CENTRE of segment k, half a segment from where
NEC-5 drives it. Every row published before then carries that offset.
`--reader portal` still runs the old route, to measure it; nothing falls back
to it. A deck the NEC-5 reader refuses is a refusal, with its sentence.

WHICH DECKS. The TRANSLATED tree (`nec5/`), not the raw one, and that was the
opposite of the obvious choice when the reader was the NEC-2 portal. Measured
then, on one 150-deck sample, momwire answered 122/150
(81 %) after translation against 88/150 (59 %) before. The cause is `SY`: 680
raw decks carry 4nec2 symbolic variables and none of the translated ones do,
because `translate` expands them. Running raw would drop the corpus's most
heavily parameterised models and report that as a momwire limitation. Running
translated also makes the join exact by construction — the same bytes go into
both engines.

The cost, which the census states as its instrument's caveat rather than hiding:
roughly 11 decks in 150 answer BEFORE translation and not after, almost all
`LD <n> conductivity on a partial-wire segment range` on Cebik files. That is a
defect in our translator, not in momwire.

THE PRINTOUT PARSER follows the reader. The NEC-5 reader writes NEC-5's layout
(12 tokens, impedance at 7/8), which is `nec5_corpus._aip`, the function that
scores the NEC-5 side. The portal writes a NEC-2 printout (11 tokens, impedance
at 6/7), read by `antennaknobs.engines.nec2.NEC2Engine._parse_input_parameters`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import platform
import re
import subprocess
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts" / "nec5_corpus"))

# Segment cap, from the distribution: over the 3,076 translated decks the median
# is 89 segments, p99 is 1,428 and the maximum is 39,020 (Patch.nec). 4,000
# leaves 6 decks out, recorded as `over-cap` — which is NOT a momwire failure and
# must never be counted as one.
#
# It is a cheap PRE-FILTER and nothing more. It is decidable from the text before
# an engine is handed the deck, which is its only virtue; it does not bound
# memory (a sub-cap deck reached 8.9 GB) and it does not bound time. The rlimit
# and the timeout below are what actually bound a deck.
SEG_CAP = 4000

# Matches the NEC-5 side's `check --timeout` so the two columns are comparable.
TIMEOUT_S = 300.0

# Address-space ceiling per child. Generous enough that no deck is refused for
# being merely large, small enough that one runaway cannot take the box: this
# corpus ran against 46 GB of RAM, and a census that OOMs the machine loses every
# result it had not yet flushed.
MEM_GB = 6.0

_GW_RE = re.compile(r"^\s*GW\b", re.I)
_AIP_HEADER = "ANTENNA INPUT PARAMETERS"

# The two momwire front ends, and the basis the NEC-5 one is asked for. Named,
# not defaulted, so a change of momwire's own default cannot move the census.
READERS = ("nec5", "portal")
BASIS = "bs2"


def deck_segments(body: str) -> int:
    """Total GW segments, for the cap. Deliberately a text scan and not a parse:
    the cap has to be decidable BEFORE handing the deck to an engine that might
    spend a minute on it, and a deck too big to solve is often too odd to parse.
    """
    n = 0
    for line in body.splitlines():
        if not _GW_RE.match(line):
            continue
        toks = line.split()
        if len(toks) > 2:
            try:
                n += int(float(toks[2]))
            except ValueError:
                pass
    return n


def deck_feed(text: str, reader: str = "nec5") -> dict | None:
    """The first EX card's fed segment, and where each engine drives it
    (AK#1456). Both engines read the same translated bytes, so the fed segment
    is the same length on both; what differs is the point.

    `translate` spells a knot source as `EX 0 tag seg 2`, the end of segment
    `seg`, and NEC-5 drives that knot. So does momwire's NEC-5 reader, whatever
    the selector says (AK#1515), and the offset is 0. Its NEC-2 portal
    (``reader="portal"``) reads `(tag, seg)` only and drives the centre of
    segment `seg` (measured: `scratch/1456-fed-segments/probe_end_selector.py`):
    with the fourth field at 2 the two sources are half a segment apart, and any
    other value is recorded as read, with no offset claimed.

    None when the deck has no EX card; `resolved` is False when the EX tag is
    not on a literal GW card (a GR/GM copy, say), so no length is given.
    """
    cards = []
    for raw in text.splitlines():
        line = raw.strip().replace(",", " ")
        if len(line) >= 2 and line[:2].upper() in ("GW", "EX"):
            cards.append(line.split())
    ex = next((c for c in cards if c[0].upper() == "EX"), None)
    if ex is None or len(ex) < 4:
        return None
    try:
        tag, seg, field4 = int(float(ex[2])), int(float(ex[3])), int(float(ex[4]))
    except (IndexError, ValueError):
        return None
    out = {"tag": tag, "seg": seg, "field4": field4, "resolved": False}
    for c in cards:
        if c[0].upper() != "GW" or len(c) < 9:
            continue
        try:
            if int(float(c[1])) != tag:
                continue
            n = int(float(c[2]))
            x1, y1, z1, x2, y2, z2 = (float(v) for v in c[3:9])
        except ValueError:
            continue
        seg_len = math.dist((x1, y1, z1), (x2, y2, z2)) / max(n, 1)
        out.update(
            resolved=True,
            wire_segments=n,
            seg_len_m=seg_len,
            momwire_drives="as NEC-5" if reader == "nec5" else "centre of segment",
            nec5_drives="end of segment (knot)"
            if field4 == 2
            else f"end selector {field4}",
            offset_m=0.0 if reader == "nec5" else seg_len / 2 if field4 == 2 else None,
        )
        break
    return out


def printout_of(body: str, reader: str) -> tuple[str, str]:
    """``(printout, stderr text)`` of one deck through momwire's `reader`."""
    if reader == "portal":
        from momwire.portal import run_deck

        return run_deck(body)
    # What `python -m momwire.dropin.nec5 <deck> <printout>` does with a file's
    # text, without a second interpreter.
    from momwire.dropin.nec5._shell import render_files

    return render_files(body, basis=BASIS)[0], ""


def input_parameters(out: str, reader: str) -> list:
    """``[[tag, seg, R, X]]`` of the first frequency's input parameters."""
    if reader == "portal":
        from antennaknobs.engines.nec2 import NEC2Engine

        first = NEC2Engine._parse_input_parameters(out)[0]
        return [[t, s, z.real, z.imag] for t, s, z in first]
    from nec5_corpus import _aip

    return [list(r) for r in _aip(out)]


def run_one_in_process(body: str, reader: str = "nec5") -> dict:
    """One deck through momwire, scored in the corpus tool's status
    vocabulary so the two engines' reports are joinable. CHILD-SIDE: this runs
    inside the subprocess `run_one` spawns, which is what bounds it.

    `ok-no-source` is a real answer, not a failure: a plane-wave or
    geometry-only deck has nothing to print, and the NEC-5 side scores it the
    same way. Conflating it with `error` would invent disagreements out of decks
    on which both engines correctly said nothing.
    """
    rec: dict = {"status": "error", "exit_code": 0, "error": None, "z": []}
    t0 = time.perf_counter()
    # Advisories are census OUTPUT, not noise. momwire raises real ones on
    # corpus decks ("treat its impedance as indicative rather than predictive"),
    # and an engine that says so and is then scored as if it had said nothing is
    # being misreported. `record=True` is the only reading that works: an outer
    # catch_warnings without it records zero by construction.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            out, err = printout_of(body, reader)
        except BaseException as exc:  # noqa: BLE001 — a census survives any deck
            rec["status"] = "crash"
            rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
            rec["wall_s"] = round(time.perf_counter() - t0, 4)
            rec["advisories"] = _advisories(caught)
            return rec
    rec["wall_s"] = round(time.perf_counter() - t0, 4)
    rec["advisories"] = _advisories(caught)

    blob = out + ("\n" + err if err else "")
    if _AIP_HEADER in out:
        try:
            rec["z"] = input_parameters(out, reader)
        except Exception as exc:  # noqa: BLE001 — an unreadable section is a status
            rec["status"] = "no-impedance"
            rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
            return rec
        # An exact zero is not an impedance. It is a solve that produced no
        # current at the feed, and reporting it as `ok` filed three decks under
        # "degenerate, |Z| under 1 ohm" as though they were very small numbers
        # rather than no answer at all.
        #
        # Measured cause on 4nec2-models/Equations/Moxon.nec, whose EX card
        # carries a zero voltage: NEC-5 reads the same bytes, prints V = 1.0 and
        # returns 54.832+3.001j — NEC defaults a zero EX voltage to one volt.
        # The portal takes the zero literally, so the source drives nothing and
        # the printout carries 0 V, 0 A and 0 ohm. Given an explicit 1 V the same
        # deck solves normally (58.889+6.705j). So this is a DRIVE failure, not
        # a small impedance, and it gets a status that says so.
        z0 = complex(*rec["z"][0][2:4]) if rec["z"] else None
        if z0 is not None and abs(z0) < 1e-9:
            rec["status"] = "no-drive"
            rec["error"] = (
                f"feed ({rec['z'][0][0]}, {rec['z'][0][1]}) reports |Z| = "
                f"{abs(z0):.3g}: no current at the source"
                + (
                    f"; printed V = {_printed_volts(out, reader)}"
                    if _printed_volts(out, reader)
                    else ""
                )
            )
            return rec
        rec["status"] = "ok"
        return rec

    m = re.search(r"ERROR(?: -|:)?\s*(.+)", blob)
    if m:
        rec["status"] = "error"
        rec["error"] = m.group(1).strip()[:300]
    elif "no EX card" in blob or "EX" not in body.upper():
        rec["status"] = "ok-no-source"
    else:
        rec["status"] = "no-impedance"
        rec["error"] = "no ANTENNA INPUT PARAMETERS and no ERROR line"
    return rec


def run_one(path: Path, timeout: float, mem_gb: float, reader: str) -> dict:
    """PARENT-SIDE: one deck in its own bounded child.

    Returns a record whatever happens. A child that is killed by the wall clock
    is `timeout`; one killed by the address-space rlimit, by the OOM killer, or
    by a segfault is `crash` with its exit code — all of which are answers about
    the deck, and none of which may take the census down with them.
    """
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--one",
                str(path),
                "--mem-gb",
                str(mem_gb),
                "--reader",
                reader,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "exit_code": 0,
            "error": f"no answer in {timeout:g} s",
            "z": [],
            "wall_s": round(time.perf_counter() - t0, 4),
            "advisories": [],
        }
    wall = round(time.perf_counter() - t0, 4)
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            rec = json.loads(proc.stdout.strip().splitlines()[-1])
            rec["wall_s"] = wall  # the parent's clock includes interpreter start
            return rec
        except (ValueError, IndexError):
            pass
    tail = (proc.stderr or proc.stdout or "").strip().splitlines()
    return {
        "status": "crash",
        "exit_code": proc.returncode,
        "error": (tail[-1][:300] if tail else f"exit {proc.returncode}, no output"),
        "z": [],
        "wall_s": wall,
        "advisories": [],
    }


def _printed_volts(printout: str, reader: str) -> str:
    """The source voltage the printout actually carries, for a `no-drive` row —
    the difference between "the solver failed" and "the deck asked for 0 V"."""
    try:
        chunk = printout.split(_AIP_HEADER)[1]
    except IndexError:
        return ""
    # NEC-5's row carries one more column, the node, before the voltage.
    width, v = (11, 2) if reader == "portal" else (12, 3)
    for line in chunk.splitlines():
        t = line.split()
        if len(t) == width and t[0].lstrip("-").isdigit():
            return f"{t[v]} {t[v + 1]}"
    return ""


def _advisories(caught) -> list:
    """Advisory class names with counts — the class is the fact, the prose is
    long and identical every time."""
    out: dict[str, int] = {}
    for w in caught:
        name = getattr(w.category, "__name__", str(w.category))
        out[name] = out.get(name, 0) + 1
    return [[k, v] for k, v in sorted(out.items())]


def _momwire_basis(reader: str) -> dict:
    """WHICH BASIS answered, read rather than assumed. The NEC-5 reader is
    asked for `BASIS` by name and prints it on line 2 of every printout, which
    is checked here; what follows is about the portal.

    "momwire" alone does not identify a solver: the portal's roster carries
    seven, from a degree-1 B-spline to a NEC-closest sinusoidal, and they do not
    agree with each other by design. A census that says only "momwire" has named
    the package and not the instrument.

    The portal stamps its choice on the banner as a SUFFIX — `+bs1`, `+hm`,
    `+sin` and so on — and the default `bspline` entry's suffix is the empty
    string, so the absence of a suffix is itself the answer. That is read here
    rather than inferred: the banner from a probe deck is matched against
    `portal._BANNER_SUFFIXES`, and the resulting name is looked up in
    `deck.BASES` for the solver class and its bound kwargs. The degree comes
    from the class signature when the roster does not bind one, which is how
    `bspline` resolves to degree 2 without anyone writing "2" down.
    """
    import inspect

    from momwire import deck

    if reader == "nec5":
        probe = (
            "CM basis probe\nCE\nGW 1 10 0 0 -2.5 0 0 2.5 0.001\nGE 0\n"
            "FR 0 1 0 0 30.0 0\nEX 0 1 5 2 1.0 0.0\nXQ\nEN\n"
        )
        banner = printout_of(probe, reader)[0].splitlines()[1].strip()
        if BASIS not in banner.split():
            raise SystemExit(f"asked for {BASIS!r}, and line 2 says {banner!r}")
        cls, bound = deck.BASES[BASIS]
        degree = bound.get(
            "degree", inspect.signature(cls.__init__).parameters["degree"].default
        )
        return {
            "name": BASIS,
            "banner": banner,
            "solver": f"{cls.__module__}.{cls.__qualname__}",
            "bound_kwargs": dict(bound),
            "degree": degree,
            "label": f"momwire {BASIS} (B-spline, d={degree})",
        }

    from momwire.portal import run_deck
    from momwire.portal._portal import _BANNER_SUFFIXES

    probe = (
        "CM basis probe\nCE\nGW 1 11 0 0 -2.5 0 0 2.5 0.001\nGE 0\n"
        "FR 0 1 0 0 30.0 0\nEX 0 1 6 0 1.0 0.0\nXQ\nEN\n"
    )
    banner = next(
        (ln for ln in run_deck(probe)[0].splitlines() if "VERSION:" in ln), ""
    ).strip()
    # Longest suffix first: "" matches everything, so it must be tried last.
    name = next(
        (
            n
            for n, suf in sorted(_BANNER_SUFFIXES.items(), key=lambda kv: -len(kv[1]))
            if suf and banner.endswith(suf)
        ),
        "bspline",
    )
    entry = deck.BASES.get(name)
    info = {"name": name, "banner": banner}
    if entry:
        cls, bound = entry
        info["solver"] = f"{cls.__module__}.{cls.__qualname__}"
        info["bound_kwargs"] = dict(bound)
        sig = inspect.signature(cls.__init__).parameters
        deg = bound.get("degree")
        if deg is None and "degree" in sig:
            deg = sig["degree"].default
        info["degree"] = deg
        if name == "bspline" and deg == 2:
            info["label"] = "momwire bs2 (B-spline, d=2)"
        else:
            info["label"] = f"momwire {name}" + (f" (d={deg})" if deg else "")
    return info


def _momwire_provenance() -> dict:
    """WHICH momwire answered, resolved three ways rather than one.

    `momwire.__version__` does not exist — the first run of this census recorded
    a literal "?" into the artifact that is supposed to BE the provenance record,
    which is the one field a census cannot afford to shrug at. So: the installed
    distribution version, the path actually imported, and — when that path is the
    submodule working tree rather than site-packages — the submodule's commit and
    whether it was dirty. A wheel install says so by having no commit.
    """
    import importlib.metadata as md
    import subprocess

    import momwire

    path = Path(momwire.__file__).resolve()
    info: dict = {"import_path": str(path)}
    try:
        info["distribution"] = md.version("momwire")
    except md.PackageNotFoundError:
        info["distribution"] = None
    # src/momwire/__init__.py -> the repo root two levels up
    repo = path.parents[2]
    info["editable_from_checkout"] = (repo / ".git").exists()
    if info["editable_from_checkout"]:

        def git(*a):
            try:
                return subprocess.run(
                    ["git", "-C", str(repo), *a],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
            except (OSError, subprocess.CalledProcessError):
                return None

        info["commit"] = git("rev-parse", "--short", "HEAD")
        info["describe"] = git("describe", "--tags", "--always")
        info["dirty"] = bool(git("status", "--porcelain"))
    return info


def environment_meta(jobs: int, reader: str) -> dict:
    return {
        "engine": "momwire",
        "reader": reader,
        "basis": _momwire_basis(reader),
        "momwire": _momwire_provenance(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "jobs": jobs,
        "thread_env": {
            k: os.environ.get(k)
            for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
        },
        "seg_cap": SEG_CAP,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--src", default=str(Path.home() / "nec5-timing" / "nec5"))
    ap.add_argument("--report", default="check-momwire.jsonl")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--timeout", type=float, default=TIMEOUT_S)
    ap.add_argument("--cap", type=int, default=SEG_CAP)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default=None)
    ap.add_argument("--mem-gb", type=float, default=MEM_GB)
    ap.add_argument(
        "--reader",
        choices=READERS,
        default="nec5",
        help="momwire's front end: its NEC-5 reader (default), or the NEC-2 "
        "portal this census used before AK#1515, half a segment off at a knot",
    )
    ap.add_argument(
        "--one",
        default=None,
        help="CHILD MODE: solve this one deck, print its record as JSON, exit",
    )
    a = ap.parse_args(argv)

    if a.one:
        # The bound that the segment cap could not provide. RLIMIT_AS makes an
        # over-large allocation raise MemoryError inside the child instead of
        # the kernel choosing a victim process on a loaded box.
        try:
            import resource

            cap = int(a.mem_gb * (1 << 30))
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
        except (ImportError, ValueError, OSError):
            pass  # not POSIX, or the limit is already lower — the timeout still holds
        body = Path(a.one).read_text(encoding="latin-1", errors="replace")
        print(json.dumps(run_one_in_process(body, a.reader)))
        return 0

    from nec5_corpus import _is_deck_name

    src = Path(a.src).expanduser()
    decks = [
        p
        for p in sorted(src.rglob("*"))
        if p.is_file() and _is_deck_name(p.name) and p.name != "LICENSES.md"
    ]
    if a.only:
        decks = [p for p in decks if a.only in p.as_posix()]
    if a.limit:
        decks = decks[: a.limit]

    # Pin the engine to one thread per worker, or the per-deck wall times are
    # uninterpretable — the same discipline `check` carries as `timing_valid`.
    pinned = {}
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        if k not in os.environ:
            os.environ[k] = "1"
            pinned[k] = "1"
    timing_valid = a.jobs * 1 <= (os.cpu_count() or 1)

    out = open(a.report, "w", encoding="utf-8")
    out.write(
        json.dumps(
            {
                "_meta": {
                    "tool": "census_momwire.py",
                    "version": "2.0",
                    "step": "check",
                    "exe": "momwire.dropin.nec5"
                    if a.reader == "nec5"
                    else "momwire.portal.run_deck",
                    "platform": sys.platform,
                    "timeout_s": a.timeout,
                    "timing_valid": timing_valid,
                    "src": str(src),
                    "pinned": pinned,
                    "environment": environment_meta(a.jobs, a.reader),
                    "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
            }
        )
        + "\n"
    )

    counts: dict[str, int] = {}
    errors: dict[str, int] = {}
    advis: dict[str, int] = {}
    t0 = time.perf_counter()

    def one(p: Path) -> dict:
        text = p.read_text(encoding="latin-1", errors="replace")
        segs = deck_segments(text)
        if segs > a.cap:
            rec = {
                "status": "over-cap",
                "exit_code": 0,
                "error": f"{segs} segments over the {a.cap} cap",
                "z": [],
                "wall_s": 0.0,
                "advisories": [],
            }
        else:
            rec = run_one(p, a.timeout, a.mem_gb, a.reader)
        rec["file"] = p.relative_to(src).as_posix()
        rec["segments"] = segs
        rec["feed"] = deck_feed(text, a.reader)
        return rec

    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
        for i, rec in enumerate(pool.map(one, decks), 1):
            counts[rec["status"]] = counts.get(rec["status"], 0) + 1
            if rec.get("error"):
                key = re.sub(r"[-+]?\d+(\.\d+)?", "N", rec["error"])[:80]
                errors[key] = errors.get(key, 0) + 1
            for name, n in rec.get("advisories", []):
                advis[name] = advis.get(name, 0) + n
            out.write(json.dumps(rec) + "\n")
            # Flush every row. `pool.map` yields IN ORDER, so one slow deck
            # holds the writer while later workers race ahead — `Parab50.nec`
            # blocked it for two and a half minutes on the first real run, and
            # a fifteen-minute census that dies at minute fourteen with a
            # buffered file has written nothing at all.
            out.flush()
            if i % 200 == 0:
                print(f"  {i}/{len(decks)}  {counts}", flush=True)
    out.close()

    print(f"\n{len(decks)} decks in {time.perf_counter() - t0:.0f} s: {counts}")
    if advis:
        print("\nadvisories, by class:")
        for k, v in sorted(advis.items(), key=lambda kv: -kv[1]):
            print(f"  {v:5d}  {k}")
    if errors:
        print("\nrefusals and errors, by message:")
        for k, v in sorted(errors.items(), key=lambda kv: -kv[1])[:25]:
            print(f"  {v:5d}  {k}")
    print(f"\nreport: {a.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
