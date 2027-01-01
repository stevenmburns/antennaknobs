---
title: NEC-2 as an external engine
description: Point antennaknobs at a NEC-2 console binary you already have — nec2c, nec2++ or 4nec2's nec2dxs — and get NEC-2 physics without a GPL library in the install.
---

antennaknobs has had NEC-2 physics from the start, through the optional
`pynec-accel` package and the [PyNEC engine](/reference/solver/). What it
could never do is **ship** it. `pynec-accel` wraps nec2++, which is GPLv2,
so putting it inside a distributed artefact — the frozen Windows workbench,
the published Docker image — would make that artefact a combined work with
the source-offer and notice obligations that carries. The published image
has always been built `INCLUDE_PYNEC=0` for exactly this reason.

So there are now two ways to reach NEC-2, and they differ only in the
coupling:

| | how it is reached | what antennaknobs distributes |
|---|---|---|
| `pynec` | linked into the process, via `pip install pynec-accel` | nothing; you install it |
| `nec2` | a console binary you own, run as a subprocess | nothing at all |

The second is the shape the [NEC-5 engine](/reference/nec5/) already proved:
a deck written to a temporary directory, your executable run over it, its
printout parsed back into the same impedance, current and pattern readouts
every other engine serves. Text in, text out, nothing linked — so a bundle
can offer NEC-2 without inheriting its licence.

**You very likely already have a binary.** 4nec2 installs a console NEC-2 as
`nec2dxs*.exe` beside its GUI; `nec2c` is in most Linux distributions'
package repositories; `nec2++` is a free download.

## Pointing at it

One environment variable:

```bash
export NEC2_EXE=/usr/bin/nec2c
antennaknobs sweep dipoles.invvee --engine nec2
```

On Windows, in the same PowerShell window that starts the workbench:

```powershell
$env:NEC2_EXE = "C:\4nec2\exe\nec2dxs11.exe"
```

