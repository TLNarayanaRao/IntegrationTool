/** Files of the Tests folder: one per suite, named after it. */
export function testSuiteFiles(suites: Record<string, unknown> = {}): { path: string; content: { name: string; suite: unknown } }[] {
  const used = new Set<string>();
  return Object.entries(suites).map(([name, suite]) => {
    const base = name.replace(/[^\p{L}\p{N}_-]+/gu, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "suite";
    let file = base;
    for (let index = 2; used.has(file.toLowerCase()); index++) file = `${base}-${index}`;
    used.add(file.toLowerCase());
    return { path: `tests/${file}.test.json`, content: { name, suite } };
  });
}

/** Reads a structured project folder chosen in a browser. The desktop app does the same in electron/main.cjs (readProjectFolder). */
export type FolderFile = { webkitRelativePath: string; text: () => Promise<string>; arrayBuffer?: () => Promise<ArrayBuffer> };
type Json = Record<string, any>;

const list = (value: unknown): string[] => Array.isArray(value) ? value : [];
const baseName = (path: string) => path.slice(path.lastIndexOf("/") + 1);

export async function readProjectFolder(files: FolderFile[]): Promise<{ name: string; project: Json; codeFiles: string[] }> {
  // Every path starts with the name of the selected folder.
  const byPath = new Map(files.map(file => [file.webkitRelativePath.split("/").slice(1).join("/"), file]));
  const name = files[0]?.webkitRelativePath.split("/")[0] || "project";
  const read = async (relative: unknown, label: string) => {
    if (typeof relative !== "string" || !relative.trim() || relative.startsWith("/") || relative.includes("..")) throw new Error(`Invalid ${label} path in project.json.`);
    const file = byPath.get(relative.replaceAll("\\", "/"));
    if (!file) throw new Error(`Missing ${label}: ${relative}`);
    return file.text();
  };
  const readJson = async (relative: string, label: string): Promise<Json> => {
    const text = await read(relative, label);
    try { return JSON.parse(text.replace(/^\uFEFF/, "")); } catch { throw new Error(`${relative} is not valid JSON.`); }
  };
  if (!byPath.has("project.json")) throw new Error("The selected folder does not contain project.json. Select the project's own folder, not the folder above it.");
  const { layout, ...metadata } = await readJson("project.json", "project descriptor");
  const codeFiles = (tasks: Json[]) => tasks.flatMap(task => list(task.activities) as unknown as Json[])
    .map(activity => activity.config?.projectArtifact).filter(Boolean).map(String);
  // Older Studio builds kept the complete project in project.json.
  if (!layout && Array.isArray(metadata.tasks)) return { name, project: metadata, codeFiles: codeFiles(metadata.tasks) };
  const readAll = (paths: unknown, label: string) => Promise.all(list(paths).map(path => readJson(path, label)));
  const [tasks, resources, environments, tests] = await Promise.all([
    readAll(layout?.tasks, "task"), readAll(layout?.resources, "resource"), readAll(layout?.properties, "environment properties"), readAll(layout?.tests, "test suite")]);
  const properties = Object.fromEntries(environments.map((value, index) => {
    if (!value.environment) throw new Error(`Environment properties file ${layout.properties[index]} has no environment name.`);
    return [value.environment, value.values && typeof value.values === "object" ? value.values : {}];
  }));
  const schemas = await Promise.all(list(layout?.schemas).map(async path => {
    const content = await read(path, "schema");
    const meta: Json = byPath.has(`${path}.meta.json`) ? await readJson(`${path}.meta.json`, "schema details") : { source_path: path.replace(/^schemas\//i, "") };
    const file = baseName(path);
    return { id: meta.id || file.replace(/\.[^.]*$/, "").replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^-+|-+$/g, "") || "item", name: meta.name || file, content,
      source_path: meta.source_path || "", package_path: meta.package_path || "Default", ...(meta.sample === true ? { sample: true } : {}) };
  }));
  // Files of any type: resources/<folder>/<name>.
  const base64Of = list(layout?.files).length ? (await import("./resourceFiles")).base64Of : undefined;
  const contents = await Promise.all(list(layout?.files).map(async path => {
    const parts = typeof path === "string" ? path.replaceAll("\\", "/").split("/") : [], file = byPath.get(parts.join("/"));
    if (parts[0] !== "resources" || parts.length < 3 || parts.some(part => !part || part === "." || part === "..")) throw new Error("Invalid file path in project.json.");
    if (!file?.arrayBuffer) throw new Error(`Missing file: ${path}`);
    return { folder: parts.slice(1, -1).join("/"), name: parts[parts.length - 1], content: base64Of!(new Uint8Array(await file.arrayBuffer())) };
  }));
  const packaging = layout?.packaging ? await readJson(layout.packaging, "packaging") : {};
  const suites = Object.fromEntries(tests.filter(item => item.name && item.suite).map(item => [String(item.name), item.suite]));
  return { name, project: { ...metadata, ...(tests.length ? { test_suites: suites } : {}), ...(contents.length ? { files: contents } : {}), tasks, resources, schemas, properties, packaging }, codeFiles: codeFiles(tasks) };
}
