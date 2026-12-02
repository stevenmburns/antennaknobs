// Design with blocks, the whole view over a stubbed /blocks: errors land on
// the block the server names; Save writes the program as a .py and never
// over Python; a hand-edited file offers the Round trip's choice; and a
// server without /blocks (one predating it) is said to be local only. The
// hosted app's own behaviour is blocksHosted.test.tsx's.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BlocksPanel, BlocksView, type BlocksDraft } from "../components/results/BlocksPanel";
import { canonical, normalizeProgram, type Program } from "../lib/blocks";

const DIPOLE: Program = {
  block: "design",
  schema: 1,
  name: "My Dipole",
  freq_mhz: 28.47,
  params: [{ name: "length_factor", value: 0.967, unit: "", min: 0.8, max: 1.25 }],
  body: [
    { block: "let", id: "gap", name: "eps", value: 0.05 },
    { block: "let", id: "arm", name: "arm", value: "0.25 * λ * length_factor" },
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

type Call = { url: string; body: unknown };
type Handler = (url: string, body: unknown) => { status?: number; body: unknown } | undefined;

function json(status: number, body: unknown): Response {
  return {
    ok: status < 400,
    status,
    statusText: status < 400 ? "OK" : "Error",
    json: async () => body,
  } as unknown as Response;
}

/** A stubbed /blocks. `handler` answers first; render and solve are clean
 *  by default, and nothing is saved. Every call is recorded. */
function stub(handler: Handler = () => undefined) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined;
    calls.push({ url, body });
    const got = handler(url, body);
    if (got) return json(got.status ?? 200, got.body);
    if (url.startsWith("/blocks/render"))
      return json(200, { errors: [], python: "class Builder:\n    pass\n", spans: {} });
    if (url.startsWith("/blocks/solve"))
      return json(200, { errors: [], z_re: 72, z_im: 1, swr: 1.4, z_ref: 50, freq_mhz: 28.47, wires: 3, ms: 5 });
    if (url.startsWith("/blocks/designs")) return json(200, { designs: [] });
    return json(404, { detail: "Not Found" });
  });
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/** Until the view's result answers the program on screen: the panel is
 *  `aria-busy` from an edit until that program's render and solve (or their
 *  failure) have landed. A condition, not a length of time; waitFor's limit
 *  is only how long a broken view may take to fail. */
async function settle() {
  await waitFor(
    () => expect(screen.getByRole("region", { name: "Block design" }).getAttribute("aria-busy")).toBe("false"),
    { timeout: 5000 },
  );
}

describe("errors on blocks", () => {
  it("marks the block the server's error names, and shows the message on it", async () => {
    stub((url) =>
      url.startsWith("/blocks/render")
        ? {
            body: {
              errors: [{ block_id: "feed", message: "to: no param or let is named 'eps2'" }],
              python: null,
              spans: {},
            },
          }
        : url.startsWith("/blocks/solve")
          ? { body: { errors: [{ block_id: "feed", message: "to: no param or let is named 'eps2'" }] } }
          : undefined,
    );
    const { container } = render(<BlocksView initial={DIPOLE} />);
    await settle();
    await waitFor(() => expect(container.querySelector(".outline-block.has-error")).not.toBeNull());
    const marked = [...container.querySelectorAll<HTMLElement>(".outline-block.has-error")];
    expect(marked.map((el) => el.dataset.key)).toEqual(["feed"]);
    expect(marked[0].querySelector(":scope > .outline-error")!.textContent).toBe(
      "to: no param or let is named 'eps2'",
    );
  });

  it("puts a station error on the station's driver, not on a block", async () => {
    stub((url) =>
      url.startsWith("/blocks/solve")
        ? { body: { errors: [{ block_id: "/station/drivers/0", message: "no wire is named 'nope'" }] } }
        : undefined,
    );
    const { container } = render(<BlocksView initial={DIPOLE} />);
    await settle();
    await waitFor(() => expect(container.querySelector(".blocks-station-error")).not.toBeNull());
    expect(container.querySelector(".blocks-station-error")!.textContent).toBe("no wire is named 'nope'");
    expect(container.querySelectorAll(".outline-block.has-error")).toHaveLength(0);
  });
});

