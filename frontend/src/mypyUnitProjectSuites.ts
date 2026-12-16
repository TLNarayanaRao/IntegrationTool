import {isObject, type JsonObject} from './MypyUnitValueEditor';

export type ProjectTestSuites = Record<string, JsonObject>;

export function remapSuiteActivities(suites: ProjectTestSuites | undefined, aliases: ReadonlyMap<string, ReadonlyMap<string, string>>) {
  if (!suites || !aliases.size) return suites;
  return Object.fromEntries(Object.entries(suites).map(([name, suite]) => {
    if (!Array.isArray(suite.cases)) return [name, suite];
    const cases = suite.cases.map((testCase: unknown) => {
      if (!isObject(testCase)) return testCase;
      const next = {...testCase};
      for (const field of ['mocks', 'assertions', 'verify', 'verifyOrder']) {
        const rows = next[field];
        if (!Array.isArray(rows)) continue;
        next[field] = rows.map((row: unknown) => {
          if (!isObject(row) || typeof row.task !== 'string' || typeof row.activity !== 'string') return row;
          const activity = aliases.get(row.task)?.get(row.activity);
          return activity && activity !== row.activity ? {...row, activity} : row;
        });
      }
      return next;
    });
    return [name, {...suite, cases}];
  }));
}
