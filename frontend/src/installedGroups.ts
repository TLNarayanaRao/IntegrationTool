// Transport and connector groups chosen in MINA Studio setup. The installer
// writes resources/palette-groups.json; the desktop preload exposes it as
// window.minaDesktop.installedPaletteGroups. Browser and development builds
// have no such file, so every group is available there.

/** Always installed: flow control, data handling, files, HTTP and the general toolkits. */
export const CORE_PALETTE_GROUPS = [
  "Starters & Tasks", "General", "Data", "File", "HTTP & APIs", "Integration Patterns",
  "Security and Data Quality", "Data Toolkit",
] as const;

/** Transports and connectors setup lets you choose, in installer order. Keep in step with build/installer-groups.nsh. */
export const TRANSPORT_PALETTE_GROUPS = [
  "FTP", "SFTP", "EMS", "JMS", "JBoss MQ", "Kafka", "GCP Pub/Sub", "SAP ECC", "JDBC", "Snowflake", "AMQP",
  "Trading Partners", "Cloud and Events", "Email and Directory", "Healthcare and IoT",
] as const;

/** Transports that use the bundled Java runtime; the Java Activity needs it too. */
export const JAVA_TRANSPORT_GROUPS = ["EMS", "JMS", "JBoss MQ", "SAP ECC", "JDBC"] as const;

type PaletteItem = { type: string; operation?: string; variant?: string };
type PalettePack<T extends PaletteItem> = { name: string; items: T[] };

/** Installed transport group names, or null when every group is installed. */
export function installedPaletteGroups(source: unknown = (globalThis as { minaDesktop?: { installedPaletteGroups?: unknown } }).minaDesktop?.installedPaletteGroups): Set<string> | null {
  if (!Array.isArray(source)) return null;
  return new Set(source.filter((name): name is string => typeof name === "string"));
}

/** macOS and Linux desktop: this user chooses transports in Studio (no administrator choice applies). */
export function paletteGroupsUserManaged(): boolean {
  return (globalThis as { minaDesktop?: { paletteGroupsUserManaged?: unknown } }).minaDesktop?.paletteGroupsUserManaged === true;
}

const isJavaActivity = (item: PaletteItem) => item.type === "java";

/** True when setup installed the bundled Java runtime (any Java-based transport selected). */
export function javaInstalled(installed: Set<string> | null): boolean {
  return !installed || JAVA_TRANSPORT_GROUPS.some(name => installed.has(name));
}

export function groupInstalled(name: string, installed: Set<string> | null): boolean {
  // Only the transports setup offered can be missing; core groups and groups
  // added to Studio after this machine's setup ran are always shown.
  return !installed || !(TRANSPORT_PALETTE_GROUPS as readonly string[]).includes(name) || installed.has(name);
}

/** The palette without the transports setup left out (and without the Java Activity when Java was left out). */
export function installedPacks<T extends PaletteItem, P extends PalettePack<T>>(packs: P[], installed: Set<string> | null): P[] {
  if (!installed) return packs;
  const java = javaInstalled(installed);
  return packs
    .filter(pack => groupInstalled(pack.name, installed))
    .map(pack => (java || !pack.items.some(isJavaActivity) ? pack : { ...pack, items: pack.items.filter(item => !isJavaActivity(item)) }));
}

/** The transport groups that use each shared-connection type; a type is offered while any of them is installed. HTTP is always installed. */
export const CONNECTION_GROUPS: Record<string, readonly string[]> = {
  ftp: ["FTP"], sftp: ["SFTP"], ems: ["EMS"], jms: ["JMS", "JBoss MQ"], kafka: ["Kafka"], pubsub: ["GCP Pub/Sub"],
  jdbc: ["JDBC"], snowflake: ["Snowflake"], amqp: ["AMQP"], sap: ["SAP ECC"], sap_tid: ["SAP ECC"],
  trading_partner: ["Trading Partners"], smtp: ["Email and Directory"], imap: ["Email and Directory"], ldap: ["Email and Directory"],
};

export function connectionInstalled(type: string, installed: Set<string> | null): boolean {
  const owners = CONNECTION_GROUPS[type];
  return !installed || !owners || owners.some(name => installed.has(name));
}

/** False when a sample uses an activity (by palette label) that only transports left out by setup provide. */
export function sampleInstalled<T extends PaletteItem & { label: string }, P extends PalettePack<T>>(activityLabels: readonly string[],
  packs: P[], installed: Set<string> | null): boolean {
  if (!installed) return true;
  return activityLabels.every(label => {
    const owners = packs.filter(pack => pack.items.some(item => item.label === label));
    return !owners.length || owners.some(pack => groupInstalled(pack.name, installed));
  });
}

/** What setup must add for an activity that is not installed on this machine, else null. */
export function missingActivityGroup<T extends PaletteItem>(packs: PalettePack<T>[], installed: Set<string> | null,
  type: string, operation?: string, variant?: string): string | null {
  if (!installed) return null;
  if (type === "java") return javaInstalled(installed) ? null : `a Java-based transport (${JAVA_TRANSPORT_GROUPS.join(", ")})`;
  // A provider variant (JBoss MQ on the JMS engine) belongs to its own group only.
  const owners = packs.filter(pack => pack.items.some(item => item.type === type && (item.operation ?? "") === (operation ?? "")
    && (item.variant ?? "") === (variant ?? "")));
  if (!owners.length || owners.some(pack => groupInstalled(pack.name, installed))) return null;
  return owners[0].name;
}
