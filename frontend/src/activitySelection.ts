// What the canvas does with a selection of activities.
type Arrow = { source: string; target: string };
type Point = { x: number; y: number };
type Loop = { id: string; member_activity_ids: string[]; parent_group_id?: string | null };

/** The activities reached from the given ones by following the arrows, or backwards against them. */
export function connectedActivities(arrows: readonly Arrow[], ids: readonly string[], direction: "following" | "previous"): string[] {
  const [from, to] = direction === "following" ? ["source", "target"] as const : ["target", "source"] as const;
  const next = new Map<string, string[]>();
  for (const arrow of arrows) next.set(arrow[from], [...next.get(arrow[from]) || [], arrow[to]]);
  const found = new Set(ids);
  for (const id of found) for (const other of next.get(id) || []) found.add(other);
  return [...found];
}

/** A click with Ctrl or Shift adds an activity to the selection, or takes it out again. */
export const toggledSelection = (ids: readonly string[], id: string) => ids.includes(id) ? ids.filter(item => item !== id) : [...ids, id];

/** Moves activities together. Nothing goes past the left or top edge, and the distances between them stay. */
export function movedTogether<T extends Record<string, Point>>(positions: T, dx: number, dy: number): T {
  const all = Object.values(positions);
  const x = Math.max(dx, -Math.min(...all.map(item => item.x))), y = Math.max(dy, -Math.min(...all.map(item => item.y)));
  return Object.fromEntries(Object.entries(positions).map(([id, item]) => [id, { x: item.x + x, y: item.y + y }])) as T;
}

/** An arrow key as a step on the canvas; Shift takes a larger one. */
export function arrowStep(key: string, large = false): [number, number] | undefined {
  const size = large ? 60 : 12;
  return ({ ArrowLeft: [-size, 0], ArrowRight: [size, 0], ArrowUp: [0, -size], ArrowDown: [0, size] } as Record<string, [number, number]>)[key];
}

/** The innermost loop drawn around a point. */
export function loopAt<T extends Loop>(loops: readonly T[], boxes: Record<string, Point & { width: number; height: number }>,
                                       depth: (id: string) => number, point: Point): T | undefined {
  return loops.filter(loop => {
    const box = boxes[loop.id];
    return box && point.x >= box.x && point.x <= box.x + box.width && point.y >= box.y && point.y <= box.y + box.height;
  }).sort((a, b) => depth(b.id) - depth(a.id))[0];
}

export const joinLoop = <T extends Loop>(loops: readonly T[], loopId: string, activityId: string): T[] => loops.map(loop =>
  loop.id === loopId && !loop.member_activity_ids.includes(activityId) ? { ...loop, member_activity_ids: [...loop.member_activity_ids, activityId] } : loop);
