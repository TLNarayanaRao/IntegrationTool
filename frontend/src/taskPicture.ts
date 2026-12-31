// The open task as a picture for a document, ticket or chat: the same layout,
// icons, loops and arrows as the canvas, on a white page.
import { activityWireGeometry } from "./canvasWires";
import { NOTE_PAPER, noteFont, noteLineHeight, noteLines, type TaskNote } from "./taskNotes";

type Point = { x: number; y: number };
export type PictureTask = {
  name: string;
  activities: { id: string; name: string; position: Point; icon: string }[];
  transitions: { source: string; target: string; type?: string; label?: string; color?: string; lane?: number }[];
  loops: { name: string; kind: string; x: number; y: number; width: number; height: number }[];
  notes?: TaskNote[];
};

const WIDTH = 104, HEIGHT = 76, EDGE = 28, TITLE = 34;
// Browsers refuse a larger canvas or run out of memory.
const MAX_SIDE = 8192, MAX_PIXELS = 48_000_000;
const COLORS: Record<string, string> = { error: "#c0392b", success_condition: "#b7791f", success_no_match: "#7a54b8" };
const FONT = 'font-family="Segoe UI, Arial, sans-serif"';
const esc = (value: string) => value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "").replace(/[&<>"']/g, character => `&#${character.charCodeAt(0)};`);

/** A name on at most two lines, broken at a hyphen, underscore or space where possible. */
export function nameLines(name: string, size = 19): string[] {
  if (name.length <= size) return [name];
  const at = Math.max(...["-", "_", " "].map(mark => name.lastIndexOf(mark, size - 1)));
  const cut = at > 3 ? at + 1 : size, rest = name.slice(cut).trim();
  return [name.slice(0, cut).trim(), rest.length > size ? `${rest.slice(0, size - 1)}…` : rest];
}

export function taskPictureSvg(task: PictureTask): { svg: string; width: number; height: number } {
  const byId = new Map(task.activities.map(item => [item.id, item]));
  const boxes = [...task.activities.map(item => ({ x: item.position.x - 14, y: item.position.y, width: WIDTH + 28, height: HEIGHT + 34 })), ...task.loops, ...(task.notes || [])];
  const left = Math.min(...boxes.map(item => item.x)) - EDGE, top = Math.min(...boxes.map(item => item.y)) - EDGE - TITLE;
  const titleWidth = task.name.length * 9 + EDGE * 2;
  const width = Math.ceil(Math.max(titleWidth, Math.max(...boxes.map(item => item.x + item.width)) + EDGE - left));
  const height = Math.ceil(Math.max(...boxes.map(item => item.y + item.height)) + EDGE - top);
  const text = (x: number, y: number, value: string, more = "") => `<text x="${x}" y="${y}" ${FONT} font-size="11" fill="#1d2b38" ${more}>${esc(value)}</text>`;
  const wires = task.transitions.map((edge, index) => {
    const from = byId.get(edge.source), to = byId.get(edge.target);
    if (!from || !to) return "";
    const wire = activityWireGeometry(from, to, edge.lane), label = edge.label?.trim();
    const color = /^#[0-9a-f]{6}$/i.test(edge.color || "") ? edge.color : COLORS[edge.type || ""] || "#54748a";
    return `<marker id="arrow-${index}" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="${color}"/></marker>`
      + `<path d="${wire.d}" fill="none" stroke="${color}" stroke-width="1.8" marker-end="url(#arrow-${index})"/>`
      + (label ? `<rect x="${wire.label.x - Math.max(25, label.length * 3.5)}" y="${wire.label.y - 10}" width="${Math.max(50, label.length * 7)}" height="16" rx="5" fill="#fff" stroke="#d5dee6"/>${text(wire.label.x, wire.label.y + 2, label, 'text-anchor="middle"')}` : "");
  }).join("");
  const loops = task.loops.map(item => `<rect x="${item.x}" y="${item.y}" width="${item.width}" height="${item.height}" rx="9" fill="#2c7da6" fill-opacity=".05" stroke="#7fa9c4" stroke-dasharray="5 4"/>`
    + text(item.x + 12, item.y + 20, `${item.name} · ${item.kind}`, 'font-weight="600"')).join("");
  const notes = (task.notes || []).map(note => `<rect x="${note.x}" y="${note.y}" width="${note.width}" height="${note.height}" rx="6" fill="${NOTE_PAPER[note.color][0]}" stroke="${NOTE_PAPER[note.color][1]}"/>`
    + noteLines(note).map((line, index) => text(note.x + 10, note.y + 8 + noteFont(note) + index * noteLineHeight(note), line, `style="font-size:${noteFont(note) - 1}px"`)).join("")).join("");
  const nodes = task.activities.map(({ name, position: { x, y }, icon }) => `<rect x="${x}" y="${y}" width="${WIDTH}" height="${HEIGHT}" rx="9" fill="#fff" stroke="#b9c9d6"/>`
    + (icon ? `<image x="${x + 27}" y="${y + 13}" width="50" height="50" href="${esc(icon)}"/>` : "")
    + nameLines(name).map((line, index) => text(x + WIDTH / 2, y + HEIGHT + 14 + index * 13, line, 'text-anchor="middle" font-weight="600"')).join("")).join("");
  return { width, height, svg: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="${left} ${top} ${width} ${height}">`
    + `<rect x="${left}" y="${top}" width="${width}" height="${height}" fill="#fff"/><text x="${left + EDGE}" y="${top + 32}" ${FONT} font-size="16" font-weight="600" fill="#1d2b38">${esc(task.name)}</text>`
    + `${loops}${notes}${wires}${nodes}</svg>` };
}

/** Twice the canvas size for sharp text, less when the task is very large. */
export const pictureScale = (width: number, height: number) => Math.min(2, MAX_SIDE / Math.max(width, height), Math.sqrt(MAX_PIXELS / (width * height)));

async function dataUrl(url: string): Promise<string> {
  if (url.startsWith("data:")) return url;
  try {
    const response = await fetch(url);
    if (!response.ok) return "";
    const blob = await response.blob();
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result)); reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  } catch { return ""; } // The picture is still useful without one icon.
}

export async function taskPicture(task: PictureTask): Promise<Blob> {
  // An image cannot load other files, so the icons travel inside it.
  const icons = new Map(await Promise.all([...new Set(task.activities.map(item => item.icon))].map(async url => [url, await dataUrl(url)] as const)));
  const { svg, width, height } = taskPictureSvg({ ...task, activities: task.activities.map(item => ({ ...item, icon: icons.get(item.icon) || "" })) });
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const scale = pictureScale(width, height), canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(width * scale)); canvas.height = Math.max(1, Math.round(height * scale));
    canvas.getContext("2d")!.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, "image/png"));
    if (!blob) throw new Error("This browser could not create the picture.");
    return blob;
  } finally { URL.revokeObjectURL(url); }
}
