import { useEffect, useRef, type CSSProperties } from "react";
import "./phoenix-theme.css";

const embers = Array.from({ length: 26 }, (_, index) => ({
  "--left": `${(index * 61 + 7) % 98}%`,
  "--top": `${(index * 37 + index * index * 5) % 96}%`,
  "--size": `${2 + (index * 5 % 9) / 2}px`,
  "--glow-opacity": .4 + (index * 7 % 6) / 10,
  "--delay": `${-(index * 17 % 28) / 2}s`,
} as CSSProperties));

/** The MINA Phoenix scene. With motion on, embers drift and a soft light follows the pointer. */
export default function PhoenixBackdrop({ home, motion }: { home: boolean; motion: boolean }) {
  const ribbons = useRef<HTMLDivElement>(null), light = useRef<HTMLDivElement>(null);

  // The glass panes show a stronger picture on Home and a calmer one behind an open project.
  useEffect(() => {
    document.body.dataset.phoenixView = home ? "home" : "project";
    return () => { delete document.body.dataset.phoenixView; };
  }, [home]);

  useEffect(() => {
    if (!motion || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const glow = light.current, silk = ribbons.current;
    if (!glow || !silk) return;
    let frame = 0, x = 0, y = 0;
    let lit: HTMLElement[] = [];
    const draw = () => {
      frame = 0;
      glow.style.opacity = "1";
      glow.style.transform = `translate3d(${x}px, ${y}px, 0)`;
      silk.style.transform = `translate3d(${(.5 - x / window.innerWidth) * 36}px, ${(.5 - y / window.innerHeight) * 24}px, 0)`;
      if (!home) return;
      // Read every position first, then write, so the browser lays the page out only once.
      const near = Array.from(document.querySelectorAll<HTMLElement>(".mina-launch-home :is(.system-node, .launch-buttons > button)"), card => {
        const box = card.getBoundingClientRect();
        const distance = Math.hypot(Math.max(box.left - x, 0, x - box.right), Math.max(box.top - y, 0, y - box.bottom));
        return { card, left: x - box.left, top: y - box.top, strength: box.width ? Math.max(0, 1 - distance / 130) : 0 };
      }).filter(item => item.strength > 0);
      lit.filter(card => !near.some(item => item.card === card)).forEach(card => card.style.removeProperty("--near"));
      near.forEach(({ card, left, top, strength }) => {
        card.style.setProperty("--near", strength.toFixed(2));
        card.style.setProperty("--light-x", `${left}px`);
        card.style.setProperty("--light-y", `${top}px`);
      });
      lit = near.map(item => item.card);
    };
    const move = (event: PointerEvent) => { x = event.clientX; y = event.clientY; frame ||= requestAnimationFrame(draw); };
    const leave = () => { glow.style.opacity = "0"; };
    document.body.toggleAttribute("data-phoenix-motion", true);
    window.addEventListener("pointermove", move, { passive: true });
    document.documentElement.addEventListener("pointerleave", leave);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", move);
      document.documentElement.removeEventListener("pointerleave", leave);
      document.body.removeAttribute("data-phoenix-motion");
      silk.style.transform = "";
      leave();
      lit.forEach(card => ["--near", "--light-x", "--light-y"].forEach(name => card.style.removeProperty(name)));
    };
  }, [motion, home]);

  return <>
    <div className="ambient-anchor" data-playback={motion ? "playing" : "paused"} aria-hidden="true">
      <div className="phoenix-scene">
        <div className="phoenix-ribbons" ref={ribbons}/>
        <div className="phoenix-bird"/>
        <div className="phoenix-streak"/>
        {embers.map((style, index) => <i key={index} style={style}/>)}
      </div>
    </div>
    <div className="phoenix-light" ref={light} aria-hidden="true"/>
  </>;
}
