import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";

async function load(relative) {
  const source = await readFile(new URL(relative, import.meta.url), "utf8");
  return import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));
}
const {bindMediaLocator} = await load("../../web/modules/evidence-source.js");
const events = {};
let paused = false;
const player = {currentTime: 0, addEventListener: (name, fn) => { events[name] = fn; }, pause: () => { paused = true; }};
bindMediaLocator(player, {start_ms: 12000, end_ms: 18000});
events.loadedmetadata();
assert.equal(player.currentTime, 12);
player.currentTime = 17; events.timeupdate(); assert.equal(paused, false);
player.currentTime = 18; events.timeupdate(); assert.equal(paused, true);
bindMediaLocator({addEventListener() { throw Error("No range should not register handlers"); }}, null);

const {createEvidenceReviewUI} = await load("../../web/modules/evidence-review.js");
const state = {case: {docket: {evidence: [{id: "E01", name: "示例材料", text: "原文片段", locators: [{page: 2}]}], interpretations: []}, materials: []}};
let screen, refreshed = 0, viewed = null, notice = "";
const posts = [];
const node = (kind, ...children) => ({kind, children});
const elements = new Proxy({}, {get: (_, key) => (...args) => node(key, ...args)});
const deps = {
  ...Object.fromEntries(["panel", "el", "text", "actions", "label", "select", "heading", "field"].map(k => [k, elements[k]])),
  state, area: (name, value) => ({kind: "area", name, value}),
  form: (title, submit, ...children) => ({kind: "form", title, submit, children}),
  button: (title, click) => ({kind: "button", title, click}),
  screen: (...children) => { screen = node("screen", ...children); },
  showNotice: value => { notice = value; },
  caseUrl: () => "/api/cases/example", refreshCase: async () => { refreshed++; },
  openLocator: (_, locator) => { viewed = locator.page; },
  openMedia: () => {}, previewUpload: () => {}, locatorLabel: l => "第 " + l.page + " 页",
  openCase: () => {}, waitJob: () => {}, showCalculation: () => {},
  post: async (url, body) => {
    posts.push({url, body});
    if (url.includes("/materials/")) return {};
    if (url.endsWith("/review")) return {message: "已更新"};
    state.case.docket.interpretations.push({id: "F01", evidence_id: "E01", quote: body.quote,
      interpretation: body.interpretation, locator_index: body.locator_index, state: "pending", revision: 0});
    return {};
  }
};
function find(tree, predicate) {
  if (!tree || typeof tree !== "object") return null;
  if (predicate(tree)) return tree;
  for (const child of tree.children || []) {
    const result = find(child, predicate);
    if (result) return result;
  }
  return null;
}
const ui = createEvidenceReviewUI(deps);
await ui.showFactReview("E01");
const draft = find(screen, n => n.kind === "form");
await draft.submit(new Map([["quote", "原文片段"], ["interpretation", "含义待核"], ["locator_index", "0"]]));
assert.equal(posts[0].url, "/api/cases/example/interpretations");
assert.equal(posts[0].body.locator_index, 0);
find(screen, n => n.kind === "area" && n.name === "interpretation").value = "用户修改后的含义";
await find(screen, n => n.kind === "button" && n.title === "确认当前含义").click();
assert.equal(posts[1].body.interpretation, "用户修改后的含义");
assert.equal(posts[1].body.expected_revision, 0);
assert.equal(posts[1].body.state, "confirmed");
assert.equal(refreshed, 2);
const links = ui.renderFactReferences({fact_refs: ["F01"]}, {docket: state.case.docket});
await find(links, n => n.kind === "button").click();
assert.equal(viewed, 2);
await ui.showFactReview("MISSING");
assert.match(notice, /无法查看/);
state.config = {groups: {general: ["basis"]}, topics: {basis: {title: "基础事实"}}};
state.case.docket.kind = "general";
state.case.docket.evidence[0].topics = ["basis"];
ui.showConfirmation({id: "asset1", filename: "example.png", evidence_code: "E01", version: 1});
await find(screen, n => n.kind === "form").submit(new Map([
  ["topic", "basis"], ["name", "示例材料"], ["text", "原文片段"], ["side", "p"],
  ["submission_state", "private"], ["text_review", "confirmed"], ["status", "pending"]
]));
assert.equal(posts[2].url, "/api/cases/example/materials/asset1/confirm");
assert.equal(posts[2].body.submission_state, "private");
assert.equal(posts[2].body.text_review, "confirmed");
assert.equal(posts[2].body.status, "pending");
assert.deepEqual(posts[2].body.locators, [{page: 2}]);
console.log("Frontend module behavior passed: media range, draft submission, review revision and original-source link.");
