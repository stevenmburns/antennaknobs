// AK#2390: a mirror point's name and of fields take comma-separated lists,
// and across on mirror point, mirror and both sides takes a list of planes.
// One entry stays the v1 string, so a saved program reads and writes as it
// always did; the 3-D view labels every point a list block makes, a click on
// any of those names selects the block, and the pass picker names a side of
// a both sides over several planes by the planes it is mirrored across.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OutlineEditor } from "../components/blocks/OutlineEditor";
import { BlocksView } from "../components/results/BlocksPanel";
import {
  blockFields,
  blockFromFields,
  canonical,
  newBlock,
  normalizeProgram,
  parseList,
  type Block,
  type Program,
} from "../lib/blocks";
import {
  DEFAULT_ORBIT,
  drawList,
  fitOf,
  pointLabelAt,
  toScreen,
  type TraceResponse,
} from "../lib/blocksTrace";

const through = (b: Block): Block => {
  const { fields, hidden } = blockFields(b);
  return blockFromFields(b.block, fields, hidden, b.body?.map(through));
};

const LISTS: Program = {
  block: "design",
  name: "Lists",
  freq_mhz: 14.2,
  body: [
    { block: "point", name: "A", at: [1, 2, 3] },
    { block: "point", name: "B", at: [2, 2, 3] },
    { block: "mirror_point", id: "imgs", name: ["Q", "R"], of: ["A", "B"], across: "xz" },
    { block: "mirror_point", id: "turn", name: "S", of: "A", across: ["xz", "yz"] },
    { block: "mirror", across: ["yz", "xy"], body: [{ block: "wire", from: "A", to: "B" }] },
    { block: "both_sides", across: ["xz", "yz", "xy"], body: [{ block: "wire", from: "A", to: "B" }] },
  ],
};

describe("list fields: the field model", () => {
  it("one entry is the string, more are a list", () => {
    expect(parseList("xz")).toBe("xz");
    expect(parseList(" E ")).toBe("E");
    expect(parseList("E, F,G ,H")).toEqual(["E", "F", "G", "H"]);
    // An empty entry is kept, for the server to name.
    expect(parseList("E,,F")).toEqual(["E", "", "F"]);
  });

  it("gives every list form back unchanged, and a single string stays a string", () => {
    const p = normalizeProgram(LISTS);
    expect(canonical(p)).toBe(canonical(LISTS));
    expect(canonical({ ...p, body: p.body.map(through) })).toBe(canonical(p));
    const single = { block: "mirror_point", name: "Q", of: "P", across: "xz" };
    expect(through(single)).toEqual(single);
  });

  it("shows a list as comma-separated text", () => {
    const { fields } = blockFields(LISTS.body[2]);
    expect(fields).toMatchObject({ name: "Q, R", of: "A, B", across: "xz" });
    expect(blockFields(LISTS.body[5]).fields.across).toBe("xz, yz, xy");
  });

  it("the palette's mirror point is still one block with one name", () => {
    expect(newBlock("mirror_point")).toEqual({ block: "mirror_point", name: "Q", of: "P", across: "xz" });
  });
});

