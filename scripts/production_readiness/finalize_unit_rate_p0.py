"""Finalize P0 evidence without creating any real business confirmation."""
import sys,json,sqlite3,hashlib,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/framework-unit-rate-p0';PRIVATE=OUT/'private-backups'
from scripts.production_readiness.p0_baseline import fingerprint
def load(name):return json.loads((OUT/name).read_text(encoding='utf-8-sig'))
def write(name,body):(OUT/name).write_text(body.strip()+'\n',encoding='utf8')
for name in ['browser-acceptance.json','final-isolation-smoke.json','main-smoke.json','export-verification.json']:assert load(name)['passed'],name
assert 'Ran 253 tests' in (OUT/'regression-tests-final.log').read_text(encoding='utf8') and '\nOK\n' in (OUT/'regression-tests-final.log').read_text(encoding='utf8')
before=load('baseline-fingerprint.json');after=fingerprint(ROOT/'runtime/registry/registry.sqlite3');changes=[k for k in sorted(set(before)|set(after)) if before.get(k)!=after.get(k)];assert not changes,changes
write('main-preservation.json',json.dumps({'passed':True,'business_and_permission_tables_compared':len(after),'changes':changes,'exclusions':['django_migrations','django_session','auth_user.last_login'],'real_approval_state_unchanged':True},ensure_ascii=False,indent=2))
db=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
counts={table:db.execute('select count(*) from '+table).fetchone()[0] for table in ['suppliers_supplier','suppliers_suppliercontract','suppliers_businessmasterdecision','core_pricerevision','core_reviewdecision','core_pricepublication','core_workorder','core_settlementdraft','core_nativeexcelpartialpriceevidence','quotation_quotedraft','quotation_quoteline']}
assert all(counts[table]==0 for table in ['suppliers_supplier','suppliers_suppliercontract','suppliers_businessmasterdecision','core_pricerevision','core_reviewdecision','core_pricepublication','core_workorder','core_settlementdraft'])
assert counts['quotation_quotedraft']==3 and counts['quotation_quoteline']==5
target=PRIVATE/'registry-after-p0.sqlite3'
if target.exists():raise RuntimeError('Refusing to overwrite final P0 snapshot')
dest=sqlite3.connect(target);db.backup(dest);assert dest.execute('pragma integrity_check').fetchone()[0]=='ok';assert not list(dest.execute('pragma foreign_key_check'));dest.close();db.close()
write('main-final-counts.json',json.dumps(counts,ensure_ascii=False,indent=2))

# Disable only this phase's isolated accounts; never open real auth for writing.
test=sqlite3.connect(ROOT/'tmp/framework-unit-rate-p0/acceptance.sqlite3')
with test:
    fixtures=test.execute("select count(*) from auth_user where username like 'p0-simulation-%'").fetchone()[0]
    test.execute("update auth_user set is_active=0 where username like 'p0-simulation-%'");test.execute('delete from django_session')
test.close();credential=PRIVATE/'.acceptance-credentials.json';credential.unlink(missing_ok=True)
write('isolated-cleanup.json',json.dumps({'disabled_test_accounts':fixtures,'temporary_credentials_removed':not credential.exists(),'isolated_sessions_deleted':True,'main_auth_changed':False},ensure_ascii=False,indent=2))

