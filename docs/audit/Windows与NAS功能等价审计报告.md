# Windows 与 NAS 功能等价审计报告（候选续验版）

后续验收见[最后阶段报告及74项对照表](../audit-last-stage/Windows与NAS功能等价验收报告.md)。本页保留前一候选记录。

日期：2026-11-17（工作站时区）；NAS记录跨至2026-11-18 UTC。独立分支 `codex/windows-nas-functional-parity`，保留 `f45b79a`、`41d1e60`，未修改Windows主分支。

**此前剩余5项确定性业务回退均已修复。74项清单当前为58 PASS、4 IMPROVED、0 REGRESSION、8 UNVERIFIED、2 PLATFORM_REPLACEMENT、2 INTENTIONALLY_DISABLED。** 12项旧UNVERIFIED中4项转PASS，8项保留有证据的限制。0 REGRESSION仅指已确证回退清单，不代表8项未验证流程已等价通过。

**当前仍不是“全系统已完整验收”的结论。** 尤其普通范围账号的维修附件接续、准入与原待处理队列尚未完成全流程验收；本报告没有用权限拒绝、服务层测试或管理员页面代替这些结论。上线建议暂缓，先处理下列范围和认证验收边界。发布收据保持 `full_functional_parity_accepted=false`，本轮不请求或执行线上替换。

## 范围、依据与计数

原功能总数为既有74个业务行为，沿用上一报告口径；191个具名路由是调查索引，不按HTTP 200计通过。全部原有业务代码和已完成OCR、资料副本、Office预览、BGE、水印及文件权限保留；没有重新迁移或全库OCR。

[74项CSV](../audit-final-20261117/features.csv) · [逐项JSON](../audit-final-20261117/features.json) · [统计JSON](../audit-final-20261117/summary.json)。每行保留原始分类和上一报告结论。

| 分类 | 上一报告 | 最终候选 |
|---|---:|---:|
| PASS | 48 | 58 |
| IMPROVED | 4 | 4 |
| REGRESSION | 6 | 0 |
| UNVERIFIED | 12 | 8 |
| PLATFORM_REPLACEMENT | 2 | 2 |
| INTENTIONALLY_DISABLED | 2 | 2 |
| 合计 | 74 | 74 |

原审计17项已确证回退现全部在清单中得到修复：先前11项、`41d1e60`报价导入1项、本轮5项。额外修复了价格关系和造价指标的范围适配、协议资料台账范围投影、历史合同台账与正式协议分离，以及发布预检镜像标签解析。没有把这些子项再加到74项总数。

## 修复与提交

- `f044e2c`：恢复普通员工原业务首页、供应商原完整档案、合同履约编辑、评价入口、框架控制入口；增加合同/主体/来源范围证明、跨对象拒绝和事务审计。完整档案要求全部关联来源可证明；部分授权员工仍可编辑自己获授权的合同，不以提升账号或授予全库权限代替。
- 真实副本发现唯一非模拟历史供应商合同尚无正式协议版本，原范围适配误拒绝。修复以已确认历史合同记录和路径+SHA证明该台账授权；实际仅授权该供应商5份指定资料，原档案与履约页可用，未创建协议或改写金额。
- `41d1e60`：保留此前已审核Excel清单导入和引用撤权保护；本轮补充真实浏览器上传、独立审核、导入和导出验收。
- `2df79bf`：浏览器补测及最终发布入口；修复把Docker镜像标签当容器读取 `.Image` 的预检错误。新增2个回归测试；发布脚本明确绑定最终目录、镜像和收据，缺少显式在线授权不能切换。

没有关闭中间件、改变全局授权、给普通角色管理员身份或删除原Windows业务服务。普通员工操作权、合同与项目范围、文件动作权及原独立审核权分别检查；copy不等于review/download/ai/export。

## 七模块74项对照

“上一报告”是已交付版本的结论；当前PASS证据可来自当前代码和完整自动化，不表示每个历史对象均在浏览器写入。真实历史全流程另见37。

### 工作台

| 编号 / 功能 | 上一报告 → 当前 | 证据与边界 |
|---|---|---|
| 01 管理员首页与快捷入口 | PASS → **PASS** | `views.py; test_function_integration.py; browser/home.png`；真实页面和既有业务测试 |
| 02 普通业务员工首页 | REGRESSION → **PASS** | `scoped_home.py; business_scope.py; test_business_parity_scopes.py; browser/employee-home.png`；恢复原业务首页、快捷入口、原始历史计数、本人报价/报告及待办；当前文件与合同范围投影，撤权后重新检查。 |
| 03 管理员七模块导航 | PASS → **PASS** | `navigation.py; test_ui_redesign.py; browser/home.png`； |
| 04 普通账号帮助入口 | PASS → **PASS** | `navigation.py; test_document_library_parity.py:test_existing_help_is_reachable_from_scoped_navigation`；恢复使用指南链接 |
| 05 首页统计及模拟事项排除 | PASS → **PASS** | `home_data.py; test_formal_business.py:test_home_hides_flagged_simulation_and_orders_todos_by_role`；自动化；模拟记录不当作真实历史 |
| 06 业务角色与文件操作权分离 | PASS → **PASS** | `document_access.py; test_document_permissions.py; test_document_business_scope.py`； |
| 07 修改密码完整浏览器流程 | UNVERIFIED → **PASS** | `account_views.py; browser/password-after-relogin.png; browser/browser-results.json`；受限隔离账号通过真实改密表单、更换密码后登录、改回后再次登录；未修改正式用户密码。 |

