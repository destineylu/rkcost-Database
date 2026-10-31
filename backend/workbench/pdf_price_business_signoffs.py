"""Independent attestations of the COMPLETE PDF price business fields.

Separate from the two original-row-signature records. A human signoff must
cover tax, supply, unit normalization, measurement basis, business date and
scope. A publisher may not fabricate reviewers' consent to later-entered values.
"""
from __future__ import annotations
import json
import sqlite3
from pathlib import Path
from datetime import datetime,timezone
from backend.core.models import ContractVersion,Evidence,SourceGrant
from backend.core.validation import canonical_digest
from backend.catalog.linking import current_link
from .pdf_formal_publication import BUSINESS_KEYS,validate_business_fields,require_authorized_person
from .pdf_review_evidence_bridge import eligibility,VERSION as REVIEWED_VERSION

DB=Path(__file__).resolve().parents[2]/'runtime/registry/machine-price-catalog/pdf-price-business-signoffs.sqlite3'
SCHEMA="""CREATE TABLE IF NOT EXISTS business_signoffs(
  kind TEXT NOT NULL,record_id TEXT NOT NULL,stage TEXT NOT NULL
    CHECK(stage IN ('first','second')),
  reviewer_id INTEGER NOT NULL,
  reviewed_pdf_evidence_id TEXT NOT NULL,
  contract_version_id TEXT NOT NULL,contract_snapshot_sha TEXT NOT NULL,
  field_snapshot_sha TEXT NOT NULL,fields_json TEXT NOT NULL,
  source_row_hash TEXT NOT NULL,reason TEXT NOT NULL,
  signed_utc TEXT NOT NULL,
  PRIMARY KEY(kind,record_id,stage));
CREATE TRIGGER IF NOT EXISTS business_signoff_immutable_update BEFORE UPDATE ON business_signoffs
BEGIN SELECT RAISE(ABORT,'Human business signoffs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS business_signoff_immutable_delete BEFORE DELETE ON business_signoffs
BEGIN SELECT RAISE(ABORT,'Human business signoffs cannot be deleted'); END;"""

def reviewed_record(kind,record_id):
    proof=eligibility(kind,record_id)
    if not proof.get('eligible'):raise ValueError('Original PDF row human dual-review incomplete')
    key='reviewed-pdf-row-'+__import__('hashlib').sha256((kind+':'+record_id).encode()).hexdigest()[:42]
    evidence=Evidence.objects.filter(occurrence_id=proof['source_occurrence_id'],
       key=key,extraction_version=REVIEWED_VERSION).first()
    if evidence is None:raise ValueError('Dual-human-reviewed PDF Evidence not in Registry')
    return proof,evidence

