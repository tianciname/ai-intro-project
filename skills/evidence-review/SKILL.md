---
name: evidence-review
description: 在听讼模拟法庭的律师质证回合，围绕指定争点审查证据与主张的对应关系、矛盾和证明缺口，生成带材料引用的质证发言。
---

# 证据审查

供双方律师审查证据与主张的对应关系，指出矛盾、局限和待核问题。

## 执行流程

开始前阅读 [参考标准](references/standard.md)，确认输入、判断边界和最终输出协议。缺少角色或允许争点时要求调用方补齐，不编造案卷内容。

1. 明确当前角色和本轮争点，读取参考标准中的审查方法。
2. 用辅助脚本按争点整理证据及其对应发言，核对缺少材料的争点。
3. 对照原始输入检查支持与反向材料，区分材料记载、当事人解释和推断。
4. 形成有引用依据的质证意见，提出具体的澄清问题。
5. 按参考标准的输出约定核对现行字段及引用。

## 辅助工具

[scripts/prepare.py](scripts/prepare.py)：按争点建立证据与发言索引；没有关联材料不等于已经证明相反事实。仅使用 Python 标准库，不调用模型、不发送网络请求、不修改案卷。若无法运行脚本，可按参考标准直接整理已有输入，并说明未执行工具。

在项目根目录运行脱敏样例：

```powershell
python skills/evidence-review/scripts/prepare.py skills/evidence-review/assets/example-input.json
```

将最后一个参数换成本轮调用方准备的 JSON 文件即可处理实际输入。工具输出是中间数据，最终发言仍按参考标准中的现行输出协议生成。

## 参考素材

- [样例输入](assets/example-input.json)：虚构设备交付案卷，只用于理解结构和测试，不得作为真实庭审证据。
- [样例整理结果](assets/example-prepared.json)：上述工具的确定性输出，用于对照工具是否正常工作。

本目录的流程标准已适配现行协议；运行时通过 court.prompts 和 court.skill_tools 按角色、阶段加载参考和执行辅助整理。

## 角色与阶段

仅用于 p_lawyer/d_lawyer 的 debate 回合。完整分工与信息可见范围见 [角色能力表](../references/role-capabilities.md)。真人席位不得自动代答。
