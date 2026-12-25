// The single Admin account, team sign-in policy, and what each delivery team may open.
// Server side: administrator/app/admin_account.py and section_access.py. The server enforces
// every level; this file only hides what a team cannot use. Builds on access-realms.js.
const accessAdmin={account:null,sections:[],sandbox:null};
const ACCESS_LEVELS=[['none','No access'],['view','View'],['manage','Manage']];
const ACCESS_PRESETS={apps:{applications:'manage',environments:'view'},view:'view',manage:'manage'};

function accessButton(label,name,kind=''){return `<button type="button" class="${kind}" data-access-admin="${esc(name)}">${esc(label)}</button>`}
async function loadAccessAdmin(){
  if(!isTechnology())return;
  const [account,catalog,sandbox]=await Promise.all([api('/api/auth/admin'),accessAdmin.sections.length?null:api('/api/access/sections'),api('/api/sandbox-access').catch(()=>null)]);
  accessAdmin.account=account;accessAdmin.sandbox=sandbox;if(catalog)accessAdmin.sections=catalog.sections;
}
function teamKeysEnabled(){return accessAdmin.account?.policy?.teamKeysEnabled!==false}

// -------------------------------------------------- Access control page
function adminPanels(){
  const a=accessAdmin.account;if(!a)return '';
  const p=a.policy||{},without=p.teamsWithoutGroups||[];
  const admin=a.configured
    ?`<p class="access-line">${status('ACTIVE')} <b>${esc(a.displayName||a.username)}</b> signs in as <b>${esc(a.username)}</b> and manages the whole platform. Password last changed ${esc(fmt(a.passwordChangedAt))}.</p>`
    :'<p class="access-line">No Admin account yet. Create it once: one person, one username and password, for the whole platform. After that, directory groups give access to delivery teams only.</p>';
  const keys=p.teamKeysEnabled!==false
    ?`<p class="access-line">${status('ALLOWED')} Delivery teams can use access keys (${esc(p.activeTeamKeys||0)} active) as well as directory accounts.</p>${p.ready?'':'<p class="access-line"><small>To turn keys off, first add a directory realm and import a group for at least one delivery team.</small></p>'}`
    :`<p class="access-line">${status('OFF')} Delivery teams sign in with directory accounts only. Existing keys are refused, not deleted. CI/CD uses service accounts.</p>`;
  const gap=without.length&&(p.realms||0)?`<p class="access-line"><small>Teams without a directory group: ${without.map(team=>esc(team.name)).join(', ')}.</small></p>`:'';
  return panel('Admin account','The one user who manages the complete platform',admin,a.configured?accessButton(state.me?.authMethod==='admin'?'Change password':'Reset password','password'):accessButton('Create Admin account','create','primary'))
    +panel('Delivery team sign-in','How delivery teams prove who they are',keys+gap,p.teamKeysEnabled!==false?accessButton('Turn access keys off','keys-off',p.ready?'primary':''):accessButton('Allow access keys again','keys-on'))
    +sandboxPanel();
}
// Sandbox deployments without sign-in (sandbox_access.py). Off until the Admin chooses a machine.
function sandboxPanel(){
  const s=accessAdmin.sandbox;if(!s||!s.machines)return '';
  const named=(items,id)=>esc((items||[]).find(item=>item.id===id)?.name||id||'-');
  const body=s.enabled
    ?`<p class="access-line">${status('ON')} Studio users deploy to <b>${esc(s.name)}</b> without signing in: machine <b>${named(s.machines,s.dataPlaneId)}</b>, namespace <b>${esc(s.namespace)}</b>, team <b>${named(s.teams,s.teamId)}</b>. ${esc(s.applications||0)} of ${esc(s.maxApplications)} applications used.</p>
      <p class="access-line"><small>Allowed from: ${(s.allowedNetworks||[]).length?esc(s.allowedNetworks.join(', ')):'any address'}.</small></p>${s.problem?`<p class="access-line">${status('NEEDS ATTENTION')} ${esc(s.problem)}</p>`:''}`
    :`<p class="access-line">${status('OFF')} Turn this on to let Studio users deploy to one Sandbox space without a directory account or access key.</p>`;
  return panel('Sandbox deployments','Deploy from Studio without sign-in, to one space only',body+'<p class="access-line"><small>Every other environment still needs a credential. Git Actions deploys dev, qa, pre and prod with a service account.</small></p>',
    accessButton(s.enabled?'Change Sandbox':'Set up Sandbox','sandbox',s.enabled?'':'primary')+(s.enabled?accessButton('Turn off','sandbox-off'):''));
}
async function setUpSandbox(){
  const s=accessAdmin.sandbox||{},machines=(s.machines||[]).map(item=>[item.id,`${item.name} · ${item.status||'UNKNOWN'}`]);
  const other=(s.machines||[]).find(item=>item.id!=='localhost');
  const body=`<p class="notice">Anyone who can reach this Control Plane from an allowed network can run an application in this space. Use a machine that holds no dev, qa, pre or prod workloads.</p>
    <div class="form-grid">${field('Name',input('name',s.name||'Sandbox','text','required maxlength="80"'))}${field('Machine',select('dataPlaneId',machines,s.dataPlaneId||other?.id||'localhost'))}
    ${field('Namespace',input('namespace',s.namespace||'sandbox','text','required maxlength="63" spellcheck="false"'),'Created with a runtime when it does not exist.')}${field('Team that owns the applications',select('teamId',(s.teams||[]).map(item=>[item.id,item.name]),s.teamId||'technology-team'))}
    ${field('Instances per application, at most',input('maxInstances',s.maxInstances||2,'number','min="1" max="20" required'))}${field('Applications, at most',input('maxApplications',s.maxApplications||50,'number','min="1" max="500" required'))}</div>
    ${field('Allowed networks',input('allowedNetworks',(s.allowedNetworks||[]).join(', '),'text','spellcheck="false"'),'Addresses or CIDR ranges. Private networks by default. Empty allows any address.')}
    <label class="desk-check prod-check"><input type="checkbox" name="acceptSharedMachine" ${s.acceptSharedMachine?'checked':''}> If the machine is this Control Plane's own machine: I accept that Sandbox code runs as the Control Plane user and can read its data</label>`;
  const saved=await prodDialog(s.enabled?'Change Sandbox deployments':'Set up Sandbox deployments',body,{submit:s.enabled?'Save':'Turn on',wide:true,onSubmit:form=>prodJson('/api/sandbox-access',{
    enabled:true,name:formValue(form,'name'),dataPlaneId:formValue(form,'dataPlaneId'),namespace:formValue(form,'namespace'),teamId:formValue(form,'teamId'),
    maxInstances:formNumber(form,'maxInstances'),maxApplications:formNumber(form,'maxApplications'),
    allowedNetworks:formValue(form,'allowedNetworks').split(',').map(x=>x.trim()).filter(Boolean),acceptSharedMachine:form.elements.acceptSharedMachine.checked},'PUT')});
  if(saved){toast('Sandbox deployments are on');await load()}
}
async function turnSandboxOff(){
  const s=accessAdmin.sandbox||{};
  if(!confirm('Turn Sandbox deployments off? Studio users can no longer deploy without signing in. Applications already running in the Sandbox keep running.'))return;
  const keep=Object.fromEntries(['name','dataPlaneId','namespace','teamId','maxInstances','maxApplications','allowedNetworks','acceptSharedMachine'].map(key=>[key,s[key]]));
  try{await prodJson('/api/sandbox-access',{...keep,enabled:false},'PUT');toast('Sandbox deployments are off');await load()}
  catch(error){toast(error.message,true)}
}
const accessAdminPreviousRender=renderAccess;
renderAccess=function(){
  accessAdminPreviousRender();
  const show=()=>{const target=q('#content');if(state.view!=='access'||!target||target.querySelector?.('[data-access-admin]'))return;target.insertAdjacentHTML('afterbegin',adminPanels())};
  show();
  return loadAccessAdmin().then(()=>{if(state.view!=='access')return;accessAdminPreviousRender();show()}).catch(error=>toast(error.message,true));
};
async function createAdminAccount(){
  const body=`<p class="notice">Only one Admin can exist. Members of directory groups mapped to the Technology Team stop being platform owners when you create it.</p>
    <div class="form-grid">${field('Username',input('username','admin','text','required minlength="3" maxlength="64" autocomplete="username" spellcheck="false"'))}${field('Display name',input('displayName','','text','maxlength="120" placeholder="Platform Admin"'))}</div>
    ${field('Password',input('password','','password','required minlength="12" maxlength="256" autocomplete="new-password"'),'At least 12 characters')}
    ${field('Repeat password',input('repeat','','password','required minlength="12" maxlength="256" autocomplete="new-password"'))}`;
  const saved=await prodDialog('Create Admin account',body,{submit:'Create Admin',onSubmit:form=>{
    if(form.elements.password.value!==form.elements.repeat.value)throw Error('The two passwords are different');
    return prodJson('/api/auth/admin',{username:formValue(form,'username'),displayName:formValue(form,'displayName'),password:form.elements.password.value});
  }});
  if(saved){toast('Admin account created. Sign out, then sign in as the Admin.');await load()}
}
async function changeAdminPassword(){
  const own=state.me?.authMethod==='admin';
  const body=`${own?field('Current password',input('current','','password','required autocomplete="current-password"')):'<p class="notice">You are signed in with the owner key, so the current password is not needed. The Admin is signed out everywhere.</p>'}
    ${field('New password',input('password','','password','required minlength="12" maxlength="256" autocomplete="new-password"'),'At least 12 characters')}
    ${field('Repeat new password',input('repeat','','password','required minlength="12" maxlength="256" autocomplete="new-password"'))}`;
  const saved=await prodDialog(own?'Change Admin password':'Reset Admin password',body,{submit:'Save password',onSubmit:form=>{
    if(form.elements.password.value!==form.elements.repeat.value)throw Error('The two passwords are different');
    return prodJson('/api/auth/admin/password',{currentPassword:own?form.elements.current.value:'',newPassword:form.elements.password.value},'PUT');
  }});
  if(saved){toast('Admin password saved');await load()}
}
async function setTeamKeys(enabled){
  const without=accessAdmin.account?.policy?.teamsWithoutGroups||[];
  if(!enabled&&!confirm(`Turn delivery-team access keys off? Every team key stops working now, including keys in scripts and pipelines.${without.length?` These teams have no directory group and lose access: ${without.map(team=>team.name).join(', ')}.`:''}`))return;
  try{await prodJson('/api/auth/policy',{teamKeysEnabled:enabled},'PUT');toast(enabled?'Access keys are allowed again':'Delivery teams now sign in with directory accounts only');await load()}
  catch(error){toast(error.message,true)}
}
q('#content')?.addEventListener('click',event=>{
  const name=event.target.closest?.('[data-access-admin]')?.dataset.accessAdmin;
  if(name==='create')return createAdminAccount();
  if(name==='password')return changeAdminPassword();
  if(name==='keys-off')return setTeamKeys(false);
  if(name==='keys-on')return setTeamKeys(true);
  if(name==='sandbox')return setUpSandbox();
  if(name==='sandbox-off')return turnSandboxOff();
});

