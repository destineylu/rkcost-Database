"""AI 助手 page: ask, read the answer with its sources, and turn chosen prices into a quote."""
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.db.models import Max, Min
from django.conf import settings
from django.http import Http404, JsonResponse, HttpResponseBadRequest
from django.utils import timezone
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from backend.analysis.services import authorize
from backend.assistant import agent
from backend.assistant import config as assistant_config
from backend.core.models import AssistantTurn, AssistantPreference, AssistantFeedback, AuditEvent
from backend.ingestion.storage import IngestionError
from backend.ingestion.unified_prices import unified_queryset
from backend.quotation import services as quotes
from backend.quotation.models import QuoteDraft
from backend.quotation.services import quantity_value

from .unified_price_views import pdf_scope

EXAMPLES = (
    '石膏板吊顶近三年的历史单价是多少？不同项目差别大吗，为什么？',
    'A座8层约50㎡办公室装修恢复：拆除吊顶、新做石膏板吊顶、墙面乳胶漆、LED筒灯50套，给出报价草稿',
    '比较不同供应商的防火门单价，找出偏高或重复的记录',
    '读一下 B座水景设备维保合同，提取供应商、金额、期限和付款条件',
)


def conversations(actor):
    rows = (AssistantTurn.objects.filter(owner=actor).values('conversation')
            .annotate(started=Min('created_at'), last=Max('created_at')).order_by('-last')[:20])
    firsts = {t.conversation: t.question for t in AssistantTurn.objects.filter(owner=actor, conversation__in=[r['conversation'] for r in rows]).order_by('created_at')
              if t.conversation}
    return [{'id': r['conversation'], 'title': firsts.get(r['conversation'], '')[:40], 'last': r['last']} for r in rows]


@login_required
@require_http_methods(['GET', 'POST'])
def index(request, conversation=None):
    authorize(request.user)
    error = None
    if request.method == 'POST':
        try:
            turn = agent.start(request.user, request.POST.get('question', ''), conversation=conversation,
                               model_choice=request.POST.get('model_choice', 'auto'), workflow=request.POST.get('workflow', ''))
            launch(request, turn)
            return redirect(reverse('workbench:assistant_conversation', args=[turn.conversation]) + f'#turn-{turn.pk}')
        except ValidationError as exc:
            error = '；'.join(exc.messages)
    turns = [agent.recover(t) for t in AssistantTurn.objects.filter(owner=request.user, conversation=conversation).order_by('created_at')] if conversation else []
    settings_ = assistant_config.current()
    from backend.assistant import memory, workflows
    preferences = AssistantPreference.objects.filter(owner=request.user).first()
    saved_values = preferences.values if preferences and preferences.enabled else dict(memory.DEFAULTS)
    return render(request, 'workbench/assistant/index.html', {
        'turns': turns, 'conversation': conversation, 'conversations': conversations(request.user), 'issue': error,
        'examples': EXAMPLES, 'settings': settings_, 'scope_label': assistant_config.SCOPES[settings_['assistant_data_scope']],
        'quotes': QuoteDraft.objects.filter(owner=request.user).order_by('-updated_at')[:20], 'request_key': uuid.uuid4(),
        'question': request.POST.get('question', '') if error else request.GET.get('q', ''),
        'workflows': [(key, label, detail) for key, (label, detail) in workflows.CATALOG.items()],
        'memory_enabled': bool(preferences and preferences.enabled), 'memory_values': saved_values,
        'last_workflow': saved_values.get('last_workflow', ''),
        'model_choice': request.POST.get('model_choice', 'auto')}, status=400 if error else 200)


def launch(request, turn):
    """The answer is produced in the background so the page can show progress; tests run it inline."""
    if getattr(settings, 'ASSISTANT_RUN_INLINE', False):
        agent.run(turn, allowed_pdf=pdf_scope(request), stream=False)
    else:
        agent.run_in_background(turn, pdf_scope(request))


@login_required
def status(request, turn_id):
    """Live progress for the page: events so far, the answer as it streams, and the final state."""
    turn = agent.recover(get_object_or_404(AssistantTurn, pk=turn_id, owner=request.user))
    progress = turn.progress or {}
    elapsed = (timezone.now() - turn.created_at).total_seconds() if turn.status in ('running', 'cancelling') else turn.elapsed_seconds
    return JsonResponse({'status': turn.status, 'events': progress.get('events', [])[-40:], 'partial': progress.get('partial', ''),
                         'elapsed': round(elapsed, 1), 'error': turn.error})


@login_required
@require_POST
def cancel(request, turn_id):
    turn = get_object_or_404(AssistantTurn, pk=turn_id, owner=request.user)
    # Cancelled at once for the person; the background run notices and throws its result away.
    if AssistantTurn.objects.filter(pk=turn.pk, status__in=('running', 'cancelling')).update(status='cancelled', error='已取消', updated_at=timezone.now()):
        AssistantTurn.objects.filter(pk=turn.pk).update(progress={**(turn.progress or {}), 'partial': ''})
    messages.info(request, '已取消。可以修改问题后重新提问，或点“重试”。')
    return redirect(reverse('workbench:assistant_conversation', args=[turn.conversation]) + f'#turn-{turn.pk}')


@login_required
@require_POST
def retry(request, turn_id):
    """Asks a failed or cancelled question again in the same conversation."""
    old = agent.recover(get_object_or_404(AssistantTurn, pk=turn_id, owner=request.user))
    back = reverse('workbench:assistant_conversation', args=[old.conversation])
    try:
        if old.status not in ('failed', 'cancelled'):
            raise ValidationError('只有未完成或已取消的问题可以重试')
        turn = agent.start(request.user, old.question, conversation=old.conversation)
        launch(request, turn)
        return redirect(back + f'#turn-{turn.pk}')
    except ValidationError as exc:
        messages.error(request, '；'.join(exc.messages))
        return redirect(back)


@login_required
@require_POST
def save_preferences(request):
    """User-controlled, enumerated style preference; no AI fact extraction."""
    from backend.assistant import memory
    authorize(request.user)
    action = request.POST.get('action', 'save')
    if action == 'clear':
        AssistantPreference.objects.filter(owner=request.user).delete()
        messages.success(request, 'AI 表达偏好已清除。')
    elif action == 'save':
        try:
            values = memory.validate(request.POST)
        except ValidationError as exc:
            return HttpResponseBadRequest('；'.join(exc.messages))
        previous = AssistantPreference.objects.filter(owner=request.user).first()
        if previous and previous.enabled and previous.values.get('last_workflow'):
            values['last_workflow'] = previous.values['last_workflow']
        AssistantPreference.objects.update_or_create(
            owner=request.user,
            defaults={'enabled': request.POST.get('enabled') == 'yes', 'values': values})
        messages.success(request, '偏好已保存；不会自动记忆合同、价格或审批事实。')
    else:
        return HttpResponseBadRequest('无效偏好操作')
    target = request.POST.get('next') or ''
    return redirect(target if target.startswith('/assistant/') and not target.startswith('//') else reverse('workbench:assistant'))


@login_required
@require_POST
def feedback(request, turn_id):
    """Feedback belongs to the turn owner and never trains or changes any price."""
    authorize(request.user)
    turn = get_object_or_404(AssistantTurn, pk=turn_id, owner=request.user, status='done')
    from . import document_access
    if document_access.enabled() and (turn.progress or {}).get('document_rights') != document_access.fingerprint(request.user):
        raise PermissionDenied('资料授权发生变化，不能在旧回答上继续操作')
    rating = request.POST.get('rating', '')
    if rating not in ('helpful', 'incorrect'):
        return HttpResponseBadRequest('请选择有用或不准确')
    raw_note = request.POST.get('note', '')
    if len(raw_note) > 500:
        return HttpResponseBadRequest('反馈说明最多 500 字')
    note = raw_note.strip()
    AssistantFeedback.objects.update_or_create(
        turn=turn, defaults={'owner': request.user, 'rating': rating, 'note': note,
                             'review_status': 'pending', 'resolution': '',
                             'reviewed_by': None, 'reviewed_at': None})
    AuditEvent.objects.create(
        actor=request.user, operation='assistant.feedback',
        entity_type='AssistantTurn', entity_id=turn.pk,
        idempotency_key=uuid.uuid4(), payload={'rating': rating, 'has_note': bool(note)})
    messages.success(request, '反馈已保存，进入质量回顾，不会自动修改业务数据。')
    return redirect(reverse('workbench:assistant_conversation', args=[turn.conversation]) + f'#turn-{turn.pk}')


@login_required
def quality(request):
    """Administrator-only evaluation queue; does not auto-update source facts."""
    from .integration_admin_views import require_admin
    from django.core.paginator import Paginator
    from django.db.models import Count, Avg
    require_admin(request.user)
    counts = dict(AssistantFeedback.objects.values_list('rating').annotate(n=Count('id')))
    review_filter = request.GET.get('state', 'pending')
    if review_filter not in ('pending', 'resolved', 'regression', 'all'):
        review_filter = 'pending'
    latest = AssistantFeedback.objects.filter(rating='incorrect').select_related('turn', 'owner')
    if review_filter != 'all':
        latest = latest.filter(review_status=review_filter)
    latest = latest.order_by('-updated_at')
    average = AssistantTurn.objects.filter(status='done').aggregate(avg=Avg('elapsed_seconds'))['avg']
    return render(request, 'workbench/assistant/quality.html', {
        'good': counts.get('helpful', 0), 'bad': counts.get('incorrect', 0),
        'average_seconds': round(average or 0, 1), 'evaluated': sum(counts.values()),
        'page': Paginator(latest, 30).get_page(request.GET.get('page')),
        'review_filter': review_filter, 'nav': 'system_settings'})


