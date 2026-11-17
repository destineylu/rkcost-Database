# 七模块业务功能对照

### 工作台

| 编号及功能 | 修复前 → 候选 | 优先级 | 代码、测试或实际页面证据及边界 |
|---|---|---|---|
| 01 管理员首页与快捷入口 | PASS → **PASS** |  | views.py; test_function_integration.py; browser/home.png；真实页面和既有业务测试 |
| 02 普通业务员工首页 | REGRESSION → **REGRESSION** | P1 | document_middleware.py:home; test_parity_known_gaps.py:test_full_business_employee_home_is_preserved；同一完整业务身份：原首页可达，安全模式重定向资料库 |
| 03 管理员七模块导航 | PASS → **PASS** |  | navigation.py; test_ui_redesign.py; browser/home.png |
| 04 普通账号帮助入口 | REGRESSION → **PASS** | P3 | navigation.py; test_document_library_parity.py:test_existing_help_is_reachable_from_scoped_navigation；恢复使用指南链接 |
| 05 首页统计及模拟事项排除 | PASS → **PASS** |  | home_data.py; test_formal_business.py:test_home_hides_flagged_simulation_and_orders_todos_by_role；自动化；模拟记录不当作真实历史 |
| 06 业务角色与文件操作权分离 | PASS → **PASS** |  | document_access.py; test_document_permissions.py; test_document_business_scope.py |
| 07 修改密码完整浏览器流程 | UNVERIFIED → **UNVERIFIED** |  | account_views.py; settings_nas_business.py；NAS密码校验代码保留；本轮未提交真实改密表单 |

### 查价与分析

| 编号及功能 | 修复前 → 候选 | 优先级 | 代码、测试或实际页面证据及边界 |
|---|---|---|---|
| 08 真实历史价格检索 | PASS → **PASS** |  | ingestion/unified_prices.py; test_native_integration.py; browser/prices.png |
| 09 价格条件筛选与分页 | PASS → **PASS** |  | unified_price_views.py; test_native_integration.py; test_source_registry.py |
| 10 正式价、待核价与模拟价区分 | PASS → **PASS** |  | analysis/services.py; test_formal_business.py; test_supplier_cockpit.py；模拟发布与未审提取不计入正式核实口径 |
| 11 受限账号价格关系详情 | UNVERIFIED → **UNVERIFIED** | P1 | document_middleware.py:unified_price_relations; document_views.py:preview；改派预览；原关系元数据未完成同身份逐字段验收 |
| 12 分析报告保存和证据绑定 | PASS → **PASS** |  | analysis/services.py; test_cost_analysis.py; test_cost_estimate.py；隔离自动化；外部模型另列 |
| 13 分析报告导出 | PASS → **PASS** |  | analysis_views.py; document_middleware.py:analysis_report; test_cost_estimate.py；自动化；来源需独立导出授权 |
| 14 外部AI分析与问答 | UNVERIFIED → **UNVERIFIED** |  | analysis/model_runtime.py; assistant/model_settings.py；未配置或未调用外部AI不算程序退化 |
| 15 管理员造价指标与来源 | PASS → **PASS** |  | analysis_views.py; test_cost_indicator_sources.py；隔离计算/来源测试；不把候选变成正式指标 |
| 16 限定资料账号造价指标入口 | UNVERIFIED → **UNVERIFIED** | P1 | document_middleware.py:legacy_denied; navigation.py；范围适配器未验收；不把安全拒绝直接判为回退 |
| 17 原件追溯改用Web预览下载 | PLATFORM_REPLACEMENT → **PLATFORM_REPLACEMENT** |  | source_preview_views.py; document_views.py; browser/preview-word.png；水印预览和按权下载替代桌面文件访问；关系详情另列 |

### 工程报价

