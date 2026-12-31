// Directory realms, group-to-team access mappings and console gap fixes:
// realm CRUD, connection test, group search/import (with team provisioning),
// user access preview, sign-in sessions, the Access page as an enforced group
// mapper, delete actions for teams, machines, capabilities and resources,
// resource editing, deployment move, and one place for both kinds of alert rules.
// Builds on production.js dialog helpers (prodDialog, field, input, select ...).
// Every API value is rendered through esc(); actions use data attributes.
const realmsUi={tab:'realms',cache:{realms:[],sessions:[]}};
const ROLE_OPTIONS=[['Application Viewer','Application Viewer (read only)'],['Application Manager','Application Manager (deploy and operate)'],['Release Approver','Release Approver (approve promotions)']];
function isTechnology(){return state.session?.teamId==='technology-team'}
function realmName(id){return realmsUi.cache.realms.find(realm=>realm.id===id)?.name||id}
function rowButton(label,action,id,kind='',extra=''){return `<button type="button" class="${kind}" data-realm-action="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
// A second page-level button next to the one action() places.
function extraAction(label,handler){const button=document.createElement('button');button.type='button';button.textContent=label;button.onclick=handler;q('#pageActions').append(button)}
// One entry point for "import LDAP groups": guides through adding a realm and its group base DN when they are missing.
async function importDirectoryGroups(){
  let realms=realmsUi.cache.realms;
  try{realms=realmsUi.cache.realms=await api('/api/realms')}catch(error){toast(error.message,true);return}
  if(!realms.length){
    const go=await prodDialog('Import LDAP groups','<p class="notice">No directory realm is configured yet. LDAP and Active Directory groups are imported from a realm: add one with your server URL, service account and group base DN, test it, then pick the groups to import.</p>',{submit:'Add a directory realm',onSubmit:()=>true});
    if(go)openRealmForm();return;
  }
  if(realms.length===1)return openRealmGroups(realms[0].id);
  const picked=await prodDialog('Import LDAP groups',field('Directory realm',select('realmId',realms.map(realm=>[realm.id,`${realm.name} (${realm.type==='active-directory'?'Active Directory':'OpenLDAP'})`]),realms[0].id)),{submit:'Search groups',onSubmit:form=>({realmId:formValue(form,'realmId')})});
  if(picked?.realmId)openRealmGroups(picked.realmId);
}

// ------------------------------------------------------------------ realms page
async function renderRealms(){
  if(!isTechnology()){q('#content').innerHTML=panel('Directory realms','Managed by the Technology Team','<div class="empty">Only the Technology Team manages directory realms.</div>');setStats([]);noAction();return}
  action('Add realm',()=>openRealmForm());extraAction('Import LDAP groups',importDirectoryGroups);
  q('#content').innerHTML='<div class="empty">Loading directory realms…</div>';
  try{
    const [realms,sessions]=await Promise.all([api('/api/realms'),api('/api/auth/sessions').catch(()=>[])]);
    Object.assign(realmsUi.cache,{realms,sessions});
    if(state.view!=='realms')return;
    const mappings=(state.principals||[]).filter(item=>item.realmId);
    setStats([metric(realms.length,'REALMS'),metric(realms.filter(realm=>realm.enabled!==false).length,'ENABLED'),metric(mappings.length,'IMPORTED GROUPS'),metric(sessions.length,'ACTIVE SIGN-INS')]);
    const cards=realms.map(realm=>`<article class="card realm-card"><div class="card-head"><div><small>${esc(realm.type==='active-directory'?'ACTIVE DIRECTORY':'OPENLDAP')}</small><b>${esc(realm.name)}</b><small>${esc(realm.id)}</small></div>${status(realm.enabled===false?'DISABLED':'ENABLED')}</div>
      <dl><dt>Servers</dt><dd>${esc((realm.serverUrls||[]).join(', '))}${realm.startTls?' · StartTLS':''}${realm.allowInsecure?' · <b class="prod-bad">insecure (test only)</b>':''}</dd><dt>Users</dt><dd>${esc(realm.userBaseDn)}</dd><dt>Groups</dt><dd>${esc(realm.groupBaseDn||'Not configured')}</dd><dt>Service account</dt><dd>${esc(realm.bindDn||'Anonymous search')}${realm.bindDn?` · password ${realm.bindPasswordConfigured?'stored encrypted':'missing'}`:''}</dd><dt>Imported groups</dt><dd>${esc(realm.importedGroups||0)}</dd><dt>Session length</dt><dd>${realm.sessionHours?`${esc(realm.sessionHours)} h`:'Default (MINA_ADMIN_SESSION_HOURS, 8 h)'}</dd></dl>
      ${realm.groupBaseDn?'':'<p class="notice">Set a group base DN (Edit) to search and import this realm\u2019s LDAP groups.</p>'}
      <div class="actions">${realm.groupBaseDn?rowButton('Import LDAP groups','groups',realm.id,'primary'):rowButton('Set group base DN','edit',realm.id,'primary')}${rowButton('Test connection','test',realm.id)}${rowButton('Preview user access','preview',realm.id)}${rowButton('Edit','edit',realm.id)}${rowButton('Delete','delete',realm.id,'danger')}</div></article>`).join('');
    const sessionRows=sessions.map(item=>`<tr><td><b>${esc(item.displayName||item.username)}</b><small>${esc(item.username)}</small></td><td>${esc(realmName(item.realmId))}</td><td>${fmt(item.createdAt)}<small>${esc(item.client||'')}</small></td><td>${fmt(item.expiresAt)}</td><td class="prod-row-actions">${rowButton('Revoke','session-revoke',item.id,'danger')}</td></tr>`);
    q('#content').innerHTML=panel('Directory realms','LDAP and Active Directory sources for console sign-in. Users get access only through groups imported below.',cards?`<div class="cards">${cards}</div>`:`<div class="realm-start"><p><b>No directory realm is configured yet</b>, so there are no LDAP groups to import. Set one up in three steps:</p>
        <ol><li><b>Add a realm</b>: your Active Directory or OpenLDAP server URLs, a service bind DN and password, the user base DN and the <b>group base DN</b>.</li>
        <li><b>Test the connection</b> from the realm card.</li>
        <li><b>Import LDAP groups</b>: search the directory, pick groups and map them to a delivery team (or the Technology Team) with roles.</li></ol>
        <div class="actions"><button type="button" class="primary" data-realm-action="add">Add directory realm</button></div></div>`)
      +panel('Signed-in directory users','Sessions end at their expiry, on sign-out, or when revoked here. Group membership is read again at every sign-in.',prodTable(['User','Realm','Signed in','Expires','Actions'],sessionRows,'Nobody is signed in with a directory account.'));
  }catch(error){if(state.view==='realms')q('#content').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}

function realmPayload(form){
  return {id:formValue(form,'id')||null,name:formValue(form,'name'),type:formValue(form,'type'),serverUrls:formValue(form,'serverUrls').split(/[\s,]+/).filter(Boolean),
    startTls:formChecked(form,'startTls'),allowInsecure:formChecked(form,'allowInsecure'),caFile:formValue(form,'caFile'),bindDn:formValue(form,'bindDn'),
    bindPassword:form.elements.bindPassword.value||null,userBaseDn:formValue(form,'userBaseDn'),userFilter:formValue(form,'userFilter'),usernameAttribute:formValue(form,'usernameAttribute'),
    groupBaseDn:formValue(form,'groupBaseDn'),groupFilter:formValue(form,'groupFilter'),groupNameAttribute:formValue(form,'groupNameAttribute')||'cn',
    memberAttribute:formValue(form,'memberAttribute')||'member',memberOfAttribute:formValue(form,'memberOfAttribute'),nestedGroups:formChecked(form,'nestedGroups'),
    timeoutSeconds:Number(formValue(form,'timeoutSeconds')||10),sessionHours:formValue(form,'sessionHours')?Number(formValue(form,'sessionHours')):null,
    enabled:formChecked(form,'enabled'),description:formValue(form,'description')};
}
async function openRealmForm(realm=null){
  const r=realm||{type:'active-directory',serverUrls:[],enabled:true,timeoutSeconds:10,groupNameAttribute:'cn',memberAttribute:'member',memberOfAttribute:'memberOf'};
  const body=`<div class="form-grid">${field('Name',input('name',r.name||'','text','required maxlength="120"'))}${field('Realm ID',input('id',r.id||'','text',`maxlength="80" placeholder="corp" ${realm?'readonly':''}`),'Shown on the sign-in form; cannot change later')}
      ${field('Directory type',select('type',[['active-directory','Active Directory'],['openldap','OpenLDAP / other LDAP']],r.type))}${field('Server URLs',input('serverUrls',(r.serverUrls||[]).join(', '),'text','required placeholder="ldaps://dc1.corp.example:636, ldaps://dc2.corp.example:636"'),'Tried in order (failover)')}
      ${field('CA certificate file (optional)',input('caFile',r.caFile||'','text','placeholder="/etc/mina/corp-ca.pem"'),'Path on the Control Plane host; leave blank for the system trust store')}${field('Timeout (seconds)',input('timeoutSeconds',r.timeoutSeconds||10,'number','min="1" max="60"'))}
      ${field('Service bind DN',input('bindDn',r.bindDn||'','text','placeholder="CN=svc-mina,OU=Service Accounts,DC=corp,DC=example" autocomplete="off"'))}${field('Service bind password',input('bindPassword','','password',`autocomplete="new-password" ${realm?.bindPasswordConfigured?'placeholder="Stored — leave blank to keep"':''}`),'Encrypted with the Control Plane key; never shown again. Enter it again when the servers or the connection security change')}
      ${field('User base DN',input('userBaseDn',r.userBaseDn||'','text','required placeholder="OU=People,DC=corp,DC=example"'))}${field('User filter',input('userFilter',r.userFilter||'','text','placeholder="Default: (&(objectClass=user)(sAMAccountName={username}))"'),'{username} is replaced with the escaped sign-in name')}${field('Username attribute',input('usernameAttribute',r.usernameAttribute||'','text','maxlength="64" placeholder="Default: sAMAccountName (Active Directory) or uid"'),'The attribute shown as the user\u2019s sign-in name')}
      ${field('Group base DN',input('groupBaseDn',r.groupBaseDn||'','text','placeholder="OU=Groups,DC=corp,DC=example"'),'Needed to search and import groups')}${field('Group filter',input('groupFilter',r.groupFilter||'','text','placeholder="Default: (objectClass=group)"'))}
      ${field('Group name attribute',input('groupNameAttribute',r.groupNameAttribute||'cn'))}${field('Member attribute',input('memberAttribute',r.memberAttribute||'member'),'member, uniqueMember or memberUid')}
      ${field('Member-of attribute',input('memberOfAttribute',r.memberOfAttribute??'memberOf'),'Blank when the directory has no memberOf')}${field('Session length (hours)',input('sessionHours',r.sessionHours||'','number','min="1" max="168" placeholder="Default 8"'))}
      ${field('Description',input('description',r.description||'','text','maxlength="500"'))}</div>
    ${checkbox('startTls','Use StartTLS on ldap:// URLs',r.startTls)}${checkbox('nestedGroups','Include nested groups (Active Directory)',r.nestedGroups)}${checkbox('enabled','Enabled for sign-in',r.enabled!==false)}
    ${checkbox('allowInsecure','Allow unencrypted ldap:// (isolated test directory only — passwords cross the network in clear text)',r.allowInsecure)}`;
  const saved=await prodDialog(realm?`Edit realm ${realm.name}`:'Add directory realm',body,{submit:realm?'Save realm':'Add realm',wide:true,
    onSubmit:form=>prodJson(realm?`/api/realms/${encodeURIComponent(realm.id)}`:'/api/realms',realmPayload(form),realm?'PUT':'POST')});
  if(saved){toast(realm?'Realm saved':'Realm added. Test the connection, then import groups.');await renderRealms()}
}
async function testRealm(id){
  try{const result=await api(`/api/realms/${encodeURIComponent(id)}/test`,{method:'POST'});
    await prodDialog(`Connection test · ${realmName(id)}`,`<p class="notice ${result.ok?'success':'failure'}">${esc(result.message)}${result.latencyMs!=null?` · ${esc(result.latencyMs)} ms`:''}</p>${prodTable(['Check','Result','Detail'],(result.checks||[]).map(check=>`<tr><td>${esc(check.name)}</td><td>${status(check.ok?'PASSED':'FAILED')}</td><td>${esc(check.detail)}</td></tr>`),'No checks ran.')}`)}
  catch(error){toast(error.message,true)}
}
async function previewRealmUser(id){
  const pending=prodDialog(`Preview user access · ${realmName(id)}`,`<div class="realm-search">${input('username','','text','autocomplete="off" spellcheck="false" placeholder="Directory username" aria-label="Directory username"')}<button type="button" class="primary" data-preview-lookup>Look up</button></div><small>Looks the user up with the realm's service account; no password is needed.</small><div data-preview-result aria-live="polite"></div>`);
  setTimeout(()=>{
    const form=[...document.querySelectorAll('dialog.prod-dialog form')].pop();if(!form)return;
    const target=form.querySelector('[data-preview-result]');
    const lookup=async()=>{const username=formValue(form,'username');if(!username)return;target.innerHTML='<div class="empty">Looking up…</div>';
      try{const result=await api(`/api/realms/${encodeURIComponent(id)}/users/${encodeURIComponent(username)}/access`);
        target.innerHTML=`<p><small>${esc(result.dn)}</small></p>${result.technologyOwner?'<p class="notice success">Technology Team owner (full Control Plane access)</p>':''}${prodTable(['Team','Roles'],result.teams.map(team=>`<tr><td>${esc(teamName(team.teamId))}</td><td>${esc(team.roles.join(', '))}</td></tr>`),result.technologyOwner?'—':'No imported group matches: this user cannot sign in.')}<details><summary>${esc(result.groups.length)} directory group(s)</summary><ul class="realm-dn-list">${result.groups.map(dn=>`<li>${esc(dn)}</li>`).join('')}</ul></details>`}
      catch(error){target.innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}};
    form.querySelector('[data-preview-lookup]').addEventListener('click',lookup);
    form.elements.username.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();lookup()}});
  },0);
  await pending;
}
function namespaceOptions(){
  const occupied=new Set((state.teams||[]).filter(team=>team.kind==='delivery'&&team.status==='ACTIVE').flatMap(team=>(team.namespaceScopes||[]).map(scope=>`${scope.dataPlaneId}/${scope.namespace}`)));
  return (state.dataPlanes||[]).filter(plane=>plane.id!=='localhost').flatMap(plane=>(plane.namespaces||[]).map(namespace=>[`${plane.id}/${namespace}`,`${plane.name} / ${namespace}${occupied.has(`${plane.id}/${namespace}`)?' (assigned to another team)':''}`]));
}
async function openRealmGroups(id,term=''){
  const realm=realmsUi.cache.realms.find(value=>value.id===id);
  if(realm&&!realm.groupBaseDn){if(confirm(`Realm ${realm.name} has no group base DN, so its LDAP groups cannot be searched. Set it now?`))openRealmForm(realm);return}
  let found;
  try{found=await api(`/api/realms/${encodeURIComponent(id)}/groups?q=${encodeURIComponent(term)}&limit=100`)}catch(error){toast(error.message,true);return}
  const teams=(state.teams||[]).filter(team=>team.status==='ACTIVE');
  const rows=found.groups.map(group=>`<label class="realm-group ${group.imported?'imported':''}"><input type="checkbox" name="group" value="${esc(group.dn)}" data-name="${esc(group.name)}"><span><b>${esc(group.name)}</b><small>${esc(group.dn)}</small>${group.description?`<small>${esc(group.description)}</small>`:''}</span>${group.imported?`<em class="prod-tag">${esc(teamName(group.teamId))} · ${esc(group.roles.join(', '))}</em>`:''}</label>`).join('');
  const body=`<div class="realm-search">${input('q',term,'search','placeholder="Search group names" aria-label="Search groups"')}<button type="button" data-realm-group-search>Search</button></div>
    ${found.truncated?'<p class="notice">Showing the first 100 matches; refine the search to see more.</p>':''}
    <fieldset class="prod-fieldset"><legend>Directory groups</legend><div class="realm-group-list">${rows||'<div class="empty">No groups match.</div>'}</div></fieldset>
    <fieldset class="prod-fieldset"><legend>Map the selected groups to</legend>
      ${field('Team',select('target',[...teams.map(team=>[team.id,team.id==='technology-team'?'Technology Team (Control Plane owners)':team.name]),['__new','Provision a new delivery team…']],teams.find(team=>team.kind==='delivery')?.id||'__new'))}
      <div data-provision hidden><div class="form-grid">${field('New team name',input('teamName','','text','maxlength="120" placeholder="Customer Data Delivery"'))}${field('New team ID',input('teamId','','text','maxlength="80" placeholder="customer-data"'))}</div>
        ${field('Team description',input('teamDescription','','text','maxlength="500"'))}<p><b>Isolated namespaces</b> (at least one; a namespace belongs to one delivery team)</p>${checklist('scopes',namespaceOptions())}</div>
      <div data-delivery-roles><p><b>Roles</b></p>${checklist('roles',ROLE_OPTIONS,['Application Viewer'])}</div>
      <p class="notice" data-owner-note hidden>Members of these groups become Technology Team owners with full Control Plane access.</p>
    </fieldset>`;
  const dialogPromise=prodDialog(`Import groups · ${realmName(id)}`,body,{submit:'Import selected groups',wide:true,onSubmit:async form=>{
    const groups=[...form.querySelectorAll('input[name="group"]:checked')].map(box=>({dn:box.value,name:box.dataset.name}));
    if(!groups.length)throw Error('Select at least one group');
    const target=formValue(form,'target'),payload={groups,roles:target==='technology-team'?['Owner']:formList(form,'roles')};
    if(target==='__new')payload.provisionTeam={id:formValue(form,'teamId')||null,name:formValue(form,'teamName'),description:formValue(form,'teamDescription'),namespaceScopes:formList(form,'scopes').map(value=>{const [dataPlaneId,...rest]=value.split('/');return {dataPlaneId,namespace:rest.join('/')}})};
    else payload.teamId=target;
    return prodJson(`/api/realms/${encodeURIComponent(id)}/groups/import`,payload);
  }});
  setTimeout(()=>{
    const form=[...document.querySelectorAll('dialog.prod-dialog form')].pop();if(!form)return;
    const sync=()=>{const target=formValue(form,'target');form.querySelector('[data-provision]').hidden=target!=='__new';form.querySelector('[data-delivery-roles]').hidden=target==='technology-team';form.querySelector('[data-owner-note]').hidden=target!=='technology-team'};
    form.elements.target.addEventListener('change',sync);sync();
    const search=()=>{const value=formValue(form,'q');form.closest('dialog').close();openRealmGroups(id,value)};
    form.querySelector('[data-realm-group-search]').addEventListener('click',search);
    form.elements.q.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();search()}});
  },0);
  const result=await dialogPromise;
  if(result){toast(`${result.imported.length} group(s) imported${result.provisionedTeam?` · team ${result.provisionedTeam.name} provisioned`:''}`);await load();if(state.view==='realms')renderRealms()}
}

