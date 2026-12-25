// Operations desk, fourth part: everything planned on the Control Plane in one list, with a
// calendar file. Adds a tab to operations-desk.js, so it must load after fleet-lookup.js and
// before deep-links.js. Every API value goes through esc().
OPD_TABS.splice(1,0,['upcoming','Coming up',false]);
const opu={days:14,kind:'',attention:false};
const OPU_KINDS=[['','Everything'],['freeze','Change freezes'],['maintenance','Maintenance'],['change','Scheduled changes'],['expiry','Expiry dates'],['oncall','On-call handovers'],['review','Access reviews'],['announcement','Announcements']];

function opuDay(value){return new Date(value).toLocaleDateString(undefined,{weekday:'long',year:'numeric',month:'long',day:'numeric'})}
function opuTime(x){
  const time=value=>new Date(value).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
  if(x.overdue)return `Since ${fmt(x.startsAt)}`;
  if(x.active)return `Until ${fmt(x.endsAt)}`;
  if(!x.endsAt)return time(x.startsAt);
  return `${time(x.startsAt)} to ${opuDay(x.startsAt)===opuDay(x.endsAt)?time(x.endsAt):fmt(x.endsAt)}`;
}
function opuGroup(x){return x.overdue?'Overdue':x.active?'Now':opuDay(x.startsAt)}
OPD_RENDER.upcoming=async()=>{
  const data=await api('/api/operations/upcoming'+prodQuery({days:opu.days})),all=data.items;
  const freezes=all.filter(x=>x.active&&x.kind==='freeze').length;
  opdStats('upcoming',[metric(all.filter(x=>x.kind==='change').length,'SCHEDULED CHANGES'),metric(freezes,'FREEZES NOW'),metric(all.filter(x=>x.kind==='expiry').length,'EXPIRY DATES'),metric(all.filter(x=>x.warning).length,'TO CHECK')]);
  const rows=all.filter(x=>(!opu.kind||x.kind===opu.kind)&&(!opu.attention||x.warning));
  const groups=new Map(['Overdue','Now'].map(name=>[name,[]]));
  for(const x of rows){const name=opuGroup(x);if(!groups.has(name))groups.set(name,[]);groups.get(name).push(x)}
  const entry=x=>`<li class="opd-entry ${x.warning?'open':''}"><div class="rel-row"><span>${opdBadge(x.label,x.overdue?'critical':x.warning?'warning':'info')} <b>${esc(x.title)}</b></span>${x.page?`<a href="#/${esc(x.page)}" aria-label="Open the page of ${esc(x.title)}">Open</a>`:''}</div>${x.detail?`<p>${esc(x.detail)}</p>`:''}${x.warning?`<p><strong>${esc(x.warning)}</strong></p>`:''}<small>${esc(opuTime(x))}</small></li>`;
  const body=[...groups].filter(([,values])=>values.length).map(([name,values])=>`<section class="opd-block"><h3>${esc(name)} <span>${values.length}</span></h3><ul class="opd-log">${values.map(entry).join('')}</ul></section>`).join('');
  const filter=`<form class="dlv-filters" data-opu aria-label="Filter what is coming up"><label>Period${select('days',[[7,'Next 7 days'],[14,'Next 14 days'],[30,'Next 30 days'],[90,'Next 90 days']],opu.days)}</label><label>Show${select('kind',OPU_KINDS,opu.kind)}</label>${checkbox('attention','Only what needs a check',opu.attention)}<button type="submit">Show</button></form>`;
  const more=data.total>all.length?`<p class="notice opd-notice">Showing the first ${esc(all.length)} of ${esc(data.total)}. Choose a shorter period to see the rest.</p>`:'';
  return panel('Coming up','Freezes, maintenance, scheduled changes, expiry dates, on-call handovers and access reviews. Times are in your time zone.',filter+more+(body||`<div class="empty">${all.length?'Nothing matches.':'Nothing is planned in this period.'}</div>`),opdButton('Download calendar (.ics)','upcoming-ics')+opdButton('Refresh','refresh'));
};
OPD_ACTIONS['upcoming-ics']=()=>prodDownload('/api/operations/upcoming.ics'+prodQuery({days:90}),'mina-control-plane.ics');
document.addEventListener('submit',event=>{
  const form=event.target;
  if(form?.matches?.('[data-opu]')){event.preventDefault();opu.days=Number(formValue(form,'days'))||14;opu.kind=formValue(form,'kind');opu.attention=formChecked(form,'attention');opdLoad()}
});
