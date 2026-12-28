// Pins modelOptionsForRequest's per-backend request-shape contract with the
// server: which snake_case keys each backend sends, and that feed_model is
// sent ONLY for the sin-galerkin panel. These are the SAME assertions as
// before the roster refactor (issue #628) — the wire is a contract with
// _make_momwire_sim and must not have moved; only the fixtures changed, from
// module constants to roster entries.
import { describe, it, expect } from "vitest";
import {
  defaultOptsFor,
  modelOptionsForRequest,
} from "../lib/backends";
import {
  backendEntry,
  backendOption,
  entry,
  optsWithModel,
} from "./backendFixtures";
import { SERVED_OPTION_SPECS } from "./optionSpecFixtures";

describe("modelOptionsForRequest", () => {
  it("sg sends exactly n_qp_const and feed_model", () => {
    const b = entry("sg");
    const result = modelOptionsForRequest(b, {
      ...defaultOptsFor(b, SERVED_OPTION_SPECS),
      model: { n_qp_const: 11, feed_model: "point" },
    }, SERVED_OPTION_SPECS);
    expect(Object.keys(result).sort()).toEqual(["feed_model", "n_qp_const"]);
    expect(result).toEqual({ n_qp_const: 11, feed_model: "point" });
  });

  it("plain sinusoidal sends n_qp_const and its two buried-fill switches, and feed_model is ABSENT", () => {
    const b = entry("sinusoidal");
    const result = modelOptionsForRequest(b, {
      ...defaultOptsFor(b, SERVED_OPTION_SPECS),
      model: { n_qp_const: 7 },
    }, SERVED_OPTION_SPECS);
    // ADDED with momwire 0.88.0 (#1847, #1849): the two buried-fill switches
    // the sinusoidal solver takes, `false` by default; each only removes
    // work, and on, moves Z only in the last digits.
    // ADDED with momwire 0.91.0 (#1911, #1912): fill reuse and the sector
    // route, `false` by default. ADDED with momwire 0.95.0 (#2041): the NEC-2
    // free-end cap, `false` by default and never seeded. ADDED with momwire
    // 0.96.0 (#2085): NEC-2's far-pair approximation, `false` by default.
    // ADDED with momwire 0.98.0: the mixed-precision factor, `false` by
    // default.
    expect(Object.keys(result).sort()).toEqual([
      "mixed_lu",
      "n_qp_const",
      "nec2_end_cap",
      "nec2_far_approx",
      "pair_reuse",
      "point_cplx_staged",
      "rotational_symmetry",
      "transmitted_anchors",
    ]);
    expect(result).toEqual({
      n_qp_const: 7,
      rotational_symmetry: false,
      pair_reuse: false,
      transmitted_anchors: false,
      point_cplx_staged: false,
      nec2_end_cap: false,
      nec2_far_approx: false,
      mixed_lu: false,
    });
    expect(result).not.toHaveProperty("feed_model");
  });

  it("bs2 sends the twenty-four b-spline kwargs, feed_model among them", () => {
    const model = {
      degree: 1,
      n_qp_pair: 5,
      feed_smoothing_factor: 0.25,
      use_singular_enrichment: true,
      enrichment_variant: "tikhonov",
      tikhonov_lambda: 0.42,
      auto_tap_ratio_threshold: 0.31,
      n_qp_sing: 40,
      enrichment_min_k: 4,
      n_qp_source: 17,
    };
    const result = modelOptionsForRequest(entry("bs2"), {
      nPerWire: 15, // not forwarded — geometry sizing, not a model kwarg
      wireRadius: 0.0005, // not forwarded
      model,
    }, SERVED_OPTION_SPECS);
    expect(Object.keys(result).sort()).toEqual(
      [
        "auto_tap_ratio_threshold",
        "degree",
        "enrichment_min_k",
        "enrichment_variant",
        // ADDED with momwire 0.76.0 (#1408, AK#1999): the exact ring kernel; an
        // enum, served "auto" by default.
        "exact_kernel",
        // ADDED DELIBERATELY (momwire#891). The row declared this axis
        // single-valued while the constructor defaulted to the OTHER value,
        // so the family had a feed model nobody could ask about. The key is
        // on the wire now and it moves no number: "point" was already the
        // default, anchored bit-for-bit in
        // tests/test_feed_model_exposure_1006.py.
        "feed_model",
        "feed_smoothing_factor",
        // ADDED with momwire 0.91.0 (#1898): junction constraints eliminated
        // before the factor; `false` by default, and on it moves Z only in
        // the last digits.
        "kcl_nullspace",
        // ADDED with momwire 0.98.0: the mixed-precision factor; `false` by
        // default, and on it moves Z only in the last digits.
        "mixed_lu",
        "n_qp_pair",
        "n_qp_sing",
        "n_qp_source",
        // ADDED with momwire 0.87.0 (#1809): the repeated-geometry fill
        // switch (on sinusoidal too since 0.91.0); `false` by default, and on it moves Z
        // only in the last digits (tests/test_pair_reuse_hint_2165.py).
        "pair_reuse",
        // ADDED with momwire 0.60.0 (#1029): the sector route flag (sinusoidal
        // carries it too since 0.91.0); it is on the wire as `false` by
        // default and moves no number when off (pinned in tests/test_rotational_symmetry_*_1029.py).
        "rotational_symmetry",
        "tikhonov_lambda",
        // (`transmitted_anchors`, momwire 0.88.0 #1847, left bs2 at momwire
        // 0.106.0: #2354 moved its detached buried decks onto the crossing
        // serve, so bs2 no longer reads the transmitted grid.)
        // ADDED with momwire 0.89.0 (#1860): the EFHW levers, derived from
        // momwire's registry (AK#2233); each `false` by default until
        // momwire 0.94.0 (#1951) promoted the first two to on by default.
        "factored_columns",
        "height_sheet_recal",
        // (`crossing_table`, momwire 0.89.0 #1860 L5, RETIRED at 0.110.0,
        // momwire#1878: no longer served, so no longer sent.)
        "crossing_above_rule",
        // ADDED with momwire 0.103.0 (#1173): the crossing table, on by
        // default above its size scope, served ticked.
        "crossing_cheb",
        // ADDED with momwire 0.108.0 (#2407): the C0 basis break at a feed,
        // bs2 alone; a correction, still opt-in, so `false` by default.
        "feed_break",
        // ADDED with momwire 0.111.0 (#2519): the exact kernel at bends; a
        // correction, on by default, so `true` at stock settings.
        "bend_exact_kernel",
        "use_singular_enrichment",
      ].sort(),
    );
    expect(result).toEqual({
      degree: 1,
      feed_model: "point",
      n_qp_pair: 5,
      n_qp_source: 17,
      feed_smoothing_factor: 0.25,
      use_singular_enrichment: true,
      enrichment_variant: "tikhonov",
      tikhonov_lambda: 0.42,
      auto_tap_ratio_threshold: 0.31,
      n_qp_sing: 40,
      enrichment_min_k: 4,
      rotational_symmetry: false,
      exact_kernel: "auto",
      pair_reuse: false,
      // momwire 0.94.0 (#1951): on by default wherever certified, so the
      // served default is ticked and the request says so (AK#2317).
      factored_columns: true,
      height_sheet_recal: true,
      // momwire 0.103.0 (#2298): B1 corrects the fixed-order rule, on by
      // default and served ticked.
      crossing_above_rule: true,
      // momwire 0.100.0 (#2190): on by default, served ticked.
      kcl_nullspace: true,
      // momwire 0.103.0 (#1173): on by default, served ticked.
      crossing_cheb: true,
      mixed_lu: false,
      // momwire 0.108.0 (#2407): opt-in, served unticked.
      feed_break: false,
      // momwire 0.111.0 (#2519): on by default, served ticked.
      bend_exact_kernel: true,
    });
    // Not set in the model literal above, so it carries the SERVED default —
    // which is the value this family was already solving with.
    expect(result.feed_model).toBe("point");
  });

  // Ten, not eleven: `n_qp_pair` is absent at stock settings because it defaults
  // to auto and is only sent when pinned (antennaknobs#1064, momwire#863).
  it("hmatrix and arrayblock (the rest of the b-spline family) get the same ten keys", () => {
    for (const name of ["hmatrix", "arrayblock"]) {
      const b = entry(name);
      const result = modelOptionsForRequest(b, defaultOptsFor(b, SERVED_OPTION_SPECS), SERVED_OPTION_SPECS);
      expect(Object.keys(result).sort()).toEqual(
        [
          "auto_tap_ratio_threshold",
          "degree",
          "enrichment_min_k",
          "enrichment_variant",
          "feed_model",
          "feed_smoothing_factor",
          "n_qp_sing",
          "n_qp_source",
          "tikhonov_lambda",
          "use_singular_enrichment",
        ].sort(),
      );
      // ...and pinning it puts the tenth key back on the wire.
      const pinned = modelOptionsForRequest(b, {
        ...defaultOptsFor(b, SERVED_OPTION_SPECS),
        model: {
          ...defaultOptsFor(b, SERVED_OPTION_SPECS).model,
          n_qp_pair: 16,
        },
      }, SERVED_OPTION_SPECS);
      expect(pinned.n_qp_pair).toBe(16);
      expect(result.feed_model).toBe("point");
    }
  });

  it("pynec sends no model_options at all", () => {
    const b = entry("pynec");
    expect(modelOptionsForRequest(b, defaultOptsFor(b, SERVED_OPTION_SPECS), SERVED_OPTION_SPECS)).toEqual({});
  });

  // Byte-level regression guard for the refactor: the serialized request body
  // for every real backend at its stock settings, key order included. The
  // server reads these as constructor kwargs, so a reordering is harmless but
  // a rename or a dropped key is not — and JSON equality catches both.
  it("serializes each backend's stock options exactly as before the refactor", () => {
    const stock = (name: string) => {
      const b = entry(name);
      return JSON.stringify(modelOptionsForRequest(b, defaultOptsFor(b, SERVED_OPTION_SPECS), SERVED_OPTION_SPECS));
    };
    // n_qp_pair is ABSENT, and that is the assertion. It pinned 4 until
    // momwire 0.45.0 and then 8; both silently overrode the library for every
    // hosted solve, which is antennaknobs#1064. Since momwire#863 the default
    // depends on the GEOMETRY (32 with wire below the interface, 8 otherwise),
    // so no literal here can track it and the key is omitted instead.
    // `feed_model` JOINED THIS BODY DELIBERATELY (momwire#891), and this
    // fixture is the reason the change is reviewable rather than invisible.
    // The row declared the axis single-valued while the constructor defaulted
    // to the OTHER value, so the family was solving with a point gap while
    // claiming a segment one. The key is on the wire now and it moves NO
    // NUMBER: "point" was already the default, anchored bit-for-bit in
    // tests/test_feed_model_exposure_1006.py, which also asserts the keyword
    // is not simply ignored.
    const BSPLINE_JSON =
      '{"degree":2,"feed_model":"point","n_qp_source":16,' +
      '"feed_smoothing_factor":null,"use_singular_enrichment":false,' +
      '"enrichment_variant":"raw","tikhonov_lambda":0.1,' +
      '"auto_tap_ratio_threshold":0.3,"n_qp_sing":32,"enrichment_min_k":3}';
    // The two buried-fill switches joined with momwire 0.88.0 (#1847, #1849);
    // the sector route and fill reuse with 0.91.0 (#1912, #1911); the NEC-2
    // free-end cap with 0.95.0 (#2041).
    expect(stock("sinusoidal")).toBe(
      '{"n_qp_const":8,"rotational_symmetry":false,"pair_reuse":false,' +
        '"transmitted_anchors":false,"point_cplx_staged":false,"nec2_end_cap":false,"nec2_far_approx":false,' +
        '"mixed_lu":false}',
    );
    // "point" since momwire#654 made it the solver's default — the wire
    // format still carries the value explicitly, so a request says which
    // source ran regardless of which momwire the server has.
    expect(stock("sg")).toBe(
      '{"n_qp_const":8,"feed_model":"point"}',
    );
    // bs2 alone carries `rotational_symmetry` (#1029, momwire 0.60.0),
    // `pair_reuse` (#1809, momwire 0.87.0; `transmitted_anchors`, #1847,
    // from 0.88.0 until 0.106.0, #2354), the EFHW levers (#1860, 0.89.0; three since
    // `crossing_table` was retired at 0.110.0, momwire#1878) and
    // `kcl_nullspace` (#1898, 0.91.0); the first two EFHW levers on by
    // default since momwire 0.94.0 (#1951, sent explicitly per AK#2317),
    // `kcl_nullspace` on by default since momwire 0.100.0 (#2190), and
    // `crossing_above_rule` and `crossing_cheb` since momwire 0.103.0;
    // `feed_break` (#2407, momwire 0.108.0) off by default;
    // `bend_exact_kernel` (#2519, momwire 0.111.0) on by default;
    // the accelerators' stock payload is exactly the family's, unchanged.
    expect(stock("bs2")).toBe(
      BSPLINE_JSON.slice(0, -1) +
        ',"rotational_symmetry":false,"exact_kernel":"auto","pair_reuse":false' +
        ',"factored_columns":true,"height_sheet_recal":true' +
        ',"crossing_above_rule":true,"kcl_nullspace":true,"crossing_cheb":true,"mixed_lu":false' +
        ',"feed_break":false,"bend_exact_kernel":true}',
    );
    expect(stock("hmatrix")).toBe(BSPLINE_JSON);
    expect(stock("arrayblock")).toBe(BSPLINE_JSON);
    expect(stock("pynec")).toBe("{}");
  });

  it("takes a never-touched knob default from the CATALOGUE, not the entry", () => {
    // CHANGED DELIBERATELY in #1006 G2-6: the per-entry
    // `options_schema.default` is no longer the source. Defaults come from
    // the served spec catalogue, keyed by kwarg, because the same knob means
    // the same thing on every backend that exposes it — a per-entry default
    // is the duplication this unit removes. Every real backend's schema
    // default already agreed with the catalogue, so nothing on the wire
    // moved; only a fabricated entry like this one can tell the difference.
    const b = backendEntry({
      name: "fake-solver",
      model_kwargs: ["n_qp_const"],
      options_schema: [backendOption({ key: "n_qp_const", default: 5 })],
    });
    expect(
      modelOptionsForRequest(
        b,
        { nPerWire: 30, wireRadius: 5e-4, model: {} },
        SERVED_OPTION_SPECS,
      ),
    ).toEqual({ n_qp_const: SERVED_OPTION_SPECS.n_qp_const.default });
  });

  // --- the extended thin-wire kernel (issue #849) --------------------------
  //
  // The wire key is `extended_kernel`, which adapter.py pulls back out of
  // model_options and passes as MomwireEngine's named constructor kwarg. The
  // contract that matters here is the ASYMMETRY: present-and-true when armed,
  // absent otherwise — never `false`. The stock-JSON test above is the guard
  // for the "absent" half, and it is unchanged by #849 on purpose.
  describe("extended_kernel", () => {
    const armed = (name: string) => optsWithModel(name, { extended_kernel: true });

    it("rides as `extended_kernel: true` on every basis that serves it", () => {
      for (const name of ["sinusoidal", "bs2", "hmatrix", "arrayblock"]) {
        expect(modelOptionsForRequest(entry(name), armed(name), SERVED_OPTION_SPECS)).toHaveProperty(
          "extended_kernel",
          true,
        );
      }
    });

    it("is ABSENT — not false — with the toggle off", () => {
      for (const name of ["sinusoidal", "bs2", "hmatrix", "arrayblock"]) {
        const b = entry(name);
        expect(modelOptionsForRequest(b, defaultOptsFor(b, SERVED_OPTION_SPECS), SERVED_OPTION_SPECS)).not.toHaveProperty(
          "extended_kernel",
        );
        // …and explicitly off is the same request as never armed: toggling on
        // and back off must return to the pre-#849 body byte for byte.
        expect(
          JSON.stringify(
            modelOptionsForRequest(b, {
              ...defaultOptsFor(b, SERVED_OPTION_SPECS),
              model: {
                ...defaultOptsFor(b, SERVED_OPTION_SPECS).model,
                extended_kernel: false,
              },
            }, SERVED_OPTION_SPECS),
          ),
        ).toBe(JSON.stringify(modelOptionsForRequest(b, defaultOptsFor(b, SERVED_OPTION_SPECS), SERVED_OPTION_SPECS)));
      }
    });

    it("reaches the wire on Galerkin, never alongside enrichment (momwire#271)", () => {
      // Galerkin serves the kernel since momwire 0.27.0 (momwire#246/#287/
      // #299) — an armed slot sends it like any other basis.
      expect(
        modelOptionsForRequest(
          entry("sg"),
          armed("sg"),
          SERVED_OPTION_SPECS,
        ),
      ).toEqual({ n_qp_const: 8, feed_model: "point", extended_kernel: true });
      // Singular enrichment: momwire#271. Sending both would be a refusal at
      // engine construction; the UI greys the pair out, and this is the lock
      // behind that.
      // NOTE: this used to assert the FRONTEND withheld `extended_kernel`
      // when enrichment was on, via its own `extendedKernelRefusal`. That
      // local copy is deleted (#1006 G2-6): the exclusion is momwire's, it
      // arrives in the served `constraints` (momwire#888), and the gate now
      // lives on the solve path where the refusal's own prose is shown.
      // Both keys therefore ride together here, and momwire refuses the
      // combination — which is what it always did for a request the UI did
      // not intercept.
      const enriched = {
        ...armed("bs2"),
        model: { ...armed("bs2").model, use_singular_enrichment: true },
      };
      const out = modelOptionsForRequest(entry("bs2"), enriched, SERVED_OPTION_SPECS);
      expect(out.use_singular_enrichment).toBe(true);
      expect(out.extended_kernel).toBe(true);
    });

    it("stays off the wire for pynec, which sends no model_options", () => {
      expect(modelOptionsForRequest(entry("pynec"), armed("pynec"), SERVED_OPTION_SPECS)).toEqual({});
    });
  });

  it("uses the SERVED default for a knob the slot never set", () => {
    const result = modelOptionsForRequest(entry("bs2"), {
      nPerWire: 30,
      wireRadius: 5e-4,
      model: {},
    }, SERVED_OPTION_SPECS);
    expect(result.degree).toBe(SERVED_OPTION_SPECS.degree.default);
    // Auto by default, so the key does not reach the wire at all — asserted as
    // absence, not as a value, because `toBe(undefined)` would also pass if
    // the key were present and undefined (antennaknobs#1064).
    expect(SERVED_OPTION_SPECS.n_qp_pair.default).toBeNull();
    expect(SERVED_OPTION_SPECS.n_qp_pair.auto_when_null).toBe(true);
    expect("n_qp_pair" in result).toBe(false);
  });
});
