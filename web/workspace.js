"use strict";

const main = document.querySelector("#workspace");
const account = document.querySelector("#account");
const notice = document.querySelector("#notice");
const mediaDialog = document.querySelector("#media-dialog");
const stages = document.querySelector("#rail-stages");
const railAccount = document.querySelector("#rail-account");
const railNew = document.querySelector("#rail-new");
const state = {user: null, config: null, case: null, run: null, inspector: "proofs", automation: null};
let mediaUrl, mediaRequest;

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, value);
  }
  node.append(...children.filter(child => child !== null && child !== undefined));
  return node;
}
const text = (value, className) => el("p", {class: className}, value);
const card = (...children) => el("section", {class: "card"}, ...children);
const actions = (...children) => el("div", {class: "actions"}, ...children);
const link = (label, href) => el("a", {href}, label);
const label = (name, input) => el("label", {}, name, input);
const tag = (value, tone = "") => el("span", {class: "tag " + tone}, value);
const kindNames = {loan: "民间借贷", general: "一般民事争议", copyright: "著作权争议"};
const sideName = seat => seat === "p" ? "原告" : "被告";
const heading = (title, subtitle, aside = null) => el("header", {class: "page-heading"},
  el("div", {}, el("h1", {}, title), subtitle ? text(subtitle, "muted") : null), aside);
const panel = (className, ...children) => el("section", {class: "card " + className}, ...children);
function screen(name, ...children) {
  const reset = main.dataset.screen !== name;
  main.dataset.screen = name;
  main.className = "screen " + name;
  main.replaceChildren(...children.filter(child => child !== null && child !== undefined));
  if (name !== "hearing-screen") stages.replaceChildren();
  if (reset) main.scrollTop = 0;
}
function anchorButton(title, work) { return button(title, work, "quiet"); }
const field = (name, value = "", type = "text", max = 8000, placeholder = "") =>
  el("input", {name, type, value, maxlength: max, placeholder});
function area(name, value = "", max = 8000, placeholder = "") {
  const input = el("textarea", {name, maxlength: max, placeholder}, value);
  return input;
}
const hint = value => el("p", {class: "field-hint"}, value);
const checkRow = (name, title, note = "", checked = false) =>
  el("label", {class: "check-row"},
    el("input", {name, type: "checkbox", ...(checked ? {checked: ""} : {})}),
    el("span", {class: "check-copy"}, el("strong", {}, title), note ? el("small", {}, note) : null));
function select(name, choices, value) {
  const input = el("select", {name}, ...choices.map(([key, title]) => el("option", {value: key}, title)));
  input.value = value ?? choices[0]?.[0] ?? "";
  return input;
}

