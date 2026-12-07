import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  DEFAULT_FIXED_RIM_DBI,
  FIXED_RIM_KEY,
  getFixedRim,
  getFixedRimState,
  loadRim,
  parseRimDbi,
  rimClampNote,
  setFixedRim,
} from "../lib/patternScale";
import { cutDbiTop, cutDbiToFrac, cutProjection, cutRings } from "../lib/refine";

// AK#2141: the fixed outer ring.

describe("cutDbiTop with a fixed rim", () => {
  it("is the rim on every scale, whatever the peaks", () => {
    for (const scale of ["arrl", "eznec", "linear"] as const) {
      expect(cutDbiTop([3, 12.3], scale, 10)).toBe(10);
      expect(cutDbiTop([], scale, -5)).toBe(-5);
    }
  });
  it("is unchanged with the pin off (null or absent)", () => {
    expect(cutDbiTop([8.47], "arrl", null)).toBe(8.47);
    expect(cutDbiTop([8.47], "linear", null)).toBe(11);
    expect(cutDbiTop([12.3], "linear")).toBe(14);
  });
  it("ARRL rings stay 3/6/10.. dB below the rim, and the rim reads the fixed dBi", () => {
    const rings = cutRings(cutDbiTop([12.3], "arrl", 10), "arrl");
    expect(rings[0]).toEqual({ dbi: 10, label: "10.0 dBi" });
    expect(rings[1].dbi).toBe(7);
  });
  it("a lobe above the rim draws on it and is marked clamped", () => {
    expect(cutDbiToFrac(10, "arrl")(12.3)).toBe(1);
    expect(cutDbiToFrac(10, "linear")(12.3)).toBe(1);
    const pts = cutProjection([12.3, 5], undefined, 10, "arrl");
    expect(pts[0].clamped).toBe(true);
    expect(pts[1].clamped).toBeUndefined();
  });
});

describe("rimClampNote", () => {
  it("names the peak above the fixed rim", () => {
    expect(rimClampNote([5, 12.3], 10)).toBe("peak 12.3 dBi above the fixed 10 dBi rim");
  });
  it("is null when pin off, nothing above, or no finite peak", () => {
    expect(rimClampNote([12.3], null)).toBeNull();
    expect(rimClampNote([9.9, 10], 10)).toBeNull();
    expect(rimClampNote([Number.NaN], 10)).toBeNull();
  });
});

describe("parseRimDbi", () => {
  it("accepts numbers in range and refuses the rest", () => {
    expect(parseRimDbi("10")).toBe(10);
    expect(parseRimDbi(" -30 ")).toBe(-30);
    expect(parseRimDbi("40")).toBe(40);
    for (const bad of ["", "abc", "41", "-31", "1e9", "NaN", "Infinity"])
      expect(parseRimDbi(bad)).toBeNull();
  });
});

describe("the stored pin", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => {
    setFixedRim({ enabled: false, dbi: DEFAULT_FIXED_RIM_DBI });
    localStorage.clear();
  });

  it("is off by default and stores nothing", () => {
    expect(getFixedRim()).toBeNull();
    expect(localStorage.getItem(FIXED_RIM_KEY)).toBeNull();
  });
  it("round-trips, and keeps the value while unpinned", () => {
    setFixedRim({ enabled: true, dbi: 12 });
    expect(getFixedRim()).toBe(12);
    expect(JSON.parse(localStorage.getItem(FIXED_RIM_KEY)!)).toEqual({
      enabled: true,
      dbi: 12,
    });
    setFixedRim({ enabled: false });
    expect(getFixedRim()).toBeNull();
    expect(getFixedRimState().dbi).toBe(12);
  });
  it("ignores an out-of-range or non-finite value", () => {
    setFixedRim({ enabled: true, dbi: 12 });
    setFixedRim({ dbi: 99 });
    setFixedRim({ dbi: Number.NaN });
    expect(getFixedRim()).toBe(12);
  });
  it("reads garbage in storage as off, and a good record back", () => {
    for (const raw of ["junk", "null", '{"enabled":true,"dbi":"x"}', '{"enabled":true,"dbi":500}']) {
      localStorage.setItem(FIXED_RIM_KEY, raw);
      expect(loadRim().enabled).toBe(false);
    }
    localStorage.setItem(FIXED_RIM_KEY, '{"enabled":true,"dbi":-3}');
    expect(loadRim()).toEqual({ enabled: true, dbi: -3 });
  });
  it("survives storage that throws", () => {
    const orig = Storage.prototype.setItem;
    Storage.prototype.setItem = () => {
      throw new Error("blocked");
    };
    try {
      setFixedRim({ enabled: true, dbi: 15 });
      expect(getFixedRim()).toBe(15);
    } finally {
      Storage.prototype.setItem = orig;
    }
  });
});
