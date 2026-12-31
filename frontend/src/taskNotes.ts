// Notes a developer sticks on the task canvas: why a branch exists, who owns a
// system, what is still open. They belong to the design only; nothing runs them.
export const NOTE_COLORS = ["yellow", "blue", "green", "pink", "grey"] as const;
export type NoteColor = typeof NOTE_COLORS[number];
export type TaskNote = { id: string; text: string; x: number; y: number; width: number; height: number; color: NoteColor;
  /** Only stored when it is not the normal size. */ fontSize?: number };
type WithNotes = { notes?: TaskNote[] };

export const NOTE_LIMITS = { text: 4000, count: 200, minWidth: 120, minHeight: 64, maxWidth: 900, maxHeight: 700, maxPlace: 100_000 };
export const NOTE_FONT = { min: 10, normal: 14, max: 40, step: 2 };
export const noteFont = (note: { fontSize?: number }) => note.fontSize ?? NOTE_FONT.normal;
/** Paper and edge colour of each note. The text is dark in every theme, because the paper is light in every theme. */
export const NOTE_PAPER: Record<NoteColor, [paper: string, edge: string]> = {
  yellow: ["#fff4bf", "#d9b93b"], blue: ["#dcecff", "#7ba7da"], green: ["#dcf5df", "#78b984"], pink: ["#ffe0ea", "#d98aa5"], grey: ["#e9edf0", "#9aa8b3"],
};

/** Shorten text without leaving half an emoji at the end. */
export const wholeCharacters = (text: string, size: number) => text.slice(0, size).replace(/[\ud800-\udbff]$/, "");

const between = (value: unknown, low: number, high: number, fallback: number) => {
  const number = typeof value === "number" || typeof value === "string" && value.trim() ? Number(value) : NaN;
  return Math.round(Math.min(high, Math.max(low, Number.isFinite(number) ? number : fallback)));
};

/** A usable note from whatever a project file or a drag supplies. */
export function cleanNote(value: Partial<Record<keyof TaskNote, unknown>>, id = String(value.id || "")): TaskNote {
  const fontSize = between(value.fontSize, NOTE_FONT.min, NOTE_FONT.max, NOTE_FONT.normal);
  return {
    id, text: typeof value.text === "string" ? wholeCharacters(value.text, NOTE_LIMITS.text) : "",
    x: between(value.x, 0, NOTE_LIMITS.maxPlace, 80), y: between(value.y, 0, NOTE_LIMITS.maxPlace, 80),
    width: between(value.width, NOTE_LIMITS.minWidth, NOTE_LIMITS.maxWidth, 200),
    height: between(value.height, NOTE_LIMITS.minHeight, NOTE_LIMITS.maxHeight, 110),
    color: NOTE_COLORS.includes(value.color as NoteColor) ? value.color as NoteColor : "yellow",
    ...(fontSize === NOTE_FONT.normal ? {} : { fontSize }),
  };
}

/** The notes of an opened project; undefined when there are none, so that an unused feature adds nothing to the file. */
export function normalizeNotes(value: unknown): TaskNote[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const used = new Set<string>(), notes: TaskNote[] = [];
  for (const row of value) {
    if (!row || typeof row !== "object" || notes.length >= NOTE_LIMITS.count) continue;
    let id = String((row as TaskNote).id || "") || "note";
    for (let number = 2, base = id; used.has(id); number++) id = `${base}-${number}`;
    used.add(id);
    notes.push(cleanNote(row, id));
  }
  return notes.length ? notes : undefined;
}

export const notesFull = (task: WithNotes) => (task.notes?.length ?? 0) >= NOTE_LIMITS.count;

/** A new empty note. A place already taken by another note is moved a little, so that no note hides another. */
export function addNote<T extends WithNotes>(task: T, id: string, place: { x: number; y: number }, color?: NoteColor): T {
  if (notesFull(task)) return task;
  const notes = task.notes || [];
  let { x, y } = cleanNote(place);
  while (notes.some(note => Math.abs(note.x - x) < 12 && Math.abs(note.y - y) < 12)) { x += 24; y += 24; }
  const last = notes[notes.length - 1];
  return { ...task, notes: [...notes, cleanNote({ x, y, color: color ?? last?.color, fontSize: last?.fontSize }, id)] };
}

/** Room an activity takes on the canvas: its icon and the name below it. */
const ACTIVITY_BOX = { width: 110, height: 100 };

/** The free place nearest to a point for a new note, so that it covers no activity and no other note; the point itself on a crowded canvas. */
export function freeNotePlace(task: WithNotes & { activities?: { position?: { x: number; y: number } }[] }, point: { x: number; y: number }) {
  const { x, y, width, height } = cleanNote(point), gap = 10, step = 40, reach = 12;
  const taken = [...(task.notes || []), ...(task.activities || []).flatMap(item => item.position ? [{ ...item.position, ...ACTIVITY_BOX }] : [])];
  const free = (left: number, top: number) => !taken.some(box => left < box.x + box.width + gap && box.x < left + width + gap && top < box.y + box.height + gap && box.y < top + height + gap);
  let best: { x: number; y: number } | undefined, distance = Infinity;
  for (let down = -reach; down <= reach; down++) for (let across = -reach; across <= reach; across++) {
    const left = x + across * step, top = y + down * step, far = across * across + down * down;
    if (far < distance && left >= 0 && top >= 0 && free(left, top)) { best = { x: left, y: top }; distance = far; }
  }
  return best || { x, y };
}

export function changeNote<T extends WithNotes>(task: T, id: string, change: Partial<Omit<TaskNote, "id">>): T {
  const note = task.notes?.find(item => item.id === id);
  if (!note) return task;
  const next = cleanNote({ ...note, ...change }, id);
  if ((Object.keys({ ...note, ...next }) as (keyof TaskNote)[]).every(key => next[key] === note[key])) return task;
  return { ...task, notes: task.notes!.map(item => item.id === id ? next : item) };
}

export function removeNote<T extends WithNotes>(task: T, id: string): T {
  if (!task.notes?.some(item => item.id === id)) return task;
  const { notes, ...rest } = task;
  const left = notes!.filter(item => item.id !== id);
  return (left.length ? { ...rest, notes: left } : rest) as T;
}

/** The first words of a note, for a list or an aria-label. */
export function noteTitle(note: { text?: unknown }, size = 40) {
  const text = String(note.text ?? "").trim().replace(/\s+/g, " ");
  return !text ? "(empty)" : text.length > size ? `${wholeCharacters(text, size - 1).trimEnd()}…` : text;
}

export const noteLineHeight = (note: { fontSize?: number }) => Math.round(noteFont(note) * 1.3);
/** Text broken to the width of the note for a picture: words stay whole unless one is longer than a line. */
export function noteLines(note: TaskNote): string[] {
  const font = noteFont(note), size = Math.max(4, Math.floor((note.width - 20) / (font * 0.51))), room = Math.max(1, Math.floor((note.height - 18) / noteLineHeight(note))), lines: string[] = [];
  for (const paragraph of note.text.replace(/\t/g, "  ").split(/\r?\n/)) {
    let line = "";
    for (let word of paragraph.split(" ")) {
      if (line && line.length + word.length + 1 > size) { lines.push(line); line = ""; }
      while (word.length > size) { lines.push(word.slice(0, size)); word = word.slice(size); }
      line = line ? `${line} ${word}` : word;
    }
    lines.push(line);
  }
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  return lines.length > room ? [...lines.slice(0, room - 1), `${lines[room - 1].slice(0, size - 1)}…`] : lines;
}
