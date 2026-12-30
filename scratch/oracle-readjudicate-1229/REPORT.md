# Re-adjudicating momwire-vs-NEC-5 over Sommerfeld ground with the patched oracle (2026-12-29)

Both NEC-5 builds are black boxes here. Only their input decks and printouts were used.

- **Old:** `/tmp/n5bin/nec5cl-x13-static` (unpatched x13, sha256 `7ebf343d…`).
- **New:** `~/antennas/nec5-oracle/nec5cl-oracle` (patched, sha256 `de196bfe…`, `OMP_NUM_THREADS=4`).
- **Box:** Rocketlake.
- **antennaknobs:** `study/2526-oracle-readjudicate` at `df54b27b`.
- **momwire:** submodule at `3ded6f80`, which is the recorded pointer and also origin/main, so there is no dev-mode split.
- razor2p and bs2 run through antennaknobs' `MomwireEngine` for the catalog ladders, and through momwire's NEC-5 drop-in (`momwire.dropin.nec5._shell.render`) for the decks.

## 1. AK#1526: `verticals.four_square` over Sommerfeld ground

The harness is #1516's own `run_ladders.py` (587465c8), copied unchanged as `run_ladders_1526.py` and run with `--designs verticals.four_square` once per NEC-5 build. That is 30 cells per build, all ok. `analyze_1526.py` produces `analysis_1526.md`.

- NEC-5's free-space answers are bit-identical between the old and new builds at every rung.
- razor2p and bs2 are byte-identical between the two runs (asserted).

| rung | razor2p−NEC-5, Sommerfeld, old | razor2p−NEC-5, Sommerfeld, new | razor2p−NEC-5, free space |
|---|---:|---:|---:|
| ×1 (21) | 2.00 % (worst port 2.00) | 0.221 % (worst 0.232) | 0.227 % |
| ×2 (42) | 1.84 % (1.87) | 0.218 % (0.234) | 0.222 % |
| ×4 (84) | 1.73 % (1.85) | 0.216 % (0.236) | 0.222 % |
| ×8 (168) | 1.67 % (1.84) | 0.219 % (0.242) | 0.224 % |
| served (40) | 1.84 % | 0.216 % | 0.224 % |

The ground's contribution is ΔZg = Z_somm − Z_free at the same mesh. The table gives it for ports 1 and 3, where |ΔZg| is 0.3–0.77 Ω:

- razor2p and new NEC-5 agree to 2.8–5.0 % of ΔZg, which is ≤ 0.02 Ω and near the printout's 5-digit resolution.
- razor2p and old NEC-5 differ by 94–205 % of ΔZg. The old build even had the wrong sign on Re ΔZg at port 1.
- Port 0's ΔZg is ≤ 0.06 Ω, so relative figures there are print noise.

**Verdict: closed by the oracle fix.** Over ground, razor2p−NEC-5 drops to the free-space floor (0.216–0.221 % against 0.222–0.227 %) at every rung.

**Side effect on #1516's record:**
- On four_square over Sommerfeld ground, bs2−NEC-5 at ×8 is now 3.59 %. It was 1.72 %.
- razor2p−bs2 is unchanged at 3.41 %.
- So the old NEC-5 error had been pulling NEC-5 toward bs2 on this design.
- Other #1516 designs are free space and do not move.

## 2. Census of committed NEC-5 Sommerfeld references

**Method.**
- Every committed printout carrying the NEC-5 banner was collected: 593 files across both repos.
- Kept: licensed-build printouts (line 2 `x13`) that print `SOMMERFELD SOLUTION`. That is **114** printouts, listed in `census_list.txt`.
- Excluded: 108 momwire-written goldens (`golden_printouts/`, `stable_path_goldens/`), which are not NEC-5 answers.
- `census_fixtures.py` finds each printout's deck and runs it on both builds. It checks that the **old rerun reproduces the committed table**, and it did for 114 of 114. It then measures how the new build moves feed Z, segment currents and TOTAL gain, and also runs razor2p and bs2.
- `summarize_census.py` produces `census_fixtures.md`.

| folder | Sommerfeld NEC-5 printouts | would move |
|---|---:|---:|
| `momwire/tests/fixtures/eznec/printouts` | 52 | 0 |
| `…/rp_normalized_gain` | 12 | 0 |
| `…/ge_contact_1457` | 6 | 0 |
| `…/eznec_split_1281` | 5 | 0 |
| `…/eznec_fr_step_1508` | 4 | 0 |
| `…/near_buried_1653` | 4 | 0 |
| `…/razor2p_grounded_base_load_2440` | 4 | 0 |
| `…/razor2p_load_weighting_2416` | 4 | 0 |
| `…/crossing_below_member_2192` | 3 | 0 |
| `…/eznec_crossing_source_1282` | 3 | 0 |
| `…/nec42_two_radius_crossing_2411` | 3 | 0 |
| `…/sg_two_radius_1630` | 3 | 0 |
| `…/eznec_load_probes_1110` | 2 | 0 |
| `…/eznec_multi_voltage_network_1105` | 2 | 0 |
| `…/somm_far_1258` | 2 | **2** |
| `…/eznec_ld5_virtual_1096` | 1 | 0 |
| `…/eznec_multi_run_1237` | 1 | 0 |
| `…/eznec_ne_spherical_1257` | 1 | **1** |
| AK `tests/fixtures/nec5` | 2 | 0 |
| **total** | **114** | **3** |

**Results.**
- 111 of 114 are bit-identical on feed Z, currents and gain.
- The 3 that move share one deck geometry: a λ/2 dipole 1 λ up at 299.8 MHz, so 2h = 2 λ.
  - Feed Z moves 4.75e-4 and currents 4.6e-4 of peak.
  - razor2p's feed-Z distance to NEC-5 drops from 4.43e-4 to 3.2e-5.
  - bs2 goes from 8.76 % to 8.71 %. That is bs2's feed convention (#2496), not ground.