function showNotice(message, error = false) {
  notice.hidden = !message;
  notice.textContent = message;
  notice.className = error ? "error" : "";
}
async function api(url, {method = "GET", data, file} = {}) {
  const headers = method === "GET" ? {} : {"X-Court": "1"};
  if (data !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(url, {
    method, headers, body: file ?? (data === undefined ? undefined : JSON.stringify(data)),
    credentials: "same-origin",
  });
  const body = await response.json();
  if (!response.ok) {
    const error = new Error(body.detail || "操作未能完成。");
    error.status = response.status;
    throw error;
  }
  return body;
}
const post = (url, data = {}) => api(url, {method: "POST", data});
const caseUrl = () => "/api/cases/" + state.case.id;
const runUrl = () => caseUrl() + "/runs/" + state.run.id;

function handler(work) {
  return async event => {
    event.preventDefault();
    const target = event.submitter || event.currentTarget;
    if (target.disabled) return;
    target.disabled = true;
    showNotice("");
    try { await work(event); }
    catch (error) { showNotice(error.message, true); }
    finally { target.disabled = false; }
  };
}
function button(title, work, style = null) {
  const node = el("button", {type: "button", class: style}, title);
  node.addEventListener("click", handler(work));
  return node;
}
function form(title, work, ...children) {
  const node = el("form", {}, ...children, el("button", {type: "submit", class: "primary"}, title));
  node.addEventListener("submit", handler(event => work(new FormData(event.currentTarget))));
  return node;
}
function navigation() {
  const demo = el("a", {href: "/demo", class: "nav-link"}, "公开案例演示");
  if (!state.user) {
    account.replaceChildren(demo);
    railNew.replaceChildren();
    railAccount.replaceChildren();
    return;
  }
  account.replaceChildren(button("我的案件", listCases, "nav-link active"), demo);
  railNew.replaceChildren(button("＋ 新建案件", () => showCaseForm(), "rail-primary"));
  const initial = (state.user.email || "我").slice(0, 1).toUpperCase();
  railAccount.replaceChildren(el("div", {class: "rail-user"},
    el("span", {class: "rail-avatar", "aria-hidden": "true"}, initial),
    el("div", {class: "rail-user-copy"}, el("small", {}, "当前账号"), el("strong", {}, state.user.email))),
    anchorButton("退出登录", async () => {
      await post("/api/account/logout");
      state.user = state.case = state.run = null;
      showLogin();
    }));
}
function showLogin(register = false, reset = false) {
  navigation();
  const fields = reset ? [] : [label("邮箱", field("email", "", "email", 254, "name@example.com"))];
  const password = field("password", "", "password", 128, register || reset ? "设置至少 12 位密码" : "输入密码");
  password.required = true;
  password.minLength = 12;
  password.autocomplete = register || reset ? "new-password" : "current-password";
  const submit = form(reset ? "重设密码" : register ? "注册并进入工作台" : "登录工作台", async data => {
    const request = Object.fromEntries(data);
    if (reset) {
      request.token = new URLSearchParams(location.hash.slice(1)).get("reset");
      await post("/api/account/reset", request);
      history.replaceState(null, "", "/");
      showLogin();
      showNotice("密码已重设，请重新登录。");
      return;
    }
    state.user = await post("/api/account/" + (register ? "register" : "login"), request);
    await listCases();
  }, ...fields, label("密码", password), reset ? null : hint("密码至少 12 位字符。"));
  const section = panel("auth-form",
    el("span", {class: "eyebrow"}, reset ? "账号安全" : register ? "注册账号" : "私有工作台"),
    el("h1", {}, reset ? "重设密码" : register ? "创建你的工作台" : "登录工作台"),
    text(reset ? "输入新密码后，旧会话将全部退出。" : "保存私有案卷，从上次进度继续。", "muted"),
    submit,
    actions(anchorButton(register || reset ? "返回登录" : "注册新账号", () => showLogin(!register && !reset)),
      !reset && !register ? anchorButton("忘记密码？", showForgot) : null));
  screen("auth-screen", el("div", {class: "auth-layout"},
    el("section", {class: "auth-hero"}, el("div", {class: "hero-copy"},
      el("span", {class: "hero-badge"}, "听讼 · 模拟法庭"),
      el("h2", {}, "把庭审先走一遍"),
      text("带着自己的陈述和证据，听法官与双方如何交锋，再看看补充材料能否改变结果。"),
      el("a", {class: "hero-demo-link", href: "/demo"}, "不想登录？先看公开案例演示 →")),
      el("ul", {class: "hero-steps"},
        ...[["整理案卷", "上传材料、核对证据、标注出处"], ["旁听攻防", "法官主持，双方分条陈述与质证"], ["对比补证", "反事实推演，看看结果如何变化"]].map(([title, note]) =>
          el("li", {}, el("strong", {}, title), el("span", {}, note))))),
    section));
}
function showForgot() {
  screen("form-screen", card(el("h1", {}, "找回密码"), form("发送重设链接", async data => {
    await post("/api/account/forgot", Object.fromEntries(data));
    showNotice("如果该邮箱已注册，请查收密码重设邮件。");
  }, label("邮箱", field("email", "", "email", 254))), button("返回登录", () => showLogin())));
}
async function listCases() {
  navigation();
  const [cases, templates] = await Promise.all([api("/api/cases"), api("/api/cases/practice")]);
  state.case = state.run = null;
  const published = state.config.public.find(item => item.id === "BJ23");
  const sampleAssets = published ? Object.values(published.attachments || {}).flat().slice(0, 2) : [];
  const finished = cases.reduce((total, item) => total + (Number(item.runs) || 0), 0);
  screen("dashboard",
    heading("我的案件", "整理陈述与证据、预演双方庭审，看看哪些材料会改变模拟结果。",
      button("＋ 新建案件", () => showCaseForm(), "primary")),
    el("section", {class: "saved-cases", "aria-label": "已保存案卷"},
      el("div", {class: "section-heading"}, el("h2", {}, "已保存案卷"),
        el("span", {class: "count-pill"}, cases.length + " 个案卷"),
        el("span", {class: "count-pill"}, finished + " 场庭审记录")),
      panel("case-list", ...(cases.length ? cases.map(item => el("article", {class: "case-row"},
        el("div", {class: "case-icon", "aria-hidden": "true"}, "卷"),
        el("div", {class: "case-name"}, el("h3", {}, item.title),
          el("div", {class: "meta"}, tag(kindNames[item.kind] || "民事争议"), tag("我是" + sideName(item.seat)),
            item.runs ? el("span", {class: "meta-dot"}, "已有 " + item.runs + " 场庭审记录") : el("span", {class: "meta-dot"}, "尚未开庭"))),
        button("进入案卷", () => openCase(item.id), "secondary"))) :
        [text("还没有案卷。可以新建案件，或从下方体验案例开始。", "empty-state")]))),
    el("section", {class: "practice-section", "aria-label": "体验案例"},
      el("div", {class: "section-heading"}, el("h2", {}, "体验案例"), text("内置双方陈述与证据材料，创建后可直接开庭预演。", "muted")),
      el("div", {class: "practice-grid"}, ...templates.map((item, index) => panel("practice-card",
        el("div", {class: "practice-top"}, el("span", {class: "practice-index"}, String(index + 1).padStart(2, "0")),
          tag(item.label, "green"), el("span", {class: "meta"}, "我是" + sideName(item.seat))),
        el("h3", {}, item.question), text(item.summary, "muted"),
        button("创建此案卷", async () => {
          const result = await post("/api/cases/practice/" + item.key);
          await openCase(result.id);
        }, "secondary"))))),
    published ? panel("public-feature",
      el("div", {class: "album"}, ...sampleAssets.map(id => publicThumbnail(state.config.manifest[id]))),
      el("div", {class: "public-copy"}, el("span", {class: "eyebrow"}, "公开案例"),
        el("h2", {}, published.title || "公开案例预览"),
        text("查看公开判决附图，也可以在自己的工作台里预演这个案例。", "muted"),
        button("用此公开案例预演", async () => {
          const result = await post("/api/cases", {seat: "p", docket: published.docket});
          await openCase(result.id);
        }, "secondary"))) : null);
}
function showCaseForm(saved = null) {
  const docket = saved?.docket || {};
  const kinds = Object.entries(kindNames);
  const submit = form("保存并进入案卷", async data => {
    const values = Object.fromEntries(data);
    const mine = values.mine.trim();
    if (!mine) throw new Error("请填写你想在庭审中说明的事实和诉求。");
    const other = values.other.trim() || "对方陈述目前不清楚。";
    const input = {seat: values.seat, docket: {
      title: values.title, kind: values.kind, occurred: values.occurred || null,
      plaintiff: values.seat === "p" ? mine : other, defendant: values.seat === "d" ? mine : other,
    }};
    const opened = saved ? await api("/api/cases/" + saved.id, {method: "PUT", data: input}) :
      await post("/api/cases", input);
    await openCase(opened.id);
  },
  el("div", {class: "form-grid"},
    fieldGroup("案件名称", field("title", docket.title || "", "text", 80, "例如：朋友间的借款争议"), "给案卷起一个方便识别、不会泄露隐私的名称"),
    fieldGroup("争议类型", select("kind", kinds, docket.kind), "不同类型会对应不同的审查争点与法条"),
    fieldGroup("关键事实发生日（选填）", field("occurred", docket.occurred || "", "date"), "用于判断应当适用哪一版本的法条"),
    fieldGroup("我在庭审中的身份", select("seat", [["p", "原告"], ["d", "被告"]], saved?.seat), "决定发言顺序、举证责任与界面视角"),
    fieldGroup("我的陈述和诉求（必填）", area("mine", saved?.seat === "d" ? docket.defendant : docket.plaintiff || "", 8000,
      "按时间顺序写清经过、金额和你的诉求，例如：某年某月转账多少，对方何时到期未还……"), "越具体、越有材料对应，模拟分析越有参考价值", "span-2"),
    fieldGroup("我知道的对方说法（选填）", area("other", saved?.seat === "d" ? docket.plaintiff : docket.defendant || "", 8000,
      "如果不清楚可以留空，系统会标注为待核实"), "用于模拟对方的抗辩与质证方向", "span-2")));
  screen("form-screen", heading(saved ? "修改案卷" : "新建案件", "先写清你知道的事实和诉求，保存后即可上传证据并开始模拟庭审。"),
    panel("paper-form", submit, actions(anchorButton("取消并返回", () => saved ? openCase(saved.id) : listCases()))));
}
function fieldGroup(title, input, note = "", className = "") {
  return el("label", {class: "field-group " + className}, el("span", {class: "field-title"}, title), input,
    note ? el("small", {class: "field-hint"}, note) : null);
}

mediaDialog.addEventListener("close", () => {
  mediaRequest?.abort();
  mediaRequest = null;
  if (mediaUrl) URL.revokeObjectURL(mediaUrl);
  mediaUrl = null;
  mediaDialog.replaceChildren();
});
function openMedia(title, content, note = null) {
  const area = el("div", {class: "media-body"}, content);
  mediaDialog.replaceChildren(el("header", {class: "media-head"},
    el("h2", {id: "media-title"}, title), button("关闭", () => mediaDialog.close(), "quiet")),
    area, note ? el("div", {class: "media-note"}, note) : "");
  mediaDialog.showModal();
  return area;
}
function publicThumbnail(asset) {
  const thumbnail = button("", () => openMedia(asset.location,
    el("img", {src: asset.path, alt: asset.location}),
    el("a", {href: asset.origin, target: "_blank", rel: "noopener noreferrer"}, "查看公开来源")));
  thumbnail.setAttribute("aria-label", "放大图片：" + asset.location);
  thumbnail.append(el("img", {src: asset.path, alt: "", loading: "lazy"}));
  return thumbnail;
}
async function previewUpload(material, locator = null) {
  const href = caseUrl() + "/materials/" + material.id + "/file";
  const description = link("下载原文件", href);
  const note = locator ? locatorLabel(locator) : null;
  const meta = el("div", {class: "media-meta"}, note ? text("定位 · " + note, "muted") : null, description);
  const target = openMedia(material.filename, text("正在读取材料…", "muted"), meta);
  if (material.media_type === "application/pdf") {
    target.replaceChildren(text(locator?.page ? "PDF 第 " + locator.page + " 页。页面内不渲染 PDF，请下载后按页核对。" : "PDF 请下载后核对。", "muted"));
    return;
  }
  const request = new AbortController();
  mediaRequest = request;
  try {
    const response = await fetch(href, {signal: request.signal, credentials: "same-origin"});
    if (!response.ok) throw new Error("材料暂时无法预览。");
    const blob = await response.blob();
    if (request.signal.aborted || request !== mediaRequest) return;
    mediaUrl = URL.createObjectURL(blob);
    if (material.media_type.startsWith("image/")) {
      target.replaceChildren(el("img", {src: mediaUrl, alt: material.filename}));
    } else {
      const tagName = material.media_type.startsWith("audio/") ? "audio" : "video";
      const player = el(tagName, {src: mediaUrl, controls: "", preload: "metadata",
        "aria-label": material.filename});
      target.replaceChildren(player);
      if (locator?.start_ms != null) {
        player.addEventListener("loadedmetadata", () => { player.currentTime = locator.start_ms / 1000; });
      }
    }
  } catch (error) {
    if (!request.signal.aborted) target.replaceChildren(text(error.message, "muted"));
  }
}
function clockOf(milliseconds) {
  const total = Math.floor(Number(milliseconds) / 1000);
  return String(Math.floor(total / 60)).padStart(2, "0") + ":" + String(total % 60).padStart(2, "0");
}
function locatorLabel(locator) {
  const parts = [];
  if (locator.asset) parts.push(locator.asset);
  if (locator.page) parts.push("第 " + locator.page + " 页");
  if (locator.start_ms !== null && locator.start_ms !== undefined) {
    parts.push(clockOf(locator.start_ms) + (locator.end_ms ? "–" + clockOf(locator.end_ms) : " 起"));
  }
  if (locator.label) parts.push(locator.label);
  return parts.join(" · ") || "未标注";
}
async function openLocator(evidence, locator) {
  const practiceAudio = state.case.practice?.key === "contract-delivery" &&
    evidence.id === "E03" && evidence.category === "witness";
  const material = (state.case.materials || []).find(item => item.evidence_code === evidence.id);
  if (practiceAudio) {
    const area = openMedia("证人陈述 · 合成朗读",
      el("audio", {src: "/static/exhibits/practice-witness.wav", controls: "", preload: "metadata"}),
      text("定位 · " + locatorLabel(locator), "muted"));
    const player = area.querySelector("audio");
    if (locator.start_ms != null) {
      player.addEventListener("loadedmetadata", () => { player.currentTime = locator.start_ms / 1000; });
    }
    return;
  }
  if (!material) {
    showNotice(evidence.id + " 的定位：" + locatorLabel(locator) + "（该材料没有可预览的附件）");
    return;
  }
  await previewUpload(material, locator);
}
function showLocators(evidenceId) {
  const evidence = state.case.docket.evidence.find(item => item.id === evidenceId);
  const list = el("div", {class: "locator-list"});
  const render = () => {
    const rows = (evidence.locators || []).map((locator, index) => el("div", {class: "locator-item"},
      text(locatorLabel(locator)),
      button("删除", async () => {
        const next = evidence.locators.filter((_, position) => position !== index);
        const result = await api(caseUrl() + "/evidence/" + evidence.id + "/locators",
          {method: "PUT", data: {locators: next}});
        evidence.locators = result.evidence.locators;
        render();
      }, "quiet")));
    list.replaceChildren(...(rows.length ? rows : [text("还没有定位。可以只填页码，或填音频起止秒。", "muted")]));
  };
  render();
  const submit = form("添加定位", async data => {
    const locator = {
      page: data.get("page") ? Number(data.get("page")) : null,
      start_ms: data.get("start") ? Math.round(Number(data.get("start")) * 1000) : null,
      end_ms: data.get("end") ? Math.round(Number(data.get("end")) * 1000) : null,
      label: (data.get("label") || "").trim(),
    };
    const result = await api(caseUrl() + "/evidence/" + evidence.id + "/locators",
      {method: "PUT", data: {locators: [...(evidence.locators || []), locator]}});
    evidence.locators = result.evidence.locators;
    render();
    showNotice("定位已保存。");
  },
  label("页码（PDF 或图片）", field("page", "", "number")),
  label("音频开始（秒）", field("start", "", "number")),
  label("音频结束（秒，可留空）", field("end", "", "number")),
  label("标签（可留空）", field("label", "", "text", 80)));
  screen("form-screen", heading("材料定位", evidence.id + " · " + evidence.name),
    card(text("定位只记录位置，不复制原件。庭审里点定位，能回到那一页或那一刻。", "muted"), list),
    card(submit), button("返回案卷", () => openCase(state.case.id)));
}
function evidenceEntries(docket, manage = false) {
  const saved = state.case;
  const catalog = state.config.public.find(item => item.docket.title === docket.title);
  const files = saved.materials.filter(material => manage || docket.evidence.some(item => item.id === material.evidence_code));
  const materials = docket.evidence.map(item => {
    const publicMatch = catalog?.docket.evidence.find(original => original.id === item.id && original.text === item.text);
    const assets = publicMatch ? (catalog.attachments?.[item.id] || []).map(id => state.config.manifest[id]).filter(Boolean) : [];
    const practiceAudio = saved.practice?.key === "contract-delivery" && item.id === "E03" && item.category === "witness";
    return el("section", {class: "evidence-line", "data-evidence": item.id},
      el("details", {class: "evidence-row"}, el("summary", {}, item.id + " · " + item.name),
        text(sideName(item.side) + "提交", "muted"), text(item.text, "speech")),
      item.locators?.length ? el("div", {class: "locator-row"}, ...item.locators.map(locator =>
        button(locatorLabel(locator), () => openLocator(item, locator), "locator-chip"))) : null,
      manage ? el("div", {class: "evidence-tools"}, button("标注材料位置", () => showLocators(item.id), "quiet")) : null,
      ...(assets.length ? [el("div", {class: "album"}, ...assets.map(publicThumbnail))] : []),
      practiceAudio ? el("div", {class: "training-audio"}, text("证人陈述 · 合成朗读", "muted"),
        el("audio", {src: "/static/exhibits/practice-witness.wav", controls: "", preload: "none",
          "aria-label": "司机证人陈述的模拟朗读"})) : null);
  });
  return [...materials, ...files.map(material => {
    const playable = /^(image|audio|video)\//.test(material.media_type);
    return el("div", {class: "attachment-row"},
      el("div", {}, link(material.filename, caseUrl() + "/materials/" + material.id + "/file"),
        el("div", {class: "meta"}, tag(material.evidence_code || "待登记"))),
      playable ? anchorButton("预览原件", () => previewUpload(material)) : null,
      manage ? anchorButton(material.version ? "修改登记信息" : "登记为证据", () => showConfirmation(material)) : null);
  })];
}

async function openCase(id) {
  state.config = await api("/api/config");
  state.case = await api("/api/cases/" + id);
  state.run = null;
  state.inspector = "proofs";
  const saved = state.case;
  const model = state.config.model;
  const modes = [["auto", "由法官决定（推荐，不设轮数上限）"], ["1", "固定 1 轮（对照演示）"],
    ["2", "固定 2 轮（对照演示）"], ["3", "固定 3 轮（对照演示）"], ["4", "固定 4 轮（对照演示）"]];
  let starting = false;
  async function startHearing(data, automatic) {
    if (starting) return;
    if (!model.available) throw new Error("请先在本机配置 DeepSeek API Key 或自研模型，再发起庭审。");
    if (model.external && !data.has("consent")) throw new Error("请勾选同意向模型发送本案材料，再开始庭审。");
    starting = true;
    const rounds = data.get("rounds");
    const hotseat = data.has("hotseat") ? {seats: ["p_lawyer", "d_lawyer"]} : {};
    try {
      const run = await post(caseUrl() + "/runs", {
        consent: data.has("consent"), ...(rounds === "auto" ? {} : {rounds: Number(rounds)}),
        ...hotseat, web_search: data.has("web"), code_network: data.has("code_network"),
      });
      if (state.case?.id !== id) return;
      renderRun(run);
      if (automatic) await playHearing(run);
    } finally {
      starting = false;
    }
  }
  const start = form("逐步开庭", data => startHearing(data, false),
    fieldGroup("辩论轮数", select("rounds", modes), "默认由法官根据争议是否收敛决定何时进入评议；固定轮数仅用于对照演示。"),
    state.case.seat === "court" ? null :
      checkRow("hotseat", "本机热座演示", "原告律师与被告律师均由本机 AI 扮演，适合教学演示。"),
    checkRow("web", "庭审中联网检索公开法律资料", "未配置检索服务时自动跳过，不会伪造引用来源。", true),
    checkRow("code_network", "允许角色编写的 Python 访问网络", "默认禁止，推荐保持关闭；开启后角色代码可对外发送请求，请只用于不含敏感信息的案卷。"),
    el("div", {class: "model-status"},
      tag(model.available ? "模型已就绪" : "模型未配置", model.available ? "green" : "amber"),
      el("span", {}, model.available ? "当前模型 · " + model.model : "请先配置 DeepSeek API Key 或自研模型")),
    model.available && model.external ?
      checkRow("consent", "同意向模型发送案卷文本与庭审记录", "案卷陈述、证据摘录与庭审记录将发送给当前配置的模型服务。") : null);
  const manual = start.querySelector("[type=submit]");
  manual.className = "secondary";
  manual.textContent = "逐步开庭";
  start.append(
    el("p", {class: "mode-note"}, "一键自动：系统连续推进至模拟判决。逐步开庭：在每个发言节点停下来，由你确认、继续或亲自陈述。"),
    el("div", {class: "mode-actions"},
      button("一键自动庭审", () => startHearing(new FormData(start), true), "primary"), manual));
  if (!model.available) start.append(anchorButton("刷新模型状态", () => openCase(id)));
  const upload = form("上传附件", async data => {
    const file = data.get("file");
    if (!file?.size) throw new Error("请先选择要上传的附件。");
    await api(caseUrl() + "/materials?name=" + encodeURIComponent(file.name), {method: "POST", file});
    await openCase(id);
  }, label("选择图片、PDF、CSV 流水、文本或音视频",
    el("input", {name: "file", type: "file",
      accept: ".jpg,.jpeg,.png,.webp,.bmp,.pdf,.csv,.txt,.mp3,.wav,.m4a,.mp4,.webm"})));
  const practiceNote = saved.practice ? panel("practice-note",
    el("span", {class: "eyebrow"}, "补证练习"),
    el("h2", {}, "补交材料，再推演一次"),
    text("先完成一场原庭审，解锁一份补充材料，再回到质证节点对比补交前后的结果。", "muted"),
    saved.docket.evidence.some(item => item.id === saved.practice.supplement.id) ?
      tag("补充材料 " + saved.practice.supplement.id + " 已解锁", "green") :
      button("解锁补充材料 " + saved.practice.supplement.id, async () => {
        const added = await post(caseUrl() + "/practice-supplement");
        await openCase(id);
        showNotice("已解锁补充材料 " + added.id + "，可回到庭审结果中选择补交推演。");
      }, "secondary")) : null;
  let preview = null;
  try { preview = await post("/api/hearing", {...saved.docket, use_model: false}); }
  catch (error) { preview = null; }
  const savedRuns = saved.runs.length ? el("div", {class: "saved-runs"},
    el("h3", {}, "已有庭审记录"),
    ...saved.runs.map((run, index) => el("div", {class: "saved-run"},
      el("div", {class: "saved-run-copy"},
        el("strong", {}, "第 " + (index + 1) + " 场 · " + (run.completed ? "已完成" : "进行中")),
        text(run.completed ? (run.parent_id ? "补证推演已生成模拟判决" : "已生成模拟判决，可继续查看或推演") :
          "已保存 " + run.current_revision + " 次发言，可继续推进", "muted")),
      anchorButton((run.completed ? run.parent_id ? "查看推演结果" : "查看庭审结果" :
        run.parent_id ? "继续推演" : "继续这场庭审"),
        async () => renderRun(await api(caseUrl() + "/runs/" + run.id)))))) :
    text("还没有庭审记录。选择上方方式发起第一场模拟庭审。", "muted");
  screen("case-screen",
    el("div", {class: "back-row"}, anchorButton("‹ 返回我的案件", listCases),
      tag((kindNames[saved.docket.kind] || "民事争议"), "green"), tag("我是" + sideName(saved.seat))),
    heading(saved.docket.title, "整理陈述与证据，或直接发起模拟庭审。",
      button("编辑案卷信息", () => showCaseForm(saved), "secondary")),
    el("div", {class: "grid case-grid"},
      el("div", {class: "case-main"},
        panel("statement-sheet", el("div", {class: "section-heading"}, el("h2", {}, "双方陈述"), tag("案卷原文", "green")),
          el("div", {class: "party-block plaintiff"}, el("span", {class: "party-label"}, "原告陈述"), text(saved.docket.plaintiff, "speech")),
          el("div", {class: "party-block defendant"}, el("span", {class: "party-label"}, "被告陈述"), text(saved.docket.defendant, "speech"))),
        panel("evidence-sheet", el("div", {class: "section-heading"}, el("h2", {}, "案卷材料"),
          tag(saved.docket.evidence.length + " 份已登记证据"), button("检索案卷证据", showResearch, "secondary compact")),
          ...evidenceEntries(saved.docket, true),
          el("details", {class: "upload-drawer"}, el("summary", {}, "＋ 上传新附件（图片 / PDF / CSV / 音视频）"), upload))),
      el("aside", {}, panel("case-start", el("span", {class: "eyebrow"}, "模拟庭审"), el("h2", {}, "发起一场模拟庭审"),
        start, savedRuns), practiceNote)),
    ackReviewPanel(saved, preview),
    el("details", {class: "case-tools"}, el("summary", {}, "更多案件操作"), actions(
      button("导出案卷和庭审记录", exportCase),
      button("生成 1 小时 MCP 令牌", async () => {
        const result = await post(caseUrl() + "/mcp-token");
        main.append(card(el("h2", {}, "本案 MCP 令牌"), text("授予本案已提交材料的读取权限，新令牌会使旧令牌失效。"),
          el("pre", {}, result.token)));
      }),
      button("删除案件", async () => {
        if (!confirm("删除此案件、附件及其全部推演记录？")) return;
        await api(caseUrl(), {method: "DELETE"});
        await listCases();
      }, "danger"))));
}
function ackReviewPanel(caseData, report) {
  const rows = (report?.findings || []).filter(finding => finding.ack_status);
  if (!rows.length) return null;
  const apply = async (key, decision) => {
    const docket = JSON.parse(JSON.stringify(caseData.docket));
    docket.ack_overrides = {...(docket.ack_overrides || {})};
    if (decision) docket.ack_overrides[key] = decision;
    else delete docket.ack_overrides[key];
    await api("/api/cases/" + caseData.id, {method: "PUT", data: {seat: caseData.seat, docket}});
    await openCase(caseData.id);
  };
  return panel("ack-review", el("h2", {}, "疑似自认复核"),
    text("被告陈述中疑似承认「自认事实」的内容，需由录入人确认或驳回；未经确认不按自认认定。", "muted"),
    ...rows.map(finding => el("div", {class: "ack-item"},
      el("div", {class: "row"}, el("strong", {}, finding.title),
        tag(ackNames[finding.ack_status] || finding.ack_status,
          finding.ack_status === "confirmed" ? "green" : finding.ack_status === "pending" ? "amber" : "")),
      finding.acknowledgment ? text("被告原话：" + finding.acknowledgment) : null,
      el("div", {class: "actions"},
        finding.ack_status === "pending" ? button("确认构成自认", () => apply(finding.key, "confirmed")) : null,
        finding.ack_status === "pending" ? button("驳回自认提示", () => apply(finding.key, "rejected")) : null,
        finding.ack_status !== "pending" ? button("恢复待核", () => apply(finding.key, null), "quiet") : null))));
}
async function exportCase() {
  const data = await api(caseUrl() + "/export");
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
  const download = el("a", {href: url, download: "tingsong-" + state.case.id + ".json"});
  download.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function showConfirmation(material, extracted = "") {
  const docket = state.case.docket;
  const evidence = docket.evidence.find(item => item.id === material.evidence_code);
  const next = ["", ...docket.evidence.map(item => Number(item.id.slice(1)))].reduce((a, b) => Math.max(a, b), 0) + 1;
  const topicChoices = state.config.groups[docket.kind].map(key => [key, state.config.topics[key].title]);
  const submit = form("确认登记为证据", async data => {
    const input = Object.fromEntries(data);
    input.topics = input.topic ? [input.topic] : [];
    delete input.topic;
    input.status = "checked";
    await post(caseUrl() + "/materials/" + material.id + "/confirm", input);
    await openCase(state.case.id);
  },
  label("证据编号", field("id", evidence?.id || "E" + String(next).padStart(2, "0"), "text", 5)),
  label("材料名称", field("name", evidence?.name || material.filename.slice(0, 80), "text", 80)),
  label("提交方", select("side", [["p", "原告"], ["d", "被告"]], evidence?.side || state.case.seat)),
  label("材料类型", select("category", [["material", "一般证据"], ["witness", "证人陈述"],
    ["expert", "鉴定意见"]], evidence?.category)),
  label("关联争点", select("topic", [["", "暂不选择"], ...topicChoices], evidence?.topics[0])),
  label("证明方向", select("direction", [["support", "支持"], ["against", "反驳"]], evidence?.direction)),
  label("同源分组（同一来源拆成多份时填相同组名，评分时合并去重）",
    field("source_group", evidence?.source_group || "", "text", 60)),
  label("核对过的原文或摘要", area("text", extracted || evidence?.text || "")));
  const controls = [button("返回案卷", () => openCase(state.case.id))];
  if (/\.(png|jpe?g|webp|bmp|pdf)$/i.test(material.filename)) {
    controls.push(button("提取文字", async () => {
      const result = await waitJob({kind: "ocr", material_id: material.id});
      showConfirmation(material, result.text);
      showNotice("请将提取结果与原件核对后再登记。");
    }));
  }
  if (material.version && /\.csv$/i.test(material.filename)) {
    controls.push(button("核对流水金额", () => showCalculation(material, "transfers")),
      button("整理时间线", () => showCalculation(material, "timeline")));
  }
  screen("form-screen", heading("登记证据", material.filename, null),
    panel("paper-form", text("核对材料内容后，为它指定证据编号、提交方与关联争点。登记后可在庭审中被引用。", "muted"), submit, actions(...controls)));
}

async function waitJob(data) {
  const base = caseUrl();
  const queued = await post(base + "/jobs", data);
  for (let i = 0; i < 95; i++) {
    const job = await api(base + "/jobs/" + queued.id);
    if (job.status === "done" && job.result) return job.result;
    if (job.status === "failed") throw new Error(job.result.error);
    showNotice(job.status === "running" ? "正在处理材料，请稍候。" : "任务已排队。");
    await new Promise(resolve => setTimeout(resolve, 750));
  }
  throw new Error("任务仍在后台处理，请稍后重试。");
}
async function showCalculation(material, kind) {
  const result = await waitJob({kind, material_id: material.id});
  const output = result.output;
  screen("form-screen", card(el("h1", {}, kind === "transfers" ? "流水核对" : "时间线"),
    text(material.evidence_code + " · " + material.filename),
    kind === "transfers" ? text("计入金额 " + output.total + " 元。待核对 " + output.pending.length +
      " 条，排除重复 " + output.duplicates.length + " 条。") :
      text("已整理 " + output.events.length + " 条，待核对 " + output.pending.length + " 条。"),
    el("details", {open: ""}, el("summary", {}, "查看结果"), el("pre", {}, JSON.stringify(output, null, 2))),
    el("details", {}, el("summary", {}, "查看代码和输入"),
      el("pre", {}, result.code), el("pre", {}, JSON.stringify(result.input, null, 2))),
    button("返回材料", () => showConfirmation(material))));
  showNotice("");
}
function showResearch() {
  const results = el("div", {"aria-live": "polite"});
  const kind = state.case.docket.kind;
  const topics = state.config.groups[kind].map(key => [key, state.config.topics[key].title]);
  const local = form("检索本案证据", async data => {
    const result = await post(caseUrl() + "/search", Object.fromEntries(data));
    results.replaceChildren(card(el("h2", {}, "本案证据匹配结果"),
      ...result.evidence.map(item => text(item.id + " " + item.name + " · " + item.excerpt)),
      ...result.laws.map(law => text(law.title + " · " + law.summary)),
      !result.evidence.length ? text("未找到相关证据。", "muted") : null));
  }, fieldGroup("事实、金额或争点关键词", field("query", "", "text", 300, "例如：转账、催款、合同约定"), "只在当前案卷内检索"),
  fieldGroup("限定争点", select("topic", [["", "全部争点"], ...topics]), "不选择时检索全部争点"));
  const online = form("联网检索公开法律资料", async data => {
    const result = await waitJob({kind: "research", query: data.get("query"), public_query: data.has("public")});
    const hits = items => items.map(item => el("div", {}, link(item.title, item.url), text(item.snippet, "muted")));
    results.replaceChildren(card(el("h2", {}, "支持方向 · 候选结果"), ...hits(result.support)),
      card(el("h2", {}, "反驳方向 · 候选结果"), ...hits(result.against)),
      text("搜索片段仅用于筛选线索，请打开原文核对版本和适用性。", "muted"));
    showNotice("");
  }, fieldGroup("可发往外部服务的公开关键词", field("query", "", "text", 110, "不要填写姓名、金额等隐私信息"), "将发送给已配置的公开检索服务"),
  checkRow("public", "我确认关键词不含案件中的个人信息", "如未配置联网检索服务，提交后会提示暂不可用。"));
  const checkDates = form("手工核对施行日期", async data => {
    const result = await post(caseUrl() + "/law-dates", {occurred: data.get("occurred"),
      effective: data.get("effective") || null, ends: data.get("ends") || null});
    results.replaceChildren(card(text(result.status)));
  }, label("案件发生日期", field("occurred", "", "date")),
  label("从原文查到的施行日期", field("effective", "", "date")),
  label("从原文查到的失效日期（如有）", field("ends", "", "date")));

  // 按关键事实发生日自动判定版本；手工核对保留在折叠区，供条文另有修正时使用。
  const versions = el("div", {class: "law-versions"}, text("正在读取适用版本…", "muted"));
  const loadVersions = async occurred => {
    const data = await post(caseUrl() + "/applicability", {occurred: occurred || null});
    const rows = data.laws.map(item => el("div", {class: "law-version " + item.status},
      el("strong", {}, item.title + " 第 " + item.number + " 条"),
      tag(item.version + " · " + (versionNames[item.status] || "待核对"),
        item.status === "current" ? "green" : "amber"),
      text(item.note, "muted")));
    versions.replaceChildren(...rows,
      text(data.occurred ? "判定依据：关键事实发生日 " + data.occurred : "未填写发生日，先按现行版本展示。", "muted"));
  };
  const applicability = form("按发生日判定适用版本", async data => loadVersions(data.get("occurred")),
    label("关键事实发生日", field("occurred", state.case.docket.occurred || "", "date")));

  const records = el("div", {class: "research-records"}, text("正在读取来源存证…", "muted"));
  const loadRecords = async () => {
    const data = await api(caseUrl() + "/research");
    if (!data.records.length) {
      records.replaceChildren(text("还没有联网检索记录。配置联网检索后，每次结果都会连同来源链接存档。", "muted"));
      return;
    }
    records.replaceChildren(...data.records.map(record => el("section", {class: "research-record"},
      el("div", {class: "row"}, el("strong", {}, record.query),
        tag(record.retrieved_at.slice(0, 16).replace("T", " "), "green")),
      ...["support", "against"].flatMap(direction => (record[direction] || []).map(hit => {
        const checked = (record.checks || []).filter(item => item.url === hit.url).slice(-1)[0];
        return el("div", {class: "research-hit"},
          el("div", {}, link(hit.title, hit.url), text(hit.snippet, "muted")),
          button("复查链接是否可打开", async () => {
            const result = await post(caseUrl() + "/research/" + record.id + "/check", {url: hit.url});
            showNotice(result.reachable ? "来源可打开 · HTTP " + result.status : "来源当前不可达 · HTTP " + result.status);
            await loadRecords();
          }, "quiet"),
          checked ? tag(checked.reachable ? "可达" : "不可达", checked.reachable ? "green" : "amber") : null);
      })))));
  };

  loadVersions(state.case.docket.occurred);
  loadRecords();
  const rag = state.config.rag || {};
  const ragText = (rag.mode === "hybrid" ? "混合检索（关键词 + 向量）" : "关键词检索（BM25）") +
    (rag.law_corpus ? " · 条文语料 " + rag.law_corpus + " 条" : "");
  screen("form-screen", heading("检索案卷与法律依据", state.case.docket.title + " · " + ragText),
    panel("paper-note", text("可先在案卷内检索证据，再查公开法律资料并核对条文适用版本。", "muted")),
    card(el("h2", {}, "一、检索本案证据"), local),
    card(el("h2", {}, "二、联网检索公开法律资料"), online),
    card(el("h2", {}, "三、核对法条适用版本"), applicability, versions,
      el("details", {}, el("summary", {}, "条文另有修正时手工核对日期"), checkDates)),
    card(el("h2", {}, "四、来源存证"), records),
    results, button("返回案卷", () => openCase(state.case.id)));
}
const verdictNames = {
  supported: "支持", partially_supported: "部分支持",
  not_supported: "不支持", undetermined: "暂无法判断",
};
const findingStateNames = {conflict: "存在争议", pending: "待核原件", missing: "缺少材料",
  covered: "有材料支持", idle: "未见明确主张"};
const versionNames = {current: "适用", superseded: "非现行", not_yet: "早于施行", unknown: "待核对"};
const elementNames = {satisfied: "已具备", unsatisfied: "不具备", disputed: "有争议", unknown: "尚未查明"};
const outcomeText = value => String(value || "").replace(
  /(?<![A-Za-z_])(partially_supported|not_supported|supported|undetermined)(?![A-Za-z_])/g,
  code => verdictNames[code] || code);
function lawVersionRow(versions) {
  if (!versions?.length) return null;
  return el("div", {class: "law-versions"}, ...versions.map(item =>
    el("div", {class: "law-version " + item.status},
      el("strong", {}, (item.title || "") + (item.number ? " 第 " + item.number + " 条" : "")),
      tag(item.version + " · " + (versionNames[item.status] || "待核对"),
        item.status === "current" ? "green" : "amber"),
      text(item.note || "", "muted"))));
}
const roleLabel = role => state.config?.roles?.[role] || role;
const ackNames = {pending: "疑似自认 · 待人工核验", confirmed: "已人工确认构成自认", rejected: "已人工驳回自认提示"};
function scorePanel(score) {
  if (!score) return null;
  const dims = score.dimensions || {};
  return el("div", {class: "score-panel"},
    el("div", {class: "row"}, el("strong", {}, "证据力参考 · " + score.score + " 分（" + score.level + "）"),
      el("small", {class: "muted"}, "独立来源 正向 " + score.independent_pro + " 组 / 反向 " + score.independent_con + " 组")),
    el("div", {class: "score-dims"},
      el("span", {}, "真实性 " + (dims.authenticity ?? 0)),
      el("span", {}, "独立印证 " + (dims.corroboration ?? 0)),
      el("span", {}, "争点关联 " + (dims.relevance ?? 0)),
      el("span", {}, "冲突扣减 −" + (dims.conflict_penalty ?? 0))),
    score.dedup_note ? text(score.dedup_note, "dedup-note") : null,
    text(score.disclaimer || "", "muted"));
}
function ackSummary(finding) {
  if (!finding.ack_status) return null;
  return el("div", {class: "ack-box " + finding.ack_status},
    el("div", {class: "ack-head"}, el("strong", {}, ackNames[finding.ack_status] || "疑似自认提示"),
      el("small", {class: "muted"}, "《民事诉讼法解释》第 92 条")),
    finding.acknowledgment ? el("p", {class: "ack-quote"}, el("b", {}, "被告原话 "), finding.acknowledgment) : null,
    finding.ack_status === "pending" ?
      text("可回到案卷页的「疑似自认复核」确认或驳回；未经确认不按自认认定。", "muted") : null);
}
const traceIcons = {think: "思", reasoning: "思", tool: "具", code: "码", chart: "图"};
function traceView(trace) {
  if (!Array.isArray(trace) || !trace.length) return null;
  const steps = el("div", {class: "trace-steps"}, ...trace.map(step => {
    const body = [];
    if (step.tool) {
      body.push(el("code", {class: "trace-tool"}, step.tool +
        (step.args && Object.keys(step.args).length ? " " + JSON.stringify(step.args) : "")));
    }
    if (step.detail) body.push(el("p", {class: step.kind === "reasoning" ? "trace-reasoning" : "trace-detail"}, step.detail));
    if ((step.links || []).length) {
      body.push(el("div", {class: "trace-links"}, ...step.links.map(item => link(item.title, item.url))));
    }
    if (step.code) {
      body.push(el("details", {class: "trace-code"}, el("summary", {}, "查看执行的 Python 脚本"), el("pre", {}, step.code)));
    }
    if (step.output) {
      body.push(el("details", {class: "trace-code trace-output", open: step.status && step.status !== "ok" ? "" : null},
        el("summary", {}, "查看运行输出"), el("pre", {}, step.output)));
    }
    if (step.svg) {
      body.push(el("div", {class: "trace-chart"}, chartFigure(step.svg, "代码运行生成的图表")));
    }
    const head = el("div", {class: "trace-head"},
      el("span", {class: "trace-badge"}, traceIcons[step.kind] || "·"),
      el("strong", {}, step.title || step.tool || "步骤"),
      step.status && step.status !== "ok" ?
        tag(step.status === "skipped" ? "未配置，已跳过" : "调用失败", "amber") : null);
    return el("div", {class: "trace-step " + (step.kind || "tool")}, head, ...body);
  }));
  return el("details", {class: "agent-trace"},
    el("summary", {}, "查看智能体工作轨迹 · 思考与工具调用（" + trace.length + " 步）"), steps);
}
function chartFigure(svg, caption) {
  if (!svg) return null;
  return el("figure", {class: "chart-figure"},
    el("img", {class: "chart-img", alt: caption || "争点证据力图表",
      src: "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg)}),
    caption ? el("figcaption", {}, caption) : null);
}
function counterfactualPanel(run) {
  const evidence = run.docket.evidence || [];
  if (!evidence.length) return null;
  const output = el("div", {"aria-live": "polite", class: "cf-result"});
  const picker = form("运行反事实推演", async data => {
    const action = data.get("action");
    const payload = {docket: {...run.docket, use_model: false}, target_id: data.get("target_id"), action,
      new_status: action === "set_status" ? (data.get("new_status") || "checked") : ""};
    const result = await post("/api/counterfactual", payload);
    const deltas = (result.deltas || []).map(item => {
      const sign = item.score_delta > 0 ? "+" + item.score_delta : String(item.score_delta);
      return el("div", {class: "cf-delta"},
        el("strong", {}, item.title),
        el("span", {}, item.status_before + " → " + item.status_after),
        el("span", {class: item.score_delta > 0 ? "pos" : item.score_delta < 0 ? "neg" : ""},
          "证据力 " + item.score_before + " → " + item.score_after + "（" + sign + "）"));
    });
    output.replaceChildren(
      text("原主意见：" + result.headline_before, "speech"),
      text("推演后：" + result.headline_after + (result.headline_changed ? "（结论有变化）" : "（主意见未变）"), "speech"),
      ...(deltas.length ? deltas : [text("未触发争点状态或证据力分值变化。", "muted")]),
      text("单变量反事实推演只用于比较，不会修改当前案卷。", "muted"));
  },
  label("选择一份材料", select("target_id", evidence.map(item => [item.id, item.id + " " + item.name]))),
  label("假设改变", select("action", [["remove", "去掉这份材料"], ["set_status", "改为某一核验状态"],
    ["flip_direction", "反转证明方向"]])),
  label("改为", select("new_status", [["checked", "已核对原件"], ["disputed", "真实性存疑"], ["pending", "待核原件"]])));
  return el("details", {class: "counterfactual"},
    el("summary", {}, "反事实推演 · 如果去掉或改变一份材料"),
    text("每次只改变一个变量，观察哪些争点判断、证据力分值或主意见会随之变化。", "muted"), picker, output);
}
function verdictItems(entries, run = null) {
  return el("ul", {class: "verdict-list"}, ...entries.map(entry => el("li", {},
    el("div", {class: "row"}, el("h3", {}, outcomeText(entry.claim)),
      tag(verdictNames[entry.outcome] || "待核对", "verdict-" + entry.outcome)),
    text(outcomeText(entry.reason), "speech"),
    entry.elements?.length ? el("div", {class: "element-review"},
      el("h4", {}, "构成要件审查"),
      ...entry.elements.map(item => el("div", {class: "element-row"},
        el("div", {class: "element-head"}, el("strong", {}, item.name),
          tag(elementNames[item.status] || item.status, "element-" + item.status)),
        item.note ? text(item.note, "muted") : null,
        item.evidence?.length ? el("div", {class: "inline-refs"},
          ...item.evidence.map(id => run ? button(id, () => focusProof(id, run), "reference-chip") : tag(id))) : null))) : null,
    entry.refs.length || entry.laws.length ? el("div", {class: "inline-refs"},
      ...entry.refs.map(id => run ? button(id, () => focusProof(id, run), "reference-chip") : tag(id)),
      ...entry.laws.map(id => {
        const law = state.config.laws[id] || {};
        return tag(`${law.title || id}${law.number ? " 第" + law.number + "条" : ""}`);
      })) : null)));
}
function renderRun(run) {
  const previous = state.run;
  const oldLog = main.querySelector(".timeline");
  const openEvents = new Set([...main.querySelectorAll(".statement:has(details[open])")].map(item => item.id));
  state.run = run;
  const automation = state.automation?.id === run.id ? state.automation : null;
  const roleCode = role => role.startsWith("p") ? "plaintiff" : role.startsWith("d") ? "defendant" : role;
  const speechBody = event => {
    const points = Array.isArray(event.points) ? event.points.filter(Boolean) : [];
    const body = outcomeText(String(event.content || "").replace(/^\s*#\s*\d+\s*[，,。:：]?\s*/, "").trim());
    if (points.length) {
      const list = el("ol", {class: "speech-points"}, ...points.map(point => el("li", {}, outcomeText(point))));
      const recap = points.join("").replace(/\s+/g, "");
      if (body && body.replace(/\s+/g, "") !== recap) {
        return el("div", {}, list, el("details", {class: "speech-full"},
          el("summary", {}, "展开完整发言"), text(body, "speech")));
      }
      return list;
    }
    const lines = body.split(/\n+/).map(line => line.trim()).filter(Boolean);
    return lines.length > 1 ? el("div", {class: "speech-lines"}, ...lines.map(line => text(line, "speech"))) :
      text(body, "speech");
  };
  const mediaStrip = sources => {
    const rows = sources.map(evidence => {
      const material = (state.case?.materials || []).find(item => item.evidence_code === evidence.id);
      if (!material) return null;
      const type = material.media_type || "";
      if (type.startsWith("image/")) {
        const thumb = el("img", {src: caseUrl() + "/materials/" + material.id + "/file",
          alt: evidence.id + " 原件", loading: "lazy"});
        const open = button("", () => previewUpload(material), "evidence-thumb");
        open.setAttribute("aria-label", "查看原件：" + evidence.name);
        open.append(thumb);
        return open;
      }
      const action = type.startsWith("audio/") ? "播放音频" :
        type.startsWith("video/") ? "播放视频" : "查看原件";
      return button(action + " · " + evidence.id, () => previewUpload(material), "attachment-chip");
    }).filter(Boolean);
    return rows.length ? el("div", {class: "evidence-media", "aria-label": "证据附件"}, ...rows) : null;
  };
  const summaryStages = [["investigation", "法庭调查"], ["debate", "法庭辩论"]];
  const stageSummary = run.summaries ? el("details", {class: "stage-summary", open: ""},
    el("summary", {}, "庭审阶段小结"),
    ...summaryStages.map(([key, label]) => {
      const item = run.summaries[key];
      return item ? el("div", {class: "summary-block"}, el("h3", {}, label),
        text(item.summary, "speech"),
        item.points?.length ? el("ol", {}, ...item.points.map(point => el("li", {}, text(point)))) : null) : null;
    })) : null;
  const timeline = el("section", {class: "timeline", "aria-label": "庭审时间线"}, stageSummary);
  let lastPhase;
  for (const event of run.events) {
    if (event.phase !== lastPhase) {
      timeline.append(el("h2", {class: "phase-marker", "data-phase": event.phase}, event.phase));
      lastPhase = event.phase;
    }
    const sources = event.refs.map(id => run.docket.evidence.find(e => e.id === id)).filter(Boolean);
    const topic = event.topic ? state.config.topics[event.topic] : null;
    const reason = run.result?.findings.find(finding => finding.key === event.topic);
    const displayOrigin = {model: "模型发言", local: "规则模拟", clerk: "庭审记录", human: "你的发言"};
    const origin = event.automated_seat ? "系统代演" :
      event.procedural ? "主持决定" + (event.origin === "model" ? " · 模型" : " · 规则") :
      displayOrigin[event.origin] || "模拟发言";
    const refs = sources.map(evidence => button(evidence.id + " · " + evidence.name,
      () => focusProof(evidence.id, run), "reference-chip"));
    const rag = event.rag;
    const ragLaws = (rag?.laws || []).map(item => typeof item === "string" ? {code: item} : item);
    const ragCounters = (rag?.counter_laws || []).map(item => typeof item === "string" ? {code: item} : item);
    const ragChunks = (rag?.chunks || []).map(item => typeof item === "string" ? {chunk_id: item} : item);
    const ragCases = (rag?.cases || []).map(item => typeof item === "string" ? {title: item} : item);
    const lawTag = (item, tone) => tag((state.config.laws[item.code]?.title || item.title || item.code) + " " + item.code +
      (item.temporal_status === "retroactivity_check" ? " · 需核旧法" : ""), tone);
    const details = el("details", {class: "statement-basis",
      open: openEvents.has("turn-" + event.seq) ? "" : null},
    el("summary", {}, "查看分析依据"),
    event.analysis_summary ? el("div", {class: "basis-item"},
      el("strong", {}, "模型论证摘要"), text(event.analysis_summary)) : null,
    event.procedural ? el("div", {class: "basis-item"}, el("strong", {}, "程序安排"),
      text(event.direction === "continue" ? "继续辩论" : "进入评议")) : null,
    topic ? el("div", {class: "basis-item"}, el("strong", {}, "当前争点"), text(topic.question)) : null,
    event.reply ? el("div", {class: "basis-item"}, el("strong", {}, "回应对象"),
      anchorButton("查看第 " + event.reply + " 条发言", () => jumpTo(document.getElementById("turn-" + event.reply)))) : null,
    sources.length ? el("div", {class: "basis-item"}, el("strong", {}, "引用的材料"),
      ...sources.map(evidence => text(evidence.id + " " + evidence.name + " · " + evidence.text))) : null,
    ...event.laws.map(id => state.config.laws[id]).filter(Boolean).map(law =>
      el("div", {class: "basis-item"}, el("strong", {}, "引用的条文"), text(law.title + " · " + law.summary))),
    rag ? el("div", {class: "basis-item"}, el("strong", {}, "本轮检索"),
      text((rag.mode === "hybrid" ? "混合检索" : "关键词检索") +
        (rag.case_date ? " · 案发 " + rag.case_date : "") +
        " · 支持条文 " + ragLaws.length + " 条" +
        (ragCounters.length ? " · 对抗反驳 " + ragCounters.length + " 条" : "") +
        (ragChunks.length ? " · 材料片段 " + ragChunks.length + " 段" : "") +
        (ragCases.length ? " · 参考类案 " + ragCases.length + " 件" : "")),
      ragLaws.length ? el("div", {class: "inline-refs"}, ...ragLaws.map(item => lawTag(item))) : null,
      ragCounters.length ? el("div", {class: "inline-refs"}, ...ragCounters.map(item =>
        lawTag(item, "amber"))) : null,
      ragCounters.some(item => item.reason) ? el("div", {class: "basis-note"},
        ...ragCounters.filter(item => item.reason).map(item => text(item.code + "：" + item.reason, "muted"))) : null,
      (rag.temporal_warnings || []).length ? el("div", {class: "basis-note"},
        el("strong", {}, "时间效力提示"),
        ...rag.temporal_warnings.map(warning => text(warning, "muted"))) : null,
      ragChunks.length ? text("材料片段：" + ragChunks.map(item => item.chunk_id).join("、"), "muted") : null,
      ragCases.length ? text("参考类案：" + ragCases.map(item => item.title).join("、"), "muted") : null) : null,
    reason && event.role === "judge" && event.action === "review" ?
      el("div", {class: "basis-item"}, el("strong", {}, "闭庭时的规则复核"), text(reason.reason)) : null,
    !event.procedural && !sources.length && !event.laws.length ? text("本次发言未引用具体材料或条文。", "muted") : null);
    const role = state.config.roles[event.role];
    const isMine = (run.seats?.length ? run.seats : [run.seat]).includes(event.role);
    timeline.append(el("article", {class: "statement " + roleCode(event.role) + (isMine ? " mine" : ""), id: "turn-" + event.seq},
      el("span", {class: "role-icon", "aria-hidden": "true"}, role.slice(0, 1)),
      el("div", {class: "statement-content"}, el("header", {class: "meta"},
        el("strong", {}, role), tag(origin, event.origin === "model" || event.procedural ? "model" : ""),
        el("span", {class: "sequence"}, "#" + event.seq)),
      speechBody(event),
      traceView(event.trace),
      event.novelty && !event.novelty.is_novel ?
        el("div", {class: "stale-tag"}, "本轮未引入新证据或法条（与近期辩论相似度 " +
          Math.round((event.novelty.similarity || 0) * 100) + "%）") : null,
      mediaStrip(sources), refs.length ? el("div", {class: "inline-refs"}, ...refs) : null,
      event.role === "clerk" ? null : details)));
  }
  const sidebar = el("aside", {class: "hearing-sidebar", "aria-label": "本轮操作"});
  const canPractice = Boolean(state.case.practice && !run.parent_id);
  const issued = run.result?.verdict;
  const result = run.result ? panel("result-hero", el("div", {class: "row"}, el("h2", {}, "模拟宣判结果"),
    tag(run.parent_id ? "补证推演" : "原庭审", "green"),
    run.converged ? tag("辩论已收敛 · 提前评议", "amber") : null),
    text("以下为公开宣判内容；评议意见仅供模拟参考，不作为真实判决。", "muted"),
    issued?.length ? verdictItems(issued, run) :
      text("这场历史庭审保存了法官评议。可以按原庭审材料补充生成逐项结果。", "muted"),
    !issued?.length && run.model_id !== "local" ? button("补充生成模拟判决", async () => {
      showNotice("正在请法官生成逐项结果…");
      renderRun(await post(runUrl() + "/verdict"));
      showNotice("模拟判决已生成。");
    }, "primary") : null,
    el("details", {class: "verdict-opinion", open: issued?.length ? null : ""},
      el("summary", {}, "法官评议全文"), text(outcomeText(run.result.verdict_statement || run.result.opinion), "speech")),
    run.result.chart ? el("details", {class: "result-chart", open: ""},
      el("summary", {}, "可视化分析 · 争点证据力图表"),
      chartFigure(run.result.chart, "各争点证据力参考分（0–100）与当前状态")) : null,
    run.parent_id ? button("对比原庭审", async () => showComparison(await api(runUrl() + "/compare")), "primary") : null,
    canPractice ? button("补交材料再推演", async () => {
      await post(caseUrl() + "/practice-supplement");
      state.case = await api(caseUrl());
      showForkForm(run, "add_evidence");
    }, "primary") : null,
    (run.result.prioritized_questions || []).length ? el("details", {class: "voi-list"},
      el("summary", {}, "高价值追问清单 · 按信息价值排序"),
      el("ol", {}, ...run.result.prioritized_questions.map(item => el("li", {},
        el("div", {class: "row"}, el("strong", {}, item.title),
          tag((findingStateNames[item.state] || item.state) + " · 优先度 " + item.priority,
            "finding-" + item.state)),
        text(item.question), text("建议补核：" + item.action, "muted"))))) : null,
    el("div", {class: "finding-list"}, ...run.result.findings.map(finding =>
      el("details", {}, el("summary", {}, el("span", {}, finding.title), tag(finding.status, "finding-" + finding.state)),
        scorePanel(finding.evidence_score), ackSummary(finding),
        text(finding.reason), lawVersionRow(finding.law_versions), text(finding.next, "muted")))),
    counterfactualPanel(run)) : null;
  if (run.result) {
    sidebar.append(panel("next-step", el("h2", {}, "庭审已结束"),
      text("可以回看发言，或回到某个节点修改陈述和材料。", "muted")));
  } else if (run.next && automation) {
    const role = state.config.roles[run.next.role];
    sidebar.append(panel("next-step turn",
      el("div", {class: "row"}, el("div", {role: "status", "aria-live": "polite"},
        el("h2", {}, automation.pause ? "正在暂停" : "正在自动模拟"),
        text(automation.pause ? "当前发言保存后暂停。" : role + " · " + run.next.phase, "muted")),
      automation.pause ? null : button("暂停并取消当前回合", async () => {
        automation.pause = true;
        renderRun(run);
        try { await post(caseUrl() + "/runs/" + run.id + "/cancel", {}); } catch {}
      }, "secondary")),
      el("p", {class: "run-progress", "aria-live": "polite"},
        automation.pause ? "正在取消当前回合…" : "正在准备下一步…")));
  } else if (run.next) {
    const input = area("speech", "", 3000);
    const activeSeat = run.active_seat || run.seat;
    const original = activeSeat[0] === "p" ? run.docket.plaintiff : run.docket.defendant;
    const next = run.waiting ?
      form("提交发言", data => submitMove(run, data.get("speech")),
        label(activeSeat === run.seat ? "你的发言" : roleLabel(activeSeat) + " 的发言（由你在本机热座代述）", input), hint("可直接填写，也可先填入案卷中的原陈述再修改。"),
        run.next.action === "statement" ? anchorButton("填入案卷中的陈述", () => {
          input.value = original.slice(0, 3000);
          input.focus();
        }) : null) :
      button("让下一位继续发言", () => submitMove(run, ""), "primary");
    sidebar.append(panel("next-step turn", tag(run.waiting ? "轮到你了 · " + roleLabel(activeSeat) : run.next.phase, "green"),
      el("h2", {}, run.waiting ? "请说明你的情况" : roleLabel(run.next.role) + " 发言"),
      text(run.waiting ? run.next.instruction : "点击按钮由系统继续推进到下一位发言。", "muted"), next,
      anchorButton("一键完成剩余庭审", () => playHearing(run)),
      el("p", {class: "run-waiting", "aria-live": "polite", hidden: ""})));
  }
  const inspector = el("aside", {class: "inspector", "aria-label": "案卷材料"});
  const desk = el("section", {class: "hearing-desk"},
    el("div", {class: "hearing-tabs"}, el("h2", {}, "庭审笔录"),
      tag(run.result ? "已结束" : "进行中", "model"),
      el("span", {class: "round-count", "aria-label": "庭审进度"},
        "已辩论 " + (run.debated || 0) + " 轮" + (run.adaptive && !run.result ? " · 法官主持" : "")),
      result ? anchorButton("查看模拟判决", () => jumpTo(result)) : null,
      !automation && run.revision > (run.fork_revision ?? 0) ? anchorButton("选择节点", () => showForkForm(run)) : null),
    timeline, sidebar);
  if (result) result.id = "hearing-result";
  const seats = run.seats?.length ? run.seats : [run.seat];
  const subtitle = seats.length > 1 ? "模拟庭审 · 本机热座：" + seats.map(roleLabel).join("、") :
    "模拟庭审 · 我是" + (seats[0].length > 1 ? roleLabel(seats[0]) : sideName(seats[0]));
  screen("hearing-screen", anchorButton("返回案卷", () => openCase(state.case.id)),
    heading(run.docket.title, subtitle), result,
    el("div", {class: "hearing-grid"}, desk, inspector));
  drawInspector(inspector, run);
  const phases = [...new Set(run.events.map(event => event.phase).concat(run.next ? [run.next.phase] : []))];
  stages.replaceChildren(el("p", {}, "庭审进程"), ...phases.map(phase =>
    button(phase, () => jumpTo([...timeline.querySelectorAll(".phase-marker")].findLast(marker => marker.dataset.phase === phase)
      || desk.querySelector(".next-step")), "rail-phase" + (phase === run.next?.phase ? " current" : ""))));
  if (previous?.id === run.id && previous.revision !== run.revision && !run.result) {
    timeline.scrollTop = timeline.scrollHeight;
  } else if (previous?.id === run.id && oldLog) {
    timeline.scrollTop = oldLog.scrollTop;
  }
  if (run.result && previous?.id === run.id && !previous.result) main.scrollTop = 0;
}
function jumpTo(element) {
  if (!element) return;
  element.scrollIntoView({block: "nearest"});
  element.classList.remove("flash-focus");
  requestAnimationFrame(() => element.classList.add("flash-focus"));
}
function drawInspector(inspector, run) {
  const renderTab = (key, name) => button(name, () => {
    state.inspector = key;
    drawInspector(inspector, run);
  }, "inspector-button" + (state.inspector === key ? " current" : ""));
  const entries = evidenceEntries(run.docket);
  inspector.replaceChildren(el("div", {class: "inspector-heading"}, el("h2", {}, "案卷材料")),
    el("div", {class: "inspector-tabs"}, renderTab("proofs", "证据 " + run.docket.evidence.length), renderTab("statements", "双方陈述")),
    el("div", {class: "inspector-body"}, ...(state.inspector === "proofs" ? entries.length ? entries :
      [text("本次庭审尚未登记证据。", "muted")] : [
        el("section", {class: "case-side"}, el("h3", {}, "原告"), text(run.docket.plaintiff, "speech")),
        el("section", {class: "case-side"}, el("h3", {}, "被告"), text(run.docket.defendant, "speech")),
      ])));
}
function focusProof(id, run) {
  const inspector = main.querySelector(".inspector");
  state.inspector = "proofs";
  drawInspector(inspector, run);
  const item = [...inspector.querySelectorAll("[data-evidence]")].find(entry => entry.dataset.evidence === id);
  if (item) item.querySelector("details").open = true;
  jumpTo(item);
}
async function playHearing(run) {
  if (!run.next || state.automation?.id === run.id || main.querySelector(".run-waiting:not([hidden])")) return;
  const job = {id: run.id, caseId: state.case.id, pause: false};
  const path = caseUrl() + "/runs/" + job.id + "/advance";
  const progressPath = caseUrl() + "/runs/" + job.id + "/progress";
  const isOpen = () => state.case?.id === job.caseId && state.run?.id === job.id;
  state.automation = job;
  renderRun(run);
  let current = run;
  async function pollProgress() {
    if (!isOpen() || state.automation !== job) return;
    try {
      const info = await api(progressPath);
      const node = main.querySelector(".run-progress");
      if (node && info?.message) node.textContent = info.message;
    } catch {}
  }
  try {
    while (current.next && !job.pause && isOpen() && state.automation === job) {
      const timer = setInterval(pollProgress, 700);
      pollProgress();
      try {
        current = await post(path, {revision: current.revision, auto_play: true});
      } catch (error) {
        if (!job.pause) throw error;
        break;
      } finally {
        clearInterval(timer);
      }
      if (isOpen() && state.automation === job) renderRun(current);
    }
  } finally {
    if (state.automation === job) {
      state.automation = null;
      if (isOpen()) {
        renderRun(current);
        if (job.pause && current.next) showNotice("已暂停并取消当前回合。可以继续自动模拟。");
      }
    }
  }
}
async function submitMove(run, speech) {
  if (run.waiting && !speech?.trim()) throw new Error("请先填写发言。");
  const pending = main.querySelector(".run-waiting");
  pending.hidden = false;
  pending.textContent = run.waiting ? "正在保存你的发言…" : state.config.roles[run.next.role] + "正在生成本轮发言…";
  try {
    renderRun(await post(runUrl() + "/advance", {revision: run.revision, speech}));
  } finally {
    pending.hidden = true;
  }
}
function showForkForm(run, preferredMode = "speech") {
  const start = run.fork_revision ?? 0;
  const myRoles = new Set(run.seats?.length ? run.seats : [run.seat]);
  const mySides = new Set([...myRoles].map(role => role[0]));
  const checkpoints = run.events.filter(event => event.role !== "clerk" && !event.procedural).slice(start);
  const firstOwn = checkpoints.findIndex(event => myRoles.has(event.role));
  const firstDebate = checkpoints.findIndex(event => event.role.endsWith("_lawyer"));
  const defaultIndex = preferredMode === "add_evidence" && firstDebate >= 0 ? firstDebate : Math.max(0, firstOwn);
  const node = select("revision", checkpoints.map((event, index) => [
    String(start + index), "#" + event.seq + " · " + event.phase + " · " + state.config.roles[event.role],
  ]), String(start + defaultIndex));
  const mode = select("mode", [["speech", "修改我方陈述"], ["add_evidence", "补交一份已确认材料"],
    ["exclude_evidence", "暂时排除一份材料"]], preferredMode);
  const value = area("speech", "", 3000);
  const evidence = select("evidence", []);
  const speechLabel = label("替换后的陈述", value);
  const evidenceLabel = label("选择材料", evidence);
  let requestIndex = 0;
  async function sync() {
    const request = ++requestIndex;
    const {role, content} = checkpoints[node.selectedIndex] || {};
    mode.options[0].disabled = !myRoles.has(role);
    if (mode.value === "speech" && !myRoles.has(role)) mode.value = "add_evidence";
    speechLabel.hidden = mode.value !== "speech";
    evidenceLabel.hidden = mode.value === "speech";
    value.value = myRoles.has(role) ? content : "";
    if (mode.value === "speech") return;
    evidence.replaceChildren(el("option", {value: ""}, "正在加载该节点的材料…"));
    try {
      const checkpoint = await api(runUrl() + "/checkpoints/" + node.value);
      if (request !== requestIndex) return;
      const original = new Set(checkpoint.evidence.map(item => item.id));
      const entries = mode.value === "add_evidence" ?
        state.case.docket.evidence.filter(item => mySides.has(item.side) && !original.has(item.id)) : checkpoint.evidence;
      evidence.replaceChildren(...entries.map(item => el("option", {value: item.id}, item.id + " " + item.name)));
      if (!entries.length) evidence.append(el("option", {value: ""}, "该节点没有可选材料"));
    } catch (error) {
      if (request === requestIndex) showNotice(error.message, true);
    }
  }
  mode.addEventListener("change", sync);
  node.addEventListener("change", sync);
  const submit = form("创建推演并继续", async data => {
    const value = data.get("mode") === "speech" ? data.get("speech") : data.get("evidence");
    if (!value?.trim()) throw new Error("请填写陈述或选择一份材料。");
    renderRun(await post(runUrl() + "/fork", {revision: Number(data.get("revision")), mode: data.get("mode"), value}));
  }, label("从哪轮开始", node), label("这一轮改变什么", mode), speechLabel, evidenceLabel);
  screen("form-screen", heading("从这里再试一次", "选择一个节点，只改一项，再看模拟结果有什么变化。"),
    panel("paper-form", submit, anchorButton("返回庭审", () => renderRun(run))));
  sync();
}
function showComparison(data) {
  const describe = (part, title) => el("div", {class: "comparison-cell"},
    el("div", {class: "meta"}, title, tag(part.status, "finding-" + part.state)),
    text(part.reason), [...part.positive, ...part.negative].length ?
      text("涉及材料 · " + [...part.positive, ...part.negative].join("、"), "muted") : null);
  const explanations = {speech: "修改己方陈述", add_evidence: "补交材料", exclude_evidence: "暂时排除材料"};
  const changeText = explanations[data.change.mode] + " · " + data.change.value;
  const ordered = data.findings.slice().sort((a, b) => Number(b.changed) - Number(a.changed));
  const changeCount = ordered.filter(item => item.changed).length;
  screen("comparison-screen", anchorButton("‹ 返回庭审", () => renderRun(state.run)),
    heading("两次庭审对比", changeCount ? changeCount + " 个争点的判断或依据发生变化。" : "本次调整未改变争点判断或依据。"),
    panel("compare-change", el("h2", {}, "本次调整"), text(changeText, "speech")),
    el("div", {class: "compare-pair"},
      panel("compare-summary", el("h2", {}, "原庭审"),
        data.verdict_before?.length ? verdictItems(data.verdict_before) : text(data.before)),
      panel("compare-summary newer", el("h2", {}, "本次推演"),
        data.verdict_after?.length ? verdictItems(data.verdict_after) : text(data.after))),
    el("section", {"aria-label": "逐项对比"}, el("h2", {}, "逐项对比"),
      ...ordered.map(item => panel("comparison-row", el("div", {class: "row"},
        el("h3", {}, item.title), item.changed ? tag("有变化", "amber") : null),
        el("div", {class: "compare-pair"}, describe(item.before, "原庭审"), describe(item.after, "本次推演"))))));
}
async function init() {
  try {
    state.config = await api("/api/config");
    if (location.hash.startsWith("#reset=")) return showLogin(false, true);
    state.user = await api("/api/account/me");
    await listCases();
  } catch (error) {
    showLogin();
    if (error.status !== 401) showNotice(error.message, true);
  }
}
init();
