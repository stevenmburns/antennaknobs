// Q3 (Steve, 2026-11-29): a saved block design sits in the antenna picker
// among the user designs with a small "blocks" tag, not in a group of its
// own, and picking it opens it in Design with blocks.
import { describe, it, expect, afterEach, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ExampleDescriptor } from "../lib/params";
import { HARNESS_EXAMPLE, mountReady, switchDesign, untilDom } from "./designSessionHarness";

const BLOCK_DESIGN: ExampleDescriptor = {
  ...HARNESS_EXAMPLE,
  name: "user.my_yagi",
  label: "user.my yagi",
  blocks: true,
};
const HAND_WRITTEN: ExampleDescriptor = {
  ...HARNESS_EXAMPLE,
  name: "user.handmade",
  label: "user.handmade",
};

const PROGRAM = {
  block: "design",
  name: "My yagi",
  freq_mhz: 14.2,
  params: [],
  body: [{ block: "wire_y", id: "feed", from: -1, to: 1, name: "feed" }],
  station: { drivers: [{ wire: "feed", at: "centre" }] },
};

function json(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as unknown as Response;
}

function mount(opened: string[]) {
  return mountReady({
    examples: [HARNESS_EXAMPLE, BLOCK_DESIGN, HAND_WRITTEN],
    routes: {
      "/blocks/open": (url) => {
        opened.push(url);
        return json({ design: "user.my_yagi", file: "my_yagi", name: "My yagi", state: "blocks", program: PROGRAM });
      },
      "/blocks/designs": () => json({ designs: [] }),
      "/blocks/render": () => json({ errors: [], python: "class Builder:\n    pass\n", spans: {} }),
      "/blocks/solve": () => json({ errors: [] }),
    },
  });
}

afterEach(() => vi.unstubAllGlobals());

describe("block designs in the antenna picker", () => {
  it("are tagged among the user designs, in no group of their own", async () => {
    await mount([]);
    const user = userEvent.setup();
    await user.click(screen.getByRole("combobox", { name: "antenna" }));
    const option = screen.getByRole("option", { name: /my yagi/ });
    expect(within(option).getByText("blocks")).toBeTruthy();
    expect(within(screen.getByRole("option", { name: /handmade/ })).queryByText("blocks")).toBeNull();
    // One group holds both user designs.
    const group = option.closest(".combobox-group")!;
    expect(within(group as HTMLElement).getByRole("option", { name: /handmade/ })).toBeTruthy();
  });

  it("open in Design with blocks when picked; a hand-written one does not", async () => {
    const opened: string[] = [];
    await mount(opened);
    const user = userEvent.setup();
    const stageBlocks = () =>
      [...document.querySelectorAll(".blocks-fill")].find((el) => !el.closest(".thumbstrip")) ?? null;
    await switchDesign(user, "handmade", "user.handmade");
    expect(stageBlocks()).toBeNull();
    await switchDesign(user, "my yagi", "user.my_yagi");
    await untilDom(stageBlocks);
    await untilDom(() => (opened.length ? opened : null));
    expect(opened).toEqual(["/blocks/open?design=user.my_yagi"]);
    expect(await screen.findByText(/my_yagi\.py/)).toBeTruthy();
  });
});
