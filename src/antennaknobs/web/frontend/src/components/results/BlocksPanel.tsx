import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SolveRequest } from "../../lib/api";
import {
  antennaProgram,
  BlocksRequestError,
  canonical,
  chainItemKey,
  chainItemOf,
  fetchTemplate,
  keyAtLine,
  listSavedDesigns,
  MINIMAL_STATION,
  normalizeProgram,
  openSavedDesign,
  programChain,
  registerProgram,
  renderProgram,
  saveProgram,
  solveProgram,
  traceProgram,
  wireNames,
  withChain,
  LOCAL_BLOCKS_CAPS,
  type BlockErr,
  type BlocksCaps,
  type OpenedDesign,
  type Program,
  type RenderResponse,
  type SavedDesign,
  type SolveResponse,
} from "../../lib/blocks";
import { blocksLink, programFromLink, takeLink } from "../../lib/blockLink";
import { emptyProgram, freeName } from "../../lib/blockStore";
import type { OrbitCamera, TraceResponse } from "../../lib/blocksTrace";
import { CHAIN_VERSION, fmtSwr, fmtZ, type StationChain } from "../../lib/stationRail";
import { AuthoringView } from "../blocks/AuthoringView";
import { DesignBar } from "../blocks/DesignBar";
import { OutlineEditor } from "../blocks/OutlineEditor";
import { StationPanel } from "./StationPanel";

// The "Design with blocks" view (docs/design/block-builder.md, phase 2). One
// program, v1 JSON, held here and edited in our own outline editor (Steve,
// 2026-11-28, Q1). Every edit is checked, rendered as Python and solved on
// the server (/blocks), debounced. Errors sit on the block the server names,
// by its id or JSON pointer. Save writes the design as a `.py` with its
// trailer in the designs folder, where it joins the user designs (Q3).
//
// Beside the outline, one of two panes behind a 3-D / Python switch (Steve,
// 2026-11-30: side by side, never a pane scrolled off below): the authoring
// 3-D view (components/blocks/AuthoringView, 2026-11-29), the program drawn
// from its trace (/blocks/trace), traced with the same debounce and abort as
// the render and solve, the outline's selection drawn as its frames (not the
// Antenna view, which draws the solved design); or the generated Python. The
// outline and the pane fill the view's height, the outline scrolling on its
// own. Focus (the session's) hides the controls and the thumbnails for room.
//
// Once the user edits the program (or starts one with New or a template),
// every edit that compiles and solves is handed to the session
// (`onCompiled`), which makes it the workbench's design, so the Antenna 3-D
// view and every other pane follow the geometry as it is built (Steve,
// 2026-11-29). An edit with errors hands nothing over: the panes keep the
// last program that compiled, and this view says they are behind. Opening a
// saved design hands nothing over until it is edited: the session stays on
// that file's design.
//
// An Antenna / Station switch beside it (AK#2399, Steve 2026-12-01: "we are
// authoring the same design"): Station is the station rail (StationPanel,
// the Station view's own pieces) for the program on screen, rail A being the
// program's `station.chain`. A rail edit is a program edit, undone like any
// other, and the program's Python is the rail's file (the antenna's class
// and the rail's `Builder(Antenna)` in one .py), so the Python pane serves
// both. The rail solves the program's antenna, the program without its
// chain, registered as a design of its own (`blocks.<hash12>`), on the
// session's solve request (its engine, ground and knobs).
//
// On the hosted app (`caps`, from /capabilities) the server keeps no files:
// Save and Open's saved designs give way to Download .py (the Python the
// render already returned) and Copy share link (`#blocks=<z>`,
// lib/blockLink.ts), and a page opened on such a link starts on its program.
// Past `caps.autoSolveSegments` (the design's size, from the render) an edit
// is checked, rendered and traced but not solved: the view says how large it
// is and offers Solve, which solves it and hands it to the session as an
// auto-solve would. The server enforces its own caps either way; the button
// only keeps a large design from solving on every keystroke.

