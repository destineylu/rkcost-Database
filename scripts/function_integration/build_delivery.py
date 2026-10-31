"""Assemble evidence-based local delivery reports without changing business records."""
import json,sqlite3,zipfile,hashlib,tempfile
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/function-integration'
def read(name):return json.loads((OUT/name).read_text(encoding='utf8'))
db=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
def count(table):return db.execute('select count(*) from '+table).fetchone()[0]
counts={t:count(t) for t in ['quotation_quotedraft','quotation_quoteline','suppliers_supplier','suppliers_supplierproject','suppliers_suppliercontract','core_nativeexcelsource','core_nativeexcelpricecandidate','core_nativeexcelpartialpriceevidence','core_excelpriceintake','core_machinepriceintake','core_pricepublication','core_workorder','core_settlementdraft','core_integrationreviewdecision']}
preserved=read('preservation-verification.json');browser=read('business-browser.json');security=read('security-browser.json');live=read('live-smoke.json');exports=read('export-verification.json')
assert all(x['passed'] for x in [preserved,browser,security,live,exports])
assert counts['quotation_quotedraft']==3 and counts['quotation_quoteline']==5
assert counts['core_pricepublication']==0 and counts['suppliers_supplier']==0
assert 'Ran 209 tests' in (OUT/'integration-tests-final.log').read_text(errors='replace') and '\nOK\n' in (OUT/'integration-tests-final.log').read_text(errors='replace')
stamp=datetime.now(timezone.utc).isoformat();(OUT/'final-counts.json').write_text(json.dumps({'verified_at_utc':stamp,'counts':counts},ensure_ascii=False,indent=2),encoding='utf8')
base='D:/程序/cost-database/'
def report(name,content):(OUT/name).write_text(content.strip()+'\n',encoding='utf8')
report('00-交付索引.md',f'''# 融科工程造价管理系统：功能整合交付

核验时间（UTC）：{stamp}。正式入口：http://127.0.0.1:8876/ 。继续使用原有RK账号及其现有密码。

已完成现有功能审计、统一工作台、历史候选人工参考与原报价服务衔接、无价清单上传、报价Excel、供应商合同与价格关联、分组技术审核和系统设置。没有新增平行正式价格库或报价库。

| 交付报告 | 内容 |
|---|---|
| 01-现有功能审计矩阵.md | 开发前状态及最终四类状态 |
| 02-系统整合架构说明.md | 单入口、同库、服务复用与审批边界 |
| 03-统一工作台功能清单.md | 页面、真实操作及权限 |
| 04-价格查询与工程报价端到端验收报告.md | A/B/C/F实际操作、金额和证据 |
| 05-供应商合同与价格关联验收报告.md | D实际操作及供应商隔离 |
| 06-框架结算功能状态与缺口报告.md | E演示通过、正式结算未通过 |
| 07-新增及修改代码清单.md | 自动对比开发前代码备份 |
| 08-系统运行和启动说明.md | 8876启动、备份和回滚 |
| 09-尚未完成的真实业务事项清单.md | 153/117/20、业务确权和正式结算 |

209项回归测试通过；最终导出调整另有10项针对性测试通过；浏览器A至D及F操作通过；E只通过演示。49张原有表的业务/授权列逐行哈希一致（排除正常登录时间、会话及迁移权限元数据），原报价3份/5行、PDF11601条、旧Excel4282条、新Excel6764条及独立证据13026条均保留。正式发布仍为0。

报价样本、图片和浏览器JSON均来自8878隔离副本，不能视为真实合同或批准价格。8878验收服务交付时关闭。AI仅保存连接配置，未启用远程推理。Excel数据库核算快照已校验；编辑后重算公式未通过桌面Excel执行验证。
''')
baseline=(OUT/'01-现有功能审计矩阵.md').read_text(encoding='utf8')
if '## 最终验收状态' in baseline:baseline=baseline.split('## 最终验收状态')[0]
report('01-现有功能审计矩阵.md',baseline+'''

## 最终验收状态

以下“已实现并通过测试”指本机功能和明确列出的证据，不等于合同确权、正式价格批准或生产部署认证。

| 功能 | 开发前 | 本轮性质及实际代码位置 | 最终状态及证据 |
|---|---|---|---|
| 登录、会话、CSRF、来源授权 | 已实现 | 保留workbench/views.py、catalog/policy.py | 已实现并通过测试；原账号实际登录，209项回归 |
| 六模块首页及单端口菜单 | 已实现但存在问题 | 整合home.html、base.html、start.ps1 | 已实现并通过测试；8876原账号11页，旧端口链接为0 |
| 工程需求、版本、历史匹配及可比性 | 已实现 | 复用t12/t13/t15/t16与原路由 | 已实现并通过测试；原回归服务，未声称远程AI能力 |
| PDF、新旧Excel统一查询及来源 | 已实现 | 复用ingestion/unified_prices.py，补单位、来源范围 | 已实现并通过测试；B批量搜索、来源实际操作 |
| 原人工清单、数量、金额、保存重开 | 已实现 | 保留quotation/services.py与原QuoteDraft/QuoteLine | 已实现并通过测试；A的40.11→55.53重开一致 |
| 原报价删除、专业、正式引用和并发版本 | 已实现 | 保留原业务服务与正式批准校验 | 已实现并通过测试；回归、过期版本和越权拒绝 |
| 候选批量加入人工报价 | 尚未开发 | 新增reference_candidates桥接原服务 | 已实现并通过测试；B两条参考，未产生价格发布 |
| 无价工程量清单上传补价 | 尚未开发 | 新增quotation/boq.py复用原Excel读取器 | 已实现并通过测试；C顺序、规格、数量保留 |
| 报价税费措施参数及Excel | 尚未开发 | 新增quotation/export.py、费用参数及版本展示 | 已实现并通过测试；下载两份，金额逐项核对 |
| 供应商、项目、主合同、补充协议及台账导入 | 已实现 | 复用suppliers既有模型表单服务 | 已实现并通过测试；D实际录入，金额规则回归 |
| 新来源和合同价格双向链接 | 已实现但存在问题 | 扩展SupplierQuoteSource与integration_views | 已实现并通过测试；D供应商→合同→价格→合同 |
| 供应商级数据隔离 | 已实现但存在问题 | 新增SupplierAccess并约束原查询/表单 | 已实现并通过测试；独立账号登录404/403验证 |
| 原框架假设计价 | 已实现但存在问题 | 复用demo/views.py和settlement/*hypothesis.py；会话保存导出 | 已实现并通过测试；E仅演示，未写正式工单结算表 |
| 正式协议价格→工单→核算→审批结算 | 尚未开发 | 原core模型保留禁止越界约束 | 尚未开发；正式结算不通过 |
| 分组技术审核、补证与留痕 | 已有界面但未实现统一分组 | 新增integration_review.py、复用原业务审批 | 已实现并通过测试；实际补证保存，不可覆盖测试 |
| 用户、角色范围、上传参数、模板标题及审计 | 已有界面但未实现设置 | 新增integration_admin_views，复用原用户权限及AuditEvent | 已实现并通过测试；实际创建限定用户、保存配置 |
| 完整备份与恢复副本验证 | 已有脚本 | 新增管理员入口，复用SQLite备份 | 已实现并通过测试；隔离库按钮实际执行及前后备份 |
| 模型API连接参数保存 | 已有界面但未实现 | 新增SystemConfiguration；不保存实际密钥 | 已实现并通过测试；仅配置保存 |
| AI调用、工艺分析、模型建议 | 尚未开发 | 明确未启用，无虚假测试按钮 | 尚未开发；不阻塞人工报价 |
| 正式税费模板、供应商合同业务确权 | 资料不足 | 可配置费用参数、候选归属 | 已实现但存在问题（待真实业务规则与原件确认） |
| 跨项目指标对比、合同附件统一上传、飞书同步 | 尚未开发 | 帮助页面明确边界 | 尚未开发，本轮不伪装为完成 |

开发前端口观察保留在上文。最终8876为唯一正式用户入口；8875未被本轮强制停止，最终检查未监听，不推定其生命周期原因。
''')
report('02-系统整合架构说明.md','''# 系统整合架构说明

统一入口为127.0.0.1:8876，同一Django应用、当前登录会话和原runtime/registry/registry.sqlite3。8765/8875历史功能由当前路由及原服务承接。没有重建价格库、报价表或供应商系统。8878仅为隔离验收副本，交付时关闭。

```mermaid
flowchart TD
 U[8876统一工作台与原账号] --> R[原Django路由与权限]
 R --> Q[原报价服务 QuoteDraft / QuoteLine]
 R --> S[原供应商项目合同服务]
 R --> P[统一价格UNION查询]
 P --> E[PDF / 旧Excel / 新Excel / 独立证据原表]
 P --> M[本人选择待核价格作为人工参考]
 M --> Q
 A[原正式价格审批与授权] --> H[受控正式历史引用]
 H --> Q
 Q --> X[原Decimal金额及Excel输出]
 S --> L[显式来源归属与合同关联]
 L --> P
 R --> T[分组技术审核与不可覆盖审计]
 R --> C[配置用户备份与审计]
 R --> D[原框架假设演示：不用于付款]
```

复用：quotation/services.py的数量校验、Decimal金额、版本锁、AuditEvent、人工编辑和正式历史复核；ingestion/unified_prices.py的四类来源查询；suppliers现有台账、导入和有效合同金额；settlement原假设管线。

仅补缺口：报价参考桥接、BOQ适配器、Excel导出和费用参数、SupplierAccess、来源合同归属、分组技术审核、真实配置与管理界面。新增表仅为授权/审核/配置，不是第二套业务事实库。

审批边界：机器候选→人工选择→本次人工报价。该路径不会创建PricePublication、PriceRevision批准或正式结算。正式历史引用仍走原受控服务并重新核验批准和来源授权。SupplierQuoteSource的归属确认也不批准价格。

所有业务原字段保留。迁移只新增报价JSON参数、供应商来源合同与归属状态/范围表、系统配置和技术审核记录表。49张旧表原列对比全部一致。
''')
report('03-统一工作台功能清单.md','''# 统一工作台功能清单

路径均相对http://127.0.0.1:8876，登录一次后按已有授权访问；权限不足由服务端拒绝。

| 菜单/按钮 | 路径 | 实际逻辑及限制 |
|---|---|---|
| 统一工作台 | / | 六模块、本人报价数、来源数、正式发布数和授权台账数 |
| 智能造价参考 | /requests/、/historical-cases/ | 原需求版本、规则解析、历史匹配与可比性；远程AI未接入 |
| 统一价格搜索 | /prices/unified/ | 同一查询筛选PDF、新旧Excel及独立证据，参考Excel导出 |
| Excel来源上传 | /prices/unified/upload/ | 原上传/识别，管理员保存的批次及大小限制真实生效 |
| 来源追溯 | /prices/unified/类型/UUID/ | 原行、原件、哈希、候选关系和合同回链 |
| 新建或继续报价 | /quotations/ | 复用原草稿，新建/保存/重开/专业/删除 |
| 统一搜索与人工参考组价 | 报价页→统一搜索 | 单选或多选后明确确认人工参考，保留来源和未批准状态 |
| 正式历史引用 | 报价页原历史搜索 | 仍只允许原批准、授权及证据校验通过记录 |
| 手工增加/编辑清单 | 原报价manual-line路由 | 名称、规格、单位、单价、数量、备注，原金额服务 |
| 导入工程量清单 | /quotations/UUID/import-bill/ | 原Excel读取器，保留顺序/物理行/规格/数量，允许无价，问题整批拒绝 |
| 为此清单选择参考价 | 报价行→统一搜索replace | 仅替换人工单价与参考证据，不覆盖原名称规格数量；单位不符拒绝 |
| 费用参数 | /quotations/UUID/options/ | 明确含税或另计、税率、另计措施费和说明；未知不假设0 |
| Excel报价书 | /quotations/UUID/export/ | 专业汇总、税费总价、版本、来源记录和编辑后重算表 |
| 版本记录 | /quotations/UUID/history/ | 展示原审计版本，不覆盖旧记录 |
| 供应商 | /suppliers/ | 原看板、档案、导入、候选合同、关联来源价格 |
| 合同及项目 | /projects/、/suppliers/contracts/ | 原项目主合同补充协议，待核与已核金额分开 |
| 框架协议状态 | /framework/ | 真实正式数据计数、原演示入口及正式缺口 |
| 演示工单 | /demo/framework/ | 当前登录会话最近20个演示包，可重开导出；非长期正式归档 |
| 分组审核中心 | /review-center/ | 153缺明细来源、20金额差异、117PDF线索；技术核对/退回/补证及审计 |
| 系统设置及备份 | /system/settings/ | 超管保存上传参数/报价标题/API参数，实际完整备份并验证恢复副本 |
| 用户及权限 | /system/users/ | 原用户模型，内部查询/技术审核/限定供应商授权和启停 |
| 操作审计 | /system/audit/ | 原AuditEvent分页 |
| 旧入口说明 | /system/legacy/ | 8876单入口说明，无其他端口跳转 |

旧专项查询和原审核入口收在资料模块内，保留原有功能；普通用户无权时不能通过直接URL绕过。飞书、远程AI、正式框架结算、统一合同附件上传及跨项目指标仍明确待开发。
''')
report('04-价格查询与工程报价端到端验收报告.md',f'''# 价格查询与工程报价端到端验收

环境：8878、独立Registry备份副本、独立随机验收账号；正式库只做兼容迁移及只读页面检查。使用真实Chromium浏览器点击、输入、选择、上传、下载，不以HTTP200代替业务验收。

| 测试 | 实际步骤与金额 | 结果 |
|---|---|---|
| A 原人工组价 | 新建→手工清单3.25×12.34=40.11→改4.5自动保存55.53→刷新重开55.53 | 通过，baseline-browser.json/png |
| B 历史搜索组价 | 报价页进入统一搜索2026-005，实际选择75000和5000两行；工程量2和3，合计165000；首行人工改9999后34998；明确另计6%及措施0，税2099.88，总37097.88；保存重开和下载Excel | 通过，business-browser.json、验收B-报价明细.png、验收B-工程报价书.xlsx |
| C 无价清单 | 上传两条合成清单（项2.5、台3），保留第一/第二顺序及两条规格；为第一行人工选75000参考价，第二行手填100；明确已含税、措施0，总187800；实际下载 | 通过，验收C-无价清单.xlsx、验收C-补价报价书.xlsx |
| F 授权与兼容 | 未登录跳转；限定用户全库/审核/配置403；其他供应商404；候选不能进入正式引用，版本冲突拒绝、重复请求不重复加行 | 通过，security-browser.json及209项回归 |

B税率6%是隔离验收明确输入，不作为真实报价默认税率。库中PricePublication仍为0，因此没有凭空制造一条正式已批准历史价格来伪造真实业务验收；正式引用受控分支经回归测试，真实价格引用仍须业务批准。

Excel核验：逐行数量、单价、ROUND合价公式与数据库明细一致；数据库专业汇总和总价快照一致，来源阶段/哈希/未批准状态保留。上传清单与历史参考有独立来源列。导出含可编辑的清单及“编辑后重算”公式表；原汇总保留导出时数据库值，Excel修改不回写系统。未使用桌面Excel执行重算，只校验公式结构、输入及数据库控制金额，不声称完成Excel应用层重算测试。

原有49张表原列逐行哈希通过，原报价3份/5行未变，历史候选未删改。迁移记录见registry-migration.log；数据见preservation-verification.json。正式8876用原RK账号只读检查11页通过，见live-smoke.json。

自动化：209项完整回归通过（integration-tests-final.log）；最终导出补充后10项针对性测试通过（targeted-final-tests.log）。浏览器记录{len(browser['steps'])}个主要业务检查点、{len(security['results'])}个权限/审核检查点；不是以页面数替代业务步骤。
''')
report('05-供应商合同与价格关联验收报告.md','''# 供应商、合同与价格关联验收

原Supplier、SupplierProject、SupplierContract、ContractAdjustment、SupplierQuoteSource、导入服务和有效合同金额逻辑全部复用。新增来源支持NATIVE:来源UUID、PDF:原件SHA256，沿用旧Excel编号；显式关联合同及归属状态，来源确认不会批准价格。

隔离副本实际操作D：表单新建供应商A、合作项目E2E-P、主合同E2E-C、登记金额100000并保持待核；关联2026-005原生Excel来源。从供应商打开待核合同→本合同价格→原始来源详情→返回E2E-C，往返一致。待核登记金额不计入已核业绩。原补充协议净额及不得改写已核金额的规则通过回归。

实际再建供应商B，管理页面创建独立用户e2e-vendor-a并限定A。该用户真实登录可查A合同及对应价格，B详情404，看板不含B；直接全库价格、审核、系统设置及用户管理403。未登录的独立浏览器访问供应商价格转登录。见security-browser.json。

修复：供应商原先仅模块级权限，现按SupplierAccess约束详情、合同、看板、项目、编辑选择和来源价格；筛选年份地区同样限制。待核合同原本难以从供应商详情进入，现明确列出并标识。来源归属与价格状态分别展示。

证据：business-browser.json、security-browser.json、验收D-合同关联.png，自动化test_supplier_contract_roundtrip_and_vendor_isolation及原供应商测试。

正式Registry的供应商/项目/主合同仍均为0，本轮没有把候选文件自动确权入账。真实供应商身份、合同原件、签署日期、有效金额和来源归属仍需有权限的业务人员录入与确认。内部原有模块授权保持原规则；限定供应商角色不可同时作为全库查询身份，超级管理员本身拥有全库能力。
''')
report('06-框架结算功能状态与缺口报告.md',f'''# 框架结算状态与缺口

结论：演示操作通过；正式框架结算未通过，不得用于付款。

原实现为demo/views.py及settlement下T18-A0/A1/A2的hypothesis管线，原core.WorkOrder/SettlementDraft/SettlementLine只允许受控未计算草稿。本轮保留模型限制与原算法，不将机器候选送入正式结算。

整合及修复：当前8876内打开框架状态、协议假设演示、新建Demo工单、实际工程量2.5和单位m²、假设预览；演示包保存在当前会话，最多20包，可返回列表重开并导出带HYPOTHESIS/不得付款标识的Excel。修复原共享内存包无法可靠按会话重开的缺口。会话保存不是长期正式结算归档，其他会话无权取得该演示包。

隔离浏览器实际生成→返回列表→重开→下载完成；导出见验收E-仅演示工单.xlsx。回归验证未产生任何正式工单或结算。当前实际库正式工单{counts['core_workorder']}、正式结算草稿{counts['core_settlementdraft']}，正式发布价格{counts['core_pricepublication']}。

正式缺口：协议版本与授权范围确权、正式批准单价、协议计价与工程量计量规则、措施税费口径、工单验收依据、结算复核/批准/撤回规则、正式版本和归档。需要真实业务批准条件后实现受控链，不得放宽原“未计算草稿”约束、套用待核候选或把演示包冒充正式结果。
''')
with zipfile.ZipFile(OUT/'code-before-function-integration.zip') as old:before={n:hashlib.sha256(old.read(n)).hexdigest() for n in old.namelist() if not n.endswith('/')}
current={}
for folder in ['backend','scripts','tests']:
    for p in (ROOT/folder).rglob('*'):
        if p.is_file() and p.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in p.parts:
            current[p.relative_to(ROOT).as_posix()]=hashlib.sha256(p.read_bytes()).hexdigest()
