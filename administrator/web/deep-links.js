// The open page and tab are kept in the address (#/reliability/oncall), so a browser
// refresh stays where the operator was, Back and Forward work, and a page can be
// bookmarked or sent to a colleague. The address never holds a key or a search text.
const LINK_TABS={insight:[ih,IH_RENDER],governance:[gov,GOV_RENDER],production:[prod,PROD_RENDER],runtimeOps:[rops,ROPS_RENDER],
  changeControl:[chg,CHG_RENDER],apiManagement:[apim,APIM_RENDER],delivery:[dlv,DLV_RENDER],reliability:[rel,REL_RENDER],operationsDesk:[opd,OPD_RENDER],
  applicationMonitoring:[amLink,null]}; // null: any id, the page itself checks it

function linkOf(view,tab){return `#/${view}${tab?`/${tab}`:''}`}
function linkParse(hash){
  const match=/^#\/([A-Za-z]{1,40})(?:\/([\w-]{1,40}))?$/.exec(hash||'');
  if(!match||!Object.hasOwn(pageMeta,match[1]))return null;
  const [,view,tab]=match,tabs=LINK_TABS[view];
  return {view,tab:tab&&tabs&&(tabs[1]===null||Object.hasOwn(tabs[1],tab))?tab:''};
}
function linkCurrent(){return linkOf(state.view,LINK_TABS[state.view]?.[0].tab)}
function linkButton(view){return [...document.querySelectorAll('#nav [data-view]')].find(item=>item.dataset.view===view&&!item.hidden)}

// Read before the first page is shown; used once the signed-in session is known.
let linkPending=linkParse(location.hash);
function linkSync(replace=false){
  if(linkPending)return;
  const link=linkCurrent();
  document.title=`${q('#pageTitle')?.textContent||'Overview'} · MINA Control Plane`;
  if(link===location.hash)return;
  history[replace||!location.hash?'replaceState':'pushState'](null,'',link);
}
/** Open a linked page. A page this account may not open is ignored. */
function linkOpen(target){
  const button=linkButton(target.view);
  if(!button)return false;
  if(target.tab||LINK_TABS[target.view]?.[1]===null)LINK_TABS[target.view][0].tab=target.tab;
  button.click();
  return true;
}

const previousLinkRender=render;
render=function(){
  if(linkPending&&state.session?.teamId){
    const target=linkPending;linkPending=null;
    if(linkOf(target.view,target.tab)!==linkCurrent()&&linkOpen(target))return;
  }
  const result=previousLinkRender();
  linkSync();
  return result;
};
// Tabs draw their own panel without render(): compare once their click has been handled.
document.addEventListener('click',event=>{if(event.target.closest?.('button,a,[role="tab"],[role="option"]'))setTimeout(linkSync,0)});
window.addEventListener('popstate',()=>{
  const target=linkParse(location.hash);
  if(!target||linkOf(target.view,target.tab)===linkCurrent())return;
  for(const dialog of document.querySelectorAll('dialog[open]'))dialog.close();
  if(!linkOpen(target))linkSync(true);
});
// The lists can arrive before this last script does. The first page is then already
// drawn, so open the linked one now.
if(linkPending&&state.session?.teamId)render();
