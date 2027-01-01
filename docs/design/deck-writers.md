# Deck writers and the surfaces that hand out deck text

AK#2403 stage 1: the confirmed inventory. It records what exists on
2026-12-02 (main `36ff4ad6`) and changes no behaviour. The measured
baseline behind it is in `scratch/2403-deck-writers/RESULTS.md`.
`tests/test_deck_writer_census_2403.py` pins this inventory, so a new writer
or surface fails that test until this page is updated.

The contract every writer answers to is the 11-23 export contract, written
down in AK#2360. A `.nec` is an export, not a save file. An exported deck,
solved at its own frequency by an engine that accepts it, must give the
design's answer. A refusal, or a wrong answer at that frequency, is a bug.
A lost round trip is not. That contract exists today only in AK#2360 and in
`nec5_station.py`'s "ONE FREQUENCY" note, not in `docs/`; stage 2 should
put it in this file.

## Modules that write NEC card text

These are under `src/antennaknobs/`, and the census matches its list
against them:

| module | writes |
|---|---|
| `nec_export.py` | NEC-2 and NEC-4.2 decks: `export_nec`, `export_nec_structure`, `_deck_text` |
| `engines/nec5.py` | NEC-5 decks: `NEC5Engine.deck` (export, engine, corpus) |
| `engines/nec2.py` | the `RP` card spliced into `export_nec`'s text for a pattern run (`NEC2Engine.deck`) |
| `nec5_station.py` | the NEC-5 station deck, with networks spelled: `station_deck` |
| `ez_import.py` | the `.ez` reading's internal deck `EzImport.nec_text` (shown nowhere since stage 4) |
| `maa_import.py` | the `.maa` reading's internal deck `MaaImport.nec_text` |
| `simnec_export.py` | the NEC block inside a `.ssn`: `export_ssn` |
| `simnec_import.py` | the `.ssn` reading's internal deck: `_deck_text` |

`engines/opennec.py`, `mw/networks/_spec.py`, `mw/networks/_reducer.py` and
`nec_import.py` only name cards in messages. They are exempt by name.

## Surfaces

