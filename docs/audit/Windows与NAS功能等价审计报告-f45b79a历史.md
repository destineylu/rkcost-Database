# Windows 与 NAS 功能等价审计报告

日期：2026-11-17（America/Los_Angeles）。

**结论：已完成确定性修复、隔离候选构建、回归与真实页面验收材料；尚未达到全系统功能等价验收。** 仍有6项已复现业务差异和12项未验证项。未替换在线容器。

## 基线与统计口径

Windows源码：`D:/程序/cost-database`，main基线`f90e321`；NAS开发基线`49b28ec`。独立分支`codex/windows-nas-functional-parity`，实现提交`f45b79a`。独立DevSpace工作树：

`C:/Users/73428/.devspace/worktrees/cost-database-nas-business-3f87a3eb`

迁移数据基线为Windows `tmp/uiux/registry-preview.sqlite3`，这是NAS既有复制脚本明确使用的库。较旧的`runtime/registry/registry.sqlite3`只作只读辅助识别，不能把它与NAS的差异误报为迁移丢失。Windows未启动新服务、未调整8886/8899端口，未修改主分支、正式库或原件；NAS原开发工作树也未改分支。

声明路由盘点：Windows **191**、NAS **191**，没有路由删除/新增或声明回调变更。实际差异主要来自Settings、中间件分派、显示路径和角色导航。[完整路由清单](evidence/routes.csv)将未逐端点动态验收的路由保留为UNVERIFIED，声明存在不代表功能通过。

业务清单共**74项**，是从原业务范围及191个具名路由整理的可验收行为，不是按钮数量或测试数量；下面逐项列证据和验证边界。这是本报告的“原功能总数”统计口径，不声称所有边角按钮都已动态验收。

| 分类 | 修复前NAS | 候选版本 |
|---|---:|---:|
| PASS | 41 | 48 |
| IMPROVED | 1 | 4 |
| REGRESSION | 17 | 6 |
| PLATFORM_REPLACEMENT | 1 | 2 |
| INTENTIONALLY_DISABLED | 2 | 2 |
| UNVERIFIED | 12 | 12 |
| 合计 | 74 | 74 |

修复了清单中**11项REGRESSION**，其中有1项采用Web平台替代、1项强化既有权限实现。PASS/IMPROVED/平台替代分别计数，6项预期失败不计通过。[机器可读清单](features.json)、[CSV](features.csv)、[统计](summary.json)。

## 已完成的确定性修复

1. 安全资料库恢复工程文件夹优先、目录进入/返回上级、面包屑、类型/真实状态筛选、项目/合同编号/多词查询和筛选台账导出。复用原台账状态、历史合同与来源身份，不写业务数据、不执行OCR。
2. 目录树只从当前账号每次重新计算的search授权集合生成。编号使用服务器密钥摘要，仍须每次在授权树中解析；伪造、越权、撤权目录统一404。数量不包含未授权兄弟文件，相同SHA的另一路径不会扩大授权。正文另需copy，且与文件使用同一类型/状态/项目/目录筛选。
3. 修复框架协议台账仍寻找`/app/融科/框架协议`而显示空列表，改读已挂载`/originals/框架协议`，保留显式路径配置。
4. 恢复普通业务员工批量价格建议。复用原报价和分析代码，保留报价所有权、AI读取范围；建议导出逐个检查匹配来源copy/export，不能凭一项全局导出授权放行其他来源。
5. 修复驾驶舱遇到未知关联附件时跳过检查、错误证明整份合同已授权的P0风险。无法证明所有声明来源的授权时，不把合同计入金额、图谱。落实原“完整合同资料授权”规则，未改线上授权策略。
6. 恢复普通账号使用指南链接，并修复`/file-library/`在管理员导航中被归为首页。

没有移除权限中间件或重新开放桌面助手。既有Office高保真服务、本地BGE、动态水印、SHA校验和独立copy/download/ai/export权限保留。本轮没有重复OCR、重新迁移资料或开发另一套Office预览。

## 七模块逐项对照

表中简写：workbench模块在`backend/workbench`；suppliers模块在`backend/suppliers`；测试在`tests/workbench`或`tests/settlement`。页面和JSON位于本报告`evidence`目录。PASS的隔离自动化证据不能外推为真实库中已发生业务批准。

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



## 测试与真实界面

### 自动化

