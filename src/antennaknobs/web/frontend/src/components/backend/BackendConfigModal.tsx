import { RemoveSlotButton } from "../session/SlotStripControls";
import { useEffect } from "react";
import {
  backendAllowed,
  coverageRefusal,
  tabCost,
  type BackendCost,
  type BackendCoverage,
  capabilityRefusal,
  type DesignConstraintInputs,
  EK_HINT,
  extendedKernelActive,
  offersExtendedKernel,
  AXIS_KWARG,
  compositionLine,
  type CompositionVocabulary,
  type BackendConstraint,
  degreeChoices,
  renderableOptions,
  type ModelOptionSpecs,
  feedModelChoices,
  offersFeedModelChoice,
  type FeedModelChoice,
  RESTRICTED_BACKEND_REASON,
  type BackendEntry,
  type BackendOpts,
  type FeedModel,
  type Slot,
  type DesignRadii,
  wireRadiusNote,
} from "../../lib/backends";
import { NumberField } from "./fields";
import { CompositionLine } from "./CompositionLine";
import { OptionField, specShownWith } from "./OptionField";

// Narrowing helpers for the flat option map (#1006 G2-6). `opts.model` is
// `Record<string, unknown>` because its KEYS are the server's, so the widgets
// narrow at the point of use rather than the map pretending to a shape it
// cannot have until the schema can describe every knob.
// The kwargs an AXIS governs — these keep bespoke widgets (tab pairs with
// their own vocabulary, the EK card) and are filtered out of the generic
// loop. Derived from `AXIS_KWARG` rather than listed again, so a new axis
// cannot be drawn twice.
const AXIS_GOVERNED = new Set(Object.values(AXIS_KWARG));

/** Why this knob is unavailable on this slot, or null — from the SERVED
 *  constraints, never from a rule written here.
 *
 *  The one live case is momwire's extended-kernel / singular-enrichment
 *  exclusion (momwire#888). The frontend used to carry its own sentence for
 *  that, which had drifted to citing a different issue than momwire's own
 *  prose; this reads the served row instead, so the two cannot disagree.
 */
function disabledReasonFor(
  b: BackendEntry,
  opts: BackendOpts,
  kwarg: string,
): string | null {
  if (!opts.model.extended_kernel) return null;
  const hit = (b.constraints ?? []).find(
    (c) =>
      c.axis === "kernel" &&
      c.value === "extended" &&
      c.forbids_axis === "singular_enrichment",
  );
  if (!hit || kwarg !== "use_singular_enrichment") return null;
  return hit.reason;
}

const num = (v: unknown): number | undefined =>
  typeof v === "number" ? v : undefined;
const str = (v: unknown): string | undefined =>
  typeof v === "string" ? v : undefined;

