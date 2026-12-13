// Training planning/linking flows with synthetic DOM and responses; no external IO.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
class Node{
  constructor(tag='div'){this.tag=tag;this.children=[];this.dataset={};this.attributes={};this.value='';this.checked=false;this.disabled=false;this.hidden=false;this.events={};this.textContent='';this.isConnected=true;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  add(node){this.children.push(node);}
  setAttribute(name,value){this.attributes[name]=value;}
  addEventListener(name,fn){this.events[name]=fn;}
  focus(){}scrollIntoView(){}getBoundingClientRect(){return {top:0};}
  querySelectorAll(selector){const all=this.children.filter(n=>n instanceof Node).flatMap(n=>[n,...n.querySelectorAll('*')]);return selector==='*'?all:all.filter(n=>selector.split(',').includes(n.tag)||selector.startsWith('.')&&n.className===selector.slice(1));}
  querySelector(selector){return this.querySelectorAll(selector)[0] || null;}
}
const nodes=new Map(),requests=[],navigation=[],previews=[];
const by=id=>{if(!nodes.has(id))nodes.set(id,new Node());return nodes.get(id);};
by('training-copy-week-form').append(new Node('button'));
let data=null,confirm=false;
const week='2026-12-14';
const activities=[{id:'one',start_time:'2026-12-15T10:00:00Z',local_date:'2026-12-15',sport:'running',duration_s:1200,distance_m:2000,ascent_m:20},
{id:'two',start_time:'2026-12-15T11:00:00Z',local_date:'2026-12-15',sport:'running',duration_s:600,distance_m:1000,ascent_m:10}];
const detail=changes=>({id:'session',revision:1,title:'Easy run',sport:'running',week_start:week,scheduled_date:'2026-12-15',duration_s:3600,distance_m:10000,ascent_m:null,notes:'',labels:[],categories:[],route_id:null,status:'planned',manual_completed:0,skipped:0,activities:[],actual:{duration_s:null,distance_m:null,ascent_m:null},differences:{duration_s:null,distance_m:null,ascent_m:null},actual_coverage:Object.fromEntries(['duration_s','distance_m','ascent_m'].map(k=>[k,{known:0,total:0}])),warnings:[],...changes});
function weekData(){return {week_start:week,today:'2026-12-15',timezone:'Europe/Berlin',items:data?[data]:[],sports:['running','cycling','ski_touring'],categories:[],routes:[],totals:{completed:data?.status==='completed'?1:0,items:data?1:0,skipped:0,planned:{duration_s:data?.duration_s||0,distance_m:data?.distance_m||0,ascent_m:0},actual:data?.actual||{},actual_known:{duration_s:data?.activities.length||0,distance_m:data?.activities.length||0,ascent_m:0},planned_known:{duration_s:data?1:0,distance_m:data?1:0,ascent_m:0}}};}
const context=vm.createContext({window:{confirm:()=>confirm,addEventListener(){},navigationUI:{trainingChanged:(week,item)=>navigation.push({week,item})},trackPreviewUI:{reset(){},observe:(target,id)=>previews.push(id)}},
 document:{getElementById:by,querySelector:()=>by('main'),createElement:tag=>new Node(tag),createTextNode:text=>text},
 URLSearchParams,Option:function(text,value){const n=new Node('option');n.textContent=text;n.value=value;return n;},sportName:value=>value||'Unspecified',switchView:()=>true,showTrack(){},
 fetch:async(url,options={})=>{
  const body=options.body?JSON.parse(options.body):null;requests.push({url,method:options.method,body});let result;
  if(url.startsWith('/api/training?')||url==='/api/training')result=weekData();
  else if(url==='/api/training/items'&&options.method==='POST')result=data=detail(body);
  else if(url==='/api/training/items/session/activities'){
   assert.equal(body.revision,data.revision);
   const linked=activities.filter(a=>body.activity_ids.includes(a.id));const actual=Object.fromEntries(['duration_s','distance_m','ascent_m'].map(k=>[k,linked.reduce((sum,a)=>sum+a[k],0)]));
   result=data=detail({...data,revision:data.revision+1,activities:linked,actual,status:linked.length?'completed':'planned',differences:{duration_s:actual.duration_s-data.duration_s,distance_m:actual.distance_m-data.distance_m,ascent_m:null},actual_coverage:Object.fromEntries(['duration_s','distance_m','ascent_m'].map(k=>[k,{known:linked.length,total:linked.length}]))});
  }else if(url.startsWith('/api/training/items/session/suggestions')){
   const rows=activities.filter(a=>!data.activities.some(link=>link.id===a.id)).map(a=>({...a,evidence:['On planned date'],differences:{},already_linked:null,signature:a.id}));result={items:rows,total:rows.length,limit:20};
  }else if(url==='/api/training/items/session'&&options.method==='PUT'){assert.equal(body.revision,data.revision);result=data=detail({...data,...body,revision:data.revision+1});}
  else if(url==='/api/training/items/session')result=data;
  else throw Error('Unexpected mocked request '+url);
  return {ok:true,json:async()=>structuredClone(result)};
 }});
async function tick(){await new Promise(resolve=>setImmediate(resolve));}
async function main(){
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/training.js'),'utf8'),context);
 await context.window.trainingUI.show();by('training-new').onclick();
 by('training-title').value='Easy run';by('training-duration').value='60';by('training-distance').value='10';by('training-date').value='2026-12-15';by('training-flex').checked=false;
 await by('training-form').onsubmit({preventDefault(){}});
 const created=requests.find(r=>r.method==='POST');assert.equal(created.body.duration_s,3600);assert.equal(created.body.distance_m,10000);
 assert.equal(data.status,'planned');assert.equal(previews.length,2);assert.equal(by('training-detail-feedback').textContent,'Training session saved.');
 const checkboxes=by('training-candidates').querySelectorAll('input');assert.equal(checkboxes.length,2);
 for(const c of checkboxes){c.checked=true;c.onchange();}
 assert.equal(by('training-link').disabled,false);assert.match(by('training-link-summary').textContent,/2 selected/);
 await by('training-link').onclick();assert.equal(data.activities.length,2);assert.equal(data.actual.duration_s,1800);assert.equal(data.status,'completed');
 assert.match(by('training-detail-status').textContent,/completed/);
 by('training-form').events.input();const count=requests.length;by('training-prev').onclick();await tick();
 assert.equal(requests.length,count,'Unsaved edits must block week navigation when discard is declined');
 assert.equal(by('training-detail').hidden,false);
 console.log('Passed: session creation, unit conversion, multi-recording preview/linking, completion feedback and unsaved-week navigation.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
