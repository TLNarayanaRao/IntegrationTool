// Keep task groups consistent when activities or groups are deleted, cut,
// copied and pasted on the canvas.
export type EditableGroup = {
  id: string;
  name: string;
  member_activity_ids: string[];
  parent_group_id?: string | null;
  position?: { x: number; y: number };
  [key: string]: any;
};

function descendantIds<T extends EditableGroup>(groups: readonly T[], id: string): Set<string> {
  const found = new Set([id]);
  for (const groupId of found) {
    for (const child of groups) if (child.parent_group_id === groupId) found.add(child.id);
  }
  return found;
}

/** Remove deleted activities from group members, then drop groups left with no members and no child groups. */
export function pruneGroupMembers<T extends EditableGroup>(groups: readonly T[], removedActivityIds: ReadonlySet<string>): T[] {
  let next = groups.map(group => group.member_activity_ids.some(id => removedActivityIds.has(id))
    ? { ...group, member_activity_ids: group.member_activity_ids.filter(id => !removedActivityIds.has(id)) }
    : group);
  for (;;) {
    const parents = new Set(next.map(group => group.parent_group_id).filter(Boolean));
    const empty = next.filter(group => !group.member_activity_ids.length && !parents.has(group.id));
    if (!empty.length) return next;
    const removed = new Set(empty.map(group => group.id));
    next = next.filter(group => !removed.has(group.id));
  }
}

/** Delete one group; its child groups move to the deleted group's parent so they stay nested. */
export function deleteGroup<T extends EditableGroup>(groups: readonly T[], id: string): T[] {
  const deleted = groups.find(group => group.id === id);
  const parent = deleted?.parent_group_id ?? null;
  return groups.filter(group => group.id !== id)
    .map(group => group.parent_group_id === id ? { ...group, parent_group_id: parent } : group);
}

/** Groups whose activities (including those of nested groups) are all in the selection. */
export function groupsWithinSelection<T extends EditableGroup>(groups: readonly T[], selectedActivityIds: ReadonlySet<string>): T[] {
  return groups.filter(group => {
    const nested = descendantIds(groups, group.id);
    const members = groups.filter(item => nested.has(item.id)).flatMap(item => item.member_activity_ids);
    return members.length > 0 && members.every(id => selectedActivityIds.has(id));
  });
}

/** Copies of clipboard groups for pasted activities, with new ids, remapped members and nesting. */
export function pasteGroups<T extends EditableGroup>(copied: readonly T[], activityIds: Readonly<Record<string, string>>,
                                                     newId: (group: T, index: number) => string, offset = 34): T[] {
  const ids: Record<string, string> = {};
  copied.forEach((group, index) => { ids[group.id] = newId(group, index); });
  return copied.map(group => ({
    ...structuredClone(group),
    id: ids[group.id],
    name: `${group.name}-Copy`,
    member_activity_ids: group.member_activity_ids.map(id => activityIds[id]).filter(Boolean),
    parent_group_id: group.parent_group_id && ids[group.parent_group_id] ? ids[group.parent_group_id] : null,
    ...(group.position ? { position: { x: group.position.x + offset, y: group.position.y + offset } } : {}),
  }));
}
