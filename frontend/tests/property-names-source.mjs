import { readFile } from "node:fs/promises";
import ts from "typescript";

export const propertyNamesSource = await readFile(new URL("../src/propertyNames.ts", import.meta.url), "utf8");
const dataUrl = source => `data:text/javascript;base64,${Buffer.from(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString("base64")}`;
// Two more modules without imports of their own that such a module may use.
const others = await Promise.all(["studioObjectName", "loopVariables"].map(async name => [name, dataUrl(await readFile(new URL(`../src/${name}.ts`, import.meta.url), "utf8"))]));
/** For the tests that compile one module at a time: what "./propertyNames" has to become. */
export const propertyNamesUrl = dataUrl(propertyNamesSource);
export const linkPropertyNames = source => [["propertyNames", propertyNamesUrl], ...others].reduce(
  (text, [name, url]) => text.replaceAll(new RegExp(`(["'])\\./${name}\\1`, "g"), JSON.stringify(url)), source);