| 编号及功能 | 修复前 → 候选 | 优先级 | 代码、测试或实际页面证据及边界 |
|---|---|---|---|
| 18 新建及持久化报价草稿 | PASS → **PASS** |  | quotation_views.py; test_quote_acceptance_fixes.py; browser/quote-saved.png；浏览器在副本提交并重新打开 |
| 19 手工子目和十进制计算 | PASS → **PASS** |  | quotation/services.py; test_quote_acceptance_fixes.py; browser/quote-saved.png；3.25×12.34=40.11；隔离报价，非正式价格 |
| 20 历史价格引用与冻结快照 | PASS → **PASS** |  | quote_integration_views.py; test_native_integration.py; test_formal_business.py；隔离自动化验证引用与审批限制 |
| 21 费用测算和参数 | PASS → **PASS** |  | quote_integration_views.py:options; test_fee_acceptance.py; browser/quote-fees.png；费率计算自动化和真实费用页控件 |
| 22 专业小计及汇总 | PASS → **PASS** |  | quotation/services.py; test_quote_fee_estimate.py; browser/quote-saved.png |
| 23 Excel报价书及金额 | PASS → **PASS** |  | quotation/export.py; test_quote_acceptance_fixes.py; browser/isolated-quote.xlsx；实际下载核对清单名称、40.11及四张工作表 |
| 24 普通业务员工工程量清单导入 | REGRESSION → **REGRESSION** | P1 | document_middleware.py:quote_import_boq; test_parity_known_gaps.py:test_quote_import_has_equivalent_authorized_workflow；原导入可达；先审核后尚无消费已批准上传的完整导入流程 |
| 25 批量价格建议与按权导出 | REGRESSION → **PASS** | P1 | document_middleware.py:quote_assist; analysis_views.py:quote_assist; test_parity_known_gaps.py；已恢复；所有权、AI、copy/export独立检查 |
| 26 版本记录和恢复子目 | PASS → **PASS** |  | quote_integration_views.py:history/restore_line; test_quote_acceptance_fixes.py；隔离自动化；原版本和来源审计保留 |
| 27 引用资料撤权后的访问和导出 | PASS → **PASS** |  | document_quote.py; test_document_permissions.py |

### 框架协议结算

| 编号及功能 | 修复前 → 候选 | 优先级 | 代码、测试或实际页面证据及边界 |
|---|---|---|---|
| 28 管理员协议和合同管理 | PASS → **PASS** |  | business_views.py; test_formal_business.py; browser/framework.png；真实页面及隔离业务测试，非真实历史审批完成证明 |
| 29 价格确认和独立发布 | PASS → **PASS** |  | pricing/contract_release.py; test_formal_business.py；提交者不能自审，不明单位和错误金额拒绝 |
| 30 限定资料员工维修上传全流程 | UNVERIFIED → **UNVERIFIED** | P1 | document_middleware.py:business_repair_new; repair_views.py；文件先审核替代流程未完整动态走通 |
| 31 工单、工程量与计量依据服务 | PASS → **PASS** |  | settlement/services.py; test_formal_business.py；隔离合成夹具验证计量、重复依据、单位及并发保存 |
| 32 结算审核、批准和不可变归档 | PASS → **PASS** |  | settlement/services.py; test_formal_business.py:test_full_work_quantity_calculation_review_approval_and_immutable_archive；原状态机测试；未在真实库产生审核结论 |
| 33 按协议汇总和模拟记录排除 | PASS → **PASS** |  | summary_views.py; test_formal_business.py:test_summary_by_agreement_and_home_extra_review_todo |
| 34 普通业务员工框架控制入口 | REGRESSION → **REGRESSION** | P1 | document_middleware.py:legacy_denied; test_parity_known_gaps.py:test_framework_controls_navigation_is_available；完整来源和业务身份仍被拒绝；旧版本/提案证据须补范围适配 |
| 35 NAS框架协议资料台账路径 | REGRESSION → **PASS** | P1 | framework_agreements.py:root; test_document_library_parity.py; real-data-probe.json；改读/originals/框架协议；24真实包、8包有价格 |
| 36 限定项目账号协议资料台账 | UNVERIFIED → **UNVERIFIED** | P1 | framework_agreement_views.py; document_middleware.py；逐包范围适配未完成，不能外推管理员结果 |
| 37 真实历史协议全流程业务验收 | UNVERIFIED → **UNVERIFIED** |  | real-data-probe.json; database-differences.json；不把副本模拟流程当真实历史批准 |

### 供应商看板

