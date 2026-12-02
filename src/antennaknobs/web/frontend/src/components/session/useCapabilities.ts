import { setPatternScaleDefault } from "../../lib/patternScale";
import { useEffect, useState } from "react";
import {
  SOLVER_SLOTS,
  type BackendRoster,
  type ModelOptionSpecs,
  type ServedSlotSeed,
  type CompositionVocabulary,
} from "../../lib/backends";
import type {
  SoilPresetSchema,
  SoilRanges,
  TerrainPresetSchema,
} from "../../lib/ground";
import { readUiDefaults, type UiDefaults } from "../../lib/settings";
import { apiFetch } from "../../lib/pin";
import { LOCAL_BLOCKS_CAPS, readBlocksCaps, type BlocksCaps } from "../../lib/blocks";

/** GET /capabilities, typed. `have_pynec` is still served for compatibility
 *  but is no longer read: PyNEC's availability is roster membership (#628). */
type CapabilitiesPayload = {
  backends?: BackendRoster;
  terrain_presets?: TerrainPresetSchema[];
  soil_presets?: SoilPresetSchema[];
  soil_ranges?: SoilRanges;
  model_option_specs?: ModelOptionSpecs;
  backend_aliases?: Record<string, string>;
  default_slots?: ServedSlotSeed[];
  composition_axes?: string[];
  axis_value_labels?: Record<string, Record<string, string>>;
  ui_defaults?: unknown;
  /** "v0.77.0 · momwire v0.55.0" (AK#1517): one server-built string so this
   *  file never names an engine. Absent from a server predating it. */
  version_label?: string;
  /** Whether "save as study" may write a file (AK#1757 step 7 unit 4):
   *  false on the hosted instance, absent from a server predating it. */
  can_save_studies?: boolean;
  /** Whether the server's design folder can gain a file (AK#2096): false on
   *  the hosted instance, absent from a server predating it. */
  user_designs?: boolean;
  /** How Design with blocks works here (save, the auto-solve size, the
   *  program cap); absent from a server predating it. */
  blocks?: unknown;
};

export type CapabilitiesState = {
  /** null until the fetch resolves. There is deliberately no fallback roster:
   *  a hardcoded one is exactly the duplication issue #628 removes, so the
   *  backend-dependent UI waits instead of rendering a guess. */
  roster: BackendRoster | null;
  terrainPresets: TerrainPresetSchema[];
  /** Named soils and the two knobs' bounds (#1173). Empty/null from a server
   *  predating it, and the ground panel then renders no soil controls —
   *  absence means "the server does not describe this", the same rule the
   *  terrain panel follows. Never a hardcoded fallback: the bounds here must
   *  be the same fact as the server-side clamp. */
  soilPresets: SoilPresetSchema[];
  soilRanges: SoilRanges | null;
  /** The solver-knob catalogue (#1006 G2-6), keyed by kwarg. Empty from a
   *  server predating it — "describes nothing", which yields a slot with no
   *  model options rather than a guess at some. Not an error path: the roster
   *  is what a session cannot start without. */
  modelOptionSpecs: ModelOptionSpecs;
  /** Retired backend names -> what supersedes each (#1006 G2-6). Empty from a
   *  server predating it, which simply means no name is rewritten. */
  backendAliases: Record<string, string>;
  /** The stock A/B/C seeds, then any slot the settings file adds. A payload
   *  without a seed for every stock slot takes the error path (AK#1858):
   *  which solver a slot starts on is the server's choice alone. */
  defaultSlotSeeds: ServedSlotSeed[];
  /** The composition line's vocabulary (#1006 G2-7). Empty axes from a server
   *  predating it, which renders no line rather than a guessed one. */
  compositionVocab: CompositionVocabulary;
  /** Where the session starts (AK#1492): the Settings-menu switches and the
   *  ground, from the server's settings.toml. Null until the fetch resolves;
   *  a payload without them takes the error path (AK#1858), since the page
   *  restates none of the server's defaults. */
  uiDefaults: UiDefaults | null;
  /** The served version string, rendered under the brand as-is. Null from a
   *  server predating it (AK#1517), which renders no label at all. */
  versionLabel: string | null;
  /** "Save as study" writes a file: a local workbench only (the server
   *  refuses it hosted too). False until the server says otherwise. */
  canSaveStudies: boolean;
  /** The ⟳ rescan has a folder to read: a local workbench (AK#2096). True
   *  until the server says otherwise, which is how it always was. */
  userDesigns: boolean;
  /** Design with blocks on this server: a local workbench's until the server
   *  says otherwise (the hosted app: no Save, a Solve button past a size). */
  blocksCaps: BlocksCaps;
  error: string | null;
};