### 查价与分析

| 编号 / 功能 | 上一报告 → 当前 | 证据与边界 |
|---|---|---|
| 08 真实历史价格检索 | PASS → **PASS** | `ingestion/unified_prices.py; test_native_integration.py; browser/prices.png`； |
| 09 价格条件筛选与分页 | PASS → **PASS** | `unified_price_views.py; test_native_integration.py; test_source_registry.py`； |
| 10 正式价、待核价与模拟价区分 | PASS → **PASS** | `analysis/services.py; test_formal_business.py; test_supplier_cockpit.py`；模拟发布与未审提取不计入正式核实口径 |
| 11 受限账号价格关系详情 | UNVERIFIED → **PASS** | `unified_price_views.py:relations; test_business_parity_scopes.py:test_price_relations_keep_fields_and_filter_unknown_related_source`；恢复原关系详情；每个关系的两端、文件来源和业务归属都单独过滤，不以预览页代替关系元数据；未知来源不披露。 |
| 12 分析报告保存和证据绑定 | PASS → **PASS** | `analysis/services.py; test_cost_analysis.py; test_cost_estimate.py`；隔离自动化；外部模型另列 |
| 13 分析报告导出 | PASS → **PASS** | `analysis_views.py; document_middleware.py:analysis_report; test_cost_estimate.py`；自动化；来源需独立导出授权 |
| 14 外部AI分析与问答 | UNVERIFIED → **UNVERIFIED** | `live-local-model.json; final-business.json; ai-key-location.json`；线上密钥配置存在，本地BGE实测1个512维有限向量；隔离候选没有继承外部AI密钥环境且无外网。未向云模型发送真实资料，不能据此判功能回退。 |
| 15 管理员造价指标与来源 | PASS → **PASS** | `analysis_views.py; test_cost_indicator_sources.py`；隔离计算/来源测试；不把候选变成正式指标 |
| 16 限定资料账号造价指标入口 | UNVERIFIED → **PASS** | `document_middleware.py; test_business_parity_scopes.py:test_analytics_requires_ai_and_returns_only_authorized_source_groups; browser/employee-cost-indicators.png`；恢复原造价指标入口；保留AI读取许可与copy边界，查询仅包含授权来源；未授权AI仍403。 |
| 17 原件追溯改用Web预览下载 | PLATFORM_REPLACEMENT → **PLATFORM_REPLACEMENT** | `source_preview_views.py; document_views.py; browser/preview-word.png`；水印预览和按权下载替代桌面文件访问；关系详情另列 |

### 工程报价

| 编号 / 功能 | 上一报告 → 当前 | 证据与边界 |
|---|---|---|
| 18 新建及持久化报价草稿 | PASS → **PASS** | `quotation_views.py; test_quote_acceptance_fixes.py; browser/quote-saved.png`；浏览器在副本提交并重新打开 |
| 19 手工子目和十进制计算 | PASS → **PASS** | `quotation/services.py; test_quote_acceptance_fixes.py; browser/quote-saved.png`；3.25×12.34=40.11；隔离报价，非正式价格 |
| 20 历史价格引用与冻结快照 | PASS → **PASS** | `quote_integration_views.py; test_native_integration.py; test_formal_business.py`；隔离自动化验证引用与审批限制 |
| 21 费用测算和参数 | PASS → **PASS** | `quote_integration_views.py:options; test_fee_acceptance.py; browser/quote-fees.png`；费率计算自动化和真实费用页控件 |
| 22 专业小计及汇总 | PASS → **PASS** | `quotation/services.py; test_quote_fee_estimate.py; browser/quote-saved.png`； |
| 23 Excel报价书及金额 | PASS → **PASS** | `quotation/export.py; test_quote_acceptance_fixes.py; browser/isolated-quote.xlsx`；实际下载核对清单名称、40.11及四张工作表 |
| 24 普通业务员工工程量清单导入 | REGRESSION → **PASS** | `41d1e60; quote_integration_views.py:approved_boq; browser/employee-boq-import-saved.png; quote-export-check.json`；保留已完成清单导入修复；浏览器独立上传/审核后由员工导入、保存、导出。夹具明确标记隔离用途，非真实审批/正式单价。 |
| 25 批量价格建议与按权导出 | PASS → **PASS** | `document_middleware.py:quote_assist; analysis_views.py:quote_assist; test_parity_known_gaps.py`；已恢复；所有权、AI、copy/export独立检查 |
| 26 版本记录和恢复子目 | PASS → **PASS** | `quote_integration_views.py:history/restore_line; test_quote_acceptance_fixes.py`；隔离自动化；原版本和来源审计保留 |
| 27 引用资料撤权后的访问和导出 | PASS → **PASS** | `document_quote.py; test_document_permissions.py`； |