| Surface | Route / command | Writer | Dialect | Numbers | Networks | What it is |
|---|---|---|---|---|---|---|
| Gear menu › Download NEC-2 .nec | `/export_nec` `dialect=nec2` → `adapter.nec_export` | `nec_export.export_nec` | NEC-2 | `nec_export._num` (`%.7g`, ≤ 13 chars); `_gw` drops to 5 figures to fit 80 columns | refuses TL / virtual drivers / distributed ports by name; a current source is written as a phantom-wire gyrator (`_gyrator_cards`) | the engine deck plus an `RP` card. For a single-deck design it is byte-equal to what `NEC2Engine` runs |
| Gear menu › Download NEC-4 .nec | `/export_nec` `dialect=nec4` → `adapter.nec4_export` | `export_nec(dialect="nec42")` | NEC-4.2 | same `_num` | same refusal ("a single NEC-4 deck …"); current source as `EX 6` | the same, for `NEC42Engine` |
| Gear menu › Download NEC-5 .nec | `/export_nec` `dialect=nec5` → `adapter.nec5_export` | `nec5_export.export_nec5(networks=False)` → `NEC5Engine.deck` | NEC-5 | **`engines/nec5._num`** (`%.6E`, 13 chars) | refuses TL / virtual drivers by name | `NEC5Engine.deck` with the catalog header in place of its first `CM`. Equal to `catalog-nec5/` |
| CLI `antennaknobs export --dialect nec2 / nec4` | `cli.py` `export` | `export_nec` | NEC-2 / NEC-4.2 | `_num` | refuses, as the app does | the same file as the download |
| CLI `antennaknobs export --dialect nec5` | `cli.py` `export` | `export_nec5(networks=True)` → **`nec5_station.station_deck`** for a network | NEC-5 | `nec5_station._full` (`%.15g`, aims at ≤ 20 chars) for its own cards, `.6E` for the rest | **spelled**: `TL`, `NT` of Y at the deck's frequency, virtual nodes as knots of one phantom wire pinned by `LD 4 1e10`; refuses by name (`StationDeckRefusal`) what it cannot spell | a different file from the app's NEC-5 download of the same design |
| Files › Deck (and the pattern run) | `/engine_io`, filled by `_remember_engine_io` / `_remember_pattern_io` from `eng.io_runs` | `NEC2Engine.deck` / `NEC42Engine.deck` → `export_nec`, or `export_nec_structure` on the reducer route; `NEC5Engine.deck` (`sources=` per port) | the engine's | as the export of that dialect; the pattern card `RP` uses `:g` (`engines/nec2.py:744`) | **sub-problem**: on the multiport-Y route each driven port gets its own structure deck and AK solves the network itself | exactly the text a binary ran. Shown only for the NEC-2 / NEC-4.2 / NEC-5 engines (`_ENGINE_IO_LABELS`) |
| Files › Source, `.ez` (since stage 4) | `/design_source` → `_ez_source` → `_deck_writers` | the `/export_nec` writer of the file's dialect | `ez_import.export_dialect` | that writer's | that writer's: refuses TL / virtual drivers today | AK's export deck at the file's frequency and ground, with a `note` saying so, or the writer's refusal as `reason`. See "Stage 4" below |
| Files › Source, `.ez` (stage 1 to 3, retired) | `/design_source` → `_source_text` → `ez_import.ez_source_view` | **`EzImport.nec_text`** | the reading's (`nec2` / `nec4` / `nec5`) | `ez_import._fmt` = `repr()`, up to 22 chars measured; `fit_card` shortens a field only when its card passes 80 columns | imitates EZNEC: a far virtual wire 100 λ out with `LD 4 1e+10` pins, a spare far wire (99 λ, unpinned) for one-port `NT`s (stubs, parallel loads), frequency-dependent elements as **placeholder cards** | the text `parse_nec` reads to build the design, but not the model: see below |
| Files › Source, `.nec` / `.py` / `.ssn` / `.maa` | `/design_source` | none | — | — | — | the user's file, verbatim (`.maa` is missing from the AK#2403 table) |
| Files › SimNEC | `/design_ssn` → `adapter.ssn_export` | `simnec_export.export_ssn` | `.ssn`, with NEC-2 cards inside its `NEC2 … NECEND` block | `GW`/`FR`/`EX` taken from `export_nec` (`_num`); its own `_fmt` (`%g`) and `repr` (conductivity) for directives | its own refusal list (one generator, single cascade) | not a NEC deck, but it carries `export_nec`'s cards |
| Blocks › Download `.py` | none (browser) | `DesignBar.tsx` | Python | — | — | not a deck |

The frontend asks for deck text in two files.
`components/session/sessionActions.ts` (`downloadNec`) calls `/export_nec`,
reached from `SessionGearMenu.tsx`. `components/session/useEngineFiles.ts`
calls `/design_source`, `/design_ssn` and `/engine_io`, and
`components/results/FilesPanel.tsx` shows the four tabs and downloads them.

### Writers that no surface shows

- `maa_import.MaaImport.nec_text` (`maa_import.py:1117`). An MMANA `.maa`
  read as a NEC-5 deck, numbers by `repr` (`_fmt`, `:712`) through
  `fit_card`. Internal: the Source tab shows the `.maa` itself.
- `simnec_import._deck_text` (`simnec_import.py:4699`). The `.ssn`'s NEC
  block rendered for `parse_nec`, its `LD` cards in `repr`
  (`:3976`). Internal.
- The corpus tools. `scripts/nec5_corpus/export_catalog_nec5.py` writes
  `NEC5Engine.deck` and the per-port decks, under `catalog_header`.
  `scripts/nec4_corpus/export_catalog_nec4.py` writes `export_nec` and
  `export_nec_structure`. These are release-zip files, not app surfaces.
