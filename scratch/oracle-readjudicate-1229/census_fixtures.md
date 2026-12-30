Printouts examined: 114; status: {'ok': 114}

Old x13 rerun reproduces the committed feed table (<= 0.0002): 114 of 114

Committed printouts the patched oracle would change (Z > 0.0002 rel, or currents > 1e-4 of peak, or gain > 0.01 dB): 3 of 114

| printout | rows | Z new vs committed | I new vs committed | gain dB | razor2p→old | razor2p→new | bs2→old | bs2→new |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `mw:eznec_ne_spherical_1257/dipole-ne1-ground.out` | 1 | 0.0475 % | 0.0463 % | — | 0.0443 % | 0.00321 % | 8.76 % | 8.71 % |
| `mw:somm_far_1258/grazing-near.out` | 1 | 0.0475 % | 0.0463 % | — | 0.0443 % | 0.00321 % | 8.76 % | 8.71 % |
| `mw:somm_far_1258/grazing-far.out` | 1 | 0.0475 % | 0.0463 % | — | 0.0443 % | 0.00321 % | 8.76 % | 8.71 % |

razor2p distance to NEC-5 (feed Z), old → new oracle: {'unchanged': 99, 'razor2p not comparable': 12, 'shrinks': 3}

| folder | Sommerfeld NEC-5 printouts | would move |
|---|---:|---:|
| `mw:crossing_below_member_2192` | 3 | 0 |
| `mw:eznec/printouts` | 52 | 0 |
| `mw:eznec_crossing_source_1282` | 3 | 0 |
| `mw:eznec_fr_step_1508` | 4 | 0 |
| `mw:eznec_ld5_virtual_1096` | 1 | 0 |
| `mw:eznec_load_probes_1110` | 2 | 0 |
| `mw:eznec_multi_run_1237` | 1 | 0 |
| `mw:eznec_multi_voltage_network_1105` | 2 | 0 |
| `mw:eznec_ne_spherical_1257` | 1 | 1 |
| `mw:eznec_split_1281` | 5 | 0 |
| `mw:ge_contact_1457` | 6 | 0 |
| `mw:near_buried_1653` | 4 | 0 |
| `mw:nec42_two_radius_crossing_2411` | 3 | 0 |
| `mw:razor2p_grounded_base_load_2440` | 4 | 0 |
| `mw:razor2p_load_weighting_2416` | 4 | 0 |
| `mw:rp_normalized_gain` | 12 | 0 |
| `mw:sg_two_radius_1630` | 3 | 0 |
| `mw:somm_far_1258` | 2 | 2 |
| `tests/fixtures/nec5` | 2 | 0 |