### 框架协议结算

| 编号 / 功能 | 上一报告 → 当前 | 证据与边界 |
|---|---|---|
| 28 管理员协议和合同管理 | PASS → **PASS** | `business_views.py; test_formal_business.py; browser/framework.png`；真实页面及隔离业务测试，非真实历史审批完成证明 |
| 29 价格确认和独立发布 | PASS → **PASS** | `pricing/contract_release.py; test_formal_business.py`；提交者不能自审，不明单位和错误金额拒绝 |
| 30 限定资料员工维修上传全流程 | UNVERIFIED → **UNVERIFIED** | `document_middleware.py:business_work_new/business_repair_new; repair_views.py; settlement/import_work.py`；普通账号直接multipart上传工单附件仍按既有安全策略403。维修提报原服务及独立工程量审核有自动化覆盖，但“已审核Excel资料→维修工单”的完整范围接续尚未取得真实浏览器证据；报价导入不能代替此项。 |
| 31 工单、工程量与计量依据服务 | PASS → **PASS** | `settlement/services.py; test_formal_business.py`；隔离合成夹具验证计量、重复依据、单位及并发保存 |
| 32 结算审核、批准和不可变归档 | PASS → **PASS** | `settlement/services.py; test_formal_business.py:test_full_work_quantity_calculation_review_approval_and_immutable_archive`；原状态机测试；未在真实库产生审核结论 |
| 33 按协议汇总和模拟记录排除 | PASS → **PASS** | `summary_views.py; test_formal_business.py:test_summary_by_agreement_and_home_extra_review_todo`； |
| 34 普通业务员工框架控制入口 | REGRESSION → **PASS** | `framework_control_views.py; test_business_parity_scopes.py; browser/employee-framework-controls.png`；恢复原版本窗口、计量分配与提案控制表单及业务服务；来源、旧版本、发布记录、独立审核权分别检查，附件走已审核授权资料。 |
| 35 NAS框架协议资料台账路径 | PASS → **PASS** | `framework_agreements.py:root; test_document_library_parity.py; real-data-probe.json`；改读/originals/框架协议；24真实包、8包有价格 |
| 36 限定项目账号协议资料台账 | UNVERIFIED → **PASS** | `framework_agreement_views.py:scoped_agreements; test_business_parity_scopes.py:test_agreement_ledger_package_counts_navigation_and_guessed_key_scope`；恢复原协议资料台账和详情；文件/计数/目录只由授权路径+SHA生成，猜测目录或撤权404；清单跳至已有水印原件预览，不直接读取未授权工作表。 |
| 37 真实历史协议全流程业务验收 | UNVERIFIED → **UNVERIFIED** | `final-business.json; real-data-probe.json; database-differences.json`；副本有5个协议版本、4个规则版本、2条发布价格、52个工单和6个结算草稿；混有既有模拟/演练记录，这些数量不证明同一真实历史协议全流程已完成。没有补造历史批准以消除此项。 |

### 供应商看板

