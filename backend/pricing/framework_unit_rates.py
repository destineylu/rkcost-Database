"""Explicit component-table profile, not a general incomplete-price promotion.

The immutable unapproved receipt uses the existing partial-evidence table.
Only the original Registry human review/publication may approve a unit rate.
"""
from backend.ingestion.source_paths import local_original
import hashlib,re,uuid
from pathlib import Path
from decimal import Decimal,InvalidOperation,localcontext,ROUND_HALF_UP
from django.core.exceptions import ValidationError
from backend.core.models import NativeExcelPartialPriceEvidence
from backend.core.validation import canonical_digest
from backend.workbench.pdf_formal_publication import UNIT_ALIASES

KIND='FRAMEWORK_UNIT_RATE'
EVIDENCE_KIND='FRAMEWORK_COMPONENT_UNIT_RATE'
PROFILE='COMPONENT-ABCDE-EXCLUDED-TAX-v1'
NAMESPACE=uuid.UUID('766e0d04-d063-4239-a103-f7839487edce')
CENT=Decimal('.01');NOISE=Decimal('.00000001')

def compact(value):return re.sub(r'\s+','',str(value or '')).replace('（','(').replace('）',')')
def exact(raw):
    try:value=Decimal(str(raw))
    except (InvalidOperation,ValueError,TypeError):raise ValidationError('组成单元格缺失或不是十进制数')
    if not value.is_finite() or value<0 or value>Decimal('9999999999999999'):raise ValidationError('组成金额超限或为负数/非有限数')
    return value
def cents(raw):
    value=exact(raw);rounded=value.quantize(CENT,rounding=ROUND_HALF_UP)
    if abs(value-rounded)>NOISE:raise ValidationError('保存金额存在实质分以下精度，不能按浮点尾差自动取整')
    return rounded
def normalize_unit(raw):
    unit=next((key for key,aliases in UNIT_ALIASES.items() if raw in aliases),None)
    if not unit:raise ValidationError('原单位未获得一对一文字规范化支持')
    return unit

