"""资料中心: one upload entry and one list of things that need a person."""
import collections
import re
from django.db import transaction
import uuid
from django.db.models import Count
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from backend.core.models import NativeExcelPriceCandidate, NativeExcelSource
from backend.suppliers import master_data
from backend.suppliers.models import BusinessMasterCandidate
from backend.suppliers.spreadsheet_import import KIND_LABELS, batch_allowed, detect_kind, import_file

LEDGER_LABELS = dict(KIND_LABELS)
PARSE_PROBLEMS = {'NO_SAFE_PRICED_ROWS': '没有识别出价格行，可能不是价格表或表头特殊'}


@login_required
@require_http_methods(['GET', 'POST'])
def upload(request):
    """Price lists and ledgers go in through the same form; the file's header row decides which."""
    if not (request.user.has_perm('core.add_nativeexcelsource') or request.user.has_perm('suppliers.add_suppliercontract')):
        raise PermissionDenied('需要资料上传权限')
    from .runtime_config import current
    from .unified_price_views import save_price_files
    config = current(); batch_limit = config.get('upload_batch_limit', 30); file_mb = config.get('upload_file_mb', 40)
    results, ledgers, error = [], [], None
    if request.method == 'POST':
        files = request.FILES.getlist('files')
        documents = [f for f in files if f.name.lower().endswith(DOCUMENT_SUFFIXES)]
        files = [f for f in files if f not in documents]
        if documents:
            ledgers.extend(register_documents(request.user, documents))
        kinds = [detect_kind(f) for f in files]
        prices = [f for f, kind in zip(files, kinds) if not kind]
        if prices and request.user.has_perm('core.add_nativeexcelsource'):
            results = save_price_files(request, prices, batch_limit, file_mb)
            for result in results:
                if result.get('source'):
                    result['ask_url'] = ask_about(result['source'], result['name'])
        elif prices:
            error = '当前账号不能上传价格表'
        for upload_file, kind in zip(files, kinds):
            if not kind:
                continue
            if not batch_allowed(request.user):
                ledgers.append({'name': upload_file.name, 'kind': '台账（' + LEDGER_LABELS[kind] + '）', 'status': '未导入：限定供应商范围的账号不能执行跨供应商批量导入', 'failed': True})
                continue
            try:
                outcome = import_file(upload_file, kind, request.user)
                ledgers.append({'name': upload_file.name, 'kind': '台账（' + LEDGER_LABELS[kind] + '）', 'status': f"新增 {outcome['created']} 条，原有记录未覆盖"})
            except Exception as exc:
                ledgers.append({'name': upload_file.name, 'kind': '台账（' + LEDGER_LABELS[kind] + '）', 'status': '未导入：' + str(exc)[:180], 'failed': True})
        if not files and not documents:
            error = '请选择要上传的文件'
    return render(request, 'workbench/intake_upload.html', {'results': results, 'ledgers': ledgers, 'error': error, 'ledger_kinds': KIND_LABELS,
                                                             'batch_limit': batch_limit, 'file_mb': file_mb})


DOCUMENT_SUFFIXES = ('.doc', '.docx', '.pdf')


def register_documents(actor, documents):
    """Contracts uploaded as Word/PDF: kept as originals and read into a contract candidate for 待处理."""
    import hashlib
    from pathlib import Path
    from django.conf import settings
    from backend.core.validation import canonical_digest
    from backend.suppliers import candidate_extract
    root = Path(settings.WORKBENCH_ROOT) / 'native-uploads' / 'documents'
    root.mkdir(parents=True, exist_ok=True)
    output = []
    for upload in documents:
        if upload.size > 40 * 1024 * 1024:
            output.append({'name': upload.name, 'kind': '合同文件', 'status': '未保存：文件超过40MB', 'failed': True})
            continue
        data = upload.read()
        sha = hashlib.sha256(data).hexdigest()
        path = root / (sha + Path(upload.name).suffix.lower())
        if not path.exists():
            path.write_bytes(data)
        key = hashlib.sha256(('UPLOAD-DOCUMENT|' + sha).encode()).hexdigest()
        if BusinessMasterCandidate.objects.filter(source_key=key).exists():
            output.append({'name': upload.name, 'kind': '合同文件', 'status': '同一文件已上传过，沿用原记录'})
            continue
        if path.suffix == '.pdf':
            observed, state = pdf_observations(path), 'PDF_TEXT_LAYER'
        else:
            observed, state = candidate_extract.document_observations(path)
        title = Path(upload.name).stem[:200]
        payload = {'package': 'upload::' + title, 'title': title, 'technical_only': False, 'rule_version': candidate_extract.VERSION,
                   'uploaded_by': actor.pk, 'original_filename': upload.name,
                   'sources': [{'path': str(path), 'sha256': sha, 'bytes': len(data), 'extension': path.suffix, 'observation_state': state}],
                   'supplier_names': [{**o, 'source_path': str(path), 'source_sha256': sha} for o in observed['supplier_names']],
                   'dates': [{**o, 'source_path': str(path), 'source_sha256': sha} for o in observed['dates']],
                   'amounts': [{**o, 'source_path': str(path), 'source_sha256': sha} for o in observed['amounts']],
                   'contract_codes': sorted({m.group(0) for m in candidate_extract.CODE.finditer(upload.name)})}
        candidate = BusinessMasterCandidate.objects.create(kind='contract', title=title, source_key=key, payload=payload,
                                                           snapshot_sha256=canonical_digest(payload))
        found = master_data.propose(candidate)
        facts = '、'.join(label for label, field in (('供应商', 'supplier_name'), ('合同编号', 'contract_number'), ('金额', 'amount'), ('日期', 'signed_date')) if found[field])
        output.append({'name': upload.name, 'kind': '合同文件', 'status': f"已登记为合同候选，识别出{facts or '的信息不足'}；到待处理核对后入台账"})
    return output


