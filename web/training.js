"use strict";
window.trainingUI=(()=>{
  const by=id=>document.getElementById(id),metrics=["duration_s","distance_m","ascent_m"],dimensions=["purpose","session","intensity"];
  let week=null,selectedId=null,weekData=null,item=null,dirty=false,busy=false,weekVersion=0,itemVersion=0,candidateVersion=0,trackVersion=0;
  let candidateOffset=0,candidateData=null,restoreScroll=null;
  const picked=new Map();
  const day=value=>{const d=new Date(value+"T12:00:00Z");return d.toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric",timeZone:"UTC"});};
  const shift=(value,days)=>{const d=new Date(value+"T12:00:00Z");d.setUTCDate(d.getUTCDate()+days);return d.toISOString().slice(0,10);};
  const monday=value=>{const d=new Date(value+"T12:00:00Z");return shift(value,-((d.getUTCDay()+6)%7));};
  const format=(key,value)=>value==null?"Unavailable":key==="duration_s"?(value/60).toLocaleString(undefined,{maximumFractionDigits:0})+" min":key==="distance_m"?(value/1000).toLocaleString(undefined,{maximumFractionDigits:1})+" km":Math.round(value).toLocaleString()+" m";
  const metricNames={duration_s:"Duration",distance_m:"Distance",ascent_m:"Ascent (estimated actual)"};
  function message(text){
    const target=by("training-detail").hidden?by("training-message"):by("training-detail-feedback");
    by("training-message").hidden=true;by("training-detail-feedback").hidden=true;
    target.textContent=text;target.hidden=!text;
  }
  async function request(url,method="GET",payload){
    const response=await fetch(url,{method,headers:payload?{"Content-Type":"application/json"}:{},body:payload?JSON.stringify(payload):undefined});
    const data=await response.json();if(!response.ok)throw Error(data.error || "Training request failed.");return data;
  }
  function allowChange(){
    if(busy){message("Saving the session. Please wait.");return false;}
    if(!dirty)return true;
    if(!window.confirm("Discard unsaved training-plan edits?"))return false;
    dirty=false;return true;
  }
  function mustSave(){if(dirty){message("Save or discard your plan edits before changing recordings or completion.");return false;}return !busy;}
  function card(session){
    const button=document.createElement("button");button.type="button";button.className="training-session";button.dataset.status=session.status;
    button.setAttribute("aria-current",String(session.id===selectedId));
    const title=document.createElement("strong");title.textContent=session.title;
    const meta=document.createElement("span");meta.textContent=sportName(session.sport)+" · "+session.status;
    const target=document.createElement("span");target.textContent=metrics.filter(k=>session[k]!=null).map(k=>format(k,session[k])).join(" · ") || "No numeric targets";
    const labels=document.createElement("span");labels.textContent=session.categories.map(c=>c.name).join(" · ");
    button.append(title,meta,target,labels);button.onclick=()=>selectItem(session.id);return button;
  }
  function renderWeek(){
    if(!weekData)return;by("training-week").value=week;
    by("training-week-title").textContent=day(week)+" – "+day(shift(week,6));
    const totals=weekData.totals;by("training-stats").replaceChildren();
    const cards=[["Sessions",totals.completed+" / "+totals.items+" completed",totals.skipped+" skipped"],...metrics.map(k=>[metricNames[k],totals.planned_known[k]?format(k,totals.planned[k]):"No target","Linked: "+(totals.actual_known[k]?format(k,totals.actual[k]):"Unavailable")])];
    for(const [label,value,note] of cards){const box=document.createElement("div");box.className="training-stat";const name=document.createElement("span"),strong=document.createElement("strong"),small=document.createElement("small");name.textContent=label;strong.textContent=value;small.textContent=note;box.append(name,strong,small);by("training-stats").append(box);}
    by("training-calendar").replaceChildren();
    for(let i=0;i<7;i++){
      const date=shift(week,i),section=document.createElement("section");section.className="training-day";section.dataset.today=String(date===weekData.today);
      const header=document.createElement("header"),title=document.createElement("h3"),add=document.createElement("button");add.type="button";add.textContent="+";add.setAttribute("aria-label","Plan session on "+date);
      title.textContent=new Date(date+"T12:00:00Z").toLocaleDateString(undefined,{weekday:"short",day:"numeric",timeZone:"UTC"});add.onclick=()=>newItem(date);header.append(title,add);
      const list=document.createElement("div");list.className="training-day-list";const sessions=weekData.items.filter(s=>s.scheduled_date===date);sessions.forEach(s=>list.append(card(s)));
      if(!sessions.length){const empty=document.createElement("p");empty.className="training-day-empty";empty.textContent="No session planned";list.append(empty);}
      section.append(header,list);by("training-calendar").append(section);
    }
    by("training-flex-list").replaceChildren(...weekData.items.filter(s=>!s.scheduled_date).map(card));
    by("training-copy-week-date").value=shift(week,7);
    by("training-copy-week-form").querySelector("button").disabled=!weekData.items.length;
  }
  function setOptions(select,values,selected){select.replaceChildren();for(const [label,value] of values)select.add(new Option(label,value));select.value=selected || "";}
  function chosenLabels(){
    return [...by("training-labels").querySelectorAll("input,select")].filter(c=>c.type!=="checkbox"||c.checked).map(c=>c.value).filter(Boolean);
  }
  function renderLabels(ids=[]){
    by("training-labels").replaceChildren();
    for(const dimension of dimensions){
      const fieldset=document.createElement("fieldset"),legend=document.createElement("legend");legend.textContent=dimension[0].toUpperCase()+dimension.slice(1);fieldset.append(legend);
      const choices=weekData.categories.filter(c=>c.dimension===dimension&&((!c.archived&&(!c.sport||c.sport===by("training-sport").value))||ids.includes(c.id)));
      if(dimension==="session"){
        const checks=document.createElement("div");checks.className="training-label-checkboxes";
        for(const c of choices){const label=document.createElement("label"),input=document.createElement("input");input.type="checkbox";input.value=c.id;input.checked=ids.includes(c.id);label.append(input,document.createTextNode(c.name+(c.archived?" (archived)":"")));checks.append(label);}fieldset.append(checks);
      }else{
        const select=document.createElement("select");select.setAttribute("aria-label","Planned "+dimension);select.add(new Option("Unspecified",""));choices.forEach(c=>select.add(new Option(c.name+(c.archived?" (archived)":""),c.id)));select.value=ids.find(id=>choices.some(c=>c.id===id)) || "";fieldset.append(select);
      }
      by("training-labels").append(fieldset);
    }
  }
  function updateScheduling(){const flexible=by("training-flex").checked;by("training-date").disabled=flexible;by("training-date").required=!flexible;by("training-plan-week").disabled=!flexible;}
  function renderForm(session){
    by("training-title").value=session.title || "";
    setOptions(by("training-sport"),weekData.sports.map(s=>[sportName(s),s]),session.sport || (weekData.sports.includes("running")?"running":weekData.sports[0]));
    by("training-flex").checked=!session.scheduled_date;by("training-date").value=session.scheduled_date || week;by("training-plan-week").value=session.week_start || week;updateScheduling();
    for(const [id,key,factor] of [["training-duration","duration_s",60],["training-distance","distance_m",1000],["training-ascent","ascent_m",1]])by(id).value=session[key]==null?"":session[key]/factor;
    setOptions(by("training-route"),[["No route",""],...weekData.routes.map(r=>[r.name,r.id])],session.route_id);
    by("training-notes").value=session.notes || "";renderLabels(session.labels || []);
    dirty=false;
  }
  function renderComparison(session){
    const mount=by("training-comparison");mount.replaceChildren();if(!session.id)return;
    const table=document.createElement("table");table.className="training-comparison";table.innerHTML='<thead><tr><th>Metric</th><th>Planned</th><th>Recorded</th><th>Difference</th></tr></thead>';
    const body=document.createElement("tbody");
    for(const key of metrics){const row=document.createElement("tr");const difference=session.differences[key];
      const coverage=session.actual_coverage[key];const actual=format(key,session.actual[key])+(coverage.total&&coverage.known<coverage.total?" (partial data)":"");
      for(const value of [metricNames[key],session[key]==null?"No target":format(key,session[key]),actual,difference==null?"—":(difference>0?"+":difference<0?"−":"")+format(key,Math.abs(difference))]){const cell=document.createElement("td");cell.textContent=value;row.append(cell);}body.append(row);
    }table.append(body);mount.append(table);
    if(session.route){const route=document.createElement("button");route.type="button";route.textContent="Planned route: "+session.route.name;route.onclick=()=>{if(switchView("routes"))window.routesUI?.openRoute(session.route.id);};mount.append(route);}
    for(const warning of session.warnings){const p=document.createElement("p");p.className="training-warning";p.textContent=warning;mount.append(p);}
  }
  function openTrack(id){if(switchView("tracks"))showTrack(id);}
  function renderLinked(){
    by("training-linked").replaceChildren();
    if(!item.activities.length){const p=document.createElement("p");p.className="small";p.textContent=item.manual_completed?"Completed manually without a recording.":"No recordings linked yet.";by("training-linked").append(p);return;}
    for(const activity of item.activities){
      const row=document.createElement("article");row.className="training-recording";const content=document.createElement("div"),open=document.createElement("button");open.type="button";open.textContent=(activity.local_date?day(activity.local_date):"Unknown date")+" · "+sportName(activity.sport);open.onclick=()=>openTrack(activity.id);
      const p=document.createElement("p");p.textContent=metrics.map(k=>format(k,activity[k])).join(" · ")+" · "+activity.id;content.append(open,p);
      const unlink=document.createElement("button");unlink.type="button";unlink.textContent="Unlink";unlink.onclick=()=>linkActivities(item.activities.filter(a=>a.id!==activity.id).map(a=>a.id));row.append(content,unlink);by("training-linked").append(row);
    }
  }
  function renderItem(session){
    item=session;selectedId=session.id || null;by("training-detail").hidden=false;by("training-detail-feedback").hidden=true;
    by("training-detail-title").textContent=session.title || "New training session";
    by("training-detail-status").textContent=session.id?session.status+" · "+(session.scheduled_date?day(session.scheduled_date):"Flexible week of "+day(session.week_start)):"Plan the session, then save it to link recordings.";
    by("training-existing-actions").hidden=!session.id;by("training-plan-editor").open=!session.id;
    renderComparison(session);renderForm(session);
    if(session.id){
      by("training-copy-item-date").value=shift(session.week_start,7);
      by("training-complete").textContent=session.manual_completed?"Undo manual completion":"Complete without a recording";
      by("training-skip").textContent=session.skipped?"Reopen session":"Skip session";
      by("training-complete").disabled=!!session.skipped||(!session.manual_completed&&!!session.activities.length);if(!session.manual_completed&&session.activities.length)by("training-complete").textContent="Completed by linked recordings";by("training-skip").disabled=!!session.activities.length;
      renderLinked();
    }
    renderWeek();
  }
  async function loadWeek({loadSelection=true}={}){
    const version=++weekVersion;
    try{
      const data=await request("/api/training"+(week?"?week="+encodeURIComponent(week):""));if(version!==weekVersion)return;
      weekData=data;week=data.week_start;renderWeek();
      window.navigationUI?.trainingChanged(week,selectedId);
      if(loadSelection&&!dirty&&!busy){
        if(selectedId){if(data.items.some(s=>s.id===selectedId))await selectItem(selectedId,{navigate:false,guard:false});else{selectedId=null;item=null;by("training-detail").hidden=true;}}
        else by("training-detail").hidden=true;
      }
      if(restoreScroll!==null){document.querySelector("main").scrollTop=restoreScroll;restoreScroll=null;}
    }catch(error){if(version===weekVersion)message(error.message);}
  }
  async function selectItem(id,{navigate=true,guard=true}={}){
    if(guard&&!allowChange())return;
    if(navigate)window.navigationUI?.trainingChanged(week,id);
    const version=++itemVersion;++candidateVersion;window.trackPreviewUI?.reset();selectedId=id;item=null;by("training-detail").hidden=true;picked.clear();candidateOffset=0;
    try{const data=await request("/api/training/items/"+encodeURIComponent(id));if(version!==itemVersion)return;
      renderItem(data);await loadCandidates();
    }catch(error){if(version===itemVersion)message(error.message);}
  }
  function newItem(date){
    if(!weekData||!allowChange())return;
    ++itemVersion;++candidateVersion;window.trackPreviewUI?.reset();picked.clear();
    window.navigationUI?.trainingChanged(week,null);
    renderItem({week_start:week,scheduled_date:date || null,title:"",sport:"running",labels:[],notes:""});dirty=true;
    by("training-title").focus();by("training-detail").scrollIntoView({block:"start",behavior:"smooth"});
  }
  async function navigateWeek(next,id=null){
    if(!allowChange())return;
    window.navigationUI?.trainingChanged(next,id);week=next;selectedId=id;item=null;by("training-detail").hidden=true;++itemVersion;++candidateVersion;window.trackPreviewUI?.reset();await loadWeek();
  }
  function payload(){
    const target=id=>by(id).value===""?null:Number(by(id).value);
    return {title:by("training-title").value,sport:by("training-sport").value,
      week_start:monday(by("training-plan-week").value),scheduled_date:by("training-flex").checked?null:by("training-date").value,
      duration_s:target("training-duration")==null?null:target("training-duration")*60,
      distance_m:target("training-distance")==null?null:target("training-distance")*1000,
      ascent_m:target("training-ascent"),route_id:by("training-route").value || null,
      notes:by("training-notes").value,labels:chosenLabels(),...(item?.id?{revision:item.revision}:{})};
  }
  async function updateItem(fields){
    if(!item?.id||!mustSave())return;
    return mutate("/api/training/items/"+encodeURIComponent(item.id),"PUT",{revision:item.revision,...fields},"Session updated.");
  }
  async function mutate(url,method,body,success){
    if(busy)return;busy=true;++candidateVersion;by("training-save").disabled=true;
    const selected=selectedId,version=itemVersion;
    try{
      const saved=await request(url,method,body);dirty=false;
      if(version!==itemVersion)return;
      if(saved.id){week=saved.week_start;selectedId=saved.id;renderItem(saved);window.navigationUI?.trainingChanged(week,selectedId);await loadWeek({loadSelection:false});await loadCandidates();}
      message(success);return saved;
    }catch(error){if(version===itemVersion)message(error.message+" Use Reload if the session changed elsewhere.");}
    finally{busy=false;by("training-save").disabled=false;}
  }
  async function loadCandidates(){
    if(!item?.id)return;const version=++candidateVersion,id=item.id;
    window.trackPreviewUI?.reset();picked.clear();updateBundle();
    const params=new URLSearchParams({offset:candidateOffset,q:by("training-match-search").value});
    if(by("training-match-mode").value==="manual")params.set("manual","1");if(by("training-all-sports").checked)params.set("all_sports","1");
    by("training-candidates").textContent="Loading recorded activities…";
    try{
      const data=await request("/api/training/items/"+encodeURIComponent(id)+"/suggestions?"+params);if(version!==candidateVersion||id!==selectedId)return;
      candidateData=data;
      if(candidateOffset>=data.total&&candidateOffset>0){candidateOffset=data.total?Math.floor((data.total-1)/data.limit)*data.limit:0;return loadCandidates();}
      const list=by("training-candidates");list.replaceChildren();
      if(!data.items.length){const p=document.createElement("p");p.className="small";p.textContent="No matching recordings. Try Search all dates, or complete this session manually.";list.append(p);}
      for(const activity of data.items){
        const row=document.createElement("article");row.className="training-candidate";
        const check=document.createElement("input");check.type="checkbox";check.setAttribute("aria-label","Select recording "+activity.id);check.disabled=!!activity.already_linked||!!item.skipped;
        check.onchange=()=>{check.checked?picked.set(activity.id,activity):picked.delete(activity.id);updateBundle();};
        const content=document.createElement("div"),title=document.createElement("h4");title.textContent=(activity.local_date?day(activity.local_date):"Unknown date")+" · "+sportName(activity.sport);content.append(title);
        const p=document.createElement("p");p.textContent=metrics.map(k=>format(k,activity[k])).join(" · ")+" · ID "+activity.id;content.append(p);
        const differences=document.createElement("p");differences.textContent=metrics.filter(k=>activity.differences[k]!=null).map(k=>metricNames[k]+": "+(activity.differences[k]>0?"+":activity.differences[k]<0?"−":"")+format(k,Math.abs(activity.differences[k]))+" vs target").join(" · ");content.append(differences);
        const reasons=document.createElement("p");reasons.textContent=activity.evidence.join(" · ");content.append(reasons);
        if(activity.sport_mismatch){const warning=document.createElement("p");warning.textContent="Different sport from the plan.";warning.className="training-warning";content.append(warning);}
        if(activity.already_linked){const owner=document.createElement("p");owner.textContent="Already linked to "+activity.already_linked.title+". Unlink it there first.";content.append(owner);const ownerButton=document.createElement("button");ownerButton.type="button";ownerButton.textContent="Open linked session";ownerButton.onclick=()=>openItem(activity.already_linked.item_id,activity.already_linked.week_start);content.append(ownerButton);}
        const open=document.createElement("button");open.type="button";open.textContent="Open track";open.onclick=()=>openTrack(activity.id);content.append(open);
        if(!activity.already_linked&&!activity.rejected){const reject=document.createElement("button");reject.type="button";reject.textContent="Reject suggestion";reject.onclick=()=>rejectCandidate(activity);content.append(reject);}
        const preview=document.createElement("div");preview.className="category-track-preview";const map=document.createElement("div");map.className="category-preview-map";map.setAttribute("role","img");map.setAttribute("aria-label","Route preview "+activity.id);map.textContent="Loading map preview…";
        preview.append(map);row.append(check,content,preview);list.append(row);window.trackPreviewUI?.observe(map,activity.id,()=>openTrack(activity.id));
      }
      by("training-candidate-page").textContent=data.total?(candidateOffset+1)+"–"+Math.min(candidateOffset+data.limit,data.total)+" of "+data.total:"No candidates";
      by("training-candidate-prev").disabled=!candidateOffset;by("training-candidate-next").disabled=candidateOffset+data.limit>=data.total;
    }catch(error){if(version===candidateVersion)by("training-candidates").textContent=error.message;}
  }
  function updateBundle(){
    const recordings=[...(item?.activities || []),...picked.values()];
    by("training-link").disabled=!picked.size||!!item?.skipped||busy;
    if(!picked.size){by("training-link-summary").textContent="Select recordings to compare their combined totals.";return;}
    by("training-link-summary").textContent=picked.size+" selected · Combined with existing recordings: "+metrics.map(key=>{const values=recordings.map(a=>a[key]).filter(v=>v!=null);const total=values.length?values.reduce((sum,v)=>sum+v,0):null;return format(key,total)+(item[key]!=null?" / "+format(key,item[key])+" planned":"")+(values.length<recordings.length?" (partial data)":"");}).join(" · ");
  }
  async function linkActivities(ids){if(!item?.id||!mustSave())return;await mutate("/api/training/items/"+encodeURIComponent(item.id)+"/activities","PUT",{revision:item.revision,activity_ids:ids},"Recordings updated. Completion and totals have been refreshed.");}
  async function rejectCandidate(activity){
    if(!mustSave())return;busy=true;
    try{await request("/api/training/items/"+encodeURIComponent(item.id)+"/rejections","POST",{revision:item.revision,activity_id:activity.id,signature:activity.signature});await selectItem(item.id,{navigate:false,guard:false});message("Suggestion rejected until its matching evidence changes.");}
    catch(error){message(error.message);}finally{busy=false;updateBundle();}
  }
  async function copy(source){
    if(!mustSave()||!weekData)return;
    const iid=source==="item"?item?.id:null;const target=monday(by(source==="item"?"training-copy-item-date":"training-copy-week-date").value);
    if(!target){message("Choose a target week.");return;}
    busy=true;
    try{
      const data=await request(iid?"/api/training/items/"+encodeURIComponent(iid)+"/copy":"/api/training/weeks/"+week+"/copy","POST",{week_start:target,...(iid?{revision:item.revision}:{source_revisions:Object.fromEntries(weekData.items.map(s=>[s.id,s.revision]))})});
      busy=false;await navigateWeek(data.week_start,data.copied[0] || null);message(data.copied.length+" independent sessions copied.");
    }catch(error){message(error.message);}finally{busy=false;}
  }
  async function show(){if(!weekData||!dirty)await loadWeek();}
  function hide(){++candidateVersion;window.trackPreviewUI?.reset();}
  function navigationState(){return {week,itemId:selectedId,scrollTop:document.querySelector("main").scrollTop};}
  function restoreNavigation(state={}){week=/^\d{4}-\d{2}-\d{2}$/.test(state.week || "")?monday(state.week):null;selectedId=typeof state.itemId==="string"?state.itemId:null;restoreScroll=Number.isFinite(state.scrollTop)?Math.max(0,state.scrollTop):0;dirty=false;}
  function openItem(id,targetWeek){
    if(!allowChange())return;
    if(!by("training").hidden)return navigateWeek(targetWeek,id);
    const before={week,selectedId};week=targetWeek;selectedId=id;
    if(!switchView("training")){week=before.week;selectedId=before.selectedId;}
  }
  async function showTrackLink(id){
    const version=++trackVersion,mount=by("track-training-content");mount.textContent="Loading training link…";
    try{
      const data=await request("/api/track/"+encodeURIComponent(id)+"/training");if(version!==trackVersion)return;
      mount.replaceChildren();const text=document.createElement("p"),button=document.createElement("button");button.type="button";
      if(data.item){const session=data.item;text.textContent=session.title+" · "+session.status+" · "+(session.scheduled_date?day(session.scheduled_date):"Flexible week of "+day(session.week_start))+". "+metrics.filter(k=>session[k]!=null).map(k=>format(k,session.actual[k])+" / "+format(k,session[k])+" planned").join(" · ");button.textContent="Open planned session";button.onclick=()=>openItem(session.id,session.week_start);}
      else{text.textContent="No planned training linked to this recording.";button.textContent="Open training calendar";button.onclick=()=>switchView("training");}
      mount.append(text,button);
    }catch(error){if(version===trackVersion)mount.textContent=error.message;}
  }
  by("training-new").onclick=()=>newItem(weekData?.today&&monday(weekData.today)===week?weekData.today:week);
  by("training-new-flex").onclick=()=>newItem(null);
  by("training-prev").onclick=()=>week&&navigateWeek(shift(week,-7));by("training-next").onclick=()=>week&&navigateWeek(shift(week,7));
  by("training-today").onclick=()=>{if(weekData)navigateWeek(monday(weekData.today));};
  by("training-week").onchange=event=>{if(event.target.value)navigateWeek(monday(event.target.value));};
  by("training-refresh").onclick=()=>{if(allowChange())loadWeek();};
  by("training-close").onclick=()=>{if(allowChange()){++itemVersion;selectedId=null;item=null;by("training-detail").hidden=true;hide();window.navigationUI?.trainingChanged(week,null);renderWeek();}};
  by("training-form").addEventListener("input",()=>dirty=true);by("training-form").addEventListener("change",()=>dirty=true);
  by("training-flex").onchange=updateScheduling;
  by("training-sport").onchange=()=>renderLabels(chosenLabels());
  by("training-form").onsubmit=event=>{event.preventDefault();const url="/api/training/items"+(item?.id?"/"+encodeURIComponent(item.id):"");return mutate(url,item?.id?"PUT":"POST",payload(),"Training session saved.");};
  by("training-discard").onclick=()=>{if(!allowChange())return;if(item?.id)selectItem(item.id,{navigate:false,guard:false});else newItem(by("training-flex").checked?null:by("training-date").value);};
  by("training-complete").onclick=()=>updateItem({manual_completed:!item.manual_completed});by("training-skip").onclick=()=>updateItem({skipped:!item.skipped,manual_completed:false});
  for(const [id,direction] of [["training-up",-1],["training-down",1]])by(id).onclick=()=>{if(item?.id&&mustSave())mutate("/api/training/items/"+encodeURIComponent(item.id)+"/order","POST",{revision:item.revision,direction},"Session order updated.");};
  by("training-delete").onclick=async()=>{
    if(!item?.id||!mustSave()||!window.confirm("Delete this planned session? Recorded activities will be kept."))return;
    busy=true;try{await request("/api/training/items/"+encodeURIComponent(item.id),"DELETE",{revision:item.revision});busy=false;selectedId=null;item=null;by("training-detail").hidden=true;window.navigationUI?.trainingChanged(week,null);await loadWeek();message("Planned session deleted. Recorded activities are preserved.");}catch(error){message(error.message);}finally{busy=false;}
  };
  by("training-copy-week-form").onsubmit=event=>{event.preventDefault();return copy("week");};by("training-copy-item-form").onsubmit=event=>{event.preventDefault();return copy("item");};
  by("training-search-form").onsubmit=event=>{event.preventDefault();candidateOffset=0;loadCandidates();};
  by("training-match-mode").onchange=()=>{candidateOffset=0;loadCandidates();};by("training-all-sports").onchange=()=>{candidateOffset=0;loadCandidates();};
  by("training-candidate-prev").onclick=()=>{candidateOffset=Math.max(0,candidateOffset-20);loadCandidates();};by("training-candidate-next").onclick=()=>{candidateOffset+=20;loadCandidates();};
  by("training-link").onclick=()=>linkActivities([...(item?.activities || []).map(a=>a.id),...picked.keys()]);
  window.addEventListener("beforeunload",event=>{if(dirty){event.preventDefault();event.returnValue="";}});
  async function afterImport(result){
    if(by("training").hidden)return;
    if(dirty||busy||!result.created.length){await loadWeek({loadSelection:false});return;}
    const first=result.created[0];await navigateWeek(first.week_start,first.id);
  }
  return {show,hide,openItem,showTrackLink,navigationState,restoreNavigation,allowNavigate:()=>allowChange(),
    importContext:()=>({week,categories:weekData?.categories || [],sports:weekData?.sports || []}),canImport:mustSave,afterImport};
})();
