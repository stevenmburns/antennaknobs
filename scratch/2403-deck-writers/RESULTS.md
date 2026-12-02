# AK#2403 stage 1: deck-writer baseline, 2026-12-02

This is the red/green map that stages 2 and 3 have to turn green. The
inventory it measures is `docs/design/deck-writers.md`.

- **Code.** AK main `36ff4ad6`, branch `feat/deck-writers-2403-s1`.
- **momwire, dev mode.** The submodule working tree is momwire `origin/main`
  `93673c88` (recorded pointer `790f8b25`, untouched). It was run from the
  main checkout's venv.
- **Machine.** Local (xps13). No remote box was used.
- **Run.** `baseline.py --licensed` (156 s for the first pass, about 15 min
  for this one). The output is `results.json`; `summarize.py results.json`
  prints `summary.txt`.

## What was measured

**Shapes (134).**

- **All 111 catalog designs are written.** The 101 at or under 800
  segments are run (126 shapes solved in all). The 10 left over are too
  large to run here: the 1392-segment bowtie arrays, the rhombic, the
  terminated long wire, and the like. They are written and width-checked
  only.
- **13 invented shapes in AK's own terms:**
  - a plain dipole;
  - a dipole fed through 3 m of 50 Ω line;
  - a shorted 600 Ω stub across the feed (`TL` + 0 Ω `Shunt`, the
    `station.shunt_shorted_stub` idiom);
  - a parallel RLC load;
  - AK#2402's series C at the feed (`5.310000009139948e-11`);
  - the 12-02 shape: a virtual generator, 3 m of 50 Ω line, a shorted
    600 Ω stub at the feed, over the MININEC-type ground;
  - an L tuner and a T tuner (`station.l_network_tuner`,
    `t_network_tuner`, fixed parts);
  - a buried-radial vertical;
  - a jacketed dipole (`12-awg-pvc`);
  - two phased feeds;
  - a current source.
- **4 invented `.ez` models,** written by this repo's test writer
  (`tests/test_ez_import_1958.ez_file`):
  - the 12-02 shape as EZNEC stores it, with an NEC-5 engine setting;
  - AK#2402's series C;
  - a parallel load;
  - a virtual feed through an L network.
- **The 7 EZNEC-written fixtures** in `tests/fixtures/ez_lonney9_1958`
  (MIT).

The catalog and invented shapes run over Sommerfeld εr 13, σ 0.005 (the
12-02 shape over the MININEC-type ground with the same soil). The `.ez`
shapes run over their own ground.

**Writers.**

| key | function | surface |
|---|---|---|
| `nec2` | `export_nec(dialect="nec2")` | Download NEC-2, CLI |
| `nec42` | `export_nec(dialect="nec42")` | Download NEC-4, CLI |
| `nec5` | `export_nec5(networks=False)` | Download NEC-5 |
| `nec5-net` | `export_nec5(networks=True)` | CLI `export --dialect nec5` |
| `ez-nec2` / `ez-nec4` / `ez-nec5` | `EzImport.nec_text` per reading | Files › Source for an `.ez` |
| `ez-*+xq` | the same text with `XQ 0` added before `EN` | none: a probe of what else breaks |
| `ssn` | `export_ssn` | Files › SimNEC (write and width only) |

**Columns.**

- **Writes or refuses**, with the sentence.
- **Widest numeric field** and **longest card**.
- **momwire's launcher** for the dialect: `momwire-nec2c-bs2`,
  `momwire-nec42-bs2` or `momwire-nec5-bs2`, run through AK's own
  `run_deck`. Accepted or not, and Z.
- **AK's answer** through the same launcher on the engine route
  (`NEC2Engine` / `NEC42Engine` / `NEC5Engine` with that launcher as the
  binary), and |ΔZ|/|Z| between the two.
- **With `--licensed`,** the same pair through `nec42cl` and the licensed
  NEC-5. Black box, a fresh short temp dir per deck.

**The basis behind every momwire number is bs2.** The licensed numbers are
NEC-4.2's and NEC-5's own, and each is compared only with AK's engine route
through that same binary.

