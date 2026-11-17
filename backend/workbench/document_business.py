"""Source-scoped adapters for existing supplier/contracts and business workflows."""
from pathlib import Path
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import render
from backend.core.models import ContractVersion,DocumentLinkRevision,PricePublication,SourceOccurrence,NativeExcelSource
from backend.suppliers.models import SupplierContract,SupplierQuoteSource
from . import document_access as access
from .document_display import filename

def contract_sources(contract):
    ids=set()
    if contract.primary_evidence_id:
        ids.add(contract.primary_evidence.occurrence_id)
    ids.update(DocumentLinkRevision.objects.filter(contract=contract,next_revision__isnull=True,state='confirmed').values_list('occurrence_id',flat=True))
    ids.update(PricePublication.objects.filter(price__line__contract=contract).values_list('price__primary_evidence__occurrence_id',flat=True))
    from backend.core.models import RuleVersion, WorkOrder, Evidence, ContractPriceSubmission
    evidence_ids=set(RuleVersion.objects.filter(contract=contract).values_list('evidence_id',flat=True))
    for snapshot in WorkOrder.objects.filter(agreement=contract).values_list('source_snapshot',flat=True):
        for line in snapshot.get('lines',[])+snapshot.get('supplementary',[]):
            if line.get('measurement_evidence_id'):
                evidence_ids.add(line['measurement_evidence_id'])
    ids.update(Evidence.objects.filter(pk__in=evidence_ids).values_list('occurrence_id',flat=True))
    sources=list(SourceOccurrence.objects.select_related('asset','cluster').filter(pk__in=ids))
    for native in NativeExcelSource.objects.filter(pk__in=ContractPriceSubmission.objects.filter(contract=contract).values('source_id')):
        occurrence=access.occurrence_for(Path(native.original_root)/native.relative_path,native.source_sha256)
        if not occurrence:
            return []
        if occurrence.pk not in ids:
            sources.append(occurrence)
            ids.add(occurrence.pk)
    if contract.supplier_contract_id:
        links=SupplierQuoteSource.objects.filter(contract_id=contract.supplier_contract_id)
        for link in links:
            if link.excel_source_id.startswith('NATIVE:'):
                source=NativeExcelSource.objects.filter(pk=link.excel_source_id[7:]).first()
                occurrence=access.occurrence_for(Path(source.original_root)/source.relative_path,source.source_sha256) if source else None
                # A linked file without a stable authorization identity cannot
                # make a whole contract available to a scoped identity.
                if occurrence is None:
                    return []
                if occurrence.pk not in ids:
                    sources.append(occurrence)
                    ids.add(occurrence.pk)
    return sources

def allowed_contracts(user,action='copy'):
    qs=ContractVersion.objects.select_related('primary_evidence__occurrence__asset','supplier_contract__supplier','supplier_contract__project','cluster')
    policy=access.Policy(user)
    if policy.admin:
        return qs
    ids=[]
    for contract in qs:
        sources=contract_sources(contract)
        if sources and all(policy.allows(action,o) and (action not in ('ai','export') or policy.allows('copy',o)) for o in sources):
            ids.append(contract.pk)
    # Retain the existing supplier restriction as an additional boundary.
    from backend.suppliers.services import supplier_scope
    scope=supplier_scope(user)
    qs=qs.filter(pk__in=ids)
    return qs.filter(supplier_contract__supplier_id__in=scope) if scope is not None else qs

def require_contract(user,contract_id,action='copy'):
    contract=allowed_contracts(user,action).filter(pk=contract_id).first()
    if not contract:
        raise PermissionDenied('合同或其引用资料未完整授权')
    return contract

@login_required
def supplier_read(request,supplier_id=None,contract_id=None):
    if not request.user.has_perm('suppliers.view_supplier'):
        raise PermissionDenied('需要既有供应商查询权限')
    contracts=allowed_contracts(request.user).exclude(supplier_contract__isnull=True)
    if supplier_id:
        contracts=contracts.filter(supplier_contract__supplier_id=supplier_id)
    if contract_id:
        contracts=contracts.filter(supplier_contract_id=contract_id)
    ledgers=SupplierContract.objects.filter(pk__in=contracts.values('supplier_contract_id')).select_related('supplier','project')
    if (supplier_id or contract_id) and not ledgers.exists():
        raise PermissionDenied('没有该合同或供应商的完整资料权限')
    query=request.GET.get('q','')[:150]
    if query:
        ledgers=ledgers.filter(Q(title__icontains=query)|Q(contract_number__icontains=query)|Q(supplier__name__icontains=query))
    from backend.suppliers.services import effective_contracts,dashboard_stats
    ids=set(ledgers.values_list('pk',flat=True))
    rows=[r for r in effective_contracts() if r['contract'].pk in ids]
    version_by_ledger={c.supplier_contract_id:c for c in contracts.order_by('version')}
    entries=[]
    for row in rows:
        ledger=row['contract']
        row['version']=version_by_ledger.get(ledger.pk)
        row['files']=contract_sources(row['version']) if contract_id else []
        for source in row['files']:
            source.display_name=filename(source.original_path)
        entries.append(row)
    return render(request,'workbench/documents/suppliers.html',{'rows':entries,'metrics':dashboard_stats(rows),'q':query,'nav':'supplier_dashboard'})

def scoped_tool(user,name,args):
    """Safe subset of supplier/contract AI tools, based on fully authorized evidence."""
    contracts=allowed_contracts(user,'ai').exclude(supplier_contract__isnull=True)
    query=str(args.get('q') or args.get('name') or '')[:150]
    if query:
        contracts=contracts.filter(Q(name__icontains=query)|Q(supplier_contract__supplier__name__icontains=query)|Q(business_number__icontains=query))
    entries=[]
    seen=set()
    for version in contracts.order_by('-version'):
        ledger=version.supplier_contract
        if ledger.pk in seen:
            continue
        seen.add(ledger.pk)
        entries.append({'contract':ledger.title,'number':ledger.contract_number,'supplier':ledger.supplier.name,
            'project':ledger.project.name,'amount':str(ledger.base_amount),'state':ledger.record_state,
            'source_ids':[str(o.pk) for o in contract_sources(version)]})
        if len(entries)>=30:
            break
    return {'contracts':entries,'scope':'仅完整授权的合同原件与关联资料','business_approved':False}