describe("list fields: the outline editor", () => {
  const MOXON_TAIL: Program = {
    block: "design",
    name: "Tail",
    freq_mhz: 28.57,
    body: [{ block: "mirror_point", id: "m", name: "E", of: "D", across: "xz" }],
  };

  it("typing comma-separated names, points and planes writes lists", () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <OutlineEditor program={MOXON_TAIL} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />,
    );
    fireEvent.change(screen.getByLabelText("mirror point name"), { target: { value: "E, F, G, H" } });
    let got = onChange.mock.calls.at(-1)![0] as Program;
    expect(got.body[0]).toMatchObject({ name: ["E", "F", "G", "H"], of: "D" });

    rerender(<OutlineEditor program={got} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    fireEvent.change(screen.getByLabelText("mirror point of"), { target: { value: "D, C, B, A" } });
    got = onChange.mock.calls.at(-1)![0] as Program;
    rerender(<OutlineEditor program={got} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    fireEvent.change(screen.getByLabelText("mirror point across"), { target: { value: "xz, yz" } });
    got = onChange.mock.calls.at(-1)![0] as Program;
    expect(got.body[0]).toEqual({
      block: "mirror_point",
      id: "m",
      name: ["E", "F", "G", "H"],
      of: ["D", "C", "B", "A"],
      across: ["xz", "yz"],
    });

    // Back to one plane: the v1 string again.
    rerender(<OutlineEditor program={got} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    fireEvent.change(screen.getByLabelText("mirror point across"), { target: { value: "xz" } });
    got = onChange.mock.calls.at(-1)![0] as Program;
    expect(got.body[0].across).toBe("xz");
  });

  it("both sides takes a list of planes in its across field", () => {
    const p: Program = { ...MOXON_TAIL, body: [{ block: "both_sides", id: "q", across: "xz", body: [] }] };
    const onChange = vi.fn();
    render(<OutlineEditor program={p} onChange={onChange} selected={null} onSelect={() => {}} errors={new Map()} />);
    const across = screen.getByLabelText("both sides across") as HTMLInputElement;
    expect(across.value).toBe("xz");
    fireEvent.change(across, { target: { value: "xz, yz" } });
    expect((onChange.mock.calls.at(-1)![0] as Program).body[0]).toEqual({
      block: "both_sides",
      id: "q",
      across: ["xz", "yz"],
      body: [],
    });
  });
});

// What /blocks/trace answers for a both sides across [xz, yz] around one
// wire from A to B, with a mirror point block making Q and R.
const QUAD: TraceResponse = {
  errors: [],
  wires: [0, 1, 2, 3].map((n) => {
    const sy = n & 2 ? -1 : 1; // bit 1: xz, the first plane
    const sx = n & 1 ? -1 : 1; // bit 0: yz, the second
    return { p0: [sx, sy, 3], p1: [2 * sx, 2 * sy, 3], ex: false, block: "w", pass: { quad: n } };
  }),
  frames: [],
  points: [
    { name: "Q", block: "imgs", used: false, copies: [{ world: [1, -1, 3], uses: [] }] },
    { name: "R", block: "imgs", used: false, copies: [{ world: [2, -2, 3], uses: [] }] },
  ],
  passes: [{ block: "quad", var: "side", values: [0, 1, 2, 3], planes: ["xz", "yz"] }],
  blocks: {
    imgs: { kind: "mirror_point", parent: null },
    quad: { kind: "both_sides", parent: null },
    w: { kind: "wire", parent: "quad" },
  },
};

describe("list blocks in the 3-D view", () => {
  it("labels each side of a both sides over two planes by the planes it is mirrored across", () => {
    const list = drawList(QUAD, "w", {});
    expect(list.picker).toHaveLength(1);
    expect(list.picker[0].values.map((v) => v.label)).toEqual([
      "as drawn",
      "mirrored yz",
      "mirrored xz",
      "mirrored xz, yz",
    ]);
  });

  it("a click on any point's name selects the block that made it", () => {
    const list = drawList(QUAD, null, {});
    expect(list.points.map((p) => [p.name, p.block])).toEqual([
      ["Q", "imgs"],
      ["R", "imgs"],
    ]);
    const at = toScreen(DEFAULT_ORBIT, fitOf(list), 300, 150);
    for (const p of list.points) {
      const [x, y] = at(p.at);
      expect(pointLabelAt(list, at, x + 8, y - 8)).toBe("imgs");
      // The dot itself is the wires' end, not the label.
      expect(pointLabelAt(list, at, x, y)).toBeNull();
    }
  });
});

function json(status: number, body: unknown): Response {
  return { ok: status < 400, status, statusText: "OK", json: async () => body } as unknown as Response;
}

afterEach(() => vi.unstubAllGlobals());

describe("the authoring view, with a list block", () => {
  it("a click on R's name selects the mirror point block that made Q and R", async () => {
    const program: Program = {
      block: "design",
      name: "Quad",
      freq_mhz: 14.2,
      body: [
        { block: "point", name: "A", at: [1, 1, 3] },
        { block: "point", name: "B", at: [2, 2, 3] },
        { block: "mirror_point", id: "imgs", name: ["Q", "R"], of: ["A", "B"], across: "xz" },
        { block: "both_sides", id: "quad", across: ["xz", "yz"], body: [{ block: "wire", id: "w", from: "A", to: "B" }] },
      ],
    };
    vi.stubGlobal("fetch", async (url: string) => {
      if (url.startsWith("/blocks/trace")) return json(200, QUAD);
      if (url.startsWith("/blocks/render")) return json(200, { errors: [], python: "", spans: {} });
      if (url.startsWith("/blocks/solve"))
        return json(200, { errors: [], z_re: 50, z_im: 0, swr: 1, z_ref: 50, freq_mhz: 14.2, wires: 4, ms: 1 });
      if (url.startsWith("/blocks/designs")) return json(200, { designs: [] });
      return json(404, { detail: "Not Found" });
    });
    const { container } = render(<BlocksView initial={program} />);
    const pane = () => screen.getByRole("region", { name: "Authoring 3-D view" });
    await waitFor(() => expect(pane().getAttribute("aria-busy")).toBe("false"), { timeout: 5000 });
    const canvas = screen.getByLabelText("Block program drawing") as HTMLCanvasElement;
    const list = drawList(QUAD, null, {});
    const at = toScreen(DEFAULT_ORBIT, fitOf(list), canvas.width, canvas.height);
    const [x, y] = at(list.points[1].at);
    fireEvent.click(canvas, { clientX: x + 8, clientY: y - 8 });
    const sel = container.querySelector<HTMLElement>(".outline-block.selected")?.dataset.key;
    expect(sel).toBe("imgs");
  });
});
