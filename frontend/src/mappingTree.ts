export type MappingTreeField = { path: string; name: string; depth: number; type?: string; validationType?: string; repeating?: boolean; required?: boolean; minOccurs?: string; maxOccurs?: string; [key: string]: any };
export type MappingTreeRow = { kind: "loop" | "grouping" | "item" | "field"; key: string; field: MappingTreeField; rule: any; depth: number; ancestors: string[]; occurrenceId?: string; loopKey?: string; hasChildren: boolean; duplicateRoot?: boolean };

/** Statements wrap target nodes; duplicate occurrences include their whole subtree. */
export function mappingTreeRows(fields: MappingTreeField[], mappings: any[] | Record<string, any>, duplicateFields = fields): MappingTreeRow[] {
  const rules = Array.isArray(mappings) ? mappings : Object.entries(mappings || {}).map(([target, value]) => ({ target, ...(value && typeof value === "object" && "$rule" in value ? value : { source: value }) }));
  const result: MappingTreeRow[] = [];
  const indexFields = (schema: MappingTreeField[]) => {
    const fieldIndex = new Map(schema.map(field => [field.path, field]));
    const customChildren = new Map<string, Set<string | undefined>>();
    for (const rule of rules) {
      if (!rule.customChild) continue;
      const path = rule.target, end = path.lastIndexOf('.'), parent = fieldIndex.get(path.slice(0, end));
      if (!parent || fieldIndex.has(path) && !customChildren.has(path)) continue;
      if (!fieldIndex.has(path)) fieldIndex.set(path, {path, name:path.slice(end + 1), depth:parent.depth + 1, type:'any'});
      const scopes = customChildren.get(path) || new Set();
      scopes.add(rule.occurrenceId);
      customChildren.set(path, scopes);
    }
    const children = new Map<string, MappingTreeField[]>();
    const roots: MappingTreeField[] = [];
    for (const field of fieldIndex.values()) {
      let prefix = field.path, parent: MappingTreeField | undefined;
      while (prefix.includes('.')) {
        prefix = prefix.slice(0, prefix.lastIndexOf('.'));
        const candidate = fieldIndex.get(prefix);
        if (candidate?.depth === field.depth - 1) { parent = candidate; break; }
      }
      if (parent) { const entries = children.get(parent.path) || []; entries.push(field); children.set(parent.path, entries); }
      else roots.push(field);
    }
    return {children,roots,customChildren};
  };
  const primary = indexFields(fields);
  const duplicate = duplicateFields === fields ? primary : indexFields(duplicateFields);
  const ruleIndex = new Map<string, Map<string | undefined, any>>();
  const duplicates = new Map<string, any[]>();
  for (const rule of rules) {
    const occurrences = ruleIndex.get(rule.target) || new Map<string | undefined, any>();
    if (!occurrences.has(rule.occurrenceId)) occurrences.set(rule.occurrenceId, rule);
    ruleIndex.set(rule.target, occurrences);
    if (rule.occurrenceId && (rule.duplicateOf || ['for-each', 'for-each-group'].includes(rule.operator || rule.$rule))) {
      const copies = duplicates.get(rule.target) || []; copies.push(rule); duplicates.set(rule.target, copies);
    }
  }
  function visit(field: MappingTreeField, depth: number, ancestors: string[], occurrenceId?: string, duplicateRoot = false) {
    const rule = ruleIndex.get(field.path)?.get(occurrenceId);
    const key = `${occurrenceId || "primary"}:${field.path}`, loopKey = `${key}:loop`;
    const loop = ["for-each", "for-each-group"].includes(rule?.operator || rule?.$rule);
    const index = occurrenceId ? duplicate : primary;
    const descendants = (index.children.get(field.path) || []).filter(child => !index.customChildren.has(child.path) || index.customChildren.get(child.path)?.has(occurrenceId));
    const copy = (rule?.operator || rule?.$rule) === "copy-of" && rule.enabled !== false;
    if (loop && !duplicateRoot) {
      result.push({ kind: "loop", key: loopKey, field, rule, depth, ancestors, occurrenceId, loopKey, hasChildren: true });
      ancestors = [...ancestors, loopKey]; depth++;
      if ((rule.operator || rule.$rule) === "for-each-group") result.push({ kind: "grouping", key: `${key}:grouping`, field, rule, depth, ancestors, occurrenceId, loopKey, hasChildren: false });
    }
    result.push({ kind: "field", key, field, rule, depth, ancestors, occurrenceId, loopKey: loop && !duplicateRoot ? loopKey : undefined, hasChildren: !copy && !!descendants.length, duplicateRoot });
    if (duplicateRoot && (rule?.operator || rule?.$rule) === 'for-each-group') {
      result.push({kind:'grouping', key:`${key}:grouping`, field, rule, depth:depth+1, ancestors:[...ancestors,key], occurrenceId, hasChildren:false});
    }
    if (loop && (!descendants.length || rule.itemExpression)) {
      result.push({kind:'item', key:`${key}:item`, field, rule, depth:depth+1,
        ancestors:duplicateRoot ? [...ancestors,key] : ancestors, occurrenceId, hasChildren:false});
    }
    if (!copy) descendants.forEach(child => visit(child, depth + 1, [...ancestors, key], occurrenceId));
    if (!duplicateRoot) for (const duplicate of duplicates.get(field.path) || []) {
      if (duplicate.parentOccurrenceId !== occurrenceId) continue;
      // Older saved copies may lack duplicateOf. A loop inside their subtree is not itself a copy.
      if (!duplicate.duplicateOf && ancestors.some(key => {
        const prefix = key.slice(key.indexOf(':') + 1).replace(/:loop$/, '');
        return prefix !== field.path && ruleIndex.get(prefix)?.has(duplicate.occurrenceId);
      })) continue;
      visit(field, depth, loop ? ancestors.slice(0, -1) : ancestors, duplicate.occurrenceId, true);
    }
  }
  primary.roots.forEach(field => visit(field, field.depth, []));
  return result;
}
