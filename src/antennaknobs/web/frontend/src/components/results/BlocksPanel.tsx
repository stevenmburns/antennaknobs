import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BlocksRequestError,
  canonical,
  fetchTemplate,
  keyAtLine,
  MINIMAL_STATION,
  normalizeProgram,
  renderProgram,
  solveProgram,
  wireNames,
  type BlockErr,
  type Program,
  type RenderResponse,
  type SolveResponse,
} from "../../lib/blocks";
import { fmtSwr, fmtZ } from "../../lib/stationRail";
import { DesignBar } from "../blocks/DesignBar";
import { OutlineEditor } from "../blocks/OutlineEditor";

// The "Design with blocks" view (prototype, blocks-ui-proto; Steve 2026-11-27:
// prototype both editors on the dipole, then decide). One program, v1 JSON,
// held here; a toggle swaps the editor that shows it, so both are compared on
// identical content. Every edit is checked, rendered as Python and solved on
// the server (/blocks), debounced. Errors sit on the block the server names.

const BlocklyEditor = lazy(() =>
  import("../blocks/BlocklyEditor").then((m) => ({ default: m.BlocklyEditor })),
);

const DEBOUNCE_MS = 300;
const HISTORY = 100;
type EditorKind = "outline" | "blockly";

export function BlocksPanel({ size, fill, live }: { size: number; fill: boolean; live: boolean }) {
  if (!live) {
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
  const body = <BlocksView />;
  return fill ? body : (
    <div className="station-box" style={{ width: size, height: size }}>
      {body}
    </div>
  );
}

type History = { past: Program[]; now: Program; future: Program[] };

export function BlocksView({ initial }: { initial?: Program }) {
  const [hist, setHist] = useState<History | null>(
    initial ? { past: [], now: normalizeProgram(initial), future: [] } : null,
  );
  const [editor, setEditor] = useState<EditorKind>("outline");
  const [selected, setSelected] = useState<string | null>(null);
  const [render, setRender] = useState<RenderResponse | null>(null);
  // The last Python that rendered, with its spans: shown (marked stale)
  // while the program has errors, so the code pane does not vanish mid-edit.
  const [shown, setShown] = useState<{ python: string; spans: RenderResponse["spans"] } | null>(null);
  const [solve, setSolve] = useState<SolveResponse | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const codeRef = useRef<HTMLPreElement>(null);

  useEffect(() => {
    if (initial) return;
    fetchTemplate("dipole")
      .then((p) => setHist({ past: [], now: normalizeProgram(p), future: [] }))
      .catch((e: unknown) =>
        setFailure(
          e instanceof BlocksRequestError && e.status === 404
            ? "Design with blocks runs on a local install of antennaknobs."
            : e instanceof Error
              ? e.message
              : String(e),
        ),
      );
  }, [initial]);

  const program = hist?.now ?? null;

  // Another design replaces this one, with a fresh undo history.
  const open = useCallback((p: Program) => {
    setHist({ past: [], now: normalizeProgram(p), future: [] });
    setSelected(null);
  }, []);
  const openTemplate = useCallback(
    (name: string) => {
      fetchTemplate(name)
        .then(open)
        .catch((e: unknown) => setFailure(e instanceof Error ? e.message : String(e)));
    },
    [open],
  );
  const key = program ? canonical(program) : null;

  const change = useCallback((p: Program) => {
    setHist((h) => {
      if (!h || canonical(h.now) === canonical(p)) return h;
      return { past: [...h.past, h.now].slice(-HISTORY), now: p, future: [] };
    });
  }, []);
  const undo = () =>
    setHist((h) =>
      h && h.past.length
        ? { past: h.past.slice(0, -1), now: h.past[h.past.length - 1], future: [h.now, ...h.future] }
        : h,
    );
  const redo = () =>
    setHist((h) =>
      h && h.future.length
        ? { past: [...h.past, h.now], now: h.future[0], future: h.future.slice(1) }
        : h,
    );

  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    const t = setTimeout(() => {
      const p = JSON.parse(key) as Program;
      setBusy(true);
      Promise.all([renderProgram(p, controller.signal), solveProgram(p, controller.signal)])
        .then(([r, s]) => {
          if (controller.signal.aborted) return;
          setRender(r);
          if (r.python) setShown({ python: r.python, spans: r.spans });
          setSolve(s);
          setFailure(null);
        })
        .catch((e: unknown) => {
          if (controller.signal.aborted) return;
          setFailure(e instanceof Error ? e.message : String(e));
        })
        .finally(() => {
          if (!controller.signal.aborted) setBusy(false);
        });
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
  }, [key]);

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

  if (!program) {
    return (
      <div className="station-fill">
        {failure ? (
          <div className="station-error" role="alert">
            {failure}
          </div>
        ) : (
          <div className="station-empty">Opening the dipole…</div>
        )}
      </div>
    );
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (editor !== "outline" || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "z") return;
    e.preventDefault();
    if (e.shiftKey) redo();
    else undo();
  };
  const editorProps = { program, onChange: change, selected, onSelect: setSelected, errors };
  const stationErrors = [...errors].filter(([k]) => k.startsWith("/station"));
  const elsewhere = errorList.filter((e) => e.block_id === "/");
  const python = shown?.python ?? null;
  const stale = !!render && render.python === null;

  return (
    <div className={`station-fill blocks-fill${busy ? " station-busy" : ""}`} onKeyDown={onKeyDown}>
      <div className="station-head">
        <div className="station-tabs" role="tablist" aria-label="Editor">
          {(["outline", "blockly"] as const).map((k) => (
            <button
              key={k}
              role="tab"
              aria-selected={editor === k}
              className={editor === k ? "active" : undefined}
              onClick={() => setEditor(k)}
            >
              {k === "outline" ? "Outline" : "Blockly"}
            </button>
          ))}
          <button onClick={undo} disabled={!hist!.past.length} title="Undo (Ctrl+Z)">
            Undo
          </button>
          <button onClick={redo} disabled={!hist!.future.length} title="Redo (Ctrl+Shift+Z)">
            Redo
          </button>
        </div>
        <div className="station-meta">
          Prototype · {editor === "outline" ? "our outline editor" : "Blockly 13.4, themed"} · the same v1
          program either way
        </div>
      </div>

      <DesignBar program={program} onOpen={open} onOpenTemplate={openTemplate} onChange={change} />
      <StationRow program={program} onChange={change} errors={stationErrors} />
      <div className="station-meta">
        Z is solved in free space at the station's driver. Richer feeds (apex, end, …) come
        later from the Station view's rail.
      </div>
      {failure && (
        <div className="station-error" role="alert">
          {failure}
        </div>
      )}
      {elsewhere.map((e) => (
        <div key={e.message} className="station-error" role="alert">
          {e.message}
        </div>
      ))}

      <div className={`blocks-editor-area ${editor}`}>
        {editor === "outline" ? (
          <OutlineEditor {...editorProps} />
        ) : (
          <Suspense fallback={<div className="station-empty">Loading Blockly…</div>}>
            <BlocklyEditor {...editorProps} />
          </Suspense>
        )}
      </div>

      <div className="station-panes">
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
        <section className="station-pane">
          <h3>At the driver</h3>
          {solve && !solve.errors.length && solve.z_re !== undefined ? (
            <table className="station-probes" aria-label="Solve">
              <tbody>
                <tr>
                  <th>Z</th>
                  <td>{fmtZ({ z_re: solve.z_re, z_im: solve.z_im ?? null, swr: null })}</td>
                </tr>
                <tr>
                  <th>SWR</th>
                  <td>
                    {fmtSwr(solve.swr ?? null)} against {solve.z_ref} Ω
                  </td>
                </tr>
                <tr>
                  <th>at</th>
                  <td>
                    {solve.freq_mhz} MHz · {solve.wires} wires · {solve.ms} ms
                  </td>
                </tr>
              </tbody>
            </table>
          ) : (
            <div className="station-empty">{solve ? "Not solved: see the errors." : "Solving…"}</div>
          )}
          <PickerPlacement name={program.name} />
        </section>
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

/** Where a saved block design would sit: its own group in the design
 *  picker (Steve, 2026-11-27). The prototype does not save. */
function PickerPlacement({ name }: { name: string }) {
  return (
    <div className="blocks-picker" aria-label="Where saved block designs go">
      <h3>In the design picker (not saved yet)</h3>
      <ul className="combobox-list blocks-picker-list">
        <li className="combobox-group">
          <div className="combobox-group-label">My block designs</div>
          <ul>
            <li className="combobox-option is-selected">{name}</li>
          </ul>
        </li>
        <li className="combobox-group">
          <div className="combobox-group-label">Dipoles</div>
          <ul>
            <li className="combobox-option">…the catalog, as today</li>
          </ul>
        </li>
      </ul>
    </div>
  );
}
