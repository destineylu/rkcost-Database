"""Publish independently reviewed PDF prices into the existing PricePublication Registry.

This is a SEPARATE PDF-specific workflow. No legacy Excel price checks are relaxed.
All SourceAsset, Evidence, ContractVersion, SourceGrant, ReviewDecision and
PricePublication constraints apply. Human business context and publisher act
are mandatory; transactions fail closed. Never auto-publish machine OCR rows.
"""
from __future__ import annotations
import sqlite3
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.contrib.auth import get_user_model

from backend.core.models import (CaseCluster,ContractVersion,DocumentLinkRevision,
    PriceLine,PriceRevision,PricePublication,ReviewDecision,ScopeZone,Evidence,
    SourceGrant,AuditEvent,UNIT_IDS,STAGES,publication_blockers)
from backend.core.validation import canonical_digest
from backend.core.publication_policy import evidence_use_blockers,fresh_actor
from backend.catalog.linking import current_link
from .pdf_review_evidence_bridge import eligibility,VERSION as REVIEWED_VERSION

SCHEMA='PDF-HUMAN-TWO-REVIEW-RELEASE-v1'
BUSINESS_KEYS={'contract_id','scope_text','unit_id','tax_basis','supply_mode',
    'measurement_basis','business_date','business_date_kind','currency'}
ALLOWED_INPUTS=BUSINESS_KEYS|{'approved_use_scope','reason','idempotency_key'}
DATE_KINDS={'quotation','contract','actual_work','audit','payment'}
UNIT_ALIASES={
    'm2':{'m2','m²','㎡','平方米','平米'},
    'm3':{'m3','m³','立方米'},
    'm':{'m','米'},
    'mm':{'mm','毫米'},
    'cm':{'cm','厘米'},
    'item':{'item','项','个'},
    'piece':{'piece','片'},
    'set':{'set','套'},
    'equipment':{'equipment','台'},
    'door':{'door','樘'},
    'job':{'job','项工程'},
    'L':{'L','升'},
    'workday':{'workday','工日'},
    'hour':{'hour','小时'},
    'day':{'day','天'},
    'month':{'month','月'},
    'year':{'year','年'},
    'system':{'system','系统'},
}
ALLOWED_SUPPLY={'owner_supplied','contractor_supplied','mixed'}
CATALOG=Path(__file__).resolve().parents[2]/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'

def require_authorized_person(user,permission):
    actor=fresh_actor(user)
    if actor is None or actor.username.startswith('system-') or not actor.has_perm(permission):
        raise ValueError('An active named business user with '+permission+' permission is required')
    return actor

def money(text,required=True):
    if text is None and not required:return None
    if not isinstance(text,str) or not text.strip() or ',' in text or '￥' in text:
        raise ValueError('A literal canonical decimal is required')
    try:value=Decimal(text)
    except InvalidOperation:raise ValueError('Unparseable decimal')
    if not value.is_finite() or abs(value)>=Decimal('1e18') or value.as_tuple().exponent < -10:
        raise ValueError('Price exceeds supported 28,10 decimal capacity')
    return value

def gather_requirements(kind,record_id,actor,contract_id=None):
    """Read-only. No automatic human decisions; display blockers for operator."""
    user=fresh_actor(actor)
    proof=eligibility(kind,record_id)
    blockers=list(proof.get('blockers',[]))
    if user is None or user.username.startswith('system-') or not user.has_perm('core.publish_price'):
        blockers.append('HUMAN_PUBLISH_PERMISSION_REQUIRED')
    contract=None
    if contract_id:
        try:contract=ContractVersion.objects.select_related('cluster','primary_evidence').filter(pk=uuid.UUID(str(contract_id))).first()
        except (ValueError,TypeError):pass
    if contract is None:blockers.append('EXACT_CONTRACT_VERSION_REQUIRED')
    else:
        if contract.authority_state!='confirmed' or not contract.applicability_confirmed:
            blockers.append('CONTRACT_AUTHORITY_AND_APPLICABILITY_PENDING')
        if ContractVersion.objects.filter(cluster=contract.cluster,version__gt=contract.version).exists():
            blockers.append('CONTRACT_VERSION_SUPERSEDED')
        if not contract.primary_evidence_id:
            blockers.append('CONTRACT_AUTHORITY_SOURCE_REQUIRED')
        if proof.get('source_occurrence_id'):
            link=current_link(proof['source_occurrence_id'])
            if link is None or link.state!='confirmed' or link.contract_id!=contract.id:
                blockers.append('EXACT_PDF_TO_CONTRACT_CONFIRMED_LINK_REQUIRED')
        if contract.primary_evidence_id and user:
            blockers.extend('CONTRACT_PROOF:'+r for r in evidence_use_blockers(
                contract.primary_evidence_id,contract.id,user,prefix='contract'))
    if proof.get('source_occurrence_id') and user and not SourceGrant.objects.filter(
            occurrence_id=proof['source_occurrence_id'],user=user,can_review=True,revoked_at__isnull=True).exists():
        blockers.append('HUMAN_PUBLISHER_SOURCE_GRANT_REQUIRED')
    if proof.get('first_reviewer_id') and user and user.pk==proof['first_reviewer_id']:
        blockers.append('PUBLISHER_MUST_DIFFER_FROM_FIRST_REVIEWER')
    if proof.get('second_reviewer_id') and user and user.pk==proof['second_reviewer_id']:
        blockers.append('PUBLISHER_MUST_DIFFER_FROM_SECOND_REVIEWER')
    reviewed=None
    if proof.get('source_occurrence_id'):
        kind_key='reviewed-pdf-row-'+__import__('hashlib').sha256((kind+':'+record_id).encode()).hexdigest()[:42]
        reviewed=Evidence.objects.filter(occurrence_id=proof['source_occurrence_id'],
                                          key=kind_key,extraction_version=REVIEWED_VERSION).first()
    if reviewed is None:blockers.append('TWO_HUMAN_SIGNED_REVIEWED_ROW_EVIDENCE_REQUIRED')
    else:
        from .pdf_price_business_signoffs import load
        if set(load(kind,record_id))!={'first','second'}:
            blockers.append('FULL_BUSINESS_FIELDS_INDEPENDENT_DOUBLE_SIGNOFF_REQUIRED')
    if reviewed is not None and user and contract:
        blockers.extend('REVIEWED_PROOF:'+r for r in evidence_use_blockers(
            reviewed.id,contract.id,user,prefix='reviewed'))
    return {'ready':not blockers,'blockers':list(dict.fromkeys(blockers)),
            'source_record':proof,'contract':contract,'reviewed_evidence':reviewed}

def validate_business_fields(fields,reviewed,contract):
    if not isinstance(fields,dict) or set(fields)!=BUSINESS_KEYS:
        raise ValueError('Every normalized business field must be explicitly reviewed')
    requested=uuid.UUID(str(fields['contract_id']))
    if requested!=contract.pk:raise ValueError('Chosen contract version changed')
    if fields['unit_id'] not in dict(UNIT_IDS):raise ValueError('Unit must be chosen in registry canonical units')
    if fields['currency']!='CNY':raise ValueError('Only explicitly confirmed CNY prices may be published')
    if fields['business_date_kind'] not in DATE_KINDS:raise ValueError('Business date meaning must be selected')
    if fields['tax_basis'] not in ('included','excluded'):raise ValueError('Tax basis must be explicit')
    if fields['supply_mode'] not in ALLOWED_SUPPLY:raise ValueError('Supply basis must be explicit')
    if not isinstance(fields['measurement_basis'],str) or not 6<=len(fields['measurement_basis'].strip())<=100:
        raise ValueError('Measurement basis requires specific text')
    if not isinstance(fields['scope_text'],str) or not 8<=len(fields['scope_text'].strip())<=2000:
        raise ValueError('Reviewed contract scope text required')

    try:work_date=date.fromisoformat(fields['business_date'])
    except (TypeError,ValueError):raise ValueError('Business date must be YYYY-MM-DD')
    if contract.validity_from is None or contract.validity_to is None or not contract.validity_from<=work_date<=contract.validity_to:
        raise ValueError('Work date outside confirmed contract applicability range')
    raw_unit=str(reviewed.raw_observation['fields']['unit']).strip()
    if raw_unit not in UNIT_ALIASES.get(fields['unit_id'],{fields['unit_id']}):
        # No inferred quantity conversion; this is spelling-only, one-to-one.
        raise ValueError('Source unit cannot be safely normalized to this canonical unit')
    # Only the exact signed prices may reach PriceRevision; no auto repair in this path.
    source=reviewed.raw_observation['fields']
    if not source['item_name'] or not source['unit'] or not source['unit_price']:
        raise ValueError('Incomplete reviewed source line')
    qty=money(source['quantity'],required=False)
    rate=money(source['unit_price'])
    amount=money(source['amount'],required=False)
    if rate<=0 or qty is not None and qty<=0 or amount is not None and amount<0:
        raise ValueError('Negative/zero rate or invalid quantity not publishable')
    if qty is not None and amount is not None and abs(qty*rate-amount)>Decimal('0.025'):
        raise ValueError('Signed PDF arithmetic does not reconcile')
    return qty,rate,amount,work_date

