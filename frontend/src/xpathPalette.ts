import {xpathCatalog,type XPathFunction} from './xpath-catalog';
export type {XPathFunction};
const blocked=new Set(['doc','doc-available','collection','unparsed-text','unparsed-text-available','json-doc','trace']);
export function bundledXPathFunctions(version:string) {
  return xpathCatalog[version] || [];
}
export function designerXPathFunctions(version:string,live?:XPathFunction[]):XPathFunction[] {
  const bundled=bundledXPathFunctions(version);
  if(!live?.length)return bundled;
  return live.filter(item=>!blocked.has(item.name)).map(item=>{
    const fallback=bundled.find(entry=>entry.name===item.name&&entry.args.length===item.args.length);
    return {...fallback,...item,description:item.description||fallback?.description||item.signature,
      args:item.args.every(label=>/^argument \d+$/.test(label))&&fallback ? fallback.args : item.args};
  });
}
export function xpathFunctionExpression(name:string,args:string[],version:string) {
  return `xpath${version==='2.0'?'2':'1'}(${JSON.stringify(`${name}(${args.join(', ')})`)})`;
}

/** How a typed part matches a function name, in any case: 0 starts it, 1 starts a word of it,
 * 2 any other place, 3 only without the typed prefix (ext:trim finds bw:trim), -1 not at all. */
export function functionRank(name:string,token:string):number {
  const lower=name.toLowerCase(),typed=token.toLowerCase(),local=name.lastIndexOf(':')+1;
  if(!typed)return -1;
  if(lower.startsWith(typed)||lower.startsWith(typed,local))return 0;
  let found=-1;
  for(let at=lower.indexOf(typed);at>=0;at=lower.indexOf(typed,at+1)) {
    if(/[^A-Za-z0-9]/.test(name[at-1])||/[A-Z]/.test(name[at])&&/[a-z0-9]/.test(name[at-1]))return 1;
    found=2;
  }
  if(found>=0)return found;
  const joined=typed.replace(/[-_]/g,'');
  if(joined&&lower.replace(/[-_]/g,'').includes(joined))return 2;
  const bare=typed.slice(typed.lastIndexOf(':')+1);
  return bare&&bare!==typed&&lower.slice(local).includes(bare) ? 3 : -1;
}

/** The text with every finished quoted part blanked, so a quote that is left is still open. */
export const unquotedText=(text:string)=>text.replace(/"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'/g,' ');

/** The part of the property name typed so far in getMinaProperty('…, or undefined anywhere else. */
export function propertyArgument(prefix:string):string|undefined {
  return /getMinaProperty\s*\(\s*\\?["']([^"'()\\]*)$/i.exec(prefix)?.[1];
}

/** The xpath1("… or xpath2("… call whose expression is still being typed. */
export function openXPath(prefix:string):{version:string;quote:string;text:string}|undefined {
  const call=[...prefix.matchAll(/xpath([12]?)\(\s*(["'])/gi)].pop();
  if(!call)return undefined;
  const quote=call[2],text=prefix.slice(call.index!+call[0].length);
  if(text.replace(/\\[\s\S]/g,'').includes(quote))return undefined;
  return {version:call[1]==='1'?'1.0':'2.0',quote,text};
}

export function xpathSuggestions(prefix:string,properties:string[]=[]):Array<{name:string;label:string;insert:string;needsArguments:boolean}> {
  const property=propertyArgument(prefix);
  if(property!==undefined)return properties.map(name=>({name,rank:property?functionRank(name,property):0})).filter(item=>item.rank>=0)
    .sort((left,right)=>left.rank-right.rank).map(({name})=>({name,label:`Property · ${name}`,insert:name,needsArguments:false}));
  const token=prefix.match(/[\w:-]+$/)?.[0] || '';
  const inside=openXPath(prefix);
  if(!token || /\$\{[^}]*$/.test(prefix) || /["']/.test(unquotedText(inside ? inside.text : prefix)))return [];
  const version=inside?.version||'2.0';
  const quote=inside?.quote==="'" ? '"' : "'";
  const seen=new Set<string>();
  return bundledXPathFunctions(version).map(entry=>({entry,rank:functionRank(entry.name,token)}))
    .filter(({entry,rank})=>{if(rank<0||seen.has(entry.name))return false;seen.add(entry.name);return true;})
    .sort((left,right)=>left.rank-right.rank)
    .flatMap(({entry})=>{
      const option=(args:string[],shown:string)=>({name:entry.name,label:`XPath ${version} · ${entry.name}(${shown})`,needsArguments:entry.args.length>args.length,
        insert:inside ? `${entry.name}(${args.join(', ')})` : xpathFunctionExpression(entry.name,args,version)});
      if(entry.name!=='project:getMinaProperty')return [option([],entry.args.join(', '))];
      // The property to read is almost always one of this environment: offer each by name.
      return [{...option([quote+quote],entry.args.join(', ')),needsArguments:true},
        ...properties.slice(0,20).map(name=>option([quote+name+quote],quote+name+quote))];
    });
}
