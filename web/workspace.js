import {createEvidenceReviewUI} from "./modules/evidence-review.js";
import {bindMediaLocator} from "./modules/evidence-source.js";
import {createAssistant} from "./assistant.js";
import {createModelSettings} from "./model-settings.js";
"use strict";

const main = document.querySelector("#workspace");
const account = document.querySelector("#account");
const notice = document.querySelector("#notice");
const mediaDialog = document.querySelector("#media-dialog");
const stages = document.querySelector("#rail-stages");
const railHelp = document.querySelector("#rail-help");
const railAccount = document.querySelector("#rail-account");
const railNew = document.querySelector("#rail-new");
const railAssistant = document.querySelector("#rail-assistant");
const railModel = document.querySelector("#rail-model");
const state = {user: null, config: null, case: null, run: null, sideTab: "proofs", automation: null, overview: null};
const isGuestUser = user => String(user?.email || "").endsWith("@guest.local");
const userDisplayName = user => isGuestUser(user) ? "演示空间" : (user?.email || "我");
let assistant = null;
let modelSettings = null;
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
function fileKindLabel(mediaType, filename) {
  const type = String(mediaType || "");
  const ext = String(filename || "").split(".").pop().toLowerCase();
  if (type.startsWith("image/") || ["jpg", "jpeg", "png", "webp", "bmp"].includes(ext)) return "图片";
  if (type.startsWith("audio/") || ["mp3", "wav", "m4a"].includes(ext)) return "音频";
  if (type.startsWith("video/") || ["mp4", "webm"].includes(ext)) return "视频";
  if (type === "application/pdf" || ext === "pdf") return "PDF";
  if (type === "text/csv" || ext === "csv") return "表格";
  if (type.startsWith("text/") || ["txt", "md"].includes(ext)) return "文本";
  return "文件";
}
const heading = (title, subtitle, aside = null) => el("header", {class: "page-heading"},
  el("div", {}, el("h1", {}, title), subtitle ? text(subtitle, "muted") : null), aside);
