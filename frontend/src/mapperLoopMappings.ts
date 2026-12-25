export const XML_ORDER_FIELD = '#xmlOrder';
export type XmlChoice = {id:number; arm:number};
type Field = {path:string; type?:string; validationType?:string; repeating?:boolean; maxOccurs?:string; required?:boolean; xmlNamespace?:string; xmlName?:string; xmlChoices?:readonly XmlChoice[]};
export type RepeatingDropMode = 'copy-of' | 'smart-map' | 'for-each';

export function dataComposeRuleList(mappings: unknown) {
  if (Array.isArray(mappings)) return mappings;
  return mappings && typeof mappings === 'object' ?
    Object.entries(mappings).map(([target, source]) => ({target, source})) : [];
}

export function activeDataComposeRules<T extends {target: string; [key: string]: any}>(mappings: T[]): T[] {
  const enabled = (rule: T) => rule.enabled !== false && !rule.pending;
  const loop = (rule: T) => ['for-each', 'for-each-group'].includes(rule.operator || rule.$rule);
  const target = (rule: T) => rule.target.replace(/^\.+|\.+$/g, '');
  const key = (scope: string | undefined, path: string) => JSON.stringify([scope || '', path]);
  const rules = mappings.filter(rule => typeof rule?.target === 'string' && rule.target);
  const closed = new Set(rules.filter(rule => loop(rule) && !enabled(rule)).map(rule => key(rule.occurrenceId, target(rule))));
  if (closed.size) {
    for (const rule of rules) if (loop(rule) && enabled(rule)) closed.delete(key(rule.occurrenceId, target(rule)));
  }
  const belowInactiveLoop = (rule: T) => {
    if (!closed.size) return false;
    const scope = rule.duplicateOf ? rule.parentOccurrenceId : rule.occurrenceId;
    let path = target(rule);
    while (path.includes('.')) {
      path = path.slice(0, path.lastIndexOf('.'));
      if (closed.has(key(scope, path))) return true;
    }
    return false;
  };
  const inactive = new Set<string>(), children = new Map<string, string[]>();
  for (const rule of rules) {
    if (!rule.duplicateOf || !rule.occurrenceId) continue;
    const siblings = children.get(rule.parentOccurrenceId) || [];
    siblings.push(rule.occurrenceId);
    children.set(rule.parentOccurrenceId, siblings);
    if (!enabled(rule) || belowInactiveLoop(rule) || (rule.constant === undefined && !String(rule.select || rule.source || '').trim())) {
      inactive.add(rule.occurrenceId);
    }
  }
  for (const id of inactive) for (const child of children.get(id) || []) inactive.add(child);
  return rules.filter(rule => enabled(rule) && !inactive.has(rule.occurrenceId) && !belowInactiveLoop(rule));
}

export function emptyRepeatOccurrence(target: string, targetType: string | undefined, occurrenceId: string, selectedOccurrence?: string, previous?: any) {
  const grouped = previous?.operator === 'for-each-group';
  return {target, targetType, source:'', operator:grouped ? 'for-each-group' : 'for-each',
    ...(grouped ? {groupBy:''} : {}), functions:[], enabled:true, occurrenceId,
    parentOccurrenceId:previous?.duplicateOf ? previous.parentOccurrenceId : selectedOccurrence,
    duplicateOf:selectedOccurrence || 'primary'};
}

export function removeRepeatOccurrence(mappings: any[], occurrenceId: string) {
  const removed = new Set([occurrenceId]);
  for (const id of removed) for (const rule of mappings) {
    if (rule.parentOccurrenceId === id && rule.occurrenceId) removed.add(rule.occurrenceId);
  }
  return mappings.filter(rule => !removed.has(rule.occurrenceId));
}

