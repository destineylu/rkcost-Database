"""AI 助手 page: ask, read the answer with its sources, and turn chosen prices into a quote."""
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Min
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from backend.analysis.services import authorize
from backend.assistant import agent
from backend.assistant import config as assistant_config
from backend.core.models import AssistantTurn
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
            turn = agent.ask(request.user, request.POST.get('question', ''), conversation=conversation, allowed_pdf=pdf_scope(request))
            return redirect(reverse('workbench:assistant_conversation', args=[turn.conversation]) + f'#turn-{turn.pk}')
        except ValidationError as exc:
            error = '；'.join(exc.messages)
    turns = list(AssistantTurn.objects.filter(owner=request.user, conversation=conversation).order_by('created_at')) if conversation else []
    settings_ = assistant_config.current()
    return render(request, 'workbench/assistant/index.html', {
        'turns': turns, 'conversation': conversation, 'conversations': conversations(request.user), 'issue': error,
        'examples': EXAMPLES, 'settings': settings_, 'scope_label': assistant_config.SCOPES[settings_['assistant_data_scope']],
        'quotes': QuoteDraft.objects.filter(owner=request.user).order_by('-updated_at')[:20], 'request_key': uuid.uuid4(),
        'question': request.POST.get('question', '') if error else request.GET.get('q', '')}, status=400 if error else 200)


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
    selected = None
    if request.GET.get('turn'):
        selected = get_object_or_404(turns, pk=request.GET['turn'])
    return render(request, 'workbench/assistant/log.html', {'page': Paginator(turns, 30).get_page(request.GET.get('page')), 'selected': selected})
