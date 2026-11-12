"""Quarantine uploads and explicit review; never invokes extraction or price publication."""
import hashlib
import io
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from backend.core.models import SourceAsset, SourceOccurrence
from backend.core.document_models import DocumentUpload
from .document_access import canonical_folder, require, audit

MAX_SIZE = 40 * 1024 * 1024
SUFFIXES = ('.pdf', '.doc', '.docx', '.xls', '.xlsx', '.png', '.jpg', '.jpeg', '.tif', '.tiff')

def validate_file(filename, data):
    try:
        return _validate_file(filename, data)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('文件损坏、加密、格式不受支持或安全扫描失败') from None


def _validate_file(filename, data):
    ext = Path(filename).suffix.lower()
    if ext not in SUFFIXES or not data or len(data) > MAX_SIZE:
        raise ValidationError('仅接收PDF、Word、Excel和常用图片，单文件不超过40MB')
    if ext == '.pdf':
        if not data.startswith(b'%PDF-') or any(k in data.lower() for k in (b'/javascript', b'/embeddedfile', b'/launch', b'/openaction', b'/richmedia')):
            raise ValidationError('PDF格式无效或含活动内容/内嵌附件')
        import pypdfium2
        book = pypdfium2.PdfDocument(data)
        book.close()
    elif ext in ('.xlsx', '.docx'):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                if len(infos) > 3000 or sum(i.file_size for i in infos) > 120 * 1024 * 1024:
                    raise ValidationError('Office压缩内容超过安全限制')
                required = 'xl/workbook.xml' if ext == '.xlsx' else 'word/document.xml'
                if required not in archive.namelist():
                    raise ValidationError('文件内容与扩展名不一致')
                for info in infos:
                    name = info.filename.replace('\\', '/')
                    if PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts or info.flag_bits & 1:
                        raise ValidationError('不接收加密或异常Office文件')
                    if any(key in name.lower() for key in ('vbaproject', 'embeddings/', 'activex/', 'externallinks/', 'vbasignature')):
                        raise ValidationError('不接收宏、嵌入对象或外部链接')
                    if name.endswith('.rels') and b'targetmode="external"' in archive.read(info).lower():
                        raise ValidationError('不接收外部引用')
        except zipfile.BadZipFile:
            raise ValidationError('Office文件格式无效')
    elif ext in ('.doc', '.xls'):
        import olefile
        try:
            with olefile.OleFileIO(io.BytesIO(data)) as ole:
                names = ['/'.join(parts).lower() for parts in ole.listdir()]
                if any('vba' in name or 'objectpool' in name or 'encryptedpackage' in name for name in names):
                    raise ValidationError('不接收宏、内嵌对象或加密文件')
                if not any(name in names for name in (('worddocument',) if ext == '.doc' else ('workbook','book'))):
                    raise ValidationError('文件内容与扩展名不一致')
        except (OSError, ValueError):
            raise ValidationError('旧版Office格式无效')
    else:
        from PIL import Image
        try:
            with Image.open(io.BytesIO(data)) as img:
                expected = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.tif': 'TIFF', '.tiff': 'TIFF'}[ext]
                if img.format != expected or img.width * img.height > 40_000_000:
                    raise ValidationError('图片格式或尺寸无效')
                img.verify()
        except (OSError, ValueError):
            raise ValidationError('图片内容无效')
    # This is structural validation, not an antivirus verdict. Optional scanner must
    # be configured by deployment; never label a file virus-free without it.
    scanner = getattr(settings, 'DOCUMENT_UPLOAD_SCANNER', None)
    if scanner and scanner(filename, data) is False:
        raise ValidationError('安全扫描未通过')

def stage(user, upload, folder, cluster=None):
    folder = canonical_folder(folder)
    require(user, 'upload', folder=folder, cluster_id=cluster.pk if cluster else None)
    filename = Path(upload.name.replace('\\', '/')).name
    if not filename or len(filename) > 200 or ':' in filename:
        raise ValidationError('文件名无效')
    if upload.size > MAX_SIZE:
        raise ValidationError('文件超过40MB')
    data = upload.read(MAX_SIZE + 1)
    validate_file(filename, data)
    sha = hashlib.sha256(data).hexdigest()
    if SourceAsset.objects.filter(sha256=sha).exists() or DocumentUpload.objects.filter(sha256=sha, status__in=['pending','approved']).exists():
        raise ValidationError('相同内容已存在，不会覆盖原件')
    key = uuid.uuid4().hex + Path(filename).suffix.lower()
    root = Path(settings.WORKBENCH_ROOT) / 'document-quarantine'
    root.mkdir(parents=True, exist_ok=True)
    path = root / key
    try:
        with path.open('xb') as stream:
            stream.write(data)
        with transaction.atomic():
            item = DocumentUpload.objects.create(owner=user, folder=folder, cluster=cluster, filename=filename,
                sha256=sha, size_bytes=len(data), storage_key=key)
            audit(user, 'upload_staged', upload_id=str(item.pk), sha256=sha, folder=folder, checks='structure/hash/size/duplicate')
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return item

@transaction.atomic
def review(user, upload_id, approve, note):
    item = DocumentUpload.objects.select_for_update().get(pk=upload_id)
    require(user, 'review_upload', folder=item.folder, cluster_id=item.cluster_id)
    if item.owner_id == user.pk:
        raise ValidationError('上传人与审核人须不同')
    if item.status != 'pending' or not note.strip():
        raise ValidationError('仅能审核待处理资料，且必须填写审核说明')
    path = Path(settings.WORKBENCH_ROOT) / 'document-quarantine' / item.storage_key
    with path.open('rb') as stream:
        data = stream.read(MAX_SIZE + 1)
    if len(data) != item.size_bytes or hashlib.sha256(data).hexdigest() != item.sha256:
        raise ValidationError('暂存内容校验失败')
    validate_file(item.filename, data)
    if approve:
        # The occurrence records its authorized logical directory; the asset points
        # to a unique immutable controlled copy, never to a user-chosen destination.
        asset, created = SourceAsset.objects.get_or_create(sha256=item.sha256, defaults={
            'size_bytes': item.size_bytes, 'extension': Path(item.filename).suffix.lower()})
        occurrence = SourceOccurrence.objects.create(asset=asset, cluster=item.cluster,
            registry_namespace='document-upload-v1', registry_id=str(item.pk),
            original_path=item.folder + '\\' + item.filename)
        item.occurrence = occurrence
    item.status = 'approved' if approve else 'rejected'
    item.reviewed_by = user
    item.reviewed_at = timezone.now()
    item.review_note = note[:500]
    item.save()
    audit(user, 'upload_' + item.status, item.occurrence, upload_id=str(item.pk), reason=note[:500], sha256=item.sha256)
    return item
