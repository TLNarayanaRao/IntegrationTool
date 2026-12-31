// Security & access console: security posture, scoped service accounts (CI/CD
// tokens), credential activity and failed sign-in lockouts, secret versions and
// rotation, team quotas, governance settings and configuration export/import.
// API: /api/governance/*. Every value from the API is rendered through esc();
// actions use data-gov attributes and one delegated click handler (no inline
// script). Dialogs reuse prodDialog() and the form helpers from production.js
// (native <dialog>, viewport-sized, scrollable body, actions always visible),
// so this file must load after production.js.
const gov={tab:'posture',serial:0,cache:{}};
const GOV_TABS=[['posture','Security posture',true],['accounts','Service accounts',true],['credentials','Credentials & lockouts',true],
  ['secrets','Secrets',false],['quotas','Team quotas',false],['configuration','Settings & transfer',true]];
const GOV_SCOPES=[['read','read — view everything the team can see'],['deploy','deploy — packages, deployments, configuration, rollouts'],
  ['operate','operate — start, stop, restart, runtime operations'],['secrets','secrets — set, rotate and roll back secrets'],
  ['approve','approve — approve or reject promotions'],['admin','admin — everything (Technology Team only)']];
function govTech(){return state.session?.teamId==='technology-team'}
function govCanManage(){return govTech()||(state.session?.roles||[]).includes('Application Manager')}
function govTabs(){return GOV_TABS.filter(([, ,tech])=>!tech||govTech())}
function govButton(label,action,id='',kind='',extra=''){return `<button type="button" class="${esc(kind)}" data-gov="${esc(action)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`}
function govTable(headers,rows,empty){return rows.length?`<div class="prod-table-wrap"><table class="prod-table gov-table"><thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${esc(empty)}</div>`}
function govDays(value){return value==null?'—':`${Math.round(Number(value))} d`}
function govLimit(value){return value==null?'unlimited':esc(value)}
function govTeamName(id){return (state.teams||[]).find(x=>x.id===id)?.name||id||'—'}
function govLevel(level){return `<span class="gov-level ${esc(level)}">${esc(String(level).toUpperCase())}</span>`}
// "test: deploy, operate" per line -> {test:['deploy','operate']}
function govParseEnvironmentScopes(text){const output={};for(const raw of String(text||'').split(/\r?\n/)){const line=raw.trim();if(!line)continue;const index=line.indexOf(':');if(index<1)throw Error(`Write each line as "environment: scope, scope" (got "${line}")`);output[line.slice(0,index).trim()]=line.slice(index+1).split(',').map(x=>x.trim()).filter(Boolean)}return output}
function govFormatEnvironmentScopes(value){return Object.entries(value||{}).map(([env,scopes])=>`${env}: ${scopes.join(', ')}`).join('\n')}
function govEnvironments(){const values=new Set();for(const item of state.applications||[])for(const env of item.environments||[])values.add(env);for(const item of state.deployments||[])if(item.environment)values.add(item.environment);return [...values].sort()}
function govScopeSummary(a){const envs=Object.entries(a.environmentScopes||{});return `${(a.scopes||[]).length?esc(a.scopes.join(', ')):'<em>read</em>'}${envs.length?`<small>${envs.map(([env,s])=>`${esc(env)}: ${esc(s.join(', ')||'read only')}`).join(' · ')}<br>other environments: read only</small>`:''}`}

// ------------------------------------------------------------------- render
function renderGovernance(){
  if(!govTabs().some(([id])=>id===gov.tab))gov.tab=govTabs()[0][0];
  setStats([]);noAction();
  q('#content').innerHTML=`<div class="prod-tabs gov-tabs" role="tablist" aria-label="Security and access">${govTabs().map(([id,label])=>`<button type="button" role="tab" aria-selected="${id===gov.tab}" class="${id===gov.tab?'active':''}" data-gov="tab" data-id="${esc(id)}">${esc(label)}</button>`).join('')}</div><div id="govPanel"><div class="empty">Loading…</div></div>`;
  govLoad();
}
async function govLoad(){
  const serial=++gov.serial,tab=gov.tab;
  try{let stats=null;const html=await GOV_RENDER[tab].call({setStats:values=>{stats=values}});if(serial===gov.serial&&state.view==='governance'&&q('#govPanel')){if(stats)setStats(stats);q('#govPanel').innerHTML=html}}
  catch(error){if(serial===gov.serial&&q('#govPanel'))q('#govPanel').innerHTML=`<p class="notice failure">${esc(error.message)}</p>`}
}
async function govAfter(message){toast(message);await govLoad()}

