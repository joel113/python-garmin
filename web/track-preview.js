"use strict";
// Visible review rows get a small, non-interactive map; off-screen maps are released.
window.trackPreviewUI=(()=>{
  const ns="http://www.w3.org/2000/svg",cache=new Map();
  let observer=null,queue=[],active=0,generation=0;
  const controllers=new Set(),maps=new Map(),items=new Map();
  function svgNode(name,attributes){
    const node=document.createElementNS(ns,name);
    for(const [key,value] of Object.entries(attributes))node.setAttribute(key,String(value));
    return node;
  }
  function renderOutline(target,data){
    const parts=(data.segments || []).map(part=>part.filter(point=>Array.isArray(point)&&point.length>=2&&Number.isFinite(point[0])&&Number.isFinite(point[1])&&Math.abs(point[0])<=90&&Math.abs(point[1])<=180)).filter(part=>part.length>1);
    if(!parts.length){target.textContent="No GPS track";target.dataset.state="empty";return;}
    const points=parts.flat(),latitude=points.reduce((sum,p)=>sum+p[0],0)/points.length;
    const cosine=Math.max(.01,Math.cos(latitude*Math.PI/180));
    // Unwrap longitudes around the first coordinate for routes crossing the dateline.
    const origin=points[0][1];
    const projected=parts.map(part=>part.map(([lat,lon])=>[(((lon-origin+540)%360)-180)*cosine,-lat]));
    const coordinates=projected.flat();
    let minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;
    for(const [x,y] of coordinates){minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);}
    const scale=Math.min(144/Math.max(maxX-minX,.000001),78/Math.max(maxY-minY,.000001));
    const project=([x,y])=>[88+(x-(minX+maxX)/2)*scale,54+(y-(minY+maxY)/2)*scale];
    const svg=svgNode("svg",{viewBox:"0 0 176 108",role:"img","aria-label":"Route outline"});
    const title=document.createElementNS(ns,"title");title.textContent="Recorded route · separate lines preserve GPS gaps";svg.append(title);
    for(const part of projected){
      const path=part.map((p,i)=>(i?"L":"M")+project(p).map(n=>n.toFixed(2)).join(" ")).join(" ");
      svg.append(svgNode("path",{d:path,fill:"none",stroke:"#087e8b","stroke-width":2.4,"stroke-linecap":"round","stroke-linejoin":"round"}));
    }
    const first=project(projected[0][0]),last=project(projected.at(-1).at(-1));
    svg.append(svgNode("circle",{cx:first[0],cy:first[1],r:4,fill:"#168c69",stroke:"white","stroke-width":1.5}),svgNode("circle",{cx:last[0],cy:last[1],r:3.2,fill:"#e78a48",stroke:"white","stroke-width":1.5}));
    const caption=document.createElement("span");caption.textContent="Map unavailable · route outline";
    target.replaceChildren(svg,caption);target.dataset.state="ready";
  }
  function release(target){
    const map=maps.get(target);if(map){map.remove();maps.delete(target);target.replaceChildren();target.textContent="Map preview";}
  }
  function render(target,data,item){
    if(!item.visible || !target.isConnected)return;
    const parts=(data.segments || []).filter(part=>part.length>1);
    if(!parts.length){target.textContent="No GPS track";target.dataset.state="empty";return;}
    if(!window.L){renderOutline(target,data);return;}
    release(target);target.replaceChildren();
    try{
      const map=L.map(target,{attributionControl:true,zoomControl:false,dragging:false,scrollWheelZoom:false,
        doubleClickZoom:false,boxZoom:false,keyboard:false,touchZoom:false,zoomSnap:.25,fadeAnimation:false,zoomAnimation:false});
      maps.set(target,map);
      const tiles=L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",{maxZoom:19,attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(map);
      const lines=L.polyline(parts,{color:"#087e8b",weight:3,opacity:.95,interactive:false}).addTo(map);
      const marker=(point,color)=>L.circleMarker(point,{radius:4,color:"white",weight:1.5,fillColor:color,fillOpacity:1,interactive:false}).addTo(map);
      marker(parts[0][0],"#168c69");marker(parts.at(-1).at(-1),"#e78a48");
      map.fitBounds(lines.getBounds(),{padding:[16,16],maxZoom:16,animate:false});
      map.on("click",()=>item.open?.());
      const note=document.createElement("span");note.className="category-map-note";note.textContent="Map tiles unavailable";note.hidden=true;target.append(note);
      tiles.on("tileerror",()=>note.hidden=false);tiles.on("tileload",()=>note.hidden=true);
      target.dataset.state="ready";
      requestAnimationFrame(()=>{if(maps.get(target)===map)map.invalidateSize({animate:false});});
    }catch(error){release(target);renderOutline(target,data);}
  }
  function enqueue(item){
    if(cache.has(item.id)){render(item.target,cache.get(item.id),item);return;}
    if(item.loading)return;item.loading=true;queue.push(item);pump();
  }
  function pump(){
    while(active<2&&queue.length){
      const item=queue.shift();
      if(item.generation!==generation||!item.target.isConnected||!item.visible){item.loading=false;continue;}
      active++;const controller=new AbortController();controllers.add(controller);
      (async()=>{
        try{
          const response=await fetch("/api/track/"+encodeURIComponent(item.id)+"/preview",{signal:controller.signal});
          if(!response.ok)throw Error("Preview unavailable");
          const data=await response.json();
          if(item.generation!==generation||!item.target.isConnected)return;
          cache.set(item.id,data);if(cache.size>100)cache.delete(cache.keys().next().value);
          render(item.target,data,item);
        }catch(error){
          if(error.name!=="AbortError"&&item.generation===generation&&item.target.isConnected){item.target.textContent="Preview unavailable · use Open track";item.target.dataset.state="error";}
        }finally{controllers.delete(controller);active--;item.loading=false;pump();}
      })();
    }
  }
  function observe(target,id,open){
    const item={target,id,open,generation,visible:false,loading:false};items.set(target,item);
    if(!window.IntersectionObserver){item.visible=true;enqueue(item);return;}
    if(!observer)observer=new IntersectionObserver(entries=>{
      for(const entry of entries){
        const item=items.get(entry.target);if(!item)continue;
        item.visible=entry.isIntersecting;
        if(item.visible){if(!maps.has(item.target))enqueue(item);}else release(item.target);
      }
    },{rootMargin:"60px"});
    observer.observe(target);
  }
  function reset(){
    generation++;observer?.disconnect();observer=null;queue=[];
    for(const controller of controllers)controller.abort();
    for(const target of maps.keys())release(target);items.clear();
  }
  return {observe,reset};
})();
