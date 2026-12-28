import type { CurrentAlongPayload } from "./currentAlong";
import type { FillReport } from "./fillReport";
import type { GroundModel, SoilParams } from "./ground";
import type { Projection } from "./view";

export type Wire = {
  label: string;
  knot_positions: [number, number, number][];
  knot_currents_re: number[];
  knot_currents_im: number[];
  // Optional finer-grained samples: knots interleaved with segment midpoints
  // (length 2*N_seg + 1). Present from momwire backends, absent from PyNEC.
  sample_positions?: [number, number, number][];
  sample_currents_re?: number[];
  sample_currents_im?: number[];
};

export type FeedEntry = {
  wire_index: number;
  knot_index: number;
  /** Exact 3D feed point; preferred over the knot lookup for the marker dot. */
  feed_position?: [number, number, number];
  z_re: number;
  z_im: number;
  /** The feed's drive: a voltage source's volts, a current source's amps. */
  v_re: number;
  v_im: number;
  /** Which of the two the drive is (AK#1657). Null for a feed the lane had no
   *  drive for (padded with 1 V); absent from servers predating it. The
   *  readout shows a magnitude only where this says what it is. */
  drive_unit?: "V" | "A" | null;
};

/** The two polar-chart traces, computed server-side (issue #547): the
 *  azimuth cut at elevation `az_elev_deg` and the vertical great-circle cut
 *  through azimuth `elev_az_deg`. Each is `n_dir` absolute-dBi samples with
 *  sample i at t = 2π·i/n_dir — the parameterisation FarFieldChart draws.
 *  Below-horizon samples clamp to `floor_dbi` (JSON can't carry -Infinity). */
export type PatternCuts = {
  az_elev_deg: number;
  elev_az_deg: number;
  n_dir: number;
  floor_dbi: number;
  azimuth: number[];
  elevation: number[];
  /** Explicit per-sample angles in degrees, present only when that cut was
   *  sampled NON-uniformly (adaptive refinement, issue #744). Absent means
   *  the uniform `t = 2π·i/n` parameterisation above — the contract every
   *  pre-#744 response and client relies on, so it must stay the default
   *  rather than become a required field. `n_dir` keeps reporting the
   *  uniform base resolution; a refined trace's own length governs. */
  az_angles_deg?: number[];
  elev_angles_deg?: number[];
  /** Which FIELD these samples are of, over a faceted terrain: the #534
   *  specular composer (false) or the #1373 diffracted one — shadowing,
   *  tilted mirrors, UTD wedge diffraction (true). Always present.
   *
   *  Required rather than optional, and read rather than inferred, because a
   *  drag and a settle produce cuts for the SAME solve and the SAME angles:
   *  the client cannot tell them apart from the request it sent, only from
   *  what came back. The label the user reads is driven by this. */
  diffraction: boolean;
};

/** One server-driven readout row (issue #712). Designs produce these from a
 *  duck-typed `readout_rows()` on the builder and the adapter validates them,
 *  so a NEW design feature — catalog or a user design in
 *  ~/.antennaknobs/designs — reaches the workbench readout with zero
 *  TypeScript. Nothing here may be interpreted per design:
 *   - `label`: display text, printed as-is.
 *   - `value`: a number (ReadoutsPanel formats it to fixed sig-figs), a short
 *     string (printed verbatim — the server already chose its wording), or
 *     null (an em-dash: a value that legitimately doesn't exist).
 *   - `unit`: appended after the value; the server owns the unit choice
 *     (mm vs m and so on), the client never converts.
 *   - `group`: small heading rows cluster under; null = ungrouped (first). */
export type ReadoutRow = {
  label: string;
  value: number | string | null;
  unit: string | null;
  group: string | null;
};

/** One band's reading on a live solve (`SolveResponse.band_zs`). */
export type BandZ = {
  freq_mhz: number;
  z0_ohms: number;
  feeds: ([number, number] | null)[];
};

