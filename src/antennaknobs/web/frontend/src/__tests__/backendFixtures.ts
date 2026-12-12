// Shared roster fixtures (issue #628). The backend roster is server data now
// (GET /capabilities → adapter.backend_roster), so there is no module to
// import a roster from — these model the wire shape directly, the way
// GroundPanel.test.tsx models TerrainPresetSchema.
//
// SERVED_ROSTER mirrors what the real server sends today and is pinned
// Python-side by tests/test_backend_roster.py::test_backend_roster_served_shape;
// if the two ever disagree, one of them is the bug. Tests that care about a
// capability rather than a specific solver build their own entry with
// `backendEntry()` instead — including capabilities no real backend has yet
// (supports_ground: false) and backends that don't exist at all (the
// zero-frontend-change probe in newBackend.test.tsx).
import {
  defaultOptsFor,
  type BackendOpts,
  type ServedSlotSeed,
  type CompositionVocabulary,
} from "../lib/backends";
import { SERVED_AXES } from "./axesFixtures";
import { SERVED_CONSTRAINTS } from "./backendConstraintFixtures";
import { SERVED_OPTION_SPECS } from "./optionSpecFixtures";
import type {
  BackendEntry,
  BackendOptionField,
  BackendRoster,
} from "../lib/backends";

/** The exact-pattern overlay's terrain refusal, as the roster serves it
 *  (adapter._EXACT_PATTERN_TERRAIN_REFUSAL, verbatim). */
export const EXACT_PATTERN_TERRAIN_REFUSAL =
  "NEC's RP-card pattern is flat-ground only (no facet model), so the exact-pattern overlay is unavailable over terrain: the terrain traces come from the server's facet physics instead.";

export function backendOption(
  over: Partial<BackendOptionField> = {},
): BackendOptionField {
  return {
    key: "n_qp_const",
    label: "n_qp_const (GL pts)",
    min: 2,
    max: 32,
    step: 1,
    default: 8,
    ...over,
  };
}

export function backendEntry(over: Partial<BackendEntry> = {}): BackendEntry {
  return {
    name: "bs2",
    label: "B-spline",
    kind: "momwire",
    supports_ground: true,
    options_schema: [],
    panel: null,
    default_n_per_wire: 30,
    default_n_per_wire_by_degree: null,
    accelerator: false,
    dense_family: false,
    axes: null,
    bound: {},
    bound_axes: {},
    constraints: null,
    model_kwargs: [],
    ...over,
  };
}

