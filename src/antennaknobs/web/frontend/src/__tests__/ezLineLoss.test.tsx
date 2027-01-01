// The law an .ez's lossy lines follow (AK#1973): the control is there only
// for a deck with such a line, the choice rides every request for the deck,
// and the link carries it only when it is not the default.
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { clearDecks, deckPayload, deckTitle, openDeck, type OpenedDeck } from "../lib/decks";
import { linkSearch, parseDeepLink } from "../lib/deepLink";
import { DeckNotice } from "../components/session/DeckNotice";
import { HARNESS_EXAMPLE } from "./designSessionHarness";

const KEY = "deck.0123456789ab";
const DECK: OpenedDeck = { key: KEY, name: "a.ez", z: "zz", example: HARNESS_EXAMPLE, lineLoss: "sqrt" };

afterEach(() => {
  clearDecks();
  vi.unstubAllGlobals();
});

const notice = (deck: OpenedDeck, onLineLoss = vi.fn()) => {
  render(<DeckNotice deck={deck} error={null} onDismissError={() => {}} onLineLoss={onLineLoss} />);
  return onLineLoss;
};

describe("the control", () => {
  it("shows the law that ran, both choices by name, and asks for the other", () => {
    const onLineLoss = notice(DECK);
    const select = screen.getByLabelText("lossy lines") as HTMLSelectElement;
    expect(select.value).toBe("sqrt");
    expect([...select.options].map((o) => o.text)).toEqual(["loss ∝ √f", "held at the model frequency"]);
    fireEvent.change(select, { target: { value: "held" } });
    expect(onLineLoss).toHaveBeenCalledWith("held");
  });

  it("goes back to the default", () => {
    const onLineLoss = notice({ ...DECK, line_loss: "held", lineLoss: "held" });
    fireEvent.change(screen.getByLabelText("lossy lines"), { target: { value: "sqrt" } });
    expect(onLineLoss).toHaveBeenCalledWith("sqrt");
  });

  it("is absent for a deck with no lossy line", () => {
    notice({ ...DECK, lineLoss: null });
    expect(screen.queryByLabelText("lossy lines")).toBeNull();
  });
});

describe("the choice travels", () => {
  it("on every request for the deck, only when it is not the default", () => {
    expect(deckPayload({ name: "a.ez", z: "zz", line_loss: "held" })).toEqual({
      name: "a.ez",
      z: "zz",
      line_loss: "held",
    });
    expect(deckPayload(DECK)).toEqual({ name: "a.ez", z: "zz" });
    expect(deckTitle({ name: "a.ez", z: "zz", line_loss: "held" })).toContain("held at the model frequency");
  });

  it("in the link, and an old link has none", () => {
    const state = { design: KEY, variant: null, analysis: null, view: null };
    const s = linkSearch("?line_loss=held", { ...state, deck: { z: "zz", name: "a.ez", line_loss: "held" } });
    expect(new URLSearchParams(s).get("line_loss")).toBe("held");
    expect(parseDeepLink(s)!.deck).toEqual({ z: "zz", name: "a.ez", line_loss: "held" });
    expect(linkSearch(s, { ...state, deck: { z: "zz", name: "a.ez" } })).not.toContain("line_loss");
    expect(parseDeepLink("?deck=zz&name=a.ez")!.deck).toEqual({ z: "zz", name: "a.ez" });
    expect(parseDeepLink("?deck=zz&name=a.ez&line_loss=linear")!.deck).toEqual({ z: "zz", name: "a.ez" });
  });

  it("and the server's answer says which law ran", async () => {
    const reply = { key: KEY, example: HARNESS_EXAMPLE, line_loss: "held" };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(reply), { status: 200 })));
    expect((await openDeck({ name: "a.ez", z: "zz", line_loss: "held" })).lineLoss).toBe("held");
  });
});
