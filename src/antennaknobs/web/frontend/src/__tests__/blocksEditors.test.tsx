// Design with blocks: the outline editor holds
// the v1 program. Every field goes through lib/blocks' field model, so a
// program goes through the field model and comes back out unchanged, the
// dipole template and every block kind both. (Blockly was prototyped beside
// it and dropped, Steve 2026-11-28; branch archive/blocks-blockly-proto.)
import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OutlineEditor } from "../components/blocks/OutlineEditor";
import {
  BLOCK_SPECS,
  blockFields,
  blockFromFields,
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

function throughBlock(b: Block): Block {
  const { fields, hidden } = blockFields(b);
  return blockFromFields(b.block, fields, hidden, b.body?.map(throughBlock));
}

// The program as the field model reads and writes it, block by block.
function throughFields(p: Program): Program {
  return { ...p, body: p.body.map(throughBlock) };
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
      expect(canonical(throughFields(p))).toBe(canonical(p));
    }
  });
});

describe("JSON <-> the field model", () => {
  for (const [name, prog] of [
    ["the dipole", DIPOLE],
    ["every block", EVERYTHING],
  ] as const) {
    it(`gives ${name} back unchanged`, () => {
      const p = normalizeProgram(prog);
      expect(canonical(throughFields(p))).toBe(canonical(p));
    });
  }

  it("keeps the hidden fields: ids and the v1 feed", () => {
    const back = throughFields(normalizeProgram(EVERYTHING));
    const last = back.body[back.body.length - 1];
    expect(last).toMatchObject({ id: "old-feed", feed: "centre", name: "feed" });
  });
});

/** A drag event at height `y`: jsdom has no DragEvent, so the pointer's
 *  position is set on the event itself (an init dict's clientY is dropped). */
