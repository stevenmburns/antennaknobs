import { useState } from "react";
import { BlocksRequestError, type Program, type SavedDesign } from "../../lib/blocks";
import { FILE_RE, fileStem, freeName } from "../../lib/blockStore";

// Which design is open, and the ways to change that: a new empty canvas, a
// template, or a saved block design; and Save / Save as, which write the
// design as `<file>.py` in the designs folder, where it joins the user
// designs in the antenna picker with a "blocks" tag (Steve, 2026-11-29, Q3).

const TEMPLATES = [
  ["dipole", "Dipole"],
  ["invvee", "Inverted vee"],
  ["hentenna", "Hentenna"],
] as const;

export type SaveFn = (file: string, overwrite: boolean) => Promise<void>;

export function DesignBar({
  program,
  file,
  dirty,
  saved,
  onNew,
  onOpenTemplate,
  onOpenSaved,
  onSave,
}: {
  program: Program;
  /** The file this design saves to, without `.py`; null until saved. */
  file: string | null;
  dirty: boolean;
  saved: SavedDesign[];
  onNew: () => void;
  onOpenTemplate: (name: string) => void;
  onOpenSaved: (design: string) => void;
  onSave: SaveFn;
}) {
  const [naming, setNaming] = useState<string | null>(null);
  // A Save as onto a name a block file already holds waits for a yes.
  const [replace, setReplace] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const files = saved.flatMap((d) => (d.file ? [d.file] : []));

  const pick = (v: string) => {
    if (v === "new") onNew();
    else if (v.startsWith("t:")) onOpenTemplate(v.slice(2));
    else if (v.startsWith("s:")) onOpenSaved(v.slice(2));
  };
  const write = async (name: string, overwrite: boolean) => {
    setBusy(true);
    try {
      await onSave(name, overwrite);
      setNaming(null);
      setReplace(null);
      setNote(null);
    } catch (e: unknown) {
      if (e instanceof BlocksRequestError && e.takenBy === "blocks" && !overwrite) {
        setReplace(name);
        setNote(null);
      } else {
        setNote(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setBusy(false);
    }
  };
  const saveAs = () => {
    const name = (naming ?? "").trim();
    if (!FILE_RE.test(name)) {
      setNote("A file name is letters, digits and _, a letter first.");
      return;
    }
    void write(name, name === file);
  };
  const startSaveAs = () => {
    setNaming(freeName(fileStem(program.name) || "blocks", files.filter((f) => f !== file)));
    setReplace(null);
    setNote(null);
  };

  return (
    <div className="blocks-designbar" aria-label="Design">
      <span
        className="blocks-designname"
        title={file ? `Saved as ${file}.py in your designs folder` : "Not saved"}
      >
        {program.name}
        {file ? <span className="blocks-file"> · {file}.py</span> : null}
        {dirty ? " •" : ""}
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
        {saved.length > 0 && (
          <optgroup label="Your designs">
            {saved.map((d) => (
              <option key={d.design} value={`s:${d.design}`}>
                {d.design.replace(/^user\./, "")}
                {d.state === "hand_edited" ? " (edited by hand)" : ""}
              </option>
            ))}
          </optgroup>
        )}
      </select>
      <button
        onClick={() => (file ? void write(file, true) : startSaveAs())}
        disabled={busy || (!!file && !dirty)}
        title={file ? `Save to ${file}.py` : "Save as a design file"}
      >
        Save
      </button>
      {naming === null ? (
        <button onClick={startSaveAs} disabled={busy} title="Save under a new file name, and keep working on that file">
          Save as…
        </button>
      ) : (
        <span className="blocks-saveas">
          <input
            aria-label="File name"
            value={naming}
            autoFocus
            onChange={(e) => {
              setNaming(e.target.value);
              setReplace(null);
            }}
            onKeyDown={(e) => {
              e.stopPropagation();
              if (e.key === "Enter") saveAs();
              if (e.key === "Escape") setNaming(null);
            }}
          />
          <span className="station-meta">.py</span>
          <button onClick={saveAs} disabled={busy}>
            Save
          </button>
          <button onClick={() => setNaming(null)}>Cancel</button>
        </span>
      )}
      {replace && (
        <span className="blocks-replace" role="alert">
          {replace}.py is already a saved block design.{" "}
          <button onClick={() => void write(replace, true)} disabled={busy}>
            Replace it
          </button>
          <button onClick={() => setReplace(null)}>Cancel</button>
        </span>
      )}
      {note && (
        <span className="station-error" role="alert">
          {note}
        </span>
      )}
    </div>
  );
}