write('00-交付索引.md',r'''
# 框架协议复杂单位价受控适配 P0 交付

日期：2026-10-25（用户时区America/Los_Angeles）。项目 `D:\程序\database`；本机统一入口 http://127.0.0.1:8876/ 。

**P0缺失能力已补齐，隔离端到端验收通过；真实合同、价格及结算没有获AI批准。**

- 真实RK-F-GC-2026-086原表235行组成及费率全部核算通过；不造工程量/合价，正式单位价的这两个字段保持null。
- 复用原PriceRevision、ReviewDecision、PricePublication及权限流程，隔离浏览器完成235条提交、470个独立审核决定、第三人发布，再引用3条单价完成原工单、量审、结算复核、审批冻结及Excel导出。
- 模拟结算：净975.41，模拟另计6%税58.52，总1,033.93元。6%及模拟工单量只用于隔离程序验证，未确认真实税率或完工量。
- 原242项加11项P0测试，共253项通过。正式库原业务/权限表指纹不变，原3份报价/5条明细保留；真实价格发布、审核与结算仍为0。
- 首批75条普通合同价格已输出人工审核准备CSV/JSON，未代提交审批。

1. [真实235条结构与受控规则](01-真实235条结构与受控规则.md)
2. [实现与操作说明](02-实现与操作说明.md)
3. [隔离端到端验收](03-隔离端到端验收.md)
4. [数据库迁移备份回滚](04-数据库迁移备份回滚.md)
5. [首批75条普通价格人工审核准备](05-首批75条普通价格人工审核准备.md)
6. [生产运行尚未满足的条件](06-生产运行尚未满足的条件.md)
7. [已实现能力与边界](07-已实现能力与边界.md)

数据：原表235条受控提取.json、首批75条普通合同价格人工审核准备.csv/.json。验收证据：browser-acceptance.json、export-verification.json、regression-tests-final.log及截图。演示导出仅为“模拟P0框架单位价结算书.xlsx”，不能用作真实批准结算文件。

`p0-delivery.zip`含文档、技术证据及模拟示例；数据库/代码前后快照留在受限private-backups/，不放入普通交付包。正式入口已重启；8875未操作，隔离8878验收结束后停止，临时账号禁用、凭据删除。
''')
write('01-真实235条结构与受控规则.md',r'''
# 真实235条结构与受控规则

真实合同候选：RK-F-GC-2026-086，原文件“ABC座腐蚀管道更换工程框架协议报价清单2026.8.7（方能中标价）.xls”，工作表“腐蚀管道更换”，SHA256 abba365b4484b697c2b6ea5d1eeb37a5cda049cd9b72a988ae9a4753bb774242。完整绝对路径及235条物理位置在JSON中。

第3行H/I为综合费率及保存值0.2。第4—5行为多层表头：A序号、B项目描述、C单位、D单位组价基数（原表名“工程量”），E人工费A、F主材单价B、G辅材机械费C、H管理利润规费D=(A+B+C)×综合费率、I不含增值税综合单价E=A+B+C+D，J备注。

235条全部通过费率关系及A+B+C+D合成核验。单位分布：个118、m68、㎡16、片16、m³12、项3、台1、工日1。“片”使用新增独立piece代码，不与个、项混用；其他单位沿用原一对一规范化及原单位保留机制。

版本化结构白名单：COMPONENT-ABCDE-EXCLUDED-TAX-v1。必须取得明确多层表头、不含增值税及合成关系、保存费率和全部组成；本版本只接纳原件明确的单位组价基数1，不猜测其他基数含义。分节标题不作为价格。未知结构、负值、缺数、未知单位、组成/费率不符及实质分以下金额均阻止提交，显示待核原因。

保存的38.940000000000005等缓存值保留在逐格证据；仅当距分值不超过1e-8时技术规范为38.94。超出该误差不自动舍入为分，不能借此吞掉真实高精度定价。235行原始基数、金额组成、费率、原缓存、表头及坐标全部进入冻结快照。此规范只处理原表技术缓存，不替代真实业务舍入、税率、供料或计量规则确认。

数量和合价不进入协议单位价计算：原表基数只保留为reference_quantity_raw证据，NativeExcelPartialPriceEvidence的数量/合价为空文本；正式PriceRevision的quantity_raw/quantity_value/amount_raw/amount_value全部null。没有虚构“1×单价=合价”，也不将基数当作完工量。真实结算仍由独立实际工程量附件驱动。

旧原生解析状态及原候选不覆盖，GET预览只读。明确提交时只登记选中的单位价技术证据，复用原不完整证据表，原技术状态不改成已批准。正式价格资格由原双审和发布对象取得。
''')
write('02-实现与操作说明.md',r'''
# 实现与操作说明

沿用现有合同级价格页面和提交包，增加显式source_kind=FRAMEWORK_UNIT_RATE模式；普通完整清单仍是默认NATIVE模式。没有新建供应商、报价、框架工单、结算模块、价格表或审批数据库。

1. 真实授权人员先在原主数据候选界面确认供应商身份、项目、签署效力、编号、日期、金额和来源归属，建立原ContractVersion的框架版本。不能为打开价格入口而虚构正式主合同。
2. 核对并明确协议范围、有效期、供料、未税口径及计量。原表明确未税，与含税协议口径冲突时拒绝提交；原件及合同版本必须均有明确SourceGrant审核授权。
3. 打开该协议原详情页，在对应原生Excel来源下选择“复杂协议单位价：核算与提交”。仍使用原 `/business/contracts/<合同版本>/prices/<原生来源>/submit/`，增加模式参数；GET只读预览235条。
4. 查看全部组成核验，展开原单元格，确认不适用数量/合价及技术规范单价。明确阶段framework_quote_attachment、价格业务日期及原件依据，批量选择一致行（最多500），明确提交。
5. 原ContractPriceSubmission记录批次和资料指纹；PriceRevision记录协议单位价，quantity_basis_kind=unit_rate_without_work_quantity，数量/合价无字段确认指针，状态为不适用。组成字段和源单元格另有真实证据指针。
6. 两位不同的具名授权审核人从原批次页面分别核查；第二人提交前第一人意见封存。第三位独立发布人确认使用范围，并明确是否准许本协议框架结算。没有双审、职责或原件权限不能发布。
7. 发布后原工单选择相应正式单价，上传本次实际计量，完成量审、原Decimal计算、复核及审批冻结。费率0.2已在原综合单价组成内，不作为结算额外加成；真实税费/调整规则必须另按原授权流程确认。

来源文件、技术证据、价格原文/规范值、合同快照、数值、组成、不适用状态或源授权变化时，后续审核及引用会重新校验并拒绝失效材料。计算采用原结算服务及原Excel导出，未重写报价/结算公式。为235条列表检查复用每次请求内的源验证缓存，不跨请求缓存授权或文件事实。

实际模型允许quantity/amount为空，本轮无需迁移这些字段。仅增加piece单位选项；来源确认无完整价格行时读取真实工作表名称，取消旧的虚构Sheet1兜底。独立审批及供应商隔离规则保持原机制。
''')
write('03-隔离端到端验收.md',r'''
# 隔离端到端验收

结论：原242项加11项P0专项共253项通过，耗时130.720秒。检查包括无虚构量/合价、只读预览、结构/精度/组成异常、原件变化、阶段/来源授权、未税口径冲突、组成证据及规范数值/不适用状态篡改、片与个不可互替、原双审发布及原报价/结算回归。

隔离副本：`tmp/framework-unit-rate-p0/acceptance.sqlite3`。使用真实原始Excel和真实路径/哈希，模拟主合同、供应商身份、签署日期、有效期、主数据金额1元均明确为测试前提，不能代表原真实合同。模拟权限账号p0-simulation-*独立登录，价格审批通过浏览器原表单完成，准备脚本没有创建已批准价格。

|步骤|结果|
|---|---|
|真实复杂原表提取及核算|235行；全部组成及综合费率一致；GET不写候选/审批|
|原协议价格提交|235个原PriceRevision；四个数量/合价字段均null|
|第一人、第二人独立审核|原ReviewDecision共470条，第二人提交前第一人意见隐藏|
|第三人发布|原PricePublication共235条，范围明确框架结算，全部simulation_only=true|
|原规则与工单|规则另人确认；3条模拟实际量来自另上传附件，不引用协议基数|
|量审及结算|原量审、经办计算、独立复核和第四人审批冻结通过|
|导出及重开|Excel与冻结数据库逐行、净额、税费、总额一致；已批准模拟水印保留|
|真实汇总隔离|模拟批准结算不计入真实批准总额，汇总仍0.00|

三行模拟：3.5㎡×38.94=136.29；2片×82.06=164.12；1.25工日×540.00=675.00。净975.41；明确的模拟另计6%税58.52；合计1,033.93。以上工程量和6%只验证程序，不能移用于真实完工或税费。

正式8876重启后8个入口浏览器只读检查通过，未出现模拟合同。正式原业务/权限指纹保持不变，原报价3份/明细5条保留；主数据确认、真实价格审核/发布及工单结算仍为0。数据完整性/外键检查通过。

证据：browser-acceptance.json、export-verification.json、final-isolation-smoke.json、main-smoke.json、main-preservation.json及253项日志。截图01/04显示235行入口与原格、不适用量/合价，02显示模拟双审发布，03为模拟冻结结算，05为正式库无模拟协议。桌面Excel重算、打印与企业正式模板认可未执行；本结算导出为冻结数值，已核对与数据库一致。
''')
write('04-数据库迁移备份回滚.md',r'''
# 数据库迁移、备份与回滚

实施前新建在线一致性备份private-backups/registry-before-p0.sqlite3及code-before-p0.zip；实施后另存registry-after-p0.sqlite3及code-after-p0.zip。完整性检查ok，foreign_key_check无异常。文件大小和SHA256见backup-manifest.json，原表哈希也保留于235行技术证据。

core.0020_alter_pricerevision_unit_id_and_more仅给PriceRevision和RequestSnapshot的unit_id增加piece选项；sqlmigrate显示两项均为SQL no-op。已在隔离库及正式库应用，无新表、无价格/审核/结算数据迁移。迁移记录正常增加，其余业务/权限表指纹相同；会话与last_login属于正常登录变化，不当作业务改动。

原受控证据、正式上传附件和密钥没有由本轮改写；前一production-readiness/private-backups/controlled-attachments.zip的531份附件及数据库已完成恢复校验，本轮不再复制1.85GB同一附件。原始融科目录继续只读保留。P0隔离新附件和模拟数据库在tmp/framework-unit-rate-p0/，不复制回正式库。

回滚前暂停写入，用原管理脚本停止本账户8876，另存当前代码、数据库及新增附件。恢复匹配的before代码/数据库，在临时目录检查完整性和来源后再切换，不能覆盖唯一备份。若已开始真实使用并产生新单位价或piece单位记录，应保全新数据并制定兼容回退，不得盲目恢复旧库导致丢失或只改代码。备份不含整个Python环境，沿用已验证Django5.2.18；未在本轮改依赖。

原停止/启动脚本已验证，P0重启前日志在service-logs/，8875未操作。隔离账号验收后禁用、会话及临时凭据删除、8878停止。所有备份仅本机受限目录保存；不等同异盘容灾或企业生产部署。
''')
write('06-生产运行尚未满足的条件.md',r'''
# 生产运行尚未满足的条件

本轮已关闭“2026-086复杂单位价没有受控审核入口”的技术缺口。不能把这个P0通过等同于真实合同或企业生产上线获批。现阶段评估继续为：**满足条件后可以正式使用**。

仍需真实人员办理：供应商法定身份/甲乙方角色、主合同/补充版本、签署效力、日期与金额；原Excel是否对应正式签署附件；价格阶段/生效日/用途；未税及供料、计量、调整和舍入规则；两位独立价格审核及第三人发布。文件名“方能中标价”不能自行证明已经签署或批准。

真实框架结算仍缺明确真实工单、完工计量证据及经办、量审、复核、审批四个实际岗位；本轮3行模拟量和6%税率不得当成真实配置。75条普通合同材料也只准备，不代确认或代审。2025-132另24条不完整证据和补充2024-184-01主合同关系仍须单独核查。

生产运维未满足：原Registry/原件/旧备份目录NTFS权限较宽；RK仍是既有开发超级用户，具名岗位和来源范围待负责人配置；本机仍runserver+SQLite，没有正式Web服务、HTTPS/企业内网方案或企业多人事务/负载认证；日志轮转告警、自动故障恢复/守护与原始合同完整异盘备份待落实；Excel读取仍依赖本机基础Python库路径，迁机完整依赖锁与干净环境验证待完成。

本机备份恢复、有限并发、权限和文件检查已于前阶段完成，本轮253项回归继续验证相关机制，不代表高可用或全面渗透认证。企业认可的报价模板、费用规则及业务负责人正式验收仍待确认。

没有向外部大模型发送合同/价格资料；没有新增OCR、重复全量入库或自动业务批准。
''')
write('07-已实现能力与边界.md',r'''
# 已实现能力与边界

已实现：235条真实复杂单位价读取及逐格证据；版本化表头和组成/费率核算；缓存尾差受控规范；不适用量/合价的原PriceRevision提交；原双审、第三人发布、用途/来源权限及阶段限制；原实际计量工单引用；原计算、复核、审批冻结及Excel导出；75条普通价格审核准备材料。

沿用：供应商/项目/主合同、ContractVersion、原生来源与证据、PartialPriceEvidence、ContractPriceSubmission、PriceLine/PriceRevision、ReviewDecision/PricePublication、SourceGrant、WorkOrder、SettlementDraft/Line、原AuditEvent及BusinessAction。结算仅复用每次请求的原表验证缓存，计算公式、实际计量规则与四岗位流程没有重建。

当前适配仅对已验证未税ABCDE组成+明确费率+原单位基数1结构开放，未知表型或真实高精度定价不猜测。不是通用任意成本表转正式单价；非本模式的不完整价格仍受原约束，未放宽完整工程量清单金额要求。

真实主数据、真实价格发布、真实工单/结算批准都未办理；无实际付款、电子签章、远程AI或生产内网部署。代码差异见changed-code.json。
''')

