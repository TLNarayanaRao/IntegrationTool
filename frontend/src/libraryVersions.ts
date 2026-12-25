// Ordering of Integration Library versions (1.10.0 is newer than 1.9.0; 1.0.0 is newer than 1.0.0-rc1).
type Release = { id: string; name: string; version: string };

export function compareVersions(left: string, right: string): number {
  const split = (version: string) => { const at = version.search(/[-+]/); return at < 0 ? [version, ""] : [version.slice(0, at), version.slice(at + 1)]; };
  const [a, preA] = split(left), [b, preB] = split(right);
  return a.localeCompare(b, undefined, { numeric: true }) || Number(!preA) - Number(!preB) || preA.localeCompare(preB, undefined, { numeric: true });
}

/** By name, newest release of each library first. */
export const sortReleases = <R extends Release>(releases: R[]): R[] => [...releases].sort((a, b) =>
  a.name.localeCompare(b.name) || a.id.localeCompare(b.id) || compareVersions(b.version, a.version));

/** The newest finished release above `version`, if the catalog has one. */
export const newerRelease = <R extends Release>(releases: R[], id: string, version: string): R | undefined =>
  sortReleases(releases.filter(item => item.id === id && !/-/.test(item.version) && compareVersions(item.version, version) > 0))
    .sort((a, b) => compareVersions(b.version, a.version))[0];

/** The next minor version after the highest one: 1.4.2 gives 1.5.0. */
export function nextVersion(versions: string[]): string {
  const latest = [...versions].sort(compareVersions).pop();
  const match = latest?.match(/^(\d+)\.(\d+)/);
  return match ? `${match[1]}.${Number(match[2]) + 1}.0` : "1.0.0";
}
