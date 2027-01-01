# A mesh step near the source, NEC-2 against bs2 (AK#1900)

The evidence behind `src/antennaknobs/source_step.py`. NEC-2 is PyNEC; the
reference is momwire bs2 on the same wires, in free space. 14.2 MHz, run
2027-01-01 at momwire v0.112.0.

| script | what it measures |
|---|---|
| `probe_dipole.py` | R against the step ratio, for a joint 0 to 4 segments from the source, at two wire radii |
| `probe_sides.py` | a step on one side against both, and a source longer than its neighbours |
| `catalog.py` | every catalog design as shipped, then with its unfed wires refined; rows in `catalog.jsonl` |
| `who_moves.py` | on designs still apart after that, which of the two engines moved |

## The dipole

R low by, a step on both sides:

| joint | | | |
|---|---|---|---|
| beside the source | 1.2:1, 0.9-2.0 % | 2:1, 4.1-7.8 % | 2.4:1, 5.6-10.6 % |
| one segment away | 2.4:1, 0.9 % | 5.5:1, 3.9-4.2 % | 7:1, 5.1-6.3 % |
| two away | 5:1, 1.5 % | 9:1, 3.8-4.1 % | 11.8:1, 5.5-6.0 % |

The sides add: 3:1 on one side is 3.4 %, 2:1 on both 4.0 %. A source longer than
both neighbours reads high: 3.7 % at 1:3, 4.5 % at 1:5; with one side only it
levels off near 2.4 %. The bars (mean of the two sides: 2.0, 5.5, 9.5, and 0.25
for a long source) are where each curve passes about 4 %.

## NEC-4.2

Not run here: no licensed binary is configured on this box. The bars rest on
the six rungs already recorded in `../1767-buried-dipole/README.md` against
NEC-5, which fall on the same curves: 6.8 % at 2.4:1 and 1.1 % at 1.2:1 beside
the source, 6.1 % at 7:1 one away, 6.2 % at 11.8:1 two away.

## The catalog

The note fires on **26 of the 104** designs PyNEC can mesh (`elt_whip` was
meshed, not solved). Seven more are refused by PyNEC (node ports, graded
wires); NEC-4.2 meshes two of those and neither fires. The smallest step that
fires is 2.14:1 and the largest that does not is 1.75:1, so no design sits at
the bar.

After refining every unfed wire by the worst step, NEC-2's Z moved by 1.9 to
37 % on the 26, and bs2's by under 2 % on all but `trap_fan_dipole` (7.4 %) and
`fandipole` (4.1 %). The step is NEC-2's error.

Evening the mesh out is **not** a sure cure. The two engines came closer on 15
of 26. They moved apart on the other 11: `hexbeam`, `inverted_l`,
`faceted_helix`, `stub_matched_vertical`, `vertical`, `collinear_stub`,
`inverted_l_tmatch`, `vbeam`, `trap_fan_dipole`, `fandipole` (2.6 to 28 %) and
`beverage` (15 to 45 %). So agreement as shipped is partly luck on those, and
the note offers momwire or NEC-5 first. The weakest firing is `collinear_stub`,
where NEC-2 moves 1.9 %.
