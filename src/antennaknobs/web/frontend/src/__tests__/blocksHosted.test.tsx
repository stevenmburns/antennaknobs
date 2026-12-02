// Design with blocks on the hosted app: no Save (the server keeps no files),
// Download .py and a share link instead; a page opened on a share link starts
// on its program; and past the server's auto-solve size an edit waits for
// Solve, saying how large the design is. Over a stubbed /blocks, and the
// whole workbench for the link; the designs are invented.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BlocksPanel, BlocksView } from "../components/results/BlocksPanel";
import {
  blocksLink,
  linkPayload,
  MAX_BLOCKS_LINK_CHARS,
  programFromLink,
  resetLinkForTests,
} from "../lib/blockLink";
import { canonical, readBlocksCaps, type BlocksCaps, type Program } from "../lib/blocks";
import { compressDeck } from "../lib/decks";
import { mountReady, untilDom } from "./designSessionHarness";

const LOOP: Program = {
  block: "design",
  schema: 1,
  name: "Test Loop",
  freq_mhz: 14.1,
  params: [{ name: "side", value: 5.3, unit: "m", min: 4, max: 7 }],
  body: [
    { block: "let", id: "h", name: "h", value: "side / 2" },
    { block: "wire_y", id: "feed", from: "-h", to: "h", name: "feed" },
  ],
  station: { drivers: [{ wire: "feed", at: "centre" }] },
};

const HOSTED: BlocksCaps = { save: false, autoSolveSegments: 1000, maxProgramBytes: 65536 };

type Call = { url: string; body: unknown };

function json(status: number, body: unknown): Response {
  return { ok: status < 400, status, statusText: "OK", json: async () => body } as unknown as Response;
}

/** A stubbed /blocks whose render reports `segments`. */
function stub(segments: number) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined;
    calls.push({ url, body });
    if (url.startsWith("/blocks/render"))
      return json(200, {
        errors: [],
        python: "class LoopBuilder:\n    pass\n",
        spans: {},
        size: { wires: 1, segments },
      });
    if (url.startsWith("/blocks/solve"))
      return json(200, { errors: [], z_re: 72, z_im: 1, swr: 1.4, z_ref: 50, freq_mhz: 14.1, wires: 1, ms: 5 });
    if (url.startsWith("/blocks/template/")) return json(200, LOOP);
    if (url.startsWith("/blocks/trace")) return json(200, { errors: [], wires: [], frames: [], points: [], passes: [], blocks: {} });
    return json(404, { detail: "Not Found" });
  });
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
  resetLinkForTests();
});

async function settle() {
  await waitFor(
    () => expect(screen.getByRole("region", { name: "Block design" }).getAttribute("aria-busy")).toBe("false"),
    { timeout: 5000 },
  );
}

const solves = (calls: Call[]) => calls.filter((c) => c.url.startsWith("/blocks/solve"));

describe("the capabilities", () => {
  it("read the server's blocks record, and a local one without it", () => {
    expect(readBlocksCaps({ save: false, auto_solve_segments: 1000, max_program_bytes: 65536 })).toEqual(HOSTED);
    expect(readBlocksCaps(undefined)).toEqual({ save: true, autoSolveSegments: null, maxProgramBytes: null });
    expect(readBlocksCaps({ save: true, auto_solve_segments: null }).autoSolveSegments).toBeNull();
  });
});

describe("the share link", () => {
  it("carries the program in the fragment and opens to the same program", async () => {
    const got = await blocksLink(LOOP, "https://example.test/app?design=x#old");
    if (!("url" in got)) throw new Error(got.refusal);
    expect(got.url.startsWith("https://example.test/app?design=x#blocks=")).toBe(true);
    const z = linkPayload(new URL(got.url).hash)!;
    expect(canonical(await programFromLink(z))).toBe(canonical(LOOP));
  });

  it("refuses a program over the cap, by size", async () => {
    const big = { ...LOOP, name: "x".repeat(2000) };
    const got = await blocksLink(big, "https://example.test/", 1024);
    expect("refusal" in got && got.refusal).toMatch(/^This design is 3 KB, over the 1 KB a link carries/);
  });

  it("stops inflating a link past the program cap", async () => {
    // 1 MB of one character compresses to a few KB: a small link, a large program.
    const z = await compressDeck(`{"pad":"${"x".repeat(1_000_000)}"}`);
    expect(z.length).toBeLessThan(MAX_BLOCKS_LINK_CHARS);
    await expect(programFromLink(z, 65536)).rejects.toThrow("over 64 KB");
  });

  it("names a link that is not a program", async () => {
    await expect(programFromLink("!!!")).rejects.toThrow(/base64url|decompress/);
    await expect(programFromLink(await compressDeck("[1, 2]"))).rejects.toThrow("not a block program");
  });

  it("a page opened on a link starts on its program, once", async () => {
    const calls = stub(41);
    const got = await blocksLink(LOOP, "https://example.test/");
    if (!("url" in got)) throw new Error(got.refusal);
    window.location.hash = new URL(got.url).hash;
    const onCompiled = vi.fn();
    const { unmount } = render(
      <BlocksPanel size={400} fill context={{ design: null, onSaved: () => {}, caps: HOSTED, onCompiled }} />,
    );
    await settle();
    const renders = calls.filter((c) => c.url.startsWith("/blocks/render"));
    expect(canonical((renders[0].body as { program: Program }).program)).toBe(canonical(LOOP));
    expect(calls.some((c) => c.url.startsWith("/blocks/template/"))).toBe(false);
    // The session follows a link's program, as it follows a template.
    await waitFor(() => expect(onCompiled).toHaveBeenCalled());
    unmount();
    calls.length = 0;
    render(<BlocksPanel size={400} fill context={{ design: null, onSaved: () => {}, caps: HOSTED }} />);
    await settle();
    expect(calls.some((c) => c.url.startsWith("/blocks/template/dipole"))).toBe(true);
  });
});

