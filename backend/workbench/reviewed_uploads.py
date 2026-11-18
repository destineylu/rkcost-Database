"""Approved upload identities, never caller-supplied physical paths."""
from pathlib import Path
from django.core.exceptions import PermissionDenied
from django.db.models import F
from backend.core.document_models import DocumentUpload
from . import document_access as access


def approved(user,project_id=None,excel=False):
    qs=DocumentUpload.objects.filter(status='approved',occurrence__isnull=False,reviewed_at__isnull=False,reviewed_by__isnull=False).exclude(owner_id=F('reviewed_by_id')).select_related('occurrence__asset','occurrence__cluster')
    if project_id is not None:qs=qs.filter(cluster_id=project_id,occurrence__cluster_id=project_id)
    policy=access.Policy(user)
    return [u for u in qs if u.sha256==u.occurrence.asset.sha256 and u.size_bytes<=15*1024*1024
        and (not excel or Path(u.filename).suffix.lower() in ('.xlsx','.xls','.xlsm'))
        and policy.allows('search',u.occurrence) and policy.allows('copy',u.occurrence)]


def checked(user,upload_id,project_id=None,excel=False):
    item=next((u for u in approved(user,project_id,excel) if str(u.pk)==str(upload_id)),None)
    if not item:
        access.audit(user,'reviewed_upload_denied',upload_id=str(upload_id),project_id=str(project_id))
        raise PermissionDenied('资料未独立审核、已撤权或不属于当前项目')
    from .document_views import source
    return item,source(item.occurrence)