- OpenNEC and PyNEC write no deck text anyone sees. Both use in-memory card
  APIs (`pyopennec.porty`, PyNEC's `nec_context`). The Files view says
  "runs no external program". PyNEC is upstream of `export_nec`, though:
  that writer is the text twin of a resolved `PyNECEngine`.

## The `.ez` listing is not the model

`read_ez` (`ez_import.py:2596`) writes `nec_text`, parses it with
`parse_nec`, and then edits the parsed deck:

- **Placeholders.** A typed or RLC load, a lossy or frequency-following
  line, and a stub on a virtual segment are written as `LD 4 … 1.0 0 0` or
  `NT … 1.0 0 0 0 1.0 0`, with a `CM ! … stands for …` comment
  (`ez_import.py:1901`, `:1972`, `:2189`, `:2220`). `_attach_customs`
  (`:2561`) replaces them after the parse. An engine running the listing
  solves the placeholder (measured: Z ≈ 1 Ω on a WA7ARK fixture's
  lossy-line feed).
- **Jackets** are attached after the parse (`_insulation`, `:2527`). The
  listing shows bare wires.
- **Split sources** are joined after the parse (`_join_splits`, `:1811`).
- **No execute card.** The listing ends `FR … GN … EX … EN` with no `XQ` or
  `RP`. Measured: momwire's three launchers and both licensed binaries reject
  or ignore every one of the eleven `.ez` listings in the baseline. The
  NEC-5 launcher says "this deck asks for nothing".
- **The NEC-2 reading writes `EX 6`** for a current source
  (`ez_import.py:1707`). That is NEC-4's card; NEC-2 has none.
  `momwire-nec2c` refuses it.
- **Card order.** `FR` comes before `GN`, and `EX` before the network `NT`s
  (`read_ez` `:2630`–`:2638`). The NEC-4.2 slot refuses an `NT` with an
  interposed `FR`. Once `XQ` is added, momwire's NEC-5 seam accepts all 11
  listings: the AK#2403 table's "card order momwire's NEC-5 seam refuses"
  is the NEC-4.2 slot's refusal, not NEC-5's.

## Duplicated logic between writers

**GE flag.** There are four rules:

1. `PyNECEngine._ge_flag` (`engines/pynec.py:501`): 1 over a ground only
   when a wire end touches z = 0, else 0. Used by NEC-2 (`nec_export.py:636`).
2. `nec_export._nec42_ge_flag` (`nec_export.py:571`): -1 when a wire is
   buried, else rule 1.
3. `NEC5Engine._ground_lines` (`engines/nec5.py:1062`): `GE 1 0` over any
   ground, `GE -1 0` when buried, `GE 0 0` in free space.
4. `read_ez` (`ez_import.py:2630`): `GE 1` over any ground, 0 in free space,
   never -1.

**Ground cards.** There are four writers:

- `nec_export._ground_cards` (`:278`). MININEC-type is `GN 1` +
  `GD 0 0 0 0 εr σ 0 0`, and it is refused under NEC-4.2 as unread by that
  binary.
- `NEC5Engine._ground_lines`. MININEC is a bare `GD 0 0 0 0 εr σ 1 0`.
- `ez_import._ground_cards` (`:2397`). MININEC under NEC-2 and NEC-4 is
  `GN 1` + `GD 2 …`. The first field differs from `nec_export`'s, and the
  NEC-4 reading writes exactly the pair `nec_export` refuses for NEC-4.2.
  Free space is a `GN -1` card.
- `simnec_export._ground_directive` (`:204`).

**Number formatters.** There are seven:

- `nec_export._num` (`%.7g`, `:184`), with `_gw` (`:199`) and `fit_card`
  (`:219`, which starts at 17 figures).
- `engines/nec5._num` (`%.6E`, `:280`).
- `nec5_station._full` (`%.15g`, `:197`). It checks the 20-character limit
  only for exponent spellings, so `-0.000123456789012345` (21 chars) gets
  through.
- `ez_import._fmt` and `maa_import._fmt` (`repr`).
- `simnec_export._fmt` (`%g`) and `_conductivity_token` (`repr`).
- `NEC2Engine.deck`'s `RP` (`:g`).

**Far / phantom wires.** There are three geometries:

- `nec_export._gyrator_cards` (`:54`). λ/200 total, parked
  10 × extent + 200 λ up, no pin.
- `nec5_station` (`:984`). The same parking rule (`_PHANTOM_PARK_LAMBDA`),
  each used knot pinned by `LD 4 1e10`.
- `ez_import._wire_cards` (`:2496`). EZNEC's: virtual wire at
  (100, 100, 101) λ, 0.001 λ per segment, radius 1e-4 λ, pinned by
  `_virtual_pin_cards` (`:2443`). A spare wire at 99 λ, unpinned, for
  one-port `NT`s.

**Jacket spellings.** There are four:

- The a′ + `LD 2` pair, shared via `engines/_nec_wire.JACKET_COMMENT_CARDS`
  by `nec_export` (`PyNECEngine._gw_radius_for`, `engines/pynec.py:641`) and
  `NEC5Engine.deck` (`_gw_radii`).
- `export_nec(jacket_pair=False)`: the bare radius plus `LD 2`, for SimNEC.
- `simnec_export`'s `Insulation("W7EL", …)` (`:443`).
- None at all in the `.ez` listing.

A jacket's loss tangent is in the SimNEC spelling only. The a′ + `LD 2` decks
say it was dropped (`engines/_nec_wire.jacket_loss_cards`), and `nec_import`
repeats that on reading one back.

`BURIED_JACKET_ADVISORY_CARDS` is NEC-5-only.

**Card order rules.** There are three:

- `nec_export._deck_text` (`:580`): `GW GE LD… GN NT EX FR RP|XQ EN`,
  with every `NT` before every `EX`.
- `NEC5Engine.deck` (`:1174`): `GW GE GN LD(material) LD(loads) EX FR XQ EN`.
  `GN` comes before `LD` here, the opposite of `nec_export`. `nec5_station`
  inserts its phantom `GW` before `GE`, and its pins, `TL`/`NT` and `EX`
  before `FR`.
- `read_ez`: the order above, with `_one_load_run` (`:2424`) moving every
  `LD` to just after `GE`.

**Refusal sentences for networks.** There are three:

- `export_nec`: "a single NEC-2 / NEC-4 deck cannot express TL/virtual-driver
  networks …".
- `export_nec5`: "NEC-5 export of TL/virtual-driver networks … is not
  supported".
- `StationDeckRefusal`, which names the element.

The first two name the dialect but not the construct.

## Corrections to the AK#2403 table

1. Files › Deck for NEC-5 does not use `nec_export._num`.
   `NEC5Engine.deck` has its own `_num` (`%.6E`). Both give 7 significant
   figures, but they are two formatters.
2. "Export .nec … refuses TL and virtual-driver networks": true of the app's
   three downloads. The CLI's `export --dialect nec5` already spells
   networks, through a third NEC-5 writer the table omits
   (`nec5_station.station_deck`, AK#2209), with its own formatter and its
   own phantom wire. `export_nec` also writes current sources rather than
   refusing them (gyrator under NEC-2, `EX 6` under NEC-4.2).
3. Files › Source for `.ez`: beyond `repr()` and the far wires, the listing
   is placeholders plus post-parse edits, has no execute card, and writes
   `EX 6` under the NEC-2 reading. The card order is refused by the NEC-4.2
   slot, not the NEC-5 one. The numbers reach 22 characters, not 21 (an
   EZNEC-written fixture: `1.6699999832781032e-05`). The licensed NEC-5
   then stops with "INVALID NUMBER AT REAL POSITION 4" rather than
   misreading silently, because the 20-character cut leaves `…e-`.
4. Files › SimNEC is not free of NEC cards: its block carries
   `export_nec`'s `GW` / `FR` / `EX`.
5. Missing rows: `.maa` sources (verbatim), the pattern run in Files › Deck,
   and the CLI's `export`.

## Baseline (measured 2026-12-02)

The full matrix is in `scratch/2403-deck-writers/RESULTS.md`. The headline:

- The app's three downloads refuse every network shape (39–41 of 134
  shapes each).
- Every `.ez` listing is rejected by every engine tried (33 of 33 cells),
  for lack of an execute card. Behind that come `EX 6` under NEC-2,
  placeholders solved as written, the NEC-4.2 slot's card-order refusal,
  and fields of up to 22 characters, which the licensed NEC-4.2 truncates
  silently too, not only NEC-5.
- The CLI's NEC-5 network writer agrees with AK's reducer route within
  1.2e-4 on all 32 network designs it writes (licensed NEC-5: 5.9e-5). It
  has one 21-character field (`_full`) and refuses a bare shorted stub.

## Stage 2 (2026-12-03): one number formatter

**One formatter.** `src/antennaknobs/deck_numbers.py` holds `field(x, *,
sig=7, style="g", bare=False)`, and every NEC deck writer spells a real
through it. It guarantees `len <= 20` for every finite float, by writing the
most precise spelling that fits: it starts at the precision asked for and
steps down one significant figure at a time. NaN and infinity raise
`ValueError` naming the value. This closes AK#2402 (the licensed NEC-5 and
NEC-4.2 read the first 20 characters of a number and say nothing).