**Read this before the green cells.** For a design the engines solve with
ONE deck, the export is byte for byte the engine's deck plus a header. So
`nec2`, `nec42` and `nec5` against AK through the same binary are 0.0 by
construction. They show that the export is the engine deck, which is the
AK#2403 premise, and nothing more. The measuring cells are:

- `nec5-net` on the network designs: the export spells the network, while
  AK reduces it outside the binary;
- every `ez-*` cell;
- the widths;
- the refusals.

## Headline

| writer | cells | writes | refuses | field > 20 | card > 80 | launcher rejects | > 1e-4 vs AK | licensed rejects | licensed > 1e-4 |
|---|---|---|---|---|---|---|---|---|---|
| nec2 | 134 | 83 | 51 | 0 | 0 | 0/78 | 0/78 | — | — |
| nec42 | 134 | 87 | 47 | 0 | 0 | 0/82 | 0/82 | 0/82 | 0/82 |
| nec5 | 134 | 90 | 44 | 0 | 90 | 0/85 | 0/85 | 0/85 | 0/85 |
| nec5-net | 134 | 122 | 12 | **1** | 122 | 0/117 | **1/117** | 0/117 | 0/117 |
| ez-nec2 | 11 | 11 | 0 | **4** | 0 | **11/11** | — | — | — |
| ez-nec4 | 11 | 11 | 0 | **4** | 0 | **11/11** | — | **11/11** | — |
| ez-nec5 | 11 | 11 | 0 | **4** | 0 | **11/11** | — | **11/11** | — |
| ez-nec2+xq | 11 | 11 | 0 | 4 | 0 | 7/11 | 4/11 | — | — |
| ez-nec4+xq | 11 | 11 | 0 | 4 | 0 | 2/11 | 6/11 | 0/11 | 8/11 |
| ez-nec5+xq | 11 | 11 | 0 | 4 | 0 | 0/11 | 7/11 | 1/11 | 7/11 |
| ssn | 134 | 73 | 61 | 0 | 4 | — | — | — | — |

`card > 80` on the NEC-5 decks is not a defect. `NEC5Engine._num` writes
`%.6E`, every GW card runs about 99 columns, and both NEC-5 engines read
them. It matters only to a NEC-2 reader.

### 1. The `.ez` listing runs nowhere

All 33 `ez-*` cells are rejected by every engine tried. The listing has no
`XQ` or `RP` card. With `XQ 0` added:

- **The NEC-2 reading writes `EX 6`** for a current source, which is a
  NEC-4 card (`ez_import.py:1707`). `momwire-nec2c` refuses it on 7 of 11.
- **The NEC-4.2 slot refuses** "NT with an interposed FR card" on the two
  fixtures with networks. The listing writes `FR` between its line `NT`s
  and its network `NT`s.
- **Placeholders are solved as written.** A lossy line, a virtual-feed
  L network, or a line from a virtual source is written as
  `NT … 1 0 0 0 1 0`; a trap is written as `LD 4 … 1 0 0`. AK replaces
  these after parsing; an engine solves the placeholder. That gives |ΔZ|/|Z|
  0.97–0.99 (Z ≈ 1 Ω) on WA7ARK, 2-Dipoles-1-CF, W6NBC and `ez.vfeed_lnet`,
  on every engine.
- **The 20-character read is not only NEC-5's.**
  - The licensed NEC-5 stops on W6NBC with "INVALID NUMBER AT REAL
    POSITION 4". Its `LD 0 … 1.6699999832781032e-05` (22 chars) is cut to
    `…e-`. Re-spelled at `%.15g`, the same deck runs. That was checked by
    hand, and is not in the JSON.
  - **The licensed NEC-4.2 does the same thing, silently.**
    `ez.series_c_feed` reads 73.2 + j7.7 Ω where AK's NEC-4.2 route reads
    the 5.31e-11 F capacitor; `ez.parallel_load` behaves the same way
    (0.98 / 0.89). AK#2402 measured this on NEC-5 only.