| 编号 / 功能 | 上一报告 → 当前 | 证据与边界 |
|---|---|---|
| 38 驾驶舱真实数据聚合 | PASS → **PASS** | `suppliers/cockpit.py; test_supplier_cockpit.py; browser/suppliers.png`；355份归属确认历史合同，131家合作供应商 |
| 39 地图及地域候选标记 | PASS → **PASS** | `suppliers/geo.py; test_supplier_cockpit.py; browser/browser-results.json`；真实地图Canvas加载；候选/确认/缺失分开 |
| 40 年度趋势和排行交互 | PASS → **PASS** | `supplier-cockpit.js; test_supplier_cockpit.py; browser/browser-results.json`；图表Canvas和份数排行按钮通过 |
| 41 合同文本金额与正式金额分离 | PASS → **PASS** | `suppliers/contract_amounts.py; test_contract_amounts.py; real-data-probe.json`；文本68978027.28元，正式核实0.00元，不混加 |
| 42 供应商画像服务和范围 | PASS → **PASS** | `suppliers/cockpit.py:profile; test_supplier_cockpit.py`；画像/权限/金额自动化，未逐家真实页面核验 |
| 43 普通业务员工原供应商档案详情 | REGRESSION → **PASS** | `business_scope.py:complete_suppliers; supplier_mgmt_views.py:record/record_action; browser/employee-supplier-profile.png`；恢复完整原档案及操作；完整主体须证明其全部合同、历史附件和报价来源授权，未知附件拒绝；跨供应商整改/审批对象拒绝并审计。 |
| 44 完整授权合同查询和金额 | PASS → **PASS** | `document_business.py:supplier_read; test_document_business_scope.py; test_supplier_cockpit.py`；合同筛选与金额范围；不代表全部原详情字段通过 |
| 45 供应商准入页面和提交 | UNVERIFIED → **UNVERIFIED** | `supplier_mgmt_views.py:admissions/admission; document_middleware.py; test_business_parity_scopes.py:test_pending_queue_preserves_admin_original_and_never_leaks_to_scoped_actor`；管理员原准入流程与服务测试保留；普通范围账号的准入聚合/新主体申请仍被legacy_denied拒绝。申请尚无稳定项目/合同/资料归属时，不能用扩大主体或文件权限替代范围适配；未宣布普通员工提交通过。 |
| 46 普通业务员工合同履约编辑 | REGRESSION → **PASS** | `business_scope.py:ledger_ids; supplier_mgmt_views.py:contract_performance; browser/employee-performance-saved.png`；恢复原履约编辑、提交、保存和日志；历史台账未建正式协议时，依据已确认历史记录及全部真实来源授权，不强制造协议。 |
| 47 普通业务员工评价入口 | REGRESSION → **PASS** | `supplier_mgmt_views.py:evaluation_new/evaluation; suppliers/lifecycle.py:save_evaluation; browser/employee-evaluation-entry.png`；恢复评价列表、新建和原评分表；按合同筛选，非法/越权ID拒绝；保存与审计同事务；原独立确认和禁止自确认保留。 |
| 48 风险、评级和审批层级 | UNVERIFIED → **UNVERIFIED** | `final-business.json; suppliers/policy.py; tests/workbench/test_supplier_policy.py`；副本SupplierApprovalStep=0、SupplierApproval=0，不能虚构公司授权链。原评级、风险、独立审批服务自动化通过；不能外推普通员工真实审批层级已验收。 |
| 49 驾驶舱完整合同权限证明 | IMPROVED → **IMPROVED** | `suppliers/cockpit.py:Scope._documents_allowed; test_supplier_cockpit.py:test_missing_declared_source_cannot_disclose_contract_amount`；修复未知关联附件被跳过仍显示金额的P0风险 |

### 资料中心

| 编号 / 功能 | 上一报告 → 当前 | 证据与边界 |
|---|---|---|
| 50 工程文件夹优先搜索 | PASS → **PASS** | `document_library.py; test_document_library_parity.py; browser/search-卫生间.png`；A座5目录/1550资料；卫生间41目录/328资料 |
| 51 目录导航、面包屑和返回上级 | PLATFORM_REPLACEMENT → **PLATFORM_REPLACEMENT** | `document_library.py; test_document_library_parity.py; browser/folder-卫生间.png`；Web替代资源管理器，不接受客户端服务器路径 |
| 52 文件类型筛选 | PASS → **PASS** | `document_library.py; test_document_library_parity.py; real-data-probe.json`；PDF1962、Excel1067、Word1658，当前可见身份口径 |
| 53 真实技术和提取状态筛选 | PASS → **PASS** | `data_progress.py; contract_search_views.py:STATES; real-data-probe.json`；完整价419、缺字段184、无可靠价383；不代表业务批准 |
| 54 项目、合同编号和多词检索 | PASS → **PASS** | `document_library.py:contract_labels; test_document_library_parity.py; browser/contract-number.png`；真实RK-F-JS-2026-031为5份；不虚构项目关联 |
| 55 正文检索与筛选范围一致 | IMPROVED → **IMPROVED** | `document_views.py:content_hits; test_passages_permissions.py; test_document_library_parity.py`；search+copy；正文沿用同一类型/状态/项目/目录范围 |
| 56 Office高保真预览保留 | IMPROVED → **IMPROVED** | `office_preview.py; test_office_preview.py; browser/preview-excel.png`；复用已上线Office，未重新开发 |
| 57 PDF预览与动态水印 | PASS → **PASS** | `document_render.py; test_document_permissions.py; browser/preview-pdf.png`；真实图片加载；水印像素和权限自动化 |
| 58 按权下载和原件SHA-256 | PASS → **PASS** | `document_views.py:source/download; test_document_permissions.py; browser/browser-results.json`；真实DOC/XLSX/PDF下载SHA均与登记相同 |
| 59 上传、隔离审核和危险格式拒绝 | PASS → **PASS** | `document_uploads.py; test_document_permissions.py`；内存库和临时文件执行提交/审核/拒绝，不在在线库写入 |
| 60 细粒度授权、撤权和预览令牌 | PASS → **PASS** | `document_access.py; test_document_permissions.py; test_passages_permissions.py`；三角色、独立download/copy/ai/export与会话绑定 |
| 61 目录名称、计数、列表和编号隔离 | IMPROVED → **IMPROVED** | `document_library.py; test_document_library_parity.py`；未授权兄弟文件、相同SHA不同路径、撤权及伪造编号通过 |
| 62 筛选资料台账导出 | PASS → **PASS** | `document_views.py:library; test_document_library_parity.py:test_export_requires_separate_right_and_contains_only_visible_results`；逐结果copy+export检查；不导出真实存储根 |
| 63 NAS直接启动Windows资源管理器 | INTENTIONALLY_DISABLED → **INTENTIONALLY_DISABLED** | `nas_middleware.py; test_nas_business.py`；按用户明确要求禁止，采用Web等效替代 |
| 64 未登记文件或绝对路径直读 | INTENTIONALLY_DISABLED → **INTENTIONALLY_DISABLED** | `nas_middleware.py; document_access.py`；沿用安全闭合边界；登记审核前不开放服务器文件系统枚举 |
| 65 原待处理业务队列完整保留 | UNVERIFIED → **UNVERIFIED** | `document_middleware.py:intake_pending; intake_views.py:pending; test_business_parity_scopes.py:test_pending_queue_preserves_admin_original_and_never_leaks_to_scoped_actor`；管理员原待处理页面已恢复，不再被上传审核替换；范围账号仍转上传审核。原价格/主数据/供应商队列及写入入口需要逐条证明来源和业务范围，尚未实现完整等价验收；不把管理员结果外推员工。 |
| 66 资料库导航归属与选中状态 | PASS → **PASS** | `navigation.py:active_module; test_document_library_parity.py:test_library_remains_in_data_module_for_administrator`；修复/file-library/被归为首页 |

