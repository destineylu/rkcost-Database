"""Small explicitly selected real samples; source review is not price publication."""
import copy
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction,IntegrityError,OperationalError
from django.db.models import F
from backend.core.models import (PriceDraftRevision,AuditEvent,Evidence,ContractVersion,
    DocumentLinkRevision,SourceOccurrence)
from backend.core.validation import canonical_digest,locator_contract
from backend.catalog.authority import proof_manifest,_proof
from backend.catalog.policy import fresh_actor
from backend.workbench.services import authorized_revision
from backend.ingestion.access import open_evidence
from backend.ingestion.storage import IngestionError,LocalStorage
from backend.ingestion.parsers import REJECTED_VERSIONS
from .access import authorized_candidate
from .drafts import initial_snapshot,current_draft,checked_snapshot,identity
from .draft_validation import EDIT_FIELDS,raw_value
from .mapping import FIELDS,NUMERIC,decimal_capacity

CANDIDATE='F2141-BOQ-r9'
STEP2_CANDIDATES=('F2218-BOQ-r9','F2146-BOQ-r12')
SELECTED_CANDIDATES={CANDIDATE,*STEP2_CANDIDATES}
SCHEMA='real-price-loop-1-v1'
REVIEW_FIELDS={'project_contract':'项目 / 合同归属','source_file':'来源文件','original_position':'原始位置',**EDIT_FIELDS}
CORE_FIELDS={'project_contract','source_file','original_position','stage',*FIELDS}
STATES={'confirmed':'已核对','needs_review':'仍需核对','unknown':'资料未说明 / 未知'}
REVIEW_REQUEST_KEYS={'base_sha256','expected_revision_id','idempotency_key','fields','unresolved','reason','human_checked'}


def error(code):raise IngestionError('real_loop_'+code)


def position(locator):
    if locator['kind']=='excel':return locator['worksheet']+' · '+locator['cell_range']
    if locator['kind']=='pdf':return 'PDF 第'+str(locator['page'])+'页 · 子目候选 '+locator.get('source_code_candidate','')
    return locator.get('block',str(locator))


def review_contract(meta):
    required={'schema','candidate_id','status','assigned_actor_id','prepared_by_id','actor_kind','fields',
        'unresolved','reason','baseline','historical_reference_ready','settlement_approved'}
    from .review_batch import member
    if not isinstance(meta,dict) or set(meta)!=required or meta['schema']!=SCHEMA or (meta['candidate_id'] not in SELECTED_CANDIDATES and not member(meta['candidate_id'])):
        raise ValidationError('One real review structure required')
    if meta['historical_reference_ready'] is not False or meta['settlement_approved'] is not False:
        raise ValidationError('Source review cannot publish prices or approve settlement')
    if not isinstance(meta['assigned_actor_id'],int) or not isinstance(meta['prepared_by_id'],int):raise ValidationError('Assigned identities required')
    if not isinstance(meta['fields'],dict) or set(meta['fields'])!=set(REVIEW_FIELDS):raise ValidationError('All review fields required')
    for key,item in meta['fields'].items():
        if not isinstance(item,dict) or set(item)!={'value','state','evidence_id','locator','reason'} or item['state'] not in STATES:
            raise ValidationError('Explicit field decision required')
        if key in EDIT_FIELDS:raw_value(key,item['value'])
        elif item['value'] is not None and (not isinstance(item['value'],str) or len(item['value'])>5000):raise ValidationError('Invalid review value')
        if not isinstance(item['reason'],str) or len(item['reason'])>5000:raise ValidationError('Invalid field reason')
        if item['state']=='unknown' and (item['value'] is not None or item['evidence_id'] is not None or item['locator']!={}):raise ValidationError('Unknown must not assert facts')
        if item['state']=='confirmed' and (not isinstance(item['value'],str) or not item['value'].strip() or not item['evidence_id']):raise ValidationError('Confirmed field needs value and specific proof')
        if item['evidence_id'] is not None:
            try:uuid.UUID(item['evidence_id'])
            except (ValueError,TypeError,AttributeError):raise ValidationError('Invalid proof identity') from None
            locator_contract(item['locator'])
            if item['locator']['kind']=='file':raise ValidationError('Specific proof required')
        elif item['locator']!={}:raise ValidationError('Missing proof')
    if not isinstance(meta['unresolved'],list) or len(meta['unresolved'])>100 or any(not isinstance(t,str) or not t.strip() or len(t)>5000 for t in meta['unresolved']):raise ValidationError('Unresolved questions required')
    if not isinstance(meta['reason'],str) or not meta['reason'].strip() or len(meta['reason'])>5000 or not isinstance(meta['baseline'],dict):raise ValidationError('Reason and baseline required')
    if meta['actor_kind']=='program_preparation':
        if meta['status']!='AWAITING_HUMAN_REVIEW' or any(f['state']=='confirmed' for f in meta['fields'].values()):raise ValidationError('Program cannot confirm business facts')
    elif meta['actor_kind']=='human':
        expected='HUMAN_CONFIRMED' if all(meta['fields'][k]['state']=='confirmed' for k in CORE_FIELDS) else 'NEEDS_REVIEW'
        if meta['status'] not in [expected,'EXCLUDED']:raise ValidationError('Review status must agree with field decisions')
    else:raise ValidationError('Explicit actor kind required')