| mode | spelling | used by |
|---|---|---|
| `sig=7` | `%.7g` | `nec_export` (`GW` / `LD` / `EX` / `FR` / `GN` / `GD`), the `FR` / `EX` cards of `simnec_export`'s NEC block |
| `sig=7, bare=True` | `%.7g`, no leading zero | `nec_export._gw` and `fit_card` when a card must shrink to 80 columns |
| `sig=6` | `%.6g` | `NEC2Engine.deck`'s `RP` fields (was `:g`) |
| `sig=7, style="E"` | `%.6E` | `engines/nec5._num` (now a one-line alias) |
| `sig=15` | `%.15g`, stepped down | `nec5_station._full` (now a one-line alias) |
| `sig=None` | `repr`, else `%.{n}g` from 17 | `ez_import._fmt`, `maa_import._fmt` (one-line aliases; the prose messages that quote a number use it too) |

`nec_export._num` is deleted. `simnec_export._fmt` and `_conductivity_token`
are left alone: the `.ssn` directive text is the SimNEC daemon's own
language, not a NEC deck field.

**What changed in the output.** Only fields that were over 20 characters.
Measured (`scratch/2403-deck-writers/byte_identity.py`, results in
`stage2/`): 1,965 cells (111 catalog designs and 13 invented network shapes,
by the NEC-2, NEC-4.2 and NEC-5 engine decks with and without an `RP` card,
the exporters, the three `/export_nec` downloads through the real route, and
the `.ez` listings in the three readings). 1,952 are byte-identical. The 13
that differ are exactly the cells that held a field over 20 characters, and
every changed line held one:

