/** Evidence registration and interpretation review; no global application state. */
export function createEvidenceReviewUI(deps) {
  const {state, area, post, caseUrl, refreshCase, showNotice, panel, el, text, actions,
    button, openLocator, previewUpload, openMedia, form, label, select, screen, heading,
    openCase, locatorLabel, field, waitJob, showCalculation} = deps;

async function showFactReview(evidenceId) {
  const evidence = state.case.docket.evidence.find(e => e.id === evidenceId);
  if (!evidence) return showNotice("当前视角无法查看该材料。");
  const facts = (state.case.docket.interpretations || []).filter(f => f.evidence_id === evidenceId);
  const names = {pending: "待核解释", confirmed: "已核对含义", rejected: "已驳回解释"};
  const rows = facts.map(fact => {
    const editor = area("interpretation", fact.interpretation, 1500);
    const decide = async decision => {
      const result = await post(caseUrl() + "/interpretations/" + fact.id + "/review", {
        expected_revision: fact.revision, state: decision, interpretation: editor.value
      });
      await refreshCase();
      showNotice(result.message);
      await showFactReview(evidenceId);
    };
    return panel("fact-review", el("strong", {}, names[fact.state]),
      text("原文：" + fact.quote), editor,
      text("核验版本 " + fact.revision + (fact.reviewed_at ? " · " + fact.reviewed_at : ""), "muted"),
      actions(button("查看对应原始内容", () => {
        const locator = evidence.locators?.[fact.locator_index];
        if (locator) return openLocator(evidence, locator);
        const material = (state.case.materials || []).find(m => m.evidence_code === evidenceId);
        return material ? previewUpload(material) : openMedia(evidence.name, text(evidence.text));
      }), button("确认当前含义", () => decide("confirmed")),
      button("驳回当前解释", () => decide("rejected")), button("恢复待核", () => decide("pending"))));
  });
  const draft = form("保存为待核解释", async data => {
    await post(caseUrl() + "/interpretations", {
      evidence_id: evidenceId, quote: data.get("quote"), interpretation: data.get("interpretation"),
      locator_index: data.get("locator_index") === "" ? null : Number(data.get("locator_index"))
    });
    await refreshCase();
    await showFactReview(evidenceId);
  }, label("从材料中复制原文片段（保持原字句）", area("quote", "", 1500)),
  label("待核解释，可修改系统产生的理解", area("interpretation", "", 1500)),
  label("对应的原件位置", select("locator_index", [["", "文字原文位置／尚未标注"],
    ...(evidence.locators || []).map((l, i) => [String(i), locatorLabel(l)])])));
  screen("form-screen", heading("事实解释核验", evidence.name),
    text("确认文字含义不等于确认材料真实，也不等于法律上的自认。材料或定位变化后，旧确认自动失效。历史对话保持原快照，新对话使用最新核验。", "muted"),
    ...rows, panel("paper-form", draft), actions(button("返回案卷", () => openCase(state.case.id))));
}

function showConfirmation(material, extracted = "") {
  const docket = state.case.docket;
  const evidence = docket.evidence.find(item => item.id === material.evidence_code);
  const next = ["", ...docket.evidence.map(item => Number(item.id.slice(1)))].reduce((a, b) => Math.max(a, b), 0) + 1;
  const evidenceId = evidence?.id || "E" + String(next).padStart(2, "0");
  const topicChoices = state.config.groups[docket.kind].map(key => [key, state.config.topics[key].title]);
  const selectedTopics = new Set(evidence?.topics || []);
  const topicBoxes = el("div", {class: "topic-choices"}, ...topicChoices.map(([key, title]) => {
    const box = el("input", {type: "checkbox", name: "topic", value: key, ...(selectedTopics.has(key) ? {checked: ""} : {})});
    return el("label", {class: "check-row compact-check"}, box, el("span", {class: "check-copy"}, el("strong", {}, title)));
  }));
  const submit = form("确认登记为证据", async data => {
    const input = Object.fromEntries(data);
    const picked = typeof data.getAll === "function" ? data.getAll("topic") :
      (data.get("topic") ? [data.get("topic")] : []);
    input.topics = [...new Set(picked.map(String).filter(Boolean))].slice(0, 5);
    delete input.topic;
    input.status = input.status || "pending";
    input.locators = evidence?.locators || [];
    await post(caseUrl() + "/materials/" + material.id + "/confirm", input);
    await openCase(state.case.id);
  },
  el("input", {type: "hidden", name: "id", value: evidenceId}),
  label("材料名称", field("name", evidence?.name || material.filename.slice(0, 80), "text", 80)),
  label("提交方", select("side", [["p", "原告"], ["d", "被告"]], evidence?.side || state.case.seat)),
  label("公开范围", select("submission_state", [["private", "本方私有，暂不提交"], ["submitted", "正式提交，向法庭及对方公开"]], evidence?.submission_state || "private")),
  label("文字核对", select("text_review", [["pending", "尚未核对，不参与法庭分析"], ["confirmed", "已对照原文核对文字"]], evidence?.text_review || "pending")),
  label("真实性审查", select("status", [["pending", "待审查"], ["checked", "已核验来源和原件"], ["disputed", "存在争议"]], evidence?.status || "pending")),
  label("材料类型", select("category", [["material", "一般证据"], ["witness", "证人陈述"],
    ["expert", "鉴定意见"]], evidence?.category)),
  el("div", {class: "field-group span-2"}, el("span", {class: "field-title"}, "关联争点（可多选）"), topicBoxes),
  label("证明方向", select("direction", [["support", "支持"], ["against", "反驳"]], evidence?.direction)),
  label("同源分组（同一来源拆成多份时填相同组名，评分时合并去重）",
    field("source_group", evidence?.source_group || "", "text", 60)),
  label("核对过的原文或摘要", area("text", extracted || evidence?.text || "")));
  const controls = [button("返回", () => openCase(state.case.id))];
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
    panel("paper-form", text("核对材料内容后，指定提交方、材料类型和关联争点。登记后，对话中提到它时会显示具体名称。", "muted"), submit, actions(...controls)));
}

function renderFactReferences(event, run) {
  return event.fact_refs?.length ? actions(...event.fact_refs.map(id => {
      const fact = (run.docket.interpretations || []).find(f => f.id === id);
      if (!fact) return text("原解释不在当前可见版本中", "muted");
      return button("核对来源：" + fact.interpretation.slice(0, 28), () => {
        const evidence = run.docket.evidence.find(e => e.id === fact.evidence_id);
        const locator = evidence?.locators?.[fact.locator_index];
        if (locator) return openLocator(evidence, locator);
        const material = (state.case.materials || []).find(m => m.evidence_code === fact.evidence_id);
        return material ? previewUpload(material) : openMedia(evidence.name, text(fact.quote));
      }, "quiet compact");
    })) : null;
}

return {showFactReview, showConfirmation, renderFactReferences};
}
