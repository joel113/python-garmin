"use strict";
(()=>{
  const button=document.querySelector("#garmin-fetch"),message=document.querySelector("#garmin-fetch-status");
  let state=null,timer=null,version=0,requesting=false;
  const refreshedJobs=new Set();
  const running=()=>state&&["queued","running"].includes(state.status);
  const terminal=()=>state&&["completed","completed_with_errors","failed","interrupted"].includes(state.status);
  async function api(method="GET"){
    const response=await fetch("/api/garmin/fetch",method==="POST"?{method,headers:{"Content-Type":"application/json"},body:"{}"}:{});
    const data=await response.json();
    if(!response.ok)throw Error(data.error||"Could not contact the local Garmin fetch service.");
    return data;
  }
  function draw(){
    button.disabled=requesting||!state?.configured||Boolean(running());
    button.textContent=requesting?"Starting fetch…":running()?"Fetching from Garmin…":"Fetch from Garmin";
    if(!state)return;
    if(!state.configured){message.textContent="Configure GARMIN_API_KEY on the server and restart the app to fetch from Garmin.";return;}
    if(state.status==="idle"){message.textContent="Fetch new FIT/GPX activities using the server’s Garmin connection. Existing activities are skipped.";return;}
    const counts=state.scanned.toLocaleString()+" checked · "+state.skipped.toLocaleString()+" already imported · "+state.downloaded.toLocaleString()+" new · "+state.failed.toLocaleString()+" failed"+(state.warnings?" · "+state.warnings+" workout metadata warnings":"");
    const phase=state.status==="queued"?"Waiting for the Garmin download worker (or another CLI fetch).":state.status==="running"?state.phase+"…":state.status.startsWith("completed")?"Fetch finished. Matching continues in the background.":state.status==="interrupted"?"Fetch interrupted.":"Fetch failed.";
    message.textContent=phase+" "+counts+(state.error?" "+state.error:"");
  }
  async function apply(next){
    state=next;draw();
    if(terminal()&&!refreshedJobs.has(next.job_id)){
      // Refresh even after a failure: an activity may have committed just before
      // authentication or progress reporting failed.
      const job=next.job_id;
      refreshedJobs.add(job);
      try{await reloadActivities();}
      catch(error){refreshedJobs.delete(job);throw error;}
    }
  }
  function schedule(){clearTimeout(timer);timer=setTimeout(poll,running()?2500:15000);}
  async function poll(){
    if(requesting)return;
    clearTimeout(timer);const token=++version;
    try{const next=await api();if(token===version)await apply(next);}
    catch(error){if(token===version)message.textContent=error.message;}
    finally{if(token===version)schedule();}
  }
  button.onclick=async()=>{
    if(button.disabled)return;
    clearTimeout(timer);version++;requesting=true;draw();
    let failure=null;
    try{await apply(await api("POST"));}
    catch(error){failure=error.message;}
    finally{requesting=false;draw();if(failure)message.textContent=failure;schedule();}
  };
  window.addEventListener("focus",()=>{if(!requesting)poll();});
  poll();
})();
