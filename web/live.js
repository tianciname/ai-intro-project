"use strict";
let provider=null, live=null, paused=false, useAI=false, processing=false, liveError="", beforeLive=null;
const active=()=>!!live && !live.result;
const seatNames={p_lawyer:"原告律师",d_lawyer:"被告律师",p:"原告",d:"被告",court:"法院复核",hotseat:"多席位热座"};
const hotSeatRoles=["p","d","p_lawyer","d_lawyer"];
let seat="p_lawyer",hotSeats=new Set(["p_lawyer","d_lawyer"]),rounds=2,useRAG=true,useEarlyStop=true,editText="",selectedTopic="",selectedRefs=new Set(),replyTo=0;
const modelName=()=>`<i class="pulse ${provider?"on":""}"></i>${provider?h(provider.model):"本地规则"} ${icon("down",14)}`;
const presets={deepseek:["https://api.deepseek.com",""],openai:["https://api.openai.com/v1",""],local:["http://127.0.0.1:11434/v1",""],custom:["",""]};
function renderMode(){
  $("#mode").innerHTML=icon("gear",18)+"<span>模型设置</span>"+(provider?"<small>已配</small>":"");
  const m=$(".modelName");if(m)m.innerHTML=modelName();
}
function settings(){
  const preset=provider?.preset||"deepseek";
  const options={deepseek:"DeepSeek",openai:"OpenAI",local:"本机兼容服务",custom:"自定义兼容接口"};
  if(C.model.available)options.server="使用服务端配置";
  openBox("模型设置",`<div class="form">
    <p class="sub">支持 Chat Completions 兼容接口。连接测试仅发送固定短句。每次开庭前会显示发送范围。</p>
    <label>模型服务<select id="preset">${selectOpts(options,preset)}</select></label>
    <div id="credentialFields" class="form">
    <label>基础地址 · Base URL<input type="url" spellcheck="false" autocomplete="off" id="baseUrl" value="${h(provider?.base_url||presets[preset]?.[0]||"")}" placeholder="https://api.example.com/v1"></label>
    <label>模型名称<input id="modelId" autocomplete="off" spellcheck="false" maxlength="130" value="${h(provider?.model||"")}" placeholder="填写服务商提供的完整模型 ID"></label>
    <label>API Key<input type="password" autocomplete="off" id="keyInput" spellcheck="false" maxlength="1000" placeholder="密钥仅用于此页面，本地模型可留空"></label>
    </div>
    <div class="advice" id="providerInfo" hidden>服务端 · ${h(C.model.host)} / ${h(C.model.model)}</div>
    <label>每次响应超时<select id="duration">${selectOpts({"30":"30 秒","60":"60 秒","90":"90 秒","120":"120 秒"},String(provider?.timeout||60))}</select></label>
    <small>密钥只在页面内存和本次请求中使用，刷新即清除。切换地址会清空密钥。请只使用可信的服务地址。</small>
    <div id="modelFeedback" role="status"></div></div>`,
    btn("forget","清除并离线","","link danger")+btn("testProvider","测试连接")+btn("applyProvider","应用设置","check","btn primary"));
  const form=()=>{let server=$("#preset").value==="server";$("#credentialFields").hidden=server;$("#providerInfo").hidden=!server};
  form();
  $("#keyInput").value=provider?.key||"";
  $("#preset").addEventListener("change",e=>{
    const p=presets[e.target.value]||["",""];$("#baseUrl").value=p[0];$("#modelId").value=p[1];
    $("#keyInput").value="";$("#modelFeedback").textContent="";form();
  });
  $("#baseUrl").addEventListener("input",()=>{$("#keyInput").value="";$("#modelFeedback").textContent=""});
}
function getProvider(){
  const preset=$("#preset").value,timeout=Number($("#duration").value);
  if(preset==="server")return {preset,model:C.model.model,server:true,timeout};
  const base_url=$("#baseUrl").value.trim(),model=$("#modelId").value.trim(),key=$("#keyInput").value.trim();
  let host;
  try{
    const u=new URL(base_url);
    if((u.protocol!=="https:"&&!(u.protocol==="http:"&&["127.0.0.1","localhost","[::1]"].includes(u.hostname)))||u.username||u.password||u.search||u.hash)throw Error();
    host=u.host;
  }catch{throw Error("请使用完整 HTTPS 地址或本机 http://127.0.0.1 地址。")}
  if(!model)throw Error("请填写准确的模型 ID。");
  if(!key&&!/^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(host))throw Error("请填写 API Key。");
  return {preset,model,base_url,key,timeout};
}
function payloadFor(obj){
  const {preset,...safe}=obj;
  return safe;
}
async function testProvider(){
  const note=$("#modelFeedback"),b=$('[data-act="testProvider"]');
  b.disabled=true;note.textContent="正在请求模型…";
  try{
    const data=await api("provider/test",payloadFor(getProvider()));
    note.textContent="连接成功 · "+data.host+" / "+data.model;
  }catch(e){note.textContent=e.message}finally{b.disabled=false}
}
function clearProvider(){
  provider=null;useAI=false;if($("#keyInput"))$("#keyInput").value="";
  if(active())paused=true;
  renderMode();drawSeat();
}
function applyProvider(){
  try{
    provider=getProvider();$("#keyInput").value="";
    modal.close();renderMode();if(active()){paused=true;useAI=false;liveError="配置已更新。请确认后继续。"}
    drawSeat();toast("本页设置已应用，开庭时可选择模型。");
  }catch(e){$("#modelFeedback").textContent=e.message}
}
function showGuide(){
  openBox("听讼 · 使用指引",`<div class="help"><h3>把自己放进一个席位</h3>
    <p>从真实案例载入公开材料，或新建案件。初始记录为本地预演，点击「进入庭审」开始新的互动。律师负责举证和质证，当事人负责陈述和回应，法院复核席旁听全程并查看结果。</p>
    <h3>核实证据</h3><p>在案卷中点开图片，查看原始尺寸和出处。支持或反驳表示材料针对某个待证事实，核对原件的状态由录入人标注。开庭后，你可以在自己的轮次添加材料。视频只提取选定帧的文字。</p>
    <h3>配置模型</h3><p>在模型设置中输入服务地址、模型 ID 和密钥。测试后应用设置，选择模型开庭。请先脱敏。每次调用包含双方陈述、材料摘要、相关法条、本方背景和已经发表的庭审记录。图片不外发。</p>
    <h3>复核与保存</h3><p>原案结论在主动对照时展示。点击回应或法条标签核对依据，点击证据编号可在闭庭后模拟去掉该项。刷新前请导出报告。互动记录在服务内存中暂存，正常闭庭或退出后清除，超时会话在下次开庭时回收。</p>
    <div class="note">课程模拟，请勿将输出用作正式裁判或法律意见。编号校验无法证明模型的每句话都准确。</div></div>`);
}
function liveStatus(){return `<small class="liveStatus">${live.waiting?"轮到你了":paused?"已暂停":"正在庭审"}</small>`}
function drawSeat(){
  const el=$("#seatBar");if(!el)return;
  if(!active()){
    el.innerHTML=`<div class="seatReady"><div class="seatInfo"><label>我的席位<select id="seat" aria-label="我的席位">${selectOpts(seatNames,seat)}</select></label>
      <label>辩论轮数<select id="rounds" aria-label="辩论轮数">${selectOpts({"1":"1 轮","2":"2 轮","3":"3 轮","4":"4 轮"},String(rounds))}</select></label>
      <label>RAG 检索<select id="useRag" aria-label="RAG 检索">${selectOpts({"1":"开启","0":"关闭"},useRAG?"1":"0")}</select></label>
      <label>博弈收敛<select id="useEarlyStop" aria-label="博弈收敛">${selectOpts({"1":"自动早停","0":"跑满轮数"},useEarlyStop?"1":"0")}</select></label>
      <span class="seatTip">${result?.live?"本轮已归档":result?"当前为本地预演":"等待案卷"}</span></div>
      ${btn("begin",result?.live?"再次开庭":"进入庭审","arrow","btn primary enter")}</div>
      ${seat==="hotseat"?`<div class="hotseatBar"><small>本机轮流接管席位：</small>${hotSeatRoles.map(r=>`<label><input type="checkbox" name="hotseat" value="${r}" ${hotSeats.has(r)?"checked":""}>${seatNames[r]}</label>`).join("")}</div>`:""}`;
    return;
  }
  const now=live.next;
  if(live.waiting){
    const links=live.events.filter(e=>!["clerk"].includes(e.role));
    const options={"0":"回应上一条",...Object.fromEntries(links.map(e=>[String(e.seq),"#"+e.seq+" "+C.roles[e.role]]))};
    const topics={"":"选择争点",...Object.fromEntries(result.findings.map(f=>[f.key,f.title]))};
    const curSeat=live.active_seat||live.seat;
    const isHot=(live.seats||[]).length>1;
    el.innerHTML=`<div class="composer"><div class="row"><strong>${seatNames[curSeat]} · 轮到你发言${isHot?` <span class="hotBadge">热座接管</span>`:""}</strong>${btn("end","退出本轮","","textButton")}</div>
    <p class="sub">${h(now.instruction)}</p>
    <textarea id="speech" aria-label="我的发言" maxlength="3000" placeholder="直接陈述或反驳对方。按 Ctrl + Enter 发送。">${h(editText)}</textarea>
    <div class="composeRefs">${draft.evidence.map(e=>btn("cite",e.id,"",selectedRefs.has(e.id)?"chip selected":"chip",e.id)).join("")}
    ${pendingEvidence.map(e=>btn("uncite",e.id+" ×","","chip selected",e.id)).join("")}${btn("attachment","补证","paperclip","link")}</div>
    <div class="row"><div class="actions"><select id="replyTo" aria-label="回应发言">${selectOpts(options,String(replyTo))}</select><select id="sTopic" aria-label="关联争点">${selectOpts(topics,selectedTopic)}</select></div>
    ${btn("send","提交发言","send","btn primary")}</div>${liveError?`<small class="error">${h(liveError)}</small>`:""}</div>`;
    $('[data-act="send"]').disabled=processing;
  }else{
    el.innerHTML=`<div class="waiting"><div><strong>${h(now.phase)} · ${C.roles[now.role]}</strong>
      <p class="sub">${liveError?h(liveError):paused?"已暂停，在本轮继续。":useAI?"正在生成发言…":"正在整理案卷…"}</p></div>
      <div class="actions">${paused?btn("next",provider?"用模型继续":"继续","play","btn primary")+(provider?btn("localContinue","离线继续","","btn"):""):btn("pause","暂停","pause","btn")}
      ${btn("end","退出本轮","","textButton")}</div></div>`;
  }
}
function consent(){
  if(!provider)return false;
  const host=provider.server?C.model.host:new URL(provider.base_url).host;
  return confirm("本轮将使用 "+provider.model+"（"+host+"）。每次请求会发送双方陈述、材料摘录、相关法条、发言历史及对应角色背景和代理意见，可能产生费用。已确认脱敏并允许发送？");
}
async function begin(){
  if(busy||active())return;
  if(processing)return toast("正在等待上一次请求结束，请稍候。");
  const c=clone(draft);
  const isHot=seat==="hotseat";
  const seatsArr=isHot?[...hotSeats]:[];
  if((seat==="p"||hotSeats.has("p")&&isHot)&&!c.plaintiff.trim())c.plaintiff="原告将在本人席位陈述。";
  if((seat==="d"||hotSeats.has("d")&&isHot)&&!c.defendant.trim())c.defendant="被告将在本人席位陈述。";
  if(!c.plaintiff.trim()||!c.defendant.trim()){editFile();return}
  if(result?.live&&!confirm("再次开庭会替换本轮庭审记录。请先导出需要保留的报告。继续吗？"))return;
  if(provider&&!consent())return;
  busy=true;stop();
  try{
    const baseline=await api("hearing",{...c,use_model:false});
    const payload={docket:c,seat:isHot?(seatsArr[0]||"p_lawyer"):seat,seats:seatsArr,rounds,rag:useRAG,early_stop:useEarlyStop,case_id:caseMeta?.id||""};
    const room=await api("live",payload);
    beforeLive={draft:clone(draft),snapshot,result,previous,replayCase,view};
    live=room;useAI=!!provider;liveError="";paused=false;replayCase=null;previous=null;pendingEvidence=[];
    selectedTopic="";selectedRefs.clear();editText="";replyTo=0;
    result={...baseline,events:room.events};snapshot=clone(room.docket);draft=clone(snapshot);view="record";focus="";
    perspective=isHot?"court":(seat==="p"||seat==="d"?"party":seat);
    render();
  }finally{busy=false}
  await pump();
}
function acceptState(state){
  live=state;draft=clone(state.docket);snapshot=clone(draft);focus="";cursor=state.events.length;
  if(state.result){
    result=state.result;
    if(beforeLive?.snapshot?.kind===snapshot.kind&&JSON.stringify(snapshot)!==JSON.stringify(beforeLive.snapshot))previous=beforeLive;
    view="opinion";beforeLive=null;
    api("live/"+state.id+"/close",{}).catch(()=>{});
    live=null;render();return;
  }
  result.events=state.events;view="record";
  if($("#stage")){renderStage();renderLeft();drawSteps()}
}
async function pump(){
  if(processing||!active()||live.waiting)return;
  processing=true;liveError="";
  try{
    while(active()&&!live.waiting&&!paused){
      drawSeat();const expected=live.id;
      const data=await api("live/"+expected,{revision:live.revision,provider:useAI?payloadFor(provider):null});
      if(!active()||expected!==live.id)return;
      acceptState(data);
      if(active()&&!live.waiting&&!useAI)await new Promise(resolve=>setTimeout(resolve,320));
    }
  }catch(e){if(active()){paused=true;liveError=e.message}}
  finally{processing=false;drawSeat()}
}
async function submitTurn(){
  if(!active()||!live.waiting||processing)return;
  if(!editText.trim())return toast("请填写发言内容。");
  processing=true;drawSeat();
  try{
    const request={revision:live.revision,speech:editText.trim(),topic:selectedTopic,refs:[...selectedRefs],reply:replyTo||null,evidence:pendingEvidence};
    const state=await api("live/"+live.id,request);
    if(!active()||state.id!==live.id)return;
    editText="";replyTo=0;selectedTopic="";selectedRefs.clear();pendingEvidence=[];liveError="";
    acceptState(state);
  }catch(e){liveError=e.message;drawSeat()}finally{processing=false;drawSeat()}
  await pump();
}
async function abandon(){
  if(!active()||!confirm("退出后将清除这轮未完成的发言，返回开庭前的案卷。确定退出？"))return;
  const id=live.id;live=null;paused=true;pendingEvidence=[];
  ({draft,snapshot,result,previous,replayCase,view}=beforeLive);beforeLive=null;render();
  await api("live/"+id+"/close",{});
}
function toggleCite(id){
  if(!active()||!live.waiting)return;
  if(selectedRefs.has(id))selectedRefs.delete(id);else selectedRefs.add(id);
  if(!selectedTopic)selectedTopic=proofById(draft,id)?.topics[0]||"";
  drawSeat();
}
document.addEventListener("input",e=>{if(e.target.id==="speech")editText=e.target.value});
document.addEventListener("keydown",e=>{if(e.target.id==="speech"&&e.key==="Enter"&&(e.ctrlKey||e.metaKey))submitTurn()});
document.addEventListener("change",({target:t})=>{
  if(t.id==="rounds")rounds=Number(t.value);
  if(t.id==="useRag")useRAG=t.value==="1";
  if(t.id==="useEarlyStop")useEarlyStop=t.value==="1";
  if(t.id==="seat"){seat=t.value;drawSeat()}
  if(t.name==="hotseat"){
    if(t.checked)hotSeats.add(t.value);
    else if(hotSeats.size>1)hotSeats.delete(t.value);
    else{t.checked=true;toast("热座模式至少保留 1 个真人席位。")}
  }
  if(t.id==="sTopic")selectedTopic=t.value;
  if(t.id==="replyTo")replyTo=Number(t.value);
});
