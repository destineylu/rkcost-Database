# 写字楼造价资料与结算系统

> 2026-10-28 界面重构：统一为“融科工程造价工作台”，侧栏按 核心业务（智能造价参考 / 造价指标库 / 工程报价 / 框架协议结算 / 供应商看板）、数据与审核、系统 三组组织，新增框架协议资料台账。说明见 [docs/ui-redesign/README.md](docs/ui-redesign/README.md)。以下为早期阶段记录。

STEP 3及紧凑人工核对界面已由用户验收。STEP 3.5逐条审核暂缓，当前交付文件/工作表批量人工核对：506租区F2219通风空调清单26条，一页展示、共享背景一次核对、正常项预览后独立保存、异常保留原详细页。按分口径16条正常、10条异常，默认精确口径7条正常；口径需RK本人明确。真实库没有新增人工确认。冻结345条不扩展，当前已确认1、待复核1、排除0、已准备42、尚未准备301；人工处理2/345，质量报告IN_PROGRESS。不进入STEP 4。

- [文件级核对操作与验证](docs/file-human-review/README.md)
- [打开506通风空调整表审核](http://127.0.0.1:8765/human-review-files/F2219/)

- [本批人工核对操作与边界](docs/price-review-step-3-5/README.md)
- [打开本批人工核对](http://127.0.0.1:8765/human-review-batch/)
- [实时数据质量报告](http://127.0.0.1:8765/human-review-batch/report/)

- [本轮人工核对UI验收](docs/human-review-ui/README.md)
- [打开紧凑人工核对页](http://127.0.0.1:8765/price-candidates/F2218-BOQ-r9/human-review/#review-fields)

- [本轮STEP 3实际查询与验收](docs/real-history-step-3/README.md)
- [打开第一次真实查询](http://127.0.0.1:8765/historical-cases/?q=A%E5%BA%A7+%E8%A3%85%E4%BF%AE%E6%81%A2%E5%A4%8D+%E5%A4%A9%E6%A3%9A)

- [本轮STEP 2验收与操作](docs/real-price-step-2/README.md)
- [第一条闭环历史说明](docs/real-price-loop-1/README.md)
- [打开装饰已保存记录](http://127.0.0.1:8765/price-candidates/F2218-BOQ-r9/human-review/)
- [打开空调待核任务](http://127.0.0.1:8765/price-candidates/F2146-BOQ-r12/human-review/)

- [真实资料工作台](http://127.0.0.1:8765/)：RK账号，27份可读试点资料；可逐条准备并核对冻结的345条候选。扫描缺逐字段证据不能确认价格，可记录待核或有理由排除。登录信息在本机 `runtime/registry/login-RK.json`。
- [价格候选核对](http://127.0.0.1:8765/price-candidates/)：345条未批准候选，660原生字段定位；35词元差异、7未知价保持可见。
- [隔离合成演示](http://127.0.0.1:8767/)：21份合成资料，5条价格候选；[更正历史](http://127.0.0.1:8767/price-candidates/DEMOPR01-BOQ-r8/history/)、[140段大包依据选择](http://127.0.0.1:8767/contracts/08642a4c-050c-4711-8f6c-0e4669768796/review/)。账号见 `runtime/workbench-demo/access.json`，更正不会改变真实资料；[合同权威复核](http://127.0.0.1:8767/contracts/)已接入候选、身份与适用性确认。
- [候选更正操作与边界](docs/pricing-revisions/README.md)：13字段可留待核草稿，缺证只能记录问题；保存不代表价格批准。
- [合同权威操作与验收](docs/authority-workbench/README.md)
- [启动及操作说明](docs/workbench/README.md)
- [实施进度](docs/implementation/progress.md)
- [核心走查与真实缺口](docs/core-flow/README.md)
- [依据选择操作与验证](docs/evidence-picker/README.md)
- [本批验收](docs/implementation/2026-10-05-step-10-closure-acceptance.md)
- [单价复核操作](docs/price-workflow/README.md)：同一合同→独立两审→第三批准→原件追溯；[已发布合成单价](http://127.0.0.1:8767/price-review/76cbdae0-1815-439f-be7a-e4ca353e108e/)。
- [原下一批计划（暂缓）](docs/implementation/2026-10-05-step-12-13-plan.md)：本条真人验收后再决定。

从项目目录运行 `& scripts/workbench/start.ps1 -Mode registry`。一个Django应用和本地文件即可试用；只绑定本机，不是正式共享部署。原始业务资料保持只读。
