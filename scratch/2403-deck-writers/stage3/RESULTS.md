# AK#2403 stage 3: the export decks spell the network, 2026-12-04

- **Code.** Branch `feat/deck-networks-2403-s3` off main `e65cf037`.
- **momwire, dev mode.** The shared submodule working tree at momwire
  `origin/main` `93673c88`; the recorded pointer `790f8b25` untouched.
- **Machine.** Local (xps13).
- **Binaries.** momwire's `momwire-nec2c-bs2`, `momwire-nec42-bs2` and
  `momwire-nec5-bs2` launchers; nec2c (`/usr/bin/nec2c`, the reference NEC-2,
  not on CI); the licensed NEC-4.2 (`nec42cl`) and NEC-5, black box, a fresh
  temp dir per deck.

## The shapes

A 14.2 MHz dipole, 21 segments, 10 m up, its feed gap carrying:

| shape | network | what the deck writes |
|---|---|---|
| `tl_feed` | virtual generator, 3 m of 50 Ω | TL to a phantom segment / knot |
| `shorted_stub` | 600 Ω × 1.7 m shorted, across the driven feed | reduced: a one-port NT to its own pinned phantom |
| `open_stub` | the same stub open | TL to a pinned phantom |
| `parallel_rlc_at_feed` | 400 Ω ‖ 2 µH ‖ 33 pF across the driven feed | one-port NT |
| `virtual_feed_tl_stub` | the 12-02 shape: virtual feed, 3 m of 50 Ω, the shorted stub at the feed | reduced onto (feed, rig): NT |
| `series_rlc` | 3 Ω + 0.4 µH between generator and feed | NT |
| `l_tuner`, `t_tuner` | `station.l_network_tuner`, `t_network_tuner`, fixed parts | NT / TL cards |
| `transformer` | ideal 1.5:1 | two λ/4 TL cards through a phantom |

Sommerfeld (εr 13, σ 0.005), and the 12-02 shape over the MININEC-type
ground too (NEC-4.2 refuses that ground by name).

## Two comparators

- **route**: AK's engine route on the same binary (`NEC2Engine` /
  `NEC42Engine` / `NEC5Engine`, one deck per port, the reducer on the Y).
- **aip**: AK's reducer on the binary's own printed Z of the antenna alone.

On momwire's NEC-2 launcher the two disagree by 0.5 % for a bare dipole
(Z from AIP 69.256 − j21.348 Ω, from the CURRENTS table 69.589 − j21.179 Ω),
which `NEC2Engine._check_port_run` already records. So the route column on
that launcher measures the launcher, not the deck. On every other binary the
two agree.

The tolerance (`tol`) is derived: knots (measured per knot by the writer) +
written figures (`StationDeck.written_effect`) + the deck printout's
rounding + the Y (route) or Z_ant (aip) printout rounding carried through
the network, first order.

## momwire's NEC-2 and NEC-4.2 launchers phase TL at 299.792458

The λ/4 pair of the 1.5:1 transformer, aip column:

| binary | deck at c = 299.8 | deck at c = 299.792458 |
|---|---|---|
| nec2c | 1.9e-05 | 8.1e-05 |
| licensed NEC-4.2 | 2.7e-06 | 9.4e-05 |
| momwire NEC-2 launcher | 7.3e-05 | 7.4e-06 |
| momwire NEC-4.2 launcher | 9.5e-05 | 2.5e-06 |

nec2c, the licensed NEC-4.2 and NEC-5 phase a TL card at 299.8; the writer
uses 299.8. momwire's `deck/_networks.py` builds its `NetworkReducer` at its
own c, so its NEC-2 and NEC-4.2 launchers read the line 2.5e-5 longer in
phase. Follow-up for momwire. The CI gate writes at the launcher's c and
pins the difference (`tests/test_deck_networks_2403.py`).

## Run-and-match, launchers (`launcher_c.json`, NEC-2 / NEC-4.2 decks at the launcher's c)

rel / tol, aip comparator:

