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
