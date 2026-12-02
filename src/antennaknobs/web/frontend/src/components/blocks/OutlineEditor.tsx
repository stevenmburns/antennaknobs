import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from "react";
import {
  adjustAfterRemoval,
  blockFields,
  blockFromFields,
  blockKey,
  getAt,
  insertAt,
  moveTo,
  newBlock,
  normalizeParam,
  paramText,
  PALETTE_KINDS,
  removeAt,
  replaceAt,
  SPEC,
  walk,
  type Block,
  type FieldSpec,
  type Param,
  type Program,
} from "../../lib/blocks";

// The outline editor (Steve, 2026-11-28, Q1): our own React editor for a
// block program. A block is a card; a block with a body holds its children
// indented beneath it, the C shape drawn as a left rule. It edits the v1 JSON
// in place: every field goes through lib/blocks' blockFields/blockFromFields.
//
// Drag a card by its grip onto a gap, or a palette button onto a gap; or use
// the keyboard on a focused card: ↑/↓ select, Alt+↑/↓ move, Alt+→ into the
// block above, Alt+← out of its parent, Delete removes. Undo is the panel's.

export type EditorProps = {
  program: Program;
  onChange: (p: Program) => void;
  selected: string | null;
  onSelect: (key: string | null) => void;
  errors: Map<string, string[]>;
};

const DRAG_MIME = "application/x-ak-block";
type Drag = { from: number[] } | { kind: string };

/** A text input that keeps what is being typed (so "0." stays "0." while
 *  the program holds 0) and takes the program's text when not focused. */
function FieldInput({
  value,
  onCommit,
  label,
  wide,
  placeholder,
}: {
  value: string;
  onCommit: (t: string) => void;
  label: string;
  wide?: boolean;
  placeholder?: string | undefined;
}) {
  const [text, setText] = useState(value);
  const focused = useRef(false);
  useEffect(() => {
    if (!focused.current) setText(value);
  }, [value]);
  return (
    <input
      className={`outline-input${wide ? " wide" : ""}`}
      aria-label={label}
      placeholder={placeholder}
      value={text}
      size={Math.max(3, Math.min(wide ? 40 : 18, text.length + 1))}
      spellCheck={false}
      onFocus={() => (focused.current = true)}
      onBlur={() => {
        focused.current = false;
        setText(value);
      }}
      onChange={(e) => {
        setText(e.target.value);
        onCommit(e.target.value);
      }}
      onKeyDown={(e) => e.stopPropagation()}
    />
  );
}