### 系统管理

| 编号 / 功能 | 上一报告 → 当前 | 证据与边界 |
|---|---|---|
| 67 用户创建、角色和文件授权管理 | PASS → **PASS** | `document_views.py:manage; test_document_permissions.py`；隔离新增/角色/撤销和管理员限制，不改变线上账号 |
| 68 系统配置和模型配置存储 | PASS → **PASS** | `integration_admin_views.py; test_assistant_platform.py; browser/system.png`；管理员页面与配置服务；外部连接另列 |
| 69 审计日志和敏感异常脱敏 | PASS → **PASS** | `operations/logging.py; test_operations.py; document_access.py:audit`； |
| 70 健康检查及数据库/容器故障恢复 | PASS → **PASS** | `operations/views.py; recovery.json; test_operations.py`；隔离损坏DB→503，备份恢复→200，SIGKILL重启和完整性通过 |
| 71 帮助内容页面 | PASS → **PASS** | `views.py:help_page; test_document_library_parity.py`； |
| 72 LAN、Tailnet与公网完整认证链路 | UNVERIFIED → **UNVERIFIED** | `network.json; network-direct-ca.json; network-browser.json; browser/direct-tailnet-anonymous.png; browser/direct-cloudflare-anonymous.png`；Windows Chrome直连Tailnet登录页200；公网真实浏览器到达Cloudflare Access登录页，未完成Access登录业务。LAN用既有Caddy根证书的进程内验证200；默认Python因本机证书/代理环境失败，不等于服务故障。未改系统信任或Cloudflare策略。 |
| 73 历史业务数据库一致性 | PASS → **PASS** | `database-differences.json; windows-database.json; nas-live-database.json`；迁移源预览库与NAS 83张表数量及内容摘要完全相同；5张差异另述 |
| 74 正式上线及在线回滚执行 | UNVERIFIED → **UNVERIFIED** | `release-receipt.json; release-preflight.log; recovery.json; parity_final_release.py`；最终固定镜像、只读预检、正式库一致性备份、隔离损坏恢复及容器重启均已验证；未替换线上Web，未对正式库做恢复，所以实际在线切换/回滚仍不能标PASS。 |

## 12项未验证功能闭环调查

07、11、16、36分别取得改密浏览器闭环、关系字段/端点隔离测试、造价指标角色与来源测试、协议包目录/计数/撤权测试，已转PASS。其余8项逐项保留如下，未伪造通过。

