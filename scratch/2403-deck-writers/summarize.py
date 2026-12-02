"""Summarise baseline.py's results JSON as the red/green tables RESULTS.md
quotes (AK#2403 stage 1).

    python scratch/2403-deck-writers/summarize.py scratch/2403-deck-writers/results.json
"""

import json
import sys
from collections import Counter

AGREE = 1e-4
WRITERS = (
    "nec2",
    "nec42",
    "nec5",
    "nec5-net",
    "ez-nec2",
    "ez-nec4",
    "ez-nec5",
    "ez-nec2+xq",
    "ez-nec4+xq",
    "ez-nec5+xq",
    "ssn",
)


def main(path: str) -> int:
    rows = json.load(open(path))
    print(f"shapes: {len(rows)}; solved: {sum(1 for r in rows if r.get('solved'))}")
    errs = [r for r in rows if "error" in r]
    for r in errs:
        print(f"  ERROR {r['shape']}: {r['error'][:160]}")
    print()
    print(
        "| writer | cells | writes | refuses | field > 20 | card > 80 | launcher rejects | "
        "|dZ|/|Z| > 1e-4 vs AK | licensed rejects | licensed > 1e-4 |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    worst = []
    reasons = {w: Counter() for w in WRITERS}
    for w in WRITERS:
        cells = [(r["shape"], r["cells"][w]) for r in rows if w in r.get("cells", {})]
        writes = [(s, c) for s, c in cells if c.get("writes")]
        refuses = [(s, c) for s, c in cells if not c.get("writes")]
        for _s, c in refuses:
            reasons[w][c.get("reason", "")[:110]] += 1
        over20 = [s for s, c in writes if c.get("max_field", 0) > 20]
        over80 = [s for s, c in writes if c.get("max_card", 0) > 80]
        ran = [(s, c["launcher"]) for s, c in writes if "launcher" in c]
        rej = [s for s, lr in ran if not lr.get("accepted")]
        dis = [
            (lr["rel_vs_ak"], s)
            for s, lr in ran
            if lr.get("rel_vs_ak") is not None and lr["rel_vs_ak"] > AGREE
        ]
        lic = [(s, c["licensed"]) for s, c in writes if "licensed" in c]
        lrej = [s for s, lr in lic if not lr.get("accepted")]
        ldis = [
            (lr["rel_vs_ak"], s)
            for s, lr in lic
            if lr.get("rel_vs_ak") is not None and lr["rel_vs_ak"] > AGREE
        ]
        print(
            f"| {w} | {len(cells)} | {len(writes)} | {len(refuses)} | {len(over20)} | "
            f"{len(over80)} | {len(rej)}/{len(ran)} | {len(dis)}/{len(ran)} | "
            f"{len(lrej)}/{len(lic)} | {len(ldis)}/{len(lic)} |"
        )
        worst += [(v, s, w, "launcher") for v, s in dis]
        worst += [(v, s, w, "licensed") for v, s in ldis]
        for s in rej:
            worst.append((float("inf"), s, w, "launcher rejects"))
        for s in lrej:
            worst.append((float("inf"), s, w, "licensed rejects"))
    print()
    print("Refusal reasons (first 110 characters), by writer:")
    for w in WRITERS:
        for reason, n in reasons[w].most_common():
            print(f"  {w:9s} {n:3d}  {reason}")
    print()
    print("Every red cell (rejected, or beyond 1e-4), worst first:")
    for v, s, w, what in sorted(worst, reverse=True):
        row = next(r for r in rows if r["shape"] == s)
        c = row["cells"][w]
        key = "licensed" if what.startswith("licensed") else "launcher"
        extra = c.get(key, {}).get("reason", "")[:140] if "rejects" in what else ""
        z = c.get(key, {}).get("z")
        print(f"  {s:42s} {w:9s} {what:17s} {v:9.3g} z={z} {extra}")
    print()
    print("Fields over 20 characters:")
    for r in rows:
        for w, c in r.get("cells", {}).items():
            if c.get("max_field", 0) > 20:
                print(
                    f"  {r['shape']:42s} {w:9s} {c['max_field']:3d} {c.get('over20')}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