const DEBOUNCE_MS = 300;

/** The session id the workbench's requests carry, for the hosted turn. */
function sessionOf(buildRequest: (() => SolveRequest) | undefined): string | undefined {
  const s = buildRequest ? (buildRequest() as unknown as { _session?: unknown })._session : undefined;
  return typeof s === "string" && s ? s : undefined;
}

const HISTORY = 100;

/** What the session lends the view: the design on screen when it is a saved
 *  block design (the picker's "blocks" tag), which the view then opens, and
 *  a way to tell the catalog a design was saved. */
export type BlocksContext = {
  design: string | null;
  onSaved: (design: string) => void;
  /** The working copy, held by the session: switching to another view
   *  unmounts this one, and an unsaved design must survive that. */
  draft?: DraftKeeper;
  /** An edited program that compiles and solves: the session's design from
   *  now on (the panes solve it). */
  onCompiled?: (program: Program) => void;
  /** Focus: the session hides its controls and the thumbnails while this
   *  view is on screen, for room beside the outline. */
  focus?: boolean;
  onFocus?: (on: boolean) => void;
  /** The session's solve request, which the Station pane's rail posts with
   *  the program's antenna as its design. Absent: a request with only the
   *  design, solved at the server's defaults. */
  buildRequest?: () => SolveRequest;
  /** How Design with blocks works on this server; a local workbench's when
   *  absent. */
  caps?: BlocksCaps;
};

/** Where the view's working copy is kept between mounts (the session). */
export type DraftKeeper = { get: () => BlocksDraft | null; keep: (d: BlocksDraft) => void };

export function BlocksPanel({
  size,
  fill,
  context,
}: {
  size: number;
  fill: boolean;
  context: BlocksContext | null;
}) {
  if (!context) {
    return (
      <div className="blocks-thumb" style={fill ? undefined : { width: size, height: size }}>
        <div className="blocks-thumb-stack">
          <span />
          <span />
          <span />
        </div>
        <div>Design with blocks</div>
      </div>
    );
  }
  const body = (
    <BlocksView
      design={context.design}
      onSaved={context.onSaved}
      draft={context.draft}
      onCompiled={context.onCompiled}
      focus={context.focus ?? false}
      onFocus={context.onFocus}
      buildRequest={context.buildRequest}
      caps={context.caps}
    />
  );
  return fill ? body : (
    <div className="station-box" style={{ width: size, height: size }}>
      {body}
    </div>
  );
}

type History = { past: Program[]; now: Program; future: Program[] };
/** The file the open program saves to, and the program as it was opened or
 *  last saved (canonical), which "unsaved changes" is measured from. */
type Doc = { file: string | null; base: string };
/** A block file whose code was edited by hand: the Round trip's choice. */
type HandEdited = { design: string; message: string; program: Program };
/** What the session keeps of the view between mounts: the program with its
 *  undo history, the file it saves to, the saved design it last opened, and
 *  whether the session follows the program (`follow`: it was edited since
 *  it was opened or saved) and the last program it was handed (`handed`,
 *  canonical). */
export type BlocksDraft = {
  hist: History;
  doc: Doc;
  lastDesign: string | null;
  follow?: boolean;
  handed?: string | null;
  /** The authoring 3-D view's camera (Steve, 2026-11-30: leaving the view
   *  reset it to Iso). */
  camera?: OrbitCamera | undefined;
};

