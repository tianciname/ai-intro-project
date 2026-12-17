# 角色技能编写说明与参考来源

本目录的 `court-procedure`、`court-judge`、`court-lawyer` 均按本项目模拟庭审流程与输出协议重写，不直接复制外部技能原文。

参考来源（2026-12-16 检索）：

- `theneoai/awesome-skills` 的 `judge` 技能（MIT）：司法中立、程序框架、裁判须说明理由和常见反模式。仅借鉴结构，不采用其美国刑事程序与陪审团内容。
- `sboghossian/mini-claude-for-legal` 的 `justinian-moot-court-rehearsal/SKILL.md`（MIT）：法庭发问类型、先答结论后解释、无法核实时不编造引用、反驳应针对对方最强点。
- `THUYRan/Legal-Skills-Chinese`（CC BY-NC-ND 4.0）：争议焦点分层（核心/次级/背景）、证据三性审查、要件审查与裁判文书结构思路。仅参考方法框架，未复制或改写其原文；若项目后续商用，应自行重写或替换受该许可限制的内容。
- 广州市律师协会《律师代理民事诉讼出庭指引》：证据清单、举证说明、三性质证、不扭曲原意、最后陈述简洁等出庭规范。
- AgentCourt（arXiv:2408.08089）：法官首轮归纳争点、律师与法官角色分离的模拟法庭实践；仅作结构参考。

外部技能均为通用法律/模拟法庭材料，不能替代本项目 `court-procedure` 与 `data/roles.json` 中的程序约束；真正生效的顺序与动作仍由代码状态机校验。