const GOV_RENDER={
  async posture(){
    const p=await api('/api/governance/posture');
    (this.setStats||setStats)([metric(p.summary.critical,'CRITICAL','Fix these first'),metric(p.summary.warning,'WARNINGS','Risky settings or stale credentials'),metric(p.summary.ok,'PASSED','Checks without findings'),metric(fmt(p.checkedAt),'CHECKED')]);
    const rows=p.checks.map(c=>`<tr><td>${govLevel(c.status)}</td><td><b>${esc(c.title)}</b><small>${esc(c.detail)}</small></td><td>${esc(c.remediation||'—')}</td></tr>`);
    return panel('Security posture','Admin key, encryption key, sign-in protection, agent keys, credential expiry and use, secret rotation and audit-ledger integrity',govTable(['Status','Check','What to do'],rows,'No checks.'),govButton('Check again','refresh'));
  },

  async accounts(){
    const values=await api('/api/governance/service-accounts');gov.cache.accounts=values;
    const active=values.filter(a=>a.status==='ACTIVE');
    (this.setStats||setStats)([metric(active.length,'ACTIVE ACCOUNTS'),metric(values.filter(a=>a.status==='EXPIRED').length,'EXPIRED'),metric(active.filter(a=>!a.lastUsedAt).length,'NEVER USED'),metric(values.filter(a=>a.status==='REVOKED').length,'REVOKED')]);
    const rows=values.map(a=>`<tr><td><b>${esc(a.name)}</b><small>${a.username?`username ${esc(a.username)} · `:''}${esc(a.description||'')}${a.description?' · ':''}${esc(a.tokenHint||'')}</small></td><td>${esc(govTeamName(a.teamId))}</td><td>${govScopeSummary(a)}${(a.allowedNetworks||[]).length?`<small>from ${esc(a.allowedNetworks.join(', '))}</small>`:''}</td><td>${status(a.status)}</td><td>${fmt(a.expiresAt)}</td><td>${a.lastUsedAt?fmt(a.lastUsedAt):'never'}<small>${esc(a.lastUsedFrom||'')}</small></td><td class="prod-row-actions">${a.status==='ACTIVE'?govButton('Edit','account-edit',a.id)+govButton('New token','account-rotate',a.id)+govButton('Revoke','account-revoke',a.id,'danger'):govButton('Delete','account-delete',a.id,'danger')}</td></tr>`);
    return panel('Service accounts','API credentials for CI/CD pipelines, monitoring and scripts. Each token has scopes, optional per-environment scopes, an expiry and an optional network allow-list. Sign in with the username and token (HTTP Basic), or send the token in the X-Control-Plane-Key header.',
      govTable(['Account','Team','Scopes','Status','Expires','Last used','Actions'],rows,'No service accounts. Create one instead of sharing the admin key with automation.'),govButton('New service account','account-new','','primary'));
  },

  async credentials(){
    const data=await api('/api/governance/credentials');gov.cache.credentials=data;
    const creds=data.credentials,locked=data.lockouts.filter(x=>x.locked);
    (this.setStats||setStats)([metric(creds.filter(c=>c.status==='ACTIVE').length,'ACTIVE CREDENTIALS'),metric(creds.filter(c=>c.lastSeenAt&&c.idleDays!=null&&c.idleDays<1).length,'USED TODAY'),metric(creds.filter(c=>c.stale).length,'IDLE',`${data.settings.unusedCredentialDays}+ days unused`),metric(locked.length,'LOCKED ADDRESSES')]);
    const kinds={'admin-key':'Admin key','team-token':'Team token','service-account':'Service account','agent':'Agent key','local-owner':'Local owner'};
    const rows=creds.map(c=>`<tr><td><b>${esc(c.name||c.credentialId)}</b><small>${esc(kinds[c.kind]||c.kind)}${(c.roles||[]).length?` · ${esc(c.roles.join(', '))}`:''}</small></td><td>${esc(govTeamName(c.teamId))}</td><td>${status(c.status)}${c.stale?'<em class="prod-tag danger">idle</em>':''}</td><td>${c.lastSeenAt?fmt(c.lastSeenAt):'not seen'}<small>${esc(c.lastAddress||'')}${(c.addresses||[]).length>1?` (+${c.addresses.length-1} more)`:''}</small></td><td>${esc(c.requests??0)}${c.denied?`<small>${esc(c.denied)} refused</small>`:''}</td><td>${c.expiresAt?fmt(c.expiresAt):'—'}</td><td class="prod-row-actions">${c.revocable?govButton('Revoke','credential-revoke',c.credentialId,'danger'):''}</td></tr>`);
    const lockRows=data.lockouts.map(x=>`<tr><td><b>${esc(x.address)}</b></td><td>${x.locked?'<em class="prod-tag danger">locked</em>':'counting'}</td><td>${esc(x.failedCredentials)} / ${esc(x.limit)}</td><td>${x.locked?`${esc(x.retryAfterSeconds)} s`:'—'}</td><td>${esc(x.lastFailureSecondsAgo)} s ago</td><td class="prod-row-actions">${govButton('Release','lockout-release',x.address)}</td></tr>`);
    return panel('Credential activity','Every credential with its last use, client address and request count since tracking began. Activity is saved every 30 seconds.',govTable(['Credential','Team','Status','Last seen','Requests','Expires','Actions'],rows,'No credentials.'),govButton('Refresh','refresh'))
      +panel('Failed sign-ins',`An address that presents ${data.throttle.limit||'∞'} different wrong credentials within ${data.throttle.windowSeconds} s is refused (HTTP 429) until the window passes.`,govTable(['Address','State','Wrong credentials','Retry after','Last failure','Actions'],lockRows,'No failed sign-ins in the current window.'));
  },

  async secrets(){
    const data=await api('/api/governance/secrets');gov.cache.secrets=data;
    const groups=data.secrets;
    (this.setStats||setStats)([metric(groups.length,'SECRET NAMES'),metric(groups.reduce((n,g)=>n+g.deploymentCount,0),'DEPLOYMENT VALUES'),metric(groups.reduce((n,g)=>n+g.missing,0),'MISSING'),metric(groups.reduce((n,g)=>n+g.rotationDue,0),'ROTATION DUE',data.policy.secretRotationDays?`older than ${data.policy.secretRotationDays} days`:'rotation policy off')]);
    const rows=groups.map(g=>`<tr><td><b>${esc(g.key)}</b><small>${esc(g.environments.join(', '))}</small></td><td>${esc(g.deploymentCount)}</td><td>${esc(g.distinctValues)}${g.distinctValues>1?'<small>values differ</small>':''}</td><td>${g.missing?`<em class="prod-tag danger">${esc(g.missing)} missing</em>`:'—'}</td><td>${g.rotationDue?`<em class="prod-tag danger">${esc(g.rotationDue)}</em>`:'—'}</td><td class="prod-row-actions">${govButton('Used by','secret-view',g.key)}${govCanManage()?govButton('Rotate','secret-rotate',g.key,'primary'):''}</td></tr>`);
    return panel('Secrets','Secret names per deployment. Values are never shown: matching fingerprints mean equal values. Every change is kept as an encrypted version that can be rolled back.',
      govTable(['Secret','Deployments','Distinct values','Missing','Rotation due','Actions'],rows,'No deployment secrets yet.'),govButton('Refresh','refresh'));
  },

  async quotas(){
    const values=await api('/api/governance/quotas');gov.cache.quotas=values;
    const bar=(rawUsed,rawLimit)=>{const used=Number(rawUsed)||0,limit=rawLimit==null?null:Number(rawLimit)||0;return limit==null?`${esc(used)}<small>no limit</small>`:`${esc(used)} / ${esc(limit)}<span class="gov-meter" role="img" aria-label="${esc(used)} of ${esc(limit)}"><i style="--value:${Math.min(100,limit?used*100/limit:100)}%"></i></span>`};
    const rows=values.map(t=>`<tr><td><b>${esc(t.name||t.teamId)}</b><small>${esc(t.kind||'')}</small></td><td>${bar(t.usage.deployments,t.limits.maxDeployments)}</td><td>${bar(t.usage.instances,t.limits.maxInstances)}</td><td>${bar(t.usage.packages,t.limits.maxPackages)}</td><td class="prod-row-actions">${govTech()?govButton('Edit limits','quota-edit',t.teamId):''}</td></tr>`);
    return panel('Team quotas','Maximum active deployments, configured worker instances and stored packages per team. Deploy, scale, restore and upload requests over a limit are refused.',govTable(['Team','Active deployments','Worker instances','Packages','Actions'],rows,'No teams.'));
  },

  async configuration(){
    const s=await api('/api/governance/settings');gov.cache.settings=s;
    const rows=[['Default service-account lifetime',`${s.serviceAccountDefaultDays} days`],['Maximum service-account lifetime',`${s.serviceAccountMaxDays} days`],['Credential counts as idle after',`${s.unusedCredentialDays} days`],
      ['Secret rotation due after',s.secretRotationDays?`${s.secretRotationDays} days`:'never (off)'],['Secret versions kept per value',String(s.secretVersionsKept)]].map(([k,v])=>`<tr><td>${esc(k)}</td><td><b>${esc(v)}</b></td></tr>`);
    return panel('Governance settings','Lifetimes, idle threshold and secret rotation policy',govTable(['Setting','Value'],rows,''),govButton('Edit settings','settings-edit','','primary'))
      +panel('Configuration export and import','Move teams, access principals, resources, quotas, governance settings and the audit-ledger policy between Control Planes. Secret values, token hashes, agent keys and encryption keys are never exported; resource fields that look like credentials are removed.',
        `<p class="notice">Import shows a plan first. Data planes and service accounts are listed for reference only: register machines and issue new credentials on the target.</p><div class="gov-actions">${govButton('Export configuration','config-export')}<label class="gov-file">Import configuration<input type="file" accept=".json,application/json" data-gov-import aria-label="Choose a configuration export to import"></label></div>`);
  },
};