def pdf_observations(path):
    """Text layer only, no OCR; a scanned PDF simply yields nothing."""
    from backend.suppliers import candidate_extract
    result = {'supplier_names': [], 'dates': [], 'amounts': []}
    try:
        import pypdfium2
        document = pypdfium2.PdfDocument(str(path))
        try:
            for index in range(min(len(document), 30)):
                found = candidate_extract.observe_text(document[index].get_textpage().get_text_range(), {'kind': 'pdf', 'page': index + 1}, 'PDF_TEXT_LAYER')
                for key in result:
                    result[key] += found[key]
        finally:
            document.close()
    except Exception:
        pass
    return result


def ask_about(source, name):
    """A ready question that sends the assistant to the file just uploaded."""
    from pathlib import Path
    from urllib.parse import urlencode
    path = Path(source.original_root) / source.relative_path
    return '/assistant/?' + urlencode({'q': f'分析刚上传的价格表“{name}”（{path}）：主要清单项有哪些，单价和历史同类相比是否偏高或偏低，有没有金额不符或重复的行。'})


def master_problems(actor=None):
    """Pending master-data candidates grouped by why the program could not confirm them."""
    groups = collections.defaultdict(list)
    for candidate in master_data.pending_candidates(actor):
        _, problem = master_data.auto_plan(candidate)
        # "供应商名称有3个" and "有129个" are one reason for the person handling them.
        groups[re.sub(r'有\d+个', '有多个', (problem or '无冲突，可自动确认').split('：')[0])].append(candidate)
    return sorted(({'reason': reason, 'count': len(items), 'examples': items[:8]} for reason, items in groups.items()), key=lambda g: -g['count'])


def _example_names(sources, limit=6):
    """Distinct file names of the newest problem files; folders make the line unreadable."""
    names = []
    for source in sources[:60]:
        name = ((source.findings or {}).get('original_filename') or source.relative_path).replace('\\', '/').rsplit('/', 1)[-1]
        if name not in names:
            names.append(name)
        if len(names) == limit:
            break
    return names


