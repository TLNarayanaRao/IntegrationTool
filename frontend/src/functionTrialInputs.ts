/** Pure helpers for the live box in the function help. Kept import-free so tests can load them directly. */

/** How one input is typed: plain text, an XPath or JSON expression as written, no value, or left out. */
export type InputMode = "text" | "expression" | "null" | "omit";
export type TrialInput = { mode: InputMode; value: string };
export type HelpParameter = { name: string; optional: boolean; about: string };
export type XPathCase = { args: string[]; expression: string; note: string; result: string; kind: string };
export type XPathHelp = { returns: string; output: string; inputs: { type: string; about: string }[]; cases: XPathCase[] };
export type BuiltInCase = { args: unknown[]; note: string; result?: unknown; error?: string };
export type BuiltInHelp = { returns: string; parameters: HelpParameter[]; cases: BuiltInCase[] };
export type FunctionHelp = {
  xml: string; properties: Record<string, unknown>;
  xpath: Record<string, Record<string, XPathHelp>>; builtin: Record<string, BuiltInHelp>;
};
export const maxTrialInputs = 12;
export type ReferenceEntry = { key: string; name: string; category: string; description: string; returns?: string };

/** Functions whose name matches come first, best match first; then the ones whose explanation has every word. */
export function searchFunctions<T extends ReferenceEntry>(entries: T[], query: string, rank: (name: string, token: string) => number): T[] {
  const text = query.trim().replace(/\(.*$/, ""), words = text.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return entries;
  return entries.flatMap((entry, index) => {
    const named = words.length === 1 ? rank(entry.name, text) : -1;
    if (named >= 0) return [{ entry, order: named, index }];
    const about = `${entry.name} ${entry.category} ${entry.description} ${entry.returns || ""}`.toLowerCase();
    return words.every(word => about.includes(word)) ? [{ entry, order: 9, index }] : [];
  }).sort((left, right) => left.order - right.order || left.index - right.index).map(item => item.entry);
}

/** Text as an XPath literal. XPath 1.0 cannot write a quote inside the same kind of quotes. */
export function xpathText(value: string, version: string): string {
  if (!value.includes("'")) return `'${value}'`;
  if (version !== "1.0") return `'${value.replace(/'/g, "''")}'`;
  if (!value.includes('"')) return `"${value}"`;
  return `concat(${value.split("'").map(part => `'${part}'`).join(`, "'", `)})`;
}

/** A sample argument as the box shows it: 'A' becomes the text A, anything else stays an expression. */
export function xpathInput(argument: string): TrialInput {
  const quoted = /^'((?:[^']|'')*)'$/.exec(argument) || /^"((?:[^"]|"")*)"$/.exec(argument);
  if (argument === "()") return { mode: "null", value: "" };
  return quoted ? { mode: "text", value: quoted[1].replace(argument[0] === "'" ? /''/g : /""/g, argument[0]) }
    : { mode: "expression", value: argument };
}

export function xpathArgument(input: TrialInput, version: string): string {
  // XPath 1.0 has no empty list: a path that finds nothing is its "no value".
  if (input.mode === "null") return version === "1.0" ? "/.." : "()";
  return input.mode === "text" ? xpathText(input.value, version) : input.value.trim();
}

/** The whole call, or which input still needs something. */
export function xpathCall(name: string, labels: string[], inputs: TrialInput[], version: string): { expression: string } | { error: string } {
  const empty = inputs.findIndex(input => input.mode === "expression" && !input.value.trim());
  if (empty >= 0) return { error: `Enter a value for "${labels[empty] || `value ${empty + 1}`}", or choose Text or No value.` };
  return { expression: `${name}(${inputs.map(input => xpathArgument(input, version)).join(", ")})` };
}

/** One JSON sample value as the box shows it. */
export function jsonInput(value: unknown): TrialInput {
  if (value === null || value === undefined) return { mode: "null", value: "" };
  return typeof value === "string" ? { mode: "text", value } : { mode: "expression", value: JSON.stringify(value) };
}

export const isMore = (parameter: { name: string }) => /^(?:…|\.\.\.)/.test(parameter.name);

/** The inputs a function starts with. Optional ones the sample does not use are there but left out. */
export function startInputs(parameters: HelpParameter[], args: unknown[]): TrialInput[] {
  const inputs = args.map(jsonInput);
  if (!parameters.some(isMore)) while (inputs.length < parameters.length) inputs.push({ mode: "omit", value: "" });
  return inputs;
}

/** The parameter an input belongs to. Functions such as concat and switchCase take any number of values. */
export function inputParameter(name: string, parameters: HelpParameter[], index: number, count: number): HelpParameter {
  const more = parameters.findIndex(isMore);
  if (more < 0) return parameters[index] || { name: `value ${index + 1}`, optional: false, about: "" };
  if (name === "switchCase") {
    if (!index) return parameters[0];
    if (index === count - 1 && index % 2) return parameters[parameters.length - 1];
    return { ...parameters[index % 2 ? 1 : 2], name: `${parameters[index % 2 ? 1 : 2].name} ${Math.ceil(index / 2)}` };
  }
  if (index < more) return parameters[index];
  const rest = parameters[more], word = rest.name.replace(/^(?:…|\.\.\.)/, "").replace(/s$/, "") || "part";
  return { name: `${word} ${index - more + 1}`, optional: true, about: rest.about };
}

/** The argument values as JSON. Inputs left out at the end are not sent, others in between are "no value". */
export function jsonArguments(inputs: TrialInput[], label: (index: number) => string): { values: unknown[] } | { error: string } {
  let count = inputs.length;
  while (count && inputs[count - 1].mode === "omit") count -= 1;
  const values: unknown[] = [];
  for (let index = 0; index < count; index += 1) {
    const { mode, value } = inputs[index];
    if (mode === "null" || mode === "omit") { values.push(null); continue; }
    if (mode === "text") { values.push(value); continue; }
    try { values.push(JSON.parse(value)); }
    catch {
      return { error: value.trim() ? `"${label(index)}" is not a number, true, false, a list or an object. Choose Text for plain words.`
        : `Enter a value for "${label(index)}", or choose Text or No value.` };
    }
  }
  return { values };
}

/** A JSON result in words: what the reader gets back. */
export function resultKind(value: unknown): string {
  if (value === null || value === undefined) return "null (no value)";
  if (Array.isArray(value)) return value.length ? `list of ${value.length} value${value.length === 1 ? "" : "s"}` : "empty list";
  if (typeof value === "boolean") return "true or false";
  return typeof value === "string" ? (value ? "text" : "empty text") : typeof value === "object" ? "object" : "number";
}

/** A value on one line for the example list. */
export function shortValue(value: unknown, limit = 160): string {
  const text = JSON.stringify(value === undefined ? null : value);
  return text.length > limit ? text.slice(0, limit - 1) + "…" : text;
}

/** A JSON object typed in a box. Empty text is an empty object. */
export function objectText(text: string, label: string): { value: Record<string, unknown> } | { error: string } {
  if (!text.trim()) return { value: {} };
  try {
    const value = JSON.parse(text);
    if (value && typeof value === "object" && !Array.isArray(value)) return { value };
  } catch { /* The message below covers it. */ }
  return { error: `${label} must be a JSON object, for example {"region": "us-east"}.` };
}
