# 资料权限升级实施计划

**Goal:** 在现有工作台内实现默认拒绝、按角色和范围管理的资料权限、受控预览和上传审核。

**Architecture:** 保留 SourceGrant、Django 业务权限与 AuditEvent。新增 DocumentAccessRule，按人员/用户组以及项目/目录/文件匹配八项动作，拒绝优先；角色只提供动作模板，不隐含全库范围。SourceGrant 兼容读取但不隐含原件下载。新增 DocumentUpload 暂存与审核记录，独立存储、不覆盖原件、不触发价格或金额确认。

**Tech Stack:** Django 5.2 / SQLite / Django templates / Pillow / pypdfium2 / openpyxl。

## 已确认缺口
- SourceGrant 只有 can_review 和 revoked_at，无下载/复制/AI/导出动作。
- source_preview_views.download 只检查 READ_PERMS，缺乏文件范围和下载授权。
- machine_catalog_views 返回 inline 原始 PDF，无法实现保密预览。
- unified_queryset 的原生 Excel 查询没有用户参数，AI 与价格查询可能跨项目。
- 旧 intake upload 直接解析及创建业务候选，没有独立上传范围和审核隔离。
- 本机打开会给用户原件能力，必须按下载授权控制。
- AI SQL、供应商聚合和历史会话需要防止绕过范围及撤销。

## 执行顺序与验收
1. 独立 worktree 开发；记录正式 DB SHA256、RK 授权摘要；复制现有 8899 数据库到工作树，不对正式库执行 Django 命令。
2. core/models.py 新增范围规则与上传模型，新增 schema migration；无自动用户授权或角色改动。
3. workbench/document_access.py 实现动作、模板、规则、即时校验、审计与源文件身份匹配；测试拒绝优先、目录边界、角色撤销、停用。
4. document_views.py 与模板实现人员管理、批量规则、有效权限、资料库入口、预览、下载和待审核上传；复用现有系统用户页面、资料检索和上传路由。
5. 服务端图像预览与动态水印；PDF/图片无文字层；Office 文本安全渲染为图片（可复制普通预览单独授权）；不支持格式失败关闭，不返回原件。
6. 统一 HTTP 入口拦截旧原件、导出和 AI 绕过路径；价格 UNION 按当前用户过滤，后台 AI 显式传用户；无法证明安全的旧聚合接口拒绝受限账号。
7. 仅运行新增权限安全测试与合同/供应商/报价的针对性回归，不运行全量测试和 OCR。
8. 独立预览 settings 指向复制数据库和私有可写 runtime，8899 运行并以合成账号验收；RK 保持不变。
9. 输出使用说明、测试证据、已知限制和正式部署/回滚步骤。正式迁移和授权均等待明确批准。
