import { useEffect, useState } from "react";
import type { SolveRequest } from "../../lib/api";
import type {
  CurrentAlongPayload,
  CurrentAlongReply,
  CurrentAlongViewData,
} from "../../lib/currentAlong";
import { apiFetch } from "../../lib/pin";

// The Current along wire view's data (AK#2467), fetched per SOLVE from POST
// /current_along and only while the view is on the stage: the payload is kept
// out of the solve response (it runs to most of a MB on a many-wire design,
// and the app re-solves on every knob move), and the server keeps it under the
// solve_id, so the ask is a lookup. Debounced like the Files view's: a drag
// lands a solve per tick and only the one it settles on is worth a fetch.
//
// Stale policy, the Files view's: a new solve keeps the previous curves up,
// flagged stale, until its own land; a design switch drops them, as another
// antenna's currents on screen are misinformation. A `moved` or `superseded`
// answer is no answer: the newer solve brings its own solve_id and asks.
export function useCurrentAlong({
  active,
  geometry,
  solveId,
  buildRequest,
  context = null,
}: {
  active: boolean;
  geometry: string;
  /** solve_id of the solve on screen when it is THIS design's; null while
   *  one is in flight. */
  solveId: string | null;
  buildRequest: () => SolveRequest;
  /** The slot and density of the solve on screen, as the session spells
   *  them; kept with that solve's curve. */
  context?: string | null;
}): CurrentAlongViewData {
  const [got, setGot] = useState<{
    geometry: string;
    solveId: string;
    payload: CurrentAlongPayload;
    context: string | null;
  } | null>(null);
  const [error, setError] = useState<{ solveId: string; text: string } | null>(null);
  // Only this solve's failure: the next solve asks again.
  const failed = error !== null && error.solveId === solveId ? error : null;
  const have = got?.solveId ?? null;

  useEffect(() => {
    if (!active || !solveId || have === solveId || failed) return;
    const controller = new AbortController();
    const asked = context;
    const t = setTimeout(() => {
      apiFetch("/current_along", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...buildRequest(), solve_id: solveId }),
        signal: controller.signal,
      })
        .then(async (r) => {
          if (controller.signal.aborted) return;
          if (!r.ok) {
            setError({ solveId, text: `The currents could not be fetched (the server answered ${r.status}).` });
            return;
          }
          const data = (await r.json()) as CurrentAlongReply;
          if (
            controller.signal.aborted ||
            data.moved ||
            data.superseded ||
            data.solve_id !== solveId ||
            !data.current_along
          ) {
            return;
          }
          setError(null);
          setGot({ geometry, solveId, payload: data.current_along, context: asked });
        })
        .catch(() => {});
    }, 250);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
    // buildRequest is a plain closure over the session's live state (not
    // memoized); solveId is the real signature of what is on screen.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, solveId, have, geometry, failed]);

  const shown = got && got.geometry === geometry ? got : null;
  return {
    payload: shown?.payload ?? null,
    solveId: shown?.solveId ?? null,
    // From the solve's landing to its payload's, debounce included; a failed
    // fetch is an answer, not a wait.
    loading: active && solveId !== null && have !== solveId && !failed,
    stale: shown !== null && shown.solveId !== solveId,
    error: failed?.text ?? null,
    context: shown?.context ?? null,
  };
}