const panel = (className, ...children) => el("section", {class: "card " + className}, ...children);
function screen(name, ...children) {
  const reset = main.dataset.screen !== name;
  main.dataset.screen = name;
  main.className = "screen " + name;
  main.replaceChildren(...children.filter(child => child !== null && child !== undefined));
  if (name !== "chat-screen") stages.replaceChildren();
  if (reset) main.scrollTop = 0;
  if (assistant) assistant.sync();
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
function showDialog(className, ...children) {
  const dialog = el("dialog", {class: "app-dialog " + className});
  dialog.append(...children);
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

const roleFallback = {
  judge: "审判长", p: "原告", d: "被告", p_lawyer: "原告代理人", d_lawyer: "被告代理人",
  witness: "证人", expert: "专家辅助人", clerk: "书记员",
};
const roleLabel = role => state.config?.roles?.[role] || roleFallback[role] || role;
const lawTitleNames = {
  "民法典": "中华人民共和国民法典",
  "民诉法解释": "最高人民法院关于适用《中华人民共和国民事诉讼法》的解释",
  "民间借贷司法解释": "最高人民法院关于审理民间借贷案件适用法律若干问题的规定",
  "民事诉讼证据规定": "最高人民法院关于民事诉讼证据的若干规定",
  "著作权法": "中华人民共和国著作权法",
};
function lawTitle(value) {
  const clean = String(value || "").replace(/^《|》$/g, "");
  return "《" + (lawTitleNames[clean] || clean) + "》";
}
function lawLabel(code) {
  const law = state.config?.laws?.[code];
  if (!law) return code;
  return lawTitle(law.title) + (law.number ? "第 " + law.number + " 条" : "");
}
function humanizeText(value, docket) {
  let result = outcomeText(String(value || ""));
  const names = Object.fromEntries((docket?.evidence || []).map(item => [item.id, item.name]));
  result = result.replace(/《?\s*(E\d+)\s*》?/g, (match, id) => {
    if (!names[id]) return match;
    return "《" + String(names[id]).replace(/^《|》$/g, "") + "》";
  });
  const lawCodes = Object.keys(state.config?.laws || {}).sort((a, b) => b.length - a.length);
  for (const code of lawCodes) {
    const expression = new RegExp("(?<![A-Za-z0-9])" + code + "(?![0-9A-Za-z])", "g");
    result = result.replace(expression, lawLabel(code));
  }
  return result;
}
function paragraphs(value) {
  const raw = String(value || "").trim();
  if (!raw) return [];
  let parts = raw.split(/\n+/).map(item => item.trim()).filter(Boolean);
  if (parts.length === 1 && parts[0].length > 240) {
    const sentences = parts[0].match(/[^。！？!?；;]+[。！？!?；;]?/g) || [parts[0]];
    const chunks = [];
    let buffer = "";
    for (const sentence of sentences) {
      if (buffer && (buffer + sentence).length > 180) {
        chunks.push(buffer);
        buffer = sentence;
      } else {
        buffer += sentence;
      }
    }
    if (buffer) chunks.push(buffer);
    parts = chunks;
  }
  return parts;
}
function mySeats(run) {
  if (!run) return [];
  if (typeof run.human_role === "string" && run.human_role) return [run.human_role];
  if (Array.isArray(run.seats) && run.seats.length) return [run.seats[0]];
  return run.seat && run.seat !== "court" ? [run.seat] : [];
}
function seatsText(seats) {
  return seats.length ? "我扮演：" + roleLabel(seats[0]) : "全部由 AI 演绎";
}
function conversationRoleChoices(docket) {
  const hasWitness = docket.evidence.some(item => item.category === "witness");
  const hasExpert = docket.evidence.some(item => item.category === "expert");
  return [
    ["judge", "审判长", "主持庭审、发问与评议", true],
    ["p", "原告", "陈述事实与诉讼请求", true],
    ["d", "被告", "陈述事实与答辩意见", true],
    ["p_lawyer", "原告代理人", "举证质证、发表辩论意见", true],
    ["d_lawyer", "被告代理人", "质证、反驳与辩论", true],
    ["witness", "证人", "转述证人材料", hasWitness],
    ["expert", "专家辅助人", "说明鉴定意见", hasExpert],
    ["none", "不扮演，全部由 AI 演绎", "我只旁听，由 AI 演绎全部角色", true],
  ];
}
function defaultRoleChoice(roles, preferred) {
  const enabled = roles.filter(([, , , ok]) => ok);
  if (preferred && enabled.some(([key]) => key === preferred)) return preferred;
  return (enabled.find(([key]) => key !== "none") || enabled[0] || ["none"])[0];
}
function roleRadioCards(roles, preset) {
  return roles.map(([key, name, desc, enabled]) => {
    const radio = el("input", {type: "radio", name: "role", value: key,
      ...(enabled ? {} : {disabled: ""}), ...(key === preset ? {checked: ""} : {})});
    return el("label", {class: "role-option" + (enabled ? "" : " disabled") + (key === "none" ? " observer-option" : "")},
      radio, el("span", {}, el("strong", {}, name), el("small", {}, enabled ? desc : "本案没有对应材料，不会出现这个角色")));
  });
}
function branchLabel(change) {
  if (!change) return "分支";
  const role = change.role ? roleLabel(change.role) : "角色";
  if (change.mode === "rewrite") return "改写" + role + "发言后重审";
  if (change.mode === "continue") return "从「" + (change.phase || "一条发言") + "」重新庭审";
  if (change.mode === "speech") return "修改" + role + "陈述";
  if (change.mode === "add_evidence") return "补交材料";
  if (change.mode === "exclude_evidence") return "排除材料";
  return "新分支";
}
function orderedRuns(runs = state.case?.runs || []) {
  return [...runs].sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
}
function runNumberMap(runs) {
  return new Map(orderedRuns(runs).map((item, index) => [item.id, index + 1]));
}
function runDisplayName(item, number) {
  const custom = String(item?.title || "").trim();
  return custom || ("对话 " + (number || ""));
}
function runOriginText(item, runs = state.case?.runs || []) {
  if (!item?.parent_id) return "";
  const numbers = runNumberMap(runs);
  const parent = (runs || []).find(run => run.id === item.parent_id);
  const parentName = parent ? runDisplayName(parent, numbers.get(parent.id)) : "原对话";
  return "源自「" + parentName + "」· " + branchLabel(item.change);
}

function modelStatusButton() {
  const model = state.config?.model || {};
  const ready = Boolean(model.available);
  const label = ready
    ? (model.external ? "云端模型" : "本地模型") + " · " + model.model
    : "模型未配置 · 前往设置";
  const node = el("button", {
    type: "button", class: "rail-model-chip" + (ready ? " ready" : " warn"),
    title: ready ? "当前模型：" + model.model + "。点击调整模型服务。" : "尚未配置模型，点击打开模型设置。",
  }, el("span", {class: "model-chip-dot", "aria-hidden": "true"}), el("span", {class: "model-chip-copy"}, label));
  node.addEventListener("click", handler(() => modelSettings?.open()));
  return node;
}
function navigation() {
  if (!state.user) {
    account.replaceChildren();
    railNew.replaceChildren();
    railAssistant.replaceChildren();
    railHelp.replaceChildren();
    railModel.replaceChildren();
    railAccount.replaceChildren();
    stages.replaceChildren();
    return;
  }
  account.replaceChildren(button("我的案件", listCases, "nav-link" + (state.case ? "" : " active")));
  if (state.case) {
    railNew.replaceChildren();
    railAssistant.replaceChildren(button("AI 助手 · 研判本案", () => assistant?.openAsk(), "rail-assistant-btn secondary"));
  } else {
    railAssistant.replaceChildren(button("AI 助手 · 口述建卷", () => assistant?.openIntake(), "rail-assistant-btn rail-primary"));
    railNew.replaceChildren(button("手动新建案件", () => showCaseForm(), "rail-secondary"));
  }
  railHelp.replaceChildren(button("使用指南", openGuideDialog, "rail-guide"));
  railModel.replaceChildren(modelStatusButton());
  const guest = isGuestUser(state.user);
  const displayName = userDisplayName(state.user);
  const initial = guest ? "演" : (state.user.email || "我").slice(0, 1).toUpperCase();
  const accountCard = el("button", {
    type: "button", class: "rail-account-card",
    title: (guest ? "演示空间与资料" : "账号与资料空间 · " + state.user.email),
    "aria-label": "打开演示空间与资料",
  },
    el("span", {class: "rail-avatar", "aria-hidden": "true"}, initial),
    el("span", {class: "rail-user-copy"}, el("strong", {}, displayName), el("small", {}, guest ? "演示空间与资料" : "账号与资料空间")),
    el("span", {class: "rail-account-more", "aria-hidden": "true"}, "›"));
  accountCard.addEventListener("click", handler(() => openAccountDialog()));
  railAccount.replaceChildren(accountCard);
}
function showLogin(register = false, reset = false) {
  state.case = state.run = null;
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
    el("span", {class: "eyebrow"}, reset ? "账号安全" : register ? "注册账号" : "账号登录"),
    el("h1", {}, reset ? "重设密码" : register ? "创建账号" : "登录工作台"),
    text(reset ? "输入新密码后，原有登录状态将全部失效。" :
      register ? "注册后将自动进入工作台，案卷、材料与对话记录保存在当前账号下。" :
      "使用邮箱登录，继续管理案卷、材料与对话分支。", "muted"),
    submit,
    reset ? null : text("账号同时作为个人资料空间：案卷、材料与对话记录随账号保存。", "auth-note"),
    actions(anchorButton(register || reset ? "返回登录" : "注册新账号", () => showLogin(!register && !reset)),
      !reset && !register ? anchorButton("忘记密码？", showForgot) : null));
  screen("auth-screen", el("div", {class: "auth-layout"},
    el("section", {class: "auth-hero"},
      el("div", {class: "hero-copy"},
        el("span", {class: "hero-badge"}, "听讼 · 多智能体诉讼决策"),
        el("h2", {}, "以对抗推演庭审，", el("br"), "以分支验证判断"),
        text("面向法律实务与教学研究的多智能体诉讼决策工作台。整理案卷后，由你选择参与的法庭角色，其余角色由 AI 扮演并围绕证据与法条展开对抗；可从任意节点改写陈述或分支重审，比较判断差异。")),
      el("ul", {class: "hero-steps"},
        ...[["整理案卷", "口述经过或上传材料，由助手整理为规范案卷；亦可手动录入"],
            ["多智能体博弈", "每段对话由你扮演一名角色，其余角色由 AI 演绎并展开对抗"],
            ["分支验证", "在任意发言节点改写陈述或重新庭审，生成可对比的新分支"]].map(([title, note]) =>
          el("li", {}, el("strong", {}, title), el("span", {}, note)))),
      button("查看使用指南 →", openGuideDialog, "hero-demo-link")),
    section));
}
function showForgot() {
  screen("form-screen", card(el("h1", {}, "找回密码"),
    text("输入注册邮箱，系统将发送密码重设链接，链接 30 分钟内有效。", "muted"),
    form("发送重设链接", async data => {
      await post("/api/account/forgot", Object.fromEntries(data));
      showNotice("如果该邮箱已注册，请查收密码重设邮件。");
    }, label("邮箱", field("email", "", "email", 254))), button("返回登录", () => showLogin())));
}
async function listCases() {
  state.case = state.run = state.automation = null;
  navigation();
  const [cases, templates, overview] = await Promise.all([
    api("/api/cases"), api("/api/cases/practice"), api("/api/account/overview").catch(() => null),
  ]);
  state.overview = overview;
  const totalConversations = cases.reduce((total, item) => total + (Number(item.runs) || 0), 0);
  const materialCount = overview?.counts?.materials;
  const stat = (labelText, value, hint) => el("div", {class: "wb-metric"},
    el("strong", {}, value === undefined || value === null ? "—" : String(value)),
    el("span", {class: "wb-metric-label"}, labelText),
    hint ? el("small", {}, hint) : null);
  const spaceButton = el("button", {type: "button", class: "wb-space-link", title: "查看演示空间与个人文档空间"},
    el("span", {class: "space-copy"}, el("strong", {}, "个人文档空间"), el("small", {}, "已归集材料随演示空间保存")),
    el("span", {class: "space-arrow", "aria-hidden": "true"}, "→"));
  spaceButton.addEventListener("click", handler(() => openAccountDialog()));
  const overviewStrip = el("section", {class: "wb-metrics", "aria-label": "工作台概览"},
    stat("案件", cases.length, "已建档"),
    stat("推演对话", totalConversations, "含分支"),
    stat("归集材料", materialCount, "随案件保存"),
    spaceButton);

  const hero = el("section", {class: "wb-hero"},
    el("div", {class: "wb-hero-main"},
      el("span", {class: "eyebrow"}, "听讼 · 多智能体诉讼决策"),
      el("h1", {}, "从事实出发，", el("br"), "推演每一种诉讼选择的后果"),
      el("p", {class: "wb-lede"},
        "面向当事人、代理人与法律研究者的诉讼决策工作台。整理案卷后，由多个智能体分别扮演审判者、双方当事人及代理人，围绕证据与法条展开对抗式庭审；可从任意节点分支重审，比较不同陈述与材料对判断的影响。"),
      el("div", {class: "wb-hero-actions"},
        button("口述案情，整理案卷", () => assistant?.openIntake(), "primary wb-btn-lg"),
        button("载入演示案例", () => assistant?.openDemo(), "secondary wb-btn-lg"),
        button("手动新建案件", () => showCaseForm(), "quiet wb-btn-lg")),
      el("p", {class: "wb-demo-hint"}, "演示案例含一段第一人称口述稿，以及借条、转账回单、聊天记录、催款函等合成材料，可一键交给助手整理。")),
    el("aside", {class: "wb-hero-aside", "aria-label": "推演流程"},
      el("div", {class: "wb-flow-card"},
        el("span", {class: "wb-flow-kicker"}, "推演方法"),
        el("h2", {}, "从案卷到可验证的判断"),
        el("ol", {class: "wb-flow"},
          el("li", {}, el("span", {class: "wb-flow-num"}, "01"), el("div", {}, el("strong", {}, "案卷整理"),
            el("p", {}, "口述经过与材料，助手整理当事人、诉求与证据。"))),
          el("li", {}, el("span", {class: "wb-flow-num"}, "02"), el("div", {}, el("strong", {}, "多智能体博弈"),
            el("p", {}, "不同角色依各自立场举证、质证与辩论，而非单轮问答。"))),
          el("li", {}, el("span", {class: "wb-flow-num"}, "03"), el("div", {}, el("strong", {}, "决策与验证"),
            el("p", {}, "查看争点评分与依据，改变一处事实或材料，观察结论如何变化。")))))));

  const caseCards = cases.length ? cases.map(item => el("article", {class: "case-row"},
    el("span", {class: "case-icon", "aria-hidden": "true"}, "卷"),
    el("div", {class: "case-name"},
      el("h3", {}, item.title),
      el("div", {class: "meta"},
        tag(kindNames[item.kind] || "民事争议"),
        tag("主要立场：" + sideName(item.seat)),
        el("span", {class: "meta-dot"}, item.runs ? item.runs + " 段推演对话" : "尚未开始推演"))),
    button("进入案件", () => openCase(item.id), "secondary case-enter"))) :
    [el("div", {class: "empty-state"},
      el("strong", {}, "暂无案件"),
      text("可让助手根据口述与材料整理案卷，或手动填写事实与诉求。", "muted"),
      actions(button("口述案情，整理案卷", () => assistant?.openIntake(), "primary"),
        button("手动新建案件", () => showCaseForm(), "secondary")))];

  const practiceCard = (item, index) => {
    const owned = cases.find(saved => saved.practice_key === item.key);
    return panel("practice-card" + (item.featured ? " featured" : ""),
      el("div", {class: "practice-top"},
        el("span", {class: "practice-index"}, String(index + 1).padStart(2, "0")),
        tag(item.label, "green"),
        item.featured ? tag("推荐", "amber") : null,
        owned ? tag("已在案件列表", "green") : null),
      el("h3", {}, item.question),
      text(item.summary, "muted"),
      item.features?.length ? el("div", {class: "practice-features"}, ...item.features.slice(0, 5).map(name => tag(name))) : null,
      el("div", {class: "practice-foot"},
        el("span", {class: "practice-stance"}, "主要立场：" + sideName(item.seat)),
        button(owned ? (owned.runs ? "继续推演" : "进入案卷") :
          (item.featured ? "创建演示案卷" : "创建案卷"), async () => {
          const result = await post("/api/cases/practice/" + item.key);
          await openCase(result.id);
          if (!state.run && state.case?.practice) openNewConversationDialog();
        }, owned ? "secondary" : item.featured ? "primary" : "secondary")));
  };
  const visiblePractice = templates.slice(0, 3);
  const morePractice = templates.slice(3);

  screen("dashboard",
    hero,
    overviewStrip,
    el("section", {class: "wb-section saved-cases", "aria-label": "我的案件"},
      el("div", {class: "section-heading wb-section-head"},
        el("div", {}, el("h2", {}, "我的案件"),
          el("span", {class: "section-note"}, cases.length ? "共 " + cases.length + " 个案件 · " + totalConversations + " 段推演对话" : "尚未创建案件")),
        button("＋ 新建案件", () => showCaseForm(), "secondary compact")),
      cases.length ? el("div", {class: "wb-case-list"}, ...caseCards) : panel("case-list wb-empty-cases", ...caseCards)),
    el("section", {class: "wb-section practice-section", "aria-label": "示例案卷"},
      el("div", {class: "section-heading wb-section-head"},
        el("div", {}, el("h2", {}, "示例案卷"),
          el("span", {class: "section-note"}, "内置示范案卷与配套材料，可直接创建并进入多角色推演。"))),
      el("div", {class: "practice-grid wb-practice-grid"}, ...visiblePractice.map(practiceCard)),
      morePractice.length ? el("details", {class: "wb-more-practice"},
        el("summary", {}, "展开其余 " + morePractice.length + " 个示例案卷"),
        el("div", {class: "practice-grid wb-practice-grid"}, ...morePractice.map((item, i) => practiceCard(item, i + 3)))) : null));
}
function showCaseForm(saved = null) {
  const docket = saved?.docket || {};
  const kinds = Object.entries(kindNames);
  const submit = form("保存并进入案卷", async data => {
    const values = Object.fromEntries(data);
    const mine = values.mine.trim();
    if (!mine) throw new Error("请填写你方的陈述与诉求。");
    const other = values.other.trim() || "对方陈述目前尚不清楚。";
    const input = {seat: values.seat, docket: {
      plaintiff_state: values.seat === "p" ? values.mine_state : (docket.plaintiff_state || "submitted"),
      defendant_state: values.seat === "d" ? values.mine_state : (docket.defendant_state || "submitted"),
      title: values.title, kind: values.kind, occurred: values.occurred || null,
      plaintiff: values.seat === "p" ? mine : other, defendant: values.seat === "d" ? mine : other,
    }};
    const opened = saved ? await api("/api/cases/" + saved.id, {method: "PUT", data: input}) :
      await post("/api/cases", input);
    await openCase(opened.id);
    if (saved) showNotice("案件信息已保存。已开始的对话沿用开庭时的案卷快照，修改对新开对话生效。");
  },
  el("div", {class: "form-grid"},
    fieldGroup("案件名称", field("title", docket.title || "", "text", 80, "例如：借款合同纠纷"), "用于在案件列表中识别本案"),
    fieldGroup("争议类型", select("kind", kinds, docket.kind), "决定适用的争点类型与法条范围"),
    fieldGroup("关键事实发生日（选填）", field("occurred", docket.occurred || "", "date"), "用于判断应当适用哪一版本的法条"),
    fieldGroup("你在案卷中的主要立场", select("seat", [["p", "原告方"], ["d", "被告方"]], saved?.seat), "仅用于归整双方陈述；开始对话后可扮演任意法庭角色"),
    fieldGroup("你方的陈述和诉求（必填）", area("mine", saved?.seat === "d" ? docket.defendant : docket.plaintiff || "", 8000,
      "按时间顺序写明事实经过、金额与诉讼请求……"), "建议按时间顺序写明经过、金额与诉求，便于与案卷材料对应", "span-2"),
    fieldGroup("本方陈述范围", select("mine_state", [["private", "先保存为本方草稿"], ["submitted", "已公开提交"]],
      (saved?.seat === "d" ? docket.defendant_state : docket.plaintiff_state) || "private"),
      "私有陈述仅本方可见；庭审中本人正式发言后公开。"),
    fieldGroup("你知道的对方说法（选填）", area("other", saved?.seat === "d" ? docket.plaintiff : docket.defendant || "", 8000,
      "如已知对方主张，可在此写明；不清楚可留空……"), "不清楚可留空，后续在对话与材料中补充核实", "span-2")));
  screen("form-screen", heading(saved ? "修改案件信息" : "新建案件", "填写已知事实与诉讼请求；保存后可上传案卷材料并开始角色推演。"),
    panel("wb-assistant-hint",
      el("div", {}, el("strong", {}, "可由助手根据口述与材料代为整理"),
        text("若不希望逐项填写，可直接陈述经过并上传材料，由助手整理后再进入核对；手动填写同样保留。", "muted")),
      button("交给助手整理", () => assistant?.openIntake(), "secondary compact")),
    panel("paper-form", submit, actions(anchorButton("取消并返回", () => saved ? openCase(saved.id) : listCases()))));
}
function fieldGroup(title, input, note = "", className = "") {
  return el("label", {class: "field-group " + className}, el("span", {class: "field-title"}, title), input,
    note ? el("small", {class: "field-hint"}, note) : null);
}

function openGuideDialog() {
  const steps = [
    {title: "建立案件",
      summary: "点击「AI 助手 · 口述建卷」，直接陈述经过并上传材料，由助手整理当事人、事实、诉求与证据；也可点击「手动新建案件」逐项填写，或从示例案卷开始。",
      note: "关键事实发生日用于匹配法条版本；主要立场用于归整双方陈述。"},
    {title: "整理案卷材料",
      summary: "进入案件后，在右侧「材料」栏上传图片、音频、PDF、CSV、TXT 等文件，并在「证据」栏登记证明目的、争点与核验状态；也可在左下角「演示空间与资料」选择案件后直接上传。",
      note: "材料随空间归集到个人文档空间。在所属案件中登记为证据后，可在对话输入区点「从资料库选择文档」直接引用。"},
    {title: "选择角色开始对话",
      summary: "点击「＋ 新对话」，选择你扮演的法庭角色，其余角色由 AI 自动演绎；庭审会推进到轮到你发言或宣判时暂停。",
      note: "可选角色：审判长、原告、被告、双方代理人、证人、专家辅助人，或全部由 AI 演绎。"},
    {title: "从任意节点分支重审",
      summary: "在任意发言节点选择「从此重审」或「改写后重审」，系统保留原对话并新建分支；同一案件可保留多段不同角色、不同起点的对话。",
      note: "左侧对话树按角色分组；进入分支后可查看「对话对比」，核对各争点判断与依据的变化。"},
  ];
  const notes = [
    ["材料引用", "轮到你发言时，点击输入区下方「从资料库选择文档」，选择本案已登记的证据即可插入《材料名称》并附带材料卡片。"],
    ["分析与检索", "支持代码分析（如核对 CSV 流水）、法条检索、类案检索与证据力评估。"],
    ["演示空间与资料", "打开页面即自动进入本机演示空间，无需注册或登录；案卷、对话与材料保存在本机数据库中，个人文档空间为本地演示联动，无需第三方应用授权。"],
  ];
  const closeBtn = el("button", {type: "button", class: "secondary"}, "关闭");
  const footActions = el("div", {class: "dialog-actions"}, closeBtn);
  if (state.user) {
    const createBtn = el("button", {type: "button", class: "primary"}, "新建案件");
    createBtn.addEventListener("click", () => { dialog.close(); showCaseForm(); });
    footActions.append(createBtn);
  }
  const dialog = showDialog("guide-dialog",
    el("div", {class: "dialog-card wide-dialog guide-card"},
      el("header", {class: "dialog-head"},
        el("span", {class: "eyebrow"}, "快速上手"),
        el("h2", {}, "听讼使用指南"),
        text("四步完成一次完整的案件推演；所有流程均可暂停、返回，或从任意节点分支。", "muted")),
      el("div", {class: "guide-body"},
        el("ol", {class: "guide-steps"}, ...steps.map((step, index) => el("li", {class: "guide-step"},
          el("span", {class: "guide-step-num", "aria-hidden": "true"}, String(index + 1)),
          el("div", {class: "guide-step-copy"},
            el("h3", {}, step.title),
            text(step.summary),
            el("p", {class: "guide-step-note"}, step.note))))),
        el("div", {class: "guide-notes"}, ...notes.map(([title, body]) => el("div", {class: "guide-note"},
          el("strong", {}, title), text(body))))),
      el("footer", {class: "dialog-foot"},
        el("span", {class: "dialog-foot-note"}, "案卷、材料与对话记录保存在本机演示空间"),
        footActions)));
  closeBtn.addEventListener("click", () => dialog.close());
  return dialog;
}

function citationText(name) {
  return "《" + String(name || "").replace(/^《|》$/g, "").trim() + "》";
}
function addSpeechCitation(input, name) {
  const citation = citationText(name);
  if (!citation || citation === "《》" || input.value.includes(citation)) return;
  const start = typeof input.selectionStart === "number" ? input.selectionStart : input.value.length;
  const end = typeof input.selectionEnd === "number" ? input.selectionEnd : start;
  const before = input.value.slice(0, start);
  const after = input.value.slice(end);
  const spacer = before && !/[\s，。；：、！？,.;:!?]$/.test(before) ? " " : "";
  input.value = before + spacer + citation + after;
  const position = (before + spacer + citation).length;
  input.focus();
  input.setSelectionRange(position, position);
}
function removeSpeechCitation(input, name) {
  const citation = citationText(name);
  if (!citation || citation === "《》") return;
  input.value = input.value.split(citation).join("")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/[ \t]+([，。；：、！？,.;:!?])/g, "$1")
    .trim();
}
async function openLibraryDialog({run, input, selectedRefs, onChange}) {
  const data = await api("/api/account/documents").catch(() => ({documents: []}));
  const allDocs = Array.isArray(data.documents) ? data.documents : [];
  const docket = run.docket || {};
  const evidenceById = new Map((docket.evidence || []).map(item => [item.id, item]));
  const currentDocs = allDocs.filter(doc => doc.case_id === state.case?.id);
  const usableEvidence = item => (item?.submission_state || "submitted") === "submitted" &&
    (item?.text_review || "confirmed") === "confirmed";
  const docUsable = doc => (doc.submission_state || "submitted") === "submitted" &&
    (doc.text_review || "confirmed") === "confirmed";
  const available = currentDocs.filter(doc => doc.evidence_code && evidenceById.has(doc.evidence_code) &&
    docUsable(doc) && usableEvidence(evidenceById.get(doc.evidence_code)));
  const restricted = currentDocs.filter(doc => doc.evidence_code &&
    (evidenceById.has(doc.evidence_code) ? !usableEvidence(evidenceById.get(doc.evidence_code)) : !docUsable(doc)));
  const pending = currentDocs.filter(doc => !doc.evidence_code);
  const later = currentDocs.filter(doc => doc.evidence_code && !evidenceById.has(doc.evidence_code) && docUsable(doc));
  const otherCount = allDocs.filter(doc => doc.case_id !== state.case?.id).length;
  const list = el("div", {class: "doc-list library-picker-list"});
  const summary = el("span", {class: "section-note"});
  let dialog;
  const goMaterials = () => {
    dialog?.close();
    state.sideTab = "proofs";
    setSidebar(true);
    const aside = document.querySelector(".case-sidebar");
    if (aside) drawSidebar(aside);
  };
  const drawAvailable = () => {
    summary.textContent = available.length ? "已引用 " + selectedRefs.size + " / " + available.length + " 份" : "";
    if (!available.length) {
      list.replaceChildren(el("div", {class: "doc-empty"},
        text("本案材料中还没有可引用的公开且文字已核对文档。请先在右侧「材料」栏完成「登记为证据」，并将公开范围设为「正式提交」、文字核对设为「已对照原文核对文字」。", "muted")));
      return;
    }
    list.replaceChildren(...available.map(doc => {
      const evidence = evidenceById.get(doc.evidence_code);
      const active = selectedRefs.has(evidence.id);
      const kind = fileKindLabel(doc.media_type, doc.filename || "");
      const pick = el("button", {type: "button", class: active ? "secondary compact" : "primary compact"},
        active ? "已引用" : "引用");
      pick.addEventListener("click", handler(async () => {
        if (selectedRefs.has(evidence.id)) {
          selectedRefs.delete(evidence.id);
          removeSpeechCitation(input, evidence.name);
        } else {
          selectedRefs.add(evidence.id);
          addSpeechCitation(input, evidence.name);
        }
        onChange();
        drawAvailable();
      }));
      const sub = doc.evidence_code + " · " +
        (evidence.name && evidence.name !== doc.filename ? evidence.name : "已登记为本案证据");
      return el("div", {class: "doc-row picker-doc-row"},
        el("span", {class: "doc-kind", "data-kind": kind}, kind),
        el("div", {class: "doc-copy"},
          el("strong", {title: doc.filename || ""}, doc.filename || evidence.name),
          el("small", {title: sub}, sub)),
        pick);
    }));
  };
  const extra = [];
  if (restricted.length) {
    extra.push(el("details", {class: "library-extra"},
      el("summary", {}, "已登记但暂不可引用的文档（" + restricted.length + " 份）"),
      text("这些材料仍是本方私有或文字尚未核对。请在右侧「材料」栏点击「修改登记信息」，确认公开范围与文字核对后再引用。", "muted"),
      el("div", {class: "doc-list"}, ...restricted.map(doc => {
        const evidence = evidenceById.get(doc.evidence_code);
        const reasons = [(doc.submission_state || "submitted") === "submitted" ? "" : "本方私有",
          (doc.text_review || "confirmed") === "confirmed" ? "" : "文字待核"].filter(Boolean).join(" · ");
        return el("div", {class: "doc-row picker-doc-row readonly"},
          el("span", {class: "doc-kind", "data-kind": fileKindLabel(doc.media_type, doc.filename)}, fileKindLabel(doc.media_type, doc.filename)),
          el("div", {class: "doc-copy"}, el("strong", {}, doc.filename || "未命名材料"),
            el("small", {}, (doc.evidence_code || "") + " · " + (evidence?.name || "已登记材料"))),
          tag(reasons || "待核对", "amber"));
      }))));
  }
  if (pending.length) {
    extra.push(el("details", {class: "library-extra"},
      el("summary", {}, "本案待登记材料（" + pending.length + " 份）"),
      text("以下文件已在资料空间中，但尚未登记为证据。请在右侧「材料」栏点击「登记为证据」后再引用。", "muted"),
      el("div", {class: "doc-list"}, ...pending.map(doc => el("div", {class: "doc-row picker-doc-row readonly"},
        el("span", {class: "doc-kind", "data-kind": fileKindLabel(doc.media_type, doc.filename)}, fileKindLabel(doc.media_type, doc.filename)),
        el("div", {class: "doc-copy"}, el("strong", {}, doc.filename || "未命名材料"),
          el("small", {}, "尚未登记为本案证据")),
        tag("待登记", "amber"))))));
  }
  if (later.length) {
    extra.push(el("details", {class: "library-extra"},
      el("summary", {}, "开庭后新增的本案材料（" + later.length + " 份）"),
      text("这些材料在本次对话开庭时尚未登记。可在右侧「材料」栏使用「补交并分支」加入当前对话，或新开一段对话。", "muted"),
      el("div", {class: "doc-list"}, ...later.map(doc => el("div", {class: "doc-row picker-doc-row readonly"},
        el("span", {class: "doc-kind", "data-kind": fileKindLabel(doc.media_type, doc.filename)}, fileKindLabel(doc.media_type, doc.filename)),
        el("div", {class: "doc-copy"}, el("strong", {}, doc.filename || "未命名材料"),
          el("small", {}, doc.evidence_code + " · " + (evidenceById.get(doc.evidence_code)?.name || "尚未纳入本对话"))),
        tag("未纳入本对话", "amber"))))));
  }
  const pickerBody = el("div", {class: "library-dialog-body"},
    el("section", {class: "doc-library"},
      el("div", {class: "doc-library-head"}, el("h3", {}, "本对话可引用的文档"), summary),
      text("以下为本案已登记、已公开提交且文字已核对的材料。点击「引用」后，会在发言中插入《材料名称》，并把材料卡片随发言一起保存。", "muted"),
      list),
    ...extra,
    otherCount ? el("p", {class: "field-hint"},
      "你的资料空间另有 " + otherCount + " 份其他案件的材料，可在左下角「演示空间与资料」查看；跨案材料需先上传或补交到本案后才能引用。") : null);
  drawAvailable();
  dialog = showDialog("library-dialog",
    el("div", {class: "dialog-card wide-dialog library-card"},
      el("header", {class: "dialog-head"},
        el("span", {class: "eyebrow"}, "资料空间"),
        el("h2", {}, "从资料库选择文档"),
        text("仅显示当前对话可引用的已登记材料；引用会随你的发言保存为材料卡片。", "muted")),
      pickerBody,
      el("footer", {class: "dialog-foot"},
        el("span", {class: "dialog-foot-note"}, "上传或登记新材料请前往右侧「材料」栏，或在「演示空间与资料」上传。"),
        el("div", {class: "dialog-actions"},
          button("前往案卷材料", goMaterials, "secondary"),
          button("完成", () => dialog.close(), "primary")))));
  dialog.addEventListener("close", () => input.focus());
  return dialog;
}

