// Tracked fields (business keys) of a Task: the rules mirror backend/app/tracked_fields.py.
export type TrackedField = { name: string; expression: string; mask?: boolean };
export type TrackedFieldValue = { name: string; value: string; masked?: boolean; truncated?: boolean; taskId?: string };

export const MAX_TRACKED_FIELDS = 20;
export const MAX_TRACKED_EXPRESSION = 500;
const NAME = /^[A-Za-z_][A-Za-z0-9_.-]{0,63}$/;
const FORBIDDEN = new Set(["properties", "resources", "connections", "secrets", "env"]);
const PLAIN = /[^.[\]\s'"{}]+/y;

/** Root and path segments of `${input.order.id}`; throws Error with a user message. */
export function parseTrackedReference(expression: string): { root: string; path: (string | number)[] } {
  const text = String(expression ?? "").trim();
  if (!text) throw new Error("Enter a reference such as ${input.order.id}");
  if (text.length > MAX_TRACKED_EXPRESSION) throw new Error(`The reference is longer than ${MAX_TRACKED_EXPRESSION} characters`);
  const wrapped = /^\$\{\s*([\s\S]+?)\s*\}$/.exec(text);
  const path = wrapped ? wrapped[1] : text;
  if (path.includes("${") || path.includes("}")) throw new Error("Use one reference such as ${input.order.id}; text and functions are not supported");
  const segments: (string | number)[] = [];
  let index = 0, expectName = true;
  while (index < path.length) {
    const char = path[index];
    if (char === ".") {
      if (expectName) throw new Error("The reference has an empty path segment");
      expectName = true; index++; continue;
    }
    if (char === "[") {
      const end = path.indexOf("]", index);
      if (end < 0) throw new Error("A [ in the reference is not closed");
      const inner = path.slice(index + 1, end).trim();
      if (/^\d+$/.test(inner)) segments.push(Number(inner));
      else if (inner.length >= 2 && inner[0] === inner[inner.length - 1] && (inner[0] === "'" || inner[0] === "\"")) segments.push(inner.slice(1, -1));
      else throw new Error("Use [number] or ['name'] inside brackets");
      index = end + 1; expectName = false; continue;
    }
    PLAIN.lastIndex = index;
    const found = PLAIN.exec(path);
    if (!found || !expectName) throw new Error(`Unexpected character "${char}" in the reference`);
    segments.push(found[0]);
    index = PLAIN.lastIndex; expectName = false;
  }
  if (expectName || !segments.length) throw new Error("The reference ends with an empty path segment");
  if (segments.length > 32) throw new Error("The reference has more than 32 path segments");
  const [root, ...rest] = segments;
  if (typeof root !== "string") throw new Error("The reference must start with a name such as input or activities");
  if (FORBIDDEN.has(root.toLowerCase())) throw new Error(`${root} values can hold credentials and cannot be tracked`);
  if (root === "activities" && !rest.length) throw new Error("Name the activity: ${activities.<activity>.output...}");
  return { root, path: rest };
}

/** Problems with a tracked-field list; empty when it can be saved. */
export function trackedFieldProblems(fields: TrackedField[], activityKeys: string[] = []): string[] {
  const problems: string[] = [];
  if (fields.length > MAX_TRACKED_FIELDS) problems.push(`A task can track at most ${MAX_TRACKED_FIELDS} fields.`);
  const seen = new Set<string>();
  const known = new Set(activityKeys.map(key => key.toLowerCase()));
  fields.forEach((field, index) => {
    const label = field.name.trim() || `Field ${index + 1}`;
    const name = field.name.trim();
    if (!NAME.test(name)) problems.push(`${label}: names start with a letter or underscore and use letters, digits, _, . or - (64 at most).`);
    else if (seen.has(name.toLowerCase())) problems.push(`${label}: the name is used twice.`);
    seen.add(name.toLowerCase());
    try {
      const { root, path } = parseTrackedReference(field.expression);
      const roots = ["input", "vars", "activities", "tasks", "context", "last"];
      const activity = root === "activities" ? String(path[0]) : roots.includes(root) ? "" : root;
      if (activity && known.size && !known.has(activity.toLowerCase())) problems.push(`${label}: no activity "${activity}" in this task.`);
    } catch (error) {
      problems.push(`${label}: ${(error as Error).message}.`.replace(/\.\.$/, "."));
    }
  });
  return problems;
}

/** References offered while typing: input, task variables and each activity's output. */
export function trackedFieldSuggestions(task: { activities?: { id: string; name?: string; type?: string }[]; task_variables?: { name: string }[] }): string[] {
  const values = ["${input.}", ...(task.task_variables || []).map(variable => `\${vars.${variable.name}}`)];
  for (const activity of task.activities || []) {
    if (["end", "catch"].includes(activity.type || "")) continue;
    values.push(/^[\w-]+$/.test(activity.id) ? `\${activities.${activity.id}.output.}` : `\${activities['${activity.id.replace(/'/g, "")}'].output.}`);
  }
  return [...new Set(values)].slice(0, 200);
}

export function trackedFieldLabel(field: TrackedFieldValue): string {
  return `${field.name} = ${field.value}${field.truncated ? "…" : ""}${field.masked ? " (masked)" : ""}`;
}
