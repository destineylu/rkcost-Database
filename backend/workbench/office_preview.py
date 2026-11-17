"""Private conversion queue. Called only after existing source and access verification."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import re
import time
import uuid
import threading
from django.conf import settings
from django.core.exceptions import ValidationError

VERSION = 'office-preview-v1'
PARAMETERS = 'cached-formulas;preserve-print-area;missing-area-bounded-landscape-a3;200-pages;v1'
MAX_BYTES = 40 * 1024 * 1024
_WAIT_SLOTS = threading.BoundedSemaphore(2)

class OfficePending(ValidationError):
    """Bounded web wait; conversion continues in the isolated service."""

def converted(path):
    path = Path(path)
    root_value = getattr(settings,'OFFICE_PREVIEW_ROOT',None)
    if not root_value:
        raise ValidationError('Office 排版预览服务未配置；不会退回文字拼接预览，请联系管理员')
    root = Path(root_value)
    if not root.is_dir() or root.is_symlink():
        raise ValidationError('Office 预览服务暂不可用，请稍后重试')
    try:
        marker=root/'converter-version'
        if marker.is_symlink() or marker.stat().st_size>120:raise ValueError()
        version=marker.read_text().strip()
        if not re.fullmatch(r'office-preview-v1(?::[a-f0-9]{24})?',version):raise ValueError()
    except (OSError,ValueError):
        raise ValidationError('Office 转换器尚未就绪，请稍后重试') from None
    if path.stat().st_size > MAX_BYTES:
        raise ValidationError('文件超过40MB预览安全上限')
    with path.open('rb') as stream:
        sha = hashlib.file_digest(stream,'sha256').hexdigest()
    ext = path.suffix.lower()
    if ext not in ('.xlsx','.xls','.docx','.doc'):
        raise ValidationError('Office 预览格式不受支持')
    key = hashlib.sha256((sha+'|'+ext+'|'+version+'|'+PARAMETERS).encode()).hexdigest()
    job = root/key
    if job.is_symlink():
        raise ValidationError('预览缓存路径异常')
    if not job.exists():
        if sum(1 for p in root.iterdir() if p.is_dir() and not (p/'result.json').exists()) >= 8:
            raise ValidationError('Office 预览任务繁忙，请稍后重试')
        temporary = root/('.prepare-'+uuid.uuid4().hex)
        temporary.mkdir(mode=0o700)
        try:
            with path.open('rb') as src,(temporary/('source'+ext)).open('xb') as dst:
                shutil.copyfileobj(src,dst,length=1024*1024)
            with (temporary/('source'+ext)).open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=sha:
                    raise ValidationError('转换副本与来源指纹不一致，停止预览')
            (temporary/'request.json').write_text(json.dumps({'sha256':sha,'extension':ext,
                'converter':version,'parameters':PARAMETERS}))
            try:temporary.rename(job)
            except FileExistsError:pass
            except OSError:
                if not job.is_dir():raise
        finally:
            if temporary.exists():shutil.rmtree(temporary)
    deadline = time.monotonic()+float(getattr(settings,'OFFICE_PREVIEW_WAIT_SECONDS',15))
    result_path = job/'result.json'
    if not result_path.is_file():
        if not _WAIT_SLOTS.acquire(blocking=False):
            raise OfficePending('Office 预览正在后台生成，请稍后重试')
        try:
            while not result_path.is_file():
                if time.monotonic()>=deadline:
                    raise OfficePending('Office 预览正在后台生成，请稍后重试')
                time.sleep(.15)
        finally:
            _WAIT_SLOTS.release()
    try:
        if result_path.is_symlink() or result_path.stat().st_size>65536:
            raise ValueError()
        result = json.loads(result_path.read_text())
        if 'error' in result:
            raise ValidationError(result['error'])
        if (result['sha256']!=sha or result['converter']!=version or result['parameters']!=PARAMETERS
                or not 1<=result['pages']<=200):raise ValueError()
        pdf = job/'preview.pdf'
        if pdf.is_symlink() or not pdf.is_file() or pdf.stat().st_size>100*1024*1024:raise ValueError()
        with pdf.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=result['pdf_sha256']:raise ValueError()
        return pdf,result
    except ValidationError:raise
    except Exception:
        raise ValidationError('Office 转换缓存校验失败，停止预览') from None

def presentation(path,page):
    if Path(path).suffix.lower() not in ('.xlsx','.xls','.docx','.doc'):
        return {}
    _,metadata = converted(path)
    sheet = next((s for s in metadata.get('sheets',[]) if s['first_page']<=page<=s['last_page']),None)
    prefixes=tuple(s['name']+'：' for s in metadata.get('sheets',[]))
    warnings=[w for w in metadata.get('warnings',[]) if not w.startswith(prefixes)
              or (sheet and w.startswith(sheet['name']+'：'))]
    return {'office_preview':True,'preview_warnings':warnings,
            'preview_sheets':metadata.get('sheets',[]),'preview_sheet':sheet}
