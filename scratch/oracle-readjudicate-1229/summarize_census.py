"""Summarise census_fixtures.jsonl into markdown tables.

python summarize_census.py census_fixtures.jsonl
"""

import json
import sys
from collections import defaultdict

REPRO_Z = 2e-4  # five printed digits: a deck/binary that reproduces reads <= this


def g(r, *ks):
    for k in ks:
        if r is None:
            return None
        r = r.get(k)
    return r


def f(x, pct=True):
    if x is None:
        return "—"
    return f"{100 * x:.3g} %" if pct else f"{x:.3g}"


def main(path):
    rows = [json.loads(ln) for ln in open(path)]
    status = defaultdict(int)
    for r in rows:
        status[r["status"]] += 1
    print(f"Printouts examined: {len(rows)}; status: {dict(status)}\n")
    ok = [r for r in rows if r["status"] == "ok"]
    repro = [r for r in ok if (g(r, "old_vs_committed", "z") or 0) <= REPRO_Z]
    notrep = [r for r in ok if r not in repro]
    print(
        f"Old x13 rerun reproduces the committed feed table (<= {REPRO_Z:g}): "
        f"{len(repro)} of {len(ok)}\n"
    )
    if notrep:
        print("Not reproduced by the x13 rerun (deck or capture binary differs):\n")
        for r in notrep:
            print(
                f"- `{r['printout']}`: old-vs-committed dZ {f(g(r, 'old_vs_committed', 'z'))}, "
                f"new-vs-old dZ {f(g(r, 'new_vs_old', 'z'))}"
            )
        print()

    moved = [
        r
        for r in ok
        if (g(r, "new_vs_committed", "z") or 0) > REPRO_Z
        or (g(r, "new_vs_committed", "cur") or 0) > 1e-4
        or (g(r, "new_vs_committed", "gain_db") or 0) > 0.01
    ]
    print(
        f"Committed printouts the patched oracle would change "
        f"(Z > {REPRO_Z:g} rel, or currents > 1e-4 of peak, or gain > 0.01 dB): "
        f"{len(moved)} of {len(ok)}\n"
    )
    print(
        "| printout | rows | Z new vs committed | I new vs committed | gain dB | "
        "razor2p→old | razor2p→new | bs2→old | bs2→new |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in sorted(moved, key=lambda r: -(g(r, "new_vs_committed", "z") or 0)):
        print(
            f"| `{r['printout'].replace('momwire/tests/fixtures/', 'mw:')}` | {r['n_feed_rows']} "
            f"| {f(g(r, 'new_vs_committed', 'z'))} | {f(g(r, 'new_vs_committed', 'cur'))} "
            f"| {f(g(r, 'new_vs_committed', 'gain_db'), False)} "
            f"| {f(g(r, 'razor2p', 'vs_old', 'z'))} | {f(g(r, 'razor2p', 'vs_new', 'z'))} "
            f"| {f(g(r, 'bs2', 'vs_old', 'z'))} | {f(g(r, 'bs2', 'vs_new', 'z'))} |"
        )
    print()

    # razor2p distance: shrink / grow / same, over all decks it serves
    cnt = defaultdict(int)
    for r in ok:
        a, b = g(r, "razor2p", "vs_old", "z"), g(r, "razor2p", "vs_new", "z")
        if a is None or b is None:
            cnt["razor2p not comparable"] += 1
        elif abs(a - b) <= 1e-6:
            cnt["unchanged"] += 1
        elif b < a:
            cnt["shrinks"] += 1
        else:
            cnt["grows"] += 1
    print(f"razor2p distance to NEC-5 (feed Z), old → new oracle: {dict(cnt)}\n")

    by_dir = defaultdict(lambda: [0, 0])
    for r in ok:
        d = r["printout"].rsplit("/", 1)[0].replace("momwire/tests/fixtures/", "mw:")
        by_dir[d][0] += 1
        by_dir[d][1] += r in moved
    print("| folder | Sommerfeld NEC-5 printouts | would move |")
    print("|---|---:|---:|")
    for d, (n, m) in sorted(by_dir.items()):
        print(f"| `{d}` | {n} | {m} |")


if __name__ == "__main__":
    main(sys.argv[1])
