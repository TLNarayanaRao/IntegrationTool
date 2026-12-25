export type CanvasPoint = { x: number; y: number };
type CanvasSize = { width: number; height: number };
type Bounds = { left: number; top: number; right: number; bottom: number };

export const MAX_CANVAS_ZOOM = 1.5;
export const MIN_MANUAL_CANVAS_ZOOM = 0.1;

export function fitCanvasView(bounds: Bounds[], viewport: CanvasSize, maxZoom: number) {
  if (!viewport.width || !viewport.height || !bounds.length) return;
  const area = bounds.reduce((combined, item) => ({
    left: Math.min(combined.left, item.left),
    top: Math.min(combined.top, item.top),
    right: Math.max(combined.right, item.right),
    bottom: Math.max(combined.bottom, item.bottom),
  }));
  const margin = Math.min(24, viewport.width / 8, viewport.height / 8);
  return {
    center: { x: (area.left + area.right) / 2, y: (area.top + area.bottom) / 2 },
    zoom: Math.min(maxZoom,
      (viewport.width - 2 * margin) / Math.max(1, area.right - area.left),
      (viewport.height - 2 * margin) / Math.max(1, area.bottom - area.top)),
  };
}

export function centeredCanvasScroll(center: CanvasPoint, viewport: CanvasSize, zoom: number) {
  return {
    left: Math.max(0, center.x * zoom - viewport.width / 2),
    top: Math.max(0, center.y * zoom - viewport.height / 2),
  };
}

/** Below this the activity names are hard to read, so show the start of the task instead of shrinking further. */
export const MIN_FOCUS_CANVAS_ZOOM = 0.8;

/** The opening view: the whole task when it fits at a readable size, otherwise its first activities. */
export function focusCanvasView(bounds: Bounds[], viewport: CanvasSize, preferredZoom: number) {
  const fitted = fitCanvasView(bounds, viewport, preferredZoom);
  if (!fitted) return;
  const zoom = Math.max(fitted.zoom, Math.min(MIN_FOCUS_CANVAS_ZOOM, preferredZoom));
  const left = Math.min(...bounds.map(item => item.left)), top = Math.min(...bounds.map(item => item.top));
  const margin = Math.min(24, viewport.width / 8, viewport.height / 8);
  return {
    zoom,
    center: {
      x: Math.min(fitted.center.x, left + (viewport.width / 2 - margin) / zoom),
      y: Math.min(fitted.center.y, top + (viewport.height / 2 - margin) / zoom),
    },
  };
}
