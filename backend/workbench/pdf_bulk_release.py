"""Atomic publisher-controlled release of rows that were ALREADY independently
reviewed and independently business-signed. No signatures/contract approvals
are created by this bulk workflow.
"""
import uuid
from django.db import transaction
from django.core.exceptions import PermissionDenied
from backend.core.models import MachinePriceReleaseBatch,MachinePriceIntake,PricePublication,ContractVersion,SourceGrant
from backend.core.validation import canonical_digest
from backend.catalog.linking import current_link
from backend.catalog.authority import readable
from .pdf_formal_publication import publish,require_authorized_person
from .pdf_price_business_signoffs import load

MAX_ROWS=30

def frozen_members(batch):
    if canonical_digest(batch.membership)!=batch.membership_sha256 or len(batch.membership)!=batch.item_count:
        raise ValueError('Release batch manifest is no longer valid')
    all_ids=[uuid.UUID(r['intake_id']) for r in batch.membership]
    rows=MachinePriceIntake.objects.in_bulk(all_ids)
    if len(rows)!=len(all_ids):
        raise ValueError('Frozen batch row disappeared')
    for record in batch.membership:
        row=rows[uuid.UUID(record['intake_id'])]
        if (row.group_key!=batch.group_key or row.source_kind!=record['kind']
            or row.source_record_id!=record['record_id']
            or row.source_sha256!=record['source_sha256']
            or row.evidence_snapshot_sha256!=record['evidence_snapshot_sha256']
            or row.preliminary_preflight!=record['preflight']
            or row.publication_status!='UNAPPROVED_MACHINE_INTAKE'):
            raise ValueError('Frozen batch member no longer equals registered machine evidence')
    return rows

def allowed_price_rows(batch,user):
    from .machine_catalog_views import scoped_sources
    # Caller must already enforce scoped_sources(request) for view. Service must
    # also use fresh Registry source grants before committing.
    rows=frozen_members(batch)
    return rows

def release(*,user,batch_id,selected_ids,contract_id,use_scope,reason,request_key):
    actor=require_authorized_person(user,'core.publish_price')
    if not (1<=len(selected_ids)<=MAX_ROWS) or len(set(selected_ids))!=len(selected_ids):
        raise ValueError('Select 1–30 distinct prices for a single formal publication transaction')
    if not isinstance(use_scope,str) or not 12<=len(use_scope.strip())<=2000:
        raise ValueError('Publisher must state the permitted historical-price use scope')
    if not isinstance(reason,str) or not 16<=len(reason.strip())<=2000:
        raise ValueError('Publisher must state a concrete approval reason')
    try:
        req_uuid=uuid.UUID(str(request_key))
        contract_uuid=uuid.UUID(str(contract_id))
        members=[uuid.UUID(str(item)) for item in selected_ids]
    except (ValueError,TypeError,AttributeError):
        raise ValueError('Malformed source, contract or idempotency key')
    batch=MachinePriceReleaseBatch.objects.filter(pk=batch_id).first()
    if batch is None:raise ValueError('Release batch not found')
    rows=frozen_members(batch)
    if any(key not in rows for key in members):
        raise PermissionDenied('Cannot publish a row outside frozen batch')
    contract=ContractVersion.objects.select_related('cluster').filter(pk=contract_uuid).first()
    if (contract is None or not readable(actor,contract)
        or contract.authority_state!='confirmed' or not contract.applicability_confirmed):
        raise ValueError('Exact confirmed and readable contract is required')
    if not batch.group_key.startswith('CODE:') or contract.business_number.upper().replace('_','-').replace(' ','-')!=batch.group_key[5:]:
        raise ValueError('Exact business number must match batch contract code')
    allowed=set(SourceGrant.objects.filter(user=actor,can_review=True,revoked_at__isnull=True,
                        occurrence_id__in=[rows[k].occurrence_id for k in members]).values_list('occurrence_id',flat=True))
    planned=[]
    for key in sorted(members,key=lambda x:str(x)):
        row=rows[key]
        if row.occurrence_id not in allowed:raise PermissionDenied('Publisher has no grant for this exact source PDF')
        if row.preliminary_preflight!='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT':
            raise ValueError('This row did not pass initial machine preflight')
        link=current_link(row.occurrence_id)
        if not link or link.state!='confirmed' or link.contract_id!=contract_uuid:
            raise ValueError('Exact source-to-contract confirmed association absent')
        signs=load(row.source_kind,row.source_record_id)
        if set(signs)!={'first','second'}:
            raise ValueError('Row missing two human signoffs for full normalized business fields')
        import json
        fields=json.loads(signs['first']['fields_json'])
        if fields['contract_id']!=str(contract.pk):raise ValueError('Business signed against another contract')
        existing=PricePublication.objects.filter(price__input_key='PDF:'+row.source_kind+':'+row.source_record_id).exists()
        if existing:raise ValueError('Price already formally published; skip it instead of duplicating')
        stable=uuid.uuid5(uuid.NAMESPACE_URL,str(req_uuid)+':'+str(batch.pk)+':'+str(key))
        planned.append((row.source_kind,row.source_record_id,{**fields,
            'approved_use_scope':use_scope.strip(),'reason':reason.strip(),'idempotency_key':str(stable)}))
    results=[]
    # All-or-nothing in the SAME official Registry DB, including per-row
    # formal revisions, independent review decisions, and publications.
    with transaction.atomic():
        for kind,record_id,fields in planned:
            results.append(publish(kind,record_id,actor,fields))
    return {'batch_id':str(batch.pk),'released_rows':len(results),
            'formal_publication_ids':[r['publication_id'] for r in results],
            'all_or_nothing':True}
