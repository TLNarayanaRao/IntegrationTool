/** Extensions behind each choice of the project type pop-up. */
const extensions: Record<string, string[]> = {
  mpackage: [".mpackage"], mpkg: [".mpkg"], legacy: [".ifproject", ".ifpackage"], zip: [".zip"], json: [".json"], bwp: [".bwp"],
};
const mimeType = (extension: string) => extension === ".json" ? "application/json" : extension === ".bwp" ? "application/xml" : "application/zip";

export function projectFileExtensions(source?: string): string[] {
  return (source && extensions[source]) || [".mpackage", ".mpkg", ".ifproject", ".ifpackage", ".zip", ".json", ".bwp"];
}

export function projectPickerTypes(source?: string) {
  const accept: Record<string, string[]> = {};
  for (const extension of projectFileExtensions(source)) (accept[mimeType(extension)] ||= []).push(extension);
  return [{ description: "MINA Project", accept }];
}

/** Opens the browser's file (or folder) window. Resolves to an empty list when it is cancelled. */
export function pickLocalFiles(accept: string, folder = false): Promise<File[]> {
  return new Promise(resolve => {
    const input = document.createElement("input");
    input.type = "file";
    input.hidden = true;
    if (folder) input.webkitdirectory = true;
    else input.accept = accept;
    const finish = () => { const files = [...(input.files || [])]; input.remove(); resolve(files); };
    input.addEventListener("change", finish);
    input.addEventListener("cancel", finish);
    document.body.append(input);
    input.click();
  });
}