| 编号 | 原因类别 | 已取得证据、不能外推的边界 | 后续条件 |
|---|---|---|---|
| 14 | 环境限制／外部调用未执行 | 线上密钥配置存在，本地BGE实测1个512维有限向量；隔离候选没有继承外部AI密钥环境且无外网。未向云模型发送真实资料，不能据此判功能回退。 证据：`live-local-model.json; final-business.json; ai-key-location.json` | 在具备原配置的隔离网络中，以批准的测试输入完成推理、引用与报告验收；不因本项放宽文件AI授权。 |
| 30 | 安全策略限制／业务接续未完成验收 | 普通账号直接multipart上传工单附件仍按既有安全策略403。维修提报原服务及独立工程量审核有自动化覆盖，但“已审核Excel资料→维修工单”的完整范围接续尚未取得真实浏览器证据；报价导入不能代替此项。 证据：`document_middleware.py:business_work_new/business_repair_new; repair_views.py; settlement/import_work.py` | 补齐并验收已审核附件到工单的接续，逐个审核人验证合同/资料权限；保留原独立审批，不重新开放原始上传旁路。 |
| 37 | 真实业务数据条件不足 | 副本有5个协议版本、4个规则版本、2条发布价格、52个工单和6个结算草稿；混有既有模拟/演练记录，这些数量不证明同一真实历史协议全流程已完成。没有补造历史批准以消除此项。 证据：`final-business.json; real-data-probe.json; database-differences.json` | 由业务方指定可核验的真实协议、有效规则、发布与审批材料，再在副本走通；不修改线上审批。 |
| 45 | 安全策略限制／新主体范围未验收 | 管理员原准入流程与服务测试保留；普通范围账号的准入聚合/新主体申请仍被legacy_denied拒绝。申请尚无稳定项目/合同/资料归属时，不能用扩大主体或文件权限替代范围适配；未宣布普通员工提交通过。 证据：`supplier_mgmt_views.py:admissions/admission; document_middleware.py; test_business_parity_scopes.py:test_pending_queue_preserves_admin_original_and_never_leaks_to_scoped_actor` | 明确新申请及附件的归属、创建者和审批角色范围，再完成原申请/补正/提交的适配与验收；全局开放不是备选修复。 |
| 48 | 真实审批配置与数据不足／安全限制 | 副本SupplierApprovalStep=0、SupplierApproval=0，不能虚构公司授权链。原评级、风险、独立审批服务自动化通过；不能外推普通员工真实审批层级已验收。 证据：`final-business.json; suppliers/policy.py; tests/workbench/test_supplier_policy.py` | 由业务方提供实际授权层级依据，在副本配置并验收；本轮未配置正式审批链或改变审批结论。 |
| 65 | 安全策略限制／范围账号队列未完整验收 | 管理员原待处理页面已恢复，不再被上传审核替换；范围账号仍转上传审核。原价格/主数据/供应商队列及写入入口需要逐条证明来源和业务范围，尚未实现完整等价验收；不把管理员结果外推员工。 证据：`document_middleware.py:intake_pending; intake_views.py:pending; test_business_parity_scopes.py:test_pending_queue_preserves_admin_original_and_never_leaks_to_scoped_actor` | 完成主数据候选、解析问题、供应商待办及后续操作的范围适配，验收原有处理能力；保留管理员修复成果。 |
| 72 | 网络环境／公网Access登录会话不足 | Windows Chrome直连Tailnet登录页200；公网真实浏览器到达Cloudflare Access登录页，未完成Access登录业务。LAN用既有Caddy根证书的进程内验证200；默认Python因本机证书/代理环境失败，不等于服务故障。未改系统信任或Cloudflare策略。 证据：`network.json; network-direct-ca.json; network-browser.json; browser/direct-tailnet-anonymous.png; browser/direct-cloudflare-anonymous.png` | 用用户授权的Access会话完成公网业务；真实入口的已登录验收涉及正式会话/审计写入，当前不擅自执行。 |
| 74 | 未授权在线变更 | 最终固定镜像、只读预检、正式库一致性备份、隔离损坏恢复及容器重启均已验证；未替换线上Web，未对正式库做恢复，所以实际在线切换/回滚仍不能标PASS。 证据：`release-receipt.json; release-preflight.log; recovery.json; parity_final_release.py` | 仅在用户统一授权且接受剩余范围后执行Web切换；正式库回灌另需专门授权，普通镜像回滚保留最新业务库。 |

安全限制不是已证明等价，也不直接等于程序回退。本轮确认的5个回退有同身份/同来源Windows原模板对照和保存/拒绝/审计测试；上表中的全局准入、主数据队列及附件接续仍缺少完整范围验收，必须继续保留限制，不能宣称已恢复全部员工业务能力。

## 自动化、浏览器与真实数据验收

| 运行 | TOTAL | PASS | FAIL | SKIP | XFAIL |
|---|---:|---:|---:|---:|---:|
| Windows_business_full | 1029 | 1029 | 0 | 0 | 0 |
| NAS_final_full | 1031 | 1029 | 0 | 2 | 0 |
| Windows_release_tools | 2 | 2 | 0 | 0 | 0 |
| browser | 79 | 79 | 0 | 0 | 0 |
| final_image_browser_roles | 8 | 8 | 0 | 0 | 0 |