@login_required
def pending(request):
    """Everything that needs a person, in one place; each line links to where it is handled."""
    user = request.user
    from .home_data import my_todos
    from backend.suppliers.todo import supplier_todos
    from .pending_scope import native_sources,limited
    sources = native_sources(user).filter(parsing_state__in=list(PARSE_PROBLEMS)).order_by('-created_at')
    context = {
        'todos': my_todos(user, limit=50),
        'parse_failures': sources.count(), 'parse_examples': _example_names(sources),
        'amount_mismatches': NativeExcelPriceCandidate.objects.filter(source__in=native_sources(user),amount_check='MONEY_MISMATCH_REVIEW')
            .exclude(technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ', 'COLUMN_ALIGNED_ARITHMETIC']).count(),
        'can_master': user.has_perm('suppliers.review_business_master'),
        'supplier_todos': supplier_todos(user),
    }
    if context['can_master']:
        try:
            master_data.require(user)
            from backend.suppliers import contract_amounts,history
            from .pending_scope import historical_rows
            history_rows=historical_rows(user,history.visible(user))
            context['amount_open'] = {'extracted': history_rows.filter(state='confirmed', contract__isnull=True, amount_state__in=contract_amounts.EXTRACTED).count(),
                                      'anomaly': history_rows.exclude(state__in=('excluded', 'income')).filter(amount_state__in=contract_amounts.ANOMALIES).count()}
            context['history_open'] = dict(history_rows.filter(state__in=('auto', 'pending', 'conflict')).values_list('state').annotate(n=Count('id')))
            context['master_groups'] = master_problems(user)
            context['master_total'] = sum(g['count'] for g in context['master_groups'])
            context.update(proposal_page(request))
        except PermissionDenied:
            context['can_master'] = False
    if limited(user):
        context['scoped_queue']=True
        from .admission_scope import visible
        from django.urls import reverse
        context['supplier_todos'] += [{'kind':'准入资料','title':i.name,'what':(i.basic.get('_nas_scope_v1') or {}).get('status','draft'),
            'url':reverse('workbench:supplier_admission',args=[i.pk]),'urgent':False} for i in visible(user).filter(state='draft')]
        from . import document_access as access
        access.audit(user,'pending_queue_view',master=context.get('master_total',0),supplier_todos=len(context['supplier_todos']),price_todos=len(context['todos']))
    return render(request, 'workbench/intake_pending.html', context)


FIELDS = ('supplier_name', 'contract_number', 'amount', 'signed_date', 'title', 'project_name', 'evidence_path')


def proposal_page(request):
    """Contract candidates with the program's proposed facts; the most complete first."""
    from urllib.parse import urlencode
    from django.core.paginator import Paginator
    q = request.GET.get('mq', '').strip()[:100]
    candidates = master_data.pending_candidates(request.user).filter(kind='contract')
    if q:
        candidates = candidates.filter(title__icontains=q)
    rows = []
    for candidate in candidates:
        proposal = master_data.propose(candidate)
        filled = sum(bool(proposal[k]) for k in ('supplier_name', 'contract_number', 'amount', 'signed_date'))
        if filled >= 2 or q:
            ask = '请读取以下合同文件，提取供应商全称、合同编号、合同金额、签订日期和合同期限，并说明依据位置：\n' + '\n'.join(proposal['files'][:4])
            rows.append({'candidate': candidate, 'p': proposal, 'filled': filled, 'ask_url': '/assistant/?' + urlencode({'q': ask})})
    rows.sort(key=lambda r: (-r['filled'], r['candidate'].title))
    return {'proposals': Paginator(rows, 15).get_page(request.GET.get('mpage')), 'proposal_total': len(rows), 'mq': q}


@login_required
@require_POST
@transaction.atomic
def master_batch(request):
    """Confirms or sets aside the ticked candidates; every confirmation records who checked the originals."""
    master_data.require(request.user)
    selected = request.POST.getlist('selected')
    action = request.POST.get('action')
    from .pending_scope import require_candidate
    try:identities=[uuid.UUID(x) for x in selected[:50]]
    except (ValueError,TypeError):raise PermissionDenied('候选编号无效')
    selected_items=list(BusinessMasterCandidate.objects.filter(pk__in=identities))
    if len(selected_items)!=len(set(identities)):raise PermissionDenied('部分候选不可用')
    for item in selected_items:require_candidate(request.user,item)
    note = request.POST.get('note', '')
    if not selected:
        messages.error(request, '请先勾选要处理的合同')
    elif action == 'confirm' and request.POST.get('checked_originals') != 'yes':
        messages.error(request, '确认入台账前请勾选“我已核对原件”')
    else:
        done, failed = 0, []
        for candidate_id in selected[:50]:
            values = {key: request.POST.get(f'{candidate_id}-{key}', '') for key in FIELDS}
            try:
                if action == 'confirm':
                    master_data.confirm_checked(request.user, candidate_id, values, note)
                elif action == 'return':
                    master_data.return_checked(request.user, candidate_id, note)
                else:
                    raise ValidationError('操作无效')
                done += 1
            except (ValidationError, ObjectDoesNotExist, ValueError, ArithmeticError) as exc:
                title = values.get('title') or candidate_id
                failed.append(f"{title[:30]}：{'；'.join(getattr(exc, 'messages', [str(exc)]))[:80]}")
        verb = '确认入台账' if action == 'confirm' else '暂不入台账'
        if done:
            messages.success(request, f'已{verb} {done} 条，均有审计记录。')
        for text in failed[:10]:
            messages.error(request, text)
    back = request.POST.get('back', '')
    return redirect(back if back.startswith('/data/pending/') else 'workbench:intake_pending')


@login_required
@require_POST
def auto_confirm(request):
    confirmed, problems = master_data.auto_confirm(request.user)
    messages.success(request, f'已自动确认 {confirmed} 条无冲突的合同/供应商；{len(problems)} 条有冲突或缺信息，留在待处理。')
    return redirect('workbench:intake_pending')
