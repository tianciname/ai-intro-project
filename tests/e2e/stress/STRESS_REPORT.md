# 极限复杂案例与多轮庭审压力测试报告

> 测试目录：`tests/e2e/stress/`。本目录用于验证「不设轮数上限、由法官按争点决定是否继续」的庭审引擎在真实复杂案卷上的稳定性、轮换质量与持久化承载能力。
> 状态图例：`[x]` 已执行并通过；`[!]` 已执行但被外部条件阻塞，不计为通过；`[ ]` 待执行。

## 一、案例来源与构造

- [x] 案例原型：最高人民法院公报案例「黄明与陈琪玲、陈泽峰、福建省丰泉环保集团有限公司民间借贷纠纷案」，案号（2019）最高法民终218号，来源：<http://gongbao.court.gov.cn/Details/06f1d4f912cdfd7d53d0d42c0dbc5c.html?sw=%E4%B8%B0%E6%B3%89%E7%8E%AF%E4%BF%9D>。
- [x] 改编为虚构案例「三千五百万借贷、十九笔付息与债权抵销案」，写入 `data/practice_cases.json`（key：`stress-35m-offset`，label：`极限压力案例`），并作为登录后的第 5 套体验案例。
- [x] 案卷满配置 40 份证据（体验库 39 份 + 完成首场后解锁的补充证据 E40，上限为 40 份），5 个争点 `agreement / delivery / term / repaid / interest` 初始均处于 `conflict`。
- [x] 证据覆盖借据与展期、关联账户流水、19 笔付息回单、聊天截图、录音证言、审计意见、4000 万和解方案、4100 万受让债权抵销、生效判决与执行参与分配等层次，含页码、时间码与 `pending/checked/disputed` 混合状态。
- [x] 离线基线校验：5 个争点全部为 `conflict`，支持/反对证据数约 6/7、10/4、5/4、7/10、11/6，共 28 个离线事件。

## 二、真实模型试跑

- [x] 第 1 次真实 DeepSeek 试跑（修复前）：只到第 3 轮即被 `close_repeated_focus` 收束——法官模型连续三次选择同一焦点 `agreement`；评议回合因长思考与裁决 JSON 共用 8192 输出预算而截断，返回 502。复现脚本确认 `max_tokens=16384` 可正常返回 verdict。
- [x] 修复 1：`court/provider.py` 将 DeepSeek `max_tokens` 提高至 16384，HTTP 402 映射为「模型账户余额或配额不足，请充值或更换模型」。
- [x] 修复 2：`court/moderation.py` 统计各争点此前担任重点的次数，在提示词与规则层优先转向主持次数更少的未决争点，避免连续重复；同时修复「已完成辩论轮次」只统计 `events[-8:]` 近期窗口的问题（改为传入全量轮数 `rounds_done`）。
- [x] 第 2 次真实 DeepSeek 试跑（修复后）：成功轮换焦点，依次 `delivery → agreement → term → repaid`，完整完成第 5 轮；准备第 6 轮时 DeepSeek 返回 HTTP 402。
- [!] 真实模型完成全程：受当前 DeepSeek 账户余额/配额不足（HTTP 402）阻塞，第 6 轮起无法继续；最小连接测试同样返回 402，确认非代码问题。案卷已保留在测试账号下，充值后可直接续跑/重跑。

## 三、桩模型引擎极限验证

为把「引擎自身」与「模型余额」解耦，使用 `mock_model.py`（本地 OpenAI 兼容桩模型，支持焦点轮换、每轮引用新证据、阶段小结、法官主持与 verdict JSON）驱动真实庭审引擎：

| 运行 | 目标/实际轮数 | 步数 | 事件数 | 耗时 | 结果 |
| --- | --- | --- | --- | --- | --- |
| 修复前超量桩测 | 47 轮 | 110 | 160 | 233.4 s | 正常生成最终结果；暴露轮次统计窗口 bug |
| 修复后复验 | 30 轮（恰在目标处进入评议） | 76 | 109 | 148.1 s | 正常生成最终判决 |

- [x] 修复前 47 轮运行证明引擎在超长庭审下不崩溃；随后修复 `rounds_done` 统计，并用 30 轮复验。
- [x] 30 轮复验事件构成：法官 35 条、原告律师 30 条、被告律师 30 条、当事人各 5 条、书记员 2 条、证人/专家各 1 条；含 30 次法官主持、30 轮双方辩论、最后陈述、归纳评议与宣判。
- [x] 30 轮复验最终响应：生成 `partially_supported` 判决（含诉请、构成要件、理由与证据/法条引用）；最终响应 JSON 约 649 KB，完整进度文件约 1.05 MB，无失败步骤。
- [x] 单测：`tests.test_moderation`、`tests.test_provider_chat` 共 16 项通过，覆盖焦点轮换、全量轮数统计、DeepSeek 输出预算与 402 提示。

## 四、回归验证

- [x] `python -m unittest discover -s tests`：145 项通过（146.2 s）。
- [x] `python tests\e2e\run_e2e.py`：46 通过 / 8 跳过 / 0 失败；8 项跳过为 `--live-model` 专属链路，当前受 DeepSeek 402 阻塞，由 `tests/test_workspace.py` 隔离桩覆盖。
- [!] `python tests\e2e\run_e2e.py --live-model`：未通过（外部 402 余额不足），充值后需补跑。
- [x] `python -m court.prompts`：20 回合配置校验通过；`python selftest.py`：MCP 自检 PASS；全部 `web/*.js` 通过 `node --check`。

## 五、复现方式

1. 真实/默认服务（以 8770 为例，需可用模型与数据库环境变量）：`python tests\e2e\stress\run_stress.py`，可用 `STRESS_BASE`、`STRESS_EMAIL`、`STRESS_PASSWORD`、`STRESS_SUFFIX`、`STRESS_TITLE` 覆盖连接信息与输出文件名。
2. 桩模型引擎复现：
   - 终端 A：`$env:MOCK_PORT=8788; $env:MOCK_TARGET_ROUNDS=30; python tests\e2e\stress\mock_model.py`
   - 终端 B：`$env:COURT_BASE_URL='http://127.0.0.1:8788'; $env:COURT_MODEL='mock-stress'; $env:COURT_API_KEY=''; python run.py --port 8771`
   - 终端 C：`$env:STRESS_BASE='http://127.0.0.1:8771'; $env:STRESS_SUFFIX='_mock30'; python tests\e2e\stress\run_stress.py`
3. 运行 `run_stress.py` 会清理本机 Redis 的 `court:rate:*` 限流键并删除同名旧测试案卷，请只在本地测试环境使用。