// ------------------------------------------------------------------ actions
function govTokenDialog(title,result){
  const body=`<p class="notice success">Copy the token now. The Control Plane shows it once and stores only its hash.</p>${field('Token',`<input name="token" readonly value="${esc(result.token)}" autocomplete="off" spellcheck="false" class="gov-token">`)}<p>${govButton('Copy token','copy-token')}</p>${result.account.username?field('Username',`<input readonly value="${esc(result.account.username)}" autocomplete="off" spellcheck="false">`,'For Git Actions: store it as MINA_DEPLOY_USERNAME, and the token as MINA_DEPLOY_PASSWORD, in the GitHub Environment.'):''}<p class="notice">Sign in with this username and the token as the password (HTTP Basic), or send the token as the <code>X-Control-Plane-Key</code> header. It expires ${esc(fmt(result.account.expiresAt))}.</p>`;
  return prodDialog(title,body,{wide:true});
}
function govAccountForm(a={}){
  const teams=(state.teams||[]).filter(t=>t.status==='ACTIVE').map(t=>[t.id,t.name]);
  const envs=govEnvironments();
  return (a.id?'':field('Team',select('teamId',teams,a.teamId||'technology-team'),'Delivery-team accounts can only reach that team\'s assets.'))
    +field('Name',`<input name="name" required maxlength="120" value="${esc(a.name||'')}">`)
    +(a.id?'':field('Username','<input name="username" maxlength="64" pattern="[A-Za-z0-9][A-Za-z0-9._\\-]*" autocomplete="off" spellcheck="false" placeholder="made from the name">','Optional. Used with the token as the password, for example by Git Actions.'))
    +field('Description',`<input name="description" maxlength="1000" value="${esc(a.description||'')}">`)
    +`<fieldset class="gov-fieldset"><legend>Scopes in every environment</legend>${checklist('scopes',GOV_SCOPES,a.scopes||['read'])}</fieldset>`
    +field('Environment-specific scopes',`<textarea name="environmentScopes" rows="4" placeholder="test: deploy, operate&#10;production:">${esc(govFormatEnvironmentScopes(a.environmentScopes))}</textarea>`,
      `Optional. One line per environment, for example "test: deploy, operate". When any line is present, environment changes are allowed only where listed; other environments are read only. Known environments: ${envs.join(', ')||'none yet'}.`)
    +field('Allowed networks',`<input name="allowedNetworks" placeholder="10.20.0.0/16, 192.0.2.10" value="${esc((a.allowedNetworks||[]).join(', '))}">`,'Optional. Addresses or CIDR ranges the token may be used from (peer address of the request).')
    +(a.id?'':field('Expires in (days)',`<input name="expiresInDays" type="number" min="1" max="3650" value="${esc(gov.cache.settings?.serviceAccountDefaultDays||90)}">`));
}
function govAccountPayload(form,create){
  const payload={name:formValue(form,'name'),description:formValue(form,'description'),scopes:formList(form,'scopes'),
    environmentScopes:govParseEnvironmentScopes(form.elements.environmentScopes.value),
    allowedNetworks:formValue(form,'allowedNetworks').split(',').map(x=>x.trim()).filter(Boolean)};
  if(create){payload.teamId=formValue(form,'teamId');payload.username=formValue(form,'username');const days=formNumber(form,'expiresInDays');if(days)payload.expiresInDays=days}
  return payload;
}
function govSecretRows(key){return (gov.cache.secrets?.secrets||[]).find(g=>g.key===key)?.deployments||[]}

