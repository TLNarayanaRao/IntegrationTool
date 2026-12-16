export const archiveFormats = [
  { id: "mpkg", label: "MINA deployment package", extension: "mpkg", description: "Run the application with the MINA runtime installed on the destination." },
  { id: "python-engine", label: "Engine Python archive", extension: "pympkg", description: "Export readable Python tasks with the Studio workflow engine. Run standalone, deploy or benchmark the same archive." },
  { id: "zip", label: "ZIP archive", extension: "zip", description: "Package the MINA application and selected deployment files as a ZIP archive." },
  { id: "tar.gz", label: "Compressed TAR archive", extension: "tar.gz", description: "Bundle the application and deployment files for extraction with standard TAR tools." },
  { id: "ear", label: "EAR-compatible ZIP", extension: "ear", description: "Use an EAR-compatible archive layout for MINA deployment pipelines. Requires the MINA runtime." },
] as const;

export function savedArchiveFormat(value: unknown) {
  return archiveFormats.find(item => item.id === (value === "python" || value === "python-direct" ? "python-engine" : value)) ?? archiveFormats[0];
}

export function archiveName(name: string, version: string, target: string, format: string) {
  return `${name}-${version}-${target}.${savedArchiveFormat(format).extension}`;
}

export function changeArchivePath(path: string, from: string, to: string) {
  if (!path.trim() || from === to || /[\\/]$/.test(path)) return path;
  const stem = path.replace(/\.(?:tar\.gz|mpkg|pympkg|zip|ear)$/i, "");
  return stem + "." + savedArchiveFormat(to).extension;
}

export function destinationError(address: string) {
  try {
    const url = new URL(address.trim());
    if (/^https?:\/\//i.test(address.trim()) && url.hostname && !url.username && !url.password && !url.search && !url.hash)
      return "";
  } catch { /* Invalid host or port. */ }
  return "Enter an HTTP or HTTPS Control Plane URL without credentials, query or fragment.";
}
