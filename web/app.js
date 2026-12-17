"use strict";
const $ = (q, root=document) => root.querySelector(q);
const $$ = (q, root=document) => [...root.querySelectorAll(q)];
const h = (value="") => String(value??"").replace(/[&<>"']/g,x=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[x]));
const clone = x => structuredClone(x);
const glyphs = {
  plus:'M12 5v14M5 12h14',arrow:'M5 12h14m-6-6 6 6-6 6',down:'m6 9 6 6 6-6',
  folder:'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM3 10h18',
  doc:'M6 3h8l5 5v13H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm7 0v6h6M9 13h6m-6 4h6',
  save:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',up:'M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4',
  play:'M7 4v16l13-8Z',pause:'M8 4v16M16 4v16',cross:'m6 6 12 12M18 6 6 18',
  check:'m5 12 4 4L19 6',ok:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM7 12l3 3 7-7',
  edit:'m4 16-1 5 5-1L21 7l-4-4Zm10-10 4 4',link:'M14 4h6v6M20 4 10 14M9 5H4v15h15v-5',
  judge:'m12 3-10 5h20ZM4 11h16M6 12v6m4-6v6m4-6v6m4-6v6M3 21h18',
  clerk:'M5 3h14v18H5ZM9 8h6m-6 4h6m-6 4h4',
  person:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21a8 7 0 0 1 16 0',
  law:'M12 4v16m-4 1h8M4 7h16M6 7 2 15h8L6 7Zm12 0-4 8h8l-4-8Z',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM9 9a3 3 0 1 1 5 2c-1 1-2 1-2 3m0 3h.01',
  refresh:'M3 4v6h6M4 9a8.5 8.5 0 1 1 0 7',msg:'M3 4h18v13H9l-6 4ZM7 9h10m-10 4h6',
  list:'M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1',
  eye:'M2 12Q12-3 22 12 12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v6l4 2',trash:'M4 7h16M6 7l1 14h10l1-14M9 7V3h6v4M10 11v6m4-6v6'
};
const icon=(name,size=17)=>`<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${glyphs[name]}"/></svg>`;
const btn=(a,t,ico="",cls="btn",v="")=>`<button type="button" class="${cls}" data-act="${a}" data-val="${h(v)}">${ico?icon(ico):""}${t}</button>`;
const selectOpts=(choices,s)=>Object.entries(choices).map(([k,v])=>`<option value="${h(k)}" ${s===k?"selected":""}>${h(v)}</option>`).join("");
const kinds={copyright:"著作权纠纷",loan:"民间借贷 · 自然人",general:"通用民事 · 仅梳理"};
const perspectives={court:"法院视角",p_lawyer:"原告律师视角",d_lawyer:"被告律师视角",party:"当事人视角"};
const statuses={pending:"待核原件",checked:"已核对原件",disputed:"真实性有争议"};
const sides={p:"原告",d:"被告"};
let C, draft, snapshot, result, previous, replayCase, mode="示例", sideTab="parties", view="record", focus="", perspective="court", model=false;
let busy=false, running, cursor=0, toastTimer, videoURL, loadingFile=false;
const modal=$("#dialog");
const toast=msg=>{let t=$("#toast");if(modal.open)modal.append(t);else document.body.append(t); t.textContent=msg;t.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.hidden=true,3700)};

function openBox(title,body,footer="",wide=false){
  if($("#toast",modal))document.body.append($("#toast"));
  modal.className=wide?"wide":"";
  modal.innerHTML=`<div class="dtop"><h2>${h(title)}</h2>${btn("close","","cross","icon close")}</div><div class="dbody">${body}</div>${footer?`<div class="dfoot">${footer}</div>`:""}`;
  $(".close",modal).ariaLabel="关闭";
  if(!modal.open)modal.showModal();
  $(".dbody",modal).scrollTop=0;
}
modal.addEventListener("close",()=>{if($("#keyInput"))$("#keyInput").value="";if($("#toast",modal))document.body.append($("#toast")); if(videoURL)URL.revokeObjectURL(videoURL);videoURL=null;loadingFile=false; });
async function api(url,payload,raw=false){
  const opt=payload===undefined?{}:{method:"POST",headers:{"Content-Type":raw?"application/octet-stream":"application/json","X-Court":"1"},body:raw?payload:JSON.stringify(payload)};
  let resp;
  try{resp=await fetch("/api/"+url,opt)}catch{throw Error("无法连接本机服务，请检查项目是否正在运行。")}
  if(!resp.ok){let err=await resp.json().catch(()=>({})); throw Error(err.detail||"请求失败，请检查输入。")}
  return resp.json();
}
const stale=()=>snapshot && JSON.stringify(draft)!==JSON.stringify(snapshot);
function stop(){clearInterval(running);running=undefined}

function empty(s){return `<div class="empty">${icon("folder",28)}<p>${h(s)}</p></div>`}
function refChips(refs=[]){
  return [...new Set(refs)].map(r=>btn("ref",h(({P:"原告陈述",D:"被告陈述"})[r]||r),"","chip",r)).join("");
}
function lawChips(keys=[]){
  return keys.filter(k=>C.laws[k]).map(k=>btn("law",C.laws[k].title+" 第"+C.laws[k].number+"条","","chip law",k)).join("");
}

function ragTraceHTML(retrieved){
  if(!retrieved)return "";
  const formatLaw=law=>law.code+" "+law.title+(law.temporal_status==="retroactivity_check"?"（需核旧法）":"");
  const fields=[
    ["支持法条",(retrieved.laws||[]).map(formatLaw)],
    ["反驳法条",(retrieved.counter_laws||[]).map(formatLaw)],
    ["证据片段",(retrieved.chunks||[]).map(chunk=>chunk.chunk_id+" "+chunk.name)],
    ["参考类案",(retrieved.cases||[]).map(item=>item.title)],
    ["时间效力提醒",retrieved.temporal_warnings||[]],
  ];
  const lines=fields.filter(([,items])=>items.length).map(([label,items])=>`<small>${h(label)}　${h(items.join("、"))}</small>`);
  if(!lines.length)return "";
  const date=retrieved.case_date?" · 案发 "+h(retrieved.case_date):"";
  return `<details class="ragTrace"><summary>RAG 双路检索依据（${h(retrieved.mode||"bm25")}${date}）</summary>${lines.join("")}</details>`;
}

function renderInside(){
  const el=$("#inside");
  if(view==="record"){
    const opts={"":"全部争点",...Object.fromEntries(result.findings.map(f=>[f.key,f.title]))};
    el.innerHTML=`<div class="filters"><select id="focus" aria-label="筛选争点">${selectOpts(opts,focus)}</select>
    <div class="people">${["judge","clerk","p","d","p_lawyer","d_lawyer"].map(r=>`<span class="${r}"><i></i>${C.roles[r]}</span>`).join("")}</div>
    ${active()?liveStatus():btn("play","回放","play","link")}</div><div class="scroll events" id="log"></div>`;
    renderEvents();
  }else{
    const timeline=result.timeline;
    el.innerHTML=`<div class="scroll detail">${view==="issues"?result.findings.map(findingCard).join(""):
    view==="dates"?`<p class="sub">从陈述与证据摘录中提取的完整日期，含约定期限。按日排列，尚需核实事件和来源。</p>
      ${timeline.map(t=>`<article class="time"><strong>${h(t.date)}</strong> ${refChips([t.ref])}<p>${h(t.quote)}</p></article>`).join("")||empty("未提取到完整日期，可在材料中使用 2025年3月8日 等格式。")}`:opinionHTML()}</div>`;
  }
}
function traceHTML(trace){
  if(!Array.isArray(trace)||!trace.length)return "";
  const icons={think:"思",reasoning:"思",tool:"具",code:"码",chart:"图"};
  const steps=trace.map(s=>`<div class="traceStep ${h(s.kind||"tool")}"><div class="traceHead"><span class="traceBadge">${icons[s.kind]||"·"}</span><strong>${h(s.title||s.tool||"步骤")}</strong>${s.status&&s.status!=="ok"?`<em class="traceStatus">${s.status==="skipped"?"未启用 / 跳过":"调用失败"}</em>`:""}</div>${s.tool?`<code class="traceTool">${h(s.tool)}${s.args&&Object.keys(s.args).length?" "+h(JSON.stringify(s.args)):""}</code>`:""}${s.detail?`<p class="${s.kind==="reasoning"?"traceReasoning":"traceDetail"}">${h(s.detail)}</p>`:""}${(s.links||[]).length?`<div class="traceLinks">${s.links.map(l=>`<a href="${h(l.url)}" target="_blank" rel="noreferrer">${h(l.title)}</a>`).join("")}</div>`:""}${s.code?`<details class="traceCode"><summary>查看执行的 Python 脚本</summary><pre>${h(s.code)}</pre></details>`:""}</div>`).join("");
  return `<details class="agentTrace"><summary>智能体轨迹 · ${trace.length} 步（思考 / 工具调用）</summary><div class="traceSteps">${steps}</div></details>`;
}
function renderEvents(){
  const log=$("#log");if(!log)return;
  const list=result.events.slice(0,cursor).filter(e=>!focus||e.topic===focus);
  let phase="";
  log.innerHTML=list.map(e=>{
    const div=phase===e.phase?"":`<div class="phase"><span>${String([...new Set(result.events.map(a=>a.phase))].indexOf(e.phase)+1).padStart(2,'0')}</span> ${e.phase}</div>`;
    phase=e.phase;
    return div+`<article class="entry ${e.role}" id="e${e.seq}"><div class="avatar">${icon((e.role==="judge"||e.role==="clerk")?e.role:e.role.endsWith("lawyer")?"law":"person",19)}</div>
      <div><div class="eTop"><strong>${C.roles[e.role]}</strong>${e.topic?`<small>${C.topics[e.topic].title}</small>`:""}${e.reply?btn("jump","回应 #"+e.reply,"","reply",e.reply):""}${originLabel(e)}
      <small class="seq">#${String(e.seq).padStart(2,"0")}</small></div>
      ${e.context?`<small>背景 · ${h(e.context)}</small>`:""}<p>${h(e.content)}</p>${traceHTML(e.trace)}
      ${e.refs.length||e.laws.length?`<div class="chips">${refChips(e.refs)}${lawChips(e.laws)}</div>`:""}${e.novelty&&!e.novelty.is_novel?`<small class="staleTag">未引入新证据或法条（与近期辩论相似度 ${Math.round((e.novelty.similarity||0)*100)}%）</small>`:""}${ragTraceHTML(e.rag||e.retrieved)}</div></article>`;
  }).join("");
  if(running || active())log.scrollTop=log.scrollHeight;
}
function scorePanelHTML(es){
  if(!es)return "";
  const d=es.dimensions||{};
  return `<div class="scorePanel"><div class="row"><strong>证据力参考 · ${es.score} 分（${h(es.level)}）</strong><small>独立来源 正向 ${es.independent_pro} 组 / 反向 ${es.independent_con} 组</small></div>
    <div class="scoreDims"><span>真实性 ${d.authenticity??0}</span><span>独立印证 ${d.corroboration??0}</span><span>争点关联 ${d.relevance??0}</span><span>冲突扣减 -${d.conflict_penalty??0}</span></div>
    ${es.dedup_note?`<small class="dedupNote">${h(es.dedup_note)}</small>`:""}
    <small>${h(es.disclaimer||"")}</small></div>`;
}
function ackBoxHTML(f){
  if(!f.ack_status)return "";
  const labels={pending:"疑似自认 · 待人工核验",confirmed:"已人工确认构成自认",rejected:"已人工驳回自认提示"};
  const actions=active()?"":`<div class="ackActions">${f.ack_status!=="confirmed"?btn("ack","确认构成自认","check","btn",f.key+"|confirmed"):""}${f.ack_status!=="rejected"?btn("ack","驳回自认提示","cross","btn",f.key+"|rejected"):""}${f.ack_status!=="pending"?btn("ack","恢复待核","refresh","link",f.key+"|clear"):""}</div>`;
  return `<div class="ackBox ${h(f.ack_status)}"><div class="ackHead"><strong>${labels[f.ack_status]||"疑似自认提示"}</strong><small>《民事诉讼法解释》第 92 条</small></div><p class="quote"><b>被告原话</b> ${h(f.acknowledgment||"")}</p>${actions}</div>`;
}
function findingCard(f){
  return `<article class="finding"><div class="row"><h3>${h(f.question)}</h3><span class="state ${f.state}">${f.status}</span></div>
    <p class="sub">本轮重点举证方 · ${sides[f.owner]}${f.owner==="d"?"（独立抗辩）":""}</p>
    ${scorePanelHTML(f.evidence_score)}
    ${ackBoxHTML(f)}
    ${Object.entries(f.quotes).map(([s,q])=>`<p class="quote"><b>${sides[s]}</b> ${h(q)}</p>`).join("")}
    ${Object.entries(f.arguments||{}).map(([s,q])=>`<p class="quote"><b>${sides[s]}律师</b> ${h(q)}</p>`).join("")}
    <div class="chips">支持 ${refChips(f.positive)||"—"} <span>反向</span> ${refChips(f.negative)||"—"}</div>
    <p><b>对方质证　</b>${h(f.check)}</p><p><b>证据规则复核　</b>${h(f.reason)}</p>
    <div class="chips">${lawChips(f.laws)}</div>
    <div class="advice">${h(f.next)}</div>${f.moves.length?btn("topic","追溯发言 · "+f.moves.map(n=>"#"+n).join(" / "),"msg","link",f.key):"<small>本轮未单独发言</small>"}</article>`;
}
function priorities(){
  const fs=result.findings;
  const order={conflict:0,missing:1,pending:2,covered:3,idle:4};
  const sorted=[...fs].sort((a,b)=>order[a.state]-order[b.state]);
  if(perspective==="court")return ["待核事项",sorted.filter(x=>x.state!=="idle").map(x=>[x.title,x.next])];
  if(perspective==="party")return ["需要准备什么",sorted.filter(x=>x.state!=="idle").map(x=>[x.title,sides[x.owner]+"一方可重点准备。"+x.next])];
  const who=perspective[0];
  return ["庭前攻防清单",sorted.map(x=>[x.title,x.owner===who?"预计对方会问　"+x.check+" 应对准备　"+x.next:"可向对方发问　"+C.topics[x.key].check])];
}
function changes(){
  if(!previous)return [];
  const old=previous.result;
  const lines=[];
  if(old.headline!==result.headline)lines.push("上轮意见为“"+old.headline+"”。");
  for(const [k,v] of Object.entries({plaintiff:"原告陈述",defendant:"被告陈述",p_argument:"原告代理意见",d_argument:"被告代理意见",p_context:"原告背景",d_context:"被告背景"}))if(previous.snapshot[k]!==snapshot[k])lines.push(v+"有修改。");
  const before=new Map(previous.snapshot.evidence.map(e=>[e.id,e]));
  for(const e of snapshot.evidence){
    if(!before.has(e.id))lines.push("新增 "+e.id+" "+e.name);
    else if(JSON.stringify(e)!==JSON.stringify(before.get(e.id)))lines.push("修改 "+e.id+" "+e.name);
    before.delete(e.id);
  }
  for(const e of before.values())lines.push("移除 "+e.id+" "+e.name);
  for(const f of result.findings){
    const prev=old.findings.find(x=>x.key===f.key);
    if(prev?.state!==f.state)lines.push(f.title+"　"+(prev?.status||"未审查")+" → "+f.status);
  }
  for(const f of old.findings)if(!result.findings.some(x=>x.key===f.key))lines.push(f.title+"　本轮未列入");
  if(!lines.length||!lines.some(t=>t.includes(" → ")))lines.push("其他已审查争点的状态未发生变化。");
  return lines;
}
function opinionHTML(){
  const [title,items]=priorities(),diff=changes();
  const comp=replayCase?`<div class="advice"><b>公开案例对照 · ${replayCase.matched?"复核状态符合预设观察点":"复核状态与预设观察点不同"}</b><p>${h(replayCase.target.check)}</p><p>${h(replayCase.target.result)}</p><a href="${h(replayCase.url)}" target="_blank" rel="noreferrer">${h(replayCase.source)} ↗</a>${caseMeta?.asset_hash?'　<a href="/api/reference/BJ23.pdf" download>下载公开英文判决 PDF</a>':""}</div>`:"";
  return `<section class="opinion">${comp}${courtReview()}${diff.length?`<div class="advice"><b>与上轮对比</b>${diff.map(s=>`<p>${h(s)}</p>`).join("")}</div>`:""}
  <h3>证据规则复核</h3><p>${h(result.opinion)}</p><small>${h(result.limitation)}</small>
  <h3>${perspectives[perspective]} · ${title}</h3>${items.map(([k,s])=>`<p><b>${k}</b>　${h(s)}</p>`).join("")}
  ${(result.prioritized_questions||[]).length?`<h3>高价值追问清单（VOI 优先排序）</h3><ol class="voiList">${result.prioritized_questions.map(q=>`<li><strong>${h(q.title)}</strong> <span class="state ${q.state}">${{conflict:"存在争议",missing:"缺少材料",pending:"待核原件",covered:"有材料支持",idle:"未见明确主张"}[q.state]||q.state}</span> · 优先度 ${q.priority}<p>${h(q.question)}</p><small>建议补核：${h(q.action)}</small></li>`).join("")}</ol>`:""}
  ${result.chart?`<details class="resultChart" open><summary>可视化分析 · 争点证据力图表</summary><img class="chartImg" alt="各争点证据力参考分" src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(result.chart)}"></details>`:""}
  <h3>判断依据</h3>${result.findings.map(f=>`<div class="basis"><b>${f.title} · ${f.status}${f.evidence_score?` · 证据力 ${f.evidence_score.score} 分（${h(f.evidence_score.level)}）`:""}</b><p>${h(f.reason)}</p><div class="chips">${refChips([...f.positive,...f.negative])}${lawChips(f.laws)}</div>${f.moves.length?btn("topic","追溯发言 · "+f.moves.map(n=>"#"+n).join(" / "),"msg","link",f.key):""}</div>`).join("")}</section>`;
}

function lawBody(k){
  const x=C.laws[k];
  return `<div class="lawRow"><h3>${x.title} · 第${x.number}条</h3><p>${h(x.summary)}</p><div class="row"><small>要旨摘编 · ${x.version}</small>
    <a target="_blank" rel="noreferrer" href="${x.url}">核对官方原文 ${icon("link",14)}</a></div></div>`;
}
function renderLaws(){
  $("#main").innerHTML=`<div class="pageTitle"><h1>法规索引</h1><p>共 ${Object.keys(C.laws).length} 条。仅收录本版争点引用的部分中国大陆法律及司法解释要旨，使用前请核对原文与适用时间。</p></div>
  <div class="lawGrid">${Object.keys(C.laws).map(k=>`<article class="card">${lawBody(k)}</article>`).join("")}</div>`;
}