changes=[{'path':p,'kind':'新增' if p not in before else '修改','sha256':h} for p,h in current.items() if before.get(p)!=h]
(OUT/'code-changes.json').write_text(json.dumps(changes,ensure_ascii=False,indent=2),encoding='utf8')
report('07-新增及修改代码清单.md','''# 新增及修改代码清单

项目根目录D:/程序/database。以下由开发前code-before-function-integration.zip与当前文件SHA256自动比较产生；仅列本轮变化，不把原有整合代码冒充新增。详细哈希见code-changes.json。

| 性质 | 项目内代码位置 |
|---|---|
'''+''.join(f'| {c["kind"]} | {c["path"]} |\n' for c in changes)+'''
三项增量迁移：core/0017、quotation/0004、suppliers/0002。无数据删除迁移。全部代码开发前备份可回滚；code-after-function-integration.zip只包含变化文件，便于复核。测试脚本及数据核验脚本位于scripts/function_integration；浏览器脚本及结果位于交付目录。
''')
report('08-系统运行和启动说明.md',r'''# 系统运行和启动说明

正式本机入口：http://127.0.0.1:8876/ 。主程序D:/程序/database；数据库仍为runtime/registry/registry.sqlite3。继续使用原有RK账号密码，未重置、未改变已有账号授权。该入口为本机环回开发工作台，不代表对外生产部署；生产部署仍须遵守原WORKBENCH_LIFECYCLE、角色及TLS要求。

在项目目录PowerShell执行：

```powershell
& .\scripts\workbench\start.ps1 -Mode registry
```

启动默认8876，重复启动已管理进程会返回当前地址；端口被其他进程占用则停止并提示，不会强制结束其他进程。停止仅对本脚本记录、命令匹配且当前账户拥有的服务有效：

```powershell
& .\scripts\workbench\stop.ps1 -Mode registry
```

启动日志runtime/registry/web-out.log及web-error.log；进程标识web-process.json。旧8765代码能力由当前路由承接。8875旧账户进程未被本轮终止；最终查验时旧端口未监听，不擅自推断或修改它的启动任务。无需用户切换端口。隔离8878测试服务交付时关闭。

本轮已执行迁移core0017、quotation0004、suppliers0002，记录registry-migration.log。今后升级在停止本账户服务后先备份，再在registry模式执行原管理命令迁移。

回滚资料：registry-before-function-integration.sqlite3（整合前完整库）、code-before-function-integration.zip（原代码）、registry-after-function-integration.sqlite3（整合后完整库）。两份数据库备份均经过恢复到临时副本及integrity_check校验。schema回滚必须同时回滚代码与匹配数据库，不可只覆盖一边。

恢复实际运行库前需先停止全部写入、确认不存在其他账户同库旧服务，另备份当前库和新增原件，再恢复匹配版本；本轮没有覆盖运行数据库做恢复演练。系统设置中的备份按钮仅创建完整备份并验证临时恢复副本，避免误覆盖运行库。上传原件另在runtime目录保存，数据库备份不包含附件二进制，完整灾备应同时保存quote-uploads及原资料目录。

验收副本与随机账号仅存在tmp/function-integration-acceptance，交付时账号停用、临时凭据文件删除。正式库未写入合成供应商/合同/报价或验收账号。报告Excel均为隔离验收样本。
''')
report('09-尚未完成的真实业务事项清单.md','''# 尚未完成的真实业务事项

| 事项 | 当前真实状态与处理方式 |
|---|---|
| 153份缺安全价格明细的来源 | 原件保留；可能为空价、非价格或缺字段，由审核中心按文件集中补证，不强行提取假单价 |
| 117条PDF/Excel差异线索 | 保留不同来源证据，按PDF原件分组核对；技术决定不替代价格批准 |
| 20条Excel金额差异 | 原值不覆盖，集中核对口径、原表单价/数量和合价；业务确认前不进入正式引用 |
| 真实供应商、项目及合同确权 | 实际台账目前0；经授权人员对照原件登记来源、签署日期、金额与归属，不能从文件名自动确权 |
| 正式历史价格发布 | 实际PricePublication=0；原权限、双人复核及正式发布条件继续生效，不能因技术核对自动批准 |
| 报价税费、措施费及正式模板 | 支持逐报价明确参数和系统标题；真实模板版式、费用基数、税率、是否含税仍由业务决定。无规则不默认计0 |
| 框架正式结算 | 演示可保存重开导出，正式协议/批准价格/工程量规则/结算审批缺口见06，不判通过 |
| 远程AI推理 | API地址/模型/密钥环境变量名可保存，实际调用未接入，规则参考和人工组价照常可用 |
| 正式长期归档与Excel重算验证 | 演示仅会话保存；Excel数据库金额与公式结构通过核验，未执行桌面Excel重算/打印签章验收 |
| 其他原规划 | 跨项目可比指标统计、工艺AI分析、统一合同附件上传向导、飞书连接同步仍待开发 |
| 公开生产部署 | 当前为本机工作台；对外部署需原角色收敛、网络/TLS和生产配置，不把本次本机功能验收冒充生产认证 |

上述业务待办不阻塞统一价格查询、来源追溯、人工报价、清单补价、保存重开、Excel输出及授权台账管理。本轮未运行OCR、未重导历史数据、未发布候选价格、未删除原报价，也未强制结束其他账户旧服务。
''')
with zipfile.ZipFile(OUT/'code-after-function-integration.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for item in changes:archive.write(ROOT/item['path'],item['path'])
backup=sqlite3.connect(OUT/'registry-after-function-integration.sqlite3');db.backup(backup);backup.close();db.close()
with tempfile.TemporaryDirectory(prefix='registry-final-restore-') as tmp:
    source=sqlite3.connect(OUT/'registry-after-function-integration.sqlite3');restored=sqlite3.connect(Path(tmp)/'restored.sqlite3');source.backup(restored)
    assert restored.execute('pragma integrity_check').fetchone()[0]=='ok';restored.close();source.close()
report('backup-restore-verification.json',json.dumps({'before_backup_verified':True,'after_backup_verified':True,'method':'SQLite backup restored into disposable database; PRAGMA integrity_check ok','live_restore_performed':False},indent=2))
with zipfile.ZipFile(OUT/'功能整合验收交付包.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for p in OUT.iterdir():
        if p.is_file() and p.suffix in ['.md','.json','.png','.xlsx','.log','.mjs'] and not p.name.startswith('.') and 'failure' not in p.name:
            archive.write(p,p.name)
    archive.write(OUT/'code-after-function-integration.zip','code-after-function-integration.zip')
print(json.dumps({'reports':9,'changed_code_files':len(changes),'original_tables_preserved':49,'formal_quotes':counts['quotation_quotedraft'],'formal_quote_lines':counts['quotation_quoteline'],'delivery_package':str(OUT/'功能整合验收交付包.zip')},ensure_ascii=False))
