---
name: hearing-moderation
description: 在听讼模拟法庭的开庭和法庭询问阶段，协助模拟法官宣布审理范围、定位实际分歧，并向双方提出中立且可核实的问题。
---

# 开庭与法庭询问

适用于 judge 的 open 和 ask 回合；review 阶段使用已有 hearing-review。

## 执行流程

开始前读取 [参考标准](references/standard.md)，确认角色、阶段、可见范围和输出协议。项目角色分工见 [角色能力表](../references/role-capabilities.md)。

1. 确认当前是开庭还是询问，读取参考标准中的中立要求。
2. 用辅助脚本整理每个争点的公开材料和双方实际发言。
3. 开庭时说明审理范围和最需核对的事实，不提前归纳胜负；询问时选择实际分歧或材料缺口。
4. 提出双方均可具体回答的问题，明确需要澄清的事实或材料，不在问题中预设未经证明的事实。
5. 按现行输出协议输出。提问完成后等待双方按既定顺序回应，不自行替当事人作答或更改排期。

## 工具与素材

[辅助脚本](scripts/prepare.py)：按争点归集双方公开发言和材料，标出最近一次律师发言供人工或模型进一步分析；不会自动认定双方矛盾。 若无法运行，可按参考标准人工核对，但必须说明未执行工具。

在项目根目录运行：

```powershell
python skills/hearing-moderation/scripts/prepare.py skills/hearing-moderation/assets/example-input.json
```

- [样例输入](assets/example-input.json) 是虚构数据，只用于理解格式和验证工具，不是实际案件证据。
- [样例整理结果](assets/example-prepared.json) 用于对照工具的确定性结果，不是模型生成的庭审发言。

本技能已通过角色参考和 court.skill_tools 接入。辅助整理不等于已经发言、登记材料或推进庭审。

开庭阶段的额外样例见 [example-open.json](assets/example-open.json)。
