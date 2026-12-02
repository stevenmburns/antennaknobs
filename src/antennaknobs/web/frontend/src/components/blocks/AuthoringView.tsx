import { useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_ORBIT,
  drawList,
  fitOf,
  groundGrid,
  ORBIT_PRESETS,
  picksText,
  splitAtGround,
  togglePick,
  toScreen,
  pointLabelAt,
  wireAt,
  type DrawList,
  type OrbitCamera,
  type Picks,
  type TraceResponse,
} from "../../lib/blocksTrace";
import type { Vec3 } from "../../lib/view";
import { chartFontPx } from "../charts/chartScale";
import { plotColors } from "../charts/palette";
import { ThemeContext } from "../hooks";

// The authoring 3-D view of "Design with blocks" (docs/design/block-builder.md,
// Decisions, "The authoring view", Steve 2026-11-29). Not the Antenna view: that one
// draws the solved antenna; this one draws the program being built, from its
// trace (POST /blocks/trace), for writing it. Every wire, the fed one marked;
// the named points at every copy their wires put them at (labelled in the
// pass picked, faint dots elsewhere); and the selected block's frames as an
// origin and three axes, its wires lit. The pass picker narrows those to one
// pass of a repeat or one side of a both_sides. A click on a wire selects the
// block that made it. The drawing itself is lib/blocksTrace's drawList; this
// only paints it.

// The axes' colours: x, y, z as red, green, blue, the convention every 3-D
// tool shares, so a frame reads without a legend.
const AXIS_COLOURS = ["#e5534b", "#3fa45b", "#4a8fe8"] as const;
const AXIS_NAMES = ["x", "y", "z"] as const;
const ZOOM_MAX = 1000;
const CLICK_SLOP_PX = 4;

/** The canvas's size in CSS pixels, or its own width × height where layout
 *  gives none (a test's jsdom). What the paint and the click both use. */
function sizeOf(c: HTMLCanvasElement): { w: number; h: number } {
  const r = c.getBoundingClientRect();
  return r.width > 0 && r.height > 0 ? { w: r.width, h: r.height } : { w: c.width, h: c.height };
}