// ----------------------------------------------------------- access page
function renderAccessMappings(){
  const mappings=(state.principals||[]).filter(item=>item.realmId),legacy=(state.principals||[]).filter(item=>!item.realmId);
  setStats([metric(mappings.length,'IMPORTED GROUPS'),metric(new Set(mappings.map(item=>item.teamId)).size,'TEAMS WITH GROUPS'),metric(new Set(mappings.map(item=>item.realmId)).size,'REALMS'),metric(legacy.length,'LEGACY RECORDS')]);
  action('Add group mapping',()=>openMapping());extraAction('Import LDAP groups',importDirectoryGroups);
  const rows=mappings.map(item=>`<tr><td><b>${esc(item.name)}</b><small>${esc(item.groupDn)}</small></td><td>${esc(realmName(item.realmId))}</td><td>${esc(teamName(item.teamId))}</td><td>${esc((item.roles||[]).join(', '))}</td><td>${status(item.status||'ACTIVE')}</td><td class="prod-row-actions">${rowButton('Edit','mapping-edit',item.id)}${rowButton('Remove','mapping-delete',item.id,'danger')}</td></tr>`);
  const legacyRows=legacy.map(item=>`<tr><td><b>${esc(item.name||item.id)}</b><small>${esc(item.type)}</small></td><td>${esc(teamName(item.teamId))}</td><td>${esc((item.permissions||[]).map(p=>`${p.role} · ${p.scope}`).join(', '))}</td><td class="prod-row-actions">${item.id==='local-owner'?'<small>Describes the owner key</small>':rowButton('Delete','legacy-delete',item.id,'danger')}</td></tr>`);
  q('#content').innerHTML=panel('Directory group access','Enforced: members of a group see and act only on the applications, packages and deployments of the mapped team, within its roles. Users in several groups get every mapped team.',prodTable(['Group','Realm','Team','Roles','State','Actions'],rows,'No LDAP groups imported yet. Choose Import LDAP groups to search your directory, or add a mapping by group DN.'),`<button type="button" class="primary" data-realm-action="import">Import LDAP groups</button> <button type="button" data-realm-action="nav-realms">Directory realms →</button>`)
    +(legacy.length?panel('Legacy principal records','Saved by earlier versions. They are descriptive only and grant no access; replace them with directory group mappings or team access keys, then delete them.',prodTable(['Principal','Team','Permissions','Actions'],legacyRows,'')):'');
  if(!realmsUi.cache.realms.length)api('/api/realms').then(realms=>{realmsUi.cache.realms=realms;if(state.view==='access'&&realms.length)renderAccessMappings()}).catch(()=>{});
}
async function openMapping(mapping=null){
  if(!realmsUi.cache.realms.length){try{realmsUi.cache.realms=await api('/api/realms')}catch(error){toast(error.message,true);return}}
  if(!realmsUi.cache.realms.length){toast('Add a directory realm first',true);return}
  const teams=(state.teams||[]).filter(team=>team.status==='ACTIVE'),m=mapping||{roles:['Application Viewer'],teamId:teams.find(team=>team.kind==='delivery')?.id||'technology-team'};
  const body=`<div class="form-grid">${field('Realm',select('realmId',realmsUi.cache.realms.map(realm=>[realm.id,realm.name]),m.realmId||realmsUi.cache.realms[0].id,mapping?'disabled':''))}${field('Display name',input('name',m.name||'','text','required maxlength="200"'))}</div>
    ${field('Group DN',input('groupDn',m.groupDn||'','text',`required ${mapping?'readonly':''} placeholder="CN=orders-devs,OU=Groups,DC=corp,DC=example"`))}
    ${field('Team',select('teamId',teams.map(team=>[team.id,team.id==='technology-team'?'Technology Team (owners)':team.name]),m.teamId))}<div data-delivery-roles><p><b>Roles</b></p>${checklist('roles',ROLE_OPTIONS,m.roles||[])}</div>`;
  const saved=await prodDialog(mapping?'Edit group mapping':'Add group mapping',body,{submit:'Save mapping',onSubmit:form=>{
    const teamId=formValue(form,'teamId'),roles=teamId==='technology-team'?['Owner']:formList(form,'roles');
    const payload={name:formValue(form,'name'),type:'idp-group',teamId,realmId:mapping?mapping.realmId:formValue(form,'realmId'),groupDn:mapping?mapping.groupDn:formValue(form,'groupDn'),roles,permissions:[]};
    return mapping?prodJson(`/api/access/principals/${encodeURIComponent(mapping.id)}`,payload,'PUT'):prodJson('/api/access/principals',payload);
  }});
  if(saved){toast('Group mapping saved');await load()}
}

