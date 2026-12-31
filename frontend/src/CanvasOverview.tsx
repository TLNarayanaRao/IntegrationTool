import { useEffect, useRef, useState, type PointerEvent, type RefObject } from "react";
import { X } from "lucide-react";
import { overviewScale, overviewScroll } from "./canvasViewport";
import "./canvas-overview.css";

type Item = { id: string; position: { x: number; y: number } };
type View = { left: number; top: number; width: number; height: number };

/** A small map of the whole task in the corner of the canvas. Click or drag in it to move the canvas. */
export default function CanvasOverview({ canvas, zoom, size, activities, arrows, loops, selected, onClose }: {
  canvas: RefObject<HTMLDivElement | null>; zoom: number; size: { width: number; height: number };
  activities: Item[]; arrows: { id: string; source: string; target: string }[];
  loops: { id: string; x: number; y: number; width: number; height: number }[];
  selected: string[]; onClose: () => void;
}) {
  const [view, setView] = useState<View | null>(null);
  const map = useRef<SVGSVGElement>(null);
  useEffect(() => {
    const surface = canvas.current;
    if (!surface) return;
    let frame = 0;
    const read = () => { frame = 0; setView({ left: surface.scrollLeft, top: surface.scrollTop, width: surface.clientWidth, height: surface.clientHeight }); };
    const later = () => { if (!frame) frame = requestAnimationFrame(read); };
    read();
    surface.addEventListener("scroll", later, { passive: true });
    const watcher = new ResizeObserver(later);
    watcher.observe(surface);
    return () => { cancelAnimationFrame(frame); surface.removeEventListener("scroll", later); watcher.disconnect(); };
  }, [canvas, zoom, size.width, size.height]);
  // A canvas dragged this small has no room for the map.
  if (!view || view.height < 90 || view.width < 120) return null;
  const scale = overviewScale(size, { width: Math.min(220, view.width * .4), height: Math.min(150, view.height - 50) });
  const width = size.width * scale, height = size.height * scale;
  const places = new Map(activities.map(item => [item.id, item.position]));
  const marked = new Set(selected);
  const move = (event: PointerEvent) => {
    const box = map.current!.getBoundingClientRect();
    canvas.current?.scrollTo(overviewScroll({ x: (event.clientX - box.left) / scale, y: (event.clientY - box.top) / scale }, view, zoom));
  };
  return <div className="canvas-overview-anchor">
    <section className="canvas-overview" aria-label="Task overview" style={{ left: Math.max(0, view.width - Math.max(64, width + 10) - 10), top: Math.max(0, view.height - height - 36) }}
      onPointerDown={event => event.stopPropagation()} onContextMenu={event => { event.preventDefault(); event.stopPropagation(); }}>
      <svg ref={map} width={width} height={height} viewBox={`0 0 ${size.width} ${size.height}`} role="img" aria-label={`${activities.length} activities. Click or drag to move the canvas.`}
        onPointerDown={event => { if (event.button) return; event.currentTarget.setPointerCapture(event.pointerId); move(event); }}
        onPointerMove={event => { if (event.currentTarget.hasPointerCapture(event.pointerId)) move(event); }}>
        {loops.map(loop => <rect key={loop.id} className="loop" x={loop.x} y={loop.y} width={loop.width} height={loop.height} rx="10"/>)}
        {arrows.map(arrow => {
          const from = places.get(arrow.source), to = places.get(arrow.target);
          return from && to && <line key={arrow.id} x1={from.x + 52} y1={from.y + 38} x2={to.x + 52} y2={to.y + 38}/>;
        })}
        {activities.map(item => <rect key={item.id} className={marked.has(item.id) ? "activity selected" : "activity"} x={item.position.x + 14} y={item.position.y} width="76" height="76" rx="10"/>)}
        <rect className="view" x={view.left / zoom} y={view.top / zoom} width={view.width / zoom} height={view.height / zoom}/>
      </svg>
      <button type="button" aria-label="Hide task overview" title="Hide task overview" onClick={onClose}><X aria-hidden="true"/></button>
    </section>
  </div>;
}
