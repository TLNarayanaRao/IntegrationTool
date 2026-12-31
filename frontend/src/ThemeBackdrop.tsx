import type { CSSProperties } from "react";
import autumnWoodland from "./assets/autumn-woodland.webp";
import PhoenixBackdrop from "./PhoenixBackdrop";

const scenes = {
  "autumn-leaves": { count: 30, size: 10, duration: 16, drift: 95 },
  "winter-snowfall": { count: 36, size: 3, duration: 14, drift: 42 },
  "firefly-night": { count: 14, size: 3, duration: 23, drift: 90 },
  "spring-petals": { count: 18, size: 9, duration: 17, drift: 104 },
  "gentle-rain": { count: 42, size: 16, duration: 3, drift: 62 },
  "rising-bubbles": { count: 15, size: 8, duration: 14, drift: 52 },
  "northern-lights": { count: 3, size: 0, duration: 20, drift: 120 },
  "meteor-shower": { count: 12, size: 36, duration: 12, drift: 0 },
  "ocean-tides": { count: 4, size: 0, duration: 15, drift: 95 },
  "lantern-glow": { count: 12, size: 8, duration: 20, drift: 65 },
  "signal-traces": { count: 12, size: 0, duration: 9, drift: 0 },
  "zen-ripples": { count: 7, size: 54, duration: 13, drift: 0 },
  "desert-wind": { count: 34, size: 2, duration: 11, drift: 46 },
};

type Scene = keyof typeof scenes;
export function isDynamicTheme(theme: string): theme is Scene {
  return Object.prototype.hasOwnProperty.call(scenes, theme);
}

export function isStillTheme(theme: string): theme is "morning-sun" | "night-moon" {
  return theme === "morning-sun" || theme === "night-moon";
}

/** MINA Phoenix can move, but stays available as a still theme when animated themes are off. */
export function hasThemeMotion(theme: string): boolean {
  return theme === "mina-phoenix" || isDynamicTheme(theme);
}

export function themeScene(theme: string): Scene | "morning-sun" | "night-moon" | "mina-phoenix" | undefined {
  if (theme === "autumn") return "autumn-leaves";
  if (theme === "snowy") return "winter-snowfall";
  if (isStillTheme(theme) || theme === "mina-phoenix") return theme;
  return isDynamicTheme(theme) ? theme : undefined;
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

export default function ThemeBackdrop({theme, enabled, home}: {theme: string; enabled: boolean; home: boolean}) {
  const scene = themeScene(theme);
  if (!scene) return null;
  if (scene === "mina-phoenix") return <PhoenixBackdrop home={home} motion={enabled}/>;

  const animated = isDynamicTheme(theme);
  return <div className="ambient-anchor" data-playback={animated && enabled ? "playing" : "paused"} aria-hidden="true">
    <div className={`ambient-backdrop ambient-${scene}`}>
      {scene === "autumn-leaves" && <img className="ambient-forest" src={autumnWoodland} alt="" draggable={false}/>}
      {animated && particles[theme].map((style, index) => <i key={index} style={style}/>)}
    </div>
  </div>;
}