export function AuthoringView({
  trace,
  stale,
  busy,
  failure,
  selected,
  onSelect,
  camera: initialCamera,
  onCamera,
}: {
  /** The last trace that came back without errors, or null before one. */
  trace: TraceResponse | null;
  /** The program on screen has errors: the drawing is the last good one. */
  stale: boolean;
  busy: boolean;
  failure: string | null;
  selected: string | null;
  onSelect: (key: string | null) => void;
  /** The camera to start from: the one the view had when it was last on
   *  screen (the session keeps it), so leaving the view and coming back
   *  keeps Iso / Top / Front / Side, the turn, zoom and pan. */
  camera?: OrbitCamera | undefined;
  /** Told every camera change, to keep it for the next mount. */
  onCamera?: ((cam: OrbitCamera) => void) | undefined;
}) {
  const theme = useContext(ThemeContext);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [picks, setPicks] = useState<Picks>({});
  const [showNames, setShowNames] = useState(true);
  const [cam, setCam] = useState<OrbitCamera>(initialCamera ?? DEFAULT_ORBIT);
  const onCameraRef = useRef(onCamera);
  useEffect(() => {
    onCameraRef.current = onCamera;
  });
  useEffect(() => {
    onCameraRef.current?.(cam);
  }, [cam]);
  // The drag in progress (`down`), and how far it went: a click after a turn
  // or a pan is not a pick.
  const drag = useRef<{ x: number; y: number; moved: number; pan: boolean; down: boolean } | null>(null);

  // Picks on blocks the program no longer has are dropped from view.
  const livePicks = useMemo(() => {
    if (!trace) return {};
    const out: Picks = {};
    for (const d of trace.passes) if (d.block in picks) out[d.block] = picks[d.block];
    return out;
  }, [trace, picks]);
  const list: DrawList | null = useMemo(
    () => (trace ? drawList(trace, selected, livePicks) : null),
    [trace, selected, livePicks],
  );
  const fit = useMemo(() => (list ? fitOf(list) : null), [list]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const paint = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      if (rect.width > 0 && rect.height > 0) {
        canvas.width = Math.floor(rect.width * dpr);
        canvas.height = Math.floor(rect.height * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      }
      const { w, h } = sizeOf(canvas);
      ctx.clearRect(0, 0, w, h);
      if (!list || !fit) return;
      const PC = plotColors();
      const accent =
        getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#2f5fb0";
      const at = toScreen(cam, fit, w, h);
      const line = (a: Vec3, b: Vec3) => {
        const [ax, ay] = at(a);
        const [bx, by] = at(b);
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(bx, by);
        ctx.stroke();
      };
      const dot = (p: Vec3, r: number) => {
        const [x, y] = at(p);
        ctx.beginPath();
        ctx.arc(x, y, r, 0, 2 * Math.PI);
        ctx.fill();
      };
      // The ground (z = 0) first, under everything: a faint grid in the
      // pattern charts' ground colour, labelled at a corner.
      const ground = groundGrid(list, fit);
      ctx.strokeStyle = `rgba(${PC.groundRgb}, 0.4)`;
      ctx.lineWidth = 1;
      for (const [a, b] of ground.lines) line(a, b);
      ctx.font = chartFontPx(10);
      ctx.fillStyle = `rgba(${PC.groundRgb}, 0.95)`;
      const [gx, gy] = at(ground.corner);
      ctx.fillText("ground (z = 0)", gx + 4, gy + 12);

      // A wire's run below the ground is drawn dashed.
      const wire = (a: Vec3, b: Vec3) => {
        const { above, below } = splitAtGround(a, b);
        if (above) line(above[0], above[1]);
        if (below) {
          ctx.setLineDash([4, 4]);
          line(below[0], below[1]);
          ctx.setLineDash([]);
        }
      };
      ctx.lineCap = "round";
      const anyLit = list.wires.some((x) => x.lit);
      for (const wr of list.wires) {
        if (wr.lit) continue;
        ctx.strokeStyle = anyLit ? PC.label : PC.labelBright;
        ctx.lineWidth = 1.5;
        wire(wr.p0, wr.p1);
      }
      ctx.strokeStyle = accent;
      ctx.lineWidth = 3;
      for (const wr of list.wires) if (wr.lit) wire(wr.p0, wr.p1);
      ctx.fillStyle = PC.feed;
      for (const wr of list.wires)
        if (wr.fed)
          dot([(wr.p0[0] + wr.p1[0]) / 2, (wr.p0[1] + wr.p1[1]) / 2, (wr.p0[2] + wr.p1[2]) / 2], 4.5);

      // The selected block's frames: an origin and three axes, a fifth of
      // the drawing's radius long, mirrored axes pointing where they point.
      const L = fit.radius * 0.2;
      ctx.font = chartFontPx(10);
      for (const f of list.frames) {
        f.axes.forEach((ax, i) => {
          const tip: Vec3 = [f.origin[0] + ax[0] * L, f.origin[1] + ax[1] * L, f.origin[2] + ax[2] * L];
          ctx.strokeStyle = AXIS_COLOURS[i];
          ctx.lineWidth = 2;
          line(f.origin, tip);
          ctx.fillStyle = AXIS_COLOURS[i];
          const [tx, ty] = at(tip);
          ctx.fillText(AXIS_NAMES[i], tx + 3, ty - 3);
        });
        ctx.fillStyle = PC.labelStrong;
        dot(f.origin, 3);
      }

      // Named points: the copies in the pass picked labelled, the rest faint.
      ctx.font = chartFontPx(11);
      for (const p of list.points) {
        ctx.globalAlpha = p.named ? 1 : 0.35;
        ctx.fillStyle = PC.measured;
        dot(p.at, p.named ? 3.5 : 2.5);
        if (p.named && showNames) {
          const [x, y] = at(p.at);
          ctx.fillText(p.unused ? `${p.name}?` : p.name, x + 5, y - 5);
        }
      }
      ctx.globalAlpha = 1;
    };
    paint();
    const ro = new ResizeObserver(paint);
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [list, fit, cam, showNames, theme]);

  // Ctrl/⌘ + wheel zooms, as on the Antenna view; a plain wheel scrolls the
  // page (the outline beside it is long). A native listener: React's wheel
  // handler is passive and cannot keep the page from zooming.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      const k = Math.exp(-e.deltaY * 0.0015);
      setCam((c) => ({ ...c, zoom: Math.max(0.05, Math.min(ZOOM_MAX, c.zoom * k)) }));
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, []);

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    drag.current = {
      x: e.clientX,
      y: e.clientY,
      moved: 0,
      pan: e.shiftKey || e.button === 1 || e.button === 2,
      down: true,
    };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const d = drag.current;
    if (!d?.down) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    d.x = e.clientX;
    d.y = e.clientY;
    d.moved += Math.abs(dx) + Math.abs(dy);
    if (d.pan) setCam((c) => ({ ...c, panX: c.panX + dx, panY: c.panY + dy }));
    else
      setCam((c) => ({
        ...c,
        yaw: c.yaw - dx * 0.5,
        pitch: Math.max(-90, Math.min(90, c.pitch + dy * 0.5)),
      }));
  };
  const onPointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    e.currentTarget.releasePointerCapture?.(e.pointerId);
    // Kept, not cleared, until the click that follows reads how far it went.
    if (drag.current) drag.current.down = false;
  };
  const onClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const moved = drag.current?.moved ?? 0;
    drag.current = null;
    if (moved > CLICK_SLOP_PX || !list || !fit) return;
    const canvas = e.currentTarget;
    const r = canvas.getBoundingClientRect();
    const { w, h } = sizeOf(canvas);
    const screen = toScreen(cam, fit, w, h);
    const [x, y] = [e.clientX - r.left, e.clientY - r.top];
    // A point's name selects the block that made it (a mirror point block
    // may make several); anywhere else, the wire under the click.
    const hit = (showNames ? pointLabelAt(list, screen, x, y) : null) ?? wireAt(list, screen, x, y);
    if (hit !== null) onSelect(hit);
  };

  const picked = trace ? picksText(trace, livePicks) : "";
  const zoomBy = (k: number) =>
    setCam((c) => ({ ...c, zoom: Math.max(0.05, Math.min(ZOOM_MAX, c.zoom * k)) }));

  return (
    <section
      className="station-pane blocks-3d"
      aria-label="Authoring 3-D view"
      aria-busy={busy}
      data-stale={stale ? "true" : "false"}
    >
      <h3>3-D (authoring, live)</h3>
      <div className="blocks-3d-tools">
        <button onClick={() => setCam((c) => ({ ...c, zoom: 1, panX: 0, panY: 0 }))} title="Fit the drawing">
          Fit
        </button>
        {ORBIT_PRESETS.map((p) => (
          <button
            key={p.id}
            aria-pressed={cam.yaw === p.yaw && cam.pitch === p.pitch}
            onClick={() => setCam({ ...DEFAULT_ORBIT, yaw: p.yaw, pitch: p.pitch })}
          >
            {p.label}
          </button>
        ))}
        <button onClick={() => zoomBy(1.25)} title="Zoom in" aria-label="Zoom in">
          +
        </button>
        <button onClick={() => zoomBy(0.8)} title="Zoom out" aria-label="Zoom out">
          −
        </button>
        <label className="blocks-3d-names">
          <input type="checkbox" checked={showNames} onChange={(e) => setShowNames(e.target.checked)} /> point
          names
        </label>
      </div>
      {list && list.picker.length > 0 && (
        <div className="blocks-3d-picker" role="group" aria-label="Pass picker">
          {list.picker.map((row) => (
            <div key={row.block} className="blocks-3d-pick-row">
              <span className="blocks-3d-pick-label">{row.label}</span>
              {row.values.map((v) => (
                <button
                  key={v.value}
                  className={v.possible ? undefined : "impossible"}
                  aria-pressed={v.picked}
                  disabled={!v.possible && !v.picked}
                  title={v.possible ? undefined : "No pass has this with the picks made"}
                  onClick={() => setPicks((p) => togglePick(p, row.block, v.value))}
                >
                  {v.label}
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
      {picked && (
        <div className="blocks-3d-picked">
          passes picked: {picked} <button onClick={() => setPicks({})}>clear</button>
        </div>
      )}
      <canvas
        ref={canvasRef}
        className={`blocks-3d-canvas${stale ? " blocks-stale" : ""}`}
        aria-label="Block program drawing"
        title={stale ? "The program has errors (on their blocks); this is the last drawing that traced." : undefined}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => (drag.current = null)}
        onClick={onClick}
        onContextMenu={(e) => e.preventDefault()}
      />
      <div className="station-meta blocks-3d-hint">
        {failure
          ? failure
          : !trace
            ? busy
              ? "Drawing…"
              : "Nothing drawn yet: the program has errors."
            : stale
              ? "The program has errors; this is the last drawing that traced."
              : "Drag to turn, shift-drag to pan, Ctrl+wheel to zoom. Click a wire, or a point's name, to select its block. Purple dots are named points (a ? marks one no wire uses)."}
      </div>
    </section>
  );
}
