// Local-only editor checks: no browser, database, Garmin account, or network.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const nodes=new Map(),gets=[],puts=[];let refreshes=0;
function node(selector){
  if(!nodes.has(selector))nodes.set(selector,{value:'',disabled:false,hidden:false,textContent:'',options:[],
    replaceChildren(){this.options=[];this.value='';},add(option){this.options.push(option);}});
  return nodes.get(selector);
}
const context=vm.createContext({window:{},document:{querySelector:node},
  Option:function(text,value){this.text=text;this.value=value;},sportName:value=>value||'Unspecified',
  getJSON:url=>new Promise(resolve=>gets.push({url,resolve})),
  fetch:(url,options)=>new Promise(resolve=>puts.push({url,options,resolve})),
  reloadActivities:async()=>{refreshes++;},
});
const metadata=changes=>({id:'two',sport:'cycling',source_sport:'cycling',sport_revision:0,sport_edited:false,sports:['cycling','running'],...changes});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function main(){
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/activity-edit.js'),'utf8'),context);
  const old=context.window.activityEditUI.show('one'),current=context.window.activityEditUI.show('two');
  gets.shift().resolve(metadata({id:'one',sport:'cycling'}));
  gets.shift().resolve(metadata({sport:'running',sport_revision:1,sport_edited:true}));
  await Promise.all([old,current]);
  assert.equal(node('#track-edit-sport').value,'running','Old selections must not overwrite the current editor');
  node('#track-edit-sport').value='cycling';node('#track-edit-sport').onchange();
  node('#track-edit-form').onsubmit({preventDefault(){}});
  let request=puts.shift();assert.match(request.url,/two\/metadata$/);assert.equal(request.options.method,'PUT');
  assert.deepEqual(JSON.parse(request.options.body),{sport_revision:1,sport:'cycling'});
  request.resolve({ok:true,json:async()=>metadata({sport_revision:2,sport_edited:true})});await tick();
  assert.equal(refreshes,1);assert.equal(node('#track-edit-save').disabled,true);
  node('#track-edit-reset').onclick();request=puts.shift();
  assert.deepEqual(JSON.parse(request.options.body),{sport_revision:2,reset:true});
  request.resolve({ok:true,json:async()=>metadata({sport_revision:3})});await tick();
  assert.equal(node('#track-edit-reset').hidden,true);
  node('#track-edit-sport').value='running';node('#track-edit-sport').onchange();
  node('#track-edit-form').onsubmit({preventDefault(){}});request=puts.shift();
  request.resolve({ok:false,status:409,json:async()=>({error:'Changed elsewhere; reload before saving.'})});await tick();
  gets.shift().resolve(metadata({sport_revision:4}));await tick();
  assert.match(node('#track-edit-status').textContent,/Changed elsewhere/);
  assert.equal(node('#track-edit-sport').value,'cycling');
  console.log('Passed: editor selection races, revision-aware saves, reset, and conflict reload.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
