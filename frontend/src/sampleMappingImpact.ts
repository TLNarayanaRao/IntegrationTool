import { activityMappingIssues, activityReferenceName, mappingImpactFields, upstreamActivityDistances } from './ActivityEditor';
import { activityMappingRules, expandLoopExpression } from './mapperLoopMappings';
import type { Project } from './main';
import type { ValidationIssue } from './ValidationReview';

type Task = Project['tasks'][number];
type Field = { path: string; type?: string; repeating?: boolean; minOccurs?: string; maxOccurs?: string };

function indexedPath(path: string) {
  return path.trim().replace(/\[\d+\]/g, '').replace(/\.\d+(?=\.|$)/g, '');
}

function fieldChanges(before: Field[], after: Field[]) {
  const current = new Map(after.map(field => [field.path, field]));
  const changes = new Map<string, string>();
  for (const field of before) {
    const next = current.get(field.path);
    if (!next) changes.set(field.path, 'was removed');
    else if (field.type !== next.type) changes.set(field.path, `changed type from ${field.type || 'any'} to ${next.type || 'any'}`);
    else if (Boolean(field.repeating) !== Boolean(next.repeating) || (field.maxOccurs || '1') !== (next.maxOccurs || '1'))
      changes.set(field.path, 'changed how many values it accepts');
  }
  return changes;
}

function sourceReferences(value: unknown, scope?: string) {
  if (typeof value !== 'string') return [];
  const expanded: string = expandLoopExpression(value, scope);
  const matches = Array.from(expanded.matchAll(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\$\{([^}]+)\}/g), match => match[1])
    .filter((path): path is string => !!path).map(indexedPath);
  if (!matches.length && /^[A-Za-z_@][\w.@#-]*(?:\[\d+\][\w.@#-]*)*$/.test(expanded) && !['true', 'false', 'null'].includes(expanded))
    return [indexedPath(expanded)];
  return matches;
}

function lookupChange(path: string, changes: Map<string, string>) {
  const exact = indexedPath(path);
  for (let field = exact; field; field = field.slice(0, Math.max(0, field.lastIndexOf('.')))) {
    const reason = changes.get(field);
    if (reason && (field === exact || reason !== 'was removed')) return { field, reason };
  }
}

export function sampleMappingImpact(before: Project, tasks: Task[], schemas: Project['schemas']): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  const previousTasks = new Map(before.tasks.map(task => [task.id, task]));
  for (const task of tasks) {
    const previous = previousTasks.get(task.id);
    if (!previous || task === previous || task.library_origin) continue;
    const previousActivities = new Map(previous.activities.map(activity => [activity.id, activity]));
    const changes = new Map(task.activities.flatMap(activity => {
      const old = previousActivities.get(activity.id);
      if (!old || activity === old) return [];
      const from = mappingImpactFields(old, previous, before.tasks, before.schemas, before.resources);
      const to = mappingImpactFields(activity, task, tasks, schemas, before.resources);
      const input = fieldChanges(from.input, to.input);
      const priorInputs = new Map(from.input.map(field => [field.path, field]));
      if (to.input.some(field => field.required && (!priorInputs.get(field.path)?.required || input.has(field.path)))) {
        const previousMissing = new Set(activityMappingIssues(old, previous, before.tasks, before.schemas, before.resources, true).map(issue => issue.path));
        for (const issue of activityMappingIssues(activity, task, tasks, schemas, before.resources, true)) {
          if (previousMissing.has(issue.path)) continue;
          issues.push({ id: JSON.stringify([task.id, activity.id, issue.path, 'required']), severity: 'warning', category: 'Required input',
            taskId: task.id, activityId: activity.id, message: `${issue.path} · A required input is missing after the schema refresh.`,
            remedy: issue.error, target: { kind: 'input', field: issue.target ?? { path: issue.path } } });
        }
      }
      return [[activity.id, { input, source: fieldChanges(from.source, to.source), output: fieldChanges(from.output, to.output) }] as const];
    }));
    if (!changes.size) continue;

    for (const activity of task.activities) {
      const config = activity.config;
      const rules = ['mapper', 'native_map', 'transform', 'ai_transform'].includes(activity.type)
        ? (Array.isArray(config.mappings) ? config.mappings : []) : activityMappingRules(config.inputMappings || {});
      if (!rules.length) continue;
      const own = changes.get(activity.id);
      const upstream = upstreamActivityDistances(activity, task);
      const outputs = task.activities.flatMap(producer => {
        const output = changes.get(producer.id)?.output;
        const distance = upstream.get(producer.id);
        if (!output?.size || distance === undefined) return [];
        const aliases = [activityReferenceName(producer.name), `activities.${producer.id}.output`];
        if (distance === 1) aliases.push('last');
        return [{ aliases, name: producer.name, output }];
      });
      if (!own?.input.size && !own?.source.size && !outputs.length) continue;
      const loopSources = new Map<string, string>(rules.filter(rule => rule.enabled !== false && !rule.pending &&
        ['for-each', 'for-each-group'].includes(rule.operator || rule.$rule) && typeof (rule.select || rule.source) === 'string')
        .map(rule => [`${rule.occurrenceId || ''}:${rule.target}`, rule.select || rule.source]));
      for (const rule of rules) {
        if (typeof rule.target !== 'string' || !rule.target || rule.enabled === false || rule.pending) continue;
        const branches = Array.isArray(rule.whens) ? rule.whens : [];
        if (rule.constant === undefined && rule.source == null && rule.select == null && !branches.length && rule.otherwise == null) continue;
        if (rule.source === '' && !rule.select && rule.constant === undefined && !branches.length && rule.otherwise == null) continue;
        const target = own && lookupChange(rule.target, own.input);
        const reasons = new Set<string>();
        if (target) reasons.add(`Target ${target.field} ${target.reason}.`);
        let parentSource: string | undefined;
        for (let path = rule.target; path.includes('.') && !parentSource;) {
          path = path.slice(0, path.lastIndexOf('.'));
          parentSource = loopSources.get(`${rule.occurrenceId || ''}:${path}`);
        }
        const references = new Set([rule.constant === undefined ? rule.source : undefined, rule.select, rule.condition, rule.otherwise,
          ...branches.flatMap((branch: any) => [branch.source, branch.condition])]
          .flatMap(value => sourceReferences(value, parentSource)));
        for (const path of sourceReferences(rule.groupBy, rule.select || rule.source || parentSource)) references.add(path);
        for (const path of references) {
          const ownSource = own && lookupChange(path.replace(/^last\./, ''), own.source);
          if (ownSource) reasons.add(`Source ${ownSource.field} ${ownSource.reason}.`);
          for (const { aliases, name, output } of outputs) {
            const alias = aliases.find(alias => path.startsWith(`${alias}.`));
            const source = alias && lookupChange(path.slice(alias.length + 1), output);
            if (source) reasons.add(`Source ${name}.${source.field} ${source.reason}.`);
          }
        }
        if (!reasons.size) continue;
        issues.push({
          id: JSON.stringify([task.id, activity.id, rule.target, rule.occurrenceId]), severity: 'warning', category: 'Sample mapping',
          taskId: task.id, activityId: activity.id, message: `${rule.target} · ${[...reasons].join(' ')}`,
          remedy: target?.reason === 'was removed' ? 'Remap the saved expression to an available target or remove the old mapping.' : 'Review the mapping against the refreshed schema.',
          target: { kind: 'input', field: { path: rule.target, occurrenceId: rule.occurrenceId, removed: target?.reason === 'was removed' } },
        });
      }
    }
  }
  return issues;
}
