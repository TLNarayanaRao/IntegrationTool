export function loopFocusSuggestions(paths: string[], prefix: string, requested = false) {
  const unquoted = prefix.replace(/"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'/g, " ");
  if (/["']|\$\{?[^}]*$/.test(unquoted)) return [];
  const match = /(?:^|[\s(,=<>!])([\w.-]*)$/.exec(unquoted);
  if (!match || (!match[1] && !requested)) return [];
  const token = match[1].toLowerCase();
  return paths.filter(path => (path === "." || path === ".." || /^(?:current|current-element|current-group|current-grouping-key|position|parent-item)\(\)$/.test(path))
    && path.startsWith(token)).map(path => ({label: path, insert: path}));
}

export function mappingPathSuggestions(paths: string[], prefix: string): string[] {
  const token = prefix.match(/[\p{L}\p{N}_.@#%~\[\]-]+$/u)?.[0] || "";
  if (!token) return [];
  const candidates = new Set<string>();
  for (const path of paths) {
    // Include intermediate objects even when metadata lists only leaf fields.
    const parts = path.split(".");
    for (let count = 1; count <= parts.length; count++) candidates.add(parts.slice(0, count).join("."));
  }
  return [...candidates].filter(path => path.toLowerCase().startsWith(token.toLowerCase()) && path !== token)
    .sort((a, b) => a.split(".").length - b.split(".").length || a.localeCompare(b)).slice(0, 30);
}

export function completeMapping(prefix: string, suffix: string, insertion: string): string {
  // Field names may contain any letter (Straße, 注文), #text and Q~namespace~ keys.
  const token = /\$\{?[\p{L}\p{N}_.@#%~\[\]-]+$|[\p{L}\p{N}_:.@#%~\[\]-]+$/u;
  const replacement = token.test(prefix) ? prefix.replace(token, () => insertion) : prefix + insertion;
  return replacement + (suffix.startsWith("}") && insertion.endsWith("}") ? suffix.slice(1) : suffix);
}
