// GENERATED FROM THE LIVE PAYLOAD — do not hand-edit.
//
// Regenerate with:
//   .venv/bin/python -c "import antennaknobs.web.server, json; \
//     from antennaknobs.web.adapter import model_option_specs; \
//     print(json.dumps(model_option_specs(), indent=2))"
//
// Pinned Python-side by tests/test_frontend_option_spec_fixture.py, on the
// same argument as the constraint fixture beside it: a generated file with no
// regeneration gate is a copy, and that one had already gone stale silently.
import type { ModelOptionSpecs } from "../lib/backends";

export const SERVED_OPTION_SPECS: ModelOptionSpecs =
{
  "degree": {
    "kind": "int",
    "label": "degree",
    "default": 2,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null,
    "min": 1,
    "max": 3,
    "step": 1,
    "allow_none": false,
    "accepts_min": 1,
    "accepts_max": 3
  },
  "n_qp_const": {
    "kind": "int",
    "label": "n_qp_const (GL pts)",
    "default": 8,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null,
    "min": 2,
    "max": 32,
    "step": 1,
    "allow_none": false,
    "accepts_min": 1,
    "accepts_max": 64
  },
  "n_qp_pair": {
    "kind": "int",
    "label": "n_qp_pair (GL pts/axis)",
    "default": null,
    "auto_when_null": true,
    "shown_when": null,
    "gate_label": "n_qp_pair: auto",
    "gate_on_value": 8,
    "shown_when_value": null,
    "description": null,
    "min": 2,
    "max": 32,
    "step": 1,
    "allow_none": false,
    "accepts_min": 1,
    "accepts_max": 32
  },
  "n_qp_source": {
    "kind": "int",
    "label": "n_qp_source",
    "default": 16,
    "auto_when_null": false,
    "shown_when": "feed_smoothing_factor",
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null,
    "min": 4,
    "max": 64,
    "step": 1,
    "allow_none": false,
    "accepts_min": 1,
    "accepts_max": 64
  },
  "n_qp_sing": {
    "kind": "int",
    "label": "n_qp_sing (GL pts/axis)",
    "default": 32,
    "auto_when_null": false,
    "shown_when": "use_singular_enrichment",
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null,
    "min": 8,
    "max": 64,
    "step": 1,
    "allow_none": false,
    "accepts_min": 1,
    "accepts_max": 128
  },
  "feed_smoothing_factor": {
    "kind": "float",
    "label": "\u03b1 (bump width / h_feed)",
    "default": null,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": "feed source smoothing",
    "gate_on_value": 3,
    "shown_when_value": null,
    "description": null,
    "min": 0.5,
    "max": 10.0,
    "step": 0.5,
    "allow_none": true,
    "accepts_min": 0.0,
    "accepts_max": 100.0
  },
  "feed_model": {
    "kind": "enum",
    "label": "feed model",
    "default": "point",
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null,
    "values": [
      "segment",
      "point"
    ]
  },
  "use_singular_enrichment": {
    "kind": "bool",
    "label": "K\u22653 junction singular enrichment",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null
  },
  "enrichment_variant": {
    "kind": "enum",
    "label": "variant:",
    "default": "raw",
    "auto_when_null": false,
    "shown_when": "use_singular_enrichment",
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null,
    "values": [
      "raw",
      "stable",
      "tikhonov",
      "auto"
    ]
  },
  "tikhonov_lambda": {
    "kind": "float",
    "label": "tikhonov_lambda (\u03bb)",
    "default": 0.1,
    "auto_when_null": false,
    "shown_when": "enrichment_variant",
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": "tikhonov",
    "description": null,
    "min": 0.0,
    "max": 10.0,
    "step": 0.05,
    "allow_none": false,
    "accepts_min": 0.0,
    "accepts_max": 1000.0
  },
  "auto_tap_ratio_threshold": {
    "kind": "float",
    "label": "auto_tap_ratio_threshold",
    "default": 0.3,
    "auto_when_null": false,
    "shown_when": "enrichment_variant",
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": "auto",
    "description": null,
    "min": 0.0,
    "max": 1.0,
    "step": 0.05,
    "allow_none": false,
    "accepts_min": 0.0,
    "accepts_max": 1.0
  },
  "enrichment_min_k": {
    "kind": "int",
    "label": "enrichment_min_k",
    "default": 3,
    "auto_when_null": false,
    "shown_when": "use_singular_enrichment",
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null,
    "min": 2,
    "max": 6,
    "step": 1,
    "allow_none": false,
    "accepts_min": 2,
    "accepts_max": 64
  },
  "extended_kernel": {
    "kind": "bool",
    "label": "extended kernel (EK)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": null
  },
  "exact_kernel": {
    "kind": "enum",
    "label": "exact ring kernel",
    "default": "auto",
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "The exact tube kernel on wires that share a line and a radius, at every separation; bends and other wires keep the kernel above (a step of ~1e-4 relative across a bend at 50 mm radius, momwire#1413). auto turns it on where some segment is shorter than 3 radii, where the thin-wire kernels stop converging.",
    "values": [
      "auto",
      "on",
      "off"
    ]
  },
  "pair_reuse": {
    "kind": "bool",
    "label": "reuse repeated geometry (faster fill)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Fill each repeated pair of straight wires once and copy it (a Yagi's directors, mirrored halves), and fill an evenly meshed straight wire's own entries once per segment spacing. The solver checks every repeat against its own geometry first. Results change only in the last digits."
  },
  "fill_reuse": {
    "kind": "bool",
    "label": "reuse repeated geometry (faster fill)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Evaluate each class of congruent segment pairs once (a Yagi's directors, a mirrored half) instead of every pair. Faster on designs with repeated geometry, slightly slower on small ones without. Results change only in the last digits."
  },
  "transmitted_anchors": {
    "kind": "bool",
    "label": "share buried tables across a sweep (faster)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Over buried wires, build the table that carries fields up through the ground once for a band and blend it at each frequency, instead of rebuilding it at every point. Results change only in the last digits."
  },
  "point_cplx_staged": {
    "kind": "bool",
    "label": "vectorised buried fill (faster)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Fill the entries between buried wires with the vectorised kernel the Galerkin solver uses, several times faster on a large radial screen. Results change only in the last digits."
  },
  "factored_columns": {
    "kind": "bool",
    "label": "factored rod columns (faster)",
    "default": true,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Where a buried rod crosses the ground under a vertical (an EFHW with a ground rod), fill the rod's column of entries by shared factors instead of one by one. Results change only in the last digits."
  },
  "height_sheet_recal": {
    "kind": "bool",
    "label": "shared near-ground tables (faster)",
    "default": true,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Build one table for a wire just above the ground (a low counterpoise over a ground rod) and read it from both parts of the fill, instead of computing those entries twice. Results change only in the last digits."
  },
  "crossing_above_rule": {
    "kind": "bool",
    "label": "converged above-ground rule at a crossing (more accurate)",
    "default": true,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "On a deck where a wire crosses the ground, fill the above-ground pairs with the per-pair rule used when nothing crosses, raising the order where wires come close to the ground, instead of one fixed order. On by default in bs2: over a buried radial field the fixed order left the input impedance up to a few percent off the converged answer. Turning it off gives that older answer. The older route this replaces is off by up to 6e-02 relative; leave it on unless you are comparing with that route."
  },
  "kcl_nullspace": {
    "kind": "bool",
    "label": "eliminate junction constraints (faster)",
    "default": true,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Solve nec5-bs2's and nec42-bs2's junction conservation by eliminating one wire end per junction before the factor, instead of carrying the constraints through the solve. Fewer unknowns and no extra solves on junction-dense designs (coils, cages, grids). Results change only in the last digits."
  },
  "crossing_cheb": {
    "kind": "bool",
    "label": "table for the entries across the ground (faster)",
    "default": true,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "On a deck with wires both above and below the ground (a vertical over buried radials), read the entries between them from one table per frequency and add them up directly, instead of computing each. On by default where the deck is large enough for the table to pay; much faster on large radial fields; the input impedance moves by about one part in a billion. Results change only in the last digits."
  },
  "nec2_end_cap": {
    "kind": "bool",
    "label": "NEC-2 free-end cap (changes the answer)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Uses NEC-2's end condition at free wire ends, so the sinusoidal solver can be compared with NEC-2 engines. This deliberately changes the answer, most on fat wires, and is not a better model of a real wire end. This changes the answer on purpose and is not a speed option: leave it off for the solver's own answer."
  },
  "nec2_far_approx": {
    "kind": "bool",
    "label": "NEC-2 far-pair approximation (faster, approximate)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Uses NEC-2's interaction approximation: segment pairs more than a wavelength apart (or a deck's KH range) are filled from a lumped current, as NEC-2 does. A faster fill on large decks, and closer to NEC-2 engines there, at the cost of the answer's last digits. Results move by up to 1e-03 relative: compare against a solve with this off before trusting them."
  },
  "mixed_lu": {
    "kind": "bool",
    "label": "mixed-precision solve (faster)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Factors the moment matrix in single precision, about twice as fast, then refines the answer against the double-precision matrix until it is as accurate as the ordinary solve; any solve that does not converge cleanly is redone the ordinary way. Memory: the matrix plus a half-size copy. Results change only in the last digits."
  },
  "feed_break": {
    "kind": "bool",
    "label": "bs2: C0 basis at feeds, loads and ports (more accurate)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Lets bs2's current bend at a point feed, a lumped load or a TL / NT end, as a real gap's charge does, instead of holding it smooth there. Such a point at a segment's centre has that segment solved as two halves. The answer moves toward the converged one, most at a high-impedance point such as a trap or a full-wave feed; it is not an approximation. A load over a range of segments, and a distributed load, are left smooth. Segments only a few radii long, in a buried wire above all, are not helped. The older route this replaces is off by up to 7e-01 relative; tick it for the more accurate answer, unless you are comparing with that route."
  },
  "bend_exact_kernel": {
    "kind": "bool",
    "label": "exact kernel at bends (more accurate)",
    "default": true,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Gives segment pairs that meet at a bend, where one segment's centre sits inside its fat neighbour, the exact kernel of the wire's surface instead of the thin-wire series, as straight neighbours already get (razor2p and bs2). Moves the answer toward the converged one on curved wire meshed in short segments (loops, arcs, helices of thick wire); a straight wire is unchanged. It acts where the exact kernel does. On by default; turning it off gives the older answer. The older route this replaces is off by up to 5e-01 relative; leave it on unless you are comparing with that route."
  },
  "rotational_symmetry": {
    "kind": "bool",
    "label": "rotational symmetry (radial screens)",
    "default": false,
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "Solve a rotationally symmetric radial screen as one repeated sector instead of the whole structure. Refused, with a reason, on a design that is not built that way."
  },
  "sommerfeld": {
    "kind": "enum",
    "label": "Sommerfeld ground",
    "default": "GN 2",
    "auto_when_null": false,
    "shown_when": null,
    "gate_label": null,
    "gate_on_value": null,
    "shown_when_value": null,
    "description": "GN 3 is NEC-4.2's newer Sommerfeld evaluation; it can differ from GN 2 by around an ohm on buried designs.",
    "values": [
      "GN 2",
      "GN 3"
    ]
  }
};