// ------------------------------------------- deletes, resource edit, move
async function confirmDelete(message,url,done){if(!confirm(message))return;try{await api(url,{method:'DELETE'});toast(done);await load()}catch(error){toast(error.message,true)}}
function decorateCards(selector,attribute,build){document.querySelectorAll(`#content ${selector}`).forEach(button=>{const id=button.getAttribute(attribute);if(!id||button.parentElement.querySelector(`[data-realm-extra="${CSS.escape(id)}"]`))return;const extra=build(id);if(extra)button.insertAdjacentHTML('afterend',extra)})}
function onclickId(button,name){const match=(button.getAttribute('onclick')||'').match(new RegExp(`${name}\\((".*?")\\)`));try{return match?JSON.parse(match[1]):null}catch{return null}}
const accessPreviousRenderTeams=renderTeams;
renderTeams=function(){accessPreviousRenderTeams();if(!isTechnology())return;decorateCards('[data-fleet-team-key]','data-fleet-team-key',id=>`<button type="button" class="danger" data-realm-extra="${esc(id)}" data-realm-action="team-delete" data-id="${esc(id)}">Delete team</button>`)};
const accessPreviousRenderDataPlanes=renderDataPlanes;
renderDataPlanes=function(){accessPreviousRenderDataPlanes();if(!isTechnology())return;decorateCards('[data-fleet-configure]','data-fleet-configure',id=>id==='localhost'?'':`<button type="button" class="danger" data-realm-extra="${esc(id)}" data-realm-action="plane-delete" data-id="${esc(id)}">Remove machine</button>`)};
const accessPreviousRenderCapabilities=renderCapabilities;
renderCapabilities=function(){accessPreviousRenderCapabilities();if(!isTechnology())return;document.querySelectorAll('#content button[onclick^="editCapability"]').forEach(button=>{const id=onclickId(button,'editCapability');if(!id||button.parentElement.querySelector('[data-realm-action="capability-delete"]'))return;button.insertAdjacentHTML('afterend',` <button type="button" class="danger" data-realm-action="capability-delete" data-id="${esc(id)}">Delete</button>`)})};
renderResources=function(){
  setStats([metric(state.resources.length,'CONFIGURED'),metric(state.resources.filter(x=>x.scope==='global').length,'GLOBAL'),metric(state.resources.filter(x=>x.type==='observability').length,'OBSERVABILITY'),metric(state.resources.filter(x=>x.type==='ingress').length,'INGRESS')]);
  action('Configure resource',()=>openResourceEditor());
  const page=limitedRows('resources',state.resources);
  q('#content').innerHTML=panel('Platform resources','Global and data-plane scoped observability, ingress, storage, identity, and secret providers',`<div class="cards">${page.rows.map(x=>`<article class="card"><div class="card-head"><div><small>${esc(x.type).toUpperCase()}</small><b>${esc(x.name)}</b></div>${status(x.state)}</div><dl><dt>Scope</dt><dd>${esc(x.scope)}</dd><dt>Data plane</dt><dd>${esc(x.dataPlaneId==='*'?'All data planes':planeName(x.dataPlaneId))}</dd><dt>Updated</dt><dd>${fmt(x.updatedAt)}</dd></dl>${tags(x.tags)}<div class="actions">${rowButton('Edit','resource-edit',x.id)}${rowButton('Delete','resource-delete',x.id,'danger')}</div></article>`).join('')||'<div class="empty">No resources configured.</div>'}</div>${page.more}`);
};
async function openResourceEditor(resource=null){
  const r=resource||{type:'observability',scope:'data-plane',dataPlaneId:'*',configuration:{}};
  const body=`<div class="form-grid">${field('Name',input('name',r.name||'','text','required maxlength="120"'))}${field('Type',select('type',[['observability','Observability'],['ingress','Ingress'],['storage','Storage'],['secret-provider','Secret provider'],['service-account','Service account']],r.type))}
    ${field('Scope',select('scope',[['data-plane','Data plane'],['global','Global']],r.scope))}${field('Data plane',select('dataPlaneId',[['*','All data planes'],...(state.dataPlanes||[]).map(plane=>[plane.id,plane.name])],r.dataPlaneId))}</div>
    ${field('Tags (comma separated)',input('tags',(r.tags||[]).join(', ')))}${field('Configuration (JSON, no secrets)',`<textarea name="configuration" rows="8" spellcheck="false">${esc(JSON.stringify(r.configuration||{},null,2))}</textarea>`)}`;
  const saved=await prodDialog(resource?`Edit resource ${resource.name}`:'Configure resource',body,{submit:'Save resource',wide:true,onSubmit:form=>{
    let configuration;try{configuration=JSON.parse(form.elements.configuration.value||'{}')}catch{throw Error('Configuration must be valid JSON')}
    const global=formValue(form,'scope')==='global';
    const payload={name:formValue(form,'name'),type:formValue(form,'type'),scope:formValue(form,'scope'),dataPlaneId:global?'*':formValue(form,'dataPlaneId'),configuration,tags:formValue(form,'tags').split(',').map(x=>x.trim()).filter(Boolean)};
    return resource?prodJson(`/api/resources/${encodeURIComponent(resource.id)}`,payload,'PUT'):prodJson('/api/resources',payload);
  }});
  if(saved){toast('Resource saved');await load()}
}
async function moveDeployment(id){
  let item;try{item=await api(`/api/deployments/${encodeURIComponent(id)}`)}catch(error){toast(error.message,true);return}
  if(item.state==='RUNNING'){toast('Stop the deployment before moving it',true);return}
  const planes=(state.dataPlanes||[]).filter(plane=>(plane.namespaces||[]).length);
  const capabilitiesFor=(plane,namespace)=>(state.capabilities||[]).filter(cap=>cap.dataPlaneId===plane&&cap.namespace===namespace&&cap.type==='integration-runtime');
  const current=item.dataPlaneId||item.machine;
  const body=`<p class="notice">Moves ${esc(item.application)} (${esc(item.environment)}) from ${esc(planeName(current))} / ${esc(item.namespace||'default')}. Start it afterwards to run on the new target.</p>
    <div class="form-grid">${field('Machine',select('dataPlaneId',planes.map(plane=>[plane.id,`${plane.name} · ${plane.status}`]),current))}${field('Namespace',select('namespace',[],''))}${field('Integration Runtime',select('capabilityId',[],''))}</div>`;
  const pending=prodDialog(`Move ${item.application}`,body,{submit:'Move deployment',onSubmit:form=>prodJson(`/api/deployments/${encodeURIComponent(id)}/move`,{dataPlaneId:formValue(form,'dataPlaneId'),namespace:formValue(form,'namespace'),capabilityId:formValue(form,'capabilityId')||null})});
  setTimeout(()=>{const form=[...document.querySelectorAll('dialog.prod-dialog form')].pop();if(!form)return;
    const fillCaps=()=>{form.elements.capabilityId.innerHTML=capabilitiesFor(formValue(form,'dataPlaneId'),formValue(form,'namespace')).map(cap=>`<option value="${esc(cap.id)}">${esc(cap.name)} · ${esc(cap.version)}</option>`).join('')||'<option value="">No Integration Runtime in this namespace</option>'};
    const fillNamespaces=()=>{const plane=planes.find(value=>value.id===formValue(form,'dataPlaneId'));form.elements.namespace.innerHTML=(plane?.namespaces||[]).map(value=>`<option ${value===(item.namespace||'default')?'selected':''}>${esc(value)}</option>`).join('');fillCaps()};
    form.elements.dataPlaneId.addEventListener('change',fillNamespaces);form.elements.namespace.addEventListener('change',fillCaps);fillNamespaces()},0);
  if(await pending){toast('Deployment moved; start it to activate the new target');await load()}
}
const accessPreviousDetails=details;
details=async function(id){await accessPreviousDetails(id);const toolbar=q('#detailsContent .lifecycle-toolbar');if(toolbar&&!toolbar.querySelector('[data-realm-action="move"]'))toolbar.insertAdjacentHTML('beforeend',`<button type="button" data-realm-action="move" data-id="${esc(id)}">Move…</button>`)};
const accessPreviousApplicationActions=applicationActions;
applicationActions=async function(id){await accessPreviousApplicationActions(id);const grid=q('#applicationActionsContent .action-command-grid');if(grid&&!grid.querySelector('[data-realm-action="move"]'))grid.insertAdjacentHTML('beforeend',`<button type="button" data-realm-action="move" data-id="${esc(id)}">Move to another machine</button>`)};

