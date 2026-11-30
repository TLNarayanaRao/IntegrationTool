export const debugShortcuts = {
  F7: { action: "step_in", label: "Step In" },
  "Shift+F7": { action: "step_out", label: "Step Out" },
  F8: { action: "continue", label: "Continue" },
  "Shift+F8": { action: "step_over", label: "Step Over" },
} as const;

export function debugShortcut(event: Pick<KeyboardEvent, "key" | "shiftKey" | "ctrlKey" | "metaKey" | "altKey" | "isComposing">) {
  if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return;
  const key = `${event.shiftKey ? "Shift+" : ""}${event.key}`;
  return debugShortcuts[key as keyof typeof debugShortcuts];
}
