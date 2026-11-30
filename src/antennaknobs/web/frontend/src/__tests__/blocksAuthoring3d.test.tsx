// The authoring 3-D view inside Design with blocks, over a stubbed /blocks:
// an edit re-traces; a click on a wire selects the block that made it, and
// the pass picker then offers that block's sides; an edit with errors keeps
// the last drawing, marked stale. Every wait is on a marker (the pane's
// aria-busy, a recorded call), never on a time.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BlocksView } from "../components/results/BlocksPanel";
import type { Program } from "../lib/blocks";
import { DEFAULT_ORBIT, drawList, fitOf, toScreen, type TraceResponse } from "../lib/blocksTrace";
import type { Vec3 } from "../lib/view";

const DIPOLE: Program = {
  block: "design",
  schema: 1,
  name: "My Dipole",
  freq_mhz: 28.47,
  params: [],
  body: [
    { block: "let", id: "gap", name: "eps", value: 0.05 },
    { block: "let", id: "arm", name: "arm", value: 2.5 },
    {
      block: "move",
      id: "mast",
      by: [0, 0, 7],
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
const ARM = "/body/2/body/0/body/0";
const frame = (sy: number) => [
  [1, 0, 0, 0],
  [0, sy, 0, 0],
  [0, 0, 1, 7],
  [0, 0, 0, 1],
];
// What /blocks/trace answers for DIPOLE.
const TRACE: TraceResponse = {
  errors: [],
  wires: [
    { p0: [0, 0.05, 7], p1: [0, 2.5, 7], ex: false, block: ARM, pass: { arms: 0 } },
    { p0: [0, -0.05, 7], p1: [0, -2.5, 7], ex: false, block: ARM, pass: { arms: 1 } },
    { p0: [0, -0.05, 7], p1: [0, 0.05, 7], ex: true, block: "feed", pass: {} },
  ],
  frames: [
    { block: "mast", pass: {}, matrix: frame(1) },
    { block: "arms", pass: { arms: 0 }, matrix: frame(1) },
    { block: ARM, pass: { arms: 0 }, matrix: frame(1) },
    { block: "arms", pass: { arms: 1 }, matrix: frame(-1) },
    { block: ARM, pass: { arms: 1 }, matrix: frame(-1) },
    { block: "feed", pass: {}, matrix: frame(1) },
  ],
  points: [],
  passes: [{ block: "arms", var: "side", values: [0, 1] }],
  blocks: {
    gap: { kind: "let", parent: null },
    arm: { kind: "let", parent: null },
    mast: { kind: "move", parent: null },
    arms: { kind: "both_sides", parent: "mast" },
    [ARM]: { kind: "wire_y", parent: "arms" },
    feed: { kind: "wire_y", parent: "mast" },
  },
};

function json(status: number, body: unknown): Response {
  return { ok: status < 400, status, statusText: "OK", json: async () => body } as unknown as Response;
}

/** A stubbed /blocks; the trace answers errors for a program named
 *  "Broken". Every trace request's program is recorded. */
function stub() {
  const traced: Program[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const body = init?.body ? (JSON.parse(String(init.body)) as { program?: Program }) : {};
    if (url.startsWith("/blocks/trace")) {
      traced.push(body.program!);
      if (body.program!.name === "Broken")
        return json(200, {
          errors: [{ block_id: "feed", message: "to: no param or let is named 'nope'" }],
          wires: [],
          frames: [],
          points: [],
          passes: [],
          blocks: {},
        });
      return json(200, TRACE);
    }
    if (url.startsWith("/blocks/render"))
      return json(200, { errors: [], python: "class Builder:\n    pass\n", spans: {} });
    if (url.startsWith("/blocks/solve"))
      return json(200, { errors: [], z_re: 72, z_im: 1, swr: 1.4, z_ref: 50, freq_mhz: 28.47, wires: 3, ms: 5 });
    if (url.startsWith("/blocks/designs")) return json(200, { designs: [] });
    return json(404, { detail: "Not Found" });
  });
  return traced;
}

afterEach(() => vi.unstubAllGlobals());

const pane = () => screen.getByRole("region", { name: "Authoring 3-D view" });
/** Until the pane's trace answers the program on screen. */
async function drawn() {
  await waitFor(() => expect(pane().getAttribute("aria-busy")).toBe("false"), { timeout: 5000 });
}
const selectedKey = (c: HTMLElement) =>
  c.querySelector<HTMLElement>(".outline-block.selected")?.dataset.key ?? null;

describe("the authoring 3-D view", () => {
  it("traces the program, and traces it again after an edit", async () => {
    const traced = stub();
    render(<BlocksView initial={DIPOLE} />);
    await drawn();
    expect(traced.map((p) => p.name)).toEqual(["My Dipole"]);
    expect(pane().dataset.stale).toBe("false");

    fireEvent.change(screen.getByLabelText("design name"), { target: { value: "Dipole 2" } });
    await waitFor(() => expect(traced.at(-1)?.name).toBe("Dipole 2"));
    await drawn();
  });

  it("a click on a wire selects its block, and the picker then offers its sides", async () => {
    stub();
    const { container } = render(<BlocksView initial={DIPOLE} />);
    await drawn();
    expect(screen.queryByRole("group", { name: "Pass picker" })).toBeNull();

    // Where the pane puts the first arm's middle: jsdom lays nothing out, so
    // the canvas is its default 300 x 150 and the camera is the default.
    const canvas = screen.getByLabelText("Block program drawing") as HTMLCanvasElement;
    const list = drawList(TRACE, null, {});
    const at = toScreen(DEFAULT_ORBIT, fitOf(list), canvas.width, canvas.height);
    const mid: Vec3 = [0, (0.05 + 2.5) / 2, 7];
    const [x, y] = at(mid);
    fireEvent.click(canvas, { clientX: x, clientY: y });
    expect(selectedKey(container)).toBe(ARM);

    const picker = screen.getByRole("group", { name: "Pass picker" });
    expect(picker.textContent).toContain("both sides · arms");
    fireEvent.click(within(picker).getByRole("button", { name: "mirrored" }));
    expect(within(picker).getByRole("button", { name: "mirrored" }).getAttribute("aria-pressed")).toBe("true");
    expect(pane().textContent).toContain("passes picked: both sides · arms: mirrored");
    fireEvent.click(within(pane()).getByRole("button", { name: "clear" }));
    expect(pane().textContent).not.toContain("passes picked");

    // A click on empty canvas leaves the selection alone.
    fireEvent.click(canvas, { clientX: 1, clientY: 1 });
    expect(selectedKey(container)).toBe(ARM);
  });

  it("an edit with errors keeps the last drawing, marked stale", async () => {
    stub();
    render(<BlocksView initial={DIPOLE} />);
    await drawn();
    fireEvent.change(screen.getByLabelText("design name"), { target: { value: "Broken" } });
    await waitFor(() => expect(pane().dataset.stale).toBe("true"));
    await drawn();
    expect(pane().textContent).toContain("The program has errors; this is the last drawing that traced.");
    expect((screen.getByLabelText("Block program drawing") as HTMLElement).className).toContain("blocks-stale");

    // The kept drawing still answers a click.
    const canvas = screen.getByLabelText("Block program drawing") as HTMLCanvasElement;
    const at = toScreen(DEFAULT_ORBIT, fitOf(drawList(TRACE, null, {})), canvas.width, canvas.height);
    const [x, y] = at([0, -(0.05 + 2.5) / 2, 7]);
    fireEvent.click(canvas, { clientX: x, clientY: y });
    expect(screen.getByRole("group", { name: "Pass picker" })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("design name"), { target: { value: "Mended" } });
    await waitFor(() => expect(pane().dataset.stale).toBe("false"));
  });
});
