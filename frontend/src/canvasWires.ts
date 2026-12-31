type Placed = { position: { x: number; y: number } };

// Route transitions from the nearest facing sides of each activity. For a
// diagonal connection, the final Bézier tangent follows the overall approach
// vector so SVG's automatic marker orientation cannot leave a horizontal
// arrowhead sitting on a visibly diagonal line.
export function activityWireGeometry(source: Placed, target: Placed, lane = 0) {
  // The icon is narrower than the activity box, so lines run in to meet it.
  const width = 104, height = 76, inset = 6;
  const sourceCenter = { x: source.position.x + width / 2, y: source.position.y + height / 2 };
  const targetCenter = { x: target.position.x + width / 2, y: target.position.y + height / 2 };
  const dx = targetCenter.x - sourceCenter.x, dy = targetCenter.y - sourceCenter.y;
  const horizontal = Math.abs(dx) >= Math.abs(dy);
  const direction = horizontal ? (dx >= 0 ? 1 : -1) : (dy >= 0 ? 1 : -1);
  const start = horizontal
    ? { x: source.position.x + (direction > 0 ? width - inset : inset), y: sourceCenter.y }
    : { x: sourceCenter.x, y: source.position.y + (direction > 0 ? height : 0) };
  const end = horizontal
    ? { x: target.position.x + (direction > 0 ? inset : width - inset), y: targetCenter.y }
    : { x: targetCenter.x, y: target.position.y + (direction > 0 ? 0 : height) };
  const pathDx = end.x - start.x, pathDy = end.y - start.y, distance = Math.max(1, Math.hypot(pathDx, pathDy));
  const bend = Math.max(24, Math.min(96, distance * 0.34));
  const sourceOut = horizontal ? { x: direction, y: 0 } : { x: 0, y: direction };
  // Always enter the activity perpendicular to its facing side. This keeps
  // the arrowhead aimed at the node rather than visually floating beside it.
  // Parallel transitions get a small deterministic lane spread, so fan-out
  // branches do not sit directly on top of each other.
  const spread = lane * 22;
  const c1 = horizontal
    ? { x: start.x + sourceOut.x * bend, y: start.y + spread }
    : { x: start.x + spread, y: start.y + sourceOut.y * bend };
  const c2 = horizontal
    ? { x: end.x - sourceOut.x * bend, y: end.y + spread }
    : { x: end.x + spread, y: end.y - sourceOut.y * bend };
  const at = (t: number) => {
    const p = 1 - t;
    return {
      x: p ** 3 * start.x + 3 * p ** 2 * t * c1.x + 3 * p * t ** 2 * c2.x + t ** 3 * end.x,
      y: p ** 3 * start.y + 3 * p ** 2 * t * c1.y + 3 * p * t ** 2 * c2.y + t ** 3 * end.y,
    };
  };
  return { start, end, label: at(0.5), d: `M${start.x},${start.y} C${c1.x},${c1.y} ${c2.x},${c2.y} ${end.x},${end.y}` };
}

type Link = { id: string; source: string; target: string; type?: string };
const terminal = (activity?: { type: string }) => activity?.type === "end" || activity?.type === "http_response";

/** Transitions that the runtime never follows, by id, with the reason. Mirrors WorkflowRuntime.eligible_success_transitions. */
export function idleTransitions(transitions: readonly Link[], activities: readonly { id: string; name: string; type: string }[]): Map<string, string> {
  const found = new Map<string, string>(), byId = new Map(activities.map(item => [item.id, item]));
  const bySource = new Map<string, Link[]>();
  for (const item of transitions) bySource.set(item.source, [...(bySource.get(item.source) || []), item]);
  for (const [source, outgoing] of bySource) {
    const activity = byId.get(source), name = activity?.name || source, of = (type: string) => outgoing.filter(item => (item.type || "success") === type);
    for (const item of of("error").slice(1)) found.set(item.id, `${name} has more than one Error transition. Only the first one runs.`);
    if (terminal(activity)) for (const item of outgoing) if (item.type !== "error" && byId.get(item.target)?.type !== "end") found.set(item.id, `The task ends at ${name}, so this transition never runs.`);
    if (of("success").length && !of("success_condition").length) for (const item of of("success_no_match")) if (!found.has(item.id)) {
      found.set(item.id, `This Otherwise transition never runs: ${name} has a plain Success transition and no condition.`);
    }
  }
  return found;
}

/** Why no arrow can go from one activity to another; empty when it can. A task begins at its start activity and ends at End. */
export function arrowProblem(_transitions: readonly Link[], activities: readonly { id: string; name: string; type: string }[], source: string, target: string, entry?: string): string {
  const from = activities.find(item => item.id === source), to = activities.find(item => item.id === target);
  if (from?.type === "end") return `${from.name} is the last activity of the task, so nothing can follow it.`;
  if (to?.type === "catch") return `${to.name} is a Catch activity. It starts by itself when an exception is not handled, so no arrow can point at it.`;
  if (to && (to.type === "start" || to.id === entry)) return `${to.name} is the first activity of the task, so nothing can run before it.`;
  return "";
}

/** Why this end of a transition cannot move to an activity; empty when it can. */
export function transitionEndProblem(transitions: readonly Link[], activities: readonly { id: string; name: string; type: string }[],
  id: string, endpoint: "source" | "target", activityId: string, entry?: string): string {
  const moved = transitions.find(item => item.id === id), activity = activities.find(item => item.id === activityId);
  if (!moved || !activity || moved[endpoint] === activityId) return "";
  const source = endpoint === "source" ? activityId : moved.source, target = endpoint === "target" ? activityId : moved.target;
  if (source === target) return "An arrow must join two different activities.";
  const problem = arrowProblem(transitions, activities, source, target, entry);
  if (problem) return problem;
  if (endpoint === "source" && terminal(activity) && moved.type !== "error" && activities.find(item => item.id === moved.target)?.type !== "end") return `The task ends at ${activity.name}, so only an Error transition can start there.`;
  if (transitions.some(item => item.id !== id && item.source === source && item.target === target)) return "These two activities are already connected.";
  return "";
}