function fireAt(kind: "dragOver" | "drop", el: HTMLElement, dataTransfer: object, y: number) {
  const ev = createEvent[kind](el, { dataTransfer });
  Object.defineProperty(ev, "clientY", { value: y });
  fireEvent(el, ev);
}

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

  it("drops a dragged block on the top half of a card: before it", () => {
    const p = normalizeProgram(DIPOLE);
    const onChange = vi.fn();
    render(<OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    const heads = screen.getAllByRole("treeitem");
    const first = heads[0];
    const last = heads[heads.length - 1];
    first.getBoundingClientRect = () => ({ top: 100, height: 20, bottom: 120, left: 0, right: 0, width: 0, x: 0, y: 100, toJSON: () => ({}) });
    const store: Record<string, string> = {};
    const dataTransfer = {
      setData: (t: string, v: string) => (store[t] = v),
      getData: (t: string) => store[t] ?? "",
      effectAllowed: "",
    };
    fireEvent.dragStart(last.querySelector(".outline-grip")!, { dataTransfer });
    fireAt("dragOver", first, dataTransfer, 104);
    expect(first.getAttribute("data-drop")).toBe("before");
    fireAt("drop", first, dataTransfer, 104);
    // the feed wire (last card, inside the mast's move) is now the first block
    const got = onChange.mock.calls[0][0] as Program;
    expect(got.body.map((b) => b.id ?? b.block)).toEqual(["feed", "gap", "arm", "mast"]);
    expect(got.body[3].body!.map((b) => b.id ?? b.block)).toEqual(["arms"]);
  });

  it("drops on the bottom half of a card: after it", () => {
    const p = normalizeProgram(DIPOLE);
    const onChange = vi.fn();
    render(<OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    const heads = screen.getAllByRole("treeitem");
    const first = heads[0];
    first.getBoundingClientRect = () => ({ top: 100, height: 20, bottom: 120, left: 0, right: 0, width: 0, x: 0, y: 100, toJSON: () => ({}) });
    const store: Record<string, string> = {};
    const dataTransfer = { setData: (t: string, v: string) => (store[t] = v), getData: (t: string) => store[t] ?? "", effectAllowed: "" };
    fireEvent.dragStart(heads[heads.length - 1].querySelector(".outline-grip")!, { dataTransfer });
    fireAt("dragOver", first, dataTransfer, 116);
    expect(first.getAttribute("data-drop")).toBe("after");
    fireAt("drop", first, dataTransfer, 116);
    const got = onChange.mock.calls[0][0] as Program;
    expect(got.body.map((b) => b.id ?? b.block)).toEqual(["gap", "feed", "arm", "mast"]);
  });

  it("offers mirror point on the palette, first in an empty design", () => {
    const p = normalizeProgram({ ...DIPOLE, body: [] });
    const onChange = vi.fn();
    render(<OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    fireEvent.click(screen.getByRole("button", { name: "mirror point" }));
    const got = onChange.mock.calls[0][0] as Program;
    expect(got.body.map((b) => b.block)).toEqual(["mirror_point"]);
  });

  it("marks the block the server names, by its pointer or its id, and no other", () => {
    const p = normalizeProgram(DIPOLE);
    const { container } = render(
      <OutlineEditor
        program={p}
        onChange={() => {}}
        selected={null}
        onSelect={() => {}}
        errors={
          new Map([
            ["/body/2/body/0/body/0", ["to: no param or let is named 'arm2'"]],
            ["mast", ["by: a move needs three numbers"]],
          ])
        }
      />,
    );
    const marked = [...container.querySelectorAll<HTMLElement>(".outline-block.has-error")].map(
      (el) => el.dataset.key,
    );
    expect(marked).toEqual(["mast", "/body/2/body/0/body/0"]);
    // Each message sits on its own block (its card's own alert, not a child's).
    const own = (key: string) =>
      [...container.querySelector(`[data-key="${key}"]`)!.children]
        .filter((c) => c.getAttribute("role") === "alert")
        .map((c) => c.textContent);
    expect(own("/body/2/body/0/body/0")).toEqual(["to: no param or let is named 'arm2'"]);
    expect(own("mast")).toEqual(["by: a move needs three numbers"]);
    expect(own("feed")).toEqual([]);
  });

  it("marks a param and the design itself by their pointers", () => {
    const p = normalizeProgram(DIPOLE);
    const { container } = render(
      <OutlineEditor
        program={p}
        onChange={() => {}}
        selected={null}
        onSelect={() => {}}
        errors={new Map([["/params/1", ["max: below min"]], ["/", ["freq_mhz: not a number"]]])}
      />,
    );
    const params = container.querySelectorAll(".outline-param");
    expect([...params].map((el) => el.classList.contains("has-error"))).toEqual([false, true]);
    expect(params[1].textContent).toContain("max: below min");
    expect(container.querySelector(".outline-design")!.classList.contains("has-error")).toBe(true);
    expect(container.querySelectorAll(".outline-block.has-error")).toHaveLength(0);
  });
});

describe("a param's kind", () => {
  it("shows a whole real value with its decimal point", () => {
    const p = normalizeProgram(DIPOLE);
    render(<OutlineEditor program={p} onChange={() => {}} selected={null} onSelect={() => {}} errors={new Map()} />);
    expect((screen.getByLabelText("param base value") as HTMLInputElement).value).toBe("7.0");
    expect((screen.getByLabelText("param base min") as HTMLInputElement).value).toBe("1.0");
    const kind = screen.getByLabelText("param length_factor kind") as HTMLSelectElement;
    expect([...kind.options].map((o) => o.text)).toEqual(["unitless", "m", "λ", "°", "integer"]);
    expect(kind.value).toBe("");
  });

  it("integer drops the unit and shows whole numbers; a unit makes it real again", () => {
    const p = normalizeProgram(DIPOLE);
    const onChange = vi.fn();
    const { rerender } = render(
      <OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />,
    );
    fireEvent.change(screen.getByLabelText("param base kind"), { target: { value: "integer" } });
    const int = onChange.mock.calls[0][0] as Program;
    expect(int.params![0]).toMatchObject({ name: "base", type: "integer", unit: "", value: 7 });
    rerender(<OutlineEditor program={int} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    expect((screen.getByLabelText("param base value") as HTMLInputElement).value).toBe("7");
    fireEvent.change(screen.getByLabelText("param base kind"), { target: { value: "m" } });
    const real = onChange.mock.calls[1][0] as Program;
    expect(real.params![0].type).toBeUndefined();
    expect(real.params![0].unit).toBe("m");
    expect(canonical(real)).toBe(canonical(p));
  });
});

describe("inserting at a gap, and drops over a row's fields", () => {
  it("a clicked gap takes the palette's next blocks, in order, even before the first", () => {
    let p = normalizeProgram(DIPOLE);
    const onChange = vi.fn((q: Program) => {
      p = q;
      rerender(<OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    });
    const { rerender } = render(
      <OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />,
    );
    const top = screen.getByRole("button", { name: "Insert here (0)" });
    fireEvent.click(top);
    expect(top.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "move by" }));
    fireEvent.click(screen.getByRole("button", { name: "let" }));
    expect(p.body.slice(0, 3).map((b) => b.block)).toEqual(["move", "let", "let"]);
    expect(p.body[2]).toMatchObject({ id: "gap" });
  });

  it("while a block is dragged the editor is marked, so a row's fields let the drop through", async () => {
    const p = normalizeProgram(DIPOLE);
    const { container } = render(
      <OutlineEditor program={p} onChange={() => {}} selected={null} onSelect={() => {}} errors={new Map()} />,
    );
    const ed = container.querySelector(".outline-editor")!;
    const dt = { setData: () => {}, getData: () => "", types: [] as string[] };
    const move = screen.getByRole("button", { name: "move by" });
    // Not inside dragstart (Chrome cancels a drag restyled there): after it.
    fireEvent.dragStart(move, { dataTransfer: dt });
    expect(ed.classList.contains("dragging")).toBe(false);
    await vi.waitFor(() => expect(ed.classList.contains("dragging")).toBe(true));
    fireEvent(document, new Event("dragend"));
    expect(ed.classList.contains("dragging")).toBe(false);
    // A drag that ends before the mark lands leaves no mark behind.
    fireEvent.dragStart(move, { dataTransfer: dt });
    fireEvent(document, new Event("dragend"));
    await new Promise((r) => setTimeout(r, 0));
    expect(ed.classList.contains("dragging")).toBe(false);
  });
});

describe("a new block", () => {
  it("leaves the program normal, before and after adding a reflector", () => {
    // The reflector added the way the outline's palette and fields do, then
    // twice through the field model: nothing moves.
    let p = normalizeProgram(DIPOLE);
    const reflector = normalizeProgram({ ...p, body: [REFLECTOR] }).body[0];
    p = { ...p, body: insertAt(p.body, [2, 2], reflector) };
    let q = p;
    for (let i = 0; i < 2; i++) q = normalizeProgram(throughFields(q));
    expect(canonical(q)).toBe(canonical(p));
    expect(q.body[2].body!.map((b) => b.id ?? b.block)).toEqual(["arms", "feed", "reflector"]);
  });
});
