"use strict";
window.activityEditUI=(()=>{
  const form=document.querySelector("#track-edit-form"),sport=document.querySelector("#track-edit-sport"),
    save=document.querySelector("#track-edit-save"),reset=document.querySelector("#track-edit-reset"),
    status=document.querySelector("#track-edit-status"),source=document.querySelector("#track-edit-source");
  let selected=null,metadata=null,version=0,saving=false;
  function controls(){
    sport.disabled=saving||!metadata;
    save.disabled=saving||!metadata||sport.value===(metadata.sport||"");
    reset.hidden=!metadata?.sport_edited;reset.disabled=saving||!metadata?.sport_edited;
  }
  function render(data){
    metadata=data;sport.replaceChildren();
    if(!data.sport)sport.add(new Option("Unspecified",""));
    for(const value of data.sports)sport.add(new Option(sportName(value),value));
    sport.value=data.sport||"";
    source.textContent="File activity type: "+sportName(data.source_sport)+". Corrections stay in this library and survive reimports.";
    controls();
  }
  async function show(id){
    const token=++version;selected=id;metadata=null;sport.replaceChildren();controls();
    source.textContent="";status.textContent="Loading activity details…";
    try{
      const data=await getJSON("/api/track/"+encodeURIComponent(id)+"/metadata");
      if(token!==version)return;
      render(data);status.textContent="Choose an activity type and save.";
    }catch(error){if(token===version)status.textContent="Could not load activity editing details. Select the track again to retry.";}
  }
  async function persist(resetToFile=false){
    if(saving||!metadata)return;
    const id=selected,token=version,payload={sport_revision:metadata.sport_revision};
    if(resetToFile)payload.reset=true;else payload.sport=sport.value;
    saving=true;controls();status.textContent="Saving activity type…";
    try{
      const response=await fetch("/api/track/"+encodeURIComponent(id)+"/metadata",{
        method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      const data=await response.json();
      if(!response.ok){
        if(response.status===409&&token===version){await show(id);if(selected===id)status.textContent=data.error;return;}
        throw Error(data.error||"Could not save the activity type.");
      }
      if(token===version)render(data);
      try{await reloadActivities();}
      catch(error){if(token===version)status.textContent="Saved, but the activity list could not refresh. Reload the page to see the updated summary.";return;}
      if(token!==version)return;
      status.textContent="Saved. Segment, destination, and street/path results update in the background.";
    }catch(error){if(token===version)status.textContent=error.message;}
    finally{saving=false;controls();}
  }
  form.onsubmit=event=>{event.preventDefault();persist();};
  sport.onchange=controls;
  reset.onclick=()=>persist(true);
  return {show};
})();
