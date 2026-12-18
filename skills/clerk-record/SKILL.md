---
name: clerk-record
description: 在听讼模拟法庭中检查完整事件笔录的序号、角色、引用和回应关系，生成确定性的索引与检查摘要，保留原始发言及来源。
---

# 书记员笔录检查

适用于 clerk 的记录核对工作。实际登记继续由现有 live.py 和 hearing.py 的程序处理；此技能不让语言模型改写笔录。

## 执行流程

开始前读取 [参考标准](references/standard.md)，确认角色、阶段、可见范围和输出协议。项目角色分工见 [角色能力表](../references/role-capabilities.md)。

1. 取得完整的公开事件快照、证据编号、允许争点和法条代码，先确认不是截取的后半段。
2. 用辅助脚本检查事件序号、角色、引用及 reply 关系，失败时报告问题并等待调用方修正。
3. 核对角色、来源标注和原文是否保留；检查摘要不能替代原始笔录。
4. 按角色和争点形成索引供复核使用。不润色原话、不补写未发生的事件、不将主张转为事实。
5. 区分“检查通过”和“已经归档”。未由原系统成功登记或导出时，不声称已登记、持久化或归档。

## 工具与素材

[辅助脚本](scripts/prepare.py)：检查完整笔录的连续序号、证据和法条引用、前向回应关系，输出数量与索引；不写入原始笔录。 若无法运行，可按参考标准人工核对，但必须说明未执行工具。

在项目根目录运行：

```powershell
python skills/clerk-record/scripts/prepare.py skills/clerk-record/assets/example-input.json
```

- [样例输入](assets/example-input.json) 是虚构数据，只用于理解格式和验证工具，不是实际案件证据。
- [样例整理结果](assets/example-prepared.json) 用于对照工具的确定性结果，不是模型生成的庭审发言。

本技能已通过角色参考和 court.skill_tools 接入。辅助整理不等于已经发言、登记材料或推进庭审。
