// Pins the Current along wire view's fetch discipline (src/components/
// session/useCurrentAlong.ts, AK#2467): the solve response never carries the
// currents, so the view asks POST /current_along once per solve, only while it
// is on the stage, after the debounce; a new solve keeps the last curves up
// (stale) until its own land; a moved or superseded answer is no answer; a
// design switch drops them; a failed fetch is said, not waited on.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useCurrentAlong } from "../components/session/useCurrentAlong";
import type { SolveRequest } from "../lib/api";

const REQ = { geometry: "dipoles.invvee", solver: "momwire" } as unknown as SolveRequest;

let fetchMock: ReturnType<typeof vi.fn>;
let reply: ((body: Record<string, unknown>) => { ok: boolean; status?: number; body?: unknown }) | null;

beforeEach(() => {
  vi.useFakeTimers();
  reply = null;
  fetchMock = vi.fn((_url: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    const r = reply?.(body) ?? {
      ok: true,
      body: { solve_id: body.solve_id, current_along: { refused: `currents of ${body.solve_id}` } },
    };
    return Promise.resolve({ ok: r.ok, status: r.status ?? 200, json: () => Promise.resolve(r.body) });
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

type Props = { active: boolean; geometry: string; solveId: string | null };
const BASE: Props = { active: true, geometry: "dipoles.invvee", solveId: "s1" };

function renderAlong(initial: Partial<Props> = {}) {
  return renderHook((p: Props) => useCurrentAlong({ ...p, buildRequest: () => REQ }), {
    initialProps: { ...BASE, ...initial },
  });
}

async function settle() {
  await act(async () => {
    vi.advanceTimersByTime(250);
    for (let i = 0; i < 5; i++) await Promise.resolve();
  });
}

const shown = (p: unknown) => (p && typeof p === "object" && "refused" in p ? p.refused : null);

describe("useCurrentAlong", () => {
  it("asks nothing while the view is not on the stage", async () => {
    const { result } = renderAlong({ active: false });
    await settle();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(result.current.loading).toBe(false);
  });

  it("asks once per solve, after the debounce, naming the solve, and says it is reading meanwhile", async () => {
    const { result, rerender } = renderAlong();
    expect(result.current.loading).toBe(true);
    await act(async () => {
      vi.advanceTimersByTime(200);
    });
    expect(fetchMock).not.toHaveBeenCalled();
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/current_along");
    expect(JSON.parse(String(init.body))).toMatchObject({ geometry: "dipoles.invvee", solve_id: "s1" });
    expect(shown(result.current.payload)).toBe("currents of s1");
    expect(result.current.loading).toBe(false);

    rerender({ ...BASE });
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // The next solve: the last curves stay up, stale, until its own land.
    rerender({ ...BASE, solveId: "s2" });
    expect(result.current.stale).toBe(true);
    expect(result.current.loading).toBe(true);
    expect(shown(result.current.payload)).toBe("currents of s1");
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(shown(result.current.payload)).toBe("currents of s2");
    expect(result.current.stale).toBe(false);
  });

  it("takes no moved or superseded answer, nor another solve's", async () => {
    reply = (b) => ({ ok: true, body: { solve_id: b.solve_id, moved: true } });
    const { result, rerender } = renderAlong();
    await settle();
    expect(result.current.payload).toBeNull();
    reply = () => ({ ok: true, body: { superseded: true } });
    rerender({ ...BASE, solveId: "s2" });
    await settle();
    expect(result.current.payload).toBeNull();
    reply = () => ({ ok: true, body: { solve_id: "other", current_along: { refused: "x" } } });
    rerender({ ...BASE, solveId: "s3" });
    await settle();
    expect(result.current.payload).toBeNull();
  });

  it("drops another design's curves at once", async () => {
    const { result, rerender } = renderAlong();
    await settle();
    expect(result.current.payload).not.toBeNull();
    rerender({ active: true, geometry: "dipoles.other", solveId: null });
    expect(result.current.payload).toBeNull();
  });

  it("says a failed fetch, and does not ask again for that solve", async () => {
    reply = () => ({ ok: false, status: 500 });
    const { result } = renderAlong();
    await settle();
    expect(result.current.error).toMatch(/server answered 500/);
    expect(result.current.loading).toBe(false);
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