And for someone who double-clicks the workbench rather than typing a
command, a one-line text file `NEC2_EXE.txt` beside
`antennaknobs-workbench.exe` holding the path does the same, and so does
`nec2_exe` under `[engines]` in [`settings.toml`](/reference/web/#where-the-workbench-starts-settingstoml). Strongest
first: the workbench's `--nec2-exe PATH` flag, the variable, `settings.toml`,
then `NEC2_EXE.txt`.

`nec2` joins the engine roster only when the binary **runs** — not merely
when the path exists. The engine writes a one-wire deck, runs it once, and
requires a parseable printout back. That is deliberate and was learned the
hard way on the NEC-5 lane: a variable pointing at the wrong executable used
to produce an engine tab that failed only at the first solve, with the wrong
program's error text. A path is a fact about your filesystem; being a NEC-2
is not.

## Two command lines, and why you do not have to say which

There is no single NEC-2 invocation. `nec2c` and `nec2++` take the file names
as arguments:

```
nec2c -i model.nec -o model.out
```

while 4nec2's `nec2dxs*.exe` reads the input and output file names from
standard input, the way NEC-5's `NEC5CL` does. antennaknobs tries the
argument form, then the standard-input form, and remembers which one your
binary answered — keyed on the file itself, so replacing it in place is
noticed. **The choice is never made from the file name**, because a renamed
binary, a wrapper script and a symlink are all ordinary things.

A build that writes its report to standard output instead of to the named
file works too. That is a working NEC-2, and treating it as a failed run
would be our bug, not yours.

## What it refuses, and why that is the point

The engine refuses three geometries **by name**, before your binary sees
them:

- a wire **below** the ground plane;
- a wire **crossing** the plane mid-span;
- a wire **lying in** the plane, where its own image coincides with it.

The first two matter more than they look. NEC-2's ground is a boundary
condition on the fields above it — there is no below-ground medium in the
formulation at all. Handed a buried wire, nec2++ does not complain: it
solves the wire **as if it were in air** and prints a number. For an engine
you are using as a cross-check, a confident wrong answer is the worst
possible failure, so the wrapper declines rather than pass it on. For buried
conductors use the momwire engine, whose buried serve is certified, or
NEC-5, whose Sommerfeld path serves them.

In free space there is no plane and nothing to refuse: a free-space model may
sit anywhere, `z = 0` and below included.

One more refusal comes from the deck itself, and it is shared with the
`.nec` download button, because it comes from the same writer: **graded
meshes** (the per-edge segment spelling) — a card deck numbers wires by tag,
and expanding a graded wire into several cards would shift every `EX` / `LD` /
`NT` reference that names one.

## Networks: one deck per port

A **transmission line, transformer, virtual driver or self-tuning tuner** has
no NEC-2 card of its own. The download writes such a design as one station
deck at the deck's one frequency ([the station as one deck](/reference/simnec/#the-station-as-one-nec-5-deck)):
lines as `TL`, two-ports as `NT`, virtual nodes as pinned segments of a far
phantom wire; a self-tuning tuner is refused (tune it, then write its parts),
and so is a sweep. The `nec2` engine solves it anyway, the way `pynec` and `nec5` do:
it runs one deck per real port — that port's segment centre driven at 1 V, the
others shorted — reads the currents into the antenna's multiport admittance,
and reduces the network on it. The currents, the power budget and the pattern
then come from one more deck driving every port at the voltage the network
resolves, with the gain reported per watt the network's **sources** deliver,
so a lossy feedline lowers the gain the way it does on the other engines.
A self-tuning tuner tunes from NEC-2's own admittance. The Files view shows
every one of those decks.

## The deck is the download button's deck

`nec2` does not have a deck writer of its own. It uses
`antennaknobs.nec_export.export_nec` — the module behind **Download .nec** —
so the deck your binary runs is the same text you would have downloaded, wire
tuple for wire tuple. That is not a convenience: a second writer is how the
two would drift apart, and the drift would show up looking like an engine
disagreement rather than like a bug in one of ours.

It also means a `nec2` result is reproducible by hand. Download the deck, run
your own binary over it, and you should get the printout antennaknobs parsed.
A network design's per-port decks come from the same writer's lines but are
not a download; the Files view shows each one.

One ground needs two cards. The
[MININEC-type ground](/reference/web/#the-mininec-type-ground) is `GN 1` for
the currents, then a `GD` circular cliff at radius 0 and height 0 carrying the
soil. Only a cliff-mode pattern request reads that cliff, so this engine asks
for patterns with `RP 3` over it; an impedance-only run sees the perfect
ground, which is the right answer for this ground. 4nec2 runs its own `GN 3`
the same way.

## Efficiency and the power budget

The engine reads NEC-2's own **POWER BUDGET** block — input power, radiated
power, structure loss, network loss and efficiency — and the web lane's
efficiency and power-budget rows come from it, exactly as the NEC-5 lane's come
from its printout. A plain `XQ` deck already carries the block, so this costs
nothing extra; a build that only prints one alongside a pattern request gets a
single retry with the smallest possible `RP` card, measured at about 10 ms
against solve times of 0.45 s and 1.1 s on 43-segment and 1376-segment decks —
inside the process-startup noise either way.

**If the block cannot be read, the solve refuses.** It does not fall back to
100 % efficiency and zero input power. Those are the values the response fields
default to, they look exactly like a lossless antenna, and shipping them would
be the same confident-wrong-answer failure this engine refuses a buried wire to
avoid.

Verified against `nec2c` 1.3.1 on a machine that has one, through
`NEC2Engine.solve_snapshot()`:

| design | Z | efficiency | input power |
|---|---|--:|--:|
| `dipoles.invvee` | 48.5320 − 8.1039j | 100.00 % | 10.02 mW |
| `beams.owa_yagi_6el` | 50.3630 + 9.1763j | 98.47 % | 9.61 mW |
| `dipoles.pota_invvee` | 62.4020 + 0.0779j | 96.00 % | 8.01 mW |

The first row is 100 % because that design's wires are perfect conductors, which
is the right answer rather than a missing one — the other two are what show the
number is read from the printout and not assumed.

For the same reason, a printout carrying the binary's own complaint is reported
as that complaint. A deck the engine rejects used to surface as "no POWER
BUDGET", which is true and useless — it names the block that is missing rather
than the reason it is.

## What to expect from the numbers

`nec2` and `pynec` are the same code family reached two ways, so on a design
both serve they should agree closely — nec2c and nec2++ are independent
implementations of one formulation, and a few tenths of a percent is the
normal spread. A larger gap is worth reading as a finding rather than noise:
the [solver page](/reference/solver/) is how antennaknobs treats
cross-engine differences generally.

Against **momwire** or **NEC-5** the spread is a formulation difference, not
an error in either. That is the whole reason for having three.

### A mesh step near the source

One difference is an error, and it belongs to NEC-2 and NEC-4.2. Both put the
source's volts on one segment, and both read the input resistance low when the
segments next to that one are longer. momwire and NEC-5 do not. On a 14.2 MHz
dipole, against momwire `bs2` on the same wires, NEC-2's resistance is low by:

| where the segment length steps, on both sides | | | |
| --- | --- | --- | --- |
| beside the source segment | 1.2:1, 1–2 % | 2:1, 4–8 % | 5:1, 13–26 % |
| one segment away | 2.4:1, 1 % | 5.5:1, 4 % | 11.8:1, 10–11 % |
| two segments away | 5:1, 1.5 % | 9.5:1, 4 % | 11.8:1, 6 % |

A step on one side only costs about half as much. A source segment *longer* than
its neighbours reads high instead, by 4 to 5 % at 4:1 and beyond. NEC-4.2's
figures on the catalog's buried dipole, against NEC-5, follow the same table.

When a design is past about 4 %, the solve carries an advisory naming the wires,
the ratio and the engine. It appears on the PyNEC, NEC-2 and NEC-4.2 tabs, on
the command line as an `advisory:` line, and in an exported NEC-2 or NEC-4 deck
as `CM` lines. Nothing is refused and nothing is remeshed for you.

The sure remedy is to take the number from momwire or NEC-5. The other is to
even the segment lengths out from the source: give the longer-segmented wires
beside it more segments, then the joints beyond, and check that the answer
settles. Over the 26 catalog designs that draw the note, refining around the
source moved NEC-2's impedance by 2 to 37 % and momwire `bs2`'s by under 2 % on
24 of them, and it brought the two together on 15. Where several wires meet at
the feed, as in a fan dipole, or radials do, NEC-2 had still not settled.