- `cat.wire.efhw_autotransformer` in the CLI's NEC-5 network writer:
  `-0.000565435599050987` style 21-character `_full` fields, now at most 20.
- The `.ez` listing (three readings each) of four models:
  `1.6699999832781032e-05` (22) is `1.6699999832781e-05`;
  `5.310000009139948e-11` (21) is `5.31000000913995e-11`; the two `NT`
  admittances at 21 and 22 characters lose their last digit or two.

The listing is not what AK solves. AK's bs2 impedance for the four changed
models is unchanged: three bit-for-bit, the fourth at 2.1e-14 relative
(`stage2/ez_answers.txt`).

**Gates.** `tests/test_deck_numbers_2403.py` (property test: 6,000 random
floats and the edge cases over eight modes, length and round-trip) and the
stage 2 section of `tests/test_deck_writer_census_2403.py` (no numeric field
over 20 characters in any deck any writer emits for the catalog, the seven
`.ez` fixtures and the network shapes). Reverting `ez_import._fmt` to
`repr`, or `nec5_station._full` to its old loop, turns the census red.

Not covered by the census, and why: the network designs' NEC-2 / NEC-4.2
engine decks (the multiport-Y structure decks) need a binary to be built and
are skipped when the stand-in binary refuses; they spell numbers through the
same `field`.

