type PathIndex = { prefixes: Set<string>; parents: Set<string>; roots: Map<string, number> };
const pathIndexes = new WeakMap<readonly string[], PathIndex>();
/** Every dotted prefix of the known paths, built once per paths array: a 2,000-field schema
 *  validates each mapping in constant time instead of scanning every path. */
function pathIndex(paths: readonly string[]): PathIndex {
  let index = pathIndexes.get(paths);
  if (!index) {
    index = { prefixes: new Set(), parents: new Set(), roots: new Map() };
    for (const candidate of paths) {
      const parts = candidate.split(".");
      index.roots.set(parts[0], (index.roots.get(parts[0]) || 0) + 1);
      for (let count = 1; count <= parts.length; count++) {
        const prefix = parts.slice(0, count).join(".");
        index.prefixes.add(prefix);
        if (count < parts.length) index.parents.add(prefix);
      }
    }
    pathIndexes.set(paths, index);
  }
  return index;
}

const openPaths = new WeakMap<readonly string[], ReadonlySet<string>>();
/** Fields such as parsed XML or JSON without a schema: what they contain is only known at run time. */
export function markOpenPaths(paths: string[], open: ReadonlySet<string> | undefined): string[] {
  if (open?.size) openPaths.set(paths, open);
  return paths;
}
export const openPathsOf = (paths: readonly string[]) => openPaths.get(paths);

function fieldMissing(paths: readonly string[], index: PathIndex, path: string): boolean {
  if (index.prefixes.has(path)) return false;
  const open = openPaths.get(paths);
  if (!open) return true;
  for (let end = path.lastIndexOf("."); end > 0; end = path.lastIndexOf(".", end - 1)) {
    const parent = path.slice(0, end);
    // "parent.*" marks a list with known fields that can hold more, such as the columns of a CSV header.
    if (index.prefixes.has(parent)) return !open.has(`${parent}.*`) && (index.parents.has(parent) || !open.has(parent));
  }
  return true;
}

/** Design-time checks only; dynamic expression results are checked at runtime. */
export function validateMapping(value: unknown, fieldType: string, paths: string[] = []): string {
  const text = String(value ?? "").trim();
  if (!text) return "";
  const stack: string[] = [];
  let quote = "", escaped = false, unquoted = "";
  // A mapping that is one known field works whatever its name contains, also a quote as in ${Start.o'neil}.
  const whole = /^\$\{([^{}]+)\}$/.exec(text)?.[1].trim();
  if (whole && /["'()[\]]/.test(whole) && pathIndex(paths).prefixes.has(whole)) return "";
  for (const character of text) {
    if (quote) {
      if (escaped) escaped = false;
      else if (character === "\\") escaped = true;
      else if (character === quote) quote = "";
      unquoted += " ";
      continue;
    }
    if (character === "'" || character === '"') { quote = character; unquoted += " "; continue; }
    unquoted += character;
    if ("([{".includes(character)) stack.push(character);
    else if (")]}".includes(character) && stack.pop() !== ({ ")": "(", "]": "[", "}": "{" } as Record<string, string>)[character]) return "Check the expression's brackets and parentheses.";
  }
  if (quote) return "Close the string with a matching quote.";
  if (stack.length) return "Close the expression's brackets and parentheses.";
  for (const match of unquoted.matchAll(/\$\{([^}]*)\}/g)) {
    const path = match[1].trim();
    // Names in any script, emojis, #text, @attributes and Q~namespace~name keys are valid backend fields; [-1] is the last item and [*] every item.
    // Spaces and signs such as & are only accepted in the name of a field that exists, so that a formula inside ${} is still found.
    if (!/^(?:[\w@#%~:-]|[^\x00-\x7F\s])+(?:\.(?:[\w@#%~:-]|[^\x00-\x7F\s])+|\[(?:-?\d+|\*)\])*$/u.test(path) && !pathIndex(paths).prefixes.has(path.replace(/\[-?\d+\]/g, ""))) return "Enter a valid source field path inside ${…}.";
    const root = path.split(/[.[]/)[0];
    // ${connections.name} is the short form of a property. Validate Project names the ones no environment has.
    if (["properties", "connections", "vars", "context", "tasks"].includes(root)) continue;
    // A known path equals the field or descends from it exactly when the field is one of the dotted prefixes.
    const index = pathIndex(paths);
    if (root === "activities") {
      const activityRoot = path.split('.').slice(0, 3).join('.');
      if (index.parents.has(activityRoot) && fieldMissing(paths, index, path.replace(/\[(?:-?\d+|\*)\]/g, ""))) return `Source field not found: ${path}.`;
      continue;
    }
    const normalized = path.replace(/\[(?:-?\d+|\*)\]/g, "").replace(/\.\d+(?=\.|$)/g, "");
    const candidates = index.roots.get(root) || 0;
    if (!candidates) return `Unknown mapping source: ${root}.`;
    if (candidates > 1 && fieldMissing(paths, index, normalized)) return `Source field not found: ${path}.`;
  }
  if (/^\.\.?(?:\/(?:[\w@#%~.:-]|[^\x00-\x7F\s])+(?:\[\d+\])*)*$/u.test(text)) return "";
  if (unquoted.includes("${") || /[\w:-]+\s*\(/.test(unquoted)) return "";
  if (/^\$/.test(text)) return "Use ${source.field} for a field mapping.";
  const types = fieldType.toLowerCase().replace(/\bxs[d]?:/g, "").split("|");
  const quoted = /^(?:"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*')$/.test(text);
  let literal: unknown = quoted ? text.slice(1, -1) : text;
  if (!quoted) { try { literal = JSON.parse(text); } catch { /* Plain text is a string constant. */ } }
  const valid = types.some(type => {
    if (["string", "binary", "normalizedstring", "token", "date", "datetime", "time", "anyuri", "language", "name", "ncname", "id", "idref", "hexbinary", "base64binary"].includes(type)) return quoted;
    if (type === "any" || type === "anytype") return quoted || typeof literal !== "string";
    if (type.includes("array") || type.endsWith("[]")) return Array.isArray(literal);
    if (["object", "json", "complex"].includes(type)) return literal !== null && typeof literal === "object" && !Array.isArray(literal);
    if (type === "null") return literal === null;
    if (type === "boolean") return literal === true || literal === false;
    if (["integer", "int", "long", "short", "byte", "nonnegativeinteger", "positiveinteger"].includes(type)) {
      if (quoted || !/^-?\d{1,4096}$/.test(text)) return false;
      const integer = BigInt(text);
      return (type !== "nonnegativeinteger" || integer >= 0n) && (type !== "positiveinteger" || integer > 0n);
    }
    if (["number", "decimal", "double", "float"].includes(type)) return !quoted && /^-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(text) && Number.isFinite(Number(text));
    return true;
  });
  if (valid) return "";
  if (types.some(type => ["string", "binary", "normalizedstring", "token", "date", "datetime", "time", "anyuri", "language", "name", "ncname", "id", "idref", "hexbinary", "base64binary"].includes(type)) || ((types.includes("any") || types.includes("anytype")) && typeof literal === "string")) return "String constants must be enclosed in matching single or double quotes.";
  return `Enter a valid ${fieldType} value or map a source field.`;
}
