import { beforeEach, describe, expect, it } from "vitest";
import { canonical } from "../lib/blocks";
import { deleteDesign, emptyProgram, freeName, isSaved, readSaved, saveDesign } from "../lib/blockStore";

describe("saved block designs (prototype, this browser only)", () => {
  beforeEach(() => localStorage.clear());

  it("an empty canvas has no blocks and the minimal station", () => {
    const p = emptyProgram("Untitled");
    expect(p.body).toEqual([]);
    expect(p.station).toEqual({ drivers: [{ wire: "feed", at: "centre" }] });
  });

  it("a saved design reads back as the same program, and a copy is a second name", () => {
    const p = emptyProgram("Mine");
    expect(saveDesign(p)).toBe(true);
    expect(canonical(readSaved()["Mine"])).toBe(canonical(p));
    expect(isSaved(p, readSaved())).toBe(true);
    expect(isSaved({ ...p, freq_mhz: 7.1 }, readSaved())).toBe(false);
    expect(freeName("Mine", readSaved())).toBe("Mine 2");
    saveDesign({ ...p, name: "Mine copy" });
    expect(Object.keys(readSaved()).sort()).toEqual(["Mine", "Mine copy"]);
  });

  it("deleting a name leaves the others", () => {
    saveDesign(emptyProgram("A"));
    saveDesign(emptyProgram("B"));
    deleteDesign("A");
    expect(Object.keys(readSaved())).toEqual(["B"]);
  });

  it("unreadable storage reads as nothing saved", () => {
    localStorage.setItem("antennaknobs.blocks.designs.v1", "not json");
    expect(readSaved()).toEqual({});
  });
});
