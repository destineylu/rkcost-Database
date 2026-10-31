"""Readable name of the record an audit event refers to (best effort; blank when it cannot be resolved)."""
from backend.core import models as core
from backend.quotation.models import QuoteDraft
from backend.suppliers import models as suppliers

LOOKUPS = {
    'QuoteDraft': (QuoteDraft, lambda o: o.name),
    'ContractVersion': (core.ContractVersion, lambda o: f'{o.name} · 版本{o.version}'),
    'ContractPriceSubmission': (core.ContractPriceSubmission, lambda o: f'{o.contract.name} · 价格批次'),
    'RuleVersion': (core.RuleVersion, lambda o: f'计价规则版本{o.version}'),
    'WorkOrder': (core.WorkOrder, lambda o: f'工单 {o.key}'),
    'SettlementDraft': (core.SettlementDraft, lambda o: f'结算 {o.work_order.key} · 版本{o.revision}'),
    'BusinessMasterCandidate': (suppliers.BusinessMasterCandidate, lambda o: o.title),
    'Supplier': (suppliers.Supplier, lambda o: o.name),
    'SupplierContract': (suppliers.SupplierContract, lambda o: o.contract_number),
}


def object_name(event):
    spec = LOOKUPS.get(event.entity_type)
    if event.entity_type == 'User':
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.filter(pk=event.entity_id).first()
        return user.username if user else ''
    if not spec:
        return ''
    try:
        obj = spec[0].objects.filter(pk=event.entity_id).first()
        return spec[1](obj) if obj else ''
    except Exception:
        return ''
