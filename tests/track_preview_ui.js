// Visible-map lifecycle and request limits without tiles, a browser, or network.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
class Node{
  constructor(){this.children=[];this.dataset={};this.isConnected=true;this.hidden=false;this.textContent='';}
  setAttribute(key,value){this[key]=value;}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
}
const requests=[],maps=[],polylines=[],observers=[],opened=[];
const L={
  map(target,options){const instance={target,options,events:{},removed:false,on(event,fn){this.events[event]=fn;return this;},fitBounds(bounds,options){this.bounds=bounds;},invalidateSize(){},remove(){this.removed=true;}};maps.push(instance);return instance;},
  tileLayer(){return {addTo(){return this;},on(){return this;}};},
  polyline(parts){polylines.push(parts);return {addTo(){return this;},getBounds(){return 'bounds';}};},
  circleMarker(){return {addTo(){return this;}};}
};
class Observer{
  constructor(callback){this.callback=callback;observers.push(this);}
  observe(){}disconnect(){}
}
const context=vm.createContext({window:{L,IntersectionObserver:Observer},L,IntersectionObserver:Observer,AbortController,
  document:{createElement:()=>new Node(),createElementNS:()=>new Node()},requestAnimationFrame:fn=>fn(),
  fetch:(url,options)=>new Promise(resolve=>requests.push({url,options,resolve}))});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const data={segments:[[[48,11],[48.001,11.001]],[[49,12],[49.001,12.001]]]};
async function main(){
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/track-preview.js'),'utf8'),context);
  const previews=context.window.trackPreviewUI,targets=[new Node(),new Node(),new Node()];
  targets.forEach((target,i)=>previews.observe(target,String(i),()=>opened.push(i)));
  assert.equal(requests.length,0,'Off-screen previews must not request geometry or tiles');
  observers[0].callback(targets.map(target=>({target,isIntersecting:true})));
  assert.equal(requests.length,2,'Geometry concurrency is bounded');
  requests[0].resolve({ok:true,json:async()=>data});requests[1].resolve({ok:true,json:async()=>data});await tick();
  assert.equal(requests.length,3);requests[2].resolve({ok:true,json:async()=>data});await tick();
  assert.equal(maps.length,3);assert.equal(polylines[0].length,2,'GPS gaps remain separate polylines');
  maps[0].events.click();assert.deepEqual(opened,[0]);
  assert.equal(maps[0].options.scrollWheelZoom,false,'Preview must not capture page scrolling');
  observers[0].callback([{target:targets[0],isIntersecting:false}]);assert.equal(maps[0].removed,true);
  observers[0].callback([{target:targets[0],isIntersecting:true}]);assert.equal(maps.length,4);assert.equal(requests.length,3,'Re-entering uses cached geometry');
  previews.reset();assert.ok(maps.every(map=>map.removed),'Page changes release map instances');
  const indoor=new Node();previews.observe(indoor,'indoor',()=>{});
  observers[1].callback([{target:indoor,isIntersecting:true}]);requests[3].resolve({ok:true,json:async()=>({segments:[]})});await tick();
  assert.equal(indoor.textContent,'No GPS track');assert.equal(maps.length,4);
  console.log('Passed: lazy maps, bounded requests, route gaps, correct navigation, scroll handling, map disposal, cache reuse, and indoor fallback.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