Windows业务全量在 `f044e2c` 业务代码上执行，随后仅修改发布工具并新增2个发布工具测试；这2项单独通过且已包含最终NAS全量。两份全量统计是不同平台的执行，不能合并成独立功能数量。专项27项是全量子集，不重复加总。Linux跳过2项为Windows桌面专用检查，未算PASS；XFAIL为0。

[机器统计](../audit-final-20261117/evidence/test-results.json) · [NAS最终全量日志](../audit-final-20261117/evidence/final-candidate-tests.log) · [Windows业务全量日志](../audit-final-20261117/evidence/windows-full-tests.log) · [发布工具回归](../audit-final-20261117/evidence/release-tool-tests.log) · [79项最终浏览器断言](../audit-final-20261117/evidence/browser/browser-results.json)。

真实Chrome覆盖七模块主页面、驾驶舱地图/趋势/排行点击、真实“A座装修改造”“卫生间”文件夹和返回上级、真实合同编号、Word/Excel/PDF水印预览与3份真实原件下载SHA。普通员工原首页、原供应商档案、履约表单提交/重读/原值恢复、评价入口、造价指标及改密再登录通过。管理员与员工框架控制原表单可用，受限账号其他协议403；提交/独立审核/越权写入另由隔离业务测试验证，没有虚构真实审批。

报价补测使用明确标记“隔离UI夹具”的一行Excel，**不是正式历史价格或批准数据**：员工上传→管理员独立审核→员工选择已审核资料→导入并保存3.25×12.34=40.11→导出→受限账号访问其他人报价403。只在副本增加一个测试目录授权，不授全库、管理员或业务审批权。导出用openpyxl重读检查4个工作表及40.11：[evidence/quote-export-check.json](../audit-final-20261117/evidence/quote-export-check.json)。

首两次上传补测工具失败原因已定位为Chromium CDP把选中文件正文报告为0字节。测试代理仅对同一个已选夹具恢复其5141字节，之后走真实HTTP、CSRF、登录、结构校验、独立审核、权限和业务服务；没有改应用或绕过审核。首轮失败日志与`browser-attempt-history.json`保留，最终79项来自3份完整成功运行日志，不把首轮FAIL算XFAIL/PASS。主浏览器证据目录34张截图：31张业务/角色成功证据、2张真实网络匿名入口、1张首轮工具故障页面。发布工具更新后的最终镜像另做8项角色浏览器复测，4张截图保存在`evidence/final-image-smoke/`，全部通过。两版镜像的480份业务代码摘要一致，未把旧镜像截图冒充新代码行为。

关键界面：

- [普通员工原业务首页](../audit-final-20261117/evidence/browser/employee-home.png)
- [供应商原档案](../audit-final-20261117/evidence/browser/employee-supplier-profile.png)
- [履约编辑保存后重读](../audit-final-20261117/evidence/browser/employee-performance-saved.png)
- [评价入口](../audit-final-20261117/evidence/browser/employee-evaluation-entry.png)
- [员工框架控制](../audit-final-20261117/evidence/browser/employee-framework-controls.png)
- [审核后报价导入与计算](../audit-final-20261117/evidence/browser/employee-boq-import-saved.png)
- [真实Excel高保真预览](../audit-final-20261117/evidence/browser/preview-excel.png)
- [受限角色带水印PDF](../audit-final-20261117/evidence/browser/parity-restricted-preview.png)

## 数据、原件与故障恢复

只读比较迁移明确采用的Windows `tmp/uiux/registry-preview.sqlite3` 与正式NAS库，仍有83张表一致；差异见[evidence/database-differences.json](../audit-final-20261117/evidence/database-differences.json)，不是把较旧Windows运行库作为迁移基线。完整性均ok、外键检查无异常。认证/授权与系统配置等已有差异单列；没有修改正式价格、金额、审核结论或供应商归属。真实驾驶舱继续区分文本提取金额与正式核实金额，模拟记录不进入真实统计。

全部业务写入在 `/volume1/docker/rongke-workbench/functional-parity-final-20261117` 独立副本及自动测试数据库完成。源原件只读挂载；原件SHA验收是3份真实DOC/XLSX/PDF抽样，**不是本轮重新对所有原件做全量校验**。浏览器下载SHA与登记值一致，恢复演练后再次读取三份原件哈希相同。新的上传夹具只增加副本中的受控记录，不是资料迁移。

最终镜像隔离恢复演练：一致性备份→破坏副本DB→健康503并隐藏内部错误→恢复备份→200→来源和已保存报价身份一致→SIGKILL→重启→SQLite完整性/外键通过→线上镜像未变。[7项演练断言](../audit-final-20261117/evidence/recovery.json)；恢复后账号会话数据库写入及员工首页另验证。Windows正式库、原件、主分支均未写入。

## LAN、Tailnet、Cloudflare和模型