function Field({
  spec,
  value,
  onCommit,
  blockLabel,
}: {
  spec: FieldSpec;
  value: string;
  onCommit: (t: string) => void;
  blockLabel: string;
}) {
  const label = `${blockLabel} ${spec.key}`;
  return (
    <label className="outline-field">
      {spec.label && <span className="outline-field-label">{spec.label}</span>}
      {spec.kind === "choice" ? (
        <select aria-label={label} value={value} onChange={(e) => onCommit(e.target.value)}>
          {spec.choices!.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      ) : (
        <FieldInput
          value={value}
          onCommit={onCommit}
          label={label}
          wide={spec.kind === "pointList" || spec.kind === "pointRef"}
          placeholder={spec.kind === "planeList" ? spec.choices!.join(" / ") : undefined}
        />
      )}
    </label>
  );
}

export function OutlineEditor({ program, onChange, selected, onSelect: select, errors }: EditorProps) {
  const [dropAt, setDropAt] = useState<string | null>(null);
  // A gap the user clicked: the palette's next block goes there (the way to
  // put a block first, or anywhere, without a drag). Selecting a block ends it.
  const [gapAt, setGapAt] = useState<number[] | null>(null);
  const onSelect = (key: string | null) => {
    setGapAt(null);
    select(key);
  };
  // A drag in progress: the fields in a card's row stop taking the pointer,
  // so a drop over one lands on the row. A text field otherwise takes the
  // drag itself and refuses a block (Steve, 2026-11-29: drops did nothing).
  const [dragging, setDragging] = useState(false);
  // Set after dragstart returns, not inside it: Chrome cancels a drag whose
  // source restyles during dragstart (measured: dragend at once, no drop).
  // A drag that ended before the timer fired cancels it (`drags`).
  const drags = useRef(0);
  const markDragging = () => {
    const n = drags.current;
    setTimeout(() => {
      if (drags.current === n) setDragging(true);
    }, 0);
  };
  useEffect(() => {
    const done = () => {
      drags.current++;
      setDragging(false);
    };
    document.addEventListener("dragend", done);
    document.addEventListener("drop", done);
    return () => {
      document.removeEventListener("dragend", done);
      document.removeEventListener("drop", done);
    };
  }, []);
  const root = useRef<HTMLDivElement>(null);
  // Keyboard selection follows focus: when ↑/↓ moves the selection from a
  // focused card, focus the newly selected card's head.
  useEffect(() => {
    const active = document.activeElement;
    if (!root.current || !active?.classList.contains("outline-head")) return;
    if (!root.current.contains(active)) return;
    const head = root.current.querySelector<HTMLElement>(
      `[data-key="${CSS.escape(selected ?? "")}"] > .outline-head`,
    );
    if (head && head !== active) head.focus();
  }, [selected]);
  const body = program.body;
  const setBody = (b: Block[]) => onChange({ ...program, body: b });

  // Every block's key and path, in reading order, for ↑/↓ and the palette.
  const order: { key: string; path: number[] }[] = [];
  walk(body, (b, pointer, path) => order.push({ key: blockKey(b, pointer), path }));
  const pathOf = (key: string | null) => order.find((o) => o.key === key)?.path ?? null;

  /** Where the palette puts a new block: at a clicked gap, inside a selected
   *  block with a body, after any other selected block, else at the end. */
  const insertionPoint = (): number[] => {
    if (gapAt) return gapAt;
    const p = pathOf(selected);
    if (!p) return [body.length];
    const b = getAt(body, p)!;
    if (SPEC[b.block]?.body) return [...p, (b.body ?? []).length];
    return [...p.slice(0, -1), p[p.length - 1] + 1];
  };

  const add = (kind: string, at = insertionPoint()) => {
    const nb = newBlock(kind);
    setBody(insertAt(body, at, nb));
    // The next palette click goes after this one.
    if (gapAt) setGapAt([...at.slice(0, -1), at[at.length - 1] + 1]);
  };

  const onDrop = (e: DragEvent, at: number[]) => {
    e.preventDefault();
    setDropAt(null);
    let d: Drag;
    try {
      d = JSON.parse(e.dataTransfer.getData(DRAG_MIME)) as Drag;
    } catch {
      return;
    }
    if ("kind" in d) return add(d.kind, at);
    const to = adjustAfterRemoval(d.from, at);
    if (to) setBody(moveTo(body, d.from, to));
  };

  /** Which half of a card's row the pointer is over, for a drop. */
  const dropHalf = (e: DragEvent): "before" | "after" => {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    return e.clientY < r.top + r.height / 2 ? "before" : "after";
  };

  const gap = (at: number[]) => {
    const id = at.join(".");
    const chosen = gapAt?.join(".") === id;
    return (
      <div
        key={`gap-${id}`}
        className={`outline-gap${dropAt === id ? " over" : ""}${chosen ? " chosen" : ""}`}
        role="button"
        aria-label={`Insert here (${id})`}
        aria-pressed={chosen}
        title="Click, then pick a block in the palette: it goes here"
        onClick={() => {
          select(null);
          setGapAt(chosen ? null : at);
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDropAt(id);
        }}
        onDragLeave={() => setDropAt((x) => (x === id ? null : x))}
        onDrop={(e) => onDrop(e, at)}
      />
    );
  };

  const onKey = (e: KeyboardEvent, path: number[]) => {
    const i = order.findIndex((o) => o.path.join() === path.join());
    const last = path[path.length - 1];
    const parent = path.slice(0, -1);
    const siblings = parent.length ? (getAt(body, parent)!.body ?? []) : body;
    if (!e.altKey && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      const o = order[i + (e.key === "ArrowDown" ? 1 : -1)];
      if (o) onSelect(o.key);
      return;
    }
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      setBody(removeAt(body, path));
      onSelect(null);
      return;
    }
    if (!e.altKey) return;
    let to: number[] | null = null;
    if (e.key === "ArrowUp" && last > 0) to = [...parent, last - 1];
    if (e.key === "ArrowDown" && last < siblings.length - 1) to = [...parent, last + 1];
    if (e.key === "ArrowRight" && last > 0) {
      const above = siblings[last - 1];
      if (SPEC[above.block]?.body) to = [...parent, last - 1, (above.body ?? []).length];
    }
    if (e.key === "ArrowLeft" && parent.length) to = [...parent.slice(0, -1), parent[parent.length - 1] + 1];
    if (!to) return;
    e.preventDefault();
    const adj = adjustAfterRemoval(path, to);
    if (adj) setBody(moveTo(body, path, adj));
  };

  const card = (b: Block, pointer: string, path: number[]) => {
    const key = blockKey(b, pointer);
    const spec = SPEC[b.block];
    const { fields, hidden } = blockFields(b);
    const errs = errors.get(key) ?? [];
    const set = (k: string, t: string) =>
      setBody(replaceAt(body, path, blockFromFields(b.block, { ...fields, [k]: t }, hidden, b.body)));
    const shown = (spec?.fields ?? []).filter(
      (fs) =>
        b.block !== "repeat" ||
        !fs.key.startsWith("each_") ||
        (fields.each === "move" ? fs.key.startsWith("each_by") : fields.each === "rotate" && !fs.key.startsWith("each_by")),
    );
    return (
      <div
        key={key}
        className={`outline-block group-${(spec?.group ?? "x").toLowerCase()}${key === selected ? " selected" : ""}${errs.length ? " has-error" : ""}`}
        data-key={key}
      >
        <div
          className="outline-head"
          tabIndex={0}
          role="treeitem"
          aria-selected={key === selected}
          aria-label={`${spec?.label ?? b.block} block`}
          onClick={() => onSelect(key)}
          onFocus={() => onSelect(key)}
          onKeyDown={(e) => onKey(e, path)}
          // The card's own row is a drop target as well as the gaps: its top
          // half puts the block before this one, its bottom half after it.
          // A 6 px gap alone was too small to hit.
          onDragOver={(e) => {
            e.preventDefault();
            setDropAt(`${path.join(".")}:${dropHalf(e)}`);
          }}
          onDragLeave={() => setDropAt((x) => (x?.startsWith(`${path.join(".")}:`) ? null : x))}
          onDrop={(e) => onDrop(e, dropHalf(e) === "before" ? path : [...path.slice(0, -1), path[path.length - 1] + 1])}
          data-drop={dropAt?.startsWith(`${path.join(".")}:`) ? dropAt.split(":")[1] : undefined}
        >
          <span
            className="outline-grip"
            draggable
            title="Drag to move"
            onDragStart={(e) => {
              e.dataTransfer.setData(DRAG_MIME, JSON.stringify({ from: path } satisfies Drag));
              e.dataTransfer.effectAllowed = "move";
              markDragging();
            }}
          >
            ⠿
          </span>
          <span className="outline-kind" title={spec?.hint}>
            {spec?.label ?? b.block}
          </span>
          {shown.map((fs) => (
            <Field
              key={fs.key}
              spec={fs}
              value={fields[fs.key] ?? ""}
              onCommit={(t) => set(fs.key, t)}
              blockLabel={spec?.label ?? b.block}
            />
          ))}
          <button
            className="outline-x"
            aria-label={`Remove ${spec?.label ?? b.block}`}
            onClick={(e) => {
              e.stopPropagation();
              setBody(removeAt(body, path));
            }}
          >
            ×
          </button>
        </div>
        {errs.map((m) => (
          <div key={m} className="outline-error" role="alert">
            {m}
          </div>
        ))}
        {spec?.body && (
          <div className="outline-body">
            {(b.body ?? []).map((c, i) => [
              gap([...path, i]),
              card(c, `${pointer}/body/${i}`, [...path, i]),
            ])}
            {gap([...path, (b.body ?? []).length])}
          </div>
        )}
      </div>
    );
  };

  return (
    // data-own-arrows: the arrow keys here select and move blocks, so the
    // session's ↑/↓ view cycling leaves them alone.
    <div className={`outline-editor${dragging ? " dragging" : ""}`} ref={root} data-own-arrows="">
      <div className="outline-palette" aria-label="Palette">
        {PALETTE_KINDS.map((k) => (
          <button
            key={k}
            draggable
            className={`group-${SPEC[k].group.toLowerCase()}`}
            title={SPEC[k].hint}
            onDragStart={(e) => {
              e.dataTransfer.setData(DRAG_MIME, JSON.stringify({ kind: k } satisfies Drag));
              markDragging();
            }}
            onClick={() => add(k)}
          >
            {SPEC[k].label}
          </button>
        ))}
      </div>
      <DesignHeader program={program} onChange={onChange} errors={errors} />
      <div className="outline-tree" role="tree" aria-label="Blocks">
        {body.map((b, i) => [gap([i]), card(b, `/body/${i}`, [i])])}
        {gap([body.length])}
      </div>
    </div>
  );
}

