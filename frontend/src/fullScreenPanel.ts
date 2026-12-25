export type SavedScroll = Array<{element: Element; top: number; left: number}>;

export const readScroll = (root: Element): SavedScroll => [...root.querySelectorAll("*")]
  .filter(element => element.scrollTop || element.scrollLeft)
  .map(element => ({element, top: element.scrollTop, left: element.scrollLeft}));

export const restoreScroll = (saved: SavedScroll) => saved.forEach(({element, top, left}) => {
  element.scrollTop = top;
  element.scrollLeft = left;
});

/** Escape belongs to the field, menu or dialog that is using it first. */
export function leavesFullScreen(event: Pick<KeyboardEvent, "key" | "defaultPrevented" | "isComposing" | "target">, onTop: boolean) {
  if (event.key !== "Escape" || event.defaultPrevented || event.isComposing || !onTop) return false;
  const target = event.target as Element | null;
  return !target?.closest?.("input:not([type='checkbox']):not([type='radio']), textarea, select, [contenteditable='true'], [contenteditable=''], [role='menu'], .mapping-context-menu");
}
