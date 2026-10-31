"""One frozen real candidate batch, no task model or inherited human decisions."""
import hashlib
import json
import copy
from collections import Counter, defaultdict
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from backend.core.models import PriceDraftRevision, ContractVersion, Evidence, AuditEvent, SourceOccurrence
from backend.core.validation import canonical_digest
from backend.catalog.policy import fresh_actor
from backend.ingestion.storage import IngestionError
from .access import visible_candidates
from .drafts import checked_snapshot, current_draft, initial_snapshot

FINAL = {'HUMAN_CONFIRMED', 'NEEDS_REVIEW', 'EXCLUDED'}


def manifest(required=True):
    if settings.WORKBENCH_MODE != 'registry':
        if required: raise IngestionError('batch_real_only')
        return None
    root = settings.WORKBENCH_ROOT / 'price-review-batch'
    if not (root / 'manifest.json').exists():
        if required: raise IngestionError('batch_not_frozen')
        return None
    try:
        raw = (root / 'manifest.json').read_bytes()
        if len(raw) > 2*1024*1024 or hashlib.sha256(raw).hexdigest() != (root / 'manifest.sha256').read_text().strip(): raise ValueError
        data = json.loads(raw)
        if data['schema'] != 'real-price-review-batch-v1' or len(data['rows']) != data['total'] or len({r['id'] for r in data['rows']}) != data['total']: raise ValueError
        return data
    except (OSError, ValueError, KeyError, TypeError):
        raise IngestionError('batch_corrupt') from None


def member(candidate_id):
    data = manifest(False)
    return next((r for r in data['rows'] if r['id'] == candidate_id), None) if data else None


def authorize(actor):
    data = manifest(); actor = fresh_actor(actor)
    if not actor or actor.pk != data['reviewer_id']: raise IngestionError('batch_unavailable')
    return data


def validate_entry(actor, entry):
    data = authorize(actor); row = next((r for r in data['rows'] if r['id'] == entry['packet']['id']), None)
    if not row or row['packet_sha256'] != canonical_digest(entry['packet']): raise IngestionError('batch_context_changed')
    return row