- Windows Chrome直接访问Tailnet真实登录页200，有用户名表单；Windows curl默认系统信任也200。默认Python受环境代理/证书库影响失败，不能误报Tailnet宕机。
- LAN使用既有Caddy公开根证书在当前Python进程内验证TLS，200且有登录表单；未安装系统证书、改防火墙或改路由。
- 公网Chrome到达真实Cloudflare Access登录页，匿名curl302至Access；另一默认Python请求403。没有用户Access会话，未把Access登录页当成已登录业务验收。
- 正式入口本轮没有提交业务登录/编辑，避免越过“不得修改正式数据库”的约束；隔离SSH浏览器验收明确不代替真实公网认证链。
- 线上本地BGE返回1个512维有限向量，未新建索引或重做迁移；线上外部AI密钥配置存在，隔离环境没有继承该环境变量，未执行云模型推理。

证据：[evidence/network-browser.json](../audit-final-20261117/evidence/network-browser.json)、[evidence/network-direct-ca.json](../audit-final-20261117/evidence/network-direct-ca.json)、[evidence/network.json](../audit-final-20261117/evidence/network.json)、[evidence/live-local-model.json](../audit-final-20261117/evidence/live-local-model.json)。

## 最终候选、部署影响与回滚

业务提交：`f044e2c`；发布工具与浏览器补测：`2df79bf`。候选镜像 `rongke-business:parity-final-20261117`，固定ID：

`sha256:9c793533b32c4a0dd26952841c0bd1878bbb2246c4378e6995eb5b0a1784e773`

480份后端Python/模板/JS/CSS按路径及LF规范化的摘要为 `939af56d5f51339fdce1775615fc0cbceac84987005843113d66ffcb146b8635`；源码和镜像一致。发布工具更新不改变这480份业务代码，最终镜像包含新发布工具；1031项测试代码只读挂载验收，不写入生产镜像。[evidence/backend-code-digest.json](../audit-final-20261117/evidence/backend-code-digest.json)。

线上Web仍为 `sha256:86e284932b435681bc907fd1cc215cc9ada53aadbb4e0f374c3ba69a396a4a27`，Office/BGE/Caddy/Cloudflare镜像保持收据中的原值。无数据库schema迁移；只计划替换Web，沿用正式数据库、原件、现有Office/BGE、代理和公网路由及安全策略。现有外部AI环境配置在原Compose中保留，不把密钥打进镜像或报告包。

正式库只读一致性备份位于 `/volume1/docker/rongke-workbench/functional-parity-final-20261117/rollback-20261118T041326Z`，SHA-256 `986efc565c950e7d32c1b1ce28ff72f0385065fc4fbac63921110823e02bedc2`，不随交付包传输。三份Compose备份、旧镜像ID、计划Compose及哈希均在[最终收据](../audit-final-20261117/evidence/release-receipt.json)，只读预检实际通过。旧候选收据另存，未覆盖原回滚点。

审核后的实际命令入口为 `/volume1/docker/rongke-workbench/functional-parity-final-20261117/source/scripts/deployment/parity_final_release.py`，模块固定指向最终目录，避免误用旧候选脚本。当前只执行过：

```bash
python3 /volume1/docker/rongke-workbench/functional-parity-final-20261117/source/scripts/deployment/parity_final_release.py preflight
```

**以下仅为待授权方案，未执行：**

```bash
# 用户统一明确授权上线且接受报告中仍存限制之后
python3 /volume1/docker/rongke-workbench/functional-parity-final-20261117/source/scripts/deployment/parity_final_release.py deploy --authorized --accept-listed-limitations
# 用户明确授权在线回滚之后
python3 /volume1/docker/rongke-workbench/functional-parity-final-20261117/source/scripts/deployment/parity_final_release.py rollback --authorized
```

部署会检查在线镜像/Compose漂移、候选固定ID及备份哈希，只执行原Compose `up -d --no-build --no-deps web`。健康失败自动恢复旧Compose及锁定旧镜像；保留其他容器。正常回滚不倒灌数据库，避免丢弃上线后业务；正式库损坏时另获授权，再从验证备份恢复至新位置并受控切换。

## 尚需决策与上线门槛

1. 明确并完成30、45、65的业务接续/新主体/候选队列范围验收；不建议通过全局授权、角色提升、关闭中间件或原始上传旁路处理。
2. 提供37的真实完整业务链样本及48的公司授权层级依据；不得用模拟批准代替。
3. 在批准的隔离环境提供外部AI配置和测试输入；以用户授权Access会话完成72的公网认证业务验收。
4. 这些范围明确后，再统一申请仅替换在线Web；不把74在线切换/回滚未执行变成通过。当前不申请安全例外，也不执行正式数据库恢复、原件变更或公网策略变更。

可审阅和回滚的候选已准备，但“全部原业务在NAS完整等价”尚不能签署。所有保留项均明确列出，不能仅凭自动化全绿或已修复5项入口宣布最终完成。
