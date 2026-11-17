"""资料检索: name/path search for original source documents and their real folders,
with each file's registration, Excel parsing status, price rows and export (formerly 资料台账).

File results retain SourceGrant scoping. Folder names for restricted users come
only from paths they are granted. Opening a complete Windows directory is
superuser-only because Explorer would expose other files in that directory.
No OCR, extraction, or change to the source files is performed.
"""
import hashlib
import os
from collections import Counter
from pathlib import Path
from . import document_display as display

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from backend.analysis.services import authorize
from backend.ingestion.source_paths import SOURCE_HOME
from .data_progress import OPENABLE_SUFFIXES, ledger_rows, navigation_ledger_rows

KINDS = (
    ("", "全部资料"),
    ("pdf", "PDF / 扫描件"),
    ("excel", "Excel"),
    ("word", "Word"),
    ("drawing", "CAD图纸"),
    ("archive", "压缩包"),
    ("image", "图片"),
    ("other", "其他"),
)
EXTENSIONS = {
    "pdf": frozenset({".pdf"}),
    "excel": frozenset({".xls", ".xlsx", ".xlsm"}),
    "word": frozenset({".doc", ".docx", ".rtf"}),
    "drawing": frozenset({".dwg", ".dxf"}),
    "archive": frozenset({".zip", ".rar", ".7z"}),
    "image": frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}),
}

# Technical status of a registered file. Registration and extraction never mean business approval.
STATUS_LABELS = {
    'EXTRACTED_PENDING_BUSINESS_REVIEW': '已提取价格，待合同及业务确认',
    'REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW': '原件已登记，尚无可靠价格明细',
    'PDF_EXISTING_EVIDENCE_OR_UNEXTRACTED_NO_NEW_OCR': '沿用既有PDF证据；未执行新OCR',
    'CONTRACT_SOURCE_IDENTITY_PENDING': '合同原件已登记，签署及身份待确认',
    'ARCHIVE_CONTAINER_REGISTERED_MEMBERS_NOT_EXTRACTED': '压缩容器已登记，内部成员未展开',
    'SPECIALIST_FORMAT_REGISTERED_NOT_PARSED': '专用格式已登记，尚未解析',
    'TEMP_OR_BACKUP_SOURCE_NOT_PRICE': '临时或备份文件，不作为价格',
    'TEMPORARY_OFFICE_LOCK_FILE_NOT_PRICE': 'Office锁文件，不作为价格',
    'SUPPORTING_ATTACHMENT_REGISTERED_NOT_PRICE_APPROVED': '附件来源已登记，不代表价格批准',
}
# Why an Excel file has no reliable price rows (the review classification).
PENDING_LABELS = {
    'NO_RECOGNIZED_UNIT_RATE_HEADER_NONPRICE_OR_LAYOUT_REVIEW': '未识别单价表头：非价格或特殊版式待核',
    'RATE_HEADER_WITHOUT_NONZERO_SAVED_RATE_TEMPLATE_OR_ZERO_REVIEW': '有单价表头但无非零缓存单价：模板/零价待核',
    'RECOVERED_RATE_EVIDENCE_REVIEW': '已补提原格价格；价格组成、税费及适用范围待核',
    'TEXT_RATE_RULE_REVIEW': '文本计价条款待确认',
    'UNRESOLVED_PRICE_LAYOUT': '仍有价格版式线索待核',
    'BLANK_OR_ZERO_RATE_TEMPLATE': '已核查：空价或零价模板',
    'SUPPORTING_NONPRICE_DOCUMENT': '已核查：技术/数量/澄清等辅助资料',
    'SUMMARY_OR_LUMP_SUM_NOT_UNIT_RATE': '已核查：汇总金额或总额费用，不能当单价',
    'SOURCE_CONTEXT_REVIEW': '已核查原格，单价行义待集中核实',
}
# The 状态 filter: (value, label, test).
STATES = (
    ('priced', '已提取完整价格', lambda r: r.get('native_complete_rows', 0) > 0),
    ('partial', '有缺字段价格行', lambda r: r.get('partial_rows', 0) > 0),
    ('no_price', 'Excel尚无可靠价格', lambda r: r.get('technical_status') == 'REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW'),
    ('clues', '仍需核查的价格线索', lambda r: r.get('pending_classification') in ('TEXT_RATE_RULE_REVIEW', 'UNRESOLVED_PRICE_LAYOUT', 'SOURCE_CONTEXT_REVIEW')),
    ('error', '解析出错', lambda r: bool(r.get('extraction_error'))),
    ('specialist', '专用格式 / 压缩包未解析', lambda r: r.get('technical_status') in ('SPECIALIST_FORMAT_REGISTERED_NOT_PARSED', 'ARCHIVE_CONTAINER_REGISTERED_MEMBERS_NOT_EXTRACTED')),
    ('unregistered', '本地原件尚未登记', lambda r: r.get('registration_basis') == 'unregistered'),
)
STATE_TESTS = {value: test for value, _label, test in STATES}
EXPORT_HEADERS = ['原始文件路径', 'SHA256', '格式', '登记来源', '来源已登记', '技术状态', '同内容原生完整行', '同内容缺字段行',
                  '同内容旧Excel行', '同内容PDF行', '业务状态', '原生核查分类', '核查依据及限制', '解析错误']
