"""Batch suggestions never silently change a quote or its quantities."""
import uuid
from decimal import Decimal
from django.core.exceptions import ValidationError
from backend.quotation import services as quotes
from backend.ingestion.unified_prices import unified_queryset, canonical_unit, line_query
from .services import authorize,pool,find,number

# Suggestions are a short ranked list per line; every other match stays one click away.
SUGGESTIONS=10

def suggest(actor,quote_id,allowed_pdf=None):
    authorize(actor);quote=quotes.owned(actor,quote_id)
    corpus=pool(actor,{},allowed_pdf);result=[]
    for line in quote.lines.order_by('created_at','id'):
        data=line.reference_snapshot;unit=data.get('unit','')
        matched,meta=find(actor,(data.get('name','')+' '+data.get('specification',''))[:500],{},allowed_pdf,
            rows=[r for r in corpus if canonical_unit(r['unit_value'])==canonical_unit(unit)],use_model=False,limit=SUGGESTIONS)
        flags=[];current=number(data.get('unit_price'))
        if current is None:flags.append('缺有效正单价')
        if not line.quantity:flags.append('缺本次工程量')
        if not data.get('specification'):flags.append('缺规格/工艺特征')
        if not matched:flags.append('没有同原单位可比候选；禁止自动换算')
        source_sha=data.get('reference_evidence',{}).get('sha') or data.get('boq_evidence',{}).get('sha256')
        comparable=[r for r in matched if source_sha and r['sha']==source_sha and r['item']==data.get('name') and r['spec']==data.get('specification')]
        if current is not None and len(comparable)>=3 and len({r['stage'] for r in comparable})==1:
            rates=sorted(r['rate_decimal'] for r in comparable);median=(rates[len(rates)//2]+rates[(len(rates)-1)//2])/2
            if current>median*2 or current<median/2:flags.append('同来源、同名称规格和单位单价偏离候选中位数2倍界限：需回查原件，尚不能认定不合理价')
        if any('不一致' in check for r in matched for check in r.get('technical_checks',[])):
            flags.append('存在原数量×单价与合价不一致的参考候选，不应直接采用')
        # No speculative deviation percentage for tax-unknown sources.
        for row in matched:
            row['difference']=format(current-row['rate_decimal'],'f') if current is not None else '当前缺价'
            row['difference_note']='仅原始数值差；不同税费/工艺/供料范围未确认，不能视为不合理偏差'
        result.append({'line':line,'data':data,'features':{'name':data.get('name'),'specification':data.get('specification'),
            'unit':unit,'quantity':line.quantity},'matches':matched,'flags':flags,'meta':meta,
            'total':unified_queryset({'q':line_query(data.get('name','')),'unit':unit},allowed_pdf=allowed_pdf).count()})
    return quote,result

def adopt(actor,quote_id,*,line_id,selection,version,token,ack,allowed_pdf=None):
    authorize(actor);quote=quotes.owned(actor,quote_id)
    if not quote.lines.filter(pk=line_id,origin='manual').exists():raise ValidationError('只能为本人报价人工清单采纳建议')
    kind,identity=selection.split(':',1);uuid.UUID(identity)
    if kind=='FORMAL':
        if not ack:raise ValidationError('请人工确认采用原已批准历史单价')
        from backend.core.models import PricePublication
        pub=PricePublication.objects.get(pk=identity)
        return quotes.reference(actor,quote_id,'FORMAL:'+str(pub.price_id),version,replace_line=str(line_id),preserve_bill=True)
    record=unified_queryset({'kind':kind,'record':identity},allowed_pdf=allowed_pdf).first()
    if not record:raise ValidationError('来源不存在或当前不可访问')
    return quotes.reference_candidates(actor,quote_id,version,[record],token,ack,replace_line=str(line_id))
