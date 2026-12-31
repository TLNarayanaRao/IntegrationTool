export function loopFocusSuggestions(paths: string[], prefix: string, requested = false) {
  const unquoted = prefix.replace(/"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'/g, " ");
  if (/["']|\$\{?[^}]*$/.test(unquoted)) return [];
  const match = /(?:^|[\s(,=<>!])([\w.-]*)$/.exec(unquoted);
  if (!match || (!match[1] && !requested)) return [];
  const token = match[1].toLowerCase();
  return paths.filter(path => (path === "." || path === ".." || /^(?:current|current-element|current-group|current-grouping-key|position|parent-item)\(\)$/.test(path))
    && path.startsWith(token)).map(path => ({label: path, insert: path}));
}

// Sorted once per paths array (shallow first, then by name); each keystroke only scans it.
const sortedCandidates = new WeakMap<readonly string[], { path: string; lower: string }[]>();
function suggestionCandidates(paths: readonly string[]) {
  let sorted = sortedCandidates.get(paths);
  if (!sorted) {
    const candidates = new Set<string>();
    for (const path of paths) {
      // Include intermediate objects even when metadata lists only leaf fields.
      const parts = path.split(".");
      for (let count = 1; count <= parts.length; count++) candidates.add(parts.slice(0, count).join("."));
    }
    sorted = [...candidates].sort((a, b) => a.split(".").length - b.split(".").length || a.localeCompare(b))
      .map(path => ({ path, lower: path.toLowerCase() }));
    sortedCandidates.set(paths, sorted);
  }
  return sorted;
}

export function mappingPathSuggestions(paths: string[], prefix: string): string[] {
  const token = prefix.match(/[\p{L}\p{M}\p{So}\u200d\p{N}_.@#%~\[\]-]+$/u)?.[0] || "";
  if (!token) return [];
  const lower = token.toLowerCase(), result: string[] = [];
  for (const candidate of suggestionCandidates(paths)) {
    if (candidate.lower.startsWith(lower) && candidate.path !== token && result.push(candidate.path) >= 30) break;
  }
  return result;
}

const EXPRESSION_WORDS = /(?:^|\s)(?:and|or|div|mod|eq|ne|lt|le|gt|ge|is|if|then|else|return|in|to|union|except|intersect|satisfies)\s+$/i;

/**
 * Whether the text typed so far still needs completing, so the first suggestion is
 * highlighted and Enter applies it. A finished value (true, 10, a known path) and
 * plain sentences are left as typed.
 */
export function completionExpected(prefix: string, paths: readonly string[]): boolean {
  const token = prefix.match(/[\p{L}\p{M}\p{So}\u200d\p{N}_:.@#%~\[\]-]+$/u)?.[0];
  if (!token) return false;
  const before = prefix.slice(0, -token.length);
  if (!before.trim() && /^(?:true|false|null|(?=.*\d)[-+]?[\d.,:-]+)$/i.test(token)) return false;
  if (!/\$\{?$/.test(before) && paths.includes(token) && !/^\.+$/.test(token)) return false;
  return !(/^[^$("'=<>+*/|\[]*[^\s$("'=<>+*/|\[]\s+$/.test(before) && !EXPRESSION_WORDS.test(before));
}

export function completeMapping(prefix: string, suffix: string, insertion: string): string {
  // Field names may contain any letter (Straße, 注文), #text and Q~namespace~ keys.
  const token = /\$\{?[\p{L}\p{M}\p{So}\u200d\p{N}_.@#%~\[\]-]+$|[\p{L}\p{M}\p{So}\u200d\p{N}_:.@#%~\[\]-]+$/u;
  const replacement = token.test(prefix) ? prefix.replace(token, () => insertion) : prefix + insertion;
  return replacement + (suffix.startsWith("}") && insertion.endsWith("}") ? suffix.slice(1) : suffix);
}
