// Search and favorites of the Activity Palette. Favorites belong to this Studio
// user (browser storage); they are never written into a project.
import type { ComponentType } from "react";

export type PaletteItem = { type: string; operation?: string; variant?: string; label: string; asset: string };
export type PalettePack<T extends PaletteItem = PaletteItem> = { name: string; icon: ComponentType; items: T[] };
type Storage = Pick<globalThis.Storage, "getItem" | "setItem">;

const KEY = "mina.paletteFavorites.v1";
export const FAVORITE_LIMIT = 100;
export const paletteKey = (item: PaletteItem) => `${item.type}/${item.operation || ""}/${item.label}`;

/** Activities whose name, group or type has every word, names first. */
export function findPaletteItems<T extends PaletteItem>(packs: PalettePack<T>[], query: string): T[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  const rows = packs.flatMap(pack => pack.items.map(item => ({ item, label: item.label.toLowerCase(),
    text: `${item.label} ${pack.name} ${item.type} ${item.operation || ""}`.replace(/_/g, " ").toLowerCase() })));
  const named = (row: { label: string }) => words.every(word => row.label.includes(word));
  const found = rows.filter(row => words.every(word => row.text.includes(word)));
  return [...found.filter(named), ...found.filter(row => !named(row))].map(row => row.item);
}

export function loadFavorites(storage?: Storage): string[] {
  try {
    const value: unknown = JSON.parse((storage ?? globalThis.localStorage).getItem(KEY) || "[]");
    return Array.isArray(value) ? [...new Set(value.filter((item): item is string => typeof item === "string"))].slice(0, FAVORITE_LIMIT) : [];
  } catch { return []; }
}

export function saveFavorites(keys: string[], storage?: Storage) {
  try { (storage ?? globalThis.localStorage).setItem(KEY, JSON.stringify(keys.slice(-FAVORITE_LIMIT))); }
  catch { /* Storage can be full or disabled; favorites then last until Studio closes. */ }
}
