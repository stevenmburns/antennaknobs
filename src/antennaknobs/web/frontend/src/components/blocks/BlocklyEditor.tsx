import { useEffect, useRef, useState } from "react";
import type * as BlocklyNS from "blockly/core";
import { canonical } from "../../lib/blocks";
import {
  defineBlocks,
  GROUP_STYLE,
  loadProgram,
  readProgram,
  toolbox,
  type Blockly,
  type ReadBack,
} from "./blocklyConvert";
import type { EditorProps } from "./OutlineEditor";

// The Blockly editor (prototype, blocks-ui-proto). Blockly is loaded on first
// open (a dynamic import, its own chunk) and themed from the page's tokens.
// It holds the same v1 program as the outline editor: every workspace change
// is read back into v1 JSON (blocklyConvert.readProgram), and a program that
// arrives from outside (undo, the station row, the other editor) is loaded
// into the workspace unless it is the one this editor just wrote.

let loading: Promise<Blockly> | null = null;
function loadBlockly(): Promise<Blockly> {
  loading ??= Promise.all([import("blockly/core"), import("blockly/msg/en")]).then(
    ([B, En]) => {
      B.setLocale(En as unknown as Record<string, string>);
      defineBlocks(B);
      return B;
    },
  );
  return loading;
}

function token(name: string, fallback: string): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** A Blockly theme from the page's CSS tokens, read when the editor opens
 *  (so it follows light and dark as the page is when it opens). */
function theme(B: Blockly): BlocklyNS.Theme {
  const hue: Record<string, string> = {
    ak_design_blocks: token("--fg", "#152439"),
    [GROUP_STYLE.Parameters]: "#5b7fb8",
    [GROUP_STYLE.Points]: "#7855cd",
    [GROUP_STYLE.Wires]: token("--accent", "#2f5fb0"),
    [GROUP_STYLE.Transforms]: token("--hot", "#cf7a22"),
    [GROUP_STYLE.Repeat]: "#3c8f6a",
    [GROUP_STYLE.Material]: "#7d6a55",
  };
  const blockStyles: Record<string, BlocklyNS.Theme.BlockStyle> = {};
  const categoryStyles: Record<string, BlocklyNS.Theme.CategoryStyle> = {};
  for (const [k, c] of Object.entries(hue)) {
    blockStyles[k] = { colourPrimary: c, colourSecondary: c, colourTertiary: c, hat: "" };
    categoryStyles[k.replace("_blocks", "_category")] = { colour: c };
  }
  return B.Theme.defineTheme(`ak-${Date.now()}`, {
    name: "ak",
    base: B.Themes.Classic,
    blockStyles,
    categoryStyles,
    componentStyles: {
      workspaceBackgroundColour: token("--stage", "#e4ecf5"),
      toolboxBackgroundColour: token("--panel", "#ffffff"),
      toolboxForegroundColour: token("--fg", "#152439"),
      flyoutBackgroundColour: token("--inset", "#e9eff6"),
      flyoutForegroundColour: token("--fg", "#152439"),
      flyoutOpacity: 0.95,
      scrollbarColour: token("--border-hover", "#a3b4c9"),
      insertionMarkerColour: token("--accent", "#2f5fb0"),
      insertionMarkerOpacity: 0.4,
    },
    fontStyle: { family: token("--font-sans", "sans-serif"), size: 11 },
  });
}

export function BlocklyEditor({ program, onChange, selected, onSelect, errors }: EditorProps) {
  const host = useRef<HTMLDivElement>(null);
  const ws = useRef<BlocklyNS.WorkspaceSvg | null>(null);
  const B = useRef<Blockly | null>(null);
  const read = useRef<ReadBack | null>(null);
  const written = useRef<string | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  // The latest callbacks, for listeners registered once.
  const cb = useRef({ onChange, onSelect });
  useEffect(() => {
    cb.current = { onChange, onSelect };
  }, [onChange, onSelect]);
  const initial = useRef(program);

  useEffect(() => {
    let disposed = false;
    let ro: ResizeObserver | null = null;
    loadBlockly()
      .then((Bl) => {
        if (disposed || !host.current) return;
        B.current = Bl;
        const w = Bl.inject(host.current, {
          toolbox: toolbox(),
          theme: theme(Bl),
          renderer: "zelos",
          trashcan: true,
          sounds: false,
          zoom: { controls: true, wheel: true, startScale: 0.8 },
          move: { scrollbars: true, drag: true, wheel: false },
        });
        ws.current = w;
        loadProgram(Bl, w, initial.current);
        read.current = readProgram(w);
        written.current = read.current ? canonical(read.current.program) : null;
        w.addChangeListener((e: BlocklyNS.Events.Abstract) => {
          if (e.type === Bl.Events.SELECTED) {
            const id = (e as BlocklyNS.Events.Selected).newElementId;
            cb.current.onSelect(id ? (read.current?.keyOf.get(id) ?? null) : null);
            return;
          }
          if (e.isUiEvent) return;
          const r = readProgram(w);
          if (!r) return;
          read.current = r;
          const c = canonical(r.program);
          if (c === written.current) return;
          written.current = c;
          cb.current.onChange(r.program);
        });
        ro = new ResizeObserver(() => Bl.svgResize(w));
        ro.observe(host.current);
        setReady(true);
      })
      .catch((e: unknown) => setFailed(e instanceof Error ? e.message : String(e)));
    return () => {
      disposed = true;
      ro?.disconnect();
      ws.current?.dispose();
      ws.current = null;
    };
  }, []);

  // A program from outside: load it unless it is the one this editor wrote.
  useEffect(() => {
    const Bl = B.current;
    const w = ws.current;
    if (!ready || !Bl || !w) return;
    const c = canonical(program);
    if (c === written.current) return;
    loadProgram(Bl, w, program);
    read.current = readProgram(w);
    written.current = c;
  }, [program, ready]);

  // Errors as the blocks' warning icons.
  useEffect(() => {
    const w = ws.current;
    const r = read.current;
    if (!ready || !w || !r) return;
    for (const b of w.getAllBlocks(false)) {
      const key = r.keyOf.get(b.id);
      const msgs = key ? errors.get(key) : undefined;
      b.setWarningText(msgs && msgs.length ? msgs.join("\n") : null);
    }
  }, [errors, ready, program]);

  // The selection from outside (a click in the code pane).
  useEffect(() => {
    const Bl = B.current;
    const w = ws.current;
    const r = read.current;
    if (!ready || !Bl || !w || !r || selected === null) return;
    const id = r.blocklyIdOf.get(selected);
    const blk = id ? w.getBlockById(id) : null;
    if (!blk || Bl.common.getSelected() === blk) return;
    Bl.common.setSelected(blk);
    w.centerOnBlock(blk.id, true);
  }, [selected, ready]);

  return (
    <div className="blockly-editor">
      {!ready && !failed && <div className="station-empty">Loading Blockly…</div>}
      {failed && <div className="station-error">Blockly did not load: {failed}</div>}
      <div ref={host} className="blockly-host" />
    </div>
  );
}
