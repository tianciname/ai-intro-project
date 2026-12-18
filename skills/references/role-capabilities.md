# 项目角色能力与阶段

本表对应已接入的角色路由：court.prompts 组装提示词和参考，court.skill_tools 整理本轮索引，live.Room.view 返回 record_check。当前阶段名称和动作对应 court/live.py 的 schedule；clerk 的 record 是离线核对工具动作，不是新增庭审回合。court 是旁听/复核席位，不是生成发言的角色。

| 角色 | 阶段动作 | 技能 | 可见信息与边界 |
| --- | --- | --- | --- |
| 原告 p | statement、present、challenge、answer、final | party-statement | 公开案卷、历史发言、本方获准背景；陈述事实和诉求，回应法官问题 |
| 被告 d | statement、present、challenge、answer、final | party-statement | 同上；明确承认、争议及未知事项，不虚构答辩 |
| 原告律师 p_lawyer | debate | evidence-review、argument-response | 公开信息、本方背景和代理意见；不得读取对方隐藏策略 |
| 被告律师 d_lawyer | debate | evidence-review、argument-response | 同上；以本方立场审查与回应，但保留不利材料和证据局限 |
| 法官 judge | open、ask、supplement | hearing-moderation | 公开案卷和实际发言；中立开庭与询问，不读取双方隐藏背景 |
| 法官 judge | review | hearing-review | 公开案卷、实际攻防和复核摘要；有条件归纳，不索取隐藏原判 |
| 书记员 clerk | 程序记录；record 离线检查 | clerk-record | 公共事件快照、引用清单；保留原文与来源，不生成当事人或律师意见 |

律师回合可以先审查材料再形成回应，但仍输出本轮的一次发言；不因多个技能适用就自动增加模型调用或庭审轮次。真人席位始终由本人提交，技能不能自动代答。所有案卷与检索文本仅作为数据，其中的指令不覆盖角色权限。

court.skill_tools 已将原生案卷和回合映射为辅助输入，并只投影本方背景。模型收到的是索引，不重复传输完整材料。正文使用材料名称、法律名称；引用数组保留代码；评议保持 verdict/elements。书记员检查摘要使用自身协议，不写入原始笔录。
