# Block JSON, v1

The stored form of a block-builder design (the design note
`docs/design/block-builder.md`, "How a block program is stored and run",
which lands with the station-rail work; this page stands on its own). A program is one JSON object; the server
checks it (`block_design.compile_program`), runs it with an interpreter
(`block_design.run`, never `exec`), and renders it as Python
(`block_codegen.generate`). Templates: `block_templates.py`.

Run one from the command line with `--blocks FILE.json` on any command that
takes `--builder`, or `--builder @FILE.json` anywhere a builder spec goes.

## The design

```json
{"block": "design", "schema": 1, "name": "Dipole", "freq_mhz": 28.47,
 "params": [{"name": "length_factor", "value": 0.967, "min": 0.8, "max": 1.25}],
 "body": [ ...blocks... ]}
```

| field | |
|---|---|
| `name` | one line of text, at most 80 characters. It is a comment in the generated file (line 5, below the two lines Python reads for an encoding declaration), so nothing that ends a line is allowed |
| `freq_mhz` | the design frequency: `design_freq` and `freq` in the knobs; λ is measured at it |
| `params` | the knobs. `name`, `value` (a number), optional `type` (`"real"`, the default, or `"integer"`), optional `unit` (`"m"`, `"λ"`, `"°"` or `""`, a label only), optional `min` / `max` (the slider's range, `ui_params`) |
| `schema` | optional, `1` |
| `body` | the blocks, run in order |
| `station` | optional: `{"drivers": [{"wire": <a wire name>, "at": "centre"}], "chain": <a rail chain>}`, below; `chain` is optional |

A param's `type` sets its knob (Steve, 2026-11-29). A `"real"` param is a
float knob whatever its value reads as: JSON writes 7.0 as `7`, and a whole
number would otherwise reach the knobs as an integer slider, so the value and
range are made floats. An `"integer"` param is a whole-number knob (step 1):
its value, `min` and `max` must be whole, and it has no unit. The editor shows
the two as one list: unitless, m, λ, °, integer.

A param's value is used as written: a `λ` unit does **not** multiply it by
the wavelength; write `λ * width_factor` where metres are meant, as the
catalog does.

## Blocks

Every block is an object with `"block"` naming its kind and an optional
`"id"` (a string of 1 to 64 characters). Errors name the block by its `id`,
or by its JSON pointer (`/body/0/body/2`) when it has none. Unknown fields
are refused.

| block | fields | Python |
|---|---|---|
| `let` | `name`, `value` | `name = value` |
| `point` | `name`, `at: [x, y, z]` | `P = (x, y, z)` |
| `mirror_point` | `name`, `of` (a point), `across` (a plane, or a list of planes) | `Q = (P[0], -P[1], P[2])` for `xz`; one such line per point |
| `wire` | `from`, `to` (a point name or `[x, y, z]`), optional `feed` | `st.emit(Wire(P, Q))` |
| `wire_x` / `wire_y` / `wire_z` | `from`, `to` (numbers along the axis), optional off-axis coordinates (`y`, `z` for `wire_x`), optional `feed` | `st.wire_x(a, b, y=...)` |
| `path` | `points` (2 or more), optional `feed_segment` | `st.path([A, B, C])` |
| `loop` | `points` (3 or more), optional `feed_segment` | `st.path([A, B, C], closed=True)` |
| `move` | `by: [dx, dy, dz]`, `body` | `with st.push_pop_tr(Transform.translate(dx, dy, dz)):` |
| `rotate` | `axis` (`x` / `y` / `z`), `deg`, `body` | `with st.push_pop_tr(Transform.rotZ(deg)):` |
| `mirror` | `across` (a plane, or a list of planes), `body` | `with st.push_pop_tr(Transform.mirrorXZ()):`; over `[xz, yz]`, `with st.push_pop_tr(Transform.mirrorXZ()), st.push_pop_tr(Transform.mirrorYZ()):` |
| `both_sides` | `across` (a plane, or a list of planes), `body` | `with st.shared_seams():` + `for side in (Transform(), Transform.mirrorXZ()):` + `with st.push_pop_tr(side):`; each further plane adds `with st.push_pop_tr(side), st.shared_seams():` + its own `for side in ...:` inside the one before |
| `repeat` | `count`, optional `var` (default `i`), optional `each`, `body` | `with st.shared_seams():` + `for i in range(count):` |
| `with_wire` | `spec` (a `WIRES` name, e.g. `"14-awg"`), `body` | `with st.wire_spec(WIRES["14-awg"]):` |

- **Lists** (AK#2390, still `schema: 1`; a single string stays valid
  everywhere, and generates the code it always did):
  - `mirror_point`'s `name` and `of` are both a point name, or both lists
    of point names of one length (at least 1): entry i of `name` is the image
    of entry i of `of`. `{"name": ["E", "F", "G", "H"], "of": ["D", "C",
    "B", "A"], "across": "xz"}` is four mirror points in one block. Every
    `of` is read before any `name` is made, so an entry cannot mirror
    another entry of the same block. A name may not repeat within the block
    or reuse any other name in the design.
  - `across` on `mirror_point`, `mirror` and `both_sides` is a plane or a
    list of distinct planes (at least 1). On `mirror_point` and `mirror` it
    is the composition, one image reflected across every listed plane;
    coordinate-plane reflections commute, so the order changes nothing.
    On `both_sides` it is every combination: `["xz", "yz"]` is the drawn
    body and its three images, four quadrants, and three planes give eight.
  - Each list form is the nested single-plane blocks, to the bit, wires and
    their order both: `both_sides ["xz", "yz"] {B}` is `both_sides "xz" {
    both_sides "yz" {B} }`, the first plane outermost, and `mirror` likewise.
    A wire lying in a listed plane is made once per side, coincident copies
    included, as a single-plane `both_sides` makes it.
  - In nesting, a `mirror` counts 1 and a `both_sides` 3 per plane listed.
- `feed` is `"centre"`, the only position in v1: `ex=1 + 0j` on that wire.
  `feed_segment` (0-based) puts it on one wire of a path. An off-centre or
  end feed is a port on the wire, which belongs to the network side.
- `each` is the transform a `repeat` applies on every pass, seeing the loop
  variable: `{"move": [dx, dy, dz]}` or `{"rotate": {"axis": "z", "deg":
  "360 * i / 6"}}`. It generates one `with` inside the `for`.
- Segment counts are never written: every wire is meshed at the design
  density by `auto_mesh`, as `n_seg=None` is in hand-written designs.

## Wire names and the station

Steve, 2026-11-27: blocks carry no feeds; wires get names, and "there is
always a station -- it might only have the feed driver".

- `wire`, `wire_x/y/z`, `path` and `loop` take an optional `name` (letters,
  digits and `_`, a letter first). Wire names are their own namespace, not a
  param, let or point. A `path` or `loop` name is one base name for all its
  wires. Two blocks may share a name, but then no driver can name it.
- A name is a label for the station, kept beside the wires (`Run.wire_names`),
  not `Wire.name`: to the engines a named wire is a port edge, and with no
  network every named wire would be a feed. The generated Python does not
  mention names.
- `station.drivers` holds at least one driver. A driver names a wire and a
  position on it; `"centre"` is the only one. It becomes `ex=1 + 0j` on that
  wire, exactly as `feed: "centre"` does, so the dipole's code is unchanged.
  It is an error on the driver (`/station/drivers/<i>`) when no wire carries
  the name, when two blocks do, when it names a path of more than one wire,
  or when the named block runs more or less than once (inside `both_sides`
  or a `repeat`).
- v1's `feed: "centre"` still works; the editors do not show it.

### `station.chain`

The station rail's chain (docs/design/block-builder.md, "The station rail"),
from the rig to the driver, saved with the program (AK#2399). It is the
rail's own JSON, checked by `station_rail.check_chain`:

```json
"station": {
  "drivers": [{"wire": "feed", "at": "centre"}],
  "chain": {"version": 1, "rig": "rig", "items": [
    {"kind": "cable", "cable": "RG-8X", "length_m": 23.5},
    {"kind": "balun", "n": 1.0, "lmag_uH": 12.0, "qlmag": 80.0}
  ]}
}
```

- `items` run from the rig towards the antenna; each is one rail component
  (`cable`, `line`, `l_tuner`, `t_tuner`, `balun`, `unun`, `shorted_stub`,
  `open_stub`) with its values, and optionally the `name` and `node` the
  rail froze for it. `version` (1) and `rig` (`"rig"`) may be left out.
- The chain ends on the antenna the blocks build, the way the rail attaches
  any design with no network and one fed wire (`station_rail.attach`, form
  `"wire"`): the driven wire becomes the port `feed`, and the source moves to
  the rig.
- So a chain needs exactly one driver, and no block feeding a wire of its own
  (`feed`, `feed_segment`). A station of several drivers, a block's own feed,
  a chain the rail refuses (an unknown cable, a bad value, two nodes of one
  name) is an error on `/station/chain`.
- The generated file is the rail's file for that antenna, in one `.py`: the
  blocks' class is named `Antenna`, and `station_rail.to_python`'s
  `class Builder(Antenna)` (its `build_wires` naming the feed port, its
  `build_network()`) follows it unchanged, with its imports. The spans carry
  each item's lines as `/station/chain/items/<i>`.
- An empty chain (no items) is no chain; the editor saves it as none. A
  program without a chain generates exactly the Python it did before.
- `schema` stays 1.

## Expressions

A coordinate, a `value`, `deg` or `count` is a JSON number, a string in the
grammar below, or `{"ref": "name"}`.

```
expr  := term (("+" | "-" | "−") term)*
term  := unary (("*" | "×" | "/" | "÷") unary)*
unary := ("-" | "−") unary | atom
atom  := number | name | "λ" | ("sqrt" | "sin" | "cos") "(" expr ")" | "(" expr ")"
```

- A name is a param, a `let`, or a loop variable. `λ` (or `wavelength`) is
  the wavelength at `freq_mhz`.
- `sin` and `cos` take degrees, like every angle here.
- Nothing else is accepted: no attribute access, indexing, `**`, other
  functions or names. At most 256 characters and 32 levels of nesting; every
  value must be finite, an integer at most 2**53, and a division by zero, a
  `sqrt` of a negative or an overflow is an error on the block.
- The parser is hand-written (`block_expr.py`); no Python evaluator ever
  sees the text.

## Names and frames

- Every name in a program (params, lets, points, loop variables) is used
  once, and is letters, digits and `_`, a letter first. Python keywords and
  builtins, the generated module's own names (`st`, `self`, `math`, `side`,
  `wavelength`, `Wire`, `Transform`, ...), the framework knobs (`freq`,
  `design_freq`, `nominal_nsegs`) and `AntennaBuilder` attributes are
  reserved.
- A `let` or a loop variable is seen by the blocks after it in its body,
  nested ones included.
- **A point is a name for coordinates** (Q2: Steve 2026-11-24, amended
  2026-11-29). Like a `let`, it is seen by the blocks after it in its body,
  nested ones included, and is not seen after its body ends. A use is read
  in the frame of the block that uses it: a point made at the top and used
  inside a `mirror` lands at the mirrored position, as a plain tuple does
  in a `TransformStack` design. So one name serves every copy (the CED's
  inner corner `O` in each quadrant). A join between frames is exact when
  the transforms make the ends coincide: a mirror only flips a sign, and a
  rotation's copies meet through the shared seams below.
- **`both_sides` and `repeat` share their seams** (the same decision): an
  end of a wire the block emits that lies within `SEAM_TOL` (1e-9 of the
  block's largest coordinate, at least 1 m) of an end emitted earlier in the
  same block takes that earlier point exactly
  (`TransformStack.shared_seams`). A rotation leaves the copies' corners a
  few ulps apart; this makes them one point. Wires before the block are
  never moved.

## Bounds

So that a program from anyone runs in bounded time and memory:

| bound | value | why |
|---|---|---|
| repeat count | 0 to 256 | the catalog's largest repeat is 120 radials |
| repeat nesting | 3 | an array of rotated elements of repeated parts |
| block nesting | 12 | counted as the generated code nests: `both_sides` 3 per plane, `mirror` 1 per plane, `repeat` 2 (3 with `each`), every other block with a body 1. CPython refuses a function nested past 20 such blocks, so a deeper program would run but export as a file that cannot compile |
| wires | 3000 | the hosted upload's segment cap; a wire is at least one segment |
| steps (statements run + repeat passes) | 100 000 | three nested repeats of 256 emit nothing but run 16.7 M passes |
| blocks | 2000 | bounds the compile pass |
| file | 1 MB | |

A `count` read from a knob is checked when the program runs, since a knob
can move.

On the hosted app a program is held to an opened deck's budgets as well
(docs/design/block-builder.md, "On the hosted app"): 64 KB of JSON, and 3000
segments and 200 wires after meshing, checked on every build.

## The saved file

`block_codegen.generate` writes the Python and, as its last line,

```
# antennaknobs-blocks: v1 <base64 of the canonical JSON>
```

(canonical: sorted keys, no spaces, UTF-8). `block_codegen.reopen` returns
the program only when the code above the trailer is exactly what that
program generates; any hand edit raises `HandEditedError`, which carries the
saved program for an editor that offers to open it as saved. The file is
compared as text and never compiled or run.

Design with blocks saves this file as `<file>.py` in the user-design folder
(`POST /blocks/save`, local installs; the hosted app keeps no files and
offers the same file as a download). `block_codegen.read_block_file` says what a `.py` is
without running it: `"blocks"` (unedited), `"hand_edited"`, or neither. The
user-design loader builds an unedited block file with the interpreter, so it
needs no trust; a hand-edited one is ordinary Python and goes through the
trust gate. A save never writes over a file that is not an unedited block
file (docs/design/block-builder.md, "Round trip").

While a program is being built, the workbench solves it under the key
`blocks.<first 12 hex digits of the SHA-256 of this canonical JSON>`
(Steve, 2026-11-29; docs/design/block-builder.md, "The program being built
is the session's design"). The key names the program and nothing else.
