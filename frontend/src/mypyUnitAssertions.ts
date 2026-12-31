// MYPYUnit assertion kinds shown by the visual suite editor. The backend
// (backend/app/mypyunit.py) is the authority; these helpers only keep each
// assertion row in a shape it accepts: one check per value assertion, and a
// level and/or message filter for log assertions.
type Row = Record<string, unknown>;

export const assertionChecks = [
  ['equals', 'Equals'], ['exists', 'Exists'], ['missing', 'Is missing'], ['contains', 'Contains'],
  ['matches', 'Matches regular expression'], ['range', 'Number in range'], ['type', 'Is of type'],
] as const;
export type AssertionCheck = typeof assertionChecks[number][0];
export const assertionTypes = ['string', 'number', 'integer', 'boolean', 'object', 'array', 'null'] as const;
export const logLevels = ['ERROR', 'WARN', 'INFO', 'DEBUG', 'TRACE'] as const;
const VALUE_KEYS = ['equals', 'exists', 'contains', 'matches', 'range', 'type'];

const without = (row: Row, keys: string[]) => Object.fromEntries(Object.entries(row).filter(([key]) => !keys.includes(key)));

export function assertionCheck(row: Row): AssertionCheck {
  if ('equals' in row) return 'equals';
  if ('contains' in row) return 'contains';
  if ('matches' in row) return 'matches';
  if ('range' in row) return 'range';
  if ('type' in row) return 'type';
  return row.exists === false ? 'missing' : 'exists';
}

export function withAssertionCheck(row: Row, check: AssertionCheck): Row {
  const base = without(row, VALUE_KEYS);
  switch (check) {
    case 'equals': return {...base, equals: ''};
    case 'contains': return {...base, contains: ''};
    case 'matches': return {...base, matches: '.+'};
    case 'range': return {...base, range: {min: 0}};
    case 'type': return {...base, type: 'string'};
    default: return {...base, exists: check === 'exists'};
  }
}

/** Switch an assertion between observing a value and observing the job's log. */
export function withAssertionTarget(row: Row, on: string, target: () => Row): Row {
  if (on === 'log') return {on: 'log', level: 'ERROR', exists: true};
  const base = row.on === 'log' ? {path: '', exists: true} : without(row, ['level']);
  if (on === 'result') return {...without(base, ['task', 'activity', 'attempt']), on};
  return {...target(), ...base, on};
}

/** Parse a range bound typed by the user. Blank removes the bound. */
export function rangeBound(text: string): number | undefined | null {
  if (!text.trim()) return undefined;
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
}

export function assertionProblem(row: Row): string {
  if (row.on === 'log') {
    if (!('level' in row) && !('contains' in row) && !('matches' in row)) return 'Choose a level or message text to look for.';
    if ('matches' in row) return regexProblem(row.matches);
    return '';
  }
  if ('matches' in row) return regexProblem(row.matches);
  if ('range' in row) {
    const range = (row.range && typeof row.range === 'object' ? row.range : {}) as {min?: unknown; max?: unknown};
    if (range.min === undefined && range.max === undefined) return 'Enter a minimum, a maximum or both.';
    if (typeof range.min === 'number' && typeof range.max === 'number' && range.min > range.max) return 'The minimum is greater than the maximum.';
  }
  return '';
}

function regexProblem(pattern: unknown) {
  if (typeof pattern !== 'string' || !pattern) return 'Enter a regular expression.';
  if (pattern.length > 512) return 'Regular expressions are limited to 512 characters.';
  // Suites run with Python's re: flags at the start and (?P<name>…) are written differently there.
  const script = pattern.replace(/^\(\?[aiLmsux]+\)/, '').replace(/\(\?P</g, '(?<').replace(/\(\?P=(\w+)\)/g, '\\k<$1>').replace(/\(\?[aiLmsux]*(?:-[imsx]+)?:/g, '(?:');
  try { new RegExp(script); } catch { return 'This regular expression is not valid.'; }
  return '';
}
