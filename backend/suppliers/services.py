"""Verified-contract-only supplier dashboard aggregation.

A contract is counted exactly once; verified supplemental agreements modify its
amount, not its contract count. Draft/void contracts and adjustments never
increase metrics. No fulfillment, acceptance, or evaluation data is modelled.
"""
from decimal import Decimal
from collections import defaultdict
from .models import SupplierContract,ContractAdjustment,Supplier

ZERO=Decimal('0.00')
def effective_contracts(filters=None):
    params=filters or {}
    rows=SupplierContract.objects.select_related('supplier','project').filter(record_state='verified')
    if params.get('_supplier_scope') is not None:rows=rows.filter(supplier_id__in=params['_supplier_scope'])
    if params.get('supplier'):rows=rows.filter(supplier_id=params['supplier'])
    if params.get('year'):rows=rows.filter(signed_date__year=params['year'])
    if params.get('category'):rows=rows.filter(business_category=params['category'])
    if params.get('region'):rows=rows.filter(project__region=params['region'])
    if params.get('project_type'):rows=rows.filter(project__project_type=params['project_type'])
    rows=list(rows.order_by('signed_date','contract_number'))
    valid_ids=[x.id for x in rows]
    changes=defaultdict(list)
    for item in ContractAdjustment.objects.filter(contract_id__in=valid_ids,record_state='verified'):
        changes[item.contract_id].append(item)
    outputs=[]
    for contract in rows:
        delta=sum((a.amount_delta for a in changes[contract.pk]),ZERO)
        outputs.append({'contract':contract,'adjustments':changes[contract.pk],
                       'base_amount':contract.base_amount,'delta':delta,
                       'effective_amount':contract.base_amount+delta})
    return outputs

def dashboard_stats(rows,period='year'):
    total=sum((r['effective_amount'] for r in rows),ZERO)
    trend=defaultdict(lambda:ZERO)
    for r in rows:
        signed=r['contract'].signed_date
        label=(str(signed.year)+' Q'+str((signed.month-1)//3+1)) if period=='quarter' else str(signed.year)
        trend[label]+=r['effective_amount']
    ordered=sorted(trend.items())
    highest=max((abs(value) for _,value in ordered),default=ZERO)
    return {'contract_count':len(rows),'total_amount':total,
            'executing':sum(r['contract'].lifecycle=='executing' for r in rows),
            'completed':sum(r['contract'].lifecycle=='completed' for r in rows),
            'not_started':sum(r['contract'].lifecycle=='not_started' for r in rows),
            'project_count':len({r['contract'].project_id for r in rows}),
            'trend':[{'year':year,'amount':value,
                    'width':float(abs(value)/highest*100) if highest else 0}
                for year,value in ordered]}

def suppliers_summary(filters=None):
    rows=effective_contracts(filters)
    group=defaultdict(list)
    for row in rows:group[row['contract'].supplier_id].append(row)
    return {key:dashboard_stats(value) for key,value in group.items()}


def supplier_scope(actor):
    if actor.is_superuser:return None
    ids=list(actor.supplier_scopes.values_list('supplier_id',flat=True))
    return ids if ids else None


def scoped_suppliers(actor):
    qs=Supplier.objects.all();scope=supplier_scope(actor)
    return qs if scope is None else qs.filter(pk__in=scope)
