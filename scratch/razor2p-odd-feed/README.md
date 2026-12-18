# Does antennaknobs' razor2p route feed designs half a segment off-centre?

Study, 2026-12-17. No fix here. The proposals at the end are for Steve to
choose from.

- antennaknobs `origin/main` 92236377. The momwire submodule is at its
  recorded pointer, 603f979f (v0.107.0), not moved and not in dev mode.
- Built on Rocketlake (`~/ak-12`).
- Licensed NEC-5 ran as a black box on Haswell: `nec5-ripplefix`, sha256
  `4f27b568…e255b`, `OMP_NUM_THREADS=1`, under `flock -s ~/timing.lock`.
  It was reached through antennaknobs' own `NEC5Engine`, with `NEC5_EXE`
  pointed at `nec5_on_haswell.sh`.

## Answer

**On the ordinary route, no.** Every design that is fed at its centre is fed
exactly at the centre on razor2p. antennaknobs gives every fed wire an EVEN
count on razor2p, so the centre is a knot. A positioned port is fed exactly
too, because antennaknobs splits the wire there.

The census covers 108 catalog designs: 230 gap feeds and 6 node gaps. No
ordinary feed is off its request by more than 6e-11 h.

**The one off-centre route is the distributed (finite-gap) port.** antennaknobs
expands such a port into one sub-feed at each segment CENTRE of its gap edge,
whatever basis it is solving on. razor2p then snaps each sub-feed to a knot.

- On `wire.sterba_tl` this puts half of each of five ports' drive on the gap
  edge's lower end knot.
- That moves the design's impedance by **24 %**: 67.11 − j31.23 Ω, where NEC-5
  gives 65.24 − j15.49 Ω at the centre knots.
- razor2p itself, fed at the same centre knots with point gaps, agrees with
  NEC-5 to 0.24 %.

`wire.zepp` takes the same route and happens to come out centred. NEC-5
refuses a distributed port by name, because a knot-weighting rule for one "has
not been derived" (antennaknobs#1410). razor2p accepts the same port without
refusing.

## Q1. Segment counts and where razor2p puts each feed

`probe_feed_placements.py` builds `MomwireEngine` on `momwire:razor2p` the way
the CLI's factory does:

- the engine density, `nominal_nsegs` = 40;
- the CLI's ground;
- default parameters.

It then constructs the solver the engine would solve with and reads the
solver's own `feed_placements()`. No solve runs.

The offset is `placed - requested`, in units of h, the segment length of the
fed edge.

Sample from the brief:

| design | fed edge: segments (h) | feed | offset |
|---|---|---|---|
| dipoles.dipole_turnstile | 78 (64.8 mm), ×2 | centre of each dipole | 0.000 h |
| dipoles.invvee | 2 (50 mm), the house gap wire | centre knot | 0.000 h |
| dipoles.ocf_dipole | split at 0.18, node gap | knot shared by the two pieces | exact (a knot by construction) |
| beams.yagi | 2 (50 mm) | centre knot | 0.000 h |
| verticals.vertical (4 radials) | 2 (25 mm) | centre knot | 0.000 h |
| loops.quad | 40 (66.2 mm) | centre knot | 0.000 h |
| loops.horizontal_loop | 42 (65.8 mm) | centre knot | 0.000 h |

Across the whole catalog:

