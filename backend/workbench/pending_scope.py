"""The original pending queue projected before names, counts and actions are read."""
from pathlib import Path
from django.core.exceptions import PermissionDenied
from backend.core.models import NativeExcelSource
from backend.suppliers.models import BusinessMasterCandidate
from . import document_access as access


def actor_now():
    from .document_middleware import current_actor
    return current_actor.get()


def limited(actor):return access.enabled() and not access.is_admin(actor)


def pairs(actor,action='copy'):
    return {(access.canonical_path(o.original_path),o.asset.sha256) for o in access.Policy(actor).occurrences(action)}


def sources_visible(payload,visible):
    sources=payload.get('sources') or []
    return bool(sources) and all(isinstance(s,dict) and (access.canonical_path(s.get('path','')),s.get('sha256')) in visible for s in sources)


def candidates(actor,qs=None,action='copy'):
    qs=BusinessMasterCandidate.objects.all() if qs is None else qs
    if not limited(actor):return qs
    visible=pairs(actor,action)
    return qs.filter(pk__in=[c.pk for c in qs if sources_visible(c.payload,visible)])


def require_candidate(actor,candidate,action='copy',data=None):
    if not limited(actor):return
    try:
        if not candidates(actor,action=action).filter(pk=candidate.pk).exists():raise PermissionDenied('资料包不在处理范围')
        if data:
            from .business_scope import require_supplier,require_ledger,ledger_ids
            from backend.suppliers.models import SupplierContract
            for field in ('parent_contract_id','existing_contract_id'):
                if data.get(field):require_ledger(actor,data[field])
            if data.get('supplier_id'):require_supplier(actor,data['supplier_id'])
            if data.get('project_id') and not SupplierContract.objects.filter(pk__in=ledger_ids(actor),project_id=data['project_id']).exists():raise PermissionDenied('项目不在处理范围')
    except (PermissionDenied,ValueError):
        access.audit(actor,'candidate_denied',candidate_id=str(candidate.pk),action=action)
        raise PermissionDenied('候选、项目、供应商或合同不在本人可处理范围') from None


def native_sources(actor):
    qs=NativeExcelSource.objects.all()
    if not limited(actor):return qs
    visible=pairs(actor)
    return qs.filter(pk__in=[s.pk for s in qs if (access.canonical_path(Path(s.original_root)/s.relative_path),s.source_sha256) in visible])


def supplier_objects(model,user):
    from .business_scope import complete_suppliers,ledger_ids
    if not limited(user):return model.objects.all()
    if model.__name__=='ContractPerformance':return model.objects.filter(contract_id__in=ledger_ids(user))
    if model.__name__=='SupplierApproval':
        from .admission_scope import visible
        ids=set(visible(user).exclude(approval__isnull=True).values_list('approval_id',flat=True))
        from django.db.models import Q
        return model.objects.filter((Q(supplier__in=complete_suppliers(user)) & ~Q(payload__action='admit'))|Q(pk__in=ids))
    return model.objects.filter(supplier__in=complete_suppliers(user))


def require_approval(user,item):
    if not limited(user):return
    if not supplier_objects(type(item),user).filter(pk=item.pk).exists():
        access.audit(user,'approval_denied',approval_id=str(item.pk))
        raise PermissionDenied('审批事项不在本人资料范围')


def quality_context(user):
    from django.db.models import Count
    from backend.core.models import NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,NativeExcelPriceResolution,ExcelIntegrationRun,PriceEvidenceRelation
    sources=native_sources(user)
    complete=NativeExcelPriceCandidate.objects.filter(source__in=sources)
    partial=NativeExcelPartialPriceEvidence.objects.filter(source__in=sources)
    active=complete.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
    mismatch=complete.filter(amount_check='MONEY_MISMATCH_REVIEW').exclude(technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ','COLUMN_ALIGNED_ARITHMETIC'])
    groups=list(mismatch.values('source_id','source__relative_path','source__document_stage_candidate','source__contract_codes_candidate').annotate(count=Count('id')).order_by('-count'))
    full=set(active.values_list('source_id',flat=True));part=set(partial.values_list('source_id',flat=True))
    ids=set(sources.values_list('pk',flat=True));old=set(sources.filter(skipped_existing_rows__gt=0).values_list('pk',flat=True))
    return {'nav':'native_excel_quality','groups':groups,'source_count':len(ids),'run_count':ExcelIntegrationRun.objects.filter(source__in=sources).count(),'run_errors':ExcelIntegrationRun.objects.filter(source__in=sources,status__in=['ERROR','RUNNING','PENDING']).count(),'source_relation_count':PriceEvidenceRelation.objects.filter(left_kind='FILE',left_key__in=sources.values('relative_path'),right_kind='NATIVE',right_key__in=[str(pk) for pk in complete.values_list('pk',flat=True)]).count(),
        'amount_mismatches':mismatch.count(),'complete_sources':len(full),'partial_without_complete':len(part-full),
        'needs_layout':len(ids-full-part-old),'partial_total':partial.exclude(pk__in=PriceEvidenceRelation.objects.filter(left_kind='PARTIAL',right_kind='PARTIAL',relation='EXACT_DUPLICATE',right_key__in=[str(pk) for pk in partial.values_list('pk',flat=True)]).values('left_key')).count(),'complete_total':active.count(),
        'excluded_count':NativeExcelPriceResolution.objects.filter(candidate__in=complete,disposition='COST_ANALYSIS_NOT_BOQ').count(),
        'corrected_count':NativeExcelPriceResolution.objects.filter(candidate__in=complete,disposition='COLUMN_ALIGNED_ARITHMETIC').count()}

def historical_rows(actor,qs):
    if not limited(actor):
        return qs
    visible=pairs(actor)
    from .business_scope import ledger_ids
    ledgers=ledger_ids(actor)
    return qs.filter(pk__in=[row.pk for row in qs if sources_visible({'sources':row.sources},visible)
        and (not row.contract_id or row.contract_id in ledgers)])


def require_historical(actor,row,supplier_name=''):
    if not limited(actor):
        return
    from backend.suppliers.models import HistoricalContract,Supplier
    from .business_scope import complete_suppliers
    if not historical_rows(actor,HistoricalContract.objects.filter(pk=row.pk)).exists():
        raise PermissionDenied('历史合同及其资料不在授权范围')
    if supplier_name:
        from backend.suppliers.history import alias_key,supplier_index
        matched=supplier_index().get(alias_key(supplier_name))
        if matched and isinstance(matched,Supplier) and matched.pk!=row.supplier_id and not complete_suppliers(actor).filter(pk=matched.pk).exists():
            raise PermissionDenied('目标供应商不在处理范围')