export type SolveResponse = {
  /** What the matrix fill did (AK#2327). Absent on an engine, or a momwire,
   *  that cannot report it. */
  fill_report?: FillReport;
  /** The current along each design wire (AK#2467), which the "Current along
   *  wire" view draws; or the reason it cannot be read. Absent on an engine
   *  other than momwire. */
  current_along?: CurrentAlongPayload;
  /** The far-field point sources the server's cuts sum (AK#2460), present
   *  when the solve's far field integrates along each segment
   *  (momwire#1664). Opaque to the client: it rides back to the server in
   *  the full-body /cuts fallback, which re-sends the whole response. */
  far_sources?: {
    mid: [number, number, number][];
    dr: [number, number, number][];
    i_re: number[];
    i_im: number[];
  };
  geometry: string;
  /** Which backend actually produced this response ("momwire" | "pynec" | "opennec").
   *  Not a strict union — kept a plain string so a retired/renamed backend
   *  echoed from an older cached response never fails to type-check. */
  solver?: string;
  /** True when this response was served from the server's solve cache
   *  rather than freshly computed; solve_ms is still the real cost of this
   *  particular lookup (see server.solve's cache-hit path). */
  cache_hit?: boolean;
  wires: Wire[];
  feed_wire_index: number;
  feed_knot_index: number;
  /** Exact 3D feed point for the primary feed; the marker dot uses this so
   *  it stays on the true feed regardless of solver-basis parity. */
  feed_position?: [number, number, number];
  /** One marker per physical feed port (issue #571). Multi-feed antennas whose
   *  drive is routed through build_network() (e.g. a lazy-H fed through a
   *  phasing harness) declare ui_params["feed_ports"] and get one entry per
   *  element centre here; single-feed designs get a single "feed" entry. */
  feed_positions?: { name: string; position: [number, number, number] }[];
  /** Solver advisories raised during this solve (#1144).
   *
   *  ADVISORY, never error: nothing was refused and nothing was remeshed. A
   *  deck the solver declines raises instead and never produces a response,
   *  so anything here is a note about an answer that WAS produced — the UI
   *  must not render it as a failure.
   *
   *  Served on every backend, `[]` where there are none, so its presence is
   *  not itself a signal to branch on. `category` is the stable identity
   *  (momwire's warning class); `text` is composed from measured rows and
   *  carries this deck's own numbers, so it is re-measured and must never be
   *  matched on. `summary` (AK#1981) is the server's plain-words reading of
   *  it, present only for a category and sentence it could read. */
  advisories?: { category: string; text: string; summary?: string }[];
  /** AK#1664: the self-tuning tuner, when this solve is at its tune
   *  frequency — where a match objective cannot move. null otherwise. The
   *  server refuses optimize/hold on it; the client only carries it. */
  tuner_holds_match?: { name: string; f_mhz: number } | null;
  z_in_re: number;
  z_in_im: number;
  /** Multi-feed geometries (bowtie 1×2 array) populate this; single-feed
   *  geometries omit it. Primary feed is feeds[0] when present. */
  feeds?: FeedEntry[];
  design_freq_mhz: number;
  measurement_freq_mhz: number;
  lambda_design_m: number;
  solve_ms: number;
  /** Echoed from the request. The latest-wins /ws protocol orders and prunes
   *  responses by this; a higher `_seq` implicitly acks every lower one.
   *  Absent from geometry-preview payloads (they never carry a request seq). */
  _seq?: number;
  /** Polar-chart cuts at the request's cut angles. Absent when the response
   *  can't support them (no wires / no gain norm) or from geometry previews;
   *  new angles are fetched from POST /cuts (see useCutTraces). */
  cuts?: PatternCuts;
  /** Issue #1341: the share of the current moment below the ground plane,
   *  absent when none of it is. The cuts place those currents through the
   *  interface (the transmitted far field), so this labels the antenna and
   *  withholds nothing. */
  in_medium_moment_fraction?: number;
  /** Advisory key into the server's cuts-source cache (issue #551). When
   *  present, cut refetches send this ~100-byte id (over /ws or POST /cuts)
   *  instead of re-uploading the full solve body; a server-side miss
   *  (restart, eviction) falls back to the stateless full-body POST, so
   *  pinned ghosts from dead sessions still work. */
  solve_id?: string;
  /** Present only when this solve ran through an external engine's binary
   *  (AK#1428): the served name of that engine. The deck it was given and
   *  the report it printed wait on the server under `solve_id`, for
   *  POST /engine_io. */
  engine_io_label?: string;
  directivity_norm?: number;
  ground?: boolean;
  height_m?: number;
  ground_eps_r?: number;
  ground_sigma?: number;
  ground_eps_im?: number;
  /** Packed faceted-terrain description when the solve ran over a terrain
   *  ground (issue #534). The facet data is opaque to the frontend — it
   *  rides back to the server inside /cuts bodies, where the per-facet
   *  physics lives — but the optional `marker` orientation hint is drawn
   *  on the polar charts (the preset's characteristic bearing + labels for
   *  its two sides; absent for azimuth-symmetric terrains). */
  ground_terrain?: {
    sectors?: unknown;
    marker?: { bearing_deg: number; label: string; opposite: string };
  };
  /** What the impedance solve actually used. Momwire: "refl-coef" |
   *  "pec-image" | "free"; PyNEC adds "sommerfeld". "mininec" on every
   *  backend is the MININEC-type ground (AK#1655): the solve saw the PEC
   *  image, and ground_eps_r / ground_sigma are the soil the pattern
   *  reflects off. Authoritative — the
   *  readout's ground row shows this rather than re-deriving it from
   *  backend + groundType state. */
  ground_model_applied?: string;
  /** The kernel that RAN on a momwire solve (momwire#1408): "exact" when the
   *  exact ring kernel engaged on coaxial pairs ("auto" resolved on, or "on"),
   *  else "extended" or "reduced". Absent on other engines. */
  kernel?: "exact" | "extended" | "reduced" | null;
  /** Array Block solver diagnostics (issue #613): which coupling path the
   *  last solve actually used. Only the Array Block engine populates this —
   *  every other engine/model leaves it absent, and the Info panel omits
   *  the row in that case. `reason` names the specific unmet FFT-gate
   *  condition (e.g. a height split under ground, or fewer than 16
   *  elements) and is null when `lattice_fft` is true. This never reflects
   *  a refused solve — the engine always falls back to a slower-but-correct
   *  path instead of erroring. */
  solver_diag?: {
    operator: "LatticeArrayBlock" | "ArrayBlock" | "HMatrix";
    lattice_fft: boolean;
    n_elem: number | null;
    n_shapes: number | null;
    reason: string | null;
  };
  /** Per-branch network dissipation from the MNA solve (issue #299):
   *  one entry per TL / TwoPort / Shunt / Load branch, in watts for the
   *  canonical 1 V drive. Absent or all-~0 for plain and lossless
   *  designs; input_power_w is the 100% reference. */
  /** `label` is the display name (after ui_params["budget_labels"] renames);
   *  `key` is the raw structural label, echoed back to /schematic so the
   *  chain drawing can place each row's burn by its "<path>: ..." prefix
   *  (issue #652). */
  power_budget?: { label: string; watts: number; path?: string; key?: string }[];
  input_power_w?: number;
  /** Fraction of input power actually radiated (1.0 unless the design has
   *  resistive loads, e.g. a terminated rhombic / T2FD, or a lossy network
   *  branch) — current_distribution() populates this on the engine. */
  radiation_efficiency?: number;
  /** Measurement plane (issue #652 c): the port this solve's Z/SWR/chart are
   *  referenced to, and every port the picker may offer (natural plane
   *  first). Absent for designs with no network or a multi-feed drive. */
  plane?: string;
  planes?: string[];
  /** The picker's display name for each plane the design labels (absent:
   *  the port names). */
  plane_labels?: Record<string, string>;
  /** The circle the design highlights on the Smith chart at this solve's
   *  plane: "r" (R = Z0) or "g" (G = 1/Z0), the circle its tuner's remaining
   *  part moves the point along. Absent for every design that declares none. */
  smith_target?: "r" | "g";
  /** Generic design-supplied readout rows (issue #712), rendered by
   *  ReadoutsPanel. Absent for the designs (nearly all of them) that define
   *  no `readout_rows()`, and absent rather than empty when every row a
   *  design produced was malformed or its producer raised. */
  readouts?: ReadoutRow[];
  /** Bespoke pre-#712 rigging tension/sag readout (issue #698 unit 3),
   *  surfaced under "rig" for a design that defines `rig_report()` —
   *  currently only dipoles.invvee_catenary. Kept alongside `readouts` for
   *  compatibility; absent for every design without a `rig_report()`.
   *  `rope_sag_m`/`rope_length_m` are null under the "halyard" rig_model
   *  (there is no rope segment). */
  rig?: {
    rig_model: string;
    apex_tension_n: number;
    apex_tension_lbf: number;
    end_tension_n: number;
    end_tension_lbf: number;
    horizontal_tension_n: number;
    wire_sag_m: number;
    rope_sag_m: number | null;
    rope_length_m: number | null;
    wire_end_height_m: number;
  };
  /** Wire-material totals (issue #318): absent for a design that doesn't
   *  declare `build_wire_material()`. */
  wire_length_m?: number;
  wire_weight_g?: number;
  k_meas_m_inv?: number;
  // V-specific
  arm_len_m?: number;
  // Yagi-specific
  driver_length_m?: number;
  reflector_length_m?: number;
  spacing_m?: number;
  // Moxon-specific
  long_m?: number;
  short_m?: number;
  tipspacer_m?: number;
  t0_m?: number;
  halfdriver_m?: number;
  // Hexbeam-specific
  radius_m?: number;
  t1_m?: number;
  // Fan dipole-specific
  n_bands?: number;
  band_lengths_m?: number[];
  band_freqs_mhz?: number[];
  slope?: number;
  cone_radius_m?: number;
  // Hentenna-specific
  half_width_m?: number;
  top_height_m?: number;
  mid_offset_m?: number;
  // Bowtie-1×2-array-specific
  y_m?: number;
  z_m?: number;
  length_m?: number;
  del_y_m?: number;
  phase_lr_deg?: number;
  /** The SWR / Smith chart reference impedance this response was measured
   *  against: the request's `z0_ohms` override (AK#1735) when it carried one,
   *  else the design's own. Falls back to 50 Ω when the server doesn't supply
   *  one. Bowtie array returns 100 Ω because each element is designed for a
   *  100 Ω feedline. */
  z0_ohms?: number;
  /** Z at each band the request's `band_freqs` asked for, in its order, every
   *  feed ([re, im], null for a non-finite reading): the band list's ticked
   *  bands, drawn on the Smith chart while a knob turns. Absent when none was
   *  asked; `band_error` says why when the bands failed and the solve did not. */
  band_zs?: BandZ[];
  band_error?: string;
  /** The bands the design is built to work on (AK#2108), from its
   *  `operating_bands()`, at this solve's knobs: the band list starts with
   *  them and the Smith chart shows each. Absent for a single-band design. */
  operating_bands?: { label: string; freq_mhz: number }[];
  /** The design's OWN reference impedance (AK#1735) — `ui_params
   *  ["target_z0"]`, a `.ssn` Generator's Zo, or the array rule — whatever
   *  the request overrode it with. What the gear menu's Zo field starts at. */
  design_z0_ohms?: number;
  /** Geometry-derived UI hints folded into the solve/geometry response.
   *  User designs defer these (the builder runs lazily on selection), so the
   *  authoritative values arrive here rather than on the /examples descriptor;
   *  prefer them over the example fields when present. */
  multi_feed?: boolean;
  default_view?: Projection;
  /** Recommended solver backend for this design (e.g. "sinusoidal" for a
   *  benchmark-class mesh). Carried on the geometry preview so the frontend can seed the
   *  backend from it and *then* fire the first solve, instead of the descriptor
   *  racing the preview. Absent / null = no recommendation. Plain string —
   *  may name a retired backend; normalizeBackend before use. */
  default_backend?: string | null;
  /** The radii the design names for itself (AK#2035), on the geometry
   *  preview: the span, and whether every wire names its own (the slot's
   *  "wire radius" field then moves nothing). Null = the design names none,
   *  so the field is the radius. Absent on an older server. */
  design_radii?: { min: number; max: number; every_wire: boolean } | null;
  /** Set when the solve/geometry request failed — e.g. a user design's
   *  build_wires() raised. Carries a short, formatted message (type + file +
   *  line). Mutually exclusive with a normal result payload. */
  error?: string;
};

