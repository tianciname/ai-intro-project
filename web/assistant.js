/* 工作台内嵌的情境化助手：平时隐藏在抽屉中，需要时从具体入口滑出。
 * - 整理案卷：复用 /api/guide/*，把口述与材料整理成规范案卷并落入工作台；
 * - 研判本案：复用 /api/cases/:id/assistant/ask，结合案卷、争点评分和法条依据作说明。
 */

async function request(url, {method = "GET", data} = {}) {
  const headers = {};
  if (method !== "GET") headers["X-Court"] = "1";
  if (data !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(url, {
    method, headers, credentials: "same-origin",
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  let body = null;
  try { body = await response.json(); } catch { /* ignore */ }
  if (!response.ok) {
    const error = new Error(body?.detail || `请求失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return body;
}

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

function actionButton(title, cls, work) {
  const node = h("button", {type: "button", class: cls}, title);
  node.addEventListener("click", async () => {
    if (node.disabled) return;
    node.disabled = true;
    try { await work(); }
    catch (error) { window.dispatchEvent(new CustomEvent("assistant-error", {detail: error})); }
    finally { node.disabled = false; }
  });
  return node;
}

const INTAKE_KEY = "tingsong_workspace_intake_session";

export function createAssistant(ctx) {
  const ui = {
    open: false, mode: "intake",
    session: null, sessionLoading: false, loadingLabel: "", busy: false, busyLabel: "", uploading: false,
    pendingIds: [], text: "", error: "", errorStatus: 0,
    ask: {caseId: null, runId: null, messages: [], text: "", busy: false},
  };

  const root = h("div", {class: "assistant-root", id: "workspace-assistant"});
  const title = h("h2", {id: "assistant-title"}, "案卷整理助手");
  const kicker = h("span", {class: "eyebrow"}, "听讼助手 · 按需调用");
  const closeBtn = h("button", {type: "button", class: "quiet assistant-close", "aria-label": "收起助手"}, "✕");
  const tabs = h("div", {class: "assistant-tabs", role: "tablist"});
  const body = h("div", {class: "assistant-body", id: "assistant-body"});
  const foot = h("div", {class: "assistant-foot", id: "assistant-foot"});
  const drawer = h("aside", {class: "assistant-drawer", id: "assistant-drawer", "aria-label": "AI 助手", hidden: ""},
    h("header", {class: "assistant-head"},
      h("div", {class: "assistant-head-copy"}, kicker, title),
      closeBtn),
    tabs, body, foot);
  // 助手不常驻悬浮按钮：只在具体情境入口（首页整理、案卷页研判、结果页分析）被调用时滑出，
  // 平时不占用页面空间，也不遮挡阅读。
  root.append(drawer);
  document.body.append(root);

  let scrollBottom = false;
  let restoreFocus = null;

  closeBtn.addEventListener("click", () => close());
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && ui.open) close();
  });
  window.addEventListener("assistant-error", event => {
    const error = event.detail || {};
    ui.error = error.message || "操作没有完成，请稍后再试。";
    ui.errorStatus = error.status || 0;
    render();
  });

  function currentState() { return ctx.getState(); }

  function syncVisibility() {
    const st = currentState();
    root.hidden = !st.user;
    if (!st.user && ui.open) { ui.open = false; render(); }
  }

  function syncAskContext() {
    const st = currentState();
    const caseId = st.case?.id || null;
    const runId = st.run?.id || null;
    if (ui.ask.caseId !== caseId) {
      ui.ask.caseId = caseId;
      ui.ask.messages = [];
      ui.ask.text = "";
      ui.ask.busy = false;
    }
    ui.ask.runId = runId;
  }

  function tabsView() {
    const defs = [["intake", "整理案卷"], ["ask", "研判本案"]];
    return defs.map(([key, label]) => {
      const node = h("button", {type: "button", role: "tab", class: "assistant-tab" + (ui.mode === key ? " active" : ""),
        "aria-selected": ui.mode === key ? "true" : "false"}, label);
      node.addEventListener("click", () => {
        ui.mode = key;
        ui.error = "";
        if (key === "intake") ensureIntake();
        else syncAskContext();
        render();
      });
      return node;
    });
  }

  function errorBox(error, status, action) {
    if (!error) return null;
    const box = h("div", {class: "assistant-error", role: "alert"},
      h("p", {}, error),
      action || null);
    return box;
  }

  function settingsButton() {
    return actionButton("打开模型设置", "secondary compact", async () => {
      close();
      await ctx.openSettings();
    });
  }

  async function ensureIntake(forceNew = false) {
    if (!currentState().user) return;
    if (ui.session && !forceNew) return;
    ui.sessionLoading = true;
    ui.loadingLabel = "正在准备整理助手…";
    ui.error = "";
    ui.errorStatus = 0;
    if (forceNew) {
      localStorage.removeItem(INTAKE_KEY);
      ui.session = null;
      ui.pendingIds = [];
      ui.text = "";
    }
    render();
    try {
      let session = null;
      const saved = localStorage.getItem(INTAKE_KEY);
      if (saved && !forceNew) {
        try { session = await request("/api/guide/sessions/" + encodeURIComponent(saved)); }
        catch (error) {
          if (error.status !== 404 && error.status !== 403) throw error;
          localStorage.removeItem(INTAKE_KEY);
        }
      }
      const staleWelcome = Boolean(session && (session.messages || []).some(msg =>
        msg.role === "assistant" && /不用懂法律术语|像聊天一样|像聊天那样|大白话/.test(String(msg.content || ""))));
      if (staleWelcome) {
        localStorage.removeItem(INTAKE_KEY);
        session = null;
      }
      if (!session) {
        session = await request("/api/guide/sessions", {method: "POST", data: {}});
        localStorage.setItem(INTAKE_KEY, session.id);
      }
      ui.session = session;
    } catch (error) {
      ui.error = error.message;
      ui.errorStatus = error.status || 0;
    }
    ui.sessionLoading = false;
    scrollBottom = true;
    render();
  }

  function intakeMessages() {
    const session = ui.session;
    const nodes = [];
    for (const msg of session.messages || []) {
      const isUser = msg.role === "user";
      const bubble = h("div", {class: "as-bubble"}, msg.content || (isUser ? "（我上传了材料）" : ""));
      if (isUser && (msg.files || []).length) {
        bubble.append(h("small", {class: "as-attachment-note"}, "已上传：" + msg.files.map(name => "《" + name + "》").join("、")));
      }
      if (!isUser && (msg.questions || []).length) {
        for (const question of msg.questions) {
          const block = h("div", {class: "as-question"}, h("p", {class: "as-question-text"}, question.text));
          const options = (question.options || []).filter(Boolean);
          if (options.length) {
            const row = h("div", {class: "as-chips"});
            for (const option of options) {
              const chip = h("button", {type: "button", class: "as-chip"}, option);
              chip.addEventListener("click", () => sendIntake(option));
              row.append(chip);
            }
            block.append(row);
          } else {
            const chip = h("button", {type: "button", class: "as-chip"}, "我来回答");
            chip.addEventListener("click", () => focusComposer());
            block.append(chip);
          }
          bubble.append(block);
        }
      }
      if (!isUser && (msg.materials_needed || []).length) {
        bubble.append(h("div", {class: "as-needed"},
          h("strong", {}, "建议准备："),
          ...msg.materials_needed.map(name => h("span", {class: "as-needed-chip"}, name))));
      }
      nodes.push(h("article", {class: "as-msg " + (isUser ? "user" : "assistant")},
        h("span", {class: "as-role"}, isUser ? "我" : "助手"), bubble));
    }
    return nodes;
  }

  function filesView() {
    const session = ui.session;
    if (!session || !(session.files || []).length) return null;
    const rows = session.files.map(file => {
      const remove = h("button", {type: "button", class: "as-file-remove", title: "移除这份材料", "aria-label": "移除《" + file.filename + "》"}, "×");
      remove.addEventListener("click", () => removeFile(file.id));
      const meta = [file.evidence_name, file.evidence_summary].filter(Boolean).join(" · ");
      return h("div", {class: "as-file-row"},
        h("span", {class: "as-file-icon", "aria-hidden": "true"}, "件"),
        h("div", {class: "as-file-copy"},
          h("strong", {}, file.filename),
          h("small", {}, meta || (file.has_text ? "已识别文字" : (file.note || "已登记，未识别出文字")))),
        remove);
    });
    return h("section", {class: "as-files"},
      h("div", {class: "as-files-head"},
        h("strong", {}, "已上传材料（" + session.files.length + "）"),
        ui.pendingIds.length ? h("small", {}, "其中 " + ui.pendingIds.length + " 份待发送给助手") : null),
      ...rows);
  }

  function draftView() {
    const draft = ui.session?.draft;
    if (!draft) return null;
    const evidence = (draft.evidence || []).map(item => h("li", {},
      h("strong", {}, item.code + " · " + (item.evidence_name || item.name || item.filename || "材料")),
      item.evidence_summary || item.summary ? h("span", {}, " — " + (item.evidence_summary || item.summary)) : null,
      (item.topics || []).length ? h("small", {}, "争点：" + item.topics.join("、")) : null));
    const needed = (draft.needed_materials || []).filter(Boolean);
    const openBtn = actionButton("确认并打开案卷", "primary", () => materializeAndOpen());
    const moreBtn = h("button", {type: "button", class: "secondary"}, "继续补充或修改");
    moreBtn.addEventListener("click", () => focusComposer());
    return h("section", {class: "as-draft"},
      h("header", {class: "as-draft-head"},
        h("div", {}, h("span", {class: "eyebrow"}, "待确认案卷"), h("h3", {}, draft.title || "待整理案件")),
        h("span", {class: "tag amber"}, draft.kind_label || "民事争议")),
      h("dl", {class: "as-draft-facts"},
        h("div", {}, h("dt", {}, "原告"), h("dd", {}, draft.plaintiff || "待补充")),
        h("div", {}, h("dt", {}, "被告"), h("dd", {}, draft.defendant || "待补充")),
        h("div", {}, h("dt", {}, "你的主要立场"), h("dd", {}, draft.side_label || "原告方")),
        draft.occurred ? h("div", {}, h("dt", {}, "关键事实日"), h("dd", {}, draft.occurred)) : null),
      draft.claims?.length ? h("div", {class: "as-draft-block"},
        h("strong", {}, "主张 / 诉求"),
        h("div", {class: "as-chips"}, ...draft.claims.map(item => h("span", {class: "as-chip static"}, item)))) : null,
      draft.summary ? h("div", {class: "as-draft-block"},
        h("strong", {}, "事实概要"), h("p", {}, draft.summary)) : null,
      draft.argument_preview ? h("div", {class: "as-draft-block"},
        h("strong", {}, "陈述要点"), h("p", {}, draft.argument_preview)) : null,
      evidence.length ? h("div", {class: "as-draft-block"},
        h("strong", {}, "已登记材料（" + evidence.length + "）"), h("ul", {class: "as-draft-evidence"}, ...evidence)) : null,
      needed.length ? h("div", {class: "as-draft-block"},
        h("strong", {}, "建议补充的材料"),
        h("div", {class: "as-chips"}, ...needed.map(item => h("span", {class: "as-chip static"}, item))),
        h("small", {class: "muted"}, "暂时缺失不影响生成案卷，系统会在争点评分中提示补强方向。")) : null,
      h("div", {class: "as-draft-actions"}, openBtn, moreBtn),
      h("p", {class: "muted as-small"}, "确认后进入工作台；材料、陈述与争点仍可修改，确认案卷不等于立即开庭。"));
  }

  function intakeNodes() {
    const nodes = [];
    if (ui.sessionLoading) {
      nodes.push(h("div", {class: "as-loading"}, h("span", {class: "spinner", "aria-hidden": "true"}),
        ui.loadingLabel || "正在准备整理助手…"));
      return nodes;
    }
    if (ui.error) {
      nodes.push(errorBox(ui.error, ui.errorStatus,
        ui.errorStatus === 503 || /模型/.test(ui.error) ? settingsButton() : null));
    }
    if (!ui.session) {
      if (!ui.error) nodes.push(h("div", {class: "as-empty"}, "正在准备助手…"));
      return nodes;
    }
    const freshSession = (ui.session.messages || []).length <= 1;
    nodes.push(h("div", {class: "as-intro"},
      h("span", {class: "eyebrow"}, "从陈述到案卷"),
      h("strong", {}, "请直接说明案件经过与诉求"),
      h("p", {}, "助手会整理当事人、事实、诉求与证据，仅追问影响判断的关键事实，并在您确认后生成案卷。可上传借条、转账回单、聊天记录、合同等材料；图片与 PDF 可识别文字。")));
    if (!freshSession) nodes.push(...intakeMessages());
    const files = filesView();
    if (files) nodes.push(files);
    if (ui.session.stage === "confirm") nodes.push(draftView());
    if (ui.busy) {
      nodes.push(h("div", {class: "as-loading"}, h("span", {class: "spinner", "aria-hidden": "true"}), ui.busyLabel || "正在理解你的话…"));
    }
    if (ui.uploading) {
      nodes.push(h("div", {class: "as-loading"}, h("span", {class: "spinner", "aria-hidden": "true"}), "正在读取材料…"));
    }
    if (!nodes.length) {
      nodes.push(h("div", {class: "as-intro"}, h("p", {}, "从一句话开始：")))
    }
    if (freshSession) {
      const examples = [
        "2024年3月，对方因经营周转向我借款10万元，约定借期6个月、年利率12%；到期后仅归还本金2万元，剩余8万元未还。",
        "公司以我违反竞业限制为由要求支付违约金，但离职后的竞业限制补偿金一直未支付。",
      ];
      const row = h("div", {class: "as-chips as-examples"});
      for (const example of examples) {
        const chip = h("button", {type: "button", class: "as-chip"}, example);
        chip.addEventListener("click", () => { ui.text = example; focusComposer(); });
        row.append(chip);
      }
      nodes.splice(1, 0, h("div", {class: "as-examples-wrap"},
        h("p", {class: "as-examples-label"}, "示例描述 · 点击填入输入框"), row));
    }
    nodes.push(h("div", {class: "as-restart-row"},
      actionButton("载入演示案例", "secondary compact", () => openDemo()),
      actionButton("重新开始整理", "quiet compact", () => ensureIntake(true))));
    return nodes;
  }

  function intakeFooter() {
    if (!ui.session || ui.sessionLoading) return [];
    const stageConfirm = ui.session.stage === "confirm";
    const note = h("p", {class: "as-foot-note"},
      ui.pendingIds.length ? "已上传 " + ui.pendingIds.length + " 份新材料，随下一条消息一并提交给助手。"
        : (stageConfirm ? "如需修改，请直接说明需调整的内容；确认无误后点击上方「确认并打开案卷」。" : "支持图片、PDF、CSV、文本；单份不超过 10MB。"));
    const input = h("textarea", {class: "as-input", rows: "2", maxlength: "4000",
      placeholder: stageConfirm ? "例如：借款金额应为 8 万元；或者：双方未约定利息……" : "按时间顺序陈述案件经过、双方身份、金额与诉求，例如：2024 年 3 月……"});
    input.value = ui.text;
    input.addEventListener("input", () => { ui.text = input.value; });
    input.addEventListener("keydown", event => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        sendIntake(ui.text, ui.pendingIds);
      }
    });
    const fileInput = h("input", {type: "file", class: "as-file-input", hidden: "",
      accept: ".jpg,.jpeg,.png,.webp,.bmp,.pdf,.csv,.txt,.md,.mp3,.wav,.m4a,.mp4,.webm", multiple: true});
    fileInput.addEventListener("change", () => {
      const files = Array.from(fileInput.files || []);
      fileInput.value = "";
      if (files.length) uploadFiles(files);
    });
    const uploadBtn = h("button", {type: "button", class: "secondary compact as-upload-btn"}, "＋ 材料");
    uploadBtn.addEventListener("click", () => fileInput.click());
    const sendBtn = h("button", {type: "button", class: "primary as-send-btn"}, ui.busy ? "处理中…" : (stageConfirm ? "提交修改" : "发送"));
    sendBtn.disabled = ui.busy || ui.uploading;
    sendBtn.addEventListener("click", () => sendIntake(ui.text, ui.pendingIds));
    return [note, h("div", {class: "as-composer"},
      input, fileInput,
      h("div", {class: "as-composer-tools"}, uploadBtn, sendBtn))];
  }

  async function uploadFiles(files) {
    if (!ui.session || ui.uploading || ui.busy) return;
    ui.uploading = true;
    ui.error = "";
    render();
    const uploaded = [];
    try {
      for (const file of files) {
        if (file.size > 10 * 1024 * 1024) throw new Error("《" + file.name + "》超过 10MB，请压缩后再上传。");
        const res = await fetch("/api/guide/sessions/" + encodeURIComponent(ui.session.id) +
          "/upload?name=" + encodeURIComponent(file.name), {
          method: "POST", headers: {"X-Court": "1"}, credentials: "same-origin", body: file,
        });
        let body = null;
        try { body = await res.json(); } catch { /* ignore */ }
        if (!res.ok) {
          const error = new Error(body?.detail || "上传失败（" + res.status + "）");
          error.status = res.status;
          throw error;
        }
        const known = new Set((ui.session.files || []).map(item => item.id));
        ui.session = body;
        uploaded.push(...(body.files || []).filter(item => !known.has(item.id)).map(item => item.id));
      }
      ui.uploading = false;
      if (ui.session.stage === "confirm" && uploaded.length) {
        await sendIntake("", uploaded, "已收到新材料，正在更新案卷…");
      } else {
        ui.pendingIds.push(...uploaded);
        render();
      }
    } catch (error) {
      ui.uploading = false;
      ui.error = error.message;
      ui.errorStatus = error.status || 0;
      render();
    }
  }

  async function removeFile(fileId) {
    if (!ui.session || ui.busy) return;
    ui.error = "";
    try {
      const stageConfirm = ui.session.stage === "confirm";
      const updated = await request("/api/guide/sessions/" + encodeURIComponent(ui.session.id) +
        "/files/" + encodeURIComponent(fileId), {method: "DELETE"});
      ui.session = updated;
      ui.pendingIds = ui.pendingIds.filter(id => id !== fileId);
      if (stageConfirm) await sendIntake("我移除了一份材料，请据此更新案卷。");
      else render();
    } catch (error) {
      ui.error = error.message;
      ui.errorStatus = error.status || 0;
      render();
    }
  }

  async function sendIntake(text, ids = [], busyLabel = "") {
    const clean = String(text || "").trim();
    const fileIds = Array.from(new Set(ids || []));
    if (!ui.session || ui.busy || ui.uploading) return;
    if (!clean && !fileIds.length) return;
    const typed = ui.text;
    ui.busy = true;
    ui.busyLabel = busyLabel || (ui.session.stage === "confirm" ? "正在按你的意见修改案卷…" : "正在理解你的话…");
    ui.error = "";
    ui.errorStatus = 0;
    if (clean && typed.trim() === clean) ui.text = "";
    scrollBottom = true;
    render();
    try {
      const updated = await request("/api/guide/sessions/" + encodeURIComponent(ui.session.id) + "/turn", {
        method: "POST", data: {text: clean, file_ids: fileIds},
      });
      ui.session = updated;
      ui.pendingIds = [];
      ui.busy = false;
      scrollBottom = true;
      render();
    } catch (error) {
      ui.busy = false;
      ui.error = error.message;
      ui.errorStatus = error.status || 0;
      scrollBottom = true;
      render();
    }
  }

  async function materializeAndOpen() {
    if (!ui.session) return;
    const result = await request("/api/guide/sessions/" + encodeURIComponent(ui.session.id) + "/case", {
      method: "POST", data: {},
    });
    localStorage.removeItem(INTAKE_KEY);
    ui.session = null;
    ui.pendingIds = [];
    ui.text = "";
    ui.busy = false;
    ui.open = false;
    render();
    ctx.showNotice("案卷已生成。请先核对材料与陈述，再选择角色开启第一段对话。");
    await ctx.openCase(result.case_id);
  }

  function quickAsks(st) {
    if (!st.case) return [];
    if (st.run?.result) {
      return ["概括本次模拟结论与关键理由", "哪个争点最薄弱？为什么？", "下一步最应补强哪份材料？"];
    }
    if (st.run) {
      return ["当前案卷还缺少哪些材料？", "现有主张的强项与弱点分别是什么？"];
    }
    return ["当前案卷还缺少哪些证据？", "现在直接开庭是否合适？", "陈述部分应如何组织更有利？"];
  }

  function askNodes() {
    syncAskContext();
    const st = currentState();
    const nodes = [];
    if (!st.case) {
      nodes.push(h("div", {class: "as-empty-card"},
        h("span", {class: "eyebrow"}, "当前未打开案件"),
        h("h3", {}, "先由助手把陈述整理成案卷"),
        h("p", {}, "请直接说明事情经过、双方身份与诉求，并上传已有材料。助手会整理当事人、事实、诉求与证据，只追问必要问题；核对确认后即可进入工作台开庭。"),
        h("div", {class: "as-empty-actions"},
          actionButton("开始整理案卷", "primary", async () => { ui.mode = "intake"; await ensureIntake(); render(); }),
          actionButton("手动填写案件", "secondary", async () => {
            close();
            if (ctx.showCaseForm) ctx.showCaseForm();
          }))));
      return nodes;
    }
    const docket = st.case.docket || {};
    const hasResult = Boolean(st.run?.result);
    const statusText = hasResult ? "已有模拟结论" : (st.run ? "庭审进行中 / 未出结果" : "尚未开庭");
    nodes.push(h("div", {class: "as-context"},
      h("div", {}, h("span", {class: "as-context-label"}, "当前案卷"), h("strong", {}, docket.title || "未命名案件")),
      h("span", {class: "tag " + (hasResult ? "green" : "amber")}, statusText)));
    if (!ui.ask.messages.length) {
      nodes.push(h("div", {class: "as-intro"},
        h("span", {class: "eyebrow"}, "决策辅助"),
        h("strong", {}, hasResult ? "围绕模拟结果，梳理争点与下一步" : "开庭前，先复核案卷与主张"),
        h("p", {}, hasResult
          ? "仅依据本案案卷、争点评分与法条依据进行说明。例如：某一争点为何得分偏低、哪些材料最为关键、下一步应补强什么。"
          : "可检查现有陈述与材料是否充分、主张的强项与弱点何在、目前是否适合直接开庭。回答仅依据本案案卷。")));
      const prompts = quickAsks(st);
      if (prompts.length) {
        const row = h("div", {class: "as-chips as-quick-asks"});
        for (const prompt of prompts) {
          const chip = h("button", {type: "button", class: "as-chip"}, prompt);
          chip.addEventListener("click", () => sendAsk(prompt));
          row.append(chip);
        }
        nodes.push(h("div", {class: "as-quick-wrap"}, h("small", {class: "muted"}, "可快速研判："), row));
      }
    }
    for (const msg of ui.ask.messages) {
      const bubble = h("div", {class: "as-bubble"});
      if (msg.error) {
        bubble.append(h("p", {}, msg.error));
        if (msg.errorStatus === 503 || /模型/.test(msg.error)) bubble.append(settingsButton());
      } else {
        bubble.append(h("p", {}, msg.content));
        if ((msg.suggestions || []).length) {
          const row = h("div", {class: "as-chips"});
          for (const suggestion of msg.suggestions) {
            const chip = h("button", {type: "button", class: "as-chip"}, suggestion);
            chip.addEventListener("click", () => sendAsk(suggestion));
            row.append(chip);
          }
          bubble.append(row);
        }
      }
      nodes.push(h("article", {class: "as-msg " + (msg.role === "user" ? "user" : "assistant")},
        h("span", {class: "as-role"}, msg.role === "user" ? "我" : "助手"), bubble));
    }
    if (ui.ask.busy) {
      nodes.push(h("div", {class: "as-loading"}, h("span", {class: "spinner", "aria-hidden": "true"}),
        "正在结合案卷与模拟结果整理分析…"));
    }
    return nodes;
  }

  function askFooter() {
    const st = currentState();
    if (!st.case) return [];
    const input = h("textarea", {class: "as-input", rows: "2", maxlength: "1000",
      placeholder: st.run?.result ? "就模拟结论、争点评分、材料强弱或下一步补强提问……" : "就案卷完整性、主张强弱或开庭准备提问……"});
    input.value = ui.ask.text;
    input.addEventListener("input", () => { ui.ask.text = input.value; });
    input.addEventListener("keydown", event => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        sendAsk(ui.ask.text);
      }
    });
    const sendBtn = h("button", {type: "button", class: "primary as-send-btn"}, ui.ask.busy ? "分析中…" : "开始研判");
    sendBtn.disabled = ui.ask.busy;
    sendBtn.addEventListener("click", () => sendAsk(ui.ask.text));
    return [
      h("p", {class: "as-foot-note"}, "回答只依据本案案卷与模拟结果，不构成正式法律意见。"),
      h("div", {class: "as-composer"}, input, h("div", {class: "as-composer-tools"}, sendBtn)),
    ];
  }

  async function sendAsk(text) {
    const st = currentState();
    const clean = String(text || "").trim();
    if (!st.case || !clean || ui.ask.busy) return;
    syncAskContext();
    ui.ask.messages.push({role: "user", content: clean});
    if (clean === ui.ask.text.trim()) ui.ask.text = "";
    ui.ask.busy = true;
    scrollBottom = true;
    render();
    const caseId = st.case.id;
    const runId = st.run?.id || null;
    try {
      const result = await request("/api/cases/" + encodeURIComponent(caseId) + "/assistant/ask", {
        method: "POST", data: {text: clean, run_id: runId},
      });
      ui.ask.messages.push({role: "assistant", content: result.reply || "", suggestions: result.suggestions || []});
    } catch (error) {
      ui.ask.messages.push({role: "assistant", error: error.message, errorStatus: error.status || 0});
    }
    ui.ask.busy = false;
    scrollBottom = true;
    render();
  }

  function focusComposer() {
    const input = foot.querySelector(".as-input");
    if (input) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
  }

  function render() {
    const st = currentState();
    root.hidden = !st.user;
    if (!st.user) return;
    drawer.hidden = !ui.open;
    title.textContent = ui.mode === "intake" ? "整理一份规范案卷"
      : (st.case ? "研判当前案件" : "案卷整理助手");
    tabs.replaceChildren(...tabsView());
    body.replaceChildren(...(ui.mode === "intake" ? intakeNodes() : askNodes()));
    foot.replaceChildren(...(ui.mode === "intake" ? intakeFooter() : askFooter()));
    if (scrollBottom) {
      scrollBottom = false;
      requestAnimationFrame(() => { body.scrollTop = body.scrollHeight; });
    }
  }

  function openIntake() {
    const st = currentState();
    if (!st.user) return;
    ui.open = true;
    ui.mode = "intake";
    ui.error = "";
    ui.errorStatus = 0;
    syncVisibility();
    render();
    ensureIntake();
  }

  async function openDemo() {
    const st = currentState();
    if (!st.user) return;
    if (ui.busy || ui.uploading) return;
    ui.open = true;
    ui.mode = "intake";
    ui.error = "";
    ui.errorStatus = 0;
    ui.sessionLoading = true;
    ui.loadingLabel = "正在载入演示材料…";
    syncVisibility();
    render();
    try {
      const data = await request("/api/guide/demo", {method: "POST", data: {}});
      ui.session = data.session;
      ui.pendingIds = data.file_ids || [];
      ui.text = data.narration || "";
      localStorage.setItem(INTAKE_KEY, data.session.id);
      ui.sessionLoading = false;
      render();
      await sendIntake(data.narration, data.file_ids || [], "正在读取演示材料并整理案卷…");
    } catch (error) {
      ui.sessionLoading = false;
      ui.error = error.message;
      ui.errorStatus = error.status || 0;
      render();
    }
  }

  function openAsk() {
    const st = currentState();
    if (!st.user) return;
    ui.open = true;
    ui.mode = "ask";
    syncAskContext();
    syncVisibility();
    render();
    restoreFocus = setTimeout(() => focusComposer(), 120);
  }

  function close() {
    ui.open = false;
    if (restoreFocus) clearTimeout(restoreFocus);
    render();
  }

  function sync() {
    syncVisibility();
    if (ui.open) {
      syncAskContext();
      render();
    }
  }

  render();
  return {openIntake, openAsk, openDemo, close, sync, ensureIntake};
}