def prepare_candidate(actor, candidate_id, preparer=None):
    from .real_loop import (entry_for, first_assignment, source_proofs, baseline, create_revision,
                            REVIEW_FIELDS, SCHEMA, position, check_baseline)
    entry = entry_for(actor, candidate_id); validate_entry(actor, entry)
    preparer=fresh_actor(preparer or actor)
    if not preparer:raise IngestionError('batch_unavailable')
    packet = entry['packet']; native = packet['text_kind'] == 'original_saved_excel_cells'
    with transaction.atomic():
        SourceOccurrence.objects.select_for_update().get(pk=entry['proof'].occurrence_id)
        from django.db.models import F
        SourceOccurrence.objects.filter(pk=entry['proof'].occurrence_id).update(registry_id=F('registry_id'))
        old = first_assignment(candidate_id)
        if old:
            meta = checked_snapshot(old)['real_review']
            if meta['assigned_actor_id'] != actor.pk: raise IngestionError('batch_unavailable')
            check_baseline(actor, entry, meta)
            return old
        previous = current_draft(packet)
        if previous and checked_snapshot(previous)['origin'] != packet: raise IngestionError('batch_context_changed')
        proofs = source_proofs(entry); base = baseline(actor, entry, proofs)
        contract = ContractVersion.objects.get(pk=packet['association']['contract_id'])
        fields = {k: {'value': None, 'state': 'unknown', 'evidence_id': None, 'locator': {}, 'reason': ''} for k in REVIEW_FIELDS}
        for f in packet['fields']:
            value = f['source_text'] if native else f['candidate_text']
            fields[f['key']].update(value=value or None, state='needs_review' if value else 'unknown',
                evidence_id=f['evidence_id'] if value and native else None, locator=f['locator'] if value and native else {})
        def pending(k, value, proof=None):
            specific = proof and proof.locator['kind'] != 'file'
            fields[k].update(value=value, state='needs_review' if value else 'unknown',
                evidence_id=str(proof.id) if value and specific else None, locator=proof.locator if value and specific else {})
        pending('project_contract', contract.name, contract.primary_evidence)
        pending('source_file', entry['proof'].occurrence.original_path, entry['proof'])
        pending('original_position', position(packet['row_locator']), entry['proof'])
        pending('stage', packet['stage'], entry['proof'])
        # Candidate scope is not automatically copied from a neighbouring item or confirmed.
        pending('zone_candidate', packet['zone_candidate'])
        issues = ['合同及附件归属、执行版本、价格阶段需本人核对。',
                  '税、供料、日期、计量及范围不从合同总价或相邻行自动推定；无原文保持未知。',
                  '附件数量/报价基数不是已完成工程量，核对不代表批准结算。']
        if not native: issues.append('本条为扫描辅助摘录，缺逐字段原文证据；不得确认价格，只能待核或有理由排除。')
        if packet['numeric_difference_count'] or packet['precision_issue_count']: issues.append('存在数字词元或精度差异，必须逐项核对，不自动舍入。')
        snapshot = copy.deepcopy(checked_snapshot(previous)) if previous else initial_snapshot(packet)
        reason = '准备冻结批次待核任务；程序准备资料，不确认业务事实。'
        snapshot['real_review'] = {'schema': SCHEMA, 'candidate_id': candidate_id, 'status': 'AWAITING_HUMAN_REVIEW',
            'assigned_actor_id': actor.pk, 'prepared_by_id': preparer.pk, 'actor_kind': 'program_preparation',
            'fields': fields, 'unresolved': issues, 'reason': reason, 'baseline': base,
            'historical_reference_ready': False, 'settlement_approved': False}
        snapshot['notes'] = [{'field': 'unit_price_raw', 'reason': t} for t in issues]
        import uuid
        return create_revision(preparer, entry, previous, uuid.uuid5(uuid.NAMESPACE_URL, 'step-3.5-prepare:'+candidate_id), 'prepare_review', reason, snapshot)


