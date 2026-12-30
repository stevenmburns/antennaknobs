"""Tabulate AK#1526's four_square ladder against the old (x13) and patched NEC-5.

    python analyze_1526.py ladder_1526_old.jsonl ladder_1526_new.jsonl

razor2p and bs2 are the same in both files (only the NEC-5 binary changed);
the script checks that rather than assuming it.
"""

import json
import sys

RUNGS = (21, 42, 84, 168, 40)


def load(p):
    out = {}
    for line in open(p, encoding="utf-8"):
        r = json.loads(line)
        assert r["status"] == "ok", r
        out[(r["ground"], r["rung"], r["engine"])] = [complex(a, b) for a, b in r["z"]]
    return out


def rel(a, b):
    return abs(a - b) / abs(b)


def worst(za, zb):
    return max(rel(a, b) for a, b in zip(za, zb, strict=True))


def main(old_p, new_p):
    old, new = load(old_p), load(new_p)
    for k in old:
        if k[2] != "nec5":
            assert old[k] == new[k], k
    nec_free_same = all(
        old[("free", r, "nec5")] == new[("free", r, "nec5")] for r in RUNGS
    )
    print(f"NEC-5 free-space answers bit-identical old vs new: {nec_free_same}\n")

    print("## Port-0 gap and worst-port gap, Sommerfeld (|dZ|/|Z_NEC-5|)\n")
    print(
        "| rung | segs | razor2p-NEC5 old | razor2p-NEC5 new | bs2-NEC5 old | bs2-NEC5 new | razor2p-bs2 | free razor2p-NEC5 |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for r in RUNGS:
        zr, zb = new[("somm", r, "razor")], new[("somm", r, "bs2")]
        zo, zn = old[("somm", r, "nec5")], new[("somm", r, "nec5")]
        fr = rel(new[("free", r, "razor")][0], new[("free", r, "nec5")][0])
        print(
            f"| x{r} | | {100 * rel(zr[0], zo[0]):.3f} % (w {100 * worst(zr, zo):.3f}) "
            f"| {100 * rel(zr[0], zn[0]):.3f} % (w {100 * worst(zr, zn):.3f}) "
            f"| {100 * rel(zb[0], zo[0]):.3f} % | {100 * rel(zb[0], zn[0]):.3f} % "
            f"| {100 * rel(zr[0], zb[0]):.3f} % | {100 * fr:.3f} % |"
        )

    print("\n## Ground contribution dZg = Z_somm - Z_free, port 0 and port 3\n")
    print(
        "| rung | port | razor2p dZg | bs2 dZg | NEC-5 old dZg | NEC-5 new dZg | |razor-NEC5new|/|razor| | |razor-NEC5old|/|razor| | |razor-bs2|/|razor| |"
    )
    print("|---|---|---|---|---|---|---:|---:|---:|")
    for r in RUNGS:
        for p in (0, 1, 3):
            g = {
                "razor": new[("somm", r, "razor")][p] - new[("free", r, "razor")][p],
                "bs2": new[("somm", r, "bs2")][p] - new[("free", r, "bs2")][p],
                "old": old[("somm", r, "nec5")][p] - old[("free", r, "nec5")][p],
                "new": new[("somm", r, "nec5")][p] - new[("free", r, "nec5")][p],
            }
            f = lambda z: f"{z.real:+.4f}{z.imag:+.4f}j"  # noqa: E731
            print(
                f"| x{r} | {p} | {f(g['razor'])} | {f(g['bs2'])} | {f(g['old'])} | {f(g['new'])} "
                f"| {100 * abs(g['razor'] - g['new']) / abs(g['razor']):.1f} % "
                f"| {100 * abs(g['razor'] - g['old']) / abs(g['razor']):.1f} % "
                f"| {100 * abs(g['razor'] - g['bs2']) / abs(g['razor']):.1f} % |"
            )


if __name__ == "__main__":
    main(*sys.argv[1:3])
