// Directory realms and group-access console (access-realms.js): escaping and wiring.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hostile='<img src=x onerror=alert(1)>';

function context(responses={}){
  const content={innerHTML:'',addEventListener(){}};
  const pageActions={buttons:[],append(button){this.buttons.push(button)}};
  const state={view:'realms',session:{teamId:'technology-team',roles:['Owner']},teams:[{id:'technology-team',name:'Technology',status:'ACTIVE'},{id:'t1',name:hostile,kind:'delivery',status:'ACTIVE',namespaceScopes:[]}],
    dataPlanes:[{id:'p',name:hostile,namespaces:['n']}],capabilities:[],resources:[{id:'r"><script>',name:hostile,type:'storage',scope:'global',dataPlaneId:'*',tags:[hostile]}],
    principals:[{id:'m1',name:hostile,type:'idp-group',realmId:'corp',groupDn:hostile,teamId:'t1',roles:['Application Viewer']},{id:'legacy',name:hostile,type:'user',teamId:'t1',permissions:[{role:hostile,scope:'x'}]}]};
  const c=vm.createContext({state,esc,fmt:x=>String(x??''),status:x=>`<span>${esc(x)}</span>`,tags:v=>(v||[]).map(esc).join(''),
    panel:(t,s,b,a='')=>`<section><h2>${esc(t)}</h2><small>${esc(s)}</small>${a}${b}</section>`,metric:(v,l)=>`<b>${esc(v)}</b>${esc(l)}`,
    setStats(){},noAction(){},action(){},toast(){},q:s=>s==='#content'?content:s==='#pageActions'?pageActions:null,pageMeta:{},render(){return 'base'},
    renderTeams(){},renderDataPlanes(){},renderCapabilities(){},renderAccess(){},renderResources(){},details:async()=>{},applicationActions:async()=>{},
    teamName:id=>state.teams.find(team=>team.id===id)?.name||id,planeName:id=>id,limitedRows:(k,rows)=>({rows,more:''}),load:async()=>{},
    controlPlaneKey:'',URLSearchParams,setInterval:()=>0,setTimeout,CSS:{escape:x=>x},confirm:()=>true,
    document:{addEventListener(){},querySelector:()=>null,querySelectorAll:()=>[],visibilityState:'visible',createElement:tag=>({tagName:tag})},
    api:async url=>{const key=Object.keys(responses).sort((a,b)=>b.length-a.length).find(k=>url.startsWith(k));if(!key)throw Error(`unexpected ${url}`);return responses[key]}});
  vm.runInContext(fs.readFileSync(__dirname+'/../web/production.js','utf8'),c);
  vm.runInContext(fs.readFileSync(__dirname+'/../web/access-realms.js','utf8'),c);
  c.content=content;
  return c;
}

test('realms page and access mappings escape directory values',async()=>{
  const c=context({'/api/realms':[{id:'corp',name:hostile,type:'active-directory',serverUrls:[hostile],userBaseDn:hostile,groupBaseDn:hostile,bindDn:hostile,bindPasswordConfigured:true,importedGroups:1}],
    '/api/auth/sessions':[{id:'s"><script>',username:hostile,displayName:hostile,realmId:'corp',client:hostile}]});
  await vm.runInContext('renderRealms()',c);
  assert.ok(c.content.innerHTML.includes('&lt;img'));assert.ok(!c.content.innerHTML.includes('<img'));assert.ok(!c.content.innerHTML.includes('"><script>'));
  vm.runInContext("state.view='access';renderAccess()",c);
  assert.match(c.content.innerHTML,/Directory group access/);assert.match(c.content.innerHTML,/Legacy principal records/);
  assert.ok(!c.content.innerHTML.includes('<img'));
  vm.runInContext("state.view='resources';renderResources()",c);
  assert.match(c.content.innerHTML,/data-realm-action="resource-edit"/);assert.ok(!c.content.innerHTML.includes('<img'));assert.ok(!c.content.innerHTML.includes('"><script>'));
});

test('realms view is routed and delivery users see no realm management',async()=>{
  const c=context({});
  assert.equal(typeof vm.runInContext('pageMeta.realms',c),'object');
  vm.runInContext("state.session={teamId:'t1',teamKind:'delivery',roles:['Application Manager']}",c);
  await vm.runInContext('renderRealms()',c);
  assert.match(c.content.innerHTML,/Only the Technology Team/);
});
