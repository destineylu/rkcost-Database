# Windows 与 NAS 功能等价验收最后阶段

业务实现提交 `a40a696`，历史详情空值修复及候选锁定提交 `01aace5`。保留前次提交和已通过项目的结论。此次新增通过的四项为14、30、45、65。

74 项逐项结论见 [CSV](features.csv) 或 [JSON](features.json)。本轮只复查原未验证项。已通过项目沿用[上一轮报告与证据](../audit-final-20261117/Windows与NAS功能等价审计报告.md)。

| 结论 | 项数 |
|---|---:|
| PASS | 62 |
| PLATFORM_REPLACEMENT | 2 |
| UNVERIFIED | 4 |
| IMPROVED | 4 |
| INTENTIONALLY_DISABLED | 2 |
| REGRESSION | 0 |

| 编号 | 结果 | 验收范围 | 证据 |
|---|---|---|---|
| 14 | PASS | 部署中的外部模型通过合成文本普通 JSON 与流式调用，返回30及预期来源标记。流式收到21次更新。 | [证据](evidence/external-ai.json) |
| 30 | PASS | 员工用指定项目已审核 Excel，预览原工程量、保存、重开、提交。另一授权角色独立核量，当前附件撤权和跨项目均拒绝，审计链核对通过。 | [证据](evidence/browser-final-r3/30-work-reviewed.png) |
| 37 | UNVERIFIED | 唯一非模拟框架版本有主证据，但无供应商台账、批准规则、可结算单价、工单或草稿。业务方需提供同一版本的签署协议及补充件、已核实台账、独立规则和发布记录、工程量原件、复核批准及归档件。 | [证据](evidence/business-prerequisites.json) |
| 45 | PASS | 浏览器完成新主体保存重开、独立补正、补正后重提与资料复核。填完原准入字段后实际尝试入库提交，现库缺正式授权链时正确拒绝。隔离测试仅配置虚拟岗位，验证合法申请进入审批中，正式层级另列48。 | [证据](evidence/browser-final-r3/45-formal-chain-required.png) |
| 48 | UNVERIFIED | 正式库候选六类事项审批步骤均为0，审批记录为0。需业务方提供生效的附件6或等效授权文件、事项与步骤顺序、岗位组及代理/回避规则。 | [证据](evidence/business-prerequisites.json) |
| 65 | PASS | 原待处理模板恢复。按既有岗位与资料范围呈现价格复核、主数据候选、历史合同归集、合同金额核查、供应商准入和相关待办。浏览器验证候选处置保存重开、跨项目整批拒绝、撤权后消失。 | [证据](evidence/browser-final-r3/65-scoped-queue.png) |
| 72 | UNVERIFIED | 已准备白名单内的授权用户流程。需要真实 Access 会话和工作台账号做业务访问。 | [证据](Cloudflare-Access验收.md) |
| 74 | UNVERIFIED | 候选固定镜像与发布预检通过。在线切换与在线回滚待明确授权。 | [证据](evidence/release-receipt.json) |

| 测试 | PASS | FAIL | SKIP | XFAIL |
|---|---:|---:|---:|---:|
| NAS 业务全量 | 1039 | 0 | 2 | 0 |
| NAS 导入、OCR 适配与解析器 | 83 | 0 | 1 | 0 |
| Windows 最新专项 | 10 | 0 | 0 | 0 |
| 最终候选 Chrome | 46 | 0 | 0 | 0 |
| 隔离数据库审计核对 | 9 | 0 | 0 | 0 |

NAS 全量合计 1125 项，1122 PASS、0 FAIL、3 SKIP、0 XFAIL。Linux SKIP 为 Windows 专用测试。导入与 OCR 适配的首次运行有三处测试夹具依赖宿主路径，提交 f02ee29 仅修正测试，在同一候选镜像复跑通过。Chrome 验收只向隔离副本提交，准入测试使用独立角色，独立核量与提交账号不同。正式入库提交的无配置保护由浏览器验收，有明确测试授权链时的待审状态由自动化验收。首次浏览器发现没有提取依据的历史合同详情报错，已修复并在最终镜像重跑。

[NAS 业务全量日志](evidence/nas-full-tests.log) · [导入、OCR 适配、解析器日志](evidence/nas-parser-ingestion-ocr.log) · [Windows 专项日志](evidence/windows-targeted.log) · [Chrome 断言](evidence/browser-final-r3/browser-results.json) · [数据库审计核对](evidence/browser-audit.json)

## 风险与业务方确认

- 实际维修操作要求同一项目附件，并需工单提交人与核量人各自具备合同、资料及对应操作权限。已审核附件使用原资料身份，原计量精度、价格适用期与独立核量校验仍执行。
- 新主体以项目和已审核附件确定范围，创建人编辑，具备既有供应商管理岗位并获文件授权的指定人员做资料复核。修改已复核字段会使复核失效。公司审批岗位和审批顺序以现有政策为准，配置需求见48。资料复核人的选择规则为具备岗位权限并已获本申请附件授权。此规则属于范围实施设计，业务方可在审批链配置前一并核对。
- 真实非模拟框架结算需业务方提供编号37列出的证据包。公网由已有 Access 白名单用户现场验收，操作步骤见72。

## 发布范围与回滚

候选镜像为 `sha256:bb09eb047522f9d3b043ec3095a8c6a588306583c15170be0e87d4cc1ed16131`。候选标签为 `rongke-business:parity-last-20261118-r3`。旧在线 Web 为 `sha256:86e284932b435681bc907fd1cc215cc9ada53aadbb4e0f374c3ba69a396a4a27`。

发布计划只替换 Web 服务。无 schema 迁移。准入范围元数据保存于现有申请记录，旧版回滚后由原数据库保留。正常回滚用收据中的旧镜像与 Compose，保留最新业务数据库。数据库事故恢复另行授权，优先将一致性备份恢复到独立位置验证后切换。

一致性备份及 SHA-256 见 [发布收据](evidence/release-receipt.json)。[预检日志](evidence/release-preflight.log) 与 [隔离数据库及容器恢复演练](evidence/recovery.json) 同包交付。

NAS 入口脚本为 `/volume1/docker/rongke-workbench/functional-parity-last-20261118-r3/source/scripts/deployment/parity_last_release.py`。预检使用 `preflight`。在线切换需明确授权后执行 `deploy --authorized --accept-listed-limitations`。在线回滚使用 `rollback --authorized`。本轮执行范围为只读预检及隔离演练，编号74仍为 UNVERIFIED。
