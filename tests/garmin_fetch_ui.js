// Local-only UI regression checks; no browser, Garmin account, or network.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const button={disabled:true,textContent:''},message={textContent:''},pending=[],events={},timers=new Map();
let timerId=0,refreshes=0;
const context=vm.createContext({
  document:{querySelector:selector=>selector==='#garmin-fetch'?button:message},
  window:{addEventListener:(name,callback)=>events[name]=callback},
  fetch:(url,options)=>new Promise(resolve=>pending.push({url,options,resolve})),
  reloadActivities:async()=>{refreshes++;},
  setTimeout:callback=>{timers.set(++timerId,callback);return timerId;},clearTimeout:id=>timers.delete(id),
});
const state=changes=>({configured:true,status:'idle',job_id:null,phase:'',scanned:0,skipped:0,downloaded:0,failed:0,warnings:0,error:null,...changes});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function respond(request,data,ok=true){request.resolve({ok,json:async()=>data});}
async function poll(data){
  const [id,callback]=[...timers].at(-1);timers.delete(id);callback();
  respond(pending.shift(),data);await tick();
}
async function main(){
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/garmin-fetch.js'),'utf8'),context);
  const initial=pending.shift();assert.equal(initial.url,'/api/garmin/fetch');
  assert.notEqual(initial.options.method,'POST');
  respond(initial,state());await tick();assert.equal(button.disabled,false);
  // A status request made before clicking must not overwrite the queued job.
  events.focus();const oldStatus=pending.shift();
  const started=button.onclick();assert.equal(button.disabled,true);
  const post=pending.shift();assert.equal(post.options.method,'POST');assert.equal(post.options.body,'{}');
  respond(post,state({job_id:'one',status:'queued'}));await started;
  respond(oldStatus,state());await tick();assert.equal(button.disabled,true);
  button.onclick();assert.equal(pending.length,0,'Duplicate clicks stay disabled');
  await poll(state({job_id:'one',status:'running',phase:'Downloading activity',scanned:10,skipped:9}));
  assert.match(message.textContent,/Downloading activity/);
  // Partial imports must refresh the library even if the fetch ends in failure.
  await poll(state({job_id:'one',status:'failed',downloaded:1,error:'Authentication failed.'}));
  assert.equal(refreshes,1);assert.equal(button.disabled,false);
  assert.match(message.textContent,/Authentication failed/);
  await poll(state({job_id:'one',status:'failed',downloaded:1,error:'Authentication failed.'}));
  assert.equal(refreshes,1,'Do not repeatedly reload the same completed job');
  const failedStart=button.onclick();respond(pending.shift(),{error:'Database busy; retry shortly.'},false);await failedStart;
  assert.match(message.textContent,/Database busy/,'POST errors must not be hidden by redraw');
  console.log('Passed: explicit fetch, duplicate prevention, status races, partial-import refresh, and request errors.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