const GOV_ACTIONS={
  async tab(id){gov.tab=id;renderGovernance()},
  async refresh(){await govLoad()},
  async 'copy-token'(_id,button){const input=button.closest('form')?.querySelector('.gov-token');if(!input)return;input.select();try{await navigator.clipboard.writeText(input.value);toast('Token copied')}catch{document.execCommand('copy');toast('Token copied')}},

  async 'account-new'(){
    try{gov.cache.settings=gov.cache.settings||await api('/api/governance/settings')}catch{}
    const result=await prodDialog('New service account',govAccountForm(),{submit:'Create',wide:true,onSubmit:form=>prodJson('/api/governance/service-accounts',govAccountPayload(form,true))});
    if(result){await govTokenDialog('Service account token',result);await govAfter('Service account created')}
  },
  async 'account-edit'(id){
    const a=(gov.cache.accounts||[]).find(x=>x.id===id);if(!a)return;
    const result=await prodDialog(`Edit ${a.name}`,govAccountForm(a),{submit:'Save',wide:true,onSubmit:form=>prodJson(`/api/governance/service-accounts/${encodeURIComponent(id)}`,govAccountPayload(form,false),'PUT')});
    if(result)await govAfter('Service account updated');
  },
  async 'account-rotate'(id){
    const result=await prodDialog('Issue a new token',`<p>The current token stops working immediately.</p>${field('Expires in (days)','<input name="expiresInDays" type="number" min="1" max="3650" placeholder="default">')}`,
      {submit:'Issue new token',onSubmit:form=>prodJson(`/api/governance/service-accounts/${encodeURIComponent(id)}/rotate`,formNumber(form,'expiresInDays')?{expiresInDays:formNumber(form,'expiresInDays')}:{})});
    if(result){await govTokenDialog('New service account token',result);await govAfter('Token replaced')}
  },
  async 'account-revoke'(id){if(!confirm('Revoke this service account? Its token stops working immediately.'))return;await api(`/api/governance/service-accounts/${encodeURIComponent(id)}/revoke`,{method:'POST'});await govAfter('Service account revoked')},
  async 'account-delete'(id){if(!confirm('Delete this revoked service account record?'))return;await api(`/api/governance/service-accounts/${encodeURIComponent(id)}`,{method:'DELETE'});await govAfter('Service account deleted')},

  async 'credential-revoke'(id){if(!confirm('Revoke this credential? Clients using it are refused immediately.'))return;await prodJson('/api/governance/credentials/revoke',{credentialId:id});await govAfter('Credential revoked')},
  async 'lockout-release'(address){await api('/api/governance/lockouts'+prodQuery({address}),{method:'DELETE'});await govAfter(`Released ${address}`)},

  async 'secret-view'(key){
    const rows=govSecretRows(key).map(r=>`<tr><td><b>${esc(r.application)}</b><small>${esc(r.environment)} · ${esc(r.dataPlaneId)} · ${esc(govTeamName(r.teamId))}</small></td><td>${status(r.state)}${r.configurationPending?'<em class="prod-tag">restart pending</em>':''}</td><td>${r.configured?`v${esc(r.version)}`:'<em class="prod-tag danger">missing</em>'}</td><td><code>${esc(r.fingerprint||'—')}</code></td><td>${govDays(r.ageDays)}${r.rotationDue?'<em class="prod-tag danger">due</em>':''}<small>${esc(r.lastChangedBy||'')}</small></td><td class="prod-row-actions">${r.versions?govButton('History','secret-history',`${r.deploymentId}/${key}`):''}</td></tr>`);
    await prodDialog(`Used by: ${key}`,govTable(['Deployment','State','Version','Fingerprint','Age','Actions'],rows,'No deployments.'),{wide:true});
  },
  async 'secret-history'(id){
    const index=id.indexOf('/'),deploymentId=id.slice(0,index),key=id.slice(index+1);
    const data=await api(`/api/governance/secrets/${encodeURIComponent(deploymentId)}/${encodeURIComponent(key)}/versions`);
    const rows=data.versions.map(v=>`<tr><td><b>v${esc(v.version)}</b>${v.current?' <em class="prod-tag">current</em>':''}</td><td><code>${esc(v.fingerprint)}</code></td><td>${v.setAt?fmt(v.setAt):'before history'}<small>${esc(v.setBy||'')}</small></td><td>${esc(v.source)}</td><td class="prod-row-actions">${!v.current&&govCanManage()?govButton('Roll back','secret-rollback',`${deploymentId}/${key}/${v.version}`,'danger'):''}</td></tr>`);
    await prodDialog(`${key} versions`,govTable(['Version','Fingerprint','Set','Source','Actions'],rows,'No versions kept.'),{wide:true});
  },
  async 'secret-rollback'(id){
    const parts=id.split('/'),version=Number(parts.pop()),deploymentId=parts.shift(),key=parts.join('/');
    const result=await prodDialog(`Roll back ${key} to v${version}`,`${checkbox('restart','Restart the deployment now if it is running',true)}${field('Reason','<input name="reason" maxlength="500">')}`,
      {submit:'Roll back',onSubmit:form=>prodJson(`/api/governance/secrets/${encodeURIComponent(deploymentId)}/${encodeURIComponent(key)}/rollback`,{version,restart:formChecked(form,'restart'),reason:formValue(form,'reason')})});
    if(result){document.querySelectorAll('dialog.prod-dialog[open]').forEach(d=>d.close());await govAfter(`Rolled back to v${version}${result.restarted?' and restarted':''}`)}
  },
  async 'secret-rotate'(key){
    const rows=govSecretRows(key);
    const options=rows.map(r=>[r.deploymentId,`${r.application} · ${r.environment} · ${r.state}${r.configured?` · v${r.version}`:' · missing'}`]);
    const body=`<p class="notice">The new value replaces ${esc(key)} in every selected deployment. The previous values stay available as versions for rollback.</p>${field('New value',`<input name="value" type="password" required autocomplete="new-password" spellcheck="false">`)}<fieldset class="gov-fieldset"><legend>Deployments</legend>${checklist('deploymentIds',options,rows.map(r=>r.deploymentId))}</fieldset>${checkbox('restart','Restart running deployments so they use the new value',true)}${field('Reason','<input name="reason" maxlength="500" placeholder="Quarterly rotation">')}`;
    const result=await prodDialog(`Rotate ${key}`,body,{submit:'Rotate',wide:true,onSubmit:form=>{const ids=formList(form,'deploymentIds');if(!ids.length)throw Error('Select at least one deployment');return prodJson('/api/governance/secrets/rotate',{key,value:form.elements.value.value,deploymentIds:ids,restart:formChecked(form,'restart'),reason:formValue(form,'reason')})}});
    if(result){const failed=result.results.filter(r=>!r.updated);if(failed.length)await prodDialog('Rotation results',govTable(['Deployment','Result'],result.results.map(r=>`<tr><td>${esc(r.deploymentId)}</td><td>${r.updated?`updated${r.restarted?', restarted':''}`:esc(r.error||'failed')}</td></tr>`),''),{wide:true});await govAfter(`${result.results.length-failed.length} deployment(s) updated`)}
  },

  async 'quota-edit'(teamId){
    const t=(gov.cache.quotas||[]).find(x=>x.teamId===teamId);if(!t)return;const n=(name,label,value,used)=>field(label,`<input name="${name}" type="number" min="0" value="${esc(value??'')}" placeholder="unlimited">`,`In use: ${used}`);
    const result=await prodDialog(`Quotas for ${t.name||teamId}`,n('maxDeployments','Maximum active deployments',t.limits.maxDeployments,t.usage.deployments)+n('maxInstances','Maximum worker instances',t.limits.maxInstances,t.usage.instances)+n('maxPackages','Maximum stored packages',t.limits.maxPackages,t.usage.packages)+'<p class="notice">Leave a field empty for no limit. Lowering a limit below current use blocks only new growth.</p>',
      {submit:'Save',onSubmit:form=>prodJson(`/api/governance/quotas/${encodeURIComponent(teamId)}`,{maxDeployments:formNumber(form,'maxDeployments'),maxInstances:formNumber(form,'maxInstances'),maxPackages:formNumber(form,'maxPackages')},'PUT')});
    if(result)await govAfter('Quotas saved');
  },

  async 'settings-edit'(){
    const s=gov.cache.settings||await api('/api/governance/settings');const n=(name,label,min,max,help)=>field(label,`<input name="${name}" type="number" min="${min}" max="${max}" required value="${esc(s[name])}">`,help);
    const result=await prodDialog('Governance settings',n('serviceAccountDefaultDays','Default service-account lifetime (days)',1,3650,'')+n('serviceAccountMaxDays','Maximum service-account lifetime (days)',1,3650,'')+n('unusedCredentialDays','Credential is idle after (days)',1,3650,'')+n('secretRotationDays','Secret rotation due after (days)',0,3650,'0 turns the rotation policy off.')+n('secretVersionsKept','Secret versions kept per value',1,100,''),
      {submit:'Save',onSubmit:form=>prodJson('/api/governance/settings',Object.fromEntries(['serviceAccountDefaultDays','serviceAccountMaxDays','unusedCredentialDays','secretRotationDays','secretVersionsKept'].map(k=>[k,formNumber(form,k)])),'PUT')});
    if(result)await govAfter('Settings saved');
  },
  async 'config-export'(){await prodDownload('/api/governance/config/export','mina-control-plane-config.json');toast('Configuration exported')},
};

