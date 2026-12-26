import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Star } from "lucide-react";
import ActivityIcon from "./ActivityIcon";
import { findPaletteItems, loadFavorites, paletteKey, saveFavorites, type PaletteItem, type PalettePack } from "./paletteFavorites";
import "./activity-palette.css";

/** The activities to click or drag, with a search box and this user's favorites. */
export default function ActivityPalette<T extends PaletteItem>({ packs, enabled, open, onToggle, onAdd }: {
  packs: PalettePack<T>[]; enabled: boolean; open: Record<string, boolean>; onToggle: (name: string) => void; onAdd: (item: T) => void;
}) {
  const [query, setQuery] = useState("");
  const [favorites, setFavorites] = useState(() => loadFavorites());
  const [favoritesOpen, setFavoritesOpen] = useState(true);
  const found = useMemo(() => findPaletteItems(packs, query), [packs, query]);
  const starred = useMemo(() => {
    const all = new Map(packs.flatMap(pack => pack.items.map(item => [paletteKey(item), item] as const)));
    return favorites.flatMap(key => all.get(key) || []);
  }, [packs, favorites]);
  const toggle = (item: T) => {
    const key = paletteKey(item), next = favorites.includes(key) ? favorites.filter(other => other !== key) : [...favorites, key];
    setFavorites(next);
    saveFavorites(next);
  };
  const grid = (items: T[]) => <div className="activity-grid">{items.map(item => {
    const favorite = favorites.includes(paletteKey(item));
    return <button type="button" key={paletteKey(item)} draggable={enabled} aria-disabled={!enabled}
      title={`${enabled ? `Add ${item.label} to the open task` : `${item.label}: open a task to add it`}\nRight-click to ${favorite ? "remove it from" : "add it to"} Favorites`}
      onClick={() => { if (enabled) onAdd(item); }}
      onContextMenu={event => { event.preventDefault(); event.stopPropagation(); toggle(item); }}
      onDragStart={event => event.dataTransfer.setData("activity", JSON.stringify(item))}>
      <span><ActivityIcon asset={item.asset}/></span><em>{item.label}</em>
      {favorite && <Star className="palette-star" role="img" aria-label="Favorite"/>}</button>;
  })}</div>;

  return <>
    <input className="palette-search" type="search" value={query} placeholder="Find activity…" aria-label="Find activity in the palette" autoComplete="off" spellCheck={false}
      onChange={event => setQuery(event.target.value)}
      onKeyDown={event => {
        if (event.key === "Enter" && found.length === 1 && enabled) onAdd(found[0]);
        else if (event.key === "Escape" && query) { event.stopPropagation(); setQuery(""); }
      }}/>
    {query.trim() ? <div className="activity-group">
      <p className="palette-note" role="status">{found.length ? `${found.length} ${found.length === 1 ? "activity" : "activities"}` : `No activity matches “${query.trim()}”.`}</p>
      {grid(found)}
    </div> : <>
      <div className="activity-group">
        <button type="button" className="group-title" aria-expanded={favoritesOpen} onClick={() => setFavoritesOpen(value => !value)}>
          {favoritesOpen ? <ChevronDown/> : <ChevronRight/>}<Star/><b>Favorites</b><small>{starred.length}</small></button>
        {favoritesOpen && (starred.length ? grid(starred) : <p className="palette-note">Right-click an activity to keep it here.</p>)}
      </div>
      {packs.map(pack => <div className="activity-group" key={pack.name}>
        <button type="button" className="group-title" aria-expanded={!!open[pack.name]} onClick={() => onToggle(pack.name)}>
          {open[pack.name] ? <ChevronDown/> : <ChevronRight/>}<pack.icon/><b>{pack.name}</b><small>{pack.items.length}</small></button>
        {open[pack.name] && grid(pack.items)}
      </div>)}
    </>}
  </>;
}