def load(kind,record_id,path=DB):
    if not path.is_file():return {}
    db=sqlite3.connect('file:'+path.resolve().as_posix()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    try:return {x['stage']:dict(x) for x in db.execute('SELECT * FROM business_signoffs WHERE kind=? AND record_id=?',(kind,record_id))}
    finally:db.close()

def sign_business(*,actor,stage,kind,record_id,fields,reason,db_path=DB):
    if stage not in ('first','second'):raise ValueError('Unknown business review stage')
    actor=require_authorized_person(actor,'core.review_v9_stage' if stage=='first' else 'core.add_reviewdecision')
    proof,evidence=reviewed_record(kind,record_id)
    expected=proof['first_reviewer_id'] if stage=='first' else proof['second_reviewer_id']
    if actor.pk!=expected:raise ValueError('Only the original-row reviewer may sign the same business-field round')
    try:
        import uuid
        contract_id=uuid.UUID(str(fields.get('contract_id','')))
    except (ValueError,TypeError):raise ValueError('Valid exact contract UUID required')
    contract=ContractVersion.objects.select_related('cluster').filter(pk=contract_id).first()
    if contract is None or contract.authority_state!='confirmed' or not contract.applicability_confirmed:
        raise ValueError('Confirmed contract authority and applicability required')
    if ContractVersion.objects.filter(cluster=contract.cluster,version__gt=contract.version).exists():
        raise ValueError('Contract version superseded')
    link=current_link(proof['source_occurrence_id'])
    if not link or link.state!='confirmed' or link.contract_id!=contract.pk:
        raise ValueError('Controlled PDF must have a confirmed association to this exact contract version')
    if not SourceGrant.objects.filter(user=actor,occurrence_id=proof['source_occurrence_id'],
                                     can_review=True,revoked_at__isnull=True).exists():
        raise ValueError('Reviewer needs exact Registry PDF source grant')
    validate_business_fields(fields,evidence,contract)
    if not isinstance(reason,str) or not 16<=len(reason.strip())<=2000:
        raise ValueError('Specific reviewer business basis and limitations required')
    payload={k:fields[k] for k in sorted(BUSINESS_KEYS)}
    field_hash=canonical_digest(payload)
    contract_sha=canonical_digest(contract.snapshot)
    db_path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(db_path,timeout=30)
    try:
        db.executescript(SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        if stage=='second':
            previous=db.execute("SELECT reviewer_id,reviewed_pdf_evidence_id,contract_version_id,contract_snapshot_sha,field_snapshot_sha,source_row_hash FROM business_signoffs WHERE kind=? AND record_id=? AND stage='first'",(kind,record_id)).fetchone()
            if not previous:raise ValueError('First full business-field signoff is missing')
            if previous[0]==actor.pk:raise ValueError('Independent business reviewer must be a different person')
            if tuple(previous[1:])!=(str(evidence.pk),str(contract.pk),contract_sha,field_hash,proof['machine_record_hash']):
                raise ValueError('First/second full business-field observations disagree')
        values=(kind,record_id,stage,actor.pk,str(evidence.pk),str(contract.pk),contract_sha,
             field_hash,json.dumps(payload,ensure_ascii=False,sort_keys=True),
             proof['machine_record_hash'],reason.strip(),datetime.now(timezone.utc).isoformat())
        old=db.execute('SELECT reviewer_id,reviewed_pdf_evidence_id,contract_version_id,contract_snapshot_sha,field_snapshot_sha,fields_json,source_row_hash,reason FROM business_signoffs WHERE kind=? AND record_id=? AND stage=?',(kind,record_id,stage)).fetchone()
        if old:
            if tuple(old)!=tuple(values[3:11]):raise ValueError('Previously signed business context cannot be overwritten')
            db.commit()
            return {'new':False,'stage':stage,'formal_published':False}
        db.execute('INSERT INTO business_signoffs VALUES('+','.join('?' for _ in values)+')',values)
        db.commit()
        return {'new':True,'stage':stage,'formal_published':False}
    except Exception:db.rollback();raise
    finally:db.close()

def verify_business_signoffs(kind,record_id,fields,proof,evidence,contract,db_path=DB):
    reviews=load(kind,record_id,db_path)
    if set(reviews)!= {'first','second'}:raise ValueError('Both human reviewers must attest the entire normalized business field set')
    payload={k:fields[k] for k in sorted(BUSINESS_KEYS)}
    expected=canonical_digest(payload)
    contract_hash=canonical_digest(contract.snapshot)
    for stage,reviewer in [('first',proof['first_reviewer_id']),('second',proof['second_reviewer_id'])]:
        item=reviews[stage]
        if (item['reviewer_id']!=reviewer or item['contract_version_id']!=str(contract.pk)
            or item['reviewed_pdf_evidence_id']!=str(evidence.pk)
            or item['contract_snapshot_sha']!=contract_hash or item['field_snapshot_sha']!=expected
            or item['source_row_hash']!=proof['machine_record_hash']
            or item['fields_json']!=json.dumps(payload,ensure_ascii=False,sort_keys=True)):
            raise ValueError('Signed tax/supply/measurement/unit/date/contract fields have changed')
    if reviews['first']['reviewer_id']==reviews['second']['reviewer_id']:
        raise ValueError('Independent business reviewers required')
    return reviews