export type BackendConfigProps = {
  slot: Slot;
  backend: BackendEntry;
  backends: BackendEntry[];
  /** Per-design backend allowlist (`requires_backends`); null = all of
   *  `backends` selectable. Disallowed tabs render disabled with a tooltip
   *  explaining why, rather than disappearing — the picker stays stable
   *  across design switches and the restriction itself is the signal. */
  requiredBackends: string[] | null;
  /** The loaded design's constraint inputs, so a tab can say it cannot take
   *  THIS deck before the user selects it. */
  design: DesignConstraintInputs;
  /** The served reason for THIS design's backend allowlist, or null — one
   *  sentence per cause (#1153). Falls back to the generic constant only
   *  when the server sent none. */
  restrictionReason: string | null;
  /** Per-backend refusals for the active design (#1286), momwire's own
   *  sentence each. Optional: an older server does not send it, which is
   *  "not measured" and must fall through to the gates below, not read as
   *  "nothing refuses". */
  backendCoverage?: BackendCoverage | null;
  /** Per-backend solve-cost bands for the active design (AK#1265), baked on
   *  a reference machine. Optional: absent is "not measured", and a tab with
   *  no band shows nothing rather than a guess. */
  backendCost?: BackendCost | null;
  /** The served solver-knob catalogue (#1006 G2-6): every knob's kind,
   *  bounds, captions and gate. The panel is drawn from this, not from a
   *  per-engine table here. */
  specs: ModelOptionSpecs;
  /** The served composition vocabulary (#1006 G2-7): which axes the line
   *  states, in reading order, and the phrase for every value. */
  vocab: CompositionVocabulary;
  /** The refusal this slot's options hit on the CURRENT design, or null —
   *  served prose, recomputed on every design switch (#1006 G2-5/G2-7). */
  designRefusalNote: BackendConstraint | null;
  /** Current design recommends the Converged feed model (near-open high-Q,
   *  antennaknobs#478) — shown as a hint on the Sin-Galerkin feed-model
   *  control. */
  suggestConvergedFeed: boolean;
  /** Why this slot's segments/wire is what it is, when the slot adopted it
   *  from the engine rather than the user setting it (antennaknobs#1543);
   *  null once the knob is touched. Optional: a panel rendered without it
   *  simply has no note to show. */
  densityNote?: string | null;
  /** The design keeps its own segment counts (a file deck, AK#1432), so N
   *  does nothing and the field gives way to a note saying so (AK#1649). */
  fixedSegmentCounts?: boolean;
  /** The radii the design names for itself (AK#2035), from the geometry
   *  preview; the wire-radius field says what it does on this design. */
  designRadii?: DesignRadii | null;
  opts: BackendOpts;
  onChangeBackend: (b: BackendEntry) => void;
  onPatch: (patch: Partial<BackendOpts>) => void;
  onReset: () => void;
  onClose: () => void;
  /** The slot's remove (AK#1801): why it cannot go (null when it can) and
   *  the action. Absent: no remove button (a stock slot). */
  remove?: { refusal: string | null; onRemove: () => void } | undefined;
};


