/* 模型设置弹窗：从旧 guide 页迁移到工作台，支持本地 Ollama 与云端 API。 */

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

export function createModelSettings({getUser, onSaved} = {}) {
  const dialog = document.createElement("dialog");
  dialog.id = "workspace-settings-dialog";
  dialog.className = "app-dialog settings-dialog";
  dialog.innerHTML = `
    <div class="dialog-card wide-dialog settings-card">
      <header class="settings-head">
        <div>
          <span class="eyebrow">模型设置</span>
          <h2>模型服务设置</h2>
        </div>
        <button type="button" class="quiet settings-close" aria-label="关闭模型设置">✕</button>
      </header>
      <p id="ws-settings-current" class="settings-current"></p>
      <section class="settings-block">
        <div class="settings-block-head">
          <div><h3>本地开源模型</h3><p class="muted">在本机运行，不依赖云端 API 密钥，案卷与材料内容不出本机；使用前需确保本机 Ollama 服务已启动并已下载对应模型。</p></div>
          <span class="tag green">推荐</span>
        </div>
        <p id="ws-local-state" class="local-state"></p>
        <button id="ws-use-local" type="button" class="primary">启用本地模型</button>
      </section>
      <section class="settings-block">
        <div class="settings-block-head">
          <div><h3>云端 API 模型</h3><p class="muted">由云端服务提供推理，响应通常更快；案卷与对话文本将发送至对应模型服务。API 密钥仅保存在本机运行目录，不写入数据库与案卷。</p></div>
        </div>
        <div class="seg-row" role="group" aria-label="云端模型预设">
          <button type="button" class="seg-btn" data-cloud="zhipu">智谱 GLM</button>
          <button type="button" class="seg-btn" data-cloud="deepseek">DeepSeek</button>
          <button type="button" class="seg-btn" data-cloud="custom">自定义 OpenAI 兼容</button>
        </div>
        <div class="settings-grid">
          <label>服务地址（Base URL）<input id="ws-cloud-base" autocomplete="off" placeholder="https://open.bigmodel.cn/api/paas/v4"></label>
          <label>模型名称<input id="ws-cloud-model" autocomplete="off" placeholder="glm-4.7-flash"></label>
        </div>
        <label>API Key<input id="ws-cloud-key" type="password" autocomplete="off" placeholder="sk-..."></label>
        <p id="ws-cloud-key-note" class="muted settings-note"></p>
        <button id="ws-save-cloud" type="button" class="primary">保存并测试</button>
      </section>
      <p id="ws-settings-msg" class="settings-msg" hidden></p>
      <p class="settings-foot muted">切换模型后，已开始的模拟庭审沿用原模型校验；新建对话与庭审将使用当前模型。</p>
    </div>`;
  document.body.append(dialog);

  const $ = id => dialog.querySelector("#" + id);
  const state = {settings: null, preset: "zhipu", presetTouched: false, cloudFilled: false, msg: null, busy: false};

  dialog.querySelector(".settings-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });

  const localReady = () => {
    const s = state.settings;
    if (!s?.ollama?.running) return false;
    const target = s.presets?.local?.model || "qwen3.5:4b";
    return (s.ollama.models || []).some(name => name === target || name.startsWith(target));
  };

  function renderMessage() {
    const box = $("ws-settings-msg");
    if (!state.msg) { box.hidden = true; return; }
    box.hidden = false;
    box.className = "settings-msg " + (state.msg.kind === "ok" ? "ok" : "bad");
    box.textContent = state.msg.text;
  }

  function render() {
    const s = state.settings;
    if (!s) return;
    $("ws-settings-current").textContent = s.available
      ? `当前模型：${s.local ? "本地开源模型" : "云端 API 模型"} · ${s.model}（${s.host}）`
      : "当前尚未配置模型。可启用下方的本地开源模型，或填写云端 API 模型配置。";
    const target = s.presets?.local?.model || "qwen3.5:4b";
    const models = s.ollama?.models || [];
    const stateEl = $("ws-local-state");
    if (!s.ollama?.running) {
      stateEl.className = "local-state bad";
      stateEl.textContent = "未检测到本机 Ollama 服务。如在本机运行，请先执行 scripts\\start-local.ps1；也可在下方配置云端 API 模型。";
    } else if (!localReady()) {
      stateEl.className = "local-state bad";
      stateEl.textContent = `Ollama 正在运行，但尚未安装 ${target}。已安装：${models.join("、") || "无"}。`;
    } else {
      stateEl.className = "local-state ok";
      stateEl.textContent = `Ollama 运行中 · ${target} 已就绪 · 已安装：${models.join("、")}`;
    }
    const localBtn = $("ws-use-local");
    const usingLocal = s.local && s.available;
    localBtn.disabled = usingLocal || !localReady() || state.busy;
    localBtn.textContent = usingLocal ? "当前正在使用本地模型" : "启用本地模型";

    const keyNote = $("ws-cloud-key-note");
    const keyInput = $("ws-cloud-key");
    if (s.has_key && !s.local) {
      keyNote.textContent = `已保存 API Key：${s.key_hint || "••••"}（此处留空表示保持不变）`;
    } else if (s.has_key && s.local) {
      keyNote.textContent = "本地模型不需要 API Key；系统仍保留此前填写的云端 API Key。";
    } else {
      keyNote.textContent = "API 密钥仅保存在本机运行目录，不写入数据库与案卷。";
    }
    keyInput.placeholder = s.has_key && !s.local ? "留空保持不变，或输入新的 API Key" : "sk-...（本地模型无需填写）";

    const cloudLocal = s.local && ["127.0.0.1", "localhost", "::1"].includes(s.host || "");
    const isDeepseek = s.host === "api.deepseek.com";
    const isZhipu = s.host === "open.bigmodel.cn";
    if (!state.presetTouched) {
      state.preset = isDeepseek ? "deepseek" : (isZhipu ? "zhipu" : (cloudLocal || !s.available ? "zhipu" : "custom"));
    }
    dialog.querySelectorAll(".seg-btn[data-cloud]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.cloud === state.preset);
    });
    const baseInput = $("ws-cloud-base");
    const modelInput = $("ws-cloud-model");
    if (!state.cloudFilled) {
      if (state.preset === "zhipu") {
        baseInput.value = isZhipu ? (s.base_url || "https://open.bigmodel.cn/api/paas/v4") : "https://open.bigmodel.cn/api/paas/v4";
        modelInput.value = isZhipu ? (s.model || "glm-4.7-flash") : "glm-4.7-flash";
      } else if (state.preset === "deepseek") {
        baseInput.value = isDeepseek ? (s.base_url || "https://api.deepseek.com") : "https://api.deepseek.com";
        modelInput.value = isDeepseek ? (s.model || "deepseek-flash") : "deepseek-flash";
      } else if (!cloudLocal && !isZhipu && s.available) {
        baseInput.value = s.base_url || "";
        modelInput.value = s.model || "";
      }
      state.cloudFilled = true;
    }
    renderMessage();
  }

  async function refreshSettings() {
    try { state.settings = await request("/api/model/settings"); }
    catch { state.settings = await request("/api/model/public").catch(() => null); }
    render();
  }

  async function testAndReport(successText) {
    state.busy = true;
    try {
      await request("/api/model/test", {method: "POST", data: {}});
      state.msg = {kind: "ok", text: successText + " 连接测试通过。"};
    } catch (error) {
      state.msg = {kind: "bad", text: "配置已保存，但连接测试未通过：" + error.message};
    }
    state.busy = false;
    await refreshSettings();
    if (onSaved) await onSaved();
  }

  dialog.querySelectorAll(".seg-btn[data-cloud]").forEach(btn => {
    btn.addEventListener("click", () => {
      state.preset = btn.dataset.cloud;
      state.presetTouched = true;
      state.cloudFilled = false;
      state.msg = null;
      render();
    });
  });

  $("ws-use-local").addEventListener("click", async () => {
    if (state.busy) return;
    state.busy = true;
    state.msg = null;
    render();
    const btn = $("ws-use-local");
    btn.textContent = "正在切换并测试…";
    try {
      state.settings = await request("/api/model/settings", {method: "POST", data: {preset: "local", base_url: "", model: "", api_key: null}});
      state.busy = false;
      await testAndReport("已切换至本地开源模型（本机运行，数据不出本机）。");
    } catch (error) {
      state.busy = false;
      state.msg = {kind: "bad", text: "切换失败：" + error.message};
      render();
    }
    state.cloudFilled = false;
  });

  $("ws-save-cloud").addEventListener("click", async () => {
    if (state.busy) return;
    const preset = state.preset === "deepseek" ? "deepseek" : "custom";
    const base = $("ws-cloud-base").value.trim();
    const model = $("ws-cloud-model").value.trim();
    const key = $("ws-cloud-key").value.trim();
    if (!base) { state.msg = {kind: "bad", text: "请填写服务地址（Base URL）。"}; renderMessage(); return; }
    if (!model) { state.msg = {kind: "bad", text: "请填写模型名称。"}; renderMessage(); return; }
    state.busy = true;
    state.msg = null;
    const btn = $("ws-save-cloud");
    btn.disabled = true;
    btn.textContent = "正在保存并测试…";
    try {
      const payload = {preset, base_url: base, model};
      if (key) payload.api_key = key;
      state.settings = await request("/api/model/settings", {method: "POST", data: payload});
      $("ws-cloud-key").value = "";
      state.busy = false;
      await testAndReport("已保存云端模型配置。");
    } catch (error) {
      state.busy = false;
      state.msg = {kind: "bad", text: "保存失败：" + error.message};
      render();
    }
    btn.disabled = false;
    btn.textContent = "保存并测试";
  });

  async function open() {
    if (getUser && !getUser()) {
      if (typeof window.__wsShowLogin === "function") window.__wsShowLogin();
      return;
    }
    state.msg = null;
    state.presetTouched = false;
    state.cloudFilled = false;
    await refreshSettings();
    if (!dialog.open) dialog.showModal();
  }

  // 进入工作台后若从旧链接 /?settings=1 访问，也直接打开设置。
  if (new URLSearchParams(location.search).get("settings") === "1" && getUser && getUser()) {
    setTimeout(() => open(), 300);
  }

  return {open, dialog};
}