@login_required
@require_POST
def quality_review(request, feedback_id):
    """Human classification of feedback; never edits the cited source or answer."""
    from .integration_admin_views import require_admin
    require_admin(request.user)
    item = get_object_or_404(AssistantFeedback, pk=feedback_id)
    state = request.POST.get('state')
    if state not in ('pending', 'resolved', 'regression'):
        return HttpResponseBadRequest('无效复核结果')
    resolution = request.POST.get('resolution', '').strip()
    if len(resolution) > 300:
        return HttpResponseBadRequest('复核说明最多300字')
    item.review_status = state
    item.resolution = resolution
    item.reviewed_by = request.user if state != 'pending' else None
    item.reviewed_at = timezone.now() if state != 'pending' else None
    item.save(update_fields=['review_status', 'resolution', 'reviewed_by', 'reviewed_at', 'updated_at'])
    AuditEvent.objects.create(actor=request.user, operation='assistant.feedback_review',
        entity_type='AssistantTurn', entity_id=item.turn_id, idempotency_key=uuid.uuid4(),
        payload={'review_status': state, 'has_resolution': bool(resolution)})
    messages.success(request, '质量复核已记录。业务原件和模型回答未被修改。')
    return redirect('workbench:assistant_quality')


@login_required
@require_POST
def to_quote(request, turn_id):
    """The prices a person ticked become quote lines, marked as unapproved historical references."""
    authorize(request.user)
    turn = get_object_or_404(AssistantTurn, pk=turn_id, owner=request.user)
    offered = {c['id']: c for c in turn.result.get('choices', [])} | {r['id']: {'id': r['id'], 'quantity': ''} for r in turn.result.get('rows', [])}
    selected = [s for s in dict.fromkeys(request.POST.getlist('selection')) if s in offered]
    back = reverse('workbench:assistant_conversation', args=[turn.conversation]) + f'#turn-{turn.pk}'
    try:
        if not selected:
            raise ValidationError('请至少勾选一条价格')
        if any(s.startswith('PDF:') for s in selected):
            raise ValidationError('PDF 识别记录只能追溯原件，不能用于报价')
        records = []
        for selection in selected:
            kind, rid = selection.split(':', 1)
            record = unified_queryset({'kind': kind, 'record': rid}, allowed_pdf=pdf_scope(request)).first()
            if not record:
                raise ValidationError('所选价格不可访问或已被折叠：' + selection)
            if not (record.get('unit_value') or '').strip():
                # Some source rows have no unit; the person states it, and the line records that they did.
                unit = request.POST.get('unit-' + selection, '').strip()[:20]
                if not unit:
                    raise ValidationError(f"“{record.get('item') or selection}”的原记录没有计量单位，请在表格中填写单位后再生成报价")
                record = {**record, 'unit_value': unit, 'unit_supplied_by_user': True}
            records.append(record)
        with transaction.atomic():
            target = request.POST.get('quote', 'new')
            if target == 'new':
                quote = quotes.create(request.user, request.POST.get('name', '').strip() or turn.question[:60])
            else:
                quote = quotes.owned(request.user, target)
            quote = quotes.reference_candidates(request.user, quote.pk, quote.version, records, str(uuid.uuid4()), acknowledged=True)
            # Quantities the person entered (or the assistant took from the question) go onto the new lines.
            wanted = {}
            for selection in selected:
                raw = request.POST.get('qty-' + selection, '').strip()
                if raw:
                    if quantity_value(raw) is None:
                        raise ValidationError(f'工程量“{raw}”不是有效数字')
                    wanted['REFERENCE:' + selection] = raw
            if wanted:
                edits = {str(line.id): {'quantity': wanted.get(line.reference_snapshot.get('candidate_id'), '' if line.quantity is None else str(line.quantity)),
                                        'discipline': line.discipline} for line in quote.lines.order_by('created_at', 'id')}
                quote = quotes.edit(request.user, quote.pk, quote.version, edits)
    except (ValidationError, IngestionError, ValueError) as exc:
        messages.error(request, '；'.join(getattr(exc, 'messages', [str(exc)])).replace('quotation:', ''))
        return redirect(back)
    messages.success(request, f'已把 {len(selected)} 条历史价格加入报价，标注为“人工参考，未批准”。请核对工程量后导出。')
    return redirect('workbench:quote_detail', quote_id=quote.pk)


@login_required
def record(request, record_id):
    """Opens a cited price record on its source page."""
    kind, _, rid = record_id.partition(':')
    try:
        uuid.UUID(rid)
    except ValueError:
        raise Http404('记录编号无效')
    if kind not in ('NATIVE', 'PARTIAL', 'EXCEL', 'PDF'):
        raise Http404('记录类型无效')
    return redirect(f'/prices/unified/{kind}/{rid}/')


@login_required
def log(request):
    """Every assistant call: who asked, what was sent, which tools ran. Administrators see all users."""
    from django.core.paginator import Paginator
    turns = AssistantTurn.objects.select_related('owner').order_by('-created_at')
    if not request.user.is_superuser:
        turns = turns.filter(owner=request.user)
        from . import document_access
        if document_access.enabled():
            turns=turns.filter(progress__document_rights=document_access.fingerprint(request.user))
    selected = None
    if request.GET.get('turn'):
        selected = get_object_or_404(turns, pk=request.GET['turn'])
    return render(request, 'workbench/assistant/log.html', {'page': Paginator(turns, 30).get_page(request.GET.get('page')), 'selected': selected})
