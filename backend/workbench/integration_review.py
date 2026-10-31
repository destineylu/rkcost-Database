"""Grouped technical review receipts, deliberately separate from business price publication."""
import uuid
from django.db import transaction
from django.core.exceptions import PermissionDenied,ValidationError
from backend.core.models import (NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,
    MachinePriceIntake,PriceEvidenceRelation,IntegrationReviewDecision,AuditEvent)
from backend.core.validation import canonical_digest


def review_snapshot(actor,key,allowed_pdf):
    if key.startswith('NATIVE:'):
        if not actor.has_perm('core.view_nativeexcelpricecandidate'):raise PermissionDenied
        source=NativeExcelSource.objects.get(pk=key[7:])
        records=[['NATIVE',str(pk),finger] for pk,finger in source.price_rows.order_by('id').values_list('id','row_fingerprint')]
        records += [['PARTIAL',str(pk),finger] for pk,finger in source.partial_price_rows.order_by('id').values_list('id','row_fingerprint')]
        preview=list(source.price_rows.order_by('worksheet','source_row').values('worksheet','source_row','item_name','unit','quantity_raw','unit_price_raw','amount_raw','amount_check')[:100])
        return {'key':key,'source_sha256':source.source_sha256,'path':source.relative_path,
                'project_candidate':source.project_group_candidate,'contract_candidate':source.contract_codes_candidate,
                'records':records,'preview':preview,'business_approved':False}
    if key.startswith('PDF:'):
        sha=key[4:]
        if len(sha)!=64 or (allowed_pdf is not None and sha not in allowed_pdf):raise PermissionDenied
        rows=MachinePriceIntake.objects.filter(source_sha256=sha).order_by('id')
        if not rows.exists():raise ValidationError('没有对应PDF候选')
        return {'key':key,'source_sha256':sha,'path':rows.first().occurrence.original_path,
                'records':[[str(r.pk),r.evidence_snapshot_sha256] for r in rows],
                'preview':list(rows.values('page','item_name','unit_raw','quantity_raw','unit_price_raw','amount_raw')[:100]),'business_approved':False}
    raise ValidationError('审核对象无效')


@transaction.atomic
def decide(actor,key,expected_hash,outcome,note,request_key,allowed_pdf):
    from backend.catalog.policy import fresh_actor
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm('core.review_integration_evidence'):raise PermissionDenied
    if len(note.strip())<8 or len(note)>4000:raise ValidationError('请填写至少8字的核对说明或补证要求')
    token=uuid.UUID(str(request_key))
    snapshot=review_snapshot(actor,key,allowed_pdf);digest=canonical_digest(snapshot)
    if digest!=expected_hash:raise ValidationError('来源证据已变化，请重新打开审核分组')
    prior=IntegrationReviewDecision.objects.filter(idempotency_key=token).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.target_key!=key or prior.outcome!=outcome or prior.note!=note:
            raise ValidationError('操作标识已用于其他审核')
        return prior
    record=IntegrationReviewDecision.objects.create(actor=actor,target_key=key,outcome=outcome,note=note,
        snapshot_sha256=digest,snapshot=snapshot,idempotency_key=token)
    AuditEvent.objects.create(actor=actor,operation='integration_review.'+outcome,entity_type='IntegrationReviewDecision',
        entity_id=record.pk,idempotency_key=uuid.uuid5(record.pk,'audit'),payload={'target':key,'snapshot_sha256':digest,
            'outcome':outcome,'technical_only':True,'business_approved':False})
    return record
