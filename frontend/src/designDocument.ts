// A self-contained HTML design document: task diagrams, steps, transitions,
// connections and properties. Property and connection values are never included.
import { secretProperty } from "./environmentCompare";
import { receivedPropertyNames } from "./callProperties";

type Activity = { id: string; name: string; type: string; position: { x: number; y: number }; config?: Record<string, any> };
type Transition = { source: string; target: string; label?: string; type?: string; condition?: string };
type Group = { id: string; name: string; type: string; member_activity_ids: string[]; parent_group_id?: string | null };
type DocumentTask = { id: string; name: string; kind: string; description?: string; activities: Activity[]; transitions: Transition[]; groups?: Group[]; notes?: { text: string }[] };
type DocumentProject = {
  name: string; description?: string; tasks: DocumentTask[]; resources?: { id: string; name: string; type: string }[]; schemas?: { name: string }[];
  properties?: Record<string, { key: string; data_type: string }[]>; packaging?: Record<string, any>;
};

const esc = (value: unknown) => String(value ?? "").replace(/[&<>"']/g, character => `&#${character.charCodeAt(0)};`);
const short = (value: string, size = 22) => value.length > size ? `${value.slice(0, size - 1)}…` : value;
const words = (value: unknown) => String(value ?? "").replace(/_/g, " ");
const kinds: Record<string, string> = { success: "Success", success_condition: "Success with condition", success_no_match: "No other condition matched", error: "Error" };

export function taskDiagram(task: DocumentTask) {
  if (!task.activities.length) return "";
  const W = 104, H = 56, byId = new Map(task.activities.map(item => [item.id, item]));
  const members = (group: Group, seen = new Set<string>()): string[] => {
    if (seen.has(group.id)) return [];
    seen.add(group.id);
    return [...group.member_activity_ids, ...(task.groups || []).filter(item => item.parent_group_id === group.id).flatMap(item => members(item, seen))];
  };
  const frames = (task.groups || []).flatMap(group => {
    const inside = members(group).flatMap(id => byId.get(id) || []);
    if (!inside.length) return [];
    const left = Math.min(...inside.map(item => item.position.x)) - 24, top = Math.min(...inside.map(item => item.position.y)) - 34;
    return [{ group, left, top, right: Math.max(...inside.map(item => item.position.x + W)) + 24, bottom: Math.max(...inside.map(item => item.position.y + H)) + 34 }];
  });
  const left = Math.min(...task.activities.map(item => item.position.x), ...frames.map(item => item.left)) - 30;
  const top = Math.min(...task.activities.map(item => item.position.y), ...frames.map(item => item.top)) - 30;
  const right = Math.max(...task.activities.map(item => item.position.x + W), ...frames.map(item => item.right)) + 30;
  const bottom = Math.max(...task.activities.map(item => item.position.y + H + 18), ...frames.map(item => item.bottom)) + 30;
  const lines = task.transitions.flatMap(edge => {
    const from = byId.get(edge.source), to = byId.get(edge.target);
    if (!from || !to) return [];
    const back = to.position.x < from.position.x + W / 2;
    const x1 = from.position.x + (back ? W / 2 : W), y1 = from.position.y + (back ? H : H / 2);
    const x2 = to.position.x + (back ? W / 2 : 0), y2 = to.position.y + (back ? H : H / 2);
    const bend = Math.max(24, Math.abs(x2 - x1) / 2);
    const path = back ? `M${x1} ${y1} C${x1} ${y1 + 60} ${x2} ${y2 + 60} ${x2} ${y2}` : `M${x1} ${y1} C${x1 + bend} ${y1} ${x2 - bend} ${y2} ${x2} ${y2}`;
    return [`<path class="${edge.type === "error" ? "error" : edge.condition ? "condition" : "flow"}" d="${path}" marker-end="url(#arrow)"/>`];
  });
  return `<svg role="img" aria-label="Diagram of ${esc(task.name)}" viewBox="${left} ${top} ${right - left} ${bottom - top}" style="width:${Math.round(right - left)}px">`
    + frames.map(({ group, left: x, top: y, right: r, bottom: b }) => `<rect class="group" x="${x}" y="${y}" width="${r - x}" height="${b - y}" rx="8"/><text class="group-name" x="${x + 8}" y="${y + 16}">${esc(short(group.name, 40))}</text>`).join("")
    + lines.join("")
    + task.activities.map(item => `<g><title>${esc(item.name)}</title><rect class="step ${esc(item.type === "start" || item.type === "end" ? "edge" : "")}" x="${item.position.x}" y="${item.position.y}" width="${W}" height="${H}" rx="7"/>`
      + `<text x="${item.position.x + W / 2}" y="${item.position.y + H / 2 + 4}">${esc(short(words(item.config?.operation || item.type), 16))}</text>`
      + `<text class="name" x="${item.position.x + W / 2}" y="${item.position.y + H + 14}">${esc(short(item.name))}</text></g>`).join("") + "</svg>";
}

const table = (head: string[], rows: unknown[][]) => rows.length
  ? `<div class="scroll"><table><thead><tr>${head.map(item => `<th>${esc(item)}</th>`).join("")}</tr></thead><tbody>${rows.map(row => `<tr>${row.map(item => `<td>${esc(item)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : "<p>None.</p>";

export function designDocument(project: DocumentProject, created = new Date()) {
  const resources = new Map((project.resources || []).map(item => [item.id, item.name]));
  const environments = Object.keys(project.properties || {});
  const keys = new Map<string, { type: string; secret: boolean; in: string[] }>();
  for (const name of environments) for (const property of project.properties![name] || []) {
    const row = keys.get(property.key) || { type: property.data_type, secret: secretProperty(property), in: [] };
    row.in.push(name); keys.set(property.key, row);
  }
  const tasks = project.tasks.map((task, index) => {
    const names = new Map(task.activities.map(item => [item.id, item.name]));
    const sent = task.kind === "subtask" ? receivedPropertyNames(task as any, project.tasks as any) : [];
    return `<section id="task-${index}"><h2>${esc(task.name)}</h2><p>${task.kind === "starter" ? "Starter task" : "Subtask"}${task.description ? ` · ${esc(task.description)}` : ""}</p>`
      + (sent.length ? `<p>Properties from callers: ${esc(sent.join(", "))}</p>` : "")
      + `<div class="scroll">${taskDiagram(task)}</div><h3>Activities</h3>`
      + table(["Name", "Type", "Operation", "Connection"], task.activities.map(item => [item.name, words(item.type), words(item.config?.operation), resources.get(item.config?.resourceId) || ""]))
      + "<h3>Transitions</h3>" + table(["From", "To", "When", "Condition"], task.transitions.map(edge => [names.get(edge.source) || edge.source, names.get(edge.target) || edge.target, kinds[edge.type || "success"] || edge.type, edge.condition || ""]))
      + (task.groups?.length ? "<h3>Loops</h3>" + table(["Name", "Type", "Activities"], task.groups.map(group => [group.name, words(group.type), group.member_activity_ids.map(id => names.get(id) || id).join(", ")])) : "")
      + (task.notes?.some(note => note.text.trim()) ? `<h3>Notes</h3><ul>${task.notes.filter(note => note.text.trim()).map(note => `<li class="note">${esc(note.text.trim())}</li>`).join("")}</ul>` : "")
      + "</section>";
  }).join("");
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${esc(project.name)} design</title><style>
body{font:15px/1.5 system-ui,sans-serif;color:#172b3a;background:#fff;max-width:1100px;margin:0 auto;padding:24px}h1,h2,h3{line-height:1.25}section{border-top:1px solid #c9d6df;margin-top:28px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}th,td{border:1px solid #c9d6df;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#eef4f8}.note{white-space:pre-wrap;overflow-wrap:anywhere}
svg{max-width:none;height:auto}svg text{font:11px system-ui,sans-serif;text-anchor:middle;fill:#172b3a}svg .name{font-weight:600}svg .group-name{text-anchor:start;font-weight:600;fill:#5b4a00}
.step{fill:#eef7fd;stroke:#2c7da6}.edge{fill:#e9f7ee;stroke:#2f8a55}.group{fill:#fffaf0;stroke:#c29a2b;stroke-dasharray:5 4}path{fill:none;stroke:#54748a;stroke-width:1.5}path.error{stroke:#c0392b}path.condition{stroke:#b7791f}marker path{fill:#54748a;stroke:none}
@media print{section{break-before:page}.scroll{overflow:visible}svg{max-width:100%}}</style></head><body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs><marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L8 4L0 8z"/></marker></defs></svg>
<h1>${esc(project.name)}</h1>${project.description ? `<p>${esc(project.description)}</p>` : ""}<p>Version ${esc(project.packaging?.version || "1.0.0")} · created ${esc(created.toLocaleString())} from MINA Studio</p>
<h2>Contents</h2><ol>${project.tasks.map((task, index) => `<li><a href="#task-${index}">${esc(task.name)}</a></li>`).join("")}</ol>${tasks}
<section><h2>Connections</h2>${table(["Name", "Type"], (project.resources || []).map(item => [item.name, words(item.type)]))}
<h2>Schemas</h2>${table(["Name"], (project.schemas || []).map(item => [item.name]))}
<h2>Properties</h2><p>Values are not included in this document.</p>${table(["Property", "Type", "Secret", "Defined in"], [...keys].sort(([a], [b]) => a.localeCompare(b)).map(([key, row]) => [key, row.type, row.secret ? "Yes" : "", row.in.join(", ")]))}</section></body></html>`;
}
