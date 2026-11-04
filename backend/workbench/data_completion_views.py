from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_GET, require_POST
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.http import Http404
from django.utils.http import url_has_allowed_host_and_scheme
from ipaddress import ip_address
from pathlib import Path
import os
from django.core.paginator import Paginator
from django.shortcuts import render
from django.http import HttpResponse
from backend.analysis.services import authorize

@login_required
@require_GET
def index(request):
    authorize(request.user)
    from .data_progress import navigation_ledger_rows
    rows=navigation_ledger_rows(request.user)
    labels={'EXTRACTED_PENDING_BUSINESS_REVIEW':'已提取价格，待合同及业务确认','REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW':'原件已登记，尚无可靠价格明细',
        'PDF_EXISTING_EVIDENCE_OR_UNEXTRACTED_NO_NEW_OCR':'沿用既有PDF证据；未执行新OCR','CONTRACT_SOURCE_IDENTITY_PENDING':'合同原件已登记，签署及身份待确认',
        'ARCHIVE_CONTAINER_REGISTERED_MEMBERS_NOT_EXTRACTED':'压缩容器已登记，内部成员未展开','SPECIALIST_FORMAT_REGISTERED_NOT_PARSED':'专用格式已登记，尚未解析',
        'TEMP_OR_BACKUP_SOURCE_NOT_PRICE':'临时或备份文件，不作为价格','TEMPORARY_OFFICE_LOCK_FILE_NOT_PRICE':'Office锁文件，不作为价格',
        'SUPPORTING_ATTACHMENT_REGISTERED_NOT_PRICE_APPROVED':'附件来源已登记，不代表价格批准'}
    pending_labels={'NO_RECOGNIZED_UNIT_RATE_HEADER_NONPRICE_OR_LAYOUT_REVIEW':'未识别单价表头：非价格或特殊版式待核',
        'RATE_HEADER_WITHOUT_NONZERO_SAVED_RATE_TEMPLATE_OR_ZERO_REVIEW':'有单价表头但无非零缓存单价：模板/零价待核',
        'RECOVERED_RATE_EVIDENCE_REVIEW':'已补提原格价格；价格组成、税费及适用范围待核',
        'TEXT_RATE_RULE_REVIEW':'文本计价条款待确认','UNRESOLVED_PRICE_LAYOUT':'仍有价格版式线索待核',
        'BLANK_OR_ZERO_RATE_TEMPLATE':'已核查：空价或零价模板','SUPPORTING_NONPRICE_DOCUMENT':'已核查：技术/数量/澄清等辅助资料',
        'SUMMARY_OR_LUMP_SUM_NOT_UNIT_RATE':'已核查：汇总金额或总额费用，不能当单价',
        'SOURCE_CONTEXT_REVIEW':'已核查原格，单价行义待集中核实'}
    for row in rows:
        row['status_label']=labels.get(row['technical_status'],row['technical_status'])
        row['pending_label']=pending_labels.get(row.get('pending_classification'),'')
    ledger_totals={'coverage':sum(r['registration_basis']=='coverage' for r in rows),'database':sum(r['registration_basis']=='database' for r in rows)}
    q=request.GET.get('q','').strip()[:150];kind=request.GET.get('kind','');status=request.GET.get('status','')
    if q:rows=[r for r in rows if q.casefold() in r['display_path'].casefold()]
    if kind=='excel':rows=[r for r in rows if r['suffix'] in ('.xls','.xlsx','.xlsm')]
    elif kind=='pdf':rows=[r for r in rows if r['suffix']=='.pdf']
    elif kind=='word':rows=[r for r in rows if r['suffix'] in ('.doc','.docx','.rtf')]
    elif kind=='pending':rows=[r for r in rows if r['technical_status']=='REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW']
    elif kind=='clues':rows=[r for r in rows if r.get('pending_classification') in ('TEXT_RATE_RULE_REVIEW','UNRESOLVED_PRICE_LAYOUT','SOURCE_CONTEXT_REVIEW')]
    elif kind=='specialist':rows=[r for r in rows if r['technical_status'] in ('SPECIALIST_FORMAT_REGISTERED_NOT_PARSED','ARCHIVE_CONTAINER_REGISTERED_MEMBERS_NOT_EXTRACTED')]
    if status:rows=[r for r in rows if status in (r['technical_status'],r.get('pending_classification'))]
    if request.GET.get('export')=='xlsx':
        from .unified_price_views import workbook_bytes
        data=workbook_bytes(([r['display_path'],r['sha256'],r['suffix'],r['registry_present'],r['technical_status'],r['native_complete_rows'],r['partial_rows'],r['legacy_excel_rows'],r['pdf_rows'],'登记及提取状态不代表业务批准',r['pending_label'],r.get('classification_reason','')] for r in rows),
            ['原始文件路径','SHA256','格式','来源已登记','技术状态','同内容原生完整行','同内容缺字段行','同内容旧Excel行','同内容PDF行','业务状态','原生核查分类','核查依据及限制'])
        response=HttpResponse(data,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');response['Content-Disposition']='attachment; filename="source-ingestion-coverage.xlsx"';return response
    return render(request,'workbench/business/data_completion.html',{'ledger_totals':ledger_totals,'classifications':pending_labels,'page':Paginator(rows,40).get_page(request.GET.get('page')),'filters':request.GET,'nav':'data'})


def native_open(path, sha, *, directory=False):
    """Queue a verified file (or authorized directory) for the desktop session."""
    import json
    import time
    import uuid
    from django.conf import settings
    if os.name != 'nt':
        raise OSError('本机文件打开只支持Windows')
    base = Path(settings.WORKBENCH_ROOT) / 'desktop-opener'
    heartbeat = base / 'heartbeat.json'
    try:
        state = json.loads(heartbeat.read_text(encoding='utf-8'))
        if int(state['session']) == 0 or abs(time.time() - float(state['time'])) > 6:
            raise OSError('桌面文件助手没有运行')
        if int(state.get('protocol', 0)) < 2:
            raise OSError('桌面助手仍是旧版本，不支持打开文件夹。请在桌面PowerShell运行 .\\scripts\\workbench\\start-file-opener.ps1 -Restart')
    except (FileNotFoundError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        raise OSError('桌面文件助手没有运行，请从登录的Windows终端启动 start-file-opener.ps1')
    queue = base / 'requests'
    queue.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    request = {'path': str(path), 'sha': sha, 'created': time.time()}
    if directory:
        request['kind'] = 'directory'
    staging = queue / (token + '.tmp')
    staging.write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8')
    staging.replace(queue / (token + '.json'))
    return token


def wait_open_receipt(token, *, max_wait=6.0):
    """Confirm the actual desktop worker accepted the request; not just queued.

    os.startfile is asynchronous, so a receipt confirms the Windows open call
    returned without error, not that a visible application window appeared.
    """
    import json
    import time
    from django.conf import settings
    # Legacy mocks/callers do not return a token; only real requests are awaited.
    if not isinstance(token, str) or len(token) != 32:
        return False
    receipt = Path(settings.WORKBENCH_ROOT) / 'desktop-opener' / 'results' / (token + '.json')
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        try:
            result = json.loads(receipt.read_text(encoding='utf-8'))
            receipt.unlink(missing_ok=True)
            if result.get('status') == 'accepted':
                return True
            raise OSError('桌面助手处理失败：' + str(result.get('detail') or '未知错误')[:180])
        except FileNotFoundError:
            time.sleep(0.15)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise OSError('桌面助手返回了无效的执行回执') from exc
    raise OSError('桌面助手未返回打开结果，可能正在处理或没有正确重启；请勿连续重复点击。')


def native_open_folder(folder):
    """Only a real directory within original source storage may be queued."""
    from backend.ingestion.source_paths import SOURCE_HOME
    root = SOURCE_HOME.resolve(strict=True)
    path = Path(folder).resolve(strict=True)
    if path == root or not path.is_relative_to(root) or not path.is_dir():
        raise OSError('文件夹不在允许打开的原件目录内')
    return native_open(path, None, directory=True)


@login_required
@require_POST
def open_file(request, file_key):
    authorize(request.user)
    # Never let a remote browser cause server-side desktop applications to launch.
    try:
        local_client = ip_address(request.META.get('REMOTE_ADDR', '')).is_loopback
    except ValueError:
        local_client = False
    if not local_client or request.get_host().split(':', 1)[0] not in ('127.0.0.1', 'localhost'):
        raise PermissionDenied('仅限本机打开文件')

    from .data_progress import ledger_rows, OPENABLE_SUFFIXES
    row = next((r for r in ledger_rows(request.user) if r['file_key'] == file_key), None)
    if row is None or row['suffix'].lower() not in OPENABLE_SUFFIXES:
        raise Http404('当前账号无此文件的访问权限')

    back = request.POST.get('return_to', '')
    if not ((back.startswith('/business/data-completion/') or back.startswith('/contract-search/')) and
            url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()})):
        back = '/business/data-completion/'
    from .source_preview_views import verified
    try:
        # Always resolve to current project copies; never open the obsolete source directory.
        path = verified(Path(row['display_path']), row['sha256'])
        token = native_open(path, row['sha256'])
        confirmed = wait_open_receipt(token)
        if confirmed:
            messages.success(request, '桌面助手已调用Windows打开原件：' + path.name)
        else:
            messages.info(request, '已提交打开原件请求，但尚未取得桌面执行回执：' + path.name)
    except (Http404, ValueError):
        messages.error(request, '文件不存在或与入库指纹不一致，无法打开。')
    except OSError as exc:
        messages.error(request, '无法交给Windows桌面助手：' + str(exc)[:160] + '。请在桌面PowerShell运行 .\\scripts\\workbench\\start-file-opener.ps1')
    return redirect(back)


@login_required
@require_GET
def progress(request):
    authorize(request.user)
    from .data_progress import overview
    return render(request, 'workbench/business/data_progress.html', overview(request))


@login_required
@require_GET
def legacy_progress(request):
    authorize(request.user)
    return progress(request)
