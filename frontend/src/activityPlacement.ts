// Where activities land on the canvas, so one never hides another.
type Point = { x: number; y: number };
type Placed = { position: Point };

const WIDTH = 120, HEIGHT = 90;
const covers = (left: Point, right: Point) => Math.abs(left.x - right.x) < WIDTH && Math.abs(left.y - right.y) < HEIGHT;

/** The canvas cannot scroll above or left of its start, so an activity placed there would be out of reach. */
export const insideCanvas = ({ x, y }: Point): Point => ({ x: Math.max(8, x), y: Math.max(8, y) });

/** The next free place in rows of four, starting after the activities already on the canvas. */
export function freeActivityPosition(existing: readonly Placed[]): Point {
  for (let slot = existing.length; ; slot++) {
    const position = { x: 160 + (slot % 4) * 180, y: 270 + Math.floor(slot / 4) * 105 };
    if (!existing.some(item => covers(item.position, position))) return position;
  }
}

/** The smallest diagonal shift that puts no pasted activity exactly on an existing one. */
export function pasteOffset(copied: readonly Placed[], existing: readonly Placed[], step = 34): number {
  const taken = new Set(existing.map(item => `${item.position.x},${item.position.y}`));
  let offset = step;
  while (copied.some(item => taken.has(`${item.position.x + offset},${item.position.y + offset}`))) offset += step;
  return offset;
}

/** Projects saved without a layout put every activity at one point; move the duplicates into a readable row. */
export function separateStackedActivities<T extends Placed>(activities: T[]): T[] {
  const seen = new Set<string>();
  const stacked = activities.map(item => {
    const key = `${item.position.x},${item.position.y}`;
    return seen.has(key) || !seen.add(key);
  });
  if (!stacked.includes(true)) return activities;
  const placed: Placed[] = activities.filter((_item, index) => !stacked[index]);
  return activities.map((item, index) => {
    if (!stacked[index]) return item;
    const position = { ...item.position };
    while (placed.some(other => covers(other.position, position))) position.x += 190;
    const moved = { ...item, position };
    placed.push(moved);
    return moved;
  });
}