| 编号及功能 | 修复前 → 候选 | 优先级 | 代码、测试或实际页面证据及边界 |
|---|---|---|---|
| 38 驾驶舱真实数据聚合 | PASS → **PASS** |  | suppliers/cockpit.py; test_supplier_cockpit.py; browser/suppliers.png；355份归属确认历史合同，131家合作供应商 |
| 39 地图及地域候选标记 | PASS → **PASS** |  | suppliers/geo.py; test_supplier_cockpit.py; browser/browser-results.json；真实地图Canvas加载；候选/确认/缺失分开 |
| 40 年度趋势和排行交互 | PASS → **PASS** |  | supplier-cockpit.js; test_supplier_cockpit.py; browser/browser-results.json；图表Canvas和份数排行按钮通过 |
| 41 合同文本金额与正式金额分离 | PASS → **PASS** |  | suppliers/contract_amounts.py; test_contract_amounts.py; real-data-probe.json；文本68978027.28元，正式核实0.00元，不混加 |
| 42 供应商画像服务和范围 | PASS → **PASS** |  | suppliers/cockpit.py:profile; test_supplier_cockpit.py；画像/权限/金额自动化，未逐家真实页面核验 |
| 43 普通业务员工原供应商档案详情 | REGRESSION → **REGRESSION** | P1 | document_business.py:supplier_read; test_parity_known_gaps.py:test_supplier_record_keeps_original_detail；原档案被通用合同列表替代 |
| 44 完整授权合同查询和金额 | PASS → **PASS** |  | document_business.py:supplier_read; test_document_business_scope.py; test_supplier_cockpit.py；合同筛选与金额范围；不代表全部原详情字段通过 |
| 45 供应商准入页面和提交 | UNVERIFIED → **UNVERIFIED** | P1 | supplier_mgmt_views.py:admission; document_middleware.py；管理员原逻辑保留；普通员工范围和提交未完整验收 |
| 46 普通业务员工合同履约编辑 | REGRESSION → **REGRESSION** | P1 | document_business.py:supplier_read; test_parity_known_gaps.py:test_contract_performance_keeps_edit_form；履约表单被只读合同列表替代 |
| 47 普通业务员工评价入口 | REGRESSION → **REGRESSION** | P1 | document_middleware.py:legacy_denied; test_parity_known_gaps.py:test_supplier_evaluation_entry_is_available；完整业务和来源身份下，原评价入口被拒绝 |
| 48 风险、评级和审批层级 | UNVERIFIED → **UNVERIFIED** |  | supplier_mgmt_views.py; suppliers/policy.py; test_supplier_policy.py；服务测试通过；真实审批层级有未配置项，不直接算程序回退 |
| 49 驾驶舱完整合同权限证明 | REGRESSION → **IMPROVED** | P0 | suppliers/cockpit.py:Scope._documents_allowed; test_supplier_cockpit.py:test_missing_declared_source_cannot_disclose_contract_amount；修复未知关联附件被跳过仍显示金额的P0风险 |

### 资料中心

