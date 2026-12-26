import { readFile } from "node:fs/promises";
import ts from "typescript";

export const propertyNamesSource = await readFile(new URL("../src/propertyNames.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(propertyNamesSource, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
/** For the tests that compile one module at a time: what "./propertyNames" has to become. */
export const propertyNamesUrl = `data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`;
export const linkPropertyNames = source => source.replaceAll(/(["'])\.\/propertyNames\1/g, JSON.stringify(propertyNamesUrl));
