// Design with blocks (prototype, blocks-ui-proto): both editors hold the
// same v1 program. The stored form is our JSON, never Blockly's: a program
// goes into each editor and comes back out unchanged, and switching editors
// leaves it unchanged, the dipole template and a two-element Yagi both.
import { fireEvent, render, screen } from "@testing-library/react";
import * as Blockly from "blockly/core";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineBlocks, loadProgram, readProgram } from "../components/blocks/blocklyConvert";
import { OutlineEditor } from "../components/blocks/OutlineEditor";
import {
  BLOCK_SPECS,
  canonical,
  insertAt,
  newBlock,
  normalizeProgram,
  parseExpr,
  wireNames,
  type Block,
  type Program,
} from "../lib/blocks";

// The server's dipole template (block_templates.dipole), as GET
// /blocks/template/dipole returns it.
const DIPOLE: Program = {
  block: "design",
  schema: 1,
  name: "Dipole",
  freq_mhz: 28.47,
  params: [
    { name: "base", value: 7.0, unit: "m", min: 1.0, max: 16.0 },
    { name: "length_factor", value: 0.967, unit: "", min: 0.8, max: 1.25 },
  ],
  body: [
    { block: "let", id: "gap", name: "eps", value: 0.05 },
    { block: "let", id: "arm", name: "arm", value: "0.25 * λ * length_factor" },
    {
      block: "move",
      id: "mast",
      by: [0, 0, { ref: "base" }],
      body: [
        {
          block: "both_sides",
          id: "arms",
          across: "xz",
          body: [{ block: "wire_y", from: "eps", to: "arm", name: "arm" }],
        },
        { block: "wire_y", id: "feed", from: "-eps", to: "eps", name: "feed" },
      ],
    },
  ],
  station: { drivers: [{ wire: "feed", at: "centre" }] },
};

// The reflector of ~/antennas/notes-1127/yagi2.json, on the dipole's mast.
const REFLECTOR: Block = {
  block: "move",
  id: "reflector",
  by: ["-0.15 * λ", 0, 0],
  body: [{ block: "wire_y", from: "-arm * 1.05", to: "arm * 1.05" }],
};

// Every palette block, nested, with the v1 feed fields an editor does not
// show (they must survive it).
const EVERYTHING: Program = {
  block: "design",
  name: "Everything",
  freq_mhz: 14.2,
  params: [{ name: "n", value: 3, unit: "" }],
  body: [
    { block: "let", name: "h", value: "2 * n" },
    {
      block: "with_wire",
      spec: "14-awg",
      body: [
        {
          block: "repeat",
          count: "n",
          var: "k",
          each: { rotate: { axis: "z", deg: "120 * k" } },
          body: [
            { block: "point", name: "A", at: [0, 0, "h"] },
            { block: "point", name: "B", at: [1, 0, "h"] },
            { block: "wire", from: "A", to: [0, 1, "h"] },
            { block: "path", points: ["A", "B", [1, 1, 1]], name: "p" },
          ],
        },
        { block: "repeat", count: 2, each: { move: [0, 0, "0.5 * i"] }, body: [] },
        { block: "repeat", count: 2, var: "j", body: [{ block: "wire_z", from: 0, to: 1, x: "j" }] },
      ],
    },
    { block: "mirror", across: "yz", body: [{ block: "wire_x", from: 1, to: 2, y: 0.5, z: 1 }] },
    {
      block: "rotate",
      axis: "x",
      deg: 30,
      body: [{ block: "loop", points: [[0, 0, 0], [0, 1, 0], [0, 1, 1]], feed_segment: 0 }],
    },
    { block: "wire_y", id: "old-feed", from: -1, to: 1, feed: "centre", name: "feed" },
  ],
  station: { drivers: [{ wire: "feed", at: "centre" }] },
};

function throughBlockly(p: Program): Program {
  defineBlocks(Blockly);
  const ws = new Blockly.Workspace();
  try {
    loadProgram(Blockly, ws, p);
    const r = readProgram(ws);
    if (!r) throw new Error("no design block");
    return r.program;
  } finally {
    ws.dispose();
  }
}

afterEach(() => vi.restoreAllMocks());

