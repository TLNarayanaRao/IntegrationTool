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