/** Clear a target subtree in its occurrence, including nested duplicate branches. */
export function removeMappingSubtree(mappings: any[], target: string, occurrenceId?: string, duplicateRoot = false) {
  if (duplicateRoot && occurrenceId) return removeRepeatOccurrence(mappings, occurrenceId);
  const below = (path: string) => path.startsWith(target + '.');
  const removedOccurrences = new Set<string>();
  const occurrenceRoots = new Map<string, any>();
  for (const rule of mappings) {
    if (!rule.occurrenceId) continue;
    const root = occurrenceRoots.get(rule.occurrenceId);
    if (!root || rule.target.length < root.target.length) occurrenceRoots.set(rule.occurrenceId, rule);
  }
  for (const rule of occurrenceRoots.values()) {
    if (rule.parentOccurrenceId === occurrenceId && below(rule.target)) {
      removedOccurrences.add(rule.occurrenceId);
    }
  }
  for (const id of removedOccurrences) for (const rule of mappings) {
    if (rule.parentOccurrenceId === id && rule.occurrenceId) removedOccurrences.add(rule.occurrenceId);
  }
  return mappings.filter(rule => !removedOccurrences.has(rule.occurrenceId) &&
    !(rule.occurrenceId === occurrenceId && (rule.target === target || below(rule.target))));
}

function resolveMappingSource(expression: unknown, sources: any[]) {
  if (typeof expression !== 'string') return;
  const path = expression.match(/^\$\{([^}]+)\}$/)?.[1];
  if (!path) return;
  let root = '', source:any;
  const legacy = path.match(/^activities\.([^.]+)\.output(?:\.(.*))?$/);
  const named = sources.reduce((best, item) => item.prefix && (path === item.prefix || path.startsWith(item.prefix + '.')) &&
    (!best || item.prefix.length > best.prefix.length) ? item : best, undefined);
  if (named) { source = named; root = path.slice(named.prefix.length + 1); }
  else if (legacy) { source=sources.find(s=>s.activity?.id===legacy[1]);root=legacy[2] || ''; }
  else {
    const [name,...parts]=path.split('.'); root=parts.join('.');
    source=sources.find(s=>name==='input' ? s.activity?.type==='start' : name==='last' ? s.distance===1 : s.reference===name || s.activity?.id===name);
  }
  if (source) return {path, prefix: root ? root + '.' : '', fields: source.fields ?? []};
}

/** Rebuild only the generated bindings owned by the loop being edited. */
export function autoMapLoopChildren(fields:Field[], mappings:any[], target:string, expression:any, sources:any[], occurrenceId?:string, smart = false):any[] {
  const prefix = target + '.';
  const nested = (rule:any) => rule.occurrenceId === occurrenceId && rule.target.startsWith(prefix);
  const independentLoops = new Set(mappings.filter(rule => nested(rule) && isLoop(rule) && !rule.autoGenerated).map(rule => rule.target));
  const owned = (path:string) => {
    for (let parent = path; parent.includes('.');) {
      parent = parent.slice(0, parent.lastIndexOf('.'));
      if (independentLoops.has(parent)) return false;
      if (parent === target) break;
    }
    return true;
  };
  const next = mappings.filter(rule => !nested(rule) || !rule.autoGenerated || !owned(rule.target));
  return mapComplexSubtree(fields, next, target, expression, sources, occurrenceId, smart).rules;
}

type Branch = {path: string; children: Map<string, Branch>; field?: Field};
export type ComplexDropReport = {target: string; occurrenceId?: string; mapped: number; unmatched: Field[]; blocked?: boolean; choiceConflicts?: boolean; orderBindings?: number};
type Loop = {rule: any; parent?: Loop};

function schemaBranch(root: string, fields: Field[]): Branch {
  const tree: Branch = {path: root, children: new Map()};
  const prefix = root ? root + '.' : '';
  for (const field of fields) {
    if (field.path === root) {
      tree.field = field;
      continue;
    }
    if (!field.path.startsWith(prefix)) continue;
    let branch = tree;
    for (const name of field.path.slice(prefix.length).split('.')) {
      let child = branch.children.get(name);
      if (!child) {
        child = {path: branch.path ? branch.path + '.' + name : name, children: new Map()};
        branch.children.set(name, child);
      }
      branch = child;
    }
    branch.field = field;
  }
  return tree;
}

const isLoop = (rule: any) => ['for-each', 'for-each-group'].includes(rule?.operator || rule?.$rule);
const expressionOf = (rule: any) => rule?.select || rule?.source;
const hasMapping = (rule: any) => rule && rule.enabled !== false && !rule.pending &&
  (rule.constant !== undefined || rule.operator === 'choose' && rule.whens?.length ||
    (expressionOf(rule) !== undefined && expressionOf(rule) !== ''));
