"""Assemble evidence-backed local delivery; never creates business approvals."""
import json,sqlite3,hashlib,zipfile,tempfile,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'runtime/registry/business-phase'
def write(name,text): (OUT/name).write_text(text.strip()+'\n',encoding='utf8')
def load(name):return json.loads((OUT/name).read_text(encoding='utf8'))
summary=load('candidate-extraction-summary.json')
assert summary['packages']==1491 and summary['supplier_name_candidates']==373
for name in ['business-browser.json','real-excel-browser.json','batch-security-browser.json','live-smoke.json','export-verification.json','preservation-verification.json']:
    assert load(name)['passed'],name
assert 'Ran 232 tests' in (OUT/'regression-tests-final.log').read_text(encoding='utf8')
db=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
counts={t:db.execute('SELECT count(*) FROM '+t).fetchone()[0] for t in ['suppliers_supplier','suppliers_supplierproject','suppliers_suppliercontract','suppliers_businessmastercandidate','suppliers_businessmasterdecision','core_pricepublication','core_workorder','core_settlementdraft','quotation_quotedraft','quotation_quoteline']}
assert counts['suppliers_businessmastercandidate']==1864
assert all(counts[t]==0 for t in ['suppliers_supplier','suppliers_suppliercontract','suppliers_businessmasterdecision','core_pricepublication','core_workorder','core_settlementdraft'])
assert counts['quotation_quotedraft']==3 and counts['quotation_quoteline']==5
target=OUT/'registry-after-business-phase.sqlite3'
if target.exists():raise SystemExit('Refusing to overwrite final backup')
dest=sqlite3.connect(target);db.backup(dest);db.close()
assert dest.execute('pragma integrity_check').fetchone()[0]=='ok'
with tempfile.TemporaryDirectory() as temp:
    restored=sqlite3.connect(Path(temp)/'restored.sqlite3');dest.backup(restored)
    assert restored.execute('pragma integrity_check').fetchone()[0]=='ok';restored.close()
dest.close()
snapshot={};before={}
with zipfile.ZipFile(OUT/'code-before-business-phase.zip') as archive:
    before={n:hashlib.sha256(archive.read(n)).hexdigest() for n in archive.namelist()}
for folder in ['backend','scripts','tests']:
    for p in (ROOT/folder).rglob('*'):
        if p.is_file() and p.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in p.parts:
            snapshot[p.relative_to(ROOT).as_posix()]=p
