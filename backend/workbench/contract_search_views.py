"""Name/path search for original source documents and their real folders.

File results retain SourceGrant scoping. Folder names for restricted users come
only from paths they are granted. Opening a complete Windows directory is
superuser-only because Explorer would expose other files in that directory.
No OCR, extraction, or change to the source files is performed.
"""
import hashlib
import os
from collections import Counter
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from backend.analysis.services import authorize
from backend.ingestion.source_paths import SOURCE_HOME
from .data_progress import OPENABLE_SUFFIXES, ledger_rows, navigation_ledger_rows
from .data_completion_views import native_open, native_open_folder, wait_open_receipt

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
            "key": key, "name": path.name, "path": str(path),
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
    rows = navigation_ledger_rows(request.user)
    if request.user.is_superuser:
        rows.extend(unregistered_files(rows).values())
    counts = Counter(category(r["suffix"]) for r in rows)
    scoped_total = len(rows)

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
    terms = tuple(q.casefold().split())
    if terms:
        rows = [
            row for row in rows
            if all(term in row["display_path"].casefold() for term in terms)
        ]
        rows.sort(key=lambda r: (score(r, terms), r["display_path"].casefold()))
    for row in rows:
        row["file_category"] = category(row["suffix"])
        row["file_name"] = Path(row["display_path"]).name
        row["source_dir"] = str(Path(row["display_path"]).parent)

    folder_page = Paginator(folders, 30).get_page(request.GET.get("folder_page"))
    def folder_page_url(number):
        query = request.GET.copy()
        query["folder_page"] = str(number)
        return "?" + query.urlencode()
    return render(request, "workbench/business/contract_search.html", {
        "q": q, "kind": kind, "kinds": KINDS,
        "scoped_total": scoped_total, "category_counts": dict(counts),
        "page": Paginator(rows, 40).get_page(request.GET.get("page")),
        "folder_page": folder_page, "folder_count": len(folders),
        "folder_previous_url": folder_page_url(folder_page.previous_page_number()) if folder_page.has_previous() else None,
        "folder_next_url": folder_page_url(folder_page.next_page_number()) if folder_page.has_next() else None,
        "selected_folder": selected_folder,
        "can_open_folders": request.user.is_superuser,
    })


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
