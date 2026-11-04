"""Read-only, permission-scoped historical lookup of FORMALLY published PDF prices.

Never reads machine candidates directly. Unlike legacy Excel human-review history,
this query needs a PricePublication plus current contract authority and evidence
grants. Any stale or inconsistent published observation disappears from results
rather than falling back to OCR.
"""
from __future__ import annotations
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import Q
from backend.core.models import PricePublication,SourceGrant,can_view_evidence
from backend.core.validation import canonical_digest
from backend.catalog.linking import current_link
from backend.core.publication_policy import fresh_actor
from .pdf_formal_publication import SCHEMA

def confirmed_pdf_prices(actor,query='',limit=100,revision_ids=None,offset=0):
    if not isinstance(limit,int) or not 1<=limit<=1000 or not isinstance(offset,int) or offset<0:
        raise ValueError('Invalid PDF publication query bounds')
    if getattr(settings,'WORKBENCH_MODE',None)!='registry':
        return {'eligible_count':0,'result_count':0,'records':[],'source':'pdf_registry_publications_only'}
    user=fresh_actor(actor)
    if user is None or user.username.startswith('system-'):
        return {'eligible_count':0,'result_count':0,'records':[],'source':'pdf_registry_publications_only'}
    terms=list(dict.fromkeys((query or '').split()))
    if len(query or '')>200 or len(terms)>8:
        raise ValueError('Search must contain <=200 characters and at most 8 terms')
    allowed=set(SourceGrant.objects.filter(user=user,can_review=True,revoked_at__isnull=True,
                                           occurrence__registry_namespace='pdf-price-corpus-source-v1').values_list('occurrence_id',flat=True))
    if not allowed:
        return {'eligible_count':0,'result_count':0,'records':[],'source':'pdf_registry_publications_only'}
    q=PricePublication.objects.filter(price__source_snapshot__schema=SCHEMA,
        price__primary_evidence__occurrence_id__in=allowed).select_related(
        'price__primary_evidence__occurrence__asset',
        'price__line__contract__primary_evidence__occurrence',
        'review_1__reviewer','review_2__reviewer','approver')
    if revision_ids is not None:
        q=q.filter(price_id__in=list(revision_ids))
    items=[];eligible=0;matched=0
    for publication in q.iterator(chunk_size=100):
        price=publication.price
        contract=price.line.contract
        if contract.authority_state!='confirmed' or not contract.applicability_confirmed:continue
        if not contract.primary_evidence or not can_view_evidence(user,contract.primary_evidence):continue
        if ContractVersion_is_superseded(contract):continue
        link=current_link(price.primary_evidence.occurrence_id)
        if not link or link.state!='confirmed' or link.contract_id!=contract.pk:continue
        if price.snapshot_sha256!=canonical_digest(price.source_snapshot) or price.snapshot_sha256!=publication.approved_snapshot_sha256:continue
        if publication.review_2_id is None:continue  # PDF prices keep two independent reviews.
        if not (publication.review_1.outcome=='accept' and publication.review_2.outcome=='accept'
            and publication.review_1.reviewer_id!=publication.review_2.reviewer_id
            and publication.approver_id not in (publication.review_1.reviewer_id,publication.review_2.reviewer_id)):
            continue
        if not (publication.review_1.reviewer.is_active and publication.review_2.reviewer.is_active):continue
        try:publication.full_clean(validate_unique=False)
        except (ValidationError,ValueError,TypeError,KeyError,AttributeError):continue
        if not price.input_key.startswith('PDF:'):continue
        eligible+=1
        haystack=' '.join([str(price.name_raw or ''),str(price.specification_raw or ''),
            str(contract.name or ''),str(price.scope.get('description',''))])
        if terms and not all(t.casefold() in haystack.casefold() for t in terms):continue
        matched+=1
        if matched<=offset or len(items)>=limit:continue
        items.append({'publication_id':str(publication.pk),'price_revision_id':str(price.pk),
            'name':price.name_raw,'source_unit':price.unit_raw,'normalized_unit':price.unit_id,
            'unit_price':str(price.unit_price_value),'quantity':str(price.quantity_value) if price.quantity_value is not None else None,
            'amount':str(price.amount_value) if price.amount_value is not None else None,
            'stage':price.stage,'currency':price.currency,
            'tax_basis':price.tax_basis,'supply_mode':price.supply_mode,
            'measurement_basis':price.measurement_basis,
            'business_date':price.business_date,'contract_name':contract.name,
            'contract_version_id':str(contract.pk),'scope_text':price.scope.get('description',''),
            'approved_use_scope':publication.approved_scope.get('description',''),
            'source_sha256':price.primary_evidence.occurrence.asset.sha256,
            'source_page':price.primary_evidence.locator.get('page'),
            'original_registry_evidence_id':str(price.primary_evidence.pk),
            'first_reviewer':publication.review_1.reviewer.username,
            'second_reviewer':publication.review_2.reviewer.username,
            'publisher':publication.approver.username})
    return {'eligible_count':eligible,'result_count':len(items),'matched_count':matched,'records':items,
            'source':'pdf_registry_publications_only'}

def ContractVersion_is_superseded(contract):
    from backend.core.models import ContractVersion
    return ContractVersion.objects.filter(cluster_id=contract.cluster_id,version__gt=contract.version).exists()
