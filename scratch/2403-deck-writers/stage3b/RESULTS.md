# AK#2403 stage 3b: the station deck drives a current source, 2026-12-04

- **Code.** Branch `feat/deck-current-source-2403-s3b` off stage 3's
  `feat/deck-networks-2403-s3` (`08fa736c`).
- **momwire, dev mode.** The shared submodule working tree (momwire
  `origin/main`), the recorded pointer untouched.
- **Machine.** Local (xps13).
- **Binaries.** momwire's `momwire-nec2c-bs2`, `momwire-nec42-bs2`,
  `momwire-nec5-bs2` launchers; nec2c (`/usr/bin/nec2c`); the licensed
  NEC-4.2 (`nec42cl`) and NEC-5 (`~/bin/nec5-licensed`), black box, a fresh
  temp dir per deck.

## The spellings

| dialect | a current source on a node | where it came from |
|---|---|---|
| NEC-5 | `EX 4 tag seg end I_re I_im` on the node's knot, a pinned phantom knot included | NEC-5's own current source (`NEC5Engine` already writes it for a native `DrivenCurrent`); EZNEC's own NEC-5 exports write it on a pinned virtual knot (`scratch/eznec-capture/0026…`, `0050…`: `LD 4,3,1,0,1.E+10` and `EX 4,3,1,…` on the same knot) |
| NEC-4.2 | `EX 6 tag seg 0 I_re I_im` on the node's segment | `nec_export._ex6_cards`; EZNEC's NEC-4.2 export writes it on a pinned virtual segment (`nec42-printouts-7768648/0234.nec`) |
| NEC-2 | the gyrator: `NT P k tag seg 0. 0. 0. 1. 0. 0.` from a pinned phantom segment of its own, `EX 0 P k 0` of V = j·I | `nec_export.gyrator_pair`, now also what `_gyrator_cards` calls (one sign and scale contract, the one `nec_import._collapse_gyrator_drives` reads) |

**NEC-5 needs no gyrator.** Measured on the licensed NEC-5: `EX 4` on a
pinned phantom knot that a `TL` or `NT` also ends on drives the node, and
the deck gives AK's answer (tables below, 4.4e-6 to 1.6e-5 against the
reducer on the binary's own antenna). Not assumed: the same table holds on
momwire's NEC-5 launcher.

**The gyrator's pin.** Its phantom segment carries the `EX 0`, which fixes
that segment's voltage, so the forced current I = −Y21·V is exact whatever
else sits there. Pinned (`LD 4` 1e10, as every phantom segment), it reads
B²·Z + 1/R: the impedance NEC-2 prints there is 1/Z of the node, moved by
1/(R·|Z|), which the writer records as that segment's effect. A `CM` line
says the printed impedance is 1/Z of the node.

## Run-and-match, invented shapes (`run_and_match.py`)

A 14.2 MHz dipole, 21 segments, 10 m up, Sommerfeld (and the 12-02 shape
over the MININEC-type ground):

- `cur_tl_feed`: a current generator, 3 m of 50 Ω to the feed;
- `cur_feed_open_stub`: a current source (0.5 + 0.25j A) ON the real feed,
  an open 600 Ω × 1.7 m stub across it;
- `cur_virtual_feed_tl_stub`: the 12-02 shape driven by current;
- `cur_series_rlc`: 3 Ω + 0.4 µH between a current generator and the feed.

rel / tol against AK's reducer on the binary's own antenna (aip). For the
gyrator the readout is inverted, and the printout's rounding is taken on
the number printed, 1/Z.

