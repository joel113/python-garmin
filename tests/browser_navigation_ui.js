// Native-history behavior with synthetic views, tracks, and category scroll state.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const events={},frames=[],entries=[];let position=-1,category={mode:'pending',offset:0,scrollTop:0},blocked=false;
const opened=[],restored=[],trainingRestored=[];let training={week:'2026-12-14',itemId:null,scrollTop:0};
const history={
  get state(){return entries[position]?.state || null;},
  pushState(state,unused,url){entries.splice(position+1);entries.push({state,url});position++;},
  replaceState(state,unused,url){if(position<0){entries.push({state,url});position=0;}else entries[position]={state,url};},
  go(delta){position+=delta;events.popstate({state:this.state});}
};
const context=vm.createContext({
  window:{addEventListener:(name,fn)=>events[name]=fn,trainingUI:{navigationState:()=>({...training}),restoreNavigation:state=>{training={...state};trainingRestored.push({...state});},allowNavigate:()=>true},categoryUI:{navigationState:()=>({...category}),restoreNavigation:state=>{category={...state};restored.push({...state});}}},
  history,location:{hash:''},URLSearchParams,queueMicrotask,
  requestAnimationFrame:fn=>frames.push(fn),
  switchView:view=>{if(blocked)return false;context.window.navigationUI.viewChanged(view,'latest');return true;},
  showTrack:async id=>{opened.push(id);context.window.navigationUI.trackChanged(id);return true;}
});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function frame(){while(frames.length)frames.shift()();}
async function main(){
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/navigation.js'),'utf8'),context);
  const navigation=context.window.navigationUI;navigation.ready();
  assert.equal(history.state.garminNavigation.view,'summary');
  navigation.viewChanged('categories',null);category={mode:'pending',offset:50,scrollTop:720};
  navigation.viewChanged('tracks','latest');navigation.trackChanged('requested-older-track');await tick();
  assert.equal(entries.length,3,'Opening a track from another view creates one history entry');
  assert.equal(history.state.garminNavigation.activityId,'requested-older-track');
  history.go(-1);await tick();frame();
  assert.deepEqual(restored.at(-1),{mode:'pending',offset:50,scrollTop:720},'Back restores review page and scroll');
  assert.equal(history.state.garminNavigation.view,'categories');
  history.go(1);await tick();frame();assert.equal(opened.at(-1),'requested-older-track','Forward opens the same requested track');
  navigation.trackChanged('second-track');assert.equal(entries.length,4,'Selecting another track is navigable');
  history.go(-1);await tick();frame();assert.equal(opened.at(-1),'requested-older-track');
  blocked=true;const originalPosition=position;history.go(-1);await tick();frame();
  assert.equal(position,originalPosition,'Cancelling navigation restores the browser history position');
  assert.equal(history.state.garminNavigation.view,'tracks');blocked=false;
  navigation.viewChanged('training',null);await tick();
  navigation.trainingChanged('2026-12-14','planned-session');training={week:'2026-12-14',itemId:'planned-session',scrollTop:480};
  navigation.viewChanged('tracks','requested-older-track');await tick();
  history.go(-1);await tick();frame();
  assert.deepEqual(trainingRestored.at(-1),{week:'2026-12-14',itemId:'planned-session',scrollTop:480},'Back restores the training week, session and scroll');
  assert.equal(history.state.garminNavigation.view,'training');
  history.go(1);await tick();frame();assert.equal(history.state.garminNavigation.view,'tracks');
  console.log('Passed: Back/Forward restores categories, training weeks/items, scroll, selected tracks, and cancelled navigation.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