changes={'new':[],'modified':[],'removed':sorted(set(before)-set(snapshot))}
with zipfile.ZipFile(OUT/'code-after-business-phase.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for name,p in sorted(snapshot.items()):
        archive.write(p,name)
        digest=hashlib.sha256(p.read_bytes()).hexdigest()
        if name not in before:changes['new'].append(name)
        elif before[name]!=digest:changes['modified'].append(name)
write('changed-code.json',json.dumps(changes,ensure_ascii=False,indent=2))
write('final-live-state.json',json.dumps({'timestamp_utc':datetime.now(timezone.utc).isoformat(),'counts':counts,'backup_restore_integrity':'ok','real_approvals_created':0,'browser_tests_simulation_only':True},ensure_ascii=False,indent=2))

write('00-交付索引.md',r'''
# 融科工程造价系统：真实业务试运行阶段交付

系统地址：http://127.0.0.1:8876/ 。实际项目为 `D:\程序\database`；`F:\程序\database` 未作为项目或数据库使用。

程序开发、隔离流程验收及本机正式库部署已完成。232项自动测试通过，隔离浏览器完成A—E业务流程，正式8876完成15个入口检查。真实合同、真实价格和真实结算没有被自动批准；当前正式库仍等待授权人员开展业务确认。

| 交付 | 内容 |
|---|---|
| [01-真实业务主数据建设报告](01-真实业务主数据建设报告.md) | 提取范围、候选与业务确认边界 |
| [02-供应商及合同候选台账](02-供应商及合同候选台账.md) | Excel、JSON、来源与名称候选 |
| [03-历史价格确认流程及测试报告](03-历史价格确认流程及测试报告.md) | 原生Excel集中双审和独立发布 |
| [04-正式框架结算功能说明](04-正式框架结算功能说明.md) | 协议、工单、计算与冻结 |
| [05-工单及结算业务操作说明](05-工单及结算业务操作说明.md) | 按角色操作、导入与更正 |
| [06-端到端测试及浏览器验收报告](06-端到端测试及浏览器验收报告.md) | 真实原件与模拟审批的区分 |
| [07-数据库迁移备份和回滚记录](07-数据库迁移备份和回滚记录.md) | 前后备份、代码包、恢复步骤 |
| [08-已实现及未实现功能清单](08-已实现及未实现功能清单.md) | 范围、限制和数据质量收尾 |
| [09-仍需用户进行的业务确认事项](09-仍需用户进行的业务确认事项.md) | 真实试运行前的业务决定 |
| [10-正式系统访问地址及启动说明](10-正式系统访问地址及启动说明.md) | 8876、原账户及本地启动 |

主要交付数据：1,491个合同资料包、373个公司名称候选、168组未合并名称线索、4,600份来源证据。正式库保留原3份报价、5条报价明细；原始业务及权限相关52表原列保留检查通过。正式供应商、合同、价格发布和结算记录均为0，此数字表示尚未业务确权，不代表开发未完成。

Excel台账位于 `outputs/business-phase/供应商及合同候选台账.xlsx`；完整证据位于 `真实资料候选台账.json`。`business-phase-delivery.zip` 包含说明、数据和验收证据；数据库和代码前后备份单独存放在本目录，不放入交付压缩包，避免混淆恢复版本。备份完整性见 `backup-manifest.json`。
''')
write('01-真实业务主数据建设报告.md',r'''
# 真实业务主数据建设报告

沿用原有 Supplier、Project、SupplierContract、ContractAdjustment 和 SupplierQuoteSource；新增的候选及决定表只用于证据暂存与确认记录，没有建立第二套正式供应商合同台账。

读取 `融科/融科`、`融科/融科2025-2026合同成本` 的4,600份本地合同、Word、Excel及PDF文件，生成1,491个合同资料包和373个公司名称候选。684个不同Excel文件哈希形成技术摘要。提取读取错误为0；该指标不表示扫描PDF或旧Word正文已完整识别。未做OCR、未重新导入价格库，原件未改写。

每份来源保留路径、SHA256、文件类型、读取状态及可用的原生Excel来源ID。正文、表头、文件名及目录可产生合同编号、公司名称、项目/楼栋/楼层、日期、金额、合同类型/补充协议和阶段线索；缺失字段保持空缺。项目和楼栋目录属于定位线索，不自动成为已确认项目名称。金额和日期保留原文与位置，不自动当作签署金额、签署日期。

DOCX读取保存段落；旧DOC仅取二进制文字弱线索；PDF沿用已有来源关系及文件证据。公司候选可能包括甲方、设计单位、招标方、错分词和文件名片段，373不是正式供应商数量。168组名称相似关系仅用于人工检查，未自动合并身份。

主数据入口 `/business/master-data/` 支持集中查询、合同/供应商分类、来源查看和导出。详情页区分提取候选、技术核验、人工确认/退回；决定追加保存，原候选快照保持不变。授权审核人员需选取实际证据、明确真实名称与身份、项目、合同编号、日期、金额和依据；确认后才进入原正式台账。同名不能代替身份证明。名称不同的已有供应商必须明确确认别名关系。

重复资料包可选择“关联已有合同”，必须明确同一合同并校验供应商、编号、日期及金额，避免为了多来源重复创建主合同。补充协议必须选择已确认主合同、签署日期、增减金额和原件证据；减项不能导致负合同总额。原生价格来源归属冲突会拒绝操作。

正式库本次只保存1,864条候选（1,491合同包+373公司名），人工决定、正式供应商、正式合同均为0。真实资料包的技术核验和全部模拟业务确认均在隔离副本进行，不回写正式库。
''')
write('02-供应商及合同候选台账.md',r'''
# 供应商及合同候选台账

可筛选Excel：`outputs/business-phase/供应商及合同候选台账.xlsx`。四个工作表分别为合同资料包1,491行、公司名称候选373行、名称匹配待核168行、来源证据4,600行，均含明确待核状态。工作表已设置筛选和冻结表头；完整长文本可在单元格中查看或调整行高，原始机器证据以JSON为准。Excel为交付时点快照，编辑Excel不修改系统，也不构成业务批准。

| 文件 | 用途 |
|---|---|
| 真实资料候选台账.json | 完整候选字段、原文/单元格位置、文件路径/哈希、原生来源关系及候选快照键 |
| 供应商名称候选匹配.json | 168组未合并的相似名称 |
| 原生Excel技术分类.json | 文件表头、可读价格、金额核验与不足摘要 |
| 候选提取问题.json | 本次读取错误为空数组，不能推导为全部业务字段完整 |
| candidate-extraction-summary.json | 真实文件统计及未自动批准说明 |
| candidate-workbook-verification.json | 工作表行数及源文件对应 |

在线查询入口：http://127.0.0.1:8876/business/master-data/ 。来源原件通过授权访问并核对哈希，失配原件不作为原证据继续使用。合同包不保证等于一份独立签署合同，需授权人员确认拆分、重复或补充关系。
''')
write('03-历史价格确认流程及测试报告.md',r'''
# 历史价格确认流程及测试报告

沿用 Registry 的 SourceAsset、Occurrence、Evidence、ContractVersion、PriceLine、PriceRevision、ReviewDecision、PricePublication、SourceGrant 和原审计对象。新增 ContractPriceSubmission 仅将同一合同、原生来源及价格阶段的一组原Revision集中办理；没有第二套价格数据库。

流程：确认真实主合同及Excel归属 → 创建带明确原件位置、适用期、范围、计量及税费口径的合同/框架版本 → 展示整表技术校验 → 选择技术一致明细集中提交 → 两名不同授权人员独立审核 → 第三名发布人员按授权范围发布。未完成双审、阶段不明、数值异常、来源授权不足和关键字段缺失均不能发布。每批最多500条，技术一致行可集中选择；疑点按合同集中处理。第二审核人提交前不能看到第一人的意见依据。

核算使用Decimal检查数量、单价与合价，保留原生单元格、源行顺序与原单位。成本/费率汇总行、字段不完整或原生金额不符的行不会作为可信完整单价自动发布。金额一致只表示技术一致，不能证明合同签署、供应商身份、价格阶段或税费口径已经批准。

正式历史价格通过原报价服务引用；原PDF引用和人工参考组价继续复用。原生正式价引用会再次检查发布状态、双审人员权限、原件哈希、合同版本、SourceGrant及快照，失效时不会默认为有效正式价。未批准Excel仍可通过原人工参考功能使用，保留待核来源与人工采用值。框架结算用途还需发布人明确允许，普通报价引用授权不会自动变成结算授权。

隔离浏览器使用具名、已授权的第一审核人、第二审核人及独立发布人实际提交表单，没有程序伪造已批准记录。模拟原生价12.34、100完成双审发布，原报价保存重开金额55.53。另以真实2026-005 Excel原价75,000及5,000核查、提交、双审和发布，引用75,000×2=150,000；合同映射及批准均标记为“模拟业务流程验收”，并非真实合同已获批准。

真实库本轮 PricePublication=0。需真实授权人员核查实际签署依据、来源、供料/税费/计量和用途后正式办理。证据见 business-browser.json、real-excel-browser.json、B-真实Excel模拟双审发布.png 及232项测试记录。
''')
write('04-正式框架结算功能说明.md',r'''
# 正式框架结算功能说明

正式入口 `/framework/`，旧演示保留 `/demo/framework/` 并明确区分。框架版本沿用 ContractVersion，关联已确认 SupplierContract 和正式供应商；签署依据、附件、编号、适用期、工程范围、税费/供料/计量、前版本及修订依据写入版本快照。支持授权暂停、恢复和终止，终止后不能原版本恢复。暂停阻止新工单和后续审批，已经冻结的历史结算仍可按权限查阅。已有协议被新版本替代后不自动跨版本套价，旧版本只保留档案；跨期工单需按实际有效版本拆分确认。

计价规则由经办人提议，另一位授权人员独立确认。必须明确含税/另计、另计税率、计量、逐行到分舍入方式、单价系数、每工单固定调整、适用范围及原件Evidence编号。无调整也须明确填写系数1、调整0，不能靠缺省值猜测。支持有依据的负调整，但不允许负结算净额。两种舍入选择为四舍五入和银行家舍入；每行合价先到分，汇总后计税到分，使用Decimal高精度中间运算。

工单沿用 WorkOrder，保留所有人、项目、日期、源表/源行、原规格、原单位、原顺序及实际工程量附件。支持Excel多工单同批导入；工单编号、工程项目、工作日期及明确的协议单价编号可随行导入。同批任一失败整体回滚，不悄悄留下部分工单。导入后必须检查匹配，不能把相似名称当成协议单价批准依据。

实际工程量必须来自已登记的本次原生Excel计量证据，数值与证据行一致；合同清单工程量不自动作为完工工程量。重复使用同一证据行会被阻止，单位仅允许明确同义写法。当前不支持一行计量证据跨多工单部分分摊；应先形成可追溯的独立计量行。图片、扫描签证的专门计量附件录入界面未实现，不以合同证据替代。

流程：经办保存/提交 → 独立工程量审核 → 经办计算 → 独立结算复核 → 独立结算审批。四个岗位的实际操作者必须不同；具备多个权限也不能自审、自批。计算校验协议有效性、单价发布与结算用途、来源授权、规则版本及测量证据。审批历史及业务事件采用追加记录、哈希链与幂等键，防止重复提交和陈旧页面覆盖。当前状态以业务事件头为准，旧模型status字段仍为创建快照，不作为审批状态绕过入口。

复核/审批可退回；未批准版本按状态允许撤回；已批准内容冻结。更正创建新工单及新结算版本，变更工程量须有新证据，旧批准记录不可覆盖；新版本批准后旧版本记为被替代，保留全历史。正式汇总排除模拟结算和失效版本，支持按工单、类别和供应商汇总。

Excel结算书含项目、供应商、合同、工单、清单顺序/规格/单位、工程量、协议单价、系数、合价、调整、税费、总额、状态、版本、来源和审核历史。未批准和模拟数据有明确标识。导出数值取冻结快照；在Excel编辑不回写批准记录。本次未验证桌面Excel重算及打印效果，不以导出成功替代该验证。
''')
write('05-工单及结算业务操作说明.md',r'''
# 工单及结算业务操作说明

1. 管理员在原“系统用户”界面为实际人员分配主数据审核、合同工单经办、原件登记授权、价格审核/发布、规则确认、工程量审核、结算复核、结算审批等职责。合同经办职责不隐含全局原件登记权限；新增原件由原件管理员登记，并明确授予相关人员SourceGrant。供应商账号不能被赋予内部审核职责，其他供应商原件不能授予该账号。
2. 在“主数据候选”按实际合同筛选，查看证据原件，技术核验后填写真实信息与依据。公司名称先确认身份及甲乙方角色；存在正式合同请选择关联已有合同，补充资料选择主合同，不能重复创建或仅按相似名称合并。
3. 在框架入口选择已确认主合同和已确认归属Excel，核查签署原件位置，明确编号、适用期、工程范围、税费及计量。选定后续人员的原件审核权限，提交协议版本。补充协议指明原版本及新增真实依据。
4. 在合同明细检查整表报告，明确价格阶段与业务日期，批量选择技术一致行提交。两名审核人员分别核查并接受/退回；独立发布人决定引用范围及是否允许结算。若退回，应补全依据再提交，不能通过修改数据库跳过审核。
5. 提议协议计量、税率、舍入及调整规则，另一位人员确认。需要真实原件Evidence编号；界面保留原件记录编号供引用。无业务依据暂不确认相应规则，其余候选整理可继续。
6. 新建工单，选择实际工作日期、项目及协议。Excel基本列使用“项目名称、规格型号、单位、工程量”；多工单增加“工单编号、工程项目、工作日期”，可以增加“协议单价编号”。保持原行顺序，每行工程量必须为明确非负实际值。上传文件会成为计量来源，不能借用合同工程量充当完工量。
7. 核对导入结果和协议单价绑定，确认每行实际证据及规格，保存后提交。工程量审核人查看实际工程量原件并确认；经办人计算；结算复核人核对依据、计量、金额与税费；审批人独立批准。任一岗位无权限、来源授权缺失或与前岗位为同一人时会被拒绝。
8. 批准后重新打开核对冻结版本，再导出Excel。未批准导出带待审状态，模拟导出标记模拟；不能作为真实批准结算提交付款。历史查询须具备合同/来源权限，供应商账号仅能查询授权范围。
9. 出错时按状态退回/撤回；已批准只能发起更正版本。变更计量请上传新的实际证据，重新履行审核。不得覆盖旧批准金额或删除旧历史。

模拟样例仅用于隔离验收：4.5×12.34及2×100，净额255.53；明确另计6%税15.33，含税270.86。此例税率和参数没有写入任何真实框架协议。
''')
write('06-端到端测试及浏览器验收报告.md',r'''
# 端到端测试及浏览器验收报告

最终自动回归：232项全部通过，包含前阶段209项及本轮23项业务测试，耗时123.615秒，系统检查无问题。测试日志中CSRF相关Forbidden是预期拒绝的负向安全案例，整套结果为OK。依据：regression-tests-final.log。

浏览器使用独立SQLite副本和8878端口，正式库没有测试账号或模拟审批。测试通过真实登录、页面填表、提交、审核、下载及重开完成；审批对象没有由准备脚本直接伪造。测试账号退出使用并禁用，临时凭据删除；见 acceptance-cleanup.json。

| 验收 | 实际结果及范围 |
|---|---|
| A合同主数据 | 真实合同包可查证据并技术核查；隔离模拟供应商/项目/合同经授权页面确认后进入原正式模型；另一个真实来源包显式关联同一已确认合同，避免重复主数据。未确认真实合同签署效力。 |
| B历史价格 | 模拟清单及真实2026-005 Excel各完成提交、不同人双审和第三人发布。真实Excel原价75,000及5,000获技术核对，引用75,000×2=150,000保存重开；合同映射和批准仅属模拟验收。 |
| C原有工程报价 | 统一搜索真实Excel参考 → 人工采用75,000与5,000，工程量2/3 → 165,000 → 保存重开 → 原Excel导出。原流程继续通过。 |
| D框架结算 | 规则由第二人确认，实际计量Excel上传，工程量审核、结算复核、审批由不同人完成；净255.53、税15.33、总270.86。冻结重开及导出一致，模拟不进入真实汇总。多工单Excel创建2个独立工单；暂停/恢复实际浏览器操作通过。 |
| E安全 | 未登录保护；无职责403；越权合同/结算404；供应商读取本方资料、跨供应商404，不能管理用户/主数据/结算；管理员为供应商授权他方原件被拒绝。自动测试还验证撤销授权、篡改、重复计量、并发陈旧状态、版本更正及职责分离。 |

证据文件：business-browser.json、real-excel-browser.json、batch-security-browser.json、live-smoke.json、export-verification.json；对应A/B/D、供应商隔离及正式页面截图保存在本目录。隔离数据库保留在 `tmp/business-phase-acceptance/registry-test.sqlite3`，包含明确模拟记录，仅作审计和程序验收，不迁回正式库。

正式8876以原RK账号只读检查15个入口全部通过：工作台、统一价格、报价、供应商、项目、框架、候选、合同新建、三种质量视图、审核中心、用户、设置、帮助。页面未包含旧端口链接。正式候选1,864条，正式业务确认0；原3份报价/5条明细不变。原业务与权限相关52表原列逐项对比通过，数据库integrity_check为ok。

未执行：真实合同的业务批准、真实工程完工确认、真实付款、外部AI推理、公开生产部署、桌面Excel重算/打印和高并发数据库压测。这些未作为已验收成果声称完成。
''')
write('07-数据库迁移备份和回滚记录.md',r'''
# 数据库迁移、备份与回滚记录

实际库：`D:\程序\database\runtime\registry\registry.sqlite3`。开发前用SQLite在线一致性backup保存 `registry-before-business-phase.sqlite3`，并临时恢复执行integrity_check=ok；原56表结构及行数保存在baseline-tables.json。代码前快照code-before-business-phase.zip。

已执行迁移：suppliers.0003_businessmastercandidate_businessmasterdecision；core.0018_contractversion_supplier_contract_workorder_owner_and_more；core.0019_alter_businessaction_target_kind。它们增加候选、确认决定、合同关联、工单来源/所有者、价格集中包、业务事件及权限定义，不自动给原账号赋业务职责。日志见registry-migration.log及registry-migration-final.log。

开发后保存registry-after-business-phase.sqlite3并另行恢复到临时目录校验ok，代码后快照code-after-business-phase.zip；前后文件大小和SHA256在backup-manifest.json。changed-code.json列出新增、修改和删除文件。代码包覆盖backend/scripts/tests中的源码、模板与脚本，不含虚拟环境、全部原始合同和运行时附件；原始融科目录继续保留，不应删除。

preservation-verification.json将52个原业务/授权相关表的原列逐项比较，全部相等；排除迁移、ContentType、Permission、Session表以及auth_user.last_login的正常会话变化。原用户权限、报价、价格证据均保留。新增候选和业务表单独统计，不冒充原表未变化。

回滚必须配套恢复同一时点代码和数据库：

1. 暂停业务写入，用原stop.ps1停止本账号8876；确认其他人员没有正在录入。不得杀死不属于本账号的8875/其他服务。
2. 在独立目录再次一致性备份“当前”数据库及业务上传附件、受控来源文件、会话密钥和现有代码；先保全回滚后仍可能需要的新数据。不能覆盖唯一备份。
3. 将before代码包解压到独立恢复目录，核对压缩包路径和hash，再恢复before数据库，先在隔离路径执行完整性检查。before数据库没有本轮候选与业务记录，采用它会回到本轮实施前状态。不要只替换代码或只回退部分迁移。
4. 核验后由维护人员把匹配的代码及数据库切换到实际项目，保持原件和附件目录、虚拟环境及密钥。启动8876检查登录、原报价、来源证据和原权限。若需要保留本轮候选/业务，使用after配套代码库，而非混搭before。
5. 恢复后再次核对integrity_check及报价行数。此次已验证备份在临时目录可恢复，未对正式库执行破坏性回滚演练。

不得直接复制运行中的SQLite主文件代替在线backup，不能忽略WAL或共享写入；不要执行flush、清库或删除真实原件。代码及数据库备份包含敏感信息，应继续保存在本机授权范围。
''')
write('08-已实现及未实现功能清单.md',r'''
# 已实现及未实现功能清单

| 事项 | 交付状态 |
|---|---|
| 原统一价格查询、人工组价、报价保存重开及导出 | 复用原模块，209项原回归继续通过；仅增加正式原生价适配 |
| 主数据候选与证据、身份匹配线索、集中确认 | 已实现；真实提取1,864条候选，人工业务确认尚未开展 |
| 合同来源归属、补充协议、关联已有主合同 | 已实现，要求实际原件及显式业务字段 |
| 原生Excel合同集中校验、双审及独立发布 | 已实现，沿用原审批与发布机制，拒绝技术校验冒充业务批准 |
| 框架版本、适用期、规则确认、暂停/终止 | 已实现；新版本取代旧版本，旧版档案保留 |
| Excel多工单、实际计量、Decimal金额、独立审批与冻结 | 已实现；更正版本保留旧批准历史 |
| 结算Excel及工单/类别/供应商汇总 | 已实现；待审/模拟明确标识，模拟不计真实汇总 |
| 系统角色、原件授权、供应商隔离、审计 | 沿用原权限并补充显式职责；迁移不自动授权 |
| AI接口准备 | 本地搜索/单位建议和服务边界已准备；远程推理未实现、未调用，AI无批准权限 |

数据质量收尾：153份原无可靠价格文件细分为117份无有效单价表头的非价格/汇总类、17份没有已保存单价的模板类、19份具有价格线索但缺字段或口径待核。分类是技术分流，不能据此删除原件或保证文内不存在任何价格。

20条金额差异回查原生单元格、可读取公式及保存缓存，保留原值和计算差额。旧xls表达式提取能力有限，未用猜测值销项。117条PDF/Excel差异均找到已有新原生Excel候选的关联和文件哈希证据，不表示签署PDF与Excel内容已经业务一致。按合同集中呈现；可信新Excel经过自身正式业务确认即可引用，不要求先完成旧PDF逐条OCR。

质量明细见quality-review.json及在线 `/business/quality/`；无新增全量OCR、无重复价格入库、无自动把20/117项标成已解决。真正有缺字段/口径的19份优先补齐，其他按文件类型和合同归组审查，不要求逐条核对全部技术一致数据。

仍未实现或未验证：跨版本有效期自动拆价/叠加补充版本；计量证据行跨工单部分分摊；独立照片/PDF计量附件上传表单；外部电子签章和付款；远程大模型实际推理；公开生产部署及数据库高并发认证。当前每工单税费和调整按明确规则计算，特殊税种、复杂抵扣、混合计量换算和超出该规则的结算应先补业务配置，不能自行推断。
''')
write('09-仍需用户进行的业务确认事项.md',r'''
# 仍需用户进行的业务确认事项

系统程序和模拟流程已验收，以下需要实际授权人员基于真实原件办理，不能由开发脚本代办：

1. 指定真实主数据审核人、两位价格审核人、独立价格发布人，以及经办、工程量审核、结算复核、审批岗位；为各人授予实际职责与原件范围。保留现有开发RK权限未擅自调整；进入多人生产部署前须按原生命周期程序收敛其管理员权限。
2. 在首批试运行合同确认供应商法定身份、甲乙方角色、项目、编号、签署日期及真实金额。名称候选中含业主和噪声，不能全部转正；168组名称匹配需身份依据。确定资料包重复/主从/补充关系。
3. 确认签署原件和电子Excel属于同一真实合同，明确阶段、适用期、供料、税费与计量，以及允许报价还是也允许结算。解决涉及该批次的重要缺字段和金额差异；不能以表内乘法一致代替签署效力。
4. 提供首份真实框架协议及适用单价清单、补充版本关系、工程范围、约定舍入、税率、单价调整和固定调整依据。系统要求明确参数，尚未写入任何真实协议或猜测参数。
5. 提供首批真实完工计量Excel及审核凭证，明确每个工单所属项目/日期/协议和实际工程量。实际计量不能拿合同暂定工程量代替；复杂分摊或PDF/照片专用录入需求需补实现后再使用。
6. 对20条金额差异及117条签署/电子表差异按合同作最终解释；153份无可靠价格资料按117/17/19分组，优先处理实际要用的19份价格线索资料，无需逐条确认数千条技术一致记录。

当前正式库没有真实合同、真实历史价格或真实结算批准。隔离验收的“批准”都标明模拟，不具有真实结算或付款效力。上述业务确认不是程序异常，不应通过直接改库、虚构供应商/合同或把技术核验当批准绕过。

AI远程服务保持未接入；将来若使用真实保密资料，需要明确服务地址、允许数据范围和真实授权后另行接入。当前不会向外部模型发送资料。
''')
write('10-正式系统访问地址及启动说明.md',r'''
# 正式系统访问及启动说明

统一地址：http://127.0.0.1:8876/ 。本次部署位于 `D:\程序\database`，正式Registry为 `runtime\registry\registry.sqlite3`。服务已启动并以原RK账号完成只读入口检查，密码与现有权限没有重置。登录资料仍沿用本地原 `runtime\registry\login-RK.json`，不在交付报告或压缩包中复制密码。

在Windows PowerShell中从实际项目目录使用原启动程序：

```powershell
Set-Location -LiteralPath 'D:\程序\database'
.\scripts\workbench\start.ps1 -Mode registry
```

停止使用原 `scripts\workbench\stop.ps1`，参数按脚本帮助确认。启动管理文件 `runtime\registry\web-process.json` 保存当前本账号端口与进程；不要手工杀死其他账号的8875。本次未操作该端口。8878为隔离验收端口，交付时已停止，模拟账号禁用，临时凭据删除。

常用入口：

- 原价格与报价：`/prices/unified/`、`/quotations/`。
- 主数据候选：`/business/master-data/`；原正式台账：`/suppliers/`、`/projects/`。
- 正式框架与工单结算：`/framework/`；旧演示明确保留在`/demo/framework/`。
- 数据问题分组：`/business/quality/`；原审核中心：`/review-center/`。
- 职责与原件授权：`/system/users/`，需要现有管理员权限。

验证部署（使用项目虚拟环境）：

```powershell
$env:WORKBENCH_MODE='registry'
.\.venv\Scripts\python.exe manage.py check --settings=backend.settings_workbench
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=backend.settings_workbench
```

正式库已应用本轮三个迁移，无需重复入库或OCR。修改代码后仅重启本账号8876，并检查原报价/来源权限。该地址是本机业务试运行入口，当前仍为既有本地开发服务和原RK生命周期；公开或多人生产部署的TLS、正式服务器及权限收敛尚未作为本轮部署完成事项。
''')

manifest={}
for name in ['registry-before-business-phase.sqlite3','registry-after-business-phase.sqlite3','code-before-business-phase.zip','code-after-business-phase.zip']:
    p=OUT/name;manifest[name]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
write('backup-manifest.json',json.dumps({'backups':manifest,'sqlite_backup_restore_integrity':'ok','before_and_after_code_database_must_match':True},ensure_ascii=False,indent=2))
print(json.dumps({'formal_counts':counts,'code_changes':{k:len(v) for k,v in changes.items()},'backup_restore':'ok'},ensure_ascii=False))
