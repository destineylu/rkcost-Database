"""Read-only discovery over authorized occurrences, never the server filesystem."""
import ntpath
from functools import lru_cache
from urllib.parse import urlencode
from django.http import Http404
from django.urls import reverse
from django.utils.crypto import salted_hmac
from . import document_access as access, document_display as display
from .data_progress import ledger_rows
from .contract_search_views import KINDS, STATES, STATE_TESTS, category, describe


def folder_key(path):
    # IDs never authorize access: resolve against the fresh authorized tree.
    return salted_hmac('document-library-folder-v1', path.casefold()).hexdigest()


def contract_labels(user, occurrences, canonical_path):
    """Only fully authorized contracts contribute searchable names/numbers."""
    from .document_business import allowed_contracts, contract_sources
    visible_ids = {o.pk for o in occurrences}
    labels = {}
    for contract in allowed_contracts(user, 'search'):
        label = ' · '.join(filter(None, [contract.business_number, contract.name]))
        if contract.supplier_contract_id:
            label += ' · ' + contract.supplier_contract.contract_number
        for occurrence in contract_sources(contract):
            if occurrence.pk in visible_ids:
                labels.setdefault(occurrence.pk, []).append(label)
    # Historical contract identities also exist without a formal ContractVersion.
    # Join by path AND hash; every declared source must be search-authorized.
    from backend.suppliers.history import visible
    by_identity = {(canonical_path(o.original_path), o.asset.sha256): o for o in occurrences}
    for row in visible(user).exclude(state__in=('excluded', 'income')):
        matched = [by_identity.get((canonical_path(s.get('path', '')), s.get('sha256'))) for s in row.sources]
        if not matched or any(o is None for o in matched):
            continue
        label = ' · '.join(filter(None, [row.code, str(row.facts.get('contract_number') or ''), row.title]))
        for occurrence in matched:
            if label not in labels.setdefault(occurrence.pk, []):
                labels[occurrence.pk].append(label)
    return labels


def discover(request, policy):
    query = request.GET.get('q', '').strip()[:150]
    terms = query.casefold().split()
    kind = request.GET.get('kind', '')
    state = request.GET.get('state', '')
    project = request.GET.get('project', '')
    selected = request.GET.get('folder', '')
    occurrences = list(policy.occurrences('search').order_by('original_path', 'pk'))
    # These memoized values live only for the current authorized request.
    canonical_path = lru_cache(maxsize=None)(access.canonical_path)
    directory_key = lru_cache(maxsize=None)(folder_key)
    labels = contract_labels(request.user, occurrences, canonical_path)
    metadata = {(canonical_path(r['path']), r['sha256']): r
                for r in ledger_rows(request.user)}
    projects, directories = {}, {}
    for item in occurrences:
        item.display_name = display.filename(item.original_path)
        item.display_folder = display.folder(item.original_path)
        item.project_name = item.cluster.name if item.cluster_id else '未关联项目'
        if item.cluster_id:
            projects[str(item.cluster_id)] = item.project_name
        item.contract_labels = labels.get(item.pk, [])
        item.library_kind = category(ntpath.splitext(item.display_name)[1])
        item.library_status = describe(dict(metadata.get((canonical_path(item.original_path), item.asset.sha256), {})))
        parts = item.display_folder.split('/') if item.display_folder else []
        item.library_ancestors = ['/'.join(parts[:n]) for n in range(1, len(parts)+1)]
        if selected:
            for path in item.library_ancestors:
                directories.setdefault(directory_key(path), path)
    if selected and selected not in directories:
        raise Http404('目录不存在或未获授权')
    current = directories.get(selected, '')
    params = {'q':query, 'kind':kind, 'state':state, 'project':project, 'folder':selected}
    library_url = reverse('workbench:document_library')

    def url(**changes):
        values = {**params, **changes}
        return library_url + '?' + urlencode({k:v for k,v in values.items() if v})
    filtered = []
    for item in occurrences:
        if project and str(item.cluster_id) != project:
            continue
        if kind and item.library_kind != kind:
            continue
        if state and (state not in STATE_TESTS or not STATE_TESTS[state](item.library_status)):
            continue
        if current and current not in item.library_ancestors:
            continue
        filtered.append(item)
    folders = {}
    for item in filtered:
        for path in item.library_ancestors:
            if current and not path.startswith(current + '/'):
                continue
            if terms:
                if not all(term in ntpath.basename(path).casefold() for term in terms):
                    continue
            elif ntpath.dirname(path).replace('\\', '/') != current:
                continue
            key = directory_key(path)
            if key not in folders:
                folders[key] = {'key':key, 'name':ntpath.basename(path), 'path':path,
                                'count':0, 'url':url(folder=key, q='')}
            folders[key]['count'] += 1
    files = []
    for item in filtered:
        text = ' '.join([item.display_name, item.display_folder, item.project_name, *item.contract_labels]).casefold()
        if terms and not all(term in text for term in terms):
            continue
        if not terms and current and item.display_folder != current:
            continue
        item.can_preview = policy.allows('preview', item)
        item.can_download = policy.allows('download', item)
        files.append(item)
    breadcrumbs = []
    parts = current.split('/') if current else []
    for n in range(1, len(parts)+1):
        path = '/'.join(parts[:n])
        breadcrumbs.append({'name':parts[n-1], 'url':url(folder=directory_key(path), q='')})
    parent = '/'.join(parts[:-1])
    return {'q':query, 'kind':kind, 'state':state, 'project':project, 'folder':selected,
        'kinds':KINDS, 'states':STATES, 'projects':sorted(projects.items(), key=lambda p:p[1]),
        'folders':sorted(folders.values(), key=lambda f:f['path'].casefold()), 'files':files,
        'content_scope':filtered, 'current_folder':current, 'breadcrumbs':breadcrumbs,
        'root_url':url(folder='', q=''), 'parent_url':url(folder=directory_key(parent) if parent else '', q='') if current else '',
        'page_query':url().split('?',1)[1]}