/** POST /design_source (AK#1428): the file a design is built from. For a
 *  binary EZNEC .ez (AK#2403 stage 4) it is AK's export deck in the file's
 *  dialect instead, with a `note` saying so, or `available: false` with the
 *  writer's `reason` (which names the construct and the dialect). */
export type DesignSource =
  | {
      available: true;
      geometry: string;
      filename: string;
      /** "python" | "nec" | "ssn" | "maa" | "text" */
      language: string;
      text: string;
      /** What the text is, when it is not the file itself (an .ez). */
      note?: string;
      /** The deck dialect ("nec2" | "nec4" | "nec5"), for an .ez. */
      dialect?: string;
    }
  | {
      available: false;
      geometry: string;
      /** Why the deck shown for an .ez could not be written. */
      reason?: string;
      dialect?: string;
    };

/** POST /design_ssn (AK#1539): the design as a SimNEC circuit, built from the
 *  request the way a solve is. `reason` names the construct SimNEC's cascade
 *  cannot carry, for the designs that refuse. */
export type DesignSsn =
  | {
      available: true;
      geometry: string;
      filename: string;
      language: string;
      text: string;
    }
  | { available: false; geometry: string; reason: string };

/** One run of an external engine's binary: the deck it was given and the
 *  report it printed, byte for byte. */
