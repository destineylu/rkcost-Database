"""Views of existing contract batches and native exceptions; no approval writes."""
from collections import Counter
from decimal import Decimal,localcontext
from pathlib import Path
from django.db.models import Q
from django.core.exceptions import ValidationError,PermissionDenied
from backend.core.models import (ContractPriceSubmission,ReviewDecision,PricePublication,PriceRevision,
    NativeExcelPriceCandidate,SourceGrant)
from backend.pricing.native_technical import inspect

def reserved_native_ids(contract,source):
    reserved=set()
    for batch in ContractPriceSubmission.objects.filter(contract=contract,source=source):
        ids=batch.payload.get('price_revision_ids',[])
        if PriceRevision.objects.filter(supersedes_id__in=ids).exists():continue
        if ReviewDecision.objects.filter(price_id__in=ids).exclude(outcome='accept').exists():continue
        reserved.update(batch.payload.get('request',{}).get('ids',[]))
    return reserved

def technical_summary(rows):
    units=Counter();changes=Counter();clean=0;exceptions=0;total=Decimal('0')
    with localcontext() as ctx:
        ctx.prec=80
        for row in rows:
            report=inspect(row)
            if report['excluded']:continue
            if report['ok']:
                clean+=1;units[row.unit]+=1;total+=report['values']['amount'].quantize(Decimal('.01'),rounding='ROUND_HALF_UP')
                for c in report['changes']:changes[c['rule']]+=1
            else:exceptions+=1
    labels={'EXISTING_AMOUNT_CENT_COMPARISON':'合价按现有到分口径规范','EXACT_TRAILING_ZERO_REMOVAL':'精确删除冗余末尾零','EXPLICIT_UNIT_TEXT_ALIAS':'明确单位文字别名'}
    return {'clean':clean,'exceptions':exceptions,'technical_total':format(total,'.2f'),
            'units':dict(units),'normalizations':dict(changes),'normalization_text':'；'.join(labels[k]+str(v)+'次' for k,v in changes.items()),'business_approved':False}

def batch_queue(actor,contracts,q):
    batches=ContractPriceSubmission.objects.filter(contract__in=contracts).select_related('contract','source','actor').order_by('-created_at')
    if q:batches=batches.filter(Q(contract__business_number__icontains=q)|Q(contract__name__icontains=q)|Q(contract__supplier_contract__supplier__name__icontains=q)|Q(contract__supplier_contract__project__name__icontains=q))
    grant_pairs=set(SourceGrant.objects.filter(user=actor,can_review=True,revoked_at__isnull=True).values_list('occurrence__asset__sha256','occurrence__original_path'))
    rows=[]
    for batch in batches:
        from backend.pricing.contract_release import check_contract
        try:check_contract(actor,batch.contract,batch.source)
        except (ValidationError,PermissionDenied):continue
        if (batch.source.source_sha256,str(Path(batch.source.original_root)/batch.source.relative_path)) not in grant_pairs:continue
        ids=batch.payload.get('price_revision_ids',[])
        if not ids:continue
        if PriceRevision.objects.filter(supersedes_id__in=ids).exists():continue
        decisions=list(ReviewDecision.objects.filter(price_id__in=ids).values('price_id','slot','outcome','reviewer_id'))
        published=PricePublication.objects.filter(price_id__in=ids).count()
        if published==len(ids):continue
        first=[d for d in decisions if d['slot']=='review_1']
        second=[d for d in decisions if d['slot']=='review_2']
        if any(d['outcome']!='accept' for d in decisions):
            if actor.pk!=batch.actor_id:continue
            state='已退回，准备新批次';action='重新核对提交';kind='returned'
        elif not decisions and actor.has_perm('core.publish_price') and actor.pk!=batch.actor_id:
            state='待确认发布';action='核对并确认';kind='confirm'
        elif not first and actor.has_perm('core.add_reviewdecision'):
            state='待第一人独立审核';action='整批审核';kind='review_1'
        elif len(first)==len(ids) and not second and actor.has_perm('core.add_reviewdecision') and all(d['reviewer_id']!=actor.pk for d in first):
            state='待第二人独立审核';action='独立整批审核';kind='review_2'
        elif len(first)==len(ids) and len(second)==len(ids) and actor.has_perm('core.publish_price') and all(d['reviewer_id']!=actor.pk for d in decisions):
            state='双审完成，待独立发布';action='核对范围并发布';kind='publish'
        else:continue
        rows.append({'batch':batch,'state':state,'action':action,'kind':kind,'count':len(ids)})
    return rows

def native_exceptions(q='',source_id=None):
    rows=NativeExcelPriceCandidate.objects.select_related('source','technical_resolution').exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').order_by('source_id','worksheet','source_row')
    if q:rows=rows.filter(Q(source__contract_codes_candidate__icontains=q)|Q(source__project_group_candidate__icontains=q)|Q(source__relative_path__icontains=q)|Q(item_name__icontains=q))
    if source_id:rows=rows.filter(source_id=source_id)
    result=[]
    for row in rows:
        report=inspect(row)
        if not report['ok']:result.append({'row':row,'issues':report['issues'],'changes':report['changes'],'target':'NATIVE:'+str(row.source_id)})
    return result