## Stage 3 (2026-12-04): the export spells the network

The measurements are in `scratch/2403-deck-writers/stage3/RESULTS.md`.

**One writer per dialect, the station inside it.** `nec5_station.station_deck`
takes `dialect="nec5" | "nec2" | "nec42"`. The circuit work is shared: lines
as `TL`, two-ports as `NT`, ideal throughs merged, a network with a part no
card spells reduced onto its terminals, the pinned knots measured. The
dialect's own writer spells the cards: `NEC5Engine.deck` for NEC-5, and
`nec_export`'s writer for NEC-2 and NEC-4.2, with the station's cards spliced
in (`nec_export.station_text`). In NEC-2 and NEC-4.2 a card end is a segment
centre, so a virtual node is a SEGMENT of one far phantom wire, each pinned
by `LD 4 tag k k 1e10`, and a vertex port is refused. Network cards fit the
record (80 columns for NEC-2, 120 for NEC-4.2, `fit_card`), and
`StationDeck.written_effect` measures what the lost figures do to Z (7e-8 on
an 80-column NT, under 1e-13 elsewhere).

**The exports carry the whole problem.** `export_nec(networks=True)` and
`export_nec5(networks=True)` write the station deck at the deck's one
frequency instead of the blanket refusal. The three downloads and
`antennaknobs export` pass it; the engines' per-port decks and the catalog
corpus keep the default. A sweep (`npoints > 1`) with a network is refused by
name.

**A lone shunt is placed, not refused.** On an undriven real gap it is an
`LD 4` of 1/Y in that segment. On a driven or virtual node it is a one-port
`NT` (Y12 = Y22 = 0) to a pinned phantom of its own. So a shorted stub across
the driven feed, which the NEC-5 writer used to refuse, is written in all
three dialects.

**Line phase.** nec2c, the licensed NEC-4.2 and NEC-5 phase a `TL` card at
c = 299.8 m·MHz (measured on a λ/4 pair), and so does the writer. momwire's
NEC-2 and NEC-4.2 launchers phase it at 299.792458, about 1e-4 on a λ/4 pair.
The CI gate writes at the launcher's c and pins that difference.

**Comments.** nec2c reads 133 characters of a line and stops on a longer
comment ("INCORRECT LABEL FOR A COMMENT CARD"). The station's `CM` lines are
wrapped inside the record.

**Gates.** `tests/test_deck_networks_2403.py`: every claimed shape (line,
shorted and open stub, parallel load, the 12-02 virtual feed, series RLC, L
and T tuner, transformer) in every dialect, run through momwire's launcher,
against AK's reducer on that launcher's own antenna Z, to a derived bound.
The licensed binaries and nec2c run the shipped deck, skip-guarded. Refusals
before and after (123 shapes, Sommerfeld):

| writer | refused before | refused after |
|---|---|---|
| NEC-2 | 42 (32 blanket) | 12: PortAtEnd 3, PortAtVertex 2, distributed 2, buried 3, graded 2 |
| NEC-4.2 | 38 (33 blanket) | 8: PortAtEnd 3, PortAtVertex 2, distributed 2, MININEC ground 1 |
| NEC-5 | 36 (31 blanket) | 5: distributed 3, PortAtEnd 2 |

Every remaining refusal names the construct and the dialect.

**The measurement is a solve, and it takes the solve gate.** Writing a
network measures the antenna with one momwire bs2 solve. `/export_nec`
runs it through `server._gated_deck_write`: the cost model's admission
(hosted, over the size cap the download is a 413 that says a solve was
needed and why it was refused), the session's lane (kind `deck_export`), and
for an opened deck or a block program the deck slot and its solve budget.
The solve carries the turn's CancelToken, so the budget's watchdog and a
disconnect stop it mid-solve. On the hosted server a writer called without
that token refuses before solving (`require_gate`,
`nec5_station.UNGATED_SOLVE_REFUSAL`), so a caller that writes a network
deck elsewhere (Files › Source for an `.ez`, stage 4) must go through
`_gated_deck_write` or it gets that refusal. Locally nothing is refused; the
download takes the lane, and measured, the solve costs 0.05 to 0.16 s on the
catalog's network designs at their default mesh.

