export function studioObjectName(value: string): string {
  return value.trim().replace(/\s+/g, "-");
}

// Use the same normalized name on the canvas and in mapping references.
export const activityReferenceName = (value: unknown) => String(value || "Activity")
  .trim()
  .replace(/[^A-Za-z0-9_-]+/g, "-")
  .replace(/-+/g, "-")
  .replace(/^-|-$/g, "") || "Activity";

/** First words of a reference that never mean an activity (runtime.py input_mapping_source). */
export const reservedReferenceNames: ReadonlySet<string> = new Set(["activities", "input", "last", "vars", "properties", "tasks", "context", "attributes", "connections"]);

export function newStudioId(): string {
  return crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2,"0")).join("");
}

export type NamedPackageObject = {id:string; name:string; package_path?:string};
type ObjectCategory = 'tasks' | 'resources' | 'schemas';
type NamedWorkspace = Record<ObjectCategory, readonly NamedPackageObject[]>;
const categories = {tasks:'task', resources:'connection', schemas:'schema'} as const;
export const studioNameKey = (value:string) => studioObjectName(value).normalize('NFKC').toLowerCase();

export function workspaceNameConflict(workspace:NamedWorkspace, name:string, folder:string, exclude?:{category:ObjectCategory; id:string}): string {
  const key = studioNameKey(name);
  if (!key) return 'Enter a name.';
  for (const category of Object.keys(categories) as ObjectCategory[]) {
    const existing = workspace[category].find(item => !(category === exclude?.category && item.id === exclude.id) &&
      studioNameKey(item.package_path || 'Default') === studioNameKey(folder || 'Default') && studioNameKey(item.name) === key);
    if (existing) return `A ${categories[category]} named “${existing.name}” already exists in package “${folder}”. Choose a different name or package.`;
  }
  return '';
}

export function schemaObjectName(value:string, previous = '') {
  const name = studioObjectName(value);
  const extension = previous.match(/\.[^./]+$/)?.[0] || '.xsd';
  return !name || name.toLowerCase().endsWith(extension.toLowerCase()) ? name : name + extension;
}

export function resolveWorkspaceSubtask<T extends NamedPackageObject & {kind:string}>(tasks: readonly T[], reference: string): T | undefined {
  const subtasks = tasks.filter(task => task.kind === 'subtask');
  const byId = subtasks.find(task => task.id === reference);
  if (byId) return byId;
  const key = (value:string) => value.split('/').map(studioNameKey).join('/');
  const matches = subtasks.filter(task => key(reference.includes('/') ? `${task.package_path || 'Default'}/${task.name}` : task.name) === key(reference));
  return matches.length === 1 ? matches[0] : undefined;
}

/** The Subtask lines of an MCP Server activity with every reference passed through replace. */
export const mapMcpTools = (value: unknown, replace: (task: string) => string) => String(value ?? '').split('\n').map(line => {
  const [task, ...rest] = line.split('|');
  return task.trim() ? [task.replace(task.trim(), () => replace(task.trim())), ...rest].join('|') : line;
}).join('\n');

/** Before a Subtask is renamed: calls that name it by its path switch to its ID, which never changes. */
export function pinTaskCalls<A extends {config: Record<string, any>}, T extends NamedPackageObject & {kind:string; library_origin?:unknown; activities:A[]}>(tasks: readonly T[], id: string): T[] {
  return tasks.map(task => {
    if (task.library_origin) return task;
    const activities = task.activities.map(activity => {
      const named = ['taskId', 'dynamicTaskId'].filter(field => {
        const value = activity.config?.[field];
        return typeof value === 'string' && value.trim() !== '' && value !== id && resolveWorkspaceSubtask(tasks, value.trim())?.id === id;
      });
      if (typeof activity.config?.mcpTools === 'string') {
        const mcpTools = mapMcpTools(activity.config.mcpTools, name => resolveWorkspaceSubtask(tasks, name)?.id === id ? id : name);
        if (mcpTools !== activity.config.mcpTools) return {...activity, config: {...activity.config, mcpTools}};
      }
      return named.length ? {...activity, config: {...activity.config, ...Object.fromEntries(named.map(field => [field, id]))}} : activity;
    });
    return activities.some((activity, index) => activity !== task.activities[index]) ? {...task, activities} : task;
  });
}

// Production properties can be edited in Studio, but never used for Run, Debug or tests.
// The same names as production_profile in backend/app/main.py: PRD, prod-eu and eu_prod2, but not pre-prod.
export const studioEnvironmentEnabled = (name: string) => !/(?<![a-z])(?:prod|production|prd)(?![a-z])/
  .test(name.toLowerCase().replace(/(?<![a-z])(?:pre|non)[\s_.-]*(?:prod|production|prd)(?![a-z])/g, " "));
