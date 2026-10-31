"""Readable local review index; evidence pointers are not business approvals."""
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.stdout.reconfigure(encoding='utf8')
read=lambda p:json.loads((ROOT/p).read_text(encoding='utf8'))
rows=read('data/catalog/link-candidates-v4.json');sources={r['source_id']:r for r in read('data/catalog/identity-observations-v2.json')}
roles={'contract_text':'合同正文','archived_contract_package':'归档PDF包','quote_attachment':'报价附件','pricing_explanation':'报价说明',
    'technical_requirement':'技术要求','boq_detail':'含明细清单的工作簿','summary_attachment':'汇总附件','unclassified':'未归入试点'}
fields={'contract_number':'正文/会签编号','path_contract_number':'文件名弱编号','project_title':'工程名称原文',
    'party_a':'甲方/发包人','party_b':'乙方/承包人','party_form_line':'签章栏/多方同行（非主体事实）',
    'date_mention':'有角色日期','directory_year':'目录年（非签约年）','standard_reference_year':'引用标准年',
    'amount_mention':'正文金额词元（用途待核）','approval_sheet_amount':'审批页名义金额（非结算价）',
    'listed_attachment':'会签附件名称（未绑定内容SHA）','workday_hours':'工日小时候选'}
def link(path,label):return f'[{label}](<{path.as_posix()}>)'
def escaped(value):return str(value).replace('|','\\|').replace('\n',' ').replace('\r',' ')
text=['# T09 合同资料关联复核入口','',
    '更新：2026-10-04。当前v4为23条candidate、1条conflicted、3条unknown；真实confirmed为0。表中关系是候选，不能用于批准价格或选择权威版本。',
    '', '当前输入：'+link(ROOT/'data/catalog/association-review-v4.csv','27条待填写复核表')+'；'+link(ROOT/'data/catalog/link-candidates-v4.json','机器候选及理由')+'。CSV只是复核工作稿，不自动写入数据库或批准。',
    '', '17份Excel的“工程名称”与整合同标题不同，作为单位工程/范围层级问题待核，不能断言属于不同合同。F3528旧DOC正文未受控解析，保持conflicted；三份其他资料保持unknown。',
    '', '| 来源 | 候选合同簇 | 资料角色 | 状态 | 当前关联修订 |', '|---|---|---|---|---|']
for r in rows:
    text.append(f"| {link(ROOT/r['path'],r['source_id'])} | {r['cluster_key'] or '未知'} | {roles[r['relation_kind']]} | {r['state']} | `{r['revision_id']}` |")
text+=['','## 逐份依据和原件位置','',
    '原生段号来自当前T07-native-v2（旧阅读记录段号不能直接替用）。观察值均未业务确认。扫描页是人工辅助观察，未核签章真实性；原始全文、提取版本和关联版本各自保留。','']
for r in rows:
    source=sources[r['source_id']]
    text+=[f"### {r['source_id']}",'',link(ROOT/r['path'],'打开原件')+f"；SHA256 `{r['source_sha256']}`；原生状态 `{source['native_state']}`。",'',
        '候选理由：`'+'`、`'.join(r['reasoning']['reasons'])+'`。',
        '', '待处理项：`'+'`、`'.join(r['reasoning']['blockers'])+'`。','',
        '| 观察字段 | 观察值 | 用途/角色 | 原文定位 | Evidence ID |','|---|---|---|---|---|']
    for o in source['observations']:
        locator=o['locator'];kind=locator['kind']
        loc=(f"PDF p{locator['page']}" if kind=='pdf' else locator['block'] if kind=='body' else
            locator['worksheet']+'!'+locator['cell_range'] if kind=='excel' else '整个文件（只用于弱线索）')
        text.append('| '+' | '.join(escaped(v) for v in [fields.get(o['field'],o['field']),o['value_raw'] if o['value_raw'] is not None else '未知/空白',o['basis'],loc,o['evidence_id']])+' |')
    if not source['observations']:text+=['| — | 未取得可用身份字段 | 保持未知 | 仅登记原件 | — |']
    text+=['']
text+=['## 086身份页','', '第1页会签单给出RK-F-GC-2026-086及四项附件名称；第3页正文编号栏为空。会签金额500,000.00不代表最终结算价、固定总价或已付款；盖章可见不代表真实性已验证。','']
for r in read('data/catalog/rendered-identity-pages.json'):
    text+=[link(ROOT/'runtime/registry/ocr-images'/r['image']['key'],f"F2047 PDF第{r['image']['page']}页预览"),'']
(ROOT/'docs/catalog/association-index.md').write_text('\n'.join(text)+'\n',encoding='utf8')
graph=['# T09 资料关系与版本图','','全部是候选归属；箭头不表示签署、法律优先级或合同替代。A5两个施工范围同属一个合同簇。','', '```mermaid','flowchart LR']
groups={'A9-restoration':'A9恢复合同候选','A5-mixed-contract':'A5混合合同候选','framework-086':'086框架合同候选',None:'试点外 / 未知'}
for n,(key,name) in enumerate(groups.items()):
    graph.append(f'  C{n}["{name}"]')
    for r in rows:
        if r['cluster_key']==key:
            graph.append(f'  {r["source_id"]}["{r["source_id"]} {roles[r["relation_kind"]]} / {r["state"]}"] -. 候选 .-> C{n}')
graph+=['```','','```mermaid','flowchart LR',
    '  V1["关联v1: 首次候选"] --> V2["关联v2: 单位工程标题层级修正"]',
    '  V2 --> V3["关联v3: 签章栏与完整当事方分开"]',
    '  V3 --> V4["关联v4: 汇总附件与明细工作簿分开"]',
    '```','','每份资料有4条不可覆盖的关联修订，共108条；当前27条。4个审计回执均是工程propose；确认0。ContractVersion仍只有3个候选，尚无经确认的签署版本或等价DOCX/PDF判定。',
    '', '合同内容的法律版本、原生/OCR提取版本和资料归属修订是三种不同的版本，不能相互替代。原始Case/Contract快照中的v1身份投影仅为历史候选；T10读当前关联上的identity-v2观察，不把旧签章片段当主体。',
    '',link(ROOT/'docs/catalog/association-index.md','逐份原件及证据入口')]
(ROOT/'docs/catalog/version-graph.md').write_text('\n'.join(graph)+'\n',encoding='utf8')
log={'task':'T09','date':'2026-10-04','new_registered_sources':['F3526','F3527','F3528'],
    'new_native_reading':['F3526 contract DOCX body','F3527 pricing explanation DOCX body'],
    'reopened_native_identity_sources':['F2140','F2214'],
    'new_visually_read_pdf_pages':{'F2047':[1,2,3]},
    'not_claimed_complete_reading':['F3528 legacy DOC unsupported','full F2047 PDF reconciliation','full archive'],
    'findings':['Body contract-number field blank; approval-sheet number explicit','2021 standard reference is not signing date',
        '500,000.00 approval amount is not settlement price','party signature placeholders are not party identity',
        '17 spreadsheet titles require scope-level review','F2215/F2220 summary-only sheets are not unit-price detail'],
    'independent_business_confirmation':False}
(ROOT/'docs/catalog/reading-log.json').write_text(json.dumps(log,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({'review_sources':len(rows),'source_index':'docs/catalog/association-index.md','version_graph':'docs/catalog/version-graph.md'},ensure_ascii=False))