// ------------------------------------------------- alerts in one place
if(typeof PROD_RENDER!=='undefined'){
  const productionAlerts=PROD_RENDER.alerts;
  PROD_RENDER.alerts=async function(){
    const [html,legacy]=await Promise.all([productionAlerts(),api('/api/alerts').catch(()=>null)]);
    if(!legacy)return html;
    const rows=legacy.map(rule=>`<tr><td><b>${esc(rule.name)}</b><small>${esc(rule.type)}${rule.metric?` · ${esc(rule.metric)}`:''}</small></td><td>${status(rule.state||'UNKNOWN')}</td><td>${esc(rule.dataPlaneId?planeName(rule.dataPlaneId):'All data planes')}</td><td>${rule.value==null?'No data':`${esc(rule.value)} / ${esc(rule.threshold)}`}</td><td class="prod-row-actions">${rowButton('Delete','legacy-alert-delete',rule.id,'danger')}</td></tr>`);
    return html+panel('Host & deployment threshold rules','Checked whenever telemetry is read (Telemetry page). They show state here but do not send notifications; use flow alert rules above for notifications and escalation.',prodTable(['Rule','State','Scope','Value','Actions'],rows,'No host or deployment threshold rules.'),`<button type="button" data-realm-action="nav-telemetry">Manage on Telemetry →</button>`);
  };
}

