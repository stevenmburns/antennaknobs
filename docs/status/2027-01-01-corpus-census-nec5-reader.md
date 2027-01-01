# The corpus census with momwire fed where NEC-5 is (AK#1515)

**A dated addendum to [the 2026-09-11 census](2026-09-11-corpus-census-momwire-nec5.md).**
That page ran the translated decks, which are NEC-5 decks, through momwire's
NEC-2 portal. NEC-2's EX card has no end selector, so `EX 0 tag k 2`, the knot at
the end of segment k, drove the centre of segment k instead: half a segment from
where NEC-5 was driven. `census_momwire.py` now uses momwire's own NEC-5 reader.
Measured 2027-01-01 on momwire **v0.112.0** (`a24db1b2`; the rows' `distribution`
says 0.108.0, which is the editable install's old metadata), basis bs2, against
the 2026-09-13 page's NEC-5 rows and translated tree, unchanged.

## What changed

2,931 of the 3,066 decks are fed on a knot. Of the 2,484 decks both engines now
solve with a usable impedance, **2,434 are knot-fed, and both engines drive the
same point on all of them**. Before, none of them matched.

The version moved too (0.53.0 to 0.112.0), so the portal was run again at
0.112.0 to separate the two. On the 2,310 decks that all three runs answer:

| | recorded (portal, 0.53.0) | portal, 0.112.0 | NEC-5 reader, 0.112.0 |
|---|---:|---:|---:|
| median relative difference | 10.1 % | 9.8 % | **8.9 %** |
| 75th percentile | 21.9 % | 20.7 % | **18.2 %** |
| 90th percentile | 49.9 % | 45.9 % | **34.0 %** |
| decks 10 % apart or more | 1,167 | 1,137 | **1,027** |
| reactance-sign disagreements | 466 | 462 | **400** |

All 2,310 are knot-fed, so there is no separate unaffected group to compare. On
the 2,362 knot-fed decks both readers answer at 0.112.0, moving the source moved
momwire's impedance by a median of 1.3 %, toward NEC-5 on 1,597 and away on 765.

## Which recorded conclusions change

- **The 10.1 % median was not all convergence rate.** The 2026-09-11 page reads
  it as the two formulations' convergence gap at the authors' densities. About a
  tenth of it was the census's own half-segment offset. The rest stands.
- **"Both engines read the same translated bytes, so every deck that got through
  was the same antenna on both sides"** was true of the wires and false of the
  feed.
- **The reactance-sign group shrinks by 13 %** and is still there: 422 of 2,484
  (17.0 %) against 503 of 2,547 (19.7 %). Conjugation still does not explain it.

## Coverage fell

momwire answers **2,519** decks (82.2 %), against 2,627 recorded (85.7 %) and
2,742 (89.4 %) for the portal at 0.112.0. Against that portal run, 304 solved
decks are now refused, 83 refused ones are solved, and every changed row is in
[the list](data/2027-01-01-corpus-census-nec5-reader-status-changes.tsv). Refusals
are reported as they are and never rerouted to the portal. The new ones:

| decks | the reader's reason |
|---:|---|
| 128 | `GM` or `GX` copies a wire onto a tag another wire has |
| 72 | a `TL` ends on a parked circuit wire with no `LD` pinning it |
| 30 | `GN` after the card that runs a stepping `FR` (NEC-5 answers only the last frequency) |
| 16 | no `FR` card |
| 10 | `GR` |
| 48 | other |

So the knot-fed population here is not the 2026-09-11 one. Compare medians on the
2,310 common decks, not across the two pages' headlines.

## Reproducing

The momwire rows are in `data/2027-01-01-corpus-census-nec5-reader.jsonl`. The NEC-5
rows are not committed, as before.

```
census_momwire.py --src nec5-1443 --report READER.jsonl --jobs 6
census_momwire.py --src nec5-1443 --report PORTAL.jsonl --jobs 6 --reader portal
feed_point_1515.py NEC5.jsonl RECORDED.jsonl PORTAL.jsonl READER.jsonl nec5-1443
census_report.py --cases 20 --nec5 NEC5.jsonl --momwire READER.jsonl
```

This ran on a shared, busy box, so `wall_s` is not a timing. One deck timed out
at 300 s (`SpiralAntennaCenterFeed.nec`) that the portal solves.

Everything below is `census_report.py`'s output. The 27 decks it lists as
addressing different segments are fed through a current-source phantom: NEC-5
prints the phantom's milliohms, and momwire's NEC-5 reader prints the real feed.
The degeneracy rule would drop the same 27.

---

## Coverage

The momwire side is **momwire bs2 (B-spline, d=2)**, read by momwire's NEC-5 reader, the basis checked against the printout's own banner and recorded per run in the artifact's `_meta.environment.basis`; called momwire bs2 below.

- decks in the NEC-5 report: **3066**
- decks in the momwire report: **3066**
- joined on `file`: **3066**

| status | NEC-5 | momwire bs2 |
|---|---:|---:|
| `crash` | 43 | 3 |
| `error` | 6 | 536 |
| `no-drive` | 0 | 1 |
| `no-impedance` | 7 | 0 |
| `ok` | 2942 | 2519 |
| `ok-no-source` | 66 | 0 |
| `over-cap` | 0 | 6 |
| `timeout` | 2 | 1 |

Both engines solved and printed an impedance on **2515** decks.

### Is the join sound?

- row 0 is the same `(tag, seg)` on both sides: **2488/2515**
- both reports list the same number of sources: **2503/2515**

The following deck(s) address a different segment on each side. Their comparison would be of two different ports, so they are **excluded** from everything below:

- `cebik-w4rnl/Basic-Intermediate-Tutorial-Models/Tutorial-1/10-4-2.nec` — NEC-5 `(10, 83)`, momwire `(1, 1)`
- `cebik-w4rnl/Basic-Intermediate-Tutorial-Models/Tutorial-1/16-5.nec` — NEC-5 `(3, 85)`, momwire `(1, 41)`
- `cebik-w4rnl/Basic-Intermediate-Tutorial-Models/Tutorial-2/ch-10/10-10.nec` — NEC-5 `(2, 13)`, momwire `(1, 6)`
- `cebik-w4rnl/Basic-Intermediate-Tutorial-Models/Tutorial-2/ch-10/10-10a.nec` — NEC-5 `(2, 13)`, momwire `(1, 6)`
- `cebik-w4rnl/Basic-Intermediate-Tutorial-Models/Tutorial-2/ch-10/10-10b.nec` — NEC-5 `(2, 13)`, momwire `(1, 6)`
- `cebik-w4rnl/Basic-Intermediate-Tutorial-Models/Tutorial-2/ch-10/10-10c.nec` — NEC-5 `(2, 13)`, momwire `(1, 6)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r4-bc3elendfire-pergnd.nec` — NEC-5 `(4, 247)`, momwire `(1, 81)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r4-bc6elb-s+e-f-pergnd.nec` — NEC-5 `(7, 493)`, momwire `(1, 81)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r5-bc4elendfire-pergnd.nec` — NEC-5 `(5, 329)`, momwire `(1, 1)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r5-bc6elphaseaim-pergnd.nec` — NEC-5 `(7, 493)`, momwire `(1, 81)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r8-2x4elphased-K8UR.nec` — NEC-5 `(19, 395)`, momwire `(2, 22)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r8-4el-endfire.nec` — NEC-5 `(5, 329)`, momwire `(1, 1)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r8-4elphased-lowbend-K8UR.nec` — NEC-5 `(10, 241)`, momwire `(2, 25)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r8-4elphased-midelbend-K8UR.nec` — NEC-5 `(10, 198)`, momwire `(2, 22)`
- `cebik-w4rnl/models/Phased-Arrays/nec/1r8-5el-endfire.nec` — NEC-5 `(6, 411)`, momwire `(1, 1)`
- `cebik-w4rnl/models/Phased-Arrays/nec/3r6-2x4elphased-K8UR.nec` — NEC-5 `(19, 395)`, momwire `(2, 22)`
- `cebik-w4rnl/models/Phased-Arrays/nec/3r6-4elphased-lowbend-K8UR.nec` — NEC-5 `(10, 241)`, momwire `(2, 25)`
- `cebik-w4rnl/models/Phased-Arrays/nec/3r6-4elphased-midelbend-K8UR.nec` — NEC-5 `(10, 198)`, momwire `(2, 22)`
- `cebik-w4rnl/models/Phased-Arrays/nec/3r6-phasedrect-10-N2DT.nec` — NEC-5 `(10, 141)`, momwire `(9, 139)`
- `cebik-w4rnl/models/Phased-Arrays/nec/5r4-2x4elphased-K8UR.nec` — NEC-5 `(19, 395)`, momwire `(2, 22)`
- `cebik-w4rnl/models/Phased-Arrays/nec/5r4-4elphased-lowbend-K8UR.nec` — NEC-5 `(10, 241)`, momwire `(2, 25)`
- `cebik-w4rnl/models/Phased-Arrays/nec/5r4-4elphased-midelbend-K8UR.nec` — NEC-5 `(10, 198)`, momwire `(2, 22)`
- `cebik-w4rnl/models/VHF-UHF/nec/300-turnstile-dipoles.nec` — NEC-5 `(3, 45)`, momwire `(1, 11)`
- `cebik-w4rnl/models/VHF-UHF/nec/50-lazyH-phasedarray.nec` — NEC-5 `(23, 349)`, momwire `(11, 173)`
- `cebik-w4rnl/models/VHF-UHF/nec/850-dbldiamond-planarrefl.nec` — NEC-5 `(17, 297)`, momwire `(14, 266)`
- `cebik-w4rnl/models/Yagis-HF/nec/2el60mwireYagi.nec` — NEC-5 `(3, 24)`, momwire `(1, 6)`
- `sokyrad/unsorted/10m efhw narrow rect 28.4mhz  10m efhw narrow rect 28.4mhz.nec` — NEC-5 `(6, 150)`, momwire `(3, 83)`

12 deck(s) list different numbers of sources. On every one the NEC-5 listing stops at 8 rows while momwire lists 11 to 50, and row 0 — the only row the join reads — is identical. A listing limit, not a disagreement; these decks are kept.

## Agreement on the driving-point impedance

4 deck(s) report |Z| under 1 ohm on one side and are excluded by `compare`'s own degeneracy rule — a large percentage of nothing is not a disagreement:

| deck | momwire bs2 Z (ohm) | NEC-5 Z (ohm) |
|---|---|---|
| `sokyrad/unsorted/stacked_146MHz_moxon_horizontal.nec` | 2.888e-06-0.4371j | 0.0003301-4.776j |
| `sokyrad/unsorted/stacked_146MHz_moxon_vertical (1).nec` | 2.992e-06-0.4371j | 0.0003432-4.776j |
| `sokyrad/unsorted/stacked_146MHz_moxon_vertical.nec` | 2.992e-06-0.4371j | 0.0003432-4.776j |
| `sokyrad/unsorted/stacked_146MHz_moxon_vertical_0_75lambda.nec` | 7.757e-09-0.008456j | 0.03756+0.2698j |

Comparable decks: **2484**

| relative difference \|Zm-Zn\|/\|Zn\| | decks | share |
|---|---:|---:|
| < 0.1 % | 16 | 0.6 % |
| < 1 % | 179 | 7.2 % |
| < 10 % | 1176 | 47.3 % |
| >= 10 % | 1113 | 44.8 % |

| quantile | p50 | p75 | p90 | p95 | p99 |
|---|---:|---:|---:|---:|---:|
| relative difference \|Zm-Zn\|/\|Zn\| | 9.10e-02 | 1.83e-01 | 3.46e-01 | 6.25e-01 | 1.20e+01 |

Median 9.11e-02; worst 6.03e+01 — but see the tail table: that worst figure is `compare`'s NEC-5-referenced ratio and the same deck is 1.79e+00 measured symmetrically. The median is identical either way.

## The tail: the 20 widest disagreements

Ranked by the symmetric measure, with `compare`'s NEC-5-referenced ratio beside it. Where the two columns diverge sharply, the deck's NEC-5 |Z| is small and `compare`'s figure is mostly its denominator.

| deck | momwire bs2 Z (ohm) = Zm | NEC-5 Z (ohm) = Zn | symmetric rel. diff \|Zm-Zn\|/max(\|Zm\|,\|Zn\|) | `compare`'s rel. diff \|Zm-Zn\|/\|Zn\| | fed segment; momwire's source from NEC-5's |
|---|---|---|---:|---:|---|
| `cebik-w4rnl/Basic-Intermediate-Tutorial-Models/Tutorial-2/ch-10/10-5.nec` | 1256+2584j | 613.8-3174j | 1.79 | 1.79 | 114 mm; 0 mm |
| `g1ojs/160m/160m Single Turn Coax Magloop V.nec` | 0.4255-1.548j | 0.426+2.953j | 1.51 | 1.51 | 849 mm; 0 mm |
| `g1ojs/opt/Loaded V-13.nec` | 10.04+23.87j | 9.721-11.2j | 1.35 | 2.37 | 75 mm; 0 mm |
| `g1ojs/80m/80m V.nec` | 0.4775-19.44j | 1.195e-07+5.435j | 1.28 | 4.58 | 50 mm; 0 mm |
| `g1ojs/_2m/Shortened dipoles/2m Helix S dipole 1t.nec` | 5.046e-05+20.14j | 1.766e-05-132.4j | 1.15 | 1.15 | — |
| `g1ojs/40m/opt/40m V integral PI-24.nec` | 0.1258-106j | 2.942e-06+10.76j | 1.1 | 10.9 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-10.nec` | 0.1302-108.7j | 2.942e-06+10.76j | 1.1 | 11.1 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-29.nec` | 0.1281-110.9j | 2.942e-06+10.76j | 1.1 | 11.3 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI_003-19.nec` | 49.35-83.73j | 2.942e-06+10.76j | 1.1 | 9.9 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-11.nec` | 0.1332-117.4j | 2.942e-06+10.76j | 1.09 | 11.9 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-01.nec` | 0.1456-117.7j | 2.942e-06+10.76j | 1.09 | 11.9 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-19.nec` | 0.1336-118.3j | 2.942e-06+10.76j | 1.09 | 12 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-28.nec` | 0.1439-118.9j | 2.942e-06+10.76j | 1.09 | 12 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-17.nec` | 0.1663-119j | 2.942e-06+10.76j | 1.09 | 12.1 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-08.nec` | 0.128-130.6j | 2.942e-06+10.76j | 1.08 | 13.1 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-27.nec` | 0.1306-131.2j | 2.942e-06+10.76j | 1.08 | 13.2 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-02.nec` | 0.1274-133.7j | 2.942e-06+10.76j | 1.08 | 13.4 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-23.nec` | 0.246-141.7j | 2.942e-06+10.76j | 1.08 | 14.2 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-22.nec` | 0.1295-143.7j | 2.942e-06+10.76j | 1.07 | 14.3 | 50 mm; 0 mm |
| `g1ojs/40m/opt/40m V integral PI-26.nec` | 0.1377-145.9j | 2.942e-06+10.76j | 1.07 | 14.6 | 50 mm; 0 mm |

## Where each engine feeds

On **2434** of 2484 comparable decks the EX card names a knot (end selector 2). momwire's NEC-5 reader drives that knot, as NEC-5 does, and both engines read the same bytes (AK#1515).

## The reactance sign

On **422** of 2484 comparable decks (17.0 %) the two engines disagree on the SIGN of the reactance, and those decks dominate the tail above.

| group | decks | median symmetric rel. diff | same, with Zm conjugated |
|---|---:|---:|---:|
| reactance signs disagree | 422 | 0.1034 | 0.0725 |
| reactance signs agree | 2062 | 0.0838 | 0.4459 |

**The obvious explanation is ruled out by that last column.** If one side carried the opposite time convention, conjugating it would collapse the disagreeing group to near zero and wreck the agreeing one. The agreeing group does break, as it must — but the disagreeing group only improves partway, nowhere near zero. So this is not a global sign convention; it is a real disagreement about reactance on a specific class of deck.

## momwire bs2 advisories

| advisory | decks |
|---|---:|
| `PointGapConvention` | 304 |
| `UserWarning` | 134 |
| `GapMeshFloor` | 110 |
| `SurfaceRadialHeight` | 52 |
| `ExtendedKernelDefault` | 11 |
| `CoarseCrossingNode` | 6 |
| `IllConditioned` | 4 |

## Where momwire bs2 declined

| reason | decks |
|---|---:|
| GN type 3 is not part of this engine's nec5 dialect, which serves GN -1 (free space), GN 1 | 41 |
| GX gives a wire tag 11, which another wire already carries; this engine's nec5 dialect giv | 38 |
| EX type 1 is not part of this engine's nec5 dialect, which serves EX 4 (elementary current | 33 |
| GN follows the card that runs the stepping FR's sweep; the licensed NEC-5 answers it at th | 30 |
| GM gives a wire tag 2, which another wire already carries; this engine's nec5 dialect give | 25 |
| this deck carries no EX card - nothing drives the structure | 22 |
| GM gives a wire tag 1, which another wire already carries; this engine's nec5 dialect give | 21 |
| a TL card ends at 4,1 on GW 4, EZNEC's parked circuit wire, and no LD card pins that node; | 17 |
| RP mode 3 is not part of this engine's nec5 dialect, which serves RP 0 (the normal far-fie | 16 |
| this deck carries no FR card - there is no frequency to solve at | 16 |
| GC (tapered wire continuation) is not part of this engine's nec5 dialect | 15 |
| GR (cylindrical symmetry) is not part of this engine's nec5 dialect | 13 |
| RP mode 1 is not part of this engine's nec5 dialect, which serves RP 0 (the normal far-fie | 11 |
| RP 0 with XNDA 0 asks for major / minor axis gains (X = 0), which this engine does not pri | 10 |
| GM carries 1 in field 10; this engine's nec5 dialect reads GM's nine fields (ITGI, NRPT, t | 8 |
| GX gives a wire tag 1, which another wire already carries; this engine's nec5 dialect give | 8 |
| GM gives a wire tag 1001, which another wire already carries; this engine's nec5 dialect g | 8 |
| EX type 2 is not part of this engine's nec5 dialect, which serves EX 4 (elementary current | 7 |
| a TL card ends at 13,1 on GW 13, EZNEC's parked circuit wire, and no LD card pins that nod | 7 |
| a TL card ends at 7,1 on GW 7, EZNEC's parked circuit wire, and no LD card pins that node; | 7 |

<sub>Environments — NEC-5: `/home/smburns/nec5-timing/nec5cl-x13`, momwire: `0.108.0 @ a24db1b2 clean`, seg cap 4000, timing_valid True.</sub>
