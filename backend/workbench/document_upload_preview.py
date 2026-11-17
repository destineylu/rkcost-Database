"""Reviewers inspect quarantined files as images, never as original downloads."""
import hashlib
from pathlib import Path
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import FileResponse,Http404
from django.shortcuts import get_object_or_404,render
from django.utils import timezone
from django.views.decorators.http import require_GET
from backend.core.document_models import DocumentUpload
from . import document_access as access
from .document_render import render_image
from .office_preview import OfficePending

@login_required
@require_GET
def preview(request,upload_id):
    item=get_object_or_404(DocumentUpload,pk=upload_id)
    access.require(request.user,'review_upload',folder=item.folder,cluster_id=item.cluster_id)
    path=Path(settings.WORKBENCH_ROOT)/'document-quarantine'/item.storage_key
    try:
        with path.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=item.sha256:
                raise ValidationError('暂存内容校验失败')
        page=int(request.GET.get('page',1))
        stamp=request.user.username+' · '+timezone.localtime().strftime('%Y-%m-%d %H:%M:%S')
        image,total=render_image(path,page,stamp)
        from .office_preview import presentation
        details=presentation(path,page)
    except OfficePending:
        response=render(request,'workbench/documents/preview_pending.html',{'filename':item.filename,'page_number':page},status=202)
        response['Refresh']='5';response['Retry-After']='5'
        return response
    except (OSError,ValueError,ValidationError):
        raise Http404('暂存资料无法安全预览')
    access.audit(request.user,'upload_preview',upload_id=str(item.pk),page=page)
    if request.GET.get('image')=='1':
        return FileResponse(image,content_type='image/png')
    image.close()
    return render(request,'workbench/documents/upload_preview.html',{'item':item,'page_number':page,'total':total,'previous':page-1 if page>1 else None,'next':page+1 if page<total else None,**details})