async function openAccountDialog() {
  const body = el("div", {class: "account-dialog-body"}, text("正在载入空间资料…", "muted"));
  const closeBtn = el("button", {type: "button", class: "secondary"}, "关闭");
  const guideBtn = el("button", {type: "button", class: "quiet"}, "使用指南");
  const dialog = showDialog("account-dialog",
    el("div", {class: "dialog-card wide-dialog account-card"},
      el("header", {class: "dialog-head"},
        el("span", {class: "eyebrow"}, "个人空间"),
        el("h2", {}, "演示空间与资料"),
        text("查看当前演示空间、上传资料，并查看归集的案卷材料；打开页面即自动进入，无需注册或登录。", "muted")),
      body,
      el("footer", {class: "dialog-foot"},
        el("span", {class: "dialog-foot-note"}, "资料空间为本地演示联动，不读取第三方账号。"),
        el("div", {class: "dialog-actions"}, guideBtn, closeBtn))));
  closeBtn.addEventListener("click", () => dialog.close());
  guideBtn.addEventListener("click", () => { dialog.close(); openGuideDialog(); });
  try {
    if (!state.user) throw new Error("演示空间尚未准备好，请刷新页面重试。");
    const [overview, caseList] = await Promise.all([
      api("/api/account/overview"),
      api("/api/cases").catch(() => []),
    ]);
    state.overview = overview;
    const email = overview.account?.email || state.user.email || "";
    const guest = isGuestUser(state.user) || email.endsWith("@guest.local");
    const displayName = guest ? "演示空间" : email;
    const initial = guest ? "演" : (email || "我").slice(0, 1).toUpperCase();
    const counts = overview.counts || {};
    const docs = Array.isArray(overview.documents) ? overview.documents : [];
    let logoutBtn = null;
    if (!guest) {
      logoutBtn = el("button", {type: "button", class: "danger compact"}, "退出登录");
      logoutBtn.addEventListener("click", handler(async () => {
        await post("/api/account/logout");
        dialog.close();
        state.user = state.case = state.run = state.automation = null;
        state.overview = null;
        showLogin();
        showNotice("已退出登录。");
      }));
    }
    const profile = el("section", {class: "account-profile"},
      el("span", {class: "account-avatar", "aria-hidden": "true"}, initial),
      el("div", {class: "account-profile-copy"},
        el("strong", {}, displayName),
        el("span", {class: "account-status"}, el("span", {class: "status-dot", "aria-hidden": "true"}),
          guest ? "本机演示空间 · 数据保存在当前本机数据库" : "已登录 · 资料空间已同步")),
      logoutBtn);
    const metric = (value, name) => el("div", {class: "doc-space-metric"},
      el("strong", {}, value === undefined || value === null ? "—" : String(value)), el("span", {}, name));
    const spaceCard = el("section", {class: "doc-space-card"},
      el("div", {class: "doc-space-head"},
        el("div", {class: "doc-space-copy"},
          el("div", {class: "doc-space-title"}, el("h3", {}, "个人文档空间"), tag("演示联动", "green")),
          text("无需连接第三方文档应用：当前演示空间各案卷中的材料统一归集于此；可在下方直接上传，或进入案件后在右侧「材料」栏管理。", "muted"))),
      el("div", {class: "doc-space-stats"},
        metric(counts.cases, "案件"), metric(counts.runs, "对话"), metric(counts.materials, "已归集材料")));
    const uploadSection = el("section", {class: "doc-upload-card"});
    if (Array.isArray(caseList) && caseList.length) {
      const defaultCase = state.case?.id && caseList.some(item => item.id === state.case.id) ?
        state.case.id : caseList[0].id;
      const uploadForm = form("上传到资料空间", async data => {
        const file = data.get("file");
        const caseId = String(data.get("case_id") || "");
        if (!file?.size) throw new Error("请先选择要上传的文件。");
        if (!caseId) throw new Error("请选择文件所属的案件。");
        await api("/api/cases/" + caseId + "/materials?name=" + encodeURIComponent(file.name), {method: "POST", file});
        dialog.close();
        await openAccountDialog();
        showNotice("已上传《" + file.name + "》到资料空间；在所属案件右侧「材料」栏登记为证据后，可在对话中直接引用。");
      },
        el("div", {class: "doc-upload-fields"},
          label("保存到案件", select("case_id", caseList.map(item => [item.id, item.title]), defaultCase)),
          label("选择文件（图片 / PDF / CSV / 文本 / 音视频）",
            el("input", {name: "file", type: "file",
              accept: ".jpg,.jpeg,.png,.webp,.bmp,.pdf,.csv,.txt,.mp3,.wav,.m4a,.mp4,.webm"}))),
        text("上传后的材料按空间归集到资料空间；在所属案件右侧「材料」栏登记为证据后，可在对话输入区「从资料库选择文档」直接引用。", "muted"));
      uploadSection.append(
        el("div", {class: "doc-upload-head"},
          el("h3", {}, "上传资料"),
          el("span", {class: "section-note"}, "归入所选案件并同步到资料空间")),
        uploadForm);
    } else {
      uploadSection.append(
        el("div", {class: "doc-upload-head"}, el("h3", {}, "上传资料"), tag("需先建立案件", "amber")),
        text("材料按案件保存。请先新建案件，再返回此处上传文件；上传后会同步出现在资料空间。", "muted"),
        actions(button("＋ 新建案件", () => { dialog.close(); showCaseForm(); }, "primary")));
    }
    const docRows = docs.map(doc => {
      const kind = fileKindLabel(doc.media_type, doc.filename);
      const openBtn = el("button", {type: "button", class: "secondary compact"}, "打开案件");
      openBtn.addEventListener("click", handler(async () => {
        dialog.close();
        await openCase(doc.case_id);
      }));
      const status = doc.evidence_code ? doc.evidence_code + " · " : "待登记证据 · ";
      return el("div", {class: "doc-row"},
        el("span", {class: "doc-kind", "data-kind": kind}, kind),
        el("div", {class: "doc-copy"},
          el("strong", {title: doc.filename || ""}, doc.filename || "未命名材料"),
          el("small", {}, status + (doc.case_title || "未命名案件"))),
        openBtn);
    });
    const library = el("section", {class: "doc-library"},
      el("div", {class: "doc-library-head"},
        el("h3", {}, "资料空间中的材料"),
        el("span", {class: "section-note"}, docs.length ? "显示最近 " + docs.length + " 份" : "")),
      docs.length ? el("div", {class: "doc-list"}, ...docRows) :
        el("div", {class: "doc-empty"}, text("尚未归集材料。可在上方选择案件并上传文件。", "muted")));
    if ((counts.materials || 0) > docs.length) {
      library.append(el("p", {class: "field-hint"}, "完整材料可在对应案件右侧「材料」栏查看。"));
    }
    body.replaceChildren(profile, spaceCard, uploadSection, library);
  } catch (error) {
    body.replaceChildren(el("div", {class: "doc-empty"}, text(error.message, "muted")));
  }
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
    } else if (material.media_type.startsWith("audio/") || material.media_type.startsWith("video/")) {
      const tagName = material.media_type.startsWith("audio/") ? "audio" : "video";
      const player = el(tagName, {src: mediaUrl, controls: "", preload: "metadata", "aria-label": material.filename});
      target.replaceChildren(player);
      bindMediaLocator(player, locator);
    } else if (material.media_type === "text/plain" || material.media_type === "text/csv" ||
               /\.(txt|csv)$/i.test(material.filename || "")) {
      target.replaceChildren(el("pre", {class: "doc-preview"}, await blob.text()));
    } else {
      target.replaceChildren(text("这份文件已准备好，可以点击上方「下载原文件」查看。", "muted"));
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
function isPracticeWitnessAudio(evidence) {
  return state.case?.practice?.key === "contract-delivery" &&
    evidence.id === "E03" && evidence.category === "witness";
}
async function openLocator(evidence, locator) {
  if (isPracticeWitnessAudio(evidence)) {
    const area = openMedia("证人陈述 · 合成朗读",
      el("audio", {src: "/static/exhibits/practice-witness.wav", controls: "", preload: "metadata"}),
      text("定位 · " + locatorLabel(locator), "muted"));
    const player = area.querySelector("audio");
    bindMediaLocator(player, locator);
    return;
  }
  const material = (state.case.materials || []).find(item => item.evidence_code === evidence.id);
  if (!material) {
    showNotice("《" + evidence.name + "》的定位：" + locatorLabel(locator) + "（这份材料没有可预览的附件）");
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
  screen("form-screen", heading("材料定位", evidence.name),
    card(text("定位只记录位置，不复制原件。对话里点定位，能回到那一页或那一刻。", "muted"), list),
    card(submit), button("返回", () => openCase(state.case.id)));
}
function mediaKindLabel(material, item = null) {
  const type = material?.media_type || "";
  const name = material?.filename || item?.source || "";
  if (type.startsWith("image/") || /\.(jpe?g|png|webp|bmp)$/i.test(name)) return "图片";
  if (type.startsWith("audio/") || /\.(wav|mp3|m4a)$/i.test(name)) return "音频";
  if (type.startsWith("video/") || /\.(mp4|webm)$/i.test(name)) return "视频";
  if (type === "application/pdf" || /\.pdf$/i.test(name)) return "PDF";
  if (type === "text/csv" || /\.csv$/i.test(name)) return "CSV 表格";
  if (type === "text/plain" || /\.txt$/i.test(name)) return "文本";
  if (material) return "文件";
  return "卷内材料";
}
function evidenceEntries(docket, manage = false) {
  const saved = state.case;
  const catalog = state.config.public.find(item => item.docket.title === docket.title);
  const materialByCode = new Map((saved.materials || []).filter(item => item.evidence_code)
    .map(item => [item.evidence_code, item]));
  const materials = docket.evidence.map(item => {
    const publicMatch = catalog?.docket.evidence.find(original => original.id === item.id && original.text === item.text);
    const assets = publicMatch ? (catalog.attachments?.[item.id] || []).map(id => state.config.manifest[id]).filter(Boolean) : [];
    const material = materialByCode.get(item.id);
    const practiceAudio = isPracticeWitnessAudio(item);
    const kind = mediaKindLabel(material, item);
    const fileActions = [];
    if (material) {
      fileActions.push(button(material.media_type?.startsWith("image/") ? "查看图片" :
        material.media_type?.startsWith("audio/") ? "播放录音" :
        material.media_type === "application/pdf" ? "查看 PDF" : "查看原件", () => previewUpload(material), "quiet compact"));
      if (material.media_type === "text/csv" || /\.csv$/i.test(material.filename || "")) {
        fileActions.push(button("用代码核对流水", () => showCalculation(material, "transfers", true), "quiet compact"),
          button("整理时间线", () => showCalculation(material, "timeline", true), "quiet compact"));
      }
    }
    const row = el("details", {class: "evidence-row"},
      el("summary", {}, el("span", {class: "evidence-name"}, item.name),
        el("span", {class: "evidence-tags"},
          kind !== "卷内材料" ? el("span", {class: "evidence-kind"}, kind) : null,
          el("span", {class: "evidence-side"}, sideName(item.side) + " · " +
            (item.submission_state === "private" ? "私有" : "已提交") +
            (item.text_review === "pending" ? " · 文字待核" : "")))),
      text(item.text, "speech"),
      item.locators?.length ? el("div", {class: "locator-row"}, ...item.locators.map(locator =>
        button(locatorLabel(locator), () => openLocator(item, locator), "locator-chip"))) : null,
      ...(assets.length ? [el("div", {class: "album"}, ...assets.map(publicThumbnail))] : []),
      practiceAudio ? el("div", {class: "training-audio"}, text("证人陈述 · 合成朗读", "muted"),
        el("audio", {src: "/static/exhibits/practice-witness.wav", controls: "", preload: "none",
          "aria-label": "证人陈述的模拟朗读"})) : null,
      fileActions.length ? el("div", {class: "evidence-file"}, ...fileActions) : null,
      manage ? el("div", {class: "evidence-tools"},
        button("标注位置", () => showLocators(item.id), "quiet compact"),
        button("核对事实解释", () => showFactReview(item.id), "quiet compact"),
        material ? button(material.version ? "修改登记信息" : "登记为证据", () => showConfirmation(material), "quiet compact") : null,
        manage && state.run && !state.run.result && state.run.revision < (state.run.total || 0)
          ? button("排除并分支", () => forkEvidence(item.id, "exclude_evidence"), "quiet compact") : null) : null);
    return el("section", {class: "evidence-line", "data-evidence": item.id}, row);
  });
  const pending = (state.run ? [] : (saved.materials || [])).filter(material => !material.evidence_code ||
    !saved.docket.evidence.some(item => item.id === material.evidence_code));
  return [...materials, ...pending.map(material => {
    const playable = /^(image|audio|video|application\/pdf|text\/|application\/csv)/.test(material.media_type || "");
    return el("div", {class: "attachment-row"},
      el("div", {}, el("strong", {}, material.filename),
        el("div", {class: "meta"}, tag(material.evidence_code ? "已关联材料" : "待登记", material.evidence_code ? "green" : "amber"))),
      playable ? anchorButton("预览原件", () => previewUpload(material)) : null,
      button(material.version ? "修改登记信息" : "登记为证据", () => showConfirmation(material), "quiet compact"));
  })];
}
function publicThumbnail(asset) {
  const thumbnail = button("", () => openMedia(asset.location,
    el("img", {src: asset.path, alt: asset.location}),
    el("a", {href: asset.origin, target: "_blank", rel: "noopener noreferrer"}, "查看公开来源")));
  thumbnail.setAttribute("aria-label", "放大图片：" + asset.location);
  thumbnail.append(el("img", {src: asset.path, alt: "", loading: "lazy"}));
  return thumbnail;
}
let evidenceUI;
function getEvidenceUI() {
  return evidenceUI ||= createEvidenceReviewUI({state, area, post, caseUrl, refreshCase, showNotice,
    panel, el, text, actions, button, openLocator, previewUpload, openMedia, form, label,
    select, screen, heading, openCase, locatorLabel, field, waitJob, showCalculation});
}
function showFactReview(id) { return getEvidenceUI().showFactReview(id); }
function showConfirmation(material, extracted = "") { return getEvidenceUI().showConfirmation(material, extracted); }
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
async function showCalculation(material, kind, fromSidebar = false) {
  const result = await waitJob({kind, material_id: material.id});
  const output = result.output;
  screen("form-screen", card(el("h1", {}, kind === "transfers" ? "代码分析 · 流水核对" : "代码分析 · 时间线"),
    text(material.filename),
    kind === "transfers" ? text("计入金额 " + output.total + " 元。待核对 " + output.pending.length +
      " 条，排除重复 " + output.duplicates.length + " 条。") :
      text("已整理 " + output.events.length + " 条，待核对 " + output.pending.length + " 条。"),
    text("系统在隔离的 Python 进程中读取 CSV，按规则去重并汇总；下面是可复现的代码、输入和计算结果。", "muted"),
    el("details", {open: ""}, el("summary", {}, "查看结果"), el("pre", {}, JSON.stringify(output, null, 2))),
    el("details", {open: ""}, el("summary", {}, "查看代码和输入"),
      el("pre", {}, result.code), el("pre", {}, JSON.stringify(result.input, null, 2))),
    actions(button(fromSidebar ? "返回案卷" : "返回材料", () =>
      fromSidebar ? (state.run ? renderRun(state.run) : renderEmptyCase()) : showConfirmation(material)),
      fromSidebar ? button("登记材料信息", () => showConfirmation(material), "quiet") : null)));
  showNotice("");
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
      el("strong", {}, lawTitle(item.title) + (item.number ? "第 " + item.number + " 条" : "")),
      tag(item.version + " · " + (versionNames[item.status] || "待核对"),
        item.status === "current" ? "green" : "amber"),
      text(item.note || "", "muted"))));
}
const ackNames = {pending: "疑似自认 · 待人工核验", confirmed: "历史自认标注，仍需核对适用条件", rejected: "已人工驳回自认提示"};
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
      text("可回到案卷右侧栏的「陈述与案件」中确认或驳回；未经确认不按自认认定。", "muted") : null);
}
const traceIcons = {think: "思", reasoning: "思", tool: "具", code: "码", chart: "图"};
function traceView(trace) {
  if (!Array.isArray(trace) || !trace.length) return null;
  const docket = state.run?.docket;
  const steps = el("div", {class: "trace-steps"}, ...trace.map(step => {
    const body = [];
    if (step.tool) {
      const argsText = step.args && Object.keys(step.args).length ? " " + humanizeText(JSON.stringify(step.args), docket) : "";
      body.push(el("code", {class: "trace-tool"}, step.tool + argsText));
    }
    if (step.detail) body.push(el("p", {class: step.kind === "reasoning" ? "trace-reasoning" : "trace-detail"}, humanizeText(step.detail, docket)));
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
    el("summary", {}, "查看思考与工具调用过程（" + trace.length + " 步）"), steps);
}
function chartFigure(svg, caption) {
  if (!svg) return null;
  return el("figure", {class: "chart-figure"},
    el("img", {class: "chart-img", alt: caption || "代码运行生成的图表",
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
        el("span", {}, (findingStateNames[item.status_before] || item.status_before) + " → " +
          (findingStateNames[item.status_after] || item.status_after)),
        el("span", {class: item.score_delta > 0 ? "pos" : item.score_delta < 0 ? "neg" : ""},
          "证据力 " + item.score_before + " → " + item.score_after + "（" + sign + "）"));
    });
    output.replaceChildren(
      text("原意见：" + humanizeText(result.headline_before, run.docket), "speech"),
      text("推演后：" + humanizeText(result.headline_after, run.docket) +
        (result.headline_changed ? "（结论有变化）" : "（主意见未变）"), "speech"),
      ...(deltas.length ? deltas : [text("未触发争点状态或证据力分值变化。", "muted")]),
      text("单变量反事实推演只用于比较，不会修改当前案卷。", "muted"));
  },
  label("选择一份材料", select("target_id", evidence.map(item => [item.id, item.name]))),
  label("假设改变", select("action", [["remove", "去掉这份材料"], ["set_status", "改为某一核验状态"],
    ["flip_direction", "反转证明方向"]])),
  label("改为", select("new_status", [["checked", "已核对原件"], ["disputed", "真实性存疑"], ["pending", "待核原件"]])));
  return el("details", {class: "counterfactual"},
    el("summary", {}, "反事实推演 · 如果去掉或改变一份材料"),
    text("每次只改变一个变量，观察哪些争点判断、证据力分值或主意见会随之变化。", "muted"), picker, output);
}
function evidenceRefRow(ids, run) {
  const sources = ids.map(id => run?.docket?.evidence?.find(item => item.id === id)).filter(Boolean);
  if (!sources.length) return null;
  return el("div", {class: "inline-refs"}, ...sources.map(evidence =>
    button("《" + evidence.name + "》", () => focusProof(evidence.id, run), "reference-chip")));
}
function verdictItems(entries, run = null) {
  const docket = run?.docket;
  return el("ul", {class: "verdict-list"}, ...entries.map(entry => {
    const elements = entry.elements?.length ? el("div", {class: "element-review"},
      el("h4", {}, "构成要件审查"),
      ...entry.elements.map(item => el("div", {class: "element-row"},
        el("div", {class: "element-head"}, el("strong", {}, humanizeText(item.name, docket)),
          tag(elementNames[item.status] || item.status, "element-" + item.status)),
        item.note ? text(humanizeText(item.note, docket), "muted") : null,
        evidenceRefRow(item.evidence || [], run)))) : null;
    const laws = el("div", {class: "inline-refs"},
      ...(entry.laws || []).map(id => el("span", {class: "law-chip"}, lawLabel(id))));
    return el("li", {},
      el("div", {class: "row"}, el("h3", {}, humanizeText(entry.claim, docket)),
        tag(verdictNames[entry.outcome] || "待核对", "verdict-" + entry.outcome)),
      text(humanizeText(entry.reason, docket), "speech"),
      elements, laws);
  }));
}
function stageSummaryView(run) {
  if (!run.summaries) return null;
  return el("details", {class: "stage-summary"},
    el("summary", {}, "阶段小结"),
    ...["investigation", "debate"].map(key => {
      const item = run.summaries[key];
      if (!item) return null;
      return el("div", {class: "summary-block"},
        el("h3", {}, key === "investigation" ? "法庭调查" : "法庭辩论"),
        ...paragraphs(humanizeText(item.summary, run.docket)).map(part => text(part, "speech")));
    }));
}
function branchOriginView(run) {
  const change = run.change || {};
  const runs = state.case?.runs || [];
  const numbers = runNumberMap(runs);
  const parent = runs.find(item => item.id === run.parent_id);
  const parentName = parent ? runDisplayName(parent, numbers.get(parent.id)) : "原对话";
  const rewritten = change.mode === "rewrite";
  const role = change.role ? roleLabel(change.role) : "角色";
  const phase = change.phase || "发言";
  const source = humanizeText(change.source_excerpt || "", run.docket);
  const revised = humanizeText(change.value || "", run.docket);
  const myRole = mySeats(run)[0];
  const roleNote = myRole ? "；你在新对话中扮演「" + roleLabel(myRole) + "」" : "；新对话全部由 AI 演绎";
  const actionsBar = el("div", {class: "branch-origin-actions"},
    parent ? button("打开原对话第 " + (change.event_seq || "") + " 条", () => openParentMoment(run), "quiet compact") : null);
  return el("section", {class: "branch-origin"},
    el("div", {class: "branch-origin-head"},
      el("span", {class: "branch-badge"}, rewritten ? "修改发言分支" : "重新庭审分支"),
      el("strong", {}, "源自「" + parentName + "」"),
      text((rewritten ? "改写了" + role + "「" + phase + "」的发言" : "从" + role + "「" + phase + "」分出") +
        roleNote + "；原对话保持不变，这里从该节点继续往下模拟。", "muted")),
    rewritten && (source || revised) ? el("details", {class: "branch-diff"},
      el("summary", {}, "查看原发言与修改后的对照"),
      el("div", {class: "branch-diff-grid"},
        el("div", {}, el("h4", {}, "原发言"), text(source || "（原发言为空）", "speech")),
        el("div", {}, el("h4", {}, "修改后"), text(revised || "（修改后为空）", "speech")))) : null,
    actionsBar);
}
async function openParentMoment(run) {
  const seq = run.change?.event_seq;
  if (!run.parent_id) return;
  const parent = await api(caseUrl() + "/runs/" + run.parent_id);
  state.automation = null;
  renderRun(parent);
  showNotice("已回到原对话" + (seq ? "，并定位到第 " + seq + " 条发言。" : "。"));
  if (seq) window.setTimeout(() => jumpTo(document.getElementById("turn-" + seq)), 120);
}
function renderSystemMessage(event, run) {
  return el("div", {class: "system-line", id: "turn-" + event.seq},
    text(humanizeText(event.content, run.docket), "system-text"));
}
function renderAttachments(event, run) {
  const ids = [...new Set(event.refs || [])];
  const sources = ids.map(id => run.docket.evidence.find(item => item.id === id)).filter(Boolean);
  const materials = new Map((state.case.materials || []).filter(item => item.evidence_code)
    .map(item => [item.evidence_code, item]));
  const catalog = (state.config?.public || []).find(item => item.docket.title === run.docket.title);
  const cards = sources.map(evidence => {
    const material = materials.get(evidence.id);
    const publicMatch = catalog?.docket.evidence.find(original =>
      original.id === evidence.id && original.name === evidence.name);
    const assets = publicMatch ? (catalog.attachments?.[evidence.id] || [])
      .map(id => state.config.manifest[id]).filter(Boolean) : [];
    const type = material?.media_type || (assets.length ? "image/jpeg" : "");
    const isImage = type.startsWith("image/");
    const isAudio = type.startsWith("audio/");
    const isVideo = type.startsWith("video/");
    const kind = material ? mediaKindLabel(material, evidence) : assets.length ? "图片" : "材料";
    const iconText = kind === "图片" ? "图" : kind === "音频" ? "音" : kind === "视频" ? "影" :
      kind === "CSV 表格" ? "表" : kind === "文本" ? "文" : kind === "PDF" ? "PDF" : (material || assets.length) ? "件" : "卷";
    const visual = isImage && material ?
      el("img", {class: "attach-thumb", src: caseUrl() + "/materials/" + material.id + "/file", alt: evidence.name, loading: "lazy"}) :
      isImage && assets.length ? el("img", {class: "attach-thumb", src: assets[0].path, alt: evidence.name, loading: "lazy"}) :
      el("span", {class: "attach-icon", "aria-hidden": "true"}, iconText);
    const node = el("button", {type: "button", class: "attach-card", title: (material || assets.length) ? "查看原件" : "在案卷中查看"},
      visual, el("span", {class: "attach-copy"},
        el("strong", {}, "《" + evidence.name + "》"),
        el("small", {}, kind + (material || assets.length ? " · 点击查看原件" : " · 卷内材料"))));
    node.addEventListener("click", handler(async () => {
      if (material) await previewUpload(material);
      else if (assets.length) {
        openMedia("案卷图片 · " + evidence.name,
          el("div", {class: "album"}, ...assets.map(asset =>
            el("img", {src: asset.path, alt: asset.location, loading: "lazy"}))),
          el("div", {class: "media-meta"},
            text("出处：" + assets.map(asset => asset.location).join("；"), "muted"),
            ...assets.map(asset => link("查看公开来源", asset.origin))));
      }
      else if (isPracticeWitnessAudio(evidence)) await openLocator(evidence, {});
      else focusProof(evidence.id, run);
    }));
    return node;
  });
  const laws = [...new Set(event.laws || [])].map(code =>
    el("span", {class: "law-chip"}, lawLabel(code)));
  if (!cards.length && !laws.length) return null;
  return el("div", {class: "msg-attachments"}, ...cards, ...laws);
}
function renderMessageActions(event, run, node) {
  if (!node || (!node.can_rewrite && !node.can_continue)) return null;
  const wrap = el("div", {class: "msg-actions"});
  const myRole = mySeats(run)[0];
  const own = Boolean(myRole && event.role === myRole);
  if (node.can_rewrite && own) {
    const rewrite = button("修改我的发言", () => openRewriteDialog(run, event, node), "quiet compact");
    rewrite.title = "重新修改你在这段对话中扮演的「" + roleLabel(myRole) + "」的这条发言，创建新分支并从该节点继续后续模拟，原对话保持不变";
    wrap.append(rewrite);
  }
  if (node.can_continue) {
    const branch = button("从此节点重审", () => openBranchDialog(run, event, node), "quiet compact");
    branch.title = "保留到这条为止的记录，另开一段新对话；可以选择在新对话里扮演的角色（如原告），从该节点继续往下推演";
    wrap.append(branch);
  }
  return wrap;
}
function speechBody(event, docket) {
  const points = Array.isArray(event.points) ?
    event.points.filter(Boolean).map(item => humanizeText(item, docket)).filter(Boolean) : [];
  const body = humanizeText(event.content || "", docket);
  if (points.length >= 2) {
    const list = el("ol", {class: "speech-points"}, ...points.map(point => el("li", {}, point)));
    const recap = points.join("").replace(/\s+/g, "");
    if (body && body.replace(/\s+/g, "") !== recap) {
      return el("div", {}, list, el("details", {class: "speech-full"},
        el("summary", {}, "展开完整发言"),
        ...paragraphs(body).map(part => el("p", {}, part))));
    }
    return list;
  }
  return el("div", {class: "msg-text"}, ...paragraphs(body).map(part => el("p", {}, part)));
}
function renderMessage(event, run, node) {
  const mine = mySeats(run).includes(event.role);
  const role = roleLabel(event.role);
  const roleClass = event.role === "judge" ? "judge" :
    event.role.startsWith("p") ? "plaintiff" : event.role.startsWith("d") ? "defendant" : event.role;
  const article = el("article", {
    class: "msg " + roleClass + (mine ? " mine" : "") + (event.procedural ? " procedural" : ""),
    id: "turn-" + event.seq, "data-seq": event.seq,
  });
  const icon = el("span", {class: "msg-avatar", "aria-hidden": "true"}, role.slice(0, 1));
  const meta = el("header", {class: "msg-meta"},
    el("strong", {}, role),
    event.procedural ? tag("程序安排", "model") : null,
    event.automated_seat ? tag("AI 代演") : (mine && event.origin === "human" ? tag("你", "green") : null),
    event.reply ? anchorButton("回应第 " + event.reply + " 条", () => jumpTo(document.getElementById("turn-" + event.reply))) : null);
  const bubble = el("div", {class: "msg-bubble"},
    meta,
    speechBody(event, run.docket),
    renderAttachments(event, run),
    getEvidenceUI().renderFactReferences(event, run),
    event.analysis_summary ? el("details", {class: "msg-basis"},
      el("summary", {}, "查看这轮的依据"),
      text(humanizeText(event.analysis_summary, run.docket), "muted")) : null,
    traceView(event.trace),
    renderMessageActions(event, run, node));
  if (mine) article.append(bubble, icon);
  else article.append(icon, bubble);
  return article;
}
function renderResultCard(run) {
  const issued = run.result.verdict;
  const wrapper = el("section", {class: "result-card", id: "hearing-result"});
  wrapper.append(el("header", {class: "result-head"},
    el("div", {}, el("span", {class: "eyebrow"}, "对话结论"),
      el("h2", {}, issued?.length ? "评议与裁判结果" : "法官评议")),
    el("div", {class: "meta"}, tag(run.parent_id ? "分支结果" : "已结束", "green"),
      run.converged ? tag("争议已充分展开", "amber") : null)));
  wrapper.append(text("以下为智能体模拟的庭审意见，仅供推演参考，不构成真实法律意见。", "muted small-note"));
  if (issued?.length) {
    wrapper.append(verdictItems(issued, run));
  } else {
    const statement = run.result.verdict_statement || run.result.opinion || "本段对话已结束。";
    wrapper.append(el("div", {class: "result-speech"},
      ...paragraphs(humanizeText(statement, run.docket)).map(part => el("p", {}, part))));
  }
  if (run.result.opinion && run.result.opinion !== run.result.verdict_statement) {
    wrapper.append(el("details", {class: "verdict-opinion"},
      el("summary", {}, "查看法官评议全文"),
      ...paragraphs(humanizeText(run.result.opinion, run.docket)).map(part => el("p", {}, part))));
  }
  if ((run.result.prioritized_questions || []).length) {
    wrapper.append(el("details", {class: "voi-list"},
      el("summary", {}, "值得继续追问的问题"),
      el("ol", {}, ...run.result.prioritized_questions.map(item => el("li", {},
        el("div", {class: "row"}, el("strong", {}, item.title),
          tag((findingStateNames[item.state] || item.state) + " · 优先度 " + item.priority, "finding-" + item.state)),
        text(humanizeText(item.question, run.docket)),
        text("建议补核：" + humanizeText(item.action, run.docket), "muted"))))));
  }
  wrapper.append(el("details", {class: "result-details"},
    el("summary", {}, "查看争点分析和推演工具"),
    el("div", {class: "finding-list"}, ...run.result.findings.map(finding =>
      el("details", {},
        el("summary", {}, el("span", {}, finding.title),
          tag(findingStateNames[finding.state] || finding.state, "finding-" + finding.state)),
        scorePanel(finding.evidence_score), ackSummary(finding),
        text(humanizeText(finding.reason, run.docket)),
        lawVersionRow(finding.law_versions),
        text(humanizeText(finding.next, run.docket), "muted")))),
    counterfactualPanel(run)));
  if (run.result.chart) {
    wrapper.append(el("details", {class: "result-chart"},
      el("summary", {}, "可视化分析 · 争点证据力图表"),
      chartFigure(run.result.chart, "代码运行生成的图表")));
  }
  if (run.parent_id) {
    wrapper.append(button("和原分支对比", async () => showComparison(await api(runUrl() + "/compare")), "secondary"));
  }
  return wrapper;
}
function placeholderForRole(role) {
  if (role === "judge") return "作为审判长，归纳争点、向双方发问，或写出你的评议……";
  if (role === "witness") return "作为证人，按自己的记忆陈述……";
  if (role === "expert") return "作为专家辅助人，说明鉴定意见或专业问题……";
  if (role === "p" || role === "d") return "用自己的话说明事实、主张和理由……";
  return "像在法庭上发言一样，说出你这一轮最想讲的重点……";
}
function renderComposer(run) {
  const wrap = el("div", {class: "chat-composer"});
  const automation = state.automation?.id === run.id ? state.automation : null;
  if (run.result) {
    const mine = mySeats(run).length > 0;
    wrap.append(el("div", {class: "composer-done"},
      text(mine
        ? "这段对话已经结束。想换一种说法，可以在你扮演角色的任意一条发言上点「修改我的发言」；也可以点任意发言的「从此节点重审」，选择以哪个角色另开分支继续推演，原对话保持不变。"
        : "这段对话全部由 AI 演绎。如果其中某一步你想亲自推演，可以在任意发言上点「从此节点重审」，在新对话里选择你扮演的角色（例如原告），原对话保持不变。", "muted"),
      actions(button("＋ 新对话", openNewConversationDialog, "primary"),
        run.parent_id ? button("和原分支对比", async () => showComparison(await api(runUrl() + "/compare")), "secondary") : null)));
    return wrap;
  }
  if (automation) {
    const role = run.next ? roleLabel(run.next.role) : "";
    wrap.append(el("div", {class: "composer-running"},
      el("div", {class: "running-copy"},
        el("span", {class: "spinner", "aria-hidden": "true"}),
        el("div", {}, el("strong", {}, automation.pause ? "正在暂停" : "正在继续对话"),
          el("p", {class: "run-progress", "aria-live": "polite"},
            automation.pause ? "等待当前生成取消…" :
              (run.next ? role + " · " + run.next.phase + " 正在组织发言…" : "正在整理记录…")))),
      button("暂停", () => pauseHearing(automation), "secondary")));
    return wrap;
  }
  if (run.next && run.waiting) {
    const active = run.active_seat || run.next.role;
    const role = roleLabel(active);
    const input = area("speech", "", 3000, placeholderForRole(active));
    input.className = "composer-input";
    const original = active === "p" ? (run.docket.plaintiff || "") : active === "d" ? (run.docket.defendant || "") : "";
    const selectedRefs = new Set();
    const refsBox = el("div", {class: "composer-refs", hidden: ""});
    const drawRefs = () => {
      const items = [...selectedRefs].map(id => (run.docket?.evidence || []).find(item => item.id === id)).filter(Boolean);
      refsBox.hidden = !items.length;
      refsBox.replaceChildren(...items.map(item => {
        const remove = el("button", {type: "button", class: "ref-remove", "aria-label": "移除引用《" + item.name + "》"}, "×");
        remove.addEventListener("click", handler(async () => {
          selectedRefs.delete(item.id);
          removeSpeechCitation(input, item.name);
          drawRefs();
        }));
        return el("span", {class: "composer-ref-chip"}, "《" + item.name + "》", remove);
      }));
    };
    const submit = form("发送", data => submitMove(run, String(data.get("speech") || ""), {
      autoContinue: true, refs: [...selectedRefs],
    }), input);
    submit.className = "composer-form";
    wrap.append(el("div", {class: "composer-turn"},
      el("div", {class: "composer-status"},
        tag("轮到你 · " + role, "green"),
        el("span", {class: "muted"}, run.next.phase + (run.next.instruction ? " · " + humanizeText(run.next.instruction, run.docket) : ""))),
      refsBox,
      submit,
      el("div", {class: "composer-actions"},
        button("从资料库选择文档", () => openLibraryDialog({run, input, selectedRefs, onChange: drawRefs}), "secondary"),
        original ? anchorButton("填入案卷中的原陈述", () => {
          input.value = original.slice(0, 3000);
          input.focus();
        }) : null,
        button("让 AI 完成这段对话", () => playHearing(run, false), "quiet"),
        el("span", {class: "run-waiting", "aria-live": "polite", hidden: ""}))));
    return wrap;
  }
  if (run.next) {
    const role = roleLabel(run.next.role);
    wrap.append(el("div", {class: "composer-continue"},
      el("div", {class: "running-copy"},
        el("div", {}, el("strong", {}, "对话停在这里"),
          el("p", {class: "muted"}, "下一步：" + role + " · " + run.next.phase + "。",
            el("span", {class: "run-progress", hidden: ""})))),
      actions(button("继续对话", () => playHearing(run, true), "primary"),
        button("单步推进", () => submitMove(run, "", {autoContinue: false}), "secondary"))));
    return wrap;
  }
  wrap.append(el("div", {class: "composer-done"}, text("当前没有可继续的发言节点。", "muted")));
  return wrap;
}
function renderRun(run) {
  const previous = state.run;
  const previousScroll = main.querySelector(".chat-scroll")?.scrollTop;
  const sameRun = previous?.id === run.id;
  state.run = run;
  const shell = el("div", {class: "chat-shell"});
  const mainEl = el("section", {class: "chat-main"});
  const scroll = el("div", {class: "chat-scroll", id: "chat-scroll"});
  const thread = el("section", {class: "chat-thread", "aria-label": "对话记录"});
  if (run.parent_id) thread.append(branchOriginView(run));
  if (run.summaries) thread.append(stageSummaryView(run));
  const nodes = new Map((run.nodes || []).map(node => [node.seq, node]));
  let lastPhase;
  for (const event of run.events) {
    if (event.phase !== lastPhase) {
      thread.append(el("div", {class: "phase-marker", "data-phase": event.phase}, el("span", {}, event.phase)));
      lastPhase = event.phase;
    }
    if (event.role === "clerk") {
      thread.append(renderSystemMessage(event, run));
    } else {
      thread.append(renderMessage(event, run, nodes.get(event.seq)));
    }
  }
  if (run.result) thread.append(renderResultCard(run));
  scroll.append(thread);
  mainEl.append(buildChatHeader(run), scroll, renderComposer(run));
  const aside = el("aside", {class: "case-sidebar"});
  const backdrop = el("button", {type: "button", class: "sidebar-backdrop", "aria-label": "关闭案卷材料"}, "×");
  backdrop.addEventListener("click", () => setSidebar(false));
  shell.append(mainEl, aside, backdrop);
  screen("chat-screen", shell);
  drawSidebar(aside);
  drawConversationRail();
  if (!sameRun || previous?.revision !== run.revision) {
    requestAnimationFrame(() => { scroll.scrollTop = scroll.scrollHeight; });
  } else if (previousScroll != null) {
    scroll.scrollTop = previousScroll;
  }
}
function buildChatHeader(run) {
  const seats = mySeats(run);
  const ordered = orderedRuns();
  const numbers = runNumberMap(ordered);
  const number = numbers.get(run.id);
  const customTitle = String(run.title || "").trim();
  const conversationName = customTitle || (run.parent_id ? branchLabel(run.change) : "");
  const info = el("div", {class: "chat-title"},
    anchorButton("‹ 我的案件", listCases),
    el("div", {},
      el("h1", {}, run.docket.title),
      el("div", {class: "chat-meta"},
        tag(kindNames[run.docket.kind] || "民事争议", "green"),
        number ? tag("对话 " + number, "model") : null,
        conversationName ? tag(conversationName) : null,
        tag(seats.length ? seatsText(seats) : "全部由 AI 演绎", seats.length ? "" : "model"),
        run.result ? tag("已结束") : tag("进行中" + (run.debated ? " · 已辩论 " + run.debated + " 轮" : ""), "amber"))));
  const selectNode = el("select", {class: "mobile-conversation-select", "aria-label": "切换对话"},
    ...ordered.slice().reverse().map(item => el("option", {value: item.id},
      runDisplayName(item, numbers.get(item.id)) + (item.parent_id ? " · " + runOriginText(item, ordered) : "") +
      (item.completed ? " · 已结束" : " · 进行中"))));
  selectNode.value = run.id;
  selectNode.addEventListener("change", handler(async () => {
    const loaded = await api(caseUrl() + "/runs/" + selectNode.value);
    state.automation = null;
    renderRun(loaded);
  }));
  const tools = el("div", {class: "chat-tools"},
    selectNode,
    button("研判助手", () => assistant?.openAsk(), "quiet assistant-inline-btn"),
    button("重命名", () => openRenameDialog(run), "quiet rename-trigger"),
    button("＋ 新对话", openNewConversationDialog, "primary"),
    button("案卷材料", toggleSidebar, "secondary"));
  return el("header", {class: "chat-header"}, info, tools);
}
function renderEmptyCase() {
  const shell = el("div", {class: "chat-shell"});
  const mainEl = el("section", {class: "chat-main"});
  const header = el("header", {class: "chat-header"},
    el("div", {class: "chat-title"},
      anchorButton("‹ 我的案件", listCases),
      el("div", {}, el("h1", {}, state.case.docket.title),
        el("div", {class: "chat-meta"},
          tag(kindNames[state.case.docket.kind] || "民事争议", "green"),
          tag("还没有对话")))),
    el("div", {class: "chat-tools"},
      button("研判助手", () => assistant?.openAsk(), "quiet assistant-inline-btn"),
      button("＋ 新对话", openNewConversationDialog, "primary"),
      button("案卷材料", toggleSidebar, "secondary")));
  const empty = el("div", {class: "empty-conversation"},
    el("span", {class: "eyebrow"}, "开始一段对话"),
    el("h2", {}, "每段对话仅扮演一个角色"),
    text("选择你要扮演的法庭角色，其余角色由 AI 自动演绎。同一案件可分别开启多段不同角色的对话，并在该角色下从任意节点继续推演，形成推演分支。", "muted"),
    actions(button("开始第一段对话", openNewConversationDialog, "primary"),
      button("研判本案", () => assistant?.openAsk(), "secondary wb-assistant-case-btn"),
      button("编辑案件信息", () => showCaseForm(state.case), "quiet"),
      button("上传材料", () => {
        setSidebar(true);
        const drawer = main.querySelector(".upload-drawer");
        if (drawer) { drawer.open = true; drawer.scrollIntoView({block: "nearest"}); }
      }, "quiet")),
    el("div", {class: "role-hints"},
      ...["审判长", "原告", "被告", "原告代理人", "被告代理人", "证人", "专家辅助人"].map(name =>
        el("span", {class: "role-hint"}, name))));
  mainEl.append(header, empty);
  const aside = el("aside", {class: "case-sidebar"});
  const backdrop = el("button", {type: "button", class: "sidebar-backdrop", "aria-label": "关闭案卷材料"}, "×");
  backdrop.addEventListener("click", () => setSidebar(false));
  shell.append(mainEl, aside, backdrop);
  screen("chat-screen", shell);
  drawSidebar(aside);
  drawConversationRail();
}
async function openCase(id) {
  state.config = state.config || await api("/api/config");
  state.case = await api("/api/cases/" + id);
  state.run = null;
  state.automation = null;
  state.sideTab = "proofs";
  navigation();
  const latest = state.case.runs?.[0];
  if (latest) {
    try {
      const run = await api(caseUrl() + "/runs/" + latest.id);
      if (state.case?.id === id) return renderRun(run);
    } catch (error) {
      showNotice(error.message, true);
    }
  }
  if (state.case?.id === id) renderEmptyCase();
}
async function refreshCase() {
  if (!state.case) return;
  state.case = await api("/api/cases/" + state.case.id);
  navigation();
}
function drawConversationRail() {
  if (!state.case) { stages.replaceChildren(); return; }
  const runs = orderedRuns();
  if (!runs.length) {
    stages.replaceChildren(el("p", {}, "本案对话"), el("p", {class: "rail-empty"}, "还没有对话"));
    return;
  }
  const runById = new Map(runs.map(item => [item.id, item]));
  const roleKeyOf = item => mySeats(item)[0] || "observer";
  const sameRoleEdge = item => Boolean(item.parent_id && runById.has(item.parent_id) &&
    roleKeyOf(runById.get(item.parent_id)) === roleKeyOf(item));
  const roots = runs.filter(item => !sameRoleEdge(item));
  const children = new Map();
  for (const item of runs) {
    if (!sameRoleEdge(item)) continue;
    const list = children.get(item.parent_id) || [];
    list.push(item);
    children.set(item.parent_id, list);
  }
  const order = new Map(runs.map((item, index) => [item.id, index + 1]));
  const groups = new Map();
  for (const root of roots) {
    const key = roleKeyOf(root);
    const list = groups.get(key) || [];
    list.push(root);
    groups.set(key, list);
  }
  const roleOrder = ["judge", "p", "d", "p_lawyer", "d_lawyer", "witness", "expert", "observer"];
  const groupKeys = [...groups.keys()].sort((a, b) => {
    const ai = roleOrder.indexOf(a), bi = roleOrder.indexOf(b);
    return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi);
  });
  const tree = el("div", {class: "conversation-tree"});
  const walk = (container, item, depth, rootIndex) => {
    const number = order.get(item.id) || rootIndex;
    const custom = String(item.title || "").trim();
    const labelText = runDisplayName(item, number);
    const stateText = item.completed ? "已结束" : "进行中";
    const seats = mySeats(item);
    const sub = item.parent_id ?
      runOriginText(item, runs) + " · " + stateText :
      (custom ? "对话 " + number + " · " + stateText : seatsText(seats) + " · " + stateText);
    const fullTitle = labelText + " · " + sub;
    const row = el("button", {
      type: "button",
      class: "conversation-item depth-" + Math.min(depth, 4) + (state.run?.id === item.id ? " active" : "") +
        (custom ? " renamed" : ""),
      title: fullTitle,
    }, el("span", {class: "conversation-dot " + (item.completed ? "done" : "live")}),
      el("span", {class: "conversation-copy"}, el("strong", {}, labelText), el("small", {}, sub)));
    row.addEventListener("click", handler(async () => {
      if (state.run?.id === item.id) return;
      const loaded = await api(caseUrl() + "/runs/" + item.id);
      state.automation = null;
      renderRun(loaded);
    }));
    container.append(row);
    for (const child of children.get(item.id) || []) walk(container, child, depth + 1, rootIndex);
  };
  for (const key of groupKeys) {
    const group = el("section", {class: "role-group", "data-role": key});
    const groupRuns = groups.get(key) || [];
    group.append(el("div", {class: "role-group-head"},
      el("span", {class: "role-group-mark", "aria-hidden": "true"}, key === "observer" ? "AI" : roleLabel(key).slice(0, 1)),
      el("strong", {}, key === "observer" ? "全部由 AI 演绎" : "我扮演 · " + roleLabel(key)),
      el("small", {}, groupRuns.length + " 个起点")));
    for (const root of groupRuns) walk(group, root, 0, order.get(root.id) || 0);
    tree.append(group);
  }
  stages.replaceChildren(el("p", {}, "本案对话 · 按角色分组"), tree);
}
function setSidebar(open) {
  const shell = main.querySelector(".chat-shell");
  if (!shell) return;
  const mobile = window.matchMedia("(max-width: 980px)").matches;
  if (mobile) {
    shell.classList.toggle("sidebar-open", open);
  } else {
    shell.classList.toggle("sidebar-collapsed", !open);
  }
}
function toggleSidebar() {
  const shell = main.querySelector(".chat-shell");
  if (!shell) return;
  const mobile = window.matchMedia("(max-width: 980px)").matches;
  const open = mobile ? !shell.classList.contains("sidebar-open") : shell.classList.contains("sidebar-collapsed");
  setSidebar(open);
}
async function forkEvidence(evidenceId, mode) {
  if (!state.run) return;
  const result = await post(runUrl() + "/fork", {revision: state.run.revision, mode, value: evidenceId});
  await refreshCase();
  renderRun(result);
  showNotice(mode === "add_evidence" ? "已补交材料并建立新的对话分支，原对话未改变。" : "已在新的对话分支中排除该材料，原对话未改变。");
}
function drawSidebar(aside) {
  if (!state.case) return;
  // 对话页展示该对话开庭时的案卷快照；未进入对话时展示案件当前案卷。
  const docket = state.run?.docket || state.case.docket;
  const head = el("div", {class: "sidebar-head"},
    el("div", {}, el("h2", {}, "案卷材料"), el("small", {class: "muted"},
      (state.run ? "当前对话 · " : "") + docket.evidence.length + " 份材料")),
    button("收起", () => setSidebar(false), "quiet"));
  const tab = (key, title) => button(title, () => {
    state.sideTab = key;
    drawSidebar(aside);
  }, "inspector-button" + (state.sideTab === key ? " current" : ""));
  const tabs = el("div", {class: "sidebar-tabs"},
    tab("proofs", "材料（" + docket.evidence.length + "）"), tab("statements", "陈述与案件"), tab("laws", "法条检索"));
  const body = el("div", {class: "sidebar-body"});
  if (state.sideTab === "laws") {
    body.append(
      el("section", {class: "case-side law-search-panel"},
        el("h3", {}, "法条检索"),
        text("根据双方陈述检索本案相关法条、对方可能援引的规定和类案要旨。", "muted"),
        button("检索本案相关法条", async () => {
          const query = ((docket.plaintiff || "") + " " + (docket.defendant || "")).slice(0, 600) || docket.title;
          const result = await post("/api/rag/search", {query, kind: docket.kind, top_k: 5, adversarial: true});
          const blocks = [];
          if (result.laws?.length) {
            blocks.push(el("h4", {}, "可能适用的法条"));
            result.laws.forEach(law => blocks.push(el("div", {class: "law-result"},
              el("strong", {}, law.title + (law.number ? " · " + law.number : "")),
              text(law.summary || "", "muted"))));
          }
          if (result.counter_laws?.length) {
            blocks.push(el("h4", {}, "对方可能援引"));
            result.counter_laws.forEach(law => blocks.push(el("div", {class: "law-result"},
              el("strong", {}, law.title + (law.number ? " · " + law.number : "")),
              text(law.counter_reason || law.summary || "", "muted"))));
          }
          if (result.cases?.length) {
            blocks.push(el("h4", {}, "类案要旨"));
            result.cases.forEach(item => blocks.push(el("div", {class: "law-result"},
              el("strong", {}, item.title), text(item.rule || "", "muted"))));
          }
          body.querySelector(".law-results").replaceChildren(...(blocks.length ? blocks :
            [text("没有检索到符合条件的法条，请补充陈述后再试。", "muted")]));
        }, "secondary"),
        el("div", {class: "law-results"})));
  } else if (state.sideTab === "statements") {
    body.append(
      state.run ? text("当前显示的是这段对话开庭时的案卷快照；修改案件信息或检查自认会保存到案件，对新开对话生效。补交或排除材料请到「材料」页操作。", "muted") : null,
      el("section", {class: "case-side"}, el("h3", {}, "原告陈述"), text(docket.plaintiff || "", "speech")),
      el("section", {class: "case-side"}, el("h3", {}, "被告陈述"), text(docket.defendant || "", "speech")),
      button(state.run ? "编辑案件信息（对新对话生效）" : "编辑案件信息", () => showCaseForm(state.case), "secondary"),
      el("section", {class: "ack-slot"},
        button("检查疑似自认", async () => {
          const report = await post("/api/hearing", {...state.case.docket, use_model: false});
          const result = ackReviewPanel(state.case, report);
          body.querySelector(".ack-slot").replaceChildren(result || text("没有发现需要复核的自认提示。", "muted"));
        }, "secondary")));
  } else {
    const entries = evidenceEntries(docket, true);
    body.append(...(entries.length ? entries : [text("还没有材料。可以在下方上传附件并登记。", "muted")]));
    if (state.run && !state.run.result && state.run.revision < (state.run.total || 0)) {
      const inRun = new Set(docket.evidence.map(item => item.id));
      const additions = state.case.docket.evidence.filter(item => !inRun.has(item.id));
      if (additions.length) {
        body.append(el("section", {class: "case-side supplement-side"},
          el("h3", {}, "可补交到当前对话"),
          text("以下材料已登记在案件中，但这段对话开庭时还没有。补交会从当前节点生成新的推演分支，不改动原对话。", "muted"),
          ...additions.map(item => el("div", {class: "supplement-row"},
            el("div", {}, el("strong", {}, item.name), el("div", {class: "meta"}, sideName(item.side) + "提交")),
            button("补交并分支", () => forkEvidence(item.id, "add_evidence"), "secondary compact")))));
      }
    }
    const upload = form("上传附件", async data => {
      const file = data.get("file");
      if (!file?.size) throw new Error("请先选择要上传的附件。");
      await api(caseUrl() + "/materials?name=" + encodeURIComponent(file.name), {method: "POST", file});
      await refreshCase();
      if (state.run) renderRun(await api(caseUrl() + "/runs/" + state.run.id));
      else renderEmptyCase();
    }, label("选择图片、PDF、CSV 流水、文本或音视频",
      el("input", {name: "file", type: "file",
        accept: ".jpg,.jpeg,.png,.webp,.bmp,.pdf,.csv,.txt,.mp3,.wav,.m4a,.mp4,.webm"})));
    body.append(el("details", {class: "upload-drawer"},
      el("summary", {}, "＋ 上传新附件（图片 / PDF / CSV / 音视频）"), upload));
    if (state.case.practice) {
      const supplement = state.case.practice.supplement || {};
      const unlocked = docket.evidence.some(item => item.id === supplement.id);
      body.append(el("section", {class: "practice-note-side"},
        el("strong", {}, "补证练习"),
        text(unlocked ? "补充材料已经解锁，可以回到任意节点改写或补交。" : "完成一段对话后，可以解锁一份补充材料再推演。", "muted"),
        unlocked ? tag("补充材料已解锁", "green") : button("解锁补充材料", async () => {
          const added = await post(caseUrl() + "/practice-supplement");
          await refreshCase();
          showNotice("已解锁《" + added.name + "》。");
          if (state.run) renderRun(await api(caseUrl() + "/runs/" + state.run.id));
          else renderEmptyCase();
        }, "secondary")));
    }
    body.append(el("details", {class: "case-tools"}, el("summary", {}, "更多案件操作"), actions(
      button("导出案卷和对话记录", exportCase),
      button("生成 1 小时 MCP 令牌", async () => {
        const result = await post(caseUrl() + "/mcp-token");
        const dialog = showDialog("token-dialog", el("div", {class: "dialog-card"},
          el("h2", {}, "本案 MCP 令牌"),
          text("用于授予本案已提交材料的只读访问权限，新令牌会使旧令牌失效。", "muted"),
          el("pre", {}, result.token),
          actions(anchorButton("关闭", () => dialog.close()))));
      }),
      button("编辑案件信息", () => showCaseForm(state.case)),
      button("删除案件", async () => {
        if (!confirm("删除此案件、附件及其全部对话记录？")) return;
        await api(caseUrl(), {method: "DELETE"});
        await listCases();
      }, "danger"))));
  }
  aside.replaceChildren(head, tabs, body);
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
    text("这是从陈述中检测到的线索，不自动认定法律上的自认。请先核对原话及对应材料；有附件依据时，在材料的“核对事实解释”中建立原文关联。", "muted"),
    ...rows.map(finding => el("div", {class: "ack-item"},
      el("div", {class: "row"}, el("strong", {}, finding.title),
        tag(ackNames[finding.ack_status] || finding.ack_status,
          finding.ack_status === "confirmed" ? "green" : finding.ack_status === "pending" ? "amber" : "")),
      finding.acknowledgment ? text("原话：" + finding.acknowledgment) : null,
      el("div", {class: "actions"},
        finding.ack_status === "pending" ? button("核对陈述和原始依据", () => showCaseForm(caseData)) : null,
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
function focusProof(id, run) {
  if (!state.case) return;
  state.sideTab = "proofs";
  const aside = main.querySelector(".case-sidebar");
  if (aside) drawSidebar(aside);
  setSidebar(true);
  const item = [...main.querySelectorAll("[data-evidence]")].find(entry => entry.dataset.evidence === id);
  if (item) {
    const details = item.querySelector("details");
    if (details) details.open = true;
    jumpTo(item);
  }
}
function jumpTo(element) {
  if (!element) return;
  element.scrollIntoView({block: "nearest"});
  element.classList.remove("flash-focus");
  requestAnimationFrame(() => element.classList.add("flash-focus"));
}
function openNewConversationDialog() {
  if (!state.config || !state.case) return;
  const model = state.config.model;
  const docket = state.case.docket;
  const roles = conversationRoleChoices(docket);
  const preset = defaultRoleChoice(roles, state.case.seat);
  const roleCards = roleRadioCards(roles, preset);
  const web = checkRow("web", "让角色在对话中检索公开法律资料", "没有配置检索服务时会自动跳过。", true);
  const codeNet = checkRow("code_network", "允许角色编写的 Python 访问网络", "默认关闭，推荐保持关闭。", false);
  const consent = model.external ?
    checkRow("consent", "同意向模型发送案卷文本与对话记录", "案卷陈述、材料摘录与庭审记录会发送给当前配置的模型服务。", false) : null;
  const modelStatus = el("div", {class: "model-status"},
    tag(model.available ? "模型已就绪" : "模型未配置", model.available ? "green" : "amber"),
    el("span", {}, model.available ? "当前模型 · " + model.model : "请先在模型设置中启用本地开源模型或配置云端 API"));
  const dialog = el("dialog", {class: "app-dialog"});
  const submit = form("开始对话", async data => {
    if (!model.available) throw new Error("请先配置模型后再开始对话。");
    if (model.external && !data.has("consent")) throw new Error("请先勾选同意向模型发送案卷文本。");
    const chosen = String(data.get("role") || "none");
    const role = chosen === "none" ? null : chosen;
    const run = await post(caseUrl() + "/runs", {
      use_model: true, consent: data.has("consent"), role, all_ai: !role,
      web_search: data.has("web"), code_network: data.has("code_network"),
    });
    dialog.close();
    await refreshCase();
    renderRun(run);
    showNotice(role
      ? "对话已开始。这段对话由你扮演「" + roleLabel(role) + "」，其余角色由 AI 演绎；轮到你时会停下来等你发言。"
      : "对话已开始。这段对话全部由 AI 演绎，你可以在任意节点从此处重审。");
    if (run.next && !run.result && !run.waiting) await playHearing(run, true);
  }, el("fieldset", {class: "role-picker"},
      el("legend", {}, "选择你要扮演的一个角色"),
      el("p", {class: "muted"}, "每段对话只绑定一个你的角色，其余角色由 AI 自动演绎。想换角色，另开一段对话。"),
      el("div", {class: "role-grid"}, ...roleCards)),
    el("div", {class: "dialog-options"}, web, codeNet, consent),
    modelStatus);
  dialog.append(el("div", {class: "dialog-card wide-dialog"},
    el("h2", {}, "开始一段新对话"),
    text(docket.title, "muted"),
    submit,
    actions(anchorButton("取消", () => dialog.close()))));
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}
function openRenameDialog(run) {
  const numbers = runNumberMap(state.case.runs || []);
  const number = numbers.get(run.id);
  const defaultName = "对话 " + (number || "");
  const input = field("title", run.title || "", "text", 60, "留空则使用默认名称：" + defaultName);
  const dialog = el("dialog", {class: "app-dialog"});
  const submit = form("保存名称", async data => {
    const title = String(data.get("title") || "").trim();
    const saved = await api(caseUrl() + "/runs/" + run.id, {method: "PATCH", data: {title}});
    dialog.close();
    await refreshCase();
    state.automation = null;
    renderRun(saved);
    showNotice(title ? "会话名称已改为「" + title + "」。" : "已恢复默认会话名称「" + defaultName + "」。");
  }, label("会话名称", input), hint("最多 60 个字符，例如「本金争议线」「现金还款反证线」。改名只影响这段对话，不会改变原对话或其他分支。"));
  dialog.append(el("div", {class: "dialog-card"},
    el("h2", {}, "修改会话名称"),
    text("给这段对话起一个容易辨认的名称，分支关系、发言记录和原对话都会保留。", "muted"),
    submit,
    actions(run.title ? anchorButton("恢复默认名称", () => { input.value = ""; input.focus(); }) : null,
      anchorButton("取消", () => dialog.close()))));
  dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  input.focus();
  input.select();
}
function openRewriteDialog(run, event, node) {
  const original = humanizeText(event.content, run.docket);
  const roleKey = mySeats(run)[0] || event.role;
  const role = roleLabel(roleKey);
  const input = area("value", original, 3000);
  const dialog = el("dialog", {class: "app-dialog"});
  const submit = form("保存修改并创建新分支", async data => {
    const value = String(data.get("value") || "").trim();
    if (!value) throw new Error("请填写修改后的发言。");
    const updated = await post(caseUrl() + "/runs/" + run.id + "/branch",
      {event_seq: event.seq, mode: "rewrite", value});
    dialog.close();
    await refreshCase();
    state.automation = null;
    renderRun(updated);
    const numbers = runNumberMap(state.case.runs || []);
    const branchName = runDisplayName(updated, numbers.get(updated.id));
    showNotice("已修改发言并创建新分支「" + branchName + "」，仍由你扮演「" + role + "」，原对话保持不变。");
    if (updated.next && !updated.result && !updated.waiting) await playHearing(updated, true);
  }, label("修改后的发言（以你扮演的「" + role + "」身份说出）", input));
  dialog.append(el("div", {class: "dialog-card wide-dialog"},
    el("h2", {}, "修改我的发言，创建新分支"),
    text("会完整保留这条之前的对话记录，原对话保持不变；保存后在新分支里用你的版本替换这条属于「" + role + "」的发言，并从下一轮开始自动继续后续模拟。之后轮到你扮演的「" + role + "」时会停下来等你。", "muted"),
    submit,
    actions(anchorButton("取消", () => dialog.close()))));
  dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  input.focus();
  input.select();
}
function openBranchDialog(run, event, node) {
  const roles = conversationRoleChoices(run.docket);
  const current = mySeats(run)[0];
  const preset = defaultRoleChoice(roles, current || state.case.seat);
  const roleCards = roleRadioCards(roles, preset);
  const eventRole = roleLabel(event.role);
  const currentNote = current ? "当前对话由你扮演「" + roleLabel(current) + "」" : "当前对话全部由 AI 演绎";
  const dialog = el("dialog", {class: "app-dialog"});
  const submit = form("创建分支对话", async data => {
    const chosen = String(data.get("role") || "none");
    const child = await post(caseUrl() + "/runs/" + run.id + "/branch", {
      event_seq: event.seq, mode: "continue",
      role: chosen === "none" ? null : chosen, all_ai: chosen === "none",
    });
    dialog.close();
    await refreshCase();
    state.automation = null;
    renderRun(child);
    const role = mySeats(child)[0];
    showNotice("已从这条发言创建新分支" + (role ? "，由你扮演「" + roleLabel(role) + "」" : "，全部由 AI 演绎") +
      "继续推演，原对话保持不变。");
    if (child.next && !child.result && !child.waiting) await playHearing(child, true);
  }, el("fieldset", {class: "role-picker"},
      el("legend", {}, "在新对话里你扮演哪个角色？"),
      el("p", {class: "muted"}, "会保留到这条「" + eventRole + " · " + (event.phase || "发言") + "」为止的庭审记录和案卷，从下一轮继续。原对话保持不变；想换角色推演，另开同案件对话即可。"),
      el("div", {class: "role-grid"}, ...roleCards)));
  dialog.append(el("div", {class: "dialog-card wide-dialog"},
    el("h2", {}, "从此节点重审，另开一段对话"),
    text(currentNote + "。你可以在这里改由另一个角色继续推演，例如选择「原告」亲自陈述。", "muted"),
    submit,
    actions(anchorButton("取消", () => dialog.close()))));
  dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}
async function playHearing(run, untilHuman = true) {
  if (!run?.next || state.automation?.id === run.id) return;
  if (untilHuman && run.waiting) return;
  const job = {id: run.id, caseId: state.case.id, pause: false, untilHuman};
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
    while (current.next && !current.result && !job.pause && isOpen() && state.automation === job) {
      if (untilHuman && current.waiting) break;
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
        try { await refreshCase(); } catch {}
        renderRun(current);
        if (job.pause && current.next) showNotice("已暂停。之后可以点「继续对话」。");
      }
    }
  }
}
async function pauseHearing(job) {
  if (!job || job.pause) return;
  job.pause = true;
  try { await post(caseUrl() + "/runs/" + job.id + "/cancel", {}); } catch {}
  if (state.automation === job && state.run?.id === job.id) renderRun(state.run);
}
async function submitMove(run, speech, {autoContinue = true, refs = []} = {}) {
  if (run.waiting && !speech.trim()) throw new Error("请先填写你想说的话。");
  const pending = main.querySelector(".run-waiting");
  if (pending) {
    pending.hidden = false;
    pending.textContent = run.waiting ? "正在保存你的发言…" : "正在生成下一条发言…";
  }
  try {
    const updated = await post(caseUrl() + "/runs/" + run.id + "/advance", {
      revision: run.revision, speech, refs: Array.isArray(refs) ? refs : [],
    });
    await refreshCase();
    if (state.run?.id !== run.id) return;
    renderRun(updated);
    if (autoContinue && updated.next && !updated.result && !updated.waiting) {
      await playHearing(updated, true);
    }
  } finally {
    if (pending) pending.hidden = true;
  }
}
async function showComparison(data) {
  const describe = (part, title) => el("div", {class: "comparison-cell"},
    el("div", {class: "meta"}, title, tag(findingStateNames[part.state] || part.state, "finding-" + part.state)),
    text(humanizeText(part.reason, state.run?.docket)),
    [...part.positive, ...part.negative].length ?
      text("涉及材料 · " + [...part.positive, ...part.negative].map(id => {
        const evidence = state.run?.docket?.evidence?.find(item => item.id === id);
        return evidence ? "《" + evidence.name + "》" : "";
      }).filter(Boolean).join("、"), "muted") : null);
  const explanation = branchLabel(data.change);
  const ordered = data.findings.slice().sort((a, b) => Number(b.changed) - Number(a.changed));
  const changeCount = ordered.filter(item => item.changed).length;
  screen("comparison-screen", anchorButton("‹ 返回对话", () => renderRun(state.run)),
    heading("两段对话对比", changeCount ? changeCount + " 个争点的判断或依据发生变化。" : "本次调整未改变争点判断或依据。"),
    panel("compare-change", el("h2", {}, "本次调整"), text(explanation, "speech"),
      data.change?.value ? text(humanizeText(data.change.value, state.run?.docket), "speech muted") : null),
    el("div", {class: "compare-pair"},
      panel("compare-summary", el("h2", {}, "原对话"),
        data.verdict_before?.length ? verdictItems(data.verdict_before, state.run) :
          text(humanizeText(data.before, state.run?.docket))),
      panel("compare-summary newer", el("h2", {}, "本次分支"),
        data.verdict_after?.length ? verdictItems(data.verdict_after, state.run) :
          text(humanizeText(data.after, state.run?.docket)))),
    el("section", {"aria-label": "逐项对比"}, el("h2", {}, "逐项对比"),
      ...ordered.map(item => panel("comparison-row", el("div", {class: "row"},
        el("h3", {}, item.title), item.changed ? tag("有变化", "amber") : null),
        el("div", {class: "compare-pair"}, describe(item.before, "原对话"), describe(item.after, "本次分支"))))));
}
async function ensureDemoSession() {
  // 演示模式：无需注册或登录，首次打开自动建立一个本机演示空间；已有会话则直接沿用。
  return await post("/api/guide/guest", {});
}
async function init() {
  try {
    state.config = await api("/api/config");
    if (location.hash.startsWith("#reset=")) history.replaceState(null, "", "/");
    state.user = await ensureDemoSession();
    await listCases();
  } catch (error) {
    showLogin();
    if (error.status !== 401) showNotice(error.message, true);
  }
}
window.__wsShowLogin = () => showLogin();
modelSettings = createModelSettings({
  getUser: () => Boolean(state.user),
  onSaved: async () => {
    try { state.config = await api("/api/config"); } catch {}
    if (state.user) navigation();
    assistant?.sync();
  },
});
assistant = createAssistant({
  getState: () => state,
  openCase,
  showNotice,
  showCaseForm,
  openSettings: () => modelSettings?.open(),
});
init();