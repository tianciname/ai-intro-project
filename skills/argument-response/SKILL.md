---
name: argument-response
description: 在听讼模拟法庭的律师辩论回合，针对对方已经发表的具体论点，结合获准查看的案卷与检索材料生成有依据的回应、让步或追问。
---

# 论点回应

供双方律师承接对方实际发表的观点，提出有依据的回应、让步或追问。

## 执行流程

开始前阅读 [参考标准](references/standard.md)，确认输入、判断边界和最终输出协议。缺少角色或允许争点时要求调用方补齐，不编造案卷内容。

1. 确认当前角色，读取参考标准中的回应方法。
2. 用辅助脚本列出对方发言候选；最近发言只是候选，不代表最有价值的回应对象。
3. 结合本轮任务选择需要回应的具体观点，保留其原意和真实序号。
4. 对照本方可用材料作出回应，证据不足时说明局限，观点成立时作出让步。
5. 按参考标准输出现行字段，核对 reply 和材料引用。

## 辅助工具

[scripts/prepare.py](scripts/prepare.py)：筛选对方已发表的发言，按序号倒序展示，保留原文；不自动判断哪条观点正确。仅使用 Python 标准库，不调用模型、不发送网络请求、不修改案卷。若无法运行脚本，可按参考标准直接整理已有输入，并说明未执行工具。

在项目根目录运行脱敏样例：

```powershell
python skills/argument-response/scripts/prepare.py skills/argument-response/assets/example-input.json
```

将最后一个参数换成本轮调用方准备的 JSON 文件即可处理实际输入。工具输出是中间数据，最终发言仍按参考标准中的现行输出协议生成。

## 参考素材

- [样例输入](assets/example-input.json)：虚构设备交付案卷，只用于理解结构和测试，不得作为真实庭审证据。
- [样例整理结果](assets/example-prepared.json)：上述工具的确定性输出，用于对照工具是否正常工作。

本目录的流程标准已适配现行协议；运行时通过 court.prompts 和 court.skill_tools 按角色、阶段加载参考和执行辅助整理。

## 角色与阶段

仅用于 p_lawyer/d_lawyer 的 debate 回合。完整分工与信息可见范围见 [角色能力表](../references/role-capabilities.md)。真人席位不得自动代答。
