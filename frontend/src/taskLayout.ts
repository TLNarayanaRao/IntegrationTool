// Arrange a task from left to right in execution order. Groups are laid out as
// one box each, so a group never overlaps activities outside it.
type Point = { x: number; y: number };
export type LayoutActivity = { id: string; type?: string; position: Point };
export type LayoutEdge = { source: string; target: string };
export type LayoutGroup = { id: string; member_activity_ids: string[]; position: Point; size?: { width: number; height: number }; parent_group_id?: string | null };

const NODE = { width: 104, height: 94 };
const GAP = { x: 76, y: 46 };
const PAD = { left: 42, top: 54, right: 42, bottom: 35 }; // the frame the designer draws around group members
const ORIGIN = { x: 80, y: 90 };

type Box = { id: string; width: number; height: number; start: boolean; end: boolean; order: number };

/** Ranks by longest path; transitions that close a loop are ignored. */
function ranks(boxes: Box[], edges: LayoutEdge[]) {
  const next = new Map(boxes.map(box => [box.id, [] as string[]]));
  for (const edge of edges) next.get(edge.source)?.push(edge.target);
  const state = new Map<string, 1 | 2>(), sorted: string[] = [], forward: LayoutEdge[] = [];
  const incoming = new Set(edges.map(edge => edge.target));
  const roots = [...boxes].sort((a, b) => Number(b.start) - Number(a.start) || Number(incoming.has(a.id)) - Number(incoming.has(b.id)) || a.order - b.order);
  for (const root of roots) {
    if (state.has(root.id)) continue;
    const stack = [{ id: root.id, index: 0 }];
    state.set(root.id, 1);
    while (stack.length) {
      const top = stack[stack.length - 1], target = next.get(top.id)![top.index++];
      if (target === undefined) { state.set(top.id, 2); sorted.unshift(top.id); stack.pop(); }
      else if (state.get(target) !== 1) {
        forward.push({ source: top.id, target });
        if (!state.has(target)) { state.set(target, 1); stack.push({ id: target, index: 0 }); }
      }
    }
  }
  const rank = new Map(boxes.map(box => [box.id, 0]));
  for (const id of sorted) for (const edge of forward) if (edge.source === id) rank.set(edge.target, Math.max(rank.get(edge.target)!, rank.get(id)! + 1));
  return { rank, forward };
}

function place(boxes: Box[], edges: LayoutEdge[]) {
  const linked = new Set(edges.flatMap(edge => [edge.source, edge.target]));
  const loose = boxes.filter(box => !linked.has(box.id) && !box.start && !box.end);
  const flow = boxes.filter(box => !loose.includes(box));
  const { rank, forward } = ranks(flow, edges);
  const last = Math.max(0, ...rank.values());
  for (const box of flow) if (box.end && !edges.some(edge => edge.source === box.id)) rank.set(box.id, last); // End closes the picture
  const columns: Box[][] = Array.from({ length: last + 1 }, () => []);
  for (const box of flow) columns[rank.get(box.id)!].push(box);
  const at = new Map<string, number>();
  columns.forEach(column => {
    const wanted = new Map(column.map(box => {
      const from = forward.filter(edge => edge.target === box.id && at.has(edge.source)).map(edge => at.get(edge.source)!);
      return [box.id, from.length ? from.reduce((sum, value) => sum + value, 0) / from.length : box.order / 1e6];
    }));
    column.sort((a, b) => wanted.get(a.id)! - wanted.get(b.id)! || a.order - b.order);
    column.forEach((box, index) => at.set(box.id, index - (column.length - 1) / 2));
  });
  const heights = columns.map(column => column.reduce((sum, box) => sum + box.height + GAP.y, -GAP.y));
  const height = Math.max(0, ...heights);
  const positions = new Map<string, Point>();
  let x = 0;
  columns.forEach((column, index) => {
    if (!column.length) return;
    const width = Math.max(...column.map(box => box.width));
    let y = (height - heights[index]) / 2;
    for (const box of column) {
      positions.set(box.id, { x: x + (width - box.width) / 2, y });
      y += box.height + GAP.y;
    }
    x += width + GAP.x;
  });
  let width = Math.max(0, x - GAP.x), bottom = height;
  if (loose.length) { // activities without transitions wait in rows underneath
    const top = flow.length ? height + GAP.y : 0, limit = Math.max(width, 5 * (NODE.width + GAP.x));
    let left = 0, row = top, tallest = 0;
    for (const box of loose) {
      if (left && left + box.width > limit) { left = 0; row += tallest + GAP.y; tallest = 0; }
      positions.set(box.id, { x: left, y: row });
      left += box.width + GAP.x; tallest = Math.max(tallest, box.height); width = Math.max(width, left - GAP.x);
    }
    bottom = row + tallest;
  }
  return { positions, width, height: bottom };
}

