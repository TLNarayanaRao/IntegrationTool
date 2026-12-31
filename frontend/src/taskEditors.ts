export type CloseEditorsMode = "one" | "left" | "right" | "others" | "all";

export function rememberClosedTaskEditors(history: string[], before: string[], after: string[], activeId: string) {
  const remaining = new Set(after);
  const closed = before.filter(id => !remaining.has(id));
  const newest = closed.includes(activeId)
    ? [activeId, ...closed.filter(id => id !== activeId).reverse()]
    : closed.reverse();
  return [...new Set([...newest, ...history.filter(id => !remaining.has(id))])].slice(0, 15);
}

export function closeTaskEditors(ids: string[], activeId: string, targetId: string, mode: CloseEditorsMode) {
  const index = ids.indexOf(targetId);
  const openIds = mode === "all" ? [] : index < 0 ? ids
    : mode === "others" ? [targetId]
      : mode === "left" ? ids.slice(index)
        : mode === "right" ? ids.slice(0, index + 1)
          : ids.filter(id => id !== targetId);
  const activeTaskId = openIds.includes(activeId) ? activeId : mode !== "one" && openIds.includes(targetId) ? targetId : openIds[Math.min(Math.max(index, 0), openIds.length - 1)] || null;
  return {openIds, activeTaskId};
}

/** The open tabs after Undo, Redo or a restored version brought back another project state. The task it
 * shows needs a tab when it had been deleted, or closed while others stayed open. */
export function taskTabsAfterRestore(open: string[], before: readonly { id: string }[], restored: { tasks: readonly { id: string }[]; active_task_id: string }) {
  const id = restored.active_task_id;
  if (open.includes(id) || !restored.tasks.some(task => task.id === id)) return open;
  return open.length || !before.some(task => task.id === id) ? [...open, id] : open;
}

type SavedTask = { id: string };

/** JSON with sorted keys, so a task the server returned in another key order still counts as unchanged. */
const stable = (value: unknown) => JSON.stringify(value, (_key, item) =>
  item && typeof item === "object" && !Array.isArray(item)
    ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)) : item);

/** Tasks among ids that differ from the saved project, including tasks that were never saved. */
export function unsavedTaskIds<T extends SavedTask>(ids: string[], tasks: T[], saved: T[]) {
  return ids.filter(id => {
    const task = tasks.find(item => item.id === id);
    if (!task) return false;
    const before = saved.find(item => item.id === id);
    return !before || (JSON.stringify(before) !== JSON.stringify(task) && stable(before) !== stable(task));
  });
}

/** Live version of unsavedTaskIds for every task. A task is compared again only
 * after it, or the saved project, has changed. */
export function trackTaskChanges<T extends SavedTask>() {
  let source: unknown, saved: T[] = [], seen = new WeakMap<T, boolean>();
  return (tasks: T[], savedSource: string | T[]): Set<string> => {
    if (savedSource !== source) {
      source = savedSource;
      saved = typeof savedSource === "string" ? JSON.parse(savedSource).tasks : savedSource;
      seen = new WeakMap();
    }
    return new Set(tasks.filter(task => {
      let changed = seen.get(task);
      if (changed === undefined) seen.set(task, changed = unsavedTaskIds([task.id], [task], saved).length > 0);
      return changed;
    }).map(task => task.id));
  };
}

export type ActivityRename = { task: string; from: string; to: string };

/** Current to saved activity names of tasks about to be discarded, so project
 * tests that followed a rename can go back to the saved name. An activity's id is
 * its name, so the renames made since the last save are replayed backwards. */
export function discardedActivityNames(ids: string[], renames: ActivityRename[]) {
  const names = new Map<string, Map<string, string>>();
  for (const id of ids) {
    const log = renames.filter(rename => rename.task === id).reverse(), found = new Map<string, string>();
    for (const { to } of log) {
      const name = log.reduce((current, rename) => rename.to === current ? rename.from : current, to);
      if (name !== to) found.set(to, name);
    }
    if (found.size) names.set(id, found);
  }
  return names;
}

/** Puts back the saved version of each task. A task that was never saved is removed, but never the last one. */
export function discardTaskChanges<T extends SavedTask, P extends { tasks: T[]; active_task_id: string }>(project: P, ids: string[], saved: T[]): P {
  const discard = new Set(ids);
  const restored = project.tasks.flatMap(task => {
    if (!discard.has(task.id)) return [task];
    const before = saved.find(item => item.id === task.id);
    return before ? [structuredClone(before)] : [];
  });
  const tasks = restored.length ? restored : project.tasks;
  return { ...project, tasks, active_task_id: tasks.some(task => task.id === project.active_task_id) ? project.active_task_id : tasks[0].id };
}

/** What the user can change: without which task tab is in front, and without
 * `process`, the copy of that task the runtime adds when it saves. */
export const projectContent = (project: object) => JSON.stringify({ ...project, process: undefined, active_task_id: undefined });
