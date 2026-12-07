// AK#2141: the gear menu's "fix the outer ring" control.
import { describe, it, expect, afterEach, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { mountReady } from "./designSessionHarness";
import {
  DEFAULT_FIXED_RIM_DBI,
  getFixedRim,
  setFixedRim,
} from "../lib/patternScale";

afterEach(() => {
  vi.unstubAllGlobals();
  setFixedRim({ enabled: false, dbi: DEFAULT_FIXED_RIM_DBI });
  localStorage.clear();
});

const openGear = () => fireEvent.click(screen.getByLabelText("Tools menu"));
const box = () => screen.getByLabelText("fix the outer ring") as HTMLInputElement;
const field = () => screen.getByLabelText("fixed outer ring dBi") as HTMLInputElement;

describe("the fix-the-outer-ring control", () => {
  it("is off by default, pins on tick, and takes a typed dBi", async () => {
    await mountReady();
    openGear();
    expect(box().checked).toBe(false);
    expect(getFixedRim()).toBeNull();
    fireEvent.click(box());
    expect(getFixedRim()).toBe(DEFAULT_FIXED_RIM_DBI);
    fireEvent.change(field(), { target: { value: "14.5" } });
    expect(getFixedRim()).toBe(14.5);
    fireEvent.click(box());
    expect(getFixedRim()).toBeNull();
  });

  it("refuses a non-numeric or out-of-range entry and keeps the last good rim", async () => {
    await mountReady();
    openGear();
    fireEvent.click(box());
    fireEvent.change(field(), { target: { value: "12" } });
    fireEvent.change(field(), { target: { value: "abc" } });
    expect(getFixedRim()).toBe(12);
    expect(field().getAttribute("aria-invalid")).toBe("true");
    fireEvent.change(field(), { target: { value: "99" } });
    expect(getFixedRim()).toBe(12);
    fireEvent.blur(field());
    expect(field().value).toBe("12");
  });
});
