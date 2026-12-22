// Which open projects a project-tab context-menu command closes.
export type TabCloseMode = "one" | "others" | "all" | "left" | "right";

export function projectTabCloseTargets(ids: string[], id: string, mode: TabCloseMode): string[] {
  const index = ids.indexOf(id);
  if (index < 0) return mode === "all" ? [...ids] : [];
  switch (mode) {
    case "one": return [id];
    case "others": return ids.filter(item => item !== id);
    case "all": return [...ids];
    case "left": return ids.slice(0, index);
    case "right": return ids.slice(index + 1);
  }
}