最终候选Linux容器执行**1010项**：**1002通过、2跳过、6预期失败**，没有其他失败或错误。[最终完整日志](evidence/final-candidate-tests.log)。

2个跳过仅为Windows的os.startfile和桌面助手握手专用用例，这两个用例在Windows隔离环境复测通过。NAS另有Web目录、预览/下载以及禁止桌面请求的用例。6个预期失败是尚未解决的业务差异，不能算验收通过。

首轮Windows执行974项曾有5失败/86错误。多数由独立工作树缺少未纳入Git的data/gold、eval及业务核查CSV，以及本地未安装Cloudflare加密依赖造成。只把原有夹具复制到隔离测试目录，依赖安装到`tmp/parity-test-deps`，未修改主项目环境依赖。127项夹具复测120通过/7缺CSV；补齐CSV后8项readiness通过，Cloudflare17项通过。原始日志与最终日志一并保留。

Linux首轮1008项另有8项环境/平台失败：两项Windows桌面专用用例、缺少构建配置/Compose CLI，以及测试/tmp容量低于原备份512MiB保护阈值。最终采用只读测试挂载、无Docker socket/无外网以及足够临时盘完成1010项结果；生产备份保护阈值未修改。生产镜像继续使用原deny-by-default .dockerignore，不把数据库、测试夹具或原件打入镜像。

完整测试覆盖了：三角色、项目和合同范围、真实价/模拟价区分、目录/合同/正文查询、上传审核、Office/PDF/令牌/水印/原件哈希、报价计算/版本/导出、协议价格确认/工单计量/审核归档、供应商金额/地图/趋势/画像、Cloudflare JWT边界和运行恢复。

### 真实资料与浏览器

主流程Chrome实际检查37项，另补验普通/受限账号真实PDF，共**45项通过，20张截图**。[浏览器逐项记录](evidence/browser/browser-results.json)、[真实数据检查](evidence/real-data-probe.json)。

Chrome在Windows运行，经SSH stdio请求NAS隔离容器，浏览器隔离域为`functional-parity.invalid`，Host/HTTPS标记映射到真实NAS应用设置。不是静态HTML截图，也不是公网Access登录证明。标题检查只记“页面渲染”；业务通过另依赖结果内容、实际点击、表单保存重开、导出内容或SHA。

候选网络刻意不连接在线BGE或外部AI。在线BGE容器健康且未更换，但本轮没有在候选执行真实语义向量调用；这一点与外部AI问答一起保留为未验证。

- **真实检索**：A座装修改造为5个目录/1550份资料；卫生间41个目录/328份资料。目录实际点击及返回上级通过。`RK-F-JS-2026-031`返回5份。这里是管理员可见的登记身份口径，包含历史路径副本，不是物理原件去重数量。
- **真实筛选**：PDF1962、Excel1067、Word1658；完整价格419、缺字段184、无可靠价格383。数量由既有台账产生，登记/提取不表示正式批准。
- **真实预览和下载**：DOC、XLSX、PDF图片已实际加载，用户名/时间水印可见，下载SHA均与登记相同。Office仍为原服务。普通/受限角色仅有一份授权真实PDF，均可预览、不能下载；受限账号不能复制文字，另一资料被拒绝。
- **真实报价操作**：独立副本中创建“【隔离验收】”报价、手工填入12.34与3.25，保存并重开得到40.11和专业汇总。费用页面可用。实际导出的四工作表Excel核到清单名称和40.11。此记录是隔离验收报价，不是正式业务价格或审批。
- **驾驶舱**：实际地图、趋势、排行Canvas加载，点击“份数”排行按钮生效。画像和细粒度聚合由既有自动化测试核验，未逐家做真实画像页面验证。
- **框架**：路径修复后真实资料台账24包，8包带价格文件，7包有既有提取，324行既有资料口径。完整审核/结算/归档使用隔离合成夹具验证，未伪装成真实历史审批完成。

[文件夹优先页面](evidence/browser/search-卫生间.png)、[目录进入](evidence/browser/folder-卫生间.png)、[真实Excel预览](evidence/browser/preview-excel.png)、[报价保存](evidence/browser/quote-saved.png)、[驾驶舱](evidence/browser/suppliers.png)、[受限账号PDF预览](evidence/browser/parity-restricted-preview.png)。

## 数据、权限与入口差异原因

### 数据口径

