import { useState } from "react";
import type { MeasuredData } from "../../lib/api";
import type { useFullscreen } from "../hooks";
import type { Theme } from "../hooks";
import { helpUrl } from "../../lib/help";
import {
  PATTERN_SCALE_LABELS,
  PATTERN_SCALES,
  type PatternScale,
  FIXED_RIM_MAX_DBI,
  FIXED_RIM_MIN_DBI,
  parseRimDbi,
  useFixedRim,
  usePatternScale,
} from "../../lib/patternScale";
import { ORIENTATIONS, type Orientation, type RunOnPickKind } from "../../lib/settings";
import { TabStrip } from "./TabStrip";
import { ZoField, type ZoControl } from "./ZoField";

// The orientation <select>'s words: the view switch's own labels
// (lib/view.ts PROJECTIONS), so the menu and the chart name a view the same.
const ORIENTATION_LABELS: Record<Orientation, string> = {
  auto: "auto (per design)",
  top: "Top (xy)",
  front: "Front (xz)",
  side: "Side (yz)",
  iso: "Iso",
};

// The run-on-pick switches the menu shows (AC6LA, QRZ 1003328 #179), with
// their words and tooltips, every [workbench.run_on_pick] key.
const RUN_ON_PICK_MENU: readonly { kind: RunOnPickKind; label: string; title: string }[] = [
  { kind: "frequency", label: "frequency sweeps", title: "A frequency sweep or band SWR: seconds." },
  { kind: "pattern", label: "patterns", title: "A pattern: one solve per curve." },
  { kind: "knob", label: "knob sweeps", title: "A sweep of a design knob (a height sweep): a solve per point." },
  {
    kind: "held",
    label: "held sweeps",
    title: "A knob sweep with a hold (an.Hold): an optimisation at every point.",
  },
  {
    kind: "convergence",
    label: "density ladders",
    title: "A density ladder (the convergence analysis): a re-mesh and solve per point.",
  },
  {
    kind: "map",
    label: "maps",
    title: "A two-knob map: a solve per grid node, hundreds of them.",
  },
];