// One list for a param's kind: its unit for a real param, or "integer" (a
// whole-number knob, unitless).
const PARAM_KINDS: readonly { value: string; label: string }[] = [
  { value: "", label: "unitless" },
  { value: "m", label: "m" },
  { value: "λ", label: "λ" },
  { value: "°", label: "°" },
  { value: "integer", label: "integer" },
];

function paramKind(p: Param): string {
  return p.type === "integer" ? "integer" : (p.unit ?? "");
}

function withKind(p: Param, kind: string): Param {
  if (kind === "integer") return { ...p, type: "integer", unit: "" };
  const out: Param = { ...p, unit: kind };
  delete out.type;
  return out;
}

function DesignHeader({
  program,
  onChange,
  errors,
}: {
  program: Program;
  onChange: (p: Program) => void;
  errors: Map<string, string[]>;
}) {
  const params = program.params ?? [];
  const setParam = (i: number, p: Param) =>
    onChange({ ...program, params: params.map((q, k) => (k === i ? normalizeParam(p) : q)) });
  const designErrs = errors.get(program.id ?? "/") ?? [];
  return (
    <div className={`outline-design${designErrs.length ? " has-error" : ""}`}>
      <div className="outline-head">
        <span className="outline-kind">design</span>
        <label className="outline-field">
          <FieldInput value={program.name} label="design name" wide onCommit={(t) => onChange({ ...program, name: t })} />
        </label>
        <label className="outline-field">
          <span className="outline-field-label">at</span>
          <FieldInput
            value={String(program.freq_mhz)}
            label="design frequency"
            onCommit={(t) => onChange({ ...program, freq_mhz: Number.isFinite(Number(t)) && t.trim() ? Number(t) : t })}
          />
          <span className="outline-field-label">MHz</span>
        </label>
      </div>
      {designErrs.map((m) => (
        <div key={m} className="outline-error" role="alert">
          {m}
        </div>
      ))}
      <div className="outline-params">
        {params.map((p, i) => {
          const errs = errors.get(p.id ?? `/params/${i}`) ?? [];
          const int = p.type === "integer";
          return (
            <div key={i} className={`outline-param${errs.length ? " has-error" : ""}`}>
              <span className="outline-kind">param</span>
              <FieldInput value={p.name} label={`param ${i} name`} onCommit={(t) => setParam(i, { ...p, name: t })} />
              <span className="outline-field-label">=</span>
              <FieldInput value={paramText(p.value, int)} label={`param ${p.name} value`} onCommit={(t) => setParam(i, { ...p, value: t })} />
              <select aria-label={`param ${p.name} kind`} value={paramKind(p)} onChange={(e) => setParam(i, withKind(p, e.target.value))}>
                {PARAM_KINDS.map((k) => (
                  <option key={k.value} value={k.value}>
                    {k.label}
                  </option>
                ))}
              </select>
              <span className="outline-field-label">from</span>
              <FieldInput value={p.min === undefined ? "" : paramText(p.min, int)} label={`param ${p.name} min`} onCommit={(t) => setParam(i, { ...p, min: t })} />
              <span className="outline-field-label">to</span>
              <FieldInput value={p.max === undefined ? "" : paramText(p.max, int)} label={`param ${p.name} max`} onCommit={(t) => setParam(i, { ...p, max: t })} />
              <button
                className="outline-x"
                aria-label={`Remove param ${p.name}`}
                onClick={() => onChange({ ...program, params: params.filter((_q, k) => k !== i) })}
              >
                ×
              </button>
              {errs.map((m) => (
                <div key={m} className="outline-error" role="alert">
                  {m}
                </div>
              ))}
            </div>
          );
        })}
        <button
          className="outline-add-param"
          onClick={() =>
            onChange({ ...program, params: [...params, { name: `k${params.length + 1}`, value: 1, unit: "" }] })
          }
        >
          + param
        </button>
      </div>
    </div>
  );
}
