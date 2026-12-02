// AK#2399: the station authored in the blocks view's pane. An Antenna /
// Station switch beside 3-D / Python; Station is the rail for the program on
// screen (its antenna registered as a design of its own, the session's
// request on it), rail A being the program's `station.chain`. A rail edit is
// a program edit, undone like any other, and a reopened program's chain is
// back on the rail. Over a stubbed /blocks and /station.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BlocksView } from "../components/results/BlocksPanel";
import type { SolveRequest } from "../lib/api";
import { antennaProgram, canonical, programChain, withChain, type Program } from "../lib/blocks";

const COAX = { version: 1, rig: "rig", items: [{ kind: "cable", cable: "RG-8X", length_m: 17.5 }] };
const BALUN = { kind: "balun", n: 1, lmag_uH: 12, qlmag: 80 };

const BASE: Program = {
  block: "design",
  schema: 1,
  name: "Test Dipole",
  freq_mhz: 21.2,
  params: [{ name: "arm", value: 3.3, unit: "m" }],
  body: [
    {
      block: "move",
      id: "mast",
      by: [0, 0, 9],
      body: [
        { block: "wire_y", id: "left", from: "-arm", to: -0.05 },
        { block: "wire_y", id: "right", from: 0.05, to: "arm" },
        { block: "wire_y", id: "feed", from: -0.05, to: 0.05, name: "feed" },
      ],
    },
  ],
  station: { drivers: [{ wire: "feed", at: "centre" }] },
};
const WITH_COAX: Program = { ...BASE, station: { drivers: BASE.station!.drivers, chain: COAX } };

type Call = { url: string; body: unknown };
type RailBody = { request: Record<string, unknown>; rails: ({ items: { kind: string }[] } | null)[] };

function json(status: number, body: unknown): Response {
  return { ok: status < 400, status, statusText: "OK", json: async () => body } as unknown as Response;
}

const label = (it: { kind: string; cable?: string }) => (it.kind === "cable" ? `${it.cable} coax` : it.kind);

/** /station/render as the server answers it: each rail's chain back, one
 *  chip per item. */
function railFor(chain: { version?: number; rig?: string; items: { kind: string }[] }) {
  return {
    chain: { version: 1, rig: "rig", ...chain },
    python: "class Builder(Antenna): ...",
    changed: [],
    chips: chain.items.map((it) => ({ label: label(it), kind: it.kind, series: true, a: "rig", b: "feed", name: null })),
    spans: chain.items.map((_it, i) => [i, i]),
    nodes: ["rig", "feed"],
    advisories: [],
    z_re: 48,
    z_im: 2,
    swr: 1.1,
    loss_db: 0.4,
    p_ant_w: 91,
    probes: [],
    budget: [],
    tuner: [],
    tuner_advisories: [],
    svg: null,
    svg_reason: "no drawing in tests",
  };
}

/** Stubbed /blocks and /station; `open` is what /blocks/open answers. Every
 *  call is recorded. */