export function BlocksView({
  initial,
  design = null,
  onSaved,
  draft,
  onCompiled,
  focus = false,
  onFocus,
  buildRequest,
  caps = LOCAL_BLOCKS_CAPS,
}: {
  initial?: Program;
  design?: string | null;
  onSaved?: (design: string) => void;
  draft?: DraftKeeper | undefined;
  onCompiled?: ((program: Program) => void) | undefined;
  focus?: boolean;
  onFocus?: ((on: boolean) => void) | undefined;
  buildRequest?: (() => SolveRequest) | undefined;
  caps?: BlocksCaps | undefined;
}) {
  const [kept] = useState(() => (initial ? null : (draft?.get() ?? null)));
  const [hist, setHist] = useState<History | null>(
    kept?.hist ?? (initial ? { past: [], now: normalizeProgram(initial), future: [] } : null),
  );
  const [doc, setDoc] = useState<Doc>(
    () =>
      kept?.doc ?? {
        file: null,
        base: initial ? canonical(normalizeProgram(initial)) : "",
      },
  );
  const [saved, setSaved] = useState<SavedDesign[]>([]);
  const [handEdited, setHandEdited] = useState<HandEdited | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [render, setRender] = useState<RenderResponse | null>(null);
  // The last Python that rendered, with its spans: shown (marked stale)
  // while the program has errors, so the code pane does not vanish mid-edit.
  const [shown, setShown] = useState<{ python: string; spans: RenderResponse["spans"] } | null>(null);
  const [solve, setSolve] = useState<SolveResponse | null>(null);
  // The authoring 3-D view's trace: the last one without errors (kept, and
  // drawn marked stale, while an edit has errors, as the Python pane keeps
  // its code), and what the trace of the program on screen came back as.
  const [traced, setTraced] = useState<TraceResponse | null>(null);
  const [traceAnswer, setTraceAnswer] = useState<{ key: string; errors: boolean; failure: string | null } | null>(
    null,
  );
  const [sidePane, setSidePane] = useState<"3d" | "python">("3d");
  const [subject, setSubject] = useState<"antenna" | "station">("antenna");
  // The Station pane's antenna: the program without its chain, registered
  // (`blocks.<hash12>`), with the canonical form it was registered from.
  // Kept while a later edit has errors, so the rail stays on the last
  // antenna that compiled; `antennaBad` says the one on screen did not.
  const [antenna, setAntenna] = useState<{ key: string; program: Program; src: string } | null>(null);
  const [antennaBad, setAntennaBad] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // A program over the server's auto-solve size (`caps`): its key and size,
  // until Solve is pressed for it (`released`).
  const [held, setHeld] = useState<{ key: string; segments: number } | null>(null);
  const [released, setReleased] = useState<string | null>(null);
  const autoCap = caps.autoSolveSegments;
  const releasedRef = useRef(released);
  const capsRef = useRef(caps);
  const buildRequestRef = useRef(buildRequest);
  useEffect(() => {
    capsRef.current = caps;
    buildRequestRef.current = buildRequest;
  }, [caps, buildRequest]);
  // The program (its canonical key) the render, solve or failure on screen
  // answers. Until it is the program being edited the view is busy
  // (`aria-busy`): what a caller, a test included, waits on instead of a
  // length of time.
  const [answered, setAnswered] = useState<string | null>(null);
  // Whether the session follows this program, and the last one it was handed
  // (canonical): an edit that has errors leaves the panes on that one.
  const [follow, setFollow] = useState<boolean>(kept?.follow ?? false);
  const [handed, setHanded] = useState<string | null>(kept?.handed ?? null);
  const followRef = useRef(follow);
  const onCompiledRef = useRef(onCompiled);
  useEffect(() => {
    followRef.current = follow;
    onCompiledRef.current = onCompiled;
  }, [follow, onCompiled]);
  const codeRef = useRef<HTMLPreElement>(null);
  const program = hist?.now ?? null;
  const key = program ? canonical(program) : null;
  const dirty = key !== null && key !== doc.base;

  const say = (e: unknown) => setFailure(e instanceof Error ? e.message : String(e));
  const refreshSaved = useCallback(() => {
    // The hosted app has no designs folder to list.
    if (!capsRef.current.save) return setSaved([]);
    listSavedDesigns()
      .then(setSaved)
      .catch(() => setSaved([]));
  }, []);

  // Another design replaces this one, with a fresh undo history. `follow`:
  // the session takes it up (New, a template, a copy), or stays where it is
  // until the first edit (a saved design, the first program).
  const open = useCallback((p: Program, file: string | null, follows = false) => {
    const n = normalizeProgram(p);
    followRef.current = follows;
    setFollow(follows);
    setHist({ past: [], now: n, future: [] });
    setDoc({ file, base: canonical(n) });
    setSelected(null);
    setHandEdited(null);
    setFailure(null);
    // The last code that rendered belongs to the design being replaced: a
    // new one that does not render yet (New, empty: no wire named for the
    // driver) shows no code, never the previous design's.
    setRender(null);
    setShown(null);
    setSolve(null);
    setAnswered(null);
    setTraced(null);
    setTraceAnswer(null);
  }, []);
  const openTemplate = useCallback(
    (name: string) => {
      fetchTemplate(name)
        .then((p) => open(p, null, true))
        .catch(say);
    },
    [open],
  );
  const opened = useCallback(
    (d: OpenedDesign) => {
      if (d.state === "blocks") open(d.program, d.file);
      else setHandEdited({ design: d.design, message: d.message ?? "", program: d.program });
    },
    [open],
  );
  const openSaved = useCallback(
    (name: string) => {
      openSavedDesign(name).then(opened).catch(say);
    },
    [opened],
  );

  // The first program: the session's block design when it has one, else the
  // dipole template. Later, picking a block design in the antenna picker
  // opens it here, once per pick.
  const lastDesign = useRef<string | null>(kept?.lastDesign ?? null);
  // Every change goes back to the session, so the next mount takes it up;
  // the camera too, kept in a ref (a turn is many changes, none a render of
  // this view).
  const camera = useRef<OrbitCamera | undefined>(kept?.camera);
  const keepDraft = () => {
    if (draft && hist)
      draft.keep({ hist, doc, lastDesign: lastDesign.current, follow, handed, camera: camera.current });
  };
  const keepRef = useRef(keepDraft);
  useEffect(() => {
    keepRef.current = keepDraft;
  });
  useEffect(() => {
    keepRef.current();
  }, [draft, hist, doc, follow, handed]);
  const onCamera = (c: OrbitCamera) => {
    camera.current = c;
    keepRef.current();
  };
  useEffect(() => {
    if (initial) return;
    if (design) {
      if (design === lastDesign.current) return;
      lastDesign.current = design;
      openSavedDesign(design).then(opened).catch(say);
      return;
    }
    if (lastDesign.current !== null || hist) return;
    lastDesign.current = "";
    // A share link's program, once per page: the session follows it as soon
    // as it compiles, as it follows a template picked from Open.
    const z = takeLink(window.location.hash);
    if (z !== null) {
      programFromLink(z, caps.maxProgramBytes ?? undefined)
        .then((p) => open(p, null, true))
        .catch((e: unknown) => {
          setFailure(`The link's design did not open: ${e instanceof Error ? e.message : String(e)}`);
          fetchTemplate("dipole")
            .then((p) => open(p, null))
            .catch(say);
        });
      return;
    }
    fetchTemplate("dipole")
      .then((p) => open(p, null))
      .catch((e: unknown) =>
        setFailure(
          e instanceof BlocksRequestError && e.status === 404
            ? "Design with blocks runs on a local install of antennaknobs."
            : e instanceof Error
              ? e.message
              : String(e),
        ),
      );
    // `caps` is read once, for the link's cap.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initial, design, hist, open, opened]);
  useEffect(() => {
    // The saved designs, for Open: fetched once here, and again after a save.
    if (!initial) refreshSaved();
  }, [initial, refreshSaved, caps.save]);

  const save = useCallback(
    async (file: string, overwrite: boolean) => {
      if (!program) return;
      const r = await saveProgram(program, file, overwrite);
      setDoc({ file: r.file, base: canonical(program) });
      lastDesign.current = r.design;
      // The session moves to the saved file's design (onSaved); the next
      // edit makes the program its design again.
      followRef.current = false;
      setFollow(false);
      refreshSaved();
      onSaved?.(r.design);
    },
    [program, refreshSaved, onSaved],
  );

  const change = useCallback((p: Program) => {
    followRef.current = true;
    setFollow(true);
    setHist((h) => {
      if (!h || canonical(h.now) === canonical(p)) return h;
      return { past: [...h.past, h.now].slice(-HISTORY), now: p, future: [] };
    });
  }, []);
  const edited = () => {
    followRef.current = true;
    setFollow(true);
  };
  const undo = () => {
    edited();
    setHist((h) =>
      h && h.past.length
        ? { past: h.past.slice(0, -1), now: h.past[h.past.length - 1], future: [h.now, ...h.future] }
        : h,
    );
  };
  const redo = () => {
    edited();
    setHist((h) =>
      h && h.future.length
        ? { past: [...h.past, h.now], now: h.future[0], future: h.future.slice(1) }
        : h,
    );
  };

  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    const t = setTimeout(() => {
      const p = JSON.parse(key) as Program;
      setBusy(true);
      // The trace answers on its own: the 3-D view's state, never the view's
      // aria-busy or its failure line (a server without /blocks/trace still
      // renders and solves).
      traceProgram(p, controller.signal)
        .then((tr) => {
          if (controller.signal.aborted) return;
          if (!tr.errors.length) setTraced(tr);
          setTraceAnswer({ key, errors: tr.errors.length > 0, failure: null });
        })
        .catch((e: unknown) => {
          if (controller.signal.aborted) return;
          setTraceAnswer({ key, errors: false, failure: e instanceof Error ? e.message : String(e) });
        });
      const session = sessionOf(buildRequestRef.current);
      const cap = capsRef.current.autoSolveSegments;
      // Locally (no cap) the render and the solve go together, as always.
      // Under a cap the render goes first: its size decides whether this
      // edit solves.
      const solved =
        cap === null
          ? Promise.all([renderProgram(p, controller.signal), solveProgram(p, controller.signal, session)])
          : renderProgram(p, controller.signal).then(async (r) => {
              const segs = r.size?.segments ?? null;
              if (segs !== null && segs > cap && releasedRef.current !== key) return [r, null] as const;
              return [r, await solveProgram(p, controller.signal, session)] as const;
            });
      solved
        .then(([r, s]) => {
          if (controller.signal.aborted) return;
          setRender(r);
          if (r.python) setShown({ python: r.python, spans: r.spans });
          setHeld(s === null ? { key, segments: r.size?.segments ?? 0 } : null);
          setSolve(s);
          setFailure(null);
          setAnswered(key);
          // Compiled and solved: the session's design, when it follows.
          if (s && followRef.current && r.python && !r.errors.length && !s.errors.length) {
            setHanded(key);
            onCompiledRef.current?.(p);
          }
        })
        .catch((e: unknown) => {
          if (controller.signal.aborted) return;
          setFailure(e instanceof Error ? e.message : String(e));
          setAnswered(key);
        })
        .finally(() => {
          if (!controller.signal.aborted) setBusy(false);
        });
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
  }, [key, released]);

  // Solve, for a program over the auto-solve size: the solve an edit under it
  // would have run, and the session's hand-over.
  const solveHeld = () => {
    if (!key) return;
    releasedRef.current = key;
    setReleased(key);
  };
  const heldNow = held !== null && held.key === key && released !== key;

  const antennaSrc = program ? canonical(antennaProgram(program)) : null;
  useEffect(() => {
    if (subject !== "station" || !antennaSrc || antenna?.src === antennaSrc) return;
    // Under an auto-solve size the rail waits for the render's size, and
    // past it for Solve: registering the antenna is what makes it solve.
    if (autoCap !== null && (answered !== key || heldNow)) return;
    const controller = new AbortController();
    const t = setTimeout(() => {
      const p = JSON.parse(antennaSrc) as Program;
      registerProgram(p, controller.signal)
        .then((r) => {
          if (controller.signal.aborted) return;
          if (r.key) {
            setAntenna({ key: r.key, program: p, src: antennaSrc });
            setAntennaBad(null);
          } else {
            setAntennaBad(antennaSrc);
          }
        })
        .catch((e: unknown) => {
          if (controller.signal.aborted) return;
          setAntennaBad(antennaSrc);
          say(e);
        });
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
    // `antenna` is read for its src only; a registration it answers must
    // not re-run this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subject, antennaSrc, answered, heldNow]);

  // Compile errors when there are any (the solve then has the same ones),
  // else the solve's: one block's or the whole design's.
  const errorList: BlockErr[] = useMemo(() => {
    const r = render?.errors ?? [];
    return r.length ? r : (solve?.errors ?? []);
  }, [render, solve]);
  const errors = useMemo(() => {
    const m = new Map<string, string[]>();
    for (const e of errorList) m.set(e.block_id, [...(m.get(e.block_id) ?? []), e.message]);
    return m;
  }, [errorList]);

  const spans = shown?.spans ?? {};
  const lit = selected ? spans[selected] : undefined;
  useEffect(() => {
    if (!lit || !codeRef.current) return;
    const el = codeRef.current.children[lit[0]] as HTMLElement | undefined;
    el?.scrollIntoView?.({ block: "nearest" });
  }, [lit]);


  const handNotice = handEdited && (
    <div className="blocks-handedited" role="alert">
      <div>{handEdited.message}</div>
      <button
        onClick={() =>
          // As saved, and as a copy: the hand-edited file is the user's
          // Python now, and Save never writes over it.
          open(handEdited.program, null, true)
        }
      >
        Open the blocks as they were saved, as a new copy
      </button>
      <button onClick={() => setHandEdited(null)}>Keep it as Python</button>
    </div>
  );

  if (!program) {
    return (
      <div className="station-fill">
        {handNotice}
        {failure ? (
          <div className="station-error" role="alert">
            {failure}
          </div>
        ) : (
          !handNotice && <div className="station-empty">Opening the design…</div>
        )}
      </div>
    );
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "z") return;
    e.preventDefault();
    if (e.shiftKey) redo();
    else undo();
  };
  const editorProps = { program, onChange: change, selected, onSelect: setSelected, errors };
  const chain: StationChain = programChain(program) ?? { version: CHAIN_VERSION, rig: "rig", items: [] };
  // A rail edit is a program edit: one more step of the undo history.
  const onRailChain = (c: StationChain) => change(withChain(program, c));
  const stationPane = (
    <div className="blocks-station-pane">
      {antennaBad === antennaSrc && (
        <div className="station-meta blocks-stale" role="status">
          {antenna
            ? "The program has errors (on their blocks); the station is on the last antenna that compiled."
            : "The station needs a program that compiles; its errors are on their blocks."}
        </div>
      )}
      {antenna ? (
        <StationPanel
          station={{
            geometry: antenna.key,
            // The session's request on the program's antenna. A measurement
            // plane is the session design's own, and the antenna has no
            // network to cut.
            buildRequest: () => {
              const req: Record<string, unknown> = { ...(buildRequest ? buildRequest() : {}) };
              delete req.plane;
              return { ...req, geometry: antenna.key, _blocks: antenna.program } as unknown as SolveRequest;
            },
            program: {
              chain,
              onChain: onRailChain,
              selected: chainItemOf(selected),
              onSelect: (i) => setSelected(i === null ? null : chainItemKey(i)),
            },
          }}
          size={0}
          fill
        />
      ) : (
        antennaBad !== antennaSrc && <div className="station-empty">Opening the station…</div>
      )}
    </div>
  );
  const stationErrors = [...errors].filter(([k]) => k.startsWith("/station"));
  // The design's own errors (block_id "/": a refusal from the pipeline after
  // the blocks, or the design's fields) sit on the design header.
  const python = shown?.python ?? null;
  const stale = !!render && render.python === null;
  const outline = (
    <div className="blocks-editor-area outline">
      <OutlineEditor {...editorProps} />
    </div>
  );
  const traceBad = traceAnswer !== null && traceAnswer.key === key && (traceAnswer.errors || !!traceAnswer.failure);
  const authoring = (
    <AuthoringView
      trace={traced}
      stale={traceBad && traced !== null}
      busy={traceAnswer === null || traceAnswer.key !== key}
      failure={traceAnswer?.key === key ? traceAnswer.failure : null}
      selected={selected}
      onSelect={setSelected}
      camera={kept?.camera}
      onCamera={onCamera}
    />
  );
  const pythonPane = (
    <section className="station-pane">
      <h3>Python (read-only, live)</h3>
      {python ? (
        <pre
          className={`station-code${stale ? " blocks-stale" : ""}`}
          aria-label="Generated Python"
          title={stale ? "The program has errors (on their blocks); this is the last code that rendered." : undefined}
          ref={codeRef}
        >
          {python.split("\n").map((ln, i) => (
            <div
              key={i}
              className={lit && lit[0] <= i && i <= lit[1] ? "lit" : undefined}
              onClick={() => setSelected(keyAtLine(spans, i))}
            >
              {ln || " "}
            </div>
          ))}
        </pre>
      ) : (
        <div className="station-empty">
          {render ? "The program has errors; they are on their blocks." : "Rendering…"}
        </div>
      )}
    </section>
  );
  // The panes are behind: the program on screen has errors, and they show
  // the last one that compiled.
  const behind = follow && handed !== null && answered === key && handed !== key && errorList.length > 0;

  return (
    <div
      className={`station-fill blocks-fill${busy ? " station-busy" : ""}`}
      role="region"
      aria-label="Block design"
      aria-busy={key === null || answered !== key}
      onKeyDown={onKeyDown}
    >
      <div className="station-head">
        <div className="station-tabs" role="tablist" aria-label="Editor">
          <button onClick={undo} disabled={!hist!.past.length} title="Undo (Ctrl+Z)">
            Undo
          </button>
          <button onClick={redo} disabled={!hist!.future.length} title="Redo (Ctrl+Shift+Z)">
            Redo
          </button>
        </div>
        {onFocus && (
          <button
            className="blocks-focus-toggle"
            aria-pressed={focus}
            onClick={() => onFocus(!focus)}
            title={focus ? "Show the controls and the view thumbnails again" : "Hide the controls and the view thumbnails, for room"}
          >
            {focus ? "Show controls" : "Focus"}
          </button>
        )}
      </div>

      <DesignBar
        program={program}
        file={doc.file}
        dirty={dirty}
        saved={saved}
        onNew={() =>
          open(emptyProgram(freeName("Untitled", saved.map((d) => d.name ?? ""))), null, true)
        }
        onOpenTemplate={openTemplate}
        onOpenSaved={openSaved}
        onSave={save}
        canSave={caps.save}
        python={render && !render.errors.length ? render.python : null}
        onShare={() => blocksLink(program, window.location.href, caps.maxProgramBytes ?? undefined)}
      />
      {handNotice}
      <StationRow program={program} onChange={change} errors={stationErrors} />
      <div className="station-meta">Z is solved in free space at the station's driver.</div>
      {heldNow && follow && handed !== null && handed !== key && (
        <div className="station-meta blocks-stale blocks-behind" role="status">
          The other views show the last version that solved; Solve updates them.
        </div>
      )}
      {behind && (
        <div className="station-meta blocks-stale blocks-behind" role="status">
          The other views show the last version that compiled; this one has errors.
        </div>
      )}
      {failure && (
        <div className="station-error" role="alert">
          {failure}
        </div>
      )}
      <div className="station-meta blocks-solve" role="status" aria-label="At the driver">
        <span className="blocks-solve-label">At the driver</span>{" "}
        {solve && !solve.errors.length && solve.z_re !== undefined ? (
          <>
            Z {fmtZ({ z_re: solve.z_re, z_im: solve.z_im ?? null, swr: null })} · SWR {fmtSwr(solve.swr ?? null)}{" "}
            against {solve.z_ref} Ω · {solve.freq_mhz} MHz · {solve.wires} wires · {solve.ms} ms
          </>
        ) : solve ? (
          "not solved: see the errors."
        ) : heldNow ? (
          <>
            not solved yet: {held!.segments} segments, over the {autoCap} this server solves on every edit.{" "}
            <button className="blocks-solve-button" onClick={solveHeld}>
              Solve
            </button>
          </>
        ) : (
          "solving…"
        )}
      </div>

      {/* Both panes stay mounted, so the 3-D view keeps its camera and picks
          across the switch. */}
      <div className="blocks-work">
        {outline}
        <div className="blocks-work-side">
          <div className="blocks-side-switches">
            <div className="station-tabs blocks-side-switch" role="tablist" aria-label="Antenna or station">
              <button role="tab" className={subject === "antenna" ? "active" : undefined} aria-selected={subject === "antenna"} onClick={() => setSubject("antenna")}>
                Antenna
              </button>
              <button role="tab" className={subject === "station" ? "active" : undefined} aria-selected={subject === "station"} onClick={() => setSubject("station")}>
                Station
              </button>
            </div>
            <div className="station-tabs blocks-side-switch" role="tablist" aria-label="Drawing or code">
              <button role="tab" className={sidePane === "3d" ? "active" : undefined} aria-selected={sidePane === "3d"} onClick={() => setSidePane("3d")}>
                {subject === "station" ? "Rail" : "3-D"}
              </button>
              <button role="tab" className={sidePane === "python" ? "active" : undefined} aria-selected={sidePane === "python"} onClick={() => setSidePane("python")}>
                Python
              </button>
            </div>
          </div>
          <div className="blocks-side-pane" hidden={sidePane !== "3d" || subject !== "antenna"}>
            {authoring}
          </div>
          {/* Mounted while Station is chosen: its rails (A/B, the gallery)
              last across the Rail / Python switch, and nothing solves the
              station while the antenna is on screen. */}
          {subject === "station" && (
            <div className="blocks-side-pane" hidden={sidePane !== "3d"}>
              {stationPane}
            </div>
          )}
          <div className="blocks-side-pane" hidden={sidePane !== "python"}>
            {pythonPane}
          </div>
        </div>
      </div>

    </div>
  );
}

/** The station, minimal: the rig, and one driver on a named wire. The rail's
 *  look, none of its machinery. */
function StationRow({
  program,
  onChange,
  errors,
}: {
  program: Program;
  onChange: (p: Program) => void;
  errors: [string, string[]][];
}) {
  const station = program.station ?? MINIMAL_STATION;
  const names = wireNames(program);
  return (
    <div className="station-rail blocks-station" aria-label="Station">
      <span className="station-end">RIG</span>
      {station.drivers.map((d, i) => {
        const options = names.includes(d.wire) ? names : [d.wire, ...names];
        return (
          <span key={i} className="station-chip">
            <span className="station-chip-body blocks-driver">
              driver
              <small>
                at the centre of{" "}
                <select
                  aria-label={`driver ${i} wire`}
                  value={d.wire}
                  onChange={(e) =>
                    onChange({
                      ...program,
                      station: {
                        ...station,
                        drivers: station.drivers.map((x, k) => (k === i ? { ...x, wire: e.target.value } : x)),
                      },
                    })
                  }
                >
                  {options.map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </small>
            </span>
          </span>
        );
      })}
      <span className="station-end">ANTENNA · {program.name}</span>
      {errors.map(([k, ms]) =>
        ms.map((m) => (
          <div key={k + m} className="station-error blocks-station-error" role="alert">
            {m}
          </div>
        )),
      )}
    </div>
  );
}
