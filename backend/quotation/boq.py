"""Unpriced bill import reusing the original native Excel reader and explicit heading roles."""
import re
import uuid
from datetime import timedelta
from django.utils import timezone
from django.db import transaction
from . import services as quotes
from .models import QuoteLine
from scripts.ingest_native_reorganized_excel import iter_workbook,text,number
from backend.ingestion.native_excel_integration import role_columns,BLOCK,NONITEM


DESCRIPTIVE = re.compile(r'品牌|规格|型号|特征|做法|说明|备注|描述')


def describe_columns(vals, active):
    """(column, short label) for each descriptive column of the heading row, in sheet order."""
    taken = {active.get(k) for k in ('name', 'unit', 'qty', 'rate', 'amount', 'seq', 'code')}
    columns = []
    for index, raw in enumerate(vals):
        label = str(raw or '').strip()
        if index in taken or not label or len(label) > 40:
            continue
        if DESCRIPTIVE.search(label) or index == active.get('spec'):
            columns.append((index, label.split('/')[-1] if '/' in label else label))
    return columns


def compose_spec(vals, desc):
    """One descriptive column keeps its text as written; several are joined with their labels."""
    parts = [(label, vals[col].strip()) for col, label in desc if col < len(vals) and vals[col].strip()]
    if len(parts) <= 1:
        return parts[0][1] if parts else ''
    return '；'.join(f'{label}：{value}' for label, value in parts)


def rows_from_boq(path,skipped=None,notes=None):
    """skipped, when given, collects (sheet, row, name) of heading and summary rows that were left out;
    notes, when given, collects plain-language remarks about how the sheet was read."""
    rows=[];issues=[]
    for sheet,stream,error in iter_workbook(path):
        if error or stream is None:issues.append(f'{sheet}: {error}');continue
        if any(x in sheet for x in BLOCK):continue
        window=[];active=None;desc=[]
        for rid,values in stream:
            vals=[text(v) for v in values[:120]]
            roles=role_columns(vals)
            if roles and ('name' in roles or 'qty' in roles):
                window=(window+[(rid,roles)])[-3:]
                combined={}
                for index,mapping in window:
                    if rid-index<=2:combined.update(mapping)
                if all(len(combined.get(k,[]))==1 for k in ('name','unit','qty')):
                    active={k:v[0] for k,v in combined.items() if len(v)==1}
                    # Every descriptive column (brand, model/spec, features, method notes) is kept, not only
                    # the one column named exactly "规格".
                    desc=describe_columns(vals,active)
                    if notes is not None and any('复核' in v and '量' in v for v in vals) and active.get('qty') is not None:
                        qty_label=vals[active['qty']] or '数量'
                        review=next(v for v in vals if '复核' in v and '量' in v)
                        notes.append(f'工作表“{sheet}”：原表同时有“{qty_label}”和“{review}”两列，本次按“{qty_label}”列导入；正式报价前请确认采用哪一口径')
                    continue
            if not active:continue
            def cell(key):
                col=active.get(key);return vals[col] if col is not None and col<len(vals) else ''
            name=cell('name');unit=cell('unit')
            if not name or NONITEM.search(name):continue
            # Standard BOQ section labels can appear below the last detail row.
            # Only an explicitly known, otherwise empty heading is skippable;
            # genuine items with missing units must still stop the import.
            if name in ('措施项目','分部分项工程','单价措施项目') and not any(cell(k) for k in ('unit','qty','rate','amount','spec','seq','code')):continue
            # A row without unit, quantity and unit price is a category heading or a summary (e.g.
            # "拆除工程", "整个项目"), not something to price. A row WITH a quantity but no unit still stops the import.
            if not unit and not cell('qty') and not (cell('rate') and number(cell('rate')) is not None):
                if skipped is not None:skipped.append((sheet,rid,name))
                continue
            if not unit or len(unit)>50:issues.append(f'{sheet}!{rid}: 缺单位或单位过长');continue
            try:
                qty=quotes.quantity_value(cell('qty'))
                price=quotes.manual_rate(cell('rate')) if cell('rate') and number(cell('rate')) is not None else None
                name=quotes.text(name,'项目名称',200,True)
                spec=quotes.text(compose_spec(vals,desc),'规格特征',1200)
            except Exception as exc:issues.append(f'{sheet}!{rid}: {exc}');continue
            rows.append({'name':name,'unit':unit,'specification':spec,'quantity':None if qty is None else format(qty,'f'),
                         'unit_price':price,'sheet':sheet,'row':rid,'columns':{**{k:v+1 for k,v in active.items()},'descriptive':[c+1 for c,_ in desc]}})
    return rows,issues


DISCIPLINE_WORDS = (
    ('demolition', ('拆除', '拆卸', '拆旧', '铲除')),
    ('hvac', ('空调', '风机盘管', '风管', '通风', '新风', '暖通', '排烟', '送风', '排风')),
    ('electrical', ('电缆', '电线', '配电', '管线', '桥架', '灯具', '开关', '插座', '电气', '强电', '弱电')),
    ('decoration', ('吊顶', '顶棚', '天棚', '墙面', '地面', '涂料', '乳胶漆', '腻子', '瓷砖', '地毯', '隔墙', '玻璃', '饰面', '踢脚', '石材')),
)


def discipline_from_name(name):
    """Default 专业 for an imported line from its name; the user can change it on the quote page."""
    for key, words in DISCIPLINE_WORDS:
        if any(w in name for w in words):
            return key
    return 'other'


@transaction.atomic
def import_rows(actor,quote_id,version,rows,*,sha256,original_name,storage_path,occurrence_id=None):
    if not rows:quotes.fail('没有识别到名称、单位和工程量表头下的有效清单；原报价未改动。')
    quote=quotes.lock_quote(actor,quote_id,version);before=quotes.quote_state(quote,version=quote.version-1)
    existing={l.reference_snapshot.get('candidate_id') for l in quote.lines.all()};accepted=[]
    for row in rows:
        key=f'BOQ:{sha256}:{row["sheet"]}:{row["row"]}'
        if key not in existing:accepted.append((key,row));existing.add(key)
    if quote.lines.count()+len(accepted)>150:quotes.fail('导入后超过150条明细，请按工程拆分报价。')
    last=quote.lines.order_by('-created_at').values_list('created_at',flat=True).first()
    ordered_at=max(timezone.now(),last) if last else timezone.now()
    for position,(key,row) in enumerate(accepted,1):
        data={'candidate_id':key,'source_type':'MANUAL_BOQ','status':'USER_UPLOADED_UNAPPROVED',
            'name':row['name'],'specification':row['specification'],'unit':row['unit'],'unit_price':row['unit_price'],
            'project_name':quote.name,'source_file':original_name,'stage_label':'本次工程量清单，单价由人工选用',
            'boq_evidence':{'sha256':sha256,'worksheet':row['sheet'],'row':row['row'],'columns':row['columns'],'storage_path':storage_path},
            'quote_notes':''}
        if occurrence_id is not None:
            data['boq_evidence']['occurrence_id']=str(occurrence_id)
        line=QuoteLine.objects.create(quote=quote,origin='manual',reference_snapshot=data,quantity=row['quantity'],discipline=discipline_from_name(row['name']))
        # Windows clock resolution can give adjacent rows the same creation time.
        QuoteLine.objects.filter(pk=line.pk).update(created_at=ordered_at+timedelta(microseconds=position))
    quotes.audit_quote(quote,'import_boq',before,source_sha256=sha256,rows_imported=len(accepted))
    return quote,len(accepted)