function stub(open?: Program) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined;
    calls.push({ url, body });
    if (url.startsWith("/blocks/render")) {
      const p = (body as { program: Program }).program;
      const items = p.station?.chain?.items ?? [];
      const spans: Record<string, [number, number]> = { feed: [1, 1] };
      items.forEach((_it, i) => (spans[`/station/chain/items/${i}`] = [3 + i, 3 + i]));
      const lines = ["class Antenna(AntennaBuilder):", "    st.wire_y(-0.05, 0.05, ex=1 + 0j)", "class Builder(Antenna):"];
      return json(200, { errors: [], python: [...lines, ...items.map((it) => `    # ${label(it)}`)].join("\n"), spans });
    }
    if (url.startsWith("/blocks/solve"))
      return json(200, { errors: [], z_re: 72, z_im: 1, swr: 1.4, z_ref: 50, freq_mhz: 21.2, wires: 3, ms: 5 });
    if (url.startsWith("/blocks/designs")) return json(200, { designs: [] });
    if (url.startsWith("/blocks/open") && open)
      return json(200, { design: "user.kept", file: "kept", name: open.name, state: "blocks", program: open });
    if (url.startsWith("/blocks/design")) {
      const p = (body as { program: Program }).program;
      return json(200, { errors: [], key: `blocks.${canonical(p).length.toString(16).padStart(12, "0")}`, example: {} });
    }
    if (url.startsWith("/station/palette"))
      return json(200, { palette: { balun_1_1: { label: "balun 1:1", kind: "balun" } }, cables: [] });
    if (url.startsWith("/station/render")) {
      const b = body as RailBody;
      return json(200, {
        antenna: { design: "blocks.x", module: "m", feed: "feed", form: "wire", balanced: null, replaced: 0, freq_mhz: 21.2, z_ref: 50 },
        starting_chain: COAX,
        rails: b.rails.map((c) => railFor(c ?? COAX)),
        antenna_solves: 1,
        ms: 2,
      });
    }
    if (url.startsWith("/station/gallery")) {
      const chain = (body as { chain: { items: unknown[] } }).chain;
      return json(200, {
        component: "balun 1:1",
        refusal: null,
        cards: [
          {
            pos: 1,
            where: "at the feed",
            chain: { ...chain, items: [...chain.items, BALUN] },
            advisories: [],
            z_re: 50,
            z_im: 0,
            swr: 1,
            loss_db: 0.5,
            p_ant_w: 90,
            svg: null,
            current: false,
            diff: [],
          },
        ],
        antenna_solves: 1,
      });
    }
    return json(404, { detail: "Not Found" });
  });
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const lastBody = <T,>(calls: Call[], prefix: string) => calls.filter((c) => c.url.startsWith(prefix)).at(-1)?.body as T;
const lastRendered = (calls: Call[]) => lastBody<{ program: Program }>(calls, "/blocks/render").program;
const lastRail = (calls: Call[]) => lastBody<RailBody>(calls, "/station/render");
const chips = () =>
  [...screen.getByLabelText("Station rail").querySelectorAll(".station-chip-body")].map((b) => b.firstChild?.textContent);

async function openStation() {
  fireEvent.click(screen.getByRole("tab", { name: "Station" }));
  await screen.findByLabelText("Station rail", {}, { timeout: 5000 });
}

describe("the Antenna / Station switch", () => {
  it("shows the rail for the program's antenna on the session's request, and the 3-D view again", async () => {
    const calls = stub();
    const session: SolveRequest = { geometry: "blocks.session", solver: "momwire", plane: "feed", n_per_wire: 9 } as unknown as SolveRequest;
    render(<BlocksView initial={WITH_COAX} buildRequest={() => session} />);
    const tabs = within(screen.getByRole("tablist", { name: "Antenna or station" }));
    expect(tabs.getByRole("tab", { name: "Antenna" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: "3-D" })).toBeTruthy();

    await openStation();
    expect(tabs.getByRole("tab", { name: "Station" }).getAttribute("aria-selected")).toBe("true");
    // Beside it, the drawing is the rail; the Python stays the program's.
    expect(screen.getByRole("tab", { name: "Rail" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "3-D" })).toBeNull();

    // The rail's design is the antenna: the program without its chain,
    // registered, and riding the session's request as _blocks.
    const registered = lastBody<{ program: Program }>(calls, "/blocks/design").program;
    expect(canonical(registered)).toBe(canonical(antennaProgram(WITH_COAX)));
    expect(registered.station).toEqual({ drivers: [{ wire: "feed", at: "centre" }] });
    const rail = lastRail(calls);
    expect(rail.request.geometry).toMatch(/^blocks\./);
    expect(rail.request.geometry).not.toBe("blocks.session");
    expect(canonical(rail.request._blocks)).toBe(canonical(registered));
    expect(rail.request.n_per_wire).toBe(9);
    expect("plane" in rail.request).toBe(false);
    // Rail A is the program's chain.
    expect(rail.rails).toEqual([COAX]);
    await waitFor(() => expect(chips()).toEqual(["RG-8X coax"]));
    // The rail's own Python pane and file reader are the Station view's;
    // here the program's Python is the code.
    expect(screen.getAllByLabelText("Generated Python")).toHaveLength(1);
    expect(screen.queryByText(/Read a station file back/)).toBeNull();

    fireEvent.click(tabs.getByRole("tab", { name: "Antenna" }));
    expect(screen.queryByLabelText("Station rail")).toBeNull();
    expect(screen.getByRole("tab", { name: "3-D" })).toBeTruthy();
  });

  it("a program with no chain shows the rig straight onto the antenna", async () => {
    const calls = stub();
    render(<BlocksView initial={BASE} />);
    await openStation();
    expect(lastRail(calls).rails).toEqual([{ version: 1, rig: "rig", items: [] }]);
  });

  it("a chain item selected in the Python lights its box on the rail", async () => {
    stub();
    render(<BlocksView initial={WITH_COAX} />);
    fireEvent.click(screen.getByRole("tab", { name: "Python" }));
    const code = await screen.findByLabelText("Generated Python", {}, { timeout: 5000 });
    await waitFor(() => expect(code.children.length).toBe(4));
    fireEvent.click(code.children[3]);
    expect(code.children[3].className).toContain("lit");
    fireEvent.click(screen.getByRole("tab", { name: "Station" }));
    fireEvent.click(screen.getByRole("tab", { name: "Rail" }));
    await screen.findByLabelText("Station rail", {}, { timeout: 5000 });
    await waitFor(() => expect(document.querySelector(".station-chip.lit")?.textContent).toContain("RG-8X coax"));
  });
});

