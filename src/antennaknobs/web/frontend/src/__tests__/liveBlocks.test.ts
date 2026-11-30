// The block program being built (Steve, 2026-11-29): once it compiles it is
// a design key, `blocks.<hash12>`, and it rides every request for that key
// as `_blocks` through the seams an opened deck's `_deck` uses (lib/decks.ts).
// Its knobs on the next key: carryMovedKnobs (lib/params.ts).
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  MAX_BLOCK_DESIGNS,
  blockDesignFor,
  clearBlockDesigns,
  deckTitleFor,
  ensureDeckTransport,
  liveBlockDesigns,
  rememberBlockDesign,
  withDeck,
  withDeckBody,
  type LiveBlocksDesign,
} from "../lib/decks";
import { carryMovedKnobs } from "../lib/params";
import type { SolveRequest } from "../lib/api";
import { solveSignature } from "../lib/solveSignature";
import { HARNESS_EXAMPLE } from "./designSessionHarness";

const KEY = "blocks.0123456789ab";
const PROGRAM = { block: "design", name: "My Dipole", freq_mhz: 14.2, body: [] };
const design = (key = KEY, name = "My Dipole"): LiveBlocksDesign => ({
  key,
  program: { ...PROGRAM, name },
  example: { ...HARNESS_EXAMPLE, name: key, label: name, blocks: true },
});

afterEach(() => {
  clearBlockDesigns();
  vi.unstubAllGlobals();
});

describe("a block design rides its requests", () => {
  it("withDeck adds the program as _blocks for its key, and nothing else", () => {
    rememberBlockDesign(design(), "s1");
    expect(withDeck({ geometry: KEY, freq: 14 })).toEqual({ geometry: KEY, freq: 14, _blocks: design().program });
    expect(withDeck({ geometry: "dipoles.invvee" })).toEqual({ geometry: "dipoles.invvee" });
    // A key this page never registered goes as it is: the server says it is missing.
    expect(withDeck({ geometry: "blocks.ffffffffffff" })).toEqual({ geometry: "blocks.ffffffffffff" });
  });

  it("withDeckBody adds it to a JSON body string", () => {
    rememberBlockDesign(design(), "s1");
    const out = JSON.parse(String(withDeckBody(JSON.stringify({ geometry: KEY }))));
    expect(out._blocks).toEqual(design().program);
  });

  it("the wrapped fetch carries it on a POST naming the key", async () => {
    const seen: string[] = [];
    vi.stubGlobal("fetch", async (_u: string, init?: RequestInit) => {
      seen.push(String(init?.body));
      return new Response("{}");
    });
    rememberBlockDesign(design(), "s1"); // wraps fetch
    ensureDeckTransport(); // idempotent
    await fetch("/geometry", { method: "POST", body: JSON.stringify({ geometry: KEY }) });
    await fetch("/geometry", { method: "POST", body: JSON.stringify({ geometry: "dipoles.invvee" }) });
    expect(JSON.parse(seen[0])._blocks).toEqual(design().program);
    expect(JSON.parse(seen[1])._blocks).toBeUndefined();
  });

  it("is transport only: the solve signature leaves it out", () => {
    expect(solveSignature({ geometry: KEY, _blocks: PROGRAM } as unknown as SolveRequest)).toBe(
      solveSignature({ geometry: KEY } as unknown as SolveRequest),
    );
  });
});

describe("the store", () => {
  it("lists each session's current program, and keeps older ones for transport", () => {
    rememberBlockDesign(design("blocks.aaaaaaaaaaaa", "A"), "s1");
    rememberBlockDesign(design("blocks.bbbbbbbbbbbb", "B"), "s1");
    rememberBlockDesign(design("blocks.cccccccccccc", "C"), "s2");
    expect(liveBlockDesigns().map((d) => d.key)).toEqual(["blocks.bbbbbbbbbbbb", "blocks.cccccccccccc"]);
    expect(blockDesignFor("blocks.aaaaaaaaaaaa")).toBeDefined();
  });

  it("drops the oldest past the cap, never a session's current one", () => {
    rememberBlockDesign(design("blocks.000000000000", "first"), "s2");
    for (let i = 1; i <= MAX_BLOCK_DESIGNS + 2; i++) {
      rememberBlockDesign(design(`blocks.${String(i).padStart(12, "0")}`, `v${i}`), "s1");
    }
    expect(blockDesignFor("blocks.000000000000")).toBeDefined(); // s2's current
    expect(blockDesignFor("blocks.000000000001")).toBeUndefined();
  });

  it("the picker's hover names it and says it is unsaved", () => {
    rememberBlockDesign(design(), "s1");
    expect(deckTitleFor(KEY)).toBe("My Dipole (unsaved, in Design with blocks)");
    expect(deckTitleFor("dipoles.invvee")).toBeUndefined();
  });
});

describe("the knobs of the next program", () => {
  it("keep a moved value whose name and default are unchanged; take the rest new", () => {
    const fromSeed = { design_freq: 14.2, freq: 14.2, base: 7, length_factor: 0.967, gone: 1 };
    const from = { design_freq: 14.2, freq: 14.3, base: 9, length_factor: 1.01, gone: 2 };
    // The edit changed base's default, renamed length_factor, kept freq.
    const seed = { design_freq: 14.2, freq: 14.2, base: 8, lf: 0.967 };
    expect(carryMovedKnobs(seed, from, fromSeed)).toEqual({ design_freq: 14.2, freq: 14.3, base: 8, lf: 0.967 });
    expect(carryMovedKnobs(seed, undefined, undefined)).toBe(seed);
  });
});
