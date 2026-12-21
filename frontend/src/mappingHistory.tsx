import { useEffect, useRef, useState } from "react";
import { Redo2, Undo2 } from "lucide-react";

export type MappingHistory<T> = { set: (next: T) => void; undo: () => void; redo: () => void; canUndo: boolean; canRedo: boolean };

/** Undo and redo for one mapping editor. Rapid edits (typing) coalesce into one step. */
export function useMappingHistory<T>(value: T, commit: (next: T) => void, limit = 60): MappingHistory<T> {
  const state = useRef({ undo: [] as T[], redo: [] as T[], last: 0, value, commit });
  state.current.value = value; state.current.commit = commit;
  const [, render] = useState(0);
  const changed = () => render(count => count + 1);
  const stacks = state.current;
  return {
    set: next => {
      const now = Date.now();
      if (next !== stacks.value && (now - stacks.last > 700 || !stacks.undo.length)) {
        stacks.undo = [...stacks.undo.slice(1 - limit), stacks.value];
        changed();
      }
      if (stacks.redo.length) { stacks.redo = []; changed(); }
      stacks.last = now;
      stacks.commit(next);
    },
    undo: () => {
      const previous = stacks.undo[stacks.undo.length - 1];
      if (previous === undefined) return;
      stacks.undo = stacks.undo.slice(0, -1); stacks.redo = [...stacks.redo, stacks.value]; stacks.last = 0;
      changed(); stacks.commit(previous);
    },
    redo: () => {
      const next = stacks.redo[stacks.redo.length - 1];
      if (next === undefined) return;
      stacks.redo = stacks.redo.slice(0, -1); stacks.undo = [...stacks.undo, stacks.value]; stacks.last = 0;
      changed(); stacks.commit(next);
    },
    canUndo: stacks.undo.length > 0,
    canRedo: stacks.redo.length > 0,
  };
}

/** Undo/Redo buttons. Ctrl+Z, Ctrl+Y and Ctrl+Shift+Z work in the surrounding mapping editor
 * except while a text field has focus, where the browser's own text undo applies. */
export function MappingHistoryButtons({ history }: { history: MappingHistory<any> }) {
  const anchor = useRef<HTMLSpanElement>(null);
  const latest = useRef(history);
  latest.current = history;
  useEffect(() => {
    const editor = anchor.current?.closest<HTMLElement>(".mapping-editor");
    if (!editor) return;
    const keyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey || event.defaultPrevented) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']")) return;
      const key = event.key.toLowerCase();
      if (key === "z" && !event.shiftKey) { event.preventDefault(); latest.current.undo(); }
      else if (key === "y" || key === "z" && event.shiftKey) { event.preventDefault(); latest.current.redo(); }
    };
    editor.addEventListener("keydown", keyDown);
    return () => editor.removeEventListener("keydown", keyDown);
  }, []);
  return <span ref={anchor} className="mapping-history-buttons">
    <button type="button" aria-label="Undo mapping change" title="Undo mapping change (Ctrl+Z)" disabled={!history.canUndo} onClick={history.undo}><Undo2 aria-hidden="true"/></button>
    <button type="button" aria-label="Redo mapping change" title="Redo mapping change (Ctrl+Y)" disabled={!history.canRedo} onClick={history.redo}><Redo2 aria-hidden="true"/></button>
  </span>;
}