export function remainingComplexFields(report: ComplexDropReport, rules: any[]): Field[] {
  const bound = new Map(rules.filter(rule => rule.occurrenceId === report.occurrenceId && hasMapping(rule))
    .map(rule => [rule.target, rule]));
  return report.unmatched.filter(field => {
    if (bound.has(field.path)) return false;
    for (let parent = field.path; parent.includes('.');) {
      parent = parent.slice(0, parent.lastIndexOf('.'));
      const rule = bound.get(parent);
      if (rule && !isLoop(rule)) return false;
    }
    return true;
  });
}
const repeatingField = (field?: Field) => field?.repeating ??
  (/array|\[\]/i.test(field?.type || '') || field?.maxOccurs === 'unbounded' || Number(field?.maxOccurs) > 1);

function fieldType(field?: Field): string {
  const type = (field?.validationType || field?.type || 'any').toLowerCase().replace(/^.*:/, '').replace(/\[\]$/, '');
  if (/^(?:u?int(?:8|16|32|64)?|unsigned(?:byte|short|long|int)|long|short|byte|(?:nonpositive|nonnegative|positive|negative)?integer)$/.test(type)) return 'integer';
  if (['decimal', 'float', 'double', 'number'].includes(type)) return 'number';
  return type;
}

type LeafPlan = {field: Field; source?: Field; rule: any; loop?: Loop; previous?: any};

function conflictingChoiceLeaves(plans: LeafPlan[]): Set<LeafPlan> {
  const groups = new Map<number, Map<number, LeafPlan[]>>();
  for (const plan of plans) for (const {id, arm} of plan.field.xmlChoices || []) {
    const arms = groups.get(id) ?? new Map<number, LeafPlan[]>();
    groups.set(id, arms);
    const members = arms.get(arm) ?? [];
    arms.set(arm, members);
    members.push(plan);
  }
  const conflicts = new Set<LeafPlan>();
  for (const arms of groups.values()) {
    if (arms.size < 2) continue;
    const constraints = [...arms.values()].map(members => {
      const shared = new Map(members[0].source?.xmlChoices?.map(({id, arm}) => [id, arm]));
      for (const member of members.slice(1)) {
        const choices = new Map(member.source?.xmlChoices?.map(({id, arm}) => [id, arm]));
        for (const [id, arm] of shared) if (choices.get(id) !== arm) shared.delete(id);
      }
      return shared;
    });
    // Multiple target arms are safe only when the corresponding source arms
    // are mutually exclusive in the schema of the same source subtree.
    const exclusive = [...constraints[0].keys()].some(id => constraints.every(choice => choice.has(id)) &&
      new Set(constraints.map(choice => choice.get(id))).size === arms.size);
    if (!exclusive) for (const members of arms.values()) for (const member of members) conflicts.add(member);
  }
  return conflicts;
}

