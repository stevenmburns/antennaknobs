import {
  DIALECTS,
  DIALECT_LABEL,
  isDialect,
  LINE_LOSS_LABEL,
  LINE_LOSS_LAWS,
  MAX_SHARE_CHARS,
  shareable,
  type Dialect,
  type LineLossLaw,
  type OpenedDeck,
} from "../../lib/decks";

// The opened-deck notices (lib/decks.ts): a deck that did not open, in the
// server's own words, and a deck that opened but is too long for the page's
// link to carry, so the link cannot share it (it still works in this page).
// And the dialect an opened .nec deck is read in (NEC-2 / NEC-4 / NEC-5):
// detected ("auto") unless
// the reader chooses one, which re-opens the deck read that way (the design
// note above the knobs says what it was read as, and why).
// And, for an .ez with a lossy line, the law its loss follows (AK#1973): ∝ √f
// unless the reader holds the line at the model frequency.
export function DeckNotice({
  deck,
  error,
  onDismissError,
  onReadAs,
  onLineLoss,
  onAcceptReading,
}: {
  /** The opened deck the session is on, or null. */
  deck: OpenedDeck | null;
  /** Why the last deck the user opened did not open, or null. */
  error: string | null;
  onDismissError: () => void;
  /** Re-open the deck read in `dialect` (null: detect it). */
  onReadAs?: (dialect: Dialect | null) => void;
  /** Re-open the deck with its lossy lines following `law`. */
  onLineLoss?: (law: LineLossLaw) => void;
  /** Open the refused .ez again with the reading the refusal names
   *  (AK#2173); absent when the refusal offers none. */
  onAcceptReading?: () => void;
}) {
  const tooLong = deck !== null && !shareable(deck);
  const readAs = deck?.readAs ?? null;
  // An EZNEC .ez takes the same choice (AK#2173): where its sources and
  // loads sit, which the file's engine setting decides when not chosen.
  const isEz = deck !== null && /\.ez$/i.test(deck.name);
  const isNec = deck !== null && (/\.nec$/i.test(deck.name) || isEz);
  // AK#2397: an untagged deck (nothing in it says NEC-2 or NEC-5) still reads
  // as NEC-2, and the server offers its NEC-5 reading when it has one; the
  // offer stands only while the reader has chosen nothing.
  const offered = readAs?.offer;
  const offer = !isEz && deck !== null && !deck.dialect && isDialect(offered) ? offered : null;
  return (
    <>
      {deck && readAs && isNec && onReadAs && (
        <div className="deck-dialect">
          <label>
            Read as{" "}
            <select
              aria-label="read the deck as"
              value={deck.dialect ?? "auto"}
              title="Which NEC dialect the deck is read in: NEC-2 and NEC-4 put sources and loads at segment centres, NEC-5 at segment ends"
              onChange={(e) => onReadAs(isDialect(e.target.value) ? e.target.value : null)}
            >
              <option value="auto">
                {isEz
                  ? "auto (as the file says)"
                  : `auto (${readAs.detected ? DIALECT_LABEL[readAs.detected] : "refused"})`}
              </option>
              {DIALECTS.map((d) => (
                <option key={d} value={d}>
                  {DIALECT_LABEL[d]}
                </option>
              ))}
            </select>
          </label>
          {offer && (
            <div className="deck-dialect-offer" role="status" aria-label="Dialect offer">
              Nothing in this deck says its dialect, so it is read as NEC-2.{" "}
              <button
                type="button"
                title={`Re-open the deck read as ${DIALECT_LABEL[offer]}: sources and loads at segment ends, as EZNEC writes them`}
                onClick={() => onReadAs(offer)}
              >
                Open as {DIALECT_LABEL[offer]}?
              </button>
            </div>
          )}
        </div>
      )}
      {deck?.lineLoss && onLineLoss && (
        <div className="deck-dialect">
          <label>
            Lossy lines{" "}
            <select
              aria-label="lossy lines"
              value={deck.lineLoss}
              title="How a lossy line changes with frequency: its loss ∝ √f from the line's loss frequency, or the whole line held at the model frequency, as an exported .nec has it. The two agree at the model frequency"
              onChange={(e) => onLineLoss(e.target.value === "held" ? "held" : "sqrt")}
            >
              {LINE_LOSS_LAWS.map((l) => (
                <option key={l} value={l}>
                  {LINE_LOSS_LABEL[l]}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
      {error && (
        <div className="settings-notice" role="alert" aria-label="Deck problem">
          <span>
            <strong>deck:</strong> {error}
          </span>
          {onAcceptReading && (
            <button
              type="button"
              className="deck-accept-reading"
              title="Open this file again, taking the reading named above; the design's notes list it"
              onClick={onAcceptReading}
            >
              Open with this reading
            </button>
          )}
          <button type="button" aria-label="Dismiss the deck notice" onClick={onDismissError}>
            ×
          </button>
        </div>
      )}
      {tooLong && (
        <div className="settings-notice" role="status" aria-label="Deck link">
          <span>
            <strong>{deck.name}</strong> is open in this page, but it is too long to share in a
            link ({Math.ceil(deck.z.length / 1024)} KB compressed; a link carries up to{" "}
            {Math.floor(MAX_SHARE_CHARS / 1000)} KB). To share it, send the file.
          </span>
        </div>
      )}
    </>
  );
}