| shape | NEC-2 | NEC-4.2 | NEC-5 |
|---|---|---|---|
| tl_feed | 1.0e-05 / 3.7e-05 | 1.3e-06 / 3.7e-05 | 2.0e-05 / 3.7e-05 |
| shorted_stub | 5.2e-06 / 2.3e-05 | 6.1e-07 / 2.3e-05 | 7.9e-06 / 2.3e-05 |
| open_stub | 4.0e-06 / 2.3e-05 | 2.5e-07 / 2.3e-05 | 6.9e-06 / 2.3e-05 |
| parallel load | 6.3e-06 / 2.2e-05 | 6.0e-07 / 2.2e-05 | 8.1e-06 / 2.2e-05 |
| 12-02 shape | 9.5e-06 / 3.2e-05 | 3.0e-07 / 3.2e-05 | 1.5e-05 / 3.2e-05 |
| 12-02 shape, MININEC | 1.5e-05 / 3.3e-05 | refused (ground) | 1.6e-05 / 3.3e-05 |
| series_rlc | 2.7e-06 / 2.1e-05 | 1.0e-07 / 2.1e-05 | 4.1e-06 / 2.1e-05 |
| l_tuner | 5.1e-06 / 1.4e-05 | 7.2e-07 / 1.4e-05 | 5.0e-06 / 1.4e-05 |
| t_tuner | 7.7e-06 / 4.5e-05 | 2.4e-06 / 4.5e-05 | 3.5e-05 / 4.5e-05 |
| transformer | 7.4e-06 / 4.3e-05 | 2.5e-06 / 4.3e-05 | 7.5e-06 / 4.3e-05 |