// ----------------------------------------------- areas in the team form
function sectionRows(levels={}){
  return accessAdmin.sections.map(section=>{const value=levels[section.id]||'manage';
    return `<fieldset class="access-row"><legend class="sr-only">${esc(section.name)}</legend><span class="access-name"><b>${esc(section.name)}</b><small>${esc(section.description)}</small></span><span class="access-levels">${ACCESS_LEVELS.map(([level,label])=>`<label><input type="radio" name="section-${esc(section.id)}" value="${level}" ${level===value?'checked':''}> ${label}</label>`).join('')}</span></fieldset>`}).join('');
}
function presetLevels(name){const preset=ACCESS_PRESETS[name];return Object.fromEntries(accessAdmin.sections.map(section=>[section.id,typeof preset==='string'?preset:preset[section.id]||'none']))}
function chosenSections(){
  const chosen=[...document.querySelectorAll('#teamSections input:checked')].map(control=>[control.name.replace('section-',''),control.value]);
  return chosen.length?Object.fromEntries(chosen):undefined;
}
const accessAdminPreviousOpenTeam=openTeam;
openTeam=function(team){
  accessAdminPreviousOpenTeam(team);
  const target=q('#teamSections');if(target)target.innerHTML='<div class="empty">Loading…</div>';
  return loadAccessAdmin().then(()=>{
    if(target)target.innerHTML=sectionRows(team?.sections||{});
    const box=q('#teamGenerateKey');if(!box||team)return;
    const allowed=teamKeysEnabled();box.checked=allowed&&box.checked;
    box.closest('label').hidden=!allowed;q('#teamKeyRole').closest('label').hidden=!allowed;
  }).catch(error=>{if(target)target.innerHTML=`<div class="empty">${esc(error.message)}</div>`});
};
document.addEventListener('click',event=>{const preset=event.target.closest?.('[data-access-preset]')?.dataset.accessPreset;if(preset)q('#teamSections').innerHTML=sectionRows(presetLevels(preset))});