| 编号及功能 | 修复前 → 候选 | 优先级 | 代码、测试或实际页面证据及边界 |
|---|---|---|---|
| 50 工程文件夹优先搜索 | REGRESSION → **PASS** | P1 | document_library.py; test_document_library_parity.py; browser/search-卫生间.png；A座5目录/1550资料；卫生间41目录/328资料 |
| 51 目录导航、面包屑和返回上级 | REGRESSION → **PLATFORM_REPLACEMENT** | P1 | document_library.py; test_document_library_parity.py; browser/folder-卫生间.png；Web替代资源管理器，不接受客户端服务器路径 |
| 52 文件类型筛选 | REGRESSION → **PASS** | P1 | document_library.py; test_document_library_parity.py; real-data-probe.json；PDF1962、Excel1067、Word1658，当前可见身份口径 |
| 53 真实技术和提取状态筛选 | REGRESSION → **PASS** | P1 | data_progress.py; contract_search_views.py:STATES; real-data-probe.json；完整价419、缺字段184、无可靠价383；不代表业务批准 |
| 54 项目、合同编号和多词检索 | REGRESSION → **PASS** | P1 | document_library.py:contract_labels; test_document_library_parity.py; browser/contract-number.png；真实RK-F-JS-2026-031为5份；不虚构项目关联 |
| 55 正文检索与筛选范围一致 | PASS → **IMPROVED** |  | document_views.py:content_hits; test_passages_permissions.py; test_document_library_parity.py；search+copy；正文沿用同一类型/状态/项目/目录范围 |
| 56 Office高保真预览保留 | IMPROVED → **IMPROVED** |  | office_preview.py; test_office_preview.py; browser/preview-excel.png；复用已上线Office，未重新开发 |
| 57 PDF预览与动态水印 | PASS → **PASS** |  | document_render.py; test_document_permissions.py; browser/preview-pdf.png；真实图片加载；水印像素和权限自动化 |
| 58 按权下载和原件SHA-256 | PASS → **PASS** |  | document_views.py:source/download; test_document_permissions.py; browser/browser-results.json；真实DOC/XLSX/PDF下载SHA均与登记相同 |
| 59 上传、隔离审核和危险格式拒绝 | PASS → **PASS** |  | document_uploads.py; test_document_permissions.py；内存库和临时文件执行提交/审核/拒绝，不在在线库写入 |
| 60 细粒度授权、撤权和预览令牌 | PASS → **PASS** |  | document_access.py; test_document_permissions.py; test_passages_permissions.py；三角色、独立download/copy/ai/export与会话绑定 |
| 61 目录名称、计数、列表和编号隔离 | PASS → **IMPROVED** |  | document_library.py; test_document_library_parity.py；未授权兄弟文件、相同SHA不同路径、撤权及伪造编号通过 |
| 62 筛选资料台账导出 | REGRESSION → **PASS** | P2 | document_views.py:library; test_document_library_parity.py:test_export_requires_separate_right_and_contains_only_visible_results；逐结果copy+export检查；不导出真实存储根 |
| 63 NAS直接启动Windows资源管理器 | INTENTIONALLY_DISABLED → **INTENTIONALLY_DISABLED** |  | nas_middleware.py; test_nas_business.py；按用户明确要求禁止，采用Web等效替代 |
| 64 未登记文件或绝对路径直读 | INTENTIONALLY_DISABLED → **INTENTIONALLY_DISABLED** |  | nas_middleware.py; document_access.py；沿用安全闭合边界；登记审核前不开放服务器文件系统枚举 |
| 65 原待处理业务队列完整保留 | UNVERIFIED → **UNVERIFIED** | P1 | document_middleware.py:intake_pending; document_views.py:uploads；旧入口改派上传审核，价格/主数据队列未完成同角色验收 |
| 66 资料库导航归属与选中状态 | REGRESSION → **PASS** | P2 | navigation.py:active_module; test_document_library_parity.py:test_library_remains_in_data_module_for_administrator；修复/file-library/被归为首页 |

### 系统管理

| 编号及功能 | 修复前 → 候选 | 优先级 | 代码、测试或实际页面证据及边界 |
|---|---|---|---|
| 67 用户创建、角色和文件授权管理 | PASS → **PASS** |  | document_views.py:manage; test_document_permissions.py；隔离新增/角色/撤销和管理员限制，不改变线上账号 |
| 68 系统配置和模型配置存储 | PASS → **PASS** |  | integration_admin_views.py; test_assistant_platform.py; browser/system.png；管理员页面与配置服务；外部连接另列 |
| 69 审计日志和敏感异常脱敏 | PASS → **PASS** |  | operations/logging.py; test_operations.py; document_access.py:audit |
| 70 健康检查及数据库/容器故障恢复 | PASS → **PASS** |  | operations/views.py; recovery.json; test_operations.py；隔离损坏DB→503，备份恢复→200，SIGKILL重启和完整性通过 |
| 71 帮助内容页面 | PASS → **PASS** |  | views.py:help_page; test_document_library_parity.py |
| 72 LAN、Tailnet与公网完整认证链路 | UNVERIFIED → **UNVERIFIED** | P1 | network.json；NAS本机LAN200；当前Windows LAN/Tailnet TLS失败；公网匿名Access302/另一UA403，未验已登录业务 |
| 73 历史业务数据库一致性 | PASS → **PASS** |  | database-differences.json; windows-database.json; nas-live-database.json；迁移源预览库与NAS 83张表数量及内容摘要完全相同；5张差异另述 |
| 74 正式上线及在线回滚执行 | UNVERIFIED → **UNVERIFIED** |  | release-receipt.json; parity_release.py；备份、旧镜像及脚本就绪，未替换在线容器 |