describe("Save writes a .py in the designs folder", () => {
  it("asks for a file name first, posts the program, and then saves to that file", async () => {
    const onSaved = vi.fn();
    const calls = stub((url, body) =>
      url.startsWith("/blocks/save")
        ? {
            body: {
              design: `user.${(body as { file: string }).file}`,
              file: (body as { file: string }).file,
              path: "/x",
            },
          }
        : undefined,
    );
    render(<BlocksView initial={DIPOLE} onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    // No file yet: Save is Save as, named after the design.
    const input = screen.getByLabelText("File name") as HTMLInputElement;
    expect(input.value).toBe("my_dipole");
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[1]);
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith("user.my_dipole"));
    const save = calls.find((c) => c.url.startsWith("/blocks/save"))!;
    expect(save.body).toMatchObject({ file: "my_dipole", overwrite: false });
    expect(canonical((save.body as { program: Program }).program)).toBe(canonical(normalizeProgram(DIPOLE)));
    expect(screen.getByText(/my_dipole\.py/)).toBeTruthy();
    // Saved and unchanged: nothing to save.
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("asks before replacing a saved block design, and replaces it on a yes", async () => {
    const calls = stub((url, body) => {
      if (!url.startsWith("/blocks/save")) return undefined;
      const b = body as { file: string; overwrite: boolean };
      return b.overwrite
        ? { body: { design: `user.${b.file}`, file: b.file, path: "/x" } }
        : { status: 409, body: { detail: { taken_by: "blocks", message: `${b.file}.py is already saved from blocks` } } };
    });
    render(<BlocksView initial={DIPOLE} />);
    fireEvent.click(screen.getByRole("button", { name: "Save as…" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[1]);
    const replace = await screen.findByRole("button", { name: "Replace it" });
    fireEvent.click(replace);
    await waitFor(() => expect(screen.getByText(/my_dipole\.py/)).toBeTruthy());
    expect(calls.filter((c) => c.url.startsWith("/blocks/save")).map((c) => (c.body as { overwrite: boolean }).overwrite)).toEqual([
      false,
      true,
    ]);
  });

  it("never offers to replace Python written by hand", async () => {
    const calls = stub((url) =>
      url.startsWith("/blocks/save")
        ? { status: 409, body: { detail: { taken_by: "python", message: "my_dipole.py is Python written by hand; save the blocks under another name" } } }
        : undefined,
    );
    render(<BlocksView initial={DIPOLE} />);
    fireEvent.click(screen.getByRole("button", { name: "Save as…" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[1]);
    expect(await screen.findByText(/written by hand/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Replace it" })).toBeNull();
    expect(calls.filter((c) => c.url.startsWith("/blocks/save"))).toHaveLength(1);
  });
});

describe("opening a saved design", () => {
  it("opens the session's block design, and saves back to its own file", async () => {
    const calls = stub((url, body) => {
      if (url.startsWith("/blocks/open"))
        return { body: { design: "user.yagi", file: "yagi", name: "Yagi", state: "blocks", program: DIPOLE } };
      if (url.startsWith("/blocks/save"))
        return { body: { design: "user.yagi", file: (body as { file: string }).file, path: "/x" } };
      return undefined;
    });
    render(<BlocksView design="user.yagi" />);
    expect(await screen.findByText(/yagi\.py/)).toBeTruthy();
    expect(calls.some((c) => c.url === "/blocks/open?design=user.yagi")).toBe(true);
    // An edit, then Save: straight to yagi.py, replacing its own file.
    const name = screen.getByLabelText("design name");
    fireEvent.focus(name);
    fireEvent.change(name, { target: { value: "Yagi 2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.url.startsWith("/blocks/save"))).toBe(true));
    expect(calls.find((c) => c.url.startsWith("/blocks/save"))!.body).toMatchObject({
      file: "yagi",
      overwrite: true,
    });
  });

  it("offers the saved blocks of a hand-edited file only as a new copy", async () => {
    stub((url) =>
      url.startsWith("/blocks/open")
        ? {
            body: {
              design: "user.edited",
              file: null,
              name: "My Dipole",
              state: "hand_edited",
              message: "edited.py was edited by hand after it was saved from blocks, so its code no longer matches its blocks.",
              program: DIPOLE,
            },
          }
        : undefined,
    );
    render(<BlocksView design="user.edited" />);
    expect(await screen.findByText(/edited by hand/)).toBeTruthy();
    // Nothing is opened until the user chooses.
    expect(screen.queryByLabelText("design name")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Open the blocks as they were saved/ }));
    expect((screen.getByLabelText("design name") as HTMLInputElement).value).toBe("My Dipole");
    // A copy: it has no file, so Save asks for a name rather than writing
    // over edited.py.
    expect(screen.queryByText(/edited\.py/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByLabelText("File name")).toBeTruthy();
  });

  it("keeps a hand-edited file as Python when asked", async () => {
    stub((url) =>
      url.startsWith("/blocks/open")
        ? { body: { design: "user.edited", file: null, name: "x", state: "hand_edited", message: "edited by hand", program: DIPOLE } }
        : undefined,
    );
    render(<BlocksView design="user.edited" />);
    fireEvent.click(await screen.findByRole("button", { name: "Keep it as Python" }));
    expect(screen.queryByText(/edited by hand/)).toBeNull();
    expect(screen.queryByLabelText("design name")).toBeNull();
  });
});

describe("local installs only", () => {
  it("says so where the server has no /blocks", async () => {
    stub(() => ({ status: 404, body: { detail: "Not Found" } }));
    render(<BlocksPanel size={400} fill context={{ design: null, onSaved: () => {} }} />);
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Design with blocks runs on a local install of antennaknobs.",
    );
  });

  it("draws only a placeholder in a thumbnail, and asks the server nothing", () => {
    const calls = stub();
    const { container } = render(<BlocksPanel size={100} fill={false} context={null} />);
    expect(container.querySelector(".blocks-thumb")).not.toBeNull();
    expect(calls).toEqual([]);
  });
});

describe("opening another design", () => {
  it("New, empty shows no code from the design it replaced", async () => {
    stub((url, body) => {
      if (url.startsWith("/blocks/template/")) return { body: DIPOLE };
      if (url.startsWith("/blocks/render")) {
        const p = (body as { program: Program }).program;
        return p.body.length
          ? { body: { errors: [], python: "class DipoleBuilder:\n    pass\n", spans: {} } }
          : {
              body: {
                errors: [{ block_id: "/station/drivers/0", message: "wire: no wire is named 'feed'" }],
                python: null,
                spans: {},
              },
            };
      }
      return undefined;
    });
    render(<BlocksPanel size={400} fill context={{ design: null, onSaved: () => {} }} />);
    await settle();
    expect(screen.getByLabelText("Generated Python").textContent).toContain("DipoleBuilder");
    fireEvent.change(screen.getByLabelText("Open a design"), { target: { value: "new" } });
    await settle();
    expect(screen.queryByLabelText("Generated Python")).toBeNull();
    expect(screen.getByText("The program has errors; they are on their blocks.")).toBeTruthy();
  });
});

describe("the outline sits beside the 3-D view or the Python (2026-11-30)", () => {
  it("one switch shows one pane at a time, and both stay mounted", async () => {
    stub((url) => {
      if (url.startsWith("/blocks/template/")) return { body: DIPOLE };
      if (url.startsWith("/blocks/render")) {
        return { body: { errors: [], python: "class DipoleBuilder:\n    pass\n", spans: {} } };
      }
      return undefined;
    });
    render(<BlocksPanel size={400} fill context={{ design: null, onSaved: () => {} }} />);
    await settle();
    const work = document.querySelector(".blocks-work")!;
    const panes = work.querySelectorAll<HTMLElement>(".blocks-side-pane");
    expect(panes.length).toBe(2);
    const code = screen.getByLabelText("Generated Python");
    // The 3-D view first; the code is mounted but hidden.
    expect(screen.getByRole("tab", { name: "3-D" }).getAttribute("aria-selected")).toBe("true");
    expect(code.closest<HTMLElement>(".blocks-side-pane")!.hidden).toBe(true);
    fireEvent.click(screen.getByRole("tab", { name: "Python" }));
    expect(code.closest<HTMLElement>(".blocks-side-pane")!.hidden).toBe(false);
    expect(panes[0]!.hidden).toBe(true);
    // Nothing of the drawing or the code is left below the pair.
    expect(work.nextElementSibling).toBeNull();
  });

  it("Focus asks the session for the room, and says when it has it", async () => {
    stub((url) => (url.startsWith("/blocks/template/") ? { body: DIPOLE } : undefined));
    const calls: boolean[] = [];
    const { rerender } = render(
      <BlocksPanel size={400} fill context={{ design: null, onSaved: () => {}, focus: false, onFocus: (on) => calls.push(on) }} />,
    );
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Focus" }));
    expect(calls).toEqual([true]);
    rerender(
      <BlocksPanel size={400} fill context={{ design: null, onSaved: () => {}, focus: true, onFocus: (on) => calls.push(on) }} />,
    );
    const back = screen.getByRole("button", { name: "Show controls" });
    expect(back.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(back);
    expect(calls).toEqual([true, false]);
  });

  it("without a session there is no Focus button", async () => {
    stub((url) => (url.startsWith("/blocks/template/") ? { body: DIPOLE } : undefined));
    render(<BlocksPanel size={400} fill context={{ design: null, onSaved: () => {} }} />);
    await settle();
    expect(screen.queryByRole("button", { name: "Focus" })).toBeNull();
  });
});

describe("the working copy outlives the view", () => {
  it("an unsaved edit is still there after the view is left and come back to", async () => {
    stub((url) => (url.startsWith("/blocks/template/") ? { body: DIPOLE } : undefined));
    let held: BlocksDraft | null = null;
    const draft = { get: () => held, keep: (d: BlocksDraft) => (held = d) };
    const context = { design: null, onSaved: () => {}, draft };
    const first = render(<BlocksPanel size={400} fill context={context} />);
    await settle();
    const name = screen.getByLabelText("design name");
    fireEvent.focus(name);
    fireEvent.change(name, { target: { value: "Half built" } });
    fireEvent.blur(name);
    await settle();
    first.unmount(); // another view takes the pane
    const calls = stub();
    render(<BlocksPanel size={400} fill context={context} />);
    expect((screen.getByLabelText("design name") as HTMLInputElement).value).toBe("Half built");
    // taken up as it was: not refetched from the template
    expect(calls.some((c) => c.url.startsWith("/blocks/template/"))).toBe(false);
  });

  it("the 3-D view's camera is still there after the view is left and come back to", async () => {
    stub((url) => (url.startsWith("/blocks/template/") ? { body: DIPOLE } : undefined));
    let held: BlocksDraft | null = null;
    const draft = { get: () => held, keep: (d: BlocksDraft) => (held = d) };
    const context = { design: null, onSaved: () => {}, draft };
    const first = render(<BlocksPanel size={400} fill context={context} />);
    await settle();
    expect(screen.getByRole("button", { name: "Iso" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Top" }));
    expect(screen.getByRole("button", { name: "Top" }).getAttribute("aria-pressed")).toBe("true");
    first.unmount(); // another view takes the pane
    render(<BlocksPanel size={400} fill context={context} />);
    await settle();
    expect(screen.getByRole("button", { name: "Top" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Iso" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("without a draft (no session), the view starts fresh", async () => {
    stub((url) => (url.startsWith("/blocks/template/") ? { body: DIPOLE } : undefined));
    render(<BlocksPanel size={400} fill context={{ design: null, onSaved: () => {} }} />);
    await settle();
    expect((screen.getByLabelText("design name") as HTMLInputElement).value).toBe("My Dipole");
  });
});
