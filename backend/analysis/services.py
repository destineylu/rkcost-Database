"""Grounded analysis over existing sources. Numbers never come from model output."""
import re
import uuid
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from backend.catalog.policy import fresh_actor
from backend.core.models import CostAnalysisReport, PricePublication, NativeExcelSource
from backend.core.validation import canonical_digest
from backend.ingestion.unified_prices import TIER_LABELS
# Among similar matches, prefer the primary (2025-2026 native Excel) batch.
PRIMARY_BONUS=0.03
# Each scope or location difference from the requirement lowers a case's rank.
SCOPE_PENALTY=0.04
from backend.ingestion.unified_prices import unified_queryset, canonical_unit
from backend.suppliers.services import supplier_scope
from backend.workbench.unified_price_views import READ_PERMS
from . import model_runtime, semantic

def authorize(actor):
    actor=fresh_actor(actor)
    if not actor or actor.username.startswith('system-') or supplier_scope(actor) is not None or not actor.has_perms(READ_PERMS):
        raise PermissionDenied('智能分析需要内部价格资料查询授权；供应商账号不能查看内部跨合同样本')
    return actor

def number(raw):
    try:
        text=str(raw).strip().replace(',','').replace('，','')
        if len(text)>100:return None
        value=Decimal(text)
        return value if value.is_finite() and 0<value<Decimal('1e15') and value.adjusted()>=-30 and len(value.as_tuple().digits)<=40 else None
    except (InvalidOperation,ValueError):return None

def source_identity(raw):
    """Fingerprint over the original record fields; ranking metadata such as tier is excluded."""
    return {k:v for k,v in dict(raw).items() if k not in ('tier','basis','name_fit')}

def enrich(raw):
    row=dict(raw);row['item_id']=str(uuid.UUID(str(row['item_id'])))
    row['key']=row['kind']+':'+row['item_id']
    row['source_url']=f"/prices/unified/{row['kind']}/{row['item_id']}/"
    row['rate_decimal']=number(row['rate']);row['year']=''
    matches=re.findall(r'(?<!\d)(20\d{2})(?!\d)',row['path'] or '')
    if matches:row['year']=matches[0]
    row.update(tax_basis='unknown',supply_mode='unknown',measurement_basis='unknown',
        scope_basis='unknown',supplier='未确认供应商',data_type='原始价格候选（类型待确认）',approval='人工参考，未批准',date_basis='文件路径年份候选')
    row['batch']=TIER_LABELS.get(row.get('tier'),'')
    row['fingerprint']=canonical_digest(source_identity(raw))
    return row

def pool(actor,filters=None,allowed_pdf=None):
    authorize(actor);filters=filters or {}
    params={k:filters.get(k,'') for k in ('project','building','unit','stage','category','supplier','contract')}
    # SQL filtering first; the original stores and duplicate folding remain authoritative.
    rows=[enrich(r) for r in unified_queryset(params,allowed_pdf=allowed_pdf,actor=actor,access_action='ai').iterator(chunk_size=1000)]
    from backend.pricing.contract_release import confirmed_native_prices
    approved=confirmed_native_prices(actor,limit=100000,include_simulation=False)['records']
    published=[];raw_ids=set()
    for record in approved:
        pub=PricePublication.objects.select_related('price__line__contract__supplier_contract__project','price__line__contract__supplier_contract__supplier').get(pk=record['publication_id'])
        p=pub.price;contract=p.line.contract;ledger=contract.supplier_contract
        if pub.approved_scope.get('simulation_only'):continue
        row={'kind':'FORMAL','item_id':str(pub.pk),'key':'FORMAL:'+str(pub.pk),'item':record['name'],'spec':record['specification'],
            'unit_value':record['source_unit'],'qty':record['quantity'] or '', 'rate':record['unit_price'],'amount_value':record['amount'] or '',
            'project':ledger.project.name,'path':p.primary_evidence.occurrence.original_path,'sha':record['source_sha256'],
            'sheet':p.primary_evidence.locator.get('worksheet',''),'row':p.primary_evidence.locator.get('cell_range',''),
            'stage':record['stage'],'building_value':ledger.project.building if hasattr(ledger.project,'building') else '',
            'status':'PUBLISHED','context_text':'','year':str(p.business_date.year),'date_basis':'已确认价格日期',
            'tax_basis':p.tax_basis,'supply_mode':p.supply_mode,'measurement_basis':p.measurement_basis,'scope_basis':p.scope['description'],
            'supplier':ledger.supplier.name,'data_type':'协议单价' if contract.cluster.kind=='framework' else '合同报价价格',
            'approval':'已批准历史价格','source_url':'/evidence/'+record['original_registry_evidence_id']+'/',
            'fingerprint':p.snapshot_sha256,'rate_decimal':number(record['unit_price'])}
        haystack=' '.join(str(row.get(k,'')) for k in ('item','spec','project','path','supplier')).casefold()
        if any(value and str(value).casefold() not in haystack for key,value in params.items() if key not in ('unit','stage','building')):continue
        if params.get('unit') and row['unit_value']!=params['unit']:continue
        if params.get('stage') and params['stage'].casefold() not in row['stage'].casefold():continue
        if params.get('building') and params['building'].casefold() not in (row['building_value']+' '+row['path']).casefold():continue
        from backend.workbench import document_access
        if document_access.enabled() and not document_access.allowed(actor,'ai',p.primary_evidence.occurrence):
            continue
        published.append(row);raw_ids.add(p.source_snapshot['native_id'])
    rows=[r for r in rows if r['item_id'] not in raw_ids]+published
    rows=[r for r in rows if r['rate_decimal'] is not None]
    for key,op in [('year_from',lambda a,b:a>=b),('year_to',lambda a,b:a<=b)]:
        value=filters.get(key,'')
        if value:
            if not re.fullmatch(r'20\d{2}',str(value)):raise ValidationError('年份应为2000至2099的四位数字')
            rows=[r for r in rows if r['year'] and op(r['year'],value)]
    return rows