// The axis payloads below are momwire's own, copied from a live
// `backend_roster(have_pynec=True, have_nec5=True)`. Only the axes each tab
// actually varies are interesting, but they are written out in full because a
// TRIMMED fixture would let `axisControls` pass here while returning something
// else against the real payload — the single-valued axes are precisely what
// the "multi-valued" clause has to see in order to reject them.
// Mirrors the server's shared tuples (`_SIN_FAMILY_KWARGS` etc.): the families
// genuinely share a constructor surface, so three literals here would be three
// things to drift. Pinned against the live payload by
// tests/test_frontend_option_spec_fixture.py.
//
// `bs2` alone carries `rotational_symmetry` (#1029): the option is offered
// by capability, on the one backend whose `solve_strategy` axis lists "sector",
// and the accelerators are excluded by their own capability rows — so the
// family tuple is the bs2 tuple WITHOUT it, the same split the sinusoidal
// pair got over `feed_model`.
const SIN_KWARGS = ["n_qp_const", "extended_kernel", "rotational_symmetry", "pair_reuse", "transmitted_anchors", "point_cplx_staged", "nec2_end_cap", "nec2_far_approx", "mixed_lu"];
const SIN_GALERKIN_KWARGS = ["n_qp_const", "feed_model", "extended_kernel"];
const BSPLINE_FAMILY_KWARGS = ["degree", "feed_model", "n_qp_pair", "n_qp_source", "feed_smoothing_factor", "use_singular_enrichment", "enrichment_variant", "tikhonov_lambda", "auto_tap_ratio_threshold", "n_qp_sing", "enrichment_min_k", "extended_kernel"];
const BSPLINE_KWARGS = ["degree", "feed_model", "n_qp_pair", "n_qp_source", "feed_smoothing_factor", "use_singular_enrichment", "enrichment_variant", "tikhonov_lambda", "auto_tap_ratio_threshold", "n_qp_sing", "enrichment_min_k", "extended_kernel", "rotational_symmetry", "exact_kernel", "pair_reuse", "transmitted_anchors", "factored_columns", "height_sheet_recal", "crossing_table", "crossing_above_rule", "kcl_nullspace", "crossing_cheb", "mixed_lu"];
const RAZOR_KWARGS = ["extended_kernel", "rotational_symmetry", "exact_kernel", "pair_reuse", "factored_columns", "height_sheet_recal", "crossing_table", "crossing_cheb", "mixed_lu"];
// The NEC-4.2 slot's one knob (pinned Python-side beside the others).
const NEC42_KWARGS = ["sommerfeld"];
// PyNEC's one knob, offered only where the installed PyNEC's nec_context has
// `set_fill_reuse` (pynec-accel 1.7.7). SERVED_ROSTER's pynec row models a
// PyNEC without it (CI installs 1.7.6), so it takes none; the row that has it
// is ROSTER_WITH_PYNEC_FILL_REUSE below. Python twin:
// tests/test_pynec_fill_reuse_option.py.
const PYNEC_FILL_REUSE_KWARGS = ["fill_reuse"];


// Each entry's `constraints` come from the generated fixture, keyed by name,
// so the payload a test sees is the payload the server sends — prose included.
function withConstraints(b: BackendEntry): BackendEntry {
  // Axes come from the GENERATED fixture, never a shared literal here. They
  // used to be built by spreading one base object, and fixing that base for
  // one family silently changed another's — see axesFixtures.ts.
  return {
    ...b,
    axes: SERVED_AXES[b.name] ?? null,
    constraints: SERVED_CONSTRAINTS[b.name] ?? null,
  };
}

export const SERVED_ROSTER: BackendRoster = ([
  backendEntry({
    name: "sinusoidal",
    default_n_per_wire: 21,
    label: "Sinusoidal",
    model_kwargs: SIN_KWARGS,
    options_schema: [backendOption()],
  }),
  backendEntry({
    name: "sg",
    default_n_per_wire: 20,
    label: "Sin-Galerkin",
    model_kwargs: SIN_GALERKIN_KWARGS,
    options_schema: [backendOption()],
    panel: "sin-galerkin",
    dense_family: true,
  }),
  // Served density 15 with a per-degree map (#1543): the degree IS the basis
  // for this family, so the density follows the degree tab. The accelerators
  // below take the same kwargs and deliberately serve no map.
  backendEntry({
    name: "bs2",
    label: "B-spline",
    panel: "bspline",
    model_kwargs: BSPLINE_KWARGS,
    default_n_per_wire: 15,
    default_n_per_wire_by_degree: { "1": 20, "2": 15, "3": 16 },
    dense_family: true,
  }),
  // The Pulse tab (#1148). The only momwire row that takes NO model kwargs
  // and the only one whose `kernel` axis is single-valued — which is why
  // #1255 had to stop the EK card guarding on `kind === "momwire"`.
  backendEntry({
    name: "pulse",
    label: "Harrington (pulse)",
    model_kwargs: [],
    options_schema: [],
  }),
  backendEntry({
    name: "hmatrix",
    label: "H-matrix (ACA)",
    model_kwargs: BSPLINE_FAMILY_KWARGS,
    panel: "bspline",
    accelerator: true,
    dense_family: true,
  }),
  backendEntry({
    name: "arrayblock",
    label: "Array-block",
    model_kwargs: BSPLINE_FAMILY_KWARGS,
    panel: "bspline",
    default_n_per_wire: 21,
    accelerator: true,
    dense_family: true,
  }),
  // Absent from this fixture until #1006 G2-5, though the server has served it
  // since the razor tab landed and the Python twin
  // (test_backend_roster_served_shape) has always named it. The two disagreed
  // and, as the header says, one of them was the bug — this one. Nothing here
  // asserted the roster LENGTH, so the missing row cost nothing until a test
  // needed the one tab whose preset pins an axis.
  backendEntry({
    name: "razor2p",
    label: "Razor (2-point)",
    model_kwargs: RAZOR_KWARGS,
    default_n_per_wire: 40,
    dense_family: true,
    bound: { nec5_quadrature: true },
    bound_axes: {"quadrature": "nec5"},
  }),
  backendEntry({
    name: "pynec",
    label: "PyNEC",
    kind: "pynec",
    panel: "pynec",
    default_n_per_wire: 21,
    // Served by adapter._backend_exact_pattern (test_exact_pattern_capability.py).
    exact_pattern: { label: "PyNEC", ground_refusals: { terrain: EXACT_PATTERN_TERRAIN_REFUSAL } },
  }),
] as BackendRoster).map(withConstraints);

