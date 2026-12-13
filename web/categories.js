"use strict";
window.categoryUI=(()=>{
  const by=id=>document.getElementById(id),dimensions=["purpose","session","intensity"];
  let defs=[],settings=null,mode="pending",offset=0,page=null,poll=null,pageVersion=0,restoreScroll=null;
  let trackId=null,trackVersion=0,trackDirty=false,trackSaving=false,lastCompleted=null,bulkItems=null,trackPoll=null;
  const checked=new Set();
  function message(text){by("category-message").textContent=text;by("category-message").hidden=!text;}
  async function request(path,method="GET",body){
    const response=await fetch(path,{method,headers:body?{"Content-Type":"application/json"}:{},body:body?JSON.stringify(body):undefined});
    const data=await response.json();if(!response.ok)throw Error(data.error || "Category request failed.");return data;
  }
  function names(labels){return labels.map(id=>defs.find(d=>d.id===id)?.name || id).join(", ") || "Uncategorized";}
  function badges(container,categories){container.replaceChildren();for(const c of categories){const badge=document.createElement("span");badge.className="category-badge";badge.textContent=c.name;container.append(badge);}}
  function populateFilters(){
    for(const id of ["tracks-category","summary-category"]){
      const select=by(id),old=select.value;select.replaceChildren(new Option("All categories","all"),new Option("Uncategorized","uncategorized"));
      const available=new Map(defs.map(d=>[d.id,d]));
      for(const activity of activities)for(const c of activity.categories || [])available.set(c.id,c);
      for(const d of [...available.values()].sort((a,b)=>a.name.localeCompare(b.name)))select.add(new Option(d.name+(d.archived?" (archived)":""),d.id));
      if([...select.options].some(o=>o.value===old))select.value=old;
    }
  }
  async function changed(){await reloadActivities();if(!by("categories").hidden)await loadPage();}
  function assignment(data,suggestions){
    const labels=new Set(data.labels),reviewed=new Set(data.reviewed);
    for(const suggestion of suggestions){
      const dimension=suggestion.dimension;
      if(dimension!=="session")for(const id of [...labels])if(defs.find(d=>d.id===id)?.dimension===dimension)labels.delete(id);
      labels.add(suggestion.category_id);
      // Accepting one session label must not implicitly reject its sibling suggestions.
      const remaining=dimension==="session" && data.suggestions.some(s=>s.dimension==="session"&&!labels.has(s.category_id)&&!suggestions.some(chosen=>chosen.category_id===s.category_id));
      if(!remaining)reviewed.add(dimension);
    }
    return {revision:data.revision,labels:[...labels],reviewed:[...reviewed]};
  }
  function hasConflict(suggestions){return ["purpose","intensity"].some(d=>suggestions.filter(s=>s.dimension===d).length>1);}
  function editor(container,data,activity,onSaved,onDirty=()=>{}){
    container.replaceChildren();
    const form=document.createElement("form");form.className="category-editor";
    const status=document.createElement("p");status.className="category-editor-status";status.setAttribute("role","status");
    const groups={};let busy=false;
    const complete=dimensions.every(d=>data.reviewed.includes(d));
    const reviewState=document.createElement("p");reviewState.className="category-review-state";reviewState.dataset.complete=String(complete);
    reviewState.textContent=complete?"Activity confirmed · all three groups reviewed":data.reviewed.length+" of 3 groups reviewed";
    const suggestions=document.createElement("section");suggestions.className="category-suggestions-first";
    const suggestionTitle=document.createElement("h3");suggestionTitle.textContent="1. Review suggestions";
    suggestions.append(suggestionTitle);
    if(!data.suggestions.length){const note=document.createElement("p");note.className="small";note.textContent=complete?"Review complete. You can still adjust the labels below.":"No suggestions left. Check the selected labels below and confirm the activity when ready.";suggestions.append(note);}
    for(const [dimension,learning] of Object.entries(data.analysis?.learning || {})){
      if(learning.status?.startsWith("insufficient")||learning.status==="conflicting_duplicates"){
        const note=document.createElement("p");note.className="small";note.textContent=dimension[0].toUpperCase()+dimension.slice(1)+": "+learning.reason;suggestions.append(note);
      }
    }
    container.append(reviewState,suggestions);
    const manualTitle=document.createElement("h3");manualTitle.textContent="2. Check your categories";
    const fields=document.createElement("div");fields.className="category-fields";form.append(manualTitle,fields);
    const available=data.definitions || defs;
    for(const dimension of dimensions){
      const fieldset=document.createElement("fieldset"),legend=document.createElement("legend");legend.textContent=dimension[0].toUpperCase()+dimension.slice(1);fieldset.append(legend);
      const choices=available.filter(d=>d.dimension===dimension && ((!d.archived && (!d.sport || d.sport===activity?.sport)) || data.labels.includes(d.id)));
      let controls;
      if(dimension==="session"){
        controls=[];const checks=document.createElement("div");checks.className="category-checks";
        for(const d of choices){const label=document.createElement("label"),input=document.createElement("input");input.type="checkbox";input.value=d.id;input.checked=data.labels.includes(d.id);label.append(input,document.createTextNode(d.name+(d.archived?" (archived)":"")));checks.append(label);controls.push(input);}
        fieldset.append(checks);
      }else{
        const select=document.createElement("select");select.setAttribute("aria-label",dimension);select.add(new Option("Unknown / unassigned",""));
        for(const d of choices)select.add(new Option(d.name+(d.archived?" (archived)":""),d.id));
        select.value=data.labels.find(id=>choices.some(d=>d.id===id)) || "";fieldset.append(select);controls=[select];
      }
      const reviewLabel=document.createElement("label");reviewLabel.className="category-review-check";
      const review=document.createElement("input");review.type="checkbox";review.checked=data.reviewed.includes(dimension);
      reviewLabel.append(review,document.createTextNode("This group is fully reviewed"));fieldset.append(reviewLabel);
      for(const control of controls)control.onchange=()=>{review.checked=false;onDirty();};review.onchange=onDirty;
      groups[dimension]={controls,review};fields.append(fieldset);
    }
    const save=document.createElement("button");save.type="submit";save.textContent="Save categories";
    const confirm=document.createElement("button");confirm.type="button";confirm.className="primary";confirm.textContent=complete?"Activity confirmed":"Confirm activity";confirm.disabled=complete;
    const clear=document.createElement("button");clear.type="button";clear.textContent="Clear labels and review";
    const reload=document.createElement("button");reload.type="button";reload.textContent="Reload / discard edits";
    const actions=document.createElement("div");actions.className="category-editor-actions";actions.append(save,confirm);
    const secondary=document.createElement("div");secondary.className="category-editor-secondary";secondary.append(reload,clear);
    const hint=document.createElement("p");hint.className="small";hint.textContent="Save keeps your edits and leaves review open. Confirm activity finishes all three groups using the selected labels and dismisses any remaining suggestions.";
    const finishTitle=document.createElement("h3");finishTitle.textContent="3. Save or confirm";
    form.append(finishTitle,hint,actions,status,secondary);container.append(form);
    async function persist(payload){
      if(busy)return;busy=true;if(container===by("track-category-editor"))trackSaving=true;
      const controls=[...container.querySelectorAll("input,select,button")];
      controls.forEach(c=>c.disabled=true);status.textContent="Saving…";
      try{
        const saved=await request("/api/track/"+encodeURIComponent(data.activity_id)+"/categories","PUT",payload);
        const finished=dimensions.every(d=>saved.reviewed.includes(d));
        saved.feedback=finished?"Activity confirmed. Your completed review is available for learning.":payload.action==="reject"?"Suggestion rejected. You can continue reviewing.":payload.action==="clear"?"Labels and review cleared.":"Categories saved. You can continue reviewing or confirm the activity.";
        await onSaved(true,saved);
      }
      catch(error){status.textContent=error.message;}
      finally{busy=false;trackSaving=false;controls.forEach(c=>c.disabled=false);}
    }
    function selection(finish=false){
      const labels=[],reviewed=[];
      for(const dimension of dimensions){const group=groups[dimension];if(finish||group.review.checked)reviewed.push(dimension);
        for(const control of group.controls)if((control.type==="checkbox"?control.checked:true)&&control.value)labels.push(control.value);}
      return {revision:data.revision,labels,reviewed};
    }
    form.onsubmit=event=>{event.preventDefault();return persist(selection());};
    confirm.onclick=()=>persist(selection(true));
    form.addEventListener("change",()=>{confirm.disabled=false;confirm.textContent="Confirm activity";status.textContent="Unsaved changes";});
    clear.onclick=()=>persist({revision:data.revision,action:"clear"});reload.onclick=()=>onSaved(false).catch(error=>status.textContent=error.message);
    status.textContent=data.feedback || (complete?"Activity confirmed. Your completed review is available for learning.":"Choose suggestions, adjust labels, then save or confirm the activity.");
    if(data.job.error)status.textContent+=" Analysis: "+data.job.error;
    for(const suggestion of data.suggestions || []){
      const card=document.createElement("div");card.className="category-suggestion";
      const title=document.createElement("strong");title.textContent=available.find(d=>d.id===suggestion.category_id)?.name || suggestion.category_id;card.append(title);
      const list=document.createElement("ul");
      for(const evidence of suggestion.evidence){const li=document.createElement("li");li.textContent=evidence.reason;list.append(li);
        for(const neighbor of evidence.neighbors || []){const link=document.createElement("button");link.type="button";link.textContent=date(neighbor.start_time)+" · "+neighbor.activity_id+(neighbor.has_label?" · supports label":" · different label");if(neighbor.similarity_distance!=null)link.title="Similarity distance: "+neighbor.similarity_distance+" · Vote weight: "+Math.round((neighbor.vote_weight || 0)*100)+"%";link.onclick=()=>{if(switchView("tracks"))showTrack(neighbor.activity_id);};li.append(link);}}
      const accept=document.createElement("button");accept.type="button";accept.textContent="Accept suggestion";accept.onclick=()=>persist(assignment(data,[suggestion]));
      const reject=document.createElement("button");reject.type="button";reject.textContent="Reject";reject.onclick=()=>persist({revision:data.revision,action:"reject",category_id:suggestion.category_id,signature:suggestion.signature});
      card.append(list,accept,reject);suggestions.append(card);
    }
    if(data.analysis){
      const detail=document.createElement("details");detail.className="category-training";
      const summary=document.createElement("summary");summary.textContent="Training evidence and learning status";detail.append(summary);
      const analysis=data.analysis,training=analysis.training,zones=analysis.zones,lines=[];
      lines.push(zones.status==="available" ? "Intensity source: "+zones.source+" · coverage "+Math.round(zones.coverage*100)+"%" : zones.reason);
      if(zones.seconds)lines.push(zones.seconds.map((s,i)=>"Z"+(i+1)+": "+Math.round(s/60)+" min").join(" · "));
      lines.push("Source records: "+training.record_count+" · Recorded laps: "+training.laps.length);
      for(const [dimension,learning] of Object.entries(analysis.learning || {}))lines.push(dimension+": "+(learning.status==="same_recording"||learning.status==="conflicting_duplicates"?"":learning.reviewed_examples+" independent reviewed examples, "+(learning.similar_examples || 0)+" comparable ("+learning.minimum+" required for learning). ")+(learning.reason || ""));
      lines.push(...(training.warnings || []));
      for(const text of lines){const p=document.createElement("p");p.className="small";p.textContent=text;detail.append(p);}
      if(training.laps.length){const p=document.createElement("p");p.className="small";p.textContent=training.laps.map((l,i)=>"Lap "+(i+1)+": "+Math.round((l.duration_s||0)/60)+" min · "+(l.intensity||"no intensity marker")+" · "+(l.trigger||"unknown trigger")).join("; ");detail.append(p);}
      container.append(detail);
    }
  }
  async function loadTrackCategories(id){
    clearTimeout(trackPoll);
    const version=++trackVersion;trackId=id;trackDirty=false;by("track-category-editor").textContent="Loading categories…";
    try{
      const data=await request("/api/track/"+encodeURIComponent(id)+"/categories");if(version!==trackVersion)return;
      defs=data.definitions;populateFilters();
      if(["pending","processing"].includes(data.job.status))pollTrack(id,version);
      badges(by("track-category-badges"),defs.filter(d=>data.labels.includes(d.id)));
      editor(by("track-category-editor"),data,activities.find(a=>a.id===id),async(refresh=true,saved=null)=>{if(trackId!==id)return;trackDirty=false;await loadTrackCategories(id);if(refresh)await changed();if(saved?.feedback&&trackId===id){const status=by("track-category-editor").querySelector(".category-editor-status");if(status)status.textContent=saved.feedback;}},()=>trackDirty=true);
    }catch(error){if(version===trackVersion)by("track-category-editor").textContent=error.message;}
  }
  function pollTrack(id,version){
    clearTimeout(trackPoll);trackPoll=setTimeout(async()=>{
      if(version!==trackVersion || by("tracks").hidden)return;
      if(trackDirty||trackSaving){pollTrack(id,version);return;}
      try{
        const data=await request("/api/track/"+encodeURIComponent(id)+"/categories");
        if(version!==trackVersion)return;
        if(trackDirty||trackSaving){pollTrack(id,version);return;}
        if(["pending","processing"].includes(data.job.status)){pollTrack(id,version);return;}
        await loadTrackCategories(id);await reloadActivities();
      }catch(error){if(version===trackVersion)pollTrack(id,version);}
    },4000);
  }
  function refreshTrack(id){if(id===trackId&&!trackDirty&&!trackSaving)loadTrackCategories(id);}
  function renderReviewLabels(container,activity){
    container.replaceChildren();
    for(const [title,items,suggested] of [["Confirmed",activity.categories || [],false],["Suggested",activity.suggestions.map(s=>defs.find(d=>d.id===s.category_id)).filter(Boolean),true]]){
      if(!items.length)continue;
      const line=document.createElement("div");line.className="category-label-line";
      const caption=document.createElement("span");caption.textContent=title;
      const tags=document.createElement("div");tags.className="category-badges";badges(tags,items);
      if(suggested)tags.querySelectorAll(".category-badge").forEach(b=>b.classList.add("suggested"));
      line.append(caption,tags);container.append(line);
    }
    if(dimensions.every(d=>(activity.reviewed || []).includes(d))){const note=document.createElement("p");note.className="category-review-state";note.dataset.complete="true";note.textContent="Activity confirmed";container.append(note);}
    if(!activity.suggestions.length){
      const note=document.createElement("p");note.className="small";
      note.textContent=activity.job.status==="not_analyzed"?"Not analyzed yet · add labels manually or run activity analysis.":activity.categories?.length?"No remaining suggestions to review.":"No labels assigned · "+activity.job.status.replaceAll("_"," ");
      container.append(note);
    }
  }
  async function loadPage(){
    const version=++pageVersion;const data=await request("/api/categories/review?mode="+(mode==="all"?"all":"pending")+"&offset="+offset);
    if(version!==pageVersion)return;
    if(offset>=data.total && offset>0){offset=data.total?Math.floor((data.total-1)/data.limit)*data.limit:0;return loadPage();}
    window.trackPreviewUI?.reset();
    page=data;checked.clear();bulkItems=null;by("category-bulk-confirm").hidden=true;by("category-select-all").checked=false;
    const list=by("category-review-list");list.replaceChildren();
    by("category-review-count").textContent=data.total.toLocaleString()+" activities";
    by("category-review-title").textContent=mode==="all"?"Your activity categories":"Suggestions to review";
    by("category-review-description").textContent=mode==="all"?"Browse confirmed labels or open an activity to refine its categories.":"Accept what fits, refine what doesn't. Your confirmed labels always stay yours.";
    selectionChanged();
    if(!data.items.length){
      const empty=document.createElement("div");empty.className="category-empty";
      const title=document.createElement("h3"),note=document.createElement("p");
      title.textContent=mode==="all"?"Your activities will appear here":"Nothing waiting for review";
      note.textContent=mode==="all"?"Import your recorded activities to start adding sporting categories.":"Analyze your existing activities to generate suggestions. If analysis is already complete, you're all caught up.";
      empty.append(title,note);list.append(empty);
    }
    for(const activity of data.items){
      const row=document.createElement("article");row.className="category-row";
      const check=document.createElement("input");check.type="checkbox";check.setAttribute("aria-label","Select "+activity.id);check.onchange=()=>{row.dataset.selected=String(check.checked);check.checked?checked.add(activity.id):checked.delete(activity.id);bulkItems=null;by("category-bulk-confirm").hidden=true;selectionChanged();};
      const content=document.createElement("div"),heading=document.createElement("div");heading.className="category-row-heading";
      const open=document.createElement("button");open.type="button";open.className="category-open-track";open.textContent=date(activity.start_time);open.setAttribute("aria-label","Open activity "+activity.id);open.onclick=()=>{if(switchView("tracks"))showTrack(activity.id);};
      const sport=document.createElement("span");sport.className="category-sport-chip";sport.textContent=sportName(activity.sport);heading.append(open,sport);
      const meta=document.createElement("p");meta.className="category-activity-meta";
      for(const text of [km(activity.distance_m),hours(activity.duration_s),"ID "+activity.id]){const span=document.createElement("span");span.textContent=text;meta.append(span);}
      const labelLines=document.createElement("div");
      renderReviewLabels(labelLines,activity);
      const details=document.createElement("details"),summary=document.createElement("summary"),mount=document.createElement("div");summary.textContent="Review / edit categories";details.append(summary,mount);
      async function refreshEditor(refresh=true,saved=null){
        const detail=saved || await request("/api/track/"+encodeURIComponent(activity.id)+"/categories");
        if(!mount.isConnected)return;
        Object.assign(activity,{revision:detail.revision,labels:detail.labels,reviewed:detail.reviewed,
          suggestions:detail.suggestions,job:detail.job,categories:detail.definitions.filter(d=>detail.labels.includes(d.id))});
        renderReviewLabels(labelLines,activity);
        editor(mount,detail,activity,refreshEditor);
        // Refresh the summary without rebuilding rows, maps, or open editors.
        if(refresh){
          try{await reloadActivities();}
          catch(error){message("Categories saved, but the activity summary could not refresh. Use Refresh to retry.");}
        }
      }
      details.ontoggle=async()=>{
        if(!details.open||mount.childElementCount)return;mount.textContent="Loading…";
        try{await refreshEditor(false);}
        catch(error){mount.textContent=error.message;}
      };
      const overview=document.createElement("div");overview.className="category-row-overview";
      const facts=document.createElement("div");facts.className="category-row-facts";facts.append(heading,meta,labelLines);
      const preview=document.createElement("div");preview.className="category-track-preview";
      const map=document.createElement("div");map.className="category-preview-map";map.setAttribute("role","img");map.setAttribute("aria-label","Map preview of activity "+activity.id);map.textContent="Loading map preview…";
      const openPreview=document.createElement("button");openPreview.type="button";openPreview.className="category-preview-open";openPreview.textContent="Open track ↗";
      const openTrack=()=>{if(switchView("tracks"))showTrack(activity.id);};openPreview.onclick=openTrack;
      preview.append(map,openPreview);
      const review=document.createElement("div");review.className="category-row-review";review.append(labelLines,details);
      facts.replaceChildren(heading,meta);overview.append(facts,review,preview);content.append(overview);row.append(check,content);list.append(row);
      window.trackPreviewUI?.observe(map,activity.id,openTrack);
    }
    by("category-page").textContent=data.total?(offset+1)+"–"+Math.min(offset+data.limit,data.total)+" of "+data.total:"No matching activities";
    by("category-prev").disabled=offset===0;by("category-next").disabled=offset+data.limit>=data.total;
    if(restoreScroll!==null){document.querySelector("main").scrollTop=restoreScroll;restoreScroll=null;}
  }
  function renderLabels(){
    const list=by("category-label-list");list.replaceChildren();
    const descriptions={purpose:"Why you went out",session:"The character of your training",intensity:"How hard the session was"};
    for(const dimension of dimensions){
      const group=document.createElement("section");group.className="category-label-group";
      const header=document.createElement("header"),title=document.createElement("h3"),description=document.createElement("p");
      const labels=defs.filter(d=>d.dimension===dimension);
      title.textContent=dimension[0].toUpperCase()+dimension.slice(1)+" · "+labels.length;description.textContent=descriptions[dimension];header.append(title,description);group.append(header);
      for(const d of labels){
        const form=document.createElement("form");form.className="category-label-row";form.dataset.archived=String(!!d.archived);
        const name=document.createElement("input");name.type="text";name.value=d.name;name.required=true;name.maxLength=80;name.setAttribute("aria-label",d.name+" category name");
        const info=document.createElement("span");info.className="category-label-sport";info.textContent=d.sport?sportName(d.sport):"All sports";
        const archiveLabel=document.createElement("label");archiveLabel.className="category-archive-control";
        const archive=document.createElement("input");archive.type="checkbox";archive.checked=!!d.archived;archiveLabel.append(archive,document.createTextNode("Archived"));
        const save=document.createElement("button");save.type="submit";save.textContent="Save";
        form.append(name,info,archiveLabel,save);form.onsubmit=async event=>{event.preventDefault();save.disabled=true;
          try{await request("/api/categories/"+encodeURIComponent(d.id),"PUT",{...d,name:name.value,archived:archive.checked});await refreshDefinitions();await changed();message("Label saved.");}
          catch(error){message(error.message);}finally{save.disabled=false;}};group.append(form);
      }
      list.append(group);
    }
  }
  async function refreshDefinitions(){
    defs=await request("/api/categories");renderLabels();populateFilters();
    by("category-bulk-label").replaceChildren();for(const d of defs.filter(d=>!d.archived))by("category-bulk-label").add(new Option(d.name+(d.sport?" · "+sportName(d.sport):""),d.id));
    by("category-sports").replaceChildren(...[...new Set(["running","cycling","walking","swimming","ski_touring","cross_country_skating",...activities.map(a=>a.sport).filter(Boolean)])].map(value=>new Option(value,value)));
  }
  function zoneRow(profile={sport:"running",effective_date:"2000-01-01",preferred_source:"heart_rate"}){
    const row=document.createElement("div");row.className="category-zone";
    row.innerHTML='<header><h3>Zone profile</h3><button type="button">Remove</button></header><div class="category-zone-fields"><label>Sport<input data-zone="sport" list="category-sports" required></label><label>Effective from<input data-zone="effective_date" type="date" required></label><label>Preferred source<select data-zone="preferred_source"><option value="heart_rate">Heart rate</option><option value="power">Power</option></select></label></div><div class="category-zone-boundaries"><label>Heart rate · BPM<input data-zone="heart_rate" placeholder="Four values, comma separated"><span class="small">Starts of Zones 2, 3, 4, and 5.</span></label><label>Power · watts<input data-zone="power" placeholder="Optional: four values"><span class="small">Configure both sources to allow a fallback.</span></label></div>';
    for(const key of ["sport","effective_date","preferred_source","heart_rate","power"])row.querySelector('[data-zone="'+key+'"]').value=Array.isArray(profile[key])?profile[key].join(", "):(profile[key] || "");
    const sport=row.querySelector('[data-zone="sport"]');
    const title=()=>row.querySelector("h3").textContent=(sport.value?sportName(sport.value)+" · ":"")+"Zone profile";
    sport.addEventListener("input",title);title();
    row.querySelector("button").onclick=()=>row.remove();by("category-zone-list").append(row);
  }
  async function loadSettings(){settings=await request("/api/category-settings");by("category-timezone").value=settings.timezone;by("category-zone-list").replaceChildren();settings.profiles.forEach(zoneRow);}
  async function progress(){
    const data=await request("/api/category-analysis"),c=data.counts;
    by("category-progress").textContent=data.total?data.total.toLocaleString()+" queued of "+data.library_total.toLocaleString()+" activities":"Your library has "+data.library_total.toLocaleString()+" activities. Analyze them to start receiving suggestions.";
    for(const [id,value] of [["category-stat-completed",c.completed||0],["category-stat-active",c.processing||0],["category-stat-pending",c.pending||0],["category-stat-failed",c.failed||0]])by(id).textContent=value.toLocaleString();
    by("category-stat-failed").dataset.failed=String(!!c.failed);
    by("category-analysis-progress").max=Math.max(1,data.total);by("category-analysis-progress").value=(c.completed||0)+(c.failed||0);
    by("category-analysis-progress").setAttribute("aria-valuetext",((c.completed||0)+(c.failed||0))+" of "+data.total+" queued activities processed, including "+(c.failed||0)+" failed");
    by("category-retry").disabled=!c.failed;
    by("category-failures").textContent=data.failures.map(f=>f.activity_id+": "+f.error).join(" · ");by("category-failures").hidden=!data.failures.length;
    const changedCount=lastCompleted!==null&&lastCompleted!==(c.completed||0);lastCompleted=c.completed||0;
    // Do not discard an open editor or a bulk preview while results arrive.
    if(changedCount&&!checked.size&&!by("category-review-list").querySelector("details[open]")&&["pending","all"].includes(mode))await loadPage();
    if(changedCount && !(c.pending || c.processing))await reloadActivities();
  }
  async function show(){
    clearTimeout(poll);
    try{await Promise.all([refreshDefinitions(),loadSettings()]);await loadPage();await progress();}
    catch(error){message(error.message);}
    schedulePoll();
  }
  function schedulePoll(){clearTimeout(poll);poll=setTimeout(async()=>{if(by("categories").hidden)return;try{await progress();}catch(error){message(error.message);}schedulePoll();},4000);}
  for(const button of document.querySelectorAll("[data-category-tab]"))button.onclick=async()=>{
    window.navigationUI?.categoryChanged(button.dataset.categoryTab,0);
    mode=button.dataset.categoryTab;offset=0;checked.clear();bulkItems=null;by("category-bulk-confirm").hidden=true;
    document.querySelectorAll("[data-category-tab]").forEach(b=>b.setAttribute("aria-pressed",String(b===button)));
    by("category-review-panel").hidden=!["pending","all"].includes(mode);by("category-label-panel").hidden=mode!=="labels";by("category-zone-panel").hidden=mode!=="zones";
    if(!by("category-review-panel").hidden)try{await loadPage();}catch(error){message(error.message);}
  };
  by("category-refresh").onclick=()=>{checked.clear();show();};
  for(const [id,action] of [["category-analyze","analyze"],["category-recalculate","recalculate"],["category-retry","retry"]])by(id).onclick=async()=>{
    by(id).disabled=true;try{await request("/api/category-analysis","POST",{action});await progress();message("Work queued. Processing uses local source files; no Garmin requests are made.");}catch(error){message(error.message);}finally{by(id).disabled=false;}
  };
  function changePage(direction){
    const next=Math.max(0,offset+direction*(page?.limit || 50));
    window.navigationUI?.categoryChanged(mode,next);offset=next;
    const main=document.querySelector("main");
    restoreScroll=Math.max(0,by("category-review-panel").getBoundingClientRect().top-main.getBoundingClientRect().top+main.scrollTop);
    loadPage().catch(e=>message(e.message));
  }
  by("category-prev").onclick=()=>changePage(-1);
  by("category-next").onclick=()=>changePage(1);
  function selectionChanged(){
    by("category-selection-count").textContent=checked.size?checked.size+" selected":"Select this page";
    by("category-bulk-preview").disabled=!checked.size;
    const total=page?.items.length || 0;
    by("category-select-all").checked=total>0&&checked.size===total;
    by("category-select-all").indeterminate=checked.size>0&&checked.size<total;
    by("category-select-all").disabled=!total;
  }
  by("category-select-all").onchange=event=>{const select=event.target.checked;document.querySelectorAll("#category-review-list > article > input").forEach(c=>{c.checked=select;c.dispatchEvent(new Event("change"));});};
  by("category-bulk-preview").onclick=()=>{
    const selected=(page?.items || []).filter(a=>checked.has(a.id));let skipped=0;bulkItems=[];
    for(const activity of selected){
      let suggestions=activity.suggestions;
      if(by("category-bulk-mode").value==="assign"){
        const d=defs.find(d=>d.id===by("category-bulk-label").value);
        if(!d||(d.sport&&d.sport!==activity.sport)){skipped++;continue;}
        suggestions=[{category_id:d.id,dimension:d.dimension}];
      }
      if(!suggestions.length||hasConflict(suggestions)){skipped++;continue;}
      bulkItems.push({id:activity.id,...assignment(activity,suggestions)});
    }
    by("category-bulk-description").textContent=bulkItems.length+" activities will be updated; "+skipped+" skipped (conflicting suggestions, no suggestions, or incompatible sport). "+bulkItems.map(a=>a.id+": "+names(a.labels)).join("; ");
    by("category-bulk-confirm").hidden=false;by("category-bulk-apply").disabled=!bulkItems.length;
  };
  for(const id of ["category-bulk-mode","category-bulk-label"])by(id).onchange=()=>{by("category-bulk-label-field").hidden=by("category-bulk-mode").value!=="assign";bulkItems=null;by("category-bulk-confirm").hidden=true;};
  by("category-bulk-cancel").onclick=()=>{bulkItems=null;by("category-bulk-confirm").hidden=true;};
  by("category-bulk-apply").onclick=async()=>{
    if(!bulkItems?.length)return;by("category-bulk-apply").disabled=true;
    try{const result=await request("/api/categories/bulk","POST",{items:bulkItems});const failures=result.results.filter(r=>r.status!==200);await changed();message((result.results.length-failures.length)+" saved. "+failures.map(r=>r.id+": "+r.error).join("; "));}
    catch(error){message(error.message);}finally{by("category-bulk-apply").disabled=false;}
  };
  by("category-create").onsubmit=async event=>{
    event.preventDefault();const form=event.target,button=form.querySelector("button");button.disabled=true;
    try{await request("/api/categories","POST",Object.fromEntries(new FormData(form)));form.reset();await refreshDefinitions();message("Label created.");}
    catch(error){message(error.message);}finally{button.disabled=false;}
  };
  by("category-zone-add").onclick=()=>zoneRow();
  by("category-zones-form").onsubmit=async event=>{
    event.preventDefault();if(!settings)return;const button=event.target.querySelector('[type="submit"]');button.disabled=true;
    try{
      const profiles=[...by("category-zone-list").children].map(row=>{
        const value=key=>row.querySelector('[data-zone="'+key+'"]').value.trim();
        const bounds=key=>value(key)?value(key).split(",").map(x=>Number(x.trim())):null;
        return {sport:value("sport"),effective_date:value("effective_date"),preferred_source:value("preferred_source"),heart_rate:bounds("heart_rate"),power:bounds("power")};
      });
      settings=await request("/api/category-settings","PUT",{revision:settings.settings_revision,timezone:by("category-timezone").value,profiles});message("Zones saved. Intensity suggestions are being updated.");
    }catch(error){message(error.message+" Use Refresh to reload settings if they changed elsewhere.");}finally{button.disabled=false;}
  };
  function navigationState(){return {mode,offset,scrollTop:document.querySelector("main").scrollTop};}
  function restoreNavigation(state={}){
    mode=["pending","all","labels","zones"].includes(state.mode)?state.mode:"pending";
    offset=Number.isFinite(state.offset)?Math.max(0,Math.floor(state.offset/50)*50):0;
    restoreScroll=Number.isFinite(state.scrollTop)?Math.max(0,state.scrollTop):0;
    document.querySelectorAll("[data-category-tab]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.categoryTab===mode)));
    by("category-review-panel").hidden=!["pending","all"].includes(mode);
    by("category-label-panel").hidden=mode!=="labels";by("category-zone-panel").hidden=mode!=="zones";
  }
  populateFilters();
  function allowNavigate(view){
    if(trackDirty&&view!=="tracks")return window.confirm("Discard unsaved category edits?") ? (trackDirty=false,true) : false;
    return true;
  }
  return {show,showTrack:loadTrackCategories,refreshTrack,populateFilters,allowNavigate,navigationState,restoreNavigation,hide:()=>window.trackPreviewUI?.reset()};
})();