- razor2p's distance to NEC-5 over all 114 printouts: 99 unchanged, 3 shrink, 0 grow. The other 12 are not comparable because razor2p refuses them by name: GE 0 contact and the buried/GE 1 witness decks.

**Near fields on the 3 moving decks** (`near_field_1257.py` → `near_field_1257.md`). The **"licensed engine's near-zenith defect"** that momwire excludes in tests (elevation 81.5–90°) is the same defect, and the patch removes it:

| deck, range | points in the 81.5–90° band | old→new change | razor2p vs old | razor2p vs new |
|---|---:|---:|---:|---:|
| `dipole-ne1-ground`, 10 m | 2 | 0.44 % | 0.44 % | 2.3e-5 |
| `dipole-ne1-ground`, 1000 m | 2 | ≈100 % (old ~290× too large) | ≈100 % | 2.5e-3 |
| `grazing-near`, 20 m | 16 | 23 % | 23 % | 2.1e-4 |
| `grazing-near`, 50 m | 16 | 68 % | 68 % | 7.3e-5 |
| `grazing-far`, 1000 m | 16 | ≈100 % | ≈100 % | 4.1e-3 |

Below 15° elevation the change is ≤ 5.6e-4. In the mid band it is ≤ 1 % at 10–20 m and ≤ 6.4e-4 at 50–1000 m.

**AK `scripts/bench_nec5_ground.py`** (λ/2 dipole at 28.5 MHz, h = 0.02–1.0 λ; `rerun_bench_nec5_ground.py` → `bench_nec5_ground.md`):
- Bit-identical at every h ≤ 0.75 λ, at N = 20, 40 and 80.
- At h = 1.0 λ, NEC-5 moves 3.9–4.1e-4. razor2p−NEC-5 goes from 8.5–8.7e-4 to 4.9e-4, which is the same as its 3.8–8.5e-4 floor at the lower heights.
- The pinned 0.048 λ point (`tests/test_nec5_engine.py`) does not move.

**momwire#2099's 591-deck seam survey** cannot be rerun. Its decks and printouts were in a session scratchpad (`…/71406c55…/scratchpad/nec5-enum/`), and that folder is now empty: 4 empty subfolders, 0 files. No generator is committed in either repo. Its ground-contact row (GN 0 / GN 2 contact, 1.4–5.1 %) is covered by `ge_contact_1457` (bit-identical) and by the #1663 recheck below.

**Inline NEC-5 constants in tests.** These were screened, not rerun. The ones found sit at low height or buried, where nothing moved in any rerun above:
- Beverage at 2.5 m, 1.83 MHz.
- Junction and buried decks.

## 3. Other open issues where NEC-5 and one of ours disagree over ground

Trackers were searched for open issues matching NEC-5 / Sommerfeld / GN 0 / GN 2 / finite ground / buried. `recheck_issues.py` → `recheck_issues.md`, with invented decks shaped like each issue's reproducer.

| issue | deck | NEC-5 old→new | razor2p→NEC-5 | verdict |
|---|---|---|---|---|
| momwire#1663, contact over GN 2 | 10 m vertical, 7.1 MHz, N 11–81 | bit-identical; matches the issue's table digit for digit | 2.22–2.29 %, unchanged | unchanged |
| momwire#1687, wire within ~2a of the interface | invented slant: 5 m vertical, 4 × 5.18 m radials to −5 cm, 14 MHz | bit-identical | 0.13–0.61 %, unchanged | unchanged |
| momwire#2099, ground-contact row | `ge_contact_1457` fixtures | bit-identical (6/6) | razor2p refuses GE 0 contact by name | unchanged |
| momwire#2496, buried part | 0.5 m dipole at −0.5 m, 300 MHz | bit-identical | 1.1–4.0e-4, unchanged | unchanged |

Not rechecked:
- AK#1900 and momwire#2220: NEC-4.2.
- AK#2457: xnec2c.
- momwire#2494: free space.
- momwire#2498: closed.

None of these issues is in the regime where the defect shows: source height + observation height above ~1.5 λ, at significant horizontal separation.

## What would move if the committed references were regenerated (none were)

1. `momwire/tests/fixtures/eznec_ne_spherical_1257/dipole-ne1-ground.out`: feed Z 4.75e-4, near field ≤ 1 % off-zenith, and the 81.5–90° band at 1000 m changes by its whole value.
2. `momwire/tests/fixtures/somm_far_1258/grazing-near.out`: same feed Z; zenith band 23 % (20 m) and 68 % (50 m).
3. `momwire/tests/fixtures/somm_far_1258/grazing-far.out`: same feed Z; zenith band ≈100 % at 1000 m.

Text that follows from these:
- The two READMEs (`eznec_ne_spherical_1257/README.md`, `somm_far_1258/README.md`) describe the near-zenith band as NEC-5's own defect.
- `_kept()` in `momwire/tests/test_somm_far_1258.py` excludes that band.
- `test_the_licensed_zenith_defect_is_what_the_exclusion_says` in `momwire/tests/test_eznec_ne_spherical_1257.py` asserts that the cone is more than 100× the zenith. **It would fail on a regenerated printout.**
- With the patched oracle, razor2p matches that band to 2e-5 – 4e-3.

Not fixtures:
- `docs/status/2026-08-12-nec5-ground-phase3a.md` (dated record) holds the bench's h = 1 λ row, which would move by 4e-4.
- #1516's `README.md` records four_square's Sommerfeld bs2−NEC-5 as 1.72 % at ×8; with the new build it is 3.59 %.