/** The roster a server without pynec-accel serves (#429): the entry is
 *  absent, not flagged. */
export const ROSTER_NO_PYNEC: BackendRoster = SERVED_ROSTER.filter(
  (b) => b.kind !== "pynec",
);

/** NEC-5's refusal of a refl-coef ground, as the roster serves it
 *  (engines/nec5.py REFL_COEF_REFUSAL, verbatim). */
export const NEC5_REFL_COEF_REFUSAL =
  "NEC-5 has no reflection-coefficient ground: its only finite ground (IPERF 0) is a full Sommerfeld solution. Solve NEC-5 on a Sommerfeld ground instead.";

/** The roster a machine with a licensed NEC-5 binary serves (issue #825):
 *  the nec5 entry appears only when the server resolves $NEC5_EXE, so the
 *  DEFAULT SERVED_ROSTER above deliberately omits it — absence is the
 *  hosted-simulator shape. Python twin pin: test_backend_roster.py. */
export const ROSTER_WITH_NEC5: BackendRoster = [
  ...SERVED_ROSTER,
  backendEntry({
    name: "nec5",
    label: "NEC-5",
    kind: "nec5",
    panel: "nec5",
    default_n_per_wire: 40,
    // NEC-5 has no reflection-coefficient model, so it refuses "fast"
    // (AK#1856) in the engine's own sentence. Pinned Python-side by
    // test_backend_roster.py::test_backend_roster_served_shape, and the
    // sentence by test_nec5_refuses_refl_coef_1856.py.
    ground_applied: { sommerfeld: "sommerfeld", mininec: "mininec" },
    ground_refusals: { fast: NEC5_REFL_COEF_REFUSAL },
    // Served by adapter._backend_exact_pattern (test_exact_pattern_capability.py).
    exact_pattern: { label: "NEC-5", ground_refusals: { terrain: EXACT_PATTERN_TERRAIN_REFUSAL } },
  }),
];

/** The roster a machine with a licensed NEC-4.2 binary serves: the nec42 entry
 *  appears only when the server resolves $NEC42_EXE, and it alone exposes the
 *  Sommerfeld choice. */
export const ROSTER_WITH_NEC42: BackendRoster = [
  ...SERVED_ROSTER,
  backendEntry({
    name: "nec42",
    label: "NEC-4.2",
    kind: "nec42",
    panel: "pynec",
    default_n_per_wire: 21,
    model_kwargs: NEC42_KWARGS,
    // Served by adapter._backend_exact_pattern (test_exact_pattern_capability.py).
    exact_pattern: { label: "NEC-4.2", ground_refusals: { terrain: EXACT_PATTERN_TERRAIN_REFUSAL } },
  }),
];

