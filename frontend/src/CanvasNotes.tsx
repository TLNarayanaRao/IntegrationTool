import { useEffect, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import { GripHorizontal, Minus, Plus, StickyNote, X } from "lucide-react";
import { NOTE_COLORS, NOTE_FONT, NOTE_LIMITS, NOTE_PAPER, cleanNote, noteFont, noteTitle, type TaskNote } from "./taskNotes";
import "./canvas-notes.css";

type Drag = { id: string; kind: "move" | "size"; pointerId: number; startX: number; startY: number; note: TaskNote };

/** The notes of the open task: a grey label each, which opens to the note under the mouse or the cursor. A drag is shown here and handed over once, so that one Undo takes it back. */
export default function CanvasNotes({ notes, zoom, readOnly, focusId, onFocused, onChange, onRemove }: {
  notes: TaskNote[]; zoom: number; readOnly?: boolean; focusId?: string; onFocused: () => void;
  onChange: (id: string, change: Partial<Omit<TaskNote, "id">>) => void; onRemove: (id: string) => void;
}) {
  const drag = useRef<Drag | null>(null), root = useRef<HTMLDivElement>(null);
  const [moved, setMoved] = useState<TaskNote | null>(null);
  useEffect(() => {
    if (!focusId) return;
    root.current?.querySelector<HTMLTextAreaElement>(`[data-note-id="${CSS.escape(focusId)}"] textarea`)?.focus();
    onFocused();
  }, [focusId, onFocused]);
  const start = (event: PointerEvent<HTMLElement>, note: TaskNote, kind: Drag["kind"]) => {
    if (event.button !== 0 || readOnly || drag.current) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { id: note.id, kind, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, note };
  };
  const place = (event: PointerEvent<HTMLElement>) => {
    const active = drag.current!, x = (event.clientX - active.startX) / zoom, y = (event.clientY - active.startY) / zoom, { note } = active;
    return cleanNote(active.kind === "move" ? { ...note, x: note.x + x, y: note.y + y } : { ...note, width: note.width + x, height: note.height + y }, note.id);
  };
  const move = (event: PointerEvent<HTMLElement>) => { if (drag.current?.pointerId === event.pointerId) setMoved(place(event)); };
  const finish = (event: PointerEvent<HTMLElement>, keep: boolean) => {
    if (drag.current?.pointerId !== event.pointerId) return;
    const { id, text: _text, color: _color, fontSize: _fontSize, ...change } = place(event);
    drag.current = null;
    setMoved(null);
    if (keep) onChange(id, change);
  };
  const handlers = (note: TaskNote, kind: Drag["kind"]) => ({
    onPointerDown: (event: PointerEvent<HTMLElement>) => start(event, note, kind), onPointerMove: move,
    onPointerUp: (event: PointerEvent<HTMLElement>) => finish(event, true), onPointerCancel: (event: PointerEvent<HTMLElement>) => finish(event, false),
  });
  return <div className="canvas-notes" ref={root}>{notes.map(saved => {
    const note = moved?.id === saved.id ? { ...saved, x: moved.x, y: moved.y, width: moved.width, height: moved.height } : saved;
    const [paper, edge] = NOTE_PAPER[note.color] || NOTE_PAPER.yellow, font = noteFont(note);
    return <div key={note.id} data-note-id={note.id} className={`canvas-note${readOnly ? " read-only" : ""}${moved?.id === note.id ? " open" : ""}`} role="group" aria-label={`Note: ${noteTitle(note)}`}
      style={{ left: note.x, top: note.y, "--note-paper": paper, "--note-edge": edge, "--note-font": `${font}px` } as CSSProperties}
      // The canvas would start a selection, open the activity picker or delete the selected activity.
      onPointerDown={event => event.stopPropagation()} onContextMenu={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}
      onKeyDown={event => { if (event.key === "Delete" || event.key === "Backspace") event.stopPropagation(); }}>
      <span className="note-label" aria-hidden="true" style={{ maxWidth: note.width }}><StickyNote/><span>{note.text.trim() ? noteTitle(note, 80) : "Note"}</span></span>
      <div className="note-paper" style={{ width: note.width, height: note.height }}>
      {!readOnly && <div className="note-bar">
        <button type="button" className="note-grip" title="Drag to move the note, or use the arrow keys" aria-label="Move note" {...handlers(saved, "move")}
          onKeyDown={event => {
            const step = ({ ArrowLeft: [-12, 0], ArrowRight: [12, 0], ArrowUp: [0, -12], ArrowDown: [0, 12] } as Record<string, number[]>)[event.key];
            if (!step) return;
            event.preventDefault(); event.stopPropagation();
            onChange(note.id, { x: note.x + step[0], y: note.y + step[1] });
          }}><GripHorizontal/></button>
        {NOTE_COLORS.map(color => <button key={color} type="button" className="note-color" style={{ background: NOTE_PAPER[color][0], borderColor: NOTE_PAPER[color][1] }}
          aria-label={`Make the note ${color}`} title={color[0].toUpperCase() + color.slice(1)} aria-pressed={note.color === color} onClick={() => onChange(note.id, { color })}/>)}
        <button type="button" className="note-font" aria-label="Smaller text" title={`Smaller text (now ${font})`} disabled={font <= NOTE_FONT.min} onClick={() => onChange(note.id, { fontSize: font - NOTE_FONT.step })}><Minus/></button>
        <button type="button" className="note-font" aria-label="Larger text" title={`Larger text (now ${font})`} disabled={font >= NOTE_FONT.max} onClick={() => onChange(note.id, { fontSize: font + NOTE_FONT.step })}><Plus/></button>
        <button type="button" className="note-remove" aria-label="Delete note" title="Delete note" onClick={() => onRemove(note.id)}><X/></button>
      </div>}
      <textarea aria-label="Note text" placeholder={readOnly ? "" : "Write a note…"} readOnly={readOnly} maxLength={NOTE_LIMITS.text} value={note.text}
        onChange={event => onChange(note.id, { text: event.target.value })}
        onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); event.currentTarget.blur(); } }}/>
      {!readOnly && <span className="note-size" title="Drag to resize the note" {...handlers(saved, "size")}/>}
      </div>
    </div>;
  })}</div>;
}