// --------------------------------------------------------- click handling
q('#content').addEventListener('click',async event=>{
  const button=event.target.closest('[data-realm-action]');if(!button)return;
  const {realmAction:name,id}=button.dataset;
  const realm=realmsUi.cache.realms.find(value=>value.id===id);
  switch(name){
    case 'groups':return openRealmGroups(id);
    case 'add':return openRealmForm();
    case 'import':return importDirectoryGroups();
    case 'test':return testRealm(id);
    case 'preview':return previewRealmUser(id);
    case 'edit':return realm&&openRealmForm(realm);
    case 'delete':if(!confirm(`Delete realm ${realm?.name||id}? Its ${realm?.importedGroups||0} imported group mapping(s) are removed and its signed-in users are signed out.`))return;
      try{await api(`/api/realms/${encodeURIComponent(id)}`,{method:'DELETE'});toast('Realm deleted');await load();return renderRealms()}catch(error){return toast(error.message,true)}
    case 'session-revoke':if(!confirm('Sign this user out now?'))return;try{await api(`/api/auth/sessions/${encodeURIComponent(id)}`,{method:'DELETE'});toast('Session revoked');return renderRealms()}catch(error){return toast(error.message,true)}
    case 'mapping-edit':return openMapping((state.principals||[]).find(item=>item.id===id));
    case 'mapping-delete':return confirmDelete('Remove this group mapping? Its members lose this access immediately.',`/api/access/principals/${encodeURIComponent(id)}`,'Group mapping removed');
    case 'legacy-delete':return confirmDelete('Delete this legacy principal record? It grants no access today.',`/api/access/principals/${encodeURIComponent(id)}`,'Principal record deleted');
    case 'team-delete':return confirmDelete(`Delete delivery team ${teamName(id)}? Its access keys are revoked. The team must have no packages or deployments.`,`/api/teams/${encodeURIComponent(id)}`,'Delivery team deleted');
    case 'plane-delete':return confirmDelete(`Remove machine ${planeName(id)} from the Control Plane? Its agent key stops working.`,`/api/data-planes/${encodeURIComponent(id)}`,'Machine removed');
    case 'capability-delete':return confirmDelete('Delete this capability? Deployments cannot be placed on it afterwards.',`/api/capabilities/${encodeURIComponent(id)}`,'Capability deleted');
    case 'resource-edit':return openResourceEditor((state.resources||[]).find(item=>item.id===id));
    case 'resource-delete':return confirmDelete('Delete this platform resource?',`/api/resources/${encodeURIComponent(id)}`,'Resource deleted');
    case 'move':q('#detailsDialog')?.open&&q('#detailsDialog').close();q('#applicationActionsDialog')?.open&&q('#applicationActionsDialog').close();return moveDeployment(id);
    case 'legacy-alert-delete':if(!confirm('Delete this threshold rule?'))return;try{await api(`/api/alerts/${encodeURIComponent(id)}`,{method:'DELETE'});toast('Rule deleted');return prodLoad()}catch(error){return toast(error.message,true)}
    case 'nav-realms':return q('#nav [data-view="realms"]')?.click();
    case 'nav-telemetry':return q('#nav [data-view="observability"]')?.click();
  }
});
// Buttons inside dialogs (details, application actions) are outside #content.
document.addEventListener('click',event=>{const button=event.target.closest('dialog [data-realm-action="move"]');if(button){event.stopPropagation();q('#detailsDialog')?.open&&q('#detailsDialog').close();q('#applicationActionsDialog')?.open&&q('#applicationActionsDialog').close();moveDeployment(button.dataset.id)}});

pageMeta.realms=['GOVERN','Directory realms','Connect Active Directory or LDAP, import groups as delivery-team access, and see who is signed in.'];
pageMeta.access=['GOVERN','Access control','Directory groups mapped to teams and roles. Members see only their teams\u2019 applications.'];
renderAccess=renderAccessMappings;
const previousRealmsRender=render;
render=function(){return state.view==='realms'?renderRealms():previousRealmsRender()};
