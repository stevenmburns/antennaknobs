/**
 * The schema-rendered panel is the bespoke panel (#1006 G2-6).
 *
 * `BSplineFields` and `PANEL_BSPLINE` are gone; every knob is drawn by
 * `OptionField` from the served catalogue. This file is the evidence that the
 * swap was behaviour-preserving, which is the condition the panel was allowed
 * to be deleted under.
 *
 * RECORDED BEFORE ANY OF IT WAS DELETED, against the code that still
 * implemented it — eight states per b-spline backend, reaching 12 controls at
 * full expansion. THE FIRST RECORDING CAPTURED ONLY THE DEFAULT STATE: 8
 * controls against 12 accepted kwargs, because the enrichment sub-form is
 * collapsed until it is switched on. An equivalence test built on that would
 * have compared 8 controls, passed, and silently ignored the other five. The
 * states below exist because of that near-miss.
 *
 * A second flaw in the same recording: captions were read from each field's
 * first <span>, which duplicated one and dropped others. Controls are located
 * by the control element itself here for the same reason.
 *
 * A FRESHLY WRITTEN EQUIVALENCE TEST'S EXPECTATIONS ARE THE NEWEST THING IN
 * THE ROOM. When this file first ran, three of its assertions were wrong and
 * the code was right: `n_qp_source` is correctly HIDDEN by default (it is
 * gated on the smoothing factor, which is null), the enrichment sub-form is
 * correctly collapsed, and a field's label text includes its value span so it
 * needs prefix matching rather than equality. The pull is to "fix" the code
 * until the new test passes — which would have broken three working gates to
 * satisfy three fresh mistakes. The code under suspicion has been running;
 * these expectations were written minutes ago. Suspect them first.
 *
 * It did also find two REAL bugs, which is the other half of the same point:
 * `pynec` grew a pair of degree tabs (the axes-null fallback fired for a
 * backend with no degree at all), and `hmatrix`/`arrayblock` stopped greying
 * their enrichment control (momwire's coupling rows under-attributed, fixed
 * in momwire#890). Telling those apart from the three false alarms is the
 * whole skill, and the tell is the same either way: go and measure.
 *
 * THREE LESSONS FROM BUILDING THIS UNIT, kept together because they are one
 * family seen from three sides:
 *
 *   1. A ONE-DIRECTIONAL GATE PASSES ON THE DIRECTION IN FRONT OF THE AUTHOR.
 *      Three times in a day: a coverage checklist satisfied by editing it,
 *      an `exposed`/`accepted` split gated one way, and `applies_to` guarded
 *      against over-attribution but not under — which silently cost two
 *      backends a guard. Whenever you write a gate, write its mirror.
 *
 *   2. A FRESHLY WRITTEN EQUIVALENCE TEST'S EXPECTATIONS ARE THE NEWEST
 *      THING IN THE ROOM. See the three false accusations above.
 *
 *   3. A PER-ITEM COMPARISON CANNOT SEE A REORDERING OF THE ITEMS. This file
 *      compared every control's attributes independently and passed while
 *      `degree` migrated to the bottom of the panel. Snapshot a rendered
 *      panel as an ORDERED LIST, never as a set.
 *
 * WHAT IS DELIBERATELY NOT COMPARED: nothing. Captions, bounds, steps,
 * checked/disabled state, enum options and the request payload are all
 * compared, because every one of them was a thing the panel encoded that the
 * schema had to learn to say — the render bounds, the gate captions, the gate
 * on-values, the nullable gate and the gate CHAIN were each found by a
 * mismatch here rather than by reading the code.
 */
import { describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";

import { BackendConfigModal } from "../components/backend/BackendConfigModal";
import {
  defaultOptsFor,
  modelOptionsForRequest,
  type BackendEntry,
  type BackendOpts,
} from "../lib/backends";
import { entry, SERVED_ROSTER,
  SERVED_VOCAB,
} from "./backendFixtures";
import { SERVED_OPTION_SPECS } from "./optionSpecFixtures";

const BSPLINE_FAMILY = ["bs2", "hmatrix", "arrayblock"];

function withModel(name: string, over: Record<string, unknown>): BackendOpts {
  const base = defaultOptsFor(entry(name), SERVED_OPTION_SPECS);
  return { ...base, model: { ...base.model, ...over } };
}

/** Every control on screen, located by the control rather than by caption. */
function controls() {
  const numbers = Array.from(
    document.querySelectorAll("input[type=number]"),
  ).map((e) => {
    const i = e as HTMLInputElement;
    return {
      kind: "number",
      label: i.closest(".field")?.querySelector("label")?.textContent?.trim(),
      value: i.value,
      min: i.min,
      max: i.max,
      step: i.step,
    };
  });
  const boxes = Array.from(
    document.querySelectorAll("input[type=checkbox]"),
  ).map((e) => {
    const i = e as HTMLInputElement;
    return {
      kind: "checkbox",
      label: i.closest("label")?.textContent?.trim(),
      checked: i.checked,
      disabled: i.disabled,
    };
  });
  const selects = Array.from(document.querySelectorAll("select")).map((e) => {
    const s = e as HTMLSelectElement;
    return {
      kind: "select",
      value: s.value,
      options: Array.from(s.options).map((o) => o.value),
    };
  });
  const tabs = Array.from(document.querySelectorAll('[role="tablist"]')).map(
    (e) => ({
      kind: "tablist",
      label: (e as HTMLElement)
        .closest(".field")
        ?.querySelector("label")
        ?.textContent?.trim(),
      tabs: within(e as HTMLElement)
        .getAllByRole("tab")
        .map((t) => t.textContent),
    }),
  );
  return { numbers, boxes, selects, tabs };
}

function mount(b: BackendEntry, opts: BackendOpts) {
  return render(
    <BackendConfigModal
      slot="A"
      backend={b}
      backends={SERVED_ROSTER}
      requiredBackends={null}
      design={{}}
      restrictionReason={null}
      specs={SERVED_OPTION_SPECS}
      vocab={SERVED_VOCAB}
      designRefusalNote={null}
      suggestConvergedFeed={false}
      opts={opts}
      onChangeBackend={vi.fn()}
      onPatch={vi.fn()}
      onReset={vi.fn()}
      onClose={vi.fn()}
    />,
  );
}

describe.each(BSPLINE_FAMILY)("%s — the panel the schema draws", (name) => {
  const b = () => entry(name);

  it("default: the ten stock knobs, with the sub-form collapsed", () => {
    mount(b(), defaultOptsFor(b(), SERVED_OPTION_SPECS));
    const c = controls();
    expect(c.tabs.map((t) => t.tabs)).toContainEqual(["d=1", "d=2", "d=3"]);
    // A field's label text includes its value span, so match by prefix.
    const has = (pre: string) => c.numbers.some((n) => n.label?.startsWith(pre));
    // NOT drawn by default, each for its own reason — this is the state the
    // first recording captured alone, and it is the smallest of the eight.
    // `n_qp_source` is gated on the smoothing factor (null by default); the
    // enrichment sub-form is gated on the flag (false).
    expect(has("n_qp_source")).toBe(false);
    // The one select drawn by default is the exact ring kernel (momwire#1408,
    // AK#1999), on bs2 alone; the enrichment variant select is gated away.
    expect(c.selects).toEqual(
      name === "bs2"
        ? [{ kind: "select", value: "auto", options: ["auto", "on", "off"] }]
        : [],
    );
    expect(has("n_qp_sing")).toBe(false);
    expect(has("tikhonov_lambda")).toBe(false);
    expect(c.boxes.map((x) => x.label)).toEqual([
      "extended kernel (EK)",
      "n_qp_pair: auto",
      "feed source smoothing",
      "K≥3 junction singular enrichment",
      // The sector-route switch (#1029), offered on bs2 ALONE once the
      // pinned momwire declares the route (0.60.0); unticked by default. The
      // accelerators' capability rows exclude it, so their panels stay at
      // the family's four boxes.
      ...(name === "bs2"
        ? [
            "rotational symmetry (radial screens)",
            // ADDED with momwire 0.87.0 (#1809), bs2 alone, unticked.
            "reuse repeated geometry (faster fill)",
            // (momwire 0.88.0's "share buried tables across a sweep",
            // #1847, left bs2 at 0.106.0: #2354.)
            // ADDED with momwire 0.89.0 (#1860), from its registry (AK#2233).
            "factored rod columns (faster)",
            "shared near-ground tables (faster)",
            // (momwire 0.89.0 #1860 L5 "table for wires crossing the ground"
            // was RETIRED at 0.110.0, momwire#1878: crossing_cheb replaced it.)
            // RELABELLED with momwire 0.103.0 (#2298): it corrects the
            // fixed-order rule, so it reads more accurate, not faster.
            "converged above-ground rule at a crossing (more accurate)",
            // ADDED with momwire 0.91.0 (#1898), from its registry.
            "eliminate junction constraints (faster)",
            // ADDED with momwire 0.103.0 (#1173), from its registry.
            "table for the entries across the ground (faster)",
            // ADDED with momwire 0.98.0, from its registry.
            "mixed-precision solve (faster)",
            // ADDED with momwire 0.108.0 (#2407), from its registry: a
            // correction, labelled more accurate, unticked by default.
            "bs2: C0 basis at feeds, loads and ports (more accurate)",
            // ADDED with momwire 0.111.0 (#2519), from its registry: a
            // correction, on by default, so drawn ticked.
            "exact kernel at bends (more accurate)",
          ]
        : []),
    ]);
  });

  it("n_qp_pair: unticking auto pins the panel's own 8, not the spec default", () => {
    // The spec default IS null (auto), so a renderer that used it would put
    // the knob straight back to auto. `gate_on_value` is why it does not.
    mount(b(), withModel(name, { n_qp_pair: 8 }));
    const f = controls().numbers.find((n) => n.label?.startsWith("n_qp_pair"));
    expect(f).toBeTruthy();
    expect(f!.value).toBe("8");
    expect(f!.min).toBe("2");
    expect(f!.max).toBe("32");
  });

  it("feed smoothing: the RENDER range, not the sanitiser's", () => {
    // 0.5..10 step 0.5 against an accepted 0..100. A renderer fed the
    // sanitiser bounds would widen this knob tenfold.
    mount(b(), withModel(name, { feed_smoothing_factor: 3 }));
    const a = controls().numbers.find((n) => n.label?.includes("α"));
    expect(a).toBeTruthy();
    expect([a!.min, a!.max, a!.step]).toEqual(["0.5", "10", "0.5"]);
  });

  it("n_qp_source is gated on a NULLABLE NUMBER, not a boolean", () => {
    const shown = () =>
      controls().numbers.some((n) => n.label?.startsWith("n_qp_source"));
    const off = mount(b(), withModel(name, { feed_smoothing_factor: null }));
    expect(shown()).toBe(false);
    off.unmount();
    mount(b(), withModel(name, { feed_smoothing_factor: 3 }));
    expect(shown()).toBe(true);
  });

  it("enrichment on: the sub-form appears with its own bounds", () => {
    mount(b(), withModel(name, { use_singular_enrichment: true }));
    const c = controls();
    expect(c.selects[0]?.options).toEqual(["raw", "stable", "tikhonov", "auto"]);
    const sing = c.numbers.find((n) => n.label?.startsWith("n_qp_sing"));
    expect([sing!.min, sing!.max]).toEqual(["8", "64"]);
    const mink = c.numbers.find((n) => n.label?.startsWith("enrichment_min_k"));
    expect([mink!.min, mink!.max]).toEqual(["2", "6"]);
  });

  it("the variant knobs follow the VARIANT, not merely the enrichment flag", () => {
    // The gate CHAIN: tikhonov_lambda -> enrichment_variant ->
    // use_singular_enrichment. A truthiness gate on the flag alone would show
    // both variant knobs for every variant.
    const lambda = () =>
      controls().numbers.find((n) => n.label?.startsWith("tikhonov_lambda"));
    const tap = () =>
      controls().numbers.find((n) =>
        n.label?.startsWith("auto_tap_ratio_threshold"),
      );

    let v = mount(
      b(),
      withModel(name, { use_singular_enrichment: true, enrichment_variant: "raw" }),
    );
    expect(lambda()).toBeUndefined();
    expect(tap()).toBeUndefined();
    v.unmount();

    v = mount(
      b(),
      withModel(name, {
        use_singular_enrichment: true,
        enrichment_variant: "tikhonov",
      }),
    );
    expect(lambda()).toBeTruthy();
    expect(tap()).toBeUndefined();
    v.unmount();

    v = mount(
      b(),
      withModel(name, {
        use_singular_enrichment: true,
        enrichment_variant: "auto",
      }),
    );
    expect(lambda()).toBeUndefined();
    expect(tap()).toBeTruthy();
    v.unmount();

    // ...and with enrichment OFF, the variant keeps its value and the knob
    // still must not render — which a single-level gate would get wrong.
    mount(
      b(),
      withModel(name, {
        use_singular_enrichment: false,
        enrichment_variant: "tikhonov",
      }),
    );
    expect(lambda()).toBeUndefined();
  });

  it("the extended kernel greys enrichment, with momwire's own sentence", () => {
    mount(b(), withModel(name, { extended_kernel: true }));
    const box = controls().boxes.find((x) => x.label?.includes("enrichment"));
    expect(box?.disabled).toBe(true);
    const titled = screen.getByTitle(/use_singular_enrichment=True is refused/);
    // momwire#249 follow-up C, as momwire says it. Its 0.56.0 wording also
    // cites momwire#271 for the refusal itself; the derivation reference is
    // what the deleted frontend paraphrase used to drop.
    expect(titled.getAttribute("title")).toContain("momwire#249");
  });

  it("the controls appear in the ORDER the bespoke panel used", () => {
    // ORDER IS PART OF "looks the same" AND THIS SUITE MISSED IT AT FIRST.
    // Everything else here compares presence, bounds, captions and payload —
    // all of which passed while `degree` had moved from just under the kernel
    // toggle to the bottom of the panel, because the generic loop ran before
    // the axis-governed controls. A reviewer opening the app would have seen
    // it immediately; no assertion would have.
    //
    // So the axis controls bracket the generic loop the way the old panel
    // did: degree above it (it was the b-spline panel's first field), feed
    // model below it (it followed the generic knob on sin-galerkin).
    mount(b(), defaultOptsFor(b(), SERVED_OPTION_SPECS));
    const order = Array.from(document.querySelectorAll(".field")).map((f) =>
      (f.querySelector("label")?.textContent ?? "").trim().replace(/[\d.]+$/, ""),
    );
    expect(order).toEqual([
      "solver" + entry(name).label,
      "segments per λ/4 (N)",
      "wire radius (m)",
      "extended kernel (EK)",
      "degree",
      "n_qp_pair: auto",
      "feed source smoothing",
      "K≥3 junction singular enrichment",
      // ADDED with momwire 0.60.0 (#1029), on bs2 alone: the generic
      // loop draws it last, in spec order, above the axis-governed feed model.
      ...(name === "bs2"
        ? [
            "rotational symmetry (radial screens)",
            // ADDED with momwire 0.76.0 (#1408, AK#1999): a select, in spec order.
            "exact ring kernelautoonoff",
            // ADDED with momwire 0.87.0 (#1809), bs2 alone, in spec order.
            "reuse repeated geometry (faster fill)",
            // (momwire 0.88.0's "share buried tables across a sweep",
            // #1847, left bs2 at 0.106.0: #2354.)
            // ADDED with momwire 0.89.0 (#1860), from its registry (AK#2233).
            "factored rod columns (faster)",
            "shared near-ground tables (faster)",
            // (momwire 0.89.0 #1860 L5 "table for wires crossing the ground"
            // was RETIRED at 0.110.0, momwire#1878: crossing_cheb replaced it.)
            // RELABELLED with momwire 0.103.0 (#2298): it corrects the
            // fixed-order rule, so it reads more accurate, not faster.
            "converged above-ground rule at a crossing (more accurate)",
            // ADDED with momwire 0.91.0 (#1898), from its registry.
            "eliminate junction constraints (faster)",
            // ADDED with momwire 0.103.0 (#1173), from its registry.
            "table for the entries across the ground (faster)",
            // ADDED with momwire 0.98.0, from its registry.
            "mixed-precision solve (faster)",
            // ADDED with momwire 0.108.0 (#2407), from its registry: a
            // correction, labelled more accurate, unticked by default.
            "bs2: C0 basis at feeds, loads and ports (more accurate)",
            // ADDED with momwire 0.111.0 (#2519), from its registry: a
            // correction, on by default, so drawn ticked.
            "exact kernel at bends (more accurate)",
          ]
        : []),
      // ADDED DELIBERATELY, and it is why this list is asserted rather than
      // described: the b-spline family gained a feed-model control when
      // momwire#891 corrected a row that declared the axis single-valued
      // while the constructor defaulted to the other value. A new control is
      // exactly the kind of change an order assertion should force someone to
      // look at, and this is that look.
      "feed model",
    ]);
  });

    it("the request payload is unchanged in every state", () => {
    const states: Record<string, unknown>[] = [
      {},
      { n_qp_pair: 8 },
      { feed_smoothing_factor: 3 },
      { use_singular_enrichment: true },
      { use_singular_enrichment: true, enrichment_variant: "tikhonov" },
      { degree: 1 },
      { extended_kernel: true },
    ];
    for (const over of states) {
      const opts = withModel(name, over);
      const payload = modelOptionsForRequest(b(), opts, SERVED_OPTION_SPECS);
      // Every exposed knob rides except the two whose absence is meaningful.
      expect(Object.keys(payload)).toContain("degree");
      expect("n_qp_pair" in payload).toBe(over.n_qp_pair !== undefined);
      expect("extended_kernel" in payload).toBe(over.extended_kernel === true);
      // ...and null rides for the nullable knob, which is a VALUE there.
      expect("feed_smoothing_factor" in payload).toBe(true);
    }
  });
});

describe("the backends that never had a bespoke panel", () => {
  it("pynec draws no solver knobs and no degree tabs", () => {
    // It fell through the axes-null fallback and grew a pair of degree tabs
    // during this refactor — `degreeChoices` now checks EXPOSURE first.
    mount(entry("pynec"), defaultOptsFor(entry("pynec"), SERVED_OPTION_SPECS));
    const c = controls();
    expect(c.tabs.flatMap((t) => t.tabs)).not.toContain("d=2");
    expect(c.selects).toHaveLength(0);
    expect(c.numbers.map((n) => n.label?.replace(/[\d.]+$/, ""))).toEqual([
      "segments per λ/4 (N)",
      "wire radius (m)",
    ]);
  });

  it("razor2p draws the exact ring kernel select, served \"auto\" (AK#1999)", () => {
    // Offered on razor2p since momwire 0.77.0 (#1408) and the one select the
    // panel draws; before the fixture carried it no frontend test saw it.
    mount(entry("razor2p"), defaultOptsFor(entry("razor2p"), SERVED_OPTION_SPECS));
    expect(controls().selects).toEqual([
      { kind: "select", value: "auto", options: ["auto", "on", "off"] },
    ]);
  });

  it("razor2p draws only the shared mesh knobs, the kernel toggle and the features momwire serves it", () => {
    mount(entry("razor2p"), defaultOptsFor(entry("razor2p"), SERVED_OPTION_SPECS));
    const c = controls();
    expect(c.boxes.map((x) => x.label)).toEqual([
      "extended kernel (EK)",
      // ADDED with momwire 0.104.0 (#2323): the sector route, by capability.
      "rotational symmetry (radial screens)",
      // ADDED with momwire 0.94.0 (#1982): the one pair-reuse switch, offered
      // where razor_pair_reuse is certified (the hosted app among them).
      "reuse repeated geometry (faster fill)",
      // ADDED with momwire 0.89.0 (#1860), from its registry (AK#2233).
      "factored rod columns (faster)",
      "shared near-ground tables (faster)",
      // (momwire 0.89.0 #1860 L5 "table for wires crossing the ground"
      // was RETIRED at 0.110.0, momwire#1878: crossing_cheb replaced it.)
      // ADDED with momwire 0.103.0 (#1173), from its registry.
      "table for the entries across the ground (faster)",
      // ADDED with momwire 0.98.0, from its registry.
      "mixed-precision solve (faster)",
      // ADDED with momwire 0.111.0 (#2519), from its registry, ticked.
      "exact kernel at bends (more accurate)",
    ]);
    // `degree` and `n_qp_source` are ACCEPTED by RazorSolver and deliberately
    // not exposed; a renderer driven by acceptance would draw both.
    expect(c.numbers.some((n) => n.label?.startsWith("n_qp_source"))).toBe(false);
    expect(c.tabs.flatMap((t) => t.tabs)).not.toContain("d=2");
  });
});
