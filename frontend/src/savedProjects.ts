// The list of saved projects: finding, sorting and dating them.
export type SavedProject = { id: string; name: string; environment: string; tasks?: number; changedAt?: string; openedBy?: string; openedAt?: string };
export type SavedProjectOrder = "changed" | "name";

const byName = (left: SavedProject, right: SavedProject) => left.name.localeCompare(right.name, undefined, { numeric: true, sensitivity: "base" });

export function listedProjects(projects: readonly SavedProject[], filter: string, order: SavedProjectOrder): SavedProject[] {
  const words = filter.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const found = projects.filter(item => {
    const text = `${item.name} ${item.id}`.toLocaleLowerCase();
    return words.every(word => text.includes(word));
  });
  // A project without a readable date goes last.
  return found.sort((left, right) => (order === "changed" ? (Date.parse(right.changedAt || "") || 0) - (Date.parse(left.changedAt || "") || 0) : 0) || byName(left, right));
}

/** "Today 14:05", "Yesterday 09:30" or the date. */
export function changedLabel(changedAt: string | undefined, now = new Date(), locale?: string): string {
  const date = new Date(changedAt || "");
  if (Number.isNaN(date.getTime())) return "";
  const midnight = (value: Date) => new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(date)) / 86_400_000);
  const time = date.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  return days === 0 ? `Today ${time}` : days === 1 ? `Yesterday ${time}` : date.toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" });
}

/** A free name for a copy: "Orders-Copy", then "Orders-Copy-2". */
export function copyName(name: string, projects: readonly { name: string }[]): string {
  const used = new Set(projects.map(item => item.name.toLowerCase()));
  const base = `${name.slice(0, 110)}-Copy`;
  let free = base;
  for (let count = 2; used.has(free.toLowerCase()); count++) free = `${base}-${count}`;
  return free;
}
