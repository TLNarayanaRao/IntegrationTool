// Pure helpers for MYPYUnit Studio tools: volatile-field suggestions and suite coverage.
// Keep volatilePaths in step with backend/app/mypyunit_studio.py::volatile_paths.

const UUID = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const DATETIME = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/;
const VOLATILE_KEYS = new RegExp('^(timestamp|ts|time|now|datetime|created(at|on|date|time)?|updated(at|on|date|time)?|modified(at|on)?|' +
  'lastmodified|processed(at|on)?|received(at|on)?|sent(at|on)?|generated(at|on)?|' +
  'uuid|guid|nonce|etag|correlationid|runid|executionid|requestid|traceid|spanid|messageid|jobid|' +
  'x-request-id|x-correlation-id|date)$', 'i');

const segment = (key: string) => key.replace(/~/g, '~0').replace(/\//g, '~1');
const isRecord = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);

/** Suggest JSON Pointers for values that change on every run (timestamps, UUIDs, run IDs). */
export function volatilePaths(value: unknown, limit = 50): string[] {
  const found: string[] = [];
  const add = (path: string) => { if (!found.includes(path)) found.push(path); };
  const visit = (node: unknown, path: string, depth: number) => {
    if (depth > 32 || found.length >= limit) return;
    if (isRecord(node)) {
      for (const [key, child] of Object.entries(node)) {
        const childPath = `${path}/${segment(key)}`;
        if (VOLATILE_KEYS.test(key) && (child === null || typeof child !== 'object')) { add(childPath); continue; }
        visit(child, childPath, depth + 1);
      }
    } else if (Array.isArray(node)) {
      for (const child of node.slice(0, 200)) visit(child, `${path}/*`, depth + 1);
    } else if (typeof node === 'string' && path && (UUID.test(node) || DATETIME.test(node))) {
      add(path);
    }
  };
  visit(value, '', 0);
  return found.slice(0, limit);
}

/** Validate an ignore list the same way the runtime does. Returns the error text or ''. */
export function ignorePathError(paths: string[]): string {
  if (paths.length > 100) return 'Use up to 100 ignored fields.';
  const bad = paths.find(path => !path.startsWith('/') || path.length > 512 || /~(?![01])/.test(path));
  return bad === undefined ? '' : `“${bad}” is not a JSON Pointer. Start with / (for example /createdAt or /items/*/id).`;
}

export type CoverageTask = {
  id: string; name: string; library_origin?: unknown;
  activities: {id: string; name: string; type?: string}[];
  transitions?: {source: string; target: string; type?: string}[];
};
export type CoverageResult = {
  case: number; mode: string; status: string;
  coverage: {task: string; activity: string; times: number; mocked: boolean}[];
  trace?: {task: string; activity: string; attempt: number; outcome: string}[];
};
export type ActivityCoverage = {id: string; name: string; type: string; runs: number; cases: number[]; mocked: boolean; errorPath: boolean};
export type TransitionCoverage = {source: string; target: string; type: string; covered: boolean; exact: boolean};
export type TaskCoverage = {
  id: string; name: string; activities: ActivityCoverage[]; transitions: TransitionCoverage[];
  activitiesCovered: number; errorPathsCovered: number; errorPaths: number; transitionsCovered: number;
};

/**
 * Combine every result of a suite run into per-task coverage.
 * A transition counts as exercised when both ends ran in the same execution; when a
 * trace was captured, error transitions also need a fault and success transitions a success
 * from their source (exact = true).
 */
export function suiteCoverage(tasks: CoverageTask[], results: CoverageResult[], focus: string[] = []): TaskCoverage[] {
  const observed = new Set(results.flatMap(result => result.coverage.map(row => row.task)));
  const wanted = new Set([...focus, ...observed]);
  return tasks.filter(task => !task.library_origin && wanted.has(task.id)).map(task => {
    const transitions = task.transitions ?? [];
    const errorTargets = new Set(transitions.filter(edge => edge.type === 'error').map(edge => edge.target));
    const activities = task.activities.map(activity => {
      const rows = results.flatMap(result => result.coverage.filter(row => row.task === task.id && row.activity === activity.id && row.times > 0)
        .map(row => ({row, result})));
      return {
        id: activity.id, name: activity.name, type: activity.type ?? '',
        runs: rows.reduce((sum, item) => sum + item.row.times, 0),
        cases: [...new Set(rows.map(item => item.result.case))].sort((a, b) => a - b),
        mocked: rows.length > 0 && rows.every(item => item.row.mocked),
        errorPath: activity.type === 'catch' || errorTargets.has(activity.id),
      };
    });
    const edges = transitions.map(edge => {
      let covered = false, exact = false;
      for (const result of results) {
        const ran = (id: string) => result.coverage.some(row => row.task === task.id && row.activity === id && row.times > 0);
        if (!ran(edge.source) || !ran(edge.target)) continue;
        const trace = (result.trace ?? []).filter(step => step.task === task.id && step.activity === edge.source);
        if (!trace.length) { covered = true; continue; }
        const outcome = edge.type === 'error' ? 'fault' : 'success';
        if (trace.some(step => step.outcome === outcome)) { covered = true; exact = true; break; }
      }
      return {source: edge.source, target: edge.target, type: edge.type ?? 'success', covered, exact};
    });
    const errorPaths = activities.filter(item => item.errorPath);
    return {
      id: task.id, name: task.name, activities, transitions: edges,
      activitiesCovered: activities.filter(item => item.runs > 0).length,
      errorPaths: errorPaths.length, errorPathsCovered: errorPaths.filter(item => item.runs > 0).length,
      transitionsCovered: edges.filter(edge => edge.covered).length,
    };
  });
}

export const percent = (part: number, total: number) => total ? Math.round(part * 100 / total) : 100;