with zipfile.ZipFile(PRIVATE/'code-after-p0.zip','w',zipfile.ZIP_DEFLATED) as z:
    for folder in ['backend','scripts','tests']:
        for path in (ROOT/folder).rglob('*'):
            if path.is_file() and path.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in path.parts:z.write(path,path.relative_to(ROOT).as_posix())
    z.write(ROOT/'requirements.txt','requirements.txt')
def archive_hashes(path):
    with zipfile.ZipFile(path) as z:return {n:hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()}
old=archive_hashes(PRIVATE/'code-before-p0.zip');new=archive_hashes(PRIVATE/'code-after-p0.zip')
write('changed-code.json',json.dumps({'new':sorted(set(new)-set(old)),'modified':[n for n in sorted(set(new)&set(old)) if new[n]!=old[n]],'removed':sorted(set(old)-set(new))},ensure_ascii=False,indent=2))
manifest={}
for name in ['registry-before-p0.sqlite3','registry-after-p0.sqlite3','code-before-p0.zip','code-after-p0.zip']:
    p=PRIVATE/name;manifest[name]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
write('backup-manifest.json',json.dumps({'files':manifest,'integrity':'ok','foreign_keys':'ok','business_tables_unchanged':True},ensure_ascii=False,indent=2))
archive_path=OUT/'p0-delivery.zip';members=[]
for path in OUT.rglob('*'):
    relative=path.relative_to(OUT)
    if 'node_modules' in relative.parts or 'private-backups' in relative.parts:continue
    if path.is_file() and path.suffix in ['.md','.csv','.json','.xlsx','.png','.log','.mjs'] and not path.name.startswith('.') and path.name!='delivery-manifest.json':members.append(path)
with zipfile.ZipFile(archive_path,'w',zipfile.ZIP_DEFLATED) as z:
    for path in sorted(members):z.write(path,path.relative_to(OUT).as_posix())
with zipfile.ZipFile(archive_path) as z:assert z.testzip() is None
write('delivery-manifest.json',json.dumps({'package':archive_path.name,'bytes':archive_path.stat().st_size,'sha256':hashlib.sha256(archive_path.read_bytes()).hexdigest(),'files':len(members),'credentials_or_database_included':False,'technical_tests':253,'real_approval_state_unchanged':True},ensure_ascii=False,indent=2))
print(json.dumps({'reports_complete':True,'tests':253,'business_tables_unchanged':len(after),'real_price_publications':counts['core_pricepublication'],'quote_drafts':counts['quotation_quotedraft'],'quote_lines':counts['quotation_quoteline'],'isolated_accounts_disabled':fixtures,'delivery_bytes':archive_path.stat().st_size},ensure_ascii=False))
