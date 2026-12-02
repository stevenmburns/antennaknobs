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
| `ez_import.py` | the `.ez` listing `EzImport.nec_text`, shown as Files › Source |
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
| Files › Source, `.ez` | `/design_source` → `_source_text` → `ez_import.ez_source_view` | **`EzImport.nec_text`** | the reading's (`nec2` / `nec4` / `nec5`) | `ez_import._fmt` = `repr()`, up to 22 chars measured; `fit_card` shortens a field only when its card passes 80 columns | imitates EZNEC: a far virtual wire 100 λ out with `LD 4 1e+10` pins, a spare far wire (99 λ, unpinned) for one-port `NT`s (stubs, parallel loads), frequency-dependent elements as **placeholder cards** | the text `parse_nec` reads to build the design, but not the model: see below |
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