**Follow-up (out of scope).** A self-tuning tuner in a download is tuned on
momwire bs2, the measuring engine, not on the engine slot the user is
viewing, so its tuned parts can differ slightly from that slot's own answer.
Passing the slot's engine to the writer is an adapter change.

## Stage 4 (2026-12-04): Files › Source for an `.ez` is AK's export deck

The **Files › Source, `.ez`** row above is the stage 1 record. Since stage 4,
`/design_source` for an `.ez` (an opened deck or a designs-folder file)
serves `server._ez_source`:

- **Which deck.** The export deck of the file's dialect, written by the same
  adapter writer `/export_nec` calls for it (`server._deck_writers`), so it
  is byte for byte what the gear menu's download writes. It is written at the
  **file's** settings: its frequency and the ground it seeds the app with
  (`server._file_settings_request`), no knob moved. The tab is per design;
  the download is the design as it is on screen.
- **Which dialect.** `ez_import.export_dialect`: the reading the file was
  opened in, else EZNEC's engine setting. The external NEC-5 is `nec5`,
  NEC-4 is `nec4` (the NEC-4.2 writer), and anything else is `nec2`. The
  builder class carries it as `file_ez_dialect`.
- **Labelled.** The response carries a `note`, which the pane shows above
  the text. It says whose deck this is, the dialect and why that dialect,
  that it runs as-is in that engine, and that it is not EZNEC's export. The
  file name is the download's (`m.nec5.nec`), so Copy and Download carry a
  deck, not a file pretending to be the `.ez`.
- **Refused.** Where the writer refuses, the response is `available: false`
  with a `reason`: "AK's NEC-5 deck for m.ez (…) cannot be written:" and
  the writer's own sentence. The pane shows that sentence and no text.
  With stage 3 the writers spell a network, and its measuring solve takes
  the solve gate here as in the download (`_gated_deck_write`); a gate
  refusal is the same `available: false` with the same prefix. Since stage
  3b all 7 EZNEC-written fixtures show a deck, in every reading. Five of
  them (`20m-10m-GP-WA7ARK`, `20m-2-Dipoles-1-CF`, `K6STI-RX-Loop`,
  `W6NBC_40m_Vert_2El_OVF`, `Basic-NEC5-DLoop-Vert-Inv`) drive a virtual
  segment with a current source behind the network; stage 3 refused them
  ("the current source on 'rig'"), and stage 3b writes that source (below).

What it fixes. A buried radial vertical is `GE -1` (NEC-5 `GE -1 0`), where
the listing wrote `GE 1`. The listing's unpinned spare far wire, `repr`
numbers, missing execute card, and `EX 6` under NEC-2 are no longer shown.

**`EzImport.nec_text` stays, as the reader's internal form.** `read_ez`
builds the model by parsing it (`parse_nec`) and then editing the parse.
About a dozen reader tests pin the readings through it. No route or CLI
command shows it, and `ez_source_view` is gone. So AK's answer for an `.ez`
is unchanged by construction: the solve never read the listing route.
Measured (2026-12-04, momwire dev tree `93673c88`): AK's bs2 impedance by
`repr`, before (`e65cf037`) and after, for the seven fixtures and four
invented models (the buried vertical under NEC-5 and NEC-4, the virtual
feed, a NEC-5 dipole), each in its own reading and in the NEC-5 reading.
All 22 are byte-identical.

Gates: `tests/test_files_source_ez_2403.py` (labelled deck equal to the
download, dialect per reading and engine, buried `GE -1` under NEC-5 and
NEC-4.2, the NEC-2 buried refusal, the virtual-segment case, every
fixture, a designs-folder `.ez`) and the frontend's `FilesPanel.test.tsx`
("an EZNEC .ez").

## Stage 3b (2026-12-04): a current source behind the network

The measurements are in `scratch/2403-deck-writers/stage3b/RESULTS.md`.

