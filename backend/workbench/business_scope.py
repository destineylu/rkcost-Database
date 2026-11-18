"""Request-local projections for original business pages, no persisted grants."""
from collections import defaultdict
from pathlib import Path
from django.core.exceptions import PermissionDenied,ValidationError
from backend.suppliers.models import Supplier, SupplierContract, HistoricalContract, SupplierQuoteSource
from . import document_access as access
from .document_business import allowed_contracts


def ledger_ids(user,action='copy'):
    """Formal agreements and independently confirmed historical-only ledgers."""
    from backend.core.models import ContractVersion
    from backend.suppliers.services import supplier_scope
    result=set(allowed_contracts(user,action).exclude(supplier_contract__isnull=True).values_list('supplier_contract_id',flat=True))
    policy=access.Policy(user)
    if policy.admin:return set(SupplierContract.objects.values_list('pk',flat=True))
    visible={(access.canonical_path(o.original_path),o.asset.sha256) for o in policy.occurrences(action)}
    versioned=ContractVersion.objects.exclude(supplier_contract__isnull=True).values('supplier_contract_id')
    scope=supplier_scope(user)
    qs=SupplierContract.objects.exclude(pk__in=versioned)
    if scope is not None:qs=qs.filter(supplier_id__in=scope)
    for ledger in qs:
        rows=list(HistoricalContract.objects.filter(contract=ledger))
        from backend.suppliers.models import BusinessMasterDecision
        decisions=list(BusinessMasterDecision.objects.filter(contract=ledger,outcome='confirmed').select_related('candidate'))
        if not rows and decisions:
            from .pending_scope import sources_visible
            if all(sources_visible(d.candidate.payload,visible) for d in decisions) and all(price_source_visible(key,visible) for key in ledger.price_sources.values_list('excel_source_id',flat=True)):
                result.add(ledger.pk)
            continue
        if not rows or any(r.state!='confirmed' or r.supplier_id!=ledger.supplier_id or not r.sources for r in rows):continue
        if not all((access.canonical_path(item.get('path','')),item.get('sha256')) in visible for r in rows for item in r.sources):continue
        if not all(price_source_visible(key,visible) for key in SupplierQuoteSource.objects.filter(contract=ledger).values_list('excel_source_id',flat=True)):continue
        result.add(ledger.pk)
    return result


def price_source_visible(key,visible):
    from backend.core.models import NativeExcelSource,ExcelPriceIntake,MachinePriceIntake
    try:
        if key.startswith('NATIVE:'):
            native=NativeExcelSource.objects.filter(pk=key[7:]).first()
            return bool(native and (access.canonical_path(Path(native.original_root)/native.relative_path),native.source_sha256) in visible)
        if key.startswith('PDF:'):
            rows=list(MachinePriceIntake.objects.filter(source_sha256=key[4:]).select_related('occurrence'))
            return bool(rows) and all((access.canonical_path(r.occurrence.original_path),r.source_sha256) in visible for r in rows)
        rows=list(ExcelPriceIntake.objects.filter(source_id=key))
        return bool(rows) and all((access.canonical_path(r.source_path),r.source_sha256) in visible for r in rows)
    except (ValueError,ValidationError):return False


def complete_suppliers(user,action='copy'):
    """Full entity pages aggregate every contract: require every declared source.

    Unknown/missing source identities cannot prove complete entity visibility.
    Existing supplier-specific restrictions remain an additional boundary.
    """
    from backend.suppliers.services import supplier_scope
    policy=access.Policy(user)
    scope=supplier_scope(user)
    qs=Supplier.objects.all()
    if scope is not None:qs=qs.filter(pk__in=scope)
    if policy.admin:return qs
    allowed=ledger_ids(user,action)
    visible={(access.canonical_path(o.original_path),o.asset.sha256) for o in policy.occurrences(action)}
    contracts=defaultdict(set)
    for sid,cid in SupplierContract.objects.values_list('supplier_id','pk'):contracts[sid].add(cid)
    history=defaultdict(list)
    for row in HistoricalContract.objects.exclude(supplier__isnull=True):history[row.supplier_id].append(row)
    # Entity detail also includes quote-source metadata, including unbound sources.
    quotation_sources=defaultdict(list)
    for link in SupplierQuoteSource.objects.all():quotation_sources[link.supplier_id].append(link.excel_source_id)
    ids=[]
    for supplier in qs:
        if contracts[supplier.pk]-allowed:continue
        if not all(price_source_visible(key,visible) for key in quotation_sources[supplier.pk]):continue
        records=history[supplier.pk]
        if not contracts[supplier.pk] and not records:continue
        if all(row.sources and all((access.canonical_path(s.get('path','')),s.get('sha256')) in visible for s in row.sources) for row in records):
            ids.append(supplier.pk)
    return qs.filter(pk__in=ids)


def require_ledger(user,pk):
    import uuid
    try:pk=uuid.UUID(str(pk))
    except (ValueError,TypeError):pk=None
    if pk not in ledger_ids(user):
        access.audit(user,'business_denied',contract_id=str(pk))
        raise PermissionDenied('合同及关联资料未完整授权')


def require_supplier(user,pk):
    if not complete_suppliers(user).filter(pk=pk).exists():
        access.audit(user,'business_denied',supplier_id=str(pk))
        raise PermissionDenied('供应商完整档案及关联资料未获授权')
