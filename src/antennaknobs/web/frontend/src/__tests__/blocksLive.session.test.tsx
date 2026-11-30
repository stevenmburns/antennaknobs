// The program being built in Design with blocks is the session's design
// (Steve, 2026-11-29): an edit that compiles moves the tab onto its
// `blocks.<hash12>` key, so every pane solves it, and the program rides the
// live solve and the preview's POST as `_blocks`; an edit with errors leaves
// the tab on the last program that compiled, and the view says the panes are
// behind. Every wait is on a cause: the session's data-ready, the view's
// aria-busy, a recorded request.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ExampleDescriptor } from "../lib/params";
import { clearBlockDesigns } from "../lib/decks";
import { invveeShape } from "./fixtures/solveShapes";
import { HARNESS_EXAMPLE, mountReady, switchDesign, untilDom } from "./designSessionHarness";

vi.setConfig({ testTimeout: 20_000 });

const SAVED: ExampleDescriptor = { ...HARNESS_EXAMPLE, name: "user.my_yagi", label: "user.my yagi", blocks: true };

const PROGRAM = {
  block: "design",
  name: "My yagi",
  freq_mhz: 14.2,
  params: [],
  body: [{ block: "wire_y", id: "feed", from: -1, to: 1, name: "feed" }],
  station: { drivers: [{ wire: "feed", at: "centre" }] },
};

type Body = Record<string, unknown>;
const sent: Body[] = [];

// A socket that answers every solve, and records what it got.
class StubWebSocket {
  static OPEN = 1;
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() {
    setTimeout(() => {
      this.readyState = StubWebSocket.OPEN;
      this.onopen?.();
    }, 0);
  }
  send(payload: string) {
    const req = JSON.parse(payload) as Body;
    if (!("geometry" in req) || typeof req._seq !== "number") return;
    sent.push(req);
    const out = { ...invveeShape, feeds: undefined, geometry: req.geometry, _seq: req._seq, z0_ohms: 50 };
    setTimeout(() => this.onmessage?.({ data: JSON.stringify(out) } as MessageEvent), 0);
  }
  close() {}
}

const json = (body: unknown) =>
  ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;
const bodyOf = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}")) as Body;
// The key the stub server gives a program: by its name, readable in a test.
const keyOf = (name: string) => `blocks.${name.toLowerCase().replace(/[^a-z]/g, "").padEnd(12, "x").slice(0, 12)}`;
const BROKEN = "Broken";

function mount() {
  const registered: Body[] = [];
  const geometry: Body[] = [];
  const done = mountReady({
    examples: [HARNESS_EXAMPLE, SAVED],
    routes: {
      "/blocks/open": () => json({ design: "user.my_yagi", file: "my_yagi", name: "My yagi", state: "blocks", program: PROGRAM }),
      "/blocks/designs": () => json({ designs: [] }),
      "/blocks/render": (_u, init) => {
        const p = bodyOf(init).program as Body;
        return p.name === BROKEN
          ? json({ errors: [{ block_id: "feed", message: "to: no param or let is named 'eps2'" }], python: null, spans: {} })
          : json({ errors: [], python: "class Builder:\n    pass\n", spans: {} });
      },
      "/blocks/solve": (_u, init) =>
        (bodyOf(init).program as Body).name === BROKEN
          ? json({ errors: [{ block_id: "feed", message: "to: no param or let is named 'eps2'" }] })
          : json({ errors: [], z_re: 72, z_im: 1, swr: 1.4, z_ref: 50, freq_mhz: 14.2, wires: 1, ms: 5 }),
      "/blocks/design": (_u, init) => {
        const p = bodyOf(init).program as Body;
        registered.push(p);
        const key = keyOf(String(p.name));
        return json({
          errors: [],
          key,
          example: { ...HARNESS_EXAMPLE, name: key, label: String(p.name), blocks: true },
        });
      },
      "/geometry": (_u, init) => {
        geometry.push(bodyOf(init));
        return json({ wires: [] });
      },
    },
  });
  return { registered, geometry, done };
}

const ready = () => document.querySelector<HTMLElement>(".app[data-ready]")?.dataset.ready ?? "";
const view = () =>
  [...document.querySelectorAll<HTMLElement>('[role="region"][aria-label="Block design"]')].find(
    (el) => !el.closest(".thumbstrip"),
  ) ?? null;
// The view has answered the program on screen (its own render and solve).
const settled = () => untilDom(() => view()?.getAttribute("aria-busy") === "false");

function rename(to: string) {
  const name = screen.getByLabelText("design name");
  fireEvent.focus(name);
  fireEvent.change(name, { target: { value: to } });
  fireEvent.blur(name);
}

beforeEach(() => {
  sent.length = 0;
  vi.stubGlobal("WebSocket", StubWebSocket);
});
afterEach(() => {
  clearBlockDesigns();
  vi.unstubAllGlobals();
});

describe("the program being built is the session's design", () => {
  it("a compiling edit moves the tab onto it; its program rides the solve and the preview", async () => {
    const { registered, geometry, done } = mount();
    await done;
    const user = userEvent.setup();
    await switchDesign(user, "my yagi", "user.my_yagi");
    await untilDom(view);
    await settled();
    // Opening a saved design keeps the tab on that design.
    expect(registered).toHaveLength(0);
    expect(ready()).toMatch(/^user\.my_yagi#/);

    rename("Live one");
    const key = keyOf("Live one");
    await untilDom(() => ready().startsWith(`${key}#`));
    expect(registered.map((p) => p.name)).toEqual(["Live one"]);
    const program = registered[0];
    // The live solve and the preview's POST both carry the program.
    await untilDom(() => sent.find((m) => m.geometry === key));
    expect(sent.find((m) => m.geometry === key)?._blocks).toEqual(program);
    expect(geometry.find((b) => b.geometry === key)?._blocks).toEqual(program);
    // The picker names it, unsaved.
    const box = screen.getByRole("combobox", { name: "antenna" }) as HTMLInputElement;
    expect(box.value).toBe("Live one (unsaved)");
    expect(box.title).toBe("Live one (unsaved, in Design with blocks)");
  });

  it("an edit with errors leaves the tab on the last program that compiled, marked behind", async () => {
    const { registered, done } = mount();
    await done;
    const user = userEvent.setup();
    await switchDesign(user, "my yagi", "user.my_yagi");
    await untilDom(view);
    await settled();
    rename("Good");
    await untilDom(() => ready().startsWith(`${keyOf("Good")}#`));
    expect(screen.queryByText(/The other views show the last version that compiled/)).toBeNull();

    rename(BROKEN);
    await untilDom(() => view()?.querySelector(".outline-block.has-error"));
    await settled();
    expect(registered.map((p) => p.name)).toEqual(["Good"]);
    expect(ready()).toMatch(new RegExp(`^${keyOf("Good")}#`));
    const note = await untilDom(() => view()?.querySelector(".blocks-behind"));
    expect(note.textContent).toMatch(/The other views show the last version that compiled/);
  });
});
