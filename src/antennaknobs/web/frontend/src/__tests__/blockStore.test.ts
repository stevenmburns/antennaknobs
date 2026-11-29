import { describe, expect, it } from "vitest";
import { emptyProgram, FILE_RE, fileStem, freeName } from "../lib/blockStore";

describe("naming and starting block designs", () => {
  it("an empty canvas has no blocks and the minimal station", () => {
    const p = emptyProgram("Untitled");
    expect(p.body).toEqual([]);
    expect(p.station).toEqual({ drivers: [{ wire: "feed", at: "centre" }] });
  });

  it("a design's name suggests a file name the server accepts", () => {
    expect(fileStem("My Dipole")).toBe("my_dipole");
    expect(fileStem("2-el Yagi (20 m)")).toBe("blocks_2_el_yagi_20_m");
    expect(fileStem("Hentenna")).toBe("hentenna");
    expect(fileStem("Ω loop")).toBe("loop");
    expect(fileStem("x".repeat(80))).toHaveLength(64);
    for (const n of ["My Dipole", "2-el Yagi (20 m)", "Ω loop", "_x_", "x".repeat(80)])
      expect(FILE_RE.test(fileStem(n))).toBe(true);
  });

  it("a name already taken gets a number", () => {
    expect(freeName("dipole", [])).toBe("dipole");
    expect(freeName("dipole", ["dipole", "dipole_2"])).toBe("dipole_3");
  });
});