- **Unattributed, recorded for stage 5:**
  - `ez.parallel_load` under the NEC-2 and NEC-4 readings: 0.19 / 0.17 on
    momwire's launchers. The NEC-5 reading agrees to 1.2e-4.
  - `ezfx.40m-Dipole` NEC-5: 1.9 % on the launcher, 3.8 % licensed.
  - `ezfx.K6STI-RX-Loop`: 0.9–1.3 %.
  - `ez.vfeed_tl_stub_mininec` NEC-2: 0.8 %.
  - `Basic-NEC5-DLoop` NEC-4: 0.26 %.
  - `ez.series_c_feed` NEC-2 / NEC-4 on the launchers: 0.18 %.

  For the reading's own engine, the AK side re-meshes the imported design
  (even parity on the NEC-5 route, odd on the NEC-2 one) where the listing
  keeps EZNEC's segment counts. That is the first candidate, and it is not
  verified.

### 2. The CLI's NEC-5 network writer is close to green

`nec5-net` writes 122 of 134 shapes. On the 32 network designs it writes
and both sides solve, it agrees with AK's reducer route:

- launcher: max 1.2e-4;
- licensed NEC-5: max 5.9e-5.

It covers the TL feed, both tuners, the 12-02 shape (9.7e-7) and the
catalog's 31 network designs where they are written.

Red:

- **`cat.wire.edz`, 1.2e-4 on the launcher.** The pinned knot's own bound
  is 5.5e-9, so it is not the pin. It is under 1e-4 on the licensed binary.
  Five-figure printout Y on AK's reducer side is the likely cause, and it
  is not verified.
- **`cat.wire.efhw_autotransformer`: one field of 21 characters,
  `-0.000565435599050987`.** `nec5_station._full` checks the 20-character
  limit only for exponent spellings, and `%.15g` writes a negative value
  below 1e-3 in fixed point.
- **Refusals (12).**
  - The shorted stub (`inv.stub_at_feed`): "Shunt on 'far' is a dead short
    to ground, which no NEC card spells". The same stub behind a line, in
    the 12-02 shape, is written.
  - A current source on a virtual node (5 EZNEC fixtures).
  - The parallel `.ez` load's shunt on its NT node.
  - The distributed and free-end ports (5), which no engine route serves
    either.

### 3. The app's downloads refuse every network

`nec2`, `nec42` and `nec5` refuse 40, 41 and 39 shapes for "TL /
virtual-driver networks", and the sentence names the dialect but not the
construct. That covers every catalog network design and every invented
network shape. All of them are served by the engine route, and `nec5-net`
writes 32 of them within 1.2e-4 of it. Beyond that, the refusals are by geometry:

- `nec2`: buried 3, graded 2, `PortAtEnd` 3, `PortAtVertex` 3. The
  `PortAtEnd` / `PortAtVertex` sentences say "NEC-2 cannot represent" even
  on the NEC-4 download (`nec42` refuses the same 6).
- `nec5`: distributed 3, free-end 2.

### 4. Widths

The only fields over 20 characters are:

- `EzImport.nec_text`: up to 22 characters, in 4 of 11 `.ez` shapes and all
  three readings;
- the one `_full` field above.

`nec_export._num` and `NEC5Engine._num` never go past 13. No NEC-2 or
NEC-4.2 card passes 80 columns: `_gw` and `fit_card` hold that.

## Reproduce

```
PYTHONPATH=src MOMWIRE_PORTAL_RUNTIME_DIR=$(mktemp -d /tmp/mwrt-XXXX) \
  python scratch/2403-deck-writers/baseline.py --out results.json --licensed
python scratch/2403-deck-writers/summarize.py results.json
```

The NEC-4.2 and NEC-5 launchers start resident servers under that runtime
directory. Kill them by literal PID afterwards (`pgrep -af mwrt-`).
`--licensed` needs `~/antennas/nec42-build/nec42cl` and
`~/bin/nec5-licensed`. Without it, the licensed columns are absent.
