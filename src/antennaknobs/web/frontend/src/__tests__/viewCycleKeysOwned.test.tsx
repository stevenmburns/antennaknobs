// The session's ↑/↓ view cycling leaves alone a key something else took: a
// chord (Alt+↑ moves a block in Design with blocks), a key already handled
// (defaultPrevented), and anything inside an element marked data-own-arrows.
// Steve 2026-11-29: Alt+↑ in the block editor flipped the view and the
// half-built design went with it.
import { describe, it, expect } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { type View } from "../lib/view";
import { useViewState } from "../components/session/useViewState";
import { servedViewDefaults } from "./designSessionHarness";

const PINS: View[] = ["antenna", "azimuth", "elevation", "zparam"];

function hook() {
  return renderHook(() =>
    useViewState({ ...servedViewDefaults(), currentExample: undefined, active: true, pinned: PINS }),
  );
}

function press(init: KeyboardEventInit, target: HTMLElement = document.body, handled = false) {
  act(() => {
    const e = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init });
    if (handled) e.preventDefault();
    target.dispatchEvent(e);
  });
}

describe("view cycling keys", () => {
  it("a bare ↓ still cycles", () => {
    const { result } = hook();
    const was = result.current.view;
    press({ key: "ArrowDown" });
    expect(result.current.view).not.toBe(was);
  });

  it.each([{ altKey: true }, { ctrlKey: true }, { metaKey: true }, { shiftKey: true }])(
    "a chord does not cycle: %o",
    (mods) => {
      const { result } = hook();
      const was = result.current.view;
      press({ key: "ArrowDown", ...mods }); // once: ↑ then ↓ would come back
      expect(result.current.view).toBe(was);
    },
  );

  it("a key already handled does not cycle", () => {
    const { result } = hook();
    const was = result.current.view;
    press({ key: "ArrowDown" }, document.body, true);
    expect(result.current.view).toBe(was);
  });

  it("a key inside data-own-arrows does not cycle", () => {
    const { result } = hook();
    const owner = document.createElement("div");
    owner.setAttribute("data-own-arrows", "");
    const inner = document.createElement("div");
    owner.appendChild(inner);
    document.body.appendChild(owner);
    const was = result.current.view;
    press({ key: "ArrowDown" }, inner);
    expect(result.current.view).toBe(was);
    owner.remove();
  });
});