export function arrangeTask(activities: LayoutActivity[], transitions: LayoutEdge[], groups: LayoutGroup[] = []) {
  const known = new Map(groups.map(group => [group.id, group]));
  const parentOf = (group: LayoutGroup) => {
    // A damaged project can hold a parent loop; such a group is placed at the top level.
    const seen = new Set([group.id]);
    for (let parent = group.parent_group_id; parent && known.has(parent); parent = known.get(parent)!.parent_group_id) {
      if (seen.has(parent)) return "";
      seen.add(parent);
    }
    return group.parent_group_id && known.has(group.parent_group_id) ? group.parent_group_id : "";
  };
  const parents = new Map(groups.map(group => [group.id, parentOf(group)]));
  const depth = (id: string) => { let count = 0; for (let parent = id; parent; parent = parents.get(parent) || "") count++; return count; };
  const owner = new Map<string, string>();
  for (const group of [...groups].sort((a, b) => depth(a.id) - depth(b.id))) for (const id of group.member_activity_ids) owner.set(id, group.id);
  const chain = (id: string) => { const path = [id]; for (let parent = owner.get(id) || ""; parent; parent = parents.get(parent) || "") path.push(parent); return path; };
  const order = new Map([...activities].sort((a, b) => a.position.y - b.position.y || a.position.x - b.position.x).map((item, index) => [item.id, index]));

  const activityPositions: Record<string, Point> = {}, groupPositions: Record<string, Point> = {};
  type Layout = { width: number; height: number; apply: (origin: Point) => void };
  const layout = (container: string): Layout => {
    const inner = new Map(groups.filter(group => parents.get(group.id) === container).map(group => [group.id, layout(group.id)]));
    const direct = activities.filter(item => (owner.get(item.id) || "") === container);
    const boxes: Box[] = [
      ...direct.map(item => ({ id: item.id, ...NODE, start: item.type === "start", end: item.type === "end", order: order.get(item.id)! })),
      ...[...inner].map(([id, size]) => ({ id, width: size.width, height: size.height, start: false, end: false,
        order: Math.min(...activities.filter(item => chain(item.id).includes(id)).map(item => order.get(item.id)!), activities.length) })),
    ];
    const ids = new Set(boxes.map(box => box.id)), pairs = new Map<string, LayoutEdge>();
    for (const edge of transitions) {
      const source = chain(edge.source).find(id => ids.has(id)), target = chain(edge.target).find(id => ids.has(id));
      if (source && target && source !== target) pairs.set(`${source}\0${target}`, { source, target });
    }
    const placed = place(boxes, [...pairs.values()]), group = known.get(container);
    const frame = group ? PAD : { left: 0, top: 0, right: 0, bottom: 0 };
    return {
      width: boxes.length || !group ? placed.width + frame.left + frame.right : group.size?.width || 420,
      height: boxes.length || !group ? placed.height + frame.top + frame.bottom : group.size?.height || 220,
      apply: origin => {
        if (group) groupPositions[container] = { x: Math.round(origin.x), y: Math.round(origin.y) };
        for (const [id, point] of placed.positions) {
          const target = { x: origin.x + frame.left + point.x, y: origin.y + frame.top + point.y };
          if (inner.has(id)) inner.get(id)!.apply(target);
          else activityPositions[id] = { x: Math.round(target.x), y: Math.round(target.y) };
        }
      },
    };
  };
  layout("").apply(ORIGIN);
  return { activities: activityPositions, groups: groupPositions };
}
