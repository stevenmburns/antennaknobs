# A jacket's dielectric loss: on the charge, or as EZNEC's series R' (AK#1997)

The evidence behind `engines/_nec_wire.py` leaving the loss out of every NEC
deck and saying so. Run 2027-01-01 at momwire v0.112.0, free space.

| script | what it measures |
|---|---|
| `crosscheck_0206.py` | EZNEC capture 0206, loss on and off, as momwire models it and as EZNEC's `LD 2` card spells it |
| `length_ladder.py` | the two spellings over the dipole's length |
| `effect.py` | a 14.1 MHz dipole's feed R at several loss tangents |

## Capture 0206

0.5 m, 0.5 mm conductor, 1.0 mm jacket, εr 2.5, loss tangent 0.01, 11 segments.

| | loss off | loss on | change |
|---|---|---|---|
| bs2, on the charge | 92.828 + 119.884j | 93.350 + 119.806j | +0.522 - 0.079j |
| bs2, EZNEC's cards | 92.828 + 119.885j | 93.331 + 119.831j | +0.503 - 0.054j |
| sg, on the charge | 92.820 + 119.804j | 93.342 + 119.726j | +0.521 - 0.079j |
| sg, EZNEC's cards | 92.820 + 119.804j | 93.323 + 119.750j | +0.503 - 0.054j |
| sinusoidal, on the charge | 90.861 + 116.379j | 91.368 + 116.304j | +0.507 - 0.075j |
| sinusoidal, EZNEC's cards | 90.861 + 116.379j | 91.353 + 116.327j | +0.492 - 0.052j |
| razor2p, on the charge | 90.750 + 101.291j | 91.257 + 101.202j | +0.508 - 0.089j |
| razor2p, EZNEC's cards | 90.750 + 101.291j | 91.247 + 101.225j | +0.497 - 0.066j |
| NEC-2 (PyNEC), EZNEC's cards | 91.328 + 118.086j | 91.822 + 118.033j | +0.493 - 0.052j |
| NEC-5, EZNEC's cards | 90.737 + 101.25j | 91.234 + 101.18j | +0.497 - 0.07j |

NEC-5 was run on the captured deck as EZNEC wrote it, and again with the loss
taken out (`LD 2,1,0,0,0.,1.318335E-7,0.`). Its change is razor2p's on the same
cards, and 2 % under razor2p's with the loss on the charge.

## Over the length

bs2, 81 segments, the same wire; added feed resistance, ohm.

| length, wl | on the charge | series R' | series / charge |
|---|---|---|---|
| 0.10 | 6.2506 | 0.0357 | 0.006 |
| 0.20 | 1.0847 | 0.0991 | 0.091 |
| 0.30 | 0.6226 | 0.1808 | 0.290 |
| 0.40 | 0.5021 | 0.3050 | 0.607 |
| 0.46 | 0.5144 | 0.4193 | 0.815 |
| 0.50 | 0.5608 | 0.5240 | 0.934 |
| 0.60 | 0.8701 | 0.9706 | 1.116 |
| 1.00 | 2.9802 | 1.0945 | 0.367 |
| 1.25 | 1.4119 | 0.9293 | 0.658 |
| 1.50 | 1.7758 | 1.7173 | 0.967 |
| 2.00 | 3.3312 | 1.9087 | 0.573 |
