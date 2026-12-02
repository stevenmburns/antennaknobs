// The one recipe for mounting the real <DesignSession> (issue #718). Every
// other component test in this suite mounts a piece PULLED OUT of
// DesignSession instead (SolveOverlays.test.tsx, ViewPicker.test.tsx,
// LayoutModeToggle.test.tsx, ViewGrid.test.tsx) — DesignSession itself owns a
// WebSocket, a fetch-backed catalog and a capabilities gate, so mounting it
// needs a stubbed fetch, seeded view prefs, and a controlled matchMedia.
// DesignSession.mobile.test.tsx worked this recipe out first (from
// newBackend.test.tsx's fetch stub); this is that recipe, generalized to also
// cover desktop and grid layout, not a reimplementation of it.
//
// Deliberately NOT covered here (future work; the seam is this function):
// no WS message injection and no solve-response simulation — nothing today
// asserts on a live solve landing, only on static mount-time placement/wiring,
// and setup.ts's InertWebSocket never calls onmessage.
import { vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { App } from "../App";
import { DesignSession } from "../components/session/DesignSession";
import { SweepPinsProvider } from "../components/session/SweepPinsProvider";
import { VIEW_PREFS_KEY, type Layout } from "../components/session/useViewPrefs";
import { type LegacyChartView, VIEWS, type View } from "../lib/view";
import type { ExampleDescriptor } from "../lib/params";
import { parseUiDefaults, RUN_ON_PICK_KINDS, type UiDefaults } from "../lib/settings";
import { SERVED_UI_DEFAULTS } from "./uiDefaultsFixtures";
import type { BackendRoster } from "../lib/backends";
import {
  SERVED_ROSTER,
  SERVED_ALIASES,
  SERVED_SLOT_SEEDS,
} from "./backendFixtures";
import { SERVED_OPTION_SPECS } from "./optionSpecFixtures";

// A minimal but representative example descriptor — the same fixture
// DesignSession.mobile.test.tsx (and newBackend.test.tsx before it) used, so
// switching either file over to the harness changes no served data.
export const HARNESS_EXAMPLE: ExampleDescriptor = {
  name: "dipoles.probe",
  label: "Probe dipole",
  multi_feed: false,
  param_schema: [],
  result_schema: [],
  bands: [],
  meas_freq_range_mhz: null,
  default_view: "xz",
  default_freq: null,
  default_design_freq: null,
  default_backend: null,
  requires_backends: null,
  has_design_freq: true,
  variants: ["default"],
  variant_values: {},
  sweep_policy: { anchor: "design_freq", lo_factor: 0.8, hi_factor: 1.25 },
};

// The pinned set every test gets unless it asks for its own: the four
// founding views (VIEWS' defaultPinned entries) — matches what a fresh
// (never-configured) useViewPrefs store would seed, so a test that doesn't
// care about pinning still exercises the everyday shape.
const DEFAULT_PINNED: View[] = VIEWS.filter((v) => v.defaultPinned).map(
  (v) => v.id,
);

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

// A fetch-route override: given the request, return a Response to short-
// circuit the default routing, or undefined/null to fall through to the
// harness's own /capabilities, /examples, /geometry defaults (in that
// order — a route keyed "/geometry" still sees every /geometry POST, it just
// runs before the default that would otherwise answer it).
export type FetchRouteOverrides = Record<
  string,
  (url: string, init?: RequestInit) => Response | Promise<Response>
>;

export interface MountDesignSessionOptions {
  /** Force the phone/portrait branch (matchMedia matches everything) when
   * true, or the desktop tree (matchMedia never matches) when false. */
  mobile?: boolean;
  /** Desktop stage layout preset; irrelevant (never reachable) on mobile —
   * see DesignSession's `effectiveLayout` comment. */
  layout?: Layout;
  /** The desktop rail / grid / mobile carousel's resident view set, as the
   *  browser stored it: it may name the Smith / VSWR / S11 views removed in
   *  AK#1757 step 5 unit 3, which useViewPrefs maps onto the analysis chart
   *  as it would a real viewer's stored pins. */
  pinned?: (View | LegacyChartView)[];
  /** Session tab id, forwarded to <DesignSession id={…} active />. */
  id?: number;
  /** /capabilities' served roster; defaults to the shared SERVED_ROSTER
   * fixture (backendFixtures.ts). */
  roster?: BackendRoster;
  /** /examples' catalog; defaults to the single HARNESS_EXAMPLE above. */
  examples?: ExampleDescriptor[];
  /** Per-path handlers tried before the built-in /capabilities, /examples
   * and /geometry defaults — e.g. to capture POST /geometry bodies, or to
   * answer a route the defaults don't know about. */
  routes?: FetchRouteOverrides;
  /** /capabilities' `ui_defaults` (AK#1492): what the test's settings file
   *  changes, laid over SERVED_UI_DEFAULTS (uiDefaultsFixtures.ts, generated
   *  off the server) table by table, the switches, the Antenna view and
   *  run-on-pick key by key, as a file overlays the server's defaults. The
   *  served payload itself when undefined; null omits `ui_defaults`, a
   *  payload the session refuses (AK#1858). */
  uiDefaults?: Record<string, unknown> | null;
  /** Serve [workbench.run_on_pick] with every kind true (AC6LA #179), over
   *  `uiDefaults`: a pick of any analysis then starts it, as every pick did
   *  before the setting. For a test whose subject is what a run draws or
   *  sends, with the pick only its way in; what a pick does by default is
   *  runOnPick.session.test.tsx's. */
  pickRuns?: boolean;
  /** /capabilities' `version_label` (AK#1517); omitted from the payload when
   *  undefined, which is a server predating it — the default, so most tests
   *  exercise the no-label render path without asking for it. */
  versionLabel?: string;
  /** /capabilities' `blocks` (Design with blocks here: save, the
   *  auto-solve size); omitted when undefined, a local workbench. */
  blocks?: unknown;
  /** /capabilities' `can_save_studies` (AK#1757 step 7 unit 4); omitted
   *  from the payload when undefined, which is a server predating it. */
  canSaveStudies?: boolean;
  /** /capabilities' `soil_ranges` (#1173); omitted when undefined, which is
   *  a server predating it (no served default soil). */
  soilRanges?: unknown;
  /** /capabilities' `default_slots`; SERVED_SLOT_SEEDS when undefined. A
   *  settings file that adds solver slot D serves a fourth seed (AK#1801). */
  slotSeeds?: unknown[];
  /** Extra localStorage entries, written after the harness clears storage —
   *  what a previous page load left behind (AK#1735's per-design Zo). */
  storage?: Record<string, string>;
  /** The page's address (AK#1838): set with replaceState before mounting,
   *  and the session is then mounted as the app shell mounts it (`<App>`),
   *  which reads its deep link from that address for the first tab. */
  url?: string;
}

const asTable = (v: unknown): Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {};

// A test's settings over the served payload (see `uiDefaults`): every
// top-level field replaced, the three keyed tables merged key by key.
export function overServed(over: Record<string, unknown> = {}): Record<string, unknown> {
  const served: Record<string, unknown> = SERVED_UI_DEFAULTS;
  const runOnPick = (v: unknown) => asTable(asTable(v).run_on_pick);
  return {
    ...served,
    ...over,
    switches: { ...asTable(served.switches), ...asTable(over.switches) },
    antenna_view: { ...asTable(served.antenna_view), ...asTable(over.antenna_view) },
    workbench: {
      ...asTable(served.workbench),
      ...asTable(over.workbench),
      run_on_pick: { ...runOnPick(served.workbench), ...runOnPick(over.workbench) },
    },
  };
}

/** The served startup settings, parsed as the session parses them, with a
 *  test's settings laid over (overServed). */
export function servedUiDefaults(over: Record<string, unknown> = {}): UiDefaults {
  const ui = parseUiDefaults(overServed(over));
  if (ui === null) throw new Error("the served ui_defaults fixture no longer parses");
  return ui;
}

/** What useViewState takes from the startup settings, as DesignSession
 *  passes it: for a test that renders the hook alone. */
export function servedViewDefaults() {
  const ui = servedUiDefaults();
  return {
    overlays: {
      heatmap: ui.switches.heatmap_currents,
      envelope: ui.switches.current_waveforms,
      wireLabels: ui.switches.wire_labels,
      feedNames: ui.switches.feed_labels,
    },
    orientation: ui.orientation,
  };
}

// Mounts <DesignSession>: seeds the view prefs localStorage record, stubs
// matchMedia to force the requested branch, stubs fetch to serve
// /capabilities + /examples (+ whatever `routes` adds), and renders. Returns
// exactly what @testing-library/react's `render` returns — callers use its
// `container`/`rerender`/etc the same as any other render() call.
//
// Callers own teardown: call `vi.unstubAllGlobals()` in their own afterEach
// (setup.ts's per-test cleanup() handles the DOM; the fetch/matchMedia stubs
// are this function's, not setup.ts's, so unstubbing them is the caller's
// responsibility — same division DesignSession.mobile.test.tsx already had).
export function mountDesignSession(opts: MountDesignSessionOptions = {}) {
  const {
    mobile = false,
    layout = "rail",
    pinned = DEFAULT_PINNED,
    id = 1,
    roster = SERVED_ROSTER,
    examples = [HARNESS_EXAMPLE],
    routes = {},
    uiDefaults: servedDefaults,
    pickRuns = false,
    versionLabel,
    canSaveStudies,
    blocks,
    soilRanges,
    slotSeeds = SERVED_SLOT_SEEDS,
    storage = {},
    url,
  } = opts;

  const uiDefaults =
    servedDefaults === null
      ? undefined
      : overServed({
          ...servedDefaults,
          ...(pickRuns
            ? { workbench: { run_on_pick: Object.fromEntries(RUN_ON_PICK_KINDS.map((k) => [k, true])) } }
            : {}),
        });

  localStorage.clear();
  localStorage.setItem(
    VIEW_PREFS_KEY,
    JSON.stringify({ pinned, seen: VIEWS.map((v) => v.id), layout }),
  );
  for (const [k, v] of Object.entries(storage)) localStorage.setItem(k, v);

  // Every query matches (mobile) or none does (desktop) — the session reads
  // both the phone-breakpoint query and the portrait query through the same
  // global, so this one stub decides isMobile AND orientation together, as
  // DesignSession.mobile.test.tsx established.
  vi.stubGlobal("matchMedia", () => ({
    matches: mobile,
    addEventListener() {},
    removeEventListener() {},
  }));

  vi.stubGlobal(
    "fetch",
    async (url: string, init?: RequestInit): Promise<Response> => {
      const path = String(url);
      for (const [prefix, handler] of Object.entries(routes)) {
        if (path.startsWith(prefix)) return handler(path, init);
      }
      if (path.startsWith("/capabilities"))
        return jsonResponse({
          have_pynec: true,
          backends: roster,
          model_option_specs: SERVED_OPTION_SPECS,
          backend_aliases: SERVED_ALIASES,
          default_slots: slotSeeds,
          terrain_presets: [],
          ...(uiDefaults === undefined ? {} : { ui_defaults: uiDefaults }),
          ...(versionLabel === undefined ? {} : { version_label: versionLabel }),
          ...(canSaveStudies === undefined ? {} : { can_save_studies: canSaveStudies }),
          ...(blocks === undefined ? {} : { blocks }),
          ...(soilRanges === undefined ? {} : { soil_ranges: soilRanges }),
        });
      if (path.startsWith("/examples"))
        return jsonResponse({ examples, errors: [] });
      if (path.startsWith("/geometry")) return jsonResponse({ wires: [] });
      return jsonResponse({});
    },
  );

  if (url !== undefined) {
    window.history.replaceState(null, "", url);
    return render(<App />);
  }
  return render(sessionTree(id));
}

// The tree the harness renders: the session under the shell's pinned-sweep
// provider (AK#1757 item 1), as App mounts it. `rerender(sessionTree(2))`
// replaces the session with a fresh one (keyed by id) while the provider,
// and the pins it holds, stay: what closing a design tab and opening
// another does in the app.
export function sessionTree(id: number) {
  return (
    <SweepPinsProvider>
      <DesignSession key={id} id={id} active />
    </SweepPinsProvider>
  );
}

// Resolves the first time `pred` holds over the DOM under `root`, checked
// now and after every mutation there: a wait on the cause itself, with no
// clock of its own (the test's timeout is the only bound).
export function untilDom<T>(
  pred: () => T | null | undefined | false,
  root: HTMLElement = document.body,
): Promise<T> {
  return new Promise((resolve) => {
    const now = pred();
    if (now) {
      resolve(now);
      return;
    }
    const obs = new MutationObserver(() => {
      const v = pred();
      if (v) {
        obs.disconnect();
        resolve(v);
      }
    });
    obs.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
  });
}

// Resolves when the session's load path has settled for `expected` (the
// session root's `data-ready`, "<geometry>#<reload generation>", or any
// non-empty value when omitted): the catalog holds the design, its
// design-load resets have run, and its preview has released the solve gate.
// The product sets the attribute from the same state it gates on, so this
// waits on the cause, not on a clock.
export function sessionReady(root: HTMLElement, expected?: string): Promise<string> {
  return untilDom(() => {
    const v = root.querySelector<HTMLElement>(".app[data-ready]")?.dataset.ready ?? "";
    return (expected === undefined ? v !== "" : v === expected) ? v : null;
  }, root);
}

// Mount the session and wait until its design has loaded (sessionReady): the
// one way every session test starts, so none races the cold mount's
// /capabilities → /examples → /geometry chain on findBy's 1 s clock.
export async function mountReady(opts: MountDesignSessionOptions = {}) {
  const r = mountDesignSession(opts);
  await sessionReady(document.body);
  return r;
}

// Pick a design in the catalog picker by its label, then wait until the
// session has loaded THAT design (`name`, whatever its reload generation).
export async function switchDesign(
  user: { clear: (el: Element) => Promise<void>; type: (el: Element, t: string) => Promise<void>; click: (el: Element) => Promise<void> },
  label: string,
  name: string,
): Promise<void> {
  const box = screen.getByRole("combobox", { name: "antenna" });
  await user.clear(box);
  await user.type(box, label);
  await user.click(screen.getByRole("option", { name: new RegExp(label, "i") }));
  await untilDom(() => {
    const v = document.querySelector<HTMLElement>(".app[data-ready]")?.dataset.ready ?? "";
    return v.startsWith(`${name}#`) ? v : null;
  });
}

// The stage's chart (not a rail thumbnail's copy) matching `selector`.
export function stageChart(selector: string): HTMLElement | null {
  return (
    [...document.querySelectorAll<HTMLElement>(selector)].find(
      (c) => !c.closest(".thumbstrip"),
    ) ?? null
  );
}

// Resolves once the freq sweep runner is idle on `chart` (its data-phase:
// no base sweep queued or streaming, no refinement pending). After that, a
// change that should send no sweep is proved by the phase STAYING idle
// through the change's own act — no sleep past the dwell.
export function sweepIdle(chart: HTMLElement): Promise<true> {
  return untilDom(() => chart.dataset.phase === "idle" || null);
}

// Resolves once the freq sweep's BASE sweep has been sent and streamed on
// `chart` (data-phase idle, or refining: the refinement pass that follows
// adds points to a curve already drawn, and it is not what a check of the
// base sweep's grid is waiting for).
export function sweepBaseDone(chart: HTMLElement): Promise<true> {
  return untilDom(
    () => chart.dataset.phase === "idle" || chart.dataset.phase === "refining" || null,
  );
}

// A ground slot's ⚙ settings (AK#1801), opened if they are not already:
// slot `id`'s, or the ACTIVE slot's when omitted (the one the ground panel
// used to edit inline). Another slot's open settings are closed first.
// Returns the dialog, for `within(...)` or plain screen queries (it holds
// the only ground panel on the page).
export function groundSettings(id?: string): HTMLElement {
  const slot =
    id ??
    screen
      .getAllByRole("tab")
      .find(
        (t) =>
          t.getAttribute("aria-selected") === "true" &&
          (t.getAttribute("aria-label") ?? "").startsWith("Ground slot "),
      )!
      .getAttribute("aria-label")!
      .replace(/^Ground slot ([^:]+):.*$/, "$1");
  const open = screen.queryByRole("dialog", { name: /^Ground slot .* settings$/ });
  if (open && open.getAttribute("aria-label") === `Ground slot ${slot} settings`) return open;
  if (open) fireEvent.click(within(open).getByRole("button", { name: "Close" }));
  fireEvent.click(screen.getByRole("button", { name: `Ground slot ${slot} settings` }));
  return screen.getByRole("dialog", { name: `Ground slot ${slot} settings` });
}
