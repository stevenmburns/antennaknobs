"""Print a run_and_match.py JSON as one line per cell."""

import json
import sys

for r in json.load(open(sys.argv[1])):
    head = f"{r['shape']:22s} {r['ground']:8s} {r['dialect']:6s} {r['binary']:8s}"
    if "rel" not in r:
        why = {k: v for k, v in r.items() if k in ("refused", "deck_rejected")}
        print(head, why)
        continue
    print(
        f"{head} route {r['rel']:.1e}/{r['tol']:.1e} "
        f"aip {r['rel_aip']:.1e}/{r['tol_aip']:.1e} knots {r['knots']:.0e} "
        f"written {r['written']:.0e} widest {r['widest']}"
    )
