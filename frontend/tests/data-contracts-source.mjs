import {readFile} from 'node:fs/promises';
import ts from 'typescript';

/** The File and JDBC editor contracts as plain script, for tests that evaluate parts of ActivityEditor.tsx. */
export async function dataContractsCode(){
 const source=await readFile(new URL('../src/activities/dataContracts.ts',import.meta.url),'utf8');
 return ts.transpileModule(source.replaceAll('export function','function'),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText.replace(/^export \{\};\s*$/m,'');
}
