"use strict";
(()=>{
  const by=id=>document.getElementById(id),limit=1024*1024;
  let payload=null,token=null,busy=false,version=0;
  function status(text){by("training-import-status").textContent=text;by("training-import-status").hidden=!text;}
  function controls(){
    for(const id of ["training-import-preview","training-import-example","training-import-file","training-import-json"])by(id).disabled=busy;
    by("training-import-confirm").disabled=busy||!token;
  }
  function invalidate(){version++;payload=null;token=null;by("training-import-errors").replaceChildren();by("training-import-preview-table").replaceChildren();controls();}
  function changed(){invalidate();status("JSON changed. Preview again before importing.");}
  async function request(url,body){
    const response=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    const data=await response.json();if(!response.ok)throw Error(data.error || "JSON import failed.");return data;
  }
  function documentPayload(){
    const text=by("training-import-json").value.trim();
    if(!text)throw Error("Paste JSON or choose a .json file first.");
    if(new TextEncoder().encode(text).length>limit)throw Error("JSON must be no larger than 1 MiB.");
    let value;try{value=JSON.parse(text);}catch(error){throw Error("Invalid JSON: "+error.message);}
    let result;
    if(Array.isArray(value))result={sessions:value};
    else if(value&&typeof value==="object")result=Object.hasOwn(value,"sessions")?{...value}:{sessions:[value]};
    else throw Error("Use a session object, an array of sessions, or an object containing sessions.");
    delete result.preview_token;
    if(!Object.hasOwn(result,"week_start")){const week=window.trainingUI?.importContext().week;if(week)result.week_start=week;}
    return result;
  }
  function renderPreview(data){
    const errors=by("training-import-errors");errors.replaceChildren();
    if(data.errors.length){const list=document.createElement("ul");for(const error of data.errors){const li=document.createElement("li");li.textContent="Session "+error.row+": "+error.error;list.append(li);}errors.append(list);}
    const mount=by("training-import-preview-table");mount.replaceChildren();if(!data.rows.length)return;
    const table=document.createElement("table");table.innerHTML='<thead><tr><th>Session</th><th>Schedule</th><th>Targets</th><th>Categories</th><th>Import action</th></tr></thead>';
    const body=document.createElement("tbody");
    for(const row of data.rows){
      const tr=document.createElement("tr");
      const targets=[row.duration_s==null?null:(row.duration_s/60).toLocaleString()+" min",row.distance_m==null?null:(row.distance_m/1000).toLocaleString()+" km",row.ascent_m==null?null:row.ascent_m.toLocaleString()+" m ascent"].filter(Boolean).join(" · ");
      const action=row.action==="create"?"Add session":row.existing_id?"Skip · already planned":"Skip · duplicate of session "+row.duplicate_of_row;
      for(const value of [row.row+". "+row.title+" · "+sportName(row.sport),row.scheduled_date || "Flexible · week of "+row.week_start,targets || "No numeric targets",row.category_names.join(", ") || "None",action]){
        const cell=document.createElement("td");cell.textContent=value;tr.append(cell);
      }
      body.append(tr);
    }table.append(body);mount.append(table);
  }
  function ready(){
    if(!window.trainingUI?.canImport()){status("Save or discard the current session edits before importing JSON.");return false;}
    return true;
  }
  by("training-import-open").onclick=()=>{by("training-import-panel").hidden=false;by("training-import-json").focus();};
  by("training-import-close").onclick=()=>by("training-import-panel").hidden=true;
  by("training-import-json").addEventListener("input",changed);
  by("training-import-file").onchange=async event=>{
    const file=event.target.files?.[0];if(!file)return;
    invalidate();const current=version;
    if(file.size>limit){status("Choose a JSON file no larger than 1 MiB.");return;}
    try{const text=await file.text();if(current!==version)return;by("training-import-json").value=text;status("File loaded. Preview its sessions before importing.");}
    catch(error){if(current===version)status("Could not read the selected JSON file.");}
  };
  by("training-import-example").onclick=()=>{
    invalidate();const context=window.trainingUI?.importContext() || {};
    const start=context.week || (()=>{const value=new Date();value.setUTCDate(value.getUTCDate()-((value.getUTCDay()+6)%7));return value.toISOString().slice(0,10);})();
    const date=new Date(start+"T12:00:00Z");date.setUTCDate(date.getUTCDate()+1);
    const sport=(context.sports || []).includes("running")?"running":context.sports?.[0] || "running";
    const category=context.categories?.find(c=>c.id==="endurance"&&!c.archived&&(!c.sport||c.sport===sport));
    by("training-import-json").value=JSON.stringify({version:1,week_start:start,sessions:[
      {title:"Easy endurance session",sport,date:date.toISOString().slice(0,10),duration_minutes:45,distance_km:8,categories:category?[category.name]:[],notes:"Keep the effort comfortable."},
      {title:"Flexible session",sport,duration_minutes:30,notes:"Choose the day later."}]},null,2);
    status("Example inserted for the selected week. Adjust it, then preview.");
  };
  by("training-import-preview").onclick=async()=>{
    if(busy||!ready())return;invalidate();const current=version;
    try{
      const parsed=documentPayload();busy=true;controls();status("Validating sessions…");
      const data=await request("/api/training/import/preview",parsed);if(current!==version)return;
      renderPreview(data);payload=parsed;token=data.valid&&data.create_count?data.preview_token:null;
      status(data.errors.length?data.errors.length+" session errors must be fixed before importing.":data.create_count+" sessions ready to add · "+data.skip_count+" exact duplicates will be skipped.");
    }catch(error){status(error.message);token=null;}
    finally{busy=false;controls();}
  };
  by("training-import-confirm").onclick=async()=>{
    if(busy||!token||!payload||!ready())return;
    busy=true;controls();status("Importing planned sessions…");
    try{
      const result=await request("/api/training/import",{...payload,preview_token:token});token=null;
      status(result.created_count+" sessions imported · "+result.skipped_count+" duplicates skipped.");
      try{await window.trainingUI?.afterImport(result);}catch(error){status("Sessions imported. Refresh Training to see them in the calendar.");}
    }catch(error){token=null;status(error.message+" Preview again before retrying.");}
    finally{busy=false;controls();}
  };
})();
