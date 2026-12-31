// Undo and redo. Studio never changes a project in place, so the history can keep the
// project objects themselves: an edit costs only what it changed, not a copy of everything.

/** The same content as JSON would show it: an undefined setting counts as a missing one. */
export function sameContent(left: any, right: any): boolean {
  if (left === right) return true;
  if (!left || !right || typeof left !== "object" || typeof right !== "object") return left !== left && right !== right;
  if (Array.isArray(left) !== Array.isArray(right)) return false;
  if (Array.isArray(left)) return left.length === right.length && left.every((item, index) => sameContent(item, right[index]));
  const has = (value: object, key: string) => Object.prototype.hasOwnProperty.call(value, key);
  for (const key of Object.keys(left)) if (left[key] !== undefined && !(has(right, key) && sameContent(left[key], right[key]))) return false;
  for (const key of Object.keys(right)) if (right[key] !== undefined && (!has(left, key) || left[key] === undefined)) return false;
  return true;
}

export const HISTORY_LIMIT = 100;
type WithTask = { active_task_id: string };

export class ProjectHistory<P extends WithTask> {
  past: P[] = [];
  future: P[] = [];
  /** The project before edits that are not one undo step yet. */
  pendingBase: P | null = null;
  constructor(public current: P) {}

  private keep(project: P) {
    this.past.push(project);
    if (this.past.length > HISTORY_LIMIT) this.past.splice(0, this.past.length - HISTORY_LIMIT);
  }
  /** Notes an edit. True when it still has to be committed as an undo step. */
  observe(project: P): boolean {
    if (sameContent(this.current, project)) return false;
    this.pendingBase ??= this.current;
    return true;
  }
  /** Makes the noted edits one undo step. */
  commit(latest: P) {
    const base = this.pendingBase;
    if (!base) return;
    this.pendingBase = null;
    // Opening another task is not a change to undo.
    if (sameContent({ ...base, active_task_id: "" }, { ...latest, active_task_id: "" })) return;
    this.keep(base);
    this.current = latest;
    this.future = [];
  }
  /** The project to show, always as a new object, so that restoring it counts as a change. */
  undo(): P | undefined {
    const previous = this.past.pop();
    if (!previous) return undefined;
    this.future.push(this.current);
    return this.current = { ...previous };
  }
  redo(): P | undefined {
    const next = this.future.pop();
    if (!next) return undefined;
    this.keep(this.current);
    return this.current = { ...next };
  }
}
