import {useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode} from "react";
import {createPortal} from "react-dom";
import {Maximize2, Minimize2} from "lucide-react";
import ModalLayer from "./ModalLayer";
import {leavesFullScreen, readScroll, restoreScroll, type SavedScroll} from "./fullScreenPanel";
import "./config-dock.css";

/** The activity panel, docked under the canvas or filling the window.
 * The panel lives in one host element that is moved between the two places, so
 * unsaved text, undo history, open branches and scroll position all survive. */
export default function ConfigDock({children}: {children: (fullScreenButton: ReactNode) => ReactNode}) {
  const [host] = useState(() => {
    const element = document.createElement("div");
    element.className = "config-host";
    return element;
  });
  const [fullScreen, setFullScreen] = useState(false);
  const scroll = useRef<SavedScroll>([]);
  const attach = useCallback((slot: HTMLDivElement | null) => { slot?.appendChild(host); }, [host]);
  const toggle = useCallback(() => {
    scroll.current = readScroll(host);
    setFullScreen(value => !value);
  }, [host]);

  // Moving an element resets its scroll position.
  useLayoutEffect(() => { restoreScroll(scroll.current); scroll.current = []; }, [fullScreen]);
  useEffect(() => {
    if (!fullScreen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const layers = [...document.querySelectorAll<HTMLElement>(".viewport-modal-layer")].filter(layer => layer.getClientRects().length);
      if (!leavesFullScreen(event, layers[layers.length - 1]?.contains(host) === true)) return;
      event.preventDefault();
      toggle();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [fullScreen, host, toggle]);

  const label = fullScreen ? "Exit full screen" : "Full screen";
  const button = <button type="button" className="config-full-screen" aria-pressed={fullScreen}
    title={fullScreen ? "Exit full screen (Esc)" : "Show this panel full screen"} onClick={toggle}>
    {fullScreen ? <Minimize2 aria-hidden="true"/> : <Maximize2 aria-hidden="true"/>} {label}</button>;
  return <>
    {fullScreen
      ? <ModalLayer className="config-full-screen-layer"><div ref={attach} className="config-dock-full" role="dialog" aria-modal="true" aria-label="Activity settings, full screen"/></ModalLayer>
      : <div ref={attach} className="config-dock"/>}
    {createPortal(children(button), host)}
  </>;
}
