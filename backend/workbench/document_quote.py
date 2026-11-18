"""Recheck historical source snapshots before viewing or exporting a quote."""
from django.core.exceptions import PermissionDenied
from backend.quotation.models import QuoteDraft
from . import document_access as access

def check_quote(user,quote_id,action='copy',include_history=False):
    quote=QuoteDraft.objects.filter(pk=quote_id,owner=user).first()
    if not quote:
        raise PermissionDenied('报价不存在或无权访问')
    if access.is_admin(user):
        return quote
    def check(snapshot):
        imported=snapshot.get('boq_evidence') or {}
        if imported.get('occurrence_id'):
            from backend.core.models import SourceOccurrence
            occurrence=SourceOccurrence.objects.select_related('asset','cluster').filter(pk=imported['occurrence_id']).first()
            if not occurrence or occurrence.asset.sha256 != imported.get('sha256'):
                raise PermissionDenied('导入清单来源身份已失效')
            access.require(user,action,occurrence)
            access.require(user,'copy',occurrence)
        if not snapshot.get('reference_evidence') and not snapshot.get('source_sha256'):
            return
        proof=snapshot.get('reference_evidence') or {}
        sha=proof.get('sha') or snapshot.get('source_sha256')
        path=proof.get('path') or snapshot.get('source_file')
        occurrence=access.occurrence_for(path,sha,user,action) if sha and path else None
        if not occurrence or not access.allowed(user,'copy',occurrence):
            raise PermissionDenied('报价引用资料的授权已失效或缺少导出权限')
    for line in quote.lines.all():
        check(line.reference_snapshot or {})
    if include_history:
        from backend.core.models import AuditEvent
        for payload in AuditEvent.objects.filter(entity_id=quote.pk,entity_type='QuoteDraft',actor=user).values_list('payload',flat=True):
            for state in (payload.get('before'),payload.get('after')):
                for line in (state or {}).get('lines',[]):
                    check(line.get('reference_snapshot') or {})
    return quote
