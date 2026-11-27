import { useState } from "react";
import type { Program } from "../../lib/blocks";
import {
  deleteDesign,
  emptyProgram,
  freeName,
  isSaved,
  readSaved,
  saveDesign,
  type Saved,
} from "../../lib/blockStore";

// Which design is open, and the ways to change that: a new empty canvas, a
// template, a saved design, or a copy under a new name. `onOpen` replaces the
// program (and its undo history); `onChange` renames it in place.

const TEMPLATES = [
  ["dipole", "Dipole"],
  ["invvee", "Inverted vee"],
  ["hentenna", "Hentenna"],
] as const;

export function DesignBar({
  program,
  onOpen,
  onOpenTemplate,
  onChange,
}: {
  program: Program;
  onOpen: (p: Program) => void;
  onOpenTemplate: (name: string) => void;
  onChange: (p: Program) => void;
}) {
  const [saved, setSaved] = useState<Saved>(() => readSaved());
  const [naming, setNaming] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const names = Object.keys(saved).sort((a, b) => a.localeCompare(b));
  const clean = isSaved(program, saved);

  const refresh = () => setSaved(readSaved());
  const store = (p: Program) => {
    setNote(saveDesign(p) ? null : "This browser refused to save (storage blocked or full).");
    refresh();
  };
  const pick = (v: string) => {
    if (v === "new") onOpen(emptyProgram(freeName("Untitled", saved)));
    else if (v.startsWith("t:")) onOpenTemplate(v.slice(2));
    else if (v.startsWith("s:") && saved[v.slice(2)]) onOpen(structuredClone(saved[v.slice(2)]));
  };
  const saveAs = () => {
    const name = (naming ?? "").trim();
    if (!name) return;
    if (name in saved && name !== program.name) {
      setNote(`"${name}" is already saved; pick another name.`);
      return;
    }
    const p = { ...program, name };
    onChange(p);
    store(p);
    setNaming(null);
  };

  return (
    <div className="blocks-designbar" aria-label="Design">
      <span className="blocks-designname" title={clean ? "Saved in this browser" : "Not saved"}>
        {program.name}
        {clean ? "" : " •"}
      </span>
      <select aria-label="Open a design" value="" onChange={(e) => pick(e.target.value)}>
        <option value="" disabled>
          Open…
        </option>
        <option value="new">New, empty</option>
        <optgroup label="Start from a template">
          {TEMPLATES.map(([k, label]) => (
            <option key={k} value={`t:${k}`}>
              {label}
            </option>
          ))}
        </optgroup>
        {names.length > 0 && (
          <optgroup label="My block designs">
            {names.map((n) => (
              <option key={n} value={`s:${n}`}>
                {n}
              </option>
            ))}
          </optgroup>
        )}
      </select>
      <button onClick={() => store(program)} disabled={clean} title="Save under this name">
        Save
      </button>
      {naming === null ? (
        <button
          onClick={() => setNaming(freeName(`${program.name} copy`, saved))}
          title="Save a copy under a new name, and keep working on the copy"
        >
          Save as…
        </button>
      ) : (
        <span className="blocks-saveas">
          <input
            aria-label="New name"
            value={naming}
            autoFocus
            onChange={(e) => setNaming(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") saveAs();
              if (e.key === "Escape") setNaming(null);
            }}
          />
          <button onClick={saveAs}>Save</button>
          <button onClick={() => setNaming(null)}>Cancel</button>
        </span>
      )}
      {program.name in saved && (
        <button
          onClick={() => {
            deleteDesign(program.name);
            refresh();
          }}
          title="Remove this name from My block designs (the canvas stays open)"
        >
          Delete saved
        </button>
      )}
      <span className="station-meta">Saved in this browser only (prototype).</span>
      {note && (
        <span className="station-error" role="alert">
          {note}
        </span>
      )}
    </div>
  );
}