describe("a rail edit is a program edit", () => {
  it("removing and adding a box change the program, and Undo puts it back", async () => {
    const calls = stub();
    render(<BlocksView initial={WITH_COAX} />);
    await openStation();
    await waitFor(() => expect(chips()).toEqual(["RG-8X coax"]));

    fireEvent.click(screen.getByRole("button", { name: "Remove RG-8X coax" }));
    // No chain left: the station is the driver alone, as if it never had one.
    await waitFor(() => expect(lastRendered(calls).station).toEqual({ drivers: [{ wire: "feed", at: "centre" }] }));
    await waitFor(() => expect(chips()).toEqual([]));

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(lastRendered(calls).station?.chain).toEqual(COAX));
    await waitFor(() => expect(chips()).toEqual(["RG-8X coax"]));
    expect(lastRail(calls).rails).toEqual([COAX]);

    // Through the gallery: the card picked is the program's chain.
    fireEvent.click(screen.getByRole("button", { name: "balun 1:1" }));
    fireEvent.click(await screen.findByText("at the feed", {}, { timeout: 5000 }));
    await waitFor(() => expect(lastRendered(calls).station?.chain?.items).toEqual([...COAX.items, BALUN]));
    await waitFor(() => expect(chips()).toEqual(["RG-8X coax", "balun"]));

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(lastRendered(calls).station?.chain).toEqual(COAX));
    fireEvent.click(screen.getByRole("button", { name: "Redo" }));
    await waitFor(() => expect(lastRendered(calls).station?.chain?.items).toHaveLength(2));
  });

  it("rail B is a comparison: editing it leaves the program alone", async () => {
    const calls = stub();
    render(<BlocksView initial={WITH_COAX} />);
    await openStation();
    await waitFor(() => expect(chips()).toEqual(["RG-8X coax"]));
    const renders = calls.filter((c) => c.url.startsWith("/blocks/render")).length;
    fireEvent.click(screen.getByText("+ B (a copy of A)"));
    await waitFor(() => expect(lastRail(calls).rails).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "Remove RG-8X coax" }));
    await waitFor(() => expect(lastRail(calls).rails[1]?.items).toEqual([]));
    expect(calls.filter((c) => c.url.startsWith("/blocks/render")).length).toBe(renders);
    // Keeping B makes it the program's chain.
    fireEvent.click(screen.getByText("Keep only B"));
    await waitFor(() => expect(lastRendered(calls).station?.chain).toBeUndefined());
  });
});

describe("a reopened program", () => {
  it("puts its saved chain back on the rail", async () => {
    const calls = stub(WITH_COAX);
    render(<BlocksView design="user.kept" />);
    expect(await screen.findByText(/kept\.py/, {}, { timeout: 5000 })).toBeTruthy();
    await openStation();
    expect(lastRail(calls).rails).toEqual([COAX]);
    await waitFor(() => expect(chips()).toEqual(["RG-8X coax"]));
  });
});

describe("the chain in the program", () => {
  it("an empty chain is no chain, and a chain of the wrong shape is the server's error, not a crash", () => {
    expect(withChain(WITH_COAX, { version: 1, rig: "rig", items: [] })).toEqual(BASE);
    expect(withChain(BASE, null)).toEqual(BASE);
    // A program with no station gets none from taking a chain off.
    const noStation: Program = { block: "design", name: "bare", freq_mhz: 7.1, body: [] };
    expect(antennaProgram(noStation)).toBe(noStation);
    const bad = { ...BASE, station: { drivers: BASE.station!.drivers, chain: "coax" } } as unknown as Program;
    expect(programChain(bad)).toBeNull();
    expect(programChain(WITH_COAX)).toEqual(COAX);
  });
});
