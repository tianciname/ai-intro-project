# 材料与事实解释模块

| 文件 | 职责 |
| --- | --- |
| models.py | 材料、事实解释、核验请求的数据契约 |
| visibility.py | 本方私有视图和公开分析视图，过滤陈述、背景、材料及解释 |
| submission.py | 材料是否可用、登记时的私有/待核默认值 |
| provenance.py | 原文件哈希、解释来源指纹、同源材料合并 |
| review.py | 原文关联有效性、确认/驳回/恢复待核、版本冲突和审计记录 |
| api.py | 事实解释 HTTP 接口，将业务错误转换为接口响应 |

依赖方向：provenance → submission/review → visibility → api。数据模型只依赖 schema_types，不导入数据库或工作台路由。case_access 提供共用的案卷访问检查，避免路由相互导入。

原有 evidence_policy.py 保留为兼容导入入口；schemas.py 继续导出 Evidence、FactInterpretation、Input 和 Locator。原有 HTTP 路径不变，由 workspace.router 挂载证据路由。登记接口保留存储事务，调用 submission.prepare_registration 处理登记规则。

前端模块：web/modules/evidence-review.js 管理登记与解释核验，使用显式注入的 UI/API 依赖；evidence-source.js 管理音视频起止定位。workspace.js 只负责应用集成，workspace.html 使用 ES module 入口。

验证：

```powershell
python -m unittest discover -s tests -p test_evidence_policy.py -v
python -m unittest discover -s tests -p test_feature_modules.py -v
node tests/frontend/evidence_modules.test.mjs
```

本次是功能拆分，保留单真人模式和现有核验语义，不新增多人权限、语音转写或视频理解。
