import { useLayoutEffect, useRef, type CSSProperties } from "react";
import "./dynamic-themes.css";

const scenes = {
  "autumn-leaves": { count: 16, size: 11, duration: 19, drift: 95 },
  "winter-snowfall": { count: 22, size: 4, duration: 14, drift: 42 },
  "firefly-night": { count: 14, size: 3, duration: 23, drift: 90 },
  "spring-petals": { count: 18, size: 9, duration: 17, drift: 104 },
  "gentle-rain": { count: 20, size: 12, duration: 6, drift: 62 },
  "rising-bubbles": { count: 15, size: 8, duration: 14, drift: 52 },
  "northern-lights": { count: 3, size: 0, duration: 20, drift: 120 },
  "meteor-shower": { count: 12, size: 36, duration: 12, drift: 0 },
  "ocean-tides": { count: 4, size: 0, duration: 15, drift: 95 },
  "lantern-glow": { count: 12, size: 8, duration: 20, drift: 65 },
};

type Scene = keyof typeof scenes;
export function isDynamicTheme(theme: string): theme is Scene {
  return Object.prototype.hasOwnProperty.call(scenes, theme);
}

const particles = Object.fromEntries(Object.entries(scenes).map(([theme, scene]) => [
  theme,
  Array.from({length: scene.count}, (_, index) => {
    const duration = scene.duration + (index * 7 % 13);
    return {
      "--left": `${4 + (index * 43 % 92)}%`,
      "--top": `${12 + (index * 31 % 76)}%`,
      "--size": `${scene.size + (index * 5 % 9)}px`,
      "--duration": `${duration}s`,
      "--delay": `${-duration * (index * 17 % 29) / 29}s`,
      "--drift": `${scene.drift * (index % 2 ? -1 : 1)}px`,
    } as CSSProperties;
  }),
]));

export default function ThemeBackdrop({theme, enabled, canvas = false}: {theme: string; enabled: boolean; canvas?: boolean}) {
  const anchor = useRef<HTMLDivElement>(null);
  const active = enabled && isDynamicTheme(theme);

  useLayoutEffect(() => {
    const element = anchor.current;
    const viewport = element?.parentElement;
    if (!active || !canvas || !element || !viewport) return;
    // The backdrop follows the canvas viewport without changing its scroll area.
    const measure = () => element.style.setProperty("--ambient-height", `${viewport.clientHeight}px`);
    const observer = new ResizeObserver(measure);
    observer.observe(viewport);
    measure();
    return () => observer.disconnect();
  }, [active, canvas]);

  if (!active) return null;
  return <div className={`ambient-anchor${canvas ? " ambient-canvas" : ""}`} ref={anchor} aria-hidden="true">
    <div className={`ambient-backdrop ambient-${theme}`}>
      {particles[theme].map((style, index) => <i key={index} style={style}/>)}
    </div>
  </div>;
}