Route comparator: NEC-4.2 and NEC-5 within tol everywhere; NEC-2 2.0e-3 to
6.0e-3 (the launcher's 0.5 % above).

## Run-and-match, licensed and nec2c (`licensed.json`, the SHIPPED deck)

rel / tol, aip comparator (route in brackets):

| shape | nec2c | licensed NEC-4.2 | licensed NEC-5 |
|---|---|---|---|
| tl_feed | 1.7e-05 (3.7e-05) | 4.7e-07 (1.6e-05) | 1.6e-05 (5.4e-06) |
| shorted_stub | 1.1e-05 (4.0e-05) | 7.3e-07 (1.6e-05) | 8.4e-06 (3.7e-06) |
| open_stub | 6.3e-06 (2.8e-05) | 5.5e-07 (1.4e-05) | 7.0e-06 (4.7e-06) |
| parallel load | 4.6e-06 (3.1e-05) | 9.7e-07 (1.3e-05) | 5.0e-06 (4.8e-06) |
| 12-02 shape | 8.6e-06 (2.4e-05) | 1.5e-06 (1.4e-05) | 7.5e-06 (8.9e-06) |
| 12-02 shape, MININEC | 9.9e-06 (4.9e-05) | refused (ground) | 1.3e-05 (2.9e-05) |
| series_rlc | 4.1e-06 (3.7e-05) | 3.8e-07 (1.6e-05) | 4.4e-06 (7.8e-06) |
| l_tuner | 6.4e-06 (1.5e-05) | 2.9e-07 (5.7e-06) | 8.7e-06 (5.8e-06) |
| t_tuner | 2.6e-05 (5.3e-05) | 2.5e-06 (1.4e-05) | 2.7e-05 (1.6e-05) |
| transformer | 1.9e-05 (4.8e-05) | 2.7e-06 (1.7e-05) | 7.3e-06 (1.0e-05) |

Every cell is under its derived tolerance on both comparators (tolerances
1.4e-05 to 4.5e-05 aip, 2.4e-05 to 7.5e-05 route).

## The catalog (`catalog.json`, `catalog_check.py`)

Every catalog design on the reduction route at or under 800 segments,
exported with `networks=True` over Sommerfeld, against the route on the same
binary (route comparator; multi-port designs have no aip comparator):

31 designs; 5 refused by name in both dialects (PortAtEnd 3, distributed 2),
`wire.beverage` refused by NEC-2 (buried).

- **nec2c**: 25 written and run; 24 within 5.7e-5, `wire.edz` 1.7e-4 (stage 1
  saw edz at 1.2e-4 on NEC-5 too: a high-impedance feed, where the route's
  five-figure Y is the likely cause; not verified).
- **licensed NEC-4.2**: 26 run; all within 9.1e-5 (`lumped_coupled_pair`
  the largest).
- **momwire NEC-4.2 launcher**: 25 run, from 3.5e-6 up to 4.9e-3. The large
  ones are the TL phase above: `wire.efhw_sloper` 4.9e-3 and
  `verticals.dominator` 3.4e-3 fall to 1.0e-5 and 4.2e-6 written at the
  launcher's c. Unattributed: `arrays.lumped_coupled_pair` 1.2e-3 at either c
  (one NT between two real segments; nec2c 7.9e-6, licensed 9.1e-5).
  `wire.beverage` is refused by the launcher ("crossing serve with per-wire
  radii that differ"): the phantom wire's radius differs from the buried
  structure's; the licensed NEC-4.2 runs it (2.6e-5).

## Refusals, before and after (`refusals.json`, `refusals.txt`)

123 shapes (111 catalog designs + the stage-1 invented shapes), Sommerfeld:

| writer | refused before | refused after | lifted |
|---|---|---|---|
| NEC-2 | 42 (32 blanket "TL/virtual-driver") | 12 | 30 |
| NEC-4.2 | 38 (33 blanket) | 8 | 30 |
| NEC-5 | 36 (31 blanket) | 5 | 31 |

Nothing newly refused. What remains, every sentence naming the construct and
the dialect:

- NEC-2: PortAtEnd 3, PortAtVertex 2, distributed port 2, buried wire 3,
  graded mesh 2.
- NEC-4.2: PortAtEnd 3, PortAtVertex 2, distributed port 2, MININEC-type
  ground 1. The PortAtEnd / PortAtVertex sentences said "NEC-2" on the
  NEC-4.2 writer and engine; they now say NEC-4.2.
- NEC-5: distributed port 3, PortAtEnd 2.

## Byte identity (`byte_identity.txt`)

Stage 2's harness, base `e65cf037` against this branch: 1,965 cells, 99
differ, all expected: the 26 network designs × 3 downloads now written
(the other 252 download cells byte-identical), the PortAtEnd / PortAtVertex
sentence on the NEC-4.2 export and engine (20 cells), and
`inv.stub_at_feed` on the NEC-5 network export, written where it was
refused. No engine deck changed.

## The download's solve is gated (review, 2026-12-04)

Writing a network measures the antenna with one momwire bs2 solve. Measured
locally through `/export_nec` (TestClient), the whole download takes 0.05 to
0.16 s on the catalog's network designs (`broadband.lpda` 0.16 s,
`wire.doublet_remote_tuner` 0.06 s, `arrays.bowtie1x2_bl` 0.05 s). The
"up to 13 s" in the first report was the NEC-5 catalog test's launcher runs,
not the measurement.

The solve now goes through `server._gated_deck_write` (admission, the lane,
the deck slot and budget for an opened deck or block program, the turn's
CancelToken). Hosted, over the size cap: 413, nothing solved. Hosted, a
writer called without the token: refused by name before any solve.
`tests/test_deck_export_gate_2403.py` holds both.

## Follow-ups

- AK: a self-tuning tuner in a download is tuned on momwire bs2 (the
  measuring engine), not on the user's engine slot; its parts can differ
  slightly from that slot's own answer. An adapter change, out of scope.
- AK: `wire.edz` at 1.7e-4 on nec2c, likely the route's five-figure Y.
- AK: a current source on a virtual node behind a network (EZNEC's
  current-source virtual segment) is refused by the station writer. 5 of
  the 7 EZNEC-written `.ez` fixtures meet it in Files › Source. NEC-4.2's
  `EX 6` on a phantom segment and NEC-2's gyrator idiom are the candidate
  spellings; NEC-5 needs its own.
- momwire (filed by the coordinator): the NEC-2 / NEC-4.2 launchers' TL
  phase at 299.792458; the NEC-2 launcher's printed Z against its currents
  table; the NEC-4.2 launcher's refusal of the beverage station deck.

## Reproduce

```
export PYTHONPATH=src MOMWIRE_PORTAL_RUNTIME_DIR=$(mktemp -d /tmp/mwrt-XXXX)
cd scratch/2403-deck-writers/stage3
python run_and_match.py --launcher-c --out launcher_c.json
python run_and_match.py --licensed --only licensed,nec2c --out licensed.json
python show.py launcher_c.json
python catalog_check.py catalog.json
python refusal_census.py refusals.json && python refusal_census.py --summary refusals.json
```