describe("no files on the hosted app", () => {
  it("offers Download .py and a share link instead of Save, and lists no saved designs", async () => {
    const calls = stub(41);
    render(<BlocksView initial={LOOP} caps={HOSTED} />);
    await settle();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Save as…" })).toBeNull();
    expect(calls.some((c) => c.url.startsWith("/blocks/designs"))).toBe(false);
    expect(screen.queryByRole("group", { name: "Your designs" })).toBeNull();

    // jsdom has no object URLs and no clipboard: both stood in for here.
    const made: Blob[] = [];
    const u = URL as unknown as Record<string, unknown>;
    const had = { create: u.createObjectURL, revoke: u.revokeObjectURL };
    u.createObjectURL = (b: Blob) => {
      made.push(b);
      return "blob:test";
    };
    u.revokeObjectURL = () => {};
    try {
      fireEvent.click(screen.getByRole("button", { name: "Download .py" }));
    } finally {
      u.createObjectURL = had.create;
      u.revokeObjectURL = had.revoke;
    }
    expect(await made[0].text()).toBe("class LoopBuilder:\n    pass\n");

    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    fireEvent.click(screen.getByRole("button", { name: "Copy share link" }));
    const box = (await screen.findByLabelText("Share link")) as HTMLInputElement;
    expect(box.value).toContain("#blocks=");
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(box.value));
    expect(screen.getByText("Link copied.")).toBeTruthy();
    expect(calls.some((c) => c.url.startsWith("/blocks/save"))).toBe(false);
  });

  it("keeps Save on a local workbench", async () => {
    stub(41);
    render(<BlocksView initial={LOOP} />);
    await settle();
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Download .py" })).toBeNull();
  });
});

describe("the auto-solve size", () => {
  it("under it, every edit solves as locally, in the session's turn", async () => {
    const calls = stub(999);
    render(<BlocksView initial={LOOP} caps={HOSTED} buildRequest={() => ({ geometry: "x", _session: "tab-1" }) as never} />);
    await settle();
    expect(solves(calls)).toHaveLength(1);
    expect((solves(calls)[0].body as { _session?: string })._session).toBe("tab-1");
    expect(screen.queryByRole("button", { name: "Solve" })).toBeNull();
  });

  it("over it, an edit waits for Solve and says how large the design is", async () => {
    const calls = stub(1200);
    render(<BlocksView initial={LOOP} caps={HOSTED} />);
    await settle();
    expect(solves(calls)).toHaveLength(0);
    const line = screen.getByRole("status", { name: "At the driver" });
    expect(line.textContent).toContain("1200 segments, over the 1000 this server solves on every edit");
    fireEvent.click(screen.getByRole("button", { name: "Solve" }));
    await waitFor(() => expect(solves(calls)).toHaveLength(1));
    await waitFor(() => expect(line.textContent).toContain("SWR"));
    expect(screen.queryByRole("button", { name: "Solve" })).toBeNull();
  });

  it("a local workbench solves every size", async () => {
    const calls = stub(50_000);
    render(<BlocksView initial={LOOP} />);
    await settle();
    expect(solves(calls)).toHaveLength(1);
  });
});

describe("the workbench on a share link", () => {
  it("opens Design with blocks on the link's program, with no Save", async () => {
    const got = await blocksLink(LOOP, "https://example.test/");
    if (!("url" in got)) throw new Error(got.refusal);
    window.location.hash = new URL(got.url).hash;
    const rendered: Program[] = [];
    await mountReady({
      blocks: { save: false, auto_solve_segments: 1000, max_program_bytes: 65536 },
      routes: {
        "/blocks/render": (_url, init) => {
          rendered.push((JSON.parse(String(init?.body)) as { program: Program }).program);
          return json(200, { errors: [], python: "class LoopBuilder:\n    pass\n", spans: {}, size: { wires: 1, segments: 41 } });
        },
        "/blocks/solve": () => json(200, { errors: [], z_re: 72, z_im: 1, swr: 1.4, z_ref: 50, freq_mhz: 14.1, wires: 1, ms: 5 }),
        "/blocks/trace": () => json(200, { errors: [], wires: [], frames: [], points: [], passes: [], blocks: {} }),
        "/blocks/design": () => json(200, { errors: [], key: null, example: null }),
      },
    });
    const stage = () =>
      [...document.querySelectorAll(".blocks-fill")].find((el) => !el.closest(".thumbstrip")) ?? null;
    await untilDom(stage);
    await untilDom(() => (rendered.length ? rendered : null));
    expect(canonical(rendered[0])).toBe(canonical(LOOP));
    expect(await screen.findByRole("button", { name: "Download .py" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });
});
