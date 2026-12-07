import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../src/taskEntry.ts", import.meta.url), "utf8");
const registry = JSON.parse(await readFile(new URL("../src/starterOperations.json", import.meta.url), "utf8"));

// The tests compile isolated data modules. Inline the same registry that Vite imports.
export const entrySource = source.replace('import registry from "./starterOperations.json";',
  `const registry = ${JSON.stringify(registry)};`);