/** Plan editable leaf bindings and nested loops without replacing existing expressions. */
export function mapComplexSubtree(fields: Field[], rules: any[], target: string, expression: string, sources: any[],
                                  occurrenceId?: string, smart = false) {
  const source = resolveMappingSource(expression, sources);
  const report: ComplexDropReport = {target, occurrenceId, mapped: 0, unmatched: []};
  const targetTree = schemaBranch(target, fields);
  const sourceTree = source ? schemaBranch(source.prefix.slice(0, -1), source.fields.map((field: any) => ({...field, path: field.key}))) : undefined;
  const existing = new Map(rules.filter(rule => rule.occurrenceId === occurrenceId).map(rule => [rule.target, rule]));
  const plans: LeafPlan[] = [], fixed: LeafPlan[] = [];
  const orderPlans: {target:string; source:string; aliases:[string,string][]; loop?:Loop}[] = [];
  const replaced = new Set<any>();
  const neededLoops = new Set<any>();
  type NameIndex = {local: Map<string, string | null>; qualified: Map<string, string | null>};
  const normalized = new WeakMap<Map<string, Branch>, NameIndex>();
  const normalize = (name: string) => {
    const folded = name.toLowerCase();
    return smart ? folded.replace(/[-_]/g, '') : folded;
  };
  const names = (children: Map<string, Branch>) => {
    let index = normalized.get(children);
    if (!index) {
      index = {local: new Map(), qualified: new Map()};
      const add = (index: Map<string, string | null>, name: string, key: string) =>
        index.set(name, index.has(name) ? null : key);
      for (const [key, branch] of children) {
        const name = normalize(branch.field?.xmlName || key);
        add(index.local, name, key);
        if (branch.field?.xmlName) add(index.qualified, (branch.field.xmlNamespace || '') + '\0' + name, key);
      }
      normalized.set(children, index);
    }
    return index;
  };
  const matchingBranch = (from: Map<string, Branch>, to: Map<string, Branch>, key: string) => {
    if (from.has(key)) return from.get(key);
    const target = to.get(key)?.field;
    const name = normalize(target?.xmlName || key);
    const sourceIndex = names(from), targetIndex = names(to);
    const qualified = (target?.xmlNamespace || '') + '\0' + name;
    const sameNamespace = target?.xmlName && targetIndex.qualified.get(qualified) === key && sourceIndex.qualified.get(qualified);
    if (sameNamespace && !to.has(sameNamespace)) return from.get(sameNamespace);
    const candidate = sourceIndex.local.get(name);
    return candidate != null && !to.has(candidate) && targetIndex.local.get(name) === key ? from.get(candidate) : undefined;
  };
  const visit = [{target: targetTree, source: sourceTree, loop: undefined as Loop | undefined}];
  for (let parent = target; parent.includes('.');) {
    parent = parent.slice(0, parent.lastIndexOf('.'));
    const rule = existing.get(parent);
    if (hasMapping(rule) && !isLoop(rule)) {
      report.blocked = true;
      return {rules, report};
    }
  }
  while (visit.length) {
    const frame = visit.pop()!;
    const {target: branch, source: candidate} = frame;
    const rule = existing.get(branch.path);
    const bound = hasMapping(rule);
    const root = branch === targetTree;
    if (bound && !isLoop(rule)) {
      if (root) report.blocked = true;
      else if (branch.field?.xmlChoices?.length) fixed.push({field: branch.field, rule});
      continue;
    }
    const match = candidate && (root || repeatingField(branch.field) === repeatingField(candidate.field)) &&
      !!branch.children.size === !!candidate.children.size ? candidate : undefined;
    const sourcePath = match && source ? '${' + source.path + (root ? '' : '.' + match.path.slice(source.prefix.length)) + '}' : undefined;
    let loop = frame.loop;
    if (branch.children.size) {
      let children = match?.children;
      if (!root && repeatingField(branch.field)) {
        if (rule && (!bound || !isLoop(rule) || expressionOf(rule) !== sourcePath)) children = undefined;
        else if (!rule && sourcePath) loop = {parent: loop, rule: {
          target: branch.path, source: sourcePath, select: sourcePath, operator: 'for-each',
          targetType: branch.field?.type || 'object', functions: [], enabled: true, occurrenceId,
          mapChildren: true, autoGenerated: true, omitMissing: true,
        }};
      }
      if (children?.has(XML_ORDER_FIELD) && branch.children.has(XML_ORDER_FIELD) && sourcePath) {
        const orderTarget = branch.path + '.' + XML_ORDER_FIELD;
        const aliases: [string,string][] = [];
        for (const [key, child] of branch.children) {
          if (key === XML_ORDER_FIELD) continue;
          const counterpart = matchingBranch(children, branch.children, key);
          if (counterpart) aliases.push([counterpart.path.slice(counterpart.path.lastIndexOf('.') + 1), child.path]);
        }
        if (!hasMapping(existing.get(orderTarget))) {
          orderPlans.push({target: orderTarget, source: sourcePath.slice(0,-1) + '.' + XML_ORDER_FIELD + '}', aliases, loop});
        }
      }
      for (const [name, child] of [...branch.children].reverse()) {
        if (name === XML_ORDER_FIELD) continue;
        visit.push({target: child, source: children && matchingBranch(children, branch.children, name), loop});
      }
      continue;
    }
    if (root || !branch.field) continue;
    const from = fieldType(match?.field), to = fieldType(branch.field);
    const compatible = from === to || from === 'any' || to === 'any' || from === 'integer' && to === 'number';
    const blank = rule && rule.enabled !== false && !rule.pending && (!rule.operator || rule.operator === 'direct') &&
      expressionOf(rule) === '';
    if (!sourcePath || !compatible || rule && !blank) {
      report.unmatched.push(branch.field);
      continue;
    }
    let targetType = branch.field.type || 'any';
    if (repeatingField(branch.field) && !/array|\[\]/i.test(targetType)) targetType += '[]';
    plans.push({field: branch.field, source: match?.field, previous: blank ? rule : undefined, loop,
      rule: {target: branch.path, source: sourcePath, targetType, functions: [], enabled: true,
        occurrenceId, autoGenerated: true, omitMissing: true}});
  }
  const conflicts = conflictingChoiceLeaves([...fixed, ...plans]);
  const added = [];
  for (const plan of plans) {
    if (conflicts.has(plan)) {report.choiceConflicts = true; report.unmatched.push(plan.field); continue;}
    if (plan.previous) replaced.add(plan.previous);
    added.push(plan.rule);
    report.mapped++;
    for (let parent = plan.loop; parent; parent = parent.parent) neededLoops.add(parent.rule);
  }
  if (orderPlans.length) {
    const mappedPaths = new Set<string>();
    for (const rule of [...existing.values(), ...added]) if (hasMapping(rule)) {
      for (let path = rule.target; path && !mappedPaths.has(path);) {
        mappedPaths.add(path);
        const last = path.lastIndexOf('.');
        path = last >= 0 ? path.slice(0,last) : '';
      }
    }
    for (const plan of orderPlans) {
      const aliases = Object.fromEntries(plan.aliases.filter(([, path]) => mappedPaths.has(path))
        .map(([key,path]) => [key,path.slice(path.lastIndexOf('.') + 1)]));
      if (Object.keys(aliases).length < 2) continue;
      const previous = existing.get(plan.target);
      if (previous) replaced.add(previous);
      report.orderBindings = (report.orderBindings || 0) + 1;
      added.push({target: plan.target, source: plan.source, targetType: 'string[]', occurrenceId,
        functions: [], enabled: true, autoGenerated: true, omitMissing: true, xmlOrderAliases: aliases});
      for (let parent = plan.loop; parent; parent = parent.parent) neededLoops.add(parent.rule);
    }
  }
  return {rules: [...rules.filter(rule => !replaced.has(rule)), ...neededLoops, ...added], report};
}

