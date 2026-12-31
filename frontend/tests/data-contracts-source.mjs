import {readFile} from 'node:fs/promises';
import ts from 'typescript';

/** The File and JDBC editor contracts as plain script, for tests that evaluate parts of ActivityEditor.tsx. */
export async function dataContractsCode(){
 const source=(await Promise.all(['activities/dataContracts.ts','idocParser.ts'].map(name=>readFile(new URL('../src/'+name,import.meta.url),'utf8')))).join('\n');
 return ts.transpileModule(source.replace(/^export (?=function|const)/gm,''),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText.replace(/^export \{\};\s*$/m,'');
}