async function govImport(file){
  if(!file)return;if(file.size>5*1024*1024){toast('The file is larger than 5 MB',true);return}
  let document_;try{document_=JSON.parse(await file.text())}catch{toast('The file is not valid JSON',true);return}
  const plan=await prodJson('/api/governance/config/import',{document:document_,dryRun:true});
  const rows=Object.entries(plan.plan).flatMap(([section,items])=>items.map(i=>`<tr><td>${esc(section)}</td><td>${esc(i.id)}</td><td>${status(i.action.toUpperCase())}</td><td>${esc(i.reason||'')}</td></tr>`));
  const body=`<p class="notice">${esc(plan.totals.create)} to create · ${esc(plan.totals.update)} to update · ${esc(plan.totals.unchanged)} unchanged · ${esc(plan.totals.skip)} skipped</p>${govTable(['Section','Item','Plan','Note'],rows,'Nothing to import.')}`;
  const result=await prodDialog(`Import ${file.name}`,body,{submit:'Apply import',wide:true,onSubmit:()=>prodJson('/api/governance/config/import',{document:document_,dryRun:false})});
  if(result){const failed=result.results.filter(r=>r.result==='failed');if(failed.length)await prodDialog('Import results',govTable(['Section','Item','Error'],failed.map(r=>`<tr><td>${esc(r.section)}</td><td>${esc(r.id)}</td><td>${esc(r.error)}</td></tr>`),''),{wide:true});await govAfter(`${result.results.length-failed.length} item(s) imported`)}
}

document.addEventListener('click',event=>{
  const button=event.target.closest('[data-gov]');if(!button||button.disabled)return;
  const handler=GOV_ACTIONS[button.dataset.gov];if(!handler)return;event.preventDefault();
  Promise.resolve(handler(button.dataset.id,button)).catch(error=>toast(error.message,true));
});
document.addEventListener('change',event=>{
  const input=event.target.closest?.('[data-gov-import]');if(!input)return;
  const file=input.files?.[0];input.value='';govImport(file).catch(error=>toast(error.message,true));
});

pageMeta.governance=['GOVERN','Security & access','Service accounts, credential activity, secret rotation, team quotas, security posture and configuration transfer.'];
const previousGovernanceRender=render;
render=function(){return state.view==='governance'?renderGovernance():previousGovernanceRender()};