Launchers (`launcher_c.json`, NEC-2 / NEC-4.2 decks at the launcher's c):

| shape | NEC-2 | NEC-4.2 | NEC-5 |
|---|---|---|---|
| cur_tl_feed | 1.5e-05 / 3.5e-05 | 1.3e-06 / 3.7e-05 | 2.0e-05 / 3.7e-05 |
| cur_feed_open_stub | 1.2e-05 / 5.0e-05 | 2.5e-07 / 2.3e-05 | 6.9e-06 / 2.3e-05 |
| cur_virtual_feed_tl_stub | 1.9e-05 / 4.0e-05 | 3.0e-07 / 3.2e-05 | 1.5e-05 / 3.2e-05 |
| same, MININEC | 1.9e-05 / 3.7e-05 | refused (ground) | 1.6e-05 / 3.3e-05 |
| cur_series_rlc | 1.4e-05 / 5.0e-05 | 1.0e-07 / 2.1e-05 | 4.1e-06 / 2.1e-05 |

nec2c and the licensed binaries, the SHIPPED deck (`licensed.json`); aip,
then the engine route on the same binary in brackets:

| shape | nec2c | licensed NEC-4.2 | licensed NEC-5 |
|---|---|---|---|
| cur_tl_feed | 1.1e-05 / 3.5e-05 (2.9e-05 / 6.5e-05) | 4.7e-07 / 3.7e-05 (1.6e-05 / 6.7e-05) | 1.6e-05 / 3.2e-05 (5.4e-06 / 6.4e-05) |
| cur_feed_open_stub | 3.1e-05 / 5.0e-05 (4.2e-07 / 7.7e-05) | 5.5e-07 / 2.3e-05 (1.4e-05 / 5.0e-05) | 7.0e-06 / 2.2e-05 (4.7e-06 / 5.1e-05) |
| cur_virtual_feed_tl_stub | 1.4e-05 / 4.0e-05 (1.8e-05 / 6.8e-05) | 1.5e-06 / 3.2e-05 (1.4e-05 / 6.1e-05) | 7.5e-06 / 3.4e-05 (8.9e-06 / 6.4e-05) |
| same, MININEC | 8.7e-06 / 3.7e-05 (4.4e-05 / 6.9e-05) | refused (ground) | 1.3e-05 / 3.4e-05 (2.9e-05 / 6.8e-05) |
| cur_series_rlc | 1.8e-05 / 5.0e-05 (3.1e-05 / 8.0e-05) | 3.8e-07 / 2.1e-05 (1.6e-05 / 5.1e-05) | 4.4e-06 / 2.1e-05 (7.8e-06 / 5.4e-05) |

Every cell is under its derived tolerance on both comparators.

## Two current sources: the drive, not only Z (`two_sources.py`, `two_sources_aip.txt`)

One source cannot tell current drive from voltage drive (Z = V/I either
way). Two parallel dipoles 5 m apart, each fed through 3 m of 50 Ω from
its own generator, 1 A and −j A, Sommerfeld. Per port, rel / tol; and how
far the same numbers as VOLTS would put each port (what a writer that
dropped the current drive would print):

| binary | port a | port b | as volts |
|---|---|---|---|
| NEC-2 launcher (AIP Y) | 5.7e-05 / 1.3e-04 | 1.3e-05 / 7.8e-05 | 1.09 |
| NEC-4.2 launcher (AIP Y) | 3.6e-06 / 1.4e-04 | 1.1e-06 / 5.7e-05 | 1.09 |
| NEC-5 launcher (route) | 1.2e-05 / 1.4e-04 | 1.4e-05 / 5.7e-05 | 1.09 |
| nec2c (route) | 3.1e-05 / 1.3e-04 | 2.1e-05 / 7.9e-05 | 1.06 |
| licensed NEC-4.2 (route) | 3.4e-05 / 1.4e-04 | 1.7e-06 / 5.7e-05 | 1.10 |
| licensed NEC-5 (route) | 6.6e-05 / 1.7e-04 | 1.4e-05 / 6.3e-05 | 1.33 |

**AIP Y.** On momwire's NEC-2 and NEC-4.2 launchers the comparator is the
antenna's Y read off the ANTENNA INPUT PARAMETERS (one run per port, that
port at 1 V and every other at an explicit 0 V source: `aip_y.py`), not the
CURRENTS table the route reads. On the two-port fixtures below the launchers'
CURRENTS-table Y differs from their AIP Y by 2.4e-3 to 8.6e-3 (NEC-2) and
3.4e-4 to 8.9e-4 (NEC-4.2), so the route column charges the launcher to the
deck: route against the deck read 3.8e-3 / 3.5e-3 (NEC-2) and 4.3e-3 /
4.1e-4 (NEC-4.2) here, and the voltage-driven twin of the same deck reads
the same (5.4e-3 / 9.1e-3, 2.3e-3 / 6.7e-3), so it is not the current card.
On nec2c the 0 V trick does not work (nec2c's rows for a 0 V source are not
the port currents), and there the route agrees anyway.

## The five EZNEC fixtures (`fixtures_launcher.json`, `fixtures_run.json`)

At the file's frequency and ground, per dialect, rel / tol per source:

