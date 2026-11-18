# NAS最后三项业务流程 Implementation Plan

**Goal:** 完成30/45/65原业务流程范围接续及隔离验收，保留所有原提交。
**Architecture:** 复用SourceOccurrence、DocumentUpload、原审批/计量服务；准入范围版本写入已有basic JSON的服务器保留键，无schema变更；每次读写重新验证路径/哈希、项目、合同、角色和撤权状态。资料复核与公司正式审批分开，未配置授权链不生成批准。
**Tech Stack:** Django、SQLite隔离副本、原NAS Office服务、Playwright/Chrome、SSH。

1. 建立已审核资料读取及工单接续适配；原file上传旁路继续关闭，保留分组、计量原行及独立审核，禁止预览会话撤权重放。
   Files: workbench/scoped_work.py, business_views.py, settlement/import_work.py, business/work_new.html；tests/workbench/test_final_scoped_flows.py。
2. 建立准入服务器范围元数据：创建人唯一写入，指定独立资料复核人须有原岗位权限及全部附件copy；新主体绑定项目，已有主体须完整授权；审核补正、保存、重新提交均审计。正式审批仍调用lifecycle.submit_admission，不预设公司审批链。
   Files: workbench/admission_scope.py, supplier_mgmt_views.py, supplier_mgmt模板, suppliers/lifecycle.py；同上测试。
3. 恢复intake_pending原队列；在原候选、价格、业务及供应商查询/写入服务前过滤，来源未知拒绝，批量越权整批拒绝。
   Files: workbench/pending_scope.py, intake_views.py, business_views.py, document_middleware.py, suppliers/master_data.py, todo.py；同上测试。
4. 外部AI仅合成脱敏测试文本，不使用真实合同，不修改线上数据库；只读核查37/48的真实证据，准备72人工Access会话验收步骤、74发布/回滚材料。
5. 独立NAS候选及全量自动化；三角色真实浏览器提交/重读/补正/撤权/跨项目拒绝与审计；写入仅隔离副本。更新74项与明确PASS/FAIL/SKIP/XFAIL、保留外部条件UNVERIFIED。不得替换在线服务。

每项先写角色/撤权/跨项目与成功写入测试，专项通过后提交，最后统一镜像全量与端到端。无需分步用户确认。
