import { rewriteReferences } from "./activitySnippets";

export type DebugBreakpointPhase = 'before' | 'after';

export type DebugBreakpointRule = {
  task_id: string;
  activity_id: string;
  phase: DebugBreakpointPhase;
  mode: 'pause' | 'log';
  condition: string;
  every: number;
  log_expression: string;
};

export const breakpointKey = ({task_id, activity_id, phase}: Pick<DebugBreakpointRule, 'task_id' | 'activity_id' | 'phase'>) =>
  JSON.stringify([task_id, activity_id, phase]);

export function toggleBreakpointRules(rules: DebugBreakpointRule[], task: string, activity: string, choice: DebugBreakpointPhase | 'both') {
  const phases: DebugBreakpointPhase[] = choice === 'both' ? ['before', 'after'] : [choice];
  const matches = (rule: DebugBreakpointRule) => rule.task_id === task && rule.activity_id === activity && phases.includes(rule.phase);
  if (phases.every(phase => rules.some(rule => matches(rule) && rule.phase === phase))) return rules.filter(rule => !matches(rule));
  return [...rules, ...phases.filter(phase => !rules.some(rule => matches(rule) && rule.phase === phase)).map(phase => ({
    task_id: task, activity_id: activity, phase, mode: 'pause' as const, condition: '', every: 1, log_expression: '',
  }))];
}

type NamedActivities = { id: string; activities: { id: string }[] };

/**
 * An activity's id is its name, so a rename (or its Undo) replaces one id at the
 * same place in its task. Move the breakpoints along and update their expressions.
 * Returns the same array when nothing was renamed.
 */
export function followRenamedActivities(rules: DebugBreakpointRule[], before: readonly NamedActivities[], after: readonly NamedActivities[]) {
  if (!rules.length || before === after) return rules;
  const earlier = new Map(before.map(task => [task.id, task]));
  let next = rules;
  for (const task of after) {
    const old = earlier.get(task.id);
    if (!old || old === task || old.activities.length !== task.activities.length) continue;
    const oldIds = new Set(old.activities.map(item => item.id)), newIds = new Set(task.activities.map(item => item.id));
    const renamed: Record<string, string> = Object.create(null); // An activity can be called "constructor".
    old.activities.forEach((item, index) => {
      const id = task.activities[index].id;
      if (item.id !== id && !newIds.has(item.id) && !oldIds.has(id)) renamed[item.id] = id;
    });
    if (!Object.keys(renamed).length) continue;
    next = next.map(rule => rule.task_id !== task.id ? rule : { ...rule, activity_id: renamed[rule.activity_id] ?? rule.activity_id,
      condition: rewriteReferences(rule.condition, renamed), log_expression: rewriteReferences(rule.log_expression, renamed) });
  }
  return next;
}
