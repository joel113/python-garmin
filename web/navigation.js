"use strict";
// Keep native Back/Forward meaningful across views and recorded activity selections.
window.navigationUI=(()=>{
  history.scrollRestoration="manual";
  const views=new Set(["summary","training","heat","tracks","routes","segments","categories","destinations"]);
  let current=null,initialized=false,restoring=false,coalesceTrack=false,coalesceTraining=false,restoreVersion=0;
  function fromURL(){
    const [path,query=""]=location.hash.slice(1).split("?"),[view,activity]=path.split("/");
    const params=new URLSearchParams(query);
    let activityId=null;try{activityId=view==="tracks"&&activity?decodeURIComponent(activity):null;}catch(error){}
    return {view:views.has(view)?view:"summary",activityId,
      category:{mode:params.get("mode") || "pending",offset:Number(params.get("offset")) || 0,scrollTop:0},
      training:{week:params.get("week"),itemId:params.get("item"),scrollTop:0},index:0};
  }
  function url(state){
    if(state.view==="tracks"&&state.activityId)return "#tracks/"+encodeURIComponent(state.activityId);
    if(state.view==="training"){const params=new URLSearchParams();if(state.training?.week)params.set("week",state.training.week);if(state.training?.itemId)params.set("item",state.training.itemId);return "#training"+(params.size?"?"+params:"");}
    if(state.view==="categories")return "#categories?"+new URLSearchParams({mode:state.category.mode,offset:state.category.offset});
    return "#"+state.view;
  }
  function write(state,replace=false){
    history[replace?"replaceState":"pushState"]({garminNavigation:state},"",url(state));current=state;
  }
  function remember(){
    if(!current)return;
    const category=current.view==="categories"?window.categoryUI?.navigationState():current.category;
    const training=current.view==="training"?window.trainingUI?.navigationState():current.training;
    write({...current,category:category || current.category,training:training || current.training},true);
  }
  function viewChanged(view,activityId){
    if(!initialized||restoring||!views.has(view)||current.view===view)return;
    remember();
    const category=view==="categories"?(window.categoryUI?.navigationState() || current.category):current.category;
    const training=view==="training"?(window.trainingUI?.navigationState() || current.training):current.training;
    write({...current,view,activityId:view==="tracks"?activityId:null,category,training,index:current.index+1});
    coalesceTrack=view==="tracks";
    coalesceTraining=view==="training";
    queueMicrotask(()=>{coalesceTrack=false;coalesceTraining=false;});
  }
  function trackChanged(activityId){
    if(!initialized||restoring||current.view!=="tracks"||current.activityId===activityId)return;
    const replace=coalesceTrack||!current.activityId;
    if(!replace)remember();
    write({...current,activityId,index:current.index+(replace?0:1)},replace);
  }
  function categoryChanged(mode,offset){
    if(!initialized||restoring||current.view!=="categories")return;
    if(current.category.mode===mode&&current.category.offset===offset)return;
    remember();write({...current,category:{mode,offset,scrollTop:0},index:current.index+1});
  }
  function trainingChanged(week,itemId){
    if(!initialized||restoring||current.view!=="training")return;
    if(current.training?.week===week&&current.training?.itemId===itemId)return;
    const replace=coalesceTraining||!current.training?.week;
    if(!replace)remember();
    write({...current,training:{week,itemId,scrollTop:0},index:current.index+(replace?0:1)},replace);
  }
  async function restore(target){
    const previous=current,version=++restoreVersion;
    restoring=true;
    try{
      if(window.trainingUI&&!window.trainingUI.allowNavigate(target.view)){
        if(previous&&target.index!==previous.index)history.go(previous.index-target.index);
        return;
      }
      if(target.view==="categories")window.categoryUI?.restoreNavigation(target.category);
      if(target.view==="training")window.trainingUI?.restoreNavigation(target.training);
      if(!switchView(target.view)){
        if(previous&&target.index!==previous.index)history.go(previous.index-target.index);
        return;
      }
      const opening=target.view==="tracks"&&target.activityId?showTrack(target.activityId):null;
      current=target;
      // Do not block recording fresh clicks while track geometry is loading.
      requestAnimationFrame(()=>{if(version===restoreVersion)restoring=false;});
      if(opening){
        const opened=await opening;
        if(version!==restoreVersion)return;
        if(opened===false){
          current=previous;
          if(previous&&target.index!==previous.index)history.go(previous.index-target.index);
        }
      }
    }finally{
      // switchView schedules map setup in the next frame. Keep it history-neutral.
      requestAnimationFrame(()=>{if(version===restoreVersion)restoring=false;});
    }
  }
  function ready(){
    if(initialized)return;
    initialized=true;
    let target=history.state?.garminNavigation;
    if(!target||!views.has(target.view))target=fromURL();
    target={...target,category:target.category || {mode:"pending",offset:0,scrollTop:0},training:target.training || {week:null,itemId:null,scrollTop:0}};
    write(target,true);
    if(target.view!=="summary")restore(target);
  }
  window.addEventListener("popstate",event=>{
    const target=event.state?.garminNavigation || fromURL();
    if(current&&target.index===current.index&&target.view===current.view&&target.activityId===current.activityId)return;
    restore(target);
  });
  window.addEventListener("pagehide",()=>{if(initialized)remember();});
  if(window.activityDataReady)ready();
  return {ready,viewChanged,trackChanged,categoryChanged,trainingChanged};
})();