def validate_business_form(fields,reviewed,contract):
    if not isinstance(fields,dict) or set(fields)!=ALLOWED_INPUTS:
        raise ValueError('All explicit publication fields are required')
    amounts=validate_business_fields({k:fields[k] for k in BUSINESS_KEYS},reviewed,contract)
    if not isinstance(fields['approved_use_scope'],str) or not 12<=len(fields['approved_use_scope'].strip())<=2000:
        raise ValueError('Publisher must specify exact use limitations')
    if not isinstance(fields['reason'],str) or not 16<=len(fields['reason'].strip())<=2000:
        raise ValueError('Explicit publication decision reason required')
    try:request_key=uuid.UUID(str(fields['idempotency_key']))
    except (TypeError,ValueError):raise ValueError('Valid form idempotency key required')
    return (*amounts,request_key)

def publish(kind,record_id,actor,fields):
    """One source row per atomic transaction. No helper creates human signoffs."""
    if settings.WORKBENCH_MODE!='registry':raise ValueError('Registry-only')
    user=require_authorized_person(actor,'core.publish_price')
    contract_id=fields.get('contract_id') if isinstance(fields,dict) else None
    # These source checks run before any mutation to the official price registry.
    status=gather_requirements(kind,record_id,user,contract_id)
    if not status['ready']:raise ValueError('PDF_PRICE_PUBLICATION_BLOCKED:'+','.join(status['blockers']))
    reviewed=status['reviewed_evidence'];contract=status['contract'];proof=status['source_record']
    qty,rate,amount,work_date,request_key=validate_business_form(fields,reviewed,contract)
    from .pdf_price_business_signoffs import verify_business_signoffs
    confirmed_business=verify_business_signoffs(kind,record_id,fields,proof,reviewed,contract)
    field_review_sha=canonical_digest({k:fields[k] for k in sorted(BUSINESS_KEYS)})
    # Names, decimals and original source are frozen by human reviewer signatures.
    source=reviewed.raw_observation['fields']
    source_kind='PDF:'+kind+':'+record_id
    if len(source_kind)>200:raise ValueError('PDF logical record key exceeds schema')
    snapshot={'schema':SCHEMA,'machine_kind':kind,'machine_record_id':record_id,
        'controlled_pdf_sha256':proof['source_sha'],'reviewed_evidence_id':str(reviewed.id),
        'reviewed_evidence_digest':canonical_digest(reviewed.raw_observation),
        'contract_id':str(contract.id),'contract_snapshot_sha':canonical_digest(contract.snapshot),
        'first_reviewer_id':proof['first_reviewer_id'],'second_reviewer_id':proof['second_reviewer_id'],
        'first_signed_utc':proof['first_signed_utc'],'second_signed_utc':proof['second_signed_utc'],
        'publisher_id':user.id,'business_decision':fields,
        'full_business_field_review_sha':field_review_sha,
        'business_first_signoff_utc':confirmed_business['first']['signed_utc'],
        'business_second_signoff_utc':confirmed_business['second']['signed_utc'],
        'purpose':'historical_unit_reference','settlement_approved':False}
    digest=canonical_digest(snapshot)
    event_key=uuid.uuid5(uuid.NAMESPACE_URL,'PDF-PricePublication:'+str(user.pk)+':'+str(request_key))
    with transaction.atomic():
        # Acquire and recheck current contract and PDF association before any write.
        CaseCluster.objects.select_for_update().get(pk=contract.cluster_id)
        contract=ContractVersion.objects.select_for_update().get(pk=contract.pk)
        reviewed=Evidence.objects.select_for_update().get(pk=reviewed.pk)
        rechecked=gather_requirements(kind,record_id,user,str(contract.pk))
        if not rechecked['ready'] or canonical_digest(reviewed.raw_observation)!=snapshot['reviewed_evidence_digest']:
            raise ValueError('Business authority/review evidence changed before commit')
        old=AuditEvent.objects.filter(idempotency_key=event_key).first()
        if old:
            if old.actor_id!=user.pk or old.payload.get('snapshot_sha')!=digest:
                raise ValueError('Idempotency key already used for a different publication')
            found=PricePublication.objects.filter(pk=old.entity_id).first()
            if not found or found.price.snapshot_sha256!=digest:
                raise ValueError('Previously published price does not match frozen snapshot')
            return {'publication_id':str(found.pk),'price_revision_id':str(found.price_id),'already_published':True}
        if PricePublication.objects.filter(price__input_key=source_kind).exists():
            raise ValueError('Logical PDF row already published; no duplicate publication')
        if PriceRevision.objects.filter(input_key=source_kind).exists():
            raise ValueError('Unpublished PDF revision exists; manual resolution required')
        zone_scope={'description':fields['scope_text'].strip()}
        zone_key=canonical_digest(zone_scope)
        zone,_=ScopeZone.objects.get_or_create(contract=contract,key=zone_key,
            defaults={'scope':zone_scope,'evidence':reviewed})
        if zone.scope!=zone_scope:raise ValueError('Scope key collision')
        line,_=PriceLine.objects.get_or_create(contract=contract,source_line_key=source_kind,
            defaults={'zone':zone,'line_kind':'detail'})
        if line.zone_id!=zone.id:raise ValueError('Existing PDF line scope differs')
        evidence=str(reviewed.id)
        f_evidence={'price':evidence,'unit':evidence,'scope':evidence,'stage':evidence,
            'authority':str(contract.primary_evidence_id)}
        f_states={k:'confirmed' for k in f_evidence}
        price=PriceRevision.objects.create(
            line=line,revision=1,input_key=source_kind,primary_evidence=reviewed,
            snapshot_sha256=digest,source_snapshot=snapshot,
            code_raw=None,name_raw=source['item_name'],
            specification_raw=None,name_candidate=source['item_name'],specification_candidate=None,
            text_kind='reviewed_transcription',stage=proof['price_category'],profession='unclassified',
            unit_raw=source['unit'],unit_id=fields['unit_id'],
            quantity_basis_kind='contract_attachment_not_completed_work',
            quantity_raw=source['quantity'],quantity_value=qty,
            unit_price_raw=source['unit_price'],unit_price_value=rate,
            amount_raw=source['amount'],amount_value=amount,currency=fields['currency'],
            tax_basis=fields['tax_basis'],supply_mode=fields['supply_mode'],
            measurement_basis=fields['measurement_basis'],pricing_mode=contract.pricing_mode,
            business_date=work_date,business_date_kind=fields['business_date_kind'],
            scope=zone_scope,field_evidence=f_evidence,field_states=f_states,
            blocking_issues=[])
        label={'schema':SCHEMA,'record':source_kind,'contract_id':str(contract.id),
            'record_fields':source,'stage':proof['price_category'],
            'reviewed_evidence_id':str(reviewed.id),
            'business_fields':{k:fields[k] for k in sorted(BUSINESS_KEYS)},
            'business_field_double_signoff_sha':field_review_sha}
        decision_hash=canonical_digest(label)
        users=get_user_model().objects.in_bulk([proof['first_reviewer_id'],proof['second_reviewer_id']])
        decisions=[]
        for position,reviewer_id in enumerate((proof['first_reviewer_id'],proof['second_reviewer_id']),1):
            reviewer=users[reviewer_id]
            decision=ReviewDecision.objects.create(price=price,reviewer=reviewer,round=1,
               slot='review_'+str(position),outcome='accept',label=label,label_sha256=decision_hash,
               reason='Signed, original-PDF-verified independent source-row decision linked in reviewed evidence',
               evidence=reviewed)
            decisions.append(decision)
        blockers=publication_blockers(price,user)
        if blockers:raise ValueError('PDF_PRICE_PUBLICATION_BLOCKED:'+','.join(blockers))
        public=PricePublication.objects.create(price=price,review_1=decisions[0],review_2=decisions[1],
            approver=user,approved_scope={'description':fields['approved_use_scope']},
            authority_evidence=contract.primary_evidence,approved_snapshot_sha256=digest)
        AuditEvent.objects.create(actor=user,operation='pdf.historical_price.publish',
            entity_type='PricePublication',entity_id=public.pk,idempotency_key=event_key,
            payload={'snapshot_sha':digest,'price_id':str(price.id),'pdf_sha256':proof['source_sha'],
              'human_confirmed':True,'settlement_approved':False,
              'first_reviewer_id':proof['first_reviewer_id'],'second_reviewer_id':proof['second_reviewer_id']})
    return {'publication_id':str(public.pk),'price_revision_id':str(price.pk),'already_published':False}