/** The roster a server whose PyNEC has `set_fill_reuse` serves (pynec-accel
 *  1.7.7): the pynec row offers the fill reuse checkbox, nothing else moves. */
export const ROSTER_WITH_PYNEC_FILL_REUSE: BackendRoster = SERVED_ROSTER.map((b) =>
  b.kind === "pynec" ? { ...b, model_kwargs: PYNEC_FILL_REUSE_KWARGS } : b,
);

export function entry(name: string, roster: BackendRoster = SERVED_ROSTER): BackendEntry {
  const found = roster.find((b) => b.name === name);
  if (!found) throw new Error(`no fixture backend named ${name}`);
  return found;
}


/** Stock options for a fixture backend, using the SERVED spec catalogue.
 *
 *  `defaultOptsFor` takes the catalogue since #1006 G2-6 — the defaults are
 *  the server's, and a copy in the frontend is the duplication that unit
 *  removes. Tests go through this helper so the catalogue is threaded in one
 *  place rather than at every call site.
 */
export function stockOpts(name: string, over: Partial<BackendOpts> = {}): BackendOpts {
  return { ...defaultOptsFor(entry(name), SERVED_OPTION_SPECS), ...over };
}

/** Stock options with specific solver kwargs overridden, by SERVED key. */
export function optsWithModel(
  name: string,
  model: Record<string, unknown>,
): BackendOpts {
  const base = defaultOptsFor(entry(name), SERVED_OPTION_SPECS);
  return { ...base, model: { ...base.model, ...model } };
}


/** The stock A/B/C seeds, as the server sends them (#1006 G2-6).
 *
 *  Generated from a live `default_slots()`; pinned Python-side by
 *  tests/test_frontend_option_spec_fixture.py alongside the other two
 *  generated fixtures, on the same argument — a generated copy nothing
 *  compares to its source is a hand-written copy with a misleading header.
 */
export const SERVED_SLOT_SEEDS: ServedSlotSeed[] = [
  {
    "slot": "A",
    "backend": "bs2",
    "n_per_wire": 15,
    "model": {}
  },
  {
    "slot": "B",
    "backend": "bs2",
    "n_per_wire": 20,
    "model": {
      "degree": 1
    }
  },
  {
    "slot": "C",
    "backend": "pynec",
    "n_per_wire": null,
    "model": {}
  }
];

/** Retired backend names, as served. */
export const SERVED_ALIASES: Record<string, string> = {"triangular": "bs2", "bspline": "bs2", "sinusoidal-galerkin": "sg", "razor-2p": "razor2p"};


/** The composition line's served vocabulary (#1006 G2-7). Generated; pinned
 *  Python-side beside the other fixtures. */
export const SERVED_VOCAB: CompositionVocabulary = {
  axes: ["basis", "testing", "kernel", "quadrature", "solve_strategy", "feed_model"],
  labels: {
  "basis": {
    "bspline-1": "degree 1",
    "bspline-2": "degree 2",
    "sinusoidal-3term": "3-term sinusoidal",
    "tent": "tent"
  },
  "testing": {
    "galerkin": "Galerkin",
    "point-matching": "point-matched",
    "path": "path-tested"
  },
  "kernel": {
    "extended": "extended kernel",
    "reduced": "reduced kernel"
  },
  "quadrature": {
    "converged": "converged quadrature",
    "nec5": "two-point quadrature"
  },
  "solve_strategy": {
    "dense": "dense",
    "aca": "ACA",
    "element-block": "element-block"
  },
  "feed_model": {
    "segment-gap": "segment gap",
    "point-gap": "point gap",
    "node-port": "node port"
  },
  "charge_support": {
    "spline": "spline charge",
    "basis-implied": "basis-implied charge"
  }
},
};