export function mapRepeatingDrop(fields:Field[], mappings:any[], target:string, source:string, sources:any[], mode:RepeatingDropMode, occurrenceId?:string) {
  const field = fields.find(entry => entry.path === target);
  if (!field?.repeating) return mappings;
  const below = (rule:any) => rule.target.startsWith(target + '.');
  const hidden = new Set<string>();
  if (mode === 'copy-of') {
    const copies = mappings.filter(rule => rule.occurrenceId && rule.duplicateOf && below(rule));
    const collect = (owner?:string) => {
      for (const copy of copies) if (copy.parentOccurrenceId === owner && !hidden.has(copy.occurrenceId)) {
        hidden.add(copy.occurrenceId);
        collect(copy.occurrenceId);
      }
    };
    collect(occurrenceId);
  }
  const previous = mappings.find(rule => rule.target === target && rule.occurrenceId === occurrenceId);
  const replacement = {target, source, targetType:field.type || 'any', occurrenceId, functions:[], enabled:true,
    ...(previous?.duplicateOf ? {duplicateOf:previous.duplicateOf, parentOccurrenceId:previous.parentOccurrenceId} : {}),
    ...(mode !== 'copy-of' && previous?.itemExpression ? {itemExpression:previous.itemExpression} : {}),
    ...(mode !== 'copy-of' && previous?.sortBy ? {sortBy:previous.sortBy, sortOrder:previous.sortOrder} : {}),
    ...(mode !== 'copy-of' && previous?.loopVariables?.length ? {loopVariables:previous.loopVariables} : {}),
    ...(mode === 'copy-of' ? {operator:'copy-of'} : {operator:'for-each', select:source})};
  const next = mappings.filter(rule => !hidden.has(rule.occurrenceId) &&
    !(mode === 'copy-of' && rule.occurrenceId === occurrenceId && below(rule)))
    .map(rule => rule === previous ? replacement : rule);
  if (!previous) next.push(replacement);
  return mode === 'copy-of' ? next : autoMapLoopChildren(fields, next, target, source, sources, occurrenceId, mode === 'smart-map');
}

const occurrencesKey = '$occurrences';