| fixture | NEC-2 launcher (AIP Y) | NEC-4.2 launcher (AIP Y) | NEC-5 launcher | nec2c | licensed NEC-4.2 | licensed NEC-5 |
|---|---|---|---|---|---|---|
| 20m-10m-GP-WA7ARK | 8.5e-06 / 1.1e-04 | 4.5e-06 / 1.0e-04 | 3.0e-05 / 9.7e-05 | 2.5e-05 / 1.1e-04 | 1.5e-05 / 9.9e-05 | 2.1e-05 / 1.0e-04 |
| 20m-2-Dipoles-1-CF | 9.2e-06 / 3.0e-05 | 1.5e-06 / 3.6e-05 | 1.5e-05 / 3.6e-05 | 3.1e-05 / 6.1e-05 | 3.1e-06 / 3.6e-05 | 1.7e-05 / 6.7e-05 |
| K6STI-RX-Loop | 4.5e-06 / 9.5e-05 | 4.4e-06 / 6.3e-05 | 1.2e-05 / 6.3e-05 | 7.9e-06 / 1.0e-04 | 3.3e-05 / 6.6e-05 | 8.1e-06 / 6.3e-05 |
| W6NBC_40m_Vert_2El_OVF | 8.2e-05 / 9.4e-04 | 1.8e-05 / 9.4e-04 | 2.6e-04 / 9.4e-04 | 9.7e-05 / 8.6e-04 | 5.5e-05 / 8.5e-04 | 1.2e-04 / 9.7e-04 |
| Basic-NEC5-DLoop-Vert-Inv | 5.9e-06 / 1.6e-05 | 5.7e-07 / 1.7e-05 | 2.0e-06 / 1.7e-05 | 5.7e-06 / 1.6e-05 | 1.7e-06 / 1.7e-05 | 6.9e-06 / 1.7e-05 |

The nec2c and licensed columns are against AK's engine route on that binary
(`NEC2Engine` / `NEC42Engine` / `NEC5Engine`, one deck per port). W6NBC's
tolerance is large because its network (two 21 m lines into a high-
impedance node) carries the five-figure Y's rounding up by ~20×.

The route comparator on momwire's NEC-2 / NEC-4.2 launchers
(`fixtures_run.json`) fails 5 / 2 of these cells (NEC-2 up to 8.8e-2,
NEC-4.2 up to 5.6e-4); the AIP comparator on the same decks passes all of
them, so those are the launchers' CURRENTS tables, not the decks.

### In the app (`fixtures.py`: `fixtures_before.json`, `fixtures_after.json`)

Files › Source in the file's own reading and in each of the NEC-2 / NEC-4 /
NEC-5 readings, and the gear menu's three downloads, through the real
routes:

| fixture | stage 3 | stage 3b |
|---|---|---|
| 20m-10m-GP-WA7ARK | refused in every reading and download: "the current source on 'rig' is not written into a station deck" | a deck in every reading (NEC-2 its own) and all three downloads |
| 20m-2-Dipoles-1-CF | same | same (NEC-2) |
| K6STI-RX-Loop | same | same (NEC-2) |
| W6NBC_40m_Vert_2El_OVF | same | same (NEC-2) |
| Basic-NEC5-DLoop-Vert-Inv | same | same (NEC-5) |

The other two were unchanged: `40m-Dipole` (a deck everywhere) and
`Basic-NEC5-Dipole-40m` (a deck in every reading; its NEC-2 and NEC-4
downloads, in the file's NEC-5 reading, refuse its PortAtVertex feed by
name, as before).

## Refusals, stage 3 against 3b (`refusal_census.py`, `refusals.txt`)

Stage 3's 123 shapes plus the five fixtures and the four invented current
shapes, `networks=True`:

| writer | refused before | after | lifted | newly refused |
|---|---|---|---|---|
| NEC-2 | 21 | 12 | 9 | 0 |
| NEC-4.2 | 17 | 8 | 9 | 0 |
| NEC-5 | 14 | 5 | 9 | 0 |

The nine lifted in each are exactly the five fixtures and the four invented
current shapes ("current source behind a network"). None of stage 3's 123
shapes carried one. What remains is stage 3's list, unchanged, and every
sentence names its dialect (the `cmp` exits 0).

## Byte identity (`byte_identity.txt`)

Stage 2's harness, stage 3 (`08fa736c`) against this branch: 1,965 cells,
1,965 identical. No current-source-behind-a-network shape is in it, so
nothing was expected to move; `inv.current_source` (a plain current source:
`export_nec`'s own gyrator, now built through `gyrator_pair`) is identical in
every surface. The cells that do change are the fixtures' and the invented
current shapes', from a refusal to a deck (above).

## Reproduce

```
export PYTHONPATH=src MOMWIRE_PORTAL_RUNTIME_DIR=$(mktemp -d /tmp/mwrt-XXXX)
cd scratch/2403-deck-writers/stage3b
python run_and_match.py --launcher-c --only launcher --out launcher_c.json
python run_and_match.py --licensed --only licensed,nec2c --out licensed.json
python ../stage3/show.py launcher_c.json
python two_sources.py
python fixtures_run.py fixtures_run.json                # route comparator
python fixtures_run.py fixtures_launcher.json launcher  # AIP Y on NEC-2/4.2
python fixtures.py fixtures_after.json                  # the app's routes
python refusal_census.py snap refusals_after.json       # and at stage 3's src
python refusal_census.py cmp refusals_before.json refusals_after.json
```
