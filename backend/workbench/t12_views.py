import json
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST
from backend.t12 import create_request, create_manual_request, owned_request, revise_request
from backend.t16 import compare


def _revision(actor, request_id):
    try:
        req = owned_request(actor, request_id)
    except Exception:
        raise Http404
    return req, req.revisions.order_by('-revision').first()


@login_required
@require_GET
def index(request):
    return render(request, 'workbench/t12_new.html', {'nav': 'requests'})


@login_required
@require_POST
def create(request):
    try:
        req, _ = create_request(request.user, request.POST.get('raw_text', ''))
    except ValueError:
        return render(request, 'workbench/t12_new.html', {'nav': 'requests', 'error': '请输入明确的需求描述。'}, status=400)
    return redirect('workbench:t12_edit', request_id=req.id)


@login_required
@require_POST
def manual_create(request):
    req, _ = create_manual_request(request.user)
    return redirect('workbench:t12_edit', request_id=req.id)


@login_required
@require_GET
def edit(request, request_id):
    req, rev = _revision(request.user, request_id)
    handoff_gaps = []
    ancestor = rev
    while ancestor and ancestor.state != 'confirmed':
        ancestor = ancestor.supersedes
    if rev and rev.state == 'draft' and ancestor and ancestor.state == 'confirmed':
        try:
            handoff_gaps = compare(request.user, request_id, revision=ancestor.revision).get('handoff_gaps', [])
        except Exception:
            handoff_gaps = []
    return render(request, 'workbench/t12_edit.html', {'nav': 'requests', 'request': req, 'revision': rev,
        'snapshot_json': json.dumps(rev.snapshot, ensure_ascii=False, indent=2), 'handoff_gaps': handoff_gaps})


@login_required
@require_POST
def save(request, request_id):
    req, _ = _revision(request.user, request_id)
    try:
        snapshot = json.loads(request.POST.get('snapshot', '{}'))
        revise_request(request.user, req.id, snapshot, confirm=request.POST.get('action') == 'confirm')
    except (ValueError, TypeError, json.JSONDecodeError):
        return redirect('workbench:t12_edit', request_id=req.id)
    return redirect('workbench:t12_edit', request_id=req.id)