def progress(actor):
    """Unavailable or stale candidates stay unprocessed; never vanish from denominator."""
    from .real_loop import check_baseline
    data = authorize(actor); visible = {e['packet']['id']: e for e in visible_candidates(actor)}
    heads = defaultdict(list)
    for d in PriceDraftRevision.objects.filter(next_revision__isnull=True).select_related('actor'):
        heads[d.candidate_key].append(d)
    rows = []; baseline_cache = set(); verified_proofs=set()
    for frozen in data['rows']:
        row = {**frozen, 'status': 'NOT_PREPARED', 'issue': '', 'meta': None, 'revision': None}
        # Correct an organizing label without modifying frozen membership or any price fact.
        if '弱电' in row['filename']:row['group']='弱电'
        entry = visible.get(row['id']); row['entry'] = entry
        if not entry or canonical_digest(entry['packet']) != row['packet_sha256']:
            row.update(status='BLOCKED', issue='权限、原文映射或合同归属变化；重新核对，不自动改批次。')
        elif heads[row['id']]:
            try:
                if len(heads[row['id']]) != 1: raise IngestionError('batch_ambiguous_head')
                draft = heads[row['id']][0]; snap = checked_snapshot(draft); meta = snap.get('real_review')
                if not meta or meta['assigned_actor_id'] != actor.pk or snap['origin'] != entry['packet']: raise IngestionError('batch_context_changed')
                if meta['baseline']['packet_sha256'] != canonical_digest(entry['packet']): raise IngestionError('batch_context_changed')
                shared = canonical_digest({k:v for k,v in meta['baseline'].items() if k!='packet_sha256'})
                if shared not in baseline_cache:
                    check_baseline(actor, entry, meta,verified_proofs); baseline_cache.add(shared)
                row.update(status=meta['status'], meta=meta, revision=draft)
            except (IngestionError, ValidationError): row.update(status='BLOCKED', issue='修订或证据基线不一致，不计为可用。')
        rows.append(row)
    counts = Counter(r['status'] for r in rows)
    packages = []
    for cid in dict.fromkeys(r['contract_id'] for r in rows):
        items = [r for r in rows if r['contract_id'] == cid]; package_counts = Counter(r['status'] for r in items)
        digest = canonical_digest([{'id':r['id'], 'status':r['status'], 'revision_id':str(r['revision'].id) if r['revision'] else None} for r in items])
        check = AuditEvent.objects.filter(operation='price.batch.package_check', actor=actor, payload__batch_id=data['batch_id'], payload__contract_id=cid, payload__result_sha256=digest).order_by('-created_at').first()
        stats = {'unknown_price':0, 'numeric_conflict':0, 'missing_evidence':0, 'missing_tax':0, 'missing_supply':0}
        for r in items:
            e=r['entry']; fields=r['meta']['fields'] if r['meta'] else {}
            def value(k):return fields.get(k,{}).get('value')
            packet=e['packet'] if e else {}
            stats['unknown_price'] += int(not value('unit_price_raw') if fields else packet.get('unit_price_candidate') is None)
            # Original conflicts remain counted even after a reviewed decision, so they cannot disappear.
            stats['numeric_conflict'] += int(bool(packet.get('numeric_difference_count') or packet.get('precision_issue_count')))
            stats['missing_evidence'] += int(not e or packet.get('text_kind') != 'original_saved_excel_cells' or any(not f.get('evidence_id') for f in packet.get('fields',[])))
            stats['missing_tax'] += int(fields.get('tax_basis',{}).get('state') != 'confirmed')
            stats['missing_supply'] += int(fields.get('supply_mode',{}).get('state') != 'confirmed')
        packages.append({'id':cid, 'name':items[0]['contract_name'], 'rows':items, 'total':len(items),
            'counts':{k:package_counts[k] for k in ['HUMAN_CONFIRMED','NEEDS_REVIEW','EXCLUDED','AWAITING_HUMAN_REVIEW','NOT_PREPARED','BLOCKED']},
            'done':sum(r['status'] in FINAL for r in items), 'complete':all(r['status'] in FINAL for r in items),
            'check':check, 'result_sha256':digest, 'stats':stats})
    return {'manifest':data, 'rows':rows, 'counts':{k:counts[k] for k in ['HUMAN_CONFIRMED','NEEDS_REVIEW','EXCLUDED','AWAITING_HUMAN_REVIEW','NOT_PREPARED','BLOCKED']},
            'done':sum(r['status'] in FINAL for r in rows), 'packages':packages,
            'complete':all(r['status'] in FINAL for r in rows) and all(p['check'] for p in packages),
            'outside':[r['packet']['id'] for id,r in visible.items() if id not in {x['id'] for x in data['rows']}]}


def navigation(actor, candidate_id):
    batch=progress(actor)
    for package in batch['packages']:
        for i,row in enumerate(package['rows']):
            if row['id']==candidate_id:
                return {'batch_id':batch['manifest']['batch_id'], 'done':batch['done'], 'total':len(batch['rows']),
                    'package':package['name'], 'group':row['group'], 'scope':row['scope_candidate'],
                    'index':i+1, 'package_total':package['total'],
                    'previous':package['rows'][i-1]['id'] if i else None,
                    'next':package['rows'][i+1]['id'] if i+1<len(package['rows']) else None}
    return None


