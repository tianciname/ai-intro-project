"use strict";
let editing;
function chooseCase(){
  openBox("载入案例",`<p class="sub">以下均为虚构教学案例。载入将替换本页案卷，可先下载当前草稿。</p>
    ${C.examples.map((c,i)=>btn("load",`<span><strong>${h(c.title)}</strong><small>${kinds[c.kind]} · ${c.evidence.length} 份证据</small></span>${icon("arrow")}`,"","choice",i)).join("")}
    <div class="inline">${btn("import","导入案卷 JSON","up","link")}<input hidden id="jsonFile" type="file" accept=".json"></div>`,
    btn("draft","下载当前草稿","save")+btn("close","取消"));
}
function editEvidence(id){
  if(active()&&!live.waiting)return;
  editing=draft.evidence.find(e=>e.id===id);
  const v=editing||{side:"p",status:"pending",direction:"support",topics:[],name:"",text:""};
  openBox(editing?"编辑证据 · "+id:"添加证据",`<div class="form">
    <div class="pair"><label>材料名称<input maxlength="80" id="evName" value="${h(v.name)}" placeholder="如银行转账回单"></label>
    <label>提交方<select id="evSide">${selectOpts(sides,v.side)}</select></label></div>
    <div class="upload">${btn("pick","读取本机材料","up","btn")}<small>聊天文本、图片、PDF 前 5 页或视频帧</small>
    <input type="file" accept=".txt,.csv,.md,.srt,image/png,image/jpeg,image/webp,image/bmp,application/pdf,video/*" hidden id="file"></div>
    <div id="videoBox" hidden><video id="movie" controls muted playsinline></video>
    ${btn("capture","识别当前画面","","btn")}<small>拖动视频定位。仅识别当前帧文字，不分析声音。</small></div>
    <small id="fileState" class="amber"></small>
    <label>材料原文或摘录<textarea id="evText" maxlength="8000" placeholder="请核对识别文字，保留日期、金额和关键上下文。">${h(v.text)}</textarea></label>
    <div class="pair"><label>出处或定位 <small>选填</small><input id="evSource" maxlength="180" value="${h(v.source)}" placeholder="如聊天记录第 3 页、视频 00:18"></label><label>同源分组 <small>选填</small><input id="evGroup" maxlength="60" value="${h(v.source_group||"")}" placeholder="同源截图与文字填同组名防重复计分"></label></div>
    <div class="pair"><label>证明方向<select id="evDir">${selectOpts({support:"支持所选事实",against:"反驳所选事实"},v.direction)}</select></label>
    <label>材料状态<select id="evStatus">${selectOpts(statuses,v.status)}</select></label></div>
    <div class="row"><b>关联争点</b>${btn("suggest","按摘录建议","","link")}</div>
    <div class="topicBoxes">${C.groups[draft.kind].map(k=>`<label title="${h(C.topics[k].question)}"><input type="checkbox" name="topic" value="${k}" ${v.topics.includes(k)?"checked":""}>${C.topics[k].title}</label>`).join("")}</div>
    <small>按要证明的事实选择。例如还款回单可勾选“支持已还款”。如果同一材料对不同争点方向相反，请分开摘录。</small>
    <small id="evError" role="alert"></small></div>`,
    (editing?btn("remove","移除","trash","link danger"):"")+btn("close","取消")+btn("evSave","确认材料","check","btn primary"),true);
  if(active()){$("#evSide").value=(live.active_seat||live.seat)[0];$("#evSide").disabled=true;}
}
function saveEvidence(){
  const name=$("#evName").value.trim(),text=$("#evText").value.trim();
  if(!name||!text){$("#evError").textContent="请填写材料名称和摘录。";return}
  const id=editing?.id||"E"+String(Math.max(0,...draft.evidence.concat(pendingEvidence).map(x=>Number(x.id.slice(1))))+1).padStart(2,"0");
  const ev={id,name,side:$("#evSide").value,text,topics:$$('[name="topic"]:checked').map(e=>e.value),
    direction:$("#evDir").value,status:$("#evStatus").value,source:$("#evSource").value.trim(),source_group:($("#evGroup")?.value||"").trim()};
  if(active()){
    if(!live.waiting||pendingEvidence.length>=8||draft.evidence.length+pendingEvidence.length>=40)return toast("本轮已达补证上限。");
    ev.side=(live.active_seat||live.seat)[0];pendingEvidence.push(ev);modal.close();drawSeat();return;
  }
  if(editing)draft.evidence[draft.evidence.indexOf(editing)]=ev;
  else draft.evidence.push(ev);
  modal.close();panel="proofs";renderLeft();
}
function suggest(){
  const text=$("#evText").value;
  let n=0;
  for(const cb of $$('[name="topic"]')){
    cb.checked=new RegExp(C.topics[cb.value].cues).test(text);
    if(cb.checked)n++;
  }
  $("#evError").textContent=n?"根据关键词选中 "+n+" 项，请人工核对争点和方向。":"未匹配关键词，请自行选择。";
}
function withText(text,src,cut){
  const field=$("#evText"),combined=[field.value,text].filter(Boolean).join("\n");
  if(combined.length>8000||cut){
    $("#fileState").textContent="合计超过 8,000 字，仅保留前 8,000 字，请分段校对。";
  }else $("#fileState").textContent="已读入，请核对识别内容和证明方向。";
  field.value=combined.slice(0,8000);
  $("#evSource").value=[$("#evSource").value,src].filter(Boolean).join(" · ").slice(0,180);
  $("#evStatus").value="pending";
  if(!editing)suggest();
}
async function material(file,capture=false){
  if(loadingFile||(!file&&!capture))return;
  const field=$("#fileState");
  field.textContent="正在读取…";loadingFile=true;$('[data-act="evSave"]').disabled=true;
  try{
    let blob,src;
    const mv=$("#movie");
    if(capture){
      if(!mv.videoWidth)throw Error("请先等待视频加载。");
      const cv=document.createElement("canvas"),scale=Math.min(1,2200/mv.videoWidth,2200/mv.videoHeight);
      cv.width=mv.videoWidth*scale;cv.height=mv.videoHeight*scale;
      cv.getContext("2d").drawImage(mv,0,0,cv.width,cv.height);
      blob=await new Promise(resolve=>cv.toBlob(resolve,"image/jpeg",0.94));
      src=mv.dataset.name+" · 视频帧 "+mv.currentTime.toFixed(1)+" 秒";
    }else{
      if(!$("#evName").value)$("#evName").value=file.name.slice(0,80);
      if(videoURL)URL.revokeObjectURL(videoURL);
      $("#videoBox").hidden=true;
      if(file.type.startsWith("video/")){
        videoURL=URL.createObjectURL(file);mv.src=videoURL;mv.dataset.name=file.name;
        $("#videoBox").hidden=false;field.textContent="请选择要提取的画面。";return;
      }
      if(file.size>10485760)throw Error("单份文本、图片或 PDF 请控制在 10 MB 内。");
      if(/\.(txt|csv|md|srt)$/i.test(file.name)){
        const text=await file.text();if(field.isConnected)withText(text,file.name,false);return;
      }
      blob=file;src=file.name+" · OCR";
    }
    if(!C.ocr)throw Error("当前平台未检测到 Windows OCR。请手工录入。");
    field.textContent="正在本机识别文字，请稍候…";
    const r=await api("ocr",blob,true);if(field.isConnected)withText(r.text,src,r.truncated);
  }catch(e){field.textContent=e.message}
  finally{if(field.isConnected){loadingFile=false;$('[data-act="evSave"]').disabled=false}}
}
function download(name,obj,fmt="json"){
  const b=new Blob([fmt==="json"?JSON.stringify(obj,null,2):obj],{type:fmt==="json"?"application/json;charset=utf-8":"text/markdown;charset=utf-8"});
  const a=document.createElement("a");a.href=URL.createObjectURL(b);a.download=name.replace(/[\\/:*?"<>|]/g,"_")+"."+fmt;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1500);
}
function reportMarkdown(){
  const r=result,c=snapshot,[title,items]=priorities();
  const safe=s=>String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/([\\*_[\]#|$])/g,"\\$1").replace(/\r?\n/g,"  \n");
  const keys=[...new Set(r.events.flatMap(e=>e.laws))];
  const lines=["# "+safe(c.title)+" · 模拟庭审报告",kinds[c.kind]+" / "+perspectives[perspective]+" / 模型发言 "+r.model_moves+" 次",r.limitation,
    ...r.warnings.map(safe),"## "+safe(r.headline),safe(r.opinion)];
  if(r.live)lines.push("## 互动庭审归纳",safe(r.closing),"参与席位　"+((r.seats||[]).length>1?r.seats.map(s=>seatNames[s]||s).join("、"):seatNames[r.seat]));
  if(caseMeta)lines.push("## 数据来源",caseMeta.source,caseMeta.url,caseMeta.limits||"公开材料摘要",...Object.entries(sourceExport().images).map(([k,x])=>k+" "+x.location+" · SHA-256 "+x.sha256));
  if(replayCase)lines.push("## 公开案例对照",safe(replayCase.target.result),replayCase.url);
  if(previous)lines.push("## 与上轮对比",...changes().map(safe));
  lines.push("## "+title,...items.map(([k,v])=>"**"+k+"** "+safe(v)),"## 争点与依据");
  for(const f of r.findings)lines.push("### "+f.title+" · "+f.status,f.question+" 重点举证方为"+sides[f.owner]+"。","支持材料 "+(f.positive.join("、")||"无")+"。反向材料 "+(f.negative.join("、")||"无")+"。",
    "质证意见　"+safe(f.check),"审查理由　"+safe(f.reason),"复核建议　"+f.next,"发言序号 "+f.moves.join("、")+" · 法条 "+f.laws.join("、"));
  lines.push("## 事件日期",...r.timeline.map(x=>x.date+" ["+x.ref+"] "+safe(x.quote)),"## 材料索引","P 原告　"+safe(c.plaintiff),"D 被告　"+safe(c.defendant));
  for(const e of c.evidence)lines.push("### "+e.id+" "+safe(e.name),[sides[e.side],statuses[e.status],safe(e.source),e.direction==="against"?"反驳":"支持",e.topics.map(t=>C.topics[t].title).join("、")].filter(Boolean).join(" · "),safe(e.text));
  lines.push("## 法条要旨（核对原文后使用）",...keys.map(k=>{let l=C.laws[k];return k+" ["+l.title+" 第"+l.number+"条]("+l.url+") "+l.version+" 　"+l.summary}),"## 书记员记录");
  for(const e of r.events)lines.push("**"+e.seq+" · "+e.phase+" · "+C.roles[e.role]+(e.origin?" · "+originNames[e.origin]:"")+"** "+(e.reply?"回应第 "+e.reply+" 条　":"")+safe(e.content)+"　"+[...e.refs,...e.laws].join(" "));
  return lines.join("\n\n");
}
async function act(a,v){
  if(busy&&["load","new","create","import","replay","run","settings"].includes(a))return toast("请等待本次推演完成。");
  if(active()&&["create","new","rename","loadReal","examples","load","import","run","add","edit","remove","replay","editor","draftEdit","without","cf","ack","showTruth"].includes(a))return toast("庭审中请先结束本轮，或在自己的席位补证。");
  switch(a){
    case "close": modal.close();break;
    case "help":return showGuide();
    case "settings":return settings();
    case "applyProvider":return applyProvider();
    case "testProvider":return testProvider();
    case "forget":clearProvider();modal.close();return;
    case "examples":chooseCase();break;
    case "load":modal.close();model=false;mount(C.examples[Number(v)],"示例");await run();break;
    case "new":case "rename":{
      const fresh=a==="new";
      openBox(fresh?"新建案件":"编辑案名",`<div class="form"><label>案件名称<input id="title" maxlength="80" placeholder="例如甲与乙借款纠纷" value="${fresh?"":h(draft.title)}"></label>
      ${fresh?`<label>案由<select id="newKind">${selectOpts(kinds,"loan")}</select></label><small>创建后将替换当前案卷，可先下载草稿。</small>`:""}</div>`,
      (fresh?btn("draft","下载当前草稿","save"):"")+btn("close","取消")+btn(fresh?"create":"retitle","确定","","btn primary"));$("#title").focus();break;
    }
    case "create":case "retitle":{
      const name=$("#title").value.trim()||"未命名案件";
      if(a==="create")mount({title:name,kind:$("#newKind").value,plaintiff:"",defendant:"",p_context:"",d_context:"",p_argument:"",d_argument:"",evidence:[],ack_overrides:{},use_model:false},"自建");
      else{draft.title=name;render()}
      modal.close();break;
    }
    case "left":sideTab=v;renderLeft();break;
    case "add":case "edit": if(a==="add"&&draft.evidence.length>=40)return toast("每案最多 40 份材料。");editEvidence(v);break;
    case "pick":$("#file").click();break;
    case "capture":return material(null,true);
    case "suggest":suggest();break;
    case "evSave":saveEvidence();break;
    case "remove":if(confirm("从当前草稿移除此证据？")){draft.evidence=draft.evidence.filter(x=>x!==editing);modal.close();renderLeft()}break;
    case "run":if(modal.open)modal.close();return run();
    case "view":if(!result)return toast("请先开始庭审。");if(active()&&v!=="record")return toast("闭庭后可查看完整复核。");stop();cursor=result.events.length;view=v;renderStage();break;
    case "topic":view="record";focus=v;renderStage();break;
    case "jump":{if(focus&&!$("#e"+v)){focus="";renderInside()}const item=$("#e"+v);if(item){item.scrollIntoView({behavior:"smooth",block:"center"});item.classList.remove("highlight");void item.offsetHeight;item.classList.add("highlight")}break}
    case "play":{
      const button=$('[data-act="play"]');
      if(running){stop();button.innerHTML=icon("play")+"继续";return}
      if(cursor>=result.events.length)cursor=0;
      const advance=()=>{
        do{cursor++}while(cursor<result.events.length&&focus&&result.events[cursor-1].topic!==focus);
        renderEvents();
        if(cursor>=result.events.length){stop();button.innerHTML=icon("play")+"回放"}
      };
      button.innerHTML=icon("pause")+"暂停";running=setInterval(advance,2200);advance();break;
    }
    case "law":openBox("条文依据",lawBody(v));break;
    case "ref":return seeReference(v);
    case "preview":return preview(v);
    case "proof":return seeReference(v,true);
    case "editor":return editFile();
    case "deskPanel":panel=v;renderLeft();return;
    case "loadReal":return loadReal(v);
    case "begin":return begin();
    case "send":return submitTurn();
    case "next":if(processing)return;if(provider&&!useAI){if(!consent())return;useAI=true}paused=false;return pump();
    case "saveFile":return saveFile();
    case "cite":return toggleCite(v);
    case "uncite":pendingEvidence=pendingEvidence.filter(e=>e.id!==v);return drawSeat();
    case "localContinue":if(processing)return;useAI=false;paused=false;return pump();
    case "pause":paused=true;drawSeat();return;
    case "end":return abandon();
    case "backLive":view="record";renderStage();return;
    case "step":return jumpStage(v);
    case "attachment":return editEvidence();
    case "draftEdit":return editFile();
    case "inspect":document.querySelector(".inspector")?.classList.toggle("reveal");return;
    case "showTruth":return showTruth();
    case "caseSource":return sourceInfo();
    case "ack":{
      const [key, decision]=String(v||"").split("|");
      draft.ack_overrides={...(draft.ack_overrides||{})};
      if(decision==="clear")delete draft.ack_overrides[key];
      else draft.ack_overrides[key]=decision;
      await run();
      toast(decision==="confirmed"?"已确认自认并重新复核。":decision==="rejected"?"已驳回自认提示并重新复核。":"已恢复疑似自认待核状态。");
      break;
    }
    case "cf":{
      const [target_id, action, new_status=""]=String(v||"").split("|");
      const base=snapshot;
      const res=await api("counterfactual",{docket:{...base,use_model:false},target_id,action,new_status});
      if(!modal.open||base!==snapshot)return;
      const titles={remove:"假设去掉 "+target_id,set_status:"假设将 "+target_id+" 改为「"+(statuses[new_status]||new_status)+"」",flip_direction:"假设反转 "+target_id+" 证明方向"};
      const rows=(res.deltas||[]).map(d=>{
        const sign=d.score_delta>0?"+"+d.score_delta:String(d.score_delta);
        const cls=d.score_delta>0?"pos":d.score_delta<0?"neg":"";
        return `<div class="cfDelta"><strong>${h(d.title)}</strong><span>${h(d.status_before)} → ${h(d.status_after)}</span><em class="${cls}">证据力 ${d.score_before} → ${d.score_after}（${sign}）</em></div>`;
      }).join("");
      openBox("反事实推演 · "+(titles[action]||target_id),`<p>原意见　${h(res.headline_before)}</p><div class="advice">推演后　${h(res.headline_after)}${res.headline_changed?"（结论有变化）":"（主意见未变）"}</div>${rows||"<p>未触发争点状态或证据力分值变化。</p>"}<small>单变量反事实推演不会修改当前案卷草稿。</small>`,btn("ref","返回原文","","btn",target_id));break;
    }
    case "without":{
      const base=snapshot,report=result;
      const less=await api("hearing",{...base,evidence:base.evidence.filter(e=>e.id!==v),use_model:false});
      if(!modal.open||base!==snapshot)return;
      const parts=report.findings.map(f=>{
        const updated=less.findings.find(i=>i.key===f.key);
        if(![...f.positive,...f.negative].includes(v)&&updated?.state===f.state)return "";
        return '<h3>'+h(f.title)+' · '+f.status+' → '+(updated?.status||"不再单列")+'</h3><p>'+h(updated?.reason||"该争点未再触发。")+'</p>';
      }).join("");
      openBox("假设去掉 "+v,"<p>原意见　"+h(report.headline)+"</p><div class='advice'>移除后　"+h(less.headline)+"</div>"+(parts||"<p>未发现争点状态变化。</p>")+"<small>仅用本地规则复算上轮案卷，其他材料不变。这不会修改草稿。</small>",btn("ref","返回原文","","btn",v));break;
    }
    case "export":openBox("导出材料",`<p>导出上次完成的推演，包括原文摘录、质证记录、争点理由和法条出处。${stale()?"当前草稿有未推演的修改。":""}</p>`,
      btn("draft","草稿 JSON","save")+btn("data","完整 JSON","save")+btn("md","报告 Markdown","save","btn primary"));break;
    case "md": download(snapshot.title+"-庭审报告",reportMarkdown(),"md");modal.close();break;
    case "draft":download(draft.title+"-草稿",{...draft,use_model:false});break;
    case "data":download(snapshot.title+"-推演",{provenance:sourceExport(),docket:snapshot,report:result,comparison:changes(),reference:replayCase?.target,source:replayCase?.url,laws:C.laws});modal.close();break;
    case "import":$("#jsonFile").click();break;
    case "replay":return loadReal(v,true);
  }
}
document.addEventListener("click",e=>{
  const el=e.target.closest("[data-act]");if(!el)return;
  act(el.dataset.act,el.dataset.val).catch(err=>{toast(err.message);console.error(err)});
});
document.addEventListener("input",({target:t})=>{
  if(t.dataset.field){
    const k=t.dataset.field;draft[k]=t.value;
    const n=$("#"+k+"N");if(n)n.textContent=t.value.length+" 字";updateRun();
  }
  if(t.id==="evText"&&editing)$("#evStatus").value="pending";
});
document.addEventListener("change",async({target:t})=>{
  if(t.id==="focus"){stop();cursor=result.events.length;focus=t.value;renderInside()}
  if(t.id==="perspective"){perspective=t.value;view="opinion";stop();cursor=result.events.length;renderStage()}
  if(t.id==="kind"){
    if(draft.evidence.length&&!confirm("切换案由会清空证据的争点关联，原文保留。确认切换？")){t.value=draft.kind;return}
    draft.kind=t.value;draft.evidence.forEach(e=>e.topics=[]);renderLeft();
  }
  if(t.id==="file"){await material(t.files[0]);t.value=""}
  if(t.id==="jsonFile"&&t.files.length){
    try{
      if(t.files[0].size>3000000)throw Error("文件超过 3 MB");
      const raw=JSON.parse(await t.files[0].text()),data=raw.docket||raw;
      const c=await api("validate",{...data,use_model:false});
      const source=C.public.find(x=>x.id===raw.provenance?.id&&c.kind===x.docket.kind)||null;
      modal.close();model=false;mount(c,"导入",null,null,source);if(c.plaintiff.trim()&&c.defendant.trim())await run();
    }catch(err){$(".inline").textContent="导入失败，可重新打开载入窗口。"+err.message}
  }
});
window.addEventListener("hashchange",()=>{if(C){render();window.scrollTo(0,0)}});
async function init(){
  C=await api("config");
  prepareShell();
  caseMeta=C.public[0];
  draft=clone(caseMeta.docket);mode="公开案例";
  result=await api("hearing",draft);snapshot=clone(draft);cursor=result.events.length;render();
}
init().catch(e=>{ $("#main").textContent="载入失败，请刷新。"+e.message });