export type EngineRun = {
  deck: string;
  printout: string;
  /** NEC-5 served the printout from the capture folder instead of running. */
  cached: boolean;
  /** Why this run exists, when a solve took more than one. */
  note?: string;
  /** "pattern": the NEC overlay's RP run (AK#1506), listed after the solve's
   *  own runs. Absent on a solve's runs. */
  kind?: "pattern";
};

/** POST /engine_io (AK#1428): the runs behind one NEC-5 / NEC-2 solve. */
export type EngineIo = {
  /** False when the resolved solver runs no binary (momwire, PyNEC). */
  available: boolean;
  solver: string;
  /** The served name of the engine, as the solve's `engine_io_label`. */
  label?: string;
  solve_id?: string;
  runs?: EngineRun[];
  /** The deck was run again because the solve's own runs had aged out. */
  rerun?: boolean;
  /** The re-run failed; `runs` still carries what the binary printed. */
  error?: string;
  /** A newer request on the session's lane overtook the re-run. */
  superseded?: boolean;
  /** The named solve's texts are no longer held and the request no longer
   *  describes it, so nothing was run: the newer solve brings its own id. */
  moved?: boolean;
};

export type SolveRequest = {
  geometry: string;
  /** Which `<name>_params` dict on the Builder to seed from. Omitted
   *  → backend falls back to default_params. */
  variant?: string;
  solver: "momwire" | "pynec" | "opennec" | "nec5" | "nec2" | "nec42";
  /** A momwire model name from the served roster (#628) — a plain string,
   *  not a union: the server owns the registry and validates it, and a
   *  third copy of the roster here is exactly the drift #628 removes. */
  momwire_model?: string;
  model_options?: Record<string, unknown>;
  n_per_wire: number;
  design_freq_mhz: number;
  measurement_freq_mhz: number;
  wire_radius: number;
  ground: boolean;
  ground_fast: boolean;
  ground_model?: GroundModel;
  /** Terrain preset params when ground_model === "terrain" (issue #534);
   *  the server clamps every number, so raw knob state is fine to send. */
  terrain?: { preset: string; [key: string]: number | string };
  /** Soil constants for the finite ground models (issue #1173). Omitted
   *  entirely when ground is off or the model is pec/terrain — absence is
   *  what makes a pre-#1173 request and a default-soil request the same
   *  bytes, so neither invalidates the other's cached sweep. The server
   *  clamps both numbers, so raw knob state is fine to send. */
  soil?: SoilParams;
  /** The reference impedance to measure against (AK#1735): the gear menu's
   *  Zo override. Omitted = the design's own, so a session that never sets
   *  one sends the same bytes as before. A reference, not physics: the server
   *  keeps it out of its cache key and the analyses keep it out of their
   *  signatures. */
  z0_ohms?: number;
  /** Band frequencies (MHz) to read Z at beside the live solve: the band
   *  list's ticked bands. Omitted: none, and the same bytes as before. */
  band_freqs?: number[];
  /** Cut angles for the server-attached polar traces (issue #547). */
  az_elev_deg?: number;
  elev_az_deg?: number;
  /** Measurement plane to solve at (issue #652 c). Omitted = the design's
   *  natural source port. A non-natural plane re-solves with the upstream
   *  chain disconnected — a VNA clipped on at that port. */
  plane?: string;
  // V
  angle_deg?: number;
  halfdriver_factor?: number;
  // Yagi
  driver_length_factor?: number;
  reflector_length_factor?: number;
  spacing_wavelengths?: number;
  n_directors?: number;
  director_spacing_wavelengths?: number;
  director_size_factor?: number;
  // Moxon (+ hexbeam: hexbeam reuses tipspacer_factor and t0_factor too)
  aspect_ratio?: number;
  tipspacer_factor?: number;
  t0_factor?: number;
  // Fan dipole
  n_bands?: number;
  band_lengths_m?: number[];
  band_freqs_mhz?: number[];
  band_halfdriver_factors?: number[];
  slope?: number;
  cone_radius_m?: number;
  // Hentenna
  width_factor?: number;
  top_height_factor?: number;
  mid_height_factor?: number;
  // Bowtie 1×2 array (slope shared with fan_dipole tip-droop convention)
  length_factor?: number;
  del_y_m?: number;
  phase_lr_deg?: number;
  /** Monotonic per-tab sequence number for the latest-wins /ws protocol. The
   *  server echoes it back and keeps only the freshest queued request. */
  _seq?: number;
  /** Solve-lane session id (issue #382): one per workbench tab, minted at
   *  mount. The server serializes all of a session's solve-producing work
   *  (live solve, sweeps, converge, norm-check, pattern) on one lane. */
  _session?: string;
  /** Batch-request generation: the value of the `_seq` counter when the batch
   *  was issued, so a newer knob drag (higher live `_seq`) supersedes it. */
  _gen?: number;
  /** Set when the user clicked through the poor-match gate ("Solve anyway");
   *  the server refuses warned batches without it. */
  _approved?: boolean;
  /** Which of the session's concurrent sweeps this is (AK#1757 step 5 unit
   *  4): an analysis chart's curve, one per engine x ground cell, and a
   *  second chart's. The lane runs each named stream as its own job instead
   *  of a re-issue of one; scheduling only, never physics. */
  _stream?: string;
};