def source_pointer(row):
    return {k:v for k,v in row.items() if k not in ('rate_decimal','context_text')}

def technical_checks(row):
    q=number(row['qty']);rate=row['rate_decimal'];amount=number(row['amount_value'])
    checks=[]
    if row['kind']=='PARTIAL':checks.append('独立单价或缺字段：不把单价基数当工程量')
    elif q is not None and amount is not None:
        expected=(q*rate).quantize(Decimal('.01'))
        checks.append('数量×单价与合价一致' if abs(expected-amount)<=Decimal('.01') else '数量×单价与原合价不一致，需回查原表')
    else:checks.append('数量或合价缺失；仅供独立单价核对')
    if not row['unit_value']:checks.append('缺计量单位，不能直接组价')
    return checks

def group_prices(rows):
    groups=defaultdict(list)
    for row in rows:
        # Unknown tax/supply/measurement cannot establish comparability across contracts/files.
        unknown=any(row.get(k,'unknown')=='unknown' for k in ('tax_basis','supply_mode','measurement_basis','scope_basis'))
        identity=(canonical_unit(row['unit_value']),row['stage'],row['tax_basis'],row['supply_mode'],row['measurement_basis'],row['spec'],
            row['sha'] if unknown else '',row['item'].strip(),row.get('scope_basis','unknown'),row['data_type'])
        groups[identity].append(row)
    output=[]
    for identity,members in groups.items():
        values=sorted(r['rate_decimal'] for r in members);n=len(values)
        middle=(values[n//2]+values[(n-1)//2])/2
        output.append({'group_id':canonical_digest(identity),
            'unit':identity[0],'stage':identity[1],'tax_basis':identity[2], 'specification':identity[5], 'item':identity[7],
            'source_sha256':identity[6], 'count':n,'min':format(values[0],'f'),'max':format(values[-1],'f'),
            'median':format(middle,'f'),'distinct':len(set(values)),'formula':'同来源、同规格、同原单位、同阶段样本中位数；不含单位换算',
            'reliability':'样本不足3条，仅展示观察值，不形成合理价结论' if n<3 else ('同名称规格、单位、阶段、税费、供料、计量及范围内统计，仍需核对实际工艺' if not identity[6] else '来源内统计；未经确认税费/供料/计量口径，不能作为跨合同基准'),
            'supplier_observations':dict((r['supplier'],sum(x['supplier']==r['supplier'] for x in members)) for r in members),
            'outliers':[r['key'] for r in members if n>=4 and (r['rate_decimal']>middle*2 or r['rate_decimal']<middle/2)],
            'members':[r['key'] for r in members]})
    return output

def price_trends(rows):
    families=defaultdict(lambda:defaultdict(list))
    for row in rows:
        if row['kind']!='FORMAL' or not row['year'] or any(row.get(k,'unknown')=='unknown' for k in ('tax_basis','supply_mode','measurement_basis','scope_basis')):continue
        identity=tuple(row[k] for k in ('item','spec','unit_value','stage','tax_basis','supply_mode','measurement_basis','scope_basis','data_type'))
        families[identity][row['year']].append(row)
    results=[]
    for identity,years in families.items():
        previous=None;points=[]
        for year,members in sorted(years.items()):
            values=sorted(r['rate_decimal'] for r in members);n=len(values);median=(values[n//2]+values[(n-1)//2])/2
            change=(median/previous-1)*100 if previous is not None else None
            points.append({'year':year,'count':n,'median':format(median,'f'),'change_percent':format(change.quantize(Decimal('.01')),'f') if change is not None else None,
                'source_ids':[r['key'] for r in members],'warning':'不足3条，仅观察' if n<3 else '已确认相同口径样本，仍需核对工艺'})
            previous=median
        if len(points)>1:results.append({'item':identity[0],'spec':identity[1],'unit':identity[2],'stage':identity[3],'tax':identity[4],
            'formula':'本期中位数/上一个有样本年份中位数-1；不是连续年度指数','points':points})
    return results

def find(actor,text,filters,allowed_pdf=None,*,rows=None,use_model=True,limit=20,remote_authorized=False,expand_steps=False):
    actor=authorize(actor);rows=pool(actor,filters,allowed_pdf) if rows is None else rows
    if not rows:return [], {'corpus_count':0,'model_ranking':{'provider':'NO_CANDIDATES'}}
    from . import work_steps
    steps=work_steps.split_steps(text);terms=work_steps.key_terms(text)
    documents=[(r['item']+' '+r['spec']+' '+r['project']+' '+r['stage'])[:500] for r in rows]
    similarities=semantic.scores(actor,documents,text)
    scored=[]
    for row,similarity in zip(rows,similarities):
        blob=row['item']+' '+row['spec']
        hits=work_steps.hit_terms(terms,blob);exact=len(hits)/max(len(terms),1)
        notes=work_steps.scope_notes(text,row)
        # Cases whose scope or location differs from the requirement rank lower but stay visible.
        scored.append({**row,'semantic_score':similarity,'exact_score':round(exact,4),'matched_terms':hits,'term_total':len(terms),
            'scope_notes':notes,'score':similarity*.75+exact*.25+(PRIMARY_BONUS if row.get('tier')==1 else 0)-SCOPE_PENALTY*len(notes)})
    scored.sort(key=lambda r:(-r['score'],r['key']))
    # One priced item recorded in several stages or rows of the same project is one case.
    folded=[];by_key={}
    for row in scored:
        key=work_steps.fold_key(row)
        if key in by_key:
            by_key[key]['variants'].append({k:row.get(k) for k in ('stage','path','sheet','row','source_url','kind','batch')});continue
        row={**row,'variants':[]};by_key[key]=row;folded.append(row)
    if steps:
        # Per step: priced-by-area cases first (4 shown, 4 more folded), then accessories priced
        # per piece or metre, which cannot be compared with a per-㎡ price.
        nominees=[];assigned={}
        for row in folded:
            blob=row['item']+' '+row['spec'];step=work_steps.assign_step(steps,blob)
            if step is None:
                step,note=work_steps.lenient_step(steps,blob)
                if note:row['scope_notes']=row['scope_notes']+[note]
            assigned[row['key']]=step
        for step in steps:
            members=[r for r in folded if assigned[r['key']] is step]
            main=[r for r in members if not work_steps.unit_note(text,r)]
            accessory=[r for r in members if work_steps.unit_note(text,r)]
            nominees+=[{**r,'work_item':step['label'],'case_role':'main' if i<4 else 'more'} for i,r in enumerate(main[:8])]
            nominees+=[{**r,'work_item':step['label'],'case_role':'accessory','unit_note':work_steps.unit_note(text,r)} for r in accessory[:3]]
        others=[r for r in folded if assigned[r['key']] is None][:6]
        nominees+=[{**r,'work_item':'其他相关案例','case_role':'main'} for r in others]
    else:
        nominees=[{**r,'work_item':''} for r in folded[:20]]
    if use_model:
        ranked,meta=model_runtime.rank(text,nominees,remote_authorized=remote_authorized)
        lookup={r['key']:r for r in nominees}
        result=[{**lookup[x['key']],'match_reason':x['reason']} for x in ranked]
    else:
        meta={'provider':'LOCAL_BGE_BATCH','remote_called':False}
        result=[{**r,'match_reason':f"关键词命中{len(r['matched_terms'])}/{r['term_total']}（{'、'.join(r['matched_terms']) or '无'}）；本地BGE语义相似度{round(r['semantic_score'],2)}；需人工核对工艺及范围"} for r in nominees]
    for row in result:
        row['technical_checks']=technical_checks(row)
        row['comparison_warning']='税费、供料和计量范围未业务确认；不同合同只并列展示，不能直接认定涨跌或合理价'
    # The report shows every work step's cases; every other caller keeps the number it asked for.
    return result[:max(limit,len(result)) if (steps and expand_steps) else limit],{'corpus_count':len(rows),'model_ranking':meta,'semantic_model':semantic.MODEL,'work_steps':[s['label'] for s in steps]}

MISSING_QUESTIONS=[
    ('unit','计量单位：本次各项按㎡、m、项还是个计价？'),
    ('tax_basis','税费口径：报价是否含税？税率是多少？'),
    ('supply_mode','供料范围：材料由施工方还是甲方提供？是否含人工？'),
    ('','计量规则与工程范围：按展开面积还是投影面积？是否含收口、垃圾清运、成品保护？'),
    ('','施工规格与工艺：如石膏板层数、龙骨类型、乳胶漆品牌与遍数，需对照原清单确认'),
]

def missing_questions(intent,requirement=''):
    """One answerable question per open condition; known conditions are not asked again."""
    questions=[question for key,question in MISSING_QUESTIONS if not key or not intent.get(key)]
    from .work_steps import area_requirement
    area=area_requirement(requirement)
    if area:
        questions.insert(0,f'工程量：{area}是房间面积，各工序的实际工程量（拆除面积、吊顶面积、涂饰面积）是否也是{area}？需按实际计量，不能直接套用。')
    return questions

def analyze(actor,requirement,filters,allowed_pdf=None,*,remote_authorized=False):
    actor=authorize(actor);started=time.monotonic()
    from . import local_intent
    # Authorized model work happens in estimate.build, so what leaves is exactly its three calls.
    remote_ok=False
    intent,meta=local_intent.understand(requirement)
    keys=('query','project','building','year_from','year_to','unit','stage','category')
    if filters.get('override_filters')=='yes':
        effective={**intent,**{k:str(filters.get(k,'')).strip()[:150] for k in keys}}
    else:effective={**intent,**{k:str(filters[k]).strip()[:150] for k in keys if filters.get(k)}}
    local_query=(str(filters.get('query','')).strip()+' '+requirement).strip() if filters.get('query') else requirement
    text=(effective.get('query') or requirement) if remote_ok else local_query
    try:rows,search=find(actor,text,effective,allowed_pdf,use_model=remote_ok,remote_authorized=remote_authorized,expand_steps=True)
    except ValidationError:
        if not remote_ok:raise
        rows,search=find(actor,requirement,effective,allowed_pdf,use_model=False,expand_steps=True)
        search['ranking_fallback']='已授权远程排序不可用，改用本地BGE排序；不是远程模型排序结果'
    from . import estimate
    breakdown=estimate.build(actor,requirement,effective,allowed_pdf,remote_authorized=remote_authorized)
    missing=breakdown.get('questions') or missing_questions(intent,requirement)
    payload={'schema':'RONGKE-COST-ANALYSIS-v2','intent':intent,'filters':effective,'estimate':breakdown,
        'understanding_model':meta,'search':search,'rows':[source_pointer(r) for r in rows],
        'groups':group_prices(rows),'missing':missing,
        'limitations':['模型只解释相关性，价格及计算来自原始记录','所有待核候选均不代表真实签署或批准成交价',
            '年份来源于路径候选，不能替代合同签署或价格生效日期','不同单位、规格、税费和合同阶段不合并均价',
            '工艺与材料价格影响需原清单组成证据，缺失时不生成原因断言',
            '本地模式使用显式规则和BGE，不声称完成大模型推理；复杂隐含业务需求仍需用户澄清' if not remote_ok else '本次需求解析采用已授权远程模型，排序方式以实际运行记录为准'],
        'elapsed_seconds':round(time.monotonic()-started,3),'business_approved':False,'remote_data_authorized':bool(remote_authorized)}
    with transaction.atomic():
        report=CostAnalysisReport.objects.create(owner=actor,requirement=requirement,payload=payload,snapshot_sha256=canonical_digest(payload))
        from backend.pricing.contract_release import audit
        audit(actor,'analysis.report_created',report,{'sha256':report.snapshot_sha256,'sources':len(rows),'remote_called':bool(meta.get('remote_called') or breakdown.get('model_run',{}).get('calls')),'model_mode':breakdown.get('model_run',{}).get('mode','local'),'explicit_data_authorization':bool(remote_authorized)})
    return report

def outdated_reason(payload):
    """Why a saved report should not be used now. The saved record itself is never changed."""
    from .estimate import ENGINE_VERSION
    if (payload.get('estimate') or {}).get('engine')==ENGINE_VERSION:return ''
    return '本报告由旧版分析规则生成，可比性判断、结论或金额口径可能已修正，不得用于预算。请重新分析后使用新报告。'

def checked_report(actor,report,allowed_pdf=None):
    actor=authorize(actor)
    if report.owner_id!=actor.pk:raise PermissionDenied('只能读取本人分析成果')
    if canonical_digest(report.payload)!=report.snapshot_sha256:raise ValidationError('分析成果指纹不一致')
    for saved in report.payload['rows']+report.payload.get('estimate',{}).get('evidence',[]):
        if saved['kind']=='FORMAL':
            from backend.pricing.contract_release import usable_publication
            pub=PricePublication.objects.filter(pk=saved['item_id']).select_related('price').first()
            from backend.workbench import document_access
            if not pub or not usable_publication(actor,pub) or pub.price.snapshot_sha256!=saved['fingerprint']:raise ValidationError('正式价格来源或当前授权已变化')
            if document_access.enabled():
                document_access.require(actor,'ai',pub.price.primary_evidence.occurrence)
            continue
        current=unified_queryset({'kind':saved['kind'],'record':saved['item_id']},allowed_pdf=allowed_pdf,actor=actor,access_action='ai').first()
        if current is None or canonical_digest(source_identity(current))!=saved['fingerprint']:
            raise ValidationError('来源已变化或不在当前权限内，请重新生成分析成果')
    return report

def report_workbook(report):
    """Excel version of the report page: same steps, comparison, notes and source locations.
    Prices and counts are real numbers; text blocks span the table width."""
    import io,math
    from decimal import Decimal,InvalidOperation
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from .local_intent import describe
    from .presentation import case_sections
    from backend.workbench.templatetags.ui_labels import stage_label
    p=report.payload;sections=case_sections([dict(r) for r in p['rows']])
    book=Workbook();sheet=book.active;sheet.title='工程造价参考报告'
    widths=[16,14,34,40,8,12,16,8,28,48,10,26,60,24,8,20];last=len(widths)
    for i,width in enumerate(widths,1):sheet.column_dimensions[get_column_letter(i)].width=width
    head=Font(bold=True,color='FFFFFF');fill=PatternFill('solid',fgColor='17365D');title=Font(bold=True,size=13)
    top=Alignment(vertical='top',wrap_text=True)
    def number(value):
        try:return float(Decimal(str(value).strip()))
        except (InvalidOperation,ValueError):return None
    def spec(value):
        text=str(value or '').strip()
        return '未提供' if text in ('','UNKNOWN','unknown','None') else text
    cursor=[0]
    def put(values,style=None,money=()):
        """One row; numbers stay numeric, prices use a two-decimal format. An empty list still
        advances one row, so tables stay separated from merged text and Excel can sort them."""
        cursor[0]+=1;row=cursor[0]
        for col,value in enumerate(values,1):
            cell=sheet.cell(row=row,column=col)
            if isinstance(value,(int,float)) and not isinstance(value,bool):
                cell.value=value
                if col in money:cell.number_format='#,##0.00'
            else:
                cell.value='' if value is None else str(value);cell.data_type='s'
            cell.alignment=top
            if style=='head':cell.font=head;cell.fill=fill
        return row
    def wide(label,text,style=None):
        """Label in column A, text spanning the remaining columns, height sized to the text."""
        row=put([label,text],style)
        if style=='title':
            # Titles are not merged: a bold label in column A shows across the empty cells beside it.
            sheet.cell(row=row,column=1).font=title;return
        sheet.merge_cells(start_row=row,start_column=2,end_row=row,end_column=last)
        chars=sum(widths[1:])*1.1
        sheet.row_dimensions[row].height=max(18,15*math.ceil(max(len(str(text or label)),1)/chars)+3)
    filters=p.get('filters',{})
    wide('造价参考分析报告',None,'title')
    wide('工程需求',report.requirement);wide('成果状态','造价参考，不是业务批准价或合理价')
    wide('生成时间',report.created_at.strftime('%Y-%m-%d %H:%M'))
    for key,value in describe(report.requirement).items():wide('需求识别·'+key,value)
    if p['search'].get('work_steps'):wide('工序拆分','；'.join(f'{i}. {s}' for i,s in enumerate(p['search']['work_steps'],1)))
    wide('检索条件','楼栋：'+(filters.get('building') or '不限')+'；项目：'+(filters.get('project') or '不限')+'；年份：'+(filters.get('year_from') or '不限')+'—'+(filters.get('year_to') or '不限'))
    wide('检索范围',f"{p['search'].get('corpus_count','')}条历史价格记录；第二批原生Excel优先，历史PDF识别不参与")
    put([]);wide('待补充的条件',None,'title')
    for i,question in enumerate(p['missing'],1):wide(f'问题{i}',question)
    if any(sec['summary'] for sec in sections):
        put([]);wide('分工序价格比较',None,'title')
        wide('说明','不同合同的观察单价，税费、供料与计量口径未确认，须核对原表后才能作为报价依据。')
        put(['工序','可比案例','来源工程','最低（元/㎡）','中位数（元/㎡）','最高（元/㎡）','判断'],'head')
        for sec in sections:
            sm=sec['summary']
            if not sm:continue
            judge='价格分布观察' if sm['sufficient'] else ('样本不足' if sm['count'] else '无可比案例')
            if sm.get('outliers'):judge+='；离群值 '+'、'.join(sm['outliers'])+'，请先核对原表'
            row=put([sec['label'],sm['count'],sm['projects'],number(sm.get('low','')),number(sm.get('median','')) if sm['sufficient'] else '—',number(sm.get('high','')),judge],money=(4,5,6))
            sheet.merge_cells(start_row=row,start_column=7,end_row=row,end_column=last)
    put([]);wide('历史相似案例',None,'title')
    put(['工序','类别','清单项目','规格特征','单位','单价（元）','价格阶段','年份','来源工程','差异与核对提示','同项目相同价格记录','匹配','原文件','工作表','行号','SHA256'],'head')
    first_case=cursor[0]
    roles={'main':'主要案例','more':'更多同工序案例','accessory':'附属项目'}
    for sec in sections:
        for role in ('main','more','accessory'):
            for r in sec[role]:
                notes=[n for n in [r.get('outlier_note'),r.get('unit_note')] if n]+list(r.get('scope_notes') or [])
                hit=f"命中{len(r['matched_terms'])}/{r['term_total']}（{'、'.join(r['matched_terms'])}）" if r.get('matched_terms') is not None else r.get('match_reason','')
                rate=number(r['rate'])
                row_no=number(r['row'])
                put([sec['label'] or '—',roles[role] if sec['label'] and sec['label']!='其他相关案例' else '补充参考',r['item'],spec(r['spec']),r['unit_value'],
                     rate if rate is not None else r['rate'],stage_label(r['stage']),r['year'] or '未知',r.get('project_folder',''),'；'.join(notes) or '—',
                     len(r.get('variants') or []),hit,r['path'],r['sheet'],int(row_no) if row_no is not None else r['row'],r['sha']],money=(6,))
    sheet.auto_filter.ref=f'A{first_case}:{get_column_letter(last)}{cursor[0]}'
    put([]);wide('风险与限制',None,'title')
    for text in p['limitations']:wide('',text)
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_setup.orientation='landscape';sheet.page_setup.paperSize=sheet.PAPERSIZE_A3;sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0
    if p.get('estimate',{}).get('work_items'):
        from .estimate_export import add_sheets
        sheet.title='附录-历史案例';add_sheets(book,report)
    if outdated_reason(p):
        notice=book.create_sheet('已过期说明',0);notice['A1']=outdated_reason(p);notice['A1'].font=Font(bold=True,color='C00000');notice.column_dimensions['A'].width=110;book.active=0
    evidence=book.create_sheet('分析及来源依据')
    for row in [['成果ID',str(report.pk)],['成果SHA256',report.snapshot_sha256],['需求',report.requirement],['模型推理记录',str(p['understanding_model'])],['检索排序记录',str(p['search'])]]:
        evidence.append(row)
        for cell in evidence[evidence.max_row]:cell.data_type='s';cell.alignment=Alignment(wrap_text=True,vertical='top')
    evidence.column_dimensions['A'].width=24;evidence.column_dimensions['B'].width=110
    out=io.BytesIO();book.save(out);return out.getvalue()