// Server capabilities, fetched once per session mount — server-static, so
// unlike the design catalog it is never re-fetched. The solver roster (#628)
// and the terrain preset catalog (#560) both arrive here; the frontend renders
// both panels entirely from them, so a Python-only solver or preset needs no
// TypeScript.
export function useCapabilities(): CapabilitiesState {
  const [roster, setRoster] = useState<BackendRoster | null>(null);
  const [terrainPresets, setTerrainPresets] = useState<TerrainPresetSchema[]>(
    [],
  );
  const [soilPresets, setSoilPresets] = useState<SoilPresetSchema[]>([]);
  const [soilRanges, setSoilRanges] = useState<SoilRanges | null>(null);
  const [modelOptionSpecs, setModelOptionSpecs] = useState<ModelOptionSpecs>({});
  const [backendAliases, setBackendAliases] = useState<Record<string, string>>({});
  const [defaultSlotSeeds, setDefaultSlotSeeds] = useState<ServedSlotSeed[]>([]);
  const [compositionVocab, setCompositionVocab] = useState<CompositionVocabulary>({
    axes: [],
    labels: {},
  });
  const [uiDefaults, setUiDefaults] = useState<UiDefaults | null>(null);
  const [versionLabel, setVersionLabel] = useState<string | null>(null);
  const [canSaveStudies, setCanSaveStudies] = useState(false);
  const [userDesigns, setUserDesigns] = useState(true);
  const [blocksCaps, setBlocksCaps] = useState<BlocksCaps>(LOCAL_BLOCKS_CAPS);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await apiFetch("/capabilities");
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const c: CapabilitiesPayload = await r.json();
        if (cancelled) return;
        setTerrainPresets(
          Array.isArray(c.terrain_presets) ? c.terrain_presets : [],
        );
        setSoilPresets(Array.isArray(c.soil_presets) ? c.soil_presets : []);
        // Both knobs must be described or neither is: a half-served range
        // would otherwise render one slider with server bounds and one with
        // guessed ones.
        setSoilRanges(
          c.soil_ranges &&
            typeof c.soil_ranges === "object" &&
            c.soil_ranges.eps_r &&
            c.soil_ranges.sigma
            ? c.soil_ranges
            : null,
        );
        setModelOptionSpecs(
          c.model_option_specs && typeof c.model_option_specs === "object"
            ? c.model_option_specs
            : {},
        );
        setBackendAliases(
          c.backend_aliases && typeof c.backend_aliases === "object"
            ? c.backend_aliases
            : {},
        );
        const seeds = Array.isArray(c.default_slots) ? c.default_slots : [];
        const unseeded = SOLVER_SLOTS.ids
          .slice(0, SOLVER_SLOTS.stock)
          .filter((id) => !seeds.some((s) => s.slot === id));
        setDefaultSlotSeeds(seeds);
        setCompositionVocab({
          axes: Array.isArray(c.composition_axes) ? c.composition_axes : [],
          labels:
            c.axis_value_labels && typeof c.axis_value_labels === "object"
              ? c.axis_value_labels
              : {},
        });
        setVersionLabel(typeof c.version_label === "string" ? c.version_label : null);
        setCanSaveStudies(c.can_save_studies === true);
        setUserDesigns(c.user_designs !== false);
        setBlocksCaps(readBlocksCaps(c.blocks));
        // Each of these is a payload the session cannot start from, so each
        // takes the error path with its own sentence rather than stranding
        // the session on the loading note or starting it on a guess. An
        // empty roster leaves no solver to pick; the startup settings and
        // the stock slots' seeds are the server's defaults, which this page
        // never restates (AK#1858).
        const ui = readUiDefaults(c.ui_defaults);
        if (!(Array.isArray(c.backends) && c.backends.length > 0)) {
          setError("the server reported no solver backends");
        } else if (ui.defaults === null) {
          setError(ui.refusal);
        } else if (unseeded.length > 0) {
          setError(
            `the server sent no starting solver for slot${unseeded.length > 1 ? "s" : ""} ${unseeded.join(", ")}`,
          );
        } else {
          setUiDefaults(ui.defaults);
          // The pattern charts read their scale from a module store; seed its
          // default from the file (a browser's own choice still wins).
          setPatternScaleDefault(ui.defaults.patternScale);
          setRoster(c.backends);
        }
      } catch (e: unknown) {
        if (!cancelled) setError(String((e as Error)?.message ?? e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  return {
    roster,
    terrainPresets,
    soilPresets,
    soilRanges,
    modelOptionSpecs,
    backendAliases,
    defaultSlotSeeds,
    compositionVocab,
    uiDefaults,
    versionLabel,
    canSaveStudies,
    userDesigns,
    blocksCaps,
    error,
  };
}