export type SweepData = {
  freqs_mhz: number[];
  z_re: number[];
  z_im: number[];
  /** Multi-feed geometries (bowtie 1×2 array) populate these; each row is a
   *  per-feed Z array of length n_feeds. Index alignment with freqs_mhz.
   *  Single-feed geometries omit them and the Smith chart falls back to
   *  the legacy single-trajectory render driven by z_re/z_im. */
  feeds_z_re?: number[][];
  feeds_z_im?: number[][];
};

/** A measured VNA sweep uploaded for the measured-vs-modeled overlay
 *  (issue #595). Parsed server-side by /measured — the browser never reads
 *  Touchstone itself, so there is exactly one parser to disagree with.
 *  Carried as impedance (like every other Z on this chart) so the chart
 *  re-references it to its own z0; `z0_file` is kept only to report the
 *  calibration the file declared. */
export type MeasuredData = {
  label: string;
  z0_file: number;
  freqs_mhz: number[];
  z_re: number[];
  z_im: number[];
};

// The Z-vs-parameter sweep's result (docs/design/z-vs-param-view.md) — the
// old convergence sweep is its density case. Defined with its ladder rules
// in lib/paramSweep.ts.
export type { ParamSweepData } from "./paramSweep";

// Result of the far-field norm consistency check: the live gain norm comes
// from the circuit side (input power); `pattern_norm` recomputes it from the
// field side (closed-form pattern integral). `delta_db` is the gap between
// them — the solver's power-balance error (NEC's "average gain" diagnostic),
// rendered as the offset between the solid and dotted lobes. Over a finite
// ground the same ratio, with the structural efficiency folded back out,
// is the third efficiency ledger: `radiated_fraction` = P_radiated/P_input
// including real ground absorption (issue #339) — the norm check restated
// as a percentage.
export type NormCheckData = {
  directivity_norm: number;
  pattern_norm: number;
  method: string;
  delta_db: number;
  // null under the MININEC-type ground (method "no_ledger_mininec", AK#1955):
  // its currents see a perfect ground and its pattern the soil, so pattern
  // power over input power is no ledger.
  radiated_fraction: number | null;
  radiation_efficiency: number;
};

export const NO_LEDGER_MININEC =
  "No power ledger under the MININEC-type ground: it solves the currents and input power over a perfect ground and applies the soil to the pattern only, so the pattern's power over the input power is not a fraction of anything (it can exceed 100 % when a wire runs close to the ground). Switch the ground to Sommerfeld or reflection-coefficient for a radiated fraction.";
