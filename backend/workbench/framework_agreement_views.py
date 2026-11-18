from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET
from . import framework_agreements


def _authorize(user):
    if not user.has_perm('core.view_business_settlement'):
        raise PermissionDenied('需要正式结算查询权限')


@login_required
@require_GET
def index(request):
    _authorize(request.user)
    agreements = scoped_agreements(request.user)
    q = request.GET.get('q', '').strip()[:80]
    if q:
        agreements = [a for a in agreements if q.casefold() in a['name'].casefold()
                      or any(q.casefold() in f['name'].casefold() for f in a['files'])]
    totals = {'agreements': len(agreements), 'with_price': sum(1 for a in agreements if a['price_files']),
              'ingested': sum(1 for a in agreements if a['ingested_price_files']),
              'rows': sum(a['ingested_rows'] for a in agreements)}
    return render(request, 'workbench/business/framework_agreements.html', {
        'agreements': agreements, 'totals': totals, 'q': q, 'root': framework_agreements.root(),
        'available': framework_agreements.root().is_dir(), 'nav': 'framework'})


@login_required
@require_GET
def detail(request, key):
    _authorize(request.user)
    agreement = next((a for a in scoped_agreements(request.user) if a["key"]==key),None)
    if agreement is None:
        raise Http404
    listed = [f['relative'] for f in agreement['price_files']]
    selected = request.GET.get('file') or (listed[0] if listed else '')
    if selected not in listed:
        selected = ''
    from . import document_access as access
    secure=access.enabled() and not access.is_admin(request.user)
    selected_file=next((f for f in agreement['files'] if f['relative']==selected),None)
    sheets = framework_agreements.preview(agreement, selected) if selected and not secure else None
    return render(request, 'workbench/business/framework_agreement_detail.html', {
        'agreement': agreement, 'selected': selected, 'sheets': sheets, 'nav': 'framework','scoped_agreement':secure,'selected_file':selected_file})


def scoped_agreements(user):
    """Project package names and counts only through independently authorized files."""
    from pathlib import Path
    from . import document_access as access
    agreements=framework_agreements.scan()
    if not access.enabled() or access.is_admin(user):return agreements
    visible={(access.canonical_path(o.original_path),o.asset.sha256):o for o in access.Policy(user).occurrences('search')}
    rows=[]
    for agreement in agreements:
        files=[]
        for item in agreement['files']:
            path=framework_agreements.root()/agreement['name']/item['relative']
            occurrence=visible.get((access.canonical_path(str(path)),framework_agreements.file_sha(path)))
            if not occurrence:continue
            item=dict(item,occurrence_id=occurrence.pk)
            if item.get('source_id'):
                from backend.core.models import NativeExcelSource
                source=NativeExcelSource.objects.get(pk=item['source_id'])
                if (access.canonical_path(str(Path(source.original_root)/source.relative_path)),source.source_sha256) not in visible:
                    item.update(source_id=None,ingested=False,ingested_rows=0)
            files.append(item)
        if not files:continue
        prices=[f for f in files if f['kind']=='price']
        rows.append(dict(agreement,files=files,file_count=len(files),price_files=prices,
            price_doc_count=sum(f['kind']=='price_doc' for f in files),contract_count=sum(f['kind']=='contract' for f in files),
            ingested_price_files=sum(bool(f.get('ingested')) for f in prices),ingested_rows=sum(f.get('ingested_rows',0) for f in prices)))
    return rows
