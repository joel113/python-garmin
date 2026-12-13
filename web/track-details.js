"use strict";
(()=>{
  const root=document.querySelector("#track-details"),tabs=[...root.querySelectorAll('[role="tab"]')];
  function activate(tab,focus=false){
    for(const item of tabs){
      const selected=item===tab;
      item.setAttribute("aria-selected",String(selected));item.tabIndex=selected?0:-1;
      document.getElementById(item.getAttribute("aria-controls")).hidden=!selected;
    }
    root.querySelector(".track-details-body").scrollTop=0;
    if(focus)tab.focus();
  }
  for(const [index,tab] of tabs.entries()){
    tab.onclick=()=>activate(tab);
    tab.onkeydown=event=>{
      let next;
      if(event.key==="ArrowRight")next=(index+1)%tabs.length;
      else if(event.key==="ArrowLeft")next=(index+tabs.length-1)%tabs.length;
      else if(event.key==="Home")next=0;
      else if(event.key==="End")next=tabs.length-1;
      else return;
      event.preventDefault();activate(tabs[next],true);
    };
  }
  document.querySelector("#track-edit-shortcut").onclick=()=>{
    activate(tabs[0]);
    const editor=document.querySelector("#track-editor");editor.open=true;
    editor.querySelector("summary").focus({preventScroll:true});
    editor.scrollIntoView({block:"nearest"});
  };
})();