def preview(source):
    """Read/hash/check original source only; no source, price or approval writes."""
    from scripts.ingest_native_reorganized_excel import iter_workbook,text
    path=local_original(Path(source.original_root)/source.relative_path)
    def verify_hash():
        with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
        if actual!=source.source_sha256:raise ValidationError('复杂单价原件哈希变化，停止提取')
    verify_hash();result=[];found=False
    for sheet,stream,error in iter_workbook(path):
        if error or stream is None:raise ValidationError('原生工作表无法安全读取：'+str(error))
        cells=[(rid,[text(v) for v in values]) for rid,values in stream]
        header=None;coefficient=None
        for index,(rid,vals) in enumerate(cells[:20]):
            if len(vals)<9:continue
            if compact(vals[7])=='综合费率':coefficient=exact(vals[8])
            if (compact(vals[0])=='序号' and compact(vals[1])=='项目名称' and compact(vals[2])=='单位'
                    and compact(vals[3])=='工程量' and compact(vals[4])=='综合单价组成明细'
                    and all(s in compact(vals[8]) for s in ['综合单价','不含增值税','E=A+B+C+D'])):
                if index+1>=len(cells):raise ValidationError('组成第二层表头缺失')
                sub=cells[index+1][1]
                if len(sub)<8 or not all(x in compact(sub[c]) for c,x in [(4,'人工费A'),(5,'主材单价B'),(6,'辅材及机械费C'),(7,'D=(A+B+C)*综合费率')]):raise ValidationError('组成列或费率规则不符合已验证结构')
                header=(rid,cells[index+1][0],vals,sub)
        if header is None:continue
        if coefficient is None or not 0<=coefficient<=1:raise ValidationError('综合费率未取得明确保存值或超出本适配范围')
        found=True
        for rid,vals in cells:
            if rid<=header[1] or len(vals)<2 or not re.fullmatch(r'\d+(?:\.\d+)*',vals[0].strip()) or not vals[1].strip():continue
            error=None;meta={'profile':PROFILE,'source_kind':KIND,'header_rows':[header[0],header[1]],'headers':[header[2],header[3]],'raw_cells':{chr(65+c)+str(rid):v for c,v in enumerate(vals[:10])},'coefficient_raw':str(coefficient),'technical_only':True}
            unit=vals[2].strip() if len(vals)>2 else '';rate=''
            try:
                if len(vals)<9:raise ValidationError('组成单元格不完整')
                normalize_unit(unit);reference=exact(vals[3])
                if reference!=1:raise ValidationError('本已验证结构仅支持原件明确的单位组价基数1，不猜测其他基数含义')
                components=[cents(vals[c]) for c in [4,5,6,7]];price=cents(vals[8])
                if price<=0:raise ValidationError('协议单价须为正数')
                with localcontext() as context:
                    context.prec=70;fee=(sum(components[:3])*coefficient).quantize(CENT,rounding=ROUND_HALF_UP);total=sum(components).quantize(CENT)
                if fee!=components[3] or total!=price:raise ValidationError('综合费率或A+B+C+D与保存单价不一致')
                rate=format(price,'f');meta.update({'component_amounts':[format(x,'f') for x in components],'saved_rate_raw':vals[8],'reference_quantity_raw':vals[3],'reference_quantity_not_work_measurement':True,'sum_to_cent':format(total,'f'),'fee_to_cent':format(fee,'f'),'normalization':'技术核对到分，仅容许<=1e-8缓存尾差；不确认业务税费/舍入规则'})
            except ValidationError as exc:error='；'.join(exc.messages)
            meta['technical_error']=error
            fields={'worksheet':sheet,'source_row':rid,'item_name':vals[1].strip(),'specification':vals[9] if len(vals)>9 else '',
                'unit_raw':unit,'quantity_raw':'','unit_price_raw':rate or (vals[8] if len(vals)>8 else ''),'amount_raw':'','evidence_kind':EVIDENCE_KIND,
                'rate_header':str(header[2][8]),'source_columns':meta,'amount_check':'UNIT_RATE_COMPONENTS_MATCH' if error is None else 'UNIT_RATE_COMPONENTS_BLOCKED'}
            fingerprint=canonical_digest({'source_sha256':source.source_sha256,'fields':fields})
            row=NativeExcelPartialPriceEvidence(source=source,pk=uuid.uuid5(NAMESPACE,str(source.pk)+'|'+sheet+'|'+str(rid)+'|'+PROFILE),row_fingerprint=fingerprint,**fields)
            row.unit=unit;row.technical_error=error;result.append(row)
    verify_hash()
    if not found or not result:raise ValidationError('未匹配已验证的未税综合单价ABCDE结构；不自动猜测列或推广其他组成表')
    return result

def values(row):
    if row.evidence_kind!=EVIDENCE_KIND or row.quantity_raw or row.amount_raw:raise ValidationError('仅显式协议单位价适用；不得带入虚构数量或合价')
    meta=row.source_columns
    if meta.get('profile')!=PROFILE or meta.get('technical_error') or meta.get('source_kind')!=KIND:raise ValidationError('单位价组成技术校核未通过')
    return {'candidate_id':str(row.pk),'name':row.item_name,'specification':row.specification,'unit_raw':row.unit_raw,'unit_id':normalize_unit(row.unit_raw),
        'quantity':None,'rate':format(cents(row.unit_price_raw),'f'),'amount':None,'row':row.source_row,'sheet':row.worksheet,
        'source_columns':meta,'row_fingerprint':row.row_fingerprint,'components':meta,'source_kind':KIND}

def verified_values(row,cache):
    key=str(row.source_id)
    if key not in cache:cache[key]={str(r.pk):r for r in preview(row.source)}
    original=cache[key].get(str(row.pk))
    if original is None or values(original)!=values(row):raise ValidationError('单位价技术记录与当前原件或不可覆盖快照不一致')
    return values(row)

def materialize(source,member_ids):
    rows={str(r.pk):r for r in preview(source)};result=[]
    for identity in member_ids:
        if identity not in rows:raise ValidationError('选中行不属于本来源或当前适配版本')
        fresh=rows[identity];values(fresh)
        old=NativeExcelPartialPriceEvidence.objects.filter(source=source,worksheet=fresh.worksheet,source_row=fresh.source_row,evidence_kind=EVIDENCE_KIND).first()
        if old:
            if old.pk!=fresh.pk or values(old)!=values(fresh):raise ValidationError('已登记单元格证据发生变化，不允许覆盖')
            result.append(old)
        else:fresh.save();result.append(fresh)
    return sorted(result,key=lambda r:(r.worksheet,r.source_row))
