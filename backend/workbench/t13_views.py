from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render, redirect
from django.views.decorators.http import require_GET, require_POST
from backend.ingestion.storage import IngestionError
from backend.t13 import match
from backend.t12 import create_gap_draft
from backend.t15 import reference
from backend.t16 import compare
from backend.core.models import T12Request, T12RequestRevision


@require_GET
@login_required
def index(request, request_id):
    try:
        raw_revision = request.GET.get('revision')
        revision = int(raw_revision) if raw_revision else None
        if request.GET.get('comparability') == '1':
            result = compare(request.user, request_id, revision=revision)
        elif request.GET.get('reference') == '1':
            result = reference(request.user, request_id, revision=revision)
        else:
            result = match(request.user, request_id, revision=revision)
    except ValueError as exc:
        if str(exc).startswith('T15 '):
            return render(request, 'workbench/error.html', {'message': str(exc)}, status=400)
        raise Http404
    except (TypeError, T12Request.DoesNotExist, T12RequestRevision.DoesNotExist):
        raise Http404
    except IngestionError:
        return render(request, 'workbench/error.html', {'message': '当前需求或历史资料不可访问。'}, status=404)
    return render(request, 'workbench/t13_matching.html', {'nav': 'requests', 'result': result})


@require_POST
@login_required
def handoff(request, request_id):
    try:
        revision = int(request.POST.get('base_revision', ''))
        base_hash = request.POST.get('base_snapshot_sha256', '')
        # Recompute T16 before accepting the browser's handoff request.
        result = compare(request.user, request_id, revision=revision)
        if not any(g['category'] == 'REQUEST_EDITABLE' for g in result.get('handoff_gaps', [])):
            raise ValueError('t16_5_no_request_gap')
        draft = create_gap_draft(request.user, request_id, revision, base_hash)
    except (ValueError, TypeError, T12Request.DoesNotExist, T12RequestRevision.DoesNotExist, IngestionError):
        raise Http404
    return redirect('workbench:t12_edit', request_id=request_id)
