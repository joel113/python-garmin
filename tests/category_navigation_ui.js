// Synthetic DOM regression: category links must open the main viewer, not its editor.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
class Node{
  constructor(tag='div'){this.tag=tag;this.children=[];this.dataset={};this.attributes={};this.value='';this.hidden=false;this.className='';this.textContent='';this.isConnected=true;this.classList={add:name=>this.className+=' '+name};}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  add(node){this.children.push(node);}
  setAttribute(name,value){this.attributes[name]=value;}
  addEventListener(name,callback){this.events ||= {};this.events[name]=callback;}
  get childElementCount(){return this.children.length;}
  get options(){return this.children;}
  querySelectorAll(selector){const all=this.children.filter(n=>n instanceof Node).flatMap(n=>[n,...n.querySelectorAll('*')]);return selector==='*'?all:all.filter(n=>selector.startsWith('.')?n.className.split(' ').includes(selector.slice(1)):n.tag===selector);}
  querySelector(selector){return this.querySelectorAll(selector)[0] || null;}
}
const nodes=new Map(),opened=[],previews=[],views=[];
const by=id=>{if(!nodes.has(id))nodes.set(id,new Node());return nodes.get(id);};
const definition={id:'training',name:'Training',dimension:'purpose',sport:null,archived:0,revision:1};
const definitions=[definition,{id:'endurance',name:'Endurance',dimension:'session',sport:null,archived:0,revision:1},{id:'long-run',name:'Long run',dimension:'session',sport:'running',archived:0,revision:1}];
const activity={id:'older-requested-track',start_time:'2020-01-01',sport:'running',distance_m:5000,duration_s:1800,revision:0,labels:[],reviewed:[],suggestions:definitions.map(d=>({category_id:d.id,dimension:d.dimension,evidence:[],signature:d.id})),job:{status:'completed'},categories:[]};
let allowed=true,pageRequests=0;const revisions=[];
let metadata={activity_id:activity.id,revision:0,labels:[],reviewed:[],suggestions:structuredClone(activity.suggestions),job:{status:'completed'},definitions,analysis:null};
const context=vm.createContext({
  window:{trackPreviewUI:{reset(){},observe:(target,id,open)=>previews.push({target,id,open})}},
  document:{getElementById:by,querySelectorAll:()=>[],createElement:tag=>new Node(tag),createTextNode:text=>text},
  Option:function(text,value){const node=new Node('option');node.textContent=text;node.value=value;return node;},
  activities:[activity],date:v=>v,sportName:v=>v,km:v=>v+' m',hours:v=>v+' seconds',
  switchView:view=>{views.push(view);return allowed;},showTrack:id=>opened.push(id),reloadActivities:async()=>{},
  setTimeout:()=>1,clearTimeout(){},
  fetch:async (url,options={})=>{
    if(url.startsWith('/api/categories/review?'))pageRequests++;
    if(url==='/api/track/'+activity.id+'/categories'){
      if(options.method==='PUT'){
        const payload=JSON.parse(options.body);assert.equal(payload.revision,metadata.revision);revisions.push(payload.revision);
        metadata.revision++;
        if(payload.action==='reject')metadata.suggestions=metadata.suggestions.filter(s=>s.category_id!==payload.category_id);
        else{
          metadata.labels=payload.labels;metadata.reviewed=payload.reviewed;
          metadata.suggestions=metadata.suggestions.filter(s=>!payload.labels.includes(s.category_id)&&!payload.reviewed.includes(s.dimension));
        }
      }
      return {ok:true,json:async()=>structuredClone(metadata)};
    }
    const data=url==='/api/categories'?definitions:url==='/api/category-settings'?{timezone:'Europe/Berlin',profiles:[]}:
      url.startsWith('/api/categories/review?')?{items:[activity],total:1,limit:50}:
      url==='/api/category-analysis'?{counts:{completed:1},total:1,library_total:1,failures:[]}:null;
    assert.notEqual(data,null,'Navigation must not be intercepted by the category-only metadata loader: '+url);
    return {ok:true,json:async()=>data};
  }
});
async function main(){
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/categories.js'),'utf8'),context);
  await context.window.categoryUI.show();
  const open=by('category-review-list').querySelectorAll('button').find(n=>n.className==='category-open-track');
  assert.ok(open);open.onclick();assert.deepEqual(opened,['older-requested-track']);
  assert.equal(previews.length,1);assert.equal(previews[0].id,'older-requested-track');
  previews[0].open();assert.deepEqual(opened,['older-requested-track','older-requested-track']);
  allowed=false;open.onclick();previews[0].open();assert.equal(opened.length,2,'Cancelled navigation must preserve the current activity');
  allowed=true;
  const list=by('category-review-list'),details=list.querySelector('details');details.open=true;await details.ontoggle();
  const review=details.querySelector('div');
  assert.ok(review.children.findIndex(n=>n.className==='category-suggestions-first')<review.children.findIndex(n=>n.tag==='form'),'Suggestions must precede manual editing and save controls');
  const suggestion=id=>list.querySelectorAll('.category-suggestion').find(card=>card.querySelector('strong').textContent===definitions.find(d=>d.id===id).name);
  await suggestion('endurance').querySelectorAll('button').find(b=>b.textContent==='Accept suggestion').onclick();
  assert.equal(list.querySelector('details'),details);assert.equal(details.open,true,'Accept must keep the same editor open');
  assert.ok(suggestion('long-run'));assert.ok(suggestion('training'));
  // Saving manual fields must not silently finish the group and hide siblings.
  const checks=list.querySelectorAll('input');const longRun=checks.find(c=>c.value==='long-run');
  longRun.checked=true;longRun.onchange();
  const form=list.querySelector('form');await form.onsubmit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(suggestion('training'),'Manual Save must leave unrelated suggestions actionable');
  assert.equal(details.open,true);
  await suggestion('training').querySelectorAll('button').find(b=>b.textContent==='Reject').onclick();
  assert.equal(details.open,true);assert.equal(list.querySelectorAll('.category-suggestion').length,0);
  const confirm=list.querySelectorAll('button').find(b=>b.textContent==='Confirm activity');
  assert.ok(confirm);await confirm.onclick();
  assert.deepEqual(metadata.reviewed,['purpose','session','intensity'],'Confirm activity must finish all groups');
  assert.ok(list.querySelectorAll('.category-editor-status').some(n=>n.textContent.includes('Activity confirmed')),'Confirmation must have visible success feedback');
  assert.equal(details.open,true);
  assert.deepEqual(revisions,[0,1,2,3],'Each action must use the latest saved revision');
  assert.equal(pageRequests,1,'Saving and reviewing must not rebuild the activity list');
  assert.equal(previews.length,1,'Saving must retain the existing map preview');
  console.log('Passed: requested-track navigation, persistent editor, manual Save, sequential suggestion actions, fresh revisions, and stable preview.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
