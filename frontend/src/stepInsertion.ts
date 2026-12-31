type Step = { id: string; position: { x: number; y: number } };
type Edge = { id: string; source: string; target: string; type?: string; condition?: string };
type Flow<A, E> = { activities: A[]; transitions: E[]; groups?: { id: string; member_activity_ids: string[] }[] };

const GAP = 160;

/** Put `step` between `sourceId` and its next activity, making room on the canvas.
 *  Returns undefined when there is no single plain success path to continue
 *  (branches or conditions); the caller then adds a branch. */
export function insertNextStep<A extends Step, E extends Edge, T extends Flow<A, E>>(task: T, sourceId: string, step: A, transitionId: string): T | undefined {
  const outgoing = task.transitions.filter(edge => edge.source === sourceId && edge.type !== "error");
  const next = outgoing[0];
  if (outgoing.length !== 1 || (next.type || "success") !== "success" || next.condition || next.target === sourceId) return;
  const source = task.activities.find(item => item.id === sourceId);
  const target = task.activities.find(item => item.id === next.target);
  if (!source || !target) return;
  const owner = (id: string) => task.groups?.find(group => group.member_activity_ids.includes(id))?.id;
  // After the last activity of a loop the new step becomes its last one; before a loop it stays outside.
  const loop = owner(sourceId);

  const transitions = task.transitions.flatMap(edge => edge.id === next.id
    ? [{ ...edge, target: step.id }, { id: transitionId, source: step.id, target: target.id, type: "success" } as E] : [edge]);
  const groups = loop ? task.groups!.map(group => group.id === loop
    ? { ...group, member_activity_ids: [...group.member_activity_ids, step.id] } : group) : task.groups;

  const sameRow = target.position.x > source.position.x && Math.abs(target.position.y - source.position.y) < 60;
  if (!sameRow) return { ...task, activities: [...task.activities, step], transitions, groups };
  const position = { x: source.position.x + GAP, y: source.position.y };
  const shift = Math.max(0, position.x + GAP - target.position.x);
  // Everything after the new step moves right together, so the layout keeps its shape.
  const later = new Set([target.id]);
  for (const id of later) for (const edge of task.transitions) if (edge.source === id && edge.target !== sourceId) later.add(edge.target);
  const moved = task.activities.map(item => shift && later.has(item.id) && item.position.x >= target.position.x
    ? { ...item, position: { ...item.position, x: item.position.x + shift } } : item);
  const taken = moved.some(item => Math.abs(item.position.x - position.x) < 105 && Math.abs(item.position.y - position.y) < 95);
  return { ...task, activities: [...moved, taken ? step : { ...step, position }], transitions, groups };
}