export function activityMappingRules(mappings:Record<string, any>): any[] {
  const primary = Object.entries(mappings).filter(([path]) => path !== occurrencesKey).map(([target,value]) =>
    value && typeof value === 'object' && value.$rule ? {...value,target,operator:value.$rule,inputValue:value}
      : {target,source:value,inputValue:value});
  return [...primary, ...(Array.isArray(mappings[occurrencesKey]) ? mappings[occurrencesKey] : [])];
}

export function activityMappingsFromRules(rules:any[]) {
  const entries:[string,any][] = [], copies:any[] = [];
  for (const rule of rules) {
    const {target, operator, inputValue, ...value} = rule;
    if (rule.occurrenceId) copies.push({target,operator,...value});
    else if ('inputValue' in rule) entries.push([target,inputValue]);
    else if (operator || rule.autoGenerated || rule.constant !== undefined) {
      const {source, select, mapChildren, smartMatch, autoGenerated, omitMissing, xmlOrderAliases, itemExpression, sortBy, sortOrder, loopVariables, customChild} = value;
      entries.push([target,{$rule:operator || 'direct',source,...(select ? {select} : {}),...(mapChildren ? {mapChildren} : {}),
        ...(value.enabled === false ? {enabled:false} : {}),
        ...Object.fromEntries(['constant','condition','whens','otherwise','groupBy','pending']
          .filter(key => value[key] !== undefined).map(key => [key,value[key]])),
        ...(itemExpression ? {itemExpression} : {}),...(sortBy ? {sortBy,sortOrder} : {}),
        ...(loopVariables?.length ? {loopVariables} : {}),...(customChild ? {customChild} : {}),
        ...(smartMatch ? {smartMatch} : {}),...(autoGenerated ? {autoGenerated} : {}),...(omitMissing ? {omitMissing} : {}),...(xmlOrderAliases ? {xmlOrderAliases} : {})}]);
    }
    else entries.push([target,rule.source]);
  }
  if (copies.length) entries.push([occurrencesKey,copies]);
  return Object.fromEntries(entries);
}

/** Bridge the shared schema mapper to activities' existing path-keyed bindings. */
export function mapActivityRepeatingDrop(fields:Field[], mappings:Record<string, any>, target:string, source:string, sources:any[], mode:RepeatingDropMode, occurrenceId?:string) {
  const prefix = target + '.';
  const rules = activityMappingRules(mappings).filter(rule => occurrenceId || rule.occurrenceId || !rule.target.startsWith(prefix)
    || !/^\d+(?:\.|$)/.test(rule.target.slice(prefix.length)));
  const original = new Set(rules);
  return activityMappingsFromRules(mapRepeatingDrop(fields,rules,target,source,sources,mode,occurrenceId).map(rule => original.has(rule) ? rule : {
    ...rule,
    ...(rule.operator === 'for-each' && fields.some(field => field.path.startsWith(rule.target + '.')) ? {mapChildren:true} : {}),
    ...(mode === 'smart-map' && rule.target === target ? {smartMatch:true} : {}),
  }));
}

/** With `paths`, a field is shortened only when the short form can be read back as the same field. */
export function relativeLoopExpression(value:any, scope?:string, paths?:string[]):any {
  if (!scope || typeof value!=='string') return value;
  const root=scope.match(/^\$\{([^}]+)\}$/)?.[1], path=value.match(/^\$\{([^}]+)\}$/)?.[1];
  if (!root || !path?.startsWith(`${root}.`)) return value;
  const short = path.slice(root.length+1);
  return !paths || expandLoopExpression(short,scope,paths) === value ? short : value;
}

export function expandLoopExpression(value:any, scope?:string, paths?:string[]):any {
  const root=scope?.match(/^\$\{([^}]+)\}$/)?.[1];
  // Only plain relative paths are expanded; literals, functions and explicit references are untouched.
  const path = root && typeof value==='string' ? `${root}.${value}` : '';
  return root && typeof value==='string' && value.split('.').every(part => /^(?:[@#]?|@?Q~(?:%[\da-fA-F]{2}|[\w-])*~)[\p{L}_][\p{L}\p{N}_-]*$/u.test(part)) && !['true','false','null'].includes(value)
    && (!paths || paths.includes(path)) ? `\${${path}}` : value;
}
