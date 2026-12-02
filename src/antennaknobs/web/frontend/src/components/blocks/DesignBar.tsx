import { useState } from "react";
import { BlocksRequestError, type Program, type SavedDesign } from "../../lib/blocks";
import type { BlocksLink } from "../../lib/blockLink";
import { FILE_RE, fileStem, freeName } from "../../lib/blockStore";

// Which design is open, and the ways to change that: a new empty canvas, a
// template, or a saved block design; and Save / Save as, which write the
// design as `<file>.py` in the designs folder, where it joins the user
// designs in the antenna picker with a "blocks" tag (Steve, 2026-11-29, Q3).
// Where the server keeps no files (`canSave` false: the hosted app), Save
// gives way to Download .py (the generated Python, from the browser) and
// Copy share link, and Open lists no saved designs.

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
  canSave = true,
  python = null,
  onShare,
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
  /** Whether Save writes the designs folder here. */
  canSave?: boolean;
  /** The program's current Python, for Download .py; null while it has
   *  errors. */
  python?: string | null;
  /** The program's share link, or why it has none. */
  onShare?: () => Promise<BlocksLink>;
}) {
  const [naming, setNaming] = useState<string | null>(null);
  // A Save as onto a name a block file already holds waits for a yes.
  const [replace, setReplace] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState<string | null>(null);
  const [shared, setShared] = useState<string | null>(null);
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
  const stem = fileStem(program.name) || "blocks";
  const download = () => {
    if (!python) return;
    const url = URL.createObjectURL(new Blob([python], { type: "text/x-python" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${stem}.py`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };
  const share = async () => {
    if (!onShare) return;
    setBusy(true);
    try {
      const got = await onShare();
      if ("refusal" in got) {
        setLink(null);
        setShared(null);
        setNote(got.refusal);
        return;
      }
      setLink(got.url);
      setNote(null);
      try {
        await navigator.clipboard.writeText(got.url);
        setShared("Link copied.");
      } catch {
        // No clipboard here (an insecure origin, a denied permission): the
        // link is in the box beside the button, selected on focus.
        setShared("Copy the link from the box.");
      }
    } catch (e: unknown) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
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
        title={file ? `Saved as ${file}.py in your designs folder` : canSave ? "Not saved" : "Kept in this page; download the .py or copy a share link to keep it"}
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
        {canSave && saved.length > 0 && (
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
      {canSave ? (
        <>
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
        </>
      ) : (
        <>
          <button onClick={download} disabled={!python} title={python ? `Download ${stem}.py` : "The program has errors; fix them to download its Python"}>
            Download .py
          </button>
          <button onClick={() => void share()} disabled={busy || !onShare} title="A link that opens this design here">
            Copy share link
          </button>
          {shared && (
            <span className="station-meta" role="status">
              {shared}
            </span>
          )}
          {link && (
            <input
              className="blocks-share-link"
              aria-label="Share link"
              readOnly
              value={link}
              onFocus={(e) => e.currentTarget.select()}
            />
          )}
        </>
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