迁移源Windows预览库与NAS在线库，以只读SQLite一致性事务比较：**83张表数量及完整内容摘要相同**，包括来源身份、价格、合同、工单、结算和供应商历史。

5张差异表为：

| 表 | Windows | NAS本次读取 | 判断 |
|---|---:|---:|---|
| core_assistantturn | 17 | 18 | 迁移后会话差异，非历史业务损失 |
| auth_user | 14 | 16 | NAS独立账号差异 |
| core_documentaccessrule | 0 | 1 | NAS范围授权差异 |
| core_systemconfiguration | 0 | 1 | 独立系统配置差异 |
| core_auditevent | 1122 | 1573 | 正常访问审计持续增长 |

没有同步这些差异。[逐表数量/摘要及差异](evidence/database-differences.json)。较旧注册库的辅助清单也保留，但不作为本次迁移丢失的证据。

驾驶舱355份归属确认历史合同、131家合作供应商；文本金额68978027.28元，277份可读金额，78份缺失/待核，正式核实金额0.00元/0份。历史总归集还包括待确认、收入、排除等状态，不同页面的464/355等分母不能直接比较。已有模拟供应商、模拟发布被排除，不是功能回退；未编造正式成交、评价或审批。

未关联项目保持“未关联项目”，不根据文件夹推断后写入CaseCluster。历史金额、正式价格、审核结论、来源路径和原件均未改。

### 真实入口

[本次网络检查](evidence/network.json)：

- NAS本机通过Caddy本地根证书校验LAN登录页为200。
- 当前Windows默认可信TLS客户端对LAN和Tailnet发生UNEXPECTED_EOF，直连全链路未通过。
- 公网curl匿名302跳至Cloudflare Access；另一Python默认UA返回403，只说明安全入口仍在。
- 没有完成公网Access已登录业务、手机蜂窝、当前Windows直连Tailnet完整验收。隔离浏览器截图不代替这些检查。

本轮没有改公网路由、DNS、代理、证书、Caddy或Access策略以绕过失败。

## 未关闭事项及为什么没有直接开放

6项confirmed REGRESSION由`test_parity_known_gaps.py`复现：**普通业务员工首页、原供应商档案详情、合同履约编辑、评价入口、框架控制入口、报价清单导入**。对照使用同一业务用户、相同副本和完整关联来源授权，原分派可达/有原表单，安全模式却重定向、替换为通用只读列表或拒绝。因此不是简单“忘记授权”。

[六项失败的实际断言栈](evidence/known-gap-traces.json)已单独导出：302/403及原详情模板被通用列表替代，均发生在安全模式比较阶段。

Windows安全预览Settings也已有部分同类限制，不能声称这些全是NAS某次提交新引入；分类基准是用户要求保留的完整原业务能力。

未通过撤掉中间件来“修好”这些入口：供应商档案/履约/评价联合主体、附件、合同、历史评价和审批；框架控制还联合旧版本和提案依据；报价导入须消费已审核上传并保持来源身份。原页面直接开放会越过现有来源边界或上传审核。本轮保留原业务代码和拒绝边界，将其作为继续验收阻断项。

其余12项UNVERIFIED见逐项表，重点为限定范围的造价指标、价格关系详情、待处理队列、维修上传、协议资料台账、真实外部AI/审批层级、三入口认证和在线发布。权限拒绝、未配置模型、正式价为零或模拟数据排除都未被直接算成程序回退。

**因此不能确认“普通员工七模块主要业务操作完整可用”，不能交付全系统等价验收通过结论。**

## 候选版本、备份及回滚

- 实现提交：`f45b79a`，独立分支`codex/windows-nas-functional-parity`。
- 候选镜像：`rongke-business:functional-parity-20261117`。
- 不可变镜像ID：`sha256:0c241090f8838f2d230b27ac85aaa6cbf6f6db069dd3869a9d14fc41a2076af3`。
- 本地与镜像内后端Python/HTML/CSS/JS按相同路径及LF规范计算的SHA-256均为`8f293f6868590bc153b0aa04c61a381da17eb74d4500ea1c0c51f2e6ec3db9e0`，对应实现提交`f45b79a`，不是另一个未提交运行版本。
- 旧在线Web：`sha256:86e284932b435681bc907fd1cc215cc9ada53aadbb4e0f374c3ba69a396a4a27`。
- NAS准备目录：`/volume1/docker/rongke-workbench/functional-parity-prep-20261117`。
- 回滚收据：[release-receipt.json](evidence/release-receipt.json)，含三份Compose哈希、一致性库备份SHA、旧镜像及保留服务ID。备份在收据backup目录，权限私有，没有停在线服务。
- `planned-compose.nas-office.yml`已通过组合`docker compose config --quiet`；`migrate --check`通过；`check --deploy`无问题（保留原两项HSTS说明性静默）。
- 候选独立会话密钥仅写入隔离config，线上密钥/授权不变。测试及验收的全部业务写入都发生在独立库/临时库。