export function BackendConfigModal({
  slot,
  backend,
  backends,
  requiredBackends,
  design,
  restrictionReason,
  backendCoverage,
  backendCost = null,
  specs,
  vocab,
  designRefusalNote,
  suggestConvergedFeed,
  densityNote = null,
  fixedSegmentCounts = false,
  designRadii = null,
  opts,
  onChangeBackend,
  onPatch,
  onReset,
  onClose,
  remove,
}: BackendConfigProps) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="backend-config-overlay" onClick={onClose}>
      <div
        className="backend-config-modal"
        role="dialog"
        aria-label={`Slot ${slot} options`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="backend-config-header">
          <strong>Slot {slot} — {backend.label}</strong>
          <button className="backend-config-close" onClick={onClose} aria-label="Close">×</button>
        </div>

        <div className="backend-config-body">
          <div className="field">
            <label>
              <span>solver</span>
              <span>{backend.label}</span>
            </label>
            {/* Tabs, order and labels are the served roster's (#628): a solver
                registered server-side appears here with no frontend change. */}
            <div className="geometry-tabs" role="tablist">
              {backends.map((b) => {
                const allowed = backendAllowed(b, requiredBackends);
                // EVALUATED PER TAB, not only for the active one. A refusal
                // the user can only discover by SELECTING the tab and then
                // closing the modal is a refusal discovered too late — found
                // in review: Array-block on a buried deck looked ordinary
                // here and gated only afterwards.
                //
                // Deck-level only (`capabilityRefusal`): this asks whether
                // the solver can take THIS DESIGN at all, which is a property
                // of the tab. Option-level refusals depend on that tab's own
                // options, which a user has not set yet, so greying a tab for
                // one would be predicting a choice they have not made.
                // #1286: the SERVER's per-backend sentence first — momwire's
                // own words for why THIS solver refuses THIS design, covering
                // node gaps, junction ports and per-wire radius as well as
                // the buried deck `capabilityRefusal` already answered. It is
                // checked before the local gates for the reason the comment
                // below gives: every locally-composed sentence here has been
                // measurably false at least once.
                const served = coverageRefusal(b.name, backendCoverage);
                const refused = capabilityRefusal(b, design);
                const usable = allowed && refused === null && served === null;
                // AK#1265: the band, or "can't serve" for a tab the lines
                // above rule out. Small and recessive: most designs are
                // instant on every engine, so the mark should only speak up
                // for a slow one.
                const cost = tabCost(b.name, usable, backendCost);
                return (
                  <button
                    key={b.name}
                    role="tab"
                    aria-selected={backend.name === b.name}
                    className={backend.name === b.name ? "active" : ""}
                    disabled={!usable}
                    title={
                      served?.reason ??
                      (allowed
                        ? (refused?.reason ??
                          (cost?.kind === "band" ? cost.tooltip : undefined))
                        : // THE SERVED REASON, not the local constant. #1153
                          // measured that constant already FALSE for a
                          // vertex-port design — it claims "only the B-spline
                          // and sinusoidal-Galerkin solvers" while such a
                          // design allows five, including NEC-5 — and served
                          // the per-cause sentence instead. The overlay was
                          // switched then; this tooltip was not, so the
                          // falsehood survived exactly where a user hovers to
                          // find out why a tab is off.
                          (restrictionReason ?? RESTRICTED_BACKEND_REASON))
                    }
                    onClick={() => usable && onChangeBackend(b)}
                  >
                    {b.label}
                    {cost && (
                      // aria-hidden: the tab's accessible name stays its
                      // label; the band's words reach assistive tech through
                      // the title, which says where it was measured.
                      <span
                        className={`tab-cost tab-cost-${
                          cost.kind === "band" ? cost.band : "refused"
                        }`}
                        data-testid={`tab-cost-${b.name}`}
                        aria-hidden="true"
                      >
                        {cost.kind === "band" ? cost.band : "can't serve"}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* The composition line (#1006 G2-7): what this tab is made of,
              in words, from served `axes` + `bound`. Sits with the TAB
              because it describes the tab, and above every control that
              changes it, so a moved control visibly rewrites the line. */}
          <CompositionLine
            label={backend.label}
            segments={compositionLine(backend, opts, vocab)}
          />

          {/* (d) The design-dependent refusal, stated INLINE and not only in
              the solve-gate overlay. It is momwire's own sentence, arriving
              in the served constraints, and it is LIVE — `designRefusal`
              takes the current design, so switching design re-answers it
              while the composition line above stays put. That is the split:
              the line describes the ENGINE, this describes the engine
              against THIS DECK. */}
          {designRefusalNote && (
            <em className="composition-refusal" role="note">
              {designRefusalNote.reason}
              {designRefusalNote.condition
                ? ` (here: ${designRefusalNote.condition})`
                : ""}
            </em>
          )}

          {/* Mesh sizing is common to every backend and stays client-side —
              it is geometry, not a solver kwarg (it never rides
              model_options). Only its default is per-backend, and that the
              roster carries. */}
          {fixedSegmentCounts ? (
            <em className="density-note" role="note">
              Segments: the deck's own. A design loaded from a file keeps the
              segment counts it was written with, so N does not apply to it.
            </em>
          ) : (
            <>
              {/* N is a DENSITY, not a count (AK#1649): each wire gets N
                  segments per quarter wavelength at the design frequency
                  (`AntennaBuilder.auto_mesh`), so a long wire gets
                  proportionally more. The wire field is still `n_per_wire`. */}
              <NumberField
                label="segments per λ/4 (N)"
                title="Each wire gets N segments per quarter wavelength at the design frequency, so a long wire gets proportionally more."
                value={opts.nPerWire}
                min={4}
                max={120}
                step={1}
                onChange={(v) => onPatch({ nPerWire: v })}
              />
              {/* Why the number moved (#1543). A swap and a degree change both
                  re-mesh the slot, and a value that changes under you without a
                  word is indistinguishable from a bug — so the note says which
                  engine chose it, and goes away the moment you choose one. */}
              {densityNote && (
                <em className="density-note" role="note">
                  {densityNote}
                </em>
              )}
            </>
          )}
          <NumberField
            label="wire radius (m)"
            value={opts.wireRadius}
            step={0.0001}
            onChange={(v) => onPatch({ wireRadius: v })}
          />
          {wireRadiusNote(designRadii, opts.wireRadius) && (
            <em className="density-note" role="note">
              {wireRadiusNote(designRadii, opts.wireRadius)}
            </em>
          )}

          {/* The extended thin-wire kernel (issue #849) sits next to the wire
              radius on purpose — it is the knob that decides how the on-axis
              Green's function treats that radius. It lives here rather than in
              a bespoke panel; PyNEC gets no row at all (its own extended
              kernel — issue #414 — is a separate, unexposed kwarg, and its
              one served knob is the fill reuse checkbox below).

              The guard was `kind === "momwire"` under the comment "common to
              every momwire backend". The Pulse tab (#1148) made that false —
              it is reduced-kernel only — so the predicate is derived from the
              served row now. See `offersExtendedKernel` (#1255). */}
          {offersExtendedKernel(backend) && (
            <ExtendedKernelField backend={backend} opts={opts} design={design} onPatch={onPatch} />
          )}

          {/* Degree tabs, from the `basis` axis (#1006 G2-5). Rendered
              whenever the backend offers ANY degree, not only two: that is
              what the bespoke panel did, and a backend whose basis axis
              carried one value would otherwise lose the control that says
              which. `degreeChoices` already returns [] for a backend that
              does not expose `degree` at all, which is what keeps this off
              pynec. */}
          {degreeChoices(backend).length > 0 && (
            <DegreeField
              degrees={degreeChoices(backend)}
              value={num(opts.model.degree)}
              onSelect={(d) => onPatch({ model: { ...opts.model, degree: d } })}
            />
          )}

          {/* THE SOLVER KNOBS, drawn from the served catalogue (#1006 G2-6).
              No engine names, no panel hints, no per-knob branches: which
              knobs appear is `renderableOptions`, and each one's widget,
              bounds, captions and gate are the server's.

              The AXIS-GOVERNED controls are not here — `feed_model` and
              `degree` are compositional choices with their own vocabulary
              (tab pairs with real labels and tooltips) and `extended_kernel`
              is the EK card above. They keep their bespoke widgets, which is
              the same split the offered-vs-sent rule describes. */}
          {renderableOptions(backend, specs)
            .filter((k) => !AXIS_GOVERNED.has(k))
            .filter((k) => specShownWith(specs[k]!, opts.model, specs))
            .map((k) => (
              <OptionField
                key={k}
                name={k}
                spec={specs[k]!}
                model={opts.model}
                disabledReason={disabledReasonFor(backend, opts, k)}
                onPatch={(patch) =>
                  onPatch({ model: { ...opts.model, ...patch } })
                }
              />
            ))}



          {/* The axis-derived feed-model control (#1006 G2-5): it renders
              wherever `feed_model` is multi-valued, which is what the
              `sin-galerkin` panel hint used to mean. The hint is served but
              read nowhere since the pin bump to momwire 0.48.0 (#1170). */}
          {offersFeedModelChoice(backend) && (
            <FeedModelField
              choices={feedModelChoices(backend)}
              value={(str(opts.model.feed_model) as FeedModel) ?? "segment"}
              suggestConvergedFeed={suggestConvergedFeed}
              onSelect={(v) =>
                onPatch({ model: { ...opts.model, feed_model: v } })
              }
            />
          )}

          {renderableOptions(backend, specs).length === 0 &&
            backend.kind !== "momwire" && (
              <em style={{ color: "var(--muted)", fontSize: "var(--text-sm)" }}>
                {backend.label} has no extra solver knobs here — ground type /
                fast ground live in the main panel.
              </em>
            )}
        </div>

        <div className="backend-config-footer">
          {remove && (
            <RemoveSlotButton
              noun="solver"
              id={slot}
              refusal={remove.refusal}
              onRemove={remove.onRemove}
            />
          )}
          <button className="backend-config-reset" onClick={onReset}>
            reset to defaults
          </button>
        </div>
      </div>
    </div>
  );
}

// The muted one-liner under a control, as the Converged-feed hint spells it.
const NOTE_STYLE = { color: "var(--muted)", fontSize: "var(--text-sm)" };

// The EK card as a per-slot checkbox. Two combinations refuse upstream
// (momwire#246 Galerkin, momwire#271 enrichment); rather than let the user
// arm one and read the refusal out of the error banner, the box greys out and
// the reason is on the page. `checked` reads the ACTIVE state, so a disabled
// row is never shown ticked.
function ExtendedKernelField({
  backend,
  opts,
  design,
  onPatch,
}: {
  backend: BackendEntry;
  opts: BackendOpts;
  design: DesignConstraintInputs;
  onPatch: (patch: Partial<BackendOpts>) => void;
}) {
  // The enrichment exclusion is momwire's and arrives in `constraints`
  // (momwire#888). The local `extendedKernelRefusal` that used to grey this
  // out was a hand-written copy citing the wrong issue; it is gone. Until the
  // renderer PR wires the served row into this control, the exclusion is
  // enforced where it always also was — momwire refuses the combination and
  // the solve path reports it.
  return (
    <div className="field">
      <label className="link-toggle" title={EK_HINT}>
        <input
          type="checkbox"
          checked={extendedKernelActive(backend, opts, design)}
          onChange={(e) =>
            // AK#1891: an OFF is recorded only against a design whose default
            // is on (a deck read as NEC-4 or NEC-5); elsewhere unchecking is
            // just "not on", so a later NEC-4/5 deck still gets its default.
            onPatch({
              model: { ...opts.model, extended_kernel: e.target.checked },
              ekOff: !e.target.checked && !!design.extended_kernel_default,
            })
          }
        />
        extended kernel (EK)
      </label>
      {design.extended_kernel_default && (
        <em style={NOTE_STYLE}>
          {"On by default: the deck is read as NEC-4 or NEC-5, whose thin-wire " +
            "model is the extended one."}
        </em>
      )}
      <em style={NOTE_STYLE}>
        {"For fat wires — segments not much longer than the radius (Δ/a " +
          "below ~10). Thin-wire designs move a fraction of a percent."}
      </em>
    </div>
  );
}

function FeedModelField({
  choices,
  value,
  suggestConvergedFeed,
  onSelect,
}: {
  /** From the `feed_model` AXIS (lib/backends.ts), not a literal here. The
   *  labels and tooltips still live in that table — the axis says which gaps
   *  the solver implements, not what to call them. */
  choices: FeedModelChoice[];
  value: FeedModel;
  suggestConvergedFeed: boolean;
  /** Just the choice — the caller owns how it lands in the option map, so
   *  this component knows nothing about the option state's shape. */
  onSelect: (v: FeedModel) => void;
}) {
  return (
    <div className="field">
      <label>
        <span>feed model</span>
      </label>
      <div className="geometry-tabs" role="tablist">
        {choices.map((c) => (
          <button
            key={c.value}
            role="tab"
            aria-selected={value === c.value}
            className={value === c.value ? "active" : ""}
            title={c.title}
            onClick={() => onSelect(c.value)}
          >
            {c.label}
          </button>
        ))}
      </div>
      {suggestConvergedFeed && value === "segment" && (
        <em
          style={{
            color: "var(--muted)",
            fontSize: "var(--text-sm)",
          }}
        >
          This design's feed is near-open / high-Q: "Converged" is
          recommended — it removes up to ~1000× of the cross-basis
          disagreement here (momwire#213). "NEC-compatible" remains
          right for NEC cross-checks.
        </em>
      )}
    </div>
  );
}

/** The B-spline degree tabs, from the `basis` AXIS (#1006 G2-5).
 *
 *  The one control the old bespoke panel held that IS a compositional
 *  choice. The other nine — quadrature orders, the bump width, singular
 *  enrichment and its variant — are ordinary knobs and are drawn by
 *  `OptionField` from the served catalogue, which is why that panel is gone.
 */
function DegreeField({
  degrees,
  value,
  onSelect,
}: {
  degrees: (1 | 2 | 3)[];
  value: number | undefined;
  onSelect: (d: 1 | 2 | 3) => void;
}) {
  return (
    <div className="field">
      <label>
        <span>degree</span>
        <span>{value}</span>
      </label>
      <div className="geometry-tabs" role="tablist">
        {degrees.map((d) => (
          <button
            key={d}
            role="tab"
            aria-selected={value === d}
            className={value === d ? "active" : ""}
            onClick={() => onSelect(d)}
          >
            d={d}
          </button>
        ))}
      </div>
    </div>
  );
}
