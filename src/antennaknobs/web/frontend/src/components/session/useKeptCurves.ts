import { useCallback, useMemo, useRef, useState } from "react";
import type { CurrentCurve } from "../../lib/currentAlong";

// The Current along wire view's kept curves (AK#2467), held by the SESSION
// rather than the chart: on a phone, changing the slot's solver or density is
// a swipe to another page, which unmounts the view, and a curve kept in the
// chart's own state went with it. Session-only, as the pins are; it outlives
// a view switch and a design switch-and-back (a curve of another design is
// held and not drawn, the chart's rule). Per tab, not shared across tabs as
// the sweep pins are: a kept curve is this session's solve, and the
// comparison it serves is against this session's next one.

/** A kept curve: its colour, given when kept, and whether it is shown. */
export type KeptCurve = { curve: CurrentCurve; color: string; enabled: boolean };

export type KeptCurves = {
  kept: KeptCurve[];
  /** Hold `curve` in `color`, under a key of its own. */
  keep: (curve: CurrentCurve, color: string) => void;
  toggle: (key: string) => void;
  remove: (key: string) => void;
  clear: () => void;
};

export function useKeptCurves(): KeptCurves {
  const [kept, setKept] = useState<KeptCurve[]>([]);
  const next = useRef(0);
  const keep = useCallback((curve: CurrentCurve, color: string) => {
    const key = `kept-${next.current++}`;
    setKept((ks) => [...ks, { curve: { ...curve, key }, color, enabled: true }]);
  }, []);
  const toggle = useCallback(
    (key: string) => setKept((ks) => ks.map((k) => (k.curve.key === key ? { ...k, enabled: !k.enabled } : k))),
    [],
  );
  const remove = useCallback((key: string) => setKept((ks) => ks.filter((k) => k.curve.key !== key)), []);
  const clear = useCallback(() => setKept([]), []);
  return useMemo(() => ({ kept, keep, toggle, remove, clear }), [kept, keep, toggle, remove, clear]);
}
