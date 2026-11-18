"""Reuse original quantity parser and linkage, with no new file grants."""
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import transaction
from backend.core.models import SourceAsset
from backend.catalog.linking import current_link,link_work_attachment
from backend.ingestion.storage import LocalStorage
from .reviewed_uploads import checked
from . import document_access as access


def validate_preview(user,contract,preview):
    if not preview.get('upload_id'):return
    item,_=checked(user,preview['upload_id'],contract.cluster_id,excel=True)
    if item.sha256!=preview.get('sha256') or str(item.occurrence_id)!=preview.get('occurrence_id'):
        raise PermissionDenied('原工程量附件身份已变化，请重新导入')


@transaction.atomic
def preview_upload(user,contract,upload_id):
    import uuid
    from pathlib import Path
    from django.conf import settings
    from backend.settlement.import_work import preview_workbook
    from backend.settlement.services import require_access
    from backend.core.document_models import DocumentUpload
    require_access(user,contract,'core.submit_work_order')
    # Serialize review status changes and recheck current actor/file grants.
    try:DocumentUpload.objects.select_for_update().get(pk=upload_id)
    except (ValidationError,DocumentUpload.DoesNotExist):raise PermissionDenied('资料不可用')
    item,path=checked(user,upload_id,contract.cluster_id,excel=True)
    head=current_link(item.occurrence_id)
    if head and (head.state!='confirmed' or head.contract_id!=contract.pk):raise PermissionDenied('附件已有其他合同归属，不允许跨项目复用')
    # Store verified evidence bytes without changing occurrence identity or grants.
    storage=LocalStorage(Path(settings.WORKBENCH_ROOT)/'evidence')
    key,_=storage.ingest(path.parent,{'path':path.name,'sha256':item.sha256,'bytes':item.size_bytes,'extension':path.suffix.lower()})
    asset=SourceAsset.objects.select_for_update().get(pk=item.occurrence.asset_id)
    if asset.storage_key and (asset.storage_key!=key or asset.verified_sha256!=item.sha256):raise ValidationError('既有证据存储指纹不一致')
    if not asset.storage_key:
        asset.storage_key=key;asset.verified_sha256=item.sha256;asset.save(update_fields=['storage_key','verified_sha256'])
    rows=preview_workbook(user,contract,path,item.sha256,[],occurrence=item.occurrence)
    if len(rows)>500:raise ValidationError('单工单最多500行，请按工程拆分')
    access.audit(user,'work_attachment_preview',item.occurrence,contract_id=str(contract.pk),rows=len(rows))
    return {'upload_id':str(item.pk),'occurrence_id':str(item.occurrence_id),'sha256':item.sha256,'contract_id':str(contract.pk),'rows':rows}