describe("the field model", () => {
  it("reads numbers as numbers and anything else as the expression", () => {
    expect(parseExpr("0.05")).toBe(0.05);
    expect(parseExpr(" -3e2 ")).toBe(-300);
    expect(parseExpr("0.")).toBe(0);
    expect(parseExpr("-eps")).toBe("-eps");
    expect(parseExpr("0.25 * λ")).toBe("0.25 * λ");
  });

  it("normal form: a ref is the same expression as its name, and nothing else moves", () => {
    const n = normalizeProgram(DIPOLE);
    expect((n.body[2] as Block).by).toEqual([0, 0, "base"]);
    // Normalising twice is normalising once.
    expect(canonical(normalizeProgram(n))).toBe(canonical(n));
    expect(canonical({ ...n, body: [] })).toBe(canonical({ ...DIPOLE, body: [] }));
  });

  it("collects the wire names the station's driver picks from", () => {
    expect(wireNames(DIPOLE)).toEqual(["arm", "feed"]);
  });

  it("every palette block has defaults that survive the round trip", () => {
    for (const s of BLOCK_SPECS) {
      const b = newBlock(s.kind);
      const p = normalizeProgram({ block: "design", name: "x", freq_mhz: 1, body: [b] });
      expect(canonical(throughBlockly(p))).toBe(canonical(p));
    }
  });
});

describe("JSON <-> Blockly", () => {
  for (const [name, prog] of [
    ["the dipole", DIPOLE],
    ["every block", EVERYTHING],
  ] as const) {
    it(`gives ${name} back unchanged`, () => {
      const p = normalizeProgram(prog);
      expect(canonical(throughBlockly(p))).toBe(canonical(p));
    });
  }

  it("reads the workspace, not a copy of what was loaded", () => {
    // The probe that the round trip above is not vacuous: an edit made in
    // the workspace comes back in the program.
    defineBlocks(Blockly);
    const ws = new Blockly.Workspace();
    loadProgram(Blockly, ws, normalizeProgram(DIPOLE));
    const feed = ws.getAllBlocks(false).find((b) => b.type === "ak_wire_y" && b.getFieldValue("name") === "feed")!;
    feed.setFieldValue("-2 * eps", "from");
    const back = readProgram(ws)!.program;
    ws.dispose();
    expect(back.body[2].body![1]).toMatchObject({ id: "feed", from: "-2 * eps" });
    expect(canonical(back)).not.toBe(canonical(normalizeProgram(DIPOLE)));
  });

  it("keeps the hidden fields: ids and the v1 feed", () => {
    const back = throughBlockly(normalizeProgram(EVERYTHING));
    const last = back.body[back.body.length - 1];
    expect(last).toMatchObject({ id: "old-feed", feed: "centre", name: "feed" });
  });
});

describe("JSON <-> the outline editor", () => {
  it("shows every field, and writing the same text back changes nothing", () => {
    const p = normalizeProgram(DIPOLE);
    const onChange = vi.fn();
    render(<OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    const to = screen.getAllByLabelText("wire along Y to");
    expect(to.map((el) => (el as HTMLInputElement).value)).toEqual(["arm", "eps"]);
    fireEvent.change(to[1], { target: { value: "eps" } });
    // A controlled no-op does not fire; type a change and back.
    fireEvent.change(to[1], { target: { value: "eps2" } });
    fireEvent.change(to[1], { target: { value: "eps" } });
    const last = onChange.mock.calls[onChange.mock.calls.length - 1][0] as Program;
    expect(canonical(last)).toBe(canonical(p));
  });

  it("adds a block from the palette after the selected one", () => {
    const p = normalizeProgram(DIPOLE);
    const onChange = vi.fn();
    render(<OutlineEditor program={p} onChange={onChange} selected="feed" onSelect={() => {}} errors={new Map()} />);
    fireEvent.click(screen.getByRole("button", { name: "move by" }));
    const got = onChange.mock.calls[0][0] as Program;
    const mast = got.body[2].body!;
    expect(mast.map((b) => b.block)).toEqual(["both_sides", "wire_y", "move"]);
  });

  it("puts an error on the block the server names", () => {
    const p = normalizeProgram(DIPOLE);
    render(
      <OutlineEditor
        program={p}
        onChange={() => {}}
        selected={null}
        onSelect={() => {}}
        errors={new Map([["/body/2/body/0/body/0", ["to: no param or let is named 'arm2'"]]])}
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain("arm2");
  });
});

describe("switching editors", () => {
  it("leaves the program unchanged, before and after adding a reflector", () => {
    // Outline: the program as the outline holds it (it edits the JSON in
    // place), with the reflector added the way its palette and fields do.
    let p = normalizeProgram(DIPOLE);
    const reflector = normalizeProgram({ ...p, body: [REFLECTOR] }).body[0];
    p = { ...p, body: insertAt(p.body, [2, 2], reflector) };
    // Switch to Blockly and back, twice.
    let q = p;
    for (let i = 0; i < 2; i++) q = normalizeProgram(throughBlockly(q));
    expect(canonical(q)).toBe(canonical(p));
    expect(q.body[2].body!.map((b) => b.id ?? b.block)).toEqual(["arms", "feed", "reflector"]);
  });
});
