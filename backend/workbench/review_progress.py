"""Private preparation progress in original audit log; never a review decision."""
import uuid
from django.db import transaction
from django.core.exceptions import ValidationError
from backend.core.models import AuditEvent

OPERATIONS={'selection':'review.preparation.selection','notes':'review.preparation.notes'}


def latest(actor,entity_id,scope,kind):
    return AuditEvent.objects.filter(actor=actor,entity_id=entity_id,operation=OPERATIONS[kind],payload__scope=scope).order_by('-created_at','-id').first()


@transaction.atomic
def save(actor,entity_id,scope,kind,*,fields,basis,expected,token):
    if kind not in OPERATIONS or len(scope)>150:raise ValidationError('审核进度对象无效')
    if len(str(fields))>160000:raise ValidationError('进度内容超过单批上限')
    key=uuid.UUID(str(token));payload={'schema':'REVIEW-PREPARATION-v1','scope':scope,'fields':fields,'basis':basis,'business_approved':False,'submitted':False}
    prior=AuditEvent.objects.filter(idempotency_key=key).first()
    if prior:
        if prior.actor_id!=actor.pk or str(prior.entity_id)!=str(entity_id) or prior.operation!=OPERATIONS[kind] or prior.payload!=payload:raise ValidationError('进度操作标识已用于其他内容')
        return prior
    previous=latest(actor,entity_id,scope,kind)
    if str(previous.pk if previous else '')!=str(expected or ''):raise ValidationError('另一页面已保存更新进度，请重新打开后继续')
    return AuditEvent.objects.create(actor=actor,entity_type='ReviewPreparation',entity_id=entity_id,
        operation=OPERATIONS[kind],idempotency_key=key,payload=payload)