// ------------------------------------------- what a delivery user sees
function accessLevel(view){return state.session?.teamKind==='delivery'?state.session.sections?.[view]||'none':'manage'}
function accessSummary(team){
  const levels=team.sections||{},names=Object.fromEntries(accessAdmin.sections.map(section=>[section.id,section.name]));
  const limited=Object.entries(levels).filter(([,level])=>level!=='manage');
  return limited.length?limited.map(([id,level])=>`${names[id]||id}: ${level==='none'?'no access':'view'}`).join(' · '):'Every team area: manage';
}
const accessAdminPreviousRenderTeams=renderTeams;
renderTeams=function(){
  const result=accessAdminPreviousRenderTeams();
  if(!isTechnology())return result;
  const paint=()=>document.querySelectorAll('#content [data-fleet-team-edit]').forEach(button=>{
    const team=(state.teams||[]).find(item=>item.id===button.dataset.fleetTeamEdit),card=button.closest('.card');
    button.textContent='Edit access & machines';
    if(team&&card&&!card.querySelector('.access-summary'))button.parentElement.insertAdjacentHTML('beforebegin',`<p class="access-summary"><small>${esc(accessSummary(team))}</small></p>`);
    const key=button.parentElement.querySelector('[data-fleet-team-key]');if(key)key.hidden=!teamKeysEnabled();
  });
  if(accessAdmin.account)paint();
  loadAccessAdmin().then(()=>{if(state.view==='teams')paint()}).catch(()=>{});
  return result;
};
