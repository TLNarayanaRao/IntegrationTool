import type { TaskLaunch } from "./executionSetup";
import { newSubtaskInputDraft, type SubtaskInputDraft } from "./subtaskInput";

export type SavedLaunchInput = { payload?: string; draft?: SubtaskInputDraft; properties?: string };
export type SavedLaunchInputs = Record<string, SavedLaunchInput>;

/** The input each launched task used, for the next Run or Debug. Kept in memory
 *  only: payloads can hold personal data, so they are never written to disk. */
export function rememberLaunchInputs(saved: SavedLaunchInputs, current: SavedLaunchInputs, launches: Pick<TaskLaunch, "mode" | "taskId" | "options">[]): SavedLaunchInputs {
  const next = { ...saved };
  for (const { mode, taskId, options } of launches) {
    const used = current[taskId];
    if (!used) continue;
    const { payload, draft } = used, properties = used.properties ? { properties: used.properties } : {};
    if (mode === "subtask") {
      const input = options.input;
      const object = !!input && typeof input === "object" && !Array.isArray(input);
      next[taskId] = { draft, payload: object ? JSON.stringify(input, null, 2) : payload, ...properties };
    } else if (payload !== undefined) {
      next[taskId] = { payload, ...properties, draft: { ...(draft || newSubtaskInputDraft()), method: "json", json: payload } };
    } else if (used.properties) next[taskId] = { ...next[taskId], ...properties };
  }
  return next;
}