def quality_report(actor):
    from .history_query import confirmed_records
    batch=progress(actor); eligible={r['candidate_id'] for r in confirmed_records(actor)}
    confirmed=[r for r in batch['rows'] if r['status']=='HUMAN_CONFIRMED' and r['id'] in eligible]
    metrics={k:{'explicit':sum(r['meta']['fields'][k]['state']=='confirmed' for r in confirmed), 'denominator':len(confirmed)}
        for k in ['unit_raw','unit_price_raw','specification','tax_basis','supply_mode','business_date']}
    metrics['evidence']={'explicit':len(confirmed),'denominator':len(confirmed)}
    for m in metrics.values():m['rate']=round(100*m['explicit']/m['denominator'],2) if m['denominator'] else None
    # Original file/page access is a separate denominator from confirmed FIELD evidence.
    from backend.ingestion.access import open_evidence
    from backend.ingestion.storage import LocalStorage
    files={};backtrace=0
    for row in batch['rows']:
        entry=row['entry']
        if not entry or canonical_digest(entry['packet'])!=row['packet_sha256']:continue
        source=str(entry['proof'].occurrence_id)
        if source not in files:
            try:
                with open_evidence(entry['proof'].id,user=actor,storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')) as stream:
                    pages=None
                    if entry['packet']['row_locator']['kind']=='pdf':
                        import pypdfium2 as pdfium
                        doc=pdfium.PdfDocument(stream.read())
                        try:pages=len(doc)
                        finally:doc.close()
                files[source]=(True,pages)
            except (IngestionError,OSError,ValueError):files[source]=(False,None)
        accessible,pages=files[source];loc=entry['packet']['row_locator']
        backtrace+=int(accessible and (loc['kind']!='pdf' or isinstance(loc.get('page'),int) and 1<=loc['page']<=pages))
    # Conservative exact grouping for readiness counting only; no fuzzy or similarity algorithm.
    groups=defaultdict(list)
    for r in confirmed:
        f=r['meta']['fields']; key=(r['group'],f['name']['value'],f['unit_raw']['value'],f['specification']['value'],f['stage']['value'])
        groups[key].append(r)
    gates=[]
    for key,rows in groups.items():
        ids={r['contract_id'] for r in rows}; known=all(all(r['meta']['fields'][k]['state']=='confirmed' for k in ['specification','tax_basis','supply_mode','business_date','zone_candidate']) for r in rows)
        gates.append({'group':key[0], 'name':key[1], 'unit':key[2], 'count':len(rows), 'independent_contracts':len(ids),
            'status':'HUMAN_COMPARABILITY_CHECK_REQUIRED' if len(ids)>=2 and known else 'INSUFFICIENT_SAMPLE' if len(ids)<2 else 'CONDITIONS_NEED_REVIEW'})
    return {'title':'Human Confirmed Price Dataset Report','phase':'FINAL' if batch['complete'] else 'IN_PROGRESS',
        'batch_id':batch['manifest']['batch_id'], 'total':len(batch['rows']), 'counts':batch['counts'],
        'unprocessed':len(batch['rows'])-batch['done'], 'eligible':len(confirmed),
        'by_project':[{'name':p['name'],'counts':p['counts'],'eligible':sum(r['contract_id']==p['id'] for r in confirmed),
            'professions':dict(Counter(r['group'] for r in confirmed if r['contract_id']==p['id']))} for p in batch['packages']],
        'by_profession':{g:sum(r['group']==g for r in confirmed) for g in ['拆除','墙面','地面','天棚','强电','弱电','暖通','消防','给排水','其他']},
        'completeness':metrics,'original_backtrace':{'accessible':backtrace,'denominator':len(batch['rows']),
            'rate':round(100*backtrace/len(batch['rows']),2) if batch['rows'] else None},'comparison_readiness':gates,
        'notes':['完整性分母仅为当前有效且可查询的已确认记录；0分母为无样本。',
                 '专业来自冻结组织分组，不是另行批准的专业分类。',
                 '合同包数量不保证独立项目，至少两个不同合同且条件明确后仍需人工判断独立性和可比性。',
                 '这里只统计明确字段完全相同的组，不做相似匹配。未列出的专业尚无已确认样本。',
                 '原始数字冲突计数保留；扫描缺逐字段证据不会被整文件回查率掩盖。',
                 'STEP 4 未启动；未处理清零且各合同包本人检查完成才生成最终报告。']}