已实际完成[隔离恢复演练](evidence/recovery.json)：一致性备份→损坏副本DB→健康503→恢复备份→200→来源与已保存报价一致；SIGKILL→启动→200→SQLite完整性/外键通过。在线镜像始终未改变。

### 需要授权的上线动作

**下列命令本轮未执行。** 只有在用户明确批准该候选发布范围后，才执行：

```bash
python3 /volume1/docker/rongke-workbench/functional-parity-prep-20261117/source/scripts/deployment/parity_release.py deploy --authorized
```

只更新现有`compose.nas-office.yml`中的Web镜像/构建来源，执行`up -d --no-build --no-deps web`。不迁移或覆盖正式库，不动原件，不重建Office/BGE/Caddy/Cloudflare，不改公网路由或授权。保留准备目录中的源码，供既有nas_ops后续启动/重建使用。脚本检查镜像/配置漂移，并在健康失败时自动回滚。

在线回滚同样要明确授权：

```bash
python3 /volume1/docker/rongke-workbench/functional-parity-prep-20261117/source/scripts/deployment/parity_release.py rollback --authorized
```

回滚恢复旧Compose和锁定旧Web镜像，保留最新业务库、原件与Office。无schema迁移，因此常规回滚不倒灌库，避免丢失上线后业务写入。只有正式库损坏且另获授权时，才从备份恢复到新位置并受控切换。

需要授权的事项只有实际在线替换/持久配置切换、正式库恢复或写入、安全策略调整、公网路由调整及不可逆操作。**当前不提出“全系统等价上线通过”。** 可以独立评审这次已验证的安全及资料检索修复，但上线这些修复不会自动关闭6项业务差异。

## 复核命令与交付边界

```bash
# NAS：候选镜像、内存数据库、只读测试夹具、无Docker socket和外网
python3 /volume1/docker/rongke-workbench/functional-parity-prep-20261117/source/scripts/deployment/parity_test_candidate.py

# Windows：现有解释器，隔离内存库，不启动8899
D:/程序/cost-database/.venv/Scripts/python.exe manage.py test tests.workbench.test_document_library_parity tests.workbench.test_parity_known_gaps --settings=backend.settings_web_test --noinput
```

数据库、正式口令、会话密钥和原件不纳入Git或报告包。截图与汇总是项目私有业务证据，原始失败日志和最终结果一并保留。所有功能计数来自74行清单，测试/浏览器数量来自执行结果，不用HTTP 200推算通过数。

## 关键代码定位

| 修复或证据 | 精确位置（实现提交 f45b79a） |
|---|---|
| 授权目录树、编号及筛选 | backend/workbench/document_library.py:44 |
| 合同名称和真实编号关联 | backend/workbench/document_library.py:17 |
| 资料库与按权台账导出 | backend/workbench/document_views.py:45 |
| 正文检索同范围约束 | backend/workbench/document_views.py:67 |
| NAS协议目录映射 | backend/workbench/framework_agreements.py:21 |
| 批量建议AI范围入口 | backend/workbench/document_middleware.py:172 |
| 建议导出逐来源检查 | backend/workbench/analysis_views.py:84 |
| 驾驶舱未知来源拒绝 | backend/suppliers/cockpit.py:109 |
| 目录内未授权兄弟文件计数测试 | tests/workbench/test_document_library_parity.py:158 |
| 导出隔离测试 | tests/workbench/test_document_library_parity.py:134 |
| 未关闭业务差异复现 | tests/workbench/test_parity_known_gaps.py:16 |

代码和脱敏清单/执行结果提交到独立分支。真实截图、私有验收工作簿和原始日志随私有报告包交付，并留存NAS准备目录；不强制把业务截图或数据库加入源代码仓库。
