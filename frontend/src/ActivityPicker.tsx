import { useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, Search, StickyNote, X } from "lucide-react";
import ActivityIcon from "./ActivityIcon";
import ViewportMenu from "./ViewportMenu";
import { groupCatalog, groupTypes } from "./groupDesigner";

type Entry = { label: string; asset?: string; type?: string; operation?: string; groupType?: string; children?: Entry[] };
const icon = (asset?: string) => asset ? <ActivityIcon asset={asset} /> : null;
const searchableText = (entry: Entry & { path?: string }) =>
  [entry.label, entry.path, entry.type, entry.operation]
    .filter(Boolean)
    .join(" ")
    .toLocaleLowerCase();
function flatten(entries: Entry[], parents: string[] = []): Array<Entry & { path: string }> {
  return entries.flatMap((entry) => entry.children?.length ? flatten(entry.children, [...parents, entry.label]) : [{ ...entry, path: parents.join(" / ") }]);
}

const groupEntries: Entry[] = groupTypes.map(groupType => ({ label: groupCatalog[groupType].label, groupType, type: "group" }));

export default function ActivityPicker({ menu, packs, addActivity, addGroup, addNote, close }: any) {
  const groups: Entry[] = useMemo(() => [{ label: "Loops", children: groupEntries }, ...packs.map((pack: any) => ({ label: pack.name, children: pack.items }))], [packs]);
  const [query, setQuery] = useState(""), [trail, setTrail] = useState<Entry[]>(groups.length ? [groups[0]] : []);
  const current = trail[trail.length - 1], entries = current?.children || groups;
  const results = useMemo(() => {
    const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    return terms.length ? flatten(groups).filter((entry) => terms.every((term) => searchableText(entry).includes(term))) : [];
  }, [groups, query]);
  const add = (entry: Entry) => { if (entry.type === "group") addGroup?.(entry.groupType, { x: menu.cx, y: menu.cy }); else addActivity(entry, { x: menu.cx, y: menu.cy, connectFrom: menu.connectFrom, insertNext: menu.insertNext }); close(); };
  const openEntry = (entry: Entry) => entry.children?.length ? setTrail((items) => [...items, entry]) : add(entry);
  return <ViewportMenu className="activity-picker simple-picker" role="group" aria-label="Activity picker" x={menu.x} y={menu.y} close={close} navigate={false}
    onKeyDown={event => {
      if (event.key === "Enter" && event.target instanceof HTMLInputElement && results.length === 1) { event.preventDefault(); add(results[0]); }
    }}>
    <header><Search/><input type="search" data-menu-focus autoComplete="off" spellCheck={false} aria-label="Search activities" placeholder="Search activities…" value={query} onInput={(event) => setQuery(event.currentTarget.value)}/>{query && <button type="button" aria-label="Clear search" onClick={() => setQuery("")}><X/></button>}{addNote && !menu.connectFrom && <button type="button" className="picker-add-note" title="Put a note here on the canvas" onClick={() => { addNote({ x: menu.cx, y: menu.cy }); close(); }}><StickyNote/> Add note</button>}<button type="button" aria-label="Close activity picker" onClick={close}><X/></button></header>
    {query ? <div className="activity-search-results simple-search"><small>{results.length} {results.length === 1 ? "MATCH" : "MATCHES"}</small><div className="picker-card-grid">{results.map((entry, index) => <button className={!entry.asset ? "picker-card-text-only" : undefined} key={`${entry.path}-${entry.label}-${index}`} onClick={() => add(entry)}>{icon(entry.asset)}<span><b>{entry.label}</b><small>{entry.path}</small></span></button>)}</div>{!results.length && <p>No activity matches “{query}”.</p>}</div> : <div className="picker-browser">
      <aside><b>ACTIVITY GROUPS</b>{groups.map((group) => <button key={group.label} className={trail[0]?.label === group.label ? "active" : ""} onClick={() => setTrail([group])}><span>{group.label}</span><small>{flatten(group.children || []).length}</small><ChevronRight/></button>)}</aside>
      <section><header>{trail.length > 1 && <button aria-label="Back one activity level" onClick={() => setTrail((items) => items.slice(0, -1))}><ChevronLeft/></button>}<span><b>{current?.label || "Activities"}</b>{trail.length > 1 && <small>{trail.slice(0, -1).map((entry) => entry.label).join(" / ")}</small>}</span></header><div className="picker-card-grid">{entries.map((entry, index) => <button className={!entry.asset ? "picker-card-text-only" : undefined} key={`${entry.label}-${index}`} onClick={() => openEntry(entry)}>{icon(entry.asset)}<span><b>{entry.label}</b>{entry.children?.length ? <small>{flatten(entry.children).length} activities</small> : null}</span>{entry.children?.length ? <ChevronRight/> : null}</button>)}</div></section>
    </div>}
  </ViewportMenu>;
}