def first_assignment(candidate_id=CANDIDATE):
    return PriceDraftRevision.objects.filter(candidate_key=candidate_id,request__operation='prepare_review').order_by('revision').first()


def entry_for(actor,candidate_id):
    from .review_batch import member,validate_entry
    frozen=member(candidate_id)
    if candidate_id not in SELECTED_CANDIDATES and not frozen:error('unavailable')
    entry=authorized_candidate(actor,candidate_id)
    packet=entry['packet']
    if frozen:validate_entry(actor,entry)
    elif packet['text_kind']!='original_saved_excel_cells':error('source_issue')
    with open_evidence(entry['proof'].id,user=actor,storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')):pass
    return entry


def authorized_task(actor,candidate_id=CANDIDATE):
    entry=entry_for(actor,candidate_id);assignment=first_assignment(candidate_id);actor=fresh_actor(actor)
    if not assignment or not actor:error('unavailable')
    meta=checked_snapshot(assignment).get('real_review')
    if not meta or meta['assigned_actor_id']!=actor.pk:error('unavailable')
    authorized_revision(actor,assignment.association_id)
    return entry,assignment


def source_proofs(entry,proof_ids=None):
    contract=ContractVersion.objects.get(pk=entry['packet']['association']['contract_id'])
    ids={str(entry['proof'].id),str(contract.primary_evidence_id)}
    if proof_ids is not None:
        ids.update(proof_ids)
        return list(Evidence.objects.filter(pk__in=ids).select_related('occurrence__asset').order_by('occurrence__registry_id','locator_raw'))
    # A small, explicit reading set for this row, not a general review platform.
    for proof in Evidence.objects.filter(occurrence_id=contract.primary_evidence.occurrence_id,
            extraction_method='source_preserving_parser').exclude(extraction_version__in=REJECTED_VERSIONS):
        if proof.locator.get('block') in ['word/document.xml#B24','word/document.xml#B28',
                'word/document.xml#B35','word/document.xml#B49','word/document.xml#B50',
                'word/document.xml#B51','word/document.xml#B53']:
            ids.add(str(proof.id))
    for proof in Evidence.objects.filter(occurrence=entry['proof'].occurrence,
            extraction_method='source_preserving_parser').exclude(extraction_version__in=REJECTED_VERSIONS):
        if proof.locator=={'kind':'excel','worksheet':entry['proof'].locator.get('worksheet'),'cell_range':'A3:L3'}:ids.add(str(proof.id))
    from .review_batch import member
    if member(entry['packet']['id']):
        for proof in Evidence.objects.filter(occurrence=contract.primary_evidence.occurrence,
                extraction_method='source_preserving_parser').exclude(extraction_version__in=REJECTED_VERSIONS):
            if proof.locator.get('block') in ['word/document.xml#B26','word/document.xml#B30','word/document.xml#B41',
                    'word/document.xml#B54','word/document.xml#B55','word/document.xml#B56','word/document.xml#B58']:
                ids.add(str(proof.id))
    return list(Evidence.objects.filter(pk__in=ids).select_related('occurrence__asset').order_by('occurrence__registry_id','locator_raw'))


def baseline(actor,entry,proofs,verified_proofs=None):
    contract=ContractVersion.objects.select_related('primary_evidence__occurrence__asset').get(pk=entry['packet']['association']['contract_id'])
    current={}
    for source_id in {p.occurrence_id for p in proofs}:
        heads=list(DocumentLinkRevision.objects.filter(occurrence_id=source_id,next_revision__isnull=True))
        if len(heads)!=1 or heads[0].contract_id!=contract.id or heads[0].state in ['unknown','conflicted','retracted']:error('association_changed')
        authorized_revision(actor,heads[0].id)
        h=heads[0]
        current[str(source_id)]={'id':str(h.id),'contract_id':str(h.contract_id),'state':h.state,
            'reasoning_sha256':canonical_digest(h.reasoning),'evidence_ids':h.evidence_ids}
    scan=entry['packet']['text_kind']=='visual_summary_not_verbatim'
    for proof in proofs:
        token=(str(proof.id),canonical_digest(proof_manifest(proof)),not scan)
        if verified_proofs is not None and token in verified_proofs:continue
        if scan and proof.locator['kind']=='file':
            # Original download integrity only. Whole-file proof never confirms a field.
            with open_evidence(proof.id,user=actor,storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')):pass
        else:_proof(proof,actor,LocalStorage(settings.WORKBENCH_ROOT/'evidence'),not scan)
        if verified_proofs is not None:verified_proofs.add(token)
    return {'packet_sha256':canonical_digest(entry['packet']),
        'proofs':{str(p.id):proof_manifest(p) for p in proofs},'heads':current,
        'contract':{'id':str(contract.id),'name':contract.name,'state':contract.authority_state,
            'snapshot_sha256':canonical_digest(contract.snapshot)}}


def check_baseline(actor,entry,meta,verified_proofs=None):
    old=meta['baseline']
    proofs=list(Evidence.objects.filter(pk__in=old['proofs']).select_related('occurrence__asset'))
    if len(proofs)!=len(old['proofs']) or baseline(actor,entry,proofs,verified_proofs)!=old:error('context_changed')
    return proofs


def create_revision(actor,entry,previous,key,operation,reason,snapshot):
    packet=entry['packet']
    request={'schema':'T10-B2-save-v1','candidate_id':packet['id'],'base_sha256':canonical_digest(packet),
        'expected_revision_id':str(previous.id) if previous else None,'operation':operation,
        'field':'unit_price_raw','value':None,'reason':reason,'evidence_id':None,'locator':{}}
    result=PriceDraftRevision.objects.create(occurrence=entry['proof'].occurrence,candidate_key=packet['id'],
        association_id=packet['association']['revision_id'],revision=previous.revision+1 if previous else 1,
        supersedes=previous,actor=actor,idempotency_key=key,request=request,request_sha256=canonical_digest(request),
        snapshot=snapshot,snapshot_sha256=canonical_digest(snapshot))
    AuditEvent.objects.create(actor=actor,operation='price.real_loop.'+operation,entity_type='PriceDraftRevision',entity_id=result.id,
        idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,'real-price-loop-1:'+str(actor.pk)+':'+str(key)),
        payload={'candidate_id':packet['id'],'state':snapshot['real_review']['status'],
            'actor_kind':snapshot['real_review']['actor_kind'],'snapshot_sha256':result.snapshot_sha256,
            'historical_reference_ready':False,'settlement_approved':False})
    return result


def prepare(*,actor,reviewer,candidate_id=CANDIDATE,proof_ids=None,scope_evidence_id=None,unresolved=None):
    """CLI only. Records real material waiting for a human; does not sign for RK."""
    entry=entry_for(reviewer,candidate_id)
    with transaction.atomic():
        SourceOccurrence.objects.select_for_update().get(pk=entry['proof'].occurrence_id)
        SourceOccurrence.objects.filter(pk=entry['proof'].occurrence_id).update(registry_id=F('registry_id'))
        old=first_assignment(candidate_id)
        if old:
            authorized_task(reviewer,candidate_id);check_baseline(reviewer,entry,old.snapshot['real_review']);return old
        if current_draft(entry['packet']):error('existing_draft')
        if candidate_id!=CANDIDATE and (proof_ids is None or scope_evidence_id is None or unresolved is None):error('sample_context_required')
        proofs=source_proofs(entry,proof_ids);base=baseline(reviewer,entry,proofs)
        contract=ContractVersion.objects.get(pk=entry['packet']['association']['contract_id'])
        fields={k:{'value':None,'state':'unknown','evidence_id':None,'locator':{},'reason':''} for k in REVIEW_FIELDS}
        row=entry['proof']
        for f in entry['packet']['fields']:
            fields[f['key']]={'value':f['source_text'],'state':'needs_review','evidence_id':str(row.id),'locator':f['locator'],'reason':''}
            if f['source_text'] is None:fields[f['key']].update(state='unknown',evidence_id=None,locator={})
        fields['project_contract']={'value':contract.name,'state':'needs_review','evidence_id':str(contract.primary_evidence_id),
            'locator':contract.primary_evidence.locator,'reason':'当前系统为候选归属，需人工核对合同与附件。'}
        fields['source_file']={'value':row.occurrence.original_path,'state':'needs_review','evidence_id':str(row.id),'locator':row.locator,'reason':''}
        fields['original_position']={'value':position(row.locator),'state':'needs_review','evidence_id':str(row.id),'locator':row.locator,'reason':''}
        fields['stage']={'value':entry['packet']['stage'],'state':'needs_review','evidence_id':str(row.id),'locator':row.locator,
            'reason':'合同目录清单附件候选；不直接认定已签署最终结算价。'}
        scope=next(p for p in proofs if str(p.id)==scope_evidence_id) if scope_evidence_id else next(p for p in proofs if p.locator.get('block')=='word/document.xml#B24')
        fields['zone_candidate']={'value':scope.raw_text,'state':'needs_review','evidence_id':str(scope.id),'locator':scope.locator,'reason':''}
        unresolved=unresolved if unresolved is not None else ['合同/清单归属及价格阶段待真人判断。','合同总价含税情况不能直接代替14.16单价的税口径，保持未知。',
            '灯具甲供条款不能直接推出接线盒供料方式，保持未知。','原描述“综合考虑”没有明确品牌、尺寸或具体安装条件。',
            '合同固定总价包干；本条仅核对历史附件原值，不作为结算单价批准。',
            '数量5、金额70.8是合同清单数据，未确认实际完成工程量；业务日期和计量口径仍未知。']
        reason='程序将真实原生候选 '+candidate_id+' 整理为人工待核任务；没有代替RK确认业务事实。'
        snapshot=initial_snapshot(entry['packet'])
        snapshot['real_review']={'schema':SCHEMA,'candidate_id':candidate_id,'status':'AWAITING_HUMAN_REVIEW',
            'assigned_actor_id':reviewer.pk,'prepared_by_id':actor.pk,'actor_kind':'program_preparation','fields':fields,
            'unresolved':unresolved,'reason':reason,'baseline':base,'historical_reference_ready':False,'settlement_approved':False}
        snapshot['notes']=[{'field':'unit_price_raw','reason':t} for t in unresolved]
        return create_revision(actor,entry,None,uuid.uuid5(uuid.NAMESPACE_URL,'real-price-loop-1-prepare:'+candidate_id),
            'prepare_review',reason,snapshot)


def save_review(actor,candidate_id,payload):
    if not isinstance(payload,dict) or set(payload) not in [REVIEW_REQUEST_KEYS,REVIEW_REQUEST_KEYS|{'disposition'}]:error('invalid_request')
    disposition=payload.get('disposition','review')
    if disposition not in ['review','exclude']:error('invalid_request')
    if payload['human_checked'] is not True:error('human_attestation_required')
    if not isinstance(payload['reason'],str) or not payload['reason'].strip() or len(payload['reason'])>5000:error('reason_required')
    key=uuid.UUID(identity(payload['idempotency_key']))
    expected=identity(payload['expected_revision_id'])
    actor=fresh_actor(actor);entry,assignment=authorized_task(actor,candidate_id)
    try:
        with transaction.atomic():
            SourceOccurrence.objects.select_for_update().get(pk=entry['proof'].occurrence_id)
            SourceOccurrence.objects.filter(pk=entry['proof'].occurrence_id).update(registry_id=F('registry_id'))
            entry,assignment=authorized_task(actor,candidate_id)
            original=checked_snapshot(assignment)['real_review'];proofs=check_baseline(actor,entry,original)
            if payload['base_sha256']!=canonical_digest(entry['packet']):error('context_changed')
            meta=copy.deepcopy(original);meta.update(fields=copy.deepcopy(payload['fields']),unresolved=copy.deepcopy(payload['unresolved']),
                actor_kind='human',reason=payload['reason'])
            if not isinstance(meta['fields'],dict) or set(meta['fields'])!=set(REVIEW_FIELDS):error('fields_required')
            meta['status']='HUMAN_CONFIRMED' if all(isinstance(meta['fields'][k],dict) and meta['fields'][k].get('state')=='confirmed' for k in CORE_FIELDS) else 'NEEDS_REVIEW'
            if disposition=='exclude':meta['status']='EXCLUDED'
            try:review_contract(meta)
            except ValidationError:error('invalid_field_decision')
            for k,item in meta['fields'].items():
                if item['state']!='confirmed':
                    note=REVIEW_FIELDS[k]+'：'+STATES[item['state']]
                    if note not in meta['unresolved']:meta['unresolved'].append(note)
            byid={str(p.id):p for p in proofs}
            for k,item in meta['fields'].items():
                pid=item['evidence_id']
                if pid:
                    proof=byid.get(pid)
                    if not proof:error('wrong_evidence')
                    native=next((f for f in entry['packet']['fields'] if f['key']==k),None)
                    if native:
                        if pid!=native['evidence_id'] or item['locator']!=native['locator']:error('wrong_evidence')
                    elif item['locator']!=proof.locator:error('wrong_evidence')
                before=original['fields'][k]
                comparable=lambda text:text.replace('\r\n','\n').replace('\r','\n') if isinstance(text,str) else text
                if item['value'] is not None and comparable(item['value'])!=comparable(before['value']) and not item['reason'].strip():error('correction_reason_required')
                if k in NUMERIC and item['value'] is not None and decimal_capacity(item['value'])['state']!='fits_28_10' and item['state']=='confirmed':error('numeric_issue')
            digest=canonical_digest(meta)
            old=PriceDraftRevision.objects.filter(actor=actor,idempotency_key=key).first()
            if old:
                checked_snapshot(old)
                if old.candidate_key!=candidate_id or old.request.get('operation')!='human_review' or canonical_digest(old.snapshot.get('real_review'))!=digest:error('idempotency_conflict')
                return old
            previous=current_draft(entry['packet'])
            if not previous or str(previous.id)!=expected:error('stale_revision')
            snapshot=copy.deepcopy(checked_snapshot(previous))
            if snapshot['origin']!=entry['packet']:error('context_changed')
            for k in EDIT_FIELDS:
                item=meta['fields'][k]
                raw={**item,'state':'unknown' if item['value'] is None else 'pending','reason':item['reason'] or None}
                # Legacy raw drafts only accept same-source pointers. Contract evidence
                # remains explicitly preserved in real_review, not mislabelled as Excel.
                if item['evidence_id'] and byid[item['evidence_id']].occurrence_id!=entry['proof'].occurrence_id:
                    raw.update(evidence_id=None,locator={})
                snapshot['fields'][k]=raw
            snapshot['real_review']=meta
            snapshot['notes']=[{'field':'unit_price_raw','reason':t} for t in meta['unresolved']]
            return create_revision(actor,entry,previous,key,'human_review',payload['reason'],snapshot)
    except ValidationError:error('invalid_field_decision')
    except IntegrityError:error('stale_revision')
    except OperationalError:error('busy')


def task_history(actor,entry):
    records=[]
    for revision in PriceDraftRevision.objects.filter(candidate_key=entry['packet']['id'],occurrence=entry['proof'].occurrence).select_related('actor').order_by('-revision'):
        authorized_revision(actor,revision.association_id);snapshot=checked_snapshot(revision)
        meta=snapshot.get('real_review')
        before=checked_snapshot(revision.supersedes).get('real_review') if revision.supersedes_id else None
        records.append({'revision':revision,'meta':meta,'before':before})
    return records
