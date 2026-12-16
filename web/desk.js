"use strict";
let caseMeta=null, panel="proofs", pendingEvidence=[], picIndex=0;
const originNames={human:"本人发言",model:"模型",clerk:"登记",local:"本地规则"};
const originLabel=e=>e.origin?`<span class="origin ${e.origin}">${originNames[e.origin]}</span>`:"";
const pickPhase=e=>e.phase==="开庭"?0:e.phase==="当事人陈述"?1:e.phase==="归纳与评议"?4:e.phase==="法庭询问"?3:2;
const proofById=(d,k)=>d?.evidence?.find(e=>e.id===k);
const teaser=s=>h(s||"暂无陈述");
const metaFor=e=>{
  if(!caseMeta||!e)return [];
  const original=proofById(caseMeta.docket,e.id);
  return original&&e.name===original.name&&e.text===original.text&&e.source===original.source?(caseMeta.attachments?.[e.id]||[]):[];
};
function sourceExport(){
  if(!caseMeta)return null;
  const mapped=Object.fromEntries(snapshot.evidence.map(e=>[e.id,metaFor(e)]).filter(([,v])=>v.length));
  return {id:caseMeta.id,url:caseMeta.url,source:caseMeta.source,limits:caseMeta.limits,judgmentSHA256:caseMeta.asset_hash,attachments:mapped,
          images:Object.fromEntries(Object.values(mapped).flat().map(k=>[k,C.manifest[k]]))};
}
Object.assign(glyphs,{
  gear:"m9 3 .7-1h4.6l.7 3 2.4 1.3 2.6-.6 2 4-2.2 1.7v2.3l2.2 1.9-2 3.7-2.7-.7-2.3 1.3-.7 2.1H9.7L9 19.9l-2.3-1.3-2.7.7-2-3.7 2.2-1.9v-2.3L2 9.7l2-4 2.6.6L9 5Zm6 9a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  books:"M4 4h5v16H4zm5 0h5v16H9zm6 2 4-1 3 14-4 1Z",
  case:"M3 7h18v13H3zM8 7V4h8v3M3 12h18M10 12v2h4v-2",
  paperclip:"m20 11-8.5 8.5a6 6 0 0 1-8.5-8.4L12 2a4 4 0 1 1 5.7 5.7l-9 9a2 2 0 1 1-2.8-2.8L14 6",
  image:"M3 4h18v16H3zM3 16l5-5 4 4 3-3 6 6M16 8h1",send:"m3 3 18 9L3 21l3-9Zm3 9h14",
  expand:"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  back:"M18 12H5m6-6-6 6 6 6", right:"m9 5 7 7-7 7"
});
function prepareShell(){
  $$("nav a").forEach((a,i)=>a.innerHTML=icon(["msg","case","books"][i],18)+`<span>${a.textContent}</span>`+(i===1?`<small>${C.public.length}</small>`:""));
  $("#guide").innerHTML=icon("help",18)+"<span>使用帮助</span>";
  $(".newFile").innerHTML=icon("plus",18)+"<span>新建案件</span>";
  renderMode();
  for(const el of $$("nav a, .newFile, #mode, #guide")){
    const name=el.querySelector("span").textContent;
    el.title=name;el.setAttribute("aria-label",name);
  }
}
function drawSteps(){
  if(!$("#steps"))return;
  const steps=active()?["开庭","当事人陈述","第 1 轮辩论","法庭询问",...Array.from({length:Math.max(0,Math.floor((live.total-7)/2)-1)},(_,i)=>"第 "+(i+2)+" 轮辩论"),"归纳与评议"]:
    [...new Set((result?.events||[]).map(e=>e.phase))];
  const curr=active()?live.next.phase:null;
  $("#steps").innerHTML=steps.length?`<small>本案流程</small>${steps.map((s,i)=>{
    const done=result?.events.some(e=>e.phase===s);
    return btn("step",`<i>${s===curr?"":done?icon("check",12):i+1}</i>${h(s)}`,"",s===curr?"current":done?"recorded":"",s)
  }).join("")}`:"";
}
function jumpStage(phase){
  if(location.hash&&location.hash!=="#desk")location.hash="desk";
  if(!result)return;
  const e=result.events.find(x=>x.phase===phase);
  if(!e)return toast("该阶段尚未开始。");
  stop();focus="";cursor=result.events.length;view="record";renderStage();
  requestAnimationFrame(()=>$("#e"+e.seq)?.scrollIntoView({block:"start",behavior:"smooth"}));
}
function mount(c,label,report=null,comparison=null,source=null){
  stop();caseMeta=source;draft=clone(c);mode=label;result=report;snapshot=report?clone(c):null;previous=null;replayCase=comparison;
  focus="";panel="proofs";view=comparison?"opinion":"record";cursor=report?.events.length||0;
  if(location.hash!=="#desk")location.hash="desk";
  render();
}
async function loadReal(key,reveal=false){
  if((mode==="自建"||mode==="导入"||stale()||result?.live)&&!confirm("载入新案将替换本页记录。已保存需要的内容吗？"))return;
  const info=C.public.find(x=>x.id===key);
  if(reveal){const x=await api("replay/"+key,{});mount(x.docket,"对照",x.report,x,info)}
  else{const c=clone(info.docket);mount(c,"公开案例",await api("hearing",c),null,info)}
}
function updateRun(){
  const dirty=stale();
  if($("#run")){
    $("#run").disabled=busy;
    $("#run").innerHTML=icon("refresh",15)+(dirty?"复算并对比":"本地复核");
  }
  if($("#statusNote")){
    $("#statusNote").hidden=!dirty;
    $("#statusNote").textContent="案卷已改，当前显示上轮记录。可重新开庭或本地复算。";
  }
}
async function run(){
  if(busy||active())return;
  if(!draft.plaintiff.trim()||!draft.defendant.trim())return editFile();
  busy=true;stop();const sent=clone(draft);updateRun();
  try{
    const data=await api("hearing",{...sent,use_model:false});
    if(sent.kind===snapshot?.kind&&JSON.stringify(sent)!==JSON.stringify(snapshot))previous={result,snapshot};
    if(sent.kind!==snapshot?.kind)previous=null;
    if(replayCase&&JSON.stringify(sent)!==JSON.stringify(snapshot))replayCase=null;
    result=data;snapshot=sent;cursor=result.events.length;focus="";view=previous?"opinion":"record";render();
  }catch(e){toast(e.message)}finally{busy=false;updateRun()}
}
function render(){
  stop();if(result)cursor=result.events.length;
  const page=["#cases","#laws"].includes(location.hash)?location.hash:"#desk";
  $$("nav a").forEach(a=>a.classList.toggle("active",a.hash===page));
  renderMode();drawSteps();
  if(page==="#cases")return renderCases();
  if(page==="#laws")return renderLaws();
  $("#main").innerHTML=`<section class="deskTop"><div class="titleLine"><div class="breadcrumb">${caseMeta?btn("caseSource",h(caseMeta.source),"link","textButton"):h(mode)}<span>/</span>${h(caseMeta?.number||kinds[draft.kind])}</div>
    <h1 id="name">${h(draft.title)} ${active()?"":btn("rename",'',"edit","icon muted")}</h1></div>
    <div class="actions">${btn("inspect","案卷","folder","btn compactOnly")}${btn("settings",modelName(),"","btn modelName")}
    ${result&&!active()?btn("export","导出报告","save","btn"):btn("draft","保存草稿","save","btn")}</div></section>
    <div class="studio"><section class="workspace" id="stage" aria-label="庭审室"></section>
    <section class="inspector"><div class="inspectorTitle"><h2>案卷</h2><div>${active()?"":btn("editor","编辑案情","edit","link")}${btn("inspect","","cross","icon compactOnly")}</div></div>
    <div id="left"></div></section></div>`;
  const editBtn=$('[data-act="rename"]');if(editBtn)editBtn.title="编辑案名";
  renderLeft();renderStage();updateRun();
}
function editFile(){
  if(active())return;
  openBox("编辑案情",`<div class="form">
    <div class="row"><small>请先将案件中的个人信息脱敏。双方原话与代理意见分开记录。</small>${btn("examples","导入或载入示例","folder","link")}</div>
    ${Object.entries(sides).map(([s,label])=>`<label>${label}陈述<textarea id="${s}Statement" maxlength="8000" placeholder="${s==="p"?"说明请求和事实依据…":"说明答辩意见。尚未取得可填「暂无答辩」。"}">${h(draft[s==="p"?"plaintiff":"defendant"])}</textarea></label>`).join("")}
    <details class="context"><summary>代理意见与当事人背景 ${icon("down",15)}</summary>
    ${Object.entries(sides).map(([s,label])=>`<label>${label}律师意见<textarea id="${s}Opinion" maxlength="1200">${h(draft[s+"_argument"])}</textarea></label><label>${label}背景<input id="${s}Context" maxlength="300" value="${h(draft[s+"_context"])}"></label>`).join("")}</details>
    ${caseMeta||mode==="示例"?"<small>编辑会保留当前案卷材料。处理另一纠纷请新建案件。</small>":""}
    </div>`,btn("close","取消")+btn("saveFile","保存案情","check","btn primary"),true);
}
function saveFile(){
  for(const side of ["p","d"]){
    draft[side==="p"?"plaintiff":"defendant"]=$("#"+side+"Statement").value.trim();
    draft[side+"_context"]=$("#"+side+"Context").value.trim();
    draft[side+"_argument"]=$("#"+side+"Opinion").value.trim();
  }
  modal.close();render();
}
function album(ids){
  return ids.length?`<div class="album">${ids.map(k=>`<button data-act="preview" data-val="${k}" title="${h(C.manifest[k].location)}"><img src="${C.manifest[k].path}" alt="${h(C.manifest[k].location)}"></button>`).join("")}</div>`:"";
}
function renderLeft(){
  if(!$("#left"))return;
  let c=draft;
  const tabs={proofs:"材料 "+c.evidence.length,parties:"诉辩",dates:"时间线"};
  const dates=result?.timeline||[];
  const content=panel==="proofs"?`<div class="row proofHead"><strong>证据目录</strong>${active()?"":btn("add","添加材料","plus","link")}</div>
  ${c.evidence.map(e=>{
    let photos=metaFor(e);
    return `<section class="evidenceLine"><div class="row">${btn("proof",`<em>${e.id}</em><strong>${h(e.name)}</strong>`,"","evName",e.id)}
    ${active()?"":btn("edit","","edit","editSmall",e.id)}</div>
    <small>${sides[e.side]} · ${e.topics.map(k=>C.topics[k].title).join("、")||"未关联"} · ${statuses[e.status]}</small>
    ${album(photos)}
    ${photos.length?"":btn("proof",h(e.text),"","summaryRead",e.id)}</section>`;
  }).join("")||empty("还没有材料。可添加文本、图片、PDF 或视频帧。")}
  ${caseMeta?btn("caseSource","材料来源与公开范围","link","sourceLink"):""}`:
  panel==="parties"?`${Object.entries(sides).map(([s,n])=>`<article class="statement ${s}"><h3><i class="dot ${s}"></i> ${n}陈述</h3><p>${teaser(c[s==="p"?"plaintiff":"defendant"])}</p><small>${h(c[s+"_context"])}</small>
  ${c[s+"_argument"]?`<h3>${n}代理意见</h3><p>${h(c[s+"_argument"])}</p>`:""}</article>`).join("")}`:
  `<small>上轮推演识别的完整日期，需核对原记载。</small>${dates.map(t=>`<article class="time"><strong>${h(t.date)}</strong>${refChips([t.ref])}<p>${h(t.quote)}</p></article>`).join("")||empty("未识别到完整日期。")}`;
  $("#left").innerHTML=`<div class="switch">${Object.entries(tabs).map(([k,v])=>btn("deskPanel",v,"",panel===k?"chosen":"",k)).join("")}</div>
    <div class="binder scroll">${content}</div>${active()?"":`<div class="binderActions">${btn("examples","导入案卷","up","textButton")}<button id="run" data-act="run" class="textButton"></button></div>`}`;
  $$("[data-act=edit]").forEach(b=>b.ariaLabel="编辑材料 "+b.dataset.val);
  updateRun();
}
function renderStage(){
  const el=$("#stage");if(!el)return;
  const tabs={record:"庭审记录",issues:"争点分析",opinion:"参考意见"};
  el.innerHTML=`<div class="viewBar"><div class="tabs">${Object.entries(tabs).map(([k,t])=>btn("view",t,"",view===k?"chosen":"",k)).join("")}</div>
    ${active()?`<small>${live.revision} / ${live.total} 轮次</small>`:`<label class="rolePick">${icon("eye",16)}<select aria-label="报告视角" id="perspective">${selectOpts(perspectives,perspective)}</select></label>`}</div>
    <div id="statusNote" class="notice" hidden></div>
    ${(result?.warnings||[]).map(w=>`<div class="notice">${h(w)}</div>`).join("")}
    <div id="inside"></div><div id="seatBar"></div>`;
  if(result)renderInside();
  else $("#inside").innerHTML=`<div class="start"><div class="medal">${icon("msg",34)}</div><h2>先了解双方的说法</h2><p>填写陈述、添加证据，选择席位后开始互动庭审。</p>${btn("editor","填写陈述","edit","btn primary")}</div>`;
  drawSeat();updateRun();
  if(active()&&view==="record"){const log=$("#log");if(log)log.scrollTop=log.scrollHeight}
}
function preview(key){
  const asset=C.manifest[key];if(!asset)return;
  const id=draft.evidence.find(e=>metaFor(e).includes(key))?.id;
  const all=draft.evidence.flatMap(metaFor);
  if(!all.includes(key))all.push(key);
  const idx=all.indexOf(key);
  openBox(asset.location,`<div class="photo"><a target="_blank" rel="noreferrer" href="${asset.path}"><img src="${asset.path}" alt="${h(asset.location)}"></a></div>
  <p>${asset.resolution.join(" × ")} px　·　点击图片查看原始尺寸　·　<a href="${h(asset.origin)}" target="_blank" rel="noreferrer">公开来源 ↗</a></p>
  <small class="hash">SHA-256　${asset.sha256}</small>`,
  (id?btn("proof","材料 "+id,"doc","btn",id):"")+(all.length>1?btn("preview","上一张","back","btn",all[(idx+all.length-1)%all.length])+`<small>${idx+1} / ${all.length}</small>`+btn("preview","下一张","arrow","btn",all[(idx+1)%all.length]):""),true);
  modal.classList.add("lightbox");
}
function seeReference(v,current=false){
  const c=current?draft:snapshot||draft;
  const e=proofById(c,v);
  const canCf=e&&!active()&&(!current||(!stale()&&snapshot));
  const cfButtons=canCf?`<div class="cfBar">${btn("cf","假设去掉","eye","btn",e.id+"|remove|")}${e.status!=="checked"?btn("cf","设为已核对","check","btn",e.id+"|set_status|checked"):""}${e.status!=="disputed"?btn("cf","设为真实性存疑","help","btn",e.id+"|set_status|disputed"):""}${btn("cf","反转证明方向","refresh","btn",e.id+"|flip_direction|")}</div>`:"";
  openBox(e?v+" · "+e.name:v==="P"?"原告陈述":"被告陈述",`<div class="source">${e?`<small>${sides[e.side]}提交 · ${statuses[e.status]} · ${e.direction==="against"?"反驳":"支持"}${e.topics.map(k=>C.topics[k].title).join("、")}${e.source_group?" · 同源组 "+h(e.source_group):""}</small>${album(metaFor(e))}`:""}
  <p>${h(e?e.text:v==="P"?c.plaintiff:c.defendant)}</p>${e?.source?"出处　"+h(e.source):""}</div>`,cfButtons);
}
function sourceInfo(){
  if(!caseMeta)return;
  const c=caseMeta;
  openBox("公开来源与材料边界",`<h3>${h(c.title)}</h3><p>${h(c.source)} · ${h(c.number||c.level||"公开摘要")}</p><p>${h(c.limits||"据公开报道重构的摘要，未取得完整原件或答辩。")}</p><div class="note">证据编号为本系统编排。来源页可能提前披露判决，盲演时建议闭庭后再打开。</div><p><a href="${h(c.url)}" target="_blank" rel="noreferrer">查看原始来源 ↗</a>${c.secondary?`　<a href="${h(c.secondary)}" target="_blank" rel="noreferrer">法院案例报道 ↗</a>`:""}</p>${c.asset_hash?`<p><a href="/api/reference/BJ23.pdf" download>下载法院公开的英文判决 PDF（含裁判结果）</a></p><small class="hash">PDF · SHA-256　${c.asset_hash}</small>`:""}`);
}
async function showTruth(){
  if(!caseMeta||active())return;
  const x=await api("replay/"+caseMeta.id,{});
  const modified=JSON.stringify(caseMeta.docket)!==JSON.stringify(snapshot);
  const f=result.findings.find(a=>a.key===x.target.key);
  replayCase={...x,matched:f?.state===x.target.state};
  view="opinion";renderStage();
  if(modified)toast("按当前案卷对照历史案例，修改后的材料可能与原案不同。");
}
function courtReview(){
  const r=result;
  return `${caseMeta&&!replayCase?btn("showTruth","揭示原判并对照","books","btn"):""}
    ${r.live?`<h3>本次庭审 · 法官归纳</h3>${r.converged?`<div class="convergeBadge">已触发博弈早停收敛：连续 2 次辩论未引入新论据，提前进入评议以节省开销。</div>`:""}<p>${h(r.closing)}</p><small>${(r.seats||[]).length>1?"热座（"+r.seats.map(s=>seatNames[s]||s).join("、")+"）":seatNames[r.seat]} · ${r.model_moves} 次模型发言 · ${r.events.filter(e=>e.origin==="human").length} 次本人发言</small>`:""}
    <div class="advice"><b>${h(r.headline)}</b></div>`;
}
function renderCases(){
  $("#main").innerHTML=`<div class="pageTitle"><h1>真实案例</h1><p>${C.public.length} 份公开案件摘要 · ${Object.keys(C.manifest).length} 张公开图像　先看材料并入席，闭庭后可对照原判。</p></div>
  <div class="caseGrid">${C.public.map((c,i)=>{
    let photos=Object.values(c.attachments||{}).flat();
    return `<article class="caseTile card">
    <div class="caseArt ${photos.length?"art"+photos.length:"paper"}">${photos.length?photos.slice(-3).map(k=>`<img src="${C.manifest[k].path}" alt="${h(C.manifest[k].location)}">`).join(""):`<span>${icon("doc",36)} ${c.id}</span>`}</div>
    <div class="caseInner"><small>${h(c.level||"法院报道摘要")} · ${photos.length?photos.length+" 张图":"仅文字"}</small><h2>${h(c.title)}</h2>
    <p>${h(c.description||c.docket.plaintiff)}</p><small>${h(c.source)}</small>
    <div class="row">${btn("loadReal","载入案卷","folder","btn primary",c.id)}${btn("replay","直接对照","arrow","link",c.id)}</div></div></article>`
  }).join("")}</div><p class="note">来源仅限公开可核验部分。未附截图的案件保留摘要，完整案卷和非公开原件未收录。法官及代理人发言为模拟内容。</p>`;
}