| | count |
|---|---|
| designs probed | 111 |
| refused on razor2p before any feed is placed: `junction_ports` is not supported (`beams.yagi_endport`, `dipoles.invvee_endport`, `wire.sterba_bl`) | 3 |
| gap feeds placed | 230 |
| node gaps (`PortAtVertex`, on a knot by construction) | 6 |
| fed edges with an ODD count | 1 (sterba_tl's 35-segment edge, which a snapped sub-feed reached at its corner knot; no port is authored on it) |
| feeds off their request by more than 1e-6 h | **20, all distributed sub-feeds, in 2 designs** |

Off-centre feeds:

| design | port kind | sub-feeds | where they land |
|---|---|---|---|
| wire.zepp | 1 distributed port on a 2-segment gap edge | 2, at 0.25 and 0.75 of the edge | Both land on the edge's centre knot, at +0.5 h and −0.5 h. The edge starts at a free wire end, which carries no basis, and the 0.75 sub-feed's tie goes to the smaller arclength. The net drive is the centre knot. |
| wire.sterba_tl | 9 distributed ports, each on a 2-segment gap edge (h = 156.4 mm) | 18 | 4 ports collapse onto the centre knot, as on the zepp. 5 ports sit on an edge whose LOWER end is a basis-carrying knot, so the 0.25 sub-feed ties and takes that knot. Half the port's drive is then at the edge's end and half at its centre, a net shift of −0.5 h, where 0.5 h is 78 mm. |

Imported decks keep their own counts, so the catalog's parity rule might not
reach them. `probe_file_decks.py` reads invented decks through
`builder_from_text`: a 10 m free-space dipole.

| deck | what antennaknobs hands razor2p | feed |
|---|---|---|
| 21 segments, EX on segment 11 | 22 segments: a fed wire's count is bumped to even | the centre knot, 0.000 h |
| 11 segments, EX on segment 6 | 12 segments | the centre knot, 0.000 h |
| 20 segments, EX on segment 10, the NEC-2 centre of a segment beside the middle | split at the requested point, node gap | exact |

## Q2. How much the offset moves the answer

`probe_feed_offset_dz.py` runs at density 40 on the CLI's ground. |ΔZ|/|Z| is
taken against the second operand.

### The distributed ports (the real case)

| design | razor2p, as shipped (distributed) | razor2p, point gaps at the gap edges' centre knots | NEC-5, the same point gaps | shipped vs point | shipped vs NEC-5 | point vs NEC-5 |
|---|---|---|---|---|---|---|
| wire.sterba_tl | 67.107 − j31.231 | 65.269 − j15.334 | 65.238 − j15.493 | **23.9 %** | **23.6 %** | 0.24 % |
| wire.zepp | 2.278 + j23.880 | 2.278 + j23.880 | 2.276 + j23.878 | 0 | 0.010 % | 0.010 % |

For reference, bs2 on the shipped design, where the distributed port is a true
finite gap, gives:

- sterba_tl: 72.550 − j29.656
- zepp: 2.475 + j20.922

Those numbers differ from razor2p and NEC-5 because they model a different
source: a constant field over the whole gap edge, not a point gap at its
centre. Neither NEC-5 nor razor2p has that source. NEC-5 refuses it. razor2p
quietly turns it into the knot mixture above.

### What the even rule buys: razor2p handed bs2's odd rule

`razor_odd` patches `_parity_for_solver` so that razor2p gets "odd". This is
the accident the brief asks about. The shipped code does NOT do it.

The reference is NEC-5 at the centre knot of the shipped, even mesh.

| design | razor2p even (shipped) | razor2p odd | odd: fed edge, offset | odd vs even | even vs NEC-5 | odd vs NEC-5 |
|---|---|---|---|---|---|---|
| dipoles.dipole_turnstile | 64.248 − j12.033 | 64.263 − j12.061 | 77, −0.5 h | 0.049 % | 0.061 % | 0.036 % |
| dipoles.invvee | 48.683 − j9.870 | 48.687 − j9.903 | 3, −0.5 h | 0.067 % | 0.077 % | 0.018 % |
| dipoles.ocf_dipole | 213.208 − j15.900 | 226.724 − j19.116 | 9 (split piece), −0.5 h | **6.5 %** | 0.057 % | **6.5 %** |
| beams.yagi | 33.876 − j39.117 | 33.875 − j39.121 | 3, −0.5 h | 0.009 % | 0.097 % | 0.089 % |
| verticals.vertical | 30.836 − j1.249 | refused: the 1-segment gap wire's centre ties to a 4-end junction | — | — | 0.086 % | — |
| loops.quad | 125.226 + j1.873 | 125.228 + j1.861 | 41, −0.5 h | 0.009 % | 0.14 % | 0.15 % |
| loops.horizontal_loop | 121.204 − j24.456 | 121.201 − j24.467 | 43, −0.5 h | 0.009 % | 0.058 % | 0.049 % |

At catalog density, a half-segment snap on a SYMMETRIC centre feed moves Z by
under 0.07 %. That is smaller than razor2p's own distance from NEC-5.

The symmetric case is small because both candidate knots see nearly the same
current, so either one gives nearly the same Z. The cost is on an asymmetric
feed. The OCF loses 6.5 % under the odd rule, inside momwire#623's measured
8–24 % class for a half-cell move on an asymmetric deck.

sterba_tl's 24 % is that same asymmetric case, reached by a different
mechanism: half a port's drive is moved to a knot 78 mm away, on a curtain
whose sections are fed in phase through lines.

## Q3. Is the snap silent?

It depends on the deck's symmetry and on the front end.

- **momwire warns only on an asymmetric tie.** When a site falls exactly
  between two knots and `mirror_images` finds no reflection of the whole deck
  that swaps the two, momwire raises `AmbiguousSite` (momwire#1262,
  `_feed_snap.py`).
  - On a symmetric deck it stays silent by design. Its reasoning: the choice
    between the two candidates "moves nothing".
  - That is true of the CHOICE between the two knots. It does not mean the
    half-cell move away from a centred feed is harmless.
  - So a centre feed on an odd count on a symmetric deck is silent: momwire#2407's
    observation, and every symmetric row in the odd-rule table above (no
    advisory).
- **The landed site is always reported** by `feed_placements()` (momwire#1059).
  `_feed_snap` and the `RazorSolver` `feed_arclength` docstring document the
  snap: "on an even segment count a midpoint feed is already the exact centre
  knot".
  - The `_feed_snap` docstring says antennaknobs "never reaches" the tie,
    because `_parity_for_solver` coerces the mesh. That holds for every port
    kind except the distributed one.
- **In antennaknobs:**
  - sterba_tl on razor2p raises 10 `AmbiguousSite` advisories and zepp 1.
    `MomwireEngine` absorbs them into `engine.advisories`.
  - **The web app serves them** (`web/adapter.py::_solver_advisories`), worded
    as "Name one of the two sites, or change the wire's segment count by one".
    A user of a catalog design can do neither.
  - **The CLI prints none of them.** `AmbiguousSite` is in neither `_ECHOED`
    nor `_ECHOED_SUMMARY` in `cli.py`.
  - `_note_feed_placements` (AK#1469) reports only ports with an explicit
    `at`, so a centre-named or distributed port never gets antennaknobs' own
    FeedPlacement note.
  - So the CLI route is silent, and the web route warns in words that do not
    match the cause.
- **Stale comment.** The coverage grid's comment in `web/adapter.py`
  (`distributed_ports`) calls `wire.sterba_bl` "the catalog's only such
  design". `wire.sterba_tl` and `wire.zepp` carry distributed ports too, and
  both solve on razor2p and bs2.

## Q4. Where the fed wire's count is chosen, and whether razor2p inherits bs2's rule

- `SimulationEngine._coerce_wire_tuples` (`src/antennaknobs/engine.py`) bumps
  every MARKED wire (one with `ex` or a name) with
  `coerce_n_seg(n, self.segment_parity)`. A wire with a positioned port keeps
  its count and is split by `split_spans` when a port is off-site.
- `MomwireEngine` sets `segment_parity` per instance from `_parity_for_solver`
  (`src/antennaknobs/engines/momwire.py`, near the top).
  - `RazorSolver` returns **"even"** explicitly, with a comment citing the
    knot-centred basis and the snap.
  - `BSplineSolver` degree 2 returns "odd".
  - `momwire:razor2p` resolves to `RazorSolver(nec5_quadrature=True)`, so it
    gets "even".
  - **razor2p does not inherit bs2's odd rule.**
- One robustness gap: the match is on `solver.__name__ == "RazorSolver"`. A
  future `RazorSolver` subclass with another name would fall through to "any".
  That would mean no coercion, so an odd authored count would reach the snap.
  `issubclass` would close it. No such subclass exists today.
- **The rule that misses razor2p is a different one:**
  `MomwireEngine._build_feed_expansion` (issue #477). It places a distributed
  port's sub-feeds at `(i + 0.5) * L / n`, segment centres, without reading
  `segment_parity`. That is the centre family's grid, handed to a knot basis.

## Proposed fixes (Steve decides)

1. **antennaknobs: refuse a distributed port on razor2p with NEC-5's sentence.**
   - razor2p is the NEC-5 twin, and NEC-5 refuses this port by name
     (`DISTRIBUTED_PORT_REFUSAL`).
   - Serving it gives razor2p a source NEC-5 lacks, and today it serves it
     wrongly.
   - The coverage grid row would gain a razor2p entry.
   - Cost: sterba_tl and zepp grey out on razor2p.
   - This is a new refusal, so it is Steve's call.
2. **antennaknobs: on a knot-parity solver, expand a distributed port onto its
   gap edge's interior knots.**
   - On every catalog gap edge, which has 2 segments, this is the centre knot
     alone, weight 1.
   - That is exactly the "point" column above: it matches NEC-5 to 0.24 % on
     sterba_tl and is unchanged on zepp.
   - On longer gap edges it needs a stated knot-weighting rule. NEC-5's refusal
     says no such rule has been derived. A rule written for one count would be
     a modelling choice with no reference to check against.
   - It moves sterba_tl's razor2p answer by 24 %, towards NEC-5.
3. **momwire, optional and independent:** warn on any half-cell move of a site
   named as the wire midpoint (`None`), even when the deck is symmetric.
   - Symmetry makes the choice between the two knots harmless. It does not
     make the move harmless.
   - The cost measured above is small (under 0.07 % at density 40) but nonzero,
     and nothing in antennaknobs reaches it today.
4. **antennaknobs CLI, small:** echo `AmbiguousSite`, as `FeedPlacement` is
   echoed, so a CLI run says what the web app says.

My recommendation is 1 now, and 2 only if Steve wants razor2p to serve these
two designs. The memory rule "razor2p = NEC-5 twin only" points at 1.

## Files

- `probe_feed_placements.py`: the catalog census (Q1). Writes
  `feed_placements.jsonl`, which is not committed and can be regenerated in
  about 2 minutes.
- `probe_file_decks.py`: invented odd-count decks through the importer (Q1).
- `probe_feed_offset_dz.py`: razor2p shipped, point gaps, the odd rule, and
  NEC-5 (Q2). Writes `feed_offset_dz.json` (committed).
- `nec5_on_haswell.sh`: the `NEC5_EXE` stand-in that runs licensed NEC-5 on
  Haswell.