BASIS_LABELS = {'coverage': '既有原件台账', 'database': '数据库补充登记', 'unregistered': '本地原件目录（未登记）'}


def describe(row):
    """Display labels for one ledger row; raw codes stay in the row for export and filtering."""
    row['status_label'] = STATUS_LABELS.get(row.get('technical_status'), row.get('technical_status') or '')
    row['pending_label'] = PENDING_LABELS.get(row.get('pending_classification'), '')
    row['basis_label'] = BASIS_LABELS.get(row.get('registration_basis'), '数据库补充登记')
    return row


def export_rows(rows):
    from .unified_price_views import workbook_bytes
    data = workbook_bytes(([display.location(r['display_path']), r.get('sha256', ''), r['suffix'], r['basis_label'],
                            r.get('registration_basis') != 'unregistered', r.get('technical_status', ''),
                            r.get('native_complete_rows', 0), r.get('partial_rows', 0), r.get('legacy_excel_rows', 0), r.get('pdf_rows', 0),
                            '登记及提取状态不代表业务批准', r['pending_label'], r.get('classification_reason', ''), r.get('extraction_error', '')]
                           for r in rows), EXPORT_HEADERS)
    response = HttpResponse(data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="source-registry-list.xlsx"'
    return response


def category(suffix):
    name = (suffix or "").lower()
    for key, extensions in EXTENSIONS.items():
        if name in extensions:
            return key
    return "other"


def score(row, terms):
    filename = Path(row["display_path"]).name.casefold()
    directory = str(Path(row["display_path"]).parent).casefold()
    joined = " ".join(terms)
    if joined in filename:
        return 0 if filename.startswith(joined) else 1
    if all(term in filename for term in terms):
        return 2
    if any(term in filename for term in terms):
        return 3
    return 4 if all(term in directory for term in terms) else 5


def directory_key(path):
    return hashlib.sha256(("directory\0" + str(path).casefold()).encode("utf-8")).hexdigest()


def unregistered_key(path):
    return hashlib.sha256(("unregistered-file\0" + str(path).casefold()).encode("utf-8")).hexdigest()


def unregistered_files(registered):
    """Read-only native-filesystem coverage for the administrator, no OCR or DB writes."""
    root = SOURCE_HOME.resolve()
    if not root.is_dir():
        return {}
    # No need to resolve and stat every registered path (thousands of files).
    # os.walk avoids pathlib's repeated allocations. Symlink directories are
    # not followed, and each *unregistered* original is resolved and checked
    # against the authorized source root before it can appear in the results.
    identity = lambda path: os.path.normcase(os.path.abspath(str(path)))
    known = {identity(row['display_path']) for row in registered}
    missing = {}
    for folder, _subdirs, filenames in os.walk(root, followlinks=False):
        for filename in filenames:
            candidate = Path(folder) / filename
            if identity(candidate) in known:
                continue
            try:
                path = candidate.resolve(strict=True)
            except OSError:
                continue
            if not path.is_file() or not path.is_relative_to(root):
                continue
            key = unregistered_key(path)
            missing[key] = dict(
                path=str(path), display_path=str(path), file_key=key,
                suffix=path.suffix.lower(), sha256="", can_open_locally=path.suffix.lower() in OPENABLE_SUFFIXES,
                registration_basis="unregistered", native_complete_rows=0, pdf_rows=0,
            )
            known.add(identity(candidate))
    return missing


def searchable_directories(actor, rows, terms=()):
    """Real folders for the admin; restricted users see only granted ancestors."""
    root = SOURCE_HOME.resolve()
    if not root.is_dir():
        return {}
    directories = {}
    if actor.is_superuser:
        # os.walk avoids stat() on every file while looking for folders.
        # For keyword searches, resolve only names that can actually match.
        def source_folders():
            for parent, foldernames, _filenames in os.walk(root, followlinks=False):
                for name in foldernames:
                    if not terms or all(term in name.casefold() for term in terms):
                        yield Path(parent) / name
        candidates = source_folders()
    else:
        def permitted_ancestors():
            for row in rows:
                directory = Path(row["display_path"]).parent
                while directory != root and directory.is_relative_to(root):
                    yield directory
                    directory = directory.parent
        candidates = permitted_ancestors()
    for path in candidates:
        if terms and not all(term in path.name.casefold() for term in terms):
            continue
        # Realpath containment also prevents symlink traversal outside source storage.
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            continue
        if resolved != root and resolved.is_relative_to(root) and resolved.is_dir():
            directories[directory_key(resolved)] = resolved
    return directories


def folder_results(directories, terms, rows):
    """Show folder matches themselves, not hundreds of their constituent files."""
    # Match directory names first, then count only those directories. String
    # ancestor traversal is much cheaper than tens of thousands of Path
    # objects / is_relative_to checks on Windows. Directory authorization has
    # already been established by searchable_directories.
    matches = [(key, path) for key, path in directories.items()
               if terms and all(term in path.name.casefold() for term in terms)]
    if not matches:
        return []
    root_name = os.path.normcase(str(SOURCE_HOME.resolve()))
    root_prefix = root_name + os.sep
    matched_paths = {os.path.normcase(str(path)): key for key, path in matches}
    counts = Counter()
    for row in rows:
        parent = os.path.dirname(os.path.normcase(os.path.abspath(row['display_path'])))
        while parent.startswith(root_prefix):
            key = matched_paths.get(parent)
            if key is not None:
                counts[key] += 1
            parent = os.path.dirname(parent)
    results = []
    for key, path in matches:
        registered_count = counts[key]
        results.append({
            "key": key, "name": display.filename(path), "path": str(path), "display_path":display.location(path),
            "registered_count": registered_count,
            "depth": len(path.parts),
        })
    results.sort(key=lambda item: (item["depth"], item["name"].casefold(), item["path"].casefold()))
    return results


def local_browser(request):
    from ipaddress import ip_address
    try:
        return ip_address(request.META.get("REMOTE_ADDR", "")).is_loopback and (
            request.get_host().split(":", 1)[0] in ("127.0.0.1", "localhost")
        )
    except ValueError:
        return False


@login_required
@require_GET
def index(request):
    authorize(request.user)
    q = request.GET.get("q", "").strip()[:150]
    kind = request.GET.get("kind", "").strip()
    if kind not in dict(KINDS):
        kind = ""
    state = request.GET.get("state", "")
    if state not in STATE_TESTS and state not in PENDING_LABELS:
        state = ""
    rows = navigation_ledger_rows(request.user)
    ledger_totals = {"coverage": sum(r["registration_basis"] == "coverage" for r in rows),
                     "database": sum(r["registration_basis"] == "database" for r in rows)}
    if request.user.is_superuser:
        rows.extend(unregistered_files(rows).values())
    counts = Counter(category(r["suffix"]) for r in rows)
    scoped_total = len(rows)
    content = content_hits(request.user, rows, q, kind) if q and not request.GET.get("folder") and request.GET.get("export") != "xlsx" else None

    folder_id = request.GET.get("folder", "")
    directories = searchable_directories(request.user, rows,
        () if folder_id else tuple(q.casefold().split())) if (q or folder_id) else {}
    selected_folder = None
    if folder_id:
        selected_folder = directories.get(folder_id)
        if selected_folder is None:
            raise Http404("目录不存在或当前账号无权限查看")
        # Opening a folder result shows its authorized files, not a second name search.
        q = ""

    folders = folder_results(directories, tuple(q.casefold().split()), rows) if q else []
    if selected_folder is not None:
        rows = [row for row in rows if Path(row["display_path"]).is_relative_to(selected_folder)]
    if kind:
        rows = [r for r in rows if category(r["suffix"]) == kind]
    if state in STATE_TESTS:
        rows = [r for r in rows if STATE_TESTS[state](r)]
    elif state:
        rows = [r for r in rows if r.get("pending_classification") == state]
    terms = tuple(q.casefold().split())
    if terms:
        rows = [
            row for row in rows
            if all(term in row["display_path"].casefold() for term in terms)
        ]
        rows.sort(key=lambda r: (score(r, terms), r["display_path"].casefold()))
    for row in rows:
        row["file_category"] = category(row["suffix"])
        row["file_name"] = display.filename(row["display_path"])
        row["source_dir"] = display.folder(row["display_path"])
        row["display_location"] = display.location(row["display_path"])
        describe(row)
    if request.GET.get("export") == "xlsx":
        # Only what this account can already see, with the filters applied.
        return export_rows(rows)

    folder_page = Paginator(folders, 30).get_page(request.GET.get("folder_page"))
    def folder_page_url(number):
        query = request.GET.copy()
        query["folder_page"] = str(number)
        return "?" + query.urlencode()
    return render(request, "workbench/business/contract_search.html", {
        "q": q, "kind": kind, "kinds": KINDS, "state": state,
        "states": [(v, label) for v, label, _ in STATES if v != "unregistered" or request.user.is_superuser],
        "classifications": PENDING_LABELS, "ledger_totals": ledger_totals,
        "scoped_total": scoped_total, "category_counts": dict(counts),
        "page": Paginator(rows, 40).get_page(request.GET.get("page")),
        "folder_page": folder_page, "folder_count": len(folders),
        "folder_previous_url": folder_page_url(folder_page.previous_page_number()) if folder_page.has_previous() else None,
        "folder_next_url": folder_page_url(folder_page.next_page_number()) if folder_page.has_next() else None,
        "selected_folder": selected_folder,
        "selected_folder_label":display.location(selected_folder) if selected_folder is not None else '',
        "can_open_folders": request.user.is_superuser,
        "content": content,
    })


def content_hits(user, rows, q, kind):
    """Passages inside the originals this account may see (the assistant's full-text index).

    None when the index has not been built, so the page simply shows name search as before.
    With document permissions a passage is document text, so the text (copy) action is required;
    the 文件库 page (document_views.content_hits) applies the same rule for scoped accounts.
    """
    from backend.assistant import passages
    if not passages.index_path().exists():
        return None
    by_sha = {}
    for row in rows:
        if row.get("sha256") and row.get("file_key") and row.get("registration_basis") != "unregistered":
            by_sha.setdefault(row["sha256"], row)
    allowed = passages.permitted_paths(user, list(by_sha.values()), ("copy",))
    suffixes = tuple(EXTENSIONS[kind]) if kind in EXTENSIONS else None
    hits, info = passages.search(q, allowed, suffixes=suffixes, limit=12)
    for hit in hits:
        row = by_sha[hit["sha"]]
        hit.update(file_key=row["file_key"], file_name=display.filename(hit["path"]), folder=display.folder(hit["path"]))
    from . import document_access
    if document_access.enabled():
        document_access.audit(user, "text_search", q=q, passages=len(hits))
    return {"hits": hits, "matched": info["matched_passages"]}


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
    """Open a registered original on this Windows desktop after checking its SHA256."""
    authorize(request.user)
    # Never let a remote browser cause server-side desktop applications to launch.
    if not local_browser(request):
        raise PermissionDenied("仅限本机打开文件")
    row = next((r for r in ledger_rows(request.user) if r["file_key"] == file_key), None)
    if row is None or row["suffix"].lower() not in OPENABLE_SUFFIXES:
        raise Http404("当前账号无此文件的访问权限")
    back = request.POST.get("return_to", "")
    if not (back.startswith("/contract-search/") and url_has_allowed_host_and_scheme(
        back, allowed_hosts={request.get_host()})):
        back = "/contract-search/"
    from .source_preview_views import verified
    try:
        # Always resolve to current project copies; never open the obsolete source directory.
        path = verified(Path(row["display_path"]), row["sha256"])
        token = native_open(path, row["sha256"])
        if wait_open_receipt(token):
            messages.success(request, "桌面助手已调用Windows打开原件：" + path.name)
        else:
            messages.info(request, "已提交打开原件请求，但尚未取得桌面执行回执：" + path.name)
    except (Http404, ValueError):
        messages.error(request, "文件不存在或与入库指纹不一致，无法打开。")
    except OSError as exc:
        messages.error(request, "无法交给Windows桌面助手：" + str(exc)[:160] + "。请在桌面PowerShell运行 .\\scripts\\workbench\\start-file-opener.ps1")
    return redirect(back)


@login_required
@require_POST
def open_folder(request, folder_key):
    authorize(request.user)
    # A Windows Explorer window reveals *all* directory contents, including
    # files outside a restricted user's SourceGrant ledger.
    if not request.user.is_superuser or not local_browser(request):
        raise PermissionDenied("仅本机管理员可打开完整原件文件夹")
    directories = searchable_directories(request.user, ())
    folder = directories.get(folder_key)
    if folder is None:
        raise Http404("文件夹不存在或未获授权")
    back = request.POST.get("return_to", "")
    if not (back.startswith("/contract-search/") and url_has_allowed_host_and_scheme(
        back, allowed_hosts={request.get_host()})):
        back = "/contract-search/"
    try:
        token = native_open_folder(folder)
        if wait_open_receipt(token):
            messages.success(request, "桌面助手已调用资源管理器打开文件夹：" + folder.name)
        else:
            messages.info(request, "打开请求已提交，但尚未确认桌面执行：" + folder.name)
    except OSError as exc:
        messages.error(request, "文件夹打开失败：" + str(exc)[:180])
    return redirect(back)


@login_required
@require_POST
def open_unregistered_file(request, file_key):
    authorize(request.user)
    if not request.user.is_superuser or not local_browser(request):
        raise PermissionDenied("仅本机管理员可打开未登记原件")
    # Check the actual source tree again on every request. Never accept a path
    # from the browser, and never broaden SourceGrant permissions for readers.
    missing = unregistered_files(ledger_rows(request.user))
    row = missing.get(file_key)
    if row is None or not row["can_open_locally"]:
        raise Http404("未找到可打开的原件")
    back = request.POST.get("return_to", "")
    if not (back.startswith("/contract-search/") and url_has_allowed_host_and_scheme(
        back, allowed_hosts={request.get_host()})):
        back = "/contract-search/"
    try:
        path = Path(row["display_path"]).resolve(strict=True)
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        token = native_open(path, sha)
        if wait_open_receipt(token):
            messages.success(request, "桌面助手已调用Windows打开原件：" + path.name)
        else:
            messages.info(request, "打开请求已提交，但尚未确认桌面执行：" + path.name)
    except OSError as exc:
        messages.error(request, "文件打开失败：" + str(exc)[:180])
    return redirect(back)