// Sidebar header: brand + the tools (gear) dropdown, incl. the reactive
// copies of the chart-overlay toggles (same state the overlays use, so the
// two locations can never disagree), the Help link and the theme toggle.
export function SessionGearMenu({
  versionLabel,
  gearMenuOpen,
  setGearMenuOpen,
  copiedParams,
  onCopyParams,
  onDownloadNec,
  onDownloadNec4,
  onDownloadNec5,
  isMobile,
  fullscreen,
  showHeatmap,
  setShowHeatmap,
  showEnvelope,
  setShowEnvelope,
  showWireLabels,
  setShowWireLabels,
  showFeedNames,
  setShowFeedNames,
  orientation,
  setOrientation,
  measured,
  onLoadMeasured,
  onClearMeasured,
  normCheckEnabled,
  setNormCheckEnabled,
  refineEnabled,
  setRefineEnabled,
  runOnPick,
  setRunOnPick,
  canSaveDefaults,
  onSaveDefaults,
  theme,
  applyTheme,
  zo,
  focusZo,
}: {
  /** "v0.77.0 · momwire v0.55.0" (AK#1517), rendered as served — this
   *  component names no engine. Null renders no label (older server, or the
   *  fetch has not resolved yet). */
  versionLabel: string | null;
  gearMenuOpen: boolean;
  setGearMenuOpen: (v: boolean | ((o: boolean) => boolean)) => void;
  copiedParams: boolean;
  onCopyParams: () => void;
  onDownloadNec: () => void;
  onDownloadNec4: () => void;
  onDownloadNec5: () => void;
  isMobile: boolean;
  fullscreen: ReturnType<typeof useFullscreen>;
  showHeatmap: boolean;
  setShowHeatmap: (v: boolean) => void;
  showEnvelope: boolean;
  setShowEnvelope: (v: boolean) => void;
  showWireLabels: boolean;
  setShowWireLabels: (v: boolean) => void;
  showFeedNames: boolean;
  setShowFeedNames: (v: boolean) => void;
  /** The Antenna view's orientation on a design load (AK#1737). */
  orientation: Orientation;
  setOrientation: (o: Orientation) => void;
  measured: MeasuredData | null;
  onLoadMeasured: (f: File) => void;
  onClearMeasured: () => void;
  normCheckEnabled: boolean;
  setNormCheckEnabled: (v: boolean) => void;
  refineEnabled: boolean;
  setRefineEnabled: (v: boolean) => void;
  /** Whether picking an analysis starts it, per kind (AC6LA #179). */
  runOnPick: Record<RunOnPickKind, boolean>;
  setRunOnPick: (kind: RunOnPickKind, v: boolean) => void;
  /** Local installs only: write these as the startup settings (AK#1492). */
  canSaveDefaults: boolean;
  onSaveDefaults: () => void;
  theme: Theme;
  applyTheme: (t: Theme) => void;
  /** This design's reference impedance (AK#1735, here since AK#1985). */
  zo?: ZoControl | undefined;
  /** Opened from a Z₀ label or the SWR row: focus the field. */
  focusZo?: boolean | undefined;
}) {
  // Per browser, not per design (lib/patternScale.ts): read here directly.
  const [patternScale, setPatternScale] = usePatternScale();
  const [fixedRim, setFixedRim] = useFixedRim();
  // The rim field's text, kept apart from the stored value so a half-typed or
  // refused entry never reaches a chart (AK#2141).
  const [rimText, setRimText] = useState(String(fixedRim.dbi));
  const rimValid = parseRimDbi(rimText) !== null;
  return (
    <>
      <TabStrip />
      <div className="sidebar-header">
        <div className="brand">
          <h1>AntennaKNoBs</h1>
          <span className="byline">by KK7KNB</span>
          {versionLabel !== null && (
            <span className="version-label">{versionLabel}</span>
          )}
        </div>
        <div className="header-actions">
          <div className="gear-menu-wrap">
            <button
              type="button"
              className="header-icon-btn"
              onClick={() => setGearMenuOpen((o) => !o)}
              title="Tools"
              aria-label="Tools menu"
              aria-haspopup="menu"
              aria-expanded={gearMenuOpen}
            >
              ⚙
            </button>
            {gearMenuOpen && (
              <>
                <div
                  className="gear-menu-backdrop"
                  onClick={() => setGearMenuOpen(false)}
                />
                <div className="gear-menu" role="menu">
                  {/* AK#1985: this design's settings first (each design tab
                      has its own), then a line, then the switches every
                      design shares. */}
                  <div className="gear-menu-section">this design</div>
                  {zo && (
                    <div className="gear-menu-zo">
                      <div className="gear-menu-hint">reference impedance</div>
                      <ZoField zo={zo} autoFocus={focusZo} />
                    </div>
                  )}
                  <button
                    type="button"
                    className="gear-menu-item"
                    role="menuitem"
                    onClick={onCopyParams}
                    title="Copy the current knob values as a paste-ready Python default_params block"
                  >
                    {copiedParams ? "Copied ✓" : "Copy params (Python)"}
                  </button>
                  {/* Three dialects, all always offered (issue #1389; NEC-4
                      AK#1803). No writer needs an engine, so hiding one behind
                      an installed binary would withhold the file from the
                      person who most needs it. Which one a DESIGN can be said
                      in is the server's answer: a buried or graded design
                      refuses NEC-2 with a sentence pointing at the other two. */}
                  <button
                    type="button"
                    className="gear-menu-item"
                    role="menuitem"
                    onClick={onDownloadNec}
                    title="Download this design as a NEC-2 .nec card deck (for xnec2c, 4nec2, EZNEC, nec2c, …). Buried and graded designs cannot be written as NEC-2 — use the NEC-4 or NEC-5 deck for those."
                  >
                    Download NEC-2 .nec
                  </button>
                  <button
                    type="button"
                    className="gear-menu-item"
                    role="menuitem"
                    onClick={onDownloadNec4}
                    title="Download this design as a NEC-4 .nec card deck (for NEC-4.2, EZNEC Pro/4, 4nec2). Carries buried wires (Sommerfeld ground), graded meshes and EX 6 current sources; no NEC-4 binary is needed to write it."
                  >
                    Download NEC-4 .nec
                  </button>
                  <button
                    type="button"
                    className="gear-menu-item"
                    role="menuitem"
                    onClick={onDownloadNec5}
                    title="Download this design as a NEC-5 .nec card deck (for NEC5CL / EZNEC Pro+). The same deck the corpus tool's catalog-nec5 ships, and the one that carries buried wires and graded meshes."
                  >
                    Download NEC-5 .nec
                  </button>
                  {/* Reactive copies of the chart-overlay toggles (same state
                      the overlays use, so the two locations can never
                      disagree). On mobile the checkbox overlays are not
                      rendered on the chart screens — small screens can't
                      spare the chart area — so this menu is the only place
                      to reach them there; on desktop it's a convenience
                      duplicate. */}
                  <div
                    className="gear-menu-divider gear-menu-scope-line"
                    role="separator"
                    aria-label="this design above, all designs below"
                  />
                  <div className="gear-menu-section">all designs</div>
                  {/* Mobile-layout only: it exists to reclaim the phone's
                      status/nav bars; on desktop F11 already does this and
                      the menu entry would be clutter. Also needs element
                      fullscreen (missing on iPhone Safari). */}
                  {isMobile && fullscreen.supported && (
                    <>
                      <div className="gear-menu-section">display</div>
                      <label
                        className="gear-menu-check"
                        title="Take over the whole screen — hides the system status and navigation bars. Uncheck (or use the back gesture) to exit."
                      >
                        <input
                          type="checkbox"
                          checked={fullscreen.active}
                          onChange={fullscreen.toggle}
                        />
                        full screen
                      </label>
                    </>
                  )}
                  <div className="gear-menu-section">antenna chart</div>
                  <label
                    className="gear-menu-check"
                    title="Color wire segments by current magnitude; modulate wire width"
                  >
                    <input
                      type="checkbox"
                      checked={showHeatmap}
                      onChange={(e) => setShowHeatmap(e.target.checked)}
                    />
                    heatmapped currents
                  </label>
                  <label
                    className="gear-menu-check"
                    title="Draw the |I| envelope curve along each wire"
                  >
                    <input
                      type="checkbox"
                      checked={showEnvelope}
                      onChange={(e) => setShowEnvelope(e.target.checked)}
                    />
                    current waveforms
                  </label>
                  <label
                    className="gear-menu-check"
                    title="Draw the per-wire labels (off to declutter dense geometries)"
                  >
                    <input
                      type="checkbox"
                      checked={showWireLabels}
                      onChange={(e) => setShowWireLabels(e.target.checked)}
                    />
                    wire labels
                  </label>
                  <label
                    className="gear-menu-check"
                    title="Draw the 'feed' name beside each feedpoint marker"
                  >
                    <input
                      type="checkbox"
                      checked={showFeedNames}
                      onChange={(e) => setShowFeedNames(e.target.checked)}
                    />
                    feed labels
                  </label>
                  {/* A <select>, not five radios: one line in a menu that is
                      already long. "auto" is the design's own guess. */}
                  <label
                    className="gear-menu-check"
                    title="The view the antenna chart turns to whenever a design loads. auto: the design's own guess (Top, Front or Side from its shape). Any other choice wins over that guess at every load; the view's own switch still changes it until the next load."
                  >
                    View
                    <select
                      className="gear-menu-select"
                      value={orientation}
                      onChange={(e) => setOrientation(e.target.value as Orientation)}
                      aria-label="antenna view on load"
                    >
                      {ORIENTATIONS.map((o) => (
                        <option key={o} value={o}>
                          {ORIENTATION_LABELS[o]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="gear-menu-section">pattern chart</div>
                  <label
                    className="gear-menu-check"
                    title="The polar pattern charts' radius. ARRL and EZNEC: the modified-log grid, r = 0.89^(dB down / 3), with the peak on the rim, which keeps the main lobe's shape and still shows sidelobes 20-30 dB down. ARRL draws the ARRL Antenna Book's rings, 3/6/9/12/18/24 dB down (with a -3 dB half-power ring); EZNEC draws EZNEC's, 5/10/15/20/30. linear dB: dBi linear in radius from a -20 dBi floor. The default comes from settings.toml's [pattern_chart] scale; a choice here is remembered in this browser, and 'Save as my defaults' writes it."
                  >
                    Scale
                    <select
                      className="gear-menu-select"
                      value={patternScale}
                      onChange={(e) => setPatternScale(e.target.value as PatternScale)}
                      aria-label="pattern chart radial scale"
                    >
                      {PATTERN_SCALES.map((s) => (
                        <option key={s} value={s}>
                          {PATTERN_SCALE_LABELS[s]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label
                    className="gear-menu-check"
                    title="Pin the polar charts' outer ring to a dBi you enter, on every chart and on every scale, until you unpin it. Off: each chart's ring is the highest peak it draws (the linear scale's top adapts to it), so two separate charts do not compare by lobe size. On, the ARRL and EZNEC rings stay their dB below the pinned ring, and the linear scale's adaptive top is replaced. A lobe above the ring is drawn on it, and the chart says so. Remembered in this browser."
                  >
                    <input
                      type="checkbox"
                      checked={fixedRim.enabled}
                      onChange={(e) => setFixedRim({ enabled: e.target.checked })}
                      aria-label="fix the outer ring"
                    />
                    fix the outer ring
                    <input
                      type="number"
                      className="gear-menu-select"
                      style={{ width: "4.5em" }}
                      step="any"
                      min={FIXED_RIM_MIN_DBI}
                      max={FIXED_RIM_MAX_DBI}
                      value={rimText}
                      aria-label="fixed outer ring dBi"
                      aria-invalid={!rimValid}
                      onChange={(e) => {
                        setRimText(e.target.value);
                        const v = parseRimDbi(e.target.value);
                        if (v !== null) setFixedRim({ dbi: v });
                      }}
                      onBlur={() => {
                        // A refused entry snaps back to the value in force.
                        if (!rimValid) setRimText(String(fixedRim.dbi));
                      }}
                    />
                    dBi
                  </label>
                  {/* The freq-sweep and param-sweep switches that stood here
                      are each analysis chart's own dwell switch now (AK#1757
                      step 5 unit 3). The measured overlay stays: the chart
                      carries it on its Smith view too, but on a phone this
                      is where a file is picked. */}
                  <div className="gear-menu-section">sweep chart</div>
                  <label
                    className="gear-menu-check gear-menu-file"
                    title="Overlay a measured VNA sweep (one-port Touchstone .s1p, e.g. from a NanoVNA) against the modeled locus"
                  >
                    <input
                      type="file"
                      accept=".s1p,.S1P"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        e.target.value = "";
                        if (f) onLoadMeasured(f);
                      }}
                    />
                    {measured ? `measured: ${measured.label}` : "measured .s1p\u2026"}
                  </label>
                  {measured && (
                    <button
                      type="button"
                      className="gear-menu-check gear-menu-button"
                      onClick={onClearMeasured}
                    >
                      clear measured
                    </button>
                  )}
                  <div className="gear-menu-section">azimuth / elevation</div>
                  <label
                    className="gear-menu-check"
                    title="On dwell, integrate the pattern to find the power it actually radiates: the readouts' radiated % (structural loss plus real-ground absorption) and the chart's optional dotted norm overlay. In free space or over a perfect ground the two norms should agree, and a gap is the solver's power-balance error (NEC's 'average gain' check); over real ground the gap is mostly power absorbed by the ground."
                  >
                    <input
                      type="checkbox"
                      checked={normCheckEnabled}
                      onChange={(e) => setNormCheckEnabled(e.target.checked)}
                    />
                    norm check
                  </label>
                  <div className="gear-menu-section">charts</div>
                  <label
                    className="gear-menu-check"
                    title="After the knobs settle, add sample points where the sweep and pattern-cut plots still show corners (adaptive resolution, issue #744). Off = the base grids are final — no extra solves, the escape hatch for large designs where refinement rounds are real work."
                  >
                    <input
                      type="checkbox"
                      checked={refineEnabled}
                      onChange={(e) => setRefineEnabled(e.target.checked)}
                    />
                    adaptive resolution
                  </label>
                  {/* Does picking an analysis start it (AC6LA #179)? Off,
                      the pick only selects it and the chart waits for Run,
                      so its settings can be changed before minutes of
                      solving. A chart's own "auto re-run" governs what
                      happens after the pick either way. */}
                  <div
                    className="gear-menu-section"
                    title="Off: picking it in a chart's picker only selects it, and the chart waits for Run. A link with run=1 always runs."
                  >
                    picking an analysis runs it
                  </div>
                  {RUN_ON_PICK_MENU.map(({ kind, label, title }) => (
                    <label key={kind} className="gear-menu-check" title={title}>
                      <input
                        type="checkbox"
                        aria-label={`picking runs ${label}`}
                        checked={runOnPick[kind]}
                        onChange={(e) => setRunOnPick(kind, e.target.checked)}
                      />
                      {label}
                    </label>
                  ))}
                  {canSaveDefaults && (
                    <>
                      <div className="gear-menu-section">startup</div>
                      <button
                        type="button"
                        className="gear-menu-check gear-menu-button"
                        title="Write these switches, which analyses a pick runs, the antenna view on load, the ground and the A/B/C solver slots to settings.toml, so the workbench starts this way next time"
                        onClick={onSaveDefaults}
                      >
                        save as my defaults
                      </button>
                    </>
                  )}
                </div>
              </>
            )}
          </div>
          {/* A link, not a button that calls window.open: middle-click,
              "copy link" and the status-bar URL all work, and a popup
              blocker has nothing to block. noopener/noreferrer keep the
              docs tab from reaching back into (or learning about) the
              workbench. The URL is chosen in lib/help.ts (AK#1739). */}
          <a
            className="header-icon-btn help-link"
            href={helpUrl()}
            target="_blank"
            rel="noopener noreferrer"
            title="Help: the workbench guide on antennaknobs.dev (opens in a new tab)"
            aria-label="Help (opens the workbench guide in a new tab)"
          >
            ?
          </a>
          <button
            type="button"
            className="theme-toggle"
            onClick={() => applyTheme(theme === "dark" ? "light" : "dark")}
            title="Toggle light / dark theme"
            aria-label="Toggle light / dark theme"
          >
            {theme === "dark" ? "☀" : "☾"}
          </button>
        </div>
      </div>
    </>
  );
}
