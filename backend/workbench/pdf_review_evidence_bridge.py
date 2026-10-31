"""Bridge two real independent PDF source-row signatures into reviewed Registry Evidence.

The output is a NEW, explicitly human-transcribed Evidence record, separate
from immutable machine proposals. It does not create a PriceRevision, recognize
a contract, or publish a historical price. It runs only for actual trusted
signatures, active authorized human reviewers, exact source-asset binding and
matching PDF-page contract attestations.
"""
from __future__ import annotations
import hashlib
import json
import sqlite3
import uuid
from pathlib import Path
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from backend.core.models import Evidence,SourceGrant,SourceOccurrence
from backend.ingestion.storage import LocalStorage,IngestionError
from .pdf_row_reviews import REVIEWS,CONTEXT,CATALOG,rows_digest_field,page_rows
from .pdf_page_attestation import manifest

VERSION='PDF-HUMAN-TWO-REVIEW-ROW-v1'
METHOD='human_reviewed_pdf_transcription'
OUTPUT_PATH=Path(__file__).resolve().parents[2]/'runtime/registry/machine-price-catalog/pdf-reviewed-evidence-receipts.sqlite3'

def read_sqlite(path):
    db=sqlite3.connect('file:'+path.resolve().as_posix()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    return db

def group_signatures(sha,page,*,reviews=REVIEWS):
    if not reviews.is_file():return {}
    db=read_sqlite(reviews)
    try:
        return {(r['kind'],r['record_id'],r['stage']):dict(r) for r in db.execute(
            'SELECT * FROM signatures WHERE source_sha=? AND page=?',(sha,int(page)))}
    finally:db.close()

def eligibility(kind,record_id,*,catalog=CATALOG,reviews=REVIEWS,context=CONTEXT):
    if kind not in ('draft','supplement'):raise ValueError('Unsupported machine-price row kind')
    if not all(p.is_file() for p in (catalog,reviews,context)):
        return {'eligible':False,'blockers':['MISSING_REQUIRED_SIGNED_RECORDS']}
    cat,signs,pages=(read_sqlite(p) for p in (catalog,reviews,context))
    try:
        table='observations' if kind=='draft' else 'supplemental_candidates'
        key='draft_id' if kind=='draft' else 'candidate_id'
        entry=cat.execute('SELECT * FROM '+table+' WHERE '+key+'=?',(record_id,)).fetchone()
        if not entry:return {'eligible':False,'blockers':['MISSING_MACHINE_SOURCE_RECORD']}
        sha=entry['source_sha256'];page=int(entry['page']);source_id=entry['source_id']
        pre=cat.execute('SELECT * FROM pdf_price_publication_preflight WHERE kind=? AND record_id=?',(kind,record_id)).fetchone()
        link=cat.execute('SELECT * FROM verified_source_registry_links WHERE source_sha256=?',(sha,)).fetchone()
        rows=page_rows(cat,sha,page)
        first=signs.execute('SELECT * FROM signatures WHERE kind=? AND record_id=? AND stage=?',(kind,record_id,'first')).fetchone()
        second=signs.execute('SELECT * FROM signatures WHERE kind=? AND record_id=? AND stage=?',(kind,record_id,'second')).fetchone()
        blockers=[]
        if pre is None or pre['preflight_status']!='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT':
            blockers.append('MACHINE_PREFLIGHT_NOT_READY')
        else:
            machine=dict(entry);machine.update({'kind':kind,'record_id':record_id})
            if rows_digest_field(machine)!=pre['machine_field_hash']:
                blockers.append('MACHINE_ROW_FINGERPRINT_CHANGED')
        if not link:blockers.append('PDF_CONTROLLED_SOURCE_NOT_REGISTERED')
        if not first:blockers.append('HUMAN_FIRST_REVIEW_MISSING')
        if not second:blockers.append('INDEPENDENT_SECOND_REVIEW_MISSING')
        attestations={}
        for signature in (first,second):
            if not signature:continue
            user_id=int(signature['reviewer_id'])
            ctx=pages.execute('SELECT * FROM page_context_attestations WHERE source_sha=? AND page=? AND reviewer_id=?',(sha,page,user_id)).fetchone()
            if ctx is None or ctx['source_rows_sha']!=manifest(rows):
                blockers.append('SIGNER_PAGE_CONTEXT_MISSING_OR_STALE')
            else:attestations[signature['stage']]=dict(ctx)
            if signature['source_sha']!=sha or signature['source_id']!=source_id or int(signature['page'])!=page:
                blockers.append('SIGNER_SOURCE_SCOPE_MISMATCH')
            if signature['record_sha']!=(pre['machine_field_hash'] if pre else None):
                blockers.append('SIGNER_ROW_FIELDS_MISMATCH')
            if link and signature['source_doc_evidence_id']!=link['whole_pdf_evidence_id']:
                blockers.append('SIGNER_WHOLE_PDF_EVIDENCE_MISMATCH')
            if ctx and (signature['contract_reference']!=ctx['contract_reference'] or signature['stage_price_category']!=ctx['price_stage']):
                blockers.append('SIGNER_CONTRACT_CONTEXT_MISMATCH')
            expected_first_context=(ctx['signature_sha'] if signature['stage']=='first' else
                                    first['first_attestation_sha'] if first else None)
            if ctx and signature['first_attestation_sha']!=expected_first_context:
                blockers.append('SIGNER_CONTEXT_FINGERPRINT_INVALID')
        if first and second:
            if int(first['reviewer_id'])==int(second['reviewer_id']):
                blockers.append('INDEPENDENT_REVIEWERS_MUST_DIFFER')
            if first['contract_reference']!=second['contract_reference'] or first['stage_price_category']!=second['stage_price_category']:
                blockers.append('CONTRACT_OR_PRICE_STAGE_DISAGREEMENT')
        users={}
        if first and second:
            users={u.pk:u for u in get_user_model().objects.filter(pk__in=[first['reviewer_id'],second['reviewer_id']],is_active=True)}
            for signature,perm in ((first,'core.review_v9_stage'),(second,'core.add_reviewdecision')):
                user=users.get(int(signature['reviewer_id']))
                if user is None or user.username.startswith('system-') or not user.has_perm(perm):
                    blockers.append('REVIEWER_ACTIVE_ROLE_MISSING')
                elif link and not SourceGrant.objects.filter(
                    user=user,occurrence_id=link['source_occurrence_id'],can_review=True,
                    revoked_at__isnull=True).exists():
                    blockers.append('REGISTRY_SOURCE_GRANT_REQUIRED')
        blockers=list(dict.fromkeys(blockers))
        return {'eligible':not blockers,'blockers':blockers,
                'source_sha':sha,'source_id':source_id,'page':page,
                'record_kind':kind,'record_id':record_id,
                'source_occurrence_id':link['source_occurrence_id'] if link else None,
                'whole_pdf_evidence_id':link['whole_pdf_evidence_id'] if link else None,
                'machine_evidence_id':cat.execute('SELECT evidence_uuid FROM machine_registry_row_evidence_links WHERE kind=? AND record_id=?',(kind,record_id)).fetchone()[0],
                'price_category':first['stage_price_category'] if first else None,
                'contract_reference':first['contract_reference'] if first else None,
                'first_reviewer_id':int(first['reviewer_id']) if first else None,
                'second_reviewer_id':int(second['reviewer_id']) if second else None,
                'first_signed_utc':first['signed_utc'] if first else None,
                'second_signed_utc':second['signed_utc'] if second else None,
                'machine_record_hash':pre['machine_field_hash'] if pre else None,
                'machine_fields':{k:entry[k] for k in ('item_name','unit','quantity','unit_price','amount')},
                'page_context_first_hash':attestations.get('first',{}).get('signature_sha'),
                'page_context_second_hash':attestations.get('second',{}).get('signature_sha')}
    finally:
        for c in (cat,signs,pages):c.close()

def bridge(kind,record_id):
    if getattr(settings,'WORKBENCH_MODE','demo')!='registry':
        raise ValueError('Only real Registry workbench may create reviewed PDF Evidence')
    status=eligibility(kind,record_id)
    if not status.get('eligible'):return {'created':False,'blockers':status['blockers']}
    sha=status['source_sha']
    occurrence=SourceOccurrence.objects.select_related('asset').filter(
        pk=status['source_occurrence_id'],asset__sha256=sha,
        registry_namespace='pdf-price-corpus-source-v1').first()
    if not occurrence or occurrence.asset.verified_sha256!=sha:
        return {'created':False,'blockers':['REGISTERED_PDF_IDENTITY_MISMATCH']}
    storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')
    try:
        with storage.open_verified(occurrence.asset.storage_key,sha,occurrence.asset.size_bytes):
            pass
    except (IngestionError,OSError):
        return {'created':False,'blockers':['CONTROLLED_PDF_CONTENT_CHANGED']}
    key='reviewed-pdf-row-'+hashlib.sha256((kind+':'+record_id).encode()).hexdigest()[:42]
    row_observation={
      'extraction_state':'parsed',
      'source_type':'human_two_reviewer_pdf_transcription',
      'machine_corroboration_record_id':record_id,
      'machine_registry_evidence_id':status['machine_evidence_id'],
      'whole_pdf_evidence_id':status['whole_pdf_evidence_id'],
      'controlled_source_sha256':sha,
      'source_page':status['page'],
      'fields':status['machine_fields'],
      'price_stage':status['price_category'],
      'contract_reference':'SOURCE_REVIEW_ONLY:'+status['contract_reference'],
      'first_reviewer_id':status['first_reviewer_id'],
      'second_reviewer_id':status['second_reviewer_id'],
      'first_signed_utc':status['first_signed_utc'],
      'second_signed_utc':status['second_signed_utc'],
      'first_context_sha':status['page_context_first_hash'],
      'second_context_sha':status['page_context_second_hash'],
      'machine_field_sha':status['machine_record_hash'],
      'business_contract_authority_confirmed':False,
      'historical_price_approved':False
    }
    locator={'kind':'pdf','page':status['page'],'reviewed_machine_kind':kind,
             'reviewed_record_id':record_id}
    with transaction.atomic():
        evidence,created=Evidence.objects.get_or_create(
            occurrence=occurrence,key=key,extraction_version=VERSION,
            defaults={'locator_raw':'Human checked original PDF page, two independent signoffs; contract authority pending',
             'locator':locator,'extraction_method':METHOD,'raw_observation':row_observation})
        if evidence.raw_observation!=row_observation or evidence.locator!=locator or evidence.extraction_method!=METHOD:
            raise ValueError('Immutable reviewed PDF row evidence has changed since prior run')
    return {'created':created,'evidence_uuid':str(evidence.id),'blockers':[],
            'formal_price_published':False}