**The spellings.** `station_deck` writes a `DrivenCurrent` with each
dialect's own card, where stage 3 refused it:

| dialect | a current source on a node (real, or a pinned phantom) |
|---|---|
| NEC-5 | `EX 4` on the node's knot |
| NEC-4.2 | `EX 6` on the node's segment |
| NEC-2 | the gyrator, `nec_export.gyrator_pair`: `NT` of Y12 = Y21 = j from a pinned phantom segment of its own, carrying `EX 0` of j·I |

NEC-5 needs no gyrator: measured on the licensed binary, `EX 4` on a pinned
phantom knot that a `TL` or `NT` also ends on drives the node, as EZNEC's own
NEC-5 exports write it. NEC-4.2's `EX 6` on a pinned virtual segment is
EZNEC's NEC-4.2 spelling too. NEC-2 has no current source, so the station
writer uses the idiom `export_nec` already writes for a plain current source
(AK#1597): `_gyrator_cards` now builds its cards through the same
`gyrator_pair`, so the sign and scale contract that
`nec_import._collapse_gyrator_drives` reads back is one function, and the
plain-current-source exports are byte-identical.

**The gyrator's readout.** The impedance NEC-2 prints at the gyrator's
phantom segment is 1/Z of the node it drives (B = 1 S), and the deck says so
in a `CM` line. Its pin fixes nothing the network sees (the source holds
that segment's voltage, so the forced current is exact) and moves only that
readout, by 1/(R·|Z|), which the writer records as the segment's effect in
the tolerance.

**Gates.** `tests/test_deck_current_source_2403.py`:

- four invented shapes in every dialect (a current generator behind a
  line, a current source on the real feed with a stub, the 12-02 shape,
  a series RLC), on momwire's launchers against the reducer on that
  launcher's antenna, to stage 3's derived bound, with the printout's
  rounding taken on the number printed (1/Z for a gyrator): every cell
  within it, 1.0e-7 to 2.0e-5 against 2.1e-5 to 5.0e-5;
- two coupled current sources, where the drive and not only Z must be the
  deck's (one source cannot tell current from voltage, Z = V/I either way):
  every port within its bound on every binary (the worst 6.6e-5 against
  1.7e-4), where the same numbers as volts miss by 1.06 to 1.33;
- the five fixtures in every dialect (one per PR, four on main), all within
  their bound;
- Files › Source showing each fixture's deck in all three readings, equal
  to the download;
- the hosted download of a current-source network deck through
  `_gated_deck_write`, its solve under the turn's token, and the 413 over
  the cap;
- nec2c, the licensed NEC-4.2 and NEC-5 (skip-guarded): the shipped deck
  against the engine route on the same binary, for the invented shapes,
  the pair and the five fixtures. All within their bounds.

**A second comparator on momwire's NEC-2 and NEC-4.2 launchers.** A
multi-port design has no single Z_ant, so the comparator there is the
antenna's Y read off the ANTENNA INPUT PARAMETERS: one run per port, that
port at 1 V and every other port at an explicit 0 V source, whose row
prints the port's current. Those launchers' CURRENTS tables, which the
engine route reads, sit 2.4e-3 to 8.6e-3 (NEC-2) and 3.4e-4 to 8.9e-4
(NEC-4.2) from their AIP rows on the two-port fixtures, enough to fail the
route comparator on 5 and 2 fixtures while the AIP one passes all of them.
nec2c, the licensed binaries and momwire's NEC-5 launcher agree with the
route. This is the likely cause of stage 3's unattributed
`arrays.lumped_coupled_pair` 1.2e-3 on the NEC-4.2 launcher (not
re-measured).

**Refusals and bytes.** Stage 3 against 3b over stage 3's 123 shapes plus
the five fixtures and the four invented current shapes: 9 lifted in each
dialect (exactly those nine), none newly refused, and every remaining
sentence still names its construct and dialect (NEC-2 12, NEC-4.2 8,
NEC-5 5, stage 3's list). Stage 2's byte-identity harness: 1,965 of 1,965
cells identical, `inv.current_source` (the plain gyrator